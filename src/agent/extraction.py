import os
import json
import logging
from typing import List, Optional
from pathlib import Path
from dotenv import load_dotenv

from pydantic import BaseModel, Field
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.prompts import ChatPromptTemplate
from langfuse import observe
from langfuse.langchain import CallbackHandler as LangfuseCallbackHandler

logger = logging.getLogger(__name__)

# ==========================================
# 1. Pydantic Schemas
# ==========================================
class Idea(BaseModel):
    """Schema representing a single extracted concept."""
    concept_name: str =Field(description="A short, catchy title for the idea.")
    brief_summary: str = Field(description="A 2-3 sentence summary of the core concept.")
    suggested_tags: List[str] = Field(description="1 to 3 broad domain tags (e.g., 'Philosophy', 'Engineering').")
    maturity_score: int = Field(description="Score from 1-10 on how fleshed out the idea is (1=passing thought, 10=thesis).")
    questions_to_explore: List[str] = Field(description="1 or 2 questions to prompt further thinking.")

class ExtractionResult(BaseModel):
    """We wrap the list of ideas in a parent object to ensure the LLM returns an array safely."""
    ideas: List[Idea] = Field(description="A list of distinct ideas extracted from the text.")


# ==========================================
# 2. The Extraction Agent
# ==========================================
class NotionThoughtExtractor:
    """
    Agent responsible for extracting structured 'Ideas' from raw Notion text.
    Built for resilience and structured output enforcement.
    """
    def __init__(self, config_path: Optional[str] = None):
        load_dotenv()
        if not os.getenv("GOOGLE_API_KEY"):
            raise ValueError("GOOGLE_API_KEY environment variable is missing.")

        # Default config path
        if not config_path:
            config_file = Path(__file__).resolve().parent / "config.json"
        else:
            config_file = Path(config_path)

        # Load configuration
        try:
            with open(config_file, "r", encoding="utf-8") as f:
                raw_config = json.load(f)
        except Exception as e:
            logger.error(f"Failed to load config from {config_file}: {e}")
            raw_config = {}

        # Support nested "extraction" section, with fallback to flat keys
        config = raw_config.get("extraction", raw_config)

        model_name = str(config.get("model_name", "gemini-2.5-flash-lite"))
        temp_val = config.get("temperature", 0.0)
        temperature = float(temp_val) if isinstance(temp_val, (int, float, str)) else 0.0
        prompts_config = config.get("system_prompts", {})
        if not isinstance(prompts_config, dict):
            prompts_config = {}
        extraction_prompt_file = str(prompts_config.get("extraction", "extraction_prompt.md"))
        main_prompt_file = str(prompts_config.get("main", "main_prompt.md"))

        self.model_name = model_name
        self.llm = ChatGoogleGenerativeAI(model=model_name, temperature=temperature)
        
        # This uses Gemini's native function-calling/JSON mode under the hood.
        self.structured_llm = self.llm.with_structured_output(ExtractionResult)

        # Load prompts from external markdown files
        prompt_dir = Path(__file__).resolve().parent / "system_prompts"
        
        system_prompt_path = prompt_dir / extraction_prompt_file
        try:
            with open(system_prompt_path, "r", encoding="utf-8") as f:
                system_prompt_text = f.read().strip()
        except FileNotFoundError:
            logger.warning(f"System prompt file not found at {system_prompt_path}.")
            system_prompt_text = "You are an epistemological assistant extracting ideas."
            
        main_prompt_path = prompt_dir / main_prompt_file
        try:
            with open(main_prompt_path, "r", encoding="utf-8") as f:
                main_prompt_text = f.read().strip()
        except FileNotFoundError:
            logger.warning(f"Main prompt file not found at {main_prompt_path}.")
            main_prompt_text = "Here is the raw notion entry:\n\n{raw_text}"

        self.prompt = ChatPromptTemplate.from_messages([
            ("system", system_prompt_text),
            ("human", main_prompt_text)
        ])

        # Create the execution chain
        self.chain = self.prompt | self.structured_llm

    def _extract_text_from_blocks(self, blocks: List[dict]) -> str:
        text = ""
        for block in blocks:
            block_type = block.get("type", "")
            if block_type and block_type in block:
                block_content = block[block_type]
                if "rich_text" in block_content:
                    for rt in block_content["rich_text"]:
                        text += rt.get("plain_text", "")
                    text += "\n"
            if "children" in block:
                text += self._extract_text_from_blocks(block["children"])
        return text

    @observe(name="extract_from_entry")
    def extract_from_entry(self, entry: dict) -> Optional[ExtractionResult]:
        """Extracts ideas from a Notion entry containing page blocks."""
        blocks = entry.get("page_blocks", [])
        raw_text_to_process = self._extract_text_from_blocks(blocks).strip()
        
        # Fallback to older behavior if no blocks are present
        if not raw_text_to_process:
            try:
                raw_title = entry.get("properties", {}).get("Name", {}).get("title", [{}])[0].get("plain_text", "Sample Idea text.")
                raw_text_to_process = f"Journal Title: {raw_title}\n\nToday I was thinking about how API latencies affect LLM agent routing..."
            except IndexError:
                raw_text_to_process = "I think we should use vector databases for semantic memory."

        return self.extract(raw_text_to_process)

    @observe(name="extraction_chain")
    def extract(self, raw_text: str) -> Optional[ExtractionResult]:
        """Runs the extraction chain with basic error handling."""
        if not raw_text or len(raw_text.strip()) < 10:
            logger.warning("Input text too short for extraction — skipping")
            return None

        logger.info(
            "Extracting ideas from text (length: %d chars)", len(raw_text),
            extra={"model_name": self.model_name},
        )
        try:
            langfuse_handler = LangfuseCallbackHandler()
            result: ExtractionResult = self.chain.invoke(
                {"raw_text": raw_text},
                config={"callbacks": [langfuse_handler]}
            )

            token_count = None
            if hasattr(langfuse_handler, "total_tokens"):
                token_count = langfuse_handler.total_tokens

            logger.info(
                "Successfully extracted %d idea(s)", len(result.ideas),
                extra={"model_name": self.model_name, "token_count": token_count},
            )
            return result

        except Exception as e:
            logger.error(
                "Failed to extract ideas due to LLM/Parsing error",
                extra={
                    "model_name": self.model_name,
                    "error": {"type": type(e).__name__, "detail": str(e)},
                },
            )
            return None


# ==========================================
# 3. Local Mock Testing Execution
# ==========================================
def process_mock_data():
    """Reads the local JSON file and processes the first entry as a dry-run."""
    base_dir = Path(__file__).resolve().parent.parent.parent
    mock_file = base_dir / "data" / "mocks" / "mock_notion_responses.json"

    if not mock_file.exists():
        logger.error(f"Mock file not found at {mock_file}. Run notion_connector.py first.")
        return

    with open(mock_file, "r", encoding="utf-8") as f:
        notion_entries = json.load(f)

    if not notion_entries:
        logger.info("Mock file is empty.")
        return

    # For testing, we just process the one entry
    first_entry = notion_entries[4]
    
    extractor = NotionThoughtExtractor()
    extracted_data = extractor.extract_from_entry(first_entry)

    if extracted_data:
        print("\n--- EXTRACTION SUCCESS ---")
        print(extracted_data.model_dump_json(indent=2))


if __name__ == "__main__":
    process_mock_data()