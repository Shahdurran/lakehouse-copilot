import pytest

from backend.auth import UserContext
from backend.config import Settings
from backend.llm import GatewayLLM, ScriptedLLM, get_llm

SETTINGS = Settings(
    mode="databricks",
    databricks_host="https://dbc-123.cloud.databricks.com/",
    model_service="system.ai.claude-sonnet-4-5",
)
USER = UserContext(email="a@b.com", user_name="a", access_token="user-token")


def test_gateway_llm_targets_unity_gateway_with_user_token():
    llm = GatewayLLM(SETTINGS, USER)
    assert llm.name == "system.ai.claude-sonnet-4-5"
    assert str(llm._client.base_url) == "https://dbc-123.cloud.databricks.com/ai-gateway/mlflow/v1/"
    assert llm._client.api_key == "user-token"


def test_gateway_llm_refuses_without_user_token():
    with pytest.raises(RuntimeError):
        GatewayLLM(SETTINGS, UserContext(email="a", user_name="a", access_token=None))


def test_demo_mode_uses_scripted_llm():
    assert isinstance(get_llm(Settings(mode="demo"), USER), ScriptedLLM)


def test_text_normalizes_reasoning_blocks():
    from backend.llm import _text

    blocks = [{"type": "reasoning", "summary": "thinking"}, {"type": "text", "text": "Answer"}]
    assert _text(blocks) == "Answer"
    assert _text("plain") == "plain"
    assert _text(None) is None
