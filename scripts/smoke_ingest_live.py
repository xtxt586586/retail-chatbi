import asyncio
import json
import os
from uuid import uuid4

import httpx

from retail_chatbi.config import Settings
from scripts.smoke import login, query

ROOT = "/api/v1/admin/ingest"


async def response_json(response):
    response.raise_for_status()
    return response.json()


async def wait_for_sync(http, batch):
    for _ in range(45):
        current = await response_json(await http.get(ROOT + "/batches/" + batch["batch_id"]))
        if current["status"] == "ready":
            return current
        if current["status"] == "sync_failed":
            raise RuntimeError("Enum synchronization failed for " + batch["batch_id"])
        await asyncio.sleep(1)
    raise RuntimeError("Enum synchronization timed out for " + batch["batch_id"])


async def main():
    settings = Settings()
    if settings.model_mode != "live" or settings.warehouse_environment != "interactive":
        raise SystemExit("Use the interactive stack in Live mode.")
    origin = settings.allowed_origins[0]
    async with httpx.AsyncClient(base_url=os.getenv("API_URL", origin), headers={"Origin": origin}, timeout=105) as http:
        thread = await login(http, "hq", settings.demo_hq_password)
        before = await response_json(await http.get("/api/v1/dashboard"))
        batch = await response_json(await http.post(ROOT + "/simulate", headers={"Idempotency-Key": uuid4().hex}))
        print("Committed simulation", batch["batch_id"], batch["summary"]["store_name"], flush=True)
        after = await response_json(await http.get("/api/v1/dashboard"))
        assert before["complete_data_before"] == after["complete_data_before"]
        assert before["metrics"] == after["metrics"]
        old = {row["label"]: row["value"] for row in before["trend"]}
        new = {row["label"]: row["value"] for row in after["trend"]}
        first, last = (batch["summary"][key] for key in ("first_day", "last_day"))
        days = {first: 498, last: 250} if first != last else {first: 748}
        assert all(abs(new[day] - old.get(day, 0) - change) < 0.001 for day, change in days.items())
        batch = await wait_for_sync(http, batch)
        store, brand = (batch["summary"][key] for key in ("store_name", "brand"))
        preview = await response_json(await http.post("/api/v1/retrieval/preview", json={"question": store + brand}))
        assert {store, brand} <= {row["value"] for row in preview["elasticsearch"]}, preview
        events = await query(http, thread, f"本月只看{store}的净 GMV，汇总为单值")
        detail = events["detail"]
        assert detail["audit"]["status"] == "passed", detail
        assert detail["sql_source"] == "model", detail
        assert store in {row["value"] for row in detail["retrieval"]["enums"]}, detail
        rows = events["result"]["rows"]
        assert len(rows) == 1 and abs(float(rows[0][-1]) - 748) < 0.001, rows
        print(json.dumps({"batch": batch["batch_id"], "status": batch["status"], "store": store,
                          "brand": brand, "trend_deltas": days, "net_gmv": rows[0][-1],
                          "sql_source": detail["sql_source"], "audit": detail["audit"],
                          "repairs": detail["repairs"], "models": [settings.sql_model, settings.embedding_model]},
                         ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
