import re

from aiomysql import DictCursor
from datetime import date

from pydantic import BaseModel

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from starlette.datastructures import UploadFile

from retail_chatbi.auth.sessions import origin, require_ingest
from retail_chatbi.ingest.batches import IdempotencyConflict, batches, process, read_batch, transaction
from retail_chatbi.ingest.schema import (
    COLUMNS, MAX_BYTES, BatchTooLarge, InvalidBatch, csv_bytes, shanghai_today,
)
from retail_chatbi.ingest.state import data_state, read_state
from retail_chatbi.sql.policy import Principal

router = APIRouter(prefix="/api/v1/admin/ingest", dependencies=[Depends(require_ingest)])
UPLOAD_ENVELOPE = MAX_BYTES + 65536


def no_store(response: Response):
    response.headers["Cache-Control"] = "no-store"


@router.get("/state", dependencies=[Depends(no_store)])
async def state(request: Request, principal: Principal = Depends(require_ingest)):
    return await data_state(request.app.state.pool, principal.tenant_id)


@router.get("/templates", dependencies=[Depends(no_store)])
async def templates():
    return {"tables": [{"key": key, "columns": columns} for key, columns in COLUMNS.items()]}


@router.get("/templates/{table}.csv")
async def template(table: str):
    if table not in COLUMNS:
        raise HTTPException(404, "导入模板不存在")
    return Response(csv_bytes(table), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{table}.csv"'})


@router.get("/batches", dependencies=[Depends(no_store)])
async def list_batches(request: Request, principal: Principal = Depends(require_ingest),
                       before: int | None = Query(default=None, ge=1)):
    return await batches(request.app.state.writer, principal.tenant_id, before)


@router.get("/batches/{batch_id}", dependencies=[Depends(no_store)])
async def batch_detail(batch_id: str, request: Request, principal: Principal = Depends(require_ingest)):
    async with request.app.state.writer.acquire() as conn, conn.cursor(DictCursor) as cursor:
        batch = await read_batch(cursor, principal.tenant_id, batch_id)
    if batch is None:
        raise HTTPException(404, "批次不存在")
    return batch


async def uploads(request):
    if not request.headers.get("content-type", "").lower().startswith("multipart/form-data"):
        raise HTTPException(415, "请以 multipart/form-data 提交 CSV 文件")
    if int(request.headers.get("content-length") or 0) > UPLOAD_ENVELOPE:
        raise BatchTooLarge
    received = 0

    async def limited_receive():
        nonlocal received
        message = await request.receive()
        received += len(message.get("body", b""))
        if received > UPLOAD_ENVELOPE:
            # Starlette closes its spooled files on a multipart parser error.
            from starlette.formparsers import MultiPartException
            raise MultiPartException("upload_limit")
        return message

    bounded = Request(request.scope, limited_receive)
    try:
        async with bounded.form(max_files=len(COLUMNS), max_fields=0) as form:
            files = []
            total = 0
            for _, upload in form.multi_items():
                if not isinstance(upload, UploadFile):
                    continue
                if total + (upload.size or 0) > MAX_BYTES:
                    raise BatchTooLarge
                data = await upload.read(MAX_BYTES - total + 1)
                total += len(data)
                if total > MAX_BYTES:
                    raise BatchTooLarge
                files.append(((upload.filename or "")[:128], data))
            return files
    except HTTPException as exc:
        if exc.detail == "upload_limit":
            raise BatchTooLarge from exc
        raise HTTPException(422, "无法解析 CSV 上传内容") from exc


async def idempotency_key(value: str = Header(alias="Idempotency-Key")):
    if not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,80}", value):
        raise HTTPException(422, "幂等键格式无效")
    return value


async def submit(request, principal, *, key=None, preview=False, simulate=False):
    try:
        files = None if simulate else await uploads(request)
        service = request.app.state
        result = await process(service.writer, principal, shanghai_today(), files=files, key=key, preview=preview)
        if not preview:
            service.outbox.wakeup.set()
        return result
    except BatchTooLarge as exc:
        raise HTTPException(413, "单批次最多 10 MiB 和 20,000 行") from exc
    except InvalidBatch as exc:
        raise HTTPException(422, {"message": "批次校验未通过", "errors": exc.issues}) from exc
    except IdempotencyConflict as exc:
        raise HTTPException(409, "该幂等键已用于不同内容") from exc


@router.post("/validate", dependencies=[Depends(origin), Depends(no_store)])
async def validate(request: Request, principal: Principal = Depends(require_ingest)):
    return await submit(request, principal, preview=True)


@router.post("/batches", dependencies=[Depends(origin), Depends(no_store)], status_code=201)
async def create(request: Request, principal: Principal = Depends(require_ingest), key: str = Depends(idempotency_key)):
    return await submit(request, principal, key=key)


@router.post("/simulate", dependencies=[Depends(origin), Depends(no_store)], status_code=201)
async def simulate(request: Request, principal: Principal = Depends(require_ingest), key: str = Depends(idempotency_key)):
    return await submit(request, principal, key=key, simulate=True)


class CompleteWatermark(BaseModel):
    complete_data_before: date
    confirmed_sources: set[str]


@router.post("/watermark", dependencies=[Depends(origin), Depends(no_store)])
async def declare_watermark(data: CompleteWatermark, request: Request, principal: Principal = Depends(require_ingest)):
    if data.confirmed_sources != {"fact_order", "fact_order_item", "fact_refund", "fact_ad_daily"}:
        raise HTTPException(422, "请确认订单、明细、退款和投放数据均已补齐")
    tenant = principal.tenant_id
    async with transaction(request.app.state.writer) as conn, conn.cursor() as cursor:
        current = await read_state(cursor, tenant, lock=True)
        if not current.complete_data_before <= data.complete_data_before <= current.observed_data_before:
            raise HTTPException(422, "完整水位只能前移，且不能超过观察水位")
        await cursor.execute(
            "UPDATE retail_meta.data_state SET complete_data_before=%s WHERE tenant_id=%s",
            (data.complete_data_before, tenant),
        )
        return await read_state(cursor, tenant)


@router.post("/batches/{batch_id}/retry", dependencies=[Depends(origin), Depends(no_store)], status_code=202)
async def retry(batch_id: str, request: Request, principal: Principal = Depends(require_ingest)):
    batch, changed = await request.app.state.outbox.retry(principal.tenant_id, batch_id)
    if batch is None:
        raise HTTPException(404, "批次不存在")
    if not changed:
        raise HTTPException(409, "仅同步失败的批次可以重试")
    return batch
