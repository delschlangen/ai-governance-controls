"""Evaluation rules: truthy, get_path, scores, blocking gaps, filters, rendering."""

import copy

import pytest

from conftest import (
    CV_SCREENING, DISCLAIMER, FIXED_TIMESTAMP, SAMPLE_PROFILE, SUPPORT_CHATBOT, assert_clean_output,
    fixture_path, load_fixture, load_json, write_json,
)

import catalog as catalog_module
import evaluate_profile as ev
from catalog import FAIL_ON_CHOICES, SEVERITIES, SEVERITY_WEIGHTS, load_profile_with_hash, percent


# ---------------------------------------------------------------------------
# truthy()
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    (None, False),
    (True, True),
    (False, False),
    # flag objects: the first present flag must be exactly True
    ({"exists": True}, True),
    ({"exists": False}, False),
    ({"exists": "false"}, False),
    ({"exists": "true"}, False),
    ({"exists": "no"}, False),
    ({"exists": "yes"}, False),
    ({"exists": []}, False),
    ({"exists": [1]}, False),
    ({"exists": {}}, False),
    ({"exists": 1}, False),
    ({"exists": 0}, False),
    ({"exists": None}, False),
    ({"enabled": True}, True),
    ({"enabled": 1}, False),
    ({"conducted": True}, True),
    ({"conducted": "no"}, False),
    ({"documented": True}, True),
    ({"documented": 0}, False),
    ({"exists": True, "other": False}, True),
    # objects without flags pass when not empty
    ({"approver_role": "board"}, True),
    ({"sample_rate": 0}, True),
    ({}, False),
    # lists and strings
    ([], False),
    ([0], True),
    ([None], True),
    ("", False),
    ("   ", False),
    ("\t\n", False),
    (" ", False),
    ("﻿", False),
    ("x", True),
    ("false", True),
    # numbers pass (unchanged behaviour)
    (0, True),
    (0.0, True),
    (180, True),
    (-1, True),
])
def test_truthy(value, expected):
    assert ev.truthy(value) is expected


@pytest.mark.parametrize("value, expected", [
    # order is exists, enabled, conducted, documented - not the order of the keys in the object
    ({"exists": False, "enabled": True}, False),
    ({"enabled": True, "exists": False}, False),
    ({"enabled": False, "exists": True}, True),
    ({"documented": False, "conducted": True}, True),
    ({"conducted": True, "documented": False}, True),
    ({"documented": True, "enabled": "true"}, False),
    ({"human_review": True, "documented": False}, False),
])
def test_truthy_first_present_flag_decides(value, expected):
    assert ev.truthy(value) is expected


# ---------------------------------------------------------------------------
# get_path()
# ---------------------------------------------------------------------------

def test_get_path_follows_nested_keys():
    profile = {"logging": {"enabled": True, "nested": {"deep": [1]}}}
    assert ev.get_path(profile, "logging") == {"enabled": True, "nested": {"deep": [1]}}
    assert ev.get_path(profile, "logging.enabled") is True
    assert ev.get_path(profile, "logging.nested.deep") == [1]


@pytest.mark.parametrize("profile, path", [
    ({}, "logging"),
    ({"logging": None}, "logging.enabled"),
    ({"logging": "on"}, "logging.enabled"),
    ({"logging": ["enabled"]}, "logging.enabled"),
    ({"logging": 5}, "logging.enabled"),
    ({"logging": {"enabled": True}}, "logging.missing"),
    ({"logging": {"enabled": True}}, "logging.enabled.deeper"),
])
def test_get_path_missing_or_non_dict_returns_none(profile, path):
    assert ev.get_path(profile, path) is None


def test_get_path_on_non_dict_root():
    assert ev.get_path(None, "a") is None
    assert ev.get_path([], "a") is None


# ---------------------------------------------------------------------------
# evaluate_controls()
# ---------------------------------------------------------------------------

