from datetime import date

from retail_chatbi.bi.presentation import describe
from retail_chatbi.graph.intent import can_skip_rewrite, normalize
from retail_chatbi.retrieval.index import reciprocal_rank
from warehouse.seed.generate import build, digest


TODAY = date(2026, 12, 13)


def test_context_and_period():
    first = normalize("上个月净 GMV", None, TODAY)
    next_turn = normalize("那华东区呢？", first.model_dump(mode="json"), TODAY)
    assert (first.start, first.end) == (date(2026, 11, 1), date(2026, 12, 1))
    assert (next_turn.metric, next_turn.region, next_turn.start) == ("net_gmv", "华东", first.start)
    assert normalize("近7天订单数", None, TODAY).start == date(2026, 12, 6)


def test_filter_is_not_a_group_and_invalid_rewrite_values_are_ignored():
    question = "2026年11月只统计天猫渠道的支付订单数"
    intent = normalize(question, None, TODAY, {"metric": "anything", "group": "channel", "clarification": []})
    assert (intent.metric, intent.group, intent.clarification) == ("orders", "total", None)
    assert can_skip_rewrite(question, None, TODAY, TODAY)
    assert not can_skip_rewrite(question, intent.model_dump(), TODAY, TODAY)
    orphan = normalize("那华东区呢？", None, TODAY, {"metric": "invalid", "group": ["region"]})
    assert orphan.metric == "custom" and orphan.region == "华东" and orphan.clarification
    ranked = normalize("2026年11月筛选天猫，实付成交额前2个类目", None, TODAY, {"group": "campaign"})
    assert ranked.group == "category"
    assert "例如" in normalize("我需要天气预报", None, TODAY).clarification


def test_seed_repeatable():
    assert digest(build(4637, TODAY)) == digest(build(4637, TODAY))
    assert digest(build(4637, TODAY)) != digest(build(4638, TODAY))


def test_chart_selection():
    for text, kind in (("近7天逐日订单数", "line"), ("月各大区净 GMV", "bar"),
                       ("月各大区实付", "pie"), ("近7天订单数", "table")):
        intent = normalize(text, None, TODAY)
        rows = [("A", 3), ("B", 2)] if kind != "table" else [("合计", 5)]
        result, chart, insight = describe(intent, rows, ["bucket", "value"], False)
        assert chart["type"] == kind
        assert len(insight) == 2 and result["columns"] == ["bucket", "value"]


def test_rrf():
    assert reciprocal_rank(["a", "b"], ["b", "c"])[0] == "b"


def test_numeric_dimensions_remain_chart_categories():
    intent = normalize("2026年11月订单数", None, TODAY)
    columns = ["store_id", "sku_id", "campaign_id", "year", "month", "orders"]
    result, chart, insight = describe(intent, [(42, 7, 3, 2026, 11, 5), (1, 8, 4, 2026, 12, 8)], columns, False)
    assert result["value_column"] == 5
    assert chart["option"]["xAxis"]["data"] == ["42 / 7 / 3 / 2026 / 11", "1 / 8 / 4 / 2026 / 12"]
    assert chart["option"]["series"][0]["data"] == [5, 8]
    assert "1 / 8 / 4 / 2026 / 12" in insight[1]


def test_multicolumn_chart_projection_and_single_metric():
    intent = normalize("2026年11月各渠道净 GMV", None, TODAY)
    result, chart, insight = describe(intent, [("天猫", "旗舰店", 8, 99), ("京东", "直营店", 12, 3)],
                                      ["channel", "store_name", "value", "orders"], False)
    assert result["value_column"] == 2 and result["scalar_column"] is None
    assert chart["option"]["xAxis"]["data"] == ["天猫 / 旗舰店", "京东 / 直营店"]
    assert chart["option"]["series"][0]["data"] == [8, 12]
    assert "京东 / 直营店" in insight[1]
    total = normalize("2026年11月订单数", None, TODAY)
    result, chart, _ = describe(total, [(0,)], ["orders"], False)
    assert result["scalar_column"] == 0 and chart["option"] is None
