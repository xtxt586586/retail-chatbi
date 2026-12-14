import hashlib
import json
import random
from datetime import date, timedelta


def build(seed: int, end: date):
    rng = random.Random(seed)
    t = 1
    tables = {
        "dim_region": [(t, 1, "华东"), (t, 2, "华南")],
        "dim_store": [(t, 1, 11, "江南旗舰店", "天猫"), (t, 1, 12, "华东直播店", "抖音"),
                      (t, 2, 21, "岭南旗舰店", "天猫"), (t, 2, 22, "华南直营店", "京东")],
        "dim_sku": [(t, sku, f"{brand} {category} {sku:02}", category, brand, 20 + sku * 3)
                    for sku in range(1, 13) for category in [["家居", "个护", "运动"][sku % 3]]
                    for brand in [["山海", "原木", "西浦", "白露"][sku % 4]]],
        "dim_campaign": [],
        "fact_order": [],
        "fact_order_item": [],
        "fact_refund": [],
        "fact_ad_daily": [],
    }
    order_id = 0
    refund_id = 0
    for _, region, store, _, channel in tables["dim_store"]:
        for campaign in (1, 2):
            tables["dim_campaign"].append((t, region, store, campaign, f"{channel}活动{campaign}", channel))
        for offset in range(120, 0, -1):
            day = end - timedelta(days=offset)
            for campaign in (1, 2):
                spend = rng.randrange(40, 200) if offset % 17 else 0
                impressions = spend * rng.randrange(15, 25)
                tables["fact_ad_daily"].append((t, region, store, campaign, day, spend, impressions,
                                                 impressions // 25))
            for _ in range(rng.randrange(3, 11)):
                order_id += 1
                order = (t, region, store, order_id)
                tables["fact_order"].append((*order, day, "已支付", None))
                for item in range(1, rng.randrange(2, 5)):
                    qty = rng.randrange(1, 4)
                    amount = qty * rng.randrange(29, 190)
                    tables["fact_order_item"].append((*order, item, day, rng.randrange(1, 13),
                                                       rng.choice([1, 2, None]), qty, amount))
                    if rng.random() < 0.18:
                        parts = (amount // 3, amount // 4) if order_id % 7 == 0 else (amount // 2,)
                        for delay, part in enumerate(parts):
                            refund_id += 1
                            refunded = day + timedelta(days=rng.randrange(1, 34) + delay)
                            success = refunded < end and order_id % 11 != 0
                            tables["fact_refund"].append(
                                (*order, item, refund_id, refunded if success else None,
                                 "退货退款" if order_id % 3 else "仅退款",
                                 "成功" if success else "处理中", part)
                            )
    return tables


def digest(tables):
    return hashlib.sha256(json.dumps(tables, default=str, ensure_ascii=False).encode()).hexdigest()
