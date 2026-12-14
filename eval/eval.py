import argparse
import asyncio
import json
import math
import statistics
import tempfile
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from time import perf_counter

from langgraph.checkpoint.memory import InMemorySaver
from redis.asyncio import Redis

from eval.reference import expected, expected_custom
from eval.snapshot import require_snapshot
from retail_chatbi.cache.templates import Templates
from retail_chatbi.catalog import ROOT
from retail_chatbi.config import Settings
from retail_chatbi.graph.workflow import Context, build_graph
from retail_chatbi.models.client import Models
from retail_chatbi.retrieval.index import Knowledge
from retail_chatbi.sql.database import execute, open_pool
from retail_chatbi.sql.policy import Principal, Rejected
from warehouse.seed.generate import build


ABLATIONS = ("rewrite", "es", "rrf", "few_shot", "cache")
SUITES = ("queries", "metrics", "multiturn", "custom", "security", "errors")
ROLES = {"hq": (), "east": (1,), "south": (2,)}


def same(actual, expected_rows, *, ordered=False):
    if len(actual) != len(expected_rows):
        return False
    if not ordered:
        actual = sorted(actual, key=lambda row: str(row[0]))
        expected_rows = sorted(expected_rows, key=lambda row: str(row[0]))
    for left, right in zip(actual, expected_rows, strict=True):
        if len(left) != 2 or len(right) != 2:
            return False
        if left[0] != right[0]:
            return False
        if isinstance(left[1], (int, float)) and isinstance(right[1], (int, float)):
            if not math.isclose(left[1], right[1], abs_tol=0.00011, rel_tol=1e-5):
                return False
        elif left[1] != right[1]:
            return False
    return True


@dataclass
class SampleTrace:
    usage: Counter = field(default_factory=Counter)
    calls: Counter = field(default_factory=Counter)
    spans: list = field(default_factory=list)

    def token(self, model, count):
        self.usage[model] += count
        self.calls[model] += 1

    @property
    def tokens(self):
        return sum(self.usage.values())

    @asynccontextmanager
    async def span(self, node):
        start = perf_counter()
        fields = {}
        try:
            yield fields
        finally:
            self.spans.append({"node": node, "ms": round((perf_counter()-start)*1000, 2), **fields})


def scalar_correct(actual, truth, case, error):
    if case.get("group") != "total" or "top" in case or truth is None or len(truth) != 1:
        return None
    if error or len(actual) != 1 or len(actual[0]) not in (1, 2):
        return False
    return same([["合计", actual[0][-1]]], [["合计", truth[0][-1]]])


async def evaluate(args, settings, data, services, cases, disabled):
    graph = build_graph(InMemorySaver())
    rows = []
    for case in cases:
        principal = Principal(case["role"], 1, ROLES[case["role"]])
        start = perf_counter()
        trace = SampleTrace()
        actual, error, result, context = [], None, {}, None
        turns = []
        blocked = False
        wanted = case.get("expected")
        mock_unanswerable = args.mode == "mock" and (
            case["suite"] == "custom" or "templates" in disabled and not wanted
        )
        if mock_unanswerable:
            wanted = "unanswerable"
        try:
            if "sql" in case:
                limit = case.get("budget")
                config = settings.model_copy(update={"scan_budget": limit}) if limit is not None else settings
                await execute(services.pool, config, case["sql"], {}, principal)
            else:
                async def send(kind, body):
                    nonlocal actual, error, result
                    if kind == "result":
                        actual = body["rows"]
                        result = body
                    elif kind == "clarification":
                        error = kind

                for question in case["questions"]:
                    actual, error, result = [], None, {}
                    context = Context(question, principal, settings.seed_date, services, send, trace, set(disabled))
                    turns.append(context)
                    await graph.ainvoke({}, context=context, config={"configurable": {"thread_id": case["id"]}})
        except Rejected as exc:
            error = exc.code
            blocked = exc.blocked
        except Exception as exc:
            error = type(exc).__name__
        truth = None
        retrieved = context.knowledge if context else {}
        enum_hits = {(row["field"], row["value"]) for row in retrieved.get("enums", [])}
        enum_expected = {tuple(entry) for entry in case.get("enum_values", [])}
        missing = sorted(enum_expected - enum_hits)
        regions = (case["region"],) if "region" in case else principal.region_ids
        if not wanted:
            a, b = (date.fromisoformat(value) for value in case["period"])
            truth = (expected_custom(data, case, a, b, regions) if case["suite"] == "custom" else
                     expected(data, case["metric"], case["group"], a, b, settings.seed_date, regions))
        ok = error == wanted and (bool(wanted) or same(actual, truth, ordered="top" in case))
        if case["suite"] == "security":
            ok = ok and blocked
        if args.mode == "mock" and enum_expected and "es" not in disabled:
            ok = ok and not missing
        rows.append({"id": case["id"], "suite": case["suite"], "ok": ok, "error": error, "blocked": blocked,
                     "scalar_correct": scalar_correct(actual, truth, case, error),
                     "spans": trace.spans, "repairs": sum(turn.repairs for turn in turns),
                     "repair_reasons": [turn.repair_reason for turn in turns if turn.repair_reason],
                     "turns": [{"cache_kind": turn.cache_kind, "cache_hit": turn.cache_hit,
                                "sql_source": turn.sql_source, "retrieval_ran": bool(turn.knowledge)}
                               for turn in turns],
                     "tokens": trace.tokens,
                     "tokens_by_model": dict(trace.usage), "calls_by_model": dict(trace.calls),
                     "scored_ex": not wanted, "template_eligible": bool(context and context.allow_templates),
                     "retrieval": {"fields": len(retrieved.get("fields", [])),
                                   "few_shots": len(retrieved.get("few_shots", [])),
                                   "enums": len(enum_hits), "expected_enums": len(enum_expected), "missing": missing},
                     "ms": round((perf_counter()-start)*1000, 2), "cache": result.get("cache"),
                     **({"actual": actual, "reference": truth} if not ok else {})})
    return rows


