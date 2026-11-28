/*
 * engine.js - evaluation and EU AI Act classification for the web app.
 *
 * Pure logic, no DOM. A line-by-line port of:
 *   src/catalog.py           normalize_text, phrase_in, clean_text, percent,
 *                            severity_level, eu_ref_base, eu_official_title,
 *                            short_eu_ref, format_eu_ref, evidence_key,
 *                            eu_baseline, and the profile checks of
 *                            load_profile_with_hash (parseProfile)
 *   src/evaluate_profile.py  truthy, get_path, evaluate_controls,
 *                            calculate_scores, is_blocking, control_json
 *   src/risk_tier.py         screen_texts, match_entry, screen, classify,
 *                            obligations_for, article_evidence,
 *                            core_article_failures, recommendation
 * The classifier algorithm is written out step by step in the docstring of
 * src/risk_tier.py. Change the Python and this file together; the parity
 * test (tests/test_parity.py) runs both on the same fixtures.
 *
 * All catalog and reference data comes from window.AIGC_CATALOG, written by
 * tools/build_catalog.py into docs/catalog.js. Nothing here is copied from
 * the YAML files.
 *
 * Browser: load docs/catalog.js first; the API is window.AIGC.
 * Node:    module.exports. If window.AIGC_CATALOG is not defined (for example
 *          a plain require() without a window global), call
 *          useCatalog(catalogObject) before anything else.
 *
 * Results use the same keys as the Python JSON reports (snake_case), so the
 * two can be compared directly.
 */
