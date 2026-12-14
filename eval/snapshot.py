from collections import Counter
from datetime import date

from aiomysql import ProgrammingError

from retail_chatbi.catalog import SCHEMA
from warehouse.seed.generate import digest

SEED_NUMBER = 4637
SEED_DATE = date(2026, 12, 13)
PRIVATE_FIELDS = {"dim_sku": "unit_cost", "fact_order": "buyer_phone"}


async def require_snapshot(pool, settings, seed):
    if settings.warehouse_environment != "evaluation":
        raise RuntimeError("Use the isolated Compose project (docker-compose.yml + compose.eval.yml).")
    async with pool.acquire() as connection, connection.cursor() as cursor:
        try:
            await cursor.execute("SELECT environment FROM retail_meta.warehouse_environment WHERE singleton=1")
            marker = await cursor.fetchone()
        except ProgrammingError as exc:
            raise RuntimeError("Evaluation warehouse marker is missing.") from exc
        if marker != ("evaluation",):
            raise RuntimeError("The connected warehouse is not an evaluation database.")
        await cursor.execute("SELECT seed_number, end_date, digest FROM retail_meta.seed_manifest WHERE tenant_id=1")
        if await cursor.fetchone() != (SEED_NUMBER, SEED_DATE, digest(seed)):
            raise RuntimeError("The evaluation seed manifest differs from the golden baseline.")
        await cursor.execute(
            "SELECT observed_data_before, complete_data_before, revision, indexed_revision "
            "FROM retail_meta.data_state WHERE tenant_id=1"
        )
        if await cursor.fetchone() != (SEED_DATE, SEED_DATE, 0, 0):
            raise RuntimeError("The evaluation warehouse has diverged from the seed watermarks.")
        for table, rows in seed.items():
            fields = SCHEMA[table]
            await cursor.execute(f"SELECT {','.join(fields)} FROM {table}")
            actual = Counter(await cursor.fetchall())
            expected = Counter(row[:-1] if table in PRIVATE_FIELDS else row for row in rows)
            if actual != expected:
                raise RuntimeError(f"The evaluation snapshot differs in {table}.")
