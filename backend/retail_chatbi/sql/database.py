import asyncio
import json
import re

import aiomysql

from retail_chatbi.config import Settings
from retail_chatbi.sql.policy import Principal, Rejected, audit, estimated_scan


def database_repair_hint(code, message):
    if code == 1064:
        match = re.search(r" at line (\d+)$", message)
        return f"MySQL 报告第 {match[1]} 行语法错误。" if match else "请检查 MySQL 语法。"
    return {
        1054: "MySQL 报告未知列，请检查表别名和目录中的可用列。",
        1140: "请检查聚合结果与 GROUP BY 的列是否一致。",
        1146: "MySQL 报告表不存在，请仅使用目录中的业务表。",
    }[code]


async def open_pool(settings: Settings):
    return await aiomysql.create_pool(host=settings.mysql_host, port=settings.mysql_port,
                                      user=settings.mysql_user, password=settings.mysql_password,
                                      db="retail_dw", autocommit=True, minsize=1, maxsize=8)


async def execute(pool, settings: Settings, sql: str, params: dict, principal: Principal):
    statement = audit(sql, params, principal, settings.row_limit)
    async with pool.acquire() as connection:
        try:
            async with asyncio.timeout(settings.query_seconds):
                async with connection.cursor() as cursor:
                    await cursor.execute("SET SESSION MAX_EXECUTION_TIME = %s", (int(settings.query_seconds * 1000),))
                    await cursor.execute("SET SESSION sql_notes = 0")
                    await cursor.execute("EXPLAIN FORMAT=JSON " + statement.sql, statement.params)
                    explanation = await cursor.fetchone()
                    try:
                        scan = estimated_scan(json.loads(explanation[0] if explanation else "null"))
                    except (ValueError, KeyError, TypeError) as exc:
                        raise Rejected("scan_unknown", "无法确认 SQL 扫描规模") from exc
                    if scan > settings.scan_budget:
                        raise Rejected("scan_budget", "查询扫描量过大，请缩短期间或增加筛选", scan=scan)
                    await cursor.execute(statement.sql, statement.params)
                    if cursor.description is None:
                        raise Rejected("invalid_sql", "查询未返回结果列", repairable=True)
                    columns = [column[0] for column in cursor.description]
                    rows = await cursor.fetchmany(settings.row_limit + 1)
        except (asyncio.CancelledError, TimeoutError) as exc:
            connection.close()
            if isinstance(exc, TimeoutError):
                raise Rejected("query_timeout", "查询超过执行时限") from exc
            raise
        except (aiomysql.OperationalError, aiomysql.ProgrammingError) as exc:
            if exc.args[0] == 3024:
                raise Rejected("query_timeout", "查询超过执行时限") from exc
            if exc.args[0] in {1054, 1064, 1140, 1146}:
                raise Rejected("invalid_sql", "数据库无法解析查询", repairable=True,
                               repair_hint=database_repair_hint(exc.args[0], str(exc.args[1]))) from exc
            raise
    return {"columns": columns, "rows": rows[:settings.row_limit], "truncated": len(rows) > settings.row_limit,
            "scan": scan, "display_sql": statement.display_sql,
            "bound_period": {"start", "end"} <= statement.bind_names}
