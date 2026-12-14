import json
import os
import sqlite3
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional
from werkzeug.security import check_password_hash, generate_password_hash


class Database:
    """SQLite database manager for users, uploaded files, and chat history."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self.init_db()

    @contextmanager
    def get_connection(self) -> Iterator[sqlite3.Connection]:
        """Yield a SQLite connection with foreign keys and Row factory enabled."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        """Create required tables if they do not already exist."""
        with self.get_connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username VARCHAR(80) NOT NULL UNIQUE,
                    email VARCHAR(255) NOT NULL UNIQUE,
                    password_hash VARCHAR(255) NOT NULL,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS uploaded_files (
                    file_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    filename VARCHAR(255) NOT NULL,
                    upload_date DATETIME DEFAULT CURRENT_TIMESTAMP,
                    file_status VARCHAR(50) NOT NULL DEFAULT 'processing',
                    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS chat_history (
                    chat_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    file_id INTEGER NOT NULL,
                    question TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    intent TEXT NOT NULL DEFAULT 'general',
                    supporting_data TEXT,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE,
                    FOREIGN KEY (file_id) REFERENCES uploaded_files (file_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_files_user
                    ON uploaded_files (user_id, upload_date DESC);

                CREATE INDEX IF NOT EXISTS idx_chat_user_file
                    ON chat_history (user_id, file_id, created_at ASC);

                CREATE TABLE IF NOT EXISTS api_usage (
                    usage_id   INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id    INTEGER,
                    file_id    INTEGER,
                    operation  TEXT NOT NULL,
                    model      TEXT NOT NULL,
                    input_tokens  INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    total_tokens  INTEGER NOT NULL DEFAULT 0,
                    cost_usd      REAL    NOT NULL DEFAULT 0.0,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                );

                CREATE INDEX IF NOT EXISTS idx_usage_user
                    ON api_usage (user_id, created_at DESC);
                """
            )
            conn.execute("DROP TABLE IF EXISTS email_verification_tokens")
            chat_columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(chat_history)")
            }
            if "intent" not in chat_columns:
                conn.execute(
                    "ALTER TABLE chat_history ADD COLUMN intent TEXT NOT NULL DEFAULT 'general'"
                )
            if "supporting_data" not in chat_columns:
                conn.execute(
                    "ALTER TABLE chat_history ADD COLUMN supporting_data TEXT"
                )

    # ------------------------------------------------------------------
    # User Operations
    # ------------------------------------------------------------------
    def create_user(self, username: str, email: str, password: str) -> Dict[str, Any]:
        """Register a new user with a securely hashed password."""
        password_hash = generate_password_hash(password)
        with self.get_connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO users (username, email, password_hash)
                VALUES (?, ?, ?)
                """,
                (username.strip(), email.strip().lower(), password_hash),
            )
            user_id = cursor.lastrowid
        user = self.get_user_by_id(user_id)
        if user is None:
            raise RuntimeError("Failed to retrieve newly created user.")
        return user

    def get_user_by_id(self, user_id: int) -> Optional[Dict[str, Any]]:
        """Fetch user profile (without password hash) by user_id."""
        with self.get_connection() as conn:
            row = conn.execute(
                """
                SELECT user_id, username, email, created_at
                FROM users
                WHERE user_id = ?
                """,
                (user_id,),
            ).fetchone()
        if not row:
            return None
        user = dict(row)
        return user

    def get_user_by_username_or_email(self, identifier: str) -> Optional[Dict[str, Any]]:
        """Fetch full user record by username or email for authentication."""
        cleaned = identifier.strip()
        with self.get_connection() as conn:
            row = conn.execute(
                """
                SELECT user_id, username, email, password_hash, created_at
                FROM users
                WHERE LOWER(username) = LOWER(?) OR LOWER(email) = LOWER(?)
                """,
                (cleaned, cleaned),
            ).fetchone()
        return dict(row) if row else None

    def verify_user_credentials(self, identifier: str, password: str) -> Optional[Dict[str, Any]]:
        """Verify user password and return safe user dict if valid."""
        user = self.get_user_by_username_or_email(identifier)
        if not user or not check_password_hash(user["password_hash"], password):
            return None
        return {
            "user_id": user["user_id"],
            "username": user["username"],
            "email": user["email"],
            "created_at": user["created_at"],
        }

    def get_user_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        """Fetch a public user profile by email address."""
        with self.get_connection() as conn:
            row = conn.execute(
                """
                SELECT user_id, username, email, created_at
                FROM users
                WHERE LOWER(email) = LOWER(?)
                """,
                (email.strip(),),
            ).fetchone()
        if not row:
            return None
        user = dict(row)
        return user

    # ------------------------------------------------------------------
    # Uploaded Files Operations (Strictly Scoped by user_id)
    # ------------------------------------------------------------------
    def create_file_record(
        self, user_id: int, filename: str, file_status: str = "processing"
    ) -> Dict[str, Any]:
        """Insert a new uploaded file record for a specific user."""
        with self.get_connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO uploaded_files (user_id, filename, file_status)
                VALUES (?, ?, ?)
                """,
                (user_id, filename, file_status),
            )
            file_id = cursor.lastrowid
        record = self.get_file(file_id, user_id)
        if record is None:
            raise RuntimeError("Failed to create file record.")
        return record

    def update_file_status(self, file_id: int, user_id: int, file_status: str) -> bool:
        """Update the processing status of a user-owned file."""
        with self.get_connection() as conn:
            cursor = conn.execute(
                """
                UPDATE uploaded_files
                SET file_status = ?
                WHERE file_id = ? AND user_id = ?
                """,
                (file_status, file_id, user_id),
            )
            return cursor.rowcount > 0

    def get_file(self, file_id: int, user_id: int) -> Optional[Dict[str, Any]]:
        """Fetch an uploaded file record only if it belongs to the given user."""
        with self.get_connection() as conn:
            row = conn.execute(
                """
                SELECT file_id, user_id, filename, upload_date, file_status
                FROM uploaded_files
                WHERE file_id = ? AND user_id = ?
                """,
                (file_id, user_id),
            ).fetchone()
        return dict(row) if row else None

    def list_user_files(self, user_id: int) -> List[Dict[str, Any]]:
        """List all uploaded files belonging to a specific user."""
        with self.get_connection() as conn:
            rows = conn.execute(
                """
                SELECT file_id, user_id, filename, upload_date, file_status
                FROM uploaded_files
                WHERE user_id = ?
                ORDER BY upload_date DESC, file_id DESC
                """,
                (user_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_file(self, file_id: int, user_id: int) -> bool:
        """Delete a file record (and cascaded chat history) owned by the user."""
        with self.get_connection() as conn:
            cursor = conn.execute(
                """
                DELETE FROM uploaded_files
                WHERE file_id = ? AND user_id = ?
                """,
                (file_id, user_id),
            )
            return cursor.rowcount > 0

    # ------------------------------------------------------------------
    # Chat History Operations (Strictly Scoped by user_id & file_id)
    # ------------------------------------------------------------------
    def add_chat_message(
        self,
        user_id: int,
        file_id: int,
        question: str,
        answer: str,
        intent: str = "general",
        supporting_data: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Persist a question-answer turn for a user's file."""
        supporting_data_json = (
            json.dumps(supporting_data, ensure_ascii=False)
            if supporting_data is not None
            else None
        )
        with self.get_connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO chat_history (
                    user_id, file_id, question, answer, intent, supporting_data
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    file_id,
                    question,
                    answer,
                    intent,
                    supporting_data_json,
                ),
            )
            chat_id = cursor.lastrowid
            row = conn.execute(
                """
                SELECT chat_id, user_id, file_id, question, answer, intent,
                       supporting_data, created_at
                FROM chat_history
                WHERE chat_id = ?
                """,
                (chat_id,),
            ).fetchone()
            if row is None:
                raise RuntimeError("The saved chat turn could not be loaded.")
        return self._deserialize_chat_row(row)

    def get_chat_history(
        self, user_id: int, file_id: int, limit: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """Return chat turns in chronological order for a user's file."""
        with self.get_connection() as conn:
            if limit is not None and limit > 0:
                rows = conn.execute(
                    """
                    SELECT chat_id, user_id, file_id, question, answer, intent,
                           supporting_data, created_at
                    FROM (
                        SELECT chat_id, user_id, file_id, question, answer, intent,
                               supporting_data, created_at
                        FROM chat_history
                        WHERE user_id = ? AND file_id = ?
                        ORDER BY chat_id DESC
                        LIMIT ?
                    )
                    ORDER BY chat_id ASC
                    """,
                    (user_id, file_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT chat_id, user_id, file_id, question, answer, intent,
                           supporting_data, created_at
                    FROM chat_history
                    WHERE user_id = ? AND file_id = ?
                    ORDER BY chat_id ASC
                    """,
                    (user_id, file_id),
                ).fetchall()
        return [self._deserialize_chat_row(row) for row in rows]

    @staticmethod
    def _deserialize_chat_row(row: sqlite3.Row) -> Dict[str, Any]:
        turn = dict(row)
        serialized_supporting_data = turn.get("supporting_data")
        turn["supporting_data"] = (
            json.loads(serialized_supporting_data)
            if serialized_supporting_data
            else None
        )
        return turn

    def clear_chat_history(self, user_id: int, file_id: int) -> int:
        """Delete all chat turns for a given user and file."""
        with self.get_connection() as conn:
            cursor = conn.execute(
                """
                DELETE FROM chat_history
                WHERE user_id = ? AND file_id = ?
                """,
                (user_id, file_id),
            )
            return cursor.rowcount

    # ------------------------------------------------------------------
    # API Usage Tracking
    # ------------------------------------------------------------------
    def add_api_usage(self, record: Any) -> None:
        """Persist a UsageRecord to the api_usage table."""
        with self.get_connection() as conn:
            conn.execute(
                """
                INSERT INTO api_usage
                    (user_id, file_id, operation, model,
                     input_tokens, output_tokens, total_tokens, cost_usd)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.user_id,
                    record.file_id,
                    record.operation,
                    record.model,
                    record.input_tokens,
                    record.output_tokens,
                    record.total_tokens,
                    record.cost_usd,
                ),
            )

    def get_usage_summary(self, user_id: Optional[int] = None) -> Dict[str, Any]:
        """Return aggregate token and cost statistics, optionally scoped to one user."""
        with self.get_connection() as conn:
            if user_id is not None:
                rows = conn.execute(
                    """
                    SELECT operation, model,
                           SUM(input_tokens)  AS input_tokens,
                           SUM(output_tokens) AS output_tokens,
                           SUM(total_tokens)  AS total_tokens,
                           SUM(cost_usd)      AS cost_usd,
                           COUNT(*)           AS call_count
                    FROM api_usage
                    WHERE user_id = ?
                    GROUP BY operation, model
                    ORDER BY cost_usd DESC
                    """,
                    (user_id,),
                ).fetchall()
                totals = conn.execute(
                    """
                    SELECT SUM(input_tokens)  AS input_tokens,
                           SUM(output_tokens) AS output_tokens,
                           SUM(total_tokens)  AS total_tokens,
                           SUM(cost_usd)      AS cost_usd,
                           COUNT(*)           AS call_count
                    FROM api_usage
                    WHERE user_id = ?
                    """,
                    (user_id,),
                ).fetchone()
            else:
                rows = conn.execute(
                    """
                    SELECT operation, model,
                           SUM(input_tokens)  AS input_tokens,
                           SUM(output_tokens) AS output_tokens,
                           SUM(total_tokens)  AS total_tokens,
                           SUM(cost_usd)      AS cost_usd,
                           COUNT(*)           AS call_count
                    FROM api_usage
                    GROUP BY operation, model
                    ORDER BY cost_usd DESC
                    """,
                ).fetchall()
                totals = conn.execute(
                    """
                    SELECT SUM(input_tokens)  AS input_tokens,
                           SUM(output_tokens) AS output_tokens,
                           SUM(total_tokens)  AS total_tokens,
                           SUM(cost_usd)      AS cost_usd,
                           COUNT(*)           AS call_count
                    FROM api_usage
                    """,
                ).fetchone()

        breakdown = [dict(r) for r in rows]
        totals_dict = dict(totals) if totals else {}
        return {
            "total_input_tokens":  int(totals_dict.get("input_tokens") or 0),
            "total_output_tokens": int(totals_dict.get("output_tokens") or 0),
            "total_tokens":        int(totals_dict.get("total_tokens") or 0),
            "total_cost_usd":      round(float(totals_dict.get("cost_usd") or 0), 6),
            "total_calls":         int(totals_dict.get("call_count") or 0),
            "breakdown":           breakdown,
        }

    def get_recent_usage(
        self, user_id: Optional[int] = None, limit: int = 50
    ) -> List[Dict[str, Any]]:
        """Return the most recent API usage rows, newest first."""
        with self.get_connection() as conn:
            if user_id is not None:
                rows = conn.execute(
                    """
                    SELECT usage_id, user_id, file_id, operation, model,
                           input_tokens, output_tokens, total_tokens, cost_usd, created_at
                    FROM api_usage
                    WHERE user_id = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (user_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT usage_id, user_id, file_id, operation, model,
                           input_tokens, output_tokens, total_tokens, cost_usd, created_at
                    FROM api_usage
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]
