ALTER TABLE retail_dw.dim_sku MODIFY unit_cost DECIMAL(12,2) NULL DEFAULT NULL;

CREATE TABLE IF NOT EXISTS retail_meta.schema_migrations (
  version VARCHAR(40) PRIMARY KEY, applied_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
);

CREATE TABLE IF NOT EXISTS retail_meta.data_state (
  tenant_id INT PRIMARY KEY,
  observed_data_before DATE NOT NULL, complete_data_before DATE NOT NULL,
  revision BIGINT UNSIGNED NOT NULL DEFAULT 0,
  indexed_revision BIGINT UNSIGNED NOT NULL DEFAULT 0,
  CHECK (complete_data_before <= observed_data_before),
  CHECK (indexed_revision <= revision)
);

CREATE TABLE IF NOT EXISTS retail_meta.ingest_batches (
  tenant_id INT NOT NULL, batch_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  idempotency_key VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  content_hash CHAR(64) CHARACTER SET ascii NOT NULL,
  actor VARCHAR(32) NOT NULL, source ENUM('csv','simulate') NOT NULL,
  revision BIGINT UNSIGNED NOT NULL,
  status ENUM('committed','syncing','ready','sync_failed') NOT NULL DEFAULT 'committed',
  counts JSON NOT NULL, summary JSON NOT NULL,
  error_code VARCHAR(64), attempts INT UNSIGNED NOT NULL DEFAULT 0,
  created_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (tenant_id, batch_id), UNIQUE KEY (tenant_id, idempotency_key),
  UNIQUE KEY (tenant_id, revision)
);

CREATE TABLE IF NOT EXISTS retail_meta.ingest_outbox (
  tenant_id INT NOT NULL, revision BIGINT UNSIGNED NOT NULL,
  batch_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  event_type VARCHAR(40) NOT NULL,
  payload JSON NOT NULL,
  PRIMARY KEY (tenant_id, revision),
  FOREIGN KEY (tenant_id, batch_id) REFERENCES retail_meta.ingest_batches(tenant_id, batch_id)
);
