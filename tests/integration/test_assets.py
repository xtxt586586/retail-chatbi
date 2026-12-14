import os
from datetime import timedelta

import httpx
import pytest

from retail_chatbi.config import Settings

pytestmark = pytest.mark.skipif(os.getenv("INTEGRATION") != "1", reason="Requires running Compose API")


def client(settings):
    origin = settings.allowed_origins[0]
    return httpx.AsyncClient(base_url=os.environ.get("API_URL", origin),
                             headers={"Origin": origin}, timeout=30)


async def sign_in(http, username, password):
    response = await http.post("/api/v1/auth/login", json={"username": username, "password": password})
    response.raise_for_status()


async def test_dashboard_scopes_and_periods():
    settings = Settings()
    reports = {}
    async with client(settings) as http:
        assert (await http.get("/api/v1/dashboard")).status_code == 401
        for role in ("hq", "east", "south"):
            await sign_in(http, role, getattr(settings, f"demo_{role}_password"))
            response = await http.get("/api/v1/dashboard")
            response.raise_for_status()
            assert response.headers["cache-control"] == "no-store"
            reports[role] = response.json()

    for report in reports.values():
        assert report["data_before"] == settings.seed_date.isoformat()
        assert report["period"]["end"] == settings.seed_date.replace(day=1).isoformat()
        assert len(report["trend"]) == 30
        assert report["trend"][0]["label"] == (settings.seed_date - timedelta(days=30)).isoformat()
        assert report["trend"][-1]["label"] == (settings.seed_date - timedelta(days=1)).isoformat()
        assert len(report["metrics"]) == 4
        return_rate = next(metric for metric in report["metrics"] if metric["key"] == "return_rate")
        assert 0 <= return_rate["value"] <= 1
        assert return_rate["period"]["end"] <= (settings.seed_date - timedelta(days=29)).isoformat()
    hq, east, south = (reports[key] for key in ("hq", "east", "south"))
    for index in (0, 1):
        for field in ("value", "previous"):
            assert hq["metrics"][index][field] == pytest.approx(east["metrics"][index][field] + south["metrics"][index][field])
    assert east["metrics"][1]["value"] != south["metrics"][1]["value"]
    assert {item["label"] for item in east["channels"]} == {"天猫", "抖音"}
    assert {item["label"] for item in south["channels"]} == {"天猫", "京东"}
    for total, left, right in zip(hq["trend"], east["trend"], south["trend"], strict=True):
        assert total["label"] == left["label"] == right["label"]
        assert total["value"] == pytest.approx(left["value"] + right["value"])


async def test_catalog_and_preview_metadata_only():
    settings = Settings()
    async with client(settings) as http:
        assert (await http.get("/api/v1/catalog")).status_code == 401
        assert (await http.post("/api/v1/retrieval/preview", json={"question": "净 GMV"})).status_code == 401
        await sign_in(http, "hq", settings.demo_hq_password)
        response = await http.get("/api/v1/catalog")
        response.raise_for_status()
        assert response.headers["cache-control"] == "no-store"
        catalog = response.json()
        assert len(catalog["tables"]) == 8
        assert all(column["description"] for table in catalog["tables"] for column in table["columns"])
        assert {entry["name"]: entry["type"] for table in catalog["tables"] for entry in table["columns"]
                if entry["sensitive"]} == {"buyer_phone": None, "unit_cost": None}
        assert len(catalog["metrics"]) == 4 and catalog["joins"]
        assert catalog["indexes"]["milvus"]["version"]

        await sign_in(http, "east", settings.demo_east_password)
        scoped = (await http.get("/api/v1/catalog")).json()
        assert 0 < scoped["indexes"]["elasticsearch"]["document_count"] < catalog["indexes"]["elasticsearch"]["document_count"]
        body = {"question": "天猫家居类目江南旗舰店与岭南旗舰店净 GMV"}
        assert (await http.post("/api/v1/retrieval/preview", json=body,
                                headers={"Origin": "https://example.invalid"})).status_code == 403
        preview = await http.post("/api/v1/retrieval/preview", json=body)
        preview.raise_for_status()
        assert preview.headers["cache-control"] == "no-store"
        data = preview.json()
        assert set(data) == {"milvus", "elasticsearch", "rrf"}
        assert data["milvus"]["fields"] and data["rrf"]
        enums = {item["value"] for item in data["elasticsearch"]}
        assert {"天猫", "家居", "江南旗舰店"} <= enums
        assert "岭南旗舰店" not in enums
