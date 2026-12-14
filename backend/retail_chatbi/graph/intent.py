from datetime import date, timedelta
from typing import Literal, get_args
import re

from pydantic import BaseModel, Field


STANDARD_QUESTION = re.compile(
    r"(?:请问|请|帮我|查看|看一下|统计|查一下|那|同样|再看|"
    r"上个月|上月|这个月|本月|\d{4}年\d{1,2}月|\d{4}-\d{2}-\d{2}|近\d{1,3}天|"
    r"逐日|每天|按日|趋势|各区|各大区|按大区|各渠道|按渠道|各活动|按活动|"
    r"各店铺|各店|按店铺|按店|各类目|按类目|华东区?|华南区?|"
    r"净GMV|净成交额?|净销售额?|退货订单率|退货率|退单率|投放ROAS|ROAS|广告回报|投放回报|"
    r"投放花费|花费|广告支出|支付件数|件数|销量|支付订单数|订单数|订单|单量|"
    r"实付成交额|成交额|实付|GMV|环比|到|至|的|是多少|多少|有哪些|呢|[\s,，。？?])+",
    re.IGNORECASE,
)


def standard_question(text: str) -> bool:
    return STANDARD_QUESTION.fullmatch(text.replace(" ", "")) is not None


def is_followup(text: str) -> bool:
    return (len(text) < 35 and any(marker in text for marker in ("呢", "同样", "那", "环比", "再看"))
            or len(text) < 60 and bool(re.match(
                r"(?:只看|换成|改成|再按|(?:取|看)?前\s*(?:\d+|[一二两三四五六七八九十]+))", text.strip()
            )))


class Intent(BaseModel):
    metric: Literal["net_gmv", "return_rate", "roas", "net_gmv_mom", "orders", "sales", "spend", "quantity", "custom"]
    group: Literal["total", "day", "region", "channel", "store", "campaign", "category"] = "total"
    start: date
    end: date
    region: Literal["华东", "华南"] | None = None
    clarification: str | None = Field(default=None, max_length=180)

    def params(self, today):
        prev = (self.start.replace(day=1) - timedelta(days=1)).replace(day=1)
        return {"start": self.start, "end": self.end, "previous": prev,
                "region": self.region, "as_of": today}


def month_after(value: date):
    return (value.replace(day=28) + timedelta(days=4)).replace(day=1)


METRICS = (
    ("return_rate", ("退货", "退单率")), ("roas", ("ROAS", "广告回报", "投放回报")),
    ("net_gmv_mom", ("环比",)), ("net_gmv", ("净GMV", "净成交", "净销售")),
    ("spend", ("花费", "广告支出")), ("quantity", ("件数", "销量")),
    ("orders", ("订单", "单量")), ("sales", ("GMV", "成交额", "实付")),
)
GROUPS = {
    "day": r"逐日|每天|每一天|按日|趋势",
    "region": r"各(?:个)?(?:大区|区)|(?:按|分)(?:大区|地区)",
    "channel": r"(?:按|分|各(?:个)?)渠道",
    "campaign": r"(?:按|分|各(?:个)?)活动",
    "store": r"(?:按|分|各(?:个)?)店(?:铺)?",
    "category": r"(?:按|分|各(?:个)?)类目",
}
RANKING = re.compile(r"排行|榜单|前\s*(?:\d+|[一二两三四五六七八九十]+)|第[一二三四五六七八九十\d]+名|最高|最低|Top\s*\d+", re.I)
RANK_DIMENSION = re.compile(r"(?:前\s*[\d一二两三四五六七八九十]+\s*(?:个|家)?|最高的|最低的)(类目|店铺|渠道|活动|大区)")
RANK_GROUP = {"类目": "category", "店铺": "store", "渠道": "channel", "活动": "campaign", "大区": "region"}
OUTSIDE_DOMAIN = re.compile(r"^(?:请|帮我|我需要|我想知道|查看|查一下|查询|今天|明天|后天|的|\s)*"
                            r"(?:天气(?:预报)?|气温|空气质量)[。？?！!\s]*$")
UNSUPPORTED_QUESTION = "请改问电商经营数据，例如「上月各渠道净 GMV」或「近 7 天支付订单数」。"
AMBIGUOUS_FOLLOWUP = "请补充要对比的指标或时间范围。"
CONFIRMATION_REPLIES = frozenset({
    "要", "好", "好的", "是", "确认", "可以", "行", "查看", "看", "要看", "好的查看",
    "看投放roas", "查看投放roas", "要看投放roas", "要查看投放roas",
})


def explicit_metric(text: str):
    compact = text.upper().replace(" ", "")
    return next((name for name, signs in METRICS if any(sign in compact for sign in signs)), None)


def clean_draft(draft: dict | None):
    clean = {}
    if not isinstance(draft, dict):
        return clean
    for field in ("metric", "group"):
        value = draft.get(field)
        if isinstance(value, str) and value in get_args(Intent.model_fields[field].annotation):
            clean[field] = value
    message = draft.get("clarification")
    if isinstance(message, str) and 0 < len(message.strip()) <= 180 and message.isprintable():
        clean["clarification"] = message.strip()
    return clean


