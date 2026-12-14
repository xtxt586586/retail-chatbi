SELECT COUNT(*) FROM fact_order
WHERE tenant_id = 1 AND paid_date >= %s AND paid_date < %s
AND (%s IS NULL OR region_id = %s)
