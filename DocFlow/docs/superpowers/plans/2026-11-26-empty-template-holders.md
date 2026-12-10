# Empty Template Holder Matching Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Prove that a template with only named heading holders is indexed and produces heading-based link suggestions.

**Architecture:** `embed_document` already creates a vector from each non-empty `doc.headers[*].text`, independent of document groups. The plan adds an end-to-end regression test for an empty-holder template; production code changes only if the test exposes a gap.

**Tech Stack:** Python, unittest, FastAPI test client, local embedding test doubles.

**Spec:** `docs/superpowers/specs/2026-11-26-empty-template-holders-design.md`

## Global Constraints

- Embed headings only; never template or source body text.
- Keep existing similarity percentages and suggestion response shape.

## Review Focus

- A heading-only holder must index even when `groups` is empty.
- Non-heading template prose must not influence its vector.
- An empty holder name must not create a target vector.

---

### Task 1: Empty-holder embedding regression test

**Files:**
- Modify: `tests/test_embeddings.py`
- Modify if required: `docflow/embeddings.py`

**Interfaces:**
- Consumes: `embed_document(doc, progress=None) -> list[tuple[int, list[float]]]`
- Produces: one target vector for each non-empty template holder heading.

- [x] **Step 1: Write the regression test**

Create a template-shaped document with heading `"Согласование документов"`, an empty group, and a fake encoder. Assert its sole embedding input is exactly that heading and that `rank_sources` can rank it against a source heading.

- [x] **Step 2: Run the focused test**

Run: `.venv\\Scripts\\python.exe -m unittest tests.test_embeddings.EmbeddingCases.test_empty_template_holder_is_embedded_by_name`

Result: PASS immediately. Ruling: the production code already satisfies the heading-only holder contract, so no production edit is needed; changing it would add risk without behavior gain.

- [x] **Step 3: Keep production code unchanged**

Preserve the headers-only contract and avoid reading `doc.groups` during embedding.

- [x] **Step 4: Run focused tests**

Run: `.venv\\Scripts\\python.exe -m unittest tests.test_embeddings`

Result: the full module hangs in the pre-existing `test_api_exposes_live_progress_and_clears_eta_when_done` before reaching the holder test. The focused holder and existing header-only tests are run separately.
