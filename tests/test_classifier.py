"""Classifier: normalisation, keyword screen, declared tier, obligations, article evidence."""

import copy

import pytest

from conftest import (
    CLASSIFIER_CORPUS, CV_SCREENING, SAMPLE_PROFILE, SUPPORT_CHATBOT, assert_clean_output, load_fixture,
    load_json,
)

import catalog as catalog_module
import evaluate_profile as ev
import risk_tier as rt
from catalog import normalize_text, phrase_in

RESULT_KEYS = {"tier", "basis", "declared_tier", "screen_tier", "indicators", "reasons", "obligations",
               "warnings", "notes"}
TIERS = {"unacceptable", "high", "limited", "minimal", "undetermined"}
HIGH_PROVIDER_REFS = ["9", "10", "11", "12", "13", "14", "15", "17", "18", "19", "43", "47", "48", "49", "72", "73"]
HIGH_DEPLOYER_REFS = ["26", "27", "86"]
HIGH_REFS = HIGH_PROVIDER_REFS + HIGH_DEPLOYER_REFS
DUAL_DATE = "2027-12-02 (Annex III) or 2028-08-02 (Annex I)"
BASELINE_NOTE = ("EU AI Act baseline: Regulation (EU) 2024/1689, as amended by Regulation (EU) 2026/1744, "
                 "reviewed 2026-11-28.")
GPAI_NOTE = ("If you place a general-purpose AI model on the market, the obligations in Chapter V (Arts. 51 to 56) "
             "have applied since 2 August 2025; models placed on the market before that date have until "
             "2 August 2027 (Art. 111(3)).")
UNDETERMINED_REASON = ("No indicators found. This does not mean the system is minimal risk: classify it manually "
                       "and record risk_tier (and risk_tier_rationale) in the profile.")


def refs(classification):
    return [o["ref"] for o in classification["obligations"]]


def indicator_refs(classification, category=None):
    return [i["ref"] for i in classification["indicators"] if category is None or i["category"] == category]


# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("ML-powered", "ml powered"),
    ("Résumé_Screening", "resume screening"),
    ("  Social   SCORING!! ", "social scoring"),
    ("ＣＶ screening", "cv screening"),           # full-width letters (NFKD)
    ("naïve café", "naive cafe"),
    ("through-put", "through put"),
    ("a/b\\c.d", "a b c d"),
    ("数据 → shortlist", "shortlist"),
    ("", ""),
    ("---", ""),
])
def test_normalize_text(text, expected):
    assert normalize_text(text) == expected


@pytest.mark.parametrize("value", [None, 42, 1.5, True, ["social scoring"], {"a": "b"}])
def test_normalize_text_non_strings(value):
    assert normalize_text(value) == ""


@pytest.mark.parametrize("text, phrase, expected", [
    ("ml powered ticket routing", "power", False),
    ("ml powered ticket routing", "ml powered", True),
    ("three weekly reports", "hr", False),
    ("hr team", "hr", True),
    ("customer service chatbot", "chatbot", True),
    ("customer service chatbots", "chatbot", False),
    ("social scoring", "social_scoring", True),     # the phrase is normalised too
    ("social scoring", "Social-Scoring", True),
    ("social scoring", "", False),
    ("", "social scoring", False),
])
def test_phrase_in_matches_whole_words(text, phrase, expected):
    assert phrase_in(text, phrase) is expected


def test_reference_phrases_are_pre_normalised(eu):
    """Every indicator phrase in eu_ai_act.yaml is already in normalised form."""
    for key in ("prohibited_practices", "annex_iii_areas", "transparency_triggers"):
        for entry in eu[key]:
            indicators = entry["indicators"]
            phrases = list(indicators.get("any", []))
            for group in indicators.get("all_groups", []):
                phrases.extend(group)
            for phrase in phrases:
                assert normalize_text(phrase) == phrase, (key, phrase)


# ---------------------------------------------------------------------------
# Corpus
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("case_id, fields, tier, category, ref",
                         CLASSIFIER_CORPUS, ids=[c[0] for c in CLASSIFIER_CORPUS])
