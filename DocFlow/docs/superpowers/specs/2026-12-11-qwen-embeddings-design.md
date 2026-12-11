# Local Qwen embedding migration (approved)

Replace every runtime MiniLM embedding path with Qwen/Qwen3-Embedding-0.6B, pinned to an upstream revision. There is no fallback to another neural model. Reuse SentenceTransformers with its model-specific pooling, query instructions, normalized 1024-dimensional vectors, one cached model and bounded GPU inference. CPU runs the same Qwen model when CUDA is unavailable. Download is an explicit setup operation; normal backend startup stays offline and lazy.

Use token-aware evidence windows targeting 512 tokens with 80-token overlap, preserving sentence boundaries and exact original offsets. Group neighbouring paragraphs within a heading; retain constituent addresses. Include document and heading context and table row/column associations. A 2048-token working budget includes context and query instructions; split oversized inputs instead of silently dropping their suffix. Preserve existing citation, table/image import, project ACL, direct-transfer and API contracts. Return up to five distinct ranked quotes in the editor.

Build new-version evidence alongside historical evidence. Active search uses only the current model/chunker version. Preserve old citations for provenance, but never load the old model or compare its vectors. Detect outdated indexes at every search/planning entry point. Back up the live catalogue before backfill and retain original DOCX/drafts. Preserve existing unrelated working-tree changes.

Alternatives considered: BGE-M3 (8192 tokens, 1024 dimensions); Qwen3-Embedding-4B (32K, 2560, FP16 weights exceed this machine's 6GB VRAM). User approved Qwen0.6B and expanded quotes. No remote-host feature is part of this migration.

Acceptance: meaningful model/token-window/migration regression tests; full backend suite; real local Qwen GPU inference; real search/index/generation smoke checks; source audit proving no legacy model loader remains. Report measured performance and quality limits without claiming general accuracy from synthetic cases.
