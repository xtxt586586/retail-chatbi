import asyncio
import json
import logging
from contextlib import asynccontextmanager, suppress

from aiomysql import DictCursor

from retail_chatbi.ingest.batches import read_batch, transaction
from retail_chatbi.ingest.state import read_state

logger = logging.getLogger(__name__)


class Outbox:
    def __init__(self, writer, knowledge):
        self.writer = writer
        self.knowledge = knowledge
        self.wakeup = asyncio.Event()

    @asynccontextmanager
    async def consume(self):
        async with self.writer.acquire() as conn, conn.cursor() as cursor:
            await cursor.execute("UPDATE retail_meta.ingest_batches SET status='committed' WHERE status='syncing'")
        worker = asyncio.create_task(self.run())
        try:
            yield
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker

    async def claim(self):
        async with transaction(self.writer) as conn, conn.cursor() as cursor:
            await cursor.execute(
                "SELECT o.tenant_id,o.revision,o.batch_id,o.payload FROM retail_meta.ingest_outbox o "
                "JOIN retail_meta.data_state s ON s.tenant_id=o.tenant_id AND o.revision=s.indexed_revision+1 "
                "JOIN retail_meta.ingest_batches b ON b.tenant_id=o.tenant_id AND b.batch_id=o.batch_id "
                "WHERE b.status='committed' ORDER BY o.tenant_id LIMIT 1"
            )
            job = await cursor.fetchone()
            if job is not None:
                await cursor.execute(
                    "UPDATE retail_meta.ingest_batches SET status='syncing',attempts=attempts+1,error_code=NULL "
                    "WHERE tenant_id=%s AND batch_id=%s AND status='committed'", (job[0], job[2]),
                )
                if not cursor.rowcount:
                    return None
            return job

    async def sync(self, job):
        tenant, revision, batch, payload = job
        try:
            async with asyncio.timeout(90):
                await self.knowledge.sync_values(tenant, json.loads(payload)["scopes"])
        except Exception as exc:
            logger.warning("enum_sync_failed tenant=%s revision=%s error=%s", tenant, revision, type(exc).__name__)
            async with self.writer.acquire() as conn, conn.cursor() as cursor:
                await cursor.execute(
                    "UPDATE retail_meta.ingest_batches SET status='sync_failed',error_code='enum_sync_failed' "
                    "WHERE tenant_id=%s AND batch_id=%s", (tenant, batch),
                )
            return
        async with transaction(self.writer) as conn, conn.cursor() as cursor:
            await read_state(cursor, tenant, lock=True)
            await cursor.execute(
                "UPDATE retail_meta.data_state SET indexed_revision=%s WHERE tenant_id=%s AND indexed_revision=%s",
                (revision, tenant, revision - 1),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("Outbox revision advanced unexpectedly.")
            await cursor.execute(
                "UPDATE retail_meta.ingest_batches SET status='ready' WHERE tenant_id=%s AND batch_id=%s", (tenant, batch),
            )

    async def run(self):
        while True:
            self.wakeup.clear()
            try:
                job = await self.claim()
                if job is not None:
                    await self.sync(job)
                    continue
            except Exception as exc:
                logger.error("outbox_unavailable error=%s", type(exc).__name__)
                # An interrupted attempt remains replayable while maintaining order.
                try:
                    async with self.writer.acquire() as conn, conn.cursor() as cursor:
                        await cursor.execute(
                            "UPDATE retail_meta.ingest_batches SET status='committed' WHERE status='syncing'"
                        )
                except Exception:
                    logger.warning("outbox_recovery_unavailable")
            with suppress(TimeoutError):
                await asyncio.wait_for(self.wakeup.wait(), timeout=2)

    async def retry(self, tenant, batch_id):
        async with self.writer.acquire() as conn, conn.cursor(DictCursor) as cursor:
            await cursor.execute(
                "UPDATE retail_meta.ingest_batches SET status='committed',error_code=NULL "
                "WHERE tenant_id=%s AND batch_id=%s AND status='sync_failed'", (tenant, batch_id),
            )
            changed = cursor.rowcount == 1
            batch = await read_batch(cursor, tenant, batch_id)
        if changed:
            self.wakeup.set()
        return batch, changed
