from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal


def expected_custom(tables, case, start, end, regions):
    stores = {row[:3]: (row[3], row[4]) for row in tables["dim_store"]}
    skus = {(row[0], row[1]): (row[3], row[4]) for row in tables["dim_sku"]}
    totals = defaultdict(int)
    orders = defaultdict(set)
    filters = case.get("filters", {})
    for row in tables["fact_order_item"]:
        tenant, region, store, order, _, paid_date, sku, _, quantity, amount = row
        if not start <= paid_date < end or (regions and region not in regions):
            continue
        store_name, channel = stores[tenant, region, store]
        category, brand = skus[tenant, sku]
        dimensions = {"store": store_name, "channel": channel, "category": category,
                      "brand": brand, "day": paid_date.isoformat(), "total": "合计"}
        if any(dimensions[key] != value for key, value in filters.items()
               if key in dimensions):
            continue
        if quantity < filters.get("min_quantity", 0) or amount < filters.get("min_paid_amount", 0):
            continue
        bucket = dimensions[case["group"]]
        orders[bucket].add((tenant, region, store, order))
        totals[bucket] += quantity if case["metric"] == "quantity" else amount

    if case["metric"] == "orders":
        totals = {bucket: len(keys) for bucket, keys in orders.items()}
    if case["group"] == "total" and not totals:
        return [["合计", 0 if case["metric"] == "orders" else None]]
    rows = [[key, value] for key, value in totals.items()]
    if "top" in case:
        return sorted(rows, key=lambda row: (-row[1], row[0]))[:case["top"]]
    return rows


def expected(tables, metric, group, start, end, as_of, regions):
    store = {r[:3]: r for r in tables["dim_store"]}
    names = {r[:2]: r[2] for r in tables["dim_region"]}
    campaigns = {r[:4]: r[4] for r in tables["dim_campaign"]}
    skus = {r[1]: r[3] for r in tables["dim_sku"]}
    items = {r[:5]: r for r in tables["fact_order_item"]}
    paid = defaultdict(Decimal)
    second = defaultdict(Decimal)
    seen = defaultdict(set)
    returns = defaultdict(list)
    for row in tables["fact_refund"]:
        if row[6] and row[7] == "退货退款" and row[8] == "成功":
            returns[row[:4]].append(row[6])

    def scope(row):
        return not regions or row[1] in regions

    def bucket(row, day, sku=None, campaign=None):
        return {
            "total": "合计", "day": day.isoformat(), "region": names[row[:2]],
            "channel": store[row[:3]][4], "store": store[row[:3]][3],
            "category": skus.get(sku), "campaign": campaigns.get((*row[:3], campaign))
        }[group]

    if metric == "net_gmv_mom":
        previous = (start - timedelta(days=1)).replace(day=1)
        result = dict(expected(tables, "net_gmv", group, start, end, as_of, regions))
        prior = dict(expected(tables, "net_gmv", group, previous, start, as_of, regions))
        return [[key, amount / prior[key] - 1 if prior.get(key) else None] for key, amount in result.items()]

    if metric in {"net_gmv", "roas", "quantity", "sales"} or metric == "orders" and group in {"category", "campaign"}:
        for row in items.values():
            if not scope(row) or not start <= row[5] < end or metric == "roas" and row[7] is None:
                continue
            label = bucket(row, row[5], row[6], row[7])
            if label is None:
                continue
            if metric == "orders":
                seen[label].add(row[:4])
            else:
                paid[label] += row[8] if metric == "quantity" else row[9]

    if metric in {"spend", "roas"}:
        for row in tables["fact_ad_daily"]:
            if scope(row) and start <= row[4] < end:
                second[bucket(row, row[4], campaign=row[3])] += row[5]
        if metric == "spend":
            paid, second = second, paid

    if metric == "net_gmv":
        for row in tables["fact_refund"]:
            if not scope(row) or row[8] != "成功" or not row[6] or not start <= row[6] < end:
                continue
            item = items[row[:5]]
            label = bucket(row, row[6], item[6], item[7])
            if label is not None:
                second[label] += row[9]

    if metric == "return_rate" or metric == "orders" and group not in {"category", "campaign"}:
        for row in tables["fact_order"]:
            if not scope(row) or not start <= row[4] < end:
                continue
            label = bucket(row, row[4])
            if metric == "orders":
                seen[label].add(row[:4])
            else:
                deadline = row[4] + timedelta(days=30)
                if deadline > as_of:
                    continue
                second[label] += 1
                paid[label] += any(row[4] <= day <= deadline and day < as_of for day in returns[row[:4]])

    keys = set(paid) | set(second) | set(seen)
    if group == "total":
        keys.add("合计")
    result = []
    for key in sorted(keys):
        if metric == "orders":
            value = len(seen[key])
        elif metric in {"roas", "return_rate"}:
            value = float(paid[key] / second[key]) if second[key] else None
        elif metric == "net_gmv":
            value = float(paid[key] - second[key])
        else:
            value = float(paid[key]) if key in paid else None
        result.append([key, value])
    return result