(function (root, factory) {
    'use strict';
    var api = factory(root);
    if (typeof module === 'object' && module && module.exports) {
        module.exports = api;
    }
    if (typeof window !== 'undefined' && window) {
        window.AIGC = api;
    }
}(typeof window !== 'undefined' ? window : (typeof globalThis !== 'undefined' ? globalThis : this), function (root) {
    'use strict';

    // -------------------------------------------------------------------------
    // Tool constants (the same values as src/catalog.py and src/risk_tier.py;
    // these are tool behaviour, not catalog data)
    // -------------------------------------------------------------------------

    var DEFAULT_FAIL_ON = 'high';
    var EVIDENCE_PREFIX = 'system_profile.';
    var FLAG_KEYS = ['exists', 'enabled', 'conducted', 'documented'];
    var DECLARABLE_TIERS = ['unacceptable', 'high', 'limited', 'minimal'];
    var TIER_RANK = { unacceptable: 3, high: 2, limited: 1, minimal: 0, undetermined: 0 };
    var SCREEN_FIELDS = ['system_name', 'system_description', 'intended_purpose'];
    var CORE_ARTICLES = ['9', '10', '11', '12', '13', '14', '15'];
    var SCREEN_LISTS = [
        ['prohibited', 'prohibited_practices'],
        ['annex_iii', 'annex_iii_areas'],
        ['transparency', 'transparency_triggers']
    ];
    var SCREEN_TIER_CATEGORY = { unacceptable: 'prohibited', high: 'annex_iii', limited: 'transparency' };
    var UNDETERMINED_REASON = 'No indicators found. This does not mean the system is minimal risk: classify it manually ' +
        'and record risk_tier (and risk_tier_rationale) in the profile.';
    var GPAI_NOTE = 'If you place a general-purpose AI model on the market, the obligations in Chapter V ' +
        '(Arts. 51 to 56) have applied since 2 August 2025; models placed on the market before ' +
        'that date have until 2 August 2027 (Art. 111(3)).';
    var DECLARED_VALUE_LIMIT = 80;
    var MAX_JSON_DEPTH = 100;
    var DECLARED_PROHIBITED_FROM = '2025-02-02';
    var EVIDENCE_HEADING = 'Evidence indicators by article (self-declared; not a conformity assessment)';
    var BASIS_LABELS = { declared: 'declared in profile', keyword_screen: 'keyword screen' };

    // -------------------------------------------------------------------------
    // Catalog access
    // -------------------------------------------------------------------------

    var explicitCatalog = null;

    function useCatalog(data) {
        explicitCatalog = data || null;
        return api;
    }

    function catalog() {
        var data = explicitCatalog || (root && root.AIGC_CATALOG);
        if (!data || typeof data !== 'object') {
            throw new Error('AIGC_CATALOG is not loaded: include docs/catalog.js before docs/engine.js, or call useCatalog()');
        }
        return data;
    }

    function severities() {
        return listOf(catalog().severities);
    }

    function severityWeights() {
        return dictOf(catalog().severity_weights);
    }

    function failOnChoices() {
        return severities().concat(['none']);
    }

    // -------------------------------------------------------------------------
    // Python-like helpers. JSON values only: objects, arrays, strings,
    // numbers, booleans and null. Works across realms (vm contexts), so no
    // instanceof and no prototype checks.
    // -------------------------------------------------------------------------

    var hasOwn = Object.prototype.hasOwnProperty;

    /** isinstance(v, dict) */
    function isDict(v) {
        return v !== null && typeof v === 'object' && !Array.isArray(v);
    }

    /** key in d (own properties only, never the prototype chain) */
    function has(d, key) {
        return isDict(d) && hasOwn.call(d, key);
    }

    /** d.get(key, default); default is None (null) when omitted */
    function get(d, key, dflt) {
        if (has(d, key) && d[key] !== undefined) {
            return d[key];
        }
        return dflt === undefined ? null : dflt;
    }

    /** `value or []` used for iteration: only a list yields usable items */
    function listOf(v) {
        return Array.isArray(v) ? v : [];
    }

    /** `value or {}` used for lookups */
    function dictOf(v) {
        return isDict(v) ? v : {};
    }

    /** str(value) for the scalar values that occur in the reference data */
    function pyStr(v) {
        if (v === null || v === undefined) {
            return 'None';
        }
        if (v === true) {
            return 'True';
        }
        if (v === false) {
            return 'False';
        }
        return String(v);
    }

    /** isinstance(v, str) and v.strip() */
    function nonBlank(v) {
        return typeof v === 'string' && v.trim() !== '';
    }

    // -------------------------------------------------------------------------
    // src/catalog.py
    // -------------------------------------------------------------------------

    /** severity_level: critical 4, high 3, medium 2, low 1; anything else 0 */
    function severityLevel(severity) {
        if (typeof severity !== 'string') {
            return 0;
        }
        var value = get(severityWeights(), severity.trim().toLowerCase(), 0);
        return typeof value === 'number' ? value : 0;
    }

    /**
     * percent: numerator/denominator as a percentage with one decimal, rounded
     * half up, in integer arithmetic so that Python and JavaScript agree:
     * tenths = floor((2000 * n + d) / (2 * d)); percent = tenths / 10.
     */
    function percent(numerator, denominator) {
        if (!(denominator > 0)) {
            return 0;
        }
        var a = 2000 * numerator + denominator;
        var b = 2 * denominator;
        var tenths = Math.floor(a / b);
        if (tenths * b > a) {
            tenths -= 1;
        } else if ((tenths + 1) * b <= a) {
            tenths += 1;
        }
        return tenths / 10;
    }

    var MARKS = (function () {
        try {
            return new RegExp('\\p{M}', 'gu');
        } catch (e) {
            return /[̀-ͯ᪰-᫿᷀-᷿⃐-⃿︠-︯]/g;
        }
    }());
    var NON_ALNUM = /[^a-z0-9]+/g;

    /**
     * normalize_text: non-strings give ""; Unicode NFKD; drop combining marks
     * (general category M); lower-case; every run of characters outside
     * [a-z0-9] becomes one space; strip.
     */
    function normalizeText(value) {
        if (typeof value !== 'string') {
            return '';
        }
        var text = value.normalize('NFKD');
        text = text.replace(MARKS, '');
        text = text.toLowerCase();
        text = text.replace(NON_ALNUM, ' ');
        return text.trim();
    }

    // C0 and C1 control characters, DEL, and the line and paragraph separators
    var UNSAFE_TEXT = /[\u0000-\u001f\u007f-\u009f\u2028\u2029]+/g;

    /**
     * clean_text: every run of control characters and line separators becomes
     * one space; trim(); with a limit, text longer than `limit` code points
     * keeps its first limit - 3 code points followed by "...".
     */
    function cleanText(value, limit) {
        var text = String(value).replace(UNSAFE_TEXT, ' ').trim();
        if (limit !== undefined && limit !== null) {
            var chars = Array.from(text);
            if (chars.length > limit) {
                text = chars.slice(0, Math.max(0, limit - 3)).join('') + '...';
            }
        }
        return text;
    }

    // A lone surrogate: with the u flag a well-formed pair is one code point
    // outside this range, so only unpaired halves match.
    var LONE_SURROGATE = /[\uD800-\uDFFF]/u;

    /**
     * The checks of load_profile_with_hash in src/catalog.py, without
     * recursion: numbers that JSON.parse turned into Infinity (Python rejects
     * them as out of range), nesting deeper than MAX_JSON_DEPTH (the top level
     * counts as 1), and strings or keys with an unpaired surrogate escape.
     * Returns a message, or null when the value is fine.
     */
    function jsonValueProblem(value) {
        var stack = [[value, 1]];
        while (stack.length) {
            var item = stack.pop();
            var node = item[0];
            var depth = item[1];
            if (typeof node === 'number') {
                if (!isFinite(node)) {
                    return 'a number is out of range (larger than about 1.8e308)';
                }
            } else if (typeof node === 'string') {
                if (LONE_SURROGATE.test(node)) {
                    return 'unpaired surrogate escape (\\uD800-\\uDFFF)';
                }
            } else if (node !== null && typeof node === 'object') {
                if (depth > MAX_JSON_DEPTH) {
                    return 'nesting is too deep (more than ' + MAX_JSON_DEPTH + ' levels)';
                }
                var keys = Object.keys(node);
                for (var i = 0; i < keys.length; i++) {
                    if (!Array.isArray(node) && LONE_SURROGATE.test(keys[i])) {
                        return 'unpaired surrogate escape (\\uD800-\\uDFFF)';
                    }
                    stack.push([node[keys[i]], depth + 1]);
                }
            }
        }
        return null;
    }

    /**
     * Parse profile text like the CLI does. A leading byte order mark is
     * ignored. Throws the SyntaxError of JSON.parse for malformed JSON, and a
     * RangeError (name "RangeError") for a value the CLI rejects with exit
     * code 4. The result may still be a non-object; the caller checks that.
     */
    function parseProfile(text) {
        var value = JSON.parse(String(text).replace(/^\uFEFF/, ''));
        var problem = jsonValueProblem(value);
        if (problem) {
            throw new RangeError(problem);
        }
        return value;
    }

    /** phrase_in: whole-word match of the normalised phrase in the normalised text */
    function phraseIn(textNorm, phrase) {
        var phraseNorm = normalizeText(phrase);
        if (!phraseNorm || !textNorm) {
            return false;
        }
        return (' ' + textNorm + ' ').indexOf(' ' + phraseNorm + ' ') !== -1;
    }

    var ANNEX_REF = /^Annex ([IVXLC]+)(?![A-Za-z])/;
    var ARTICLE_REF = /^(\d+[a-z]?)((?:\([0-9a-z]+\))*)$/;

    /** eu_ref_base: "17(1)(m)" -> "17", "4a" -> "4a", "Annex IV" -> "Annex IV"; null if unparseable */
    function euRefBase(ref) {
        if (typeof ref !== 'string') {
            return null;
        }
        ref = ref.trim();
        var match = ANNEX_REF.exec(ref);
        if (match) {
            return 'Annex ' + match[1];
        }
        match = ARTICLE_REF.exec(ref);
        if (match) {
            return match[1];
        }
        return null;
    }

    /** eu_official_title: official title of an article or annex, or null */
    function euOfficialTitle(eu, base) {
        if (!base) {
            return null;
        }
        if (base.indexOf('Annex ') === 0) {
            return get(dictOf(get(eu, 'annexes')), base);
        }
        var articles = dictOf(get(eu, 'articles'));
        if (has(articles, base)) {
            return articles[base];
        }
        return get(dictOf(get(eu, 'inserted_articles')), base);
    }

    /** short_eu_ref: "17(1)(m)" -> "Art. 17(1)(m)"; "Annex IV" unchanged */
    function shortEuRef(ref) {
        ref = pyStr(ref).trim();
        return ref.indexOf('Annex') === 0 ? ref : 'Art. ' + ref;
    }

    /** format_eu_ref: "Art. 17(1)(m) Quality management system (note)" */
    function formatEuRef(entry) {
        if (!isDict(entry)) {
            return shortEuRef(entry);
        }
        var text = shortEuRef(get(entry, 'ref', ''));
        var title = get(entry, 'title');
        if (nonBlank(title)) {
            text += ' ' + title.trim();
        }
        var note = get(entry, 'note');
        if (nonBlank(note)) {
            text += ' (' + note.trim() + ')';
        }
        return text;
    }

    /** evidence_key: "system_profile.logging" -> "logging" */
    function evidenceKey(evidence) {
        evidence = pyStr(evidence);
        return evidence.indexOf(EVIDENCE_PREFIX) === 0 ? evidence.slice(EVIDENCE_PREFIX.length) : evidence;
    }

    /** eu_baseline: "<citation>, reviewed <date>" from the catalog's frameworks.eu_ai_act */
    function euBaseline(frameworks) {
        var eu = dictOf(get(dictOf(frameworks), 'eu_ai_act'));
        var citation = pyStr(get(eu, 'citation') || 'Regulation (EU) 2024/1689');
        var reviewed = get(eu, 'reviewed');
        return reviewed ? citation + ', reviewed ' + pyStr(reviewed) : citation;
    }

    // -------------------------------------------------------------------------
    // src/evaluate_profile.py
    // -------------------------------------------------------------------------

    /**
     * truthy: does the value count as evidence?
     * null -> false; a boolean is itself; an object with a flag key (exists,
     * enabled, conducted, documented, first present wins) passes only when that
     * flag is exactly true; an object without flags passes when not empty; a
     * list passes when not empty; a string passes when not empty after trim();
     * a number passes.
     */
    function truthy(val) {
        if (val === null || val === undefined) {
            return false;
        }
        if (typeof val === 'boolean') {
            return val;
        }
        if (isDict(val)) {
            for (var i = 0; i < FLAG_KEYS.length; i++) {
                if (hasOwn.call(val, FLAG_KEYS[i])) {
                    return val[FLAG_KEYS[i]] === true;
                }
            }
            return Object.keys(val).length > 0;
        }
        if (typeof val === 'string') {
            return val.trim().length > 0;
        }
        if (Array.isArray(val)) {
            return val.length > 0;
        }
        if (typeof val === 'number') {
            return true;
        }
        return Boolean(val);
    }

    /** get_path: follow a dot path through nested objects (own keys only); null when missing */
    function getPath(obj, path) {
        var parts = String(path).split('.');
        var current = obj;
        for (var i = 0; i < parts.length; i++) {
            if (isDict(current) && hasOwn.call(current, parts[i])) {
                current = current[parts[i]];
            } else {
                return null;
            }
        }
        return current === undefined ? null : current;
    }

    function stringList(value) {
        var out = [];
        listOf(value).forEach(function (item) {
            if (typeof item === 'string' || typeof item === 'number') {
                out.push(String(item));
            }
        });
        return out;
    }

    /** evaluate_controls: every control (no filtering) against the profile */
    function evaluateControls(controls, profile) {
        var weights = severityWeights();
        return listOf(controls).map(function (control) {
            var severity = pyStr(get(control, 'severity', '')).trim().toLowerCase();
            var evidence = pyStr(get(control, 'evidence', ''));
            var path = evidenceKey(evidence);
            var value = getPath(profile, path);
            var refs = [];
            listOf(get(control, 'eu_ai_act')).forEach(function (entry) {
                if (isDict(entry) && typeof get(entry, 'ref') === 'string') {
                    var note = get(entry, 'note');
                    refs.push({
                        ref: entry.ref,
                        title: get(entry, 'title'),
                        note: nonBlank(note) ? note : null,
                        display: formatEuRef(entry)
                    });
                }
            });
            var remediation = dictOf(get(control, 'remediation'));
            var nistNote = get(control, 'nist_ai_rmf_note');
            return {
                id: get(control, 'id'),
                title: get(control, 'title', ''),
                requirement: get(control, 'requirement', ''),
                severity: severity,
                weight: has(weights, severity) ? weights[severity] : 1,
                passed: truthy(value),
                evidence: evidence,
                evidence_path: path,
                evidence_value: value,
                nist_ai_rmf: stringList(get(control, 'nist_ai_rmf')),
                nist_ai_rmf_note: nonBlank(nistNote) ? nistNote : null,
                eu_ai_act: refs,
                remediation: {
                    steps: stringList(get(remediation, 'steps')),
                    typical_evidence: stringList(get(remediation, 'typical_evidence'))
                }
            };
        });
    }

    function statusLabel(blocking) {
        return blocking === 0 ? 'No blocking gaps' : blocking + ' blocking gap(s)';
    }

    /** is_blocking: a failed control at or above fail_on ("none" disables the gate) */
    function isBlocking(result, failOn) {
        var level = severityLevel(failOn);
        return Boolean(level) && !result.passed && severityLevel(result.severity) >= level;
    }

    /** calculate_scores: scores over all results (pass the full catalog's results) */
    function calculateScores(results, failOn) {
        if (failOn === undefined || failOn === null) {
            failOn = DEFAULT_FAIL_ON;
        }
        var choices = failOnChoices();
        if (choices.indexOf(failOn) === -1) {
            throw new Error('fail_on must be one of ' + choices.join(', ') + ', got ' + JSON.stringify(failOn));
        }
        results = listOf(results);
        var total = results.length;
        var passed = 0;
        var totalWeight = 0;
        var earnedWeight = 0;
        results.forEach(function (r) {
            totalWeight += r.weight;
            if (r.passed) {
                passed += 1;
                earnedWeight += r.weight;
            }
        });
        var bySeverity = {};
        severities().forEach(function (severity) {
            var rows = results.filter(function (r) { return r.severity === severity; });
            if (rows.length) {
                var ok = rows.filter(function (r) { return r.passed; }).length;
                bySeverity[severity] = { total: rows.length, passed: ok, failed: rows.length - ok };
            }
        });
        var blocking = results.filter(function (r) { return isBlocking(r, failOn); })
            .map(function (r) { return r.id; });
        return {
            total: total,
            passed: passed,
            failed: total - passed,
            pass_rate: percent(passed, total),
            weighted_score: percent(earnedWeight, totalWeight),
            by_severity: bySeverity,
            fail_on: failOn,
            blocking_failures: blocking.length,
            blocking_controls: blocking,
            failed_controls: results.filter(function (r) { return !r.passed; }).map(function (r) { return r.id; }),
            status: blocking.length ? 'blocking_gaps' : 'no_blocking_gaps',
            status_label: statusLabel(blocking.length)
        };
    }

    /** control_json: a result as it appears in the JSON report (adds "blocking") */
    function controlJson(result, failOn) {
        return {
            id: result.id,
            title: result.title,
            requirement: result.requirement,
            severity: result.severity,
            weight: result.weight,
            passed: result.passed,
            blocking: isBlocking(result, failOn),
            evidence: result.evidence,
            evidence_path: result.evidence_path,
            evidence_value: result.evidence_value,
            nist_ai_rmf: result.nist_ai_rmf,
            nist_ai_rmf_note: result.nist_ai_rmf_note,
            eu_ai_act: result.eu_ai_act,
            remediation: result.remediation
        };
    }

    // -------------------------------------------------------------------------
    // src/risk_tier.py (steps refer to its module docstring)
    // -------------------------------------------------------------------------

    /** Step 2: [[field label, normalised text]] in screening order */
    function screenTexts(profile) {
        var texts = [];
        SCREEN_FIELDS.forEach(function (field) {
            var value = get(profile, field);
            if (typeof value === 'string') {
                texts.push([field, normalizeText(value)]);
            }
        });
        var inventory = get(profile, 'data_inventory');
        if (Array.isArray(inventory)) {
            inventory.forEach(function (item, index) {
                if (typeof item === 'string') {
                    texts.push(['data_inventory[' + index + ']', normalizeText(item)]);
                } else if (isDict(item) && typeof get(item, 'name') === 'string') {
                    texts.push(['data_inventory[' + index + '].name', normalizeText(item.name)]);
                }
            });
        }
        return texts.filter(function (pair) { return pair[1]; });
    }

    function phrases(value) {
        return listOf(value).filter(function (p) { return typeof p === 'string'; });
    }

    /** Step 3: match one entry's indicators against one normalised text */
    function matchEntry(indicators, text) {
        if (!isDict(indicators)) {
            return null;
        }
        var hits = phrases(get(indicators, 'any')).filter(function (p) { return phraseIn(text, p); });
        if (hits.length) {
            return { phrase: hits[0], phrases: hits, match: 'any' };
        }
        var groups = get(indicators, 'all_groups');
        if (Array.isArray(groups) && groups.length) {
            var found = [];
            for (var i = 0; i < groups.length; i++) {
                var first = null;
                var candidates = phrases(groups[i]);
                for (var j = 0; j < candidates.length; j++) {
                    if (phraseIn(text, candidates[j])) {
                        first = candidates[j];
                        break;
                    }
                }
                if (first === null) {
                    return null;
                }
                found.push(first);
            }
            return { phrase: found.join(' + '), phrases: found, match: 'all_groups' };
        }
        return null;
    }

    /** [ref, label, title] for an entry of one of the three screened lists */
    function entryIdentity(category, entry) {
        var ref;
        if (category === 'prohibited') {
            ref = pyStr(get(entry, 'point', ''));
            return [ref, 'Art. ' + ref, pyStr(get(entry, 'summary', ''))];
        }
        if (category === 'annex_iii') {
            ref = 'Annex III point ' + pyStr(get(entry, 'point', ''));
            return [ref, ref, pyStr(get(entry, 'title', ''))];
        }
        ref = pyStr(get(entry, 'ref', ''));
        return [ref, 'Art. ' + ref, pyStr(get(entry, 'summary', ''))];
    }

    /** Step 3: all indicators, in category, entry and text order */
    function screen(profile, eu) {
        var texts = screenTexts(profile);
        var indicators = [];
        SCREEN_LISTS.forEach(function (pair) {
            var category = pair[0];
            listOf(get(eu, pair[1])).forEach(function (entry) {
                if (!isDict(entry)) {
                    return;
                }
                var identity = entryIdentity(category, entry);
                texts.forEach(function (fieldText) {
                    var hit = matchEntry(get(entry, 'indicators'), fieldText[1]);
                    if (hit) {
                        indicators.push({
                            category: category,
                            ref: identity[0],
                            label: identity[1],
                            title: identity[2],
                            phrase: hit.phrase,
                            phrases: hit.phrases,
                            field: fieldText[0],
                            match: hit.match
                        });
                    }
                });
            });
        });
        return indicators;
    }

    function hasCategory(indicators, category) {
        return indicators.some(function (i) { return i.category === category; });
    }

    /** Step 4 */
    function screenTierOf(indicators) {
        if (hasCategory(indicators, 'prohibited')) {
            return 'unacceptable';
        }
        if (hasCategory(indicators, 'annex_iii')) {
            return 'high';
        }
        if (hasCategory(indicators, 'transparency')) {
            return 'limited';
        }
        return 'undetermined';
    }

    /** json_kind: "a boolean", "a number", "an array", "an object" */
    function jsonKind(value) {
        if (Array.isArray(value)) {
            return 'an array';
        }
        if (isDict(value)) {
            return 'an object';
        }
        return { boolean: 'a boolean', number: 'a number' }[typeof value] || 'a value';
    }

    /** Step 5: [declared tier or null, warning or null] */
    function declaredTierOf(profile) {
        var value = get(profile, 'risk_tier');
        if (value === null) {
            return [null, null];
        }
        var choices = DECLARABLE_TIERS.join(', ');
        if (typeof value === 'string') {
            var cleaned = value.trim().toLowerCase();
            if (cleaned === '') {
                return [null, null];
            }
            if (DECLARABLE_TIERS.indexOf(cleaned) !== -1) {
                return [cleaned, null];
            }
            return [null, "risk_tier '" + cleanText(value, DECLARED_VALUE_LIMIT) + "' is not one of " + choices + '; ignored'];
        }
        return [null, 'risk_tier (' + jsonKind(value) + ') is not one of ' + choices + '; ignored'];
    }

    function indicatorReason(indicator) {
        return indicator.label + ' (' + indicator.title + "): matched '" + indicator.phrase + "' in " + indicator.field;
    }

    /** Entries of eu[key] that produced at least one indicator, in YAML order */
    function uniqueEntries(eu, key, category, indicators) {
        var matchedRefs = [];
        indicators.forEach(function (i) {
            if (i.category === category && matchedRefs.indexOf(i.ref) === -1) {
                matchedRefs.push(i.ref);
            }
        });
        return listOf(get(eu, key)).filter(function (entry) {
            return isDict(entry) && matchedRefs.indexOf(entryIdentity(category, entry)[0]) !== -1;
        });
    }

    /** Date from which high-risk obligations apply */
    function highRiskDate(indicators, eu) {
        var dates = dictOf(get(eu, 'high_risk_application'));
        if (hasCategory(indicators, 'annex_iii')) {
            return pyStr(get(dates, 'annex_iii'));
        }
        return pyStr(get(dates, 'annex_iii')) + ' (Annex III) or ' + pyStr(get(dates, 'annex_i')) + ' (Annex I)';
    }

    function obligation(ref, text, dutyHolder, appliesFrom, note) {
        return {
            ref: pyStr(ref),
            text: pyStr(text),
            duty_holder: pyStr(dutyHolder),
            applies_from: appliesFrom === null || appliesFrom === undefined ? null : pyStr(appliesFrom),
            note: nonBlank(note) ? note : null
        };
    }

    function tableObligations(entries, dutyHolder, appliesFrom, useOwnDate) {
        return listOf(entries).filter(isDict).map(function (o) {
            return obligation(get(o, 'ref'), get(o, 'text'),
                dutyHolder === undefined ? get(o, 'duty_holder') : dutyHolder,
                useOwnDate ? get(o, 'applies_from') : appliesFrom);
        });
    }

    /** Step 8 */
    function obligationsFor(tier, indicators, eu) {
        var table = dictOf(get(eu, 'obligations'));
        var result = tableObligations(get(table, 'all'), undefined, null, true);
        if (tier === 'unacceptable') {
            var dates = uniqueEntries(eu, 'prohibited_practices', 'prohibited', indicators)
                .filter(function (e) { return Boolean(get(e, 'applies_from')); })
                .map(function (e) { return pyStr(get(e, 'applies_from')); })
                .sort();
            var applies = dates.length ? dates[0] : DECLARED_PROHIBITED_FROM;
            result = result.concat(tableObligations(get(table, 'unacceptable'), undefined, applies, false));
        }
        if (tier === 'high') {
            var high = dictOf(get(table, 'high'));
            var date = highRiskDate(indicators, eu);
            ['provider', 'deployer'].forEach(function (holder) {
                result = result.concat(tableObligations(get(high, holder), holder, date, false));
            });
        }
        if (tier !== 'unacceptable') {
            uniqueEntries(eu, 'transparency_triggers', 'transparency', indicators).forEach(function (entry) {
                result.push(obligation(get(entry, 'ref'), get(entry, 'summary'), get(entry, 'duty_holder'),
                    get(entry, 'applies_from'), get(entry, 'transition')));
            });
        }
        if (tier === 'minimal') {
            result = result.concat(tableObligations(get(table, 'minimal'), undefined, null, true));
        }
        return result;
    }

    /** Indicative tier for a profile (steps 1-10 of the risk_tier.py docstring) */
    function classify(profile, eu, results) {
        if (eu === undefined || eu === null) {
            eu = catalog().eu;
        }
        var indicators = screen(profile, eu);
        var screenTier = screenTierOf(indicators);
        var declaredPair = declaredTierOf(profile);
        var declared = declaredPair[0];
        var warnings = declaredPair[1] ? [declaredPair[1]] : [];
        var tier = declared ? declared : screenTier;
        var basis = declared ? 'declared' : 'keyword_screen';

        if (declared && TIER_RANK[screenTier] > TIER_RANK[declared]) {
            var category = SCREEN_TIER_CATEGORY[screenTier];
            var first = indicators.filter(function (i) { return i.category === category; })[0];
            warnings.push("Keyword screen matched '" + first.phrase + "' in " + first.field + ' (' + first.label + '); ' +
                "the declared tier is '" + declared + "'. Check the classification.");
        }

        var screenReasons = indicators.map(indicatorReason);
        var reasons;
        if (declared) {
            reasons = ['Declared in profile: risk_tier = ' + declared];
            var rationale = get(profile, 'risk_tier_rationale');
            rationale = typeof rationale === 'string' ? cleanText(rationale) : '';
            if (rationale) {
                reasons.push('Rationale: ' + rationale);
            }
            reasons = reasons.concat(screenReasons.map(function (r) { return 'Keyword screen: ' + r; }));
        } else {
            reasons = screenReasons.length ? screenReasons : [UNDETERMINED_REASON];
        }

        var notes = [];
        if (indicators.some(function (i) { return i.category === 'transparency' && i.ref === '50(2)'; })) {
            notes.push(GPAI_NOTE);
        }
        var regulation = dictOf(get(eu, 'regulation'));
        notes.push('EU AI Act baseline: ' + pyStr(get(regulation, 'citation')) + ', reviewed ' +
            pyStr(get(regulation, 'reviewed')) + '.');

        return {
            tier: tier,
            basis: basis,
            declared_tier: declared,
            screen_tier: screenTier,
            indicators: indicators,
            reasons: reasons,
            obligations: obligationsFor(tier, indicators, eu),
            warnings: warnings,
            notes: notes,
            article_evidence: results !== undefined && results !== null && tier === 'high'
                ? articleEvidence(results, null, eu) : []
        };
    }

    /**
     * article_evidence: per-article view of the evaluation results, for the
     * articles in eu.evidence_articles (written into catalog.js from
     * risk_tier.EVIDENCE_ARTICLES). Refs come from `controls` (matched by id)
     * when given, otherwise from each result's own eu_ai_act list.
     */
    function articleEvidence(results, controls, eu) {
        if (eu === undefined || eu === null) {
            eu = catalog().eu;
        }
        var articles = get(eu, 'evidence_articles');
        if (!Array.isArray(articles)) {
            articles = listOf(get(dictOf(catalog().eu), 'evidence_articles'));
        }
        var refsById = new Map();
        listOf(controls).forEach(function (control) {
            if (isDict(control)) {
                refsById.set(get(control, 'id'), listOf(get(control, 'eu_ai_act'))
                    .filter(function (r) { return isDict(r) && typeof get(r, 'ref') === 'string'; })
                    .map(function (r) { return r.ref; }));
            }
        });
        return articles.map(function (article) {
            var mapped = [];
            listOf(results).forEach(function (result) {
                var refs;
                var key = get(result, 'id');
                if (refsById.has(key)) {
                    refs = refsById.get(key);
                } else {
                    refs = listOf(get(result, 'eu_ai_act')).filter(isDict).map(function (r) { return get(r, 'ref'); });
                }
                var hits = refs.filter(function (ref) { return euRefBase(ref) === article; });
                if (hits.length) {
                    mapped.push({ id: get(result, 'id'), title: get(result, 'title'),
                        passed: Boolean(get(result, 'passed')), refs: hits });
                }
            });
            var total = mapped.length;
            var passed = mapped.filter(function (m) { return m.passed; }).length;
            return {
                article: article,
                title: euOfficialTitle(eu, article),
                status: total ? 'covered' : 'not_covered',
                passed: passed,
                total: total,
                summary: total ? passed + ' of ' + total + ' mapped controls have evidence' : 'not covered by this catalog',
                controls: mapped
            };
        });
    }

    /** core_article_failures: ids of failed controls mapped to Arts. 9-15 (unique, in order) */
    function coreArticleFailures(evidence) {
        var failed = [];
        listOf(evidence).forEach(function (row) {
            if (CORE_ARTICLES.indexOf(row.article) !== -1) {
                row.controls.forEach(function (control) {
                    if (!control.passed && failed.indexOf(control.id) === -1) {
                        failed.push(control.id);
                    }
                });
            }
        });
        return failed;
    }

    /** recommendation: one line for the combined report (first rule that applies) */
    function recommendation(scores, classification, eu) {
        if (eu === undefined || eu === null) {
            eu = catalog().eu;
        }
        var tier = classification.tier;
        if (tier === 'unacceptable') {
            var labels = [];
            classification.indicators.forEach(function (indicator) {
                if (indicator.category === 'prohibited' && labels.indexOf(indicator.label) === -1) {
                    labels.push(indicator.label);
                }
            });
            var points = labels.length ? labels.join(', ') : 'declared in profile';
            return 'Possible prohibited practice under Art. 5 of the EU AI Act (' + points + '). ' +
                'Do not deploy until this has been reviewed by counsel.';
        }
        var blocking = get(scores, 'blocking_failures', 0);
        if (blocking > 0) {
            return 'Close ' + blocking + ' blocking gap(s) (severity ' + pyStr(get(scores, 'fail_on')) +
                ' or above) before production use.';
        }
        if (tier === 'undetermined') {
            return 'Risk tier undetermined: classify the system and record risk_tier in the profile.';
        }
        if (tier === 'high') {
            return 'Indicative high-risk system: review the evidence indicators by article and plan for ' +
                'obligations that apply from ' + highRiskDate(classification.indicators, eu) + '.';
        }
        return 'No blocking gaps in this self-assessment. Review again when the system changes.';
    }

    /**
     * The combined report of "main.py report -f json" without the metadata
     * block (file paths and hashes do not exist in the browser):
     * {summary, evaluation: {summary, controls, nist_text}, classification}.
     */
    function buildReport(profile, failOn) {
        if (failOn === undefined || failOn === null) {
            failOn = DEFAULT_FAIL_ON;
        }
        var data = catalog();
        var results = evaluateControls(data.controls, profile);
        var scores = calculateScores(results, failOn);
        var classification = classify(profile, data.eu, results);
        var nist = dictOf(data.nist);
        var nistText = {};
        results.forEach(function (r) {
            r.nist_ai_rmf.forEach(function (sid) {
                if (has(nist, sid)) {
                    nistText[sid] = nist[sid];
                }
            });
        });
        return {
            summary: {
                evidence_coverage: scores.pass_rate,
                passed: scores.passed,
                total: scores.total,
                weighted_score: scores.weighted_score,
                fail_on: failOn,
                blocking_failures: scores.blocking_failures,
                blocking_controls: scores.blocking_controls,
                status: scores.status,
                status_label: scores.status_label,
                indicative_tier: classification.tier,
                tier_basis: classification.basis,
                recommendation: recommendation(scores, classification, data.eu)
            },
            evaluation: {
                summary: scores,
                controls: results.map(function (r) { return controlJson(r, failOn); }),
                nist_text: nistText
            },
            classification: classification
        };
    }

    var api = {
        // constants
        DEFAULT_FAIL_ON: DEFAULT_FAIL_ON,
        MAX_JSON_DEPTH: MAX_JSON_DEPTH,
        FLAG_KEYS: FLAG_KEYS.slice(),
        BASIS_LABELS: BASIS_LABELS,
        EVIDENCE_HEADING: EVIDENCE_HEADING,
        CORE_ARTICLES: CORE_ARTICLES.slice(),
        // catalog
        useCatalog: useCatalog,
        catalog: catalog,
        failOnChoices: failOnChoices,
        // catalog.py
        severityLevel: severityLevel,
        percent: percent,
        normalizeText: normalizeText,
        phraseIn: phraseIn,
        cleanText: cleanText,
        jsonValueProblem: jsonValueProblem,
        parseProfile: parseProfile,
        euRefBase: euRefBase,
        euOfficialTitle: euOfficialTitle,
        shortEuRef: shortEuRef,
        formatEuRef: formatEuRef,
        evidenceKey: evidenceKey,
        euBaseline: euBaseline,
        // evaluate_profile.py
        truthy: truthy,
        getPath: getPath,
        evaluateControls: evaluateControls,
        isBlocking: isBlocking,
        calculateScores: calculateScores,
        controlJson: controlJson,
        // risk_tier.py
        screenTexts: screenTexts,
        matchEntry: matchEntry,
        screen: screen,
        screenTierOf: screenTierOf,
        jsonKind: jsonKind,
        declaredTierOf: declaredTierOf,
        obligationsFor: obligationsFor,
        highRiskDate: highRiskDate,
        classify: classify,
        articleEvidence: articleEvidence,
        coreArticleFailures: coreArticleFailures,
        recommendation: recommendation,
        // combined
        buildReport: buildReport
    };
    return api;
}));
