from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from retail_chatbi.config import Settings
from retail_chatbi.graph.intent import confirmed_intent, is_confirmation, normalize, roas_suggestion
from retail_chatbi.graph.workflow import Context, build_graph
from retail_chatbi.sql.policy import Principal
from retail_chatbi.telemetry.trace import Trace


TODAY = date(2026, 12, 13)


def test_profit_roi_clarification_suggests_roas_with_original_dimensions():
    intent = normalize("2026年11月华东按店铺利润 ROI", None, TODAY)
    suggested = roas_suggestion("2026年11月华东按店铺利润 ROI", intent)
    assert suggested["label"] == "查看投放 ROAS"
    assert suggested["question"] == "2026年11月 华东 按店铺 投放 ROAS"
    pending = {"intent": suggested["intent"], "suggestion": {
        "label": suggested["label"], "question": suggested["question"],
    }}
    restored, _ = confirmed_intent(pending)
    assert restored.metric == "roas"
    assert (restored.start, restored.end, restored.group, restored.region) == (
        date(2026, 11, 1), date(2026, 12, 1), "store", "华东",
    )
    assert is_confirmation("要") and is_confirmation("好的！") and is_confirmation("看投放ROAS")
    assert not is_confirmation("要看华东")
    assert intent.metric == "custom"


@pytest.mark.asyncio
async def test_graph_carries_roi_clarification_into_confirmation(monkeypatch):
    import retail_chatbi.graph.workflow as workflow

    settings = Settings()
    sql = "SELECT '合计' AS bucket, 12.5 AS value FROM fact_order"
    models = SimpleNamespace(
        rewrite=AsyncMock(return_value={}),
        embed=AsyncMock(return_value=[[1.0]]),
        standard_sql=lambda *_: None,
        sql=AsyncMock(return_value=sql),
    )
    knowledge = SimpleNamespace(
        cutoff=TODAY,
        context=AsyncMock(return_value={"fields": {}, "enums": [], "few_shots": [], "metrics": {}}),
    )
    service = SimpleNamespace(settings=settings, models=models, knowledge=knowledge, pool=None)
    graph = build_graph(InMemorySaver())
    principal = Principal("east", 1, (1,))
    config = {"configurable": {"thread_id": uuid4().hex}}
    events = []

    async def send(kind, body):
        events.append((kind, body))

    async def execute(_pool, _settings, statement, params, current_principal):
        assert statement == sql
        assert params["start"] == date(2026, 11, 1)
        assert params["end"] == date(2026, 12, 1)
        assert current_principal.region_ids == (1,)
        return {"rows": [("合计", 12.5)], "columns": ["bucket", "value"],
                "display_sql": statement, "scan": 1, "bound_period": True, "truncated": False}

    monkeypatch.setattr(workflow, "execute", execute)
    first = Context("2026年11月华东按店铺利润 ROI", principal, TODAY, service, send,
                    Trace(uuid4().hex, None, settings), {"cache", "templates"})
    await graph.ainvoke({}, context=first, config=config)

    clarification = next(body for kind, body in events if kind == "clarification")
    assert clarification["suggestion"]["question"] == "2026年11月 华东 按店铺 投放 ROAS"
    pending = (await graph.aget_state(config)).values["pending_clarification"]
    assert pending["intent"]["group"] == "store"
    assert pending["intent"]["region"] == "华东"

    events.clear()
    second = Context("要", principal, TODAY, service, send,
                     Trace(uuid4().hex, None, settings), {"cache", "templates"})
    await graph.ainvoke({}, context=second, config=config)

    assert second.intent.metric == "roas"
    assert (second.intent.start, second.intent.end, second.intent.group, second.intent.region) == (
        date(2026, 11, 1), date(2026, 12, 1), "store", "华东",
    )
    assert models.rewrite.await_count == 0
    assert models.sql.await_args.args[0] == clarification["suggestion"]["question"]
    assert second.result["rows"] == [("合计", 12.5)]
    assert (await graph.aget_state(config)).values["pending_clarification"] is None
