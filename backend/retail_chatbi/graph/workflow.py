from dataclasses import dataclass, field, replace
from datetime import date
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from retail_chatbi.bi.presentation import describe
from retail_chatbi.graph.intent import (can_skip_rewrite, confirmed_intent, is_confirmation, is_followup,
                                        normalize, roas_suggestion, standard_question)
from retail_chatbi.graph.details import retrieval_view
from retail_chatbi.ingest.state import DataState
from retail_chatbi.sql.database import execute
from retail_chatbi.sql.policy import Rejected
from retail_chatbi.sql.templates import template


class State(TypedDict, total=False):
    previous: dict
    previous_custom_question: list[str] | str | None
    pending_clarification: dict | None


@dataclass
class Context:
    question: str
    principal: object
    today: date
    services: object
    send: object
    trace: object
    disabled: set[str] = field(default_factory=set)
    intent: object = None
    cache_key: str | None = None
    cache_kind: str | None = None
    cache_hit: str = "miss"
    cache_sql: str | None = None
    cached_retrieval: dict | None = None
    vector: list | None = None
    knowledge: dict = field(default_factory=dict)
    allow_templates: bool = False
    model_question: str = ""
    custom_questions: list[str] = field(default_factory=list)
    statement: str | None = None
    sql_source: str | None = None
    result: dict | None = None
    error: str | None = None
    repairs: int = 0
    repair_reason: str | None = None
    data_state: DataState | None = None
    catalog_snapshot: object = None

    @property
    def data_before(self):
        return self.data_state.observed_data_before if self.data_state else self.services.knowledge.cutoff


