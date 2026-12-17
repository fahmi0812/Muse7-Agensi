---
name: Improve Codebase Architecture
domain: software_engineering
description: Deepen shallow modules into deep cohesive modules, consolidate state, and tighten interface boundaries.
---

# Improve Codebase Architecture

## Core Purpose
Scan and restructure codebases to transform shallow, wrapper-heavy modules into deep, cohesive modules with clean, minimal interfaces and centralized state.

## Guidelines & Action Plan
1. **Identify Shallow Modules**:
   - Detect pass-through functions, excessive thin wrappers, repeated boilerplate parameters, and fragmented helper logic.
2. **Deepen and Consolidate**:
   - Merge related logic and invariants into deep modules that encapsulate complex behavior behind simple API boundaries.
   - Centralize scattered state and configuration management.
3. **Verification**:
   - Verify every refactor with the full unit test suite and inspect `git diff --stat` to ensure zero behavioral regression.