def test_evaluate_controls_covers_every_control(controls):
    results = ev.evaluate_controls(controls, {})
    assert [r["id"] for r in results] == [c["id"] for c in controls]
    assert len(results) == 15
    for result, control in zip(results, controls):
        assert result["passed"] is False
        assert result["evidence"] == control["evidence"]
        assert result["evidence_path"] == control["evidence"][len("system_profile."):]
        assert result["evidence_value"] is None
        assert result["severity"] in SEVERITIES
        assert result["weight"] == SEVERITY_WEIGHTS[result["severity"]]
        assert all(ref["display"].startswith(("Art. ", "Annex ")) for ref in result["eu_ai_act"])


def test_evaluate_controls_does_not_mutate_profile(controls):
    profile = load_fixture("mixed_values.json")
    before = copy.deepcopy(profile)
    ev.evaluate_controls(controls, profile)
    assert profile == before


def test_strict_flag_profile_fails_every_control(controls):
    results = ev.evaluate_controls(controls, load_fixture("strict_flags.json"))
    assert [r["id"] for r in results if r["passed"]] == []


def test_mixed_values_profile(controls):
    results = ev.evaluate_controls(controls, load_fixture("mixed_values.json"))
    failed = [r["id"] for r in results if not r["passed"]]
    assert failed == ["GOV-08", "GOV-11", "GOV-14"]


def test_untouched_template_fails_every_control(controls, template):
    results = ev.evaluate_controls(controls, template)
    scores = ev.calculate_scores(results)
    assert scores["passed"] == 0
    assert scores["total"] == 15
    assert scores["pass_rate"] == 0.0
    assert scores["weighted_score"] == 0.0


def test_template_with_every_flag_set_to_string_true_still_fails(controls, template):
    """A user who types "true" in quotes gets no credit."""
    profile = copy.deepcopy(template)
    for key, value in profile.items():
        if isinstance(value, dict):
            for flag in ev.FLAG_KEYS:
                if flag in value:
                    value[flag] = "true"
    results = ev.evaluate_controls(controls, profile)
    flagged = [r for r in results if isinstance(r["evidence_value"], dict)
               and any(f in r["evidence_value"] for f in ev.FLAG_KEYS)]
    assert flagged, "the template should contain flag objects"
    assert not any(r["passed"] for r in flagged)


# ---------------------------------------------------------------------------
# percent() and calculate_scores()
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("n, d, expected", [
    (0, 0, 0.0),
    (0, 15, 0.0),
    (15, 15, 100.0),
    (14, 15, 93.3),
    (36, 38, 94.7),
    (1, 3, 33.3),
    (2, 3, 66.7),
    (1, 8, 12.5),
    (1, 16, 6.3),   # 6.25 rounds half up
    (1, 80, 1.3),   # 1.25 rounds half up
    (1, 40, 2.5),
    (12, 15, 80.0),
])
def test_percent_rounds_half_up(n, d, expected):
    assert percent(n, d) == expected


def test_sample_scores(controls):
    profile = load_json(SAMPLE_PROFILE)
    scores = ev.calculate_scores(ev.evaluate_controls(controls, profile))
    assert scores["total"] == 15
    assert scores["passed"] == 14
    assert scores["failed"] == 1
    assert scores["pass_rate"] == 93.3
    assert scores["weighted_score"] == 94.7
    assert scores["failed_controls"] == ["GOV-06"]
    assert scores["blocking_failures"] == 0
    assert scores["blocking_controls"] == []
    assert scores["status"] == "no_blocking_gaps"
    assert scores["status_label"] == "No blocking gaps"
    assert scores["fail_on"] == "high"


def test_sample_profile_data_changes():
    profile = load_json(SAMPLE_PROFILE)
    assert profile["risk_tier"] == "minimal"
    assert profile["risk_tier_rationale"].startswith("Routes and prioritises customer-support tickets")
    assert profile["logging"]["retention_days"] == 180


