import asyncio
import os
from datetime import date, timedelta
from uuid import uuid4

import httpx
import pytest

from retail_chatbi.config import Settings
from scripts.smoke import login, query
from retail_chatbi.ingest.schema import csv_bytes, shanghai_today

ROOT = "/api/v1/admin/ingest"
pytestmark = pytest.mark.skipif(
    os.getenv("WAREHOUSE_ENVIRONMENT") != "ingestion_test",
    reason="Requires the isolated ingestion test database",
)


@pytest.fixture
async def admin():
    settings = Settings()
    async with httpx.AsyncClient(base_url=os.getenv("API_URL"), timeout=50,
                                 headers={"Origin": settings.allowed_origins[0]}) as http:
        response = await http.post("/api/v1/auth/login", json={"username": "hq", "password": settings.demo_hq_password})
        response.raise_for_status()
        yield http


def file(table, rows):
    return ("files", (table + ".csv", csv_bytes(table, rows), "text/csv"))


def headers():
    return {"Idempotency-Key": uuid4().hex}


async def test_csv_dependency_order_preview_and_atomic_rollback(admin):
    unique = uuid4()
    scope = {"region_id": 2, "store_id": 1_000_000 + unique.int % 1_000_000_000}
    store = file("dim_store", [{**scope, "store_name": "测试店铺" + unique.hex[:8], "channel": "京东"}])
    order = {**scope, "order_id": unique.int % 1_000_000_000 + 1, "paid_date": date(2026, 12, 11), "status": "已支付"}
    good = [file("fact_order", [order]), store]
    state = (await admin.get(ROOT + "/state")).json()
    response = await admin.post(ROOT + "/validate", files=good)
    assert response.status_code == 200, response.text
    assert response.json()["counts"]["dim_store"]["inserted"] == 1
    after = (await admin.get(ROOT + "/state")).json()
    assert {k: v for k, v in after.items() if k != "indexed_revision"} == {
        k: v for k, v in state.items() if k != "indexed_revision"
    }
    missing = file("fact_order", [{**order, "store_id": 2_100_000_000}])
    invalid = await admin.post(ROOT + "/batches", files=[store, missing], headers=headers())
    assert invalid.status_code == 422, invalid.text
    assert invalid.json()["detail"]["errors"][0]["code"] == "missing_reference"
    assert invalid.json()["detail"]["errors"][0]["line"] == 2
    after = (await admin.get(ROOT + "/state")).json()
    assert {k: v for k, v in after.items() if k != "indexed_revision"} == {
        k: v for k, v in state.items() if k != "indexed_revision"
    }
    key = headers()
    a, b = await asyncio.gather(*(admin.post(ROOT + "/batches", files=good, headers=key) for _ in range(2)))
    assert a.status_code == b.status_code == 201, (a.text, b.text)
    assert a.json()["batch_id"] == b.json()["batch_id"]
    assert a.json()["counts"]["dim_store"]["inserted"] == 1
    assert a.json()["revision"] == state["revision"] + 1
    assert (await admin.post(ROOT + "/batches", files=[store], headers=key)).status_code == 409


async def test_csv_limits_schema_and_origin(admin):
    forbidden = [("files", ("dim_sku.csv", b"sku_id,unit_cost\n1,20\n"))]
    response = await admin.post(ROOT + "/validate", files=forbidden)
    assert response.status_code == 422
    assert response.json()["detail"]["errors"][0]["code"] == "bad_header"
    assert (await admin.post(ROOT + "/simulate", headers={
        **headers(), "Origin": "https://invalid.example",
    })).status_code == 403
    too_many = file("dim_sku", [
        {"sku_id": i, "sku_name": "x", "category": "x", "brand": "x"} for i in range(1, 20002)
    ])
    assert (await admin.post(ROOT + "/validate", files=[too_many])).status_code == 413
    large = [("files", ("dim_sku.csv", b"x" * (10 * 1024 * 1024 + 1)))]
    assert (await admin.post(ROOT + "/validate", files=large)).status_code == 413
    future = file("fact_order", [{
        "region_id": 1, "store_id": 11, "order_id": 10000,
        "paid_date": shanghai_today() + timedelta(days=1), "status": "已支付",
    }])
    response = await admin.post(ROOT + "/validate", files=[future])
    assert response.json()["detail"]["errors"][0]["code"] == "future_date"


async def test_simulation_reuses_ingestion_and_keeps_complete_watermark(admin):
    state = (await admin.get(ROOT + "/state")).json()
    response = await admin.post(ROOT + "/simulate", headers=headers())
    assert response.status_code == 201, response.text
    batch = response.json()
    assert batch["summary"]["store_name"]
    assert batch["summary"]["brand"]
    today = shanghai_today()
    assert today.replace(day=1) <= date.fromisoformat(batch["summary"]["last_day"]) <= today
    assert batch["counts"]["fact_order"]["inserted"] == 2
    after = (await admin.get(ROOT + "/state")).json()
    assert after["revision"] == state["revision"] + 1
    assert after["complete_data_before"] == state["complete_data_before"]
    assert date.fromisoformat(after["observed_data_before"]) > date.fromisoformat(batch["summary"]["last_day"])
    assert (await admin.get(ROOT + "/batches/" + batch["batch_id"])).status_code == 200