def build_graph(saver):
    async def rewrite(state: State, runtime: Runtime[Context]):
        c = runtime.context
        await c.send("progress", {"stage": "rewrite"})
        async with c.trace.span("rewrite") as span:
            previous = state.get("previous") if "rewrite" not in c.disabled else None
            pending = confirmed_intent(state.get("pending_clarification"))
            confirmed = pending if is_confirmation(c.question) else None
            prior_custom = state.get("previous_custom_question") if previous else None
            if confirmed:
                c.intent, suggestion = confirmed
                c.model_question = suggestion["question"]
                c.custom_questions = []
            elif prior_custom and is_followup(c.question):
                history = [prior_custom] if isinstance(prior_custom, str) else prior_custom
                # Keep the original request and the ten most recent refinements.
                history = [history[0], *history[1:][-9:]]
                c.custom_questions = [*history, c.question]
                c.model_question = "先前问题（按时间顺序）：\n" + "\n".join(history) + "\n本轮问题：" + c.question
            else:
                c.custom_questions = [] if standard_question(c.question) else [c.question]
                c.model_question = c.question
            c.allow_templates = "templates" not in c.disabled and not c.custom_questions
            try:
                if confirmed:
                    local, skip = c.intent, True
                else:
                    local = normalize(c.question, previous, c.today, visible_before=c.data_before)
                    skip = ("rewrite" in c.disabled or not previous and local.clarification
                            or can_skip_rewrite(c.question, previous, c.today, c.data_before))
            except ValueError as exc:
                raise Rejected("invalid_period", "请检查日期或指标。") from exc
            span["model"] = not skip
            if skip:
                c.intent = local
            else:
                draft = await c.services.models.rewrite(c.question, previous, c.trace.token)
                c.intent = normalize(c.question, previous, c.today, draft, visible_before=c.data_before)
            region = {"华东": 1, "华南": 2}.get(c.intent.region)
            if region and c.principal.region_ids and region not in c.principal.region_ids:
                raise Rejected("scope_denied", "当前账号无权查看该大区")
            if c.principal.region_ids and all(x in c.question for x in ("华东", "华南")):
                raise Rejected("scope_denied", "当前账号无权对比两个大区")
            if region and not all(x in c.question for x in ("华东", "华南")):
                c.principal = replace(c.principal, region_ids=(region,))
            pending_state = None
            if c.intent.clarification:
                suggestion = roas_suggestion(c.question, c.intent)
                message = {"message": c.intent.clarification}
                if suggestion:
                    pending_state = {
                        "intent": suggestion.pop("intent"),
                        "suggestion": suggestion,
                    }
                    message["suggestion"] = suggestion
                await c.send("clarification", message)
        return {"pending_clarification": pending_state}

    async def cache(state: State, runtime: Runtime[Context]):
        c = runtime.context
        await c.send("progress", {"stage": "cache"})
        async with c.trace.span("cache") as span:
            if not {"templates", "cache"} & c.disabled:
                standard = c.allow_templates and template(c.intent) is not None
                c.cache_kind = "template" if standard else "model"
                if not standard and c.data_state and c.data_state.revision != c.data_state.indexed_revision:
                    span["hit"] = c.cache_hit
                    return {}
                revision = c.data_state.indexed_revision if c.data_state and not standard else None
                snap = c.catalog_snapshot
                release = (snap.version, snap.cache_generation) if snap else None
                c.cache_key = c.services.templates.group(c.intent, c.principal, source=c.cache_kind,
                                                         enum_revision=revision, knowledge_release=release)
                c.cache_sql, c.cache_hit, c.cached_retrieval = await c.services.templates.lookup(
                    c.cache_key, c.model_question, exact=not standard, with_metadata=True,
                )
                if not c.cache_sql and standard:
                    c.vector = (await c.services.models.embed([c.model_question], c.trace.token))[0]
                    c.cache_sql, c.cache_hit = await c.services.templates.lookup(c.cache_key, c.model_question, c.vector)
                c.statement = c.cache_sql
                if c.statement:
                    c.sql_source = "cache"
            span["hit"] = c.cache_hit
        return {}

    async def retrieve(state: State, runtime: Runtime[Context]):
        c = runtime.context
        await c.send("progress", {"stage": "retrieve"})
        async with c.trace.span("retrieve") as span:
            if c.vector is None:
                c.vector = (await c.services.models.embed([c.model_question], c.trace.token))[0]
            snapshot = c.catalog_snapshot or c.services.knowledge
            c.knowledge = await snapshot.context(c.model_question, c.vector, c.principal, c.intent, c.disabled)
            span.update(fields=len(c.knowledge["fields"]), enums=len(c.knowledge["enums"]),
                        few_shots=len(c.knowledge["few_shots"]))
        return {}

    async def generate(state: State, runtime: Runtime[Context]):
        c = runtime.context
        await c.send("progress", {"stage": "repair" if c.error else "generate"})
        async with c.trace.span("generate"):
            c.statement = c.services.models.standard_sql(c.intent, c.error, c.allow_templates)
            c.sql_source = None
            if c.statement:
                c.sql_source = "template"
            else:
                c.statement = await c.services.models.sql(
                    c.model_question, c.intent, c.knowledge, c.error, c.trace.token,
                    allow_templates=False,
                )
                c.sql_source = "model"
        return {}

    async def query(state: State, runtime: Runtime[Context]):
        c = runtime.context
        await c.send("progress", {"stage": "query"})
        async with c.trace.span("audit_execute") as span:
            try:
                as_of = c.data_state.complete_data_before if c.data_state else c.today
                c.result = await execute(c.services.pool, c.services.settings, c.statement,
                                         c.intent.params(as_of), c.principal)
            except Rejected as exc:
                if c.cache_kind == "model" and c.sql_source == "cache":
                    await c.services.templates.discard_exact(c.cache_key, c.model_question)
                if not exc.repairable or c.repairs:
                    raise
                c.error, c.repairs = exc.repair_hint, 1
                c.repair_reason = str(exc)
                span["repair"] = exc.code
                c.cache_hit = "miss"
                return {}
            span["estimated_scan"] = c.result["scan"]
            if c.cache_key and c.cache_kind == c.sql_source and not c.knowledge.get("enum_unavailable"):
                if c.sql_source == "template" or c.result["bound_period"]:
                    await c.services.templates.put(
                        c.cache_key, c.model_question, c.statement,
                        c.vector if c.sql_source == "template" else None, exact=c.sql_source == "model",
                        retrieval=retrieval_view(c.knowledge) if c.sql_source == "model" and c.knowledge else None,
                    )
        return {}

    async def present(state: State, runtime: Runtime[Context]):
        c = runtime.context
        await c.send("progress", {"stage": "present"})
        async with c.trace.span("chart_insight"):
            result, chart, insight = describe(c.intent, c.result["rows"], c.result["columns"], c.result["truncated"])
            result["cache"] = c.cache_hit
            result["data_before"] = c.data_before.isoformat()
            await c.send("result", result)
            await c.send("chart", chart)
            await c.send("insight", {"sentences": insight})
        return {"previous": c.intent.model_dump(mode="json"), "previous_custom_question": c.custom_questions or None}

    graph = StateGraph(State, context_schema=Context)
    for node in (rewrite, cache, retrieve, generate, query, present):
        graph.add_node(node.__name__, node)
    graph.add_edge(START, "rewrite")
    def after_rewrite(state: State, runtime: Runtime[Context]):
        return END if runtime.context.intent.clarification else "cache"

    def after_cache(state: State, runtime: Runtime[Context]):
        return "query" if runtime.context.cache_sql else "retrieve"

    def after_query(state: State, runtime: Runtime[Context]):
        c = runtime.context
        if c.result:
            return "present"
        return "generate" if c.knowledge else "retrieve"

    graph.add_conditional_edges("rewrite", after_rewrite, [END, "cache"])
    graph.add_conditional_edges("cache", after_cache, ["query", "retrieve"])
    graph.add_edge("retrieve", "generate")
    graph.add_edge("generate", "query")
    graph.add_conditional_edges("query", after_query, ["present", "generate", "retrieve"])
    graph.add_edge("present", END)
    return graph.compile(checkpointer=saver)
