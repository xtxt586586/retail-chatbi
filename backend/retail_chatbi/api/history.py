import json
import re
from datetime import UTC, datetime
from uuid import UUID

from retail_chatbi.auth.sessions import SESSION_TTL
from retail_chatbi.bi.presentation import describe, scalar

MAX_THREADS = 40
MAX_TURNS = 12
MAX_PREVIEW_ROWS = 50
MAX_PREVIEW_COLUMNS = 32
MAX_SNAPSHOT_BYTES = 64 * 1024
PRIVATE_TEXT = re.compile(
    r"(?i)[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}|"
    r"(?<!\d)(?:\+?86[ -]?)?1[3-9]\d[ -]?\d{4}[ -]?\d{4}(?!\d)|"
    r"\b\d{17}[\dX]\b|"
    r"\b(?:sk-|Bearer\s+)[a-z0-9_.-]{8,}|"
    r"(?:密码|口令|验证码|身份证号|(?:api[_ -]?key|password|token))\s*[:：=]\s*[^\s，。；、,;]+"
)


def safe_text(value: str, limit: int):
    return PRIVATE_TEXT.sub("[已脱敏]", value)[:limit]


def snapshot(summary, context, message):
    item = {**summary, "question": safe_text(context.question, 600)}
    if message:
        item["message"] = safe_text(message, 240)
    raw = context.result
    if not raw or summary["outcome"] != "success":
        return item

    columns = [safe_text(name, 96) for name in raw["columns"][:MAX_PREVIEW_COLUMNS]]

    def cell(value):
        value = scalar(value)
        return safe_text(value, 120) if isinstance(value, str) else value

    rows = [[cell(value) for value in row[:MAX_PREVIEW_COLUMNS]] for row in raw["rows"][:MAX_PREVIEW_ROWS]]
    while True:
        shortened = len(rows) < len(raw["rows"]) or len(columns) < len(raw["columns"])
        result, chart, insight = describe(context.intent, rows, columns, raw["truncated"] or shortened)
        result.update(cache=context.cache_hit, data_before=context.data_before.isoformat())
        item.update(result=result, chart=chart["option"], insight=insight)
        if not rows or len(json.dumps(item, ensure_ascii=False).encode()) <= MAX_SNAPSHOT_BYTES:
            return item
        rows = rows[:len(rows) // 2]


def first_turn(raw):
    item = json.loads(raw)
    return {key: item[key] for key in ("id", "at", "intent", "outcome", "question") if key in item}


class History:
    def __init__(self, redis, owner: str):
        self.redis = redis
        self.owner = owner.encode()
        self.index = f"retail:history:{owner}"

    @staticmethod
    def owner_key(thread: UUID | bytes):
        return f"retail:thread:{thread.decode() if isinstance(thread, bytes) else thread}"

    @staticmethod
    def summary_key(thread: UUID | bytes):
        return f"{History.owner_key(thread)}:summary"

    async def owns(self, thread: UUID):
        return await self.redis.get(self.owner_key(thread)) == self.owner

    def lock(self, thread: UUID):
        return self.redis.lock(f"retail:lock:{thread}", timeout=125)

    async def delete(self, thread: UUID, saver):
        # Keep the owner key available for a retry if checkpoint deletion fails.
        await saver.adelete_thread(f"{self.owner.decode()}:{thread}")
        async with self.redis.pipeline() as pipe:
            pipe.delete(self.owner_key(thread), self.summary_key(thread))
            pipe.zrem(self.index, str(thread))
            await pipe.execute()

    async def create(self, thread: UUID):
        now = datetime.now(UTC)
        async with self.redis.pipeline() as pipe:
            pipe.set(self.owner_key(thread), self.owner, ex=SESSION_TTL)
            self.touch(pipe, thread, now)
            await pipe.execute()

    def touch(self, pipe, thread: UUID, now: datetime):
        pipe.zadd(self.index, {str(thread): now.timestamp()})
        pipe.zremrangebyrank(self.index, 0, -MAX_THREADS - 1)
        pipe.expire(self.index, SESSION_TTL)

    async def record(self, thread: UUID, request_id: str, detail: dict, context, message: str | None):
        now = datetime.now(UTC)
        key = self.summary_key(thread)
        summary = {"id": request_id, "at": now.isoformat(), "detail": detail,
                   "intent": detail["intent"], "outcome": detail["outcome"]}
        saved = snapshot(summary, context, message)
        async with self.redis.pipeline() as pipe:
            pipe.expire(self.owner_key(thread), SESSION_TTL)
            pipe.rpush(key, json.dumps(saved, ensure_ascii=False, allow_nan=False))
            pipe.ltrim(key, -MAX_TURNS, -1)
            pipe.expire(key, SESSION_TTL)
            self.touch(pipe, thread, now)
            await pipe.execute()

    async def get(self, thread: UUID):
        async with self.redis.pipeline() as pipe:
            owner, summaries = await pipe.get(self.owner_key(thread)).lrange(
                self.summary_key(thread), 0, -1
            ).execute()
        if owner != self.owner:
            return None
        return {"thread_id": thread, "turns": [json.loads(item) for item in summaries]}

    async def list(self):
        threads = await self.redis.zrevrange(self.index, 0, MAX_THREADS - 1, withscores=True)
        if not threads:
            return []
        async with self.redis.pipeline() as pipe:
            for thread, _ in threads:
                pipe.get(self.owner_key(thread)).lindex(self.summary_key(thread), 0)
            records = await pipe.execute()
        return [
            {"thread_id": thread.decode(), "updated_at": datetime.fromtimestamp(stamp, UTC).isoformat(),
             "first_turn": first_turn(summary) if summary else None}
            for (thread, stamp), actual_owner, summary in zip(threads, records[::2], records[1::2])
            if actual_owner == self.owner
        ]
