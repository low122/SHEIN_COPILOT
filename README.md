# Team-Shared AI Copilot

An AI agent backend for cross-border e-commerce product review. It helps a team of reviewers inspect, question, and override a black-box scoring model (**爆品模型**) while keeping final decisions strictly human-owned.

**Tech Stack:** Python · FastAPI · SQLModel · SQLite · DeepSeek API (tool calling, streaming, search)

---

## Architecture

```mermaid
flowchart LR
    U[Reviewer Thread] --> M["Main Agent (append-only history + static system/tools)"]
    M --> S["load_skill (app/skills/*.md)"]
    M --> D["Item Data & Team Memory Tools"]
    M --> R["delegate_web_research (Isolated Subagent, history=[])"]
    R --> E["get_saved_web_evidence / search_web + Head/Tail Pruner"]
    E --> DB[(SQLite: EvidenceLog & InteractionLog)]
    E --> K["Server-side Whitelist (known: ref -> full text + real URL)"]
    R -->|"Verified compact brief (ref + quote)"| M
    M -->|"submit_answer"| V["claims.py: Verify numbers, quotes & negations -> Backfill real URLs"]
    V --> U
```

## Key Agent Engineering Highlights

1. **Multi-Turn Context & Prefix KV-Cache Reuse** ([`app/routers/chat.py`](app/routers/chat.py), [`app/llm.py`](app/llm.py))
   - Replaced flattened history strings and sliding-window truncation with **append-only `user`/`assistant` message threads** (`derive_thread_messages`) so consecutive follow-ups reuse DeepSeek's prefix KV cache.
   - Kept system prompts and tool schemas static across items and agent steps, with `prompt_cache_hit_tokens` / `prompt_cache_miss_tokens` logging.
   - Added **batch history compaction without extra LLM calls**: older turns are deterministically folded in fixed batches using each turn's structured `结论` claim while preserving recent turns verbatim and keeping historical web citations verifiable.

2. **On-Demand Skills (Progressive Disclosure)** ([`app/skills.py`](app/skills.py), [`app/skills/`](app/skills/))
   - Decoupled workflow-specific SOPs (`explain_reasons`, `disagree_review`, `compare_items`, `web_research`) into standalone Markdown files with deterministic sorted catalogs.
   - Exposed a scoped `load_skill` tool so the agent loads full instructions only when needed, reducing base system prompt size by **22–30%**.

3. **Isolated Research Subagent & Team-Shared Evidence** ([`app/subagents.py`](app/subagents.py), [`app/tools.py`](app/tools.py))
   - Offloaded noisy multi-step web retrieval to a stateless **Research Subagent** (`delegate_web_research`, `history=[]`) that checks team-shared `EvidenceLog` first (`get_saved_web_evidence`) to avoid duplicate 20k-token web searches across isolated user threads.
   - Applied a deterministic **head+tail pruner** (2,500 chars with explicit omission markers) to LLM-facing web pages while keeping full raw text in SQLite and `known`.
   - Validated subagent citations at the handoff boundary (`verify_subagent_brief`) so unverified quotes are filtered out before reaching the main thread.

4. **Deterministic Anti-Hallucination Grounding** ([`app/claims.py`](app/claims.py), [`app/tools.py`](app/tools.py))
   - Real web URLs are never exposed to the LLM; the model only sees opaque server-side `ref` IDs (e.g. `web.5.1`).
   - Final answers must go through `submit_answer` with structured claims, `ref` IDs, and verbatim `quote` spans.
   - Python code verifies numbers, direction words, verbatim quotes, and preceding negation words against `known`, flags mismatches, and backfills real URLs directly from server-side storage.

---

## Project Layout

```text
app/
├── main.py              # FastAPI entrypoint
├── llm.py               # DeepSeek / Gemini clients, streaming silence timeout, KV-cache usage logs
├── prompts.py           # Static system prompts & skill catalog injection
├── skills.py            # Filesystem Markdown skill loader & scoped `load_skill` tool
├── skills/              # Modular workflow SOPs (*.md)
├── subagents.py         # Isolated Research Subagent (`delegate_web_research`) & boundary verification
├── tools.py             # Read-only item tools, shared `EvidenceLog` tool, web search & head/tail pruner
├── claims.py            # Deterministic number, direction & verbatim quote verification
├── memory.py            # Scoped team memory (`TeamNote`)
├── models.py            # Append-only SQLModel tables (`InteractionLog`, `EvidenceLog`, `TeamNote`, `Override`)
├── routers/chat.py      # Multi-turn thread projection, batch compaction, streaming chat & web endpoints
└── static/index.html    # Reviewer web UI
```

---

## Quick Start

```bash
# Install dependencies
uv sync

# Configure API key
cp .env.example .env  # set DEEPSEEK_API_KEY=...

# Run local server
uv run uvicorn app.main:app --reload
```
