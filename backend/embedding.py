import hashlib
import math
import re
from typing import List, Optional, Tuple
import numpy as np

try:
    from openai import OpenAI
except ImportError:  # pragma: no cover
    OpenAI = None  # type: ignore


PLACEHOLDER_KEYS = {"", "your-openai-api-key-here", "sk-your-key-here"}
LOCAL_EMBEDDING_DIM = 384


class EmbeddingError(RuntimeError):
    """Raised when generating embeddings fails."""


def is_valid_openai_key(api_key: Optional[str]) -> bool:
    """Return True if an OpenAI API key looks configured (non-empty and non-placeholder)."""
    if not api_key:
        return False
    cleaned = api_key.strip()
    return cleaned not in PLACEHOLDER_KEYS and len(cleaned) >= 10


def _local_hash_embedding(text: str, dim: int = LOCAL_EMBEDDING_DIM) -> np.ndarray:
    """Create a deterministic normalized float32 embedding using token + char n-gram hashing.

    Used only when OpenAI API key is not configured or local provider is selected.
    """
    vec = np.zeros(dim, dtype=np.float32)
    cleaned = (text or "").lower().strip()
    if not cleaned:
        return vec

    tokens = re.findall(r"[a-z0-9_.\-]+", cleaned)
    features: List[Tuple[str, float]] = []
    for tok in tokens:
        features.append((f"w:{tok}", 1.5))
        if len(tok) >= 3:
            for i in range(len(tok) - 2):
                features.append((f"c:{tok[i:i+3]}", 0.5))

    for feat, weight in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        val = int.from_bytes(digest, "little")
        idx = val % dim
        sign = 1.0 if ((val >> 8) & 1) == 0 else -1.0
        vec[idx] += sign * weight

    norm = float(np.linalg.norm(vec))
    if norm > 0 and not math.isclose(norm, 0.0):
        vec /= norm
    return vec


class EmbeddingService:
    """Generates normalized vector embeddings via OpenAI Embeddings or local fallback."""

    def __init__(
        self,
        api_key: str = "",
        model: str = "text-embedding-3-small",
        provider: str = "auto",
        batch_size: int = 64,
        client: Optional[object] = None,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.model = model
        self.batch_size = max(1, batch_size)
        self._client = client

        if provider == "local":
            self.provider = "local"
        elif provider == "openai":
            self.provider = "openai"
        else:
            self.provider = "openai" if is_valid_openai_key(self.api_key) or client is not None else "local"

    @property
    def active_model_label(self) -> str:
        """Human-readable identifier of the active embedding backend."""
        if self.provider == "openai":
            return self.model
        return "local-hash-384"

    def _get_client(self):
        if self._client is not None:
            return self._client
        if OpenAI is None:
            raise EmbeddingError("The 'openai' package is not installed.")
        if not is_valid_openai_key(self.api_key):
            raise EmbeddingError("OpenAI API key is not configured.")
        self._client = OpenAI(api_key=self.api_key)
        return self._client

    def embed_texts(self, texts: List[str]) -> np.ndarray:
        """Generate L2-normalized float32 embeddings for a list of strings."""
        if not texts:
            return np.empty((0, 0), dtype=np.float32)

        if self.provider == "local":
            vectors = [_local_hash_embedding(t) for t in texts]
            return np.vstack(vectors).astype(np.float32)

        client = self._get_client()
        all_vectors: List[List[float]] = []

        try:
            for start in range(0, len(texts), self.batch_size):
                batch = [t if t.strip() else "empty" for t in texts[start : start + self.batch_size]]
                response = client.embeddings.create(model=self.model, input=batch)
                ordered = sorted(response.data, key=lambda item: item.index)
                all_vectors.extend(item.embedding for item in ordered)
        except Exception as exc:
            raise EmbeddingError(f"Failed to generate OpenAI embeddings: {exc}") from exc

        arr = np.array(all_vectors, dtype=np.float32)
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        norms = np.where(norms == 0, 1.0, norms)
        return (arr / norms).astype(np.float32)

    def embed_query(self, query: str) -> np.ndarray:
        """Generate a normalized float32 embedding vector for a single query."""
        arr = self.embed_texts([query])
        return arr[0]
