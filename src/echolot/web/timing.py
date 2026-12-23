"""How long each request takes: a Server-Timing header (the browser's network panel shows it) and a log line for
a slow one. Pure ASGI, so it adds nothing to streamed answers (audio, downloads)."""

import logging
import time
from typing import Any

log = logging.getLogger(__name__)
SLOW_MS = 1000  # a request whose answer starts later than this is logged
WAITS = {"/player/warm", "/api/recorder/poll"}  # (these answer once something is ready)


class Timing:
    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        began = time.perf_counter()

        async def timed(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                ms = (time.perf_counter() - began) * 1000
                message["headers"] = [*message.get("headers", []), (b"server-timing", f"app;dur={ms:.1f}".encode())]
                if ms > SLOW_MS and scope["path"] not in WAITS:
                    log.warning("slow: %s %s took %.0f ms", scope["method"], scope["path"], ms)
            await send(message)

        await self.app(scope, receive, timed)
