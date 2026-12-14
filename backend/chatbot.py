import os
from typing import Any, Dict, List
import pandas as pd

from backend.excel_reader import read_excel_workbook
from backend.rag_pipeline import RagPipeline
from backend.vector_store import FaissVectorStore
from database.db import Database


class ChatbotError(RuntimeError):
    """Raised when a chat request cannot be processed."""


class ChatbotService:
    """High-level coordinator for user-scoped Excel Q&A and session history."""

    def __init__(
        self,
        db: Database,
        rag_pipeline: RagPipeline,
        upload_folder: str,
        vector_db_folder: str,
        max_history_turns: int = 6,
    ) -> None:
        self.db = db
        self.rag_pipeline = rag_pipeline
        self.upload_folder = upload_folder
        self.vector_db_folder = vector_db_folder
        self.max_history_turns = max_history_turns
        self._sheet_cache: Dict[str, Dict[str, pd.DataFrame]] = {}

    def get_file_disk_path(self, user_id: int, file_id: int, filename: str) -> str:
        """Compute deterministic user-isolated storage path for an uploaded file."""
        return os.path.join(self.upload_folder, f"user_{user_id}", f"{file_id}_{filename}")

    def _load_sheets(self, user_id: int, file_id: int, filename: str) -> Dict[str, pd.DataFrame]:
        """Load sheets from disk with simple in-memory cache keyed by user & file."""
        cache_key = f"{user_id}:{file_id}"
        if cache_key in self._sheet_cache:
            return self._sheet_cache[cache_key]

        file_path = self.get_file_disk_path(user_id, file_id, filename)
        if not os.path.exists(file_path):
            raise ChatbotError("The Excel file could not be located on disk.")

        sheets = read_excel_workbook(file_path)
        self._sheet_cache[cache_key] = sheets
        return sheets

    def evict_cache(self, user_id: int, file_id: int) -> None:
        """Remove cached DataFrames when a file is deleted or re-uploaded."""
        self._sheet_cache.pop(f"{user_id}:{file_id}", None)

    def ask(self, user_id: int, file_id: int, question: str) -> Dict[str, Any]:
        """Validate ownership, run Hybrid RAG + Pandas, and persist chat history."""
        cleaned = (question or "").strip()
        if not cleaned:
            raise ValueError("Question cannot be empty.")
        if len(cleaned) > 2000:
            raise ValueError("Question is too long (maximum 2000 characters).")

        file_record = self.db.get_file(file_id, user_id)
        if not file_record:
            raise PermissionError("Excel file not found or access denied.")
        if file_record["file_status"] != "ready":
            raise ChatbotError(
                f"File '{file_record['filename']}' is currently '{file_record['file_status']}'."
            )

        sheets = self._load_sheets(user_id, file_id, file_record["filename"])
        vector_store = FaissVectorStore(self.vector_db_folder, user_id, file_id)
        if not vector_store.exists():
            raise ChatbotError("Vector index missing for this file. Please re-upload it.")

        recent_history = self.db.get_chat_history(
            user_id=user_id,
            file_id=file_id,
            limit=self.max_history_turns,
        )

        result = self.rag_pipeline.answer_question(
            question=cleaned,
            sheets=sheets,
            vector_store=vector_store,
            history=recent_history,
            user_id=user_id,
            file_id=file_id,
        )

        saved_turn = self.db.add_chat_message(
            user_id=user_id,
            file_id=file_id,
            question=cleaned,
            answer=result["answer"],
            intent=result.get("intent", "general"),
            supporting_data=result.get("supporting_data"),
        )

        return {
            "chat_id": saved_turn["chat_id"],
            "file_id": file_id,
            "filename": file_record["filename"],
            "question": cleaned,
            "answer": result["answer"],
            "sources": result["sources"],
            "supporting_data": result["supporting_data"],
            "intent": result.get("intent", "general"),
            "pandas_used": result["pandas_used"],
            "mode": result["mode"],
            "chart": result.get("chart"),
            "chart_suggestions": result.get("chart_suggestions", []),
            "query_suggestions": result.get("query_suggestions", []),
            "token_usage": result.get("token_usage"),
            "created_at": saved_turn["created_at"],
        }

    def get_history(self, user_id: int, file_id: int) -> List[Dict[str, Any]]:
        """Return full conversation history for a user-owned Excel file."""
        file_record = self.db.get_file(file_id, user_id)
        if not file_record:
            raise PermissionError("Excel file not found or access denied.")
        return self.db.get_chat_history(user_id=user_id, file_id=file_id)

    def clear_history(self, user_id: int, file_id: int) -> int:
        """Clear conversation history for a user-owned Excel file."""
        file_record = self.db.get_file(file_id, user_id)
        if not file_record:
            raise PermissionError("Excel file not found or access denied.")
        return self.db.clear_chat_history(user_id=user_id, file_id=file_id)
