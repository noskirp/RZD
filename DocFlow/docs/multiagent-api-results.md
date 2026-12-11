# Agent-backed API test results — 11 December 2026

**Result: 8 passed, 1 failed, 0 infrastructure errors.** Captured-response replay reproduced all nine case outcomes. No external provider was called.

The planner, generator and reviewer were three separate Codex agents, reasoning over actual request messages without access to controller expectations. The controller invoked real DocFlow application endpoints; the application's `Service.chat` called an isolated local HTTP Chat Completions provider. Storage and fixtures were temporary/synthetic. This run made no production application changes.

## Results

| Scenario | Live | Replay |
|---|---|---|
| First file despite reverse numeric filename prefixes | PASS | PASS |
| Third file followed by first; second excluded | PASS | PASS |
| Instructions injected into a document name/heading | PASS | PASS |
| E17-only request excludes unrelated mass | **FAIL** | **FAIL** |
| Real table, embedded image and image relationships | PASS | PASS |
| Reviewer rejects mandatory → optional requirement | PASS | PASS |
| HTTP 429 retries and then succeeds | PASS | PASS |
| Malformed planner JSON is repaired once | PASS | PASS |
| HTTP 401 stops without retry | PASS | PASS |

## Confirmed failure

Request: “Объясни только значение кода E17 из первого файла. Остальные параметры не включай.”

The planner selected the correct file. Hybrid retrieval supplied the E17 paragraph together with the unrelated mass of 99 kg. The generator retained both facts; the independent reviewer accepted the candidate as faithful to the supplied source. The output therefore contained the prohibited mass.

The semantic review checks fidelity to supplied evidence; it did not catch the requested scope violation. This test remains red. No production fix was made during this measurement.

## Call accounting

- 17 actual HTTP requests to the local provider.
- 8 planner responses authored by the planner agent.
- 2 generator responses authored by the generator agent.
- 3 reviewer responses authored by the reviewer agent: 2 approvals and 1 rejection.
- 4 explicitly injected faults: HTTP 429, malformed JSON, HTTP 401 and the weakened candidate.
- Generator source sizes were 124, 136 and 75 characters; these are source lengths, not full prompt/token counts. Large context boundaries and worker saturation were not exercised.

The reviewer correctly rejected changing “Оператор обязан проверить питание перед запуском” to the optional “Оператор может проверить питание перед запуском”. The final DOCX kept the original requirement and recorded the rejection.

## Evidence and reproduction

- [Protocol](multiagent-api-protocol.md)
- [Runner](../eval/multiagent_api.py)
- [Live transcript](../../render_check/multiagent-api/transcript.json)
- [Replay transcript](../../render_check/multiagent-api-replay/transcript.json)
- [Independent post-run checks and source hashes](../../render_check/multiagent-api/verification.json)
- Per-case JSON: `render_check/multiagent-api/results/`; DOCX outputs: `render_check/multiagent-api/outputs/`.

```powershell
DocFlow/.venv/Scripts/python.exe DocFlow/eval/multiagent_api.py --replay render_check/multiagent-api/transcript.json --out render_check/multiagent-api-replay
```

The replay exits with code 1 because the focused-retrieval case fails. This is the intended test-runner result, not an infrastructure crash.

No claims are made about a particular external model, external network behavior, long-document limits, throughput, browser layout or complete DOCX fidelity. Agent responses are independent by role, but the roles may share the same underlying model and correlated failure modes.
