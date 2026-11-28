"""Catalog validator: schema errors, reference checks, warnings, --strict, exit codes."""

import copy
import json

import pytest
import yaml

from conftest import (
    CONTROLS_YAML, DISCLAIMER, assert_exit, assert_no_traceback, control_by_id, run_tool, write_catalog, write_text,
)

import validate_controls as vc


@pytest.fixture()
def data(raw_catalog):
    return copy.deepcopy(raw_catalog)


def validate(data, eu, cat, strict=False):
    return vc.validate_catalog(data, eu, cat["nist"], strict)


def messages(report, kind="errors"):
    return [f"[{item['control_id']}] {item['message']}" for item in report[kind]]


def has_message(report, control_id, fragment, kind="errors"):
    return any(item["control_id"] == control_id and fragment in item["message"] for item in report[kind])


# ---------------------------------------------------------------------------
# validate_catalog() in-process
# ---------------------------------------------------------------------------

def test_bundled_catalog_is_valid_in_strict_mode(data, eu, cat):
    report = validate(data, eu, cat, strict=True)
    assert report["valid"] is True, messages(report)
    assert report["errors"] == []
    assert report["warnings"] == []
    assert report["controls_count"] == 15
    assert report["severity_distribution"] == {"critical": 0, "high": 9, "medium": 5, "low": 1}


def test_duplicate_ids_are_reported_not_crashed(data, eu, cat):
    data["controls"][1]["id"] = "GOV-01"
    data["controls"][5]["id"] = "GOV-01"
    report = validate(data, eu, cat)
    assert report["valid"] is False
    duplicates = [e for e in report["errors"] if "duplicate control id" in e["message"]]
    assert len(duplicates) == 2
    assert all(e["control_id"] == "GOV-01" for e in duplicates)
    assert "also control #1" in duplicates[0]["message"]


def test_wrong_article_title_shows_official_title(data, eu, cat):
    control_by_id(data, "GOV-01")["eu_ai_act"][0]["title"] = "Quality management"
    report = validate(data, eu, cat)
    assert report["valid"] is False
    assert has_message(report, "GOV-01", 'must be the official title "Quality management system"')
    assert has_message(report, "GOV-01", 'got "Quality management"')


def test_wrong_annex_title(data, eu, cat):
    entry = next(e for e in control_by_id(data, "GOV-11")["eu_ai_act"] if e["ref"] == "Annex IV")
    entry["title"] = "Technical documentation"
    report = validate(data, eu, cat)
    assert has_message(report, "GOV-11", 'official title "Technical documentation referred to in Article 11(1)"')


def test_unknown_article_and_unparseable_ref(data, eu, cat):
    control_by_id(data, "GOV-02")["eu_ai_act"] = [
        {"ref": "999(1)", "title": "Nothing"},
        {"ref": "Article 10", "title": "Data and data governance"},
        {"ref": "Annex XX", "title": "Nothing"},
    ]
    report = validate(data, eu, cat)
    assert has_message(report, "GOV-02", "unknown article or annex '999'")
    assert has_message(report, "GOV-02", "cannot parse ref 'Article 10'")
    assert has_message(report, "GOV-02", "unknown article or annex 'Annex XX'")


def test_inserted_article_is_known(data, eu, cat):
    control_by_id(data, "GOV-13")["eu_ai_act"].append(
        {"ref": "4a", "title": "Processing of special categories of personal data for bias detection and correction"}
    )
    report = validate(data, eu, cat, strict=True)
    assert report["valid"] is True, messages(report)


def test_unknown_nist_subcategory(data, eu, cat):
    control_by_id(data, "GOV-07")["nist_ai_rmf"] = ["MEASURE 2.7", "GOVERN 9.9", "PROTECT 1.1"]
    report = validate(data, eu, cat)
    assert has_message(report, "GOV-07", "unknown NIST AI RMF 1.0 subcategory 'GOVERN 9.9'")
    assert has_message(report, "GOV-07", "unknown NIST AI RMF 1.0 subcategory 'PROTECT 1.1'")


