---
name: Improve codebase architecture
domain: software_engineering
description: Subtract dead weight, deepen shallow modules, repro before edit, tdd test unit, and prove the change with tests. Query: improve codebase architecture shallow deep modules. Also covers simple codebase design yagni minimalism.
---

## One job
Make the smallest structural change that removes duplication or shallowness, then prove it with tests.

## Anti-jobs
Do not add a framework for one caller. Do not keep a prose rule after a test or doctor check enforces it. Do not declare done on compile alone.

## Voice
Diff, test name, exit code.

## Wake
Use for architecture, YAGNI, shallow modules, or "improve this codebase". Stay quiet for creator studio runs.

## Steps
1. Delete unused code, wrappers, and duplicate skills before adding a module.
2. Reproduce the bug or missing check with a failing test.
3. Deepen the module that owns the invariant. Keep the public CLI and schema contracts.
4. Run `python3 -W error::ResourceWarning -m unittest discover -s tests` and `muse7agency doctor --json`.
5. If a lesson will matter in six months, encode it in a test or doctor check, then delete the duplicate prose.
