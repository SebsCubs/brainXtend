def test_search_endpoint_match(test_client, mock_vector_store):
    # Setup mock to return a match tuple
    mock_vector_store.search_similar_idea.return_value = ("page_id_123", {"topic": "pytest"}, 0.92)
    
    payload = {"summary": "How to use pytest", "threshold": 0.85}
    response = test_client.post("/search", json=payload)
    
    assert response.status_code == 200
    data = response.json()
    assert data["match"] is True
    assert data["notion_page_id"] == "page_id_123"
    assert data["metadata"] == {"topic": "pytest"}
    assert data["similarity_score"] == 0.92
    

def test_search_endpoint_no_match(test_client, mock_vector_store):
    # Setup mock to return None
    mock_vector_store.search_similar_idea.return_value = None
    
    payload = {"summary": "Unknown concept", "threshold": 0.85}
    response = test_client.post("/search", json=payload)
    
    assert response.status_code == 200
    data = response.json()
    assert data["match"] is False


def test_search_endpoint_exception(test_client, mock_vector_store):
    # Setup mock to raise an exception
    mock_vector_store.search_similar_idea.side_effect = Exception("DB Connection Error")
    
    payload = {"summary": "Error case", "threshold": 0.85}
    response = test_client.post("/search", json=payload)
    
    assert response.status_code == 500
    assert "DB Connection Error" in response.json()["detail"]


def test_upsert_endpoint_success(test_client, mock_vector_store):
    payload = {
        "notion_page_id": "page_456",
        "summary": "FastAPI Dependency Injection",
        "metadata": {"domains": ["fastapi", "python"]}
    }
    
    response = test_client.post("/upsert", json=payload)
    
    assert response.status_code == 200
    assert response.json()["status"] == "success"
    assert response.json()["id"] == "page_456"
    
    mock_vector_store.upsert_idea.assert_called_once_with(
        "page_456",
        "FastAPI Dependency Injection",
        {"domains": ["fastapi", "python"]}
    )

def test_upsert_endpoint_exception(test_client, mock_vector_store):
    mock_vector_store.upsert_idea.side_effect = Exception("Insert failed")
    
    payload = {
        "notion_page_id": "page_456",
        "summary": "Fail scenario",
        "metadata": {}
    }
    response = test_client.post("/upsert", json=payload)
    assert response.status_code == 500
    assert "Insert failed" in response.json()["detail"]


def test_pipeline_run_endpoint(test_client):
    """Test that the pipeline trigger endpoint returns success immediately."""
    response = test_client.post("/pipeline/run")
    assert response.status_code == 200
    assert response.json() == {"status": "success", "message": "Pipeline execution started in the background."}
