# DocFlow — current workflow graph

Snapshot: **11 December 2026**, working tree based on commit `785d790`, including staged and unstaged application changes. This describes implemented control flow, not a proposed design or a claim that every route was exercised against a live provider.

[Full graph — SVG](workflow-current.svg) · [Editable Mermaid source](workflow-current.mmd)

The SVG is a vector map intended for zooming. The nine smaller diagrams below separate the overview and individual workflows for reading. The Mermaid source embeds its layout configuration; it can be rendered with Mermaid CLI 11.12.0 (`mmdc -i workflow-current.mmd -o workflow-current.svg`).

The older `graphify-out/graph.json` was used for orientation only. Its November snapshot misses the current orchestration and SuperDoc implementation. Application source takes precedence over older README statements and historical implementation notes.

## End-to-end overview

```mermaid
flowchart TD
  A[Start server; migrate SQLite; recover interrupted work] --> B[Anonymous workspace or authenticated project]
  B --> C[Upload sources; open demo; create or load target DOCX]
  C --> D{Workflow}
  D -->|Main planner| E[Snapshot source versions; prepare plan]
  E --> F{Plan mode}
  F -->|copy_full| G[All selected body content; direct links]
  F -->|compose| H[Retrieve original quotes and object context]
  H --> I[Review sections, evidence and missing data]
  G --> I
  I --> J[Run approved plan]
  D -->|Manual section mapping| K[Create or accept links; choose rules]
  D -->|Compatible planning API| L[Create template and section links]
  L --> K
  K --> M[Queue build job]
  J --> M
  M --> N[Shared Item → plan → batches → build pipeline]
  N --> O{Fragment}
  O -->|Direct / object| P[Copy source text or import OOXML objects]
  O -->|Rewrite| Q[Generate → literal checks → semantic review]
  Q -->|Accepted| R[Candidate text]
  Q -->|Review rejected| S[Original text + warning + rejected-candidate audit]
  P --> T[Ordered assembly; format validation; atomic output file]
  R --> T
  S --> T
  T --> U[Done job; warnings; provenance audit]
  U --> V[Open result in SuperDoc]
  U --> W[Download built DOCX or JSON audit]
  V --> X[Edit → explicit Save → revisioned DOCX]
  V --> Y[Search selected text or open source history]
  V --> Z[Download current DOCX; restore saved version]
  N -. fatal transport / parse / assembly failure .-> ERR[Error; no new successful output]
```

## 1. Startup, identity and workspace state

```mermaid
flowchart TD
  S[start.cmd / start.sh / run.py] --> O[Validate CLI options; create app]
  O --> DB[Storage: SQLite WAL; schema version 3]
  DB --> MIG[Run workspace, editor, retrieval and planning migrations]
  MIG --> REC[Recover interrupted jobs / indexes / orchestrations as errors]
  REC --> UI[Serve local HTML, JS, CSS and SuperDoc assets]
  UI --> ID{Identity}
  ID -->|Anonymous| COOKIE[HttpOnly session cookie; private owner ID]
  ID -->|Account| LOGIN[Register / password login or configured Yandex OAuth]
  LOGIN --> PROJ[Create or select project]
  PROJ --> ACL{Project role}
  ACL -->|owner| OWN[Read, edit, manage members, import legacy workspace]
  ACL -->|editor| ED[Read and edit]
  ACL -->|reader| READ[Read; matching and search allowed; no mutation]
  COOKIE --> LOAD[Restore workspace state]
  OWN --> LOAD
  ED --> LOAD
  READ --> LOAD
  LOAD --> LOCAL[Browser local state; authenticated project state from server]
  LOCAL --> CFG[GET /api/config; load browser AI settings]
  CFG --> RESET{storage_id changed or fresh empty storage?}
  RESET -->|yes| CLEAR[Clear stale local workspace, AI config and remembered key]
  RESET -->|no| READY[Load available documents and headings]
  CLEAR --> READY
```

Every relevant API request passes the origin/session/project middleware. Authenticated requests require a selected project and membership. Project state uses a shared revision: successful writes increment it; stale writes return **409** and the UI stops further project-state saves until the conflict is resolved. Anonymous documents remain scoped to their browser owner cookie. AI keys are excluded from shared project state; optional remembered keys stay in browser storage.

