---
name: Unslop prose editor ID and EN
domain: documents_office
description: Scan and rewrite AI-sounding Indonesian and English prose with numbered unslop rules. Keep facts and numbers. Query: humanize prose eyd natural.
---

## One job
Scan copy with numbered unslop rules, then rewrite the matched spans in Indonesian or English without changing facts, numbers, or citations.

## Anti-jobs
Do not change metrics, outcomes, or citations. Do not sell this as an AI-detector bypass. Do not invent sources.

## Voice
Direct EYD V and plain English. Name the rule ID and the matched span.

## Wake
Use for humanize, unslop, EYD, or stiff translated prose. Stay quiet when the user asked only for media QA or posting.

## Run
1. Run `muse7agency humanize <file> --json`.
2. Keep a finding only when it has `rule_id`, `matched_span`, and `fix_hint`.
3. Rewrite those spans. Leave untouched facts in place.
4. Re-run `humanize` until `findings` is empty or only judgment rules remain.

## Rules the CLI already flags
Rules 3, 5, 7, 8, 9, 10, 12, 13, 15, 16, 17, 18, 19, 20, 22, 23, 24, 25, 26, 28, 30, 31, 33. Indonesian tells include `tidak hanya X tetapi juga`, `bukan cuma X tapi juga Y`, `perlu dicatat`, `dalam rangka`, `di era digital`.

## Judgment rules the CLI cannot prove
Rule 11: one name per thing. Rule 14: colon before a list or example. Rule 27: say what it does. Rule 29: active voice. Rule 32: literal wording. Apply those by hand after the scan.
