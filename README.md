---
title: Excel AI Chatbot
emoji: 📊
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 7860
pinned: false
---

# AI-Powered Excel Assistant Chatbot

A web-based AI assistant that lets users upload `.xls` and `.xlsx` Excel workbooks, preview multi-sheet data, and ask natural-language questions powered by **FAISS retrieval**, **Python Pandas**, and optional **OpenAI LLMs**.

---

## Features

- **Excel Upload & Validation**: Supports `.xls` and `.xlsx` files with extension, size, and binary signature validation.
- **Multi-Sheet Support & Preview**: Parses all sheets using Pandas + OpenPyXL/xlrd, preserves Excel row numbers, highlights empty cells, and exposes the full dataset through chunked, paginated sheet previews.
- **FAISS Vector Search**: Converts sheet summaries and rows into searchable text chunks, generates embeddings, and stores per-user, per-file FAISS indexes.
- **Hybrid Retrieval + Exact Pandas Answers**: FAISS cosine-similarity search with lexical keyword boosting runs for each query. Exact Pandas matching/calculations remain authoritative for recognized lookups and metrics; for workbook summaries and natural-language questions not resolved by deterministic analysis, relevant retrieved workbook rows are provided to the optional LLM. Queries with explicit IDs or months still return no-match rather than falling back to a different record or period.
- **Query Corrections & No-Match Handling**: Requires exact identifier and month matches, avoids ambiguous partial column matches, understands common business synonyms and "each/every" breakdown phrasing, suggests likely misspellings for schema terms or IDs, and reports when data is not found instead of returning a merely similar row.
- **Grounded Unmatched Queries**: Unrecognized queries only use workbook rows with direct term matches; otherwise the chatbot reports no match and offers a query suggestion instead of showing unrelated rows.
- **Source References & Supporting Data**: Displays exact sheet names, Excel row numbers, and supporting data tables alongside answers.
- **Structured Query Results**: Renders single-record lookups as field cards, multi-record results as tables, and totals/comparisons/data-quality answers in query-specific layouts.
- **Precise Employee Metrics**: Filters employee and month requests to sheets containing the complete set of requested metrics, so cost-only rows are not mixed into Sales-and-Cost answers.
- **Chart Builder & Live Usage**: Provides chart recommendations with no-match responses, orders recognized month/date axes chronologically, includes small pie-chart categories in an "Other" slice, rejects negative values that would mislead a pie chart, and lets users inspect chart data or download the visualization as PNG. The token-usage badge refreshes after requests and the usage panel every five seconds while open.
- **Workspace Themes & Sidebar**: Choose Midnight, Light, or Forest themes and collapse the workbook sidebar for more room.
- **Recent Questions & Composer Upload**: Reopen recent workbook questions from the sidebar and attach a workbook directly from the chat composer or top bar.
- **Simple Account Authentication**: Users register first and then sign in before accessing the workspace. Password-based login uses signed, HttpOnly Flask session cookies with a five-minute idle timeout and ten-hour absolute session limit.
- **User Isolation & Session Chat History**: SQLite stores users, uploaded files, and per-file conversation history with strict `user_id` ownership checks, preserving structured result data when conversations are reopened.

---

## Project Structure

```text
excel-ai-chatbot/
├── app.py
├── config.py
├── requirements.txt
├── .env
├── backend/
│   ├── excel_reader.py
│   ├── data_processor.py
│   ├── embedding.py
│   ├── vector_store.py
│   ├── rag_pipeline.py
│   ├── data_analyzer.py
│   └── chatbot.py
├── frontend/
│   ├── index.html
│   ├── style.css
│   └── script.js
├── database/
│   └── db.py
├── tests/
│   └── test_app.py
├── uploads/
├── vector_db/
└── README.md
```

## Architecture

