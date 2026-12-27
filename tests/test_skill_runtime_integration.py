from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import yaml

from PhyAgentOS.skill_runtime.catalog import SkillCatalog
from PhyAgentOS.skill_runtime.integration import (
    ActiveRuntimeRegistry,
    ActiveSkillRuntime,
    SkillRuntimeController,
)
from PhyAgentOS.skill_runtime.manager import RuntimeStatusReport
from PhyAgentOS.skill_runtime.state import RuntimeState, RuntimeStateStore


class FakeGatewayClient:
    async def close(self) -> None:
        pass


def _write_runtime_skill(root: Path, name: str, gateway_url: str) -> Path:
    bundle = root / name
    profile = bundle / "profiles" / "local"
    profile.mkdir(parents=True)
    (bundle / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: Synthetic Runtime fixture.\n---\n",
        encoding="utf-8",
    )
    (profile / "dataflow.yaml").write_text("nodes: []\n", encoding="utf-8")
    (bundle / "skill.yaml").write_text(
        yaml.safe_dump(
            {
                "manifest_version": 2,
                "name": name,
                "version": "1.0.0",
                "description": "Synthetic Runtime fixture.",
                "skill_document": "SKILL.md",
                "gateway_url": gateway_url,
                "required_tools": ["demo.query"],
                "profiles": {"local": {"dataflow": "profiles/local/dataflow.yaml"}},
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return bundle


@dataclass
class _FakeRuntimeManager:
    catalog: SkillCatalog
    states: dict[str, RuntimeState]
    fail_start: str | None = None
    not_ready: str | None = None

    def __post_init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    def start(self, skill_name: str, profile: str) -> RuntimeState:
        self.calls.append(("start", skill_name, profile))
        if skill_name == self.fail_start:
            raise RuntimeError("synthetic target startup failure")
        manifest = self.catalog.get(skill_name)
        state = RuntimeState(
            skill_name=skill_name,
            profile=profile,
            status="running",
            flow_name=f"paos-{skill_name}-{profile}",
            gateway_url=manifest.gateway_url,
            gateway_identity=f"gateway-{skill_name}",
        )
        self.states[skill_name] = state
        return state

    def status(self, skill_name: str) -> RuntimeStatusReport:
        self.calls.append(("status", skill_name))
        state = self.states[skill_name]
        manifest = self.catalog.get(skill_name)
        ready = skill_name != self.not_ready
        return RuntimeStatusReport(
            state=state,
            flow_running=ready,
            gateway_ready=ready,
            tool_contexts={tool_id: ready for tool_id in manifest.required_tools},
        )

    def stop(self, skill_name: str, *, force: bool = False) -> RuntimeState:
        self.calls.append(("stop", skill_name, force))
        return self.states[skill_name].with_status("stopped")


async def test_runtime_switch_rolls_back_when_same_gateway_target_fails(
    tmp_path: Path,
) -> None:
    installed = tmp_path / "skills"
    gateway_url = "http://127.0.0.1:19090"
    _write_runtime_skill(installed, "old-skill", gateway_url)
    _write_runtime_skill(installed, "target-skill", gateway_url)
    catalog = SkillCatalog(installed)
    old_state = RuntimeState(
        skill_name="old-skill",
        profile="local",
        status="running",
        flow_name="paos-old-skill-local",
        gateway_url=gateway_url,
        gateway_identity="gateway-old-skill",
    )
    manager = _FakeRuntimeManager(
        catalog=catalog,
        states={"old-skill": old_state},
        fail_start="target-skill",
    )
    registry = ActiveRuntimeRegistry(
        ActiveSkillRuntime(
            skill_name="old-skill",
            skill_version="1.0.0",
            profile="local",
            runtime_instance_id=old_state.runtime_instance_id,
            gateway_url=gateway_url,
            gateway_identity=old_state.gateway_identity,
            client=FakeGatewayClient(),  # type: ignore[arg-type]
            invocation_ids=set(),
            session_ids=set(),
            task_binding_ids=set(),
        )
    )
    controller = SkillRuntimeController(
        registry,
        manager=manager,  # type: ignore[arg-type]
        catalog=catalog,
        state_store=RuntimeStateStore(tmp_path / "states"),
    )

    with pytest.raises(RuntimeError, match="synthetic target startup failure"):
        controller.switch("target-skill", "local")

    assert manager.calls == [
        ("stop", "old-skill", False),
        ("start", "target-skill", "local"),
        ("start", "old-skill", "local"),
        ("status", "old-skill"),
    ]
    restored = registry.current()
    assert restored is not None
    assert restored.skill_name == "old-skill"
    await restored.client.close()


async def test_runtime_registry_atomically_follows_persisted_switch(
    tmp_path: Path,
) -> None:
    installed = tmp_path / "skills"
    _write_runtime_skill(installed, "runtime-skill", "http://127.0.0.1:19091")
    states = RuntimeStateStore(tmp_path / "states")
    first = RuntimeState(
        skill_name="runtime-skill",
        profile="local",
        status="running",
        flow_name="paos-runtime-skill-local",
        gateway_url="http://127.0.0.1:19091",
        gateway_identity="gateway-one",
    )
    states.save(first)
    registry = ActiveRuntimeRegistry(
        catalog=SkillCatalog(installed), state_store=states, auto_refresh=True
    )

    initial = registry.current()
    assert initial is not None
    second = RuntimeState(
        skill_name="runtime-skill",
        profile="local",
        status="running",
        flow_name="paos-runtime-skill-local",
        gateway_url="http://127.0.0.1:19091",
        gateway_identity="gateway-two",
    )
    states.save(second)
    refreshed = registry.current()

    assert refreshed is not None
    assert refreshed.runtime_instance_id == second.runtime_instance_id
    assert refreshed.gateway_identity == "gateway-two"
    assert refreshed.client is not initial.client
    for client in registry.clients_for_close():
        await client.close()


async def test_runtime_switch_cleans_unready_target_before_same_gateway_rollback(
    tmp_path: Path,
) -> None:
    installed = tmp_path / "skills"
    gateway_url = "http://127.0.0.1:19093"
    _write_runtime_skill(installed, "old-skill", gateway_url)
    _write_runtime_skill(installed, "target-skill", gateway_url)
    catalog = SkillCatalog(installed)
    old_state = RuntimeState(
        skill_name="old-skill",
        profile="local",
        status="running",
        flow_name="paos-old-skill-local",
        gateway_url=gateway_url,
        gateway_identity="gateway-old-skill",
    )
    manager = _FakeRuntimeManager(
        catalog=catalog,
        states={"old-skill": old_state},
        not_ready="target-skill",
    )
    registry = ActiveRuntimeRegistry(
        ActiveSkillRuntime(
            skill_name="old-skill",
            skill_version="1.0.0",
            profile="local",
            runtime_instance_id=old_state.runtime_instance_id,
            gateway_url=gateway_url,
            gateway_identity=old_state.gateway_identity,
            client=FakeGatewayClient(),  # type: ignore[arg-type]
            invocation_ids=set(),
            session_ids=set(),
            task_binding_ids=set(),
        )
    )
    controller = SkillRuntimeController(
        registry,
        manager=manager,  # type: ignore[arg-type]
        catalog=catalog,
        state_store=RuntimeStateStore(tmp_path / "states"),
    )

    with pytest.raises(RuntimeError, match="did not become ready"):
        controller.switch("target-skill", "local")

    assert manager.calls == [
        ("stop", "old-skill", False),
        ("start", "target-skill", "local"),
        ("status", "target-skill"),
        ("stop", "target-skill", True),
        ("start", "old-skill", "local"),
        ("status", "old-skill"),
    ]
    restored = registry.current()
    assert restored is not None and restored.skill_name == "old-skill"
    await restored.client.close()
