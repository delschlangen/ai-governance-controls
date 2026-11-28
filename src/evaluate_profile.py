#!/usr/bin/env python3
"""
evaluate_profile.py

Evaluates a system profile against the control catalog and reports evidence
coverage: which controls have evidence in the profile, a severity-weighted
coverage figure, and the blocking gaps (failed controls at or above the
--fail-on severity, default high).

A control passes when the value at its evidence path is truthy (see truthy()).
That only says the profile states something; nothing is verified.

Usage:
    python src/evaluate_profile.py [-p PROFILE] [-c CONTROLS] [-f table|markdown|json]
                                   [-o PATH] [-q] [--severity LEVEL] [--failed-only]
                                   [--fail-on LEVEL] [--batch DIR]

--severity and --failed-only only filter the rows that are displayed. Scores,
blocking gaps, status and the exit code always use the full catalog.

Exit codes: 0 no blocking gaps, 1 blocking gaps, 2 usage error,
3 (batch only) a profile's indicative tier is "unacceptable", 4 input error,
5 internal error. In batch mode the precedence is 4 > 3 > 1 > 0.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from catalog import (  # noqa: E402
    DEFAULT_FAIL_ON, DEFAULT_PROFILE, EXIT_INPUT, EXIT_OK, EXIT_POLICY, EXIT_UNACCEPTABLE,
    FAIL_ON_CHOICES, JS_WHITESPACE, SEVERITIES, SEVERITY_WEIGHTS, Doc, InputError, Outcome,
    build_metadata, combine_exit_codes, display_path, dump_json, evidence_key, finish,
    format_eu_ref, load_catalog, load_profile_with_hash, md_code, metadata_fields, one_line,
    percent, resolve_format, severity_level, standalone_main, system_name_of, truncate,
    utc_now_iso, add_common_output_args,
)
import risk_tier  # noqa: E402

FLAG_KEYS = ("exists", "enabled", "conducted", "documented")
EVIDENCE_DISPLAY_LIMIT = 200
BATCH_NAME_LIMIT = 30


# ---------------------------------------------------------------------------
# Evaluation (ported to docs/engine.js: truthy, getPath, evaluateControls,
# calculateScores)
# ---------------------------------------------------------------------------

def truthy(val: Any) -> bool:
    """Does the value count as evidence?

    - None -> False; a bool is itself.
    - dict: if any flag key among exists, enabled, conducted, documented is
      present, the FIRST present flag (in that order) decides and must be
      exactly True, so "false", "no", 1, [] and {} all fail. A dict without
      flag keys passes when it is not empty.
    - list: passes when not empty. str: passes when not empty after stripping
      whitespace (the JavaScript trim() whitespace set).
    - int/float -> True. Anything else -> bool(val).
    """
    if val is None:
        return False
    if isinstance(val, bool):
        return val
    if isinstance(val, dict):
        for flag in FLAG_KEYS:
            if flag in val:
                return val[flag] is True
        return len(val) > 0
    if isinstance(val, str):
        return len(val.strip(JS_WHITESPACE)) > 0
    if isinstance(val, list):
        return len(val) > 0
    if isinstance(val, (int, float)):
        return True
    return bool(val)


def get_path(obj: Any, path: str) -> Any:
    """Follow a dot path through nested dicts ("logging.enabled").

    Returns None when a key is missing or an intermediate value is not a dict.
    (JavaScript port: use own properties only.)
    """
    current = obj
    for part in str(path).split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return None
    return current


def _string_list(value: Any) -> List[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if isinstance(item, (str, int, float)) and not isinstance(item, bool)]


def evaluate_controls(controls: Sequence[Dict[str, Any]], profile: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Evaluate every control (no filtering) against the profile.

    For each control: severity = lower-cased severity; weight =
    SEVERITY_WEIGHTS[severity] (1 for an unknown severity); evidence_path =
    the evidence string without its leading "system_profile."; evidence_value =
    get_path(profile, evidence_path); passed = truthy(evidence_value).
    """
    results = []
    for control in controls:
        severity = str(control.get("severity", "")).strip().lower()
        evidence = str(control.get("evidence", ""))
        path = evidence_key(evidence)
        value = get_path(profile, path)
        refs = []
        for entry in control.get("eu_ai_act") or []:
            if isinstance(entry, dict) and isinstance(entry.get("ref"), str):
                note = entry.get("note")
                refs.append({
                    "ref": entry["ref"],
                    "title": entry.get("title"),
                    "note": note if isinstance(note, str) and note.strip() else None,
                    "display": format_eu_ref(entry),
                })
        remediation = control.get("remediation") if isinstance(control.get("remediation"), dict) else {}
        note = control.get("nist_ai_rmf_note")
        results.append({
            "id": control.get("id"),
            "title": control.get("title", ""),
            "requirement": control.get("requirement", ""),
            "severity": severity,
            "weight": SEVERITY_WEIGHTS.get(severity, 1),
            "passed": truthy(value),
            "evidence": evidence,
            "evidence_path": path,
            "evidence_value": value,
            "nist_ai_rmf": _string_list(control.get("nist_ai_rmf")),
            "nist_ai_rmf_note": note if isinstance(note, str) and note.strip() else None,
            "eu_ai_act": refs,
            "remediation": {
                "steps": _string_list(remediation.get("steps")),
                "typical_evidence": _string_list(remediation.get("typical_evidence")),
            },
        })
    return results


