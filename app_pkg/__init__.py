import os
import secrets
from urllib.parse import parse_qsl, urlencode, urlsplit

from flask import Flask

from .db import close_db, get_db, init_db
from .extensions import login_manager


class _VercelRewriteMiddleware:
    """Restore original request path from Vercel rewrites (`__vpath` or headers)."""

    def __init__(self, wsgi_app):
        self.wsgi_app = wsgi_app

    @staticmethod
    def _strip_fn_prefix(p: str) -> str:
        for prefix in ("/api/index.py", "/api/index"):
            if p == prefix or p.startswith(prefix + "/"):
                p = p[len(prefix):] or "/"
                break
        if not p.startswith("/"):
            p = "/" + p
        return p

    def __call__(self, environ, start_response):
        qs = environ.get("QUERY_STRING", "")
        if "__vpath=" in qs:
            pairs = parse_qsl(qs, keep_blank_values=True)
            vpath = None
            kept = []
            for k, v in pairs:
                if k == "__vpath":
                    vpath = v
                else:
                    kept.append((k, v))
            environ["QUERY_STRING"] = urlencode(kept)
            if vpath is not None:
                environ["PATH_INFO"] = self._strip_fn_prefix(vpath)
                environ["SCRIPT_NAME"] = ""
                return self.wsgi_app(environ, start_response)

        path = environ.get("PATH_INFO", "")
        if path in ("/api/index", "/api/index.py", "/index") or path.startswith(("/api/index/", "/api/index.py/")):
            orig = (
                environ.get("HTTP_X_VERCEL_ORIGINAL_URL")
                or environ.get("HTTP_X_ORIGINAL_URL")
                or environ.get("HTTP_X_FORWARDED_URI")
                or environ.get("REQUEST_URI")
                or ""
            )
            if orig:
                parsed = urlsplit(orig)
                restored = self._strip_fn_prefix(parsed.path or "/")
                if restored == "/index":
                    restored = "/"
                environ["PATH_INFO"] = restored
                if parsed.query and not environ.get("QUERY_STRING"):
                    environ["QUERY_STRING"] = parsed.query
            else:
                restored = self._strip_fn_prefix(path)
                environ["PATH_INFO"] = "/" if restored == "/index" else restored
            environ["SCRIPT_NAME"] = ""
        return self.wsgi_app(environ, start_response)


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
    app.wsgi_app = _VercelRewriteMiddleware(app.wsgi_app)
    return app

