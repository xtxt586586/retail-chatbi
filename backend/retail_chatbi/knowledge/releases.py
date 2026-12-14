import asyncio
import json
import logging
from contextlib import asynccontextmanager, suppress
from uuid import uuid4

from aiomysql import DictCursor
from pydantic import TypeAdapter

from retail_chatbi.catalog import CATALOG
from retail_chatbi.ingest.batches import transaction
from retail_chatbi.knowledge.drafts import Draft, validate
from retail_chatbi.knowledge.store import DRAFT, encode, fingerprint, get_doc, get_drafts, get_release, pointer, put_doc
from retail_chatbi.sql.policy import Principal, Rejected

logger = logging.getLogger(__name__)
draft_type = TypeAdapter(Draft)


class Conflict(Exception):
    pass


class Releases:
    def __init__(self, writer, base):
        self.writer, self.base = writer, base
        s = base.settings
        self.embedding = fingerprint([s.model_mode, s.embedding_model, s.embedding_dim, s.embedding_base_url])
        self.cache = {}
        self.wakeup = asyncio.Event()

    def compatible(self, row):
        return bool(row and row["status"] == "ready" and row["embedding_fingerprint"] == self.embedding
                    and row["catalog_version"] == CATALOG["version"] and row["es_index"] == self.base.index)

    async def insert(self, cursor, tenant, version, parent, collection, checksum, status, actor, checks):
        s = self.base.settings
        await cursor.execute(
            "INSERT INTO knowledge_releases(tenant_id,release_id,catalog_version,parent_version,embedding_fingerprint,"
            "embedding_model,embedding_dimension,milvus_collection,es_index,fingerprint,status,actor,validation) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (tenant, version, CATALOG["version"], parent, self.embedding, s.embedding_model, s.embedding_dim,
             collection, self.base.index, checksum, status, actor, encode(checks)),
        )

    async def initialize(self):
        # Rebuild published administrator edits on the bundled catalog after an upgrade.
        async with self.writer.acquire() as conn, conn.cursor(DictCursor) as cursor:
            state = await pointer(cursor, 1)
            active = await get_release(cursor, 1, state["active_version"]) if state else None
            if self.compatible(active):
                return
            old_catalog = await get_doc(cursor, 1, active["release_id"], "release") if active else None
        catalog = CATALOG
        version, collection = self.base.version, self.base.collection
        if old_catalog:
            online = {example["id"]: example for example in old_catalog["examples"] if example.get("online")}
            metrics = {key: dict(metric) for key, metric in CATALOG["metrics"].items()}
            for key, metric in metrics.items():
                if supplement := old_catalog["metrics"].get(key, {}).get("supplement"):
                    metric["supplement"] = supplement
            catalog = {**CATALOG, "metrics": metrics, "examples": list({
                **{example["id"]: example for example in CATALOG["examples"]}, **online,
            }.values())}
            if catalog != CATALOG:
                version = "upgrade_" + fingerprint([self.base.version, catalog])[:32]
                collection = "retail_" + version
                snapshot = self.base.snapshot(version, collection, catalog)
                await snapshot._publish_vectors(lambda *_: None)
                await snapshot.verify_vectors(example_ids=set(online))
        async with transaction(self.writer) as conn, conn.cursor(DictCursor) as cursor:
            if await pointer(cursor, 1, lock=True) != state:
                raise Conflict("启动期间知识版本已变化")
            checksum = fingerprint(catalog)
            if not await get_release(cursor, 1, version):
                await self.insert(cursor, 1, version, active["release_id"] if active else None, collection,
                                  checksum, "ready", "bootstrap", {"embedding_dimension": self.base.settings.embedding_dim})
                await put_doc(cursor, 1, version, "release", "snapshot", catalog)
            await cursor.execute(
                "INSERT INTO index_state(tenant_id,active_version,fingerprint,switched_at,switch_generation) "
                "VALUES(1,%s,%s,CURRENT_TIMESTAMP(6),1) AS incoming ON DUPLICATE KEY UPDATE "
                "previous_version=NULL,active_version=incoming.active_version,fingerprint=incoming.fingerprint,"
                "switched_at=incoming.switched_at,switch_generation=index_state.switch_generation+1",
                (version, checksum),
            )

    async def snapshot(self, cursor, tenant, state):
        version, generation = state["active_version"], state["switch_generation"]
        key = tenant, generation
        if key not in self.cache:
            row = await get_release(cursor, tenant, version)
            catalog = await get_doc(cursor, tenant, version, "release")
            if not self.compatible(row) or catalog is None or fingerprint(catalog) != state["fingerprint"]:
                raise RuntimeError("Active knowledge metadata is inconsistent")
            snapshot = self.base.snapshot(version, row["milvus_collection"], catalog, generation)
            await asyncio.to_thread(snapshot.milvus.load_collection, snapshot.collection)
            self.cache[key] = snapshot
            if len(self.cache) > 4:
                self.cache.pop(next(iter(self.cache)))
        return self.cache[key]

    async def current(self, tenant):
        async with self.writer.acquire() as conn, conn.cursor(DictCursor) as cursor:
            return await self.snapshot(cursor, tenant, await pointer(cursor, tenant))

    async def status(self, tenant):
        async with self.writer.acquire() as conn, conn.cursor(DictCursor) as cursor:
            state = await pointer(cursor, tenant)
            active = await self.snapshot(cursor, tenant, state)
            previous = await get_release(cursor, tenant, state["previous_version"])
            await cursor.execute("SELECT * FROM knowledge_releases WHERE tenant_id=%s ORDER BY created_at DESC LIMIT 30",
                                 (tenant,))
            releases = await cursor.fetchall()
            for release in releases:
                release["validation"] = json.loads(release["validation"])
            drafts = await get_drafts(cursor, tenant)
        return {**state, "milvus_collection": active.collection, "catalog_version": active.catalog["version"],
                "metrics": active.catalog["metrics"], "few_shots": active.catalog["examples"], "drafts": drafts,
                "releases": releases, "rollback_available": self.compatible(previous)}

    async def require_idle(self, cursor, tenant):
        await cursor.execute(
            "SELECT 1 FROM knowledge_releases WHERE tenant_id=%s AND status IN ('queued','validating','building') LIMIT 1",
            (tenant,),
        )
        if await cursor.fetchone():
            raise Conflict("已有知识版本正在发布")

    async def edit(self, tenant, kind, name, data=None):
        async with transaction(self.writer) as conn, conn.cursor(DictCursor) as cursor:
            await pointer(cursor, tenant, lock=True)
            await self.require_idle(cursor, tenant)
            if data is None:
                await cursor.execute("DELETE FROM catalog WHERE tenant_id=%s AND version=%s AND kind=%s AND name=%s",
                                     (tenant, DRAFT, kind, name))
                return bool(cursor.rowcount)
            drafts = await get_drafts(cursor, tenant)
            if len(drafts) >= 24 and not any(d["kind"] == kind and d["id"] == name for d in drafts):
                raise Conflict("草稿已达到数量上限")
            await put_doc(cursor, tenant, DRAFT, kind, name, data)

    async def enqueue(self, tenant, actor):
        async with transaction(self.writer) as conn, conn.cursor(DictCursor) as cursor:
            state = await pointer(cursor, tenant, lock=True)
            await self.require_idle(cursor, tenant)
            drafts = await get_drafts(cursor, tenant)
            if not drafts:
                raise Conflict("请先保存待发布草稿")
            version = "rel_" + uuid4().hex
            await self.insert(cursor, tenant, version, state["active_version"], "retail_" + version,
                              fingerprint(drafts), "queued", actor, {})
            await put_doc(cursor, tenant, version, "input", "snapshot", drafts)
            row = await get_release(cursor, tenant, version)
        self.wakeup.set()
        return row

    async def switch(self, cursor, tenant, state, version, checksum):
        await cursor.execute(
            "UPDATE index_state SET previous_version=%s,active_version=%s,fingerprint=%s,"
            "switched_at=CURRENT_TIMESTAMP(6),switch_generation=switch_generation+1 "
            "WHERE tenant_id=%s AND active_version=%s AND switch_generation=%s",
            (state["active_version"], version, checksum, tenant, state["active_version"], state["switch_generation"]),
        )
        if cursor.rowcount != 1:
            raise Conflict("激活版本已变化")

    async def set_status(self, tenant, version, status, checks):
        async with self.writer.acquire() as conn, conn.cursor() as cursor:
            await cursor.execute("UPDATE knowledge_releases SET status=%s,validation=%s WHERE tenant_id=%s AND release_id=%s",
                                 (status, encode(checks), tenant, version))

    async def build(self, tenant, release):
        version, parent = release["release_id"], release["parent_version"]
        checks = {}
        stage = "validating"
        try:
            if release["embedding_fingerprint"] != self.embedding or release["es_index"] != self.base.index:
                raise Conflict("发布配置已变化，请重新发起发布")
            await self.set_status(tenant, version, stage, {})
            async with self.writer.acquire() as conn, conn.cursor(DictCursor) as cursor:
                drafts = await get_doc(cursor, tenant, version, "input")
                catalog = await get_doc(cursor, tenant, parent, "release")
            if fingerprint(drafts) != release["fingerprint"] or catalog is None:
                raise RuntimeError("Invalid release inputs")
            examples = {row["id"]: row for row in catalog["examples"]}
            principal = Principal(release["actor"], tenant, ())
            for entry in drafts:
                draft = draft_type.validate_python(entry)
                check = await validate(draft, principal, self.base.pool, self.base.settings)
                checks[f"{draft.kind}/{draft.id}"] = check
                if draft.kind == "metric":
                    catalog["metrics"][draft.id]["supplement"] = draft.supplement
                else:
                    examples[draft.id] = {**draft.model_dump(exclude={"kind"}), "tables": check["tables"], "online": True}
            if len(examples) > 36:
                raise Conflict("生效样例已达到数量上限")
            catalog["examples"] = list(examples.values())
            stage = "building"
            await self.set_status(tenant, version, stage, {"checks": checks})
            snapshot = self.base.snapshot(version, release["milvus_collection"], catalog)
            async with asyncio.timeout(180):
                await snapshot._publish_vectors(lambda *_: None)
                verified = await snapshot.verify_vectors(
                    example_ids={entry["id"] for entry in drafts if entry["kind"] == "few_shot"},
                )
                await snapshot.enum_count(principal)
            checksum = fingerprint(catalog)
            async with transaction(self.writer) as conn, conn.cursor(DictCursor) as cursor:
                state = await pointer(cursor, tenant, lock=True)
                if state["active_version"] != parent:
                    raise Conflict("激活版本已变化，请重新发布")
                await put_doc(cursor, tenant, version, "release", "snapshot", catalog)
                await cursor.execute(
                    "UPDATE knowledge_releases SET status='ready',validation=%s,fingerprint=%s "
                    "WHERE tenant_id=%s AND release_id=%s AND status='building'",
                    (encode({**verified, "checks": checks}), checksum, tenant, version),
                )
                if cursor.rowcount != 1:
                    raise Conflict("发布状态已变化")
                await self.switch(cursor, tenant, state, version, checksum)
                await cursor.execute("DELETE FROM catalog WHERE tenant_id=%s AND version=%s", (tenant, DRAFT))
        except Exception as exc:
            logger.warning("knowledge_publish_failed release=%s stage=%s error=%s", version, stage, type(exc).__name__)
            message = str(exc) if isinstance(exc, (Rejected, Conflict)) else "知识构建校验失败"
            await self.set_status(tenant, version, "failed", {"stage": stage, "error": message, "checks": checks})

    async def rollback(self, tenant):
        async with transaction(self.writer) as conn, conn.cursor(DictCursor) as cursor:
            state = await pointer(cursor, tenant, lock=True)
            await self.require_idle(cursor, tenant)
            previous = await get_release(cursor, tenant, state["previous_version"])
            if not self.compatible(previous):
                raise Conflict("没有兼容的上一版本")
            version = previous["release_id"]
            catalog = await get_doc(cursor, tenant, version, "release")
            if catalog is None or fingerprint(catalog) != previous["fingerprint"]:
                raise Conflict("上一版本目录不一致")
            snapshot = self.base.snapshot(version, previous["milvus_collection"], catalog)
            try:
                await snapshot.verify_vectors(probe=False)
            except Exception as exc:
                raise Conflict("上一版本索引不可用") from exc
            await self.switch(cursor, tenant, state, version, previous["fingerprint"])
        return await self.status(tenant)

    @asynccontextmanager
    async def consume(self):
        await self.recover()
        task = asyncio.create_task(self.run())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    async def recover(self):
        async with self.writer.acquire() as conn, conn.cursor() as cursor:
            await cursor.execute("UPDATE knowledge_releases SET status='queued' WHERE status IN ('validating','building')")

    async def run(self):
        while True:
            self.wakeup.clear()
            try:
                async with self.writer.acquire() as conn, conn.cursor(DictCursor) as cursor:
                    await cursor.execute("SELECT tenant_id,release_id FROM knowledge_releases WHERE status='queued' "
                                         "ORDER BY created_at LIMIT 1")
                    row = await cursor.fetchone()
                    release = await get_release(cursor, row["tenant_id"], row["release_id"]) if row else None
                if release:
                    await self.build(row["tenant_id"], release)
                    continue
            except Exception as exc:
                logger.error("knowledge_worker_failed error=%s", type(exc).__name__)
                with suppress(Exception):
                    await self.recover()
            with suppress(TimeoutError):
                await asyncio.wait_for(self.wakeup.wait(), 2)
