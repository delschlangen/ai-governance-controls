"""Command-line behaviour (subprocess): exit codes, streams, -o/-f/-q, metadata,
init, report, batch, encodings and working directories."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

from conftest import (
    CONTROLS_YAML, CV_SCREENING, DISCLAIMER, FIXED_TIMESTAMP, REPO, SAMPLE_PROFILE, SCRIPTS, SRC, SUPPORT_CHATBOT,
    assert_clean_output, assert_exit, assert_no_traceback, base_env, control_by_id, fixture_path, load_fixture,
    load_json, run_tool, write_catalog, write_json, write_text,
)

import catalog as catalog_module

VERSION = catalog_module.__version__

# (script, leading arguments) for every command that evaluates one profile.
PROFILE_COMMANDS = [
    ("main", ["evaluate"]),
    ("main", ["classify"]),
    ("main", ["report"]),
    ("evaluate", []),
    ("classify", []),
]
PROFILE_IDS = ["main-evaluate", "main-classify", "main-report", "evaluate_profile.py", "risk_tier.py"]

# Every command that writes a document (validate included).
DOCUMENT_COMMANDS = PROFILE_COMMANDS + [("main", ["validate"]), ("validate", [])]
DOCUMENT_IDS = PROFILE_IDS + ["main-validate", "validate_controls.py"]

METADATA_KEYS = ["tool", "tool_version", "generated_at", "catalog_version", "catalog_last_updated",
                 "eu_ai_act_baseline", "catalog_file", "catalog_sha256", "profile_file", "profile_sha256",
                 "system_name", "system_description", "disclaimer"]
EU_BASELINE = "Regulation (EU) 2024/1689, as amended by Regulation (EU) 2026/1744, reviewed 2026-11-28"
EVIDENCE_HEADING = "Evidence indicators by article (self-declared; not a conformity assessment)"


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def looks_like(fmt, text):
    """Does a document look like the given format?"""
    if fmt == "json":
        json.loads(text)
        return True
    if fmt == "markdown":
        return text.startswith("# ")
    first, second = text.splitlines()[:2]
    return first == first.upper() and set(second) == {"="}


# ---------------------------------------------------------------------------
# Exit codes
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("script, prefix", PROFILE_COMMANDS, ids=PROFILE_IDS)
def test_sample_profile_exits_0(script, prefix):
    proc = run_tool(script, *prefix)
    assert_exit(proc, 0)
    assert proc.stdout
    assert_no_traceback(proc)


@pytest.mark.parametrize("script, prefix", PROFILE_COMMANDS, ids=PROFILE_IDS)
def test_cv_screening_exits_1(script, prefix):
    """evaluate/report: a blocking gap (GOV-13); classify: high tier with a failed control mapped to Art. 10."""
    proc = run_tool(script, *prefix, "-p", CV_SCREENING)
    assert_exit(proc, 1)


@pytest.mark.parametrize("script, prefix", PROFILE_COMMANDS, ids=PROFILE_IDS)
def test_support_chatbot_exit_codes(script, prefix):
    proc = run_tool(script, *prefix, "-p", SUPPORT_CHATBOT)
    # GOV-12 (high) fails: a blocking gap for evaluate and report; classify (limited) exits 0
    assert_exit(proc, 0 if "classify" in prefix or script == "classify" else 1)


@pytest.mark.parametrize("args", [
    ["main", "evaluate", "--fail-on", "severe"],
    ["main", "evaluate", "-f", "xml"],
    ["main", "evaluate", "--severity", "urgent"],
    ["main", "evaluate", "-p", "x.json", "--batch", "profiles"],
    ["main", "classify", "--fail-on", "high"],
    ["main", "report", "--failed-only"],
    ["main", "init", "-f", "json"],
    ["main", "frobnicate"],
    ["main", "--bogus"],
    ["evaluate", "--bogus"],
    ["evaluate", "-o"],
    ["classify", "-f", "yaml"],
    ["validate", "--severity", "high"],
], ids=lambda a: " ".join(a))
def test_usage_errors_exit_2(args):
    proc = run_tool(*args)
    assert_exit(proc, 2)
    assert proc.stdout == ""
    assert "usage:" in proc.stderr
    assert_no_traceback(proc)


@pytest.mark.parametrize("script, prefix", [
    ("main", ["classify"]), ("main", ["report"]), ("classify", []),
], ids=["main-classify", "main-report", "risk_tier.py"])
def test_prohibited_indicator_exits_3(script, prefix):
    proc = run_tool(script, *prefix, "-p", fixture_path("social_scoring.json"))
    assert_exit(proc, 3)
    assert "prohibited practice" in proc.stderr


def test_report_exit_3_wins_over_blocking_gaps():
    proc = run_tool("main", "report", "-p", fixture_path("emotion_workplace.json"), "-f", "json")
    assert_exit(proc, 3)
    report = json.loads(proc.stdout)
    assert report["summary"]["blocking_failures"] > 0
    assert report["summary"]["indicative_tier"] == "unacceptable"


def _bad_inputs(tmp_path):
    return {
        "missing file": tmp_path / "missing.json",
        "invalid JSON": write_text(tmp_path / "invalid.json", '{"system_name": "x",\n "owner": }\n'),
        "JSON array": write_text(tmp_path / "array.json", '[{"system_name": "x"}]\n'),
        "JSON string": write_text(tmp_path / "string.json", '"profile"\n'),
        "empty file": write_text(tmp_path / "empty.json", ""),
        "NaN": write_text(tmp_path / "nan.json", '{"owner": NaN}\n'),
        "number out of range": write_text(tmp_path / "huge.json", '{"owner": 1e400}\n'),
        "integer out of range": write_text(tmp_path / "huge_int.json", '{"owner": 1' + "0" * 400 + '}\n'),
        "unpaired surrogate": write_text(tmp_path / "surrogate.json", '{"system_name": "bad \\ud800 name"}\n'),
        # One level more than catalog.MAX_JSON_DEPTH allows.
        "too deep": write_text(tmp_path / "deep.json", '{"logging": ' + "[" * 100 + "]" * 100 + "}\n"),
        # Deep enough to exceed Python's own recursion limit in json.loads.
        "far too deep": write_text(tmp_path / "deeper.json", '{"logging": ' + "[" * 5000 + "]" * 5000 + "}\n"),
        "directory": tmp_path,
    }


@pytest.mark.parametrize("script, prefix", PROFILE_COMMANDS, ids=PROFILE_IDS)
@pytest.mark.parametrize("problem", ["missing file", "invalid JSON", "JSON array", "JSON string", "empty file",
                                     "NaN", "number out of range", "integer out of range", "unpaired surrogate",
                                     "too deep", "far too deep", "directory"])
def test_bad_profile_exits_4(tmp_path, script, prefix, problem):
    path = _bad_inputs(tmp_path)[problem]
    proc = run_tool(script, *prefix, "-p", path)
    assert_exit(proc, 4)
    assert proc.stdout == ""
    assert proc.stderr.startswith("error: ")
    assert len(proc.stderr.strip().splitlines()) == 1
    assert_no_traceback(proc)


def test_invalid_json_message_has_line_and_column(tmp_path):
    path = _bad_inputs(tmp_path)["invalid JSON"]
    proc = run_tool("main", "evaluate", "-p", path)
    assert_exit(proc, 4)
    assert "invalid JSON (line 2, column" in proc.stderr


def test_array_profile_message(tmp_path):
    proc = run_tool("main", "evaluate", "-p", _bad_inputs(tmp_path)["JSON array"])
    assert "must be a JSON object" in proc.stderr


@pytest.mark.parametrize("problem, message", [
    ("unpaired surrogate", "invalid JSON: unpaired surrogate escape (\\uD800-\\uDFFF)"),
    ("too deep", "invalid JSON: nesting is too deep (more than 100 levels)"),
    ("far too deep", "invalid JSON: nesting is too deep (more than 100 levels)"),
    ("integer out of range", "is out of range"),
])
def test_unusable_json_messages(tmp_path, problem, message):
    proc = run_tool("main", "report", "-p", _bad_inputs(tmp_path)[problem], "-f", "json")
    assert_exit(proc, 4)
    assert message in proc.stderr


def test_deepest_allowed_profile_works_in_every_format(tmp_path):
    """100 levels (the limit) still renders in every format without hitting
    Python's recursion limit."""
    path = write_text(tmp_path / "deep.json", '{"logging": ' + "[" * 99 + "]" * 99 + "}\n")
    for prefix in (["evaluate"], ["classify"], ["report"]):
        for fmt in ("table", "markdown", "json"):
            proc = run_tool("main", *prefix, "-p", path, "-f", fmt)
            assert proc.returncode in (0, 1), proc.stderr
            assert_no_traceback(proc)


