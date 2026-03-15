import pytest
from unittest.mock import MagicMock
from src.main import execute_pipeline
from src.connectors.notion_connector import NotionConnector
from src.agent.extraction import NotionThoughtExtractor
from src.agent.routing import SemanticRouter

@pytest.fixture
def base_mocks(mock_unprocessed_entries, mock_outputs):
    """Provides base mocks for pipeline testing."""
    notion_client = MagicMock(spec=NotionConnector)
    extractor = MagicMock(spec=NotionThoughtExtractor)
    router = MagicMock(spec=SemanticRouter)
    
    # Default successful behavior
    notion_client.fetch_unprocessed_entries.return_value = mock_unprocessed_entries
    
    # Same extraction mock logic as conftest
    class MockExtractionResult:
        def __init__(self, ideas_dict):
            self.ideas = []
            for d in ideas_dict:
                idea = MagicMock()
                idea.concept_name = d.get("concept_name")
                idea.summary = d.get("summary")
                self.ideas.append(idea)
                
    result_with_ideas = MockExtractionResult(mock_outputs["extracted_ideas"]["ideas"])
    result_empty = MockExtractionResult(mock_outputs["empty_extracted_ideas"]["ideas"])
    
    extractor.extract_from_entry.side_effect = lambda entry: result_with_ideas if entry["id"] == "mock_unprocessed_entry_1" else result_empty
    
    return notion_client, extractor, router


def test_execute_pipeline_success(base_mocks, monkeypatch):
    """Test the golden path where ideas are extracted, routed, and marked processed."""
    monkeypatch.setenv("NOTION_DATABASE_A_ID", "db_a_123")
    notion_client, extractor, router = base_mocks
    
    execute_pipeline(notion_client, extractor, router)
    
    # 1. Fetch was called
    notion_client.fetch_unprocessed_entries.assert_called_once_with("db_a_123")
    
    # 2. Extract was called twice (once for each mock entry)
    assert extractor.extract_from_entry.call_count == 2
    
    # 3. Router should be called ONCE (since only entry 1 returned ideas)
    assert router.route_idea.call_count == 1
    
    # 4. Mark processed should be called ONCE (entry 2 is skipped via 'continue')
    assert notion_client.mark_entry_processed.call_count == 1
    

def test_execute_pipeline_no_db_id(base_mocks, monkeypatch):
    """Test early exit if environment var is missing."""
    monkeypatch.delenv("NOTION_DATABASE_A_ID", raising=False)
    notion_client, extractor, router = base_mocks
    
    execute_pipeline(notion_client, extractor, router)
    
    # Should not fetch anything
    notion_client.fetch_unprocessed_entries.assert_not_called()


def test_execute_pipeline_routing_failure_continues(base_mocks, monkeypatch):
    """Test that if routing fails, the pipeline logs error but continues processing to mark as processed or handles it."""
    monkeypatch.setenv("NOTION_DATABASE_A_ID", "db_a_123")
    notion_client, extractor, router = base_mocks
    
    # Make router fail
    router.route_idea.side_effect = Exception("Routing Error")
    
    execute_pipeline(notion_client, extractor, router)
    
    # It still tries to mark it as processed
    assert notion_client.mark_entry_processed.call_count == 1


def test_execute_pipeline_mark_processed_fallback_dlq(base_mocks, monkeypatch):
    """Test that if mark_processed fails, it falls back to mark_entry_error (DLQ)."""
    monkeypatch.setenv("NOTION_DATABASE_A_ID", "db_a_123")
    notion_client, extractor, router = base_mocks
    
    # Simulate first entry fails to mark processed
    def mark_processed_side_effect(entry_id):
        if entry_id == "mock_unprocessed_entry_1":
            raise Exception("Cannot update Notion")
        return None
        
    notion_client.mark_entry_processed.side_effect = mark_processed_side_effect
    
    execute_pipeline(notion_client, extractor, router)
    
    # 1. Fetch happened
    notion_client.fetch_unprocessed_entries.assert_called_once()
    
    # 2. Mark error was called for the failing entry
    notion_client.mark_entry_error.assert_called_once_with("mock_unprocessed_entry_1")
