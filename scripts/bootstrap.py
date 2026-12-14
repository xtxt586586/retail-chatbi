import asyncio
import json

import aiomysql

from retail_chatbi.catalog import CATALOG, ROOT, SCHEMA
from retail_chatbi.config import Settings
from retail_chatbi.ingest.database import WRITE_COLUMNS
from warehouse.seed.generate import build, digest


async def execute_migration(cursor, name):
    migration = (ROOT / "warehouse/migrations" / f"{name}.sql").read_text(encoding="utf-8")
    for statement in migration.split(";"):
        if statement.strip():
            await cursor.execute(statement)


async def migrate_ingest(cursor):
    await cursor.execute("SELECT COUNT(*) FROM information_schema.tables "
                         "WHERE table_schema='retail_meta' AND table_name='schema_migrations'")
    if (await cursor.fetchone())[0]:
        await cursor.execute("SELECT version FROM retail_meta.schema_migrations WHERE version='002_ingest'")
        if await cursor.fetchone():
            return
    await execute_migration(cursor, "002_ingest")
    await cursor.execute("INSERT INTO retail_meta.schema_migrations(version) VALUES ('002_ingest')")


async def migrate_knowledge(cursor):
    await cursor.execute("SELECT version FROM retail_meta.schema_migrations WHERE version='003_knowledge_releases'")
    if not await cursor.fetchone():
        await execute_migration(cursor, "003_knowledge_releases")
        await cursor.execute("INSERT INTO retail_meta.schema_migrations(version) VALUES ('003_knowledge_releases')")


async def grant_knowledge_writer(cursor, settings):
    await cursor.execute("CREATE USER IF NOT EXISTS 'retail_knowledge_writer'@'%%' IDENTIFIED BY %s",
                         (settings.mysql_knowledge_writer_password,))
    await cursor.execute("ALTER USER 'retail_knowledge_writer'@'%%' IDENTIFIED BY %s",
                         (settings.mysql_knowledge_writer_password,))
    for table in ("catalog", "knowledge_releases", "index_state"):
        await cursor.execute(f"GRANT SELECT, INSERT, UPDATE ON retail_meta.{table} TO 'retail_knowledge_writer'@'%'")
    await cursor.execute("GRANT DELETE ON retail_meta.catalog TO 'retail_knowledge_writer'@'%'")


async def grant_writer(cursor, settings):
    await cursor.execute("CREATE USER IF NOT EXISTS 'retail_writer'@'%%' IDENTIFIED BY %s",
                         (settings.mysql_writer_password,))
    await cursor.execute("ALTER USER 'retail_writer'@'%%' IDENTIFIED BY %s", (settings.mysql_writer_password,))
    for table, columns in WRITE_COLUMNS.items():
        allowed = ",".join(columns)
        await cursor.execute(
            f"GRANT SELECT ({allowed}), INSERT ({allowed}), UPDATE ({allowed}) "
            f"ON retail_dw.{table} TO 'retail_writer'@'%'"
        )
    await cursor.execute("GRANT SELECT ON retail_dw.dim_region TO 'retail_writer'@'%'")
    for table in ("ingest_batches", "ingest_outbox"):
        await cursor.execute(f"GRANT SELECT, INSERT, UPDATE ON retail_meta.{table} TO 'retail_writer'@'%'")
    await cursor.execute("GRANT SELECT, UPDATE ON retail_meta.data_state TO 'retail_writer'@'%'")


async def bootstrap(settings: Settings):
    conn = await aiomysql.connect(host=settings.mysql_host, port=settings.mysql_port,
                                  user="root", password=settings.mysql_root_password)
    try:
        async with conn.cursor() as cursor:
            await cursor.execute("SELECT GET_LOCK('retail_chatbi_bootstrap', 30)")
            if (await cursor.fetchone())[0] != 1:
                raise RuntimeError("Warehouse bootstrap lock is busy.")
            await execute_migration(cursor, "001_warehouse")
            await cursor.execute("SELECT environment FROM retail_meta.warehouse_environment WHERE singleton=1")
            environment = await cursor.fetchone()
            await cursor.execute("SELECT digest FROM retail_meta.seed_manifest WHERE tenant_id=1")
            existing = await cursor.fetchone()
            if environment and environment[0] != settings.warehouse_environment:
                raise RuntimeError("Warehouse environment does not match the database volume.")
            if not environment and existing and settings.warehouse_environment != "interactive":
                raise RuntimeError("Use a fresh evaluation volume. Existing unmarked volumes belong to the interactive stack.")
            await migrate_ingest(cursor)
            await migrate_knowledge(cursor)
            await cursor.execute("CREATE USER IF NOT EXISTS 'retail_reader'@'%%' IDENTIFIED BY %s",
                                 (settings.mysql_password,))
            await cursor.execute("ALTER USER 'retail_reader'@'%%' IDENTIFIED BY %s",
                                 (settings.mysql_password,))
            for table, columns in SCHEMA.items():
                await cursor.execute(f"GRANT SELECT ({','.join(columns)}) ON retail_dw.{table} TO 'retail_reader'@'%'")
            for table in ("seed_manifest", "index_state", "catalog", "warehouse_environment", "data_state"):
                await cursor.execute(f"GRANT SELECT ON retail_meta.{table} TO 'retail_reader'@'%'")
            if settings.warehouse_environment != "evaluation":
                await grant_writer(cursor, settings)
                await grant_knowledge_writer(cursor, settings)
            data = build(settings.seed_number, settings.seed_date)
            checksum = digest(data)
            if existing and existing[0] != checksum:
                raise RuntimeError("Seed configuration changed. Use a new development database volume.")
            if not environment:
                await cursor.execute("INSERT INTO retail_meta.warehouse_environment VALUES (1,%s)",
                                     (settings.warehouse_environment,))
            if not existing:
                for table, rows in data.items():
                    placeholders = ",".join(["%s"] * len(rows[0]))
                    await cursor.executemany(f"INSERT INTO retail_dw.{table} VALUES ({placeholders})", rows)
                await cursor.execute("INSERT INTO retail_meta.seed_manifest VALUES (1,%s,%s,%s)",
                                     (settings.seed_number, settings.seed_date, checksum))
            await cursor.execute(
                "INSERT IGNORE INTO retail_meta.data_state(tenant_id, observed_data_before, complete_data_before) "
                "SELECT tenant_id,end_date,end_date FROM retail_meta.seed_manifest"
            )
            entries = [
                (1, CATALOG["version"], kind, name, json.dumps(value, ensure_ascii=False))
                for kind, values in CATALOG.items() if isinstance(values, (list, dict))
                for name, value in (values.items() if isinstance(values, dict) else enumerate(values))
            ]
            await cursor.executemany(
                "INSERT INTO retail_meta.catalog VALUES (%s,%s,%s,%s,%s) AS new "
                "ON DUPLICATE KEY UPDATE document=new.document", entries
            )
            await conn.commit()
            print(json.dumps({"seed_digest": checksum, "tables": {name: len(rows) for name, rows in data.items()}}))
    finally:
        conn.close()


if __name__ == "__main__":
    asyncio.run(bootstrap(Settings()))
