# Qwen Embeddings Implementation Plan

> **For agentic workers:** Use executing-plans for continuous implementation and a fresh final review.

**Goal:** Replace all neural embedding calls with local Qwen0.6B and enlarge exact, traceable quotes without breaking backend functionality.
**Architecture:** Shared model-specific encoding and token windows; versioned evidence with original-address constituents; existing SQLite/FTS, API and DOCX pipeline.
**Tech Stack:** Python, SentenceTransformers, CUDA PyTorch, SQLite, FastAPI.
**Spec:** ../specs/2026-12-11-qwen-embeddings-design.md

## Global Constraints
- Qwen/Qwen3-Embedding-0.6B only, pinned revision; no legacy neural fallback.
- 512-token quote target; 80-token overlap; 2048-token working input budget.
- Preserve project authorization, old citation addresses, DOCX objects and unrelated edits.
- No destructive reset, automatic online model fetch, or model load on backend import.

## Review Focus
- Long suffix facts and long headings must not silently disappear.
- Old/missing indexes and restart must still allow safe backend operation.
- Table and multi-paragraph quotes must resolve to original versions exactly.
- Concurrent indexing/search must fit 6GB VRAM and retain project isolation.
- Existing ready plans and historical evidence must remain readable.

### Task 1: Shared Qwen encoder
Files: docflow/embeddings.py, tests/test_embeddings.py, requirements-embeddings.txt.
- [x] Add failing tests for offline pinned Qwen loader, query prompt, bounded input, exact token windows and absence of legacy fallback.
- [x] Implement shared lazy Qwen encoder, serialized bounded GPU inference, same-model CPU support and section matching.
- [x] Run embedding tests; prepare/download pinned model and CUDA runtime separately.

### Task 2: Versioned, expanded evidence
Files: docflow/retrieval.py, tests/test_retrieval.py.
- [x] Add failing tests for long/multi-paragraph/table evidence, exact offsets, stale model indexes, deduplication, historical preservation and private search.
- [x] Implement token-aware address-preserving windows, Qwen query/document encoding, model-aware readiness and versioned search.
- [x] Run retrieval tests.

### Task 3: Backend integration
Files: docflow/server.py, docflow/orchestration_runs.py, docflow/editor.py, docflow/static/superdoc-editor.js; existing integration tests.
- [x] Update all readiness checks and citation resolution for expanded evidence while preserving old plans.
- [x] Remove downstream context truncation; test generation/object transfer and evidence previews.
- [x] Run full backend and relevant JS tests; audit legacy model references.

### Task 4: Setup, backfill, final checks
Files: README.md, setup/backfill scripts, approved design/plan.
- [ ] Document exact local installation/model revision and migration behavior.
- [ ] Back up catalogue, complete GPU setup, smoke-test real Qwen then safely backfill current documents.
- [ ] Restart current backend with its existing options; verify HTTP search, matches, generation and provenance.
- [ ] Fresh independent review, resolve material findings, rerun affected checks and record limits.

## Execution notes
Working in the current dirty checkout to preserve the running application's current uncommitted implementation; use targeted patches and backup rather than creating a checkout from stale HEAD. Do not commit unrelated changes. User has explicitly approved implementation; no additional approval checkpoint.

Verified so far: 115 backend tests pass (2 real-model checks additionally passed on installed Qwen CPU); 10 JS tests pass. Both reviewer findings fixed and regression-tested. Live backfill: 13 documents, 302 active Qwen evidence windows; 66 historical legacy quotes retained but excluded. Catalogue integrity OK; source metadata preserved and 11 drafts byte-identical to backup. CUDA wheel download and final GPU validation pending.
