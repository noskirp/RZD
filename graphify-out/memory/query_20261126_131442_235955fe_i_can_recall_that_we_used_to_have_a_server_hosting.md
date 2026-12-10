---
type: "query"
date: "2026-11-26T13:14:42.517291+00:00"
question: "i can recall that we used to have a server hosting feature where is it now?"
contributor: "graphify"
outcome: "useful"
source_nodes: ["app_factory()", "server.py"]
---

# Q: i can recall that we used to have a server hosting feature where is it now?

## Answer

Expanded from graph vocabulary: [server, api]. The server-hosting feature remains in DocFlow/run.py: --host defaults to 127.0.0.1, --port to 8765, and uvicorn.run starts the FastAPI app. README.md documents remote listening with --host 0.0.0.0. start.cmd starts the default local-only server.

## Outcome

- Signal: useful

## Source Nodes

- app_factory()
- server.py