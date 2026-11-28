#!/usr/bin/env python3
"""
catalog.py

Shared building blocks for the ai-governance-controls command-line tools:
constants (tool version, disclaimer, severities), the catalog and profile
loaders, text normalisation used by the EU AI Act keyword screen, provenance
helpers (hashes, timestamps, paths), atomic file output, the stream and exit
code conventions, and a small document builder that renders the same report
as plain text ("table") or Markdown.

Exit codes used by every CLI in this repository:
    0  ran; no blocking gaps (or nothing to gate)
    1  policy failure (blocking control gaps, high tier with a failed control
       mapped to Arts. 9-15, or catalog validation errors)
    2  usage error (argparse)
    3  indicative tier is "unacceptable" (possible prohibited practice)
    4  input error (missing or unreadable file, invalid JSON/YAML, wrong shape)
    5  internal error (unexpected exception; traceback on stderr)
"""

import argparse
import copy
import hashlib
import json
import os
import re
import sys
import tempfile
import traceback
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

try:
    import yaml
except ImportError:  # pragma: no cover - exercised only without PyYAML
    yaml = None

__version__ = "1.1.0"
TOOL_NAME = "ai-governance-controls"

DISCLAIMER = (
    "Self-assessment aid only. Results reflect what the supplied profile states; "
    "nothing is verified. Not legal advice, and not a conformity assessment under "
    "Regulation (EU) 2024/1689."
)

SEVERITIES = ["critical", "high", "medium", "low"]
SEVERITY_WEIGHTS = {"critical": 4, "high": 3, "medium": 2, "low": 1}
FAIL_ON_CHOICES = ["critical", "high", "medium", "low", "none"]
DEFAULT_FAIL_ON = "high"
FORMATS = ["table", "markdown", "json"]

EXIT_OK = 0
EXIT_POLICY = 1
EXIT_USAGE = 2
EXIT_UNACCEPTABLE = 3
EXIT_INPUT = 4
EXIT_INTERNAL = 5

SRC_DIR = Path(__file__).resolve().parent
REPO_DIR = SRC_DIR.parent
CONTROLS_DIR = REPO_DIR / "controls"
DEFAULT_CONTROLS = CONTROLS_DIR / "controls.yaml"
DEFAULT_PROFILE = SRC_DIR / "sample_system_profile.json"
EXAMPLE_PROFILES_DIR = REPO_DIR / "examples" / "profiles"
EU_FILE = "eu_ai_act.yaml"
NIST_FILE = "nist_ai_rmf_1_0.yaml"
EVIDENCE_PREFIX = "system_profile."

# Header fields written at the top of every profile template ("main.py init").
PROFILE_HEADER_FIELDS = [
    ("system_name", "Name of the AI system."),
    ("system_description", "What the system does, in one or two sentences. Screened for EU AI Act keywords."),
    ("intended_purpose", "The use the system is intended for (Art. 3(12)). Screened for EU AI Act keywords."),
    ("risk_tier", "Your own classification: unacceptable, high, limited or minimal. Leave empty if unknown."),
    ("risk_tier_rationale", "Why you chose that tier, for example the Annex III point or Art. 6(3) assessment."),
]

# Characters removed by truthy() when it strips a string: the JavaScript
# String.prototype.trim() whitespace set, so Python and docs/engine.js agree.
# Every character is written as an escape: several of them are invisible or
# are treated as line breaks or a byte order mark by editors and diff tools.
JS_WHITESPACE = (
    "\u0009\u000a\u000b\u000c\u000d\u0020\u00a0\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000\ufeff"
)

# Profiles nested deeper than this are rejected as input errors (exit 4).
# Real profiles are a few levels deep; the limit keeps every later step
# (rendering, JSON output) far away from Python's recursion limit.
# docs/engine.js parseProfile() applies the same limit.
MAX_JSON_DEPTH = 100


class InputError(Exception):
    """A problem with the user's input: exit code 4, one-line message on stderr."""


# ---------------------------------------------------------------------------
# Severities and rounding
# ---------------------------------------------------------------------------

def severity_level(severity: Any) -> int:
    """critical 4, high 3, medium 2, low 1; anything else (and "none") 0."""
    if not isinstance(severity, str):
        return 0
    return SEVERITY_WEIGHTS.get(severity.strip().lower(), 0)


