import hashlib
import json

from retail_chatbi.catalog import CATALOG

MAPPING = {
    "settings": {"number_of_shards": 1, "number_of_replicas": 0},
    "mappings": {"properties": {
        "tenant_id": {"type": "integer"}, "region_id": {"type": "integer"},
        "field": {"type": "keyword"}, "enum_key": {"type": "keyword"},
        "doc_key": {"type": "keyword"}, "value_length": {"type": "integer"},
        "value": {"type": "text", "analyzer": "ik_max_word", "search_analyzer": "ik_smart",
                  "fields": {"exact": {"type": "keyword"}}},
    }},
}


def document(tenant, region, field, value):
    enum_key = f"{field}:{value}"
    key = hashlib.sha256(json.dumps([tenant, region, enum_key], ensure_ascii=False).encode()).hexdigest()
    return key, {"doc_key": key, "tenant_id": tenant, "region_id": region, "field": field,
                 "value": value, "enum_key": enum_key, "value_length": len(value)}


async def warehouse_documents(pool, tenant, scopes=None):
    docs = {}
    async with pool.acquire() as conn, conn.cursor() as cursor:
        for table, fields in CATALOG["enum_fields"].items():
            regions = None if scopes is None else [region for name, region in scopes if name == table]
            if regions == []:
                continue
            for field in fields:
                if table == "dim_sku":
                    # -1 keeps the shared SKU catalog visible to HQ. Regional accounts only
                    # receive SKUs attached to paid order lines in their respective regions.
                    await cursor.execute(
                        f"SELECT DISTINCT COALESCE(i.region_id,-1), s.{field} AS enum_value FROM dim_sku s "
                        f"LEFT JOIN fact_order_item i ON i.tenant_id=s.tenant_id AND i.sku_id=s.sku_id "
                        f"WHERE s.tenant_id=%s UNION SELECT -1, {field} FROM dim_sku WHERE tenant_id=%s",
                        (tenant, tenant),
                    )
                elif regions is None:
                    await cursor.execute(
                        f"SELECT DISTINCT region_id,{field} FROM {table} WHERE tenant_id=%s", (tenant,)
                    )
                else:
                    slots = ",".join("%s" for _ in regions)
                    await cursor.execute(
                        f"SELECT DISTINCT region_id,{field} FROM {table} "
                        f"WHERE tenant_id=%s AND region_id IN ({slots})", (tenant, *regions),
                    )
                for region, value in await cursor.fetchall():
                    key, row = document(tenant, region, f"{table}.{field}", value)
                    docs[key] = row
    return docs


def scope_filter(tenant, scopes=None):
    filters = [{"term": {"tenant_id": tenant}}]
    if scopes is not None:
        clauses = []
        for table, region in scopes:
            parts = [{"terms": {"field": [f"{table}.{field}" for field in CATALOG["enum_fields"][table]]}}]
            if table != "dim_sku":
                parts.append({"term": {"region_id": region}})
            clauses.append({"bool": {"filter": parts}})
        filters.append({"bool": {"should": clauses, "minimum_should_match": 1}})
    return filters


async def indexed_keys(http, index, filters):
    query = {"size": 1000, "_source": False, "sort": ["doc_key"], "query": {"bool": {"filter": filters}}}
    keys = set()
    while True:
        result = await http.post(f"/{index}/_search", json=query)
        result.raise_for_status()
        hits = result.json()["hits"]["hits"]
        keys.update(hit["_id"] for hit in hits)
        if len(hits) < query["size"]:
            return keys
        query["search_after"] = hits[-1]["sort"]


async def reconcile(http, index, pool, tenant, scopes=None):
    if scopes == []:
        return
    expected = await warehouse_documents(pool, tenant, scopes)
    filters = scope_filter(tenant, scopes)
    existing = await indexed_keys(http, index, filters)
    operations = []
    for key in sorted(existing - expected.keys()):
        operations.append([{"delete": {"_id": key}}])
    for key in sorted(expected.keys() - existing):
        operations.append([{"index": {"_id": key}}, expected[key]])
    for offset in range(0, len(operations), 500):
        lines = (json.dumps(line, ensure_ascii=False) for op in operations[offset:offset + 500] for line in op)
        result = await http.post(
            f"/{index}/_bulk?refresh=wait_for", content=("\n".join(lines) + "\n").encode(),
            headers={"Content-Type": "application/x-ndjson"},
        )
        result.raise_for_status()
        for item in result.json()["items"]:
            action, data = next(iter(item.items()))
            if data["status"] >= 300 and not (action == "delete" and data["status"] == 404):
                raise RuntimeError("Elasticsearch rejected an enum operation.")
    if await indexed_keys(http, index, filters) != expected.keys():
        raise RuntimeError("Elasticsearch enum keys differ after refresh.")


async def lengths(http, index):
    result = await http.post(f"/{index}/_search", json={
        "size": 0, "aggs": {"lengths": {"terms": {"field": "value_length", "size": 120}}},
    })
    result.raise_for_status()
    return {bucket["key"] for bucket in result.json()["aggregations"]["lengths"]["buckets"]}
