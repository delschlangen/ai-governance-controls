#!/usr/bin/env python3
"""
risk_tier.py - indicative EU AI Act tier for a system profile.

The result is a prompt for review, not a legal classification. It combines a
keyword screen over the profile's free text with the tier the profile
declares. All reference data (prohibited practices, Annex III areas, Art. 50
triggers, obligations, dates) comes from controls/eu_ai_act.yaml ("eu").

ALGORITHM. docs/engine.js implements exactly the same steps; change both.
The classifier functions below are pure (no I/O).

1. Normalisation (catalog.normalize_text / phrase_in)
   normalize_text(s): non-string -> "". Unicode NFKD; drop every character
   whose general category is M* (JS: /\\p{M}/gu); lower-case (str.lower /
   toLowerCase); replace each run of characters outside [a-z0-9] with one
   space; strip. phrase_in(text, phrase): p = normalize_text(phrase); false if
   p or text is ""; else (" " + text + " ") contains (" " + p + " ").
   So matching is whole-word: "ML-powered" -> "ml powered" never matches
   "power grid"; "three" never matches "hr".

2. Screened texts, in this order. Each is normalised on its own, so a phrase
   never spans two texts; texts that normalise to "" are skipped.
     system_name, system_description, intended_purpose: only string values
       (null, numbers, objects are ignored). Field label = the key.
     data_inventory: only when it is a list; for item i:
       a string -> label "data_inventory[i]";
       an object whose "name" is a string -> label "data_inventory[i].name";
       anything else is skipped.

3. Matching one entry against one text. An entry has indicators.any (list of
   phrases) and optionally indicators.all_groups (list of lists of phrases).
     hits = [p for p in any if phrase_in(text, p)]            (list order)
     if hits:   phrase = hits[0]; phrases = hits; match = "any"
     elif all_groups is a non-empty list and EVERY group has at least one
          phrase found in this same text:
                phrases = [first found phrase of each group, in group order]
                phrase = " + ".join(phrases); match = "all_groups"
     else: no match.
   Each matching (entry, text) pair gives one indicator, in this order:
   category (prohibited_practices, then annex_iii_areas, then
   transparency_triggers), then entry order in eu_ai_act.yaml, then text order:
     {"category", "ref", "label", "title", "phrase", "phrases", "field", "match"}
       prohibited:   category "prohibited",   ref = entry.point ("5(1)(c)"),
                     label "Art. " + ref,     title = entry.summary
       annex_iii:    category "annex_iii",    ref = "Annex III point " + entry.point,
                     label = ref,             title = entry.title
       transparency: category "transparency", ref = entry.ref ("50(1)"),
                     label "Art. " + ref,     title = entry.summary

4. screen_tier = "unacceptable" if any prohibited indicator, else "high" if
   any annex_iii indicator, else "limited" if any transparency indicator,
   else "undetermined".

5. Declared tier. v = profile.risk_tier. If v is a string and
   v.strip().lower() is one of unacceptable, high, limited, minimal, that is
   declared_tier. Null, a missing key and a string that is empty after
   stripping mean "not declared" with no warning. Any other string gives the
   warning "risk_tier '<clean_text(v, 80)>' is not one of unacceptable,
   high, limited, minimal; ignored"; any other type gives "risk_tier (<kind>)
   is not one of ...; ignored" with kind "a boolean", "a number", "an array"
   or "an object" (the value itself is not echoed: Python and JavaScript
   print numbers and key order differently). declared_tier = null in both
   cases. strip uses the JS trim set. clean_text (catalog.py; JS cleanText)
   turns runs of control characters and line separators into one space,
   strips, and shortens text longer than 80 code points to 77 plus "...".

6. tier = declared_tier if declared else screen_tier;
   basis = "declared" if declared else "keyword_screen".
   Severity ranks: unacceptable 3, high 2, limited 1, minimal 0,
   undetermined 0. If declared and rank(screen_tier) > rank(declared_tier),
   warn using the first indicator of the screen tier's category:
   "Keyword screen matched '<phrase>' in <field> (<label>); the declared tier
   is '<declared>'. Check the classification."

7. reasons (list of strings). Indicator reason:
   "<label> (<title>): matched '<phrase>' in <field>".
     basis declared: "Declared in profile: risk_tier = <declared>", then
       "Rationale: <clean_text(risk_tier_rationale)>" when risk_tier_rationale
       is a string and that is not empty (no length limit), then
       "Keyword screen: " + each indicator reason.
     basis keyword_screen: each indicator reason; when there are none
       (undetermined): "No indicators found. This does not mean the system is
       minimal risk: classify it manually and record risk_tier (and
       risk_tier_rationale) in the profile."

8. obligations: list of {"ref", "text", "duty_holder", "applies_from",
   "note"} (note null unless stated), in this order:
     a. every entry of eu.obligations.all (Art. 4), always;
     b. tier unacceptable: each entry of eu.obligations.unacceptable with
        applies_from = the earliest applies_from among the matched prohibited
        entries (ISO dates compare as strings), or "2025-02-02" if none matched;
     c. tier high: eu.obligations.high.provider entries (duty_holder
        "provider") then eu.obligations.high.deployer entries (duty_holder
        "deployer"), all with applies_from = high_risk_date: if any annex_iii
        indicator matched, eu.high_risk_application.annex_iii; otherwise
        "<annex_iii> (Annex III) or <annex_i> (Annex I)", i.e.
        "2027-12-02 (Annex III) or 2028-08-02 (Annex I)";
     d. tier limited, high, minimal or undetermined (every tier except
        unacceptable; Art. 50 duties are cumulative): each matched
        transparency entry once, in YAML order: ref = entry.ref, text =
        entry.summary, duty_holder, applies_from, note = entry.transition;
     e. tier minimal: each entry of eu.obligations.minimal (Art. 95).

9. notes: if a transparency entry with ref "50(2)" matched: GPAI_NOTE ("If
   you place a general-purpose AI model on the market, the obligations in
   Chapter V (Arts. 51 to 56) have applied since 2 August 2025; models placed
   on the market before that date have until 2 August 2027 (Art. 111(3)).").
   Always last: "EU AI Act baseline: <eu.regulation.citation>, reviewed
   <eu.regulation.reviewed>."

10. classify() returns {"tier", "basis", "declared_tier", "screen_tier",
    "indicators", "reasons", "obligations", "warnings", "notes",
    "article_evidence"}; article_evidence is article_evidence(results, None,
    eu) when evaluation results are passed and tier is "high", else [].

article_evidence(results, controls, eu): for each article in
EVIDENCE_ARTICLES ("9","10","11","12","13","14","15","17","26","72","73"):
the controls with an eu_ai_act ref whose base article (catalog.eu_ref_base:
"17(1)(m)" -> "17") equals it, as {"id", "title", "passed", "refs"}; then
{"article", "title" (official title), "status": "covered" | "not_covered",
"passed": k, "total": n, "summary": "k of n mapped controls have evidence" |
"not covered by this catalog", "controls"}.

recommendation(scores, classification, eu): the first that applies:
  unacceptable -> "Possible prohibited practice under Art. 5 of the EU AI Act
     (<labels of matched prohibited entries, unique, ", "-joined, or
     'declared in profile'>). Do not deploy until this has been reviewed by counsel."
  blocking_failures n > 0 -> "Close n blocking gap(s) (severity <fail_on> or
     above) before production use."
  undetermined -> "Risk tier undetermined: classify the system and record
     risk_tier in the profile."
  high -> "Indicative high-risk system: review the evidence indicators by
     article and plan for obligations that apply from <high_risk_date>."
  otherwise -> "No blocking gaps in this self-assessment. Review again when
     the system changes."

Exit codes of the classify command: 3 if tier is unacceptable; 1 if tier is
high and a control mapped to Arts. 9-15 failed; otherwise 0 (undetermined
also prints a warning on stderr). 4 input error, 5 internal error.

Usage:
    python src/risk_tier.py [-p PROFILE] [-c CONTROLS] [-f table|markdown|json] [-o PATH] [-q]
"""

