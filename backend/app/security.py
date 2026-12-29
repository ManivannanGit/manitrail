"""
Only this app's own screens may use the API

Listening on 127.0.0.1 keeps other computers out, but not other websites open in the same
browser: a page anywhere can send requests to 127.0.0.1, and can point its own domain name at it
(DNS rebinding). So a request must be addressed to this computer by name, and if a browser says
which site it came from, that must be the app itself.
"""

from urllib.parse import urlsplit

from fastapi.responses import JSONResponse

LOCAL_NAMES = {"localhost", "127.0.0.1", "::1"}

# What the built screens may load or contact: only the app itself. The browser enforces this, so
# even a mistake in the screens can't send anything out. Styles are set inline by the charts.
CONTENT_POLICY = (
    "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self' data:; connect-src 'self'; object-src 'none'; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)


def _hostname(netloc: str) -> str:
    try:
        return (urlsplit(f"//{netloc}").hostname or "").lower()
    except ValueError:
        return ""


def refusal(host: str, origin: str, allowed_origins) -> str:
    """Why a request isn't allowed, or '' if it is"""
    if _hostname(host) not in LOCAL_NAMES:
        return "RupeeTrail only answers on this computer (localhost)."
    if origin and origin not in allowed_origins and origin != f"http://{host}":
        return "This request came from another website, so it was refused."
    return ""


class LocalOnly:
    """ASGI middleware that refuses requests not made by the app's own screens"""

    def __init__(self, app, allowed_origins=()):
        self.app = app
        self.allowed_origins = tuple(allowed_origins)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
            reason = refusal(headers.get("host", ""), headers.get("origin", ""), self.allowed_origins)
            if reason:
                await JSONResponse({"error": reason}, status_code=403)(scope, receive, send)
                return
        elif scope["type"] == "websocket":  # the app has none
            return
        await self.app(scope, receive, send)
