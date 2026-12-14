import asyncio
import json
import os

import httpx

from retail_chatbi.config import Settings


async def query(http, thread, question):
    events = []
    async with http.stream("POST", "/api/v1/query/stream",
                           json={"thread_id": thread, "question": question}) as response:
        response.raise_for_status()
        event = ""
        async for line in response.aiter_lines():
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: "):
                data = json.loads(line[6:])
                events.append((event, data))
    assert events and events[-1][0] == "done", events
    assert [p["seq"] for _, p in events] == list(range(1, len(events) + 1)), events
    assert len({p["request_id"] for _, p in events}) == 1
    return dict(events)


async def login(http, user, password):
    result = await http.post("/api/v1/auth/login", json={"username": user, "password": password})
    result.raise_for_status()
    thread = await http.post("/api/v1/threads", json={})
    thread.raise_for_status()
    return thread.json()["thread_id"]


async def main():
    s = Settings()
    origin = s.allowed_origins[0]
    url = os.environ.get("API_URL", origin)
    async with httpx.AsyncClient(base_url=url, headers={"Origin": origin}, timeout=105) as http:
        assert (await http.get("/api/v1/health")).json()["status"] == "ok"
        thread = await login(http, "hq", s.demo_hq_password)
        first = await query(http, thread, "2026年11月净 GMV")
        assert "result" in first and first["result"]["rows"], first
        assert "chart" in first and "insight" in first, first
        next_turn = await query(http, thread, "那华东区呢？")
        assert next_turn["result"]["rows"][0][1] < first["result"]["rows"][0][1], next_turn
        assert (await query(http, thread, "2026年11月净 GMV"))["result"]["cache"] == "exact"
        east_thread = await login(http, "east", s.demo_east_password)
        assert (await http.post("/api/v1/query/stream", json={"thread_id": thread, "question": "订单数"})).status_code == 404
        denied = await query(http, east_thread, "2026年11月华南净 GMV")
        assert denied["error"]["code"] == "scope_denied", denied
        print("SSE, Login, follow-up, cache and regional access: OK")


if __name__ == "__main__":
    asyncio.run(main())
