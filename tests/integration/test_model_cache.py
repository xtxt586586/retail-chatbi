import os
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from redis.asyncio import Redis

from retail_chatbi.cache.templates import Templates
from retail_chatbi.config import Settings
from retail_chatbi.graph.details import public_detail
from retail_chatbi.graph.workflow import Context, build_graph
from retail_chatbi.sql.database import open_pool
from retail_chatbi.sql.policy import Principal, Rejected
from retail_chatbi.telemetry.trace import Trace

pytestmark = pytest.mark.skipif(os.getenv("INTEGRATION") != "1", reason="Requires Compose MySQL and Redis")


async def test_parameterized_model_sql_cache_and_repair():
    settings = Settings()
    pool = await open_pool(settings)
    sql = ("SELECT '合计' AS bucket, IFNULL(COUNT(DISTINCT order_id), 0) AS value FROM fact_order "
           "WHERE paid_date >= :start AND paid_date < :end")
    invalid = "SELECT ROW_NUMBER() OVER (ORDER BY order_id) FROM fact_order"
    models = SimpleNamespace(
        standard_sql=lambda *_: None,
        rewrite=AsyncMock(return_value={}), embed=AsyncMock(return_value=[[1.0]]),
        sql=AsyncMock(side_effect=[invalid, sql, sql, sql, sql, invalid, invalid]),
    )
    knowledge = SimpleNamespace(cutoff=settings.seed_date, context=AsyncMock(
        return_value={"fields": {}, "enums": [], "few_shots": [], "metrics": {}}
    ))
    graph = build_graph(InMemorySaver())
    try:
        async with Redis.from_url(settings.redis_url) as redis:
            service = SimpleNamespace(settings=settings, pool=pool, models=models, knowledge=knowledge,
                                      templates=Templates(redis, settings, uuid4().hex))

            async def run(text, principal, disabled=()):
                async def send(*_):
                    pass
                request_id = uuid4().hex
                context = Context(text, principal, settings.seed_date, service, send,
                                  Trace(request_id, None, settings), set(disabled))
                await graph.ainvoke({}, context=context, config={"configurable": {"thread_id": request_id}})
                return context

            question = "2026年11月只看已支付的订单数"
            east, south = Principal("east", 1, (1,)), Principal("south", 1, (2,))
            first = await run(question, east)
            detail = public_detail(first, outcome="success")
            assert detail["repairs"] == {"count": 1, "reason": "不支持窗口函数，请改用普通聚合"}
            assert first.sql_source == "model" and first.result["bound_period"]
            hit = await run(question, east)
            assert hit.sql_source == "cache" and hit.cache_kind == "model" and hit.cache_hit == "exact"
            cached_detail = public_detail(hit, outcome="success")
            assert cached_detail["cached_source"] == "model"
            assert cached_detail["retrieval"] == public_detail(first, outcome="success")["retrieval"]
            assert knowledge.context.await_count == 1
            assert models.sql.await_count == 2
            assert hit.result["rows"] == first.result["rows"] and hit.result["scan"] >= 0
            assert ":scope_region_0" in hit.result["display_sql"]
            assert (await run(question, south)).sql_source == "model"
            assert (await run(question + "。", east)).sql_source == "model"
            disabled = await run(question, east, {"templates"})
            assert disabled.sql_source == "model" and disabled.cache_key is None
            with pytest.raises(Rejected) as exc:
                await run(question, east, {"cache"})
            assert exc.value.code == "invalid_sql" and not exc.value.blocked
            assert models.sql.await_count == 7
    finally:
        pool.close()
        await pool.wait_closed()


async def test_custom_followups_keep_all_recent_refinements():
    settings = Settings()
    pool = await open_pool(settings)
    sql = ("SELECT '合计' AS bucket, COUNT(order_id) AS value FROM fact_order "
           "WHERE paid_date >= :start AND paid_date < :end")
    models = SimpleNamespace(standard_sql=lambda *_: None, rewrite=AsyncMock(return_value={}),
                             embed=AsyncMock(return_value=[[1.0]]), sql=AsyncMock(return_value=sql))
    knowledge = SimpleNamespace(cutoff=settings.seed_date, context=AsyncMock(
        return_value={"fields": {}, "enums": [], "few_shots": []}
    ))
    service = SimpleNamespace(settings=settings, pool=pool, models=models, knowledge=knowledge)
    graph = build_graph(InMemorySaver())
    config = {"configurable": {"thread_id": uuid4().hex}}
    questions = ["2026年11月华东天猫渠道的支付订单数", "只看家居类目", "再按店铺，取前 3"]
    try:
        for question in questions:
            context = Context(question, Principal("east", 1, (1,)), settings.seed_date,
                              service, AsyncMock(), Trace(uuid4().hex, None, settings), {"cache"})
            await graph.ainvoke({}, context=context, config=config)
        assert context.intent.start.isoformat() == "2026-11-01"
        assert context.intent.group == "store"
        assert context.intent.metric == "orders"
        model_question = models.sql.await_args.args[0]
        assert all(question in model_question for question in questions)
        assert models.embed.await_args.args[0] == [model_question]
        assert (await graph.aget_state(config)).values["previous_custom_question"] == questions
    finally:
        pool.close()
        await pool.wait_closed()