@pytest.mark.parametrize("value", ["GOVERN 1.1", [1, 2], {"id": "GOVERN 1.1"}])
def test_nist_must_be_list_of_strings(data, eu, cat, value):
    control_by_id(data, "GOV-07")["nist_ai_rmf"] = value
    report = validate(data, eu, cat)
    assert has_message(report, "GOV-07", "'nist_ai_rmf' must be a list")


def test_legacy_eu_ai_act_article_field(data, eu, cat):
    control_by_id(data, "GOV-03")["eu_ai_act_article"] = "Article 12"
    report = validate(data, eu, cat)
    assert report["valid"] is False
    assert has_message(report, "GOV-03", "legacy field 'eu_ai_act_article'")
    assert has_message(report, "GOV-03", "convert it to an 'eu_ai_act' list")


@pytest.mark.parametrize("template", [True, "yes", {"exists": True}, {"enabled": True, "x": 1}, ["item"],
                                      {"location": "https://example.com"}, 0])
def test_template_that_passes_is_an_error(data, eu, cat, template):
    control_by_id(data, "GOV-04")["template"] = template
    report = validate(data, eu, cat)
    assert has_message(report, "GOV-04", "template passes on its own")


@pytest.mark.parametrize("template", [False, "", None, [], {}, {"exists": False}, {"exists": "true"}])
def test_template_that_fails_is_fine(data, eu, cat, template):
    control_by_id(data, "GOV-04")["template"] = template
    report = validate(data, eu, cat, strict=True)
    assert report["valid"] is True, messages(report)


def test_eu_ai_act_must_be_list_of_mappings(data, eu, cat):
    control_by_id(data, "GOV-05")["eu_ai_act"] = "73"
    control_by_id(data, "GOV-06")["eu_ai_act"] = ["25(4)", {"ref": "25(4)"}]
    report = validate(data, eu, cat)
    assert has_message(report, "GOV-05", "'eu_ai_act' must be a list of {ref, title} mappings")
    assert has_message(report, "GOV-06", "eu_ai_act entry 1 must be a mapping with string 'ref' and 'title'")
    assert has_message(report, "GOV-06", "eu_ai_act entry 2 must be a mapping with string 'ref' and 'title'")


@pytest.mark.parametrize("field", ["id", "title", "requirement", "evidence", "severity"])
def test_missing_required_field(data, eu, cat, field):
    del control_by_id(data, "GOV-09")[field]
    report = validate(data, eu, cat)
    assert report["valid"] is False
    assert any(f"missing required field '{field}'" in e["message"] for e in report["errors"])


@pytest.mark.parametrize("field", ["title", "requirement", "evidence", "severity"])
def test_empty_required_field(data, eu, cat, field):
    control_by_id(data, "GOV-09")[field] = "   "
    report = validate(data, eu, cat)
    assert has_message(report, "GOV-09", f"required field '{field}' is empty")


def test_unknown_severity_is_an_error(data, eu, cat):
    control_by_id(data, "GOV-10")["severity"] = "urgent"
    report = validate(data, eu, cat)
    assert has_message(report, "GOV-10", "severity 'urgent' is not one of critical, high, medium, low")


def test_upper_case_severity_is_a_warning(data, eu, cat):
    control_by_id(data, "GOV-10")["severity"] = "Critical"
    report = validate(data, eu, cat)
    assert report["valid"] is True
    assert has_message(report, "GOV-10", "should be lower-case; treated as 'critical'", kind="warnings")
    assert report["severity_distribution"]["critical"] == 1
    strict = validate(data, eu, cat, strict=True)
    assert strict["valid"] is False
    assert has_message(strict, "GOV-10", "(strict)")


def test_evidence_must_start_with_prefix(data, eu, cat):
    control_by_id(data, "GOV-01")["evidence"] = "profile.owner"
    control_by_id(data, "GOV-02")["evidence"] = "system_profile.data..inventory"
    report = validate(data, eu, cat)
    assert has_message(report, "GOV-01", "evidence path must start with 'system_profile.'")
    assert has_message(report, "GOV-02", "has an empty key")