def status_label(blocking: int) -> str:
    return "No blocking gaps" if blocking == 0 else f"{blocking} blocking gap(s)"


def is_blocking(result: Dict[str, Any], fail_on: str) -> bool:
    level = severity_level(fail_on)
    return bool(level) and not result["passed"] and severity_level(result["severity"]) >= level


def calculate_scores(results: Sequence[Dict[str, Any]], fail_on: str = DEFAULT_FAIL_ON) -> Dict[str, Any]:
    """Scores over all results (callers must pass the full catalog's results).

    pass_rate = passed/total, weighted_score = earned weight/total weight, both
    percentages rounded half up to one decimal (catalog.percent). A blocking
    failure is a failed control whose severity is at or above fail_on
    ("none" disables the gate).
    """
    if fail_on not in FAIL_ON_CHOICES:
        raise ValueError(f"fail_on must be one of {', '.join(FAIL_ON_CHOICES)}, got {fail_on!r}")
    total = len(results)
    passed = sum(1 for r in results if r["passed"])
    total_weight = sum(r["weight"] for r in results)
    earned_weight = sum(r["weight"] for r in results if r["passed"])
    by_severity: Dict[str, Dict[str, int]] = {}
    for severity in SEVERITIES:
        rows = [r for r in results if r["severity"] == severity]
        if rows:
            ok = sum(1 for r in rows if r["passed"])
            by_severity[severity] = {"total": len(rows), "passed": ok, "failed": len(rows) - ok}
    blocking = [r["id"] for r in results if is_blocking(r, fail_on)]
    return {
        "total": total,
        "passed": passed,
        "failed": total - passed,
        "pass_rate": percent(passed, total),
        "weighted_score": percent(earned_weight, total_weight),
        "by_severity": by_severity,
        "fail_on": fail_on,
        "blocking_failures": len(blocking),
        "blocking_controls": blocking,
        "failed_controls": [r["id"] for r in results if not r["passed"]],
        "status": "blocking_gaps" if blocking else "no_blocking_gaps",
        "status_label": status_label(len(blocking)),
    }


def select_rows(results: Sequence[Dict[str, Any]], min_severity: Optional[str] = None,
                failed_only: bool = False) -> List[Dict[str, Any]]:
    """Display filter only: never use the output for scoring."""
    level = severity_level(min_severity) if min_severity else 0
    rows = []
    for r in results:
        if level and severity_level(r["severity"]) < level:
            continue
        if failed_only and r["passed"]:
            continue
        rows.append(r)
    return rows


def filter_description(min_severity: Optional[str], failed_only: bool) -> str:
    parts = []
    if min_severity:
        parts.append(f"severity {min_severity} or above")
    if failed_only:
        parts.append("failed only")
    return ", ".join(parts)


# ---------------------------------------------------------------------------
# Report building and rendering
# ---------------------------------------------------------------------------

def control_json(result: Dict[str, Any], fail_on: str) -> Dict[str, Any]:
    return {
        "id": result["id"],
        "title": result["title"],
        "requirement": result["requirement"],
        "severity": result["severity"],
        "weight": result["weight"],
        "passed": result["passed"],
        "blocking": is_blocking(result, fail_on),
        "evidence": result["evidence"],
        "evidence_path": result["evidence_path"],
        "evidence_value": result["evidence_value"],
        "nist_ai_rmf": result["nist_ai_rmf"],
        "nist_ai_rmf_note": result["nist_ai_rmf_note"],
        "eu_ai_act": result["eu_ai_act"],
        "remediation": result["remediation"],
    }


