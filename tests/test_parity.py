"""Python and the web engine (docs/engine.js + docs/catalog.js) give the same results.

Runs tests/js/parity_harness.js with Node once for every profile: the
fixtures in tests/fixtures, the bundled sample and example profiles, the
untouched init template and every case of the classifier corpus. Skipped
when node is not on PATH or docs/engine.js does not exist.
"""

import json
import shutil
import subprocess

import pytest

from conftest import (
    CLASSIFIER_CORPUS, EXAMPLE_PROFILES, REPO, SAMPLE_PROFILE, TESTS_DIR, fixture_files, write_json,
)

import catalog as catalog_module
import evaluate_profile as ev
import risk_tier as rt

NODE = shutil.which("node")
ENGINE_JS = REPO / "docs" / "engine.js"
CATALOG_JS = REPO / "docs" / "catalog.js"
HARNESS = TESTS_DIR / "js" / "parity_harness.js"

pytestmark = [
    pytest.mark.skipif(NODE is None, reason="node is not on PATH"),
    pytest.mark.skipif(not ENGINE_JS.exists(), reason="docs/engine.js does not exist yet"),
]

FILE_PROFILES = [(p.name, p) for p in fixture_files()]
FILE_PROFILES.append(("sample_system_profile.json", SAMPLE_PROFILE))
FILE_PROFILES += [(f"examples/{p.name}", p) for p in sorted(EXAMPLE_PROFILES.glob("*.json"))]
CORPUS_NAMES = [f"corpus:{case[0]}" for case in CLASSIFIER_CORPUS]
PROFILE_NAMES = [name for name, _ in FILE_PROFILES] + ["init-template"] + CORPUS_NAMES

SUMMARY_KEYS = ["total", "passed", "failed", "pass_rate", "weighted_score", "blocking_failures",
                "blocking_controls", "failed_controls", "status", "by_severity"]
REQUIRED_API = ["normalizeText", "phraseIn", "cleanText", "parseProfile", "truthy", "getPath", "evaluateControls",
                "calculateScores", "classify", "articleEvidence", "recommendation"]

# Profile texts the CLI rejects with exit code 4 (catalog.load_profile raises
# InputError); the web engine's parseProfile must reject them too. The last
# entries are accepted by both.
DEPTH = catalog_module.MAX_JSON_DEPTH
INPUT_CASES = [
    ("number-out-of-range", '{"owner": 1e400}', False),
    ("negative-number-out-of-range", '{"owner": -2e308}', False),
    ("integer-out-of-range", '{"owner": 1' + "0" * 400 + "}", False),
    ("nan", '{"owner": NaN}', False),
    ("lone-high-surrogate", '{"system_name": "bad \\ud800 name"}', False),
    ("lone-low-surrogate-key", '{"\\udc00": "x"}', False),
    ("too-deep", '{"logging": ' + "[" * DEPTH + "]" * DEPTH + "}", False),
    ("far-too-deep", '{"logging": ' + "[" * 5000 + "]" * 5000 + "}", False),
    ("trailing-comma", '{"owner": "x",}', False),
    ("top-level-array", "[]", False),
    ("deepest-allowed", '{"logging": ' + "[" * (DEPTH - 1) + "]" * (DEPTH - 1) + "}", True),
    ("surrogate-pair", '{"system_name": "emoji \\ud83d\\ude00"}', True),
    ("largest-double", '{"owner": 1.7976931348623157e308}', True),
]


@pytest.fixture(scope="module")
def profile_paths(tmp_path_factory, template):
    """name -> path of a JSON profile."""
    directory = tmp_path_factory.mktemp("parity")
    paths = dict(FILE_PROFILES)
    paths["init-template"] = write_json(directory / "init-template.json", template)
    for (case_id, fields, *_rest), name in zip(CLASSIFIER_CORPUS, CORPUS_NAMES):
        paths[name] = write_json(directory / f"corpus-{case_id}.json", fields)
    return paths


@pytest.fixture(scope="module")
def node_output(profile_paths):
    names = list(profile_paths)
    command = [NODE, str(HARNESS), str(REPO)] + [str(profile_paths[name]) for name in names]
    proc = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert proc.returncode == 0, f"parity harness failed:\n{proc.stderr}"
    data = json.loads(proc.stdout)
    results = data["results"]
    assert len(results) == len(names)
    return {"api": data["engine_api"], "results": dict(zip(names, results))}


