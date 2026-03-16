# Getting Started with BrainXtend Microservice

The BrainXtend microservice runs asynchronously in the background. It polls "Database A" (Journal/Inbox) in Notion, synthesizes thoughts into concepts via LLMs, and maps them to "Database B" (Idea Graph) using a vector database for semantic similarity.

Every pipeline run is fully observable through two layers: structured JSON logs on stdout and Langfuse traces in a web UI. See `agents_md/Observability.md` for the full reference.

## 1. Starting the Service

Ensure Docker and Docker Compose are installed. Navigate to the repository root where `docker-compose.yml` is located and start the full stack:

```bash
docker compose up --build -d
```

This brings up three main services and the Langfuse observability platform:

| Service | URL | Purpose |
|---------|-----|---------|
| `brainxtend-api` | http://localhost:8082 | FastAPI pipeline API |
| `chroma-db` | http://localhost:8000 | ChromaDB vector database |
| `langfuse-web` | http://localhost:3000 | Langfuse trace UI |

Langfuse runs database migrations on first boot — wait 2-3 minutes before opening the UI.

## 2. Interacting with the Application

The FastAPI application provides interactive documentation. Once the containers are running, the API is available at http://localhost:8082.

### Triggering the Pipeline

Processing can take time (LLM calls + Notion API across multiple entries), so the main route runs as a background task:

```bash
curl -X POST http://localhost:8082/pipeline/run
```

**Expected response:**

```json
{
  "status": "success",
  "message": "Pipeline execution started in the background."
}
```

This returns immediately. The server kicks off the work in the background: fetching blocks from Notion Database A, extracting ideas via Google Gemini, comparing vectors via ChromaDB, and updating Database B.

### Interactive API Docs (Swagger UI)

You can visually trigger the pipeline and test the search/upsert utility routes at:
http://localhost:8082/docs

## 3. Monitoring a Pipeline Run

Because `POST /pipeline/run` operates asynchronously, you monitor progress through container logs and the Langfuse trace UI.

### Structured JSON Logs

Every log line from the BrainXtend API is a single JSON object on stdout. Each line automatically includes a `pipeline_run_id` (UUID generated per run), the `entry_id` being processed, and the current `stage`.

Tail the logs in real time:

```bash
docker compose logs -f brainxtend-api
```

**Key fields to look for:**

| Field | Meaning |
|-------|---------|
| `pipeline_run_id` | Correlates every log line for one pipeline execution |
| `entry_id` | The Notion page currently being processed |
| `stage` | Pipeline phase: `fetch`, `extract`, `route`, `mark_processed` |
| `duration_ms` | Wall-clock time spent in a stage (on stage-completion lines) |
| `model_name` | Which LLM model was called |
| `token_count` | Tokens consumed by an LLM call |
| `similarity_score` | Cosine similarity from the ChromaDB vector search |
| `route_decision` | `"merge"` or `"create"` |
| `error` | Structured error info (`{"type": "...", "detail": "..."}`) |

### Filtering Logs with jq

Install `jq` to slice through JSON logs:

```bash
# All logs for a specific pipeline run
docker compose logs brainxtend-api --no-log-prefix \
  | jq 'select(.pipeline_run_id == "TARGET_RUN_ID")'

# Stage durations only
docker compose logs brainxtend-api --no-log-prefix \
  | jq 'select(.duration_ms)'

# Errors only
docker compose logs brainxtend-api --no-log-prefix \
  | jq 'select(.level == "ERROR")'

# Routing decisions
docker compose logs brainxtend-api --no-log-prefix \
  | jq 'select(.route_decision)'
```

### Example Log Sequence

A healthy pipeline run produces lines like these (abbreviated):

```json
{"ts":"...","level":"INFO","pipeline_run_id":"a1b2c3","msg":"Starting BrainXtend Pipeline Execution"}
{"ts":"...","level":"INFO","pipeline_run_id":"a1b2c3","stage":"fetch","msg":"Stage completed: fetch","duration_ms":1204.3}
{"ts":"...","level":"INFO","pipeline_run_id":"a1b2c3","entry_id":"abc-123","stage":"extract","msg":"Successfully extracted 2 idea(s)","model_name":"gemini-2.5-flash-lite","token_count":340}
{"ts":"...","level":"INFO","pipeline_run_id":"a1b2c3","entry_id":"abc-123","stage":"route","msg":"Route decision: MERGE with page def-456","similarity_score":0.91,"route_decision":"merge"}
{"ts":"...","level":"INFO","pipeline_run_id":"a1b2c3","entry_id":"abc-123","stage":"mark_processed","msg":"Stage completed: mark_processed","duration_ms":312.1}
{"ts":"...","level":"INFO","pipeline_run_id":"a1b2c3","msg":"Pipeline Execution Completed"}
```

### Langfuse Trace UI

For deeper LLM debugging (full prompts, responses, token breakdowns), open the Langfuse UI:

1. Go to http://localhost:3000 and log in (`admin@brainxtend.local` / `brainxtend-admin`).
2. Navigate to **Traces** in the left sidebar.
3. Each pipeline run appears as a row. Click to expand the span tree.
4. Click any LLM generation span to inspect the prompt, response, token usage, and latency.

### Checking Service Health

```bash
# All containers running
docker compose ps

# ChromaDB responding
curl -s http://localhost:8000/api/v1/heartbeat

# Langfuse responding
curl -s http://localhost:3000/api/public/health | python -m json.tool
```

## 4. Stopping the Service

```bash
docker compose down
```

ChromaDB embeddings are persisted to `./data/vector_db` via a local volume mount — they survive container restarts. Langfuse data is stored in Docker named volumes and also survives `docker compose down`. To wipe everything and start fresh, use `docker compose down -v`.

## 5. Running Tests

Run the automated test suite using the `brainxtend` conda environment:

```bash
conda run -n brainxtend python -m pytest tests/ -v --cov=src
```

## 6. Further Reading

| Document | What it covers |
|----------|---------------|
| `agents_md/Observability.md` | Full reference for both observability layers: structured logging architecture, Langfuse tracing instrumentation, configuration, maintenance rules, and day-to-day operations |
| `agents_md/bootstrap.md` | Project overview, Notion database schema, system architecture, and development practices |