@pytest.mark.parametrize("key", ["nist_ai_rmf", "eu_ai_act", "template", "remediation"])
def test_missing_optional_mappings_are_warnings(data, eu, cat, key):
    del control_by_id(data, "GOV-12")[key]
    report = validate(data, eu, cat)
    assert report["valid"] is True, messages(report)
    assert any(w["control_id"] == "GOV-12" for w in report["warnings"])
    strict = validate(data, eu, cat, strict=True)
    assert strict["valid"] is False
    assert strict["warnings"] == []
    assert all(e["message"].endswith("(strict)") for e in strict["errors"])


def test_empty_remediation_steps_is_a_warning(data, eu, cat):
    control_by_id(data, "GOV-12")["remediation"]["steps"] = []
    report = validate(data, eu, cat)
    assert has_message(report, "GOV-12", "missing 'remediation.steps'", kind="warnings")


@pytest.mark.parametrize("document, fragment", [
    ([], "the top level must be a mapping"),
    ("just a string", "the top level must be a mapping"),
    (None, "the top level must be a mapping"),
    ({"version": "1"}, "'controls' is missing or not a list"),
    ({"controls": {"GOV-01": {}}}, "'controls' is missing or not a list"),
    ({"controls": []}, "'controls' is empty"),
])
def test_catalog_shape_errors(eu, cat, document, fragment):
    report = validate(document, eu, cat)
    assert report["valid"] is False
    assert any(fragment in e["message"] for e in report["errors"])


def test_control_not_a_mapping(data, eu, cat):
    data["controls"].insert(2, "GOV-99")
    data["controls"].append(None)
    report = validate(data, eu, cat)
    assert has_message(report, "#3", "control #3 is not a mapping")
    assert has_message(report, "#17", "control #17 is not a mapping")


def test_non_string_id(data, eu, cat):
    data["controls"][0]["id"] = 7
    report = validate(data, eu, cat)
    assert report["valid"] is False
    assert has_message(report, "#1", "field 'id' must be a string")


def test_error_items_are_objects(data, eu, cat):
    control_by_id(data, "GOV-01")["eu_ai_act_article"] = "17"
    report = validate(data, eu, cat)
    for item in report["errors"] + report["warnings"]:
        assert set(item) == {"control_id", "message"}
        assert isinstance(item["control_id"], str)
        assert isinstance(item["message"], str)


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("script, prefix", [("validate", []), ("main", ["validate"])])
def test_cli_bundled_catalog_valid(script, prefix):
    proc = run_tool(script, *prefix, "--strict")
    assert_exit(proc, 0)
    assert "VALID: 15 controls, 0 error(s), 0 warning(s)." in proc.stdout
    assert proc.stderr == ""


def test_cli_reports_several_problems_without_crashing(tmp_path):
    def mutate(data):
        data["controls"][1]["id"] = "GOV-01"                                   # duplicate
        control_by_id(data, "GOV-03")["eu_ai_act"][0]["title"] = "Record keeping"
        control_by_id(data, "GOV-04")["nist_ai_rmf"].append("GOVERN 9.9")
        control_by_id(data, "GOV-05")["eu_ai_act_article"] = "Article 73"
        control_by_id(data, "GOV-06")["template"] = {"exists": True}
    path = write_catalog(tmp_path, mutate)
    for fmt in ("table", "markdown", "json"):
        proc = run_tool("validate", "-c", path, "-f", fmt)
        assert_exit(proc, 1)
        assert_no_traceback(proc)
        assert "catalog validation failed" in proc.stderr
    report = json.loads(run_tool("validate", "-c", path, "-f", "json").stdout)
    assert report["valid"] is False
    text = "\n".join(f"[{e['control_id']}] {e['message']}" for e in report["errors"])
    assert "duplicate control id 'GOV-01'" in text
    assert 'official title "Record-keeping"' in text
    assert "unknown NIST AI RMF 1.0 subcategory 'GOVERN 9.9'" in text
    assert "legacy field 'eu_ai_act_article'" in text
    assert "[GOV-06] template passes on its own" in text
    assert report["metadata"]["tool"] == "ai-governance-controls"


