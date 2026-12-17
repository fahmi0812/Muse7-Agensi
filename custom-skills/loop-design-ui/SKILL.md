---
name: Loop Design Iterative UI
domain: ui_ux_design
description: Iterative render-verified UI design workflow using DESIGN.md contracts, accessibility gates, and visual critique.
---

# Loop Design Iterative UI Craft Skill

## Core Workflow & Contracts
1. **Design Contract (`DESIGN.md`) First**:
   - Establish aesthetic direction, 60-30-10 color palette, CSS design tokens, typography scale, banned AI-slop patterns, and strict behavior contracts before writing any UI code.
2. **Iterative Render-Verified Cycle (Max 8 Rounds)**:
   - **Build/Edit**: Implement component or layout changes.
   - **Render/Measure**: Verify across desktop, mobile, and reduced-motion viewports with automated snapshots and metrics.
   - **Deterministic Gates**: Check contrast ratios (WCAG AA/AAA), DOM overflow, semantic HTML correctness, and accessibility trees.
   - **Red-Team Visual Critic**: Independent multi-dimensional review enforcing scores >= 8/10 across layout, typography, motion, and 0% AI-slop patterns.
3. **Component Library Preservation**:
   - Save passing sections, components, and design tokens into a reusable local workspace library or `~/.muse7/` to prevent duplication and drift.
