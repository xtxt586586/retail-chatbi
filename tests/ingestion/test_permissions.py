import os
from datetime import date

import httpx
import pytest

from retail_chatbi.config import Settings
from retail_chatbi.ingest.database import open_writer
from retail_chatbi.sql.database import open_pool

pytestmark = pytest.mark.skipif(
    os.getenv("WAREHOUSE_ENVIRONMENT") != "ingestion_test",
    reason="Requires the isolated ingestion test database",
)


async def test_separate_column_grants_and_watermarks():
    settings = Settings()
    reader = await open_pool(settings)
    writer = await open_writer(settings)
    try:
        async with reader.acquire() as conn, conn.cursor() as cursor:
            with pytest.raises(Exception, match="denied"):
                await cursor.execute("UPDATE dim_sku SET sku_name=sku_name WHERE sku_id=1")
            with pytest.raises(Exception, match="denied"):
                await cursor.execute("SELECT unit_cost FROM dim_sku")
        async with writer.acquire() as conn, conn.cursor() as cursor:
            await conn.begin()
            try:
                await cursor.execute(
                    "INSERT INTO dim_sku(tenant_id,sku_id,sku_name,category,brand) VALUES(1,9000,'test','家居','test')"
                )
                for sql in ("UPDATE dim_sku SET unit_cost=1 WHERE sku_id=9000",
                            "SELECT buyer_phone FROM fact_order",
                            "DELETE FROM dim_sku WHERE sku_id=9000"):
                    with pytest.raises(Exception, match="denied"):
                        await cursor.execute(sql)
            finally:
                await conn.rollback()
            await cursor.execute("SELECT COUNT(*) FROM dim_sku WHERE sku_id=9000")
            assert await cursor.fetchone() == (0,)
            with pytest.raises(Exception, match="denied"):
                await cursor.execute("ALTER TABLE dim_sku ADD COLUMN no_access INT")
    finally:
        for pool in (reader, writer):
            pool.close()
            await pool.wait_closed()


async def test_admin_dependency():
    settings = Settings()
    async with httpx.AsyncClient(base_url=os.getenv("API_URL"), timeout=20,
                                 headers={"Origin": settings.allowed_origins[0]}) as http:
        url = "/api/v1/admin/ingest/state"
        assert (await http.get(url)).status_code == 401
        for role, status in (("east", 403), ("south", 403), ("hq", 200)):
            response = await http.post("/api/v1/auth/login", json={
                "username": role, "password": getattr(settings, f"demo_{role}_password"),
            })
            assert response.json()["can_ingest"] == (role == "hq")
            result = await http.get(url)
            assert result.status_code == status
        report = result.json()
        assert date.fromisoformat(report["complete_data_before"]) >= settings.seed_date
        assert report["observed_data_before"] >= report["complete_data_before"]
