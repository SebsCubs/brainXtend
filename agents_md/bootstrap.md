# Notion "Second Brain" AI Pipeline: Thought Synthesizer & Mapper

## 📌 Project Overview
An asynchronous, AI-driven data pipeline that transforms unstructured Notion journal entries into a structured, semantically mapped "Idea Graph." This project demonstrates end-to-end ML Ops capabilities, including API connector management, LLM structured extraction, vector-based semantic routing, and safe production deployment practices.

**Core Objective:** Automate the extraction, maturation, and organization of personal thoughts to provide proactive "Next Best Action" insights, moving beyond simple RAG retrieval into autonomous knowledge synthesis.

---

## 🗄️ Notion Database Schema (The Data Asset)

The system relies on two relational Notion databases:

### 1. Database A: Raw Entries (The Inbox)
* **Property:** `Name` (Title) - E.g., "March 12 Journal"
* **Property:** `Date` (Date)
* **Property:** `Raw Text` (Text Block) - The unstructured brain dump.
* **Property:** `Status` (Select) - `[Unprocessed, Processed, Error]`

### 2. Database B: The Idea Graph (The Output)
* **Property:** `Concept Name` (Title)
* **Property:** `Summary` (Text) - Synthesized by the LLM.
* **Property:** `Tags/Domains` (Multi-select)
* **Property:** `Maturity Score` (Number 1-10) - AI-evaluated readiness of the idea.
* **Property:** `Open Questions` (Text) - AI-suggested prompts for further exploration.
* **Property:** `Source Entries` (Relation) - Linked back to Database A.

---

## 🏗️ System Architecture & Execution Flow

![System Architecture Diagram](brainXtend_architecture.png)

**Tech Stack:** Python, LangChain, Pydantic, ChromaDB/Qdrant (Vector DB), Notion API, LangSmith (Observability).

1.  **Ingestion (Connector Layer):** * A scheduled script (Cron/GitHub Actions) queries the Notion API for entries in Database A where `Status == "Unprocessed"`.
2.  **Structured Extraction (AI Layer):**
    * The raw text is passed to an LLM (e.g., GPT-4o-mini / Claude 3.5 Haiku) using LangChain.
    * **Pydantic** is used to enforce strict JSON schema adherence, ensuring the LLM outputs distinct `Idea` objects containing the concept, summary, tags, and maturity score.
3.  **Semantic Routing (Vector Logic):**
    * The newly extracted idea summary is embedded using an embedding model.
    * The system queries the local Vector DB to find existing concepts with a cosine similarity > 0.85.
    * **Branch A (Match Found):** The system merges the new idea with the existing one, recalculates the maturity score, and updates the Notion page via API (PATCH).
    * **Branch B (No Match):** The system creates a brand new Notion page in Database B (POST).
4.  **State Update:**
    * The original entry in Database A is marked as `Processed`.

---

## 🛡️ Safe Development & MLOps Best Practices

To limit the "blast radius" and ensure production reliability, the following practices are enforced:

* **Sandbox Environment:** Development occurs against a duplicate set of Notion databases using a dedicated `Notion_Agent_DEV` integration token to prevent accidental deletion of real data.
* **Local Mocking:** API responses from Notion are cached locally as `mock_notion_responses.json` to allow rapid, offline iteration of the LangChain extraction prompts without hitting rate limits.
* **Dry-Run Mode:** The CLI entry point includes a `--dry-run` flag. When enabled, the script logs the intended Notion API payloads to the console instead of executing the POST/PATCH requests.
* **Evaluation-Driven Development (EDD):** Prompt iterations are tested against a "Golden Dataset" of 20 manually mapped journal entries. Observability tools (LangSmith) track extraction accuracy, token costs, and API latency.

---

## 🚀 Future Roadmap: "Next Best Action"
Implementation of a proactive notification system. When an idea reaches a `Maturity Score > 8`, the agent will trigger a webhook to message the user (via Slack/Telegram), suggesting an actionable next step (e.g., writing a blog post or drafting a system design doc).