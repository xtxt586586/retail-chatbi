import hashlib
import hmac
import secrets
from dataclasses import asdict

from fastapi import Depends, HTTPException, Request

from retail_chatbi.sql.policy import Principal

SESSION_TTL = 86400
COOKIE = "retail_session"


def origin(request: Request):
    if request.headers.get("origin") not in request.app.state.settings.allowed_origins:
        raise HTTPException(403, "请求来源不受信任")


def client_address(request: Request) -> str:
    # Uvicorn applies forwarded addresses after checking the immediate proxy IP.
    # Without a peer address, keep anonymous requests in the same rate-limit bucket.
    return request.client.host if request.client and request.client.host else "unknown"


def credentials(settings):
    users = {}
    for username, password, region in (
        ("hq", settings.demo_hq_password, ()),
        ("east", settings.demo_east_password, (1,)),
        ("south", settings.demo_south_password, (2,)),
    ):
        salt = secrets.token_bytes(24)
        users[username] = (salt, password_hash(password, salt), Principal(username, 1, region))
    return users


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)


def authenticate(users, username, password):
    candidate = users.get(username)
    salt, expected, principal = candidate or (bytes(24), bytes(64), None)
    value = password_hash(password, salt)
    return principal if hmac.compare_digest(expected, value) else None


async def get_principal(request: Request):
    token = request.cookies.get(COOKIE, "")
    session_key = "retail:session:" + hashlib.sha256(token.encode()).hexdigest()
    username = await request.app.state.redis.get(session_key) if token else None
    if not username or username.decode() not in request.app.state.users:
        raise HTTPException(401, "请先登录")
    return request.app.state.users[username.decode()][2]


def session_key(token):
    return "retail:session:" + hashlib.sha256(token.encode()).hexdigest()


def can_ingest(principal, settings):
    return principal.user == "hq" and not principal.region_ids and settings.warehouse_environment != "evaluation"


def permissions(principal, settings):
    return ["knowledge:publish"] if can_ingest(principal, settings) else []


async def require_knowledge(request: Request, principal: Principal = Depends(get_principal)):
    if "knowledge:publish" not in permissions(principal, request.app.state.settings):
        raise HTTPException(403, "当前账号或环境不允许发布知识")
    return principal


async def require_ingest(request: Request, principal: Principal = Depends(get_principal)):
    if not can_ingest(principal, request.app.state.settings):
        raise HTTPException(403, "当前账号或环境不允许数据接入")
    return principal


def view(principal, settings):
    return {**asdict(principal), "can_ingest": can_ingest(principal, settings),
            "permissions": permissions(principal, settings),
            "scope": {"hq": "总部 · 全部大区", "east": "华东大区", "south": "华南大区"}[principal.user]}
