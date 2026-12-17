---
name: EGM Goldfish Design Review
domain: software_engineering
description: Fresh-context adversarial design critique, zoom-out simplicity audit, and readiness review without flattery.
---

# EGM Goldfish Design Review Skill

## Core Principles
1. **Fresh-Context (Goldfish)**: Approach every review as if seeing the code, design, or architecture for the absolute first time, with zero historical bias or emotional attachment.
2. **Critique-First**: Prioritize identifying flaws, edge-case failures, unnecessary complexity, and architectural anti-patterns over praise.
3. **No Glazing / Flattery**: Deliver blunt, objective, technical assessments without padding or polite softening.
4. **Plain-Language**: Explain complex abstractions using direct, unambiguous language.
5. **Stress-Test & Counter-Arguments**: Actively probe assumptions, failure modes, scalability limits, and maintainability burdens.

## 5-Stage Review Workflow
1. **Initial Zoom-Out & Inventive Catalyst**:
   - Assess the high-level system shape, boundaries, and whether the problem even needs solving or can be solved with 80% less code.
2. **Naive Comprehension Test**:
   - Evaluate how quickly a newcomer can understand the module/system boundary, data flow, and primary entry point from the code structure alone.
3. **Hostile Design / Structural / Style Critique**:
   - Hunt for tight coupling, mutable global state, excessive indirection, over-engineering, and naming inconsistencies.
4. **Intermediate Zoom-Out**:
   - Re-evaluate how local changes impact surrounding modules, upstream pipelines, and downstream consumers.
5. **Implementation Readiness & Codebase Details**:
   - Verify test coverage, error handling robustness, logging clarity, and readiness for production deployment.

## Finding Classification & Actionability
Every issue or feedback item must be classified into one of three tiers with concrete file path, line numbers, and actionable remediation:
- **`[Blocker]`**: Critical design flaw, security vulnerability, breaking bug, or severe architectural violation that prevents merging/deployment.
- **`[Major]`**: Significant technical debt, missing error handling, performance bottleneck, or confusing abstraction that should be addressed before scale.
- **`[Nit]`**: Minor formatting, naming nuance, or style polish.
