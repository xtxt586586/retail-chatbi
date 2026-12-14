import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from retail_chatbi.auth.sessions import get_principal, origin
from retail_chatbi.bi.dashboard import summarize
from retail_chatbi.catalog import CATALOG, SCHEMA
from retail_chatbi.graph.details import ENUM_FIELDS
from retail_chatbi.graph.intent import normalize
from retail_chatbi.ingest.state import data_state
from retail_chatbi.sql.policy import Principal

router = APIRouter(prefix="/api/v1")
logger = logging.getLogger("uvicorn.error")
TABLE_LABELS = {
    "dim_region": "经营大区", "dim_store": "渠道店铺", "dim_sku": "商品 SKU",
    "dim_campaign": "投放活动", "fact_order": "支付订单", "fact_order_item": "支付订单明细",
    "fact_refund": "退款售后", "fact_ad_daily": "日度投放表现",
}

def catalog_columns(key, entry):
    descriptions = CATALOG["field_descriptions"]
    return [
        {"name": name, "type": kind, "sensitive": kind is None, "description": descriptions[name]}
        for name, kind in (*SCHEMA[key].items(), *((name, None) for name in entry.get("sensitive", [])))
    ]


class Preview(BaseModel):
    question: str = Field(min_length=1, max_length=200)


@router.get("/dashboard")
async def dashboard(request: Request, response: Response, principal: Principal = Depends(get_principal)):
    response.headers["Cache-Control"] = "no-store"
    try:
        async with asyncio.timeout(25):
            return await summarize(request.app.state, principal)
    except Exception as exc:
        logger.warning("dashboard_failed error_type=%s", type(exc).__name__)
        raise HTTPException(503, "经营指标暂不可用") from exc


@router.get("/catalog")
async def catalog(request: Request, response: Response, principal: Principal = Depends(get_principal)):
    response.headers["Cache-Control"] = "no-store"
    service = request.app.state
    knowledge = await service.knowledge.release_for(service.releases, principal.tenant_id)
    try:
        count = await knowledge.enum_count(principal)
    except Exception as exc:
        logger.warning("catalog_index_failed error_type=%s", type(exc).__name__)
        count = None
    return {
        "version": CATALOG["version"],
        "tables": [
            {"key": key, "label": TABLE_LABELS[key], "kind": "fact" if key.startswith("fact_") else "dimension",
             "grain": entry["grain"], "columns": catalog_columns(key, entry)}
            for key, entry in CATALOG["tables"].items()
        ],
        "joins": [{"from": left, "to": right, "keys": keys} for left, right, keys in CATALOG["joins"]],
        "metrics": [{"key": key, "label": entry["label"], "definition": entry["definition"],
                     "supplement": entry.get("supplement"), "tables": entry["tables"]}
                    for key, entry in knowledge.catalog["metrics"].items()],
        "indexes": {"milvus": {"version": knowledge.version, "collection": knowledge.collection},
                    "elasticsearch": {"document_count": count, "field_count": len(ENUM_FIELDS), "analyzer": "IK"}},
    }


@router.post("/retrieval/preview", dependencies=[Depends(origin)])
async def preview(data: Preview, request: Request, response: Response, principal: Principal = Depends(get_principal)):
    response.headers["Cache-Control"] = "no-store"
    service = request.app.state
    question = data.question.strip()
    if not question:
        raise HTTPException(422, "请输入检索问题")
    key = f"retail:preview_rate:{principal.tenant_id}:{principal.user}"
    async with service.redis.pipeline() as pipe:
        count, _ = await pipe.incr(key).expire(key, 60, nx=True).execute()
    if count > 15:
        raise HTTPException(429, "请稍后再试")
    try:
        current = await data_state(service.pool, principal.tenant_id)
        intent = normalize(question, None, current.observed_data_before)
    except ValueError as exc:
        raise HTTPException(422, "请检查问题中的日期或指标") from exc
    try:
        async with asyncio.timeout(45):
            vector, = await service.models.embed([question])
            knowledge = await service.knowledge.release_for(service.releases, principal.tenant_id)
            ranks = await knowledge.ranked(question, vector, principal, intent, strict_es=True)
    except Exception as exc:
        logger.warning("retrieval_preview_failed error_type=%s", type(exc).__name__)
        raise HTTPException(503, "混合检索暂不可用") from exc
    return {
        "milvus": {"fields": ranks["fields"],
                   "metrics": [CATALOG["metrics"][name]["label"] for name in ranks["metrics"]],
                   "few_shot_count": len(ranks["shots"]), "few_shot_ids": ranks["shots"], "version": knowledge.version},
        "elasticsearch": [{"field": row["field"], "value": row["value"]} for row in ranks["values"]
                          if row["field"] in ENUM_FIELDS and isinstance(row["value"], str) and len(row["value"]) <= 120],
        "rrf": ranks["fused"],
    }
