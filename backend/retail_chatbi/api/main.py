import asyncio
import json
import logging
import secrets
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from datetime import datetime
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from langgraph.checkpoint.redis.aio import AsyncRedisSaver
from pydantic import BaseModel, Field
from redis.asyncio import Redis
from redis.exceptions import LockNotOwnedError

from retail_chatbi.api import assets, ingest, knowledge
from retail_chatbi.api.history import History
from retail_chatbi.auth.sessions import (
    COOKIE, SESSION_TTL, authenticate, client_address, credentials, get_principal, origin, session_key, view,
)
from retail_chatbi.cache.templates import Templates
from retail_chatbi.config import Settings
from retail_chatbi.graph.workflow import Context, build_graph
from retail_chatbi.graph.details import public_detail
from retail_chatbi.ingest.database import open_writer
from retail_chatbi.ingest.outbox import Outbox
from retail_chatbi.ingest.state import data_state
from retail_chatbi.knowledge.releases import Releases
from retail_chatbi.knowledge.store import open_writer as open_knowledge_writer
from retail_chatbi.models.client import Models
from retail_chatbi.retrieval.index import Knowledge
from retail_chatbi.sql.database import open_pool
from retail_chatbi.sql.policy import Rejected
from retail_chatbi.telemetry.trace import Trace

logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = app.state.settings = Settings()
    app.state.redis = Redis.from_url(settings.redis_url)
    app.state.users = await asyncio.to_thread(credentials, settings)
    app.state.models = Models(settings)
    app.state.pool = await open_pool(settings)
    app.state.knowledge = Knowledge(settings, app.state.models, app.state.pool)
    writer = None
    knowledge_writer = None
    try:
        if settings.warehouse_environment != "evaluation":
            writer = await open_writer(settings)
        app.state.writer = writer
        await app.state.knowledge.prepare()
        app.state.releases = None
        if writer is not None:
            knowledge_writer = await open_knowledge_writer(settings)
            app.state.releases = Releases(knowledge_writer, app.state.knowledge)
            await app.state.releases.initialize()
            await app.state.releases.current(1)
        app.state.templates = Templates(app.state.redis, settings, app.state.knowledge.version)
        async with AsyncRedisSaver.from_conn_string(settings.redis_url, ttl={"default_ttl": 1440}) as saver:
            await saver.asetup()
            app.state.saver = saver
            app.state.graph = build_graph(saver)
            async with AsyncExitStack() as stack:
                if writer is not None:
                    app.state.outbox = Outbox(writer, app.state.knowledge)
                    await stack.enter_async_context(app.state.outbox.consume())
                    await stack.enter_async_context(app.state.releases.consume())
                yield
    finally:
        if knowledge_writer is not None:
            knowledge_writer.close()
            await knowledge_writer.wait_closed()
        if writer is not None:
            writer.close()
            await writer.wait_closed()
        await app.state.knowledge.close()
        await app.state.models.http.aclose()
        await app.state.redis.aclose()
        app.state.pool.close()
        await app.state.pool.wait_closed()


app = FastAPI(title="电商运营自助 BI 与经营分析平台", lifespan=lifespan)
app.include_router(assets.router)
app.include_router(ingest.router)
app.include_router(knowledge.router)


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=32)
    password: str = Field(min_length=1, max_length=128)


class Question(BaseModel):
    thread_id: UUID
    question: str = Field(min_length=1, max_length=600)


@app.get("/api/v1/health")
async def health(request: Request):
    service = request.app.state
    async with service.pool.acquire() as conn, conn.cursor() as cursor:
        await cursor.execute("SELECT 1")
    if not await service.redis.ping():
        raise HTTPException(503, "会话存储不可用")
    current = await data_state(service.pool, 1)
    return {"status": "ok", "knowledge": service.knowledge.version,
            "data_before": current.observed_data_before}


@app.post("/api/v1/auth/login", dependencies=[Depends(origin)])
async def login(data: Login, request: Request, response: Response):
    redis = request.app.state.redis
    rate_key = "retail:login_fail:" + client_address(request)
    if int(await redis.get(rate_key) or 0) >= 20:
        raise HTTPException(429, "请稍后再试")
    principal = await asyncio.to_thread(authenticate, request.app.state.users, data.username, data.password)
    if not principal:
        async with redis.pipeline() as pipe:
            await pipe.incr(rate_key).expire(rate_key, 120).execute()
        raise HTTPException(401, "账号或密码错误")
    old = request.cookies.get(COOKIE)
    if old:
        await redis.delete(session_key(old))
    token = secrets.token_urlsafe(32)
    await redis.set(session_key(token), principal.user, ex=SESSION_TTL)
    response.set_cookie(COOKIE, token, max_age=SESSION_TTL, httponly=True, samesite="strict",
                        secure=request.app.state.settings.secure_cookie, path="/")
    response.headers["Cache-Control"] = "no-store"
    return view(principal, request.app.state.settings)


@app.get("/api/v1/auth/me")
async def me(request: Request, principal=Depends(get_principal)):
    return view(principal, request.app.state.settings)


