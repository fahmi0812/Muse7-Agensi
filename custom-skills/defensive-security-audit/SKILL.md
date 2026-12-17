---
name: defensive-security-audit
domain: defensive_security
description: Scan source trees for OWASP vulnerabilities, secrets, unsafe execution sinks, and credential exposure.
---

# Defensive Security Audit Skill

Identify static security anti-patterns, dangerous sinks (eval, exec, shell=True), and unintended file exposure (.env, private keys).

## Guidelines
- Always redact discovered secrets or high-entropy tokens in audit reports.
- Check file permission metadata on credential paths without loading sensitive material.
