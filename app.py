import os
import re
import sqlite3
import time
from datetime import timedelta
from functools import wraps
from typing import Any, Dict, Optional
from flask import Flask, jsonify, request, send_from_directory, session
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.utils import secure_filename

from backend.chatbot import ChatbotError, ChatbotService
from backend.data_processor import process_sheets_to_chunks
from backend.embedding import EmbeddingError, EmbeddingService, is_valid_openai_key
from backend.excel_reader import (
    ExcelValidationError,
    build_workbook_preview,
    get_sheet_chunk,
    read_excel_workbook,
    validate_upload_metadata,
)
from backend.chart_builder import build_chart, suggest_charts
from backend.rag_pipeline import RagPipeline
from backend.token_counter import TokenTracker
from backend.vector_store import FaissVectorStore
from config import Config
from database.db import Database


EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def create_app(test_config: Optional[Dict[str, Any]] = None) -> Flask:
    """Create and configure the Flask application."""
    app = Flask(__name__, static_folder="frontend", static_url_path="")
    app.config.from_object(Config)

    if test_config:
        app.config.update(test_config)

    if (
        not app.config.get("TESTING", False)
        and app.config.get("SECRET_KEY") == "dev-change-this-secret-key-in-production"
    ):
        raise RuntimeError(
            "FLASK_SECRET_KEY must be set to a strong, persistent value before starting."
        )

    idle_timeout_minutes = int(app.config["SESSION_IDLE_TIMEOUT_MINUTES"])
    absolute_timeout_hours = int(app.config["SESSION_ABSOLUTE_TIMEOUT_HOURS"])
    if idle_timeout_minutes < 1:
        raise ValueError("SESSION_IDLE_TIMEOUT_MINUTES must be at least 1.")
    if absolute_timeout_hours < 1:
        raise ValueError("SESSION_ABSOLUTE_TIMEOUT_HOURS must be at least 1.")
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(
        minutes=idle_timeout_minutes
    )

    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    os.makedirs(app.config["VECTOR_DB_FOLDER"], exist_ok=True)
    os.makedirs(os.path.dirname(app.config["DATABASE_PATH"]), exist_ok=True)

    db = Database(app.config["DATABASE_PATH"])
    embedding_service = EmbeddingService(
        api_key=app.config.get("OPENAI_API_KEY", ""),
        model=app.config.get("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small"),
        provider=app.config.get("EMBEDDING_PROVIDER", "auto"),
        batch_size=app.config.get("EMBEDDING_BATCH_SIZE", 64),
        client=app.config.get("TEST_OPENAI_CLIENT"),
    )
    token_tracker = TokenTracker(db)
    rag_pipeline = RagPipeline(
        embedding_service=embedding_service,
        openai_api_key=app.config.get("OPENAI_API_KEY", ""),
        chat_model=app.config.get("OPENAI_CHAT_MODEL", "gpt-4o-mini"),
        grok_api_key=app.config.get("GROK_API_KEY", ""),
        grok_chat_model=app.config.get("GROK_CHAT_MODEL", "grok-3-mini"),
        top_k=app.config.get("TOP_K_RESULTS", 8),
        client=app.config.get("TEST_OPENAI_CLIENT"),
        token_tracker=token_tracker,
    )
    chatbot_service = ChatbotService(
        db=db,
        rag_pipeline=rag_pipeline,
        upload_folder=app.config["UPLOAD_FOLDER"],
        vector_db_folder=app.config["VECTOR_DB_FOLDER"],
        max_history_turns=app.config.get("MAX_HISTORY_TURNS", 6),
    )

    app.extensions["db"] = db
    app.extensions["embedding_service"] = embedding_service
    app.extensions["rag_pipeline"] = rag_pipeline
    app.extensions["chatbot_service"] = chatbot_service
    app.extensions["token_tracker"] = token_tracker


    def get_authenticated_user() -> Optional[Dict[str, Any]]:
        user_id = session.get("user_id")
        auth_time = session.get("auth_time")
        last_activity = session.get("last_activity")
        if not user_id or auth_time is None:
            session.clear()
            return None

        try:
            now = time.time()
            session_age = now - float(auth_time)
            idle_age = (
                now - float(last_activity)
                if last_activity is not None
                else session_age
            )
        except (TypeError, ValueError):
            session.clear()
            return None

        absolute_timeout_seconds = (
            int(app.config["SESSION_ABSOLUTE_TIMEOUT_HOURS"]) * 60 * 60
        )
        idle_timeout_seconds = (
            int(app.config["SESSION_IDLE_TIMEOUT_MINUTES"]) * 60
        )
        if (
            session_age < 0
            or idle_age < 0
            or session_age >= absolute_timeout_seconds
            or idle_age >= idle_timeout_seconds
        ):
            session.clear()
            return None

        user = db.get_user_by_id(int(user_id))
        if not user:
            session.clear()
            return None
        session["last_activity"] = time.time()
        return user

    def login_required(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user = get_authenticated_user()
            if not user:
                return jsonify({"error": "Session expired. Please sign in again."}), 401
            return fn(user, *args, **kwargs)

        return wrapper

    # ------------------------------------------------------------------
    # Frontend & Health Routes
    # ------------------------------------------------------------------
    @app.route("/")
    def index():
        return send_from_directory(app.static_folder, "index.html")

    @app.route("/api/health", methods=["GET"])
    def health():
        from backend.token_counter import TIKTOKEN_AVAILABLE
        return jsonify(
            {
                "status": "ok",
                "openai_configured": is_valid_openai_key(app.config.get("OPENAI_API_KEY", "")),
                "grok_configured": rag_pipeline.is_grok_available(),
                "embedding_provider": embedding_service.provider,
                "embedding_model": embedding_service.active_model_label,
                "chat_provider": rag_pipeline.active_provider,
                "max_file_size_mb": app.config.get("MAX_FILE_SIZE_MB", 16),
                "tiktoken_available": TIKTOKEN_AVAILABLE,
            }
        )
    # ------------------------------------------------------------------
    # Authentication Routes
    # ------------------------------------------------------------------
    @app.route("/api/auth/register", methods=["POST"])
    def register():
        data = request.get_json(silent=True) or {}
        username_value = data.get("username")
        email_value = data.get("email")
        password = data.get("password")
        if not isinstance(username_value, str) or not isinstance(email_value, str):
            return jsonify({"error": "Username and email must be text."}), 400
        if not isinstance(password, str):
            return jsonify({"error": "Password must be text."}), 400
        username = username_value.strip()
        email = email_value.strip().lower()

        if len(username) < 3 or len(username) > 40:
            return jsonify({"error": "Username must be between 3 and 40 characters."}), 400
        if not EMAIL_REGEX.match(email):
            return jsonify({"error": "Please provide a valid email address."}), 400
        if len(password) < 8:
            return jsonify({"error": "Password must be at least 8 characters long."}), 400
        try:
            user = db.create_user(username=username, email=email, password=password)
        except sqlite3.IntegrityError:
            return jsonify({"error": "Username or email is already registered."}), 409

        session.clear()
        return jsonify(
            {
                "message": "Account created successfully. Please sign in.",
                "user": user,
            }
        ), 201

    @app.route("/api/auth/login", methods=["POST"])
    def login():
        data = request.get_json(silent=True) or {}
        identifier_value = data.get("identifier") or data.get("username")
        password = data.get("password")
        if not isinstance(identifier_value, str) or not isinstance(password, str):
            return jsonify({"error": "Username/email and password are required."}), 400
        identifier = identifier_value.strip()

        if not identifier or not password:
            return jsonify({"error": "Username/email and password are required."}), 400

        user = db.verify_user_credentials(identifier, password)
        if not user:
            return jsonify({"error": "Invalid username/email or password."}), 401
        session.clear()
        session.permanent = True
        session["user_id"] = user["user_id"]
        session["auth_time"] = time.time()
        session["last_activity"] = time.time()
        return jsonify({"user": user, "message": "Signed in successfully."}), 200

    @app.route("/api/auth/logout", methods=["POST"])
    def logout():
        session.clear()
        return jsonify({"message": "Signed out successfully."}), 200

    @app.route("/api/auth/me", methods=["GET"])
    def current_user():
        user = get_authenticated_user()
        return jsonify({"user": user}), 200

    # ------------------------------------------------------------------
    # Excel File Upload & Preview Routes (User-Isolated)
    # ------------------------------------------------------------------
    @app.route("/api/upload", methods=["POST"])
    @login_required
    def upload_excel(user: Dict[str, Any]):
        if "file" not in request.files:
            return jsonify({"error": "No file part in the upload request."}), 400

        uploaded = request.files["file"]
        raw_filename = uploaded.filename or ""
        safe_name = secure_filename(raw_filename)
        if not safe_name:
            return jsonify({"error": "Invalid filename provided."}), 400

        # Measure file byte size safely without loading huge files twice
        uploaded.stream.seek(0, os.SEEK_END)
        file_size = uploaded.stream.tell()
        uploaded.stream.seek(0)

        try:
            validate_upload_metadata(
                filename=safe_name,
                file_size_bytes=file_size,
                allowed_extensions=app.config["ALLOWED_EXTENSIONS"],
                max_size_bytes=app.config["MAX_CONTENT_LENGTH"],
            )
        except ExcelValidationError as exc:
            return jsonify({"error": str(exc)}), 400

        user_id = int(user["user_id"])
        file_record = db.create_file_record(
            user_id=user_id,
            filename=safe_name,
            file_status="processing",
        )
        file_id = int(file_record["file_id"])

        user_upload_dir = os.path.join(app.config["UPLOAD_FOLDER"], f"user_{user_id}")
        os.makedirs(user_upload_dir, exist_ok=True)
        disk_path = chatbot_service.get_file_disk_path(user_id, file_id, safe_name)

        vector_store = FaissVectorStore(app.config["VECTOR_DB_FOLDER"], user_id, file_id)

        try:
            uploaded.save(disk_path)
            sheets = read_excel_workbook(disk_path)
            chunks = process_sheets_to_chunks(sheets)
            chunk_texts = [c["text"] for c in chunks]
            embeddings = embedding_service.embed_texts(chunk_texts)
            # Track embedding token usage
            if embedding_service.provider == "openai":
                token_tracker.track_embedding(
                    chunk_texts,
                    model=embedding_service.active_model_label,
                    user_id=user_id,
                    file_id=file_id,
                )
            vector_store.build_and_save(
                chunks=chunks,
                embeddings=embeddings,
                embedding_provider=embedding_service.provider,
                embedding_model=embedding_service.active_model_label,
            )
            db.update_file_status(file_id, user_id, "ready")
            file_record = db.get_file(file_id, user_id)
            preview = build_workbook_preview(
                sheets, max_rows=app.config.get("MAX_PREVIEW_ROWS", 50)
            )
            return (
                jsonify(
                    {
                        "message": f"Uploaded and indexed '{safe_name}' successfully.",
                        "file": file_record,
                        "preview": preview,
                        "chunk_count": len(chunks),
                        "embedding_provider": embedding_service.provider,
                    }
                ),
                201,
            )
        except (ExcelValidationError, EmbeddingError) as exc:
            if os.path.exists(disk_path):
                os.remove(disk_path)
            vector_store.delete()
            db.delete_file(file_id, user_id)
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            if os.path.exists(disk_path):
                os.remove(disk_path)
            vector_store.delete()
            db.delete_file(file_id, user_id)
            return jsonify({"error": f"Failed to process Excel file: {exc}"}), 500

    @app.route("/api/files", methods=["GET"])
    @login_required
    def list_files(user: Dict[str, Any]):
        files = db.list_user_files(int(user["user_id"]))
        return jsonify({"files": files}), 200

    @app.route("/api/files/<int:file_id>/preview", methods=["GET"])
    @login_required
    def preview_file(user: Dict[str, Any], file_id: int):
        user_id = int(user["user_id"])
        file_record = db.get_file(file_id, user_id)
        if not file_record:
            return jsonify({"error": "File not found or access denied."}), 404

        disk_path = chatbot_service.get_file_disk_path(
            user_id, file_id, file_record["filename"]
        )
        if not os.path.exists(disk_path):
            return jsonify({"error": "Uploaded file is missing on disk."}), 404

        try:
            sheets = read_excel_workbook(disk_path)
            preview = build_workbook_preview(
                sheets, max_rows=app.config.get("MAX_PREVIEW_ROWS", 50)
            )
            return jsonify({"file": file_record, "preview": preview}), 200
        except ExcelValidationError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.route(
        "/api/files/<int:file_id>/preview/sheets/<int:sheet_index>/rows",
        methods=["GET"],
    )
    @login_required
    def preview_sheet_rows(user: Dict[str, Any], file_id: int, sheet_index: int):
        user_id = int(user["user_id"])
        file_record = db.get_file(file_id, user_id)
        if not file_record:
            return jsonify({"error": "File not found or access denied."}), 404

        try:
            offset = int(request.args.get("offset", "0"))
            limit = int(
                request.args.get(
                    "limit", str(app.config.get("MAX_PREVIEW_ROWS", 50))
                )
            )
        except ValueError:
            return jsonify({"error": "Preview offset and limit must be integers."}), 400
        if offset < 0 or limit < 1 or limit > 1000:
            return jsonify({"error": "Preview offset or limit is out of range."}), 400
        if sheet_index < 0:
            return jsonify({"error": "Sheet not found."}), 404

        disk_path = chatbot_service.get_file_disk_path(
            user_id, file_id, file_record["filename"]
        )
        if not os.path.exists(disk_path):
            return jsonify({"error": "Uploaded file is missing on disk."}), 404

        try:
            sheets = chatbot_service._load_sheets(
                user_id, file_id, file_record["filename"]
            )
        except ExcelValidationError as exc:
            return jsonify({"error": str(exc)}), 400
        if sheet_index >= len(sheets):
            return jsonify({"error": "Sheet not found."}), 404

        sheet_name, df = list(sheets.items())[sheet_index]
        return jsonify(
            {
                "chunk": get_sheet_chunk(
                    sheet_name, df, offset=offset, limit=limit
                )
            }
        ), 200

    @app.route("/api/files/<int:file_id>", methods=["DELETE"])
    @login_required
    def delete_file(user: Dict[str, Any], file_id: int):
        user_id = int(user["user_id"])
        file_record = db.get_file(file_id, user_id)
        if not file_record:
            return jsonify({"error": "File not found or access denied."}), 404

        disk_path = chatbot_service.get_file_disk_path(
            user_id, file_id, file_record["filename"]
        )
        if os.path.exists(disk_path):
            os.remove(disk_path)

        FaissVectorStore(app.config["VECTOR_DB_FOLDER"], user_id, file_id).delete()
        chatbot_service.evict_cache(user_id, file_id)
        db.delete_file(file_id, user_id)

        return jsonify({"message": f"Deleted '{file_record['filename']}'."}), 200

    # ------------------------------------------------------------------
    # Chatbot & History Routes (User-Isolated)
    # ------------------------------------------------------------------
    @app.route("/api/chat", methods=["POST"])
    @login_required
    def chat(user: Dict[str, Any]):
        data = request.get_json(silent=True) or {}
        raw_file_id = data.get("file_id")
        question = data.get("question") or ""

        if raw_file_id is None:
            return jsonify({"error": "Please select or upload an Excel file first."}), 400

        try:
            file_id = int(raw_file_id)
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid file_id provided."}), 400

        try:
            response = chatbot_service.ask(
                user_id=int(user["user_id"]),
                file_id=file_id,
                question=question,
            )
            return jsonify(response), 200
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except PermissionError as exc:
            return jsonify({"error": str(exc)}), 404
        except (ChatbotError, EmbeddingError) as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"error": f"Unexpected error answering question: {exc}"}), 500

    @app.route("/api/chat/history/<int:file_id>", methods=["GET"])
    @login_required
    def get_chat_history(user: Dict[str, Any], file_id: int):
        try:
            history = chatbot_service.get_history(int(user["user_id"]), file_id)
            return jsonify({"history": history}), 200
        except PermissionError as exc:
            return jsonify({"error": str(exc)}), 404

    @app.route("/api/chat/history/<int:file_id>", methods=["DELETE"])
    @login_required
    def clear_chat_history(user: Dict[str, Any], file_id: int):
        try:
            deleted = chatbot_service.clear_history(int(user["user_id"]), file_id)
            return jsonify({"deleted": deleted, "message": "Chat history cleared."}), 200
        except PermissionError as exc:
            return jsonify({"error": str(exc)}), 404

    # ------------------------------------------------------------------
    # Chart Routes
    # ------------------------------------------------------------------
    @app.route("/api/files/<int:file_id>/charts/suggest", methods=["GET"])
    @login_required
    def chart_suggestions(user: Dict[str, Any], file_id: int):
        user_id = int(user["user_id"])
        file_record = db.get_file(file_id, user_id)
        if not file_record:
            return jsonify({"error": "File not found or access denied."}), 404
        try:
            sheets = chatbot_service._load_sheets(user_id, file_id, file_record["filename"])
        except Exception as exc:
            return jsonify({"error": str(exc)}), 400
        sheet_name = request.args.get("sheet")
        try:
            suggestions = suggest_charts(
                sheets,
                max_suggestions=6,
                sheet_name=sheet_name if sheet_name else None,
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"suggestions": suggestions}), 200

    @app.route("/api/files/<int:file_id>/charts/build", methods=["POST"])
    @login_required
    def chart_build(user: Dict[str, Any], file_id: int):
        user_id = int(user["user_id"])
        file_record = db.get_file(file_id, user_id)
        if not file_record:
            return jsonify({"error": "File not found or access denied."}), 404

        data = request.get_json(silent=True) or {}
        chart_type = data.get("chart_type", "bar")
        sheet_name = data.get("sheet")
        x_col = data.get("x_col")
        y_cols = data.get("y_cols") or []
        agg = data.get("agg", "sum")
        title = data.get("title")

        if not sheet_name or not x_col:
            return jsonify({"error": "sheet and x_col are required."}), 400
        if not isinstance(y_cols, list):
            return jsonify({"error": "y_cols must be a list."}), 400

        try:
            sheets = chatbot_service._load_sheets(user_id, file_id, file_record["filename"])
            result = build_chart(
                sheets,
                chart_type=chart_type,
                sheet_name=sheet_name,
                x_col=x_col,
                y_cols=y_cols,
                agg=agg,
                title=title,
            )
            return jsonify(result), 200
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"error": f"Failed to build chart: {exc}"}), 500

    # ------------------------------------------------------------------
    # API Usage & Cost Monitoring Routes
    # ------------------------------------------------------------------
    @app.route("/api/usage", methods=["GET"])
    @login_required
    def usage_summary(user: Dict[str, Any]):
        summary = db.get_usage_summary(user_id=int(user["user_id"]))
        return jsonify(summary), 200

    @app.route("/api/usage/recent", methods=["GET"])
    @login_required
    def usage_recent(user: Dict[str, Any]):
        try:
            limit = min(int(request.args.get("limit", "50")), 200)
        except ValueError:
            limit = 50
        rows = db.get_recent_usage(user_id=int(user["user_id"]), limit=limit)
        return jsonify({"records": rows}), 200

    # ------------------------------------------------------------------
    # Global Error Handlers
    # ------------------------------------------------------------------
    @app.errorhandler(RequestEntityTooLarge)
    def handle_file_too_large(_err):
        max_mb = app.config.get("MAX_FILE_SIZE_MB", 16)
        return (
            jsonify({"error": f"Uploaded file exceeds maximum size limit of {max_mb} MB."}),
            413,
        )

    return app


app = create_app()


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    debug = os.getenv("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=port, debug=debug)