@pytest.mark.parametrize("prefix", [["evaluate"], ["classify"], ["report"]])
@pytest.mark.parametrize("name", ["out.md", "out.json", "out.txt"])
def test_unpaired_surrogate_never_reaches_output_file(tmp_path, prefix, name):
    """json.loads accepts "\\ud800"; UTF-8 cannot encode it. The profile is
    rejected before anything is written."""
    target = tmp_path / name
    proc = run_tool("main", *prefix, "-p", _bad_inputs(tmp_path)["unpaired surrogate"], "-o", target)
    assert_exit(proc, 4)
    assert not target.exists()
    assert_no_traceback(proc)


def test_unusable_profiles_are_batch_error_rows(tmp_path):
    batch = tmp_path / "batch"
    batch.mkdir()
    bad = _bad_inputs(tmp_path)
    for problem in ("unpaired surrogate", "far too deep", "too deep", "integer out of range"):
        shutil.copy(bad[problem], batch / bad[problem].name)
    shutil.copy(SAMPLE_PROFILE, batch / "sample.json")
    target = tmp_path / "b.json"
    proc = run_tool("main", "evaluate", "--batch", batch, "-o", target)
    assert_exit(proc, 4)
    assert_no_traceback(proc)
    report = json.loads(target.read_text(encoding="utf-8"))
    assert sorted(row["profile"] for row in report["errors"]) == ["deep.json", "deeper.json", "huge_int.json",
                                                                 "surrogate.json"]
    assert [row["profile"] for row in report["batch_results"] if "error" not in row] == ["sample.json"]


def _bad_catalogs(tmp_path):
    return {
        "missing": tmp_path / "missing.yaml",
        "broken YAML": write_text(tmp_path / "broken.yaml", "version: '1'\ncontrols:\n  - id: [GOV-01\n"),
        "list": write_text(tmp_path / "list.yaml", "- id: GOV-01\n"),
        "no controls": write_text(tmp_path / "nocontrols.yaml", "version: '1'\n"),
        "empty controls": write_text(tmp_path / "emptycontrols.yaml", "controls: []\n"),
        "bad severity": write_catalog(tmp_path, lambda d: d["controls"][0].update(severity="urgent"),
                                      name="badseverity.yaml"),
        "duplicate id": write_catalog(tmp_path, lambda d: d["controls"][1].update(id="GOV-01"),
                                      name="duplicate.yaml"),
    }


@pytest.mark.parametrize("script, prefix", PROFILE_COMMANDS + [("main", ["init"])],
                         ids=PROFILE_IDS + ["main-init"])
@pytest.mark.parametrize("problem", ["missing", "broken YAML", "list", "no controls", "empty controls",
                                     "bad severity", "duplicate id"])
def test_bad_catalog_exits_4(tmp_path, script, prefix, problem):
    path = _bad_catalogs(tmp_path)[problem]
    extra = ["-o", tmp_path / "template.json"] if prefix == ["init"] else []
    proc = run_tool(script, *prefix, "-c", path, *extra)
    assert_exit(proc, 4)
    assert proc.stdout == ""
    assert proc.stderr.startswith("error: ")
    assert_no_traceback(proc)
    assert not (tmp_path / "template.json").exists()


def test_broken_yaml_message_has_line(tmp_path):
    proc = run_tool("main", "evaluate", "-c", _bad_catalogs(tmp_path)["broken YAML"])
    assert "invalid YAML (line" in proc.stderr


def test_internal_error_exits_5(capsys):
    def boom(args):
        raise RuntimeError("unexpected")
    assert catalog_module.run_cli(boom, None) == 5
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Traceback" in captured.err
    assert "RuntimeError: unexpected" in captured.err
    assert "internal error" in captured.err


