"""Shared helpers, paths and data for the test suite.

The modules in src/ are imported directly (src/ is put on sys.path), and the
command-line tools are run as subprocesses with the current interpreter, so
the tests exercise exactly what a user runs.

CLASSIFIER_CORPUS is imported by test_classifier.py and test_parity.py.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

import pytest
import yaml

TESTS_DIR = Path(__file__).resolve().parent
REPO = TESTS_DIR.parent
SRC = REPO / "src"
TOOLS = REPO / "tools"
FIXTURES = TESTS_DIR / "fixtures"
CONTROLS_YAML = REPO / "controls" / "controls.yaml"
SAMPLE_PROFILE = SRC / "sample_system_profile.json"
EXAMPLE_PROFILES = REPO / "examples" / "profiles"
CV_SCREENING = EXAMPLE_PROFILES / "cv-screening.json"
SUPPORT_CHATBOT = EXAMPLE_PROFILES / "support-chatbot.json"

# Never leave __pycache__ directories in src/ or tools/, even without -B.
sys.dont_write_bytecode = True
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import catalog as catalog_module  # noqa: E402

DISCLAIMER = catalog_module.DISCLAIMER

# 2026-11-28T00:00:00Z
FIXED_EPOCH = "1795824000"
FIXED_TIMESTAMP = "2026-11-28T00:00:00Z"

SCRIPTS = {
    "main": SRC / "main.py",
    "evaluate": SRC / "evaluate_profile.py",
    "classify": SRC / "risk_tier.py",
    "validate": SRC / "validate_controls.py",
    "build_catalog": TOOLS / "build_catalog.py",
    "regen_examples": TOOLS / "regen_examples.py",
}

# Words that must never appear in any output (the tool does not give legal verdicts).
FORBIDDEN_PHRASES = [
    "compliant",
    "COMPLIANT",
    "compliance rate",
    "Compliance Status",
    "meets baseline governance requirements",
    "EU AI Act Ready",
    "minimum compliance threshold",
    "No specific EU AI Act obligations",
]

# Classifier corpus: (case id, profile text fields, expected tier, expected
# category of the deciding indicator, expected ref of that indicator).
# The first block are false-positive probes from the review: substrings of
# indicator words, or harmless phrases next to indicator vocabulary.
CLASSIFIER_CORPUS = [
    # --- false-positive probes -------------------------------------------------
    ("ml-powered-routing", {"system_description": "ML-powered ticket routing"}, "undetermined", None, None),
    ("three-weekly-throughput", {"system_description": "Three weekly through-put reports"}, "undetermined", None, None),
    ("visa-card-payments", {"system_description": "Visa card payments"}, "undetermined", None, None),
    ("tennis-court-booking", {"system_description": "Tennis court booking"}, "undetermined", None, None),
    ("water-cooler-chat", {"system_description": "Water cooler chat"}, "undetermined", None, None),
    ("power-bi-dashboard", {"system_description": "Power BI dashboard"}, "undetermined", None, None),
    ("hr-hours-tracking", {"system_description": "Hours tracking for the HR team"}, "undetermined", None, None),
    ("policies-search", {"system_description": "Searches internal policies and procedures"}, "undetermined", None, None),
    ("price-scraping", {"system_description": "Scraping product prices from retailer websites"},
     "undetermined", None, None),
    ("phrase-split-across-fields", {"system_name": "Social", "system_description": "scoring engine"},
     "undetermined", None, None),
    ("education-content-chatbot", {"system_description": "Education content chatbot"},
     "limited", "transparency", "50(1)"),
    ("face-swap-filter", {"system_description": "Face swap filter for a photo app"},
     "limited", "transparency", "50(4)"),
    ("emotion-split-across-fields",
     {"system_name": "Emotion recognition kiosk", "system_description": "Used in the workplace canteen"},
     "high", "annex_iii", "Annex III point 1"),
    # Ordinary ML and business descriptions that contain generic words once
    # used as Annex III phrases (performance review, task allocation,
    # admissions, grading, police, election, health insurance, hiring, ...).
    ("model-performance-review",
     {"system_description": "Generates the weekly model performance review for the ML platform team"},
     "undetermined", None, None),
    ("warehouse-robot-tasks", {"system_description": "Task allocation for warehouse robots"},
     "undetermined", None, None),
    ("hospital-admissions-forecast", {"system_description": "Forecasts hospital admissions to plan bed capacity"},
     "undetermined", None, None),
    ("icu-admission-decisions", {"system_description": "Predicts ICU admission decisions"},
     "undetermined", None, None),
    ("produce-grading", {"system_description": "Grading of produce quality on the packing line"},
     "undetermined", None, None),
    ("police-reports-for-claims", {"system_description": "Summarises police reports for insurance claims handlers"},
     "undetermined", None, None),
    ("election-night-dashboard", {"system_description": "Election night results dashboard for a news site"},
     "undetermined", None, None),
    ("hr-benefits-assistant",
     {"system_description": "HR benefits assistant that answers employee questions about health insurance and pension"},
     "undetermined", None, None),
    ("card-dispute-assistant", {"system_description": "Customer dispute resolution assistant for card payments"},
     "undetermined", None, None),
    ("it-emergency-runbooks", {"system_description": "Emergency response runbook generator for IT outages"},
     "undetermined", None, None),
    ("equipment-hiring", {"system_description": "Equipment hiring platform for builders"},
     "undetermined", None, None),
    # --- true positives --------------------------------------------------------
    ("cv-screening", {"system_description": "CV screening for open roles"}, "high", "annex_iii", "Annex III point 4"),
    ("resume-screening-accents", {"system_description": "Résumé screening service"},
     "high", "annex_iii", "Annex III point 4"),
    ("credit-scoring", {"system_description": "Credit scoring for consumer loans"},
     "high", "annex_iii", "Annex III point 5"),
    ("exam-proctoring", {"system_description": "Exam proctoring for online university tests"},
     "high", "annex_iii", "Annex III point 3"),
    ("electricity-grid", {"system_description": "Load forecasting for the electricity grid operator"},
     "high", "annex_iii", "Annex III point 2"),
    ("patient-triage", {"system_description": "Patient triage in the emergency department"},
     "high", "annex_iii", "Annex III point 5"),
    ("recruiting-chatbot", {"system_description": "Recruiting chatbot for candidates"},
     "high", "annex_iii", "Annex III point 4"),
    ("credit-score-in-data-inventory", {"data_inventory": [{"name": "credit scores"}]},
     "high", "annex_iii", "Annex III point 5"),
    ("emotion-recognition-workplace", {"system_description": "Emotion recognition in the workplace"},
     "unacceptable", "prohibited", "5(1)(f)"),
    ("nudifier-app", {"system_description": "Nudifier app"}, "unacceptable", "prohibited", "5(1)(ba)"),
    ("csam", {"system_description": "Image generator misused to produce CSAM"},
     "unacceptable", "prohibited", "5(1)(bb)"),
    ("social-scoring-prose", {"system_description": "Performs social scoring of citizens"},
     "unacceptable", "prohibited", "5(1)(c)"),
    ("social-scoring-snake-case", {"data_inventory": ["social_scoring"]},
     "unacceptable", "prohibited", "5(1)(c)"),
    ("social-scoring-in-name", {"system_name": "SOCIAL-SCORING engine"}, "unacceptable", "prohibited", "5(1)(c)"),
    ("predictive-policing", {"system_description": "Predicts criminal offenses from personality traits"},
     "unacceptable", "prohibited", "5(1)(d)"),
    ("face-scraping", {"system_description": "Scrapes facial images from social media to build a face database"},
     "unacceptable", "prohibited", "5(1)(e)"),
    ("biometric-categorisation", {"system_description": "Biometric categorisation that infers ethnicity from photos"},
     "unacceptable", "prohibited", "5(1)(g)"),
    ("realtime-rbi", {"system_description": "Real-time facial recognition in public spaces for police"},
     "unacceptable", "prohibited", "5(1)(h)"),
    ("intended-purpose-only", {"system_description": "Ranking service", "intended_purpose": "Hiring decisions"},
     "high", "annex_iii", "Annex III point 4"),
    # Qualified phrases that replaced the generic words above.
    ("employee-performance-reviews", {"system_description": "Employee performance reviews with AI-generated ratings"},
     "high", "annex_iii", "Annex III point 4"),
    ("allocates-tasks-to-workers", {"system_description": "Allocates tasks to workers based on their behaviour"},
     "high", "annex_iii", "Annex III point 4"),
    ("university-admissions", {"system_description": "University admissions screening"},
     "high", "annex_iii", "Annex III point 3"),
    ("exam-grading", {"system_description": "Automated exam grading for schools"},
     "high", "annex_iii", "Annex III point 3"),
    ("health-insurance-pricing", {"system_description": "Health insurance pricing model"},
     "high", "annex_iii", "Annex III point 5"),
    ("police-investigations", {"system_description": "Prioritises leads in police investigations"},
     "high", "annex_iii", "Annex III point 6"),
    ("influence-elections", {"system_description": "Micro-targeted ads to influence elections"},
     "high", "annex_iii", "Annex III point 8"),
    # --- Unicode: compatibility forms and combining marks normalise to ASCII ---
    ("unicode-compatibility-forms", {"system_description": "Crédit ſcoring for ﬁnance teams (ＣＶ)"},
     "high", "annex_iii", "Annex III point 5"),
    ("dotted-capital-i", {"system_name": "SOCİAL SCORİNG"}, "unacceptable", "prohibited", "5(1)(c)"),
]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def load_json(path: Any) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path: Any, data: Any) -> Path:
    path = Path(path)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    return path


def write_text(path: Any, text: str) -> Path:
    path = Path(path)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return path


def fixture_path(name: str) -> Path:
    path = FIXTURES / name
    assert path.exists(), f"missing fixture {path}"
    return path


def load_fixture(name: str) -> Dict[str, Any]:
    return load_json(fixture_path(name))


def fixture_files() -> list:
    return sorted(FIXTURES.glob("*.json"))


def base_env(extra: Optional[Dict[str, str]] = None, drop: Sequence[str] = ()) -> Dict[str, str]:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("SOURCE_DATE_EPOCH", None)
    for key in drop:
        env.pop(key, None)
    if extra:
        env.update(extra)
    return env


def run_tool(script: str, *args: Any, cwd: Any = None, env: Optional[Dict[str, str]] = None,
             epoch: bool = False, encoding: Optional[str] = "utf-8",
             timeout: int = 120) -> subprocess.CompletedProcess:
    """Run one of SCRIPTS with the current interpreter (-B: no bytecode).

    Returns the CompletedProcess with text stdout/stderr (decoded as UTF-8)
    or bytes when encoding is None.
    """
    extra = dict(env or {})
    if epoch:
        extra.setdefault("SOURCE_DATE_EPOCH", FIXED_EPOCH)
    command = [sys.executable, "-B", str(SCRIPTS[script])] + [str(a) for a in args]
    kwargs: Dict[str, Any] = {}
    if encoding is not None:
        kwargs.update(text=True, encoding=encoding, errors="strict")
    return subprocess.run(
        command, cwd=str(cwd or REPO), env=base_env(extra), capture_output=True,
        timeout=timeout, **kwargs,
    )


def assert_exit(proc: subprocess.CompletedProcess, code: int) -> None:
    assert proc.returncode == code, (
        f"expected exit {code}, got {proc.returncode}\n--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}"
    )


def assert_no_traceback(proc: subprocess.CompletedProcess) -> None:
    stderr = proc.stderr if isinstance(proc.stderr, str) else proc.stderr.decode("utf-8", "replace")
    assert "Traceback" not in stderr, stderr


def assert_clean_output(text: str) -> None:
    """No forbidden verdict words and no emoji in a document."""
    for phrase in FORBIDDEN_PHRASES:
        assert phrase not in text, f"forbidden phrase {phrase!r} in output"
    for ch in text:
        code = ord(ch)
        assert not (0x1F000 <= code <= 0x1FAFF or 0x2600 <= code <= 0x27BF or code in (0x2705, 0x274C, 0x26A0)), (
            f"emoji or pictograph U+{code:04X} in output"
        )


def write_catalog(directory: Path, mutate=None, name: str = "controls.yaml") -> Path:
    """Copy controls/controls.yaml into directory, after mutate(data) has
    changed the parsed catalog in place (its return value is ignored).

    eu_ai_act.yaml and nist_ai_rmf_1_0.yaml are not copied: the loaders fall
    back to the repository's controls directory.
    """
    with open(CONTROLS_YAML, "r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    if mutate is not None:
        mutate(data)
    path = Path(directory) / name
    with open(path, "w", encoding="utf-8") as handle:
        yaml.safe_dump(data, handle, sort_keys=False, allow_unicode=True)
    return path


def control_by_id(data: Dict[str, Any], cid: str) -> Dict[str, Any]:
    for control in data["controls"]:
        if control.get("id") == cid:
            return control
    raise KeyError(cid)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def cat() -> Dict[str, Any]:
    """The bundled catalog, loaded once."""
    return catalog_module.load_catalog()


@pytest.fixture(scope="session")
def eu(cat) -> Dict[str, Any]:
    return cat["eu"]


@pytest.fixture(scope="session")
def controls(cat):
    return cat["controls"]


@pytest.fixture(scope="session")
def raw_catalog() -> Dict[str, Any]:
    with open(CONTROLS_YAML, "r", encoding="utf-8") as handle:
        return yaml.safe_load(handle)


@pytest.fixture(scope="session")
def template(controls) -> Dict[str, Any]:
    return catalog_module.profile_template(controls)
