// Parity harness for tests/test_parity.py.
//
// Loads docs/catalog.js and docs/engine.js into a node:vm context in which
// `window` is the context's global object (as in a browser), then evaluates
// and classifies each profile with the web engine and prints one JSON
// document on stdout:
//
//   {"engine_api": [...], "results": [{"file", "controls", "scores",
//    "classification", "recommendation"} | {"file", "error"}]}
//
// "scores" holds calculateScores() for every --fail-on choice. Python computes
// the same structure with src/evaluate_profile.py and src/risk_tier.py.
// A profile that engine.parseProfile() rejects, or that is not a JSON object,
// gives {"file", "error"}; Python's catalog.load_profile() must reject it too.
//
// Usage: node tests/js/parity_harness.js REPO_DIR PROFILE.json [PROFILE.json ...]
'use strict';

const fs = require('fs');
const path = require('path');
const vm = require('vm');

const FAIL_ON_CHOICES = ['critical', 'high', 'medium', 'low', 'none'];

function main(argv) {
    if (argv.length < 1) {
        process.stderr.write('usage: node parity_harness.js REPO_DIR PROFILE.json [...]\n');
        return 2;
    }
    const repo = argv[0];
    const files = argv.slice(1);

    const context = {};
    context.window = context; // window === globalThis inside the context
    vm.createContext(context);
    for (const name of ['catalog.js', 'engine.js']) {
        const file = path.join(repo, 'docs', name);
        vm.runInContext(fs.readFileSync(file, 'utf8'), context, { filename: file });
    }
    const engine = context.AIGC;
    const catalog = context.AIGC_CATALOG;
    if (!engine || !catalog) {
        process.stderr.write('docs/engine.js did not define window.AIGC, or docs/catalog.js did not define window.AIGC_CATALOG\n');
        return 1;
    }

    const results = files.map(function (file) {
        let profile;
        try {
            // parseProfile applies the same input checks as the CLI's loader
            // (numbers out of range, nesting depth, unpaired surrogates).
            profile = engine.parseProfile(fs.readFileSync(file, 'utf8'));
        } catch (err) {
            return { file: file, error: String(err && err.message ? err.message : err) };
        }
        if (profile === null || typeof profile !== 'object' || Array.isArray(profile)) {
            return { file: file, error: 'the profile must be a JSON object' };
        }
        const evaluated = engine.evaluateControls(catalog.controls, profile);
        const scores = {};
        FAIL_ON_CHOICES.forEach(function (failOn) {
            scores[failOn] = engine.calculateScores(evaluated, failOn);
        });
        const classification = engine.classify(profile, catalog.eu, evaluated);
        return {
            file: file,
            controls: evaluated.map(function (r) {
                return { id: r.id, passed: r.passed, severity: r.severity, evidence_path: r.evidence_path };
            }),
            scores: scores,
            classification: classification,
            recommendation: engine.recommendation(scores.high, classification, catalog.eu)
        };
    });

    process.stdout.write(JSON.stringify({ engine_api: Object.keys(engine).sort(), results: results }));
    return 0;
}

process.exitCode = main(process.argv.slice(2));