def test_input_error_exits_4_in_process(capsys):
    def bad(args):
        raise catalog_module.InputError("x.json: profile not found")
    assert catalog_module.run_cli(bad, None) == 4
    assert capsys.readouterr().err == "error: x.json: profile not found\n"


def test_combine_exit_codes():
    combine = catalog_module.combine_exit_codes
    assert combine([]) == 0
    assert combine([0, 0]) == 0
    assert combine([0, 1]) == 1
    assert combine([1, 3, 0]) == 3
    assert combine([3, 4, 1]) == 4
    assert combine([1, 4]) == 4


def test_invalid_source_date_epoch_is_input_error():
    proc = run_tool("main", "evaluate", env={"SOURCE_DATE_EPOCH": "yesterday"})
    assert_exit(proc, 4)
    assert "SOURCE_DATE_EPOCH" in proc.stderr


# ---------------------------------------------------------------------------
# Streams: stdout carries only the document
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("script, prefix, path, code", [
    ("main", ["evaluate"], CV_SCREENING, 1),
    ("evaluate", [], CV_SCREENING, 1),
    ("main", ["classify"], CV_SCREENING, 1),
    ("classify", [], fixture_path("invalid_tier.json"), 0),
    ("main", ["report"], CV_SCREENING, 1),
    ("main", ["report"], fixture_path("social_scoring.json"), 3),
    ("main", ["classify"], fixture_path("empty_object.json"), 0),
], ids=["main-evaluate-failing", "evaluate-failing", "main-classify-failing", "classify-warning",
        "main-report-failing", "main-report-prohibited", "main-classify-undetermined"])
def test_json_stdout_is_pure_json(script, prefix, path, code):
    proc = run_tool(script, *prefix, "-p", path, "-f", "json")
    assert_exit(proc, code)
    data = json.loads(proc.stdout)
    assert data["metadata"]["disclaimer"] == DISCLAIMER
    assert proc.stderr  # the chatter went to stderr


def test_evaluate_info_line_goes_to_stderr():
    proc = run_tool("main", "evaluate", "-p", CV_SCREENING)
    assert "1 blocking gap(s) (severity high or above): GOV-13" in proc.stderr
    assert "GOV-13" in proc.stdout


def test_quiet_suppresses_info_but_keeps_document():
    proc = run_tool("main", "evaluate", "-p", CV_SCREENING, "-q")
    assert_exit(proc, 1)
    assert proc.stderr == ""
    assert "AI GOVERNANCE CONTROL EVALUATION" in proc.stdout
    proc = run_tool("main", "evaluate", "-p", CV_SCREENING, "--quiet", "-f", "json")
    assert proc.stderr == ""
    json.loads(proc.stdout)


def test_quiet_keeps_warnings():
    proc = run_tool("main", "classify", "-p", fixture_path("invalid_tier.json"), "-q")
    assert_exit(proc, 0)
    assert "warning: risk_tier 'very high' is not one of unacceptable, high, limited, minimal; ignored" \
        in proc.stderr
    proc = run_tool("main", "classify", "-p", fixture_path("declared_minimal_screen_high.json"), "-q")
    assert "warning: Keyword screen matched 'job applicants' in system_description" in proc.stderr


def test_classify_explains_exit_1_on_stderr():
    proc = run_tool("classify", "-p", CV_SCREENING)
    assert_exit(proc, 1)
    assert "indicative high-risk system with failed controls mapped to Arts. 9-15: GOV-13" in proc.stderr
    quiet = run_tool("classify", "-p", CV_SCREENING, "-q")
    assert_exit(quiet, 1)
    assert "Arts. 9-15" not in quiet.stderr


def test_undetermined_classify_warns_on_stderr():
    proc = run_tool("classify", "-p", fixture_path("strict_flags.json"))
    assert_exit(proc, 0)
    assert "undetermined" in proc.stderr


_STDOUT_CACHE = {}


def _stdout_of(script, prefix, fmt):
    """stdout of a command with -f fmt and the fixed timestamp (cached)."""
    key = (script, prefix, fmt)
    if key not in _STDOUT_CACHE:
        proc = run_tool(script, *prefix, "-f", fmt, epoch=True)
        assert_exit(proc, 0)
        _STDOUT_CACHE[key] = proc.stdout
    return _STDOUT_CACHE[key]


@pytest.mark.parametrize("script, prefix", DOCUMENT_COMMANDS, ids=DOCUMENT_IDS)
@pytest.mark.parametrize("name, fmt_args, fmt", [
    ("out.json", [], "json"),
    ("out.md", [], "markdown"),
    ("out.markdown", [], "markdown"),
    ("out.txt", [], "table"),
    ("out", [], "table"),
    ("out.json", ["-f", "markdown"], "markdown"),
    ("out.md", ["-f", "json"], "json"),
    ("out.txt", ["-f", "table"], "table"),
], ids=["json-ext", "md-ext", "markdown-ext", "txt-ext", "no-ext", "f-markdown-json-ext", "f-json-md-ext",
        "f-table"])
def test_output_file_in_every_format(tmp_path, script, prefix, name, fmt_args, fmt):
    target = tmp_path / name
    proc = run_tool(script, *prefix, "-o", target, *fmt_args, epoch=True)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == ""
    assert proc.stderr.strip().splitlines()[-1] == f"Wrote {target}"
    text = target.read_text(encoding="utf-8")
    assert looks_like(fmt, text)
    # the file holds exactly what stdout would have carried
    assert _stdout_of(script, tuple(prefix), fmt) == text
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]


@pytest.mark.parametrize("script, prefix", PROFILE_COMMANDS, ids=PROFILE_IDS)
def test_output_file_for_failing_profile(tmp_path, script, prefix):
    target = tmp_path / "report.json"
    proc = run_tool(script, *prefix, "-p", CV_SCREENING, "-o", target)
    assert_exit(proc, 1)
    assert proc.stdout == ""
    assert json.loads(target.read_text(encoding="utf-8"))["metadata"]["system_name"] == "Talent Screen"


def test_output_quiet_writes_silently(tmp_path):
    target = tmp_path / "report.md"
    proc = run_tool("main", "report", "-o", target, "-q")
    assert_exit(proc, 0)
    assert proc.stdout == ""
    assert proc.stderr == ""
    assert target.read_text(encoding="utf-8").startswith("# AI governance self-assessment report")


