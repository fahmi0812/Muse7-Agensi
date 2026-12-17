---
name: artifact-blueprint-diagnostics
domain: artifact_diagnostics
description: Inspect archives, binary magic headers, code ASTs, and tabular data safely to generate diagnostic blueprints.
---

# Artifact Blueprint Diagnostics Skill

Analyze files, archives (ZIP, APK, JAR), code structures, and binary streams to extract schema summaries, entropy metrics, and structural diagnostics.

## Guidelines
- Check archive uncompressed sizes to prevent zip bombs.
- Inspect binary headers and Shannon entropy cleanly without executing untrusted binaries.
