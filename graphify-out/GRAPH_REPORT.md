# Graph Report - RZD  (2026-11-26)

## Corpus Check
- Corpus is ~17,666 words - fits in a single context window. You may not need a graph.

## Summary
- 317 nodes · 825 edges · 15 communities (11 shown, 4 thin omitted)
- Extraction: 96% EXTRACTED · 4% INFERRED · 0% AMBIGUOUS · INFERRED: 37 edges (avg confidence: 0.87)
- Token cost: 0 input · 0 output

## Community Hubs (Navigation)
- Browser Editor UI
- LLM Rewrite Service
- DOCX Assembly Pipeline
- ONNX Section Indexing
- DOCX Object Importer
- HTTP API and Matching
- SQLite Job Storage
- Test Fixture Generators
- Scheme Serialization
- Product Documentation
- Embedding Documentation
- Dependency Documentation
- Launch Script
- Editor Workspace
- LLM Review Controls

## God Nodes (most connected - your core abstractions)
1. `app_factory()` - 35 edges
2. `Word` - 35 edges
3. `w()` - 30 edges
4. `Service` - 23 edges
5. `build()` - 21 edges
6. `Storage` - 20 edges
7. `WordCases` - 19 edges
8. `doc()` - 18 edges
9. `reviewed()` - 15 edges
10. `val()` - 15 edges

## Surprising Connections (you probably didn't know these)
- `WordCases` --uses--> `Service`  [INFERRED]
  DocFlow/tests/test_pipeline.py → DocFlow/docflow/ai.py
- `Storage` --uses--> `Word`  [INFERRED]
  DocFlow/docflow/server.py → DocFlow/docflow/word.py
- `read()` --calls--> `Word`  [EXTRACTED]
  DocFlow/docflow/server.py → DocFlow/docflow/word.py
- `JobCases` --uses--> `Word`  [INFERRED]
  DocFlow/tests/test_pipeline.py → DocFlow/docflow/word.py
- `app_factory()` --calls--> `Service`  [EXTRACTED]
  DocFlow/docflow/server.py → DocFlow/docflow/ai.py

## Import Cycles
- None detected.

## Hyperedges (group relationships)
- **Document Generation Flow** — docflow_readme_docx_sources, docflow_readme_template_document, docflow_readme_documentary_pipeline, docflow_readme_generated_docx [EXTRACTED 1.00]

## Communities (15 total, 4 thin omitted)

### Community 0 - "Browser Editor UI"
Cohesion: 0.09
Nodes (50): addConnection(), api(), applyScheme(), cards, collapsed, deleteLink(), draw(), drawSoon() (+42 more)

### Community 1 - "LLM Rewrite Service"
Cohesion: 0.08
Nodes (17): plain(), protected(), reviewed(), Service, ServiceError, batches(), plan(), flush() (+9 more)

### Community 2 - "DOCX Assembly Pipeline"
Cohesion: 0.16
Nodes (15): build(), drawing(), paragraph(), text(), w(), Word, Acceptance, paused() (+7 more)

### Community 3 - "ONNX Section Indexing"
Cohesion: 0.07
Nodes (10): embed_document(), encode_onnx(), model(), config(), Job, Link, MatchRequest, Settings (+2 more)

### Community 4 - "DOCX Object Importer"
Cohesion: 0.15
Nodes (13): dump(), Importer, key(), q(), relfile(), resolve(), style_id(), toc_style() (+5 more)

### Community 5 - "HTTP API and Matching"
Cohesion: 0.09
Nodes (19): rank(), app_factory(), audit(), check(), demo(), doc(), download(), identity() (+11 more)

### Community 6 - "SQLite Job Storage"
Cohesion: 0.23
Nodes (5): Storage, progress(), progress(), read(), JobCases

### Community 7 - "Test Fixture Generators"
Cohesion: 0.19
Nodes (5): body(), document(), main(), para(), target()

### Community 8 - "Scheme Serialization"
Cohesion: 0.20
Nodes (7): Scheme, assert, link, pack(), source, target, {
  test
}

### Community 9 - "Product Documentation"
Cohesion: 0.40
Nodes (5): Documentary Pipeline, DOCX Sources, Generated DOCX, Template Document, Direct Transfer Cases

### Community 10 - "Embedding Documentation"
Cohesion: 0.67
Nodes (3): Matching Evaluation Corpus, ONNX Section Matching, ONNX Runtime Dependency

## Knowledge Gaps
- **10 isolated node(s):** `DOCX Sources`, `Template Document`, `LLM Rewrite Control`, `SQLite Job Storage`, `Editor Workspace` (+5 more)
  These have ≤1 connection - possible missing edges or undocumented components. (Counts symbols only; 74 node(s) total have ≤1 connection when file, concept and rationale nodes are included.)
- **4 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `app_factory()` connect `HTTP API and Matching` to `LLM Rewrite Service`, `DOCX Assembly Pipeline`, `ONNX Section Indexing`?**
  _High betweenness centrality (0.126) - this node is a cross-community bridge._
- **Are the 5 inferred relationships involving `Word` (e.g. with `Storage` and `Acceptance`) actually correct?**
  _`Word` has 5 INFERRED edges - model-reasoned connections that need verification._
- **What connects `DOCX Sources`, `Template Document`, `LLM Rewrite Control` to the rest of the system?**
  _10 weakly-connected nodes found - possible documentation gaps or missing edges._
- **Should `Browser Editor UI` be split into smaller, more focused modules?**
  _Cohesion score 0.09154437456324249 - nodes in this community are weakly interconnected._
- **Why does `Word` connect `DOCX Assembly Pipeline` to `ONNX Section Indexing`, `DOCX Object Importer`, `HTTP API and Matching`, `SQLite Job Storage`?**
  _High betweenness centrality (0.072) - this node is a cross-community bridge._
- **Are the 2 inferred relationships involving `Service` (e.g. with `TransportCases` and `WordCases`) actually correct?**
  _`Service` has 2 INFERRED edges - model-reasoned connections that need verification._
- **Should `LLM Rewrite Service` be split into smaller, more focused modules?**
  _Cohesion score 0.08325624421831637 - nodes in this community are weakly interconnected._