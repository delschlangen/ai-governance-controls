#!/usr/bin/env python3
"""
AI Governance Controls - unified command-line interface.

Commands:
    validate    Validate the control catalog against its schema and reference data
    evaluate    Evidence coverage of a system profile (or a directory with --batch)
    classify    Indicative EU AI Act tier (keyword screen plus declared tier)
    report      Evaluation, indicative tier and evidence by article in one document
    init        Write a blank profile template generated from the catalog

validate, evaluate and classify use the same arguments and code as the
standalone scripts (src/validate_controls.py, src/evaluate_profile.py,
src/risk_tier.py), so the two entry points cannot drift apart.

Exit codes (all commands):
    0  ran; no blocking gaps (or nothing to gate)
    1  policy failure: blocking control gaps (evaluate, report, batch); high
       tier with a failed control mapped to Arts. 9-15 (classify, report);
       catalog validation errors (validate)
    2  usage error
    3  indicative tier is "unacceptable" (classify, report, batch)
    4  input error (file missing or unreadable, invalid JSON/YAML, wrong shape,
       init target exists without --force)
    5  internal error
When several apply the precedence is 4 > 3 > 1 > 0.

Examples:
    python src/main.py validate --strict
    python src/main.py evaluate -p my_system.json -f json
    python src/main.py classify -p my_system.json
    python src/main.py report -p my_system.json -o report.md
    python src/main.py init -o my_system.json
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import evaluate_profile  # noqa: E402
import risk_tier  # noqa: E402
import validate_controls  # noqa: E402
from catalog import (  # noqa: E402
    DEFAULT_FAIL_ON, DEFAULT_PROFILE, EXIT_CODES_EPILOG, EXIT_OK, EXIT_POLICY, FAIL_ON_CHOICES,
    PROFILE_HEADER_FIELDS, Doc, InputError, Outcome, add_common_output_args, add_version_arg,
    combine_exit_codes, dump_json, evidence_key, finish, info, load_catalog, load_profile_with_hash,
    metadata_fields, profile_template, resolve_format, run_cli, setup_streams, utc_now_iso,
    write_atomic,
)

DEFAULT_TEMPLATE_NAME = "system_profile_template.json"


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------

def add_report_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-p", "--profile", metavar="PATH",
                        help="system profile JSON (default: src/sample_system_profile.json)")
    parser.add_argument("-c", "--controls", metavar="PATH",
                        help="controls catalog YAML (default: controls/controls.yaml)")
    add_common_output_args(parser)
    parser.add_argument("--fail-on", choices=FAIL_ON_CHOICES, default=DEFAULT_FAIL_ON,
                        help="failed controls at or above this severity are blocking gaps "
                             "(default: high; none disables the gate)")


def build_full_report(catalog: Dict[str, Any], profile: Dict[str, Any], profile_path: Any,
                      profile_sha256: str, generated_at: str, fail_on: str = DEFAULT_FAIL_ON) -> Dict[str, Any]:
    """Evaluation + classification + evidence by article, as a JSON-ready dict."""
    results = evaluate_profile.evaluate_controls(catalog["controls"], profile)
    scores = evaluate_profile.calculate_scores(results, fail_on)
    classification = risk_tier.classify(profile, catalog["eu"], results)
    evaluation = evaluate_profile.build_report(catalog, profile, profile_path, profile_sha256,
                                               results, scores, generated_at)
    return {
        "metadata": evaluation["metadata"],
        "summary": {
            "evidence_coverage": scores["pass_rate"],
            "passed": scores["passed"],
            "total": scores["total"],
            "weighted_score": scores["weighted_score"],
            "fail_on": fail_on,
            "blocking_failures": scores["blocking_failures"],
            "blocking_controls": scores["blocking_controls"],
            "status": scores["status"],
            "status_label": scores["status_label"],
            "indicative_tier": classification["tier"],
            "tier_basis": classification["basis"],
            "recommendation": risk_tier.recommendation(scores, classification, catalog["eu"]),
        },
        "evaluation": {
            "summary": scores,
            "controls": evaluation["controls"],
            "nist_text": evaluation["nist_text"],
        },
        "classification": classification,
    }


def report_exit_code(report: Dict[str, Any]) -> int:
    codes = [risk_tier.classify_exit_code(report["classification"])]
    if report["summary"]["blocking_failures"]:
        codes.append(EXIT_POLICY)
    return combine_exit_codes(codes)


def render_report_text(report: Dict[str, Any], fmt: str) -> str:
    doc = Doc(fmt)
    summary = report["summary"]
    classification = report["classification"]
    doc.title("AI governance self-assessment report")
    doc.fields(metadata_fields(report["metadata"]))
    doc.heading("Summary")
    doc.fields(evaluate_profile.summary_fields(report["evaluation"]["summary"]) + [
        ("Indicative EU AI Act tier", risk_tier.tier_summary(classification)),
        ("Recommendation", summary["recommendation"]),
    ])
    evaluate_profile.render_evaluation_sections(doc, {
        "summary": report["evaluation"]["summary"],
        "controls": report["evaluation"]["controls"],
        "nist_text": report["evaluation"]["nist_text"],
    })
    risk_tier.render_classification_sections(doc, classification)
    doc.disclaimer()
    return doc.render()


def generate_report(args: argparse.Namespace) -> Outcome:
    fmt = resolve_format(args.format, args.output)
    catalog = load_catalog(args.controls)
    profile_path = Path(args.profile) if args.profile else DEFAULT_PROFILE
    profile, sha = load_profile_with_hash(profile_path)
    report = build_full_report(catalog, profile, profile_path, sha, utc_now_iso(), args.fail_on)
    document = dump_json(report) if fmt == "json" else render_report_text(report, fmt)
    messages: List[str] = []
    if report["summary"]["blocking_failures"]:
        messages.append(f"{report['summary']['status_label']} (severity {args.fail_on} or above): "
                        + ", ".join(report["summary"]["blocking_controls"]))
    core = risk_tier.core_article_failures(report["classification"]["article_evidence"])
    if report["classification"]["tier"] == "high" and core:
        messages.append("indicative high-risk system with failed controls mapped to Arts. 9-15: " + ", ".join(core))
    return Outcome(document, fmt, report_exit_code(report), messages,
                   risk_tier.stderr_warnings(report["classification"]))


def run_report(args: argparse.Namespace) -> int:
    return finish(generate_report(args), args.output, args.quiet)


# ---------------------------------------------------------------------------
# init
# ---------------------------------------------------------------------------

def add_init_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-o", "--output", metavar="PATH",
                        help=f"where to write the template (default: ./{DEFAULT_TEMPLATE_NAME})")
    parser.add_argument("-c", "--controls", metavar="PATH",
                        help="controls catalog YAML to generate the template from (default: controls/controls.yaml)")
    parser.add_argument("--force", action="store_true", help="overwrite the output file if it exists")
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="print a field guide generated from the catalog to stdout")
    parser.add_argument("-q", "--quiet", action="store_true",
                        help="suppress informational messages on stderr")


def field_guide(controls: List[Dict[str, Any]]) -> str:
    doc = Doc("table")
    doc.title("System profile field guide")
    doc.para("Generated from the control catalog. A control passes when the value at its key is evidence: "
             "true, a non-empty string or list, any number (even 0), or an object whose first flag among "
             "exists, enabled, conducted, documented is exactly true (an object without those flags must "
             "not be empty). The template's values all fail until you fill them in.")
    doc.heading("Header fields")
    doc.table(["Key", "Meaning"], [[name, meaning] for name, meaning in PROFILE_HEADER_FIELDS])
    doc.heading("Controls")
    for control in controls:
        doc.subheading(f"{control.get('id')} {control.get('title', '')} ({control.get('severity')})")
        doc.fields([
            ("Key", evidence_key(control.get("evidence", ""))),
            ("Requirement", str(control.get("requirement", ""))),
            ("Template", json.dumps(control.get("template"), ensure_ascii=False)),
        ])
    return doc.render()


def run_init(args: argparse.Namespace) -> int:
    catalog = load_catalog(args.controls)
    output = Path(args.output) if args.output else Path(DEFAULT_TEMPLATE_NAME)
    if output.exists() and not args.force:
        raise InputError(f"{output} already exists; use --force to overwrite it or -o to choose another path")
    if output.is_dir():
        raise InputError(f"{output} is a directory")
    template = profile_template(catalog["controls"])
    write_atomic(output, dump_json(template))
    info(f"Wrote profile template {output} ({len(catalog['controls'])} control keys)", args.quiet)
    info("Next steps:", args.quiet)
    info("  1. Describe the system: system_name, system_description, intended_purpose.", args.quiet)
    info("  2. Record risk_tier (unacceptable, high, limited or minimal) and risk_tier_rationale if known.", args.quiet)
    info("  3. Fill in each control key with the evidence you have; set flags to true only where that is the case.",
         args.quiet)
    info(f"  4. Run: python src/main.py report -p {output}", args.quiet)
    if args.verbose:
        sys.stdout.write("\n" + field_guide(catalog["controls"]))
        sys.stdout.flush()
    return EXIT_OK


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="AI Governance Controls: evidence coverage against a 15-control baseline, "
                    "cross-referenced to the EU AI Act and NIST AI RMF 1.0.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Commands:
  validate   validate the control catalog
  evaluate   evidence coverage of a system profile (or --batch DIR)
  classify   indicative EU AI Act tier
  report     evaluation + indicative tier + evidence by article
  init       write a blank profile template generated from the catalog

Examples:
  %(prog)s validate --strict
  %(prog)s evaluate -p my_system.json -f json
  %(prog)s classify -p my_system.json
  %(prog)s report -p my_system.json -o report.md
  %(prog)s init -o my_system.json

""" + EXIT_CODES_EPILOG,
    )
    add_version_arg(parser)
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    def add(name: str, help_text: str, description: str) -> argparse.ArgumentParser:
        return sub.add_parser(name, help=help_text, description=description, epilog=EXIT_CODES_EPILOG,
                              formatter_class=argparse.RawDescriptionHelpFormatter)

    p = add("validate", "validate the control catalog",
            "Validate the control catalog against its schema and reference data.")
    validate_controls.add_arguments(p)
    p.set_defaults(func=validate_controls.run)

    p = add("evaluate", "evidence coverage of a system profile",
            "Evaluate a system profile (or every profile in --batch DIR) against the control catalog.")
    evaluate_profile.add_arguments(p)
    p.set_defaults(func=evaluate_profile.run)

    p = add("classify", "indicative EU AI Act tier",
            "Indicative EU AI Act tier: keyword screen of the profile text plus the declared risk_tier.")
    risk_tier.add_arguments(p)
    p.set_defaults(func=risk_tier.run)

    p = add("report", "evaluation, indicative tier and evidence by article",
            "One document with the evaluation, the indicative EU AI Act tier and, for high tier, "
            "evidence indicators by article.")
    add_report_arguments(p)
    p.set_defaults(func=run_report)

    p = add("init", "write a blank profile template",
            "Write a blank system profile template generated from the control catalog.")
    add_init_arguments(p)
    p.set_defaults(func=run_init)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    setup_streams()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return EXIT_OK
    return run_cli(args.func, args)


if __name__ == "__main__":
    sys.exit(main())
