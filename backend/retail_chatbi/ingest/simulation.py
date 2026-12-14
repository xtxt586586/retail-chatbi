from datetime import timedelta
from uuid import uuid4

from retail_chatbi.ingest.schema import csv_bytes


def simulation_files(state, today):
    token = uuid4()
    label = token.hex[:8].upper()
    entity_id = 1_000_000 + token.int % 1_000_000_000
    store_name = f"星桥生活{label}旗舰店"
    brand = f"星桥{label}"
    # A delayed warehouse still needs a visible date in the calendar month the user is in.
    first_of_month = today.replace(day=1)
    recent = max(first_of_month, min(today, state.observed_data_before))
    earlier = max(first_of_month, recent - timedelta(days=2))
    scope = {"region_id": 1, "store_id": entity_id}
    order = {**scope, "order_id": entity_id * 10 + 1}
    second_order_id = order["order_id"] + 1
    line = {**order, "item_id": 1}
    rows = {
        "dim_store": [{**scope, "store_name": store_name, "channel": "天猫"}],
        "dim_sku": [{"sku_id": entity_id, "sku_name": f"{brand}轻居系列", "brand": brand, "category": "家居"}],
        "dim_campaign": [{**scope, "campaign_id": 1, "campaign_name": f"星桥{label}上新季", "platform": "天猫"}],
        "fact_order": [{**order, "paid_date": earlier, "status": "已支付"},
                       {**order, "order_id": second_order_id, "paid_date": recent, "status": "已支付"}],
        "fact_order_item": [
            {**line, "paid_date": earlier, "sku_id": entity_id, "campaign_id": 1, "quantity": 2, "paid_amount": 498},
            {**line, "order_id": second_order_id, "paid_date": recent, "sku_id": entity_id, "campaign_id": 1,
             "quantity": 1, "paid_amount": 299},
        ],
        "fact_refund": [
            {**line, "refund_id": 1, "success_date": recent, "refund_type": "仅退款",
             "refund_status": "成功", "refund_amount": 49},
        ],
        "fact_ad_daily": [
            {**scope, "campaign_id": 1, "ad_date": recent, "spend": 90, "impressions": 4300, "clicks": 178},
        ],
    }
    return [(f"{table}.csv", csv_bytes(table, values)) for table, values in rows.items()], {
        "store_name": store_name, "brand": brand, "region_id": 1,
        "first_day": earlier.isoformat(), "last_day": recent.isoformat(),
    }
