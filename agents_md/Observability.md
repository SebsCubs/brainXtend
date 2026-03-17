# Observability — Tracing & Structured Logging

BrainXtend has two complementary observability layers. They serve different purposes and should be maintained together.

| Layer | Tool | What it answers | Where to look |
|-------|------|-----------------|---------------|
| **Tracing** | Langfuse (`@observe` + `CallbackHandler`) | What did the LLM see/say? How many tokens? How long did the chain take? | Langfuse UI (http://localhost:3000) |
| **Structured logging** | Python stdlib (`logging` + `contextvars`) | Which entry was being processed? What routing decision was made? Where did the pipeline fail? | Container stdout / `docker compose logs` |

Both layers are active when Langfuse env vars are set. Structured logging is always active regardless — it has zero external dependencies.

---

## Design principles

1. **Zero new dependencies.** Structured logging uses only `logging`, `contextvars`, `json`, and `time` from the Python stdlib. Langfuse is already a project dependency for tracing.
2. **Implicit context threading.** `pipeline_run_id`, `entry_id`, and `stage` are stored in `ContextVar`s and injected into every log record by a `logging.Filter`. No function signatures were changed to thread context — any `logger.info(...)` anywhere in the call stack automatically picks up the current context.
3. **One JSON object per log line.** Every log line is machine-parseable. Empty context fields are stripped so non-pipeline logs (startup, health checks) stay clean.
4. **Structured extras over string interpolation.** Domain-specific fields (`similarity_score`, `route_decision`, `model_name`, `token_count`, `error`) are passed via `extra={}` kwargs, not baked into message strings. This makes them filterable and queryable.
5. **Langfuse for depth, logging for breadth.** Langfuse captures the full prompt/response payload for each LLM call. Structured logging captures the orchestration story: which Notion entry, which pipeline stage, how long, what decision, and whether it failed.

---

## Part 1 — Structured Logging

### Architecture

```
src/logging_config.py           (single module, ~100 lines)
├── ContextVars                 pipeline_run_id, entry_id, stage
├── ContextInjectingFilter      reads ContextVars → attaches to every LogRecord
├── JSONFormatter               serializes LogRecord → one-line JSON on stdout
├── stage_timer                 context manager: sets stage, measures duration_ms
└── configure_logging()         one-time setup called at app startup
```

### How context flows through a pipeline run

1. `POST /pipeline/run` triggers `execute_pipeline` as a background task.
2. `execute_pipeline` generates a `pipeline_run_id` (UUID hex) and sets it via `pipeline_run_id_var.set(run_id)`.
3. For each Notion entry, `current_entry_id_var.set(entry_id)` is called.
4. Each stage is wrapped in `with stage_timer("fetch"|"extract"|"route"|"mark_processed"):` which sets `current_stage_var`, measures wall-clock time, and logs `duration_ms` on exit.
5. `ContextInjectingFilter` reads these three `ContextVar`s and attaches them as attributes on every `LogRecord` emitted from any module in the call stack.
6. `JSONFormatter` serializes the record into a flat JSON object and writes it to stdout.

### Log fields

| Field | Source | Always present |
|-------|--------|:--------------:|
| `ts` | `LogRecord.created` formatted as ISO 8601 UTC | Yes |
| `level` | `LogRecord.levelname` | Yes |
| `logger` | `LogRecord.name` | Yes |
| `msg` | `LogRecord.getMessage()` | Yes |
| `pipeline_run_id` | `ContextVar` — set once per `/pipeline/run` | During pipeline |
| `entry_id` | `ContextVar` — set per Notion entry in the loop | During pipeline |
| `stage` | `ContextVar` — set by `stage_timer` context manager | During pipeline |
| `duration_ms` | `stage_timer` on exit | Stage-complete lines |
| `model_name` | `extra={}` on LLM call log lines | LLM calls |
| `token_count` | `extra={}` — best-effort from callback/response metadata | LLM calls |
| `similarity_score` | `extra={}` from `vector_store.search_similar_idea()` | Vector search |
| `route_decision` | `extra={}` — `"merge"` or `"create"` | Routing |
| `error` | `extra={}` — `{"type": "...", "detail": "..."}` | Error lines |

### Example log output

```json
{"ts":"2026-03-16T14:22:01.100Z","level":"INFO","logger":"src.main","pipeline_run_id":"a1b2c3d4e5","entry_id":"abc-123","stage":"extract","msg":"Processing entry"}
{"ts":"2026-03-16T14:22:01.950Z","level":"INFO","logger":"src.agent.extraction","pipeline_run_id":"a1b2c3d4e5","entry_id":"abc-123","stage":"extract","msg":"Successfully extracted 2 idea(s)","model_name":"gemini-2.5-flash-lite","token_count":340}
{"ts":"2026-03-16T14:22:01.951Z","level":"INFO","logger":"brainxtend.stage","pipeline_run_id":"a1b2c3d4e5","entry_id":"abc-123","stage":"extract","msg":"Stage completed: extract","duration_ms":851.2}
{"ts":"2026-03-16T14:22:02.300Z","level":"INFO","logger":"src.agent.routing","pipeline_run_id":"a1b2c3d4e5","entry_id":"abc-123","stage":"route","msg":"Route decision: MERGE with page def-456","similarity_score":0.91,"route_decision":"merge"}
```

### Where logging is configured

| File | What happens |
|------|-------------|
| `src/logging_config.py` | Defines `configure_logging()`, the `JSONFormatter`, the `ContextInjectingFilter`, the three `ContextVar`s, and `stage_timer`. This is the single source of truth for log format and context injection. |
| `src/main.py` | Calls `configure_logging()` at module level (replaces all previous `logging.basicConfig()` calls). Sets `pipeline_run_id_var` and `current_entry_id_var` in `execute_pipeline`. Wraps stages with `stage_timer`. |
| `src/agent/extraction.py` | Logs `model_name` and `token_count` via `extra={}` on extraction results. |
| `src/agent/routing.py` | Logs `similarity_score`, `route_decision`, and `model_name` via `extra={}`. |
| `src/db/vector_store.py` | Logs `similarity_score` via `extra={}` on search results. Returns similarity as a third element in the search result tuple. |
| `src/connectors/notion_connector.py` | Uses `logger = logging.getLogger(__name__)` only — no local `basicConfig`. |

### Maintenance rules

- **Never call `logging.basicConfig()` in any module.** All configuration lives in `configure_logging()` inside `src/logging_config.py`. Individual modules only need `logger = logging.getLogger(__name__)`.
- **Always use `extra={}` for structured fields.** Do not embed field values in message strings alone. The `JSONFormatter` picks up any key listed in `_EXTRA_KEYS` from the `extra` dict.
- **To add a new structured field**: add the key name to `_EXTRA_KEYS` in `src/logging_config.py`, then pass it via `extra={"new_field": value}` at the call site.
- **To add a new stage**: wrap the block in `with stage_timer("stage_name"):` in the orchestration code (`src/main.py`). The stage name, duration, and context vars flow automatically.
- **To add a new `ContextVar`**: define it in `src/logging_config.py`, read it in `ContextInjectingFilter.filter()`, add the key to the `JSONFormatter` output dict, and set it at the appropriate orchestration point.

---

## Part 2 — Langfuse Tracing

### What is Langfuse?

Langfuse is an open-source LLM observability platform. It captures **traces** — structured records of everything that happens during a pipeline run: LLM prompts and responses, token counts, latency, function inputs/outputs, and errors. These traces are viewable in a web UI where you can debug individual runs, compare performance over time, and evaluate output quality.

BrainXtend uses Langfuse instead of a commercial alternative (like LangSmith) so the entire observability stack can be self-hosted alongside the application with no external dependencies or usage limits.

### What is being traced

Every `POST /pipeline/run` execution produces a single trace tree. The tree captures the full journey of each Notion entry through the pipeline:

```
brainxtend_pipeline
├── extract_from_entry
│   └── extraction_chain
│       └── ChatGoogleGenerativeAI  (auto: prompt, response, tokens, latency)
├── route_idea
│   ├── vector_search
│   └── merge_idea
│   │   ├── ChatGoogleGenerativeAI  (auto: merge prompt, response, tokens)
│   │   └── vector_upsert
│   └── create_idea
│       └── vector_upsert
└── ...  (repeats for each entry)
```

There are **two instrumentation layers**:

| Layer | Mechanism | What it captures |
|-------|-----------|------------------|
| **Custom spans** | `@observe()` decorator from `langfuse` | Function name, inputs, outputs, timing, errors for pipeline orchestration (routing, vector ops, etc.) |
| **LLM calls** | `CallbackHandler` from `langfuse.langchain` passed to `chain.invoke()` | Prompt text, model name, temperature, full response, token usage (input/output), latency |

### Instrumented functions

| File | Function | Span name |
|------|----------|-----------|
| `src/main.py` | `execute_pipeline` | `brainxtend_pipeline` |
| `src/agent/extraction.py` | `extract_from_entry` | `extract_from_entry` |
| `src/agent/extraction.py` | `extract` | `extraction_chain` |
| `src/agent/routing.py` | `route_idea` | `route_idea` |
| `src/agent/routing.py` | `_execute_merge` | `merge_idea` |
| `src/agent/routing.py` | `_execute_create` | `create_idea` |
| `src/db/vector_store.py` | `search_similar_idea` | `vector_search` |
| `src/db/vector_store.py` | `upsert_idea` | `vector_upsert` |

### How it works in code

#### 1. Startup (`src/tracing.py`)

Called once at app startup from `src/main.py`. Checks for the Langfuse environment variables and logs the tracing status. Does not crash if they are absent.

#### 2. `@observe()` decorator

Imported from `langfuse` and placed on pipeline functions. Automatically captures:

- Function arguments as trace **inputs**
- Return value as trace **output**
- Execution duration
- Exceptions (recorded as errors on the span)

When Langfuse env vars are not set, the decorator is a **no-op** — zero performance overhead.

#### 3. `CallbackHandler` for LangChain

Created inside `@observe()`-decorated functions and passed to `chain.invoke()`:

```python
langfuse_handler = LangfuseCallbackHandler()
result = self.chain.invoke(
    {"raw_text": raw_text},
    config={"callbacks": [langfuse_handler]}
)
```

The handler automatically nests under the parent `@observe` span and captures all LangChain-level details (model, prompt, tokens, response).

#### 4. Flush at pipeline end

Since the pipeline runs as a FastAPI background task, `get_client().flush()` is called in a `finally` block at the end of `execute_pipeline` to ensure all buffered trace data is sent before the task exits.

### Configuration

#### Environment variables (BrainXtend API)

| Variable | Required | Description |
|----------|----------|-------------|
| `LANGFUSE_SECRET_KEY` | Yes (to enable) | API secret key for the Langfuse project |
| `LANGFUSE_PUBLIC_KEY` | Yes (to enable) | API public key for the Langfuse project |
| `LANGFUSE_BASE_URL` | No | Langfuse server URL. Defaults to `https://cloud.langfuse.com`. Set to `http://langfuse-web:3000` for the self-hosted Docker setup. |

When **both** keys are set, tracing is active. When either is missing, all tracing code is inert.

#### Docker Compose (self-hosted)

The `docker-compose.yml` runs the full Langfuse v3 stack:

| Service | Image | Purpose | Host port |
|---------|-------|---------|-----------|
| `langfuse-web` | `langfuse/langfuse:3` | Web UI + trace ingest API | **3000** |
| `langfuse-worker` | `langfuse/langfuse-worker:3` | Background trace processing | — |
| `langfuse-postgres` | `postgres:17` | Langfuse metadata & config | 127.0.0.1:5432 |
| `langfuse-clickhouse` | `clickhouse-server` | High-volume trace analytics | 127.0.0.1:8123 |
| `langfuse-redis` | `redis:7` | Queue and caching layer | 127.0.0.1:6379 |
| `langfuse-minio` | `chainguard/minio` | S3-compatible blob storage | 9090 |

#### Auto-provisioning

On first boot, `langfuse-web` automatically creates:

| What | Value |
|------|-------|
| Organization | `BrainXtend` |
| Project | `BrainXtend Pipeline` |
| Public key | `pk-lf-brainxtend-dev` |
| Secret key | `sk-lf-brainxtend-dev` |
| Admin email | `admin@brainxtend.local` |
| Admin password | `brainxtend-admin` |

The `brainxtend-api` service is pre-configured with the same keys, so traces flow immediately after `docker compose up` — no manual UI setup needed.

**Important:** Headless init only runs when the Langfuse database is **empty** (no existing organization or user). It creates the org, project, user, and API keys **only if they don't already exist**. If you previously opened the Langfuse UI and created a user or org manually, init will not create the pre-configured project/keys. Use one of the following:

- **Clean install (recommended for first-time):** Remove Langfuse data so init can run, then start fresh:
  ```bash
  docker compose down -v
  docker compose up -d
  ```
  Wait 2–3 minutes (Langfuse migrations + 60s API delay), then open http://localhost:3000 and log in with **admin@brainxtend.local** / **brainxtend-admin**. You should see the **BrainXtend** org, **BrainXtend Pipeline** project, and API keys in Project Settings → API Keys.

- **Keep existing Langfuse data:** Create a project in the UI, then go to Project Settings → API Keys and create a key pair. Copy the public and secret keys into `docker-compose.yml` (under `brainxtend-api` → `environment`: `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY`) or into your `.env`, then restart the API.

#### Data volumes

| Volume | Stores |
|--------|--------|
| `langfuse_postgres_data` | Project config, users, API keys |
| `langfuse_clickhouse_data` | All trace/span/generation data |
| `langfuse_clickhouse_logs` | ClickHouse server logs |
| `langfuse_minio_data` | Uploaded media and event blobs |
| `langfuse_redis_data` | Redis persistence (queue state) |

These are Docker named volumes. Data survives `docker compose down` but is destroyed by `docker compose down -v`.

---

## Day-to-day operations

### Starting the stack

```bash
docker compose up --build -d
```

Wait 2-3 minutes for Langfuse to run its database migrations, then open http://localhost:3000.

### Viewing traces

1. Open http://localhost:3000 and log in (`admin@brainxtend.local` / `brainxtend-admin`).
2. Navigate to **Traces** in the left sidebar.
3. Each pipeline run appears as a row. Click to expand the full span tree.
4. Click any LLM generation span to see prompt, response, token counts, and latency.

### Viewing structured logs

```bash
# All BrainXtend API logs (JSON, one object per line)
docker compose logs -f brainxtend-api

# Filter to a specific pipeline run (requires jq)
docker compose logs brainxtend-api --no-log-prefix | jq -r 'select(.pipeline_run_id == "TARGET_RUN_ID")'

# Show only stage-completion lines with timing
docker compose logs brainxtend-api --no-log-prefix | jq -r 'select(.duration_ms)'

# Show only errors
docker compose logs brainxtend-api --no-log-prefix | jq -r 'select(.level == "ERROR")'
```

### Triggering a pipeline run

```bash
curl -X POST http://localhost:8082/pipeline/run
```

After the pipeline completes (check with `docker compose logs -f brainxtend-api`), the trace will appear in the Langfuse UI within a few seconds.

### Checking Langfuse health

```bash
# Web UI responding
curl -s http://localhost:3000/api/public/health | python -m json.tool

# All containers running
docker compose ps
```

### Viewing Langfuse infrastructure logs

```bash
# Langfuse web server
docker compose logs -f langfuse-web

# Langfuse background worker
docker compose logs -f langfuse-worker

# All Langfuse infra
docker compose logs -f langfuse-postgres langfuse-clickhouse langfuse-redis langfuse-minio
```

### Upgrading Langfuse

```bash
docker compose down
docker compose up --pull always -d
```

This pulls the latest `langfuse:3` and `langfuse-worker:3` images. Database migrations run automatically on startup. Named volumes preserve all existing trace data.

Check the [Langfuse upgrade guide](https://langfuse.com/self-hosting/upgrade) before major version bumps.

### Resetting Langfuse data

To wipe all trace data and start fresh (keeps the auto-provisioned project):

```bash
docker compose down -v
docker compose up --build -d
```

This destroys all named volumes (Postgres, ClickHouse, Redis, MinIO).

### Backup

For production use, back up the named volumes — especially `langfuse_postgres_data` (project config and API keys) and `langfuse_clickhouse_data` (trace data). A simple approach:

```bash
# Stop Langfuse services (data volumes persist)
docker compose stop langfuse-postgres langfuse-clickhouse

# Copy volumes to a backup location
docker run --rm -v langfuse_postgres_data:/data -v $(pwd)/backup:/backup \
  alpine tar czf /backup/postgres_backup.tar.gz -C /data .

docker run --rm -v langfuse_clickhouse_data:/data -v $(pwd)/backup:/backup \
  alpine tar czf /backup/clickhouse_backup.tar.gz -C /data .

# Restart
docker compose start langfuse-postgres langfuse-clickhouse
```

---

## Disabling observability

| What to disable | How |
|-----------------|-----|
| Langfuse tracing only | Omit `LANGFUSE_SECRET_KEY` and `LANGFUSE_PUBLIC_KEY` from the environment. All `@observe()` decorators and `CallbackHandler` instances become no-ops. No code changes required. |
| Structured logging | Not recommended. Logging is always active and has no external dependencies. To switch back to plain text, replace `JSONFormatter` with a standard `logging.Formatter` in `configure_logging()`. |

## Security considerations for production

The `docker-compose.yml` uses placeholder secrets suitable for local development. Before deploying beyond localhost, replace:

| Secret | Location | How to generate |
|--------|----------|-----------------|
| `ENCRYPTION_KEY` | `langfuse-web` / `langfuse-worker` env | `openssl rand -hex 32` |
| `SALT` | `langfuse-web` / `langfuse-worker` env | Any long random string |
| `NEXTAUTH_SECRET` | `langfuse-web` env | `openssl rand -hex 32` |
| `POSTGRES_PASSWORD` | `langfuse-postgres` env + `DATABASE_URL` | Strong random password |
| `CLICKHOUSE_PASSWORD` | `langfuse-clickhouse` env + worker/web env | Strong random password |
| `REDIS_AUTH` | `langfuse-redis` command + worker/web env | Strong random password |
| `MINIO_ROOT_PASSWORD` | `langfuse-minio` env + S3 env vars | Strong random password |
| `LANGFUSE_INIT_USER_PASSWORD` | `langfuse-web` env | Strong password for admin user |
| `LANGFUSE_INIT_PROJECT_SECRET_KEY` | `langfuse-web` env + `brainxtend-api` env | `openssl rand -hex 32` |

Infrastructure ports (`langfuse-postgres`, `langfuse-clickhouse`, `langfuse-redis`) are bound to `127.0.0.1` and are not accessible from outside the host. Only `langfuse-web` (port 3000) and `langfuse-minio` (port 9090) are exposed externally.
