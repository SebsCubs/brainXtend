# 🧠 BrainXtend

**An AI-powered knowledge management pipeline that transforms raw Notion journal entries into a structured, evolving Idea Graph.**

BrainXtend watches a Notion "inbox" database (Database A) for new journal (Or idea sketches in general) entries, uses LLMs to extract distinct ideas from the unstructured text, and then semantically routes each idea — either **merging** it into an existing concept or **creating** a new one — in a curated Idea Graph (Database B). A ChromaDB vector store provides the semantic memory that powers this deduplication.

---

## Table of Contents

- [Architecture Overview](#architecture-overview)
- [Pipeline Flow](#pipeline-flow)
- [Project Structure](#project-structure)
- [Tech Stack](#tech-stack)
- [Getting Started](#getting-started)
  - [Prerequisites](#prerequisites)
  - [Environment Variables](#environment-variables)
  - [Running with Docker Compose](#running-with-docker-compose)
  - [Running Locally (without Docker)](#running-locally-without-docker)
- [API Reference](#api-reference)
- [Testing](#testing)
- [Observability](#observability)
- [Configuration](#configuration)

---

## Architecture Overview

BrainXtend follows a **microservice architecture** with a clear separation of concerns across four layers:

```
┌─────────────────────────────────────────────────────────────────┐
│                      FastAPI Application                        │
│                        (src/main.py)                            │
│                                                                 │
│  POST /pipeline/run  ──►  Background Task: execute_pipeline()   │
├─────────────┬───────────────────┬───────────────────────────────┤
│  Connectors │    Agent (LLM)    │        Database               │
│             │                   │                               │
│  Notion     │  Extraction Agent │  ChromaDB Vector Store        │
│  Connector  │  (Gemini LLM)    │  (Semantic Similarity)        │
│             │                   │                               │
│             │  Semantic Router  │                               │
│             │  (Merge / Create) │                               │
└─────────────┴───────────────────┴───────────────────────────────┘
```

| Layer | Module | Responsibility |
|-------|--------|----------------|
| **API** | `src/main.py` | FastAPI server with dependency injection; exposes pipeline trigger and utility endpoints |
| **Connectors** | `src/connectors/notion_connector.py` | All Notion API interactions — fetching, creating, updating, and marking pages |
| **Agent** | `src/agent/extraction.py` | LLM-based extraction of structured `Idea` objects from raw text using Gemini + LangChain |
| **Agent** | `src/agent/routing.py` | Semantic routing: queries ChromaDB for duplicates, then merges or creates ideas with a **Two-Phase Commit** pattern |
| **Database** | `src/db/vector_store.py` | ChromaDB wrapper for cosine-similarity search and upsert of idea embeddings |

### Two-Phase Commit Pattern

When routing an idea, BrainXtend writes to **Notion first**, then to ChromaDB. If the Notion write fails (after 3 retries with exponential backoff), the ChromaDB update is aborted. This ensures both data stores remain consistent and prevents orphaned vector entries.

---

## Pipeline Flow

```
1. Trigger  ──►  POST /pipeline/run
                       │
2. Fetch    ──►  Notion Database A: get all entries with Status = "Unprocessed"
                       │
3. Extract  ──►  For each entry, the LLM extracts structured Ideas:
                  • concept_name, brief_summary, suggested_tags
                  • maturity_score (1–10, based on NASA TRL scale)
                  • questions_to_explore
                       │
4. Route    ──►  For each Idea, query ChromaDB (cosine similarity ≥ 0.85):
                       │
            ┌──────────┴──────────┐
            │                     │
       Match Found           No Match
            │                     │
      Branch A: MERGE       Branch B: CREATE
            │                     │
    • Fetch existing page    • Create new page
    • LLM-synthesize a         in Database B
      combined summary       • Insert embedding
    • Bump maturity score      into ChromaDB
    • Update Notion + ChromaDB
                       │
5. Mark     ──►  Mark original Database A entry as "Processed"
                 (or "Error" if marking fails — Dead Letter Queue)
```

---

## Project Structure

```
brainXtend/
├── docker-compose.yml          # Orchestrates API + ChromaDB + Langfuse
├── Dockerfile                  # Python 3.11-slim image for the API
├── requirements.txt            # Python dependencies
├── .env                        # API keys & Notion database IDs (not committed)
│
├── src/
│   ├── main.py                 # FastAPI app, endpoints, dependency injection
│   ├── logging_config.py       # Structured JSON logging, ContextVars, stage_timer
│   ├── tracing.py              # Langfuse startup configuration
│   ├── agent/
│   │   ├── config.json         # LLM model names & temperature settings
│   │   ├── extraction.py       # Gemini-powered idea extraction agent
│   │   ├── routing.py          # Semantic router (merge vs. create logic)
│   │   └── system_prompts/     # Externalized LLM prompt files
│   │       ├── extraction_prompt.md
│   │       ├── main_prompt.md
│   │       └── merge_prompt.md
│   ├── connectors/
│   │   └── notion_connector.py # Notion API client (CRUD + status management)
│   └── db/
│       └── vector_store.py     # ChromaDB client (search + upsert)
│
├── tests/
│   ├── conftest.py             # Shared fixtures & dependency overrides
│   ├── test_main_endpoints.py  # API endpoint integration tests
│   ├── test_pipeline.py        # Pipeline orchestration tests
│   ├── test_vector_store.py    # Vector store unit tests
│   └── mock_data/              # JSON test fixtures
│       ├── mock_inputs.json
│       └── mock_outputs.json
│
├── agents_md/
│   ├── bootstrap.md            # Project overview & architecture reference
│   ├── Observability.md        # Full observability reference (logging + tracing)
│   └── GETTING_STARTED.md      # Quickstart guide
│
└── data/
    ├── mocks/                  # Cached Notion API responses for dev
    └── vector_db/              # ChromaDB persistent storage (Docker volume)
```

---

## Tech Stack

| Component | Technology |
|-----------|-----------|
| **API Framework** | [FastAPI](https://fastapi.tiangolo.com/) with Uvicorn |
| **LLM** | [Google Gemini](https://ai.google.dev/) via `langchain-google-genai` |
| **LLM Orchestration** | [LangChain](https://www.langchain.com/) (structured output, prompt templates) |
| **Vector Database** | [ChromaDB](https://www.trychroma.com/) with `gemini-embedding-001` embeddings |
| **Knowledge Base** | [Notion API](https://developers.notion.com/) via `notion-client` |
| **Containerization** | Docker & Docker Compose |
| **Observability** | [Langfuse](https://langfuse.com/) (self-hosted LLM tracing) + structured JSON logging via Python stdlib |
| **Testing** | pytest with FastAPI TestClient & unittest.mock |

---

## Getting Started

### Prerequisites

- **Docker** & **Docker Compose** (recommended)
- **Python 3.11+** (if running locally)
- A **Notion Integration** with access to two databases:
  - **Database A** (Inbox) — must have a `Status` property (status type) with values `Unprocessed`, `Processed`, and `Error`
  - **Database B** (Idea Graph) — must have properties: `Name` (title), `Summary` (rich text), `Domains` (multi-select), `Maturity score` (number), `Open questions` (rich text), `Source entries` (relation to Database A)
- A **Google AI API key** with access to Gemini models

### Environment Variables

Create a `.env` file in the project root:

```env
NOTION_API_KEY="your-notion-integration-token"
NOTION_DATABASE_A_ID="your-database-a-id"
NOTION_DATABASE_B_ID="your-database-b-id"
GOOGLE_API_KEY="your-google-ai-api-key"
```

### Running with Docker Compose

This is the recommended approach. It starts the BrainXtend API, ChromaDB, and a self-hosted Langfuse instance for LLM tracing:

```bash
# 1. Clone the repository
git clone https://github.com/SebsCubs/brainXtend.git
cd brainXtend

# 2. Create your .env file (see above)

# 3. Build and start the services
docker compose up --build -d

# 4. Services available at:
#    API         → http://localhost:8082
#    ChromaDB    → http://localhost:8000
#    Langfuse UI → http://localhost:3000 (admin@brainxtend.local / brainxtend-admin)
```

Langfuse is auto-provisioned with API keys on first boot — traces flow immediately with no manual setup.

### Running Locally (without Docker)

If you prefer to run outside Docker, you'll need a ChromaDB instance running separately:

```bash
# 1. Start ChromaDB (in a separate terminal)
docker run -d -p 8000:8000 chromadb/chroma:latest

# 2. Install dependencies
pip install -r requirements.txt

# 3. Start the API server
uvicorn src.main:app --host 0.0.0.0 --port 8080
```

---

## API Reference

### `POST /pipeline/run`

Triggers the full extraction and routing pipeline as a background task.

```bash
curl -X POST http://localhost:8082/pipeline/run
```

**Response:**
```json
{
  "status": "success",
  "message": "Pipeline execution started in the background."
}
```

### `POST /search`

Searches the vector store for a semantically similar idea.

```bash
curl -X POST http://localhost:8082/search \
  -H "Content-Type: application/json" \
  -d '{"summary": "using vector databases for memory", "threshold": 0.85}'
```

### `POST /upsert`

Manually upserts an idea into the vector store.

```bash
curl -X POST http://localhost:8082/upsert \
  -H "Content-Type: application/json" \
  -d '{
    "notion_page_id": "abc-123",
    "summary": "Vector databases enable semantic memory for AI agents",
    "metadata": {"concept_name": "Semantic Memory", "maturity_score": 3}
  }'
```

---

## Testing

The test suite uses **pytest** with mocked dependencies (no external API calls or live databases needed):

```bash
# Run all tests (using the brainxtend conda environment)
conda run -n brainxtend python -m pytest tests/ -v

# Run a specific test file
conda run -n brainxtend python -m pytest tests/test_pipeline.py -v
```

Tests are organized as:

| File | Scope |
|------|-------|
| `test_main_endpoints.py` | FastAPI endpoint integration tests |
| `test_pipeline.py` | End-to-end pipeline orchestration logic |
| `test_vector_store.py` | ChromaDB search and upsert behavior |

All external dependencies (Notion API, ChromaDB, Gemini LLM) are fully mocked via `conftest.py` fixtures and FastAPI dependency overrides.

---

## Observability

Every pipeline run is observable through two complementary layers:

| Layer | What it captures | Where to look |
|-------|-----------------|---------------|
| **Structured logging** | Pipeline orchestration: `pipeline_run_id`, `entry_id`, `stage`, `duration_ms`, `route_decision`, `similarity_score`, errors | `docker compose logs -f brainxtend-api` |
| **Langfuse tracing** | LLM internals: full prompts, responses, token usage, latency, span trees | http://localhost:3000 |

Structured logging is always active (zero external dependencies). Langfuse tracing activates when `LANGFUSE_SECRET_KEY` and `LANGFUSE_PUBLIC_KEY` are set — all instrumentation becomes a no-op when they are absent.

Every log line is a single JSON object. Use `jq` to filter:

```bash
# Logs for a specific pipeline run
docker compose logs brainxtend-api --no-log-prefix | jq 'select(.pipeline_run_id == "RUN_ID")'

# Stage durations only
docker compose logs brainxtend-api --no-log-prefix | jq 'select(.duration_ms)'
```

See `agents_md/Observability.md` for the full architecture, field reference, and maintenance rules.

---

## Configuration

LLM model selection and prompt behavior are configured in `src/agent/config.json`:

```json
{
  "extraction": {
    "model_name": "gemini-3.1-pro-preview",
    "temperature": 0.0,
    "system_prompts": {
      "extraction": "extraction_prompt.md",
      "main": "main_prompt.md"
    }
  },
  "merge": {
    "model_name": "gemini-3.1-pro-preview",
    "temperature": 0.2,
    "system_prompts": {
      "merge": "merge_prompt.md"
    }
  }
}
```

- **Extraction** uses `temperature: 0.0` for deterministic, reliable structure parsing.
- **Merge** uses `temperature: 0.2` to allow slight creativity when synthesizing summaries.
- System prompts are externalized as Markdown files in `src/agent/system_prompts/` for easy iteration.

---

## License

This project is for personal use.
