---
name: Local Data, FTS5 & RAG Search
domain: data_rag
description: Chunk documents, extract structured data, and query local knowledge via SQLite WAL FTS5 on low-RAM VMs.
---

## When to Use
Use when indexing local documents, building lightweight retrieval pipelines, extracting structured JSON/CSV, or querying knowledge bases on low-RAM VMs.

## Execution Steps
1. Stream large files in bounded chunks (<= 64 KiB) to avoid OOM spikes.
2. Normalize and store durable knowledge in SQLite WAL/FTS5 (`muse7.db` via `mem-add` / `mem-search`) instead of bloating markdown context files.
3. Combine keyword tokenization with domain synonyms and verify retrieval precision on concrete sample queries.
4. Prune expired or duplicate entries regularly via `reap --prune-memory --compact-sessions`.
