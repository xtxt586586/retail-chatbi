import os
import tempfile
from pathlib import Path
from datetime import timedelta

import pytest

from retail_chatbi.config import Settings
from retail_chatbi.catalog import CATALOG
from retail_chatbi.graph.intent import normalize
from retail_chatbi.models.client import Models
from retail_chatbi.retrieval.index import Knowledge
from retail_chatbi.sql.database import execute, open_pool
from retail_chatbi.sql.policy import Principal


@pytest.mark.skipif(os.getenv("INTEGRATION") != "1", reason="Requires Compose services")
async def test_index_filter_and_enum_visibility():
    with tempfile.TemporaryDirectory() as directory:
        s = Settings(model_mode="mock")
        if not s.milvus_uri.startswith("http"):
            s.milvus_uri = str(Path(directory) / "contract.db")
        models = Models(s)
        pool = await open_pool(s)
        knowledge = Knowledge(s, models, pool)
        try:
            await knowledge.prepare()
            question = "华南旗舰店退货退款，天猫订单"
            intent = normalize(question, None, s.seed_date)
            vector = (await models.embed([question]))[0]
            result = await knowledge.context(question, vector, Principal("east", 1, (1,)), intent)
            assert result["fields"]
            assert all("华南" not in entry["value"] and "岭南" not in entry["value"] for entry in result["enums"])
            assert set(result) == {"fields", "enums", "joins", "metrics", "few_shots"}
            question = "天猫渠道按类目列出实付成交额前2名"
            intent = normalize(question, None, s.seed_date)
            vector, = await models.embed([question])
            context = await knowledge.context(question, vector, Principal("hq", 1, ()), intent,
                                              {"few_shot", "rrf"})
            assert {"dim_sku.category", "dim_store.channel", "fact_order_item.sku_id",
                    "dim_sku.sku_id", "fact_order.order_id"} <= context["fields"].keys()
            assert ["fact_order_item", "dim_sku", ["tenant_id", "sku_id"]] in context["joins"]
            for example in CATALOG["examples"][-2:]:
                trial = await execute(pool, s, example["sql"],
                                      {"start": s.seed_date - timedelta(days=30), "end": s.seed_date},
                                      Principal("hq", 1, ()))
                assert trial["rows"] and trial["columns"] == ["bucket", "value"]
                assert trial["bound_period"] and len(trial["rows"]) <= 3
        finally:
            await knowledge.close()
            await models.http.aclose()
            pool.close()
            await pool.wait_closed()
