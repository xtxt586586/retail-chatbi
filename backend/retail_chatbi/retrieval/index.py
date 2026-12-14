import asyncio
import hashlib
import json
import logging
from collections import defaultdict, deque
from copy import copy
from pathlib import Path

import httpx
from pymilvus import DataType, MilvusClient

from retail_chatbi.catalog import CATALOG, SCHEMA
from retail_chatbi.retrieval import enums


logger = logging.getLogger(__name__)

DIMENSIONS = {
    "category": ("dim_sku.category", "类目"),
    "store": ("dim_store.store_name", "店铺"),
    "channel": ("dim_store.channel", "渠道"),
}
METRIC_FACTS = {"orders": ("fact_order",), "sales": ("fact_order_item",),
                "quantity": ("fact_order_item",), "spend": ("fact_ad_daily",)}


def join_path(joins, source, target):
    seen = {source}
    pending = deque([(source, [])])
    while pending:
        table, path = pending.popleft()
        if table == target:
            return path
        for rule in joins:
            left, right, _ = rule
            other = right if left == table else left if right == table else None
            if other and other not in seen:
                seen.add(other)
                pending.append((other, [*path, rule]))
    return []


def identity(settings, data_version):
    payload = ("enum-collapse-1", CATALOG, data_version, settings.embedding_model, settings.embedding_dim,
               settings.embedding_base_url, settings.model_mode)
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()[:20]


def reciprocal_rank(*lists, k=60):
    scores = defaultdict(float)
    for ranking in lists:
        for rank, key in enumerate(dict.fromkeys(ranking), 1):
            scores[key] += 1 / (k + rank)
    return sorted(scores, key=lambda key: (-scores[key], key))


def documents(catalog=CATALOG):
    for table, fields in SCHEMA.items():
        for field in fields:
            if field in {"tenant_id", "region_id"}:
                continue
            grain = catalog["tables"][table]["grain"]
            yield f"{table}.{field}", "field", table, "warehouse", f"{grain} {table}.{field}"
    for key, value in catalog["metrics"].items():
        text = " ".join(filter(None, [value["label"], value["definition"], value.get("supplement")]))
        yield key, "metric", value["tables"][0], value["domain"], text
    for example in catalog["examples"]:
        yield example["id"], "few_shot_sql", example["tables"][0], example["domain"], example["question"]


