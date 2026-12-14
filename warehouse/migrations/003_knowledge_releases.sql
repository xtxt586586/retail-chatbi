CREATE TABLE IF NOT EXISTS retail_meta.knowledge_releases (
  tenant_id INT NOT NULL,
  release_id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  catalog_version VARCHAR(64) NOT NULL,
  parent_version VARCHAR(64),
  embedding_fingerprint CHAR(64) CHARACTER SET ascii NOT NULL,
  embedding_model VARCHAR(160) NOT NULL,
  embedding_dimension INT UNSIGNED NOT NULL,
  milvus_collection VARCHAR(100) NOT NULL,
  es_index VARCHAR(100) NOT NULL,
  fingerprint CHAR(64) CHARACTER SET ascii NOT NULL,
  validation JSON NOT NULL,
  status ENUM('queued','validating','building','ready','failed') NOT NULL,
  actor VARCHAR(32) NOT NULL,
  created_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (tenant_id, release_id),
  KEY ix_knowledge_releases_status (tenant_id, status, created_at)
);

SET @extend_index_state = IF(
  (SELECT COUNT(*) FROM information_schema.columns
   WHERE table_schema='retail_meta' AND table_name='index_state' AND column_name='switch_generation') = 0,
  'ALTER TABLE retail_meta.index_state ADD previous_version VARCHAR(64), ADD switched_at TIMESTAMP(6) NULL, ADD switch_generation BIGINT UNSIGNED NOT NULL DEFAULT 0',
  'DO 0'
);
PREPARE extend_index_state FROM @extend_index_state;
EXECUTE extend_index_state;
DEALLOCATE PREPARE extend_index_state;
