from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Request
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from retail_chatbi.auth.sessions import client_address, origin
from retail_chatbi.config import Settings


@pytest.mark.parametrize(("peer", "expected"), [
    (("172.29.242.2", 5000), "192.0.2.17"),
    (("172.29.242.3", 5000), "172.29.242.3"),
    (None, "unknown"),
])
async def test_rate_limit_uses_only_trusted_proxy_headers(peer, expected):
    async def app(scope, receive, send):
        assert client_address(Request(scope)) == expected

    proxy = ProxyHeadersMiddleware(app, trusted_hosts="172.29.242.2")
    await proxy({"type": "http", "client": peer, "headers": [(b"x-forwarded-for", b"192.0.2.17")]}, None, None)


@pytest.mark.parametrize("header", ["http://localhost:8080", "http://127.0.0.1:8080"])
def test_default_local_origins(header):
    settings = Settings(_env_file=None, public_origin=Settings.model_fields["public_origin"].default)
    request = Request({"type": "http", "app": SimpleNamespace(state=SimpleNamespace(settings=settings)),
                       "headers": [(b"origin", header.encode())]})
    origin(request)


def test_origins_accept_trimmed_exact_matches():
    settings = Settings(public_origin=" https://first.example, , https://second.example ")
    request = Request({"type": "http", "app": SimpleNamespace(state=SimpleNamespace(settings=settings)),
                       "headers": [(b"origin", b"https://second.example")]})
    origin(request)
    request = Request({"type": "http", "app": request.app,
                       "headers": [(b"origin", b"https://second.example.invalid")]})
    with pytest.raises(HTTPException) as exc:
        origin(request)
    assert exc.value.status_code == 403