import argparse
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from catalog import (  # noqa: E402
    DEFAULT_PROFILE, EXIT_OK, EXIT_POLICY, EXIT_UNACCEPTABLE, JS_WHITESPACE, Doc, Outcome,
    add_common_output_args, build_metadata, clean_text, dump_json, eu_official_title, eu_ref_base, finish,
    load_catalog, load_profile_with_hash, metadata_fields, normalize_text, phrase_in,
    resolve_format, short_eu_ref, standalone_main, utc_now_iso,
)

DECLARABLE_TIERS = ("unacceptable", "high", "limited", "minimal")
TIER_RANK = {"unacceptable": 3, "high": 2, "limited": 1, "minimal": 0, "undetermined": 0}
SCREEN_FIELDS = ("system_name", "system_description", "intended_purpose")
EVIDENCE_ARTICLES = ["9", "10", "11", "12", "13", "14", "15", "17", "26", "72", "73"]
CORE_ARTICLES = ("9", "10", "11", "12", "13", "14", "15")
UNDETERMINED_REASON = (
    "No indicators found. This does not mean the system is minimal risk: classify it manually "
    "and record risk_tier (and risk_tier_rationale) in the profile."
)
GPAI_NOTE = (
    "If you place a general-purpose AI model on the market, the obligations in Chapter V "
    "(Arts. 51 to 56) have applied since 2 August 2025; models placed on the market before "
    "that date have until 2 August 2027 (Art. 111(3))."
)
DECLARED_VALUE_LIMIT = 80
DECLARED_PROHIBITED_FROM = "2025-02-02"
EVIDENCE_HEADING = "Evidence indicators by article (self-declared; not a conformity assessment)"
EVIDENCE_NOTE = ("PASS means the profile states evidence for the control; nothing is verified. "
                 "A control covers only the article references shown next to it, not the whole article.")


