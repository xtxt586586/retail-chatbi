import hashlib
import json
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import timedelta
from uuid import uuid4

from aiomysql import DictCursor, IntegrityError

from retail_chatbi.catalog import CATALOG
from retail_chatbi.ingest.schema import COLUMNS, DATES, KEYS, InvalidBatch, parse_files
from retail_chatbi.ingest.simulation import simulation_files
from retail_chatbi.ingest.state import read_state

BATCH_FIELDS = "batch_id, actor, source, revision, status, counts, summary, error_code, attempts, created_at, updated_at"


class IdempotencyConflict(Exception):
    pass


@asynccontextmanager
async def transaction(pool):
    async with pool.acquire() as conn:
        try:
            await conn.begin()
            yield conn
            await conn.commit()
        except BaseException:
            try:
                await conn.rollback()
            except Exception:
                conn.close()
            raise


def content_hash(files):
    digest = hashlib.sha256()
    for filename, body in sorted(files):
        for part in (filename.encode("utf-8"), body):
            digest.update(len(part).to_bytes(8, "big"))
            digest.update(part)
    return digest.hexdigest()


def public_batch(row):
    if row:
        for column in ("counts", "summary"):
            row[column] = json.loads(row[column])
    return row


async def read_batch(cursor, tenant_id, batch_id):
    await cursor.execute(
        f"SELECT {BATCH_FIELDS} FROM retail_meta.ingest_batches WHERE tenant_id=%s AND batch_id=%s",
        (tenant_id, batch_id),
    )
    return public_batch(await cursor.fetchone())


async def batches(pool, tenant_id, before):
    async with pool.acquire() as conn, conn.cursor(DictCursor) as cursor:
        sql = f"SELECT {BATCH_FIELDS} FROM retail_meta.ingest_batches WHERE tenant_id=%s"
        params = (tenant_id,)
        if before is not None:
            sql += " AND revision < %s"
            params += (before,)
        await cursor.execute(sql + " ORDER BY revision DESC LIMIT 31", params)
        rows = [public_batch(row) for row in await cursor.fetchall()]
    return {"batches": rows[:30], "before": rows[29]["revision"] if len(rows) == 31 else None}


def where(keys):
    return " AND ".join(f"{name}=%s" for name in ("tenant_id", *keys))


def params(row, columns):
    return tuple(row.values[key] for key in columns)


async def write_row(cursor, tenant, row):
    keys = KEYS[row.table]
    columns = [column for column in COLUMNS[row.table] if column not in keys]
    condition = where(keys)
    identity = (tenant, *row.key)
    await cursor.execute(
        f"SELECT {','.join(columns)} FROM {row.table} WHERE {condition}", identity
    )
    before = await cursor.fetchone()
    values = params(row, columns)
    if before == values:
        return "unchanged"
    try:
        if before is None:
            all_columns = ("tenant_id", *COLUMNS[row.table])
            placeholders = ",".join(["%s"] * len(all_columns))
            await cursor.execute(
                f"INSERT INTO {row.table} ({','.join(all_columns)}) VALUES({placeholders})",
                (tenant, *params(row, COLUMNS[row.table])),
            )
            return "inserted"
        assignments = ",".join(f"{column}=%s" for column in columns)
        await cursor.execute(f"UPDATE {row.table} SET {assignments} WHERE {condition}", (*values, *identity))
        return "updated"
    except IntegrityError as exc:
        if exc.args[0] == 1452:
            raise InvalidBatch([row.error("missing_reference")]) from exc
        raise


