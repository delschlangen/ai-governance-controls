#!/usr/bin/env python3
"""
validate_controls.py

Validates the control catalog (controls/controls.yaml) against its schema and
against the reference data next to it (eu_ai_act.yaml, nist_ai_rmf_1_0.yaml).

Errors (exit 1): the top level is not a mapping; controls missing or not a
list; a control is not a mapping; a required field (id, title, requirement,
evidence, severity) is missing or empty; an unknown severity; a duplicate id;
an evidence path that does not start with "system_profile."; nist_ai_rmf not a
list of strings or an unknown AI RMF 1.0 subcategory; eu_ai_act not a list of
{ref, title} mappings, an unknown article or annex, or a title that differs
from the official title; a template that passes on its own; the legacy
eu_ai_act_article field.

Warnings: a missing nist_ai_rmf, eu_ai_act, remediation.steps or template, and
a severity that is not lower-case. --strict turns warnings into errors.

Usage:
    python src/validate_controls.py [-c CONTROLS] [-f table|markdown|json] [-o PATH] [-q] [--strict]

Exit codes: 0 valid, 1 validation errors, 2 usage error, 4 missing or invalid
YAML file, 5 internal error.
"""

import argparse
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from catalog import (  # noqa: E402
    DEFAULT_CONTROLS, DISCLAIMER, EVIDENCE_PREFIX, EXIT_OK, EXIT_POLICY, SEVERITIES, TOOL_NAME, Doc,
    Outcome, __version__, add_common_output_args, display_path, dump_json, eu_baseline,
    eu_official_title, eu_ref_base, finish, load_reference_data, load_yaml_file, resolve_format,
    standalone_main, utc_now_iso,
)
from evaluate_profile import truthy  # noqa: E402

REQUIRED_FIELDS = ["id", "title", "requirement", "evidence", "severity"]


def _empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ""
    if isinstance(value, (list, dict)):
        return len(value) == 0
    return False