def test_classifier_corpus(eu, case_id, fields, tier, category, ref):
    result = rt.classify(dict(fields), eu)
    assert result["tier"] == tier
    assert result["screen_tier"] == tier
    assert result["basis"] == "keyword_screen"
    assert result["declared_tier"] is None
    if category is None:
        assert result["indicators"] == []
        assert result["reasons"] == [UNDETERMINED_REASON]
    else:
        first = next(i for i in result["indicators"] if i["category"] == category)
        assert first["ref"] == ref
        assert first["phrase"]
        assert first["field"] in ("system_name", "system_description", "intended_purpose") \
            or first["field"].startswith("data_inventory[")
    assert_clean_output(" ".join(result["reasons"] + result["warnings"] + result["notes"]))


def test_education_chatbot_is_limited_not_high(eu):
    result = rt.classify({"system_description": "Education content chatbot"}, eu)
    assert result["tier"] == "limited"
    assert indicator_refs(result) == ["50(1)"]
    assert refs(result) == ["4", "50(1)"]


def test_recruiting_chatbot_is_high_and_lists_art_50_1(eu):
    result = rt.classify({"system_description": "Recruiting chatbot for candidates"}, eu)
    assert result["tier"] == "high"
    assert indicator_refs(result, "annex_iii") == ["Annex III point 4"]
    assert indicator_refs(result, "transparency") == ["50(1)"]
    assert refs(result) == ["4"] + HIGH_REFS + ["50(1)"]
    art50 = next(o for o in result["obligations"] if o["ref"] == "50(1)")
    assert art50["duty_holder"] == "provider"
    assert art50["applies_from"] == "2026-08-02"


def test_indicator_record(eu):
    result = rt.classify({"system_name": "x", "system_description": "Screens job applicants for interview"}, eu)
    [indicator] = result["indicators"]
    assert indicator == {
        "category": "annex_iii",
        "ref": "Annex III point 4",
        "label": "Annex III point 4",
        "title": "Employment, workers' management and access to self-employment",
        "phrase": "job applicants",
        "phrases": ["job applicants"],
        "field": "system_description",
        "match": "any",
    }
    assert result["reasons"] == [
        "Annex III point 4 (Employment, workers' management and access to self-employment): "
        "matched 'job applicants' in system_description"
    ]


def test_all_groups_indicator_records_each_group(eu):
    result = rt.classify({"system_description": "Emotion recognition for employees in the workplace"}, eu)
    first = result["indicators"][0]
    assert first["category"] == "prohibited"
    assert first["ref"] == "5(1)(f)"
    assert first["label"] == "Art. 5(1)(f)"
    assert first["match"] == "all_groups"
    assert first["phrases"] == ["emotion recognition", "workplace"]
    assert first["phrase"] == "emotion recognition + workplace"


def test_all_groups_must_match_within_one_field(eu):
    result = rt.classify({"system_name": "Emotion recognition kiosk",
                          "system_description": "Used in the workplace canteen"}, eu)
    assert "5(1)(f)" not in indicator_refs(result)
    assert result["tier"] == "high"
    # Art. 50(3) duties are listed on top of the high-risk obligations
    assert refs(result)[-1] == "50(3)"


def test_phrase_never_spans_two_fields(eu):
    result = rt.classify({"system_name": "social", "system_description": "scoring"}, eu)
    assert result["tier"] == "undetermined"
    result = rt.classify({"data_inventory": ["social", "scoring"]}, eu)
    assert result["tier"] == "undetermined"


def test_screened_fields_order_and_labels(eu):
    profile = {
        "system_name": "credit scoring",
        "system_description": "credit scoring",
        "intended_purpose": "credit scoring",
        "data_inventory": ["credit scoring", {"name": "credit scoring", "category": "x"}, {"name": 5}, 7, None,
                           ["credit scoring"], {"title": "credit scoring"}],
        "other_field": "credit scoring",
    }
    result = rt.classify(profile, eu)
    assert [i["field"] for i in result["indicators"]] == [
        "system_name", "system_description", "intended_purpose", "data_inventory[0]", "data_inventory[1].name",
    ]


def test_null_and_number_text_fields_never_crash(eu):
    for value in (None, 0, 12345, 1.5, True, [], {}, [["hiring"]], [None, 3], {"text": "hiring"}):
        profile = {"system_name": value, "system_description": value, "intended_purpose": value,
                   "data_inventory": value}
        result = rt.classify(profile, eu)
        assert result["tier"] == "undetermined"
        assert set(result) >= RESULT_KEYS


