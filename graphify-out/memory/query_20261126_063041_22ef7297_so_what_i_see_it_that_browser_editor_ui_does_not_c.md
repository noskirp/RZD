---
type: "query"
date: "2026-11-26T06:30:41.077585+00:00"
question: "so what i see it that browser editor ui does not communicate with anyone?"
contributor: "graphify"
outcome: "useful"
source_nodes: ["api()", "app_factory()"]
---

# Q: so what i see it that browser editor ui does not communicate with anyone?

## Answer

Expanded from graph vocabulary: [api browser session server editor workspace]. The Browser Editor UI communicates with the FastAPI backend through api() in DocFlow/docflow/static/app.js:L122-L123, which calls fetch('/api/' + path, options). The graph contains the UI helper and server endpoints but does not create a direct cross-language edge from the fetch URL to each FastAPI route, so the visual can make the UI look isolated. Outcome: useful.

## Outcome

- Signal: useful

## Source Nodes

- api()
- app_factory()