def validate_catalog(data: Any, eu: Dict[str, Any], nist: Dict[str, Any], strict: bool = False) -> Dict[str, Any]:
    """Validate a parsed catalog. Returns {valid, strict, controls_count,
    errors, warnings, severity_distribution}; errors and warnings are lists
    of {control_id, message}."""
    errors: List[Dict[str, str]] = []
    warnings: List[Dict[str, str]] = []

    def error(cid: Any, message: str) -> None:
        errors.append({"control_id": str(cid), "message": message})

    def warning(cid: Any, message: str) -> None:
        warnings.append({"control_id": str(cid), "message": message})

    distribution = {severity: 0 for severity in SEVERITIES}
    controls: List[Any] = []

    if not isinstance(data, dict):
        error("catalog", "the top level must be a mapping with a 'controls' list")
    elif "controls" not in data or not isinstance(data.get("controls"), list):
        error("catalog", "'controls' is missing or not a list")
    else:
        controls = data["controls"]
        if not controls:
            error("catalog", "'controls' is empty")

    subcategories = nist.get("subcategories") or {}
    seen: Dict[str, int] = {}

    for index, control in enumerate(controls):
        if not isinstance(control, dict):
            error(f"#{index + 1}", f"control #{index + 1} is not a mapping")
            continue
        raw_id = control.get("id")
        cid = raw_id.strip() if isinstance(raw_id, str) and raw_id.strip() else f"#{index + 1}"

        for field in REQUIRED_FIELDS:
            if field not in control:
                error(cid, f"missing required field '{field}'")
            elif _empty(control[field]):
                error(cid, f"required field '{field}' is empty")
            elif not isinstance(control[field], str):
                error(cid, f"field '{field}' must be a string")

        if isinstance(raw_id, str) and raw_id.strip():
            if cid in seen:
                error(cid, f"duplicate control id '{cid}' (also control #{seen[cid] + 1})")
            else:
                seen[cid] = index

        severity = control.get("severity")
        if isinstance(severity, str) and severity.strip():
            normalized = severity.strip().lower()
            if normalized not in SEVERITIES:
                error(cid, f"severity '{severity}' is not one of {', '.join(SEVERITIES)}")
            else:
                distribution[normalized] += 1
                if severity != normalized:
                    warning(cid, f"severity '{severity}' should be lower-case; treated as '{normalized}'")

        evidence = control.get("evidence")
        if isinstance(evidence, str) and evidence.strip():
            if not evidence.startswith(EVIDENCE_PREFIX):
                error(cid, f"evidence path must start with '{EVIDENCE_PREFIX}', got '{evidence}'")
            elif not all(part for part in evidence[len(EVIDENCE_PREFIX):].split(".")):
                error(cid, f"evidence path '{evidence}' has an empty key")

        if "eu_ai_act_article" in control:
            error(cid, "legacy field 'eu_ai_act_article' is no longer supported; convert it to an "
                       "'eu_ai_act' list of {ref, title, note} entries")

        if "nist_ai_rmf" not in control:
            warning(cid, "missing 'nist_ai_rmf' mapping")
        else:
            nist_refs = control["nist_ai_rmf"]
            if not isinstance(nist_refs, list) or not all(isinstance(x, str) for x in nist_refs):
                error(cid, "'nist_ai_rmf' must be a list of subcategory IDs such as \"GOVERN 1.1\"")
            else:
                for sid in nist_refs:
                    if sid not in subcategories:
                        error(cid, f"unknown NIST AI RMF 1.0 subcategory '{sid}'")
        if "nist_ai_rmf_note" in control and not isinstance(control["nist_ai_rmf_note"], str):
            error(cid, "'nist_ai_rmf_note' must be a string")

        if "eu_ai_act" not in control:
            warning(cid, "missing 'eu_ai_act' mapping")
        else:
            refs = control["eu_ai_act"]
            if not isinstance(refs, list):
                error(cid, "'eu_ai_act' must be a list of {ref, title} mappings")
            else:
                for position, entry in enumerate(refs, 1):
                    where = f"eu_ai_act entry {position}"
                    if not isinstance(entry, dict) or not isinstance(entry.get("ref"), str) \
                            or not isinstance(entry.get("title"), str):
                        error(cid, f"{where} must be a mapping with string 'ref' and 'title'")
                        continue
                    base = eu_ref_base(entry["ref"])
                    official = eu_official_title(eu, base)
                    if base is None:
                        error(cid, f"{where}: cannot parse ref '{entry['ref']}' (expected e.g. \"17(1)(m)\" or \"Annex IV\")")
                    elif official is None:
                        error(cid, f"{where}: unknown article or annex '{base}' in ref '{entry['ref']}'")
                    elif entry["title"] != official:
                        error(cid, f"{where}: title for '{entry['ref']}' must be the official title "
                                   f"\"{official}\", got \"{entry['title']}\"")
                    if "note" in entry and not isinstance(entry["note"], str):
                        error(cid, f"{where}: 'note' must be a string")

        if "template" not in control:
            warning(cid, "missing 'template' (the value 'main.py init' writes for this evidence key)")
        elif truthy(control["template"]):
            error(cid, "template passes on its own; an untouched template must fail every control")

        remediation = control.get("remediation")
        if remediation is None:
            warning(cid, "missing 'remediation.steps'")
        elif not isinstance(remediation, dict):
            error(cid, "'remediation' must be a mapping with 'steps' and 'typical_evidence'")
        else:
            steps = remediation.get("steps")
            if steps is None:
                warning(cid, "missing 'remediation.steps'")
            elif not isinstance(steps, list) or not all(isinstance(s, str) for s in steps):
                error(cid, "'remediation.steps' must be a list of strings")
            elif not steps:
                warning(cid, "missing 'remediation.steps'")
            typical = remediation.get("typical_evidence")
            if typical is not None and (not isinstance(typical, list) or not all(isinstance(s, str) for s in typical)):
                error(cid, "'remediation.typical_evidence' must be a list of strings")

    if strict and warnings:
        errors.extend({"control_id": w["control_id"], "message": w["message"] + " (strict)"} for w in warnings)
        warnings = []

    return {
        "valid": not errors,
        "strict": bool(strict),
        "controls_count": len(controls),
        "errors": errors,
        "warnings": warnings,
        "severity_distribution": {k: v for k, v in distribution.items()},
    }