def percent(numerator: int, denominator: int) -> float:
    """numerator/denominator as a percentage with one decimal, rounded half up.

    Integer arithmetic so that Python and JavaScript give the same result:
    tenths = floor((2000 * n + d) / (2 * d)); percent = tenths / 10.
    Returns 0.0 when the denominator is 0.
    """
    if denominator <= 0:
        return 0.0
    tenths = (2000 * numerator + denominator) // (2 * denominator)
    return tenths / 10


# ---------------------------------------------------------------------------
# Text normalisation (shared by the classifier; ported to docs/engine.js)
# ---------------------------------------------------------------------------

_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def normalize_text(value: Any) -> str:
    """Normalise text for whole-phrase keyword matching.

    1. Non-strings give "".
    2. Unicode NFKD decomposition.
    3. Drop every character whose Unicode general category starts with "M"
       (Mn, Mc, Me: combining marks; JavaScript /\\p{M}/gu).
    4. Lower-case (str.lower(); JavaScript toLowerCase()).
    5. Replace every run of characters outside [a-z0-9] with one space.
    6. Strip leading and trailing spaces.

    "ML-powered" -> "ml powered"; "Résumé_Screening" -> "resume screening".
    """
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFKD", value)
    text = "".join(ch for ch in text if not unicodedata.category(ch).startswith("M"))
    text = text.lower()
    text = _NON_ALNUM.sub(" ", text)
    return text.strip()


# Characters that clean_text() and one_line() replace with a space: C0 and C1
# control characters (including ESC, so no terminal escape sequences), DEL,
# and the Unicode line and paragraph separators.
_UNSAFE_TEXT = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+")


def clean_text(value: str, limit: Optional[int] = None) -> str:
    """Profile text made safe to quote inside one line of a report, a warning
    or a terminal. Ported to docs/engine.js (cleanText); keep them equal.

    1. Every run of control characters (U+0000-U+001F, U+007F-U+009F) and line
       or paragraph separators (U+2028, U+2029) becomes one space, so the text
       cannot start a new Markdown line (a heading, a list) or move the cursor.
    2. Strip the JavaScript trim() whitespace set (JS_WHITESPACE).
    3. With a limit, text longer than `limit` code points keeps its first
       limit - 3 code points followed by "...".
    """
    text = _UNSAFE_TEXT.sub(" ", value).strip(JS_WHITESPACE)
    if limit is not None and len(text) > limit:
        text = text[: max(0, limit - 3)] + "..."
    return text


def phrase_in(text_norm: str, phrase: str) -> bool:
    """True when the normalised phrase occurs in the normalised text as whole words.

    (" " + text + " ") contains (" " + normalize_text(phrase) + " ").
    An empty phrase never matches.
    """
    phrase_norm = normalize_text(phrase)
    if not phrase_norm or not text_norm:
        return False
    return (" " + phrase_norm + " ") in (" " + text_norm + " ")


# ---------------------------------------------------------------------------
# EU AI Act references
# ---------------------------------------------------------------------------

_ANNEX_REF = re.compile(r"^Annex ([IVXLC]+)(?![A-Za-z])")
_ARTICLE_REF = re.compile(r"^(\d+[a-z]?)((?:\([0-9a-z]+\))*)$")


def eu_ref_base(ref: Any) -> Optional[str]:
    """Base article or annex of a reference: "17(1)(m)" -> "17", "4a" -> "4a",
    "Annex IV" -> "Annex IV". None when the reference cannot be parsed."""
    if not isinstance(ref, str):
        return None
    ref = ref.strip()
    match = _ANNEX_REF.match(ref)
    if match:
        return "Annex " + match.group(1)
    match = _ARTICLE_REF.match(ref)
    if match:
        return match.group(1)
    return None


def eu_official_title(eu: Dict[str, Any], base: Optional[str]) -> Optional[str]:
    """Official title of an article or annex from eu_ai_act.yaml, or None."""
    if not base:
        return None
    if base.startswith("Annex "):
        return (eu.get("annexes") or {}).get(base)
    articles = eu.get("articles") or {}
    if base in articles:
        return articles[base]
    return (eu.get("inserted_articles") or {}).get(base)


def short_eu_ref(ref: str) -> str:
    """"17(1)(m)" -> "Art. 17(1)(m)"; "Annex IV" -> "Annex IV"."""
    ref = str(ref).strip()
    return ref if ref.startswith("Annex") else "Art. " + ref


