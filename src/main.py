from fastapi import FastAPI, HTTPException, BackgroundTasks, Depends
import os
import logging
from uuid import uuid4
from pydantic import BaseModel
from typing import Dict, Any, Optional
from langfuse import observe, get_client
from src.db.vector_store import IdeaVectorStore
from src.agent.extraction import NotionThoughtExtractor
from src.agent.routing import SemanticRouter
from src.connectors.notion_connector import NotionConnector
from src.tracing import configure_tracing
from src.logging_config import (
    configure_logging, pipeline_run_id_var, current_entry_id_var, stage_timer,
)

configure_logging()
logger = logging.getLogger(__name__)

app = FastAPI(title="BrainXtend End-to-End Pipeline")

configure_tracing()

# ==========================================
# FastAPI Dependency Injection
# ==========================================
def get_notion_connector() -> NotionConnector:
    return NotionConnector()

def get_thought_extractor() -> NotionThoughtExtractor:
    return NotionThoughtExtractor()

def get_semantic_router() -> SemanticRouter:
    return SemanticRouter()

def get_vector_store() -> IdeaVectorStore:
    return IdeaVectorStore()


@observe(name="brainxtend_pipeline")
def execute_pipeline(notion_client: NotionConnector, extractor: NotionThoughtExtractor, router: SemanticRouter):
    """Background task to run the entire BrainXtend extraction and routing pipeline."""
    run_id = uuid4().hex
    pipeline_run_id_var.set(run_id)
    logger.info("Starting BrainXtend Pipeline Execution")

    try:
        db_a_id = os.getenv("NOTION_DATABASE_A_ID")
        if not db_a_id:
            logger.error("NOTION_DATABASE_A_ID is missing from environment")
            return

        with stage_timer("fetch"):
            unprocessed_entries = notion_client.fetch_unprocessed_entries(db_a_id)

        logger.info("Found %d entries to process", len(unprocessed_entries))

        for entry in unprocessed_entries:
            entry_id = entry.get("id")
            current_entry_id_var.set(entry_id or "")
            logger.info("Processing entry")

            with stage_timer("extract"):
                extraction_result = extractor.extract_from_entry(entry)

            if not extraction_result or not extraction_result.ideas:
                logger.warning("No ideas extracted from entry — skipping routing")
                continue

            for idea in extraction_result.ideas:
                try:
                    with stage_timer("route"):
                        router.route_idea(idea, source_entry_id=entry_id)
                except Exception as e:
                    logger.error(
                        "Failed to route idea '%s'", idea.concept_name,
                        extra={"error": {"type": type(e).__name__, "detail": str(e)}},
                    )

            with stage_timer("mark_processed"):
                try:
                    notion_client.mark_entry_processed(entry_id)
                except Exception as e:
                    logger.error(
                        "Failed to mark entry as Processed",
                        extra={"error": {"type": type(e).__name__, "detail": str(e)}},
                    )
                    try:
                        notion_client.mark_entry_error(entry_id)
                    except Exception as dlq_error:
                        logger.critical(
                            "FATAL: Could not mark entry as Error either",
                            extra={"error": {"type": type(dlq_error).__name__, "detail": str(dlq_error)}},
                        )

        logger.info("Pipeline Execution Completed")

    except Exception as e:
        logger.error(
            "Pipeline Execution Failed",
            extra={"error": {"type": type(e).__name__, "detail": str(e)}},
        )
    finally:
        try:
            get_client().flush()
        except Exception:
            pass


@app.post("/pipeline/run")
def run_pipeline(
    background_tasks: BackgroundTasks,
    notion_client: NotionConnector = Depends(get_notion_connector),
    extractor: NotionThoughtExtractor = Depends(get_thought_extractor),
    router: SemanticRouter = Depends(get_semantic_router)
):
    """
    Triggers the end-to-end pipeline asynchronously.
    """
    background_tasks.add_task(execute_pipeline, notion_client, extractor, router)
    return {"status": "success", "message": "Pipeline execution started in the background."}

# ==========================================
# Legacy utility endpoints (optional)
# ==========================================
class IdeaContent(BaseModel):
    summary: str
    threshold: Optional[float] = 0.85

class UpsertRequest(BaseModel):
    notion_page_id: str
    summary: str
    metadata: Dict[str, Any]

@app.post("/search")
def search_idea(request: IdeaContent, vector_store: IdeaVectorStore = Depends(get_vector_store)):
    try:
        result = vector_store.search_similar_idea(request.summary, request.threshold)
        if not result:
            return {"match": False}
        page_id, metadata, similarity = result
        return {"match": True, "notion_page_id": page_id, "metadata": metadata, "similarity_score": similarity}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/upsert")
def upsert_idea(request: UpsertRequest, vector_store: IdeaVectorStore = Depends(get_vector_store)):
    try:
        vector_store.upsert_idea(request.notion_page_id, request.summary, request.metadata)
        return {"status": "success", "id": request.notion_page_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