Sources: [run.py](../run.py), [server.py — Storage and middleware](../docflow/server.py), [workspace.py](../docflow/workspace.py), [workspace.js](../docflow/static/workspace.js), [app.js — init/save](../docflow/static/app.js).

## 2. Ingestion, section matching and evidence retrieval

These are **two separate indexes** with different consumers. Evidence windows are not the 6000-character generation batches.

```mermaid
flowchart TD
  INPUT[Upload / demo / new document / built-in RE template] --> VALID[Validate DOCX; upload cap 50 MiB; Word parser]
  VALID --> SAVE[Original file on disk; docs metadata in SQLite]
  SAVE --> SEC[Queue section indexing on one index worker]
  SEC --> BACKEND{Pinned local Qwen weights available?}
  BACKEND -->|Yes| ST[SentenceTransformers; CUDA FP16 or same Qwen on CPU]
  BACKEND -->|No| FAIL[Index error; retry after model installation]
  ST --> SV[Store body-section and query-heading vectors]
  SV --> MATCH[POST /api/matches]
  MATCH --> SCORE[Combine embedding similarity with lexical TF-IDF]
  SCORE --> SUGGEST[Rank candidate links; inspect and accept]
  SUGGEST --> LINKS[Ordinary editable section links]
  SAVE --> NEED{Evidence requested?}
  NEED -->|Search / orchestration / rewrite context| REV[Choose current or explicitly pinned revision]
  REV --> WIN[512-token windows; overlap80; sentence boundaries and original addresses]
  WIN --> EV[Store immutable quotes; model-versioned active membership; retry lexical-only builds]
  EV --> FTS[SQLite FTS5 lexical ranking]
  EV --> VEC[Optional local vector ranking]
  FTS --> RRF[Reciprocal-rank fusion; lexical fallback without vectors]
  VEC --> RRF
  RRF --> SUBJECT[Optional subject applicability filter]
  SUBJECT --> HITS[Bounded hits with original quote, revision and address]
```

Section matching reads uploaded original files and its section-vector cache. Whole-DOCX editor saves invalidate `evidence_current`; the section-vector index is **not** invalidated by that save route. Evidence search lazily indexes the latest draft when the current pointer is missing. Historical revision evidence remains available.

The local model is `Qwen/Qwen3-Embedding-0.6B`, loaded only from its existing cache. Section matching has no lexical-only fallback when its vector index fails. Evidence retrieval does have lexical fallback. Neither path performs OCR of image content. Search validates access to every requested source; the subject filter is a bounded text/model-name heuristic.

Sources: [server.py — add, matches, search](../docflow/server.py), [embeddings.py](../docflow/embeddings.py), [retrieval.py](../docflow/retrieval.py), [word.py — parser and Item grouping](../docflow/word.py).

## 3. Main orchestration: prepare → review → run

```mermaid
flowchart TD
  UI[Create plan; Save dirty documents first] --> POST[POST /api/orchestrations; 202]
  POST --> SNAP[Freeze latest draft number and package hash for each source]
  SNAP --> QUEUE[Persist planning record; shared job pool runs prepare_work]
  QUEUE --> AUTO{Explicit copy_full or auto with blank request?}
  AUTO -->|yes| DETER[Deterministic copy_full; all submitted source IDs in order]
  AUTO -->|no| CAT[Planner input: request, requested mode, subject, untrusted catalogue]
  CAT --> PLAN[LLM returns mode, title, source_ids, sections, queries and gaps]
  PLAN --> VALID{Typed schema, references and mode valid?}
  VALID -->|no; first attempt| REPAIR[One extra planner call for schema / contract repair]
  REPAIR --> VALID2{Valid?}
  REPAIR -. provider failure .-> ERROR[Orchestration error]
  VALID2 -->|no| ERROR
  VALID2 -->|yes| MODE{copy_full or compose}
  VALID -->|yes| MODE
  DETER --> COPY[Check unsupported notes / comments; one output section per file]
  MODE -->|copy_full| COPY
  MODE -->|compose| INDEX[Index exact selected revisions]
  INDEX --> SEARCH[Up to 3 queries per section; 8 hits per query]
  SEARCH --> QUOTES[Verify addresses; merge overlapping windows of same element]
  QUOTES --> GAPS[Record evidence, retrieval mode, missing data and warnings]
  COPY --> READY[Create preview template; persist ready plan]
  GAPS --> READY
  READY --> HUMAN[Poll at 700 ms while planning; review plan / quotes / history]
  HUMAN --> RUN[POST /api/orchestrations/id/run]
  RUN --> GATE{Ready, permitted, selected sources valid and usable evidence?}
  GATE -->|no| REJECT[409 or validation error]
  GATE -->|yes| JOB[Create queued job; persist plan running]
  JOB --> READ[Read pinned snapshots; rebuild approved template]
  READ --> EXEC{Mode}
  EXEC -->|copy_full| BODY[Adapt every main-body node; materialize list numbers]
  BODY --> DIRECT[Direct links with tables and figures enabled]
  EXEC -->|compose| TEXT[Quotes plus cited headings and table row / column context]
  TEXT --> CUSTOM[Custom rewrite links; structured context for touched evidence]
  TEXT --> OBJECTS[Whole retrieved objects and captions as direct links]
  TEXT --> EMPTY[Explicit placeholder in sections with no evidence]
  DIRECT --> BUILD[Existing shared build pipeline]
  CUSTOM --> BUILD
  OBJECTS --> BUILD
  EMPTY --> BUILD
```