def date_range(text: str, today: date, visible_before: date | None = None):
    cutoff = visible_before or today
    if "上个月" in text or "上月" in text:
        end = today.replace(day=1)
        return (end - timedelta(days=1)).replace(day=1), end
    if "这个月" in text or "本月" in text:
        return today.replace(day=1), cutoff
    explicit = re.findall(r"\d{4}-\d{2}-\d{2}", text)
    if explicit:
        start = date.fromisoformat(explicit[0])
        end = date.fromisoformat(explicit[-1]) + timedelta(days=1)
        return start, end
    month = re.search(r"(\d{4})年(\d{1,2})月", text)
    if month:
        start = date(int(month[1]), int(month[2]), 1)
        return start, month_after(start)
    recent = re.search(r"近\s*(\d{1,3})\s*天", text)
    if recent:
        return cutoff - timedelta(days=int(recent[1])), cutoff
    return None


def can_skip_rewrite(text: str, history: dict | None, today: date, visible_before: date):
    if history or is_followup(text) or not explicit_metric(text):
        return False
    dates = date_range(text, today, visible_before)
    return dates is not None and (not RANKING.search(text) or explicit_group(text) is not None)


def explicit_group(text: str):
    group = next((name for name, pattern in GROUPS.items() if re.search(pattern, text)), None)
    ranked = RANK_DIMENSION.search(text)
    return group or (RANK_GROUP[ranked[1]] if ranked else None)


def is_confirmation(text: str):
    compact = re.sub(r"[\s，。！？?!、]+", "", text).casefold()
    return compact in CONFIRMATION_REPLIES


def roas_suggestion(text: str, intent: Intent):
    compact = text.upper().replace(" ", "")
    if "ROI" not in compact or "ROAS" in compact:
        return None

    suggested_intent = intent.model_copy(update={"metric": "roas", "clarification": None})
    if (suggested_intent.start.day == 1
            and suggested_intent.end == month_after(suggested_intent.start)):
        period = f"{suggested_intent.start.year}年{suggested_intent.start.month}月"
    else:
        last_day = suggested_intent.end - timedelta(days=1)
        period = f"{suggested_intent.start.isoformat()}至{last_day.isoformat()}"

    region = f"{suggested_intent.region}" if suggested_intent.region else ""
    group_labels = {
        "day": "逐日", "region": "按大区", "channel": "按渠道", "store": "按店铺",
        "campaign": "按活动", "category": "按类目",
    }
    group = group_labels.get(suggested_intent.group, "")
    question = " ".join(value for value in (period, region, group, "投放 ROAS") if value)
    return {
        "label": "查看投放 ROAS",
        "question": question,
        "intent": suggested_intent.model_dump(mode="json"),
    }


def confirmed_intent(pending: dict | None):
    if not isinstance(pending, dict) or not isinstance(pending.get("intent"), dict):
        return None
    try:
        intent = Intent.model_validate(pending["intent"])
    except (TypeError, ValueError):
        return None
    suggestion = pending.get("suggestion")
    if (intent.metric != "roas" or not isinstance(suggestion, dict)
            or not isinstance(suggestion.get("question"), str)
            or not isinstance(suggestion.get("label"), str)):
        return None
    return intent, suggestion


def normalize(text: str, history: dict | None, today: date, draft: dict | None = None, *, visible_before=None):
    short = is_followup(text)
    previous = Intent.model_validate(history) if short and history else None
    compact = text.upper().replace(" ", "")
    metric = explicit_metric(text)
    group = explicit_group(text)
    region = next((name for name in ("华东", "华南") if name in text), None)
    draft = clean_draft(draft)
    ambiguous = short and not previous and (not metric or "环比" in text and not date_range(text, today))
    dates = date_range(text, today, visible_before)
    if dates is None and previous:
        dates = previous.start, previous.end
    cutoff = visible_before or today
    start, end = dates or (cutoff - timedelta(days=7), cutoff)
    metric = metric or (previous.metric if previous else draft.get("metric", "custom"))
    if metric == "net_gmv_mom":
        start = start.replace(day=1)
        end = month_after(start)
    group = group or (previous.group if previous else draft.get("group", "total") if RANKING.search(text) else "total")
    clarification = draft.get("clarification")
    if ambiguous:
        clarification = AMBIGUOUS_FOLLOWUP
    if not previous and OUTSIDE_DOMAIN.fullmatch(text.strip()):
        clarification = UNSUPPORTED_QUESTION
    if "ROI" in compact and "ROAS" not in compact:
        clarification = "投放 ROAS 使用归因成交额与广告花费，利润 ROI 需要成本口径。要查看投放 ROAS 吗？"
    if any(value in text for value in ("华北", "西南", "华中", "东北", "西北")):
        clarification = "当前数据覆盖华东和华南，请选择查询大区。"
    if end <= start or (end - start).days > 366:
        clarification = "请选择有效的日期，单次查询最长为 366 天。"
    if metric == "roas" and group == "category" or metric == "return_rate" and group in {"campaign", "category"}:
        clarification = "该指标无法按所选维度计算，请改用店铺、大区或渠道。"
    if metric == "net_gmv_mom" and group == "day":
        clarification = "净 GMV 环比按自然月计算，请移除逐日分组。"
    if metric == "spend" and group == "category":
        clarification = "广告花费只能按日期、店铺、大区、渠道或活动查看。"
    if all(name in text for name in ("华东", "华南")):
        group, region, previous = "region", None, None
    return Intent(metric=metric, group=group, start=start, end=end,
                  region=region or (previous.region if previous else None), clarification=clarification)