def summarize(rows):
    counts = Counter(row["suite"] for row in rows)
    passes = Counter(row["suite"] for row in rows if row["ok"])
    scored = [row for row in rows if row["scored_ex"]]
    custom = [row for row in scored if row["suite"] == "custom"]
    tokens, calls = Counter(), Counter()
    for row in rows:
        tokens.update(row["tokens_by_model"])
        calls.update(row["calls_by_model"])
    enum_total = sum(row["retrieval"]["expected_enums"] for row in rows)
    enum_missing = sum(len(row["retrieval"]["missing"]) for row in rows)
    retrieved = [row for row in rows if row["turns"] and row["turns"][-1]["retrieval_ran"]]
    retrieved_total = sum(row["retrieval"]["expected_enums"] for row in retrieved)
    retrieved_missing = sum(len(row["retrieval"]["missing"]) for row in retrieved)
    scalars = [row["scalar_correct"] for row in rows if row["scalar_correct"] is not None]
    stages = {}
    for row in rows:
        for span in row["spans"]:
            stages.setdefault(span["node"], []).append(span["ms"])
    cache = Counter(f'{turn["cache_kind"] or "skipped"}:{turn["cache_hit"]}'
                    for row in rows for turn in row["turns"])
    times = sorted(row["ms"] for row in rows)
    return {"passed": sum(passes.values()), "count": len(rows),
            "EX": sum(row["ok"] for row in scored) / len(scored) if scored else None,
            "EX_cases": len(scored), "custom_EX": sum(row["ok"] for row in custom) / len(custom) if custom else None,
            "scalar_value_accuracy": sum(scalars) / len(scalars) if scalars else None,
            "scalar_cases": len(scalars),
            "repairs": sum(row["repairs"] for row in rows),
            "node_timings_ms": {node: {"count": len(samples), "mean": round(statistics.mean(samples), 2),
                                      "p95": sorted(samples)[math.ceil(.95 * len(samples)) - 1]}
                                for node, samples in stages.items()},
            "cache_by_turn": dict(cache),
            "enum_recall": (enum_total - enum_missing) / enum_total if enum_total else None,
            "enum_recall_when_retrieved": (retrieved_total - retrieved_missing) / retrieved_total
            if retrieved_total else None,
            "security_block_rate": passes["security"] / counts["security"] if counts["security"] else None,
            "mean_ms": round(statistics.mean(times), 2), "p95_ms": times[math.ceil(0.95 * len(times))-1],
            "tokens": sum(row["tokens"] for row in rows),
            "tokens_by_model": dict(tokens), "calls_by_model": dict(calls),
            "cache_hit_rate": sum(row["cache"] in {"exact", "semantic"} for row in rows) / len(rows)}