def render_text(report: Dict[str, Any], fmt: str) -> str:
    doc = Doc(fmt)
    meta = report["metadata"]
    doc.title("Control catalog validation")
    doc.fields([
        ("Catalog", f"{meta['catalog_file']} version {meta['catalog_version'] or 'n/a'}, "
                    f"updated {meta['catalog_last_updated'] or 'n/a'} (sha256 {str(meta['catalog_sha256'])[:12]})"),
        ("EU AI Act baseline", str(meta["eu_ai_act_baseline"])),
        ("Reference data", f"{meta['eu_reference_file']}, {meta['nist_reference_file']}"),
        ("Mode", "strict (warnings are errors)" if report["strict"] else "default"),
        ("Generated", f"{meta['generated_at']} by {meta['tool']} {meta['tool_version']}"),
    ])
    doc.heading("Result")
    verdict = "VALID" if report["valid"] else "INVALID"
    doc.para(f"{verdict}: {report['controls_count']} controls, {len(report['errors'])} error(s), "
             f"{len(report['warnings'])} warning(s).")
    if report["errors"]:
        doc.labeled_list("Errors", [f"[{e['control_id']}] {e['message']}" for e in report["errors"]])
    if report["warnings"]:
        doc.labeled_list("Warnings", [f"[{w['control_id']}] {w['message']}" for w in report["warnings"]])
    distribution = report["severity_distribution"]
    doc.subheading("Severity distribution")
    doc.table(["Severity", "Controls"], [[s, distribution.get(s, 0)] for s in SEVERITIES], align_right=(1,))
    doc.disclaimer()
    return doc.render()


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """Arguments shared by "main.py validate" and this script."""
    parser.add_argument("-c", "--controls", metavar="PATH",
                        help="controls catalog YAML (default: controls/controls.yaml); "
                             "eu_ai_act.yaml and nist_ai_rmf_1_0.yaml are read from the same directory")
    add_common_output_args(parser)
    parser.add_argument("--strict", action="store_true", help="treat warnings as errors")


def generate(args: argparse.Namespace) -> Outcome:
    fmt = resolve_format(args.format, args.output)
    path = Path(args.controls) if args.controls else DEFAULT_CONTROLS
    data, sha = load_yaml_file(path, "controls catalog")
    eu, nist, eu_path, nist_path = load_reference_data(path)
    result = validate_catalog(data, eu, nist, args.strict)
    meta = data if isinstance(data, dict) else {}
    version = meta.get("version")
    last_updated = meta.get("last_updated")
    report = {
        # The same provenance fields as every other report (catalog.build_metadata),
        # plus the reference files the validator read.
        "metadata": {
            "tool": TOOL_NAME,
            "tool_version": __version__,
            "generated_at": utc_now_iso(),
            "catalog_version": None if version is None else str(version),
            "catalog_last_updated": None if last_updated is None else str(last_updated),
            "eu_ai_act_baseline": eu_baseline(meta),
            "catalog_file": display_path(path),
            "catalog_sha256": sha,
            "eu_reference_file": display_path(eu_path),
            "nist_reference_file": display_path(nist_path),
            "disclaimer": DISCLAIMER,
        },
    }
    report.update(result)
    document = dump_json(report) if fmt == "json" else render_text(report, fmt)
    code = EXIT_OK if result["valid"] else EXIT_POLICY
    messages = [] if result["valid"] else [f"catalog validation failed with {len(result['errors'])} error(s)"]
    return Outcome(document, fmt, code, messages)


def run(args: argparse.Namespace) -> int:
    return finish(generate(args), args.output, args.quiet)


def main(argv: Optional[List[str]] = None) -> int:
    return standalone_main(
        "Validate the AI governance control catalog against its schema and reference data.",
        add_arguments, run, argv,
        epilog="""Examples:
  python src/validate_controls.py
  python src/validate_controls.py --strict
  python src/validate_controls.py -c my_controls.yaml -f json""",
    )


if __name__ == "__main__":
    sys.exit(main())
