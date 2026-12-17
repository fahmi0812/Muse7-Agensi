---
name: Software Architecture Discipline
domain: software_engineering
description: Apply repro-before-edit debugging, TDD, modular deepening, and clean git workflows for reliable engineering.
---

## When to Use
Use when designing features, debugging failures, refactoring shallow modules, or executing multi-file software engineering tasks.

## Execution Steps
1. Repro before edit: write or run a failing test/reproduction command first to confirm the root cause.
2. Keep architecture deep and minimal: prefer single-responsibility modules with clear interfaces over redundant wrappers.
3. Implement in small, reversible batches; run the full unit test suite and static checks after every change.
4. Prove completion with concrete command exit codes, test counts, and clean `git diff --stat`.