```mermaid
flowchart LR
    User([User / Browser])
    UI["Frontend<br/>index.html · script.js · style.css<br/>Chart.js"]
    Flask["Flask app.py<br/>Auth · API routes · access checks"]
    Chat["ChatbotService<br/>Workbook loading · history"]
    Reader["Excel reader<br/>Validate · parse · preview"]
    Processor["Data processor<br/>Sheet summaries + row chunks"]
    Embed["EmbeddingService<br/>Local hash or OpenAI"]
    Index["FAISS vector store<br/>Per-user / per-file index"]
    RAG["RagPipeline<br/>Hybrid retrieval + response orchestration"]
    Analyzer["DataAnalyzer<br/>Deterministic Pandas answers"]
    LLM["Optional chat LLM<br/>Grok / OpenAI"]
    Charts["Chart builder<br/>Suggestions · aggregation · Chart.js payload"]
    DB[("SQLite<br/>Users · files · chat history · API usage")]
    Uploads[("uploads/<br/>Original Excel workbooks")]
    Vectors[("vector_db/<br/>FAISS index + chunk metadata")]

    User <--> UI
    UI <-->|"JSON / HTTP"| Flask
    Flask -->|auth + ownership| DB

    Flask -->|upload| Reader
    Reader -->|sheets| Processor
    Processor -->|chunks| Embed
    Embed -->|vectors| Index
    Index --> Vectors
    Flask -->|save workbook| Uploads
    Flask -->|file status| DB
    Flask -->|preview / paginated rows| Reader
    Reader -->|preview data| Flask
    Flask -->|chart suggest / build| Chat
    Chat -->|sheets| Charts
    Charts -->|chart data + Chart.js config| Flask

    Flask -->|question| Chat
    Chat -->|load workbook| Uploads
    Chat -->|recent history| DB
    Chat -->|query embedding| Embed
    Embed -->|query vector| Index
    Index -->|relevant chunks| RAG
    Chat -->|sheets + question| RAG
    RAG --> Analyzer
    RAG -. "when useful and configured" .-> LLM
    Analyzer -->|exact Pandas results| RAG
    RAG -->|answer · sources · tables · charts| Chat
    Chat -->|save turn| DB
    Chat -->|response| Flask
```

### Main flows

- **Workbook upload:** Flask validates and saves the file, the Excel reader parses its sheets, and the data processor creates searchable sheet/row chunks. The embedding service and FAISS store build a per-user, per-file index.
- **Question answering:** Flask authenticates and checks file ownership. `ChatbotService` loads the workbook and recent history; `RagPipeline` combines FAISS retrieval with exact Pandas analysis and can optionally use a configured chat model for grounded responses. Chat turns are stored in SQLite.
- **Charts and preview:** Preview APIs return workbook metadata and paginated rows. Chart APIs use the loaded sheets to suggest or build a chart, returning data for the frontend's Chart.js renderer.

---

## Setup & Running

1. **Install dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

2. **Configure `.env`**:
   Configure `OPENAI_API_KEY`, `GROK_API_KEY`, and `FLASK_SECRET_KEY` in `.env`:
   ```env
   OPENAI_API_KEY=sk-...
   OPENAI_CHAT_MODEL=gpt-4o-mini
   OPENAI_EMBEDDING_MODEL=text-embedding-3-small
   GROK_API_KEY=xai-...
   GROK_CHAT_MODEL=grok-3-mini
   FLASK_SECRET_KEY=your-random-secret-key
   SESSION_IDLE_TIMEOUT_MINUTES=5
   SESSION_ABSOLUTE_TIMEOUT_HOURS=10
   SESSION_COOKIE_SECURE=true
   ```
   *(Grok is preferred for chat answers when `GROK_API_KEY` is configured. Otherwise OpenAI is used for chat, and the app falls back to offline Pandas + local FAISS when no chat provider is configured.)*
   Set `SESSION_COOKIE_SECURE=true` when serving over HTTPS; leave it false for local HTTP development.

3. **Run the Flask server**:
   ```bash
   python app.py
   ```
   Open `http://127.0.0.1:5000` in your browser.

4. **Run tests**:
   ```bash
   pytest -v
   ```

## Free demo on Hugging Face Spaces

This repository includes a Dockerfile for a Hugging Face Docker Space. Create a new Space with the Docker SDK, then upload these project files or push this directory to the Space's Git repository. In the Space's **Settings → Variables and secrets**, add a `FLASK_SECRET_KEY` secret and, optionally, `OPENAI_API_KEY` or `GROK_API_KEY`. The app listens on port 7860.

The free CPU tier is suitable for a demo, but its local filesystem is temporary. User accounts, uploaded workbooks, FAISS indexes, and chat history can be lost when the Space restarts or rebuilds. Don't use this setup for important or private user data.