def test_output_overwrites_existing_file(tmp_path):
    target = write_text(tmp_path / "report.json", "old content")
    proc = run_tool("main", "evaluate", "-o", target)
    assert_exit(proc, 0)
    json.loads(target.read_text(encoding="utf-8"))


def test_output_to_missing_directory_is_input_error(tmp_path):
    proc = run_tool("main", "evaluate", "-o", tmp_path / "no" / "such" / "dir.json")
    assert_exit(proc, 4)
    assert proc.stdout == ""
    assert_no_traceback(proc)


def test_main_and_standalone_print_the_same_document():
    for fmt in ("table", "markdown", "json"):
        for subcommand, script in (("evaluate", "evaluate"), ("classify", "classify")):
            for path in (SAMPLE_PROFILE, CV_SCREENING):
                unified = run_tool("main", subcommand, "-p", path, "-f", fmt, epoch=True)
                standalone = run_tool(script, "-p", path, "-f", fmt, epoch=True)
                assert unified.returncode == standalone.returncode
                assert unified.stdout == standalone.stdout


@pytest.mark.parametrize("script", ["main", "evaluate", "classify", "validate"])
def test_version_flag(script):
    proc = run_tool(script, "--version")
    assert_exit(proc, 0)
    assert proc.stdout.strip() == f"ai-governance-controls {VERSION}"


@pytest.mark.parametrize("script, prefix", DOCUMENT_COMMANDS + [("main", ["init"])], ids=DOCUMENT_IDS + ["main-init"])
def test_help_mentions_exit_codes(script, prefix):
    proc = run_tool(script, *prefix, "--help")
    assert_exit(proc, 0)
    assert "Exit codes" in proc.stdout


# ---------------------------------------------------------------------------
# Encodings and working directories
# ---------------------------------------------------------------------------

CP1252 = {"PYTHONIOENCODING": "cp1252"}


@pytest.mark.parametrize("script, prefix", PROFILE_COMMANDS, ids=PROFILE_IDS)
@pytest.mark.parametrize("fmt", ["table", "markdown"])
def test_cp1252_console_never_crashes(script, prefix, fmt):
    proc = run_tool(script, *prefix, "-p", fixture_path("unicode_text.json"), "-f", fmt, env=CP1252,
                    encoding=None)
    assert_exit(proc, 1)
    assert_no_traceback(proc)
    text = proc.stdout.decode("cp1252")
    assert "Screener" in text
    proc.stderr.decode("cp1252")


@pytest.mark.parametrize("script, prefix", PROFILE_COMMANDS, ids=PROFILE_IDS)
def test_cp1252_console_json_round_trips(script, prefix):
    original = load_fixture("unicode_text.json")
    proc = run_tool(script, *prefix, "-p", fixture_path("unicode_text.json"), "-f", "json", env=CP1252,
                    encoding=None)
    assert_exit(proc, 1)
    assert_no_traceback(proc)
    data = json.loads(proc.stdout.decode("cp1252"))
    assert data["metadata"]["system_name"] == original["system_name"]
    assert data["metadata"]["system_description"] == original["system_description"]


def test_cp1252_warning_on_stderr():
    proc = run_tool("main", "classify", "-p", fixture_path("unicode_text.json"), env=CP1252, encoding=None)
    assert_exit(proc, 1)
    stderr = proc.stderr.decode("cp1252")
    assert "warning: risk_tier '" in stderr
    assert_no_traceback(proc)


def test_cp1252_output_file_is_utf8(tmp_path):
    target = tmp_path / "report.md"
    proc = run_tool("main", "report", "-p", fixture_path("unicode_text.json"), "-o", target, env=CP1252,
                    encoding=None)
    assert_exit(proc, 1)
    assert load_fixture("unicode_text.json")["system_name"] in target.read_text(encoding="utf-8")


@pytest.mark.parametrize("script, prefix", DOCUMENT_COMMANDS, ids=DOCUMENT_IDS)
def test_commands_work_from_another_cwd(tmp_path, script, prefix):
    proc = run_tool(script, *prefix, "-f", "json", cwd=tmp_path)
    assert_exit(proc, 0)
    data = json.loads(proc.stdout)
    # the default catalog is found relative to the script, and shown as an absolute path
    assert data["metadata"]["catalog_file"] == CONTROLS_YAML.resolve().as_posix()


def test_relative_paths_resolve_against_cwd(tmp_path):
    shutil.copy(CV_SCREENING, tmp_path / "profile.json")
    write_catalog(tmp_path)
    proc = run_tool("main", "report", "-p", "profile.json", "-c", "controls.yaml", "-o", "out.json", cwd=tmp_path)
    assert_exit(proc, 1)
    data = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    assert data["metadata"]["profile_file"] == "profile.json"
    assert data["metadata"]["catalog_file"] == "controls.yaml"
    assert data["summary"]["indicative_tier"] == "high"


def test_batch_from_another_cwd(tmp_path):
    work = tmp_path / "profiles"
    work.mkdir()
    shutil.copy(SAMPLE_PROFILE, work / "sample.json")
    proc = run_tool("evaluate", "--batch", "profiles", "-f", "json", cwd=tmp_path)
    assert_exit(proc, 0)
    assert json.loads(proc.stdout)["metadata"]["batch_dir"] == "profiles"


# ---------------------------------------------------------------------------
# Report metadata
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("script, prefix", PROFILE_COMMANDS, ids=PROFILE_IDS)
def test_metadata_block(script, prefix):
    proc = run_tool(script, *prefix, "-p", CV_SCREENING, "-f", "json", epoch=True)
    meta = json.loads(proc.stdout)["metadata"]
    assert list(meta) == METADATA_KEYS
    assert meta["tool"] == "ai-governance-controls"
    assert meta["tool_version"] == VERSION
    assert meta["generated_at"] == FIXED_TIMESTAMP
    assert meta["catalog_version"] == "1.1.0"
    assert meta["catalog_last_updated"] == "2026-11-28"
    assert meta["eu_ai_act_baseline"] == EU_BASELINE
    assert meta["catalog_file"] == "controls/controls.yaml"
    assert meta["catalog_sha256"] == sha256(CONTROLS_YAML)
    assert meta["profile_file"] == "examples/profiles/cv-screening.json"
    assert meta["profile_sha256"] == sha256(CV_SCREENING)
    assert meta["system_name"] == "Talent Screen"
    assert meta["system_description"] == load_json(CV_SCREENING)["system_description"]
    assert meta["disclaimer"] == DISCLAIMER