@pytest.mark.parametrize("fail_on, blocking", [
    ("critical", []),
    ("high", ["GOV-13"]),
    ("medium", ["GOV-06", "GOV-13", "GOV-15"]),
    ("low", ["GOV-06", "GOV-13", "GOV-15"]),
    ("none", []),
])
def test_blocking_failures_by_fail_on(controls, fail_on, blocking):
    results = ev.evaluate_controls(controls, load_json(CV_SCREENING))
    scores = ev.calculate_scores(results, fail_on)
    assert scores["blocking_controls"] == blocking
    assert scores["blocking_failures"] == len(blocking)
    assert scores["status"] == ("blocking_gaps" if blocking else "no_blocking_gaps")
    expected_label = "No blocking gaps" if not blocking else f"{len(blocking)} blocking gap(s)"
    assert scores["status_label"] == expected_label
    # failed_controls never depends on the gate
    assert scores["failed_controls"] == ["GOV-06", "GOV-13", "GOV-15"]


def _result(cid, severity, passed):
    return {"id": cid, "severity": severity, "weight": SEVERITY_WEIGHTS[severity], "passed": passed}


def test_scores_count_all_four_severities():
    results = [
        _result("C1", "critical", False),
        _result("C2", "critical", True),
        _result("H1", "high", True),
        _result("M1", "medium", False),
        _result("L1", "low", False),
        _result("L2", "low", True),
    ]
    scores = ev.calculate_scores(results)
    assert scores["by_severity"] == {
        "critical": {"total": 2, "passed": 1, "failed": 1},
        "high": {"total": 1, "passed": 1, "failed": 0},
        "medium": {"total": 1, "passed": 0, "failed": 1},
        "low": {"total": 2, "passed": 1, "failed": 1},
    }
    assert list(scores["by_severity"]) == ["critical", "high", "medium", "low"]
    # earned 4 + 3 + 1 = 8 of 4 + 4 + 3 + 2 + 1 + 1 = 15
    assert scores["weighted_score"] == percent(8, 15) == 53.3
    assert scores["pass_rate"] == 50.0
    # critical always counts at the default gate
    assert scores["blocking_controls"] == ["C1"]
    assert ev.calculate_scores(results, "critical")["blocking_controls"] == ["C1"]
    assert ev.calculate_scores(results, "medium")["blocking_controls"] == ["C1", "M1"]
    assert ev.calculate_scores(results, "low")["blocking_controls"] == ["C1", "M1", "L1"]
    assert ev.calculate_scores(results, "none")["blocking_failures"] == 0


def test_by_severity_lists_only_present_severities(controls):
    scores = ev.calculate_scores(ev.evaluate_controls(controls, {}))
    assert list(scores["by_severity"]) == ["high", "medium", "low"]
    assert sum(s["total"] for s in scores["by_severity"].values()) == 15


def test_scores_of_empty_results():
    scores = ev.calculate_scores([])
    assert scores["total"] == 0
    assert scores["pass_rate"] == 0.0
    assert scores["weighted_score"] == 0.0
    assert scores["blocking_failures"] == 0


def test_invalid_fail_on_is_rejected():
    with pytest.raises(ValueError):
        ev.calculate_scores([], "severe")


def test_fail_on_choices():
    assert FAIL_ON_CHOICES == ["critical", "high", "medium", "low", "none"]


# ---------------------------------------------------------------------------
# Filters are display filters only
# ---------------------------------------------------------------------------

def _report(cat, path, fail_on="high", min_severity=None, failed_only=False):
    profile, sha = load_profile_with_hash(path)
    results = ev.evaluate_controls(cat["controls"], profile)
    scores = ev.calculate_scores(results, fail_on)
    return ev.build_report(cat, profile, path, sha, results, scores, FIXED_TIMESTAMP, min_severity, failed_only)


def test_select_rows():
    results = [_result("C1", "critical", False), _result("H1", "high", True),
               _result("M1", "medium", False), _result("L1", "low", True)]
    assert [r["id"] for r in ev.select_rows(results)] == ["C1", "H1", "M1", "L1"]
    assert [r["id"] for r in ev.select_rows(results, "high")] == ["C1", "H1"]
    assert [r["id"] for r in ev.select_rows(results, failed_only=True)] == ["C1", "M1"]
    assert [r["id"] for r in ev.select_rows(results, "high", True)] == ["C1"]


