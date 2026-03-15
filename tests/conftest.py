import json
import pytest
from pathlib import Path
from fastapi.testclient import TestClient
from unittest.mock import MagicMock, patch

from src.main import app, get_notion_connector, get_thought_extractor, get_semantic_router, get_vector_store
from src.connectors.notion_connector import NotionConnector
from src.agent.extraction import NotionThoughtExtractor, Idea
from src.agent.routing import SemanticRouter
from src.db.vector_store import IdeaVectorStore

MOCK_DATA_DIR = Path(__file__).parent / "mock_data"

def load_mock_json(filename: str):
    """Utility to load mock JSON data from files."""
    filepath = MOCK_DATA_DIR / filename
    with open(filepath, "r") as f:
        return json.load(f)

# --- Mock Data Fixtures ---
@pytest.fixture
def mock_unprocessed_entries():
    return load_mock_json("mock_inputs.json")

@pytest.fixture
def mock_outputs():
    return load_mock_json("mock_outputs.json")

# --- Dependency Overrides & Mocks ---
@pytest.fixture
def mock_notion_connector(mock_unprocessed_entries):
    mock = MagicMock(spec=NotionConnector)
    mock.fetch_unprocessed_entries.return_value = mock_unprocessed_entries
    return mock

@pytest.fixture
def mock_extractor(mock_outputs):
    mock = MagicMock(spec=NotionThoughtExtractor)
    
    # We create Pydantic-like objects from our dict mock data
    class MockExtractionResult:
        def __init__(self, ideas_dict):
            # Create a list of objects with dot-notation access like ExtractedIdea
            self.ideas = []
            for d in ideas_dict:
                idea = MagicMock()
                idea.concept_name = d.get("concept_name")
                idea.summary = d.get("summary")
                self.ideas.append(idea)
                
    result_with_ideas = MockExtractionResult(mock_outputs["extracted_ideas"]["ideas"])
    result_empty = MockExtractionResult(mock_outputs["empty_extracted_ideas"]["ideas"])
    
    # By default, return ideas. 
    mock.extract_from_entry.side_effect = lambda entry: result_with_ideas if entry["id"] == "mock_unprocessed_entry_1" else result_empty
    return mock

@pytest.fixture
def mock_router():
    return MagicMock(spec=SemanticRouter)

@pytest.fixture
def mock_vector_store():
    mock = MagicMock(spec=IdeaVectorStore)
    return mock


@pytest.fixture
def test_client(mock_notion_connector, mock_extractor, mock_router, mock_vector_store):
    """FastAPI TestClient with overridden dependencies."""
    app.dependency_overrides[get_notion_connector] = lambda: mock_notion_connector
    app.dependency_overrides[get_thought_extractor] = lambda: mock_extractor
    app.dependency_overrides[get_semantic_router] = lambda: mock_router
    app.dependency_overrides[get_vector_store] = lambda: mock_vector_store
    
    client = TestClient(app)
    yield client
    
    app.dependency_overrides.clear()
    
# --- Mock ChromaDB specific for VectorStore unit tests ---
@pytest.fixture
def mock_chroma_client():
    with patch("src.db.vector_store.chromadb.HttpClient") as mock_http_client:
        mock_instance = MagicMock()
        mock_collection = MagicMock()
        mock_instance.get_or_create_collection.return_value = mock_collection
        mock_http_client.return_value = mock_instance
        yield mock_http_client, mock_instance, mock_collection

@pytest.fixture
def mock_embedding_fn():
    with patch("src.db.vector_store.embedding_functions.GoogleGenerativeAiEmbeddingFunction") as mock_fn:
        # Mock the function itself
        yield mock_fn
