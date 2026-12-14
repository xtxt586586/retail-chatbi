from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class DataState:
    observed_data_before: date
    complete_data_before: date
    revision: int
    indexed_revision: int


async def read_state(cursor, tenant_id, *, lock=False):
    await cursor.execute(
        "SELECT observed_data_before, complete_data_before, revision, indexed_revision "
        "FROM retail_meta.data_state WHERE tenant_id=%s" + (" FOR UPDATE" if lock else ""),
        (tenant_id,),
    )
    values = await cursor.fetchone()
    if values is None:
        raise RuntimeError("Warehouse data state is missing.")
    return DataState(*values)


async def data_state(pool, tenant_id):
    async with pool.acquire() as conn, conn.cursor() as cursor:
        return await read_state(cursor, tenant_id)