def format_eu_ref(entry: Any) -> str:
    """Display string for an eu_ai_act entry of a control.

    {"ref": "17(1)(m)", "title": "Quality management system", "note": "accountability ..."}
    -> "Art. 17(1)(m) Quality management system (accountability ...)"
    A bare ref string gives "Art. <ref>" (or "Annex ..." unchanged).
    """
    if not isinstance(entry, dict):
        return short_eu_ref(entry)
    text = short_eu_ref(entry.get("ref", ""))
    title = entry.get("title")
    if isinstance(title, str) and title.strip():
        text += " " + title.strip()
    note = entry.get("note")
    if isinstance(note, str) and note.strip():
        text += " (" + note.strip() + ")"
    return text


# ---------------------------------------------------------------------------
# Paths, hashes, timestamps
# ---------------------------------------------------------------------------

def file_sha256(path: Any) -> str:
    """SHA-256 hex digest of a file's bytes."""
    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        raise InputError(f"{path}: cannot read file ({exc.strerror or exc})")
    return hashlib.sha256(data).hexdigest()


def display_path(path: Any) -> Optional[str]:
    """Path relative to the current working directory when it lies below it,
    otherwise the absolute path; always with forward slashes."""
    if path is None:
        return None
    p = Path(path)
    try:
        resolved = p.resolve()
    except OSError:
        return p.as_posix()
    try:
        return resolved.relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return resolved.as_posix()


