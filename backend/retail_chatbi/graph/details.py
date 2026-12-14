from retail_chatbi.catalog import CATALOG, SCHEMA

REGIONS = {1: "华东", 2: "华南"}
PUBLIC_NODES = ("rewrite", "cache", "retrieve", "generate", "audit_execute", "chart_insight")
ENUM_FIELDS = {f"{table}.{column}" for table, columns in CATALOG["enum_fields"].items()
               for column in columns}


def intent_view(context):
    intent = context.intent
    if intent is None:
        return None
    return {
        "metric": intent.metric,
        "group": intent.group,
        "period": {"start": intent.start.isoformat(), "end": intent.end.isoformat()},
        "regions": [REGIONS[region] for region in context.principal.region_ids if region in REGIONS]
        if context.principal.region_ids else list(REGIONS.values()),
    }


def retrieval_view(knowledge):
    fields = [key for key in knowledge["fields"] if "." in key
              and key.split(".", 1)[1] in SCHEMA.get(key.split(".", 1)[0], {})]
    tables = {field.split(".", 1)[0] for field in fields}
    for example in knowledge["few_shots"]:
        tables.update(table for table in example["tables"] if table in SCHEMA)
    enums = [{"field": entry["field"], "value": entry["value"]}
             for entry in knowledge["enums"] if entry["field"] in ENUM_FIELDS
             and isinstance(entry["value"], str) and len(entry["value"]) <= 120]
    tables.update(entry["field"].split(".", 1)[0] for entry in enums)
    return {
        "tables": sorted(tables),
        "fields": fields,
        "metrics": [CATALOG["metrics"][key]["label"] for key in knowledge["metrics"]
                    if key in CATALOG["metrics"]],
        "enums": enums,
        "few_shot_count": len(knowledge["few_shots"]),
        "few_shot_ids": [example["id"] for example in knowledge["few_shots"] if "id" in example],
    }


def public_detail(context, *, outcome, blocked=False, scan=None, scan_budget=None):
    result = context.result
    return {
        "outcome": outcome,
        "knowledge_version": getattr(context.catalog_snapshot, "version", None),
        "intent": intent_view(context),
        "retrieval": retrieval_view(context.knowledge) if context.knowledge else context.cached_retrieval,
        "sql_source": context.sql_source,
        "cached_source": context.cache_kind if context.sql_source == "cache" else None,
        "repairs": {"count": context.repairs, "reason": context.repair_reason},
        "sql": result["display_sql"] if result and outcome == "success" else None,
        "scan_budget": scan_budget,
        "audit": {
            "status": "passed" if result else "blocked" if blocked else "not_run",
            "estimated_scan": result["scan"] if result else scan,
        },
        "timings_ms": {node: context.trace.timings[node] for node in PUBLIC_NODES if node in context.trace.timings},
    }