@app.post("/api/v1/auth/logout", dependencies=[Depends(origin)])
async def logout(request: Request, response: Response, principal=Depends(get_principal)):
    await request.app.state.redis.delete(session_key(request.cookies[COOKIE]))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@app.post("/api/v1/threads", dependencies=[Depends(origin)], status_code=201)
async def new_thread(request: Request, principal=Depends(get_principal)):
    thread = uuid4()
    await History(request.app.state.redis, owner(principal)).create(thread)
    return {"thread_id": thread}


@app.get("/api/v1/threads")
async def list_threads(request: Request, response: Response, principal=Depends(get_principal)):
    response.headers["Cache-Control"] = "no-store"
    return {"threads": await History(request.app.state.redis, owner(principal)).list()}


@app.get("/api/v1/threads/{thread_id}")
async def get_thread(thread_id: UUID, request: Request, response: Response, principal=Depends(get_principal)):
    history = await History(request.app.state.redis, owner(principal)).get(thread_id)
    if history is None:
        raise HTTPException(404, "会话不存在")
    response.headers["Cache-Control"] = "no-store"
    return history


def owner(principal):
    return f"{principal.tenant_id}:{principal.user}"


async def acquire_thread(history: History, thread_id: UUID):
    if not await history.owns(thread_id):
        raise HTTPException(404, "会话不存在")
    lock = history.lock(thread_id)
    if not await lock.acquire(blocking=False):
        raise HTTPException(409, "该会话正在处理，请稍后再试")
    try:
        if not await history.owns(thread_id):
            raise HTTPException(404, "会话不存在")
    except BaseException:
        with suppress(LockNotOwnedError):
            await lock.release()
        raise
    return lock


@app.delete("/api/v1/threads/{thread_id}", dependencies=[Depends(origin)], status_code=204)
async def delete_thread(thread_id: UUID, request: Request, principal=Depends(get_principal)):
    service = request.app.state
    history = History(service.redis, owner(principal))
    lock = await acquire_thread(history, thread_id)
    try:
        async with asyncio.timeout(30):
            await history.delete(thread_id, service.saver)
    except TimeoutError:
        raise HTTPException(503, "会话清理超时，请重试") from None
    finally:
        with suppress(LockNotOwnedError):
            await lock.release()


@app.post("/api/v1/query/stream", dependencies=[Depends(origin)])
async def stream(data: Question, request: Request, principal=Depends(get_principal)):
    service = request.app.state
    history = History(service.redis, owner(principal))
    lock = await acquire_thread(history, data.thread_id)
    request_id = uuid4().hex

    async def events():
        queue = asyncio.Queue()
        trace = Trace(request_id, service.models.http, service.settings)
        seq = 0
        message = None

        async def send(kind, body):
            nonlocal message
            if kind in {"clarification", "error"}:
                message = body["message"]
            await queue.put((kind, body))

        async def run():
            today = (service.settings.seed_date if service.settings.warehouse_environment == "evaluation" else
                     datetime.now(ZoneInfo("Asia/Shanghai")).date())
            context = Context(data.question.strip(), principal, today, service, send, trace)
            outcome, blocked, scan = "failed", False, None
            try:
                async with asyncio.timeout(100):
                    context.data_state = await data_state(service.pool, principal.tenant_id)
                    context.catalog_snapshot = await service.knowledge.release_for(service.releases, principal.tenant_id)
                    await service.redis.expire(history.owner_key(data.thread_id), SESSION_TTL)
                    await service.graph.ainvoke({}, context=context,
                                                config={"configurable": {"thread_id": owner(principal) + ":" + str(data.thread_id)}})
                outcome = "success" if context.result else "clarification"
            except Rejected as exc:
                blocked = exc.blocked
                outcome = "blocked" if blocked else "failed"
                scan = exc.scan
                await send("error", {"code": exc.code, "message": str(exc)})
            except TimeoutError:
                await send("error", {"code": "request_timeout", "message": "问数请求超时"})
            except Exception as exc:
                logger.error("query_failed trace_id=%s error_type=%s", request_id, type(exc).__name__)
                await send("error", {"code": "service_error", "message": "问数服务暂不可用"})
            detail = public_detail(context, outcome=outcome, blocked=blocked, scan=scan,
                                   scan_budget=service.settings.scan_budget)
            await send("detail", detail)
            try:
                await history.record(data.thread_id, request_id, detail, context, message)
            except Exception as exc:
                logger.warning("history_write_failed trace_id=%s error_type=%s", request_id, type(exc).__name__)
            await send("done", {})
            await trace.publish()

        task = asyncio.create_task(run())
        try:
            while True:
                try:
                    kind, body = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    yield ": heartbeat\n\n"
                    continue
                seq += 1
                payload = {"request_id": request_id, "seq": seq, **body}
                yield f"event: {kind}\ndata: {json.dumps(payload, ensure_ascii=False, allow_nan=False)}\n\n"
                if kind == "done":
                    await task
                    break
        finally:
            if not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            with suppress(LockNotOwnedError):
                await lock.release()

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no",
                                      "X-Request-ID": request_id})
