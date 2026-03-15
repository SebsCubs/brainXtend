# Getting Started with BrainXtend Microservice

The BrainXtend microservice is designed to run asynchronously in the background. It polls your "Database A" (Journal/Inbox) in Notion, synthesizes thoughts into concepts via LLMs, and maps them to "Database B" (Idea Graph) using a vector database for semantic similarity.

## 🚀 1. Starting the Service

To run the BrainXtend pipeline and the ChromaDB vector database locally, ensure you have Docker and Docker Compose installed.

1. Navigate to the repository root where `docker-compose.yml` is located:

2. Build and start the containers in detached mode:
   ```bash
   docker-compose up --build -d
   ```

## 🎮 2. Interacting with the Application

The FastAPI application powers our microservice and provides interactive documentation. Once the containers are running, the API is available locally at `http://localhost:8082`.

### Triggering the End-to-End Pipeline
Because the processing can take time (calling both LLMs and the Notion API across multiple entries), the main route is designed as a background task. 

You execute the pipeline by sending a `POST` request to the `/pipeline/run` endpoint:

```bash
curl -X POST http://localhost:8082/pipeline/run
```

**Expected Response**:
```json
{
  "status": "success",
  "message": "Pipeline execution started in the background."
}
```

This immediately returns a success message to the client while the server kicks off the heavy lifting: extracting blocks from Notion Database A, embedding them via Google Gemini, comparing vectors via ChromaDB, and updating Database B.

### Interactive API Docs (Swagger UI)
You can visually trigger the pipeline and view the legacy search/upsert routes by opening your browser to:
[http://localhost:8082/docs](http://localhost:8082/docs)

## 📊 3. Monitoring

Because `POST /pipeline/run` operates asynchronously, you cannot monitor its real-time progress through standard HTTP responses. Instead, you need to monitor the Docker container logs.

### Viewing Real-time Logs
To watch the progress of the `execute_pipeline` background task as it groups, scores, and updates your Notion pages, use the `docker-compose logs` command.

1. Tail the logs for the BrainXtend API container specifically:
   ```bash
   docker-compose logs -f brainxtend-api
   ```

**What to look for in the logs:**
*   `Found X entries to process.`
*   `Extracting ideas from text...`
*   `Executing MERGE for Idea: [Concept Name]`
*   `Executing CREATE for Idea: [Concept Name]`
*   `Marking Database A entry '[ID]' as Processed...`
*   `Pipeline Execution Completed.`

### Checking Database Health
If you need to verify that ChromaDB is running happily:
```bash
docker-compose logs -f chroma-db
```

## 🧹 4. Stopping the Service
When you are done testing, run:
```bash
docker-compose down
```
*Note: Because we mapped a local volume (`./data/vector_db`), **all your ChromaDB embeddings and the persistent index are saved safely to your disk** even when the containers are destroyed. The next time you run `docker-compose up -d`, ChromaDB will load your exact state instantly.*

## 🧪 5. Running Tests
To run the automated test suite locally and verify code coverage, use the included `pytest` configuration. Make sure you are using the `brainxtend` conda environment:

```bash
python -m pytest tests/ -v --cov=src
```
