---
name: Cloud Browser & Deep Research Synthesizer
domain: deep_research
description: Ingest web research with CAPTCHA zero-bypass gating, taint guard secret scrubbing, and SQLite citation storage.
---

## When to Use
Use when ingesting external web research, articles, and documentation into the Muse7-Agency memory ledger with rigorous security and citation tracking.

## Execution Steps
1. Scan raw content for CAPTCHA / anti-bot markers; halt immediately if detected.
2. Sanitize research text using TaintGuard secret scrubbing and prompt injection filters.
3. Extract concise facts and generate cryptographic SHA-256 content fingerprints and citations.
4. Ingest into SQLite MemoryStore with `category: research:<topic>`.

## Verification & Safety
Strict compliance with anti-bot gating policies, zero bypass enforcement, and robust secret sanitization.
