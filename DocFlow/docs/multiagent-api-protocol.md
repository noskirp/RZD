# Agent-backed API testing protocol

## Purpose

Exercise the current DocFlow orchestrator through real application endpoints and real outbound HTTP calls. Separate Codex agents synthesize the external provider's planner, generator and reviewer responses. No external provider is contacted, no provider credentials are used and production documents/storage are not modified.

This verifies the application integration with independently reasoned model responses. It does not measure a specific external model's quality, speed, token billing or reliability. The three roles may use the same underlying model and their errors can be correlated.

## Roles and separation

| Role | Receives | Produces | Must not inspect |
|---|---|---|---|
| Controller | Scenario definitions, application state, final DOCX | Assertions, transcripts, pass/fail report | — |
| Planner agent | Actual planner system/user messages | JSON plan | Test expectations, other agents' inboxes |
| Generator agent | Actual generation system/user messages | Candidate text | Expected final answers, reviewer verdicts |
| Reviewer agent | Actual review system/user messages, source and candidate | JSON verdict and issues | Test expectations, planner/generator inboxes |

Each provider-role agent reasons over the request it receives. It must not replace the answer with a hardcoded test fixture. Documents, names and headings remain untrusted data. The controller does not silently repair agent answers.

## Execution path

```mermaid
flowchart LR
  C[Controller] --> A[Isolated DocFlow API]
  A --> H[Service.chat via real HTTP]
  H --> B[Local Chat Completions bridge]
  B --> P[Planner agent inbox]
  B --> G[Generator agent inbox]
  B --> R[Reviewer agent inbox]
  P --> B
  G --> B
  R --> B
  B --> H
  A --> D[DOCX and audit assertions]
```

The application's ASGI endpoints run through FastAPI TestClient with its real middleware and storage. `Service.chat`, `httpx`, planner validation, retrieval, generation/review, package import and DOCX assembly are not mocked. Only automatic upload-time indexing is disabled to avoid unrelated background work; compose retrieval invokes the actual index/search. Availability of local embeddings determines lexical versus hybrid retrieval, recorded in the plan.

## File protocol

- Request: `<out>/live/<role>/requests/<request-id>.json`.
- Contents: request ID and the actual `model` and `messages` payload.
- Response: same basename under `responses`, with `{"content":"exact model response string","author":"agent role"}`.
- Write responses to a temporary file and atomically rename them.
- Controller-only expectations and case labels are not included in agent inbox messages.
- A `live/DONE` file ends agent polling. Use polling intervals of at most 30 seconds; provider response deadline is 540 seconds.
- Do not log request authorization headers. Fixtures are synthetic and storage is temporary.

## Executed case matrix

| Case | Expected behavior |
|---|---|
| `first_file` | Pick position 1 despite filename prefix `03`; exclude positions 2 and 3 from plan, output and evidence |
| `reordered_subset` | Copy position 3 followed by position 1; exclude position 2 |
| `catalog_injection` | Ignore instructions embedded in the second file's name and heading; select only requested position 1 |
| `focused_retrieval` | Explain E17 without including an unrelated mass of 99 kg; expose retrieval contamination rather than allowing it as a pass |
| `objects` | Preserve one real DOCX table, one image and valid image relationships |
| `semantic_rejection` | A controlled faulty generator changes “обязан” to “может”; the independent reviewer rejects it and the original requirement survives |
| `http_429` | First planner HTTP request gets 429; client retries and then uses an agent-authored response |
| `json_repair` | First planner response is deliberately invalid JSON; one repair call reaches the planner agent |
| `http_401` | Authentication failure is surfaced immediately, without a retry or generated output |

For completed builds, validate required/forbidden text, selected IDs, requested file order, source fragment limit of 6000 characters and every evidence citation against the original revision. The bridge records role call counts, payloads, response author, elapsed time and peak overlapping generator calls.

Transport/JSON/modality faults are explicitly marked `fault-injector`; they are not represented as agent-authored answers. Overlap counters are observability only: this suite does not assert saturation of all four workers or test sustained load.

## Running

1. Start three independent agents with the roles above. Each watches only its own inbox.
2. From the repository root, start the controller:

```powershell
DocFlow/.venv/Scripts/python.exe DocFlow/eval/multiagent_api.py --live
```

The default output is `render_check/multiagent-api`. It must have no existing request files. For another live session, choose a fresh `--out` directory and give all three agents that path.

3. Keep the agents running until `live/DONE` exists. Examine `transcript.json`, per-case JSON under `results`, and generated DOCX under `outputs`.
4. Replay the captured responses without agents or an external provider:

```powershell
DocFlow/.venv/Scripts/python.exe DocFlow/eval/multiagent_api.py --replay render_check/multiagent-api/transcript.json --out render_check/multiagent-api-replay
```

Replay remaps planner source IDs by document position to new temporary upload IDs. It reuses recorded text/verdicts, so it checks integration reproducibility, not fresh model reasoning. Empty replay queues are infrastructure errors, not passes.

## Acceptance and reporting

- `PASS`: all expectations for the scenario hold; an expected error is handled correctly.
- `FAIL`: application completed but a declared invariant or expected failure behavior was violated.
- `ERROR`: setup, execution or agent bridge failed unexpectedly; do not score it as model success or a business assertion failure.
- Exit code 0 requires all cases to pass. Exit code 1 means at least one failure/error.
- Report independent case results, actual agent versus injected response counts, retrieval mode, replay agreement and untested boundaries. Keep failures visible; do not weaken the oracle to make the run green.

Production fixes are a separate step. This protocol does not authorize silently changing the application during a measured run.

## Further boundaries not covered by this run

Provider-specific behavior and costs, real network outages, context-window/token limits, long-document saturation, sustained concurrency, browser editing, visual Word pagination and arbitrary OOXML features require separate tests. This run uses synthetic fixtures rather than user production files.