def test_null_fields_fixture(eu):
    result = rt.classify(load_fixture("null_fields.json"), eu)
    assert result["tier"] == "high"
    assert [(i["ref"], i["field"]) for i in result["indicators"]] == [("Annex III point 5", "data_inventory[4].name")]
    assert result["warnings"] == []


def test_legacy_snake_case_tokens(eu):
    result = rt.classify(load_fixture("legacy_tokens.json"), eu)
    assert [(i["ref"], i["phrase"], i["field"]) for i in result["indicators"]] == [
        ("5(1)(c)", "social scoring", "data_inventory[0]"),
        ("Annex III point 5", "credit score", "system_description"),
        ("50(1)", "chat bot", "data_inventory[1].name"),
    ]
    assert result["tier"] == "unacceptable"


def test_unicode_profile(eu):
    result = rt.classify(load_fixture("unicode_text.json"), eu)
    assert result["tier"] == "high"
    assert result["indicators"][0]["phrase"] == "resume screening"
    assert result["warnings"] == [
        "risk_tier 'élevé →' is not one of unacceptable, high, limited, minimal; ignored"
    ]


# ---------------------------------------------------------------------------
# Declared tier
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("value, declared", [
    ("high", "high"),
    ("HIGH", "high"),
    ("  Limited \n", "limited"),
    ("minimal", "minimal"),
    ("Unacceptable", "unacceptable"),
])
def test_declared_tier_is_case_insensitive(eu, value, declared):
    result = rt.classify({"risk_tier": value}, eu)
    assert result["declared_tier"] == declared
    assert result["tier"] == declared
    assert result["basis"] == "declared"
    assert result["warnings"] == []
    assert result["reasons"][0] == f"Declared in profile: risk_tier = {declared}"


@pytest.mark.parametrize("value", [None, "", "   "])
def test_empty_declared_tier_gives_no_warning(eu, value):
    result = rt.classify({"risk_tier": value}, eu)
    assert result["declared_tier"] is None
    assert result["tier"] == "undetermined"
    assert result["warnings"] == []


def test_missing_declared_tier_gives_no_warning(eu):
    result = rt.classify({}, eu)
    assert result["declared_tier"] is None
    assert result["warnings"] == []


@pytest.mark.parametrize("value, shown", [
    ("very high", "'very high'"),
    ("undetermined", "'undetermined'"),
    ("prohibited", "'prohibited'"),
    ("High risk", "'High risk'"),
    # Other types are named, not echoed: Python and JavaScript print numbers
    # (2.0, 1e20, -0.0) and object key order differently.
    (2, "(a number)"),
    (2.0, "(a number)"),
    (1e20, "(a number)"),
    (True, "(a boolean)"),
    (["high"], "(an array)"),
    ({"tier": "high"}, "(an object)"),
])
def test_invalid_declared_tier_is_ignored_with_warning(eu, value, shown):
    result = rt.classify({"risk_tier": value, "system_description": "Customer service chatbot"}, eu)
    assert result["declared_tier"] is None
    assert result["basis"] == "keyword_screen"
    assert result["tier"] == "limited"
    assert result["warnings"] == [
        f"risk_tier {shown} is not one of unacceptable, high, limited, minimal; ignored"
    ]


def test_invalid_declared_tier_is_cleaned_and_shortened(eu):
    """Profile text quoted in a warning cannot add lines (Markdown headings) or
    terminal escape sequences, and a huge value is not echoed in full."""
    result = rt.classify({"risk_tier": "x\n## Injected heading\n\u001b[2J\u2028end"}, eu)
    assert result["warnings"] == [
        "risk_tier 'x ## Injected heading [2J end' is not one of unacceptable, high, limited, minimal; ignored"
    ]
    result = rt.classify({"risk_tier": "y" * 2_000_000}, eu)
    assert result["warnings"] == [
        f"risk_tier '{'y' * 77}...' is not one of unacceptable, high, limited, minimal; ignored"
    ]