def utc_now_iso() -> str:
    """Current UTC time as ISO 8601 with seconds and a Z suffix.

    Honours SOURCE_DATE_EPOCH (integer seconds since 1970-01-01T00:00:00Z) so
    that generated reports are reproducible.
    """
    epoch = os.environ.get("SOURCE_DATE_EPOCH", "").strip()
    if epoch:
        try:
            moment = datetime.fromtimestamp(int(epoch), tz=timezone.utc)
        except (ValueError, OverflowError, OSError):
            raise InputError(f"SOURCE_DATE_EPOCH must be an integer number of seconds, got {epoch!r}")
    else:
        moment = datetime.now(timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# Loading files
# ---------------------------------------------------------------------------

def _read_text(path: Path, what: str) -> Tuple[str, str]:
    """Return (text, sha256) of a UTF-8 file; InputError on any problem."""
    if not path.exists():
        raise InputError(f"{path}: {what} not found")
    if path.is_dir():
        raise InputError(f"{path}: {what} is a directory, expected a file")
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise InputError(f"{path}: cannot read {what} ({exc.strerror or exc})")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputError(f"{path}: {what} is not valid UTF-8 (byte {exc.start})")
    return text, hashlib.sha256(data).hexdigest()


def load_yaml_file(path: Any, what: str = "YAML file") -> Tuple[Any, str]:
    """Parse a YAML file. Returns (data, sha256). InputError when the file is
    missing, unreadable or not valid YAML. The shape is not checked."""
    if yaml is None:
        raise InputError("PyYAML is required: pip install -r requirements.txt")
    path = Path(path)
    text, sha = _read_text(path, what)
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" (line {mark.line + 1}, column {mark.column + 1})" if mark is not None else ""
        problem = getattr(exc, "problem", None) or str(exc).splitlines()[0]
        raise InputError(f"{path}: invalid YAML{where}: {problem}")
    return data, sha


def _reference_path(controls_path: Path, filename: str) -> Path:
    candidate = controls_path.parent / filename
    if candidate.exists():
        return candidate
    return CONTROLS_DIR / filename


def load_reference_data(controls_path: Any) -> Tuple[Dict[str, Any], Dict[str, Any], Path, Path]:
    """Load eu_ai_act.yaml and nist_ai_rmf_1_0.yaml from the directory of the
    controls file, falling back to the repository's controls directory."""
    controls_path = Path(controls_path)
    eu_path = _reference_path(controls_path, EU_FILE)
    nist_path = _reference_path(controls_path, NIST_FILE)
    eu, _ = load_yaml_file(eu_path, "EU AI Act reference file")
    nist, _ = load_yaml_file(nist_path, "NIST AI RMF reference file")
    if not isinstance(eu, dict):
        raise InputError(f"{eu_path}: expected a mapping at the top level")
    for key in ("prohibited_practices", "annex_iii_areas", "transparency_triggers"):
        if not isinstance(eu.get(key), list):
            raise InputError(f"{eu_path}: '{key}' must be a list")
    for key in ("obligations", "articles", "regulation", "high_risk_application"):
        if not isinstance(eu.get(key), dict):
            raise InputError(f"{eu_path}: '{key}' must be a mapping")
    if not isinstance(nist, dict) or not isinstance(nist.get("subcategories"), dict):
        raise InputError(f"{nist_path}: expected a mapping with a 'subcategories' mapping")
    return eu, nist, eu_path, nist_path


def _check_control_shape(index: int, control: Any, seen: set, path: Path) -> None:
    label = f"{path}: control #{index + 1}"
    if not isinstance(control, dict):
        raise InputError(f"{label} is not a mapping (run validate for details)")
    cid = control.get("id")
    if not isinstance(cid, str) or not cid.strip():
        raise InputError(f"{label} has no id (run validate for details)")
    label = f"{path}: control {cid}"
    if cid in seen:
        raise InputError(f"{label} is duplicated (run validate for details)")
    seen.add(cid)
    if not isinstance(control.get("evidence"), str) or not control["evidence"].strip():
        raise InputError(f"{label} has no evidence path (run validate for details)")
    if severity_level(control.get("severity")) == 0:
        raise InputError(
            f"{label} has severity {control.get('severity')!r}; expected one of "
            f"{', '.join(SEVERITIES)} (run validate for details)"
        )
    nist = control.get("nist_ai_rmf", [])
    if nist is not None and not (isinstance(nist, list) and all(isinstance(x, str) for x in nist)):
        raise InputError(f"{label}: nist_ai_rmf must be a list of strings (run validate for details)")
    refs = control.get("eu_ai_act", [])
    if refs is not None and not (
        isinstance(refs, list) and all(isinstance(r, dict) and isinstance(r.get("ref"), str) for r in refs)
    ):
        raise InputError(f"{label}: eu_ai_act must be a list of {{ref, title}} mappings (run validate for details)")


def load_catalog(path: Any = None) -> Dict[str, Any]:
    """Load the control catalog and its reference data.

    Returns {"meta", "controls", "eu", "nist", "path", "sha256", "eu_path", "nist_path"}
    where meta is every top-level key except "controls". Raises InputError
    when a file is missing or invalid, or the catalog does not have the shape
    the evaluator needs (use validate for a full report).
    """
    path = Path(path) if path else DEFAULT_CONTROLS
    data, sha = load_yaml_file(path, "controls catalog")
    if not isinstance(data, dict):
        raise InputError(f"{path}: the catalog must be a mapping with a 'controls' list")
    controls = data.get("controls")
    if not isinstance(controls, list):
        raise InputError(f"{path}: the catalog must have a 'controls' list")
    if not controls:
        raise InputError(f"{path}: the 'controls' list is empty")
    seen: set = set()
    for index, control in enumerate(controls):
        _check_control_shape(index, control, seen, path)
    eu, nist, eu_path, nist_path = load_reference_data(path)
    meta = {k: v for k, v in data.items() if k != "controls"}
    return {
        "meta": meta,
        "controls": controls,
        "eu": eu,
        "nist": nist,
        "path": path,
        "sha256": sha,
        "eu_path": eu_path,
        "nist_path": nist_path,
    }


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not allowed in JSON")


def _parse_float(text: str) -> float:
    """float() that rejects numbers too large for a double (1e400 would become
    Infinity, which JSON reports cannot represent)."""
    value = float(text)
    if value in (float("inf"), float("-inf")):
        raise ValueError(f"number {text} is out of range")
    return value


def _parse_int(text: str) -> int:
    """int() that rejects integers too large for a double, as JavaScript's
    JSON.parse would turn them into Infinity (the web app rejects them too)."""
    value = int(text)
    if len(text) > 300:
        try:
            float(value)
        except OverflowError:
            raise ValueError(f"number {text[:20]}... ({len(text)} digits) is out of range")
    return value


_LONE_SURROGATE = re.compile(r"[\ud800-\udfff]")


def json_value_problem(value: Any) -> Optional[str]:
    """Why a parsed JSON value cannot be used as a profile, or None.

    Checked without recursion: nesting deeper than MAX_JSON_DEPTH (the top
    level counts as 1), and strings or keys with an unpaired surrogate escape
    (\\uD800-\\uDFFF), which cannot be written as UTF-8. docs/engine.js
    parseProfile() applies the same checks.
    """
    stack = [(value, 1)]
    while stack:
        node, depth = stack.pop()
        if isinstance(node, str):
            if _LONE_SURROGATE.search(node):
                return "unpaired surrogate escape (\\uD800-\\uDFFF)"
        elif isinstance(node, (dict, list)):
            if depth > MAX_JSON_DEPTH:
                return f"nesting is too deep (more than {MAX_JSON_DEPTH} levels)"
            if isinstance(node, dict):
                for key, item in node.items():
                    if _LONE_SURROGATE.search(key):
                        return "unpaired surrogate escape (\\uD800-\\uDFFF)"
                    stack.append((item, depth + 1))
            else:
                stack.extend((item, depth + 1) for item in node)
    return None


def load_profile_with_hash(path: Any) -> Tuple[Dict[str, Any], str]:
    """Load a system profile (a JSON object). Returns (profile, sha256)."""
    path = Path(path)
    text, sha = _read_text(path, "profile")
    try:
        profile = json.loads(text, parse_constant=_reject_constant, parse_float=_parse_float,
                             parse_int=_parse_int)
    except json.JSONDecodeError as exc:
        raise InputError(f"{path}: invalid JSON (line {exc.lineno}, column {exc.colno}): {exc.msg}")
    except ValueError as exc:
        raise InputError(f"{path}: invalid JSON: {exc}")
    except RecursionError:
        raise InputError(f"{path}: invalid JSON: nesting is too deep (more than {MAX_JSON_DEPTH} levels)")
    problem = json_value_problem(profile)
    if problem:
        raise InputError(f"{path}: invalid JSON: {problem}")
    if not isinstance(profile, dict):
        kind = {list: "an array", str: "a string", bool: "a boolean", type(None): "null"}.get(type(profile), "a number")
        raise InputError(f"{path}: the profile must be a JSON object {{ ... }}, got {kind}")
    return profile, sha


def load_profile(path: Any) -> Dict[str, Any]:
    """Load a system profile; InputError on a missing file, invalid JSON (with
    line and column) or a top level that is not an object."""
    return load_profile_with_hash(path)[0]


# ---------------------------------------------------------------------------
# Profile helpers
# ---------------------------------------------------------------------------

def evidence_key(evidence: str) -> str:
    """"system_profile.logging" -> "logging" (only the leading prefix is removed)."""
    evidence = str(evidence)
    return evidence[len(EVIDENCE_PREFIX):] if evidence.startswith(EVIDENCE_PREFIX) else evidence


def system_name_of(profile: Dict[str, Any]) -> str:
    """system_name coerced with str(); "" when missing or null."""
    value = profile.get("system_name")
    return "" if value is None else str(value)


def system_description_of(profile: Dict[str, Any]) -> str:
    value = profile.get("system_description")
    return value if isinstance(value, str) else ""


def profile_template(controls: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Profile template generated from the catalog: the header fields, then for
    each control its evidence key set to a deep copy of control["template"]
    (None when the control has no template)."""
    template: Dict[str, Any] = {name: "" for name, _ in PROFILE_HEADER_FIELDS}
    for control in controls:
        if not isinstance(control, dict) or not isinstance(control.get("evidence"), str):
            continue
        parts = [p for p in evidence_key(control["evidence"]).split(".") if p]
        if not parts:
            continue
        node = template
        for part in parts[:-1]:
            if not isinstance(node.get(part), dict):
                node[part] = {}
            node = node[part]
        node[parts[-1]] = copy.deepcopy(control.get("template"))
    return template


def eu_baseline(meta: Dict[str, Any]) -> str:
    """"<citation>, reviewed <date>" from controls.yaml frameworks.eu_ai_act."""
    frameworks = meta.get("frameworks") if isinstance(meta.get("frameworks"), dict) else {}
    eu = frameworks.get("eu_ai_act") if isinstance(frameworks.get("eu_ai_act"), dict) else {}
    citation = str(eu.get("citation") or "Regulation (EU) 2024/1689")
    reviewed = eu.get("reviewed")
    return f"{citation}, reviewed {reviewed}" if reviewed else citation


def build_metadata(
    catalog: Dict[str, Any],
    generated_at: str,
    profile: Optional[Dict[str, Any]] = None,
    profile_path: Any = None,
    profile_sha256: Optional[str] = None,
) -> Dict[str, Any]:
    """Provenance block shared by every report."""
    meta = catalog["meta"]
    data: Dict[str, Any] = {
        "tool": TOOL_NAME,
        "tool_version": __version__,
        "generated_at": generated_at,
        "catalog_version": None if meta.get("version") is None else str(meta.get("version")),
        "catalog_last_updated": None if meta.get("last_updated") is None else str(meta.get("last_updated")),
        "eu_ai_act_baseline": eu_baseline(meta),
        "catalog_file": display_path(catalog["path"]),
        "catalog_sha256": catalog["sha256"],
    }
    if profile is not None:
        data["profile_file"] = display_path(profile_path)
        data["profile_sha256"] = profile_sha256
        data["system_name"] = system_name_of(profile)
        data["system_description"] = system_description_of(profile)
    data["disclaimer"] = DISCLAIMER
    return data


def metadata_fields(metadata: Dict[str, Any]) -> List[Tuple[str, str]]:
    """Header lines for table and Markdown reports, from a metadata block."""
    fields: List[Tuple[str, str]] = []
    if "system_name" in metadata:
        fields.append(("System", one_line(metadata.get("system_name")) or "(unnamed)"))
        if metadata.get("system_description"):
            fields.append(("Description", one_line(metadata["system_description"])))
        fields.append(("Profile", f"{metadata.get('profile_file')} (sha256 {str(metadata.get('profile_sha256'))[:12]})"))
    fields.append((
        "Catalog",
        f"{metadata.get('catalog_file')} version {metadata.get('catalog_version') or 'n/a'}, "
        f"updated {metadata.get('catalog_last_updated') or 'n/a'} (sha256 {str(metadata.get('catalog_sha256'))[:12]})",
    ))
    fields.append(("EU AI Act baseline", str(metadata.get("eu_ai_act_baseline"))))
    fields.append(("Generated", f"{metadata.get('generated_at')} by {metadata.get('tool')} {metadata.get('tool_version')}"))
    return fields


# ---------------------------------------------------------------------------
# Streams and output
# ---------------------------------------------------------------------------

def setup_streams() -> None:
    """Never crash on characters the console cannot encode."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def info(message: str, quiet: bool = False) -> None:
    """Informational line on stderr (suppressed by -q)."""
    if not quiet:
        print(message, file=sys.stderr)


def warn(message: str) -> None:
    """Warning on stderr (never suppressed)."""
    print(f"warning: {message}", file=sys.stderr)


def resolve_format(fmt: Optional[str], output: Any, allowed: Sequence[str] = FORMATS) -> str:
    """-f wins; otherwise infer from the -o extension (.json, .md/.markdown,
    anything else -> table); otherwise table."""
    if fmt:
        return fmt
    if output:
        suffix = Path(str(output)).suffix.lower()
        if suffix == ".json" and "json" in allowed:
            return "json"
        if suffix in (".md", ".markdown") and "markdown" in allowed:
            return "markdown"
    return "table"


def write_atomic(path: Any, text: str) -> None:
    """Write UTF-8 text with LF line endings via a temp file in the same
    directory and os.replace(). InputError when the file cannot be written."""
    path = Path(path)
    directory = path.parent if str(path.parent) else Path(".")
    if not directory.is_dir():
        raise InputError(f"{path}: directory {directory} does not exist")
    try:
        mode = path.stat().st_mode & 0o777 if path.exists() else None
    except OSError:
        mode = None
    if mode is None:
        umask = os.umask(0)
        os.umask(umask)
        mode = 0o666 & ~umask
    tmp_name = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", newline="\n", dir=str(directory),
            prefix="." + path.name + ".", suffix=".tmp", delete=False,
        ) as handle:
            tmp_name = handle.name
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, str(path))
        tmp_name = None
    except OSError as exc:
        raise InputError(f"{path}: cannot write file ({exc.strerror or exc})")
    except UnicodeEncodeError as exc:
        raise InputError(f"{path}: cannot write file: the document contains a character that cannot be "
                         f"encoded as UTF-8 ({exc.object[exc.start:exc.end]!r}, an unpaired surrogate)")
    finally:
        if tmp_name and os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _stdout_is_utf8() -> bool:
    encoding = (getattr(sys.stdout, "encoding", None) or "").lower().replace("-", "").replace("_", "")
    return encoding.startswith("utf8")


