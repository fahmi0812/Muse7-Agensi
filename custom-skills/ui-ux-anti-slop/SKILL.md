---
name: UI/UX anti-slop audit
domain: ui_ux_design
description: Audit static HTML, CSS, and DESIGN.md with muse7agency ui-audit for landmarks, headings, and marketing slop.
---

## One job
Run `muse7agency ui-audit` on the target and report the score plus each issue.

## Anti-jobs
Do not redesign the page unless asked. Do not claim WCAG proof the CLI did not measure.

## Voice
Issue, file, fix.

## Wake
Use for HTML, CSS, DESIGN.md, or landing-page slop review. Stay quiet for video QC.

## Steps
1. Run `muse7agency ui-audit <path> --json`.
2. Report missing landmarks, heading gaps, images without alt, and slop phrases the tool named.
3. If the user asked for a fix, change only those issues and re-run the audit.
