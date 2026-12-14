import csv
import io
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from retail_chatbi.ingest.database import WRITE_COLUMNS

MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 20_000
MAX_ERRORS = 50
KEYS = {
    "dim_store": ("region_id", "store_id"),
    "dim_sku": ("sku_id",),
    "dim_campaign": ("region_id", "store_id", "campaign_id"),
    "fact_order": ("region_id", "store_id", "order_id"),
    "fact_order_item": ("region_id", "store_id", "order_id", "item_id"),
    "fact_refund": ("region_id", "store_id", "order_id", "item_id", "refund_id"),
    "fact_ad_daily": ("region_id", "store_id", "campaign_id", "ad_date"),
}
COLUMNS = {table: WRITE_COLUMNS[table][1:] for table in KEYS}
DATES = {"paid_date", "success_date", "ad_date"}
AMOUNTS = {"paid_amount", "refund_amount", "spend"}
COUNTS = {"quantity", "impressions", "clicks"}
TEXT = {"store_name": 80, "sku_name": 80, "campaign_name": 80, "category": 40, "brand": 40,
        "channel": 40, "platform": 40, "status": 30, "refund_type": 30, "refund_status": 30}
CHANNELS = {"天猫", "抖音", "京东", "拼多多", "淘宝", "快手", "自营", "微信小店", "小红书", "唯品会"}
ENUMS = {
    "channel": CHANNELS, "platform": CHANNELS | {"巨量引擎", "阿里妈妈", "京准通", "腾讯广告"},
    "status": {"已支付"}, "refund_type": {"退货退款", "仅退款"},
    "refund_status": {"成功", "处理中", "失败", "已取消"},
}
MESSAGES = {
    "bad_filename": "文件名应为目标表名.csv",
    "bad_encoding": "请使用 UTF-8 编码",
    "bad_csv": "CSV 格式无效",
    "bad_header": "列名必须与模板一致，且不能包含租户或敏感字段",
    "field_count": "列数与表头不一致",
    "invalid_value": "字段值、类型或长度不符合要求",
    "future_date": "业务日期不能晚于上海当前日期",
    "invalid_enum": "字段值不在允许的枚举中",
    "duplicate_key": "同批次内主键重复",
    "refund_date": "退款成功状态和成功日期必须一致",
    "ad_counts": "点击数不能超过曝光数",
    "missing_reference": "关联记录不存在，请一并上传父表或先导入",
    "order_date": "订单与订单明细的支付日期必须一致",
    "refund_before_order": "退款成功日期不能早于支付日期",
    "refund_amount": "累计成功退款不能超过明细实付金额",
}


@dataclass(frozen=True)
class Row:
    table: str
    file: str
    line: int
    values: dict

    @property
    def key(self):
        return tuple(self.values[column] for column in KEYS[self.table])

    def error(self, code, column=None):
        return issue(self.file, self.line, code, column)


def issue(file, line, code, column=None):
    return {"file": file, "line": line, "column": column, "code": code, "message": MESSAGES[code]}


class InvalidBatch(Exception):
    def __init__(self, issues):
        self.issues = issues


class BatchTooLarge(Exception):
    pass


def shanghai_today():
    return datetime.now(ZoneInfo("Asia/Shanghai")).date()


def typed(column, raw, table, today):
    value = raw.strip()
    if not value and (column == "success_date" or column == "campaign_id" and table == "fact_order_item"):
        return None
    if column in TEXT:
        if not value or len(value) > TEXT[column] or any(ord(char) < 32 for char in value):
            raise ValueError("invalid_value")
        if column in ENUMS and value not in ENUMS[column]:
            raise ValueError("invalid_enum")
        return value
    if column in DATES:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError("invalid_value")
        parsed = date.fromisoformat(value)
        if parsed.year < 1000:
            raise ValueError("invalid_value")
        if parsed > today:
            raise ValueError("future_date")
        return parsed
    if column in AMOUNTS:
        if not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,2})?", value):
            raise ValueError("invalid_value")
        return Decimal(value)
    if not re.fullmatch(r"[0-9]{1,19}", value):
        raise ValueError("invalid_value")
    parsed = int(value)
    maximum = 2**63 - 1 if column in {"order_id", "item_id", "refund_id"} else 2**31 - 1
    minimum = 0 if column in {"clicks", "impressions"} else 1
    if not minimum <= parsed <= maximum:
        raise ValueError("invalid_value")
    return parsed


def parse_files(files, today):
    if sum(len(data) for _, data in files) > MAX_BYTES:
        raise BatchTooLarge
    rows, issues, seen = [], [], set()
    count = 0
    for file, data in files:
        table = file.removesuffix(".csv")
        columns = COLUMNS.get(table)
        if columns is None or not file.endswith(".csv"):
            issues.append(issue(file, 1, "bad_filename"))
            continue
        try:
            stream = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
        except UnicodeDecodeError:
            issues.append(issue(file, 1, "bad_encoding"))
            continue
        try:
            header = next(stream, [])
            if Counter(header) != Counter(columns):
                issues.append(issue(file, 1, "bad_header"))
                continue
            while len(issues) < MAX_ERRORS:
                line = stream.line_num + 1
                fields = next(stream, None)
                if fields is None:
                    break
                count += 1
                if count > MAX_ROWS:
                    raise BatchTooLarge
                if len(fields) != len(columns):
                    issues.append(issue(file, line, "field_count"))
                    continue
                values = {}
                for column, raw in zip(header, fields, strict=True):
                    try:
                        values[column] = typed(column, raw, table, today)
                    except ValueError as exc:
                        code = str(exc)
                        issues.append(issue(file, line, code if code in MESSAGES else "invalid_value", column))
                if len(values) != len(columns):
                    continue
                row = Row(table, file, line, values)
                identity = (table, row.key)
                if identity in seen:
                    issues.append(row.error("duplicate_key"))
                seen.add(identity)
                if table == "fact_refund" and (values["refund_status"] == "成功") != bool(values["success_date"]):
                    issues.append(row.error("refund_date", "success_date"))
                if table == "fact_ad_daily" and values["clicks"] > values["impressions"]:
                    issues.append(row.error("ad_counts", "clicks"))
                rows.append(row)
        except csv.Error:
            issues.append(issue(file, stream.line_num or 1, "bad_csv"))
    if not rows and not issues:
        issues.append(issue(files[0][0] if files else "", 2, "bad_csv"))
    if issues:
        raise InvalidBatch(issues[:MAX_ERRORS])
    return sorted(rows, key=lambda row: list(KEYS).index(row.table))


def csv_bytes(table, rows=()):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=COLUMNS[table])
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8-sig")
