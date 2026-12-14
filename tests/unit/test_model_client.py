import json
from unittest.mock import Mock

import httpx
import pytest

from retail_chatbi.config import Settings
from retail_chatbi.models.client import Models, extract_sql, rewrite_object
from retail_chatbi.sql.policy import Rejected


@pytest.mark.parametrize(("text", "expected"), [
    ('说明\n```json\n{"metric":"orders","group":"day"}\n```', {"metric": "orders", "group": "day"}),
    ('说明 {无效} {"metric":"orders"}', {"metric": "orders"}),
    ('[{"metric":"orders"}]', {}),
    ('{"metric":', {}),
    ('无结构化结果', {}),
])
def test_rewrite_object(text, expected):
    assert rewrite_object(text) == expected


@pytest.mark.parametrize("language", ["sql", "MySQL", ""])
def test_extract_sql_fences(language):
    assert extract_sql(f"结果如下\n```{language}\nSELECT 1\n```\n说明") == "SELECT 1"
    assert extract_sql("SELECT 1") == "SELECT 1"
    assert extract_sql("UNANSWERABLE") == "UNANSWERABLE"


@pytest.mark.parametrize("endpoint", ["/chat/completions", "/embeddings"])
@pytest.mark.parametrize(("failure", "code"), [(429, "model_http_error"), (503, "model_http_error"),
                                               ("timeout", "model_timeout"), ("connect", "model_unavailable"),
                                               (200, "model_response")])
async def test_upstream_errors_are_public_safe(endpoint, failure, code):
    models = Models(Settings(model_mode="live", sql_key="test-secret", embedding_key="test-secret"))
    await models.http.aclose()

    def reply(request):
        assert request.url.path.endswith(endpoint)
        if failure == "timeout":
            raise httpx.ReadTimeout("test-secret", request=request)
        if failure == "connect":
            raise httpx.ConnectError("test-secret", request=request)
        return httpx.Response(failure, text="test-secret")

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as models.http:
        record = Mock()
        with pytest.raises(Rejected) as exc:
            if endpoint == "/embeddings":
                await models.embed(["test"], record)
            else:
                await models.complete("sql", "test", {}, record)
        assert exc.value.code == code and not exc.value.blocked
        assert "test-secret" not in str(exc.value)
        record.assert_not_called()


@pytest.mark.parametrize(("send_dimensions", "model", "base_url", "expected_dimensions"), [
    (False, "fixed-model", "https://provider.test/v1", {}),
    (True, "text-embedding-v4", "https://provider.test/v1", {"dimensions": 1024}),
    (True, "BAAI/bge-m3", "https://provider.test/v1", {}),
    (True, "bge-m3:latest", "https://provider.test/v1", {}),
    (True, "other-model", "http://host.docker.internal:11434/v1", {}),
])
async def test_embedding_dimensions_request(send_dimensions, model, base_url, expected_dimensions):
    settings = Settings(model_mode="live", embedding_key="ollama", embedding_dim=1024,
                        embedding_model=model, embedding_base_url=base_url,
                        embedding_send_dimensions=send_dimensions)
    models = Models(settings)
    await models.http.aclose()
    vector = [0.0] * settings.embedding_dim

    def reply(request):
        assert str(request.url) == base_url + "/embeddings"
        assert json.loads(request.content) == {"model": model, "input": ["test"], **expected_dimensions}
        assert request.extensions["timeout"]["read"] == 60
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": vector}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as models.http:
        assert await models.embed(["test"]) == [vector]


async def test_embedding_validates_dimension_without_request_parameter(monkeypatch):
    monkeypatch.setenv("EMBEDDING_SEND_DIMENSIONS", "false")
    models = Models(Settings(model_mode="live", embedding_key="ollama", embedding_dim=1024))
    await models.http.aclose()

    def reply(request):
        assert "dimensions" not in json.loads(request.content)
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.0]}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as models.http:
        with pytest.raises(Rejected) as exc:
            await models.embed(["test"])
    assert exc.value.code == "model_response"