def test_generated_at_without_source_date_epoch():
    meta = json.loads(run_tool("main", "evaluate", "-f", "json").stdout)["metadata"]
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", meta["generated_at"])


def test_metadata_with_null_and_numeric_names(tmp_path):
    proc = run_tool("main", "evaluate", "-p", fixture_path("null_fields.json"), "-f", "json")
    meta = json.loads(proc.stdout)["metadata"]
    assert meta["system_name"] == ""
    assert meta["system_description"] == ""
    proc = run_tool("main", "report", "-p", fixture_path("invalid_tier_number.json"), "-f", "json")
    assert json.loads(proc.stdout)["metadata"]["system_name"] == "12345"
    for fmt in ("table", "markdown"):
        proc = run_tool("main", "report", "-p", fixture_path("null_fields.json"), "-f", fmt)
        assert_exit(proc, 1)
        assert "(unnamed)" in proc.stdout
        assert_no_traceback(proc)


@pytest.mark.parametrize("script, prefix", PROFILE_COMMANDS, ids=PROFILE_IDS)
@pytest.mark.parametrize("fmt", ["table", "markdown"])
def test_text_formats_show_metadata_and_disclaimer(script, prefix, fmt):
    proc = run_tool(script, *prefix, "-p", CV_SCREENING, "-f", fmt, epoch=True)
    text = proc.stdout
    for label in ("System", "Profile", "Catalog", "EU AI Act baseline", "Generated"):
        assert label in text
    assert EU_BASELINE in text
    assert f"{FIXED_TIMESTAMP} by ai-governance-controls {VERSION}" in text
    assert "controls/controls.yaml version 1.1.0" in text
    assert text.rstrip().endswith(DISCLAIMER if fmt == "table" else f"*{DISCLAIMER}*")


# ---------------------------------------------------------------------------
# Vocabulary: no verdicts, no emoji
# ---------------------------------------------------------------------------

def test_outputs_use_neutral_vocabulary(tmp_path):
    profiles = [SAMPLE_PROFILE, CV_SCREENING, SUPPORT_CHATBOT, fixture_path("social_scoring.json"),
                fixture_path("empty_object.json"), fixture_path("all_pass.json")]
    batch = tmp_path / "batch"
    batch.mkdir()
    for path in profiles:
        shutil.copy(path, batch / path.name)
    runs = [("main", ["validate"])]
    for path in profiles:
        runs += [("main", ["evaluate", "-p", path]), ("main", ["classify", "-p", path]),
                 ("main", ["report", "-p", path])]
    runs.append(("main", ["evaluate", "--batch", batch]))
    for script, args in runs:
        for fmt in ("table", "markdown", "json"):
            proc = run_tool(script, *args, "-f", fmt)
            assert proc.returncode in (0, 1, 3), proc.stderr
            assert_clean_output(proc.stdout)
            assert_clean_output(proc.stderr)
    guide = run_tool("main", "init", "-o", tmp_path / "t.json", "-v")
    assert_clean_output(guide.stdout + guide.stderr)


# ---------------------------------------------------------------------------
# Gates: --fail-on, critical controls, filters
# ---------------------------------------------------------------------------

def test_failing_critical_control_fails_the_default_gate(tmp_path):
    path = write_catalog(tmp_path, lambda d: control_by_id(d, "GOV-06").update(severity="critical"))
    for fail_on in ([], ["--fail-on", "high"], ["--fail-on", "critical"]):
        proc = run_tool("main", "evaluate", "-c", path, "-f", "json", *fail_on)
        assert_exit(proc, 1)
        summary = json.loads(proc.stdout)["summary"]
        assert summary["blocking_controls"] == ["GOV-06"]
        assert summary["by_severity"]["critical"] == {"total": 1, "passed": 0, "failed": 1}
    proc = run_tool("main", "evaluate", "-c", path, "--fail-on", "none")
    assert_exit(proc, 0)
    proc = run_tool("main", "report", "-c", path, "-f", "json")
    assert_exit(proc, 1)
    assert json.loads(proc.stdout)["summary"]["recommendation"] == (
        "Close 1 blocking gap(s) (severity high or above) before production use."
    )


def test_fail_on_none_exits_0_for_evaluate():
    proc = run_tool("main", "evaluate", "-p", CV_SCREENING, "--fail-on", "none", "-f", "json")
    assert_exit(proc, 0)
    summary = json.loads(proc.stdout)["summary"]
    assert summary["blocking_failures"] == 0
    assert summary["failed"] == 3
    proc = run_tool("evaluate", "-p", fixture_path("empty_object.json"), "--fail-on", "none")
    assert_exit(proc, 0)
    assert "gate disabled with --fail-on none" in proc.stdout


def test_fail_on_none_keeps_the_classify_part_of_report():
    """report with --fail-on none still exits 1 for a high-tier profile with a failed Art. 9-15 control."""
    proc = run_tool("main", "report", "-p", CV_SCREENING, "--fail-on", "none", "-f", "json")
    assert_exit(proc, 1)
    report = json.loads(proc.stdout)
    assert report["summary"]["blocking_failures"] == 0
    proc = run_tool("main", "report", "-p", fixture_path("social_scoring.json"), "--fail-on", "none")
    assert_exit(proc, 3)


@pytest.mark.parametrize("fail_on, code", [("critical", 0), ("high", 0), ("medium", 1), ("low", 1), ("none", 0)])
def test_fail_on_levels_for_sample(fail_on, code):
    assert_exit(run_tool("main", "evaluate", "--fail-on", fail_on), code)


@pytest.mark.parametrize("filters", [["--failed-only"], ["--severity", "high"], ["--severity", "low"],
                                     ["--severity", "critical", "--failed-only"]])
def test_filters_never_change_summary_or_exit_code(filters):
    full = run_tool("main", "evaluate", "-p", CV_SCREENING, "-f", "json", epoch=True)
    filtered = run_tool("main", "evaluate", "-p", CV_SCREENING, "-f", "json", *filters, epoch=True)
    assert filtered.returncode == full.returncode == 1
    a, b = json.loads(full.stdout), json.loads(filtered.stdout)
    assert a["summary"] == b["summary"]
    assert a["controls"] == b["controls"]
    assert b["filters"]["failed_only"] == ("--failed-only" in filters)
    assert set(b["shown"]) <= set(a["shown"])