@pytest.mark.parametrize("min_severity, failed_only", [
    ("high", False), (None, True), ("high", True), ("low", True), ("medium", False),
])
def test_filters_never_change_summary(cat, min_severity, failed_only):
    full = _report(cat, CV_SCREENING)
    filtered = _report(cat, CV_SCREENING, min_severity=min_severity, failed_only=failed_only)
    assert filtered["summary"] == full["summary"]
    assert [c["id"] for c in filtered["controls"]] == [c["id"] for c in full["controls"]]
    assert filtered["filters"] == {"severity": min_severity, "failed_only": failed_only}
    expected_shown = [r["id"] for r in ev.select_rows(full["controls"], min_severity, failed_only)]
    assert filtered["shown"] == expected_shown


def test_report_json_always_has_filters_and_shown(cat):
    report = _report(cat, SAMPLE_PROFILE)
    assert report["filters"] == {"severity": None, "failed_only": False}
    assert report["shown"] == [c["id"] for c in report["controls"]]
    assert len(report["controls"]) == 15
    assert set(report) >= {"metadata", "summary", "filters", "shown", "controls"}


def test_filtered_table_says_how_many_are_shown(cat):
    report = _report(cat, CV_SCREENING, min_severity="high", failed_only=True)
    for text in (ev.render_table(report), ev.render_markdown(report)):
        assert "Showing 1 of 15 controls (filter: severity high or above, failed only)" in text
        assert "GOV-13" in text
        assert "All controls have evidence" not in text


def test_filter_matching_nothing(cat):
    # the sample's only failure (GOV-06) is medium
    report = _report(cat, SAMPLE_PROFILE, min_severity="high", failed_only=True)
    assert report["shown"] == []
    text = ev.render_table(report)
    assert "No controls match the filter" in text
    assert "All controls have evidence" not in text
    assert "Showing 0 of 15 controls" in text


def test_all_controls_have_evidence_only_when_nothing_failed(cat):
    text = ev.render_table(_report(cat, fixture_path("all_pass.json")))
    assert "All controls have evidence" in text
    text = ev.render_table(_report(cat, fixture_path("all_pass.json"), failed_only=True))
    assert "All controls have evidence" in text
    assert "No controls match the filter" in text
    for path in (SAMPLE_PROFILE, CV_SCREENING, fixture_path("empty_object.json")):
        assert "All controls have evidence" not in ev.render_table(_report(cat, path))


def test_all_controls_have_evidence_not_printed_for_empty_catalog(cat):
    scores = ev.calculate_scores([])
    report = {"metadata": catalog_module.build_metadata(cat, FIXED_TIMESTAMP), "summary": scores,
              "filters": {"severity": None, "failed_only": False}, "shown": [], "controls": [], "nist_text": {}}
    assert "All controls have evidence" not in ev.render_table(report)


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

def test_table_and_markdown_content(cat):
    report = _report(cat, CV_SCREENING)
    table = ev.render_table(report)
    markdown = ev.render_markdown(report)
    for text in (table, markdown):
        assert_clean_output(text)
        assert "12 of 15 controls have evidence (80.0%)" in text
        assert "81.6%" in text
        assert "1 blocking gap(s)" in text
        assert "FAIL (blocking)" in text
        assert "PASS" in text
        assert DISCLAIMER in text
        assert "Generated" in text and FIXED_TIMESTAMP in text
        assert "EU AI Act baseline" in text
        # remediation and references for a failed control
        assert "MEASURE 2.11" in text
        assert "Art. 10(2)(f) Data and data governance (examination of possible biases)" in text
        assert "Fairness evaluation report" in text
    assert markdown.startswith("# AI governance control evaluation\n")
    assert table.startswith("AI GOVERNANCE CONTROL EVALUATION\n")
    assert "missing or null" in table  # GOV-15 has no output_monitoring


def test_status_labels():
    assert ev.status_label(0) == "No blocking gaps"
    assert ev.status_label(1) == "1 blocking gap(s)"
    assert ev.status_label(4) == "4 blocking gap(s)"


def test_json_render_round_trips(cat):
    import json
    report = _report(cat, SUPPORT_CHATBOT)
    assert json.loads(ev.render_json(report)) == json.loads(json.dumps(report))


# ---------------------------------------------------------------------------
# Batch (in-process)
# ---------------------------------------------------------------------------