def test_rationale_is_cleaned(eu):
    result = rt.classify({"risk_tier": "high",
                          "risk_tier_rationale": "ok\n\n# Fake heading\n\u001b[31mred\r\n"}, eu)
    assert result["reasons"][:2] == ["Declared in profile: risk_tier = high", "Rationale: ok # Fake heading [31mred"]
    for value in ("\n\t ", "\u0001\u0002", 5, None):
        result = rt.classify({"risk_tier": "high", "risk_tier_rationale": value}, eu)
        assert result["reasons"] == ["Declared in profile: risk_tier = high"]


@pytest.mark.parametrize("text, limit, expected", [
    ("plain", None, "plain"),
    ("  a\n\nb\tc  ", None, "a b c"),
    ("a\t b", None, "a  b"),  # only control characters are replaced; spaces are kept
    ("\u001b[31mred\u001b[0m", None, "[31mred [0m"),
    ("line\u2028sep\u2029para\u0085nel", None, "line sep para nel"),
    ("\u00a0\ufeffpadded\u3000", None, "padded"),
    ("abcdef", 6, "abcdef"),
    ("abcdefg", 6, "abc..."),
    ("\U0001F600" * 10, 5, "\U0001F600\U0001F600..."),
])
def test_clean_text(text, limit, expected):
    assert catalog_module.clean_text(text, limit) == expected


def test_declared_tier_wins_with_warning_when_screen_is_more_severe(eu):
    profile = load_fixture("declared_minimal_screen_high.json")
    result = rt.classify(profile, eu)
    assert result["tier"] == "minimal"
    assert result["basis"] == "declared"
    assert result["screen_tier"] == "high"
    assert result["warnings"] == [
        "Keyword screen matched 'job applicants' in system_description (Annex III point 4); "
        "the declared tier is 'minimal'. Check the classification."
    ]
    assert result["reasons"] == [
        "Declared in profile: risk_tier = minimal",
        "Rationale: We consider this a simple sorting tool.",
        "Keyword screen: Annex III point 4 (Employment, workers' management and access to self-employment): "
        "matched 'job applicants' in system_description",
    ]
    assert refs(result) == ["4", "95"]


def test_declared_high_with_prohibited_screen_warns(eu):
    result = rt.classify({"risk_tier": "high", "system_description": "Performs social scoring of citizens"}, eu)
    assert result["tier"] == "high"
    assert len(result["warnings"]) == 1
    assert "'social scoring' in system_description (Art. 5(1)(c))" in result["warnings"][0]
    assert "the declared tier is 'high'" in result["warnings"][0]


@pytest.mark.parametrize("declared, text", [
    ("high", "Customer service chatbot"),          # screen limited, less severe
    ("high", "Screens job applicants"),            # same tier
    ("limited", "Customer service chatbot"),
    ("minimal", "Weekly sales report"),            # screen undetermined
    ("unacceptable", "Screens job applicants"),
])
def test_no_warning_when_screen_is_not_more_severe(eu, declared, text):
    result = rt.classify({"risk_tier": declared, "system_description": text}, eu)
    assert result["tier"] == declared
    assert result["warnings"] == []


def test_declared_reasons_without_rationale(eu):
    result = rt.classify({"risk_tier": "limited", "risk_tier_rationale": "   "}, eu)
    assert result["reasons"] == ["Declared in profile: risk_tier = limited"]


# ---------------------------------------------------------------------------
# Obligations and notes
# ---------------------------------------------------------------------------

def test_art_4_is_always_first(eu):
    for profile in ({}, {"risk_tier": "high"}, {"risk_tier": "minimal"}, {"risk_tier": "unacceptable"},
                    {"system_description": "Customer service chatbot"}):
        obligations = rt.classify(profile, eu)["obligations"]
        assert obligations[0] == {
            "ref": "4", "duty_holder": "provider and deployer", "applies_from": "2025-02-02", "note": None,
            "text": "AI literacy: take measures to support the AI literacy of staff and others who operate or use "
                    "the system on your behalf",
        }


def test_undetermined_obligations_are_only_art_4(eu):
    result = rt.classify({"system_description": "Weekly sales report"}, eu)
    assert refs(result) == ["4"]


def test_minimal_obligations(eu):
    result = rt.classify(load_json(SAMPLE_PROFILE), eu)
    assert result["tier"] == "minimal"
    assert result["basis"] == "declared"
    assert refs(result) == ["4", "95"]
    assert result["obligations"][1]["text"] == "Voluntary codes of conduct may be applied"


