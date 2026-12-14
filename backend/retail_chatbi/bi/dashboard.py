import asyncio
from datetime import date, timedelta

from retail_chatbi.bi.presentation import scalar
from retail_chatbi.graph.intent import Intent
from retail_chatbi.ingest.state import data_state
from retail_chatbi.sql.database import execute
from retail_chatbi.sql.templates import template

METRICS = ("net_gmv", "orders", "return_rate", "roas")
DAY = timedelta(days=1)


def period(start: date, end: date):
    return {"start": start, "end": end}


async def summarize(service, principal):
    watermarks = await data_state(service.pool, principal.tenant_id)
    cutoff = watermarks.complete_data_before
    observed = watermarks.observed_data_before
    end = cutoff.replace(day=1)
    start = (end - DAY).replace(day=1)
    previous = (start - DAY).replace(day=1)
    trend_start = observed - 30 * DAY
    # The audited return template treats paid_date + 30 days <= cutoff as mature.
    mature_end = max(start, min(end, cutoff - 29 * DAY))
    comparable_end = min(start, previous + (mature_end - start))
    query_slots = asyncio.Semaphore(3)

    async def read(metric, group, begin, stop):
        if begin == stop:
            return []
        intent = Intent(metric=metric, group=group, start=begin, end=stop)
        async with query_slots:
            result = await execute(service.pool, service.settings, template(intent), intent.params(cutoff), principal)
        return result["rows"]

    current_periods = {metric: (start, mature_end if metric == "return_rate" else end) for metric in METRICS}
    previous_periods = {metric: (previous, comparable_end if metric == "return_rate" else start) for metric in METRICS}
    async with asyncio.TaskGroup() as task_group:
        current = {metric: task_group.create_task(read(metric, "total", *current_periods[metric])) for metric in METRICS}
        prior = {metric: task_group.create_task(read(metric, "total", *previous_periods[metric])) for metric in METRICS}
        trend = task_group.create_task(read("net_gmv", "day", trend_start, observed))
        channel = task_group.create_task(read("net_gmv", "channel", trend_start, observed))

    def value(task):
        rows = task.result()
        return scalar(rows[0][1]) if rows else None

    metrics = []
    for metric in METRICS:
        actual, baseline = value(current[metric]), value(prior[metric])
        change = None
        if actual is not None and baseline is not None:
            if metric in {"return_rate", "roas"}:
                change = actual - baseline
            elif baseline != 0:
                change = (actual - baseline) / abs(baseline)
        metrics.append({
            "key": metric, "value": actual, "previous": baseline, "change": change,
            "period": period(*current_periods[metric]), "previous_period": period(*previous_periods[metric]),
        })
    by_date = dict(trend.result())
    return {
        "data_before": observed, "observed_data_before": observed, "complete_data_before": cutoff,
        "period": period(start, end), "trend_period": period(trend_start, observed),
        "metrics": metrics,
        "trend": [{"label": trend_start + offset * DAY, "value": scalar(by_date.get(trend_start + offset * DAY, 0))}
                  for offset in range(30)],
        "channels": [{"label": label, "value": scalar(amount)} for label, amount in channel.result()],
    }
