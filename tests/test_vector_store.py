import pytest
import os
from unittest.mock import patch, MagicMock
from src.db.vector_store import IdeaVectorStore

@pytest.fixture(autouse=True)
def mock_env_vars(monkeypatch):
    """Ensure environment variables are set before initializing VectorStore."""
    monkeypatch.setenv("GOOGLE_API_KEY", "test_key")
    monkeypatch.setenv("CHROMA_HOST", "localhost")
    monkeypatch.setenv("CHROMA_PORT", "8000")


@patch("src.db.vector_store.load_dotenv")
@patch("src.db.vector_store.os.getenv")
def test_init_missing_api_key(mock_getenv, mock_load_dotenv):
    # Simulate os.getenv returning None for GOOGLE_API_KEY
    mock_getenv.return_value = None
    with pytest.raises(ValueError, match="GOOGLE_API_KEY missing for embeddings."):
        IdeaVectorStore()


@patch("src.db.vector_store.embedding_functions.GoogleGenerativeAiEmbeddingFunction")
@patch("src.db.vector_store.chromadb.HttpClient")
def test_search_similar_idea_match(mock_http_client, mock_embedding_fn, mock_outputs):
    """Test when a match is found below the max distance (1 - threshold)."""
    # Setup mock collection
    mock_instance = MagicMock()
    mock_collection = MagicMock()
    mock_instance.get_or_create_collection.return_value = mock_collection
    mock_http_client.return_value = mock_instance
    
    # Configure mock query to return a match (e.g. distance 0.1 < 0.15 for threshold 0.85)
    mock_collection.query.return_value = mock_outputs["chromadb_match_result"]
    
    store = IdeaVectorStore()
    
    # Call with threshold 0.85 -> max distance 0.15
    result = store.search_similar_idea("Test Idea", threshold=0.85)
    
    # Verify query
    mock_collection.query.assert_called_once_with(
        query_texts=["Test Idea"],
        n_results=1,
        include=["metadatas", "distances"]
    )
    
    # Verify result tuple (id, metadata)
    assert result is not None
    assert result[0] == "existing_idea_id_1"
    assert result[1] == {"concept": "Integration tests"}


@patch("src.db.vector_store.embedding_functions.GoogleGenerativeAiEmbeddingFunction")
@patch("src.db.vector_store.chromadb.HttpClient")
def test_search_similar_idea_no_match_distance(mock_http_client, mock_embedding_fn, mock_outputs):
    """Test when distance exceeds the threshold requirement."""
    mock_instance = MagicMock()
    mock_collection = MagicMock()
    mock_instance.get_or_create_collection.return_value = mock_collection
    mock_http_client.return_value = mock_instance
    
    # Return distance 0.5 (which is > 0.15 max distance)
    mock_collection.query.return_value = mock_outputs["chromadb_no_match_result"]
    
    store = IdeaVectorStore()
    result = store.search_similar_idea("Test Idea", threshold=0.85)
    
    assert result is None


@patch("src.db.vector_store.embedding_functions.GoogleGenerativeAiEmbeddingFunction")
@patch("src.db.vector_store.chromadb.HttpClient")
def test_search_similar_idea_empty_result(mock_http_client, mock_embedding_fn, mock_outputs):
    """Test when ChromaDB returns empty distances."""
    mock_instance = MagicMock()
    mock_collection = MagicMock()
    mock_instance.get_or_create_collection.return_value = mock_collection
    mock_http_client.return_value = mock_instance
    
    mock_collection.query.return_value = mock_outputs["chromadb_empty_result"]
    
    store = IdeaVectorStore()
    result = store.search_similar_idea("Test Idea", threshold=0.85)
    
    assert result is None


@patch("src.db.vector_store.embedding_functions.GoogleGenerativeAiEmbeddingFunction")
@patch("src.db.vector_store.chromadb.HttpClient")
def test_upsert_idea(mock_http_client, mock_embedding_fn):
    """Test upserting an idea properly calls the ChromaDB collection."""
    mock_instance = MagicMock()
    mock_collection = MagicMock()
    mock_instance.get_or_create_collection.return_value = mock_collection
    mock_http_client.return_value = mock_instance
    
    store = IdeaVectorStore()
    
    store.upsert_idea("page_123", "Idea Summary", {"test": "metadata"})
    
    mock_collection.upsert.assert_called_once_with(
        documents=["Idea Summary"],
        metadatas=[{"test": "metadata"}],
        ids=["page_123"]
    )