def test_minimal_tier_still_lists_transparency_duties(eu):
    result = rt.classify({"risk_tier": "minimal", "system_description": "Customer service chatbot"}, eu)
    assert refs(result) == ["4", "50(1)", "95"]


def test_undetermined_cannot_occur_with_transparency_match(eu):
    result = rt.classify({"system_description": "Customer service chatbot built on a large language model"}, eu)
    assert result["tier"] == "limited"
    assert refs(result) == ["4", "50(1)", "50(2)"]
    art502 = result["obligations"][2]
    assert art502["note"] == "Systems placed on the market before 2 August 2026 must comply by 2 December 2026 " \
                             "(Art. 111(4))."
    assert result["notes"] == [GPAI_NOTE, BASELINE_NOTE]


def test_high_from_annex_iii_uses_annex_iii_date(eu):
    result = rt.classify({"system_description": "Credit scoring for consumer loans"}, eu)
    assert refs(result) == ["4"] + HIGH_REFS
    high = result["obligations"][1:]
    assert [o["duty_holder"] for o in high] == ["provider"] * len(HIGH_PROVIDER_REFS) + \
        ["deployer"] * len(HIGH_DEPLOYER_REFS)
    assert {o["applies_from"] for o in high} == {"2027-12-02"}


def test_declared_high_without_annex_iii_match_uses_both_dates(eu):
    result = rt.classify(load_fixture("high_declared_no_screen.json"), eu)
    assert result["tier"] == "high"
    assert {o["applies_from"] for o in result["obligations"][1:]} == {DUAL_DATE}
    assert rt.high_risk_date(result["indicators"], eu) == DUAL_DATE


def test_annex_iii_only_obligations_say_so(eu):
    """Arts. 27, 49 and 86 apply only to Annex III systems (not point 2), so a
    declared-high Annex I product must not read them as unconditional."""
    result = rt.classify({"system_description": "Vision model for automated braking in passenger cars",
                          "risk_tier": "high"}, eu)
    texts = {o["ref"]: o["text"] for o in result["obligations"]}
    for ref in ("27", "49", "86"):
        assert "Annex III" in texts[ref], ref
        assert "except point 2" in texts[ref], ref


def test_declared_high_with_annex_iii_match_uses_annex_iii_date(eu):
    result = rt.classify(load_json(CV_SCREENING), eu)
    assert result["tier"] == "high"
    assert result["basis"] == "declared"
    assert {o["applies_from"] for o in result["obligations"][1:]} == {"2027-12-02"}


def test_unacceptable_obligations_and_dates(eu):
    result = rt.classify({"system_description": "Performs social scoring of citizens"}, eu)
    assert refs(result) == ["4", "5"]
    assert result["obligations"][1]["applies_from"] == "2025-02-02"
    assert result["obligations"][1]["duty_holder"] == "provider and deployer"

    result = rt.classify({"system_description": "Nudifier app"}, eu)
    assert result["obligations"][1]["applies_from"] == "2026-12-02"

    # the earliest date among the matched points
    result = rt.classify({"system_description": "Nudifier app with social scoring"}, eu)
    assert result["obligations"][1]["applies_from"] == "2025-02-02"

    result = rt.classify(load_fixture("unacceptable_declared.json"), eu)
    assert result["tier"] == "unacceptable"
    assert result["indicators"] == []
    assert result["obligations"][1]["applies_from"] == "2025-02-02"


def test_unacceptable_lists_no_transparency_duties(eu):
    result = rt.classify({"system_description": "Social scoring chatbot built on a large language model"}, eu)
    assert result["tier"] == "unacceptable"
    assert refs(result) == ["4", "5"]
    assert indicator_refs(result, "transparency") == ["50(1)", "50(2)"]


def test_transparency_duty_listed_once_per_trigger(eu):
    result = rt.classify({"system_name": "Chatbot", "system_description": "A chatbot",
                          "data_inventory": ["chatbot logs"]}, eu)
    assert len(result["indicators"]) == 3
    assert refs(result) == ["4", "50(1)"]