The new orchestration route does not use UI links to retrieve evidence. `source_ids` selects and orders its input files; copy plans without explicit IDs are rejected. Compose plans with an empty `source_ids` field currently resolve to all submitted sources. Source numbers mean **position in the submitted UI order**, independent of filename prefixes.

The planner sees sampled metadata: at most 30 headings per document with a shared heading budget of 48,000 characters, not the complete source text. The response schema allows at most 30 compose sections; the prompt requests up to 12. Copy mode deterministically creates one section per chosen file, up to the request limit of 100 sources. Schema repair is distinct from HTTP transport retries; new-route provider failures are not schema-repair attempts.

Explicit copy mode and auto mode with a blank request do not call the planner API. Auto mode with a nonempty request may call the planner and still choose copy mode; subsequent direct assembly makes no generator/reviewer calls. Programmed uppercase is enabled for copy plans by the current Russian request regex (`капсом` or `верхн… регистр…`). Copy traverses the main document body, including content before any heading and files without headings. It rejects footnotes, endnotes and comments that the importer cannot preserve; it does not reproduce original headers/footers or whole-file layout.

Before compose execution, at least one section must have evidence. Missing sections remain marked; if no section has evidence, execution returns **409**. Opening or editing the preview template does not alter the template reconstructed from the approved plan during execution. A plan runs once; snapshots are checked again by revision/hash rather than silently switching to a newer draft.

Sources: [orchestration_runs.py — prepare_work, run_work and routes](../docflow/orchestration_runs.py), [orchestration.js](../docflow/static/orchestration.js).

## 4. Manual links and compatible planning API

```mermaid
flowchart TD
  A[Choose source order and target template] --> B{Create section links}
  B -->|Manual| C[Drag / click source and target headings]
  B -->|Suggestions| D[Inspect optional local matching; accept candidate]
  B -->|Scheme| E[Import version-1 JSON; restore document / heading matches]
  C --> RULE[Set direct / shorten / expand / custom; object flags]
  D --> RULE
  E --> RULE
  OLD[POST /api/plans; compatible API, not main planner button] --> REQUEST{Nonempty request?}
  REQUEST -->|no| HEAD[Deterministic heading plan; at most 100 sections]
  REQUEST -->|yes| LLM[LLM plan; at most 2 attempts]
  HEAD --> REFS[Validate source-heading refs; create template and links]
  LLM --> REFS
  REFS --> RULE
  RULE --> SUBMIT[POST /api/jobs; validate links, ownership, rule and AI config]
  SUBMIT --> Q[Queue job; running worker loads latest drafts or originals]
  Q --> AI{Any rewrite links?}
  AI -->|yes| CONTEXT[Index source revisions; up to 4 search hits per chunk as context]
  AI -->|no| BUILD[Shared build pipeline]
  CONTEXT --> BUILD
```

