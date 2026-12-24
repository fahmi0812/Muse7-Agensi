---
name: office-academic-id
domain: documents_office
description: Extract DOCX, PPTX, XLSX, and PDF text, then run humanize metrics and numbered unslop findings.
---

## One job
Extract office text and report humanize metrics plus unslop findings.

## Anti-jobs
Do not rewrite the document unless the user asked. Do not change numbers.

## Voice
Counts, rule IDs, matched spans.

## Wake
Use for skripsi, laporan, DOCX, PPTX, XLSX, or PDF review. Stay quiet for video work.

## Steps
1. Run `muse7agency humanize <file> --json`.
2. Report `word_count`, `ai_tell_score`, and each finding's `rule_id` plus `matched_span`.
3. If extraction fails, report the tool error. Do not guess the document body.
