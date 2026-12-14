import hashlib
import json
import logging
import math

from redis.exceptions import RedisError

from retail_chatbi.catalog import CATALOG

LOGGER = logging.getLogger(__name__)
TTL = 1800


class Templates:
    def __init__(self, redis, settings, version):
        self.redis, self.settings, self.version = redis, settings, version

    def group(self, intent, principal, *, source="template", enum_revision=None, knowledge_release=None):
        parts = (self.version, principal.access_key, CATALOG["version"], "policy-1", "prompt-3",
                 self.settings.sql_model, self.settings.sql_base_url, intent.metric, intent.group,
                 bool(intent.region))
        if source == "model":
            parts += (source, "exact-1", intent.start.isoformat(), intent.end.isoformat(), intent.region,
                      enum_revision, knowledge_release)
        return "retail:cache:" + hashlib.sha256(json.dumps(parts).encode()).hexdigest()

    async def lookup(self, shape, text, vector=None, *, exact=False, with_metadata=False):
        try:
            raw = await self.redis.hget(shape, self.key(text, exact=exact))
            if raw:
                entry = json.loads(raw)
                result = (entry["sql"], "exact")
                return (*result, entry.get("retrieval")) if with_metadata else result
            if vector and not exact:
                norm = math.sqrt(sum(x*x for x in vector))
                for item in (await self.redis.hvals(shape))[:24]:
                    entry = json.loads(item)
                    other = entry["vector"]
                    other_norm = math.sqrt(sum(y*y for y in other)) if other else 0
                    if norm and other_norm and len(other) == len(vector):
                        cosine = sum(a*b for a, b in zip(vector, other)) / (
                            norm * other_norm
                        )
                        if cosine >= self.settings.cache_threshold:
                            result = (entry["sql"], "semantic")
                            return (*result, entry.get("retrieval")) if with_metadata else result
        except RedisError:
            LOGGER.warning("template_cache_unavailable")
        return (None, "miss", None) if with_metadata else (None, "miss")

    async def put(self, shape, text, sql, vector, *, exact=False, retrieval=None):
        try:
            async with self.redis.pipeline() as pipe:
                pipe.hset(shape, self.key(text, exact=exact), json.dumps(
                    {"sql": sql, "vector": vector, "retrieval": retrieval}, ensure_ascii=False,
                ))
                pipe.expire(shape, TTL)
                await pipe.execute()
            keys = await self.redis.hkeys(shape)
            if len(keys) > 24:
                await self.redis.hdel(shape, *keys[:len(keys)-24])
        except RedisError:
            LOGGER.warning("template_cache_unavailable")

    @staticmethod
    def key(text, *, exact=False):
        source = text if exact else " ".join(text.lower().split())
        return hashlib.sha256(source.encode()).hexdigest()

    async def discard_exact(self, shape, text):
        try:
            await self.redis.hdel(shape, self.key(text, exact=True))
        except RedisError:
            LOGGER.warning("template_cache_unavailable")