def build_report(catalog: Dict[str, Any], profile: Dict[str, Any], profile_path: Any,
                 profile_sha256: str, results: List[Dict[str, Any]], scores: Dict[str, Any],
                 generated_at: str, min_severity: Optional[str] = None,
                 failed_only: bool = False) -> Dict[str, Any]:
    """The evaluation report as a JSON-ready dict; table and Markdown render it."""
    shown = select_rows(results, min_severity, failed_only)
    return {
        "metadata": build_metadata(catalog, generated_at, profile, profile_path, profile_sha256),
        "summary": scores,
        "filters": {"severity": min_severity, "failed_only": bool(failed_only)},
        "shown": [r["id"] for r in shown],
        "controls": [control_json(r, scores["fail_on"]) for r in results],
        "nist_text": {
            sid: catalog["nist"]["subcategories"].get(sid)
            for r in results for sid in r["nist_ai_rmf"]
            if sid in catalog["nist"]["subcategories"]
        },
    }


def evidence_display(value: Any, markdown: bool) -> str:
    if value is None:
        return "missing or null"
    text = truncate(json.dumps(value, ensure_ascii=False), EVIDENCE_DISPLAY_LIMIT)
    return md_code(text) if markdown else text


def gate_text(summary: Dict[str, Any]) -> str:
    if summary["fail_on"] == "none":
        return f"{summary['status_label']} (gate disabled with --fail-on none)"
    return f"{summary['status_label']} (gate: failed controls of severity {summary['fail_on']} or above)"


def summary_fields(summary: Dict[str, Any]) -> List[Any]:
    return [
        ("Evidence coverage",
         f"{summary['passed']} of {summary['total']} controls have evidence ({summary['pass_rate']}%)"),
        ("Severity-weighted coverage",
         f"{summary['weighted_score']}% (weights: critical 4, high 3, medium 2, low 1)"),
        ("Blocking gaps", gate_text(summary)),
    ]


def render_evaluation_sections(doc: Doc, report: Dict[str, Any], show_filter: bool = True) -> None:
    """By-severity table, controls table and failed-control details."""
    summary = report["summary"]
    controls = report["controls"]
    shown_ids = report.get("shown", [c["id"] for c in controls])
    shown = [c for c in controls if c["id"] in set(shown_ids)]
    filters = report.get("filters") or {}
    nist_text = report.get("nist_text") or {}

    doc.subheading("By severity")
    doc.table(
        ["Severity", "Controls", "With evidence", "Gaps"],
        [[sev, s["total"], s["passed"], s["failed"]] for sev, s in summary["by_severity"].items()],
        align_right=(1, 2, 3),
    )

    doc.heading("Controls")
    description = filter_description(filters.get("severity"), filters.get("failed_only", False))
    if show_filter and description:
        doc.para(f"Showing {len(shown)} of {len(controls)} controls (filter: {description}). "
                 "Scores and blocking gaps always cover the full catalog.")
    if not shown:
        doc.para("No controls match the filter.")
    else:
        rows = []
        for c in shown:
            result = "PASS" if c["passed"] else ("FAIL (blocking)" if c["blocking"] else "FAIL")
            rows.append([c["id"], c["title"], c["severity"], result])
        doc.table(["ID", "Control", "Severity", "Result"], rows)

    doc.heading("Gaps and remediation")
    failed_shown = [c for c in shown if not c["passed"]]
    if summary["total"] > 0 and summary["failed"] == 0:
        doc.para("All controls have evidence.")
        return
    if not failed_shown:
        doc.para(f"No failed controls match the filter ({summary['failed']} failed in total).")
        return
    for c in failed_shown:
        doc.subheading(f"{c['id']} {c['title']}")
        doc.fields([
            ("Severity", f"{c['severity']} ({'blocking' if c['blocking'] else 'not blocking'})"),
            ("Requirement", one_line(c["requirement"])),
            ("Evidence", f"{c['evidence']} = {evidence_display(c['evidence_value'], doc.markdown)}"),
        ])
        doc.labeled_list("NIST AI RMF 1.0", [
            f"{sid}: {nist_text[sid]}" if sid in nist_text else sid for sid in c["nist_ai_rmf"]
        ] + ([f"Note: {c['nist_ai_rmf_note']}"] if c["nist_ai_rmf_note"] else []))
        doc.labeled_list("EU AI Act", [ref["display"] for ref in c["eu_ai_act"]])
        doc.labeled_list("Remediation steps", c["remediation"]["steps"], numbered=True)
        doc.labeled_list("Typical evidence", c["remediation"]["typical_evidence"])


