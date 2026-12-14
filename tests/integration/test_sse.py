import os

import httpx
import pytest

from retail_chatbi.api.history import History
from retail_chatbi.config import Settings
from scripts.smoke import login, main, query
from redis.asyncio import Redis


pytestmark = pytest.mark.skipif(os.getenv("INTEGRATION") != "1", reason="Requires running Compose API")


async def test_delete_owned_thread_and_checkpoints():
    settings = Settings()
    origin = settings.allowed_origins[0]
    url = os.environ.get("API_URL", origin)
    async with httpx.AsyncClient(base_url=url, headers={"Origin": origin}, timeout=105) as http:
        assert (await http.delete("/api/v1/threads/00000000-0000-4000-8000-000000000000")).status_code == 401
        thread = await login(http, "east", settings.demo_east_password)
        path = f"/api/v1/threads/{thread}"
        question = {"thread_id": thread, "question": "2026年11月华东逐日净 GMV"}
        assert (await query(http, thread, question["question"]))["detail"]["outcome"] == "success"
        assert (await http.delete(path, headers={"Origin": "https://untrusted.example"})).status_code == 403

        async with Redis.from_url(settings.redis_url) as redis:
            history = History(redis, "1:east")
            pattern = f"*:1:east:{thread}:*"
            keys = [key async for key in redis.scan_iter(match=pattern)]
            assert all(any(key.startswith(prefix) for key in keys)
                       for prefix in (b"checkpoint:", b"checkpoint_write:", b"checkpoint_latest:", b"write_keys_zset:"))
            async with history.lock(thread):
                assert (await http.delete(path)).status_code == 409
                await login(http, "south", settings.demo_south_password)
                assert (await http.delete(path)).status_code == 404
                assert await redis.exists(*keys) == len(keys)
                await login(http, "east", settings.demo_east_password)
                assert (await http.post("/api/v1/query/stream", json=question)).status_code == 409

            response = await http.delete(path)
            assert response.status_code == 204 and not response.content
            assert not await redis.exists(history.owner_key(thread), history.summary_key(thread))
            assert await redis.zscore(history.index, str(thread)) is None
            assert not [key async for key in redis.scan_iter(match=pattern)]
        assert (await http.get(path)).status_code == 404
        assert (await http.delete(path)).status_code == 404
        assert (await http.post("/api/v1/query/stream", json=question)).status_code == 404
        assert all(item["thread_id"] != thread for item in (await http.get("/api/v1/threads")).json()["threads"])


async def test_sse_security_memory_and_cache():
    await main()


async def test_login_checks_configured_origins_through_nginx():
    settings = Settings()
    url = os.environ.get("API_URL", settings.allowed_origins[0])
    async with httpx.AsyncClient(base_url=url) as http:
        data = {"username": "east", "password": settings.demo_east_password}
        denied = await http.post("/api/v1/auth/login", json=data, headers={"Origin": "https://untrusted.example"})
        assert denied.status_code == 403
        for origin in settings.allowed_origins:
            response = await http.post("/api/v1/auth/login", json=data, headers={"Origin": origin})
            assert response.status_code == 200
            assert response.json()["region_ids"] == [1]


async def test_sse_audit_and_owner_history():
    settings = Settings()
    origin = settings.allowed_origins[0]
    url = os.environ.get("API_URL", origin)
    async with httpx.AsyncClient(base_url=url, headers={"Origin": origin}, timeout=105) as http:
        assert (await http.get("/api/v1/threads")).status_code == 401
        thread = await login(http, "east", settings.demo_east_password)
        path = f"/api/v1/threads/{thread}"
        assert (await http.get(path)).json()["turns"] == []

        denied = (await query(http, thread, "2026年11月华南净 GMV"))["detail"]
        assert denied["intent"]["regions"] == ["华东"]
        assert denied["audit"] == {"status": "blocked", "estimated_scan": None}
        assert denied["sql"] is None and denied["retrieval"] is None
        assert set(denied["timings_ms"]) == {"rewrite"}

        custom = (await query(http, thread, "2026年11月天猫渠道家居类目的支付订单数，按店铺取前 3"))["detail"]
        assert {"dim_store", "dim_sku"} <= set(custom["retrieval"]["tables"])
        assert {"天猫", "家居"} <= {entry["value"] for entry in custom["retrieval"]["enums"]}
        assert "岭南旗舰店" not in {entry["value"] for entry in custom["retrieval"]["enums"]}
        assert custom["retrieval"]["few_shot_count"] > 0
        assert custom["outcome"] == "failed" and custom["sql"] is None

        question = "2026年11月华东逐日净 GMV"
        first = (await query(http, thread, question))["detail"]
        assert first["intent"] == {
            "metric": "net_gmv", "group": "day", "period": {"start": "2026-11-01", "end": "2026-12-01"},
            "regions": ["华东"],
        }
        assert first["audit"]["status"] == "passed" and first["audit"]["estimated_scan"] >= 0
        assert first["sql_source"] in {"template", "cache"}
        assert ":scope_tenant" in first["sql"] and ":scope_region_0" in first["sql"]
        assert "2026-11-01" not in first["sql"]
        assert "audit_execute" in first["timings_ms"]
        cached = (await query(http, thread, question))["detail"]
        assert cached["sql_source"] == "cache" and cached["retrieval"] is None

        listed = (await http.get("/api/v1/threads")).json()["threads"]
        entry = next(item for item in listed if item["thread_id"] == thread)
        assert entry["first_turn"]["question"] == "2026年11月华南净 GMV"
        assert "detail" not in entry["first_turn"] and "result" not in entry["first_turn"]
        summary = await http.get(path)
        assert summary.headers["Cache-Control"] == "no-store"
        turns = summary.json()["turns"]
        assert [turn["outcome"] for turn in turns] == ["blocked", "failed", "success", "success"]
        assert turns[0]["detail"]["sql"] is None and "result" not in turns[0]
        assert turns[2]["question"] == question
        assert turns[2]["detail"]["sql"] == first["sql"]
        assert len(turns[2]["result"]["rows"]) == 30
        assert turns[2]["chart"]["series"][0]["type"] == "line" and turns[2]["insight"]

        await login(http, "south", settings.demo_south_password)
        assert (await http.get(path)).status_code == 404
        assert all(item["thread_id"] != thread for item in (await http.get("/api/v1/threads")).json()["threads"])

        async with Redis.from_url(settings.redis_url) as redis:
            await redis.pexpire(History.owner_key(thread.encode()), 1)
        await login(http, "east", settings.demo_east_password)
        assert (await http.get(path)).status_code == 404
        assert all(item["thread_id"] != thread for item in (await http.get("/api/v1/threads")).json()["threads"])
