import hashlib
import json

import aiomysql

DRAFT = "knowledge_draft"


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def fingerprint(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


async def open_writer(settings):
    return await aiomysql.create_pool(
        host=settings.mysql_host, port=settings.mysql_port, user="retail_knowledge_writer",
        password=settings.mysql_knowledge_writer_password, db="retail_meta",
        autocommit=True, minsize=1, maxsize=4, charset="utf8mb4",
    )


async def pointer(cursor, tenant, *, lock=False):
    await cursor.execute(
        "SELECT active_version,previous_version,fingerprint,switched_at,switch_generation "
        "FROM index_state WHERE tenant_id=%s" + (" FOR UPDATE" if lock else ""), (tenant,),
    )
    return await cursor.fetchone()


async def get_release(cursor, tenant, version):
    await cursor.execute(
        "SELECT * FROM knowledge_releases WHERE tenant_id=%s AND release_id=%s", (tenant, version),
    )
    row = await cursor.fetchone()
    if row:
        row["validation"] = json.loads(row["validation"])
    return row


async def put_doc(cursor, tenant, version, kind, name, data):
    await cursor.execute(
        "INSERT INTO catalog(tenant_id,version,kind,name,document) VALUES(%s,%s,%s,%s,%s) AS incoming "
        "ON DUPLICATE KEY UPDATE document=incoming.document",
        (tenant, version, kind, name, encode(data)),
    )


async def get_doc(cursor, tenant, version, kind):
    await cursor.execute(
        "SELECT document FROM catalog WHERE tenant_id=%s AND version=%s AND kind=%s AND name='snapshot'",
        (tenant, version, kind),
    )
    row = await cursor.fetchone()
    return json.loads(row["document"]) if row else None


async def get_drafts(cursor, tenant):
    await cursor.execute(
        "SELECT document FROM catalog WHERE tenant_id=%s AND version=%s ORDER BY kind,name", (tenant, DRAFT),
    )
    return [json.loads(row["document"]) for row in await cursor.fetchall()]
