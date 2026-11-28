# ai-governance-controls

**An opinionated 15-control baseline for AI systems, cross-referenced to the EU AI Act (binding law) and NIST AI RMF 1.0 (voluntary guidance).**

[![Try It Live](https://img.shields.io/badge/Try%20It%20Live-Visit%20Site-blue?style=for-the-badge)](https://delschlangen.github.io/ai-governance-controls/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![NIST AI RMF](https://img.shields.io/badge/NIST-AI%20RMF%201.0-orange.svg)](https://www.nist.gov/itl/ai-risk-management-framework)
[![EU AI Act](https://img.shields.io/badge/EU-AI%20Act-purple.svg)](https://eur-lex.europa.eu/eli/reg/2024/1689/oj)
[![CI](https://github.com/delschlangen/ai-governance-controls/actions/workflows/ci.yml/badge.svg)](https://github.com/delschlangen/ai-governance-controls/actions/workflows/ci.yml)
[![DOI](https://zenodo.org/badge/github/1122571971.svg)](https://doi.org/10.5281/zenodo.24617792)

**What this is.** The author's own baseline of 15 governance controls for AI systems:
ownership, data inventory and provenance, logging, change control, incident response, vendor
review, access control, retention, monitoring, transparency, model documentation, bias testing
and human oversight. Each control names the evidence a system profile should state, and maps it
to EU AI Act articles and NIST AI RMF 1.0 subcategories. A Python CLI and a browser app read a
self-attested system profile (a JSON file you fill in) and report which controls have evidence,
which gaps are blocking, an indicative EU AI Act risk tier and the steps to close each gap.

**Who it is for.** Teams that build or deploy machine learning systems and want a quick,
repeatable governance self-check: in a pull request, before a launch review, or across a set of
systems.

**What it is not.** It is not legal advice, not a conformity assessment and not an audit. The
controls are cross-referenced to the EU AI Act and the NIST AI RMF; they are not certified
against either, and neither the EU nor NIST issued them. Nothing in the profile is verified: a
PASS means the profile states evidence for that control. Reports list provider and deployer
obligations side by side, but profiles have no role field yet, so the tool cannot tell which of
them apply to you.

> Self-assessment aid only. Results reflect what the supplied profile states; nothing is verified. Not legal advice, and not a conformity assessment under Regulation (EU) 2024/1689.

**Live demo:** <https://delschlangen.github.io/ai-governance-controls/> evaluates a profile in
your browser with the same rules as the CLI. Nothing to install, and your profile is not
uploaded or stored.

## Contents

- [Quick start](#quick-start)
- [CLI usage](#cli-usage)
- [Output formats, `-o` and `-q`](#output-formats--o-and--q)
- [Display filters and the `--fail-on` gate](#display-filters-and-the---fail-on-gate)
- [Exit codes](#exit-codes)
- [Batch mode](#batch-mode)
- [JSON integration](#json-integration)
- [GitHub Actions](#github-actions)
- [EU AI Act risk tier](#eu-ai-act-risk-tier)
- [Framework mapping](#framework-mapping)
- [Extending the catalog](#extending-the-catalog)
- [Project structure](#project-structure)
- [Roadmap](#roadmap)
- [Citation](#citation)
- [License](#license)

## Quick start

You need Python 3.11 or later; CI tests 3.11, 3.12 and 3.13. PyYAML is the only dependency.
The commands below use `python`; type `python3` if that is what your system calls it.

```bash
git clone https://github.com/delschlangen/ai-governance-controls.git
cd ai-governance-controls
pip install -r requirements.txt

python src/main.py report                        # full report for the bundled sample profile
python src/main.py init -o my_system.json        # blank profile generated from the catalog
# fill in my_system.json, then:
python src/main.py report -p my_system.json
```

### The system profile

A profile is a JSON object. `init` writes one with every key the catalog needs:

- Header fields: `system_name`, `system_description`, `intended_purpose`, `risk_tier`
  (`unacceptable`, `high`, `limited` or `minimal`) and `risk_tier_rationale`.
- One key per control, named after the control's `evidence` path, such as `owner`,
  `data_inventory`, `logging` or `fairness_eval`.

The bundled sample is [`src/sample_system_profile.json`](src/sample_system_profile.json).
[`examples/profiles/`](examples/profiles/) holds two more: a CV screening system that declares
the high tier and has gaps, and a support chatbot with no declared tier.

A control passes when its evidence key has content:

- Missing, `null`, `false`, `""` (or only whitespace), `[]` and `{}` fail.
- An object that has any of the flags `exists`, `enabled`, `conducted` or `documented` passes
  only if the first of them present, in that order, is exactly `true`. `"true"`, `"yes"` and `1`
  fail.
- Any other non-empty string, list or object passes, and so does any number.

So `"owner": "nobody"` still passes. The tool checks that evidence is stated, not that it is
adequate; per-control checks are on the [roadmap](#roadmap). An untouched `init` template passes
0 of 15 controls.

## CLI usage

`src/main.py` has five subcommands. `python src/main.py --version` prints the version. The
standalone scripts `src/validate_controls.py`, `src/evaluate_profile.py` and `src/risk_tier.py`
take the same options as `validate`, `evaluate` and `classify`, because they run the same code,
and each has `--version`.

Default paths are resolved from the repository, so the commands work from any directory: `-c`
defaults to `controls/controls.yaml` and `-p` to `src/sample_system_profile.json`.

### `validate`: check the catalog

```text
python src/main.py validate [-c PATH] [-f {table,markdown,json}] [-o PATH] [-q] [--strict]
```

Checks `controls/controls.yaml` against its schema and the reference data next to it: required
fields, severities, duplicate IDs, evidence paths, NIST subcategory IDs, EU AI Act article
references and their official titles, and templates that would pass on their own. A missing
NIST or EU AI Act mapping, remediation steps or template is a warning, and `--strict` turns
warnings into errors. Exit code 1 means the catalog has errors.

```text
$ python src/main.py validate --strict
CONTROL CATALOG VALIDATION
==========================

Catalog:             controls/controls.yaml version 1.1.0, updated 2026-11-28 (sha256 18d7a0776c33)
EU AI Act baseline:  Regulation (EU) 2024/1689, as amended by Regulation (EU) 2026/1744, reviewed 2026-11-28
Reference data:      controls/eu_ai_act.yaml, controls/nist_ai_rmf_1_0.yaml
Mode:                strict (warnings are errors)
Generated:           2026-11-28T00:00:00Z by ai-governance-controls 1.1.0

Result
------

VALID: 15 controls, 0 error(s), 0 warning(s).
...
```

### `evaluate`: evidence coverage of a profile

```text
python src/main.py evaluate [-p PATH | --batch DIR] [-c PATH] [-f {table,markdown,json}]
                            [-o PATH] [-q] [--severity {critical,high,medium,low}]
                            [--failed-only] [--fail-on {critical,high,medium,low,none}]
```

Evaluates every control, then lists each gap with its requirement, the evidence value found,
the NIST subcategory text, the EU AI Act references, remediation steps and typical evidence.
Trimmed output for the sample profile:

```text
$ python src/main.py evaluate -p src/sample_system_profile.json
AI GOVERNANCE CONTROL EVALUATION
================================

System:              Acme Risk Triage
Description:         ML-powered ticket routing and priority classification for customer support
Profile:             src/sample_system_profile.json (sha256 a9e09fa83ad4)
Catalog:             controls/controls.yaml version 1.1.0, updated 2026-11-28 (sha256 18d7a0776c33)
EU AI Act baseline:  Regulation (EU) 2024/1689, as amended by Regulation (EU) 2026/1744, reviewed 2026-11-28
Generated:           2026-11-28T00:00:00Z by ai-governance-controls 1.1.0

Summary
-------

Evidence coverage:           14 of 15 controls have evidence (93.3%)
Severity-weighted coverage:  94.7% (weights: critical 4, high 3, medium 2, low 1)
Blocking gaps:               No blocking gaps (gate: failed controls of severity high or above)
...
Controls
--------

ID      Control                     Severity  Result
------  --------------------------  --------  ------
GOV-01  System owner assigned       high      PASS
GOV-02  Data inventory exists       high      PASS
...
GOV-06  Vendor due diligence        medium    FAIL
...
Gaps and remediation
--------------------

GOV-06 Vendor due diligence

Severity:     medium (not blocking)
Requirement:  Vendors have documented security + privacy review.
Evidence:     system_profile.vendor_review = {"exists": false}
...
Remediation steps:
  1. Assess each vendor of models, data, tools or services with a questionnaire covering security, privacy and AI-specific risks
  ...

------------------------------------------------------------------------------
Self-assessment aid only. Results reflect what the supplied profile states; nothing is verified. Not legal advice, and not a conformity assessment under Regulation (EU) 2024/1689.
```

Evidence coverage is the share of controls with evidence. Severity-weighted coverage weights
each control by severity (critical 4, high 3, medium 2, low 1). Both are rounded to one decimal.
The full Markdown version of this output is [`examples/report.md`](examples/report.md).

### `classify`: indicative EU AI Act tier

```text
python src/main.py classify [-p PATH] [-c PATH] [-f {table,markdown,json}] [-o PATH] [-q]
```

Reports the tier, why it was chosen, the obligations to review with their duty holder and
application date, and, for the high tier, evidence indicators by article. See
[EU AI Act risk tier](#eu-ai-act-risk-tier) for the rules. Trimmed output:

```text
$ python src/main.py classify -p examples/profiles/cv-screening.json
...
Indicative EU AI Act tier
-------------------------

Indicative tier:  HIGH (declared in profile)
Declared tier:    high
Keyword screen:   high

Reasons:
  - Declared in profile: risk_tier = high
  - Rationale: Annex III point 4(a): used for recruitment and selection of natural persons, in particular to filter applications and evaluate candidates.
  - Keyword screen: Annex III point 4 (Employment, workers' management and access to self-employment): matched 'job applicants' in system_description
  - Keyword screen: Annex III point 4 (Employment, workers' management and access to self-employment): matched 'hiring decisions' in intended_purpose

Obligations to review
---------------------

- Art. 4 (provider and deployer; applies from 2025-02-02): AI literacy: take measures to support the AI literacy of staff and others who operate or use the system on your behalf
- Art. 9 (provider; applies from 2027-12-02): Risk management system
...
- Art. 26 (deployer; applies from 2027-12-02): Obligations of deployers: use according to the instructions, assign competent human oversight, check input data, monitor operation, keep logs for at least six months, inform workers and affected people
...
Evidence indicators by article (self-declared; not a conformity assessment)
---------------------------------------------------------------------------

- Art. 9 Risk management system: not covered by this catalog
- Art. 10 Data and data governance: 2 of 3 mapped controls have evidence; GOV-02 PASS (Art. 10), GOV-12 PASS (Art. 10(2)(b)), GOV-13 FAIL (Art. 10(2)(f), Art. 10(2)(g))
- Art. 11 Technical documentation: 1 of 1 mapped controls have evidence; GOV-11 PASS (Art. 11)
...
- Art. 15 Accuracy, robustness and cybersecurity: 1 of 1 mapped controls have evidence; GOV-07 PASS (Art. 15(5))
...
```

This example exits with code 1: the tier is high and GOV-13, which maps to Art. 10, failed.
Each control is listed with the references that map it to the article. A control often covers
one paragraph only: GOV-07 maps to Art. 15(5), so "1 of 1" does not mean Art. 15 is covered.

### `report`: everything in one document

```text
python src/main.py report [-p PATH] [-c PATH] [-f {table,markdown,json}] [-o PATH] [-q]
                          [--fail-on {critical,high,medium,low,none}]
```

Combines the evaluation, the indicative tier and the article evidence, and adds a
recommendation line, for example:

```text
Indicative EU AI Act tier:   MINIMAL (declared in profile)
Recommendation:              No blocking gaps in this self-assessment. Review again when the system changes.
```

Its exit code combines both checks: 3 for an unacceptable tier, 1 for blocking gaps or for a high
tier with a failed control mapped to Arts. 9 to 15, otherwise 0. The JSON version for the sample
is [`examples/report.json`](examples/report.json).

### `init`: blank profile template

```text
python src/main.py init [-o PATH] [-c PATH] [--force] [-v] [-q]
```

Writes a profile template generated from the catalog, by default to
`./system_profile_template.json`. It refuses to overwrite an existing file (exit code 4) unless
you pass `--force`. `-v` also prints a field guide to standard output: each control's ID, title,
evidence key and requirement.

## Output formats, `-o` and `-q`

`validate`, `evaluate`, `classify` and `report` take the same output options:

- `-f table` (the default), `-f markdown` or `-f json`.
- Standard output carries only the requested document. Warnings, errors and messages such as
  `Wrote report.json` go to standard error, so `-f json` output can always be parsed, even when
  the exit code is not 0.
- `-o PATH` writes the document to `PATH` and leaves standard output empty. Without `-f`, the
  format follows the extension: `.json` gives JSON, `.md` or `.markdown` gives Markdown, and
  anything else gives the table text.
- `-q` suppresses informational lines on standard error. Warnings and errors still appear, and
  without `-o` the document is still printed.

Every `evaluate`, `classify` and `report` document starts with the same provenance (tool
version, UTC timestamp, catalog version and SHA-256, EU AI Act baseline, profile path and
SHA-256) and ends with the disclaimer. `validate` shows the same catalog provenance and the
disclaimer. In JSON all of it is in `metadata`. The timestamp honours `SOURCE_DATE_EPOCH`, so a
report can be reproduced byte for byte.

```bash
python src/main.py report -p my_system.json -o report.md     # Markdown, from the extension
python src/main.py report -p my_system.json -o report.json   # JSON
python src/main.py evaluate -p my_system.json -f json -q > evaluation.json
```

## Display filters and the `--fail-on` gate

- `--severity LEVEL` (that level or above) and `--failed-only` are display filters for
  `evaluate`. They change only which controls are listed. Scores, blocking gaps, status and
  exit code always cover the full catalog. Filtered table and Markdown output says, for
  example, `Showing 3 of 15 controls (filter: failed only)`. JSON output still lists every
  control in `controls` and adds `filters` and `shown` (the IDs displayed).
- `--fail-on LEVEL` (`evaluate`, `report`) is the gate. Failed controls of that severity or
  above are blocking gaps, and blocking gaps give exit code 1. The default is `high`, so
  `critical` and `high` failures block. `none` turns the gate off.

```bash
python src/main.py evaluate -p examples/profiles/cv-screening.json --failed-only        # lists 3 gaps; exit 1 (GOV-13 is high)
python src/main.py evaluate -p examples/profiles/cv-screening.json --fail-on critical   # exit 0: no critical gaps
python src/main.py evaluate -p examples/profiles/cv-screening.json --fail-on medium     # exit 1: 3 blocking gaps
```

## Exit codes

All subcommands and standalone scripts use the same codes.

| Code | Meaning |
|---|---|
| 0 | Ran; no blocking gaps (or nothing to gate) |
| 1 | Policy failure: blocking control gaps (`evaluate`, `report`, batch), or a high tier with a failed control mapped to Arts. 9-15 (`classify`, `report`), or catalog validation errors (`validate`) |
| 2 | Usage error (unknown option or invalid value) |
| 3 | Indicative tier is "unacceptable", a possible prohibited practice (`classify`, `report`, batch) |
| 4 | Input error: file missing or unreadable, invalid JSON or YAML, wrong shape (for example a profile that is not a JSON object), or a profile the reports cannot represent: nested more than 100 levels deep, with an unpaired surrogate escape (`\uD800`-`\uDFFF`), or with a number too large for a double. The web app rejects the same profiles |
| 5 | Internal error; a traceback is printed to standard error |

When several apply, as in batch mode, the highest-priority code wins: 4, then 3, then 1, then 0.
For a single profile, codes 2, 4 and 5 come without a report on standard output. In batch mode
a file that cannot be read gives code 4, but the summary of the other files is still printed.

## Batch mode

```bash
python src/main.py evaluate --batch examples/profiles
python src/main.py evaluate --batch examples/profiles -o batch.json
```

```text
Profile               System               Evidence coverage  Weighted  Blocking gaps  Indicative tier
--------------------  -------------------  -----------------  --------  -------------  ------------------------
cv-screening.json     Talent Screen        12/15 (80.0%)      81.6%     1 (GOV-13)     high (declared)
support-chatbot.json  Help Desk Assistant  13/15 (86.7%)      86.8%     1 (GOV-12)     limited (keyword screen)
```

Every `*.json` file in the directory is evaluated and classified, in file-name order. A file
that cannot be read appears as an error row (and in `errors` in JSON) instead of being dropped.
The JSON document has `metadata`, `batch_results` (one entry per profile: `profile`,
`system_name`, `pass_rate`, `weighted_score`, `passed`, `failed`, `blocking_failures`,
`failed_controls`, `risk_tier`, `tier_basis` and more) and `errors`. `--severity` and
`--failed-only` do not change batch numbers. The exit code follows the precedence above: the
example exits 1 because both profiles have a blocking gap.

## JSON integration

Standard output holds only the JSON document, and it is printed for exit codes 0 and 1 alike,
so read it before you look at the exit code:

```python
import json
import subprocess
import sys

proc = subprocess.run(
    [sys.executable, "src/main.py", "evaluate",
     "-p", "examples/profiles/cv-screening.json", "-f", "json", "-q"],
    capture_output=True, text=True,
)
# 0 = no blocking gaps, 1 = blocking gaps: both print the full JSON report.
# 2, 4 and 5 (usage, input and internal errors) print no report; the reason is on stderr.
if proc.returncode not in (0, 1):
    sys.exit(f"evaluation did not run (exit {proc.returncode}): {proc.stderr.strip()}")

report = json.loads(proc.stdout)  # stdout holds only the JSON document
summary = report["summary"]
print(f"{report['metadata']['system_name']}: {summary['passed']} of {summary['total']} "
      f"controls have evidence ({summary['pass_rate']}%), {summary['status_label']}")
for control in report["controls"]:
    if not control["passed"]:
        gate = "blocking" if control["blocking"] else "not blocking"
        print(f"  {control['id']} {control['title']} ({control['severity']}, {gate})")
sys.exit(proc.returncode)  # keep the gate: fail the job when there are blocking gaps
```

Run from the repository root, it prints:

```text
Talent Screen: 12 of 15 controls have evidence (80.0%), 1 blocking gap(s)
  GOV-06 Vendor due diligence (medium, not blocking)
  GOV-13 Bias and fairness testing (high, blocking)
  GOV-15 Output monitoring (medium, not blocking)
```

`classify` and `report` can also exit 3 with a full document; allow `(0, 1, 3)` for them.

## GitHub Actions

The workflow runs the tool from the checked-out repository, so use it in a fork, or copy
`src/`, `controls/` and `requirements.txt` into your own repository. Save it as
`.github/workflows/ai-governance.yml` and replace `src/sample_system_profile.json` with the
path to your profile:

```yaml
name: AI governance check
on: [push, pull_request]
permissions:
  contents: read
jobs:
  governance:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: actions/setup-python@v7
        with:
          python-version: "3.13"
      - name: Install dependencies
        run: pip install -r requirements.txt
      - name: Validate the control catalog
        run: python src/validate_controls.py --strict
      - name: Evaluate the system profile
        run: python src/main.py report -p src/sample_system_profile.json -o report.json
      - name: Upload the report
        if: always()
        uses: actions/upload-artifact@v7
        with:
          name: ai-governance-report
          path: report.json
```

The report step fails the job on blocking gaps (exit 1) or a possible prohibited practice (exit
3). `if: always()` uploads the report in either case, which is when you need it. This repository
runs the same steps in the `example-gate` job of [`.github/workflows/ci.yml`](.github/workflows/ci.yml),
so the example is tested on every push.

## EU AI Act risk tier

The tier is indicative: it is a prompt to review the system, not a legal classification.

### Declared tier and keyword screen

1. **Declared tier.** If the profile's `risk_tier` is `unacceptable`, `high`, `limited` or
   `minimal` (any case), that tier is used, and `risk_tier_rationale` is shown with it. Any other
   value is ignored with a warning; an empty value counts as not declared.
2. **Keyword screen.** The screen always runs. It looks for the phrases listed in
   [`controls/eu_ai_act.yaml`](controls/eu_ai_act.yaml) for the Art. 5 prohibited practices, the
   Annex III high-risk areas and the Art. 50 transparency triggers. It reads `system_name`,
   `system_description`, `intended_purpose` and each `data_inventory` item, one field at a time.
   Text is lower-cased, accents are removed, and punctuation, hyphens and underscores become
   spaces, so phrases match whole words only: "ML-powered" does not match "power". The screen
   gives `unacceptable` for any Art. 5 match, otherwise `high` for any Annex III match, otherwise
   `limited` for any Art. 50 match, otherwise `undetermined`. Phrases are kept specific so that
   ordinary product descriptions do not match: "employee performance" rather than "performance
   review", "hiring decisions" rather than "hiring", "student admissions" rather than
   "admissions". A keyword screen still produces false positives and misses systems described in
   other words, which is why the declared tier wins.
3. **Which one wins.** A declared tier wins. If the screen points to a more severe tier, a
   warning names the phrase and field, for example:
   `Keyword screen matched 'job applicants' in system_description (Annex III point 4); the declared tier is 'minimal'. Check the classification.`
   Without a declared tier, the screen's tier is used.

Every reason names the matched phrase and field. The screen does not assess Annex I products
(Art. 6(1)), the Art. 6(3) exception for Annex III systems, or your role in the value chain, so
record your own conclusion in `risk_tier` and `risk_tier_rationale`.

### What each tier lists

- **Every tier:** Art. 4 AI literacy, which applies to providers and deployers of all AI systems.
- **Art. 50 duties are cumulative (Art. 50(6)).** Every matched Art. 50 trigger is listed for
  every tier except unacceptable, where the practice is prohibited outright. A recruiting chatbot
  gets the high-risk obligations and the
  Art. 50(1) duty to tell people they are talking to an AI system. Art. 50(2) also shows its
  transition date for systems already on the market.
- **Limited:** Art. 4 plus the matched Art. 50 duties.
- **Minimal:** Art. 4 plus Art. 95 voluntary codes of conduct. It never says "no obligations".
- **High:** provider obligations (Arts. 9-15, 17-19, 43, 47-49, 72, 73) and deployer obligations
  (Arts. 26, 27, 86), each with its application date: 2027-12-02 when an Annex III phrase
  matched, otherwise "2027-12-02 (Annex III) or 2028-08-02 (Annex I)". Arts. 27, 49 and 86 apply
  only to Annex III systems (not point 2, critical infrastructure), and their text says so.
  `classify` and `report`
  add evidence indicators for Arts. 9-15, 17, 26, 72 and 73, from the catalog's mappings, with
  "not covered by this catalog" where no control maps to an article (Art. 9 today).
- **Unacceptable:** the Art. 5 prohibition, with the date the matched point applies from.
  `classify` and `report` exit 3.

### "Undetermined"

If no phrase matches and no tier is declared, the tier is `undetermined`, not `minimal`. The
command exits 0 and prints a warning to standard error. Classify the system yourself and record
`risk_tier` and `risk_tier_rationale` in the profile.

### Regulatory baseline

Regulation (EU) 2024/1689, as amended by Regulation (EU) 2026/1744 (Digital Omnibus on AI),
reviewed 2026-11-28. Every report prints this line. Key application dates, from
`controls/eu_ai_act.yaml`:

| Applies from | What |
|---|---|
| 2025-02-02 | General provisions, AI literacy (Art. 4) and prohibited practices (Art. 5) |
| 2025-08-02 | General-purpose AI models (Chapter V), notified bodies, governance and penalties |
| 2026-08-02 | Remaining provisions not listed here, including the transparency obligations in Art. 50 |
| 2026-12-02 | Prohibitions in Art. 5(1)(ba) and (bb); end of the Art. 50(2) transition for generative systems placed on the market before 2 August 2026 |
| 2027-12-02 | High-risk requirements for systems classified under Art. 6(2) and Annex III |
| 2028-08-02 | High-risk requirements for systems classified under Art. 6(1) and Annex I (product safety) |

## Framework mapping

[`controls/nist_ai_rmf_mapping.md`](controls/nist_ai_rmf_mapping.md) is generated from the YAML
files by `tools/build_catalog.py`. It has one table per AI RMF function with the text of each
cited subcategory, how many of the 72 subcategories the catalog references (29 in version
1.1.0) and which it does not, notes on partial mappings, and a table of the EU AI Act articles
each control supports.

The NIST AI RMF 1.0 is voluntary guidance. It describes outcomes, not requirements, and citing a
subcategory means the control supports that outcome in the maintainer's judgement, not that it
achieves it. Where the framework has no matching outcome (data inventory, access control,
retention), the closest one is cited and marked partial. The EU AI Act is binding law; the
article mappings are the maintainer's reading, and evidence for a control is not a conformity
assessment under any article. NIST AI 600-1, the Generative AI Profile, is listed as a reference
but not mapped.

## Extending the catalog

[`controls/controls.yaml`](controls/controls.yaml) is the single source of truth. The CLI, the
`init` template, the web app's `docs/catalog.js` and the crosswalk all come from it.

1. Add or edit a control in `controls/controls.yaml`:

   ```yaml
   - id: GOV-16
     title: Explanation of individual decisions
     requirement: People affected by a decision the system supports can obtain an explanation of the system's role and the main factors.
     evidence: system_profile.explainability
     severity: high
     nist_ai_rmf: ["MEASURE 2.9", "MAP 2.2"]
     eu_ai_act:
       - ref: "86"
         title: "Right to explanation of individual decision-making"
         note: "deployers of Annex III high-risk systems explain the system's role in decisions about affected persons"
     template:
       exists: false
       method: ""
       request_channel: ""
     remediation:
       steps:
         - "Decide which outputs inform decisions about people and what an affected person needs to understand them"
         - "Document how explanations are produced and who answers requests"
         - "Publish a channel for requesting an explanation and record each request and reply"
       typical_evidence: ["Explanation method description", "Explanation request procedure", "Sample explanation"]
   ```

2. Regenerate the derived files: `python tools/build_catalog.py` (and
   `python tools/regen_examples.py` if the examples change).
3. Validate: `python src/validate_controls.py --strict`. The validator checks that each article
   title is the official title in `controls/eu_ai_act.yaml` and that each NIST ID exists in
   `controls/nist_ai_rmf_1_0.yaml`, and rejects a `template` that would pass on its own.
4. Run the tests: `pip install -r requirements-dev.txt`, then `python -m pytest`.

[CONTRIBUTING.md](CONTRIBUTING.md) has the details, including how to change the EU AI Act
reference data.

## Project structure

```text
ai-governance-controls/
├── .github/workflows/ci.yml       # tests on Python 3.11-3.13, plus the GitHub Actions example
├── controls/
│   ├── controls.yaml              # the 15 controls: single source of truth
│   ├── eu_ai_act.yaml             # EU AI Act reference data: titles, dates, screen phrases, obligations
│   ├── nist_ai_rmf_1_0.yaml       # the 72 AI RMF 1.0 subcategories and their text
│   └── nist_ai_rmf_mapping.md     # generated crosswalk
├── docs/                          # web app (GitHub Pages), plain HTML, CSS and JavaScript
│   ├── index.html
│   ├── styles.css
│   ├── app.js                     # user interface
│   ├── engine.js                  # evaluation and classification rules, same as the Python
│   └── catalog.js                 # generated from controls/*.yaml
├── examples/
│   ├── profiles/
│   │   ├── cv-screening.json      # declares the high tier; has gaps
│   │   └── support-chatbot.json   # no declared tier; the keyword screen gives limited
│   ├── report.md                  # generated: evaluate, Markdown, sample profile
│   ├── report.json                # generated: report, JSON, sample profile
│   └── classification.json        # generated: classify, JSON, cv-screening profile
├── src/
│   ├── main.py                    # CLI: validate, evaluate, classify, report, init
│   ├── catalog.py                 # shared constants, loaders and output helpers
│   ├── validate_controls.py       # catalog validator (also runs on its own)
│   ├── evaluate_profile.py        # profile evaluation (also runs on its own)
│   ├── risk_tier.py               # indicative EU AI Act tier (also runs on its own)
│   └── sample_system_profile.json
├── tests/                         # pytest suite (test_*.py), including a Python and JavaScript parity test
│   ├── conftest.py                # shared paths, helpers and the classifier corpus
│   ├── fixtures/                  # profiles used by the tests
│   └── js/                        # Node harness for the parity test
├── tools/
│   ├── build_catalog.py           # writes docs/catalog.js and the crosswalk
│   └── regen_examples.py          # writes the files in examples/
├── .gitattributes                 # LF line endings in every checkout, so --check and hashes agree
├── .gitignore
├── CHANGELOG.md
├── CITATION.cff
├── CONTRIBUTING.md
├── LICENSE
├── README.md
├── SECURITY.md
├── pytest.ini
├── requirements-dev.txt
└── requirements.txt
```

## Roadmap

These would make a PASS mean more than "the profile says so":

- **Per-control checks.** Test the requirement itself, for example
  `logging.retention_days >= 183`, instead of only checking that the key has content.
- **More statuses than pass and fail.** Not applicable (with a justification and an approver),
  accepted exception (with an expiry date) and not assessed.
- **A published JSON Schema for profiles,** checked by every command and the web app.
- **Evidence links and staleness.** A link, an owner and a last-verified date for each piece of
  evidence, a review interval for each control, and stale evidence flagged.
- **A provider and deployer role field,** so reports show only the obligations that apply to
  you.
- **A severity rubric** that defines critical, high, medium and low.
- **pip packaging** with a console command.

## Citation

If you use this toolkit in research or practice, please cite it:

```bibtex
@software{schlangen2026aigovernance,
  author  = {Schlangen, Del},
  title   = {AI Governance Controls},
  year    = {2026},
  version = {1.1.0},
  doi     = {10.5281/zenodo.24617792},
  url     = {https://doi.org/10.5281/zenodo.24617792}
}
```

Each release is archived on Zenodo. The DOI above, 10.5281/zenodo.24617792, covers all
versions and always resolves to the latest one. To cite version 1.1.0 exactly, use
10.5281/zenodo.24617793.

[CITATION.cff](CITATION.cff) has the full metadata, and GitHub's "Cite this repository" button
reads it.

## License

MIT. See [LICENSE](LICENSE).

---

*Built by [Del Schlangen](https://linkedin.com/in/del-s-759557175/) | ORCID [0009-0005-5116-9564](https://orcid.org/0009-0005-5116-9564)*