# ---------------------------------------------------------------------------
# Pure classifier functions (ported line by line to docs/engine.js)
# ---------------------------------------------------------------------------

def screen_texts(profile: Dict[str, Any]) -> List[Tuple[str, str]]:
    """Step 2: [(field label, normalised text)] in screening order."""
    texts: List[Tuple[str, str]] = []
    for field in SCREEN_FIELDS:
        value = profile.get(field)
        if isinstance(value, str):
            texts.append((field, normalize_text(value)))
    inventory = profile.get("data_inventory")
    if isinstance(inventory, list):
        for index, item in enumerate(inventory):
            if isinstance(item, str):
                texts.append((f"data_inventory[{index}]", normalize_text(item)))
            elif isinstance(item, dict) and isinstance(item.get("name"), str):
                texts.append((f"data_inventory[{index}].name", normalize_text(item["name"])))
    return [(field, text) for field, text in texts if text]


def _phrases(value: Any) -> List[str]:
    return [p for p in value if isinstance(p, str)] if isinstance(value, list) else []


def match_entry(indicators: Any, text: str) -> Optional[Dict[str, Any]]:
    """Step 3: match one entry's indicators against one normalised text."""
    if not isinstance(indicators, dict):
        return None
    hits = [p for p in _phrases(indicators.get("any")) if phrase_in(text, p)]
    if hits:
        return {"phrase": hits[0], "phrases": hits, "match": "any"}
    groups = indicators.get("all_groups")
    if isinstance(groups, list) and groups:
        found = []
        for group in groups:
            first = next((p for p in _phrases(group) if phrase_in(text, p)), None)
            if first is None:
                return None
            found.append(first)
        return {"phrase": " + ".join(found), "phrases": found, "match": "all_groups"}
    return None


def _entry_identity(category: str, entry: Dict[str, Any]) -> Tuple[str, str, str]:
    """(ref, label, title) for an entry of one of the three screened lists."""
    if category == "prohibited":
        ref = str(entry.get("point", ""))
        return ref, "Art. " + ref, str(entry.get("summary", ""))
    if category == "annex_iii":
        ref = "Annex III point " + str(entry.get("point", ""))
        return ref, ref, str(entry.get("title", ""))
    ref = str(entry.get("ref", ""))
    return ref, "Art. " + ref, str(entry.get("summary", ""))