def python_result(cat, path):
    """The structure the harness prints, computed with the Python modules."""
    profile = catalog_module.load_profile(path)
    results = ev.evaluate_controls(cat["controls"], profile)
    scores = {fail_on: ev.calculate_scores(results, fail_on) for fail_on in catalog_module.FAIL_ON_CHOICES}
    classification = rt.classify(profile, cat["eu"], results)
    data = {
        "controls": [{"id": r["id"], "passed": r["passed"], "severity": r["severity"],
                      "evidence_path": r["evidence_path"]} for r in results],
        "scores": scores,
        "classification": classification,
        "recommendation": rt.recommendation(scores["high"], classification, cat["eu"]),
    }
    return json.loads(json.dumps(data))  # same number/key types as the parsed Node output


def indicator_view(classification):
    return [(i["category"], i["ref"], i["phrase"], i["phrases"], i["field"]) for i in classification["indicators"]]


def test_engine_exports_the_required_api(node_output):
    missing = [name for name in REQUIRED_API if name not in node_output["api"]]
    assert missing == []


@pytest.mark.parametrize("name", PROFILE_NAMES)
def test_parity_core(cat, profile_paths, node_output, name):
    """Per-control results, scores, tier, basis, indicators and obligation refs."""
    js = node_output["results"][name]
    assert "error" not in js, js.get("error")
    py = python_result(cat, profile_paths[name])

    assert [(c["id"], c["passed"]) for c in js["controls"]] == [(c["id"], c["passed"]) for c in py["controls"]]
    for fail_on, py_scores in py["scores"].items():
        js_scores = js["scores"][fail_on]
        for key in SUMMARY_KEYS:
            assert js_scores[key] == py_scores[key], f"{fail_on}: {key}"

    jc, pc = js["classification"], py["classification"]
    for key in ("tier", "basis", "declared_tier", "screen_tier"):
        assert jc[key] == pc[key], key
    assert indicator_view(jc) == indicator_view(pc)
    assert [o["ref"] for o in jc["obligations"]] == [o["ref"] for o in pc["obligations"]]


@pytest.mark.parametrize("name", PROFILE_NAMES)
def test_parity_full(cat, profile_paths, node_output, name):
    """Everything else the web app shows: reasons, warnings, notes, obligation
    details, evidence by article, the recommendation and the full scores."""
    js = node_output["results"][name]
    py = python_result(cat, profile_paths[name])
    assert js["controls"] == py["controls"]
    assert js["scores"] == py["scores"]
    jc, pc = js["classification"], py["classification"]
    for key in ("reasons", "warnings", "notes", "obligations", "indicators", "article_evidence"):
        assert jc.get(key) == pc.get(key), key
    assert jc == pc
    assert js["recommendation"] == py["recommendation"]


def test_parity_covers_every_tier(cat, profile_paths):
    tiers = {python_result(cat, path)["classification"]["tier"] for path in profile_paths.values()}
    assert tiers == {"unacceptable", "high", "limited", "minimal", "undetermined"}


def test_parity_rejects_the_same_inputs(tmp_path):
    """Inputs the CLI rejects as input errors are rejected by the web engine,
    and the inputs it accepts are accepted, so the two never disagree on
    whether a profile can be evaluated."""
    paths = []
    for name, text, _ok in INPUT_CASES:
        path = tmp_path / f"{name}.json"
        path.write_text(text, encoding="utf-8")
        paths.append(path)
    proc = subprocess.run([NODE, str(HARNESS), str(REPO)] + [str(p) for p in paths],
                          capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert proc.returncode == 0, proc.stderr
    js_results = json.loads(proc.stdout)["results"]
    for (name, _text, ok), path, js in zip(INPUT_CASES, paths, js_results):
        try:
            catalog_module.load_profile(path)
            py_ok = True
        except catalog_module.InputError:
            py_ok = False
        assert py_ok is ok, f"{name}: Python accepted={py_ok}"
        assert ("error" not in js) is ok, f"{name}: JavaScript result {js.get('error')}"
