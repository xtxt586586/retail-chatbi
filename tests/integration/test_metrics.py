import json
import os
from datetime import date

import pytest

from eval.reference import expected
from eval.eval import same
from retail_chatbi.bi.presentation import scalar
from retail_chatbi.catalog import ROOT
from retail_chatbi.config import Settings
from retail_chatbi.graph.intent import normalize
from retail_chatbi.sql.database import execute, open_pool
from retail_chatbi.sql.policy import Principal, Rejected
from retail_chatbi.sql.templates import template
from warehouse.seed.generate import build


@pytest.mark.skipif(os.getenv("INTEGRATION") != "1", reason="Requires Compose MySQL")
async def test_metrics_and_scoped_sql():
    settings = Settings()
    fixtures = build(settings.seed_number, settings.seed_date)
    cases = json.loads((ROOT / "eval/datasets/golden.json").read_text(encoding="utf-8"))
    pool = await open_pool(settings)
    errors = []
    try:
        for case in cases:
            if case["suite"] not in {"metrics", "queries"}:
                continue
            regions = {"hq": (), "east": (1,), "south": (2,)}[case["role"]]
            principal = Principal(case["role"], 1, regions)
            intent = normalize(case["questions"][0], None, settings.seed_date)
            reference = expected(fixtures, case["metric"], case["group"],
                                 *(date.fromisoformat(d) for d in case["period"]), settings.seed_date, regions)
            try:
                raw = await execute(pool, settings, template(intent), intent.params(settings.seed_date), principal)
            except Rejected as exc:
                errors.append((case["id"], exc.code, repr(exc.__cause__)))
                continue
            actual = [[scalar(v) for v in row] for row in raw["rows"]]
            if not same(actual, reference):
                errors.append((case["id"], "rows", actual[:3], reference[:3]))
    finally:
        pool.close()
        await pool.wait_closed()
    assert not errors, errors
