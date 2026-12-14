from datetime import date, datetime
from decimal import Decimal
from math import isfinite

from retail_chatbi.catalog import CATALOG

LABELS = {"orders": "支付订单数", "sales": "实付成交额", "spend": "投放花费", "quantity": "支付件数",
          **{key: data["label"] for key, data in CATALOG["metrics"].items()}}
RATES = {"return_rate", "net_gmv_mom"}
DIMENSIONS = {"bucket", "date", "day", "paid_date", "channel", "store_name", "region_name", "category",
              "campaign_name", "store_id", "sku_id", "campaign_id", "year", "month",
              "渠道", "店铺", "大区", "日期", "类目"}


def scalar(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        value = float(value)
    if isinstance(value, float) and not isfinite(value):
        return None
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def numeric(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def describe(intent, rows, columns, truncated):
    label = LABELS.get(intent.metric, "查询结果")
    values = [[scalar(value) for value in row] for row in rows]
    names = [column.lower() for column in columns]
    numeric_columns = [index for index, name in enumerate(names) if name not in DIMENSIONS
                       and any(numeric(row[index]) for row in values)
                       and all(row[index] is None or numeric(row[index]) for row in values)]
    selected = next((names.index(name) for name in ("value", intent.metric, label.lower())
                     if name in names and names.index(name) in numeric_columns), None)
    value_index = selected if selected is not None else next(iter(numeric_columns), None)
    dimensions = [index for index in range(len(columns)) if index not in numeric_columns
                  and (names[index] in DIMENSIONS or any(isinstance(row[index], str) for row in values))]
    dimensions.sort(key=lambda index: names[index] != "bucket")
    rate = intent.metric in RATES and (selected is not None or len(numeric_columns) == 1)
    scalar_index = None
    if (len(values) == 1 and value_index is not None and len(numeric_columns) == 1
            and intent.group == "total" and all(values[0][index] == "合计" for index in dimensions)):
        scalar_index = value_index
    if value_index is not None and selected is None and len(columns) > 2:
        label = columns[value_index]
    result = {"columns": columns, "rows": values, "value_column": value_index, "scalar_column": scalar_index,
              "period": {"start": intent.start.isoformat(), "end": intent.end.isoformat()},
              "metric": label, "rate": rate,
              "definition": CATALOG["metrics"].get(intent.metric, {}).get("definition"),
              "truncated": truncated}
    def bucket(row, index):
        if not dimensions:
            return str(index + 1)
        return " / ".join("—" if row[column] is None else str(row[column]) for column in dimensions)

    points = [(bucket(row, index), row[value_index]) for index, row in enumerate(values)
              if value_index is not None and numeric(row[value_index])]
    if not points:
        return result, {"type": "table", "option": None}, [
            "当前范围内没有可汇总的数值。" if not rows else "当前结果仅展示明细或指标分母为零。",
            "可更换分析期间或筛选条件。"
        ]

    def display(value):
        if rate:
            return f"{value:.2%}"
        return f"{value:,.2f}".removesuffix(".00")

    insights = [f"{label}覆盖 {len(points)} 个结果项。" if len(points) > 1 else
                f"查询范围内，{label}为 {display(points[0][1])}。"]
    option = None
    kind = "table"
    if len(points) > 1:
        category, value = max(points, key=lambda point: point[1])
        insights.append(f"{category}在当前结果中最高，为 {display(value)}。")
        kind = "line" if intent.group == "day" and len(dimensions) == 1 else "bar"
        if (intent.metric in {"sales", "quantity", "spend"} and intent.group in {"category", "channel", "region"}
                and len(dimensions) == 1 and 2 <= len(points) <= 8 and all(value > 0 for _, value in points)):
            kind = "pie"
            option = {"tooltip": {"trigger": "item"}, "series": [{"type": "pie", "radius": ["40%", "68%"],
                       "data": [{"name": name, "value": value} for name, value in points]}]}
        else:
            option = {"tooltip": {"trigger": "axis"}, "grid": {"containLabel": True, "left": 14, "right": 20},
                      "xAxis": {"type": "category", "data": [key for key, _ in points]},
                      "yAxis": {"type": "value", "axisLabel": {"formatter": "{value}%"}} if rate else {"type": "value"},
                      "series": [{"name": label, "type": kind,
                                  "data": [value * 100 if rate else value for _, value in points]}]}
    else:
        insights.append(f"统计区间为 {intent.start} 至 {intent.end}（截至日期不含）。")
    if truncated:
        insights.append("结果已截断，描述仅覆盖当前返回的记录。")
    return result, {"type": kind, "option": option}, insights
