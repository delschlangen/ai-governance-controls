# Security policy

## Reporting a vulnerability

Please report security problems privately, not in a public issue or pull request.

Use GitHub's private vulnerability reporting: open the repository's **Security** tab and
choose **Report a vulnerability**, or go straight to
<https://github.com/delschlangen/ai-governance-controls/security/advisories/new>.
Only you and the maintainer can see the report.

Please include:

- the affected file or command, and the version (`python src/main.py --version`) or commit
- steps to reproduce, with a minimal profile or catalog file if one is needed
- what an attacker could achieve

This is a single-maintainer project, so responses are best effort. Replies come in the
private advisory thread.

## Supported versions

Only the latest release receives fixes. At present that is 1.1.0.

## Scope

In scope:

- The Python CLI in `src/` and `tools/`, for example code execution or file writes outside
  the requested output path triggered by a crafted profile or catalog file. YAML is read with
  `yaml.safe_load`.
- The web app in `docs/`, for example script injection through text in a pasted profile.
  The app runs entirely in the browser and does not upload profiles.
- The GitHub Actions workflow in `.github/workflows/`.

Out of scope, but welcome as ordinary issues:

- Wrong or outdated legal or framework citations, mappings or remediation advice.
- Classification results you disagree with. The keyword screen is a prompt to review a
  system, not a legal classification.
