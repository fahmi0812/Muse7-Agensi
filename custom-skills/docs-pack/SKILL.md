---
name: Living Documentation Pack
domain: documents_office
description: Bootstrap Lite 3-file (PRD, ARCHITECTURE, AGENTS.md), Standard 6-file, or Full 12-file project docs-pack.
---

# Living Documentation Pack Builder Skill

## Documentation Tiers
1. **Lite Tier (3 files default)**:
   - `PRD.md`: Core product requirements, goals, and user journeys.
   - `ARCHITECTURE.md`: High-level system design, data flow, and tech stack.
   - `AGENTS.md`: AI agent guidelines, developer workflows, and rules.
2. **Standard Tier (6 files)**:
   - Adds `API.md` (endpoints, contracts, payloads), `RUNBOOK.md` (deployment, troubleshooting, ops), and `CHANGELOG.md` (version history).
3. **Full Tier (12 files)**:
   - Comprehensive documentation pack including security policies, testing strategy, component catalog, data dictionary, and contribution guidelines.

## Auto-Inference Rules
- Scan the actual codebase (entry points, configuration files, schema definitions, test suites, and CLI commands) to infer accurate facts.
- **Never invent or fabricate** features, endpoints, or architectural components that do not exist in the repository.
- Keep documentation concise, perfectly synchronized with code reality, and include validated Mermaid diagrams where visual clarity helps.