def test_cli_warnings_only_pass_unless_strict(tmp_path):
    path = write_catalog(tmp_path, lambda d: control_by_id(d, "GOV-12").pop("template"))
    proc = run_tool("validate", "-c", path)
    assert_exit(proc, 0)
    assert "1 warning(s)" in proc.stdout
    proc = run_tool("validate", "-c", path, "--strict")
    assert_exit(proc, 1)
    proc = run_tool("main", "validate", "-c", path, "--strict", "-f", "json")
    assert_exit(proc, 1)
    report = json.loads(proc.stdout)
    assert report["strict"] is True
    assert report["warnings"] == []
    assert report["errors"][0]["control_id"] == "GOV-12"


def test_cli_top_level_list_is_a_validation_error_not_a_crash(tmp_path):
    path = write_text(tmp_path / "list.yaml", "- id: GOV-01\n- id: GOV-02\n")
    proc = run_tool("validate", "-c", path, "-f", "json")
    assert_exit(proc, 1)
    report = json.loads(proc.stdout)
    assert report["errors"][0]["message"].startswith("the top level must be a mapping")


@pytest.mark.parametrize("script, prefix", [("validate", []), ("main", ["validate"])])
def test_cli_missing_catalog_is_input_error(tmp_path, script, prefix):
    proc = run_tool(script, *prefix, "-c", tmp_path / "missing.yaml")
    assert_exit(proc, 4)
    assert proc.stdout == ""
    assert "not found" in proc.stderr
    assert_no_traceback(proc)


@pytest.mark.parametrize("script, prefix", [("validate", []), ("main", ["validate"])])
def test_cli_broken_yaml_is_input_error(tmp_path, script, prefix):
    path = write_text(tmp_path / "broken.yaml", "controls:\n  - id: GOV-01\n    title: [unclosed\n")
    proc = run_tool(script, *prefix, "-c", path)
    assert_exit(proc, 4)
    assert proc.stdout == ""
    assert "invalid YAML" in proc.stderr
    assert "line" in proc.stderr
    assert_no_traceback(proc)


def test_main_validate_prints_the_same_report_as_the_standalone_script():
    for fmt in ("table", "markdown", "json"):
        standalone = run_tool("validate", "-f", fmt, epoch=True)
        unified = run_tool("main", "validate", "-f", fmt, epoch=True)
        assert_exit(standalone, 0)
        assert_exit(unified, 0)
        assert standalone.stdout == unified.stdout


def test_validate_json_metadata():
    report = json.loads(run_tool("validate", "-f", "json", epoch=True).stdout)
    meta = report["metadata"]
    assert meta["generated_at"] == "2026-11-28T00:00:00Z"
    assert meta["catalog_file"] == "controls/controls.yaml"
    assert meta["eu_reference_file"] == "controls/eu_ai_act.yaml"
    assert meta["nist_reference_file"] == "controls/nist_ai_rmf_1_0.yaml"
    assert meta["catalog_version"] == yaml.safe_load(CONTROLS_YAML.read_text(encoding="utf-8"))["version"]
    # The provenance fields every report shares, plus the reference files.
    assert list(meta) == ["tool", "tool_version", "generated_at", "catalog_version", "catalog_last_updated",
                          "eu_ai_act_baseline", "catalog_file", "catalog_sha256", "eu_reference_file",
                          "nist_reference_file", "disclaimer"]
    assert meta["catalog_last_updated"] == "2026-11-28"
    assert meta["eu_ai_act_baseline"] == ("Regulation (EU) 2024/1689, as amended by Regulation (EU) 2026/1744, "
                                          "reviewed 2026-11-28")
    assert meta["disclaimer"] == DISCLAIMER


@pytest.mark.parametrize("fmt, ending", [("table", DISCLAIMER), ("markdown", f"*{DISCLAIMER}*")])
def test_validate_text_formats_show_baseline_and_disclaimer(fmt, ending):
    proc = run_tool("validate", "-f", fmt, epoch=True)
    assert_exit(proc, 0)
    assert "EU AI Act baseline" in proc.stdout
    assert "updated 2026-11-28" in proc.stdout
    assert proc.stdout.rstrip().endswith(ending)
