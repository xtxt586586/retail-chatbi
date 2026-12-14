SELECT
  COALESCE((SELECT SUM(paid_amount) FROM fact_order_item
    WHERE tenant_id=1 AND paid_date >= %s AND paid_date < %s AND (%s IS NULL OR region_id=%s)), 0)
  - COALESCE((SELECT SUM(refund_amount) FROM fact_refund
    WHERE tenant_id=1 AND success_date >= %s AND success_date < %s
      AND refund_status='成功' AND (%s IS NULL OR region_id=%s)), 0)
