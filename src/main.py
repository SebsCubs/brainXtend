from fastapi import FastAPI, HTTPException, BackgroundTasks, Depends
import os
import logging
from pydantic import BaseModel
from typing import Dict, Any, Optional
from src.db.vector_store import IdeaVectorStore
from src.agent.extraction import NotionThoughtExtractor
from src.agent.routing import SemanticRouter
from src.connectors.notion_connector import NotionConnector

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

app = FastAPI(title="BrainXtend End-to-End Pipeline")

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


def execute_pipeline(notion_client: NotionConnector, extractor: NotionThoughtExtractor, router: SemanticRouter):
    """Background task to run the entire BrainXtend extraction and routing pipeline."""
    logger.info("Starting BrainXtend Pipeline Execution...")
    try:
        db_a_id = os.getenv("NOTION_DATABASE_A_ID")
        if not db_a_id:
            logger.error("NOTION_DATABASE_A_ID is missing from environment.")
            return

        # 1. Fetch unprocessed entries from Database A
        unprocessed_entries = notion_client.fetch_unprocessed_entries(db_a_id)
        logger.info(f"Found {len(unprocessed_entries)} entries to process.")
        
        for entry in unprocessed_entries: 
            entry_id = entry.get("id")
            logger.info(f"Processing Entry ID: {entry_id}")
            
            # 2. Extract structured ideas using the LLM Agent
            extraction_result = extractor.extract_from_entry(entry)
            
            if not extraction_result or not extraction_result.ideas:
                logger.warning(f"No ideas extracted from entry {entry_id}. Skipping routing.")
                continue
                
            # 3. Route each idea (Semantic match -> Merge, No Match -> Create)
            for idea in extraction_result.ideas:
                try:
                    router.route_idea(idea, source_entry_id=entry_id)
                except Exception as e:
                    logger.error(f"Failed to route idea '{idea.concept_name}': {e}")
            
            # 4. Mark the original entry as processed in Database A
            try:
                notion_client.mark_entry_processed(entry_id)
            except Exception as e:
                 logger.error(f"Failed to update Status to Processed for entry {entry_id}: {e}")
                 # FALLBACK: DLQ Implementation. If we can't mark it Processed, mark it as Error 
                 # so it isn't repeatedly ingested on the next cron run.
                 try:
                     notion_client.mark_entry_error(entry_id)
                 except Exception as dlq_error:
                     logger.critical(f"FATAL: Could not even mark {entry_id} as Error! {dlq_error}")

        logger.info("Pipeline Execution Completed.")

    except Exception as e:
        logger.error(f"Pipeline Execution Failed: {e}")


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
        return {"match": True, "notion_page_id": result[0], "metadata": result[1]}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/upsert")
def upsert_idea(request: UpsertRequest, vector_store: IdeaVectorStore = Depends(get_vector_store)):
    try:
        vector_store.upsert_idea(request.notion_page_id, request.summary, request.metadata)
        return {"status": "success", "id": request.notion_page_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