def render_text(report: Dict[str, Any], fmt: str) -> str:
    doc = Doc(fmt)
    doc.title("AI governance control evaluation")
    doc.fields(metadata_fields(report["metadata"]))
    doc.heading("Summary")
    doc.fields(summary_fields(report["summary"]))
    render_evaluation_sections(doc, report)
    doc.disclaimer()
    return doc.render()


def render_table(report: Dict[str, Any]) -> str:
    return render_text(report, "table")


def render_markdown(report: Dict[str, Any]) -> str:
    return render_text(report, "markdown")


def render_json(report: Dict[str, Any]) -> str:
    return dump_json(report)


def render(report: Dict[str, Any], fmt: str) -> str:
    if fmt == "json":
        return render_json(report)
    return render_text(report, fmt)


# ---------------------------------------------------------------------------
# Batch mode
# ---------------------------------------------------------------------------

def evaluate_batch(batch_dir: Any, catalog: Dict[str, Any], fail_on: str = DEFAULT_FAIL_ON,
                   generated_at: Optional[str] = None) -> Dict[str, Any]:
    """Evaluate and classify every *.json profile in a directory (sorted by name).

    A file that cannot be loaded becomes an error row {profile, error}, listed
    both in batch_results and in errors; it is never dropped.
    """
    batch_dir = Path(batch_dir)
    if not batch_dir.is_dir():
        raise InputError(f"{batch_dir}: batch directory not found")
    generated_at = generated_at or utc_now_iso()
    rows: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    files = sorted(batch_dir.glob("*.json"))
    for path in files:
        try:
            profile, sha = load_profile_with_hash(path)
        except InputError as exc:
            row = {"profile": path.name, "error": str(exc)}
            rows.append(row)
            errors.append(row)
            continue
        results = evaluate_controls(catalog["controls"], profile)
        scores = calculate_scores(results, fail_on)
        classification = risk_tier.classify(profile, catalog["eu"])
        rows.append({
            "profile": path.name,
            "profile_sha256": sha,
            "system_name": system_name_of(profile),
            "pass_rate": scores["pass_rate"],
            "weighted_score": scores["weighted_score"],
            "passed": scores["passed"],
            "failed": scores["failed"],
            "total": scores["total"],
            "blocking_failures": scores["blocking_failures"],
            "failed_controls": scores["failed_controls"],
            "blocking_controls": scores["blocking_controls"],
            "status": scores["status"],
            "risk_tier": classification["tier"],
            "tier_basis": classification["basis"],
        })
    metadata = build_metadata(catalog, generated_at)
    disclaimer = metadata.pop("disclaimer")
    metadata.update({
        "batch_dir": display_path(batch_dir),
        "fail_on": fail_on,
        "profiles_found": len(files),
        "profiles_evaluated": len(files) - len(errors),
        "profiles_with_errors": len(errors),
    })
    metadata["disclaimer"] = disclaimer
    return {"metadata": metadata, "batch_results": rows, "errors": errors}


def batch_exit_code(report: Dict[str, Any]) -> int:
    codes = []
    if report["errors"]:
        codes.append(EXIT_INPUT)
    for row in report["batch_results"]:
        if row.get("risk_tier") == "unacceptable":
            codes.append(EXIT_UNACCEPTABLE)
        if row.get("blocking_failures"):
            codes.append(EXIT_POLICY)
    return combine_exit_codes(codes)


