# Security Policy

## Reporting a Vulnerability

Please **do not** open public GitHub issues for security vulnerabilities, exposed credentials, or dependency CVEs.

Report security findings privately to the maintainers by emailing `security@ausight-ai.local` or via GitHub Private Vulnerability Reporting on the repository Security tab. Include:
- Affected file(s) and reproduction steps
- Potential impact
- Suggested remediation (if known)

---

## Security & Operational Guarantees

1. **No Real-Money Execution:** AuSight AI contains zero live broker order-submission endpoints. Do not ever configure live trading keys.
2. **Secret Hygiene:** `.env` is excluded via `.gitignore`. `config.json` contains only empty or placeholder strings.
3. **Fail-Closed Validation:** Any error in signal gating or risk evaluation defaults to rejecting the signal.
4. **No External CDN Assets:** All dashboard HTML, CSS, and JavaScript are served locally from `monitoring_system/static/` to avoid third-party supply-chain script injection.