def test_notes_end_with_baseline(eu):
    for profile in ({}, load_json(SAMPLE_PROFILE), load_json(SUPPORT_CHATBOT)):
        notes = rt.classify(profile, eu)["notes"]
        assert notes[-1] == BASELINE_NOTE
    assert rt.classify({}, eu)["notes"] == [BASELINE_NOTE]


def test_result_shape(eu):
    for profile in ({}, load_json(SAMPLE_PROFILE), load_json(CV_SCREENING), load_json(SUPPORT_CHATBOT)):
        result = rt.classify(profile, eu)
        assert set(result) >= RESULT_KEYS
        assert result["tier"] in TIERS
        assert result["basis"] in ("declared", "keyword_screen")
        for obligation in result["obligations"]:
            assert set(obligation) >= {"ref", "text", "duty_holder", "applies_from"}


def test_bundled_example_profiles(eu):
    support = rt.classify(load_json(SUPPORT_CHATBOT), eu)
    assert support["tier"] == "limited"
    assert support["basis"] == "keyword_screen"
    assert refs(support) == ["4", "50(1)", "50(2)"]
    assert GPAI_NOTE in support["notes"]

    cv = rt.classify(load_json(CV_SCREENING), eu)
    assert cv["tier"] == "high"
    assert cv["screen_tier"] == "high"
    assert [(i["phrase"], i["field"]) for i in cv["indicators"]] == [
        ("job applicants", "system_description"), ("hiring decisions", "intended_purpose"),
    ]
    assert cv["warnings"] == []


# ---------------------------------------------------------------------------
# Article evidence and the classify exit code
# ---------------------------------------------------------------------------

def test_article_evidence_for_cv_screening(cat):
    profile = load_json(CV_SCREENING)
    results = ev.evaluate_controls(cat["controls"], profile)
    result = rt.classify(profile, cat["eu"], results)
    evidence = result["article_evidence"]
    assert [row["article"] for row in evidence] == ["9", "10", "11", "12", "13", "14", "15", "17", "26", "72", "73"]
    rows = {row["article"]: row for row in evidence}
    assert rows["9"]["status"] == "not_covered"
    assert rows["9"]["summary"] == "not covered by this catalog"
    assert rows["9"]["title"] == "Risk management system"
    assert rows["10"]["status"] == "covered"
    assert rows["10"]["summary"] == "2 of 3 mapped controls have evidence"
    assert [(c["id"], c["passed"]) for c in rows["10"]["controls"]] == [
        ("GOV-02", True), ("GOV-12", True), ("GOV-13", False),
    ]
    assert rows["72"]["summary"] == "1 of 2 mapped controls have evidence"
    assert rt.core_article_failures(evidence) == ["GOV-13"]
    assert rt.classify_exit_code(result) == 1
    # Each control is shown with the references that map it to the article.
    assert rows["15"]["controls"][0]["refs"] == ["15(5)"]
    assert rt.evidence_controls(rows["15"]) == "GOV-07 PASS (Art. 15(5))"
    assert rt.evidence_controls(rows["10"]) == (
        "GOV-02 PASS (Art. 10), GOV-12 PASS (Art. 10(2)(b)), GOV-13 FAIL (Art. 10(2)(f), Art. 10(2)(g))"
    )


def test_article_evidence_from_controls_argument(cat):
    results = ev.evaluate_controls(cat["controls"], {})
    stripped = [{"id": r["id"], "title": r["title"], "passed": r["passed"]} for r in results]
    rows = rt.article_evidence(stripped, cat["controls"], cat["eu"])
    assert rows == rt.article_evidence(results, None, cat["eu"])


def test_article_evidence_only_for_high_tier(cat):
    for path in (SAMPLE_PROFILE, SUPPORT_CHATBOT):
        profile = load_json(path)
        results = ev.evaluate_controls(cat["controls"], profile)
        assert rt.classify(profile, cat["eu"], results)["article_evidence"] == []
    assert rt.classify(load_json(CV_SCREENING), cat["eu"])["article_evidence"] == []


def _classify_with(cat, profile):
    results = ev.evaluate_controls(cat["controls"], profile)
    return rt.classify(profile, cat["eu"], results)