async def check_consistency(cursor, tenant, row):
    table = row.table
    values = row.values
    if table == "fact_order":
        await cursor.execute(
            f"SELECT 1 FROM fact_order_item WHERE {where(KEYS['fact_order'])} AND paid_date != %s LIMIT 1",
            (tenant, *row.key, values["paid_date"]),
        )
        if await cursor.fetchone():
            raise InvalidBatch([row.error("order_date", "paid_date")])
    if table not in {"fact_order_item", "fact_refund"}:
        return
    order_keys = KEYS["fact_order"]
    item_keys = KEYS["fact_order_item"]
    await cursor.execute(f"SELECT paid_date FROM fact_order WHERE {where(order_keys)}",
                         (tenant, *params(row, order_keys)))
    paid_date, = await cursor.fetchone()
    await cursor.execute(f"SELECT paid_date, paid_amount FROM fact_order_item WHERE {where(item_keys)}",
                         (tenant, *params(row, item_keys)))
    item_date, paid_amount = await cursor.fetchone()
    if paid_date != item_date:
        raise InvalidBatch([row.error("order_date", "paid_date")])
    await cursor.execute(
        f"SELECT MIN(success_date),COALESCE(SUM(refund_amount),0) FROM fact_refund WHERE {where(item_keys)} "
        "AND refund_status='成功'", (tenant, *params(row, item_keys)),
    )
    first, refunded = await cursor.fetchone()
    if first and first < paid_date:
        raise InvalidBatch([row.error("refund_before_order", "success_date" if table == "fact_refund" else "paid_date")])
    if refunded > paid_amount:
        raise InvalidBatch([row.error("refund_amount", "refund_amount" if table == "fact_refund" else "paid_amount")])


async def process(pool, principal, today, *, files=None, key=None, preview=False):
    source = "simulate" if files is None else "csv"
    signature = "simulate-v1" if files is None else content_hash(files)
    digest = hashlib.sha256(signature.encode()).hexdigest()
    tenant = principal.tenant_id
    async with transaction(pool) as conn:
        async with conn.cursor() as cursor:
            state = await read_state(cursor, tenant, lock=True)
        if key is not None:
            async with conn.cursor(DictCursor) as cursor:
                await cursor.execute(
                    f"SELECT content_hash,{BATCH_FIELDS} FROM retail_meta.ingest_batches "
                    "WHERE tenant_id=%s AND idempotency_key=%s", (tenant, key),
                )
                existing = await cursor.fetchone()
                if existing:
                    if existing.pop("content_hash") != digest:
                        raise IdempotencyConflict
                    return public_batch(existing)
        summary = {}
        if files is None:
            files, summary = simulation_files(state, today)
        rows = parse_files(files, today)
        latest = max((value for row in rows for column, value in row.values.items()
                      if column in DATES and value is not None), default=None)
        observed = max(state.observed_data_before, latest + timedelta(days=1)) if latest else state.observed_data_before
        counts = defaultdict(lambda: {"inserted": 0, "updated": 0, "unchanged": 0})
        affected = set()
        async with conn.cursor() as cursor:
            for row in rows:
                action = await write_row(cursor, tenant, row)
                counts[row.table][action] += 1
                if action != "unchanged":
                    if row.table in CATALOG["enum_fields"]:
                        affected.add((row.table, row.values.get("region_id", 0)))
                    if row.table == "fact_order_item":
                        affected.add(("dim_sku", 0))
            for row in rows:
                await check_consistency(cursor, tenant, row)
            if preview:
                await conn.rollback()
                return {"counts": counts, "observed_data_before": observed, "rows": len(rows)}
            batch_id, revision = uuid4().hex, state.revision + 1
            summary["rows"] = len(rows)
            if latest:
                summary["latest_business_day"] = latest.isoformat()
            await cursor.execute(
                "INSERT INTO retail_meta.ingest_batches "
                "(tenant_id,batch_id,idempotency_key,content_hash,actor,source,revision,counts,summary) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (tenant, batch_id, key, digest, principal.user, source, revision,
                 json.dumps(counts), json.dumps(summary, ensure_ascii=False)),
            )
            await cursor.execute(
                "INSERT INTO retail_meta.ingest_outbox(tenant_id,revision,batch_id,event_type,payload) "
                "VALUES (%s,%s,%s,'enum.changed',%s)",
                (tenant, revision, batch_id, json.dumps({"scopes": sorted(affected)})),
            )
            await cursor.execute(
                "UPDATE retail_meta.data_state SET observed_data_before=%s, revision=%s WHERE tenant_id=%s",
                (observed, revision, tenant),
            )
        async with conn.cursor(DictCursor) as cursor:
            return await read_batch(cursor, tenant, batch_id)
