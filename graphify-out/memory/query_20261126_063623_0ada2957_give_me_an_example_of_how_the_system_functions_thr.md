---
type: "query"
date: "2026-11-26T06:36:23.551172+00:00"
question: "give me an example of how the system functions through the graph"
contributor: "graphify"
outcome: "useful"
source_nodes: ["api()", "submit()", "Storage", "build()", "Service"]
---

# Q: give me an example of how the system functions through the graph

## Answer

Expanded from graph vocabulary: [api, storage, service]. Example flow: browser run action posts a job through api(); FastAPI submit() delegates to Storage.submit(); Storage queues work(); work() reads DOCX with Word and calls build(); build() either directly transfers content or calls reviewed() through Service; the result becomes the output document and job status is returned through jobs().

## Outcome

- Signal: useful

## Source Nodes

- api()
- submit()
- Storage
- build()
- Service