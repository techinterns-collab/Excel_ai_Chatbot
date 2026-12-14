import json
import os
import re
import shutil
from typing import Any, Dict, List, Optional, Tuple
import faiss
import numpy as np


class VectorStoreError(RuntimeError):
    """Raised when FAISS vector storage or retrieval fails."""


def _normalize_vectors(vectors: np.ndarray) -> np.ndarray:
    """L2-normalize float32 vectors for cosine similarity via IndexFlatIP."""
    arr = np.asarray(vectors, dtype=np.float32)
    if arr.ndim == 1:
        arr = arr.reshape(1, -1)
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms = np.where(norms == 0, 1.0, norms)
    return (arr / norms).astype(np.float32)


def _extract_keywords(query_text: str) -> List[str]:
    """Extract informative lowercase keywords for hybrid lexical boosting."""
    stopwords = {
        "the", "is", "are", "was", "were", "what", "which", "who", "how",
        "many", "much", "show", "find", "list", "give", "tell", "me", "all",
        "from", "for", "and", "or", "with", "about", "this", "that", "excel",
        "sheet", "file", "data", "details", "average", "sum", "total", "min",
        "max", "highest", "lowest", "compare", "between", "summarize", "explain",
        "contain", "empty", "values", "records", "available", "columns", "rows",
    }
    tokens = [
        t.strip("._-")
        for t in re.findall(r"[a-z0-9_.\-]+", (query_text or "").lower())
    ]
    return [t for t in tokens if len(t) >= 2 and t not in stopwords]


class FaissVectorStore:
    """Per-user, per-file FAISS vector index and metadata persistence."""

    def __init__(self, base_dir: str, user_id: int, file_id: int) -> None:
        self.base_dir = base_dir
        self.user_id = user_id
        self.file_id = file_id
        self.store_dir = os.path.join(base_dir, f"user_{user_id}", f"file_{file_id}")
        self.index_path = os.path.join(self.store_dir, "index.faiss")
        self.metadata_path = os.path.join(self.store_dir, "metadata.json")
        self.index: Optional[faiss.Index] = None
        self.metadata: Dict[str, Any] = {}

    def exists(self) -> bool:
        """Return True if both FAISS index and metadata file exist on disk."""
        return os.path.exists(self.index_path) and os.path.exists(self.metadata_path)

    def build_and_save(
        self,
        chunks: List[Dict[str, Any]],
        embeddings: np.ndarray,
        embedding_provider: str,
        embedding_model: str,
    ) -> None:
        """Create a FAISS IndexFlatIP index and persist index + metadata to disk."""
        if not chunks:
            raise VectorStoreError("Cannot build vector store from empty chunks.")
        if embeddings.ndim != 2 or embeddings.shape[0] != len(chunks):
            raise VectorStoreError(
                f"Embedding count ({embeddings.shape[0] if embeddings.ndim == 2 else 0}) "
                f"does not match chunk count ({len(chunks)})."
            )

        normalized = _normalize_vectors(embeddings)
        dim = int(normalized.shape[1])

        index = faiss.IndexFlatIP(dim)
        index.add(normalized)

        os.makedirs(self.store_dir, exist_ok=True)
        faiss.write_index(index, self.index_path)

        metadata = {
            "user_id": self.user_id,
            "file_id": self.file_id,
            "dimension": dim,
            "embedding_provider": embedding_provider,
            "embedding_model": embedding_model,
            "chunk_count": len(chunks),
            "chunks": chunks,
        }
        with open(self.metadata_path, "w", encoding="utf-8") as f:
            json.dump(metadata, f, ensure_ascii=False, indent=2)

        self.index = index
        self.metadata = metadata

    def load(self) -> None:
        """Load FAISS index and chunk metadata from disk."""
        if not self.exists():
            raise VectorStoreError("Vector index for this Excel file was not found.")
        self.index = faiss.read_index(self.index_path)
        with open(self.metadata_path, "r", encoding="utf-8") as f:
            self.metadata = json.load(f)

    def search(
        self,
        query_embedding: np.ndarray,
        top_k: int = 8,
        query_text: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Search for top-k relevant Excel chunks using FAISS + optional keyword boost."""
        if self.index is None or not self.metadata:
            self.load()

        assert self.index is not None
        chunks: List[Dict[str, Any]] = self.metadata.get("chunks", [])
        if not chunks:
            return []

        norm_query = _normalize_vectors(query_embedding)
        expected_dim = int(self.metadata.get("dimension", norm_query.shape[1]))
        if norm_query.shape[1] != expected_dim:
            raise VectorStoreError(
                f"Query embedding dimension ({norm_query.shape[1]}) does not match "
                f"stored index dimension ({expected_dim}). Please re-upload the file."
            )

        # Retrieve a broader candidate pool from FAISS, then re-rank with exact lexical match
        pool_k = min(len(chunks), max(top_k * 3, 25))
        scores, indices = self.index.search(norm_query, pool_k)

        keywords = _extract_keywords(query_text or "")
        candidates: Dict[int, Tuple[float, float]] = {}

        for score, idx in zip(scores[0], indices[0]):
            if idx < 0 or idx >= len(chunks):
                continue
            candidates[int(idx)] = (float(score), 0.0)

        # Ensure exact keyword hits are included even if outside top pool_k vectors
        if keywords:
            for idx, chunk in enumerate(chunks):
                text_lower = chunk.get("text", "").lower()
                hits = sum(1 for kw in keywords if kw in text_lower)
                if hits > 0:
                    base_score = candidates[idx][0] if idx in candidates else 0.0
                    lexical_boost = 0.25 * (hits / len(keywords))
                    candidates[idx] = (base_score, lexical_boost)

        ranked = sorted(
            candidates.items(),
            key=lambda item: (item[1][0] + item[1][1]),
            reverse=True,
        )[:top_k]

        results: List[Dict[str, Any]] = []
        for idx, (vec_score, lex_boost) in ranked:
            chunk = dict(chunks[idx])
            chunk["score"] = round(vec_score + lex_boost, 4)
            chunk["vector_score"] = round(vec_score, 4)
            results.append(chunk)

        return results

    def delete(self) -> None:
        """Delete the stored FAISS index and metadata directory for this file."""
        if os.path.exists(self.store_dir):
            shutil.rmtree(self.store_dir, ignore_errors=True)
