# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). The tool version, the catalog
version in `controls/controls.yaml` and the version in `CITATION.cff` are kept equal.

Release 1.1.0 contains breaking changes, each marked **BREAKING** below, although it is a
minor version number.

## [1.1.0] - 2026-11-28

### Fixed

- EU AI Act citations in the catalog, the classifier, the web app and the crosswalk:
  - GOV-05 (incident response) cited Art. 62, which covers measures for SMEs and start-ups.
    It now cites Art. 73, Reporting of serious incidents, and Art. 26(5) for deployers.
  - The high-risk obligations list labelled Art. 16 as the quality management system and
    Art. 17 as CE marking. It now lists Art. 17 Quality management system, Art. 47 EU
    declaration of conformity and Art. 48 CE marking. GOV-01 cited the Art. 16 umbrella list
    and now cites Art. 17(1)(m), the accountability framework.
  - GOV-10 (user-facing transparency) cited Art. 13, which covers instructions for use given
    to deployers. It now cites Art. 50 and, for deployers of Annex III systems, Art. 26(11).
  - Every article reference now carries the official article title from the Official
    Journal text, and the validator checks it.
- Log retention: GOV-03 advised keeping logs for at least 90 days. It now says at least six
  months for high-risk systems (Art. 19(1) for providers, Art. 26(6) for deployers), unless
  Union or national law provides otherwise. The sample profile declares the minimal tier, so
  the six-month minimum does not apply to it; it keeps logs for 180 days.
- NIST AI RMF 1.0 mappings: about 18 of the 31 citations did not match the subcategory text.
  Each control now cites subcategories whose text fits, and mappings with no direct match are
  marked partial. The crosswalk reports 29 of the 72 subcategories as referenced instead of
  percentages of the 15 controls, and now cites NIST AI 600-1, the Generative AI Profile.
- Remediation text that could mislead: the GOV-10 advice to rely on a terms-of-service
  disclosure (Art. 50(5) requires a clear notice at the first interaction), the GOV-12
  "consent records" wording (consent is one of several lawful bases under the GDPR), the
  missing conditions for processing special-category data for bias detection in GOV-13 (now
  Art. 4a, which Regulation (EU) 2026/1744 inserted in place of Art. 10(5)), and the GOV-08
  automatic-deletion step that could conflict with the log retention minimums.
- GOV-05 paraphrased the Art. 73 deadlines loosely. The 2-day deadline is for a widespread
  infringement or a serious and irreversible disruption of critical infrastructure, and the
  10-day deadline runs from becoming aware of an incident in which a person died.
- The high-risk obligations listed Arts. 27, 49 and 86 without qualification. Each now says
  that it applies to Annex III systems (except point 2), not to Annex I products.
- CLI bugs:
  - `--failed-only` and `--severity` changed the scores and the exit code. They now filter
    only the rows shown; scores, blocking gaps and exit codes always cover the full catalog.
  - `-f json` output was mixed with warnings and "saved to" lines. Standard output now holds
    only the requested document; everything else goes to standard error.
  - A failed control with severity `critical` exited 0 and was missing from the severity
    table.
  - `main.py evaluate -o` and `main.py classify -o` wrote nothing in table format. `-o` now
    writes the document in every format, and the format follows the file extension.
  - `validate_controls.py` crashed on duplicate control IDs.
  - Malformed profiles, such as invalid JSON, a top-level array or `"system_name": null`,
    gave tracebacks. They now give a one-line error and exit code 4.
  - Output crashed on consoles that cannot encode the emoji. Output is plain text, and
    unencodable characters are replaced.
  - Batch mode was unsorted, dropped files that failed to load and truncated names in JSON.
  - `main.py report` hard-coded catalog version "1.0".
  - The `init` template passed 3 of 15 controls untouched. It now passes none.
  - `-q` meant something different in each command. It now suppresses informational lines
    on standard error in every command.
  - Deeply nested profiles gave an internal error (exit code 5), and a profile with an
    unpaired surrogate escape (`\uD800`-`\uDFFF`) could not be written with `-o`. Profiles
    nested more than 100 levels deep, with an unpaired surrogate or with a number too large
    for a double (`1e400`) are now input errors (exit code 4), and in batch mode an error row.
    The web app rejects the same profiles; it used to show `1e400` as PASS with the value null.
  - When the reader of standard output stops early (`| head`), the command still prints its
    warnings and keeps its exit code, so a gate run with `set -o pipefail` still fails.
  - Profile text quoted in reports (an invalid `risk_tier`, `risk_tier_rationale`) could add
    Markdown headings or terminal escape sequences. Control characters and line breaks in
    quoted text now become spaces, and an invalid `risk_tier` is shortened to 80 characters.

### Changed

- **BREAKING:** an indicative "unacceptable" tier (possible prohibited practice) now exits
  with code 3 instead of 2. Code 2 is left to usage errors from the argument parser. New
  codes: 4 for input errors (missing or invalid files) and 5 for internal errors.
- **BREAKING for custom catalogs:** each control's `eu_ai_act` list of `{ref, title, note}`
  mappings replaces the `eu_ai_act_article` string. The validator reports the old field as
  an error with a hint to convert it. Controls also gain `nist_ai_rmf_note`, `template` and
  `remediation` (`steps`, `typical_evidence`); remediation text moved out of the Python code
  into the catalog.
