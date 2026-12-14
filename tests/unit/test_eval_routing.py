import json
from datetime import date

import httpx
import pytest

from eval.eval import ablations, same
from retail_chatbi.catalog import ROOT
from retail_chatbi.config import Settings
from retail_chatbi.graph.intent import normalize, standard_question
from retail_chatbi.models.client import Models


def test_golden_template_boundary():
    cases = json.loads((ROOT / "eval/datasets/golden.json").read_text(encoding="utf-8"))
    assert all(standard_question(case["questions"][0]) for case in cases if case["suite"] == "queries")
    assert not any(standard_question(case["questions"][0]) for case in cases if case["suite"] == "custom")
    assert ablations("es, rrf,es") == ("es", "rrf")
    assert same([["B", 2], ["A", 2]], [["A", 2], ["B", 2]])
    assert not same([["B", 2], ["A", 2]], [["A", 2], ["B", 2]], ordered=True)


@pytest.mark.parametrize(("base_url", "model", "options"), [
    ("https://api.deepseek.com", "deepseek-flash", {"thinking": {"type": "disabled"}}),
    ("https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus", {"enable_thinking": False}),
])
async def test_template_switch_reaches_model_with_context(base_url, model, options):
    config = Settings(model_mode="live", sql_model=model, sql_base_url=base_url, sql_key="test-key")
    models = Models(config)
    await models.http.aclose()
    question = "2026年11月订单数"
    intent = normalize(question, None, date(2026, 12, 13))
    context = {"enums": [{"field": "dim_store.channel", "value": "天猫"}], "few_shots": ["example"]}
    recorded = []

    def respond(request):
        assert str(request.url) == base_url + "/chat/completions"
        body = json.loads(request.content)
        assert body["model"] == model
        assert all(body[key] == value for key, value in options.items())
        assert json.loads(body["messages"][1]["content"])["context"] == context
        return httpx.Response(200, json={
            "model": "provider-reported", "usage": {"total_tokens": 23},
            "choices": [{"message": {"content": "SELECT order_id FROM fact_order"}}],
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        models.http = client
        record = lambda *event: recorded.append(event)
        assert "COUNT(*)" in await models.sql(question, intent, context, None, record)
        assert not recorded
        assert await models.sql(question, intent, context, None, record, allow_templates=False) == (
            "SELECT order_id FROM fact_order"
        )
        assert recorded == [("provider-reported", 23)]
