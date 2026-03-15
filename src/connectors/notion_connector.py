import os
import json
import logging
from pathlib import Path
from typing import Dict, Any, List
from dotenv import load_dotenv
from notion_client import Client
from notion_client.errors import APIResponseError

# Configure production-style logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

class NotionConnector:
    """
    Handles all interactions with the Notion API.
    Decoupled from the AI/LLM logic to ensure modularity.
    """
    def __init__(self):
        # Load environment variables from .env file
        load_dotenv()
        
        self.notion_token = os.getenv("NOTION_API_KEY")
        if not self.notion_token:
            logger.error("NOTION_API_KEY environment variable is missing.")
            raise ValueError("Missing Notion API Key. Please check your .env file.")
            
        self.client = Client(auth=self.notion_token)

    def get_data_source_ids(self, database_id: str) -> List[Dict[str, str]]:
        """
        Retrieves data source IDs from a database.
        In API v2025-09-03, a database is a container for one or more data sources.
        """
        logger.info(f"Retrieving data sources for database: {database_id}...")
        try:
            response = self.client.databases.retrieve(database_id=database_id)
            data_sources = response.get("data_sources", [])
            logger.info(f"Found {len(data_sources)} data source(s): {data_sources}")
            return data_sources
        except APIResponseError as e:
            logger.error(f"Notion API Error retrieving database: {e}")
            raise

    def _query_data_source(self, data_source_id: str, filter_obj: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Queries a single Notion data source with the given filter.
        Handles pagination to return all matching results.
        """
        all_results = []
        has_more = True
        next_cursor = None

        while has_more:
            query_params: Dict[str, Any] = {
                "data_source_id": data_source_id,
                "filter": filter_obj,
            }
            if next_cursor:
                query_params["start_cursor"] = next_cursor

            response = self.client.data_sources.query(**query_params)

            all_results.extend(response.get("results", []))
            has_more = response.get("has_more", False)
            next_cursor = response.get("next_cursor")

        return all_results

    def _get_all_blocks(self, block_id: str) -> List[Dict[str, Any]]:
        """
        Recursively fetches all blocks for a given block/page ID.
        """
        blocks = []
        has_more = True
        next_cursor = None

        while has_more:
            try:
                # Need to omit start_cursor if it's None in old notion-client versions
                kwargs = {"block_id": block_id}
                if next_cursor:
                    kwargs["start_cursor"] = next_cursor
                
                response = self.client.blocks.children.list(**kwargs)
                current_blocks = response.get("results", [])
                
                for block in current_blocks:
                    blocks.append(block)
                    if block.get("has_children", False):
                        block["children"] = self._get_all_blocks(block["id"])

                has_more = response.get("has_more", False)
                next_cursor = response.get("next_cursor")
            except Exception as e:
                logger.error(f"Error fetching block children for {block_id}: {e}")
                break

        return blocks

    def fetch_unprocessed_entries(self, database_id: str) -> List[Dict[str, Any]]:
        """
        Fetches all 'Unprocessed' entries across every data source in the given database.
        """
        logger.info(f"Fetching 'Unprocessed' entries from database: {database_id}...")
        try:
            data_sources = self.get_data_source_ids(database_id)
            if not data_sources:
                logger.warning("No data sources found in this database.")
                return []

            status_filter = {
                "property": "Status",
                "status": {"equals": "Unprocessed"}
            }

            all_results = []
            for ds in data_sources:
                ds_id = ds["id"]
                logger.info(f"Querying data source '{ds.get('name', ds_id)}'...")
                results = self._query_data_source(ds_id, status_filter)
                all_results.extend(results)

            logger.info(f"Successfully fetched {len(all_results)} unprocessed entries total.")
            
            # Fetch blocks for each entry
            for entry in all_results:
                page_id = entry.get("id")
                if page_id:
                    logger.info(f"Fetching blocks for page {page_id}...")
                    try:
                        blocks = self._get_all_blocks(page_id)
                        entry["page_blocks"] = blocks
                    except Exception as e:
                        logger.error(f"Error fetching blocks for {page_id}: {e}")

            return all_results
        except APIResponseError as e:
            logger.error(f"Notion API Error: {e}")
            raise

    def create_idea_page(self, database_id: str, new_idea, source_entry_id: str, open_questions: str) -> str:
        """
        Creates a new page in Database B (Idea Graph).
        Expects new_idea to be an Idea object (from extraction layer).
        Returns the new Page ID.
        """
        logger.info(f"Creating new Idea Page in DB {database_id}: {new_idea.concept_name}")
        try:
            new_page = self.client.pages.create(
                parent={"database_id": database_id},
                properties={
                    "Name": {
                        "title": [{"text": {"content": new_idea.concept_name}}]
                    },
                    "Summary": {
                        "rich_text": [{"text": {"content": new_idea.brief_summary}}]
                    },
                    "Domains": {
                        "multi_select": [{"name": tag} for tag in new_idea.suggested_tags]
                    },
                    "Maturity score": {
                        "number": new_idea.maturity_score
                    },
                    "Open questions": {
                        "rich_text": [{"text": {"content": open_questions}}] # Ensure bounds
                    },
                    "Source entries": {
                        "relation": [{"id": source_entry_id}]
                    }
                }
            )
            return new_page["id"]
        except APIResponseError as e:
            logger.error(f"Failed to create new Idea Page: {e}")
            raise

    def update_idea_page(self, page_id: str, combined_summary: str, combined_domains: List[str], new_score: int, open_questions: str, relations: List[Dict[str, str]]):
        """
        Updates an existing Idea Page in Database B with merged content.
        """
        logger.info(f"Updating Idea Page {page_id} with merged content...")
        open_questions = open_questions or ""
        try:
            self.client.pages.update(
                page_id=page_id,
                properties={
                    "Summary": {
                        "rich_text": [{"text": {"content": combined_summary}}]
                    },
                    "Domains": {
                        "multi_select": [{"name": tag} for tag in combined_domains]
                    },
                    "Maturity score": {
                        "number": new_score
                    },
                    "Open questions": {
                        "rich_text": [{"text": {"content": open_questions[:2000]}}]
                    },
                    "Source entries": {
                        "relation": relations
                    }
                }
            )
            logger.info(f"Successfully updated page {page_id}.")
        except APIResponseError as e:
            logger.error(f"Failed to update Idea Page {page_id}: {e}")
            raise

    def get_page_properties(self, page_id: str) -> Dict[str, Any]:
        """
        Fetches an existing page to retrieve its current properties for merging.
        """
        logger.info(f"Fetching properties for Idea Page {page_id}...")
        try:
            page = self.client.pages.retrieve(page_id=page_id)
            return page.get("properties", {})
        except APIResponseError as e:
            logger.error(f"Failed to fetch properties for Idea Page {page_id}: {e}")
            raise

    def save_to_mock_file(self, data: List[Dict[str, Any]], filename: str = "mock_notion_responses.json"):
        """
        Saves the raw API response to a local JSON file for offline LLM development.
        Limits API calls and allows for rapid prompt iteration.
        """
        # Resolve the path to the data/mocks/ directory relative to this script
        base_dir = Path(__file__).resolve().parent.parent.parent
        mock_dir = base_dir / "data" / "mocks"
        
        # Ensure the directory exists
        mock_dir.mkdir(parents=True, exist_ok=True)
        
        file_path = mock_dir / filename
        
        with open(file_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4, ensure_ascii=False)
            
        logger.info(f"Mock data successfully saved to: {file_path}")


    def mark_entry_processed(self, page_id: str):
        """
        Updates an entry in Database A to mark it as 'Processed'.
        This prevents the pipeline from processing the same entry multiple times.
        """
        logger.info(f"Marking Database A entry '{page_id}' as Processed...")
        try:
            self.client.pages.update(
                page_id=page_id,
                properties={
                    "Status": {
                        "status": {"name": "Processed"}
                    }
                }
            )
            logger.info(f"Successfully marked entry {page_id} as Processed.")
        except APIResponseError as e:
            logger.error(f"Failed to update Status for entry {page_id}: {e}")
            raise

    def mark_entry_error(self, page_id: str):
        """
        Updates an entry in Database A to mark it as 'Error'.
        Acts as a Dead Letter Queue (DLQ) state to prevent infinite retry loops on poisoned data.
        """
        logger.info(f"Marking Database A entry '{page_id}' as Error...")
        try:
            self.client.pages.update(
                page_id=page_id,
                properties={
                    "Status": {
                        "status": {"name": "Error"}
                    }
                }
            )
            logger.info(f"Successfully marked entry {page_id} as Error.")
        except APIResponseError as e:
            logger.error(f"CRITICAL: Failed to update Status to Error for entry {page_id}: {e}")
            raise

# ==========================================
# Execution block for initial data pull
# ==========================================
if __name__ == "__main__":
    # 1. Load the database ID from the environment
    load_dotenv()
    db_id = os.getenv("NOTION_DATABASE_A_ID")
    
    if not db_id:
        logger.error("Please set NOTION_DATABASE_A_ID in your .env file.")
        exit(1)

    # 2. Initialize the connector
    connector = NotionConnector()
    
    # 3. Fetch the data and save it locally
    try:
        raw_entries = connector.fetch_unprocessed_entries(database_id=db_id)
        if raw_entries:
            connector.save_to_mock_file(raw_entries)
        else:
            logger.warning("No unprocessed entries found. Add some test data to your Notion Sandbox!")
    except Exception as e:
        logger.error("Failed to populate mock data.")