class Knowledge:
    def __init__(self, settings, models, pool, disabled=()):
        self.settings, self.models, self.pool = settings, models, pool
        self.disabled = set(disabled)
        self.http = httpx.AsyncClient(base_url=settings.elastic_url, timeout=10)
        if not settings.milvus_uri.startswith("http"):
            Path(settings.milvus_uri).parent.mkdir(parents=True, exist_ok=True)
        self.milvus = MilvusClient(uri=settings.milvus_uri, timeout=12)
        self.catalog = CATALOG
        self.docs = {row[0]: row for row in documents()}
        self.enum_state = {}
        self.cache_generation = None

    def snapshot(self, release_id, collection, catalog, generation=None):
        snapshot = copy(self)
        snapshot.version = release_id
        snapshot.collection = collection
        snapshot.catalog = catalog
        snapshot.cache_generation = generation
        snapshot.docs = {row[0]: row for row in documents(catalog)}
        return snapshot

    async def prepare(self, record=lambda *_: None):
        async with self.pool.acquire() as conn, conn.cursor() as c:
            await c.execute("SELECT digest, end_date FROM retail_meta.seed_manifest WHERE tenant_id=1")
            digest, self.cutoff = await c.fetchone()
        self.version = identity(self.settings, digest)
        self.collection = "retail_" + self.version
        self.index = "retail-values-v2-" + self.version
        await self._publish_vectors(record)
        await self._publish_values()

    async def _publish_vectors(self, record):
        exists = await asyncio.to_thread(self.milvus.has_collection, self.collection)
        if not exists:
            schema = self.milvus.create_schema(auto_id=False, enable_dynamic_field=False)
            schema.add_field("id", DataType.VARCHAR, max_length=150, is_primary=True)
            schema.add_field("embedding", DataType.FLOAT_VECTOR, dim=self.settings.embedding_dim)
            schema.add_field("tenant_id", DataType.INT64)
            for field in ("entity_type", "table_name", "domain", "catalog_version"):
                schema.add_field(field, DataType.VARCHAR, max_length=80)
            params = self.milvus.prepare_index_params()
            params.add_index("embedding", index_type="FLAT", metric_type="COSINE")
            await asyncio.to_thread(self.milvus.create_collection, self.collection, schema=schema, index_params=params)
        await asyncio.to_thread(self.milvus.load_collection, self.collection)
        existing = await asyncio.to_thread(self.milvus.query, self.collection, filter="tenant_id == 1",
                                          output_fields=["id"], limit=len(self.docs) + 1)
        if {row["id"] for row in existing} == set(self.docs):
            return
        items = list(self.docs.values())
        for offset in range(0, len(items), 8):
            batch = items[offset:offset + 8]
            vectors = await self.models.embed([item[4] for item in batch], record)
            await asyncio.to_thread(self.milvus.upsert, self.collection, [
                {"id": key, "entity_type": kind, "table_name": table, "domain": domain, "tenant_id": 1,
                 "catalog_version": self.catalog["version"], "embedding": vector}
                for (key, kind, table, domain, _), vector in zip(batch, vectors, strict=True)
            ])
        await asyncio.to_thread(self.milvus.flush, self.collection)
        existing = await asyncio.to_thread(self.milvus.query, self.collection, filter="tenant_id == 1",
                                          output_fields=["id"], limit=len(self.docs) + 1)
        if {row["id"] for row in existing} != set(self.docs):
            raise RuntimeError("Milvus knowledge snapshot does not match the catalog")

    async def verify_vectors(self, *, probe=True, example_ids=()):
        await asyncio.to_thread(self.milvus.load_collection, self.collection)
        description = await asyncio.to_thread(self.milvus.describe_collection, self.collection)
        dimension = next(int(field["params"]["dim"]) for field in description["fields"]
                         if field["name"] == "embedding")
        existing = await asyncio.to_thread(self.milvus.query, self.collection, filter="tenant_id == 1",
                                          output_fields=["id"], limit=len(self.docs) + 1)
        if dimension != self.settings.embedding_dim or {row["id"] for row in existing} != set(self.docs):
            raise RuntimeError("Milvus dimensions or document IDs differ from the release.")
        if probe:
            examples = [item for item in self.catalog["examples"] if item["id"] in example_ids]
            if not examples:
                examples = self.catalog["examples"][:1]
            for offset in range(0, len(examples), 8):
                batch = examples[offset:offset + 8]
                vectors = await self.models.embed([item["question"] for item in batch])
                for example, vector in zip(batch, vectors, strict=True):
                    hits = await self.vector_search(vector, 1, "few_shot_sql", 3,
                                                    f' and domain == "{example["domain"]}"')
                    if example["id"] not in hits:
                        raise RuntimeError("Milvus retrieval verification failed.")
        return {"documents": len(existing), "embedding_dimension": dimension, "retrieval_ok": probe}

    async def release_for(self, releases, tenant):
        return await releases.current(tenant) if releases else self

    async def _publish_values(self):
        response = await self.http.head("/" + self.index)
        if response.status_code == 404:
            (await self.http.put("/" + self.index, json=enums.MAPPING)).raise_for_status()
        else:
            response.raise_for_status()
        await enums.reconcile(self.http, self.index, self.pool, 1)
        self.enum_state["lengths"] = await enums.lengths(self.http, self.index)

    async def sync_values(self, tenant, scopes):
        await enums.reconcile(self.http, self.index, self.pool, tenant, scopes)
        self.enum_state["lengths"] = await enums.lengths(self.http, self.index)

    @staticmethod
    def enum_filters(principal):
        filters = [{"term": {"tenant_id": principal.tenant_id}}]
        if principal.region_ids:
            filters.append({"terms": {"region_id": [0, *principal.region_ids]}})
        return filters

    async def enum_count(self, principal):
        result = await self.http.post(f"/{self.index}/_count", json={
            "query": {"bool": {"filter": self.enum_filters(principal)}},
        })
        result.raise_for_status()
        return result.json()["count"]

    async def vector_search(self, vector, tenant, kind, limit, extra=""):
        hits = await asyncio.to_thread(
            self.milvus.search, self.collection, [vector], limit=limit,
            filter=f'tenant_id == {tenant} and entity_type == "{kind}" '
                   f'and catalog_version == "{self.catalog["version"]}"' + extra,
            search_params={"metric_type": "COSINE"},
        )
        return [hit["id"] for hit in hits[0]]

    async def ranked(self, question, vector, principal, intent, disabled=(), *, strict_es=False):
        disabled = self.disabled | set(disabled)
        async def vector_search(kind, limit):
            metric = self.catalog["metrics"].get(intent.metric, {})
            domain, primary_tables = metric.get("domain"), metric.get("tables", [])
            domain_filter = f' and domain == "{domain}"' if domain and kind != "field" else ""
            table_names = primary_tables + [table for table in SCHEMA if table.startswith("dim_")]
            table_filter = f" and table_name in {json.dumps(table_names)}" if primary_tables and kind == "field" else ""
            return await self.vector_search(vector, principal.tenant_id, kind, limit, domain_filter + table_filter)

        async def enum_search():
            if "es" in disabled:
                return []
            filters = self.enum_filters(principal)
            literals = sorted({question[i:i + size] for size in self.enum_state["lengths"]
                               for i in range(len(question) - size + 1)})
            result = await self.http.post(f"/{self.index}/_search", json={
                "size": 12, "collapse": {"field": "enum_key"},
                "query": {"bool": {"filter": filters, "minimum_should_match": 1, "should": [
                    {"constant_score": {"filter": {"terms": {"value.exact": literals}}, "boost": 50}},
                    {"match": {"value": {"query": question, "operator": "or"}}},
                ]}}})
            result.raise_for_status()
            return [hit["_source"] for hit in result.json()["hits"]["hits"]]

        async def safe_enum_search():
            try:
                return await enum_search()
            except httpx.HTTPError as exc:
                if strict_es:
                    raise
                logger.warning("enum_search_unavailable error=%s", type(exc).__name__)
                return None

        async def examples():
            return [] if "few_shot" in disabled else await vector_search("few_shot_sql", 3)

        fields, metrics, shots, values = await asyncio.gather(
            vector_search("field", 12), vector_search("metric", 5), examples(), safe_enum_search()
        )
        fused = fields if "rrf" in disabled else reciprocal_rank(fields, [row["field"] for row in values or []])[:12]
        return {"fields": fields, "metrics": metrics, "shots": shots, "values": values or [], "fused": fused,
                "enum_unavailable": values is None}

    async def context(self, question, vector, principal, intent, disabled=()):
        ranks = await self.ranked(question, vector, principal, intent, disabled)
        fields, metrics, shots, values = (ranks[key] for key in ("fused", "metrics", "shots", "values"))
        fields = dict.fromkeys(fields)
        facts = self.catalog["metrics"].get(intent.metric, {}).get("tables") or METRIC_FACTS.get(intent.metric, ())
        dimensions = {field for group, (field, word) in DIMENSIONS.items()
                      if intent.group == group or word in question}
        dimensions.update(row["field"] for row in values
                          if row["field"].split(".")[0] in {"dim_store", "dim_sku"}
                          and row["value"] in question)
        for field in sorted(dimensions):
            fields[field] = None
            target = field.split(".")[0]
            for fact in facts:
                for left, right, keys in join_path(self.catalog["joins"], fact, target):
                    fields.update(dict.fromkeys(f"{table}.{key}" for table in (left, right) for key in keys))
        tables = {p.split(".")[0] for p in fields}
        for shot in self.catalog["examples"]:
            if shot["id"] in shots:
                tables.update(shot["tables"])
        return {"fields": {key: SCHEMA[key.split(".")[0]][key.split(".")[1]] for key in fields},
                "metrics": {key: self.catalog["metrics"][key] for key in metrics},
                "joins": [rule for rule in self.catalog["joins"] if rule[0] in tables and rule[1] in tables],
                "enums": [{"field": row["field"], "value": row["value"]} for row in values],
                "few_shots": [item for key in shots for item in self.catalog["examples"] if item["id"] == key],
                **({"enum_unavailable": True} if ranks["enum_unavailable"] else {})}

    async def close(self):
        await self.http.aclose()
        await asyncio.to_thread(self.milvus.close)
