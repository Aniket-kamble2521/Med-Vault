import os
import secrets

from flask import Flask

from .db import close_db, get_db, init_db
from .extensions import login_manager


def _resolve_persistent_secret_key(app: Flask) -> str:
    env_key = (os.environ.get("SECRET_KEY") or "").strip()
    if env_key:
        return env_key

    key_path = os.path.join(app.instance_path, "secret.key")
    file_key = ""
    if os.path.exists(key_path):
        try:
            with open(key_path, "r", encoding="utf-8") as f:
                file_key = f.read().strip()
        except OSError:
            file_key = ""

    # Persist in app_settings so multi-worker / serverless instances share one key
    try:
        db = get_db()
        row = db.execute("SELECT value FROM app_settings WHERE key = ?", ("flask_secret_key",)).fetchone()
        if row and row["value"]:
            return row["value"]
        chosen = file_key or secrets.token_hex(32)
        db.execute(
            "INSERT OR IGNORE INTO app_settings (key, value) VALUES (?, ?)",
            ("flask_secret_key", chosen),
        )
        db.commit()
        row = db.execute("SELECT value FROM app_settings WHERE key = ?", ("flask_secret_key",)).fetchone()
        if row and row["value"]:
            chosen = row["value"]
        try:
            with open(key_path, "w", encoding="utf-8") as f:
                f.write(chosen)
        except OSError:
            pass
        return chosen
    except Exception:
        if file_key:
            return file_key
        generated = secrets.token_hex(32)
        try:
            with open(key_path, "w", encoding="utf-8") as f:
                f.write(generated)
        except OSError:
            pass
        return generated


def create_app() -> Flask:
    project_root = os.path.dirname(os.path.dirname(__file__))
    app = Flask(
        __name__,
        instance_relative_config=True,
        template_folder=os.path.join(project_root, "templates"),
        static_folder=os.path.join(project_root, "static"),
        static_url_path="/static",
    )
    app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "bootstrapping-placeholder")

    # Overwrite instance path on Vercel to avoid Read-Only Filesystem errors
    if os.environ.get("VERCEL", "0") == "1":
        app.instance_path = os.path.join("/tmp", "instance")

    app.config["DATABASE"] = os.path.join(app.instance_path, "app.db")
    app.config["SCHEMA_PATH"] = os.path.join(project_root, "schema.sql")
    app.config["UPLOAD_FOLDER"] = os.path.join(app.instance_path, "uploads")
    app.config["QR_FOLDER"] = os.path.join(app.instance_path, "qr")
    app.config["EMERGENCY_TOKEN_TTL_SECONDS"] = 2 * 60 * 60  # 2 hours
    app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["REMEMBER_COOKIE_HTTPONLY"] = True
    app.config["REMEMBER_COOKIE_SAMESITE"] = "Lax"

    os.makedirs(app.instance_path, exist_ok=True)
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    os.makedirs(app.config["QR_FOLDER"], exist_ok=True)

    login_manager.login_view = "auth.login"
    login_manager.init_app(app)
    app.url_map.strict_slashes = False
    app.teardown_appcontext(close_db)

    with app.app_context():
        init_db()
        app.config["SECRET_KEY"] = _resolve_persistent_secret_key(app)

    from .routes.auth import auth_bp
    from .routes.core import core_bp
    from .routes.emergency import emergency_bp
    from .routes.modules import modules_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(core_bp)
    app.register_blueprint(emergency_bp)
    app.register_blueprint(modules_bp, url_prefix="/modules")
    return app

