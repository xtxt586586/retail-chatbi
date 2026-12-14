from datetime import date
from typing import Literal
from pydantic import Field

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    warehouse_environment: Literal["interactive", "evaluation", "ingestion_test"] = "interactive"

    mysql_host: str = "mysql"
    mysql_port: int = 3306
    mysql_user: str = "retail_reader"
    mysql_password: str = "local-reader-change-me"
    mysql_writer_password: str = "local-writer-change-me"
    mysql_knowledge_writer_password: str = "local-knowledge-change-me"
    mysql_root_password: str = "local-admin-change-me"
    redis_url: str = "redis://redis:6379/0"
    milvus_uri: str = Field(default="/vectors/retail.db", validation_alias="RETAIL_MILVUS_URI")
    elastic_url: str = "http://elasticsearch:9200"
    public_origin: str = "http://localhost:8080,http://127.0.0.1:8080"
    secure_cookie: bool = False
    demo_hq_password: str = "demo-hq-local"
    demo_east_password: str = "demo-east-local"
    demo_south_password: str = "demo-south-local"
    seed_date: date = date(2026, 12, 13)
    seed_number: int = 4637
    scan_budget: int = 200_000
    query_seconds: float = 3
    row_limit: int = 200
    model_mode: Literal["mock", "live"] = "mock"
    rewrite_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    rewrite_key: str = ""
    rewrite_model: str = "qwen-flash"
    sql_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    sql_key: str = ""
    sql_model: str = "qwen-plus"
    embedding_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    embedding_key: str = ""
    embedding_model: str = "text-embedding-v4"
    embedding_dim: int = 1024
    embedding_send_dimensions: bool = True
    cache_threshold: float = 0.96
    langfuse_base_url: str = ""
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""

    @property
    def allowed_origins(self) -> tuple[str, ...]:
        return tuple(value for item in self.public_origin.split(",") if (value := item.strip()))