SCREEN_LISTS = (
    ("prohibited", "prohibited_practices"),
    ("annex_iii", "annex_iii_areas"),
    ("transparency", "transparency_triggers"),
)


def screen(profile: Dict[str, Any], eu: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Step 3: all indicators, in category, entry and text order."""
    texts = screen_texts(profile)
    indicators = []
    for category, key in SCREEN_LISTS:
        for entry in eu.get(key) or []:
            if not isinstance(entry, dict):
                continue
            ref, label, title = _entry_identity(category, entry)
            for field, text in texts:
                hit = match_entry(entry.get("indicators"), text)
                if hit:
                    indicators.append({
                        "category": category,
                        "ref": ref,
                        "label": label,
                        "title": title,
                        "phrase": hit["phrase"],
                        "phrases": hit["phrases"],
                        "field": field,
                        "match": hit["match"],
                    })
    return indicators


def screen_tier_of(indicators: Sequence[Dict[str, Any]]) -> str:
    """Step 4."""
    categories = {i["category"] for i in indicators}
    if "prohibited" in categories:
        return "unacceptable"
    if "annex_iii" in categories:
        return "high"
    if "transparency" in categories:
        return "limited"
    return "undetermined"


def json_kind(value: Any) -> str:
    """"a boolean", "a number", "an array", "an object" (JavaScript names)."""
    if isinstance(value, bool):
        return "a boolean"
    if isinstance(value, (int, float)):
        return "a number"
    if isinstance(value, list):
        return "an array"
    if isinstance(value, dict):
        return "an object"
    return "a value"


def declared_tier_of(profile: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    """Step 5: (declared tier or None, warning or None)."""
    value = profile.get("risk_tier")
    if value is None:
        return None, None
    choices = ", ".join(DECLARABLE_TIERS)
    if isinstance(value, str):
        cleaned = value.strip(JS_WHITESPACE).lower()
        if cleaned == "":
            return None, None
        if cleaned in DECLARABLE_TIERS:
            return cleaned, None
        return None, f"risk_tier '{clean_text(value, DECLARED_VALUE_LIMIT)}' is not one of {choices}; ignored"
    return None, f"risk_tier ({json_kind(value)}) is not one of {choices}; ignored"


def indicator_reason(indicator: Dict[str, Any]) -> str:
    return f"{indicator['label']} ({indicator['title']}): matched '{indicator['phrase']}' in {indicator['field']}"


SCREEN_TIER_CATEGORY = {"unacceptable": "prohibited", "high": "annex_iii", "limited": "transparency"}


def _unique_entries(eu: Dict[str, Any], key: str, category: str,
                    indicators: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Entries of eu[key] that produced at least one indicator, in YAML order."""
    matched_refs = {i["ref"] for i in indicators if i["category"] == category}
    entries = []
    for entry in eu.get(key) or []:
        if isinstance(entry, dict) and _entry_identity(category, entry)[0] in matched_refs:
            entries.append(entry)
    return entries


def high_risk_date(indicators: Sequence[Dict[str, Any]], eu: Dict[str, Any]) -> str:
    dates = eu.get("high_risk_application") or {}
    if any(i["category"] == "annex_iii" for i in indicators):
        return str(dates.get("annex_iii"))
    return f"{dates.get('annex_iii')} (Annex III) or {dates.get('annex_i')} (Annex I)"


def _obligation(ref: Any, text: Any, duty_holder: Any, applies_from: Any, note: Any = None) -> Dict[str, Any]:
    return {
        "ref": str(ref),
        "text": str(text),
        "duty_holder": str(duty_holder),
        "applies_from": None if applies_from is None else str(applies_from),
        "note": note if isinstance(note, str) and note.strip() else None,
    }


def obligations_for(tier: str, indicators: Sequence[Dict[str, Any]], eu: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Step 8."""
    table = eu.get("obligations") or {}
    result = [
        _obligation(o.get("ref"), o.get("text"), o.get("duty_holder"), o.get("applies_from"))
        for o in table.get("all") or [] if isinstance(o, dict)
    ]
    if tier == "unacceptable":
        dates = sorted(str(e.get("applies_from")) for e in
                       _unique_entries(eu, "prohibited_practices", "prohibited", indicators)
                       if e.get("applies_from"))
        applies = dates[0] if dates else DECLARED_PROHIBITED_FROM
        result += [
            _obligation(o.get("ref"), o.get("text"), o.get("duty_holder"), applies)
            for o in table.get("unacceptable") or [] if isinstance(o, dict)
        ]
    if tier == "high":
        high = table.get("high") or {}
        date = high_risk_date(indicators, eu)
        for holder in ("provider", "deployer"):
            result += [
                _obligation(o.get("ref"), o.get("text"), holder, date)
                for o in high.get(holder) or [] if isinstance(o, dict)
            ]
    if tier != "unacceptable":
        for entry in _unique_entries(eu, "transparency_triggers", "transparency", indicators):
            result.append(_obligation(entry.get("ref"), entry.get("summary"), entry.get("duty_holder"),
                                      entry.get("applies_from"), entry.get("transition")))
    if tier == "minimal":
        result += [
            _obligation(o.get("ref"), o.get("text"), o.get("duty_holder"), o.get("applies_from"))
            for o in table.get("minimal") or [] if isinstance(o, dict)
        ]
    return result


def classify(profile: Dict[str, Any], eu: Dict[str, Any],
             results: Optional[Sequence[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Indicative tier for a profile (steps 1-10 of the module docstring)."""
    indicators = screen(profile, eu)
    screen_tier = screen_tier_of(indicators)
    declared, warning = declared_tier_of(profile)
    warnings = [warning] if warning else []
    tier = declared if declared else screen_tier
    basis = "declared" if declared else "keyword_screen"

    if declared and TIER_RANK[screen_tier] > TIER_RANK[declared]:
        category = SCREEN_TIER_CATEGORY[screen_tier]
        first = next(i for i in indicators if i["category"] == category)
        warnings.append(
            f"Keyword screen matched '{first['phrase']}' in {first['field']} ({first['label']}); "
            f"the declared tier is '{declared}'. Check the classification."
        )

    screen_reasons = [indicator_reason(i) for i in indicators]
    if declared:
        reasons = [f"Declared in profile: risk_tier = {declared}"]
        rationale = profile.get("risk_tier_rationale")
        rationale = clean_text(rationale) if isinstance(rationale, str) else ""
        if rationale:
            reasons.append("Rationale: " + rationale)
        reasons += ["Keyword screen: " + r for r in screen_reasons]
    else:
        reasons = screen_reasons or [UNDETERMINED_REASON]

    notes = []
    if any(i["category"] == "transparency" and i["ref"] == "50(2)" for i in indicators):
        notes.append(GPAI_NOTE)
    regulation = eu.get("regulation") or {}
    notes.append(f"EU AI Act baseline: {regulation.get('citation')}, reviewed {regulation.get('reviewed')}.")

    return {
        "tier": tier,
        "basis": basis,
        "declared_tier": declared,
        "screen_tier": screen_tier,
        "indicators": indicators,
        "reasons": reasons,
        "obligations": obligations_for(tier, indicators, eu),
        "warnings": warnings,
        "notes": notes,
        "article_evidence": article_evidence(results, None, eu) if results is not None and tier == "high" else [],
    }


def article_evidence(results: Sequence[Dict[str, Any]], controls: Optional[Sequence[Dict[str, Any]]] = None,
                     eu: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Per-article view of the evaluation results (see module docstring).

    The refs of each control come from `controls` when given (matched by id),
    otherwise from the result's own "eu_ai_act" list.
    """
    refs_by_id: Dict[Any, List[str]] = {}
    for control in controls or []:
        if isinstance(control, dict):
            refs_by_id[control.get("id")] = [
                r["ref"] for r in control.get("eu_ai_act") or [] if isinstance(r, dict) and isinstance(r.get("ref"), str)
            ]
    rows = []
    for article in EVIDENCE_ARTICLES:
        mapped = []
        for result in results:
            if result.get("id") in refs_by_id:
                refs = refs_by_id[result.get("id")]
            else:
                refs = [r.get("ref") for r in result.get("eu_ai_act") or [] if isinstance(r, dict)]
            hits = [ref for ref in refs if eu_ref_base(ref) == article]
            if hits:
                mapped.append({"id": result.get("id"), "title": result.get("title"),
                               "passed": bool(result.get("passed")), "refs": hits})
        total = len(mapped)
        passed = sum(1 for m in mapped if m["passed"])
        rows.append({
            "article": article,
            "title": eu_official_title(eu or {}, article),
            "status": "covered" if total else "not_covered",
            "passed": passed,
            "total": total,
            "summary": f"{passed} of {total} mapped controls have evidence" if total else "not covered by this catalog",
            "controls": mapped,
        })
    return rows


def core_article_failures(evidence: Sequence[Dict[str, Any]]) -> List[str]:
    """Ids of failed controls mapped to Arts. 9-15 (unique, in order)."""
    failed: List[str] = []
    for row in evidence:
        if row["article"] in CORE_ARTICLES:
            for control in row["controls"]:
                if not control["passed"] and control["id"] not in failed:
                    failed.append(control["id"])
    return failed


def classify_exit_code(classification: Dict[str, Any]) -> int:
    if classification["tier"] == "unacceptable":
        return EXIT_UNACCEPTABLE
    if classification["tier"] == "high" and core_article_failures(classification.get("article_evidence") or []):
        return EXIT_POLICY
    return EXIT_OK


def recommendation(scores: Dict[str, Any], classification: Dict[str, Any], eu: Dict[str, Any]) -> str:
    """One-line recommendation for the combined report (first rule that applies)."""
    tier = classification["tier"]
    if tier == "unacceptable":
        labels: List[str] = []
        for indicator in classification["indicators"]:
            if indicator["category"] == "prohibited" and indicator["label"] not in labels:
                labels.append(indicator["label"])
        points = ", ".join(labels) if labels else "declared in profile"
        return (f"Possible prohibited practice under Art. 5 of the EU AI Act ({points}). "
                "Do not deploy until this has been reviewed by counsel.")
    blocking = scores.get("blocking_failures", 0)
    if blocking > 0:
        return f"Close {blocking} blocking gap(s) (severity {scores.get('fail_on')} or above) before production use."
    if tier == "undetermined":
        return "Risk tier undetermined: classify the system and record risk_tier in the profile."
    if tier == "high":
        return ("Indicative high-risk system: review the evidence indicators by article and plan for "
                f"obligations that apply from {high_risk_date(classification['indicators'], eu)}.")
    return "No blocking gaps in this self-assessment. Review again when the system changes."


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

BASIS_LABELS = {"declared": "declared in profile", "keyword_screen": "keyword screen"}


def obligation_line(obligation: Dict[str, Any]) -> str:
    text = (f"{short_eu_ref(obligation['ref'])} ({obligation['duty_holder']}; applies from "
            f"{obligation['applies_from'] or 'n/a'}): {obligation['text']}")
    if obligation.get("note"):
        text += f". {obligation['note']}"
    return text


def evidence_controls(row: Dict[str, Any]) -> str:
    """"GOV-07 PASS (Art. 15(5)), ...": each control with the references that
    map it to the article, since a control may cover only one paragraph."""
    return ", ".join(
        f"{c['id']} {'PASS' if c['passed'] else 'FAIL'} ({', '.join(short_eu_ref(r) for r in c['refs'])})"
        for c in row["controls"]
    )


def tier_summary(classification: Dict[str, Any]) -> str:
    return f"{classification['tier'].upper()} ({BASIS_LABELS[classification['basis']]})"


def render_classification_sections(doc: Doc, classification: Dict[str, Any]) -> None:
    """Tier, reasons, warnings, obligations, article evidence (high tier) and notes."""
    doc.heading("Indicative EU AI Act tier")
    doc.fields([
        ("Indicative tier", tier_summary(classification)),
        ("Declared tier", classification["declared_tier"] or "not declared"),
        ("Keyword screen", classification["screen_tier"]),
    ])
    doc.labeled_list("Reasons", classification["reasons"])
    doc.labeled_list("Warnings", classification["warnings"])

    doc.heading("Obligations to review")
    doc.bullets([obligation_line(o) for o in classification["obligations"]])

    if classification["tier"] == "high":
        doc.heading(EVIDENCE_HEADING)
        evidence = classification.get("article_evidence") or []
        if doc.markdown:
            doc.table(["Article", "Title", "Mapped controls", "Status"], [
                [f"Art. {row['article']}", row["title"] or "", evidence_controls(row) or "-", row["summary"]]
                for row in evidence
            ])
        else:
            doc.bullets([
                f"Art. {row['article']} {row['title'] or ''}: {row['summary']}"
                + (f"; {evidence_controls(row)}" if row["controls"] else "")
                for row in evidence
            ])
        doc.para(EVIDENCE_NOTE)

    doc.labeled_list("Notes", classification["notes"])


def render_text(report: Dict[str, Any], fmt: str) -> str:
    doc = Doc(fmt)
    doc.title("EU AI Act indicative tier")
    doc.fields(metadata_fields(report["metadata"]))
    render_classification_sections(doc, report["classification"])
    doc.disclaimer()
    return doc.render()


def render_table(report: Dict[str, Any]) -> str:
    return render_text(report, "table")


def render_markdown(report: Dict[str, Any]) -> str:
    return render_text(report, "markdown")


def render_json(report: Dict[str, Any]) -> str:
    return dump_json(report)


def render(report: Dict[str, Any], fmt: str) -> str:
    return render_json(report) if fmt == "json" else render_text(report, fmt)


def stderr_warnings(classification: Dict[str, Any]) -> List[str]:
    """Warnings worth repeating on stderr for CI logs."""
    warnings = list(classification["warnings"])
    if classification["tier"] == "undetermined":
        warnings.append("risk tier undetermined: no keyword indicators and no valid risk_tier in the profile; "
                        "classify the system manually and record risk_tier")
    if classification["tier"] == "unacceptable":
        warnings.append("indicative tier is unacceptable: possible prohibited practice under Art. 5")
    return warnings


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def add_arguments(parser: argparse.ArgumentParser) -> None:
    """Arguments shared by "main.py classify" and this script."""
    parser.add_argument("-p", "--profile", metavar="PATH",
                        help="system profile JSON (default: src/sample_system_profile.json)")
    parser.add_argument("-c", "--controls", metavar="PATH",
                        help="controls catalog YAML (default: controls/controls.yaml); "
                             "eu_ai_act.yaml is read from the same directory")
    add_common_output_args(parser)


def generate(args: argparse.Namespace) -> Outcome:
    import evaluate_profile  # local import: evaluate_profile imports this module

    fmt = resolve_format(args.format, args.output)
    catalog = load_catalog(args.controls)
    profile_path = Path(args.profile) if args.profile else DEFAULT_PROFILE
    profile, sha = load_profile_with_hash(profile_path)
    generated_at = utc_now_iso()
    results = evaluate_profile.evaluate_controls(catalog["controls"], profile)
    classification = classify(profile, catalog["eu"], results)
    report = {
        "metadata": build_metadata(catalog, generated_at, profile, profile_path, sha),
        "classification": classification,
    }
    messages = []
    core = core_article_failures(classification["article_evidence"])
    if classification["tier"] == "high" and core:
        messages.append("indicative high-risk system with failed controls mapped to Arts. 9-15: " + ", ".join(core))
    return Outcome(render(report, fmt), fmt, classify_exit_code(classification), messages,
                   stderr_warnings(classification))


def run(args: argparse.Namespace) -> int:
    return finish(generate(args), args.output, args.quiet)


def main(argv: Optional[List[str]] = None) -> int:
    return standalone_main(
        "Indicative EU AI Act tier for an AI system profile (keyword screen plus declared tier).",
        add_arguments, run, argv,
        epilog="""Examples:
  python src/risk_tier.py
  python src/risk_tier.py -p examples/profiles/cv-screening.json
  python src/risk_tier.py -p my_system.json -f json -o classification.json""",
    )


if __name__ == "__main__":
    sys.exit(main())
