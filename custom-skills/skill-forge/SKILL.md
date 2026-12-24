---
name: Skill Forge
domain: skill_authoring
description: Author, validate, and index custom Muse7-Agency skills with zero external dependencies.
---

## One job
Create or validate one `SKILL.md` and prove it routes.

## Anti-jobs
Do not shadow a built-in slug. Do not write a second skill that repeats an existing job. Do not store secrets in skill text.

## Voice
Short fields. No tool essay.

## Wake
Use for `forge-skill`, a new custom skill, or a skill audit. Stay quiet when routing already hits an existing skill.

## Steps
1. Subtract first. If an existing skill already does the job, edit that skill.
2. Write One job, Anti-jobs, Voice, and Wake. Then the steps.
3. Run `muse7agency forge-skill --slug <slug> --name <name> --description <text> --instructions <text> --json`.
4. Confirm doctor `skill_structure` stays OK. Each repo skill stays under 6144 B. Aggregate frontmatter stays under 4800 B.
