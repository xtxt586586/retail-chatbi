import os

import pytest_asyncio

from eval.snapshot import require_snapshot
from retail_chatbi.config import Settings
from retail_chatbi.sql.database import open_pool
from warehouse.seed.generate import build


@pytest_asyncio.fixture(scope="session", loop_scope="session", autouse=True)
async def evaluation_snapshot():
    if os.getenv("INTEGRATION") != "1":
        return
    settings = Settings()
    pool = await open_pool(settings)
    try:
        await require_snapshot(pool, settings, build(settings.seed_number, settings.seed_date))
    finally:
        pool.close()
        await pool.wait_closed()
