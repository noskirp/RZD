# Suggestion Mapping UI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make every suggestion row state the source heading and its target template holder side by side.

**Architecture:** Keep `renderSuggestions` and the existing preview/toggle event handlers. Replace only the content of each candidate `<summary>` and add narrow CSS for the mapping line.

**Tech Stack:** Vanilla JavaScript, CSS, Node syntax check.

**Spec:** `docs/superpowers/specs/2026-11-26-suggestion-mapping-ui-design.md`

## Global Constraints

- A source header and target holder are both visible before opening a row.
- Preserve percentages, toggles, previews, filters, and grouping.
- Do not add dependencies or modify API responses.

## Review Focus

- Long headings truncate rather than cause the mapping to wrap ambiguously.
- Preview opening still highlights only the represented source/target pair.
- The toggle remains associated with its exact suggested pair.

---

### Task 1: Render explicit heading-to-holder mapping

**Files:**
- Modify: `docflow/static/app.js`
- Modify: `docflow/static/style.css`
- Test: `node --check docflow/static/app.js`

**Interfaces:**
- Consumes: each `suggestion` with `source`, `head`, and `target` IDs.
- Produces: a visible `candidate-mapping` summary containing both `sh.text` and `heading.text`.

- [x] **Step 1: Write a static UI contract check**

Assert that the rendered suggestion summary defines source, arrow, and target mapping classes.

- [x] **Step 2: Run it and confirm it fails before implementation**

Run: `node --test tests/test_suggestion_mapping.cjs`

- [x] **Step 3: Replace the ambiguous candidate summary with an explicit mapping line**

Add source and target heading blocks around one arrow; leave the details toggle, preview function, score, and approval switch unchanged.

- [x] **Step 4: Add compact non-wrapping CSS and verify syntax**

Run: `node --test tests/test_suggestion_mapping.cjs && node --check docflow/static/app.js`

Result: PASS. Browser verified after a local asset-version bump in `index.html` so cached clients load the new renderer.