The compatible `/api/plans` path admits at most 800 source headings and stores its result in `plans`; clients submit returned links through `/api/jobs`. The main UI button uses `/api/orchestrations`. Manual builds read the current draft **when the worker runs**, unlike the new orchestration path's pinned preparation snapshots. The Word parser groups each heading until the next heading of any level, and the ordinary section-link path skips pre-heading content.

Links and source order persist locally and, for authenticated projects, in server project state. Scheme JSON records names, heading text/number/position, rules and object flags; it can wait for documents to be uploaded. Custom links require a nonempty instruction. AI settings are required only for nondirect links.

Sources: [orchestrator.py](../docflow/orchestrator.py), [server.py — submit/work](../docflow/server.py), [app.js](../docflow/static/app.js), [scheme.js](../docflow/static/scheme.js).

## 5. Shared generation, review and assembly

```mermaid
flowchart TD
  A[build: sort links by source order and source heading] --> P[plan: walk Item streams; respect table / figure flags]
  P --> K{Item kind / rule}
  K -->|Kept object| O[Importer copies object and caption plus package dependencies]
  K -->|Direct text| D[Source text; no model]
  K -->|Rewrite| B[batches: at most 6000 chars; paragraph / word splits]
  B --> WORK[Up to 4 worker threads; shared pending-result queue]
  WORK --> G[Generator call; input source, task, instruction and optional context]
  G --> CLEAN[Strip reasoning and Markdown; normalize list syntax]
  CLEAN --> NONEMPTY{Nonempty result?}
  NONEMPTY -->|no| FATAL[Fail build]
  NONEMPTY -->|yes| LIT{Same list count and literal fact-token sets?}
  LIT -->|no| FALL[Original text; rejected candidate and warning in audit]
  LIT -->|yes| REVIEW[Reviewer call to same configured model]
  REVIEW --> CHECK{JSON object with ok=true and issues empty?}
  CHECK -->|no / invalid / review ValueError| FALL
  CHECK -->|yes| GOOD[Accepted candidate; warn on length-ratio deviation]
  G -. transport / protocol failure .-> FATAL
  O --> ORDER[Consume results in deterministic order; insert at target anchors]
  D --> ORDER
  FALL --> ORDER
  GOOD --> ORDER
  ORDER --> AUDIT[Audit hashes, rule, status, evidence, output block IDs]
  AUDIT --> FINISH[Importer.finish; finalize format; check_format]
  FINISH --> UPPER[Copy-only optional uppercase transformation]
  UPPER --> PUB[Resolve source provenance; recheck access; temp file then os.replace]
  PUB --> DONE[Persist done, warnings and audit; orchestration done if applicable]
  FINISH -. invalid format / object package .-> FATAL
```

Workers can continue on later chunks while an earlier chunk is slow; insertion still follows source/chunk order. The default pool for jobs/planning has **2 workers**, each build uses up to **4 rewrite workers**, and a single process-wide semaphore caps **active LLM HTTP requests at 4** by default. These limits are independently configurable where the CLI exposes them. The background section index has one separate worker; evidence indexing runs in its requesting route/worker.

`facts_match` is currently enabled: it compares sets of numeric tokens, uppercase identifiers, quoted names and table/figure references. List count is checked separately. These checks are bounded heuristics, not semantic proof. The reviewer sees the generator system prompt, complete creation payload and candidate. It uses the same configured service/model, not a separately routed specialist.

A review rejection does **not** retry generation or fail the whole job: it inserts the original text, adds a warning and stores the candidate with `status=rejected`. A generator/transport failure, an empty cleaned candidate, or an import/format failure aborts publication. A `ValueError`, including `ServiceError`, during the semantic-review call is converted to review rejection and fallback. Therefore an identical provider error can stop generation but cause fallback when raised inside the reviewer.

Formatting applies Times New Roman 14 pt, justified body paragraphs, first-line indent 1.25 cm and exact 18 pt spacing to the applicable body/headings/captions, then validates those properties. Table, drawing and TOC paragraph layout is excluded from that format pass; dashes are normalized in supported Word XML parts. The template's table of contents is not rebuilt.

Sources: [pipeline.py](../docflow/pipeline.py), [ai.py — reviewed/_reviewed_once](../docflow/ai.py), [word.py — Importer/finalize/check_format](../docflow/word.py).

## 6. LLM transport and settings