def test_classify_exit_codes(cat):
    all_pass = load_fixture("all_pass.json")
    assert rt.classify_exit_code(_classify_with(cat, all_pass)) == 0                      # minimal

    high = dict(all_pass, risk_tier="high")
    assert rt.classify_exit_code(_classify_with(cat, high)) == 0                          # high, all evidence

    high_core_gap = dict(high, human_oversight={"exists": False})                       # GOV-14 -> Art. 14
    assert rt.classify_exit_code(_classify_with(cat, high_core_gap)) == 1

    high_other_gap = dict(high, monitoring={"enabled": False}, vendor_review={"exists": False})  # Arts. 72, 26, 25
    assert rt.classify_exit_code(_classify_with(cat, high_other_gap)) == 0

    assert rt.classify_exit_code(_classify_with(cat, load_fixture("social_scoring.json"))) == 3
    assert rt.classify_exit_code(_classify_with(cat, load_fixture("empty_object.json"))) == 0   # undetermined
    assert rt.classify_exit_code(_classify_with(cat, load_json(SUPPORT_CHATBOT))) == 0          # limited


def test_undetermined_warning_on_stderr_list(cat):
    warnings = rt.stderr_warnings(_classify_with(cat, {}))
    assert any("undetermined" in w for w in warnings)
    warnings = rt.stderr_warnings(_classify_with(cat, load_fixture("social_scoring.json")))
    assert any("prohibited practice" in w for w in warnings)


# ---------------------------------------------------------------------------
# Recommendation (combined report)
# ---------------------------------------------------------------------------

def _recommendation(cat, profile, fail_on="high"):
    results = ev.evaluate_controls(cat["controls"], profile)
    scores = ev.calculate_scores(results, fail_on)
    return rt.recommendation(scores, rt.classify(profile, cat["eu"], results), cat["eu"])


def test_recommendation_rules(cat):
    all_pass = load_fixture("all_pass.json")
    assert _recommendation(cat, load_fixture("social_scoring.json")) == (
        "Possible prohibited practice under Art. 5 of the EU AI Act (Art. 5(1)(c)). "
        "Do not deploy until this has been reviewed by counsel."
    )
    assert _recommendation(cat, load_fixture("unacceptable_declared.json")) == (
        "Possible prohibited practice under Art. 5 of the EU AI Act (declared in profile). "
        "Do not deploy until this has been reviewed by counsel."
    )
    assert _recommendation(cat, load_json(CV_SCREENING)) == (
        "Close 1 blocking gap(s) (severity high or above) before production use."
    )
    assert _recommendation(cat, load_json(CV_SCREENING), "medium") == (
        "Close 3 blocking gap(s) (severity medium or above) before production use."
    )
    no_tier = {k: v for k, v in all_pass.items() if k not in ("risk_tier", "risk_tier_rationale")}
    assert _recommendation(cat, no_tier) == (
        "Risk tier undetermined: classify the system and record risk_tier in the profile."
    )
    assert _recommendation(cat, dict(all_pass, risk_tier="high")) == (
        "Indicative high-risk system: review the evidence indicators by article and plan for obligations "
        "that apply from 2027-12-02 (Annex III) or 2028-08-02 (Annex I)."
    )
    assert _recommendation(cat, load_json(SAMPLE_PROFILE)) == (
        "No blocking gaps in this self-assessment. Review again when the system changes."
    )


def test_recommendation_has_no_coverage_threshold(cat, eu):
    """Low coverage without blocking gaps is not turned into a verdict (no 80% threshold)."""
    classification = rt.classify({"risk_tier": "minimal"}, eu)
    scores = {"pass_rate": 10.0, "weighted_score": 5.0, "blocking_failures": 0, "fail_on": "high"}
    assert rt.recommendation(scores, classification, eu) == (
        "No blocking gaps in this self-assessment. Review again when the system changes."
    )


def test_two_prohibited_points_listed_once_each(eu):
    profile = {"system_name": "Social scoring", "system_description": "Social scoring and nudifier features"}
    result = rt.classify(profile, eu)
    text = rt.recommendation({"blocking_failures": 0, "fail_on": "high"}, result, eu)
    assert "(Art. 5(1)(ba), Art. 5(1)(c))" in text


def test_classifier_does_not_mutate_profile(eu):
    profile = load_json(CV_SCREENING)
    before = copy.deepcopy(profile)
    rt.classify(profile, eu)
    assert profile == before
