import aiomysql

from retail_chatbi.catalog import SCHEMA

WRITE_COLUMNS = {table: tuple(fields) for table, fields in SCHEMA.items() if table != "dim_region"}
WRITER = "retail_writer"


async def open_writer(settings):
    return await aiomysql.create_pool(
        host=settings.mysql_host, port=settings.mysql_port, user=WRITER,
        password=settings.mysql_writer_password, db="retail_dw", autocommit=True,
        minsize=1, maxsize=4, charset="utf8mb4",
    )