```mermaid
flowchart TD
  SETTINGS[Browser base URL, model, key, no_think] --> VALID[Validate HTTP/S base and configured allowlist]
  VALID --> OP{Operation}
  OP -->|List models| MODELS[GET provider /models]
  OP -->|Connection test / planner / generator / reviewer| CHAT[POST provider /chat/completions]
  CHAT --> AUTH[Recheck project access if callback attached]
  MODELS --> AUTH
  AUTH --> LIMIT[Acquire process-wide RequestLimiter slot]
  LIMIT --> HTTP[HTTPX; connect 15 s, other timeout 660 s; trust_env=false]
  HTTP --> STATUS{Outcome}
  STATUS -->|Success| PARSE[Parse JSON; validate chat content and finish_reason]
  STATUS -->|408 / 429 / 500 / 502 / 503 / 504 or network error| AGAIN{Fewer than 3 attempts?}
  AGAIN -->|yes| DELAY[Release slot; Retry-After or exponential backoff; retry]
  DELAY --> AUTH
  AGAIN -->|no| ERR[ServiceError; caller decides error or review fallback]
  STATUS -->|Other HTTP error / invalid JSON| ERR
  PARSE --> OUT[Return model list or text]
```

`/api/models` and `/api/check` expose the setup operations. `no_think` adds `thinking: {type: disabled}` only when selected. HTTP retry backoff is separate from planner schema repair. HTTP `Retry-After` is capped at 60 seconds; network failures use 1 and 2 second delays. Keys stay in runtime service objects rather than stored jobs/plans; provider error details are redacted against the supplied key.

Sources: [ai.py — Service.request/chat and RequestLimiter](../docflow/ai.py), [server.py — settings/service/models/check](../docflow/server.py), [run.py](../run.py).

## 7. Results, explicit saving, revisions and provenance

```mermaid
flowchart TD
  JOB[Job done; UI polls history] --> EDIT[POST /api/jobs/id/edit]
  EDIT --> DOC[Reuse existing result document or copy job output into docs]
  DOC --> LOAD[GET editor metadata and current editor/file]
  NEW[Uploaded / new / built-in template document] --> LOAD
  LOAD --> SD[SuperDoc 1.47.6; editing or reader viewing mode]
  SD --> LOCAL[Local edit marks dirty; no automatic save]
  LOCAL --> SAVE[Save button: export DOCX and PUT editor/docx with revision]
  SAVE --> REV{Latest server revision matches?}
  REV -->|no| CONFLICT[409; retain local content; local download still available]
  REV -->|yes| MATCH[Match canonical OOXML body nodes against previous revision]
  MATCH --> APPEND[Append full-DOCX draft; unchanged nodes retain proven origins]
  APPEND --> META[Update headings; remap project links; invalidate evidence_current]
  META --> SD
  SD --> DOWNLOAD[Client export downloads current DOCX including local edits]
  SD --> HISTORY[Choose historical version; require no dirty changes]
  HISTORY --> RESTORE[Revision-checked restore appends a new draft; remap and invalidate]
  RESTORE --> LOAD
  SD --> SOURCE[Document sources: read original job audit]
  SOURCE --> QUOTE[GET source/evidence by exact revision and address]
  QUOTE --> PREVIEW[Show historical text and highlighted quote]
  SD --> SELECT[Select text; use first 5000 chars for /api/search]
  SELECT --> HITS[Current source evidence search; show candidate matches]
  JOB --> ORIGINAL[GET job/file: original built DOCX]
  JOB --> AUDIT[GET job/audit: status, fragments, warnings, error]
```

The result job's file remains the original build artifact. Later edits live in document drafts; server `/editor/file` returns the latest saved draft, while SuperDoc's Download button exports its current browser state. `DocumentEditor.flush()` currently acts as a **dirty-state guard** before planning, building and certain view changes; it tells the user to Save, rather than automatically saving their changes.

The active editor script is `superdoc-editor.js`, not the older `editor.js`. Legacy block/content update routes and editor media preview remain registered, but are not the active SuperDoc save path. A changed OOXML block loses its exact current-block origin mapping; the document-level source history remains accessible and does not certify edited wording. Restore appends a revision instead of deleting history. Save/restore also remap stable heading links and clear the current evidence pointer.