def test_filter_matching_nothing_cli():
    proc = run_tool("main", "evaluate", "--severity", "high", "--failed-only")
    assert_exit(proc, 0)
    assert "No controls match the filter" in proc.stdout
    assert "All controls have evidence" not in proc.stdout
    proc = run_tool("main", "evaluate", "--severity", "critical", "-f", "json")
    data = json.loads(proc.stdout)
    assert data["shown"] == []
    assert data["filters"] == {"severity": "critical", "failed_only": False}
    assert data["summary"]["total"] == 15


# ---------------------------------------------------------------------------
# init
# ---------------------------------------------------------------------------

def test_init_writes_template_in_cwd(tmp_path, template):
    proc = run_tool("main", "init", cwd=tmp_path)
    assert_exit(proc, 0)
    assert proc.stdout == ""
    path = tmp_path / "system_profile_template.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == template
    assert list(data)[:5] == ["system_name", "system_description", "intended_purpose", "risk_tier",
                              "risk_tier_rationale"]
    assert all(data[key] == "" for key in list(data)[:5])
    assert "system_profile_template.json" in proc.stderr


def test_init_template_matches_catalog(tmp_path, controls, raw_catalog):
    run_tool("main", "init", "-o", tmp_path / "t.json")
    data = json.loads((tmp_path / "t.json").read_text(encoding="utf-8"))
    for control in raw_catalog["controls"]:
        key = control["evidence"][len("system_profile."):]
        assert data[key] == control["template"]


def test_init_refuses_to_overwrite(tmp_path):
    target = write_text(tmp_path / "mine.json", '{"system_name": "keep me"}\n')
    proc = run_tool("main", "init", "-o", target)
    assert_exit(proc, 4)
    assert "already exists" in proc.stderr
    assert "--force" in proc.stderr
    assert target.read_text(encoding="utf-8") == '{"system_name": "keep me"}\n'
    # default path too
    write_text(tmp_path / "system_profile_template.json", "{}")
    assert_exit(run_tool("main", "init", cwd=tmp_path), 4)
    # --force overwrites
    proc = run_tool("main", "init", "-o", target, "--force")
    assert_exit(proc, 0)
    assert json.loads(target.read_text(encoding="utf-8"))["system_name"] == ""


def test_init_verbose_prints_field_guide(tmp_path, controls):
    proc = run_tool("main", "init", "-o", tmp_path / "t.json", "-v")
    assert_exit(proc, 0)
    assert proc.stdout.startswith("\n")
    assert "SYSTEM PROFILE FIELD GUIDE" in proc.stdout
    assert "any number (even 0)" in proc.stdout  # truthy() passes every number
    for control in controls:
        assert control["id"] in proc.stdout
        assert control["title"] in proc.stdout
        assert control["evidence"][len("system_profile."):] in proc.stdout


def test_init_quiet(tmp_path):
    proc = run_tool("main", "init", "-o", tmp_path / "t.json", "-q")
    assert_exit(proc, 0)
    assert proc.stderr == ""
    assert proc.stdout == ""


def test_untouched_template_scores_zero_and_is_undetermined(tmp_path):
    target = tmp_path / "template.json"
    assert_exit(run_tool("main", "init", "-o", target), 0)

    proc = run_tool("main", "evaluate", "-p", target, "-f", "json")
    assert_exit(proc, 1)
    summary = json.loads(proc.stdout)["summary"]
    assert (summary["passed"], summary["total"]) == (0, 15)
    assert summary["pass_rate"] == 0.0

    proc = run_tool("main", "classify", "-p", target, "-f", "json")
    assert_exit(proc, 0)
    classification = json.loads(proc.stdout)["classification"]
    assert classification["tier"] == "undetermined"
    assert classification["warnings"] == []
    assert "risk_tier '" not in proc.stderr

    proc = run_tool("main", "report", "-p", target, "-f", "json")
    assert_exit(proc, 1)
    report = json.loads(proc.stdout)
    assert report["summary"]["indicative_tier"] == "undetermined"
    assert report["summary"]["passed"] == 0


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------

def test_report_json_structure():
    proc = run_tool("main", "report", "-f", "json", epoch=True)
    assert_exit(proc, 0)
    report = json.loads(proc.stdout)
    assert list(report) == ["metadata", "summary", "evaluation", "classification"]
    summary = report["summary"]
    assert summary["evidence_coverage"] == 93.3
    assert summary["weighted_score"] == 94.7
    assert summary["passed"] == 14 and summary["total"] == 15
    assert summary["blocking_failures"] == 0
    assert summary["status"] == "no_blocking_gaps"
    assert summary["indicative_tier"] == "minimal"
    assert summary["tier_basis"] == "declared"
    assert summary["recommendation"] == (
        "No blocking gaps in this self-assessment. Review again when the system changes."
    )
    assert len(report["evaluation"]["controls"]) == 15
    assert report["classification"]["article_evidence"] == []


@pytest.mark.parametrize("profile, code, recommendation", [
    (fixture_path("social_scoring.json"), 3,
     "Possible prohibited practice under Art. 5 of the EU AI Act (Art. 5(1)(c)). "
     "Do not deploy until this has been reviewed by counsel."),
    (CV_SCREENING, 1, "Close 1 blocking gap(s) (severity high or above) before production use."),
    (SAMPLE_PROFILE, 0, "No blocking gaps in this self-assessment. Review again when the system changes."),
    (fixture_path("high_declared_no_screen.json"), 0,
     "Indicative high-risk system: review the evidence indicators by article and plan for obligations that "
     "apply from 2027-12-02 (Annex III) or 2028-08-02 (Annex I)."),
], ids=["unacceptable", "blocking", "otherwise", "high"])
def test_report_recommendation_and_exit_code(profile, code, recommendation):
    proc = run_tool("main", "report", "-p", profile, "-f", "json")
    assert_exit(proc, code)
    assert json.loads(proc.stdout)["summary"]["recommendation"] == recommendation
    table = run_tool("main", "report", "-p", profile)
    assert recommendation in table.stdout


