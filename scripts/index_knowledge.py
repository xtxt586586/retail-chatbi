import asyncio

from retail_chatbi.config import Settings
from retail_chatbi.models.client import Models
from retail_chatbi.retrieval.index import Knowledge
from retail_chatbi.sql.database import open_pool


async def main():
    settings = Settings()
    pool = await open_pool(settings)
    models = Models(settings)
    knowledge = Knowledge(settings, models, pool)
    try:
        await knowledge.prepare()
        print(f"Verified Milvus and Elasticsearch snapshot {knowledge.version}")
    finally:
        await knowledge.close()
        await models.http.aclose()
        pool.close()
        await pool.wait_closed()


if __name__ == "__main__":
    asyncio.run(main())
