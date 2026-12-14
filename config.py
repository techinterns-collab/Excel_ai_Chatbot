import os
from pathlib import Path
from datetime import timedelta
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


class Config:
    """Application configuration loaded from environment variables."""

    SECRET_KEY = os.getenv("FLASK_SECRET_KEY", "dev-change-this-secret-key-in-production")

    # OpenAI Configuration
    OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
    OPENAI_CHAT_MODEL = os.getenv("OPENAI_CHAT_MODEL", "gpt-4o-mini")
    OPENAI_EMBEDDING_MODEL = os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
    GROK_API_KEY = os.getenv("GROK_API_KEY", "").strip()
    GROK_CHAT_MODEL = os.getenv("GROK_CHAT_MODEL", "grok-3-mini")
    EMBEDDING_PROVIDER = os.getenv("EMBEDDING_PROVIDER", "auto").lower()

    # Storage Paths
    UPLOAD_FOLDER = str(Path(os.getenv("UPLOAD_FOLDER", BASE_DIR / "uploads")).resolve())
    VECTOR_DB_FOLDER = str(Path(os.getenv("VECTOR_DB_FOLDER", BASE_DIR / "vector_db")).resolve())
    DATABASE_PATH = str(Path(os.getenv("DATABASE_PATH", BASE_DIR / "database" / "excel_chatbot.db")).resolve())

    # File Validation (FR-02)
    ALLOWED_EXTENSIONS = {"xls", "xlsx"}
    MAX_FILE_SIZE_MB = int(os.getenv("MAX_FILE_SIZE_MB", "16"))
    MAX_CONTENT_LENGTH = MAX_FILE_SIZE_MB * 1024 * 1024

    # RAG & Preview Settings
    TOP_K_RESULTS = int(os.getenv("TOP_K_RESULTS", "8"))
    MAX_PREVIEW_ROWS = int(os.getenv("MAX_PREVIEW_ROWS", "50"))
    MAX_HISTORY_TURNS = int(os.getenv("MAX_HISTORY_TURNS", "6"))
    EMBEDDING_BATCH_SIZE = int(os.getenv("EMBEDDING_BATCH_SIZE", "64"))

    # Flask Session Security (NFR-04)
    SESSION_IDLE_TIMEOUT_MINUTES = int(os.getenv("SESSION_IDLE_TIMEOUT_MINUTES", "5"))
    SESSION_ABSOLUTE_TIMEOUT_HOURS = int(os.getenv("SESSION_ABSOLUTE_TIMEOUT_HOURS", "10"))
    PERMANENT_SESSION_LIFETIME = timedelta(minutes=SESSION_IDLE_TIMEOUT_MINUTES)
    SESSION_REFRESH_EACH_REQUEST = True
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "false").lower() == "true"


    @classmethod
    def ensure_directories(cls) -> None:
        """Create required runtime directories if they do not exist."""
        os.makedirs(cls.UPLOAD_FOLDER, exist_ok=True)
        os.makedirs(cls.VECTOR_DB_FOLDER, exist_ok=True)
        os.makedirs(Path(cls.DATABASE_PATH).parent, exist_ok=True)