def test_report_undetermined_recommendation(tmp_path):
    profile = load_fixture("all_pass.json")
    del profile["risk_tier"], profile["risk_tier_rationale"]
    path = write_json(tmp_path / "no_tier.json", profile)
    proc = run_tool("main", "report", "-p", path, "-f", "json")
    assert_exit(proc, 0)
    assert json.loads(proc.stdout)["summary"]["recommendation"] == (
        "Risk tier undetermined: classify the system and record risk_tier in the profile."
    )
    assert "undetermined" in proc.stderr


def test_report_shows_article_evidence_only_for_high_tier():
    for fmt in ("table", "markdown"):
        high = run_tool("main", "report", "-p", CV_SCREENING, "-f", fmt).stdout
        assert EVIDENCE_HEADING in high
        assert "2 of 3 mapped controls have evidence" in high
        assert "not covered by this catalog" in high
        assert "GOV-13 FAIL" in high
        assert EVIDENCE_HEADING not in run_tool("main", "report", "-f", fmt).stdout
    proc = run_tool("main", "report", "-p", CV_SCREENING)
    assert "indicative high-risk system with failed controls mapped to Arts. 9-15: GOV-13" in proc.stderr


def test_classify_output_lists_reasons_obligations_and_notes():
    proc = run_tool("main", "classify", "-p", SUPPORT_CHATBOT, "-f", "markdown")
    assert_exit(proc, 0)
    text = proc.stdout
    assert "LIMITED (keyword screen)" in text
    assert "matched 'chatbot' in system_description" in text
    assert "Art. 50(1) (provider; applies from 2026-08-02)" in text
    assert "Art. 50(2) (provider; applies from 2026-08-02)" in text
    assert "Chapter V (Arts. 51 to 56) have applied since 2 August 2025" in text
    assert "until 2 August 2027 (Art. 111(3))" in text
    assert "Art. 4 (provider and deployer; applies from 2025-02-02)" in text


# ---------------------------------------------------------------------------
# Batch
# ---------------------------------------------------------------------------

LONG_NAME = "A very long system name that goes well beyond the thirty character table limit"


def make_batch(directory, include=("sample", "cv", "social", "broken", "array", "long", "numeric")):
    directory.mkdir(exist_ok=True)
    sources = {
        "sample": ("a_sample.json", lambda p: shutil.copy(SAMPLE_PROFILE, p)),
        "cv": ("b_cv.json", lambda p: shutil.copy(CV_SCREENING, p)),
        "social": ("c_social.json", lambda p: shutil.copy(fixture_path("social_scoring.json"), p)),
        "broken": ("d_broken.json", lambda p: write_text(p, "{broken")),
        "array": ("e_array.json", lambda p: write_text(p, "[]")),
        "long": ("f_long.json", lambda p: write_json(p, dict(load_fixture("all_pass.json"), system_name=LONG_NAME))),
        "numeric": ("g_numeric.json", lambda p: write_json(p, dict(load_fixture("all_pass.json"), system_name=42))),
    }
    for key in include:
        name, make = sources[key]
        make(directory / name)
    write_text(directory / "notes.txt", "not a profile")
    return directory


def test_batch_json(tmp_path):
    batch = make_batch(tmp_path / "batch")
    proc = run_tool("main", "evaluate", "--batch", batch, "-f", "json", epoch=True)
    assert_exit(proc, 4)
    report = json.loads(proc.stdout)
    assert list(report) == ["metadata", "batch_results", "errors"]
    rows = report["batch_results"]
    assert [r["profile"] for r in rows] == ["a_sample.json", "b_cv.json", "c_social.json", "d_broken.json",
                                           "e_array.json", "f_long.json", "g_numeric.json"]
    errors = [r for r in rows if "error" in r]
    assert [e["profile"] for e in errors] == ["d_broken.json", "e_array.json"]
    assert report["errors"] == errors
    assert "invalid JSON" in errors[0]["error"]
    assert "must be a JSON object" in errors[1]["error"]
    by_name = {r["profile"]: r for r in rows}
    assert by_name["f_long.json"]["system_name"] == LONG_NAME
    assert by_name["g_numeric.json"]["system_name"] == "42"
    cv = by_name["b_cv.json"]
    for key in ("profile", "system_name", "pass_rate", "weighted_score", "passed", "failed", "blocking_failures",
                "failed_controls", "risk_tier", "tier_basis"):
        assert key in cv
    assert cv["failed_controls"] == ["GOV-06", "GOV-13", "GOV-15"]
    assert cv["blocking_failures"] == 1
    assert (cv["risk_tier"], cv["tier_basis"]) == ("high", "declared")
    assert by_name["c_social.json"]["risk_tier"] == "unacceptable"
    assert by_name["c_social.json"]["tier_basis"] == "keyword_screen"
    meta = report["metadata"]
    assert meta["generated_at"] == FIXED_TIMESTAMP
    assert meta["disclaimer"] == DISCLAIMER
    assert meta["profiles_found"] == 7
    assert meta["profiles_with_errors"] == 2
    for line in ("d_broken.json", "e_array.json"):
        assert line in proc.stderr


def test_batch_text_formats(tmp_path):
    batch = make_batch(tmp_path / "batch")
    markdown = run_tool("main", "evaluate", "--batch", batch, "-f", "markdown")
    assert_exit(markdown, 4)
    assert LONG_NAME in markdown.stdout
    assert "d_broken.json" in markdown.stdout and "e_array.json" in markdown.stdout
    assert DISCLAIMER in markdown.stdout
    table = run_tool("main", "evaluate", "--batch", batch)
    assert LONG_NAME not in table.stdout
    assert LONG_NAME[:20] in table.stdout
    assert "..." in table.stdout
    assert "ERROR" in table.stdout


@pytest.mark.parametrize("include, code", [
    (("sample", "cv", "social", "broken"), 4),
    (("sample", "cv", "social"), 3),
    (("sample", "social"), 3),
    (("sample", "cv"), 1),
    (("sample", "long", "numeric"), 0),
    (("broken",), 4),
], ids=["error-wins", "unacceptable-over-blocking", "unacceptable", "blocking", "clean", "only-errors"])
def test_batch_exit_precedence(tmp_path, include, code):
    batch = make_batch(tmp_path / "batch", include)
    assert_exit(run_tool("main", "evaluate", "--batch", batch, "-q"), code)