def ascii_json(text: str) -> str:
    """Escape non-ASCII characters of a JSON document as \\uXXXX sequences.
    Valid because our JSON only has non-ASCII characters inside strings."""
    if text.isascii():
        return text
    return "".join(ch if ord(ch) < 128 else json.dumps(ch)[1:-1] for ch in text)


def emit(document: str, fmt: str, output: Any = None, quiet: bool = False) -> None:
    """Write the document to -o PATH (and say so on stderr) or to stdout."""
    if not document.endswith("\n"):
        document += "\n"
    if output:
        write_atomic(output, document)
        info(f"Wrote {output}", quiet)
        return
    if fmt == "json" and not _stdout_is_utf8():
        document = ascii_json(document)
    sys.stdout.write(document)
    sys.stdout.flush()


def dump_json(data: Any) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


class Outcome:
    """What a command produced: the document, its format, the exit code, and
    the messages for stderr (info lines are suppressed by -q, warnings are not)."""

    def __init__(self, document: str, fmt: str, exit_code: int,
                 messages: Optional[List[str]] = None, warnings: Optional[List[str]] = None):
        self.document = document
        self.format = fmt
        self.exit_code = exit_code
        self.messages = list(messages or [])
        self.warnings = list(warnings or [])


def silence_stdout() -> None:
    """Point file descriptor 1 at the null device after a broken pipe, so that
    later writes and the flush at interpreter exit cannot fail again."""
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        os.close(devnull)
    except (OSError, ValueError, AttributeError):
        pass