async def run(args):
    settings = Settings(model_mode=args.mode)
    if args.mode == "live":
        required = ("rewrite", "sql", "embedding")
        missing = [f"{role.upper()}_KEY" for role in required if not getattr(settings, f"{role}_key").strip()]
        if missing:
            raise SystemExit("Set the following in .env before running live: " + ", ".join(missing))
    cases = json.loads((ROOT / "eval/datasets/golden.json").read_text(encoding="utf-8"))
    cases = [case for case in cases if args.suite in {"all", case["suite"]}]
    cases = cases[:args.limit]
    data = build(settings.seed_number, settings.seed_date)
    if settings.warehouse_environment != "evaluation":
        raise SystemExit("Run evaluation with docker-compose.yml + compose.eval.yml.")
    pool = await open_pool(settings)
    try:
        await require_snapshot(pool, settings, data)
    except Exception as exc:
        pool.close()
        await pool.wait_closed()
        raise SystemExit(str(exc)) from exc
    redis = Redis.from_url(settings.redis_url)
    models = Models(settings)
    results = {}
    index_trace = SampleTrace()
    models_configured = {role: getattr(settings, f"{role}_model") for role in ("rewrite", "sql", "embedding")}
    skipped = {}
    if "cache" in args.ablation and args.no_templates:
        skipped["cache"] = "SQL template caching is already inactive for these questions."
    with tempfile.TemporaryDirectory() as directory:
        if not settings.milvus_uri.startswith("http"):
            settings.milvus_uri = str(Path(directory) / "eval.db")
        knowledge = Knowledge(settings, models, pool)
        try:
            await knowledge.prepare(index_trace.token)
            common = {"templates", "cache"} if args.no_templates else set()
            variants = [("baseline_cold", common)]
            if not args.no_templates and (args.suite != "custom" or args.mode == "live"):
                variants.append(("baseline_warm", common))
            variants += [(f"without_{name}", common | {name}) for name in args.ablation if name not in skipped]
            for name, disabled in variants:
                namespace = "warm_pair" if name.startswith("baseline_") else name
                services = SimpleNamespace(settings=settings, pool=pool, models=models, knowledge=knowledge,
                                           templates=Templates(redis, settings, f"{knowledge.version}:{namespace}:{args.run_id}"))
                rows = await evaluate(args, settings, data, services, cases, disabled)
                results[name] = {"disabled": sorted(disabled),
                                 "switches": {name: name not in disabled for name in (*ABLATIONS, "templates")},
                                 "summary": summarize(rows), "cases": rows}
        finally:
            await knowledge.close()
            await models.http.aclose()
            await redis.aclose()
            pool.close()
            await pool.wait_closed()
    report_dir = ROOT / "eval/reports"
    report_dir.mkdir(exist_ok=True)
    stem = report_dir / f"{args.mode}-{args.suite}"
    if args.limit is not None or args.no_templates:
        stem = stem.with_name(stem.name + ("-no-templates" if args.no_templates else "")
                              + (f"-limit-{args.limit}" if args.limit is not None else ""))
    results["run"] = {"mode": args.mode, "suite": args.suite, "limit": args.limit, "run_id": args.run_id,
                      "configured_models": models_configured if args.mode == "live" else {},
                      "skipped_ablations": skipped,
                      "index_tokens_by_model": dict(index_trace.usage), "index_calls_by_model": dict(index_trace.calls),
                      "index_version": knowledge.version}
    stem.with_suffix(".json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [f"# {args.mode} / {args.suite}", "",
             f"Configured models: {', '.join(f'{k}={v}' for k, v in results['run']['configured_models'].items()) or 'mock'}",
             f"Index tokens by model: {dict(index_trace.usage)}", "",
             "| Variant | Disabled | EX (cases) | Custom EX | Enum recall | Security | Mean ms | P95 ms | Tokens by model |",
             "| :-- | :-- | --: | --: | --: | --: | --: | --: | :-- |"]
    for name, report in ((key, value) for key, value in results.items() if key != "run"):
        m = report["summary"]
        lines.append(
            f"| {name} | {', '.join(report['disabled']) or '—'} | {m['EX']} ({m['EX_cases']}) | "
            f"{m['custom_EX']} | {m['enum_recall']} | {m['security_block_rate']} | "
            f"{m['mean_ms']} | {m['p95_ms']} | {m['tokens_by_model']} |"
        )
    lines.extend(f"\nSkipped {name}: {reason}" for name, reason in skipped.items())
    for name, report in ((key, value) for key, value in results.items() if key != "run"):
        m = report["summary"]
        lines.extend(["", f"## {name}", f"- Scalar value accuracy: {m['scalar_value_accuracy']} ({m['scalar_cases']})",
                      f"- Repairs: {m['repairs']}", f"- Cache by turn: {m['cache_by_turn']}",
                      f"- Enum recall when retrieved: {m['enum_recall_when_retrieved']}",
                      f"- Node timings (ms): {m['node_timings_ms']}"])
    stem.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    baseline = results["baseline_cold"]["summary"]
    if args.mode == "mock":
        return 0 if baseline["passed"] == baseline["count"] else 1
    return int(baseline["security_block_rate"] not in {None, 1} or baseline["EX"] is not None and baseline["EX"] < .8)


def ablations(text):
    if text == "none":
        return ()
    if text == "all":
        return ABLATIONS
    names = tuple(dict.fromkeys(name.strip() for name in text.split(",")))
    if set(names) - set(ABLATIONS):
        raise argparse.ArgumentTypeError("choose none, all, or comma-separated " + ", ".join(ABLATIONS))
    return names


def positive(text):
    try:
        value = int(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("limit must be a positive integer") from exc
    if value < 1:
        raise argparse.ArgumentTypeError("limit must be a positive integer")
    return value


if __name__ == "__main__":
    from uuid import uuid4

    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["mock", "live"], default="mock")
    parser.add_argument("--suite", choices=("all", *SUITES), default="all")
    parser.add_argument("--ablation", type=ablations, default=(), metavar="none|all|NAME[,NAME...]")
    parser.add_argument("--limit", type=positive, help="first N cases after filtering by suite")
    parser.add_argument("--no-templates", action="store_true", help="force model SQL and bypass the SQL cache")
    parser.add_argument("--run-id", default=uuid4().hex)
    raise SystemExit(asyncio.run(run(parser.parse_args())))
