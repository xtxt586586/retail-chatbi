import json
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from time import perf_counter
from uuid import uuid4

LOGGER = logging.getLogger("uvicorn.error")


class Trace:
    def __init__(self, request_id, client, settings):
        self.id, self.client, self.settings = request_id, client, settings
        self.events = []
        self.usage = []
        self.timings = {}

    def token(self, model, count):
        self.usage.append({"model": model, "tokens": count})

    @asynccontextmanager
    async def span(self, node):
        start = datetime.now(UTC)
        timer, position = perf_counter(), len(self.usage)
        fields = {"trace_id": self.id, "node": node}
        try:
            yield fields
        except Exception as exc:
            fields["error"] = getattr(exc, "code", type(exc).__name__)
            raise
        finally:
            end = datetime.now(UTC)
            fields["elapsed_ms"] = round((perf_counter() - timer) * 1000, 2)
            self.timings[node] = round(self.timings.get(node, 0) + fields["elapsed_ms"], 2)
            fields["usage"] = self.usage[position:]
            LOGGER.info(json.dumps(fields, ensure_ascii=False))
            self.events.append({
                "id": uuid4().hex, "type": "span-create", "timestamp": end.isoformat(),
                "body": {"id": uuid4().hex, "traceId": self.id, "name": node, "startTime": start.isoformat(),
                         "endTime": end.isoformat(), "metadata": fields}
            })

    async def publish(self):
        settings = self.settings
        if not (settings.langfuse_base_url and settings.langfuse_public_key and settings.langfuse_secret_key):
            return
        try:
            response = await self.client.post(
                settings.langfuse_base_url.rstrip("/") + "/api/public/ingestion",
                auth=(settings.langfuse_public_key, settings.langfuse_secret_key),
                json={"batch": self.events}, timeout=2
            )
            response.raise_for_status()
        except Exception:
            LOGGER.warning("langfuse_export_failed trace_id=%s", self.id)