def finish(outcome: Outcome, output: Any = None, quiet: bool = False) -> int:
    """Emit an Outcome following the stream rules and return its exit code.

    A reader that stops early (`| head`) closes the pipe: the rest of the
    document is dropped, but the warnings still go to stderr and the exit code
    is still the outcome's own, so a CI gate run with `set -o pipefail` fails
    as it should.
    """
    try:
        emit(outcome.document, outcome.format, output, quiet)
    except BrokenPipeError:
        silence_stdout()
    try:
        for message in outcome.warnings:
            warn(message)
        for message in outcome.messages:
            info(message, quiet)
    except BrokenPipeError:
        pass  # stderr is closed too; the exit code still tells the caller
    return outcome.exit_code


def add_common_output_args(parser: argparse.ArgumentParser, formats: Sequence[str] = FORMATS) -> None:
    """-f/--format, -o/--output and -q/--quiet with the same meaning everywhere."""
    parser.add_argument(
        "-f", "--format", choices=list(formats), default=None,
        help="output format (default: from the -o extension, else table)",
    )
    parser.add_argument(
        "-o", "--output", metavar="PATH",
        help="write the document to PATH instead of stdout (format inferred from .json/.md if -f is not given)",
    )
    parser.add_argument(
        "-q", "--quiet", action="store_true",
        help="suppress informational messages on stderr (warnings and errors still appear)",
    )