def test_batch_fail_on_none(tmp_path):
    batch = make_batch(tmp_path / "batch", ("sample", "cv"))
    assert_exit(run_tool("main", "evaluate", "--batch", batch, "--fail-on", "none"), 0)
    batch2 = make_batch(tmp_path / "batch2", ("sample", "social"))
    assert_exit(run_tool("main", "evaluate", "--batch", batch2, "--fail-on", "none"), 3)


def test_batch_output_file(tmp_path):
    batch = make_batch(tmp_path / "batch", ("sample", "cv"))
    for name, check in (("batch.json", lambda t: json.loads(t)["batch_results"]),
                        ("batch.md", lambda t: t.startswith("# AI governance batch evaluation")),
                        ("batch.txt", lambda t: t.startswith("AI GOVERNANCE BATCH EVALUATION"))):
        target = tmp_path / name
        proc = run_tool("evaluate", "--batch", batch, "-o", target)
        assert_exit(proc, 1)
        assert proc.stdout == ""
        assert f"Wrote {target}" in proc.stderr
        assert check(target.read_text(encoding="utf-8"))


def test_batch_filters_do_not_change_results(tmp_path):
    batch = make_batch(tmp_path / "batch", ("sample", "cv", "long"))
    plain = run_tool("main", "evaluate", "--batch", batch, "-f", "json", epoch=True)
    filtered = run_tool("main", "evaluate", "--batch", batch, "-f", "json", "--failed-only", "--severity",
                        "critical", epoch=True)
    assert plain.returncode == filtered.returncode == 1
    assert json.loads(plain.stdout) == json.loads(filtered.stdout)
    assert "do not change batch results" in filtered.stderr


def test_batch_empty_directory(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    proc = run_tool("main", "evaluate", "--batch", empty, "-f", "json")
    assert_exit(proc, 0)
    assert json.loads(proc.stdout)["batch_results"] == []
    assert "no JSON profiles found" in proc.stderr


def test_batch_missing_directory(tmp_path):
    proc = run_tool("main", "evaluate", "--batch", tmp_path / "nope")
    assert_exit(proc, 4)
    assert proc.stdout == ""


def test_batch_of_bundled_examples():
    proc = run_tool("main", "evaluate", "--batch", "examples/profiles", "-f", "json")
    assert_exit(proc, 1)
    rows = {r["profile"]: r for r in json.loads(proc.stdout)["batch_results"]}
    assert rows["cv-screening.json"]["risk_tier"] == "high"
    assert rows["support-chatbot.json"]["risk_tier"] == "limited"
    assert rows["support-chatbot.json"]["tier_basis"] == "keyword_screen"


# ---------------------------------------------------------------------------
# Hygiene
# ---------------------------------------------------------------------------

def test_commands_leave_no_files_behind(tmp_path):
    before = sorted(p.name for p in tmp_path.iterdir())
    for script, prefix in DOCUMENT_COMMANDS:
        run_tool(script, *prefix, "-f", "json", cwd=tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == before
    assert SRC.exists() and REPO.exists()


# ---------------------------------------------------------------------------
# Broken pipes and quoted profile text
# ---------------------------------------------------------------------------

def _run_with_closed_stdout(*args):
    """Run main.py with standard output connected to a pipe whose reader has
    already gone (like `| head` after it stopped reading)."""
    read_end, write_end = os.pipe()
    os.close(read_end)
    try:
        return subprocess.run([sys.executable, "-B", str(SCRIPTS["main"])] + [str(a) for a in args],
                              stdout=write_end, stderr=subprocess.PIPE, cwd=str(REPO), env=base_env(),
                              timeout=120)
    finally:
        os.close(write_end)


@pytest.mark.parametrize("args, code, warning", [
    (["evaluate"], 0, None),
    (["report", "-p", CV_SCREENING], 1, None),
    (["evaluate", "-p", CV_SCREENING, "-f", "json"], 1, None),
    (["classify", "-p", fixture_path("social_scoring.json")], 3, "indicative tier is unacceptable"),
    (["classify", "-p", fixture_path("invalid_tier.json")], 0, "risk_tier 'very high' is not one of"),
])
def test_broken_pipe_keeps_exit_code_and_warnings(args, code, warning):
    proc = _run_with_closed_stdout(*args)
    stderr = proc.stderr.decode("utf-8", "replace")
    assert proc.returncode == code, stderr
    if warning:
        assert warning in stderr
    assert "Traceback" not in stderr
    assert "Exception ignored" not in stderr


def test_broken_pipe_in_init_verbose_is_not_success(tmp_path):
    proc = _run_with_closed_stdout("init", "-o", tmp_path / "t.json", "-v", "-q")
    assert proc.returncode == 1
    assert (tmp_path / "t.json").exists()


@pytest.mark.parametrize("command", ["classify", "report"])
@pytest.mark.parametrize("fmt", ["table", "markdown", "json"])
@pytest.mark.parametrize("fixture", ["injected_text.json", "declared_rationale_controls.json"])
def test_profile_text_cannot_inject_lines_or_escapes(command, fmt, fixture):
    """Newlines and control characters in quoted profile text (an invalid
    risk_tier, the rationale, the name and description) become spaces, so
    they cannot add Markdown headings or terminal escape sequences."""
    proc = run_tool("main", command, "-p", fixture_path(fixture), "-f", fmt)
    assert proc.returncode in (0, 1), proc.stderr
    # JSON keeps the profile's strings as data (control characters escaped,
    # U+2028 allowed), so only the text formats and stderr are line-checked.
    streams = [proc.stderr] if fmt == "json" else [proc.stdout, proc.stderr]
    for stream in streams:
        assert "\x1b" not in stream
        assert "\u2028" not in stream and "\u2029" not in stream and "\x85" not in stream
        for line in stream.splitlines():
            assert not line.lstrip("- ").startswith(("# Fake", "## Injected")), line
    if fmt == "json":
        assert "\x1b" not in proc.stdout
        json.loads(proc.stdout)
    if fixture == "injected_text.json":
        warning = next(line for line in proc.stderr.splitlines() if "risk_tier '" in line)
        assert warning.startswith("warning: risk_tier 'x ## Injected heading [31m")
        assert "...' is not one of" in warning
