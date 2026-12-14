import re
from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError, SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import traverse_scope

from retail_chatbi.catalog import SCHEMA


@dataclass(frozen=True)
class Principal:
    user: str
    tenant_id: int
    region_ids: tuple[int, ...]

    @property
    def access_key(self):
        return f"{self.tenant_id}:" + ",".join(map(str, self.region_ids))


class Rejected(Exception):
    def __init__(self, code: str, message: str, *, repairable=False, scan: int | None = None,
                 repair_hint: str | None = None):
        super().__init__(message)
        self.code = code
        self.repairable = repairable
        self.scan = scan
        self.repair_hint = repair_hint or message

    @property
    def blocked(self):
        return self.code in {"scope_denied", "unsafe_sql", "forbidden_table", "sensitive_column", "scan_budget"}


@dataclass(frozen=True)
class Statement:
    sql: str
    params: dict
    display_sql: str
    bind_names: frozenset[str]
    tables: frozenset[str]


FUNCTIONS = {
    "ABS", "AVG", "CAST", "CEIL", "CEILING", "COALESCE", "CONCAT", "COUNT", "DATE",
    "DATE_ADD", "DATE_FORMAT", "DATE_SUB", "DATEDIFF", "DAY", "EXTRACT", "FLOOR",
    "GREATEST", "IF", "IFNULL", "LEAST", "LOWER", "MAX", "MIN", "MONTH", "NULLIF",
    "ROUND", "SUM", "TIMESTAMPDIFF", "TRIM", "UPPER", "YEAR",
}
MYSQL_FUNCTION_NAMES = {exp.TimeToStr: "DATE_FORMAT", exp.TsOrDsToDate: "DATE"}
UNSAFE_FUNCTIONS = {"BENCHMARK", "GET_LOCK", "LOAD_FILE", "RELEASE_ALL_LOCKS", "RELEASE_LOCK", "SLEEP"}
NON_FUNCTION_NODES = (exp.And, exp.Case, exp.Or)
FORBIDDEN = (exp.Into, exp.Lock,
             exp.SessionParameter, exp.Parameter, exp.Hint, exp.Values, exp.Command)
SAFE_DATE_FORMATS = {"%Y-%m", "%Y-%m-%d", "%Y", "%m", "%d"}
FILTER_NODES = (exp.Where, exp.Having, exp.Join, exp.Qualify, exp.Filter, exp.Predicate)
MARKER = "__retail_bind_"
BIND_RE = re.compile(r"__retail_bind_([a-z][a-z0-9_]*)__")
PUBLIC_NAMES = {"retail_dw", "bucket", "value", *SCHEMA,
                *(column for columns in SCHEMA.values() for column in columns)}


def qualification_hint(tree):
    try:
        for scope in traverse_scope(tree):
            for column in scope.columns:
                table = scope.sources.get(column.table)
                if isinstance(table, exp.Table) and table.name in SCHEMA and column.name not in SCHEMA[table.name]:
                    # Unknown identifiers can contain sensitive input.
                    name = column.name if column.name in PUBLIC_NAMES else "未公开列"
                    return f"{table.name}.{name} 不存在。可用列：{', '.join(SCHEMA[table.name])}。"
    except SqlglotError:
        pass
    return "SQL 语法或列引用有误，请检查列归属及列是否已限定表别名。"


def display_sql(tree: exp.Select) -> str:
    preview = tree.copy()
    identifiers = {}
    for name in preview.find_all(exp.Identifier):
        if name.this not in PUBLIC_NAMES:
            name.set("this", identifiers.setdefault(name.this, f"identifier_{len(identifiers) + 1}"))
    for node in preview.find_all(exp.Literal, exp.Boolean, exp.HexString, exp.BitString,
                                 exp.National, exp.ByteString, exp.Introducer, exp.Interval):
        if isinstance(node, exp.Literal) and not node.find_ancestor(*FILTER_NODES):
            if node.is_string and (node.this == "合计" or
                                   isinstance(node.parent, exp.TimeToStr) and node.arg_key == "format"
                                   and node.this in SAFE_DATE_FORMATS):
                continue
            if isinstance(node.parent, exp.Limit) and node.is_int:
                continue
            if node.is_number and len(node.this) <= 4:
                continue
        node.replace(exp.Placeholder())
    # Render bind names for inspection without resolving them to actual parameter values.
    for bind in preview.find_all(exp.Placeholder):
        if bind.name:
            bind.replace(exp.Var(this=":" + bind.name))
    return preview.sql(dialect="mysql", comments=False, pretty=True)