def render_batch_text(report: Dict[str, Any], fmt: str) -> str:
    doc = Doc(fmt)
    meta = report["metadata"]
    doc.title("AI governance batch evaluation")
    doc.fields([
        ("Directory", str(meta["batch_dir"])),
        ("Profiles", f"{meta['profiles_found']} found, {meta['profiles_evaluated']} evaluated, "
                     f"{meta['profiles_with_errors']} could not be read"),
    ] + metadata_fields(meta) + [
        ("Gate", "disabled (--fail-on none)" if meta["fail_on"] == "none"
         else f"failed controls of severity {meta['fail_on']} or above"),
    ])
    doc.heading("Results")
    if not report["batch_results"]:
        doc.para("No JSON profiles found.")
    else:
        rows = []
        for row in report["batch_results"]:
            if "error" in row:
                rows.append([row["profile"], "ERROR: could not be read", "", "", "", ""])
                continue
            name = one_line(row["system_name"]) or "(unnamed)"
            blocking = str(row["blocking_failures"])
            if row["blocking_controls"]:
                blocking += f" ({', '.join(row['blocking_controls'])})"
            if not doc.markdown:
                name = truncate(name, BATCH_NAME_LIMIT)
                blocking = truncate(blocking, BATCH_NAME_LIMIT)
            rows.append([
                row["profile"], name,
                f"{row['passed']}/{row['total']} ({row['pass_rate']}%)",
                f"{row['weighted_score']}%",
                blocking,
                f"{row['risk_tier']} ({'declared' if row['tier_basis'] == 'declared' else 'keyword screen'})",
            ])
        doc.table(["Profile", "System", "Evidence coverage", "Weighted", "Blocking gaps", "Indicative tier"], rows)
    if report["errors"]:
        doc.heading("Errors")
        doc.bullets([one_line(row["error"]) for row in report["errors"]])
    doc.disclaimer()
    return doc.render()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def add_arguments(parser: argparse.ArgumentParser) -> None:
    """Arguments shared by "main.py evaluate" and this script."""
    source = parser.add_mutually_exclusive_group()
    source.add_argument("-p", "--profile", metavar="PATH",
                        help="system profile JSON (default: src/sample_system_profile.json)")
    source.add_argument("--batch", metavar="DIR",
                        help="evaluate every *.json profile in DIR and print a summary")
    parser.add_argument("-c", "--controls", metavar="PATH",
                        help="controls catalog YAML (default: controls/controls.yaml)")
    add_common_output_args(parser)
    parser.add_argument("--severity", choices=SEVERITIES,
                        help="display only controls of this severity or above (does not change scores)")
    parser.add_argument("--failed-only", action="store_true",
                        help="display only failed controls (does not change scores)")
    parser.add_argument("--fail-on", choices=FAIL_ON_CHOICES, default=DEFAULT_FAIL_ON,
                        help="failed controls at or above this severity are blocking gaps and give exit code 1 "
                             "(default: high; none disables the gate)")


def generate(args: argparse.Namespace) -> Outcome:
    """Build the document for the given arguments without writing it."""
    fmt = resolve_format(args.format, args.output)
    catalog = load_catalog(args.controls)
    generated_at = utc_now_iso()
    messages: List[str] = []

    if args.batch:
        report = evaluate_batch(args.batch, catalog, args.fail_on, generated_at)
        document = render_json(report) if fmt == "json" else render_batch_text(report, fmt)
        code = batch_exit_code(report)
        warnings = [row["error"] for row in report["errors"]]
        if not report["batch_results"]:
            warnings.append(f"no JSON profiles found in {args.batch}")
        if args.severity or args.failed_only:
            messages.append("note: --severity and --failed-only do not change batch results")
        flagged = [r["profile"] for r in report["batch_results"] if r.get("risk_tier") == "unacceptable"]
        if flagged:
            warnings.append("possible prohibited practice (indicative tier unacceptable): " + ", ".join(flagged))
        return Outcome(document, fmt, code, messages, warnings)

    profile_path = Path(args.profile) if args.profile else DEFAULT_PROFILE
    profile, sha = load_profile_with_hash(profile_path)
    results = evaluate_controls(catalog["controls"], profile)
    scores = calculate_scores(results, args.fail_on)
    report = build_report(catalog, profile, profile_path, sha, results, scores, generated_at,
                          args.severity, args.failed_only)
    document = render(report, fmt)
    if scores["blocking_failures"]:
        messages.append(f"{scores['status_label']} (severity {args.fail_on} or above): "
                        + ", ".join(scores["blocking_controls"]))
        code = EXIT_POLICY
    else:
        code = EXIT_OK
    return Outcome(document, fmt, code, messages)


def run(args: argparse.Namespace) -> int:
    return finish(generate(args), args.output, args.quiet)


def main(argv: Optional[List[str]] = None) -> int:
    return standalone_main(
        "Evaluate an AI system profile against the governance control catalog.",
        add_arguments, run, argv,
        epilog="""Examples:
  python src/evaluate_profile.py
  python src/evaluate_profile.py -p my_system.json -f json
  python src/evaluate_profile.py -p my_system.json -o report.md
  python src/evaluate_profile.py --severity high --failed-only
  python src/evaluate_profile.py --batch examples/profiles -f json -o batch.json""",
    )


if __name__ == "__main__":
    sys.exit(main())
