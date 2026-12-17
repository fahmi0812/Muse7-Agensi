---
name: UI/UX Anti-Slop Audit
domain: ui_ux_design
description: Audit static HTML, CSS, and DESIGN.md against anti-slop rules, semantic landmarks, headings, and accessibility.
---

## When to Use
Use when reviewing frontend UI components, landing pages, and stylesheets to ensure high design engineering quality, semantic integrity, and zero AI slop.

## Execution Steps
1. Parse target HTML/CSS/DESIGN.md files using static AST inspection.
2. Verify semantic landmarks (`<main>`, `<header>`, `<nav>`, `<footer>`), heading hierarchy, viewport tags, and lang attributes.
3. Check for `:root` design token usage and inspect against AI marketing buzzword slop.
4. Output structured audit score, issues list, and visual QA checklist.

## Verification & Safety
Guarantees WCAG compliance, accessible touch targets, responsive viewports, and clean modular CSS.
