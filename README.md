# RepoRAG-Agent

**RepoRAG-Agent** is a repository-aware AI code assistant and reproducible evaluation framework that combines code-aware AST chunking, hybrid retrieval (Vector + BM25 + RRF + optional cross-encoder reranking), **bounded iterative repository exploration**, and **claim-level evidence verification** to answer localized, cross-file, and multi-hop questions about software repositories with file-, symbol-, and line-level evidence.

[![Python](https://img.shields.io/badge/Python-%3E%3D3.11-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Next.js](https://img.shields.io/badge/Next.js-16-black?logo=next.js)](frontend/package.json)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.143-009688?logo=fastapi&logoColor=white)](pyproject.toml)
[![TypeScript](https://img.shields.io/badge/TypeScript-5-3178C6?logo=typescript&logoColor=white)](frontend/tsconfig.json)
[![Tests](https://img.shields.io/badge/tests-267%20Python%20%2B%2036%20UI-2E7D32)](#testing)
[![License](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

## Overview

Point RepoRAG-Agent at a local Git repository or supported public GitHub URL, build local retrieval indexes, and ask a repository-level question in one of **three execution modes** through the CLI, local FastAPI service (`POST /api/qa`), or Next.js 16 interface:

- **`standard`** — Single-pass hybrid RAG baseline with `[S#]` citation-ID validation.
- **`agent`** — Bounded iterative repository exploration using five read-only, sandboxed tools (`search_chunks`, `grep_repo`, `read_file_lines`, `find_symbol`, `list_files`) and a provenance-preserving `EvidenceStore`.
- **`agent_verified`** — Iterative exploration followed by four-stage **claim-level evidence verification (`reporag-verify-v3`)** combining deterministic provenance checks, batched semantic support judgment, and conservative answer revision or abstention.

Default API mode remains `standard` for backward compatibility. This is a local developer and research tool—not a hosted service—and autonomous code editing, patch generation, model training, and multi-agent orchestration are outside its scope.

## Demo / Interface

The interface keeps retrieval and execution-mode configuration beside the question workspace, makes each source citation inspectable down to its original content, surfaces expandable exploration traces and verification summaries for agent modes, and includes a command palette, focus mode, and answer/source export utilities.

<p align="center">
  <img src="docs/images/reporag-main.png" alt="Main RepoRAG interface" width="900">
  <br>
  <em>Main RepoRAG interface</em>
</p>

<p align="center">
  <img src="docs/images/reporag-answer.png" alt="Grounded answer with validated citations" width="900">
  <br>
  <em>Grounded answer with validated citations</em>
</p>

<p align="center">
  <img src="docs/images/reporag-evidence.png" alt="Expanded source-code evidence" width="900">
  <br>
  <em>Expanded source-code evidence</em>
</p>

## Key Features

- **Ingestion & Hybrid Retrieval**
  - Local Git repository ingestion and cached public GitHub HTTPS ingestion with commit-pinned snapshot policy
  - Structural Tree-sitter AST code chunking with deterministic fallback coverage
  - Exact semantic retrieval with external Jina code embeddings (`jinaai/jina-embeddings-v2-base-code`)
  - Code-aware BM25 lexical retrieval
  - Hybrid Vector + BM25 retrieval using Reciprocal Rank Fusion (`k = 60`)
  - Optional external BGE cross-encoder reranking (`BAAI/bge-reranker-v2-m3`)
  - Q&A evidence scopes: **All**, **Code**, and **Docs**
- **Iterative Agent Exploration (`src/reporag/agent/`)**
  - Five read-only, sandboxed tools with path-traversal, symlink-escape, binary, and sensitive-file protection
  - Run-scoped `EvidenceStore` with immutable `[S1..Sn]` IDs, deduplication, overlap trimming, and strict size budgets (`24` items / `32,000` chars)
  - Strict JSON action controller (`max_steps = 5`, `max_tool_calls = 8`, `patience = 2`, repeated-action guard, at most 1 format retry)
  - Structured, reproducible `AgentTrace` serialization
- **Claim-Level Evidence Verification (`reporag-verify-v3`)**
  - Stage-specific claim extraction (`reasoning_effort = "none"`, `max_claims = 40`) with explicit `incomplete_coverage` reporting if truncated
  - Deterministic `[S#]`, file-path, symbol, and line-range provenance checks
  - Batched semantic support judgment (`verification_batch_size = 12`, `max_verification_llm_calls = 8`) yielding `SUPPORTED`, `PARTIALLY_SUPPORTED`, or `UNSUPPORTED`
  - Conservative answer revision (retains supported claims, qualifies partial claims, removes unsupported assertions, abstains if insufficient evidence remains)
- **Full-Stack & Evaluation**
  - DeepSeek (hardened `60 s` timeout, `0` automatic SDK retries, non-mutating `with_reasoning_effort()`), Gemini, and OpenAI provider integrations
  - Local FastAPI API (`POST /api/qa` with `mode`) and responsive Next.js 16 interface
  - Code-verified 18-question benchmark (`evaluation/benchmark_v1.jsonl`), budget-enforcing resumable CLI runner (`src/reporag/eval/`), replay/audit/consolidation scripts, and offline tests (`267` Python + `36` frontend)

## Architecture

```mermaid
flowchart TD
    R[Repository Snapshot] --> I[Ingestion & Commit Metadata]
    I --> C[Tree-sitter AST & Fallback Chunking]
    C --> V[Vector Index]
    C --> B[BM25 Index]
    V --> H[RRF Hybrid Fusion k=60]
    B --> H
    H --> X[Optional BGE Reranking]
    X --> M{Execution Mode}
    M -->|standard| S1[Single-Pass QA + Citation-ID Check]
    M -->|agent| A1[Bounded Tool Loop + EvidenceStore]
    M -->|agent_verified| A2[Agent Draft + reporag-verify-v3 Pipeline]
    S1 --> API[FastAPI POST /api/qa]
    A1 --> API
    A2 --> API
    API --> UI[Next.js 16 Local UI]
```

## Three QA Execution Modes

| Mode | Workflow | Key Parameters |
| --- | --- | --- |
| **`standard`** | Single-pass hybrid RAG retrieval, grounded synthesis, and `[S#]` ID existence validation. | `context_k=5`, `hybrid` (BM25 + Dense + RRF) |
| **`agent`** | Iterative single-agent exploration over 5 read-only tools backed by `EvidenceStore`, followed by grounded synthesis and trace logging. | `max_steps=5`, `max_tool_calls=8`, `patience=2`, `max_format_retries=1` |
| **`agent_verified`** | Runs `agent` to produce a draft and evidence, then executes four-stage `reporag-verify-v3` extraction, provenance checking, batched semantic verification, and conservative revision. | `max_claims=40`, `verification_batch_size=12`, `max_verification_llm_calls=8`, extraction `reasoning_effort="none"` |

## Retrieval Methods

| Method | Implementation | Notes |
| --- | --- | --- |
| **A. Vector** | `jinaai/jina-embeddings-v2-base-code` with normalized 768-dimensional embeddings and exhaustive exact cosine similarity | Semantic retrieval over every frozen chunk |
| **B. BM25** | Exhaustive BM25 with a custom code-aware identifier and path tokenizer | Lexical retrieval for identifiers and exact terminology |
| **C. Hybrid** | Full-ranking Vector + positive-score BM25 fusion using RRF with `k=60` | Default practical method; combines ranks without mixing raw score scales |
| **D. Hybrid + Reranking** | Method C top-50 candidates reranked by `BAAI/bge-reranker-v2-m3` | More computationally expensive, particularly on CPU |

All four methods remain selectable through the CLI, API, and interface; see [Vector Retrieval](docs/VECTOR_RETRIEVAL.md) and [Cross-Encoder Reranking](docs/RERANKING.md).

## Supported Languages

Structural Tree-sitter chunking currently supports Python, TypeScript, TSX, JavaScript, JSX (canonical JavaScript grammar), C, and C++. Accepted unsupported languages, configuration files, documentation, and parser fallbacks use deterministic line-based chunking. See [Code-Aware Chunking](docs/CHUNKING.md).

## Technology Stack

| Area | Technologies |
| --- | --- |
| Backend | Python `>=3.11`, FastAPI `0.143.0`, Uvicorn `0.54.0`, NumPy, Tree-sitter `0.25.2`, Sentence Transformers, PyTorch, custom BM25 implementation |
| Provider SDKs | Google Gen AI SDK (`google-genai`), OpenAI SDK (DeepSeek Responses API & OpenAI access) |
| Retrieval models | External `jinaai/jina-embeddings-v2-base-code`, external `BAAI/bge-reranker-v2-m3` |
| Frontend | Next.js `16.4.0`, React `19.3.0`, TypeScript `5`, Tailwind CSS `4`, `react-markdown` |
| Testing | Python `unittest`, FastAPI TestClient, Vitest `4.0.18`, Testing Library, jsdom |

DeepSeek, Gemini, and OpenAI are external providers; RepoRAG-Agent integrates their APIs but does not own their services or models.

## Installation (Windows)

RepoRAG-Agent declares Python `>=3.11` and requires Node.js `20.9+` for Next.js.

```powershell
git clone https://github.com/arsi505/RepoRAG.git
cd RepoRAG

python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e .

cd frontend
npm install
cd ..
```

## Provider Configuration

Copy `.env.example` to `.env` in the project root and add only the provider keys you intend to use:

```powershell
Copy-Item .env.example .env
```

```dotenv
DEEPSEEK_API_KEY=
GEMINI_API_KEY=
OPENAI_API_KEY=
```

The root `.env` is gitignored and loaded only by the Python backend. Provider keys must never be placed in `NEXT_PUBLIC_*` variables.

## Indexing a Repository

Prepare a repository from the project root before querying it in the web interface:

```powershell
$env:PYTHONPATH = "$PWD\src"

# 1. Optional metadata-only ingestion audit
.\.venv\Scripts\python.exe -m reporag.ingestion.cli "D:\Masters-Projects\RealTimeCollab"

# 2. Generate the deterministic frozen chunk corpus
.\.venv\Scripts\python.exe -m reporag.chunking.cli "D:\Masters-Projects\RealTimeCollab"

# 3. Build the exact Vector index
.\.venv\Scripts\python.exe -m reporag.embeddings.cli build "D:\Masters-Projects\RealTimeCollab"

# 4. Build the BM25 index over the same frozen corpus
.\.venv\Scripts\python.exe -m reporag.lexical.cli build "D:\Masters-Projects\RealTimeCollab"
```

Generated indexes are stored under `data/` and are intentionally gitignored. Public GitHub HTTPS URLs can also be supplied in place of local paths.

## Running the Application

Start the FastAPI backend in the first PowerShell terminal:

```powershell
$env:PYTHONPATH = "$PWD\src"
.\.venv\Scripts\python.exe -m uvicorn reporag.api.app:app --reload --host 127.0.0.1 --port 8000
```

Start the Next.js frontend in a second terminal:

```powershell
cd frontend
npm run dev
```

Open [http://localhost:3000](http://localhost:3000), select an indexed repository, choose **Standard QA**, **Agentic QA**, or **Agentic QA + Evidence Verification**, and submit a question.

## CLI Usage

Single-pass grounded Q&A:

```powershell
$env:PYTHONPATH = "$PWD\src"
.\.venv\Scripts\python.exe -m reporag.qa.cli `
  data\embeddings\realtimecollab `
  data\bm25\realtimecollab `
  "Where is JWT authentication enforced?" `
  --provider deepseek `
  --method hybrid `
  --context-k 5 `
  --evidence-scope code `
  --max-output-tokens 2000
```

Evaluation harness CLI help:

```powershell
$env:PYTHONPATH = "$PWD\src"
.\.venv\Scripts\python.exe -m reporag.eval.cli --help
```

## Benchmark and Experimental Evaluation (18 Questions / 54 Consolidated Runs)

The frozen benchmark ([`evaluation/benchmark_v1.jsonl`](evaluation/benchmark_v1.jsonl)) contains **18 code-verified questions** balanced across three pinned repositories (`RealTimeCollab`, `Reloop`, `ArsiShell`) and three structural difficulty categories (`6` `local`, `6` `cross_file`, `6` `multi_hop`).

All three QA modes were evaluated with the identical underlying model (`deepseek-flash`), hybrid retrieval (`context_k = 5`), `max_output_tokens = 4096`, `timeout_seconds = 60.0`, and `max_retries = 0` (`reporag-eval-runner-v3` / `reporag-verify-v3`). After controlled recovery of 13 HTTP 402 billing failures from the initial execution, the authoritative consolidated dataset ([`results/experiment_v1_combined/`](results/experiment_v1_combined/)) contains **54 unique runs (`0` remaining billing failures)**:

| Mode | Completion | Error | Cite Valid | Gold-File Recall | Gold-Span Recall (Interm.) | Mean Latency | Mean Tokens | Mean LLM / Tool Calls |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `standard` | 0.944 | 0.056 | 0.944 | 0.694 | 0.630 (0.630) | 5.57 s | 4,102.3* | 0.94 / 0.00 |
| `agent` | **1.000** | **0.000** | **1.000** | **0.903** | **0.884** (0.884) | 10.05 s | 8,891.3 | 5.94 / 3.44 |
| `agent_verified` | 0.833 | 0.111 | 0.833 | 0.764 | 0.713 (0.824) | 26.59 s | 18,297.3 | 9.61 / 3.72 |

*\*`standard` token averages reflect `n = 17` measured runs (`ars-multi-1` failed on `max_output_tokens` before returning usage). `agent` includes 2 `budget_exhausted` runs that still synthesized answers; `agent_verified` includes 3 `partial_verification` runs, 1 abstention (`rel-multi-1`), and 2 verification-batch `4096`-token truncations (`rtc-multi-2`, `ars-multi-2`).*

- **Key finding by difficulty (`n = 6` each):** On **local** questions all three modes achieve `1.000` Span Recall; on **cross-file** questions `agent` improves Span Recall from `0.583` to **`0.833`** (`+0.250`); on **multi-hop** questions `agent` improves Span Recall from `0.306` to **`0.819`** (`+0.513`).
- **Provisional AI-assisted review:** [`results/analysis_final/`](results/analysis_final/) records preliminary gold-fact presence (`human_confirmed = false`; `111` uncertain items queued in `human_confirmation_queue.csv` pending independent human confirmation).
- **Diagnostic pilots & replays (unpooled):** `results/pilot_v1/`, `results/pilot_v2/`, `results/replay_ars_multi_1_v2.json`, and `results/replay_ars_multi_1_v3.json` are preserved separately from the 54-run dataset.

## Testing

Offline automated validation comprises **267 Python unit tests** and **36 frontend Vitest tests** (all using mocks/fakes with zero paid API calls):

```powershell
# Backend (267 tests)
$env:PYTHONPATH = "$PWD\src"
.\.venv\Scripts\python.exe -m unittest discover -s tests -q

# Frontend (36 tests + type-check + build)
cd frontend
npm test
npx tsc --noEmit
npm run build
```

## Project Structure

```text
RepoRAG/
├── src/reporag/
│   ├── ingestion/               # Repository snapshot scanner
│   ├── chunking/                # Tree-sitter AST & fallback chunker
│   ├── embeddings/              # Jina dense embedding index
│   ├── lexical/                 # Custom code-aware BM25 index
│   ├── retrieval/               # Vector & lexical retrievers
│   ├── fusion/                  # Reciprocal Rank Fusion (k=60)
│   ├── reranking/               # BGE cross-encoder reranker
│   ├── generation/              # DeepSeek (hardened), Gemini, OpenAI, Fake providers
│   ├── qa/                      # Single-pass QA service & citation validation
│   ├── agent/                   # tools.py, evidence_store.py, controller.py, verifier.py
│   ├── eval/                    # Benchmark loader, metrics, runner, replay, audit, combine
│   └── api/                     # FastAPI /api/qa multi-mode service
├── frontend/                    # Next.js 16 + TypeScript + Tailwind UI & 36 Vitest tests
├── tests/                       # 267 offline Python unit tests
├── evaluation/
│   └── benchmark_v1.jsonl       # Frozen 18-question, 3-repository benchmark
├── results/
│   ├── experiment_v1_combined/  # Authoritative consolidated 54-run dataset & charts
│   ├── experiment_v1/           # Original 54-run log (41 completed, 13 HTTP 402)
│   ├── experiment_v1_recovery/  # 13 recovered HTTP 402 runs
│   ├── analysis_v1/             # Initial audit & recovery manifest
│   ├── analysis_final/          # Provisional AI-assisted analysis (human_confirmed=false)
│   ├── pilot_v1/, pilot_v2/     # Diagnostic pilots (unpooled)
│   └── replay_ars_multi_1_*.json
├── docs/                        # Subsystem documentation & UI screenshots
└── data/                        # Gitignored local runtime caches & indexes
```

## Limitations

- Initial Vector index construction and CPU cross-encoder reranking can be slow for large repositories.
- The benchmark evaluates `n = 18` questions across 3 repositories with a single stochastic trial per configuration under one model family (`deepseek-flash`); results are strong directional evidence rather than broad statistical claims.
- Claim-level verification (`agent_verified`) adds substantial latency (`4.78×` `standard`) and token cost (`4.46×` `standard`), and can experience batch output truncation, conservative regex provenance downgrades, and meta-caveats flagged `UNSUPPORTED`.
- Provisional gold-fact presence and claim-support review tables in `results/analysis_final/` carry `human_confirmed = false`.

## Privacy and Data Handling

Repository ingestion, chunking, and indexing happen locally; provider API keys stay strictly in the backend `.env`. During live Q&A, only the question and selected evidence chunks are sent to the configured external LLM provider (DeepSeek, Google Gemini, or OpenAI).

## Documentation

- [Repository Ingestion](docs/INGESTION.md)
- [Code-Aware Chunking](docs/CHUNKING.md)
- [Vector Retrieval](docs/VECTOR_RETRIEVAL.md)
- [BM25 Retrieval](docs/BM25_RETRIEVAL.md)
- [Hybrid Retrieval](docs/HYBRID_RETRIEVAL.md)
- [Cross-Encoder Reranking](docs/RERANKING.md)
- [Repository Q&A](docs/REPOSITORY_QA.md)
- [Local API](docs/API.md)
- [Screenshot Guide](docs/images/README.md)
- [Research Plan](RESEARCH_PLAN.md)
- [Changelog](CHANGELOG.md)

## License

RepoRAG-Agent is available under the [MIT License](LICENSE). Third-party models, SDKs, and dependencies retain their own licenses and terms.
