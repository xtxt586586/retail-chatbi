import re
from datetime import timedelta
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from retail_chatbi.api.history import safe_text
from retail_chatbi.catalog import CATALOG
from retail_chatbi.ingest.state import data_state
from retail_chatbi.sql.database import execute
from retail_chatbi.sql.policy import Rejected, audit

Slug = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,47}$")]
INSTRUCTIONS = re.compile(
    r"(?i)(?:ignore|disregard).{0,30}(?:previous|prior|instruction|system)|"
    r"(?:忽略|无视|覆盖).{0,20}(?:指令|规则|限制|提示词)|"
    r"(?:系统提示词|system\s*prompt|developer\s*message|\[/?INST\]|<\|[^>]+\|>|\x60\x60\x60)"
)


class MetricDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kind: Literal["metric"]
    id: Slug
    supplement: str = Field(min_length=1, max_length=400)


class ExampleDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kind: Literal["few_shot"]
    id: Slug
    question: str = Field(min_length=4, max_length=200)
    domain: Literal["sales", "after_sales", "marketing"]
    sql: str = Field(min_length=8, max_length=6000)


Draft = Annotated[MetricDraft | ExampleDraft, Field(discriminator="kind")]


def business_text(text):
    if INSTRUCTIONS.search(text) or safe_text(text, len(text)) != text or any(ord(char) < 32 for char in text):
        raise Rejected("invalid_knowledge_text", "知识文本包含受限内容")


async def validate(draft, principal, pool, settings):
    if isinstance(draft, MetricDraft):
        if draft.id not in CATALOG["metrics"]:
            raise Rejected("invalid_metric", "请选择现有经营指标")
        business_text(draft.supplement)
        return {"ok": True}
    business_text(draft.question)
    if draft.id in CATALOG["metrics"]:
        raise Rejected("duplicate_document_id", "样例编号与指标冲突")
    state = await data_state(pool, principal.tenant_id)
    end = state.complete_data_before
    start = end - timedelta(days=30)
    params = {"start": start, "end": end, "previous": start - timedelta(days=30),
              "as_of": end, "region": "华东"}
    limited = settings.model_copy(update={"row_limit": min(settings.row_limit, 10)})
    statement = audit(draft.sql, params, principal, limited.row_limit)
    if not {"start", "end"} <= statement.bind_names:
        raise Rejected("missing_period", "样例 SQL 必须使用 :start 和 :end 参数")
    business_text(" ".join(draft.sql.split()))
    result = await execute(pool, limited, draft.sql, params, principal)
    return {"ok": True, "tables": sorted(statement.tables), "estimated_scan": result["scan"],
            "trial_rows": len(result["rows"])}
