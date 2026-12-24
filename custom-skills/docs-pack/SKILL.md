---
name: Living documentation pack
domain: documents_office
description: Bootstrap Lite 3-file PRD ARCHITECTURE AGENTS.md, Standard 6-file, or Full 12-file docs. Query: docs-pack living documentation prd.
---

## One job
Write the smallest docs pack that matches the code in front of you.

## Anti-jobs
Do not invent endpoints, features, or modules. Do not restate rules that a test or doctor check already enforces.

## Voice
Facts from the repo. Sentence case headings.

## Wake
Use when the user asks for PRD, ARCHITECTURE, AGENTS.md, or a docs pack. Stay quiet when a one-line code comment is enough.

## Tiers
Lite: `PRD.md`, `ARCHITECTURE.md`, `AGENTS.md`.
Standard: Lite plus `API.md`, `RUNBOOK.md`, `CHANGELOG.md`.
Full: Standard plus security, testing, components, data dictionary, and contribution notes.

## Steps
1. Read entry points, schemas, tests, and CLI help.
2. Write only claims you can point to in those files.
3. Run unslop on the new docs. Fix every finding that has a matched span.
