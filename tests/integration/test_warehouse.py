import os

import pytest

from retail_chatbi.config import Settings
from retail_chatbi.sql.database import open_pool
from warehouse.seed.generate import build, digest

pytestmark = pytest.mark.skipif(os.getenv("INTEGRATION") != "1", reason="Requires Compose MySQL")


async def test_seed_manifest_and_read_only_grants():
    config = Settings()
    expected = build(config.seed_number, config.seed_date)
    pool = await open_pool(config)
    try:
        async with pool.acquire() as conn, conn.cursor() as c:
            await c.execute("SELECT digest FROM retail_meta.seed_manifest WHERE tenant_id=1")
            assert (await c.fetchone())[0] == digest(expected)
            for table, records in expected.items():
                await c.execute(f"SELECT COUNT(tenant_id) FROM {table}")
                assert (await c.fetchone())[0] == len(records)
            with pytest.raises(Exception, match="denied"):
                await c.execute("SELECT buyer_phone FROM fact_order LIMIT 1")
    finally:
        pool.close()
        await pool.wait_closed()