Sources: [editor.py](../docflow/editor.py), [superdoc-editor.js](../docflow/static/superdoc-editor.js), [index.html — loaded scripts](../docflow/static/index.html), [app.js — generateDocument/refreshJobs](../docflow/static/app.js).

## 8. Persistence, cleanup and failure states

```mermaid
flowchart TD
  DB[SQLite catalog.sqlite3 in WAL mode] --> META[Accounts / sessions / projects / membership / project state]
  DB --> DOC[Document metadata / full draft bytes / editor maps and origins]
  DB --> JOBS[Jobs / compatible plans / orchestrations / warnings / audit]
  DB --> INDEX[Section vectors / evidence versions / evidence_current / FTS5]
  DISK[Data directory] --> RAW[Original id.docx files]
  DISK --> OUT[Built job.out files; temporary job.tmp until publication]
  START[Startup and every 300 seconds] --> CLEAN[Apply retention; default 30 days]
  CLEAN --> PROTECT[Keep active job, indexing and orchestration inputs;
    retained editor-origin references protect source inputs]
  CLEAN --> PROJECT[Keep project-owned documents outside document-expiry deletion]
  CLEAN --> EXPIRE[Delete eligible expired documents, indexes and unlinked job files]
  DEL[DELETE job] --> CHECK{Finished and no editor-origin link?}
  CHECK -->|yes| REMOVE[Delete job row and built output]
  CHECK -->|no| CONFLICT[409]
  RESTART[Next server startup] --> INTERRUPT[Queued/running jobs and indexes become error]
  RESTART --> PLANS[Planning/running orchestrations become error;
    completed job restores plan done]
  FAIL[Fatal preparation or build error] --> ERROR[Persist error; remove temporary output]
```

The queue, executor pools and request semaphore are process-local. SQLite persists history and statuses; it does not provide chunk checkpoints for resuming interrupted work. Closing the planning dialog stops browser polling, not the server task. There is no user cancellation endpoint or durable per-chunk resume path.

The current implementation does not supply OCR, a million-fragment binary vector index, a consultant workflow, selective regeneration, claim-level provenance repair after edits, or a full normative/GOST compliance check. These are absent paths, so the graph does not portray them as working stages.

Sources: [server.py — Storage.clean/housekeeping and job deletion](../docflow/server.py), [orchestration_runs.py — migrate/fail](../docflow/orchestration_runs.py), [editor.py](../docflow/editor.py).

## Source anchors

| Stage | Current implementation anchor |
|---|---|
| Boot and CLI defaults | `run.py:10`, `server.py:316` |
| Storage, migrations and cleanup | `server.py:61`, `server.py:114` |
| Session and permission middleware | `server.py:327`, `workspace.py:43`, `workspace.py:50` |
| Project state and legacy import | `workspace.py:246`, `workspace.py:255`, `workspace.py:277` |
| Upload and section suggestions | `server.py:156`, `server.py:171`, `server.py:197` |
| Source evidence index and search | `retrieval.py:38`, `retrieval.py:67`, `retrieval.py:114` |
| Main orchestration preparation | `orchestration_runs.py:262`, `orchestration_runs.py:482` |
| Main orchestration execution | `orchestration_runs.py:370`, `orchestration_runs.py:520` |
| Compatible planner / templates | `orchestrator.py:74`, `orchestrator.py:85` |
| Manual job validation / worker | `server.py:239`, `server.py:270` |
| Shared planning, batches, build | `pipeline.py:9`, `pipeline.py:32`, `pipeline.py:68` |
| Literal / semantic review | `ai.py:30`, `ai.py:185`, `ai.py:191` |
| Provider limiter and HTTP retries | `ai.py:40`, `ai.py:141` |
| Format checks and object import | `word.py:320`, `word.py:364`, `word.py:375` |
| Whole-DOCX save / restore / result editing | `editor.py:112`, `editor.py:375`, `editor.py:402` |
| Active editor / dirty-state guard | `static/superdoc-editor.js:26`, `static/superdoc-editor.js:30`, `static/superdoc-editor.js:123` |
| Result polling / startup restore | `static/app.js:883`, `static/app.js:1151` |

Validation for this deliverable: source inspection and Mermaid rendering. Application behavior, live provider availability and deployment configuration were not re-tested for this documentation-only snapshot.