def add_version_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--version", action="version", version=f"{TOOL_NAME} {__version__}")


EXIT_CODES_EPILOG = """\
Exit codes:
  0  ran; no blocking gaps (or nothing to gate)
  1  policy failure (blocking gaps; high tier with a failed control mapped to
     Arts. 9-15; catalog validation errors)
  2  usage error
  3  indicative tier is "unacceptable" (possible prohibited practice)
  4  input error (missing or unreadable file, invalid JSON/YAML, wrong shape)
  5  internal error
"""


def run_cli(run: Any, args: argparse.Namespace) -> int:
    """Call run(args) and map exceptions to exit codes 4 and 5."""
    try:
        code = int(run(args))
        sys.stdout.flush()
        return code
    except InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INPUT
    except BrokenPipeError:
        # finish() handles a closed stdout itself; this catches the rest (for
        # example "init -v | head" or a closed stderr). The output did not
        # arrive, so never report success.
        silence_stdout()
        return EXIT_POLICY
    except KeyboardInterrupt:
        print("error: interrupted", file=sys.stderr)
        return 130
    except Exception:  # noqa: BLE001 - report any unexpected failure as an internal error
        traceback.print_exc()
        print("error: internal error (exit code 5); please report this with the traceback above", file=sys.stderr)
        return EXIT_INTERNAL


def standalone_main(description: str, add_arguments: Any, run: Any, argv: Optional[List[str]] = None, epilog: str = "") -> int:
    """Entry point shared by the standalone scripts."""
    setup_streams()
    parser = argparse.ArgumentParser(
        description=description,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(epilog + "\n" if epilog else "") + EXIT_CODES_EPILOG,
    )
    add_version_arg(parser)
    add_arguments(parser)
    args = parser.parse_args(argv)
    return run_cli(run, args)


def combine_exit_codes(codes: Iterable[int]) -> int:
    """Precedence 4 > 3 > 1 > 0 (5 above everything)."""
    order = [EXIT_INTERNAL, EXIT_INPUT, EXIT_UNACCEPTABLE, EXIT_POLICY]
    codes = list(codes)
    for code in order:
        if code in codes:
            return code
    return EXIT_OK


# ---------------------------------------------------------------------------
# Document builder: plain text ("table") or Markdown from the same calls
# ---------------------------------------------------------------------------

def one_line(value: Any) -> str:
    """str(value) with control characters, newlines and line separators
    collapsed to spaces (see _UNSAFE_TEXT), then stripped."""
    if value is None:
        return ""
    return _UNSAFE_TEXT.sub(" ", str(value)).strip()


def truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: max(0, limit - 3)] + "..."


def md_code(text: str) -> str:
    """Inline Markdown code span that survives backticks in the text."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * (longest + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{pad}{text}{pad}{fence}"


class Doc:
    """Collects a report as plain text (fmt "table") or Markdown (fmt "markdown")."""

    def __init__(self, fmt: str):
        self.markdown = fmt == "markdown"
        self.lines: List[str] = []

    def _blank(self) -> None:
        if self.lines and self.lines[-1] != "":
            self.lines.append("")

    def title(self, text: str) -> None:
        self._blank()
        if self.markdown:
            self.lines.append("# " + text)
        else:
            self.lines.append(text.upper())
            self.lines.append("=" * len(text))
        self.lines.append("")

    def heading(self, text: str) -> None:
        self._blank()
        if self.markdown:
            self.lines.append("## " + text)
        else:
            self.lines.append(text)
            self.lines.append("-" * len(text))
        self.lines.append("")

    def subheading(self, text: str) -> None:
        self._blank()
        self.lines.append(("### " + text) if self.markdown else text)
        self.lines.append("")

    def fields(self, pairs: Sequence[Tuple[str, str]]) -> None:
        if not pairs:
            return
        if self.markdown:
            for label, value in pairs:
                self.lines.append(f"- **{label}:** {value}")
        else:
            width = max(len(label) for label, _ in pairs) + 1
            for label, value in pairs:
                self.lines.append(f"{(label + ':').ljust(width)}  {value}")
        self.lines.append("")

    def para(self, text: str) -> None:
        self.lines.append(text)
        self.lines.append("")

    def bullets(self, items: Sequence[str], indent: int = 0) -> None:
        pad = " " * indent
        for item in items:
            self.lines.append(f"{pad}- {one_line(item)}")
        if items:
            self.lines.append("")

    def numbered(self, items: Sequence[str], indent: int = 0) -> None:
        pad = " " * indent
        for number, item in enumerate(items, 1):
            self.lines.append(f"{pad}{number}. {one_line(item)}")
        if items:
            self.lines.append("")

    def line(self, text: str = "") -> None:
        self.lines.append(text)

    def labeled_list(self, label: str, items: Sequence[str], numbered: bool = False) -> None:
        """A label followed by a bulleted (or numbered) list."""
        if not items:
            return
        self._blank()
        if self.markdown:
            self.lines.append(f"**{label}:**")
            self.lines.append("")
        else:
            self.lines.append(f"{label}:")
        for number, item in enumerate(items, 1):
            marker = f"{number}." if numbered else "-"
            item = one_line(item)
            self.lines.append(f"{marker} {item}" if self.markdown else f"  {marker} {item}")
        self.lines.append("")

    def table(self, headers: Sequence[str], rows: Sequence[Sequence[Any]], align_right: Sequence[int] = ()) -> None:
        cells = [[one_line(c) for c in row] for row in rows]
        if self.markdown:
            def esc(value: str) -> str:
                return value.replace("\\", "\\\\").replace("|", "\\|")
            self.lines.append("| " + " | ".join(esc(h) for h in headers) + " |")
            self.lines.append("|" + "|".join(("---:" if i in align_right else "---") for i in range(len(headers))) + "|")
            for row in cells:
                self.lines.append("| " + " | ".join(esc(c) for c in row) + " |")
        else:
            widths = [len(h) for h in headers]
            for row in cells:
                for i, cell in enumerate(row):
                    widths[i] = max(widths[i], len(cell))

            def fmt_row(values: Sequence[str]) -> str:
                parts = []
                for i, value in enumerate(values):
                    parts.append(value.rjust(widths[i]) if i in align_right else value.ljust(widths[i]))
                return "  ".join(parts).rstrip()

            self.lines.append(fmt_row(list(headers)))
            self.lines.append("  ".join("-" * w for w in widths))
            for row in cells:
                self.lines.append(fmt_row(row))
        self.lines.append("")

    def disclaimer(self) -> None:
        self._blank()
        if self.markdown:
            self.lines.append("---")
            self.lines.append("")
            self.lines.append(f"*{DISCLAIMER}*")
        else:
            self.lines.append("-" * 78)
            self.lines.append(DISCLAIMER)
        self.lines.append("")

    def render(self) -> str:
        lines = list(self.lines)
        while lines and lines[-1] == "":
            lines.pop()
        return "\n".join(lines) + "\n"