- The EU AI Act classifier is rewritten. It reads the profile's declared `risk_tier`, which
  takes precedence. It runs a whole-word keyword screen over `system_name`,
  `system_description`, `intended_purpose` and `data_inventory`, using phrases in
  `controls/eu_ai_act.yaml`. Each reason names the matched phrase and field. Art. 50
  transparency duties are listed on top of high-risk duties. When nothing matches and no
  tier is declared, the result is "undetermined" instead of "minimal". Substring matches
  such as "power" in "ML-powered" no longer occur, and bare generic words ("hiring",
  "admissions", "grading", "performance review", "task allocation", "police", "election",
  "health insurance") are replaced with qualified phrases, so descriptions such as "model
  performance review" or "election night results dashboard" no longer give the high tier.
- The EU AI Act content now follows Regulation (EU) 2024/1689 as amended by Regulation (EU)
  2026/1744, reviewed 2026-11-28. That covers Art. 5(1)(e) to (g) and the new points (ba)
  and (bb), Art. 50(3) and 50(4), Art. 4 AI literacy for every tier, deployer obligations,
  and application dates on every obligation, such as 2 December 2027 for Annex III systems.
- Vocabulary: reports speak of evidence coverage, severity-weighted coverage, blocking gaps
  and an indicative EU AI Act tier, and never say "compliant". The 80% threshold is gone.
  Every report carries the same disclaimer.
- New `--fail-on {critical,high,medium,low,none}` option sets which failed controls count as
  blocking gaps (default `high`).
- The flag check is strict: for an object with `exists`, `enabled`, `conducted` or
  `documented`, the first of these keys present must be exactly `true`.
- The high-risk "compliance rate" check is replaced by evidence indicators by article,
  derived from the catalog mappings, with "not covered by this catalog" where no control maps
  to an article. Each control is shown with the references that map it, for example
  `GOV-07 PASS (Art. 15(5))`, because a control may cover only one paragraph of an article.
- `main.py report` combines evaluation, classification and article evidence. It exits 1 for
  blocking gaps or for a high tier with a failed control mapped to Arts. 9 to 15, and 3 for an
  unacceptable tier.
- The sample profile now declares `risk_tier: "minimal"` with a rationale. It used to come
  out as high risk only because of a substring match.
- `init` generates the profile template from the catalog, refuses to overwrite an existing
  file unless `--force` is given, and adds `intended_purpose` and `risk_tier_rationale`.
- The web app reads a generated catalog and a shared rules engine, so its results match the
  CLI. Profile text is no longer inserted as HTML.
- LICENSE, CITATION.cff and the BibTeX entry now give 2025-2026 or 2026, matching the first
  commit (2025-12-24). The Python badge says 3.11+, the versions CI tests.

### Added

- Reference data: `controls/eu_ai_act.yaml` (official article titles, application dates,
  prohibited practices, Annex III areas, Art. 50 triggers, obligations) and
  `controls/nist_ai_rmf_1_0.yaml` (the 72 AI RMF 1.0 subcategories with their text).
- Validator checks: article titles against the official titles, NIST subcategory IDs, the
  `eu_ai_act` shape, evidence paths, templates that would pass on their own, the legacy
  field, and duplicate IDs. Output in table, Markdown or JSON.
- `tools/build_catalog.py`, which generates `docs/catalog.js` for the web app and
  `controls/nist_ai_rmf_mapping.md`, with a `--check` mode for CI.
- `tools/regen_examples.py`, which regenerates the files in `examples/`, with a `--check`
  mode.
- Tests under `tests/` (evaluation, classifier, validator, CLI, generated files, and a
  Python and JavaScript parity test) and a GitHub Actions workflow that runs them on Python
  3.11, 3.12 and 3.13.
- Example profiles in `examples/profiles/`: a CV screening system (declared high) and a
  support chatbot (limited, from the keyword screen).
- Provenance metadata in every report, `validate` included: tool and catalog versions, the
  EU AI Act baseline, catalog and profile paths with SHA-256 hashes, a UTC timestamp that
  honours `SOURCE_DATE_EPOCH`, and the disclaimer.
- `--version` on `main.py` and the standalone scripts, and Markdown output for `validate`,
  `evaluate`, `classify` and `report`.
- `requirements.txt`, `requirements-dev.txt`, `pytest.ini`, `CONTRIBUTING.md`,
  `SECURITY.md`, this changelog, and a `.gitattributes` that checks out text files with LF
  line endings, so the `--check` modes and the hashes in the examples also work on Windows.

## [1.0.0] - 2025-12-24

### Added

- Initial release: a catalog of 15 governance controls with NIST AI RMF and EU AI Act
  references, a catalog validator, a profile evaluator with severity-weighted scoring, an EU
  AI Act risk-tier classifier and a sample system profile.
- Added later without a separate version number: the unified `main.py` CLI with Markdown
  and JSON output, batch mode, severity filters, the `init` template generator and the web
  app (2025-12-25), and `CITATION.cff` (2026-06-28).
