from aiomysql import DataError, OperationalError, ProgrammingError
from fastapi import APIRouter, Depends, HTTPException, Request

from retail_chatbi.api.ingest import no_store
from retail_chatbi.auth.sessions import origin, require_knowledge
from retail_chatbi.knowledge.drafts import Draft, validate
from retail_chatbi.knowledge.releases import Conflict
from retail_chatbi.sql.policy import Rejected

router = APIRouter(prefix="/api/v1/admin/knowledge", dependencies=[Depends(no_store)])
mutate = [Depends(origin)]


@router.get("")
async def status(request: Request, principal=Depends(require_knowledge)):
    return await request.app.state.releases.status(principal.tenant_id)


@router.post("/drafts", dependencies=mutate)
async def save(data: Draft, request: Request, principal=Depends(require_knowledge)):
    service = request.app.state
    try:
        check = await validate(data, principal, service.pool, service.settings)
        await service.releases.edit(principal.tenant_id, data.kind, data.id, data.model_dump())
    except Rejected as exc:
        raise HTTPException(422, {"code": exc.code, "message": str(exc)}) from exc
    except (DataError, OperationalError, ProgrammingError) as exc:
        raise HTTPException(422, {"code": "trial_failed", "message": "只读试跑未通过"}) from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    return check


@router.delete("/drafts/{kind}/{name}", dependencies=mutate, status_code=204)
async def delete(kind: str, name: str, request: Request, principal=Depends(require_knowledge)):
    try:
        if not await request.app.state.releases.edit(principal.tenant_id, kind, name):
            raise HTTPException(404, "草稿不存在")
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/releases", dependencies=mutate, status_code=202)
async def release(request: Request, principal=Depends(require_knowledge)):
    try:
        return await request.app.state.releases.enqueue(principal.tenant_id, principal.user)
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/rollback", dependencies=mutate)
async def rollback(request: Request, principal=Depends(require_knowledge)):
    try:
        return await request.app.state.releases.rollback(principal.tenant_id)
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
