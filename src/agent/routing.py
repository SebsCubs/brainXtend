# src/agent/routing.py
import json
import logging
from typing import Dict, Any

import os
from datetime import datetime
from pathlib import Path
from dotenv import load_dotenv

from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.prompts import ChatPromptTemplate
from langfuse import observe
from langfuse.langchain import CallbackHandler as LangfuseCallbackHandler
from src.agent.extraction import Idea
from src.connectors.notion_connector import NotionConnector
from src.db.vector_store import IdeaVectorStore
import time

logger = logging.getLogger(__name__)

class SemanticRouter:
    """
    Routes extracted ideas to either a Merge (Update) or Create operation
    based on vector similarity.
    """
    def __init__(self):
        load_dotenv()
        self.vector_store = IdeaVectorStore()
        self.notion_client = NotionConnector()
        
        self.db_b_id = os.getenv("NOTION_DATABASE_B_ID")
        if not self.db_b_id:
            logger.error("NOTION_DATABASE_B_ID environment variable is missing.")
            raise ValueError("Missing Notion Database B ID in .env")

        # LLM for synthesizing summaries during a Merge operation
        google_api_key = os.getenv("GOOGLE_API_KEY")
        if not google_api_key:
            raise ValueError("GOOGLE_API_KEY missing for routing LLM.")

        # Load configuration from config.json
        config_file = Path(__file__).resolve().parent / "config.json"
        try:
            with open(config_file, "r", encoding="utf-8") as f:
                raw_config = json.load(f)
        except Exception as e:
            logger.error(f"Failed to load config from {config_file}: {e}")
            raw_config = {}

        merge_config = raw_config.get("merge", {})
        merge_model = str(merge_config.get("model_name", "gemini-2.5-flash-lite"))
        merge_temp_val = merge_config.get("temperature", 0.2)
        merge_temperature = float(merge_temp_val) if isinstance(merge_temp_val, (int, float, str)) else 0.2
        merge_prompts_config = merge_config.get("system_prompts", {})
        merge_prompt_file = str(merge_prompts_config.get("merge", "merge_prompt.md"))

        self.merge_model_name = merge_model
        self.merge_llm = ChatGoogleGenerativeAI(
            model=merge_model, 
            temperature=merge_temperature
        )

        # Load merge system prompt from external file
        prompt_dir = Path(__file__).resolve().parent / "system_prompts"
        merge_prompt_path = prompt_dir / merge_prompt_file
        try:
            with open(merge_prompt_path, "r", encoding="utf-8") as f:
                merge_system_prompt = f.read().strip()
        except FileNotFoundError:
            logger.warning(f"Merge prompt file not found at {merge_prompt_path}. Using default.")
            merge_system_prompt = "You are an assistant that synthesizes two summaries of related ideas into one extremely concise, comprehensive summary (max 3 sentences)."
        
        self.merge_prompt = ChatPromptTemplate.from_messages([
            ("system", merge_system_prompt),
            ("human", "Old Summary:\n{old_summary}\n\nNew Idea Summary:\n{new_summary}\n\nSynthesized Summary:")
        ])
        self.merge_chain = self.merge_prompt | self.merge_llm

    @observe(name="route_idea")
    def route_idea(self, new_idea, source_entry_id: str) -> str: # new_idea is of type Idea (from extraction.py)
        """
        Executes the core routing logic for a single extracted idea.
        """
        logger.info("Routing idea: '%s'", new_idea.concept_name)

        match = self.vector_store.search_similar_idea(
            concept_summary=new_idea.brief_summary,
            threshold=0.85,
        )

        if match:
            existing_page_id, existing_metadata, similarity = match
            logger.info(
                "Route decision: MERGE with page %s", existing_page_id,
                extra={"similarity_score": similarity, "route_decision": "merge"},
            )
            return self._execute_merge(new_idea, existing_page_id, existing_metadata, source_entry_id)
        else:
            logger.info(
                "Route decision: CREATE NEW",
                extra={"route_decision": "create"},
            )
            return self._execute_create(new_idea, source_entry_id)

    def _retry_notion_operation(self, func, *args, **kwargs) -> Any:
        """
        Executes a Notion API call with a 3-attempt exponential backoff retry mechanism.
        If all 3 attempts fail, it raises an exception which aborts the Vector DB update
        (enforcing the Two-Phase Commit contract).
        """
        max_retries = 3
        for attempt in range(1, max_retries + 1):
            try:
                return func(*args, **kwargs)
            except Exception as e:
                if attempt == max_retries:
                    logger.error(f"Notion operation failed after {max_retries} attempts. Aborting.")
                    raise e
                sleep_time = 2 ** attempt
                logger.warning(f"Notion API error: {e}. Retrying {attempt}/{max_retries} in {sleep_time}s...")
                time.sleep(sleep_time)

    @observe(name="merge_idea")
    def _execute_merge(self, new_idea, existing_page_id: str, existing_metadata: Dict[str, Any], source_entry_id: str) -> str:
        """Handles updating an existing concept."""
        logger.info(f"Executing MERGE for Idea: {new_idea.concept_name}")
        
        # 1. Fetch the existing Summary and Tags from Notion using existing_page_id.
        existing_props = self.notion_client.get_page_properties(existing_page_id)
        
        # Extract old summary from rich text block
        old_summary_blocks = existing_props.get("Summary", {}).get("rich_text", [])
        old_summary = "".join([b.get("plain_text", "") for b in old_summary_blocks]) if old_summary_blocks else ""
        
        # Extract old open questions
        old_questions_blocks = existing_props.get("Open questions", {}).get("rich_text", [])
        old_questions = "".join([b.get("plain_text", "") for b in old_questions_blocks]) if old_questions_blocks else ""
        
        # Extract old source entries relation
        existing_relations = existing_props.get("Source entries", {}).get("relation", [])
        if not any(rel.get("id") == source_entry_id for rel in existing_relations):
            existing_relations.append({"id": source_entry_id})
        
        logger.info(
            "Synthesizing combined summary via LLM",
            extra={"model_name": self.merge_model_name},
        )
        try:
            langfuse_handler = LangfuseCallbackHandler()
            llm_response = self.merge_chain.invoke(
                {"old_summary": old_summary, "new_summary": new_idea.brief_summary},
                config={"callbacks": [langfuse_handler]}
            )
            combined_summary = llm_response.content.strip()

            token_count = None
            if hasattr(llm_response, "usage_metadata") and llm_response.usage_metadata:
                token_count = llm_response.usage_metadata.get("total_tokens")

            logger.info(
                "LLM merge synthesis complete",
                extra={"model_name": self.merge_model_name, "token_count": token_count},
            )
        except Exception as e:
            logger.error(
                "LLM Merge Failed — falling back to concatenation",
                extra={
                    "model_name": self.merge_model_name,
                    "error": {"type": type(e).__name__, "detail": str(e)},
                },
            )
            combined_summary = f"{old_summary}\n\n{new_idea.brief_summary}"
            
        # 3. Calculate new maturity score (e.g., min(10, old_score + new_idea.maturity_score)).
        old_score = existing_metadata.get("maturity_score", 1)
        new_score = min(10, int(old_score) + new_idea.maturity_score)
        
        # Combine domains
        old_domains_str = existing_metadata.get("domains", "")
        old_domains = old_domains_str.split(",") if old_domains_str else []
        combined_domains = list(set(old_domains + new_idea.suggested_tags))
        
        # Combine questions
        new_questions_str = "\n".join([f"- {q}" for q in new_idea.questions_to_explore])
        combined_questions = f"{old_questions}\n{new_questions_str}".strip()
        
        # 4. Use notion_client.patch_page() to update Notion Database B. (TWO-PHASE COMMIT)
        # Using the retry wrapper to ensure this succeeds before hitting the Vector DB
        try:
            self._retry_notion_operation(
                self.notion_client.update_idea_page,
                page_id=existing_page_id,
                combined_summary=combined_summary,
                combined_domains=combined_domains,
                new_score=new_score,
                open_questions=combined_questions,
                relations=existing_relations
            )
        except Exception as e:
            logger.error(
                "Failed to update Notion for page %s — aborting Vector DB update",
                existing_page_id,
                extra={"error": {"type": type(e).__name__, "detail": str(e)}},
            )
            return "merge_failed_notion_error"
        
        # 5. Use vector_store.upsert_idea() to update the embedding with the new combined summary.
        flattened_metadata = {
            "concept_name": existing_metadata.get("concept_name", new_idea.concept_name),
            "maturity_score": new_score,
            "domains": ",".join(combined_domains),
            "last_updated": datetime.utcnow().isoformat() + "Z"
        }
        
        self.vector_store.upsert_idea(
            notion_page_id=existing_page_id,
            summary=combined_summary,
            metadata=flattened_metadata
        )
        logger.info(f"MERGE Complete for {existing_page_id}")
        return "merge_completed"

    @observe(name="create_idea")
    def _execute_create(self, new_idea, source_entry_id: str) -> str:
        """Handles creating a brand new concept."""
        logger.info(f"Executing CREATE for Idea: {new_idea.concept_name}")
        
        open_questions = "\n".join([f"- {q}" for q in new_idea.questions_to_explore])
        
        # 1. Use notion_client.create_page() to add row to Database B. (TWO-PHASE COMMIT)
        # Using the retry wrapper to ensure this succeeds before hitting the Vector DB
        try:
            new_page_id = self._retry_notion_operation(
                self.notion_client.create_idea_page,
                database_id=self.db_b_id,
                new_idea=new_idea,
                source_entry_id=source_entry_id,
                open_questions=open_questions
            )
        except Exception as e:
            logger.error(
                "Failed to create new Notion page for '%s' — aborting Vector DB update",
                new_idea.concept_name,
                extra={"error": {"type": type(e).__name__, "detail": str(e)}},
            )
            return "create_failed_notion_error"
        
        # 2. Format Flat Metadata for Vector Store
        flattened_metadata = {
            "concept_name": new_idea.concept_name,
            "maturity_score": new_idea.maturity_score,
            "domains": ",".join(new_idea.suggested_tags),
            "last_updated": datetime.utcnow().isoformat() + "Z"
        }
        
        # 3. Use vector_store.upsert_idea(new_page_id, new_idea.brief_summary, metadata).
        self.vector_store.upsert_idea(
            notion_page_id=new_page_id,
            summary=new_idea.brief_summary,
            metadata=flattened_metadata
        )
        
        logger.info(f"CREATE Complete for {new_page_id}")
        return "create_completed"