def audit(sql: str, params: dict, principal: Principal, limit: int) -> Statement:
    if len(sql) > 9000 or MARKER in sql.lower():
        raise Rejected("unsafe_sql", "SQL 超出允许范围")
    tree = None
    try:
        parsed = sqlglot.parse(sql, read="mysql")
        if len(parsed) != 1:
            raise Rejected("unsafe_sql", "只允许单条 SELECT")
        tree = parsed[0]
        if tree is None:
            raise Rejected("invalid_sql", "查询缺少 SELECT", repairable=True)
        if not isinstance(tree, (exp.Select, exp.SetOperation)):
            raise Rejected("unsafe_sql", "只允许单条 SELECT")
        if sum(1 for _ in tree.walk()) > 1000:
            raise Rejected("unsafe_sql", "SQL 结构过于复杂")

        for node in tree.walk():
            if isinstance(node, FORBIDDEN) or node.comments:
                raise Rejected("unsafe_sql", "SQL 包含受限结构")
            if isinstance(node, exp.Table) and (node.db or node.catalog or not isinstance(node.this, exp.Identifier)):
                raise Rejected("unsafe_sql", "禁止跨库或表函数查询")
            if isinstance(node, exp.Column) and node.name.lower() in {"unit_cost", "buyer_phone"}:
                raise Rejected("sensitive_column", "查询包含敏感列")
            if isinstance(node, exp.Anonymous) and node.name.upper() in UNSAFE_FUNCTIONS:
                raise Rejected("unsafe_sql", "SQL 包含危险函数")
        for scope in traverse_scope(tree):
            for _, (_, source) in scope.selected_sources.items():
                if isinstance(source, exp.Table) and source.name not in SCHEMA:
                    raise Rejected("forbidden_table", "查询包含受限表")

        for node in tree.walk():
            if isinstance(node, (exp.SetOperation, exp.Lateral)):
                raise Rejected("invalid_sql", "不支持集合操作或 LATERAL，请改用普通 SELECT", repairable=True)
            if isinstance(node, exp.With) and node.args.get("recursive"):
                raise Rejected("invalid_sql", "不支持递归 CTE", repairable=True)
            if isinstance(node, exp.Window):
                raise Rejected("invalid_sql", "不支持窗口函数，请改用普通聚合", repairable=True)
            if isinstance(node, exp.Star) and not isinstance(node.parent, exp.Count):
                raise Rejected("invalid_sql", "请明确列名，禁止列通配符", repairable=True)
            if isinstance(node, exp.Join) and (node.args.get("using") or node.args.get("method")):
                raise Rejected("invalid_sql", "JOIN 必须使用 ON 明确指定连接列", repairable=True)
            if isinstance(node, exp.Func) and not isinstance(node, NON_FUNCTION_NODES):
                if MYSQL_FUNCTION_NAMES.get(type(node), node.sql_name()) not in FUNCTIONS:
                    raise Rejected("invalid_sql", "SQL 包含未批准的函数，请换用白名单内的函数", repairable=True)
            if isinstance(node, exp.Placeholder) and node.name not in params:
                raise Rejected("invalid_sql", "查询参数缺失", repairable=True)

        tree = qualify(tree.copy(), dialect="mysql", schema=SCHEMA, expand_stars=False, quote_identifiers=True)
        scans = []
        for scope in traverse_scope(tree):
            if scope.is_correlated_subquery:
                raise Rejected("invalid_sql", "不支持相关子查询，请改用 JOIN", repairable=True)
            for _, (node, source) in scope.selected_sources.items():
                if isinstance(source, exp.Table):
                    scans.append(node)
        if not scans:
            raise Rejected("invalid_sql", "查询必须读取业务表", repairable=True)
    except ParseError as exc:
        error = exc.errors[0] if exc.errors else {}
        line, col = error.get("line"), error.get("col")
        hint = f"MySQL 语法错误位于第 {line} 行第 {col} 列。" if type(line) is int and type(col) is int else None
        raise Rejected("invalid_sql", "SQL 语法或列引用有误", repairable=True, repair_hint=hint) from exc
    except SqlglotError as exc:
        hint = qualification_hint(tree) if isinstance(tree, exp.Select) else None
        raise Rejected("invalid_sql", "SQL 语法或列引用有误", repairable=True, repair_hint=hint) from exc

    tables = frozenset(table.name for table in scans)
    bound = {**params, "scope_tenant": principal.tenant_id}
    for table in scans:
        name, alias = table.name, table.alias_or_name
        filters = exp.column("tenant_id").eq(exp.Placeholder(this="scope_tenant"))
        if "region_id" in SCHEMA[name] and principal.region_ids:
            regions = []
            for index, region in enumerate(principal.region_ids):
                key = f"scope_region_{index}"
                bound[key] = region
                regions.append(exp.Placeholder(this=key))
            filters = filters.and_(exp.column("region_id").isin(*regions))
        source = exp.Table(this=exp.to_identifier(name, quoted=True), db=exp.to_identifier("retail_dw"))
        columns = [exp.column(col, quoted=True) for col in SCHEMA[name]]
        restricted = exp.select(*columns).from_(source).where(filters)
        table.replace(restricted.subquery(alias, copy=False))
    existing = tree.args.get("limit")
    if existing:
        value = existing.expression
        if not isinstance(value, exp.Literal) or not value.is_int or int(value.this) < 1:
            raise Rejected("invalid_sql", "LIMIT 必须为正整数", repairable=True)
    if tree.args.get("offset"):
        raise Rejected("invalid_sql", "不支持 OFFSET", repairable=True)
    tree = tree.limit(min(int(existing.expression.this), limit + 1) if existing else limit + 1, copy=False)
    preview = display_sql(tree)
    placeholders = list(tree.find_all(exp.Placeholder))
    for placeholder in placeholders:
        name = placeholder.name
        if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
            raise Rejected("invalid_sql", "参数名称无效", repairable=True)
        placeholder.replace(exp.Var(this=f"{MARKER}{name}__"))
    try:
        rendered = tree.sql(dialect="mysql", comments=False).replace("%", "%%")
        if not isinstance(sqlglot.parse_one(rendered, read="mysql"), exp.Select):
            raise Rejected("unsafe_sql", "改写后的查询无法通过验证")
    except SqlglotError as exc:
        raise Rejected("unsafe_sql", "改写后的查询无法通过验证") from exc
    return Statement(BIND_RE.sub(lambda match: f"%({match[1]})s", rendered), bound, preview,
                     frozenset(placeholder.name for placeholder in placeholders), tables)


