"""
Token counting and OpenAI API cost tracking.

Tracks per-request token usage, persists it to the database,
and exposes aggregate cost summaries.

Pricing reference (as of mid-2025, USD per 1M tokens):
  gpt-4o-mini       : $0.15 input  / $0.60 output
  gpt-4o            : $5.00 input  / $15.00 output
  text-embedding-3-small : $0.02 / 1M tokens
  text-embedding-3-large : $0.13 / 1M tokens

All prices are configurable via COST_TABLE so they can be updated
without changing code.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Cost table  –  USD per 1 000 tokens
# ---------------------------------------------------------------------------
_COST_PER_1K: Dict[str, Dict[str, float]] = {
    # Chat models
    "gpt-4o-mini":              {"input": 0.000150, "output": 0.000600},
    "gpt-4o":                   {"input": 0.005000, "output": 0.015000},
    "gpt-4o-2024-11-20":        {"input": 0.002500, "output": 0.010000},
    "gpt-4-turbo":              {"input": 0.010000, "output": 0.030000},
    "gpt-3.5-turbo":            {"input": 0.000500, "output": 0.001500},
    # Embedding models  (output cost = 0 for embeddings)
    "text-embedding-3-small":   {"input": 0.000020, "output": 0.0},
    "text-embedding-3-large":   {"input": 0.000130, "output": 0.0},
    "text-embedding-ada-002":   {"input": 0.000100, "output": 0.0},
}

# Sentinel for models we don't recognise
_UNKNOWN_COST: Dict[str, float] = {"input": 0.0, "output": 0.0}


def cost_for_tokens(model: str, input_tokens: int, output_tokens: int = 0) -> float:
    """Return USD cost for the given token counts, rounded to 8 decimal places."""
    table = _COST_PER_1K.get(model.lower().strip(), _UNKNOWN_COST)
    cost = (input_tokens / 1000.0) * table["input"] + (output_tokens / 1000.0) * table["output"]
    return round(cost, 8)


# ---------------------------------------------------------------------------
# Tiktoken-based counter  (falls back gracefully if the library is missing)
# ---------------------------------------------------------------------------
try:
    import tiktoken as _tiktoken

    def _get_encoding(model: str):
        try:
            return _tiktoken.encoding_for_model(model)
        except KeyError:
            return _tiktoken.get_encoding("cl100k_base")

    def count_tokens(text: str, model: str = "gpt-4o-mini") -> int:
        """Count tokens in *text* using tiktoken."""
        enc = _get_encoding(model)
        return len(enc.encode(text or ""))

    def count_messages_tokens(messages: List[Dict[str, str]], model: str = "gpt-4o-mini") -> int:
        """Count total tokens consumed by an OpenAI messages list (includes per-message overhead)."""
        enc = _get_encoding(model)
        # Each message carries a ~4-token overhead in the API protocol
        total = 3  # reply overhead
        for msg in messages:
            total += 4
            total += len(enc.encode(msg.get("role", "")))
            total += len(enc.encode(msg.get("content", "") or ""))
        return total

    TIKTOKEN_AVAILABLE = True

except ImportError:  # pragma: no cover
    logger.warning("tiktoken not installed – token counts will be estimated from character length.")

    def count_tokens(text: str, model: str = "gpt-4o-mini") -> int:  # type: ignore[misc]
        """Rough estimate: ~4 characters per token."""
        return max(1, len(text or "") // 4)

    def count_messages_tokens(messages: List[Dict[str, str]], model: str = "gpt-4o-mini") -> int:  # type: ignore[misc]
        total = 3
        for msg in messages:
            total += 4 + count_tokens(msg.get("content", "") or "")
        return total

    TIKTOKEN_AVAILABLE = False


# ---------------------------------------------------------------------------
# UsageRecord  –  immutable result returned from each tracked call
# ---------------------------------------------------------------------------
class UsageRecord:
    """Holds token counts and cost for a single API call."""

    __slots__ = (
        "operation",
        "model",
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "cost_usd",
        "user_id",
        "file_id",
    )

    def __init__(
        self,
        *,
        operation: str,
        model: str,
        input_tokens: int,
        output_tokens: int = 0,
        user_id: Optional[int] = None,
        file_id: Optional[int] = None,
    ) -> None:
        self.operation = operation
        self.model = model
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.total_tokens = input_tokens + output_tokens
        self.cost_usd = cost_for_tokens(model, input_tokens, output_tokens)
        self.user_id = user_id
        self.file_id = file_id

    def to_dict(self) -> Dict[str, Any]:
        return {
            "operation": self.operation,
            "model": self.model,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
            "cost_usd": self.cost_usd,
        }


# ---------------------------------------------------------------------------
# TokenTracker  –  wraps EmbeddingService / RagPipeline calls
# ---------------------------------------------------------------------------
class TokenTracker:
    """
    Thin wrapper that intercepts OpenAI API calls, counts tokens,
    computes cost, and writes a record to the database.

    Usage
    -----
    tracker = TokenTracker(db)

    # Around an embedding call:
    texts = [...]
    record = tracker.track_embedding(texts, model="text-embedding-3-small",
                                     user_id=1, file_id=2)

    # Around a chat-completion call:
    record = tracker.track_chat(messages, response_text, model="gpt-4o-mini",
                                user_id=1, file_id=2)
    """

    def __init__(self, db: Any) -> None:
        self.db = db

    # ------------------------------------------------------------------
    def track_embedding(
        self,
        texts: List[str],
        *,
        model: str,
        user_id: Optional[int] = None,
        file_id: Optional[int] = None,
    ) -> UsageRecord:
        input_tokens = sum(count_tokens(t, model) for t in texts)
        record = UsageRecord(
            operation="embedding",
            model=model,
            input_tokens=input_tokens,
            output_tokens=0,
            user_id=user_id,
            file_id=file_id,
        )
        self._persist(record)
        return record

    # ------------------------------------------------------------------
    def track_chat(
        self,
        messages: List[Dict[str, str]],
        response_text: str,
        *,
        model: str,
        user_id: Optional[int] = None,
        file_id: Optional[int] = None,
    ) -> UsageRecord:
        input_tokens = count_messages_tokens(messages, model)
        output_tokens = count_tokens(response_text, model)
        record = UsageRecord(
            operation="chat",
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            user_id=user_id,
            file_id=file_id,
        )
        self._persist(record)
        return record

    # ------------------------------------------------------------------
    def _persist(self, record: UsageRecord) -> None:
        try:
            self.db.add_api_usage(record)
        except Exception:
            logger.exception("Failed to persist API usage record.")
