from urllib.parse import parse_qsl, urlencode, urlsplit
from app_pkg import create_app

app = create_app()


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


app.wsgi_app = _VercelRewriteMiddleware(app.wsgi_app)