def estimated_scan(plan: dict) -> int:
    materialized = {}

    def read(node):
        if not isinstance(node, dict):
            return 0, 1, False
        if "nested_loop" in node:
            scanned, prefix, known = 0, 1, False
            for entry in node["nested_loop"]:
                part, produced, seen = read(entry)
                if not seen:
                    raise ValueError("Unknown join access")
                scanned += prefix * part
                prefix = produced
                known = True
            return scanned, prefix, known
        if "table_name" in node:
            key = "rows_examined_per_scan"
            if key not in node and node.get("access_type") not in {"system", "const"}:
                raise ValueError("Unknown table access")
            rows = max(1, int(node.get(key, 1)))
            produced = max(1, int(node.get("rows_produced_per_join", rows)))
            temp = node.get("materialized_from_subquery")
            if temp:
                body = temp.get("query_block")
                if body:
                    cost, _, known = read(body)
                    if not known:
                        raise ValueError("Unknown materialized plan")
                    materialized[body.get("select_id", id(body))] = cost
                elif "sharing_temporary_table_with" not in temp:
                    raise ValueError("Unknown materialized access")
                return 0, produced, True
            if str(node.get("using_join_buffer", "")).startswith("hash"):
                materialized[id(node)] = rows
                return 0, produced, True
            return rows, produced, True
        if node.get("message") in {"Impossible WHERE", "Impossible WHERE noticed after reading const tables",
                                   "no matching row in const table", "No tables used", "Zero limit"}:
            return 0, 1, True
        sections = []
        for value in node.values():
            if isinstance(value, list):
                sections.extend(read(item) for item in value)
            elif isinstance(value, dict):
                sections.append(read(value))
        return sum(part[0] for part in sections), max((part[1] for part in sections), default=1), any(
            part[2] for part in sections
        )

    amount, _, known = read(plan)
    if not known:
        raise ValueError("Unknown MySQL execution plan")
    return amount + sum(materialized.values())
