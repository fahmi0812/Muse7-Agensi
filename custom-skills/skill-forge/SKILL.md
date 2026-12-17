---
name: Skill Forge
domain: skill_authoring
description: Author, validate, and index custom Muse7-Agency skills dynamically with zero external dependencies.
---

## When to Use
Use when you need to create a new custom skill, validate skill frontmatter specifications against forbidden patterns, and test semantic routing indices.

## Execution Steps
1. Define the skill slug, name, domain, and description.
2. Validate specification against anti-slop rules and forbidden terms.
3. Generate structured `SKILL.md` file in `~/.muse7/skills/<slug>/SKILL.md`.
4. Rebuild SQLite FTS5 skill router index and verify retrieval rank.

## Verification & Safety
Ensures strict regex validation, prevents forbidden term injection, and guarantees immediate routability.