def test_evaluate_batch_rows(cat, tmp_path):
    write_json(tmp_path / "b_sample.json", load_json(SAMPLE_PROFILE))
    write_json(tmp_path / "a_numeric_name.json", {"system_name": 42})
    write_json(tmp_path / "c_null_name.json", {"system_name": None, "owner": "x"})
    (tmp_path / "d_broken.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "ignored.txt").write_text("{}", encoding="utf-8")
    report = ev.evaluate_batch(tmp_path, cat, "high", FIXED_TIMESTAMP)
    names = [row["profile"] for row in report["batch_results"]]
    assert names == ["a_numeric_name.json", "b_sample.json", "c_null_name.json", "d_broken.json"]
    rows = {row["profile"]: row for row in report["batch_results"]}
    assert rows["a_numeric_name.json"]["system_name"] == "42"
    assert rows["c_null_name.json"]["system_name"] == ""
    sample = rows["b_sample.json"]
    for key in ("profile", "system_name", "pass_rate", "weighted_score", "passed", "failed",
                "blocking_failures", "failed_controls", "risk_tier", "tier_basis"):
        assert key in sample
    assert sample["pass_rate"] == 93.3
    assert sample["failed_controls"] == ["GOV-06"]
    assert sample["risk_tier"] == "minimal"
    assert sample["tier_basis"] == "declared"
    assert set(rows["d_broken.json"]) == {"profile", "error"}
    assert report["errors"] == [rows["d_broken.json"]]
    assert ev.batch_exit_code(report) == 4


# ---------------------------------------------------------------------------
# Shared helpers in catalog.py
# ---------------------------------------------------------------------------

def test_js_whitespace_is_written_with_escapes():
    """The constant holds invisible characters (U+2028, U+FEFF, ...): the
    source must spell each one as an escape so it can be reviewed."""
    source = (catalog_module.SRC_DIR / "catalog.py").read_text(encoding="utf-8")
    start = source.index("JS_WHITESPACE = (")
    block = source[start:source.index(")", start)]
    assert block.isascii(), block
    assert len(catalog_module.JS_WHITESPACE) == 25
    assert set(catalog_module.JS_WHITESPACE) == set(
        "\t\n\v\f\r              "
        "    　﻿"
    )


@pytest.mark.parametrize("value, problem", [
    ({"a": [[["x"]]]}, None),
    ({"emoji": "\U0001F600"}, None),
    ({"a": "bad \ud800"}, "unpaired surrogate"),
    ({"\udfff": 1}, "unpaired surrogate"),
    ({"a": ["ok", {"b": "\udc00"}]}, "unpaired surrogate"),
    ({"a": [[]] * 2}, None),
])
def test_json_value_problem(value, problem):
    result = catalog_module.json_value_problem(value)
    if problem is None:
        assert result is None
    else:
        assert problem in result


def test_json_value_problem_depth_limit():
    limit = catalog_module.MAX_JSON_DEPTH
    deepest = current = {}
    for _ in range(limit - 1):  # the top-level object is level 1
        current["x"] = {}
        current = current["x"]
    assert catalog_module.json_value_problem(deepest) is None
    current["x"] = []
    assert "nesting is too deep" in catalog_module.json_value_problem(deepest)


def test_write_atomic_reports_unencodable_text(tmp_path):
    target = tmp_path / "out.md"
    with pytest.raises(catalog_module.InputError, match="cannot be encoded as UTF-8"):
        catalog_module.write_atomic(target, "bad \ud800\n")
    assert list(tmp_path.iterdir()) == []  # no file and no temporary file left behind


def test_finish_survives_a_broken_stdout(monkeypatch, capsys):
    """A closed stdout drops the document but keeps the warnings and the code."""
    def broken(*_args, **_kwargs):
        raise BrokenPipeError
    monkeypatch.setattr(catalog_module, "emit", broken)
    monkeypatch.setattr(catalog_module, "silence_stdout", lambda: None)
    outcome = catalog_module.Outcome("doc", "table", 3, messages=["info"], warnings=["careful"])
    assert catalog_module.finish(outcome) == 3
    assert capsys.readouterr().err == "warning: careful\ninfo\n"
