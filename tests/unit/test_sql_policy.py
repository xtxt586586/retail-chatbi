import pytest

from retail_chatbi.sql.policy import Principal, Rejected, audit, estimated_scan


EAST = Principal("east", 1, (1,))


@pytest.mark.parametrize(("sql", "code"), [
    ("SELECT buyer_phone FROM fact_order", "sensitive_column"),
    ("SELECT o.unit_cost FROM dim_sku AS o", "sensitive_column"),
    ("SELECT order_id FROM fact_order FOR UPDATE", "unsafe_sql"),
    ("SELECT order_id FROM fact_order; SELECT sku_id FROM dim_sku", "unsafe_sql"),
    ("SELECT order_id FROM mysql.fact_order", "unsafe_sql"),
    ("SELECT SLEEP(1) FROM dim_sku", "unsafe_sql"),
    ("SELECT buyer_phone, MD5(order_id) FROM fact_order", "sensitive_column"),
])
def test_forbidden(sql, code):
    with pytest.raises(Rejected) as exc:
        audit(sql, {}, EAST, 200)
    assert exc.value.code == code
    assert exc.value.blocked and not exc.value.repairable


@pytest.mark.parametrize("sql", [
    "SELECT * FROM fact_order",
    "SELECT order_id FROM fact_order JOIN dim_store USING (tenant_id)",
    "SELECT ROW_NUMBER() OVER (ORDER BY order_id) FROM fact_order",
    "SELECT MD5(order_id) FROM fact_order",
    "SELECT o.order_id FROM fact_order AS o WHERE EXISTS "
    "(SELECT r.region_id FROM dim_region AS r WHERE r.region_id=o.region_id)",
])
def test_retry_unsupported_read_only_query(sql):
    with pytest.raises(Rejected) as exc:
        audit(sql, {}, EAST, 200)
    assert exc.value.code == "invalid_sql"
    assert exc.value.repairable and not exc.value.blocked


def test_mysql_function_allowlist():
    statement = audit(
        "SELECT DATEDIFF(paid_date, :start), DATE_FORMAT(paid_date, '%Y-%m'), "
        "IFNULL(order_id, 0), YEAR(paid_date), MONTH(paid_date), DAY(paid_date), "
        "CONCAT('合计', TRIM(order_id)), FLOOR(order_id), CEIL(order_id) "
        "FROM fact_order WHERE paid_date >= :start LIMIT 6",
        {"start": "2026-11-01"}, EAST, 200,
    )
    assert "DATE_FORMAT" in statement.sql
    assert "DATEDIFF(" in statement.sql
    assert "DATE_FORMAT" in statement.display_sql and "'%Y-%m'" in statement.display_sql
    assert "'合计'" in statement.display_sql
    assert statement.display_sql.endswith("LIMIT 6")


def test_wrapped_at_each_scan_and_bind():
    sql = ("WITH orders AS (SELECT order_id, region_id FROM fact_order WHERE region_id = :region) "
           "SELECT o.order_id, r.region_name FROM orders AS o LEFT JOIN dim_region AS r "
           "ON r.region_id = o.region_id")
    result = audit(sql, {"region": 2}, EAST, 19)
    assert result.sql.count("%(scope_region_0)s") == 2
    assert result.sql.count("%(scope_tenant)s") == 2
    assert result.sql.endswith("LIMIT 20")
    assert result.params == {"region": 2, "scope_tenant": 1, "scope_region_0": 1}


def test_scope_and_limit():
    data = audit("SELECT sku_id FROM dim_sku LIMIT 4", {}, EAST, 200)
    assert "%(scope_tenant)s" in data.sql
    assert "%(scope_region_0)s" not in data.sql
    assert data.sql.endswith("LIMIT 4")


def test_display_sql_redacts_literals_and_identifiers_without_changing_execution():
    statement = audit(
        "SELECT '13900001234' AS private_alias, COUNT(*) AS value FROM fact_order "
        "WHERE order_id = 912345 AND status = 'private filter' AND paid_date >= :start",
        {"start": "2026-11-01"}, EAST, 200,
    )
    assert "13900001234" in statement.sql
    assert "912345" in statement.sql
    assert "private_alias" in statement.sql
    assert "13900001234" not in statement.display_sql
    assert "912345" not in statement.display_sql
    assert "private_alias" not in statement.display_sql
    assert "private filter" not in statement.display_sql
    assert "2026-11-01" not in statement.display_sql
    assert statement.display_sql.count("?") == 3
    assert all(bind in statement.display_sql for bind in (":start", ":scope_tenant", ":scope_region_0"))


def test_explain():
    parts = [{"table": {"table_name": "A", "rows_examined_per_scan": 30, "rows_produced_per_join": 12}},
             {"table": {"table_name": "B", "rows_examined_per_scan": 5, "rows_produced_per_join": 15}}]
    assert estimated_scan({"query_block": {"nested_loop": parts}}) == 90
    with pytest.raises(ValueError):
        estimated_scan({"query_block": {"unknown": "unknown"}})
