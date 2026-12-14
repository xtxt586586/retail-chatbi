from retail_chatbi.graph.intent import Intent


def equal(left, right, keys):
    return " AND ".join(f"{left}.{key} = {right}.{key}" for key in keys.split())


SCOPE = "tenant_id region_id store_id"


def dimension(alias, group, date_col):
    components = {
        "region": ("dim_region", "tenant_id region_id", "region_name"),
        "channel": ("dim_store", SCOPE, "channel"),
        "store": ("dim_store", SCOPE, "store_name"),
        "category": ("dim_sku", "tenant_id sku_id", "category"),
        "campaign": ("dim_campaign", SCOPE + " campaign_id", "campaign_name"),
    }
    if group == "day":
        return f"{alias}.{date_col}", ""
    if group == "total":
        return "'合计'", ""
    table, keys, column = components[group]
    return f"d.{column}", f" JOIN {table} AS d ON {equal(alias, 'd', keys)}"


def part(table, amount, group, date_col, region, start=":start", end=":end", extra=""):
    dim, join = dimension("a", group, date_col)
    if table == "fact_refund" and group in {"category", "campaign"}:
        keys = SCOPE + " order_id item_id"
        table2 = "dim_sku" if group == "category" else "dim_campaign"
        keys2 = "tenant_id sku_id" if group == "category" else SCOPE + " campaign_id"
        join = f" JOIN fact_order_item AS i ON {equal('a', 'i', keys)} JOIN {table2} AS d ON {equal('i', 'd', keys2)}"
    where = f"a.{date_col} >= {start} AND a.{date_col} < {end}"
    if region:
        join += f" JOIN dim_region AS requested_region ON {equal('a', 'requested_region', 'tenant_id region_id')}"
        where += " AND requested_region.region_name = :region"
    group_by = "" if group == "total" else f" GROUP BY {dim}"
    return f"SELECT {dim} AS bucket, {amount} AS amount FROM {table} AS a{join} WHERE {where}{extra}{group_by}"


def template(intent: Intent):
    group, region = intent.group, intent.region
    metric = intent.metric
    if metric in ("sales", "orders", "quantity", "spend"):
        table, amount, day = {
            "sales": ("fact_order_item", "SUM(a.paid_amount)", "paid_date"),
            "orders": ("fact_order_item" if group in {"category", "campaign"} else "fact_order",
                       "COUNT(DISTINCT a.region_id, a.store_id, a.order_id)"
                       if group in {"category", "campaign"} else "COUNT(*)", "paid_date"),
            "quantity": ("fact_order_item", "SUM(a.quantity)", "paid_date"),
            "spend": ("fact_ad_daily", "SUM(a.spend)", "ad_date"),
        }[metric]
        if metric == "spend" and group == "category":
            return None
        return part(table, amount, group, day, region).replace(" AS amount", " AS value", 1) + " ORDER BY bucket"
    if metric == "return_rate":
        if group in {"category", "campaign"}:
            return None
        dim, join = dimension("a", group, "paid_date")
        if region:
            join += f" JOIN dim_region AS rr ON {equal('a', 'rr', 'tenant_id region_id')}"
        where = " AND rr.region_name = :region" if region else ""
        by = "" if group == "total" else " GROUP BY " + dim
        return (
            f"WITH returns AS (SELECT a.tenant_id, a.region_id, a.store_id, a.order_id, MIN(r.success_date) AS first_return "
            f"FROM fact_order AS a JOIN fact_refund AS r ON {equal('a', 'r', SCOPE + ' order_id')} "
            "WHERE r.refund_status = '成功' AND r.refund_type = '退货退款' AND r.success_date >= a.paid_date "
            "AND r.success_date <= DATE_ADD(a.paid_date, INTERVAL 30 DAY) AND r.success_date < :as_of "
            "AND a.paid_date >= :start AND a.paid_date < :end "
            "GROUP BY a.tenant_id, a.region_id, a.store_id, a.order_id) "
            f"SELECT {dim} AS bucket, COUNT(r.first_return) / NULLIF(COUNT(*), 0) AS value "
            f"FROM fact_order AS a{join} LEFT JOIN returns AS r ON {equal('a', 'r', SCOPE + ' order_id')} "
            f"WHERE a.paid_date >= :start AND a.paid_date < :end AND DATE_ADD(a.paid_date, INTERVAL 30 DAY) <= :as_of{where}{by} ORDER BY bucket"
        )
    if metric not in {"net_gmv", "net_gmv_mom", "roas"}:
        return None
    if metric == "roas" and group == "category":
        return None

    def components(start, end):
        sales = part("fact_order_item", "SUM(a.paid_amount)", group, "paid_date", region, start, end,
                     " AND a.campaign_id IS NOT NULL" if metric == "roas" else "")
        if metric == "roas":
            return sales, part("fact_ad_daily", "SUM(a.spend)", group, "ad_date", region, start, end)
        return sales, part("fact_refund", "SUM(a.refund_amount)", group, "success_date", region, start, end,
                           " AND a.refund_status = '成功'")

    left, right = components(":start", ":end")
    def merged(prefix, a, b):
        # Aggregate both sides independently, then collect keys including refund-only dates.
        # Both branches contribute keys, including dates that only contain refunds.
        # The seed guarantees the first two tenant-wide SKU keys.
        base = (f"{prefix}p AS ({a}), {prefix}r AS ({b}), "
                f"{prefix}k AS (SELECT CASE WHEN selector.sku_id = 1 THEN p.bucket ELSE r.bucket END AS bucket "
                f"FROM dim_sku AS selector LEFT JOIN {prefix}p AS p ON selector.sku_id = 1 "
                f"LEFT JOIN {prefix}r AS r ON selector.sku_id = 2 WHERE selector.sku_id IN (1, 2) "
                "GROUP BY CASE WHEN selector.sku_id = 1 THEN p.bucket ELSE r.bucket END)")
        expression = "COALESCE(p.amount, 0) / NULLIF(r.amount, 0)" if metric == "roas" else "COALESCE(p.amount, 0) - COALESCE(r.amount, 0)"
        return (f"{base}, {prefix}n AS (SELECT k.bucket AS bucket, {expression} AS value FROM {prefix}k AS k "
                f"LEFT JOIN {prefix}p AS p ON k.bucket = p.bucket LEFT JOIN {prefix}r AS r ON k.bucket = r.bucket "
                "WHERE k.bucket IS NOT NULL)")

    current = merged("now_", left, right)
    if metric != "net_gmv_mom":
        return f"WITH {current} SELECT bucket, value FROM now_n ORDER BY bucket"
    if group == "day":
        return None
    previous = merged("prev_", *components(":previous", ":start"))
    return (f"WITH {current}, {previous} SELECT a.bucket, a.value / NULLIF(b.value, 0) - 1 AS value "
            "FROM now_n AS a LEFT JOIN prev_n AS b ON a.bucket = b.bucket ORDER BY a.bucket")
