from urllib.parse import urlsplit
from app_pkg import create_app

app = create_app()


class _VercelRewriteMiddleware:
    """Restore original request path if Vercel rewrites `/(.*)` to `/api/index`."""

    def __init__(self, wsgi_app):
        self.wsgi_app = wsgi_app

    def __call__(self, environ, start_response):
        path = environ.get("PATH_INFO", "")
        if path == "/api/index" or path.startswith("/api/index/"):
            orig = (
                environ.get("HTTP_X_VERCEL_ORIGINAL_URL")
                or environ.get("HTTP_X_ORIGINAL_URL")
                or environ.get("HTTP_X_FORWARDED_URI")
                or environ.get("REQUEST_URI")
                or ""
            )
            if orig:
                parsed = urlsplit(orig)
                restored = parsed.path or "/"
                if restored == "/api/index" or restored.startswith("/api/index/"):
                    restored = restored[len("/api/index"):] or "/"
                environ["PATH_INFO"] = restored
                if parsed.query and not environ.get("QUERY_STRING"):
                    environ["QUERY_STRING"] = parsed.query
            else:
                environ["PATH_INFO"] = path[len("/api/index"):] or "/"
        return self.wsgi_app(environ, start_response)


app.wsgi_app = _VercelRewriteMiddleware(app.wsgi_app)
