CREATE DATABASE IF NOT EXISTS retail_dw CHARACTER SET utf8mb4;
CREATE DATABASE IF NOT EXISTS retail_meta CHARACTER SET utf8mb4;
USE retail_dw;

CREATE TABLE IF NOT EXISTS dim_region (
  tenant_id INT NOT NULL, region_id INT NOT NULL, region_name VARCHAR(40) NOT NULL,
  PRIMARY KEY (tenant_id, region_id)
);
CREATE TABLE IF NOT EXISTS dim_store (
  tenant_id INT NOT NULL, region_id INT NOT NULL, store_id INT NOT NULL,
  store_name VARCHAR(80) NOT NULL, channel VARCHAR(40) NOT NULL,
  PRIMARY KEY (tenant_id, region_id, store_id),
  FOREIGN KEY (tenant_id, region_id) REFERENCES dim_region(tenant_id, region_id)
);
CREATE TABLE IF NOT EXISTS dim_sku (
  tenant_id INT NOT NULL, sku_id INT NOT NULL, sku_name VARCHAR(80) NOT NULL,
  category VARCHAR(40) NOT NULL, brand VARCHAR(40) NOT NULL, unit_cost DECIMAL(12,2) NOT NULL,
  PRIMARY KEY (tenant_id, sku_id)
);
CREATE TABLE IF NOT EXISTS dim_campaign (
  tenant_id INT NOT NULL, region_id INT NOT NULL, store_id INT NOT NULL, campaign_id INT NOT NULL,
  campaign_name VARCHAR(80) NOT NULL, platform VARCHAR(40) NOT NULL,
  PRIMARY KEY (tenant_id, region_id, store_id, campaign_id),
  FOREIGN KEY (tenant_id, region_id, store_id) REFERENCES dim_store(tenant_id, region_id, store_id)
);
CREATE TABLE IF NOT EXISTS fact_order (
  tenant_id INT NOT NULL, region_id INT NOT NULL, store_id INT NOT NULL, order_id BIGINT NOT NULL,
  paid_date DATE NOT NULL, status VARCHAR(30) NOT NULL, buyer_phone VARCHAR(32),
  PRIMARY KEY (tenant_id, region_id, store_id, order_id),
  INDEX ix_order_date (tenant_id, region_id, paid_date),
  FOREIGN KEY (tenant_id, region_id, store_id) REFERENCES dim_store(tenant_id, region_id, store_id)
);
CREATE TABLE IF NOT EXISTS fact_order_item (
  tenant_id INT NOT NULL, region_id INT NOT NULL, store_id INT NOT NULL, order_id BIGINT NOT NULL,
  item_id BIGINT NOT NULL, paid_date DATE NOT NULL, sku_id INT NOT NULL, campaign_id INT,
  quantity INT NOT NULL, paid_amount DECIMAL(12,2) NOT NULL,
  PRIMARY KEY (tenant_id, region_id, store_id, order_id, item_id),
  INDEX ix_item_date (tenant_id, region_id, paid_date),
  FOREIGN KEY (tenant_id, region_id, store_id, order_id) REFERENCES fact_order(tenant_id, region_id, store_id, order_id),
  FOREIGN KEY (tenant_id, sku_id) REFERENCES dim_sku(tenant_id, sku_id),
  FOREIGN KEY (tenant_id, region_id, store_id, campaign_id) REFERENCES dim_campaign(tenant_id, region_id, store_id, campaign_id)
);
CREATE TABLE IF NOT EXISTS fact_refund (
  tenant_id INT NOT NULL, region_id INT NOT NULL, store_id INT NOT NULL, order_id BIGINT NOT NULL,
  item_id BIGINT NOT NULL, refund_id BIGINT NOT NULL, success_date DATE,
  refund_type VARCHAR(30) NOT NULL, refund_status VARCHAR(30) NOT NULL, refund_amount DECIMAL(12,2) NOT NULL,
  PRIMARY KEY (tenant_id, region_id, store_id, order_id, item_id, refund_id),
  INDEX ix_refund_date (tenant_id, region_id, success_date),
  FOREIGN KEY (tenant_id, region_id, store_id, order_id, item_id)
    REFERENCES fact_order_item(tenant_id, region_id, store_id, order_id, item_id)
);
CREATE TABLE IF NOT EXISTS fact_ad_daily (
  tenant_id INT NOT NULL, region_id INT NOT NULL, store_id INT NOT NULL, campaign_id INT NOT NULL,
  ad_date DATE NOT NULL, spend DECIMAL(12,2) NOT NULL, impressions INT NOT NULL, clicks INT NOT NULL,
  PRIMARY KEY (tenant_id, region_id, store_id, campaign_id, ad_date),
  INDEX ix_ad_date (tenant_id, region_id, ad_date),
  FOREIGN KEY (tenant_id, region_id, store_id, campaign_id)
    REFERENCES dim_campaign(tenant_id, region_id, store_id, campaign_id)
);
CREATE TABLE IF NOT EXISTS retail_meta.catalog (
  tenant_id INT NOT NULL, version VARCHAR(64) NOT NULL, kind VARCHAR(24) NOT NULL,
  name VARCHAR(128) NOT NULL, document JSON NOT NULL,
  PRIMARY KEY (tenant_id, version, kind, name)
);
CREATE TABLE IF NOT EXISTS retail_meta.seed_manifest (
  tenant_id INT PRIMARY KEY, seed_number INT NOT NULL, end_date DATE NOT NULL, digest CHAR(64) NOT NULL
);
CREATE TABLE IF NOT EXISTS retail_meta.warehouse_environment (
  singleton TINYINT PRIMARY KEY, environment VARCHAR(24) NOT NULL,
  CHECK (singleton = 1)
);
CREATE TABLE IF NOT EXISTS retail_meta.index_state (
  tenant_id INT PRIMARY KEY, active_version VARCHAR(64) NOT NULL, fingerprint CHAR(64) NOT NULL
);
