"""web_search provider selection: Brave by default, Keenable when configured."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from PhyAgentOS.agent.loop import AgentLoop
from PhyAgentOS.agent.tools.web import KEENABLE_SNIPPET_MAX_CHARS, WebSearchTool
from PhyAgentOS.config.schema import Config


@pytest.fixture
def search_transport(monkeypatch):
    """Capture real requests built by WebSearchTool against an in-memory endpoint."""
    client = httpx.AsyncClient
    requests: list[httpx.Request] = []

    def install(payload: dict, status_code: int = 200) -> list[httpx.Request]:
        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(status_code, json=payload)

        monkeypatch.setattr(
            httpx, "AsyncClient",
            lambda **kwargs: client(transport=httpx.MockTransport(handler), **kwargs),
        )
        return requests

    return install


@pytest.fixture(autouse=True)
def _no_search_env(monkeypatch):
    monkeypatch.delenv("BRAVE_API_KEY", raising=False)
    monkeypatch.delenv("KEENABLE_API_KEY", raising=False)


def test_config_defaults_to_brave_and_accepts_keenable() -> None:
    assert Config().tools.web.search.provider == "brave"
    config = Config.model_validate({"tools": {"web": {"search": {"provider": "keenable"}}}})
    assert config.tools.web.search.provider == "keenable"
    assert config.tools.web.search.api_key == ""


async def test_brave_remains_default_and_requires_key(search_transport) -> None:
    requests = search_transport({"web": {"results": []}})
    result = await WebSearchTool().execute(query="robot arm")
    assert result.startswith("Error: Brave Search API key not configured")
    assert requests == []


async def test_brave_request_is_unchanged(search_transport) -> None:
    requests = search_transport(
        {"web": {"results": [{"title": "T", "url": "https://a.example", "description": "D"}]}}
    )
    result = await WebSearchTool(api_key="brave-key").execute(query="robot arm", count=3)
    assert requests[0].url.host == "api.search.brave.com"
    assert requests[0].url.params["count"] == "3"
    assert requests[0].headers["X-Subscription-Token"] == "brave-key"
    assert "1. T\n   https://a.example\n   D" in result


async def test_keenable_without_key_uses_public_endpoint(search_transport) -> None:
    requests = search_transport({
        "results": [
            {
                "title": "Unitree Go2",
                "url": "https://example.com/go2",
                "description": "",
                "snippet": "Quadruped\n\n  robot   with lidar",
            },
            {"title": "Second", "url": "https://example.com/2", "snippet": "x" * 5000},
        ]
    })
    tool = WebSearchTool(provider="keenable", max_results=4)
    result = await tool.execute(query="unitree go2 sdk")

    request = requests[0]
    assert request.method == "POST"
    assert str(request.url) == "https://api.keenable.ai/v1/search/public"
    assert request.headers["X-Keenable-Title"] == "PhyAgentOS"
    assert "X-API-Key" not in request.headers
    assert json.loads(request.content) == {"query": "unitree go2 sdk", "max_results": 4}
    assert "1. Unitree Go2\n   https://example.com/go2\n   Quadruped robot with lidar" in result
    second = result.split("2. Second\n   https://example.com/2\n   ")[1]
    assert second == "x" * KEENABLE_SNIPPET_MAX_CHARS + "..."


async def test_keenable_uses_configured_key(search_transport) -> None:
    requests = search_transport({"results": []})
    tool = WebSearchTool(api_key="kn-key", provider="keenable")
    result = await tool.execute(query="q", count=20)
    assert str(requests[0].url) == "https://api.keenable.ai/v1/search"
    assert requests[0].headers["X-API-Key"] == "kn-key"
    assert json.loads(requests[0].content)["max_results"] == 10
    assert result == "No results for: q"


async def test_keenable_reads_key_from_environment(search_transport, monkeypatch) -> None:
    monkeypatch.setenv("KEENABLE_API_KEY", "env-key")
    monkeypatch.setenv("BRAVE_API_KEY", "brave-key")
    requests = search_transport({"results": []})
    await WebSearchTool(provider="Keenable").execute(query="q")
    assert str(requests[0].url) == "https://api.keenable.ai/v1/search"
    assert requests[0].headers["X-API-Key"] == "env-key"


async def test_keenable_rate_limit_is_reported(search_transport) -> None:
    search_transport({"detail": "rate limited"}, status_code=429)
    result = await WebSearchTool(provider="keenable").execute(query="q")
    assert result.startswith("Error: Keenable search rate limited")


async def test_unknown_provider_is_rejected_without_request(search_transport) -> None:
    requests = search_transport({})
    result = await WebSearchTool(provider="bing").execute(query="q")
    assert result.startswith("Error: unknown web search provider 'bing'")
    assert requests == []


class _StubProvider:
    def get_default_model(self) -> str:
        return "stub-model"


class _StubBus:
    async def publish_outbound(self, message) -> None:
        pass


def test_agent_loop_passes_provider_to_main_and_subagent_tools(tmp_path: Path) -> None:
    loop = AgentLoop(
        bus=_StubBus(),
        provider=_StubProvider(),
        workspace=tmp_path,
        web_search_provider="keenable",
    )
    assert loop.tools.get("web_search").provider == "keenable"
    assert loop.subagents.web_search_provider == "keenable"
