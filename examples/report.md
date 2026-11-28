# AI governance control evaluation

- **System:** Acme Risk Triage
- **Description:** ML-powered ticket routing and priority classification for customer support
- **Profile:** src/sample_system_profile.json (sha256 a9e09fa83ad4)
- **Catalog:** controls/controls.yaml version 1.1.0, updated 2026-11-28 (sha256 63944e479291)
- **EU AI Act baseline:** Regulation (EU) 2024/1689, as amended by Regulation (EU) 2026/1744, reviewed 2026-11-28
- **Generated:** 2026-11-28T00:00:00Z by ai-governance-controls 1.1.0

## Summary

- **Evidence coverage:** 14 of 15 controls have evidence (93.3%)
- **Severity-weighted coverage:** 94.7% (weights: critical 4, high 3, medium 2, low 1)
- **Blocking gaps:** No blocking gaps (gate: failed controls of severity high or above)

### By severity

| Severity | Controls | With evidence | Gaps |
|---|---:|---:|---:|
| high | 9 | 9 | 0 |
| medium | 5 | 4 | 1 |
| low | 1 | 1 | 0 |

## Controls

| ID | Control | Severity | Result |
|---|---|---|---|
| GOV-01 | System owner assigned | high | PASS |
| GOV-02 | Data inventory exists | high | PASS |
| GOV-03 | Logging enabled | medium | PASS |
| GOV-04 | Model change control | high | PASS |
| GOV-05 | Incident response playbook | high | PASS |
| GOV-06 | Vendor due diligence | medium | FAIL |
| GOV-07 | Access control | high | PASS |
| GOV-08 | Data retention defined | medium | PASS |
| GOV-09 | Monitoring & alerting | medium | PASS |
| GOV-10 | User-facing transparency | low | PASS |
| GOV-11 | Model documentation | high | PASS |
| GOV-12 | Training data provenance | high | PASS |
| GOV-13 | Bias and fairness testing | high | PASS |
| GOV-14 | Human oversight mechanism | high | PASS |
| GOV-15 | Output monitoring | medium | PASS |

## Gaps and remediation

### GOV-06 Vendor due diligence

- **Severity:** medium (not blocking)
- **Requirement:** Vendors have documented security + privacy review.
- **Evidence:** system_profile.vendor_review = `{"exists": false}`

**NIST AI RMF 1.0:**

- GOVERN 6.1: Policies and procedures are in place that address AI risks associated with third-party entities, including risks of infringement of a third-party's intellectual property or other rights.
- MAP 4.1: Approaches for mapping AI technology and legal risks of its components - including the use of third-party data or software - are in place, followed, and documented, as are risks of infringement of a third party's intellectual property or other rights.
- MANAGE 3.1: AI risks and benefits from third-party resources are regularly monitored, and risk controls are applied and documented.

**EU AI Act:**

- Art. 25(4) Responsibilities along the AI value chain (written agreement with suppliers of tools, services, components or processes used in a high-risk system)

**Remediation steps:**

1. Assess each vendor of models, data, tools or services with a questionnaire covering security, privacy and AI-specific risks
2. Review the vendor's security certifications or audit reports, for example SOC 2 or ISO/IEC 27001
3. Put data processing terms in place where the vendor processes personal data; for high-risk systems, agree in writing the information, capabilities and technical access the supplier provides (Art. 25(4))
4. Reassess vendors at least once a year and whenever the service changes

**Typical evidence:**

- Vendor assessment
- Security questionnaire responses
- Signed supplier and data processing agreements

---

*Self-assessment aid only. Results reflect what the supplied profile states; nothing is verified. Not legal advice, and not a conformity assessment under Regulation (EU) 2024/1689.*