async def wait_status(admin, batch, expected):
    url = ROOT + "/batches/" + batch["batch_id"]
    for _ in range(60):
        response = await admin.get(url)
        response.raise_for_status()
        data = response.json()
        if data["status"] == expected:
            return data
        await asyncio.sleep(0.5)
    pytest.fail(f"Wanted {expected}, got {data}")


async def test_watermarks_outbox_replay_and_regional_visibility(admin):
    settings = Settings()
    latest = (await admin.get(ROOT + "/batches")).json()["batches"]
    if latest:
        await wait_status(admin, latest[0], "ready")
    dashboard = (await admin.get("/api/v1/dashboard")).json()
    health = (await admin.get("/api/v1/health")).json()
    index = "/retail-values-v2-" + health["knowledge"]
    async with httpx.AsyncClient(base_url=settings.elastic_url, timeout=15) as elastic:
        response = await elastic.put(index + "/_settings", json={"index.blocks.write": True})
        response.raise_for_status()
        try:
            response = await admin.post(ROOT + "/simulate", headers=headers())
            assert response.status_code == 201, response.text
            batch = response.json()
            failed = await wait_status(admin, batch, "sync_failed")
            assert failed["error_code"] == "enum_sync_failed"
            current = (await admin.get("/api/v1/dashboard")).json()
            assert current["complete_data_before"] == dashboard["complete_data_before"]
            assert current["metrics"] == dashboard["metrics"]
            old = {row["label"]: row["value"] for row in dashboard["trend"]}
            new = {row["label"]: row["value"] for row in current["trend"]}
            first, last = (batch["summary"][field] for field in ("first_day", "last_day"))
            expected_deltas = {first: 498, last: 250} if first != last else {first: 748}
            for day, value in expected_deltas.items():
                assert new[day] - old.get(day, 0) == value
            thread = await login(admin, "hq", settings.demo_hq_password)
            events = await query(admin, thread, "本月各店铺净 GMV")
            assert [batch["summary"]["store_name"], 748] in events["result"]["rows"]
        finally:
            (await elastic.put(index + "/_settings", json={"index.blocks.write": False})).raise_for_status()
    retry = ROOT + "/batches/" + batch["batch_id"] + "/retry"
    assert (await admin.post(retry)).status_code == 202
    assert (await wait_status(admin, batch, "ready"))["attempts"] == 2
    assert (await admin.post(retry)).status_code == 409
    ready = (await admin.get(ROOT + "/state")).json()
    assert ready["revision"] == ready["indexed_revision"] == batch["revision"]

    phrase = "本月" + batch["summary"]["store_name"] + batch["summary"]["brand"] + "净 GMV"
    wanted = {batch["summary"]["store_name"], batch["summary"]["brand"]}
    for role in ("hq", "east", "south"):
        async with httpx.AsyncClient(base_url=os.getenv("API_URL"), timeout=30,
                                     headers={"Origin": settings.allowed_origins[0]}) as client:
            await login(client, role, getattr(settings, f"demo_{role}_password"))
            result = await client.post("/api/v1/retrieval/preview", json={"question": phrase})
            result.raise_for_status()
            seen = {row["value"] for row in result.json()["elasticsearch"]}
            assert wanted <= seen if role in {"hq", "east"} else not (wanted & seen)

    sources = ["fact_order", "fact_order_item", "fact_refund", "fact_ad_daily"]
    assert (await admin.post(ROOT + "/watermark", json={
        "complete_data_before": ready["observed_data_before"], "confirmed_sources": sources[:1],
    })).status_code == 422
    assert (await admin.post(ROOT + "/watermark", json={
        "complete_data_before": "2099-01-01", "confirmed_sources": sources,
    })).status_code == 422
    accepted = await admin.post(ROOT + "/watermark", json={
        "complete_data_before": ready["observed_data_before"], "confirmed_sources": sources,
    })
    assert accepted.status_code == 200
    assert accepted.json()["complete_data_before"] == ready["observed_data_before"]


async def test_rename_removes_only_stale_enum(admin):
    unique = uuid4()
    scope = {"region_id": 1, "store_id": 1_000_000 + unique.int % 1_000_000_000}
    old = "重命名验收旧店" + unique.hex[:8]
    new = "重命名验收新店" + unique.hex[:8]
    for name in (old, new):
        response = await admin.post(ROOT + "/batches", headers=headers(), files=[
            file("dim_store", [{**scope, "store_name": name, "channel": "抖音"}]),
        ])
        assert response.status_code == 201, response.text
        await wait_status(admin, response.json(), "ready")
    result = await admin.post("/api/v1/retrieval/preview", json={"question": old + "与" + new + "净 GMV"})
    result.raise_for_status()
    seen = {row["value"] for row in result.json()["elasticsearch"]}
    assert new in seen and old not in seen
