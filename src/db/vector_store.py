# src/db/vector_store.py
import os
import logging
from typing import Optional, Dict, Any, Tuple
import chromadb
from chromadb.utils import embedding_functions
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

class IdeaVectorStore:
    """
    Manages the local Vector Database for semantic search of ideas.
    """
    def __init__(self, persist_directory: str = "./data/vector_db"):
        load_dotenv()
        google_api_key = os.getenv("GOOGLE_API_KEY")
        if not google_api_key:
            raise ValueError("GOOGLE_API_KEY missing for embeddings.")

        # Read ChromaDB host and port from environment variables
        chroma_host = os.getenv("CHROMA_HOST", "localhost")
        chroma_port = int(os.getenv("CHROMA_PORT", 8000))

        # 1. Connect to the ChromaDB Container over HTTP
        self.client = chromadb.HttpClient(host=chroma_host, port=chroma_port)
        
        # 2. Define the Embedding Function (gemini-embedding-001)
        self.embedding_fn = embedding_functions.GoogleGenerativeAiEmbeddingFunction(
            api_key=google_api_key,
            model_name="gemini-embedding-001"
        )
        
        # 3. Get or Create the Collection (Table)
        # We explicitly set hnsw:space to cosine to match our 0.85 threshold logic
        self.collection = self.client.get_or_create_collection(
            name="notion_idea_graph",
            embedding_function=self.embedding_fn,
            metadata={"hnsw:space": "cosine"}
        )
        logger.info(f"Vector Store initialized. Current Idea count: {self.collection.count()}")

    def search_similar_idea(self, concept_summary: str, threshold: float = 0.85) -> Optional[Tuple[str, Dict[str, Any]]]:
        """
        Queries the DB for an existing idea.
        Returns a tuple of (Notion_Page_ID, Metadata) if a match > threshold is found.
        """
        # Cosine distance = 1 - cosine similarity
        max_distance = 1.0 - threshold
        
        results = self.collection.query(
            query_texts=[concept_summary],
            n_results=1, # We only care about the absolute closest match
            include=["metadatas", "distances"]
        )

        if not results['distances'] or not results['distances'][0]:
            return None

        closest_distance = results['distances'][0][0]
        
        if closest_distance <= max_distance:
            matched_id = results['ids'][0][0]
            metadata = results['metadatas'][0][0]
            logger.info(f"Match found! ID: {matched_id} | Distance: {closest_distance:.3f}")
            return (matched_id, metadata)
        
        logger.info(f"No match found. Closest distance was {closest_distance:.3f} (Required < {max_distance:.3f})")
        return None

    def upsert_idea(self, notion_page_id: str, summary: str, metadata: Dict[str, Any]):
        """Inserts or updates an idea in the vector space."""
        self.collection.upsert(
            documents=[summary],
            metadatas=[metadata],
            ids=[notion_page_id]
        )
        logger.info(f"Successfully upserted idea into Vector DB: {notion_page_id}")