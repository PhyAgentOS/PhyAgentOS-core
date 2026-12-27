from __future__ import annotations

import hashlib
import io
import json
import sys
import tarfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from typer.testing import CliRunner

sys.path.insert(0, str(Path(__file__).parents[1]))

from PhyAgentOS.cli.app import app  # noqa: E402
from PhyAgentOS.skill_runtime.agent_tools import SkillAgentTools  # noqa: E402
from PhyAgentOS.skill_runtime.catalog import SkillCatalog  # noqa: E402
from PhyAgentOS.skill_runtime.installer import NodeInstaller, SkillInstaller  # noqa: E402
from PhyAgentOS.skill_runtime.manager import (  # noqa: E402
    RuntimeManagerError,
    RuntimeStatusReport,
)
from PhyAgentOS.skill_runtime.manifest import NodeLock  # noqa: E402
from PhyAgentOS.skill_runtime.registry import (  # noqa: E402
    DownloadCache,
    RegistryArtifact,
)
from PhyAgentOS.skill_runtime.runtime_manifest import (  # noqa: E402
    normalize_arch,
    normalize_platform,
)
from PhyAgentOS.skill_runtime.state import (  # noqa: E402
    RuntimeState,
    RuntimeStateStore,
)


def _write_skill(
    root: Path,
    name: str = "demo",
    *,
    version: str = "1.0.0",
    gateway_url: str = "http://127.0.0.1:19101",
    nodes: dict[str, NodeLock] | None = None,
) -> Path:
    bundle = root / name
    profile = bundle / "profiles" / "local"
    profile.mkdir(parents=True)
    (bundle / "SKILL.md").write_text(
        f"# {name} instructions\n\nUse the demo workflow.\n", encoding="utf-8"
    )
    (profile / "dataflow.yaml").write_text("nodes: []\n", encoding="utf-8")
    manifest: dict[str, Any] = {
        "manifest_version": 2,
        "name": name,
        "version": version,
        "description": f"{name} fixture.",
        "skill_document": "SKILL.md",
        "gateway_url": gateway_url,
        "required_tools": ["demo.query"],
        "profiles": {"local": {"dataflow": "profiles/local/dataflow.yaml"}},
    }
    if nodes:
        manifest["profiles"]["local"]["required_binaries"] = sorted(nodes)
        manifest["artifacts"] = {
            "resolver": "registry",
            "nodes": {
                node_id: {
                    "artifact_id": lock.artifact_id,
                    "version": lock.version,
                    "platform": lock.platform,
                    "arch": lock.arch,
                    "artifact_type": lock.artifact_type,
                    "entrypoint": lock.entrypoint,
                    "sha256": lock.sha256,
                }
                for node_id, lock in nodes.items()
            },
        }
    (bundle / "skill.yaml").write_text(
        yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8"
    )
    return bundle


def _raw_archive(path: Path, files: dict[str, bytes]) -> None:
    with tarfile.open(path, "w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755
            tar.addfile(info, io.BytesIO(data))


def _distribution_archive(path: Path, files: dict[str, bytes]) -> str:
    embedded = {
        "files": [
            {
                "path": name,
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
            for name, data in files.items()
        ]
    }
    with tarfile.open(path, "w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(data))
        encoded = json.dumps(embedded).encode()
        info = tarfile.TarInfo("archive-manifest.json")
        info.size = len(encoded)
        tar.addfile(info, io.BytesIO(encoded))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _node_lock(archive: Path, artifact_id: str) -> NodeLock:
    return NodeLock(
        node_id="gateway",
        artifact_id=artifact_id,
        version="1.0.0",
        platform=normalize_platform(),
        arch=normalize_arch(),
        artifact_type="executable_tar_gz",
        entrypoint="gateway",
        sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
    )


@dataclass
class _FakeManager:
    catalog: SkillCatalog
    states: dict[str, RuntimeState] = field(default_factory=dict)
    calls: list[tuple[Any, ...]] = field(default_factory=list)
    fail_status: str | None = None
    logs: dict[str, str] = field(default_factory=dict)

    def start(self, skill_name: str, profile: str) -> RuntimeState:
        self.calls.append(("start", skill_name, profile))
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
        if self.fail_status == skill_name:
            raise RuntimeManagerError("synthetic status failure")
        state = self.states.get(skill_name)
        if state is None:
            return RuntimeStatusReport(None, False, False, {})
        manifest = self.catalog.get(skill_name)
        ready = state.status == "running"
        return RuntimeStatusReport(
            state=state,
            flow_running=ready,
            gateway_ready=ready,
            tool_contexts={tool_id: ready for tool_id in manifest.required_tools},
        )

    def stop(self, skill_name: str) -> RuntimeState:
        self.calls.append(("stop", skill_name))
        state = self.states[skill_name].with_status("stopped")
        self.states[skill_name] = state
        return state

    def read_logs(self, skill_name: str, *, lines: int = 200) -> str:
        self.calls.append(("logs", skill_name, lines))
        return self.logs.get(skill_name, "")


class _FakeRegistry:
    def __init__(
        self,
        *,
        skills: dict[str, RegistryArtifact] | None = None,
        nodes: dict[str, RegistryArtifact] | None = None,
        search: list[dict[str, Any]] | None = None,
    ) -> None:
        self.skills = skills or {}
        self.nodes = nodes or {}
        self.search = search or []

    def __enter__(self) -> "_FakeRegistry":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        pass

    def skill(self, name: str, version: str | None = None) -> RegistryArtifact:
        artifact = self.skills[name]
        if version is not None and artifact.version != version:
            raise AssertionError("fixture received an unexpected version")
        return artifact

    def node(
        self, artifact_id: str, *, expected_sha256: str | None = None
    ) -> RegistryArtifact:
        return self.nodes[artifact_id]

    def search_skills(self, query: str = "") -> list[dict[str, Any]]:
        if not query:
            return list(self.search)
        needle = query.casefold()
        return [
            item
            for item in self.search
            if needle in str(item.get("name", "")).casefold()
        ]


def _tools(
    tmp_path: Path,
    *,
    manager: _FakeManager | None = None,
    registry: _FakeRegistry | None = None,
) -> tuple[SkillAgentTools, SkillCatalog, RuntimeStateStore]:
    skills = tmp_path / "skills"
    skills.mkdir(exist_ok=True)
    states = RuntimeStateStore(tmp_path / "state")
    catalog = SkillCatalog(skills)
    active_manager = manager or _FakeManager(catalog)
    active_manager.catalog = catalog
    return (
        SkillAgentTools(
            catalog=catalog,
            state_store=states,
            manager=active_manager,
            installer=SkillInstaller(skills, state_store=states),
            node_installer=NodeInstaller(tmp_path / "runtime", state_store=states),
            registry_factory=(lambda: registry) if registry is not None else None,
        ),
        catalog,
        states,
    )


def test_declarations_are_stable_and_default_constructible(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    tools = SkillAgentTools()

    declarations = {item["name"]: item for item in tools.declarations()}

    assert list(declarations) == [
        "forge_skill_list",
        "forge_skill_search",
        "forge_skill_inspect",
        "forge_skill_read",
        "forge_skill_doctor",
        "forge_runtime_status",
        "forge_runtime_logs",
        "forge_skill_install",
        "forge_runtime_start",
        "forge_runtime_stop",
    ]
    for item in declarations.values():
        assert set(item) == {"name", "description", "parameters"}
        assert item["parameters"]["type"] == "object"
        assert item["parameters"]["additionalProperties"] is False
    for tool_name in (
        "forge_skill_install",
        "forge_runtime_start",
        "forge_runtime_stop",
    ):
        properties = declarations[tool_name]["parameters"]["properties"]
        assert "path" not in properties
        assert "index" not in properties
        assert "registry_url" not in properties
        assert "approved" not in properties
        assert "confirm" not in properties
    assert "force" not in declarations["forge_runtime_stop"]["parameters"]["properties"]


@pytest.mark.asyncio
async def test_list_inspect_read_status_and_logs_use_installed_catalog(
    tmp_path: Path,
) -> None:
    manager = _FakeManager(SkillCatalog(tmp_path / "unused"))
    tools, catalog, states = _tools(tmp_path, manager=manager)
    _write_skill(catalog.root, "demo")
    invalid = catalog.root / "broken"
    invalid.mkdir()
    (invalid / "skill.yaml").write_text("manifest_version: 2\n", encoding="utf-8")
    state = RuntimeState(
        skill_name="demo",
        profile="local",
        status="running",
        flow_name="paos-demo-local",
        gateway_url="http://127.0.0.1:19101",
    )
    states.save(state)
    manager.states["demo"] = state
    manager.logs["demo"] = "line one\nline two\n"

    listing = await tools.execute("forge_skill_list", {}, caller_id="paos:test")
    assert listing.is_error is False
    assert listing.details["skills"][0]["name"] == "demo"
    assert "broken" in listing.details["invalid"]

    inspection = await tools.execute(
        "forge_skill_inspect", {"name": "demo"}, caller_id="paos:test"
    )
    assert inspection.is_error is False
    assert inspection.details["profiles"]["local"]["dataflow_present"] is True
    assert inspection.details["static_ok"] is True
    assert inspection.details["runtime"]["status"] == "running"

    document = await tools.execute(
        "forge_skill_read", {"name": "demo"}, caller_id="paos:test"
    )
    assert document.is_error is False
    assert "Use the demo workflow." in document.content[0]["text"]
    assert document.details["document"] == "SKILL.md"

    status = await tools.execute(
        "forge_runtime_status", {"name": "demo"}, caller_id="paos:test"
    )
    assert status.is_error is False
    assert status.details["ready"] is True
    assert status.details["state"]["status"] == "running"

    logs = await tools.execute(
        "forge_runtime_logs", {"name": "demo", "lines": 5}, caller_id="paos:test"
    )
    assert logs.is_error is False
    assert "line two" in logs.content[0]["text"]

    unknown = await tools.execute("forge_unknown", {}, caller_id="paos:test")
    assert unknown.is_error is True
    assert unknown.details["error"] == "tool_not_available"

    extra = await tools.execute(
        "forge_skill_read",
        {"name": "demo", "path": "/etc/passwd"},
        caller_id="paos:test",
    )
    assert extra.is_error is True
    assert extra.details["error"] == "invalid_arguments"


@pytest.mark.asyncio
async def test_search_uses_injected_source_and_hides_download_coordinates(
    tmp_path: Path,
) -> None:
    registry = _FakeRegistry(
        search=[
            {
                "name": "demo",
                "version": "1.0.0",
                "description": "Demo fixture.",
                "download_url": "https://registry.test/demo.tar.gz?token=secret",
            }
        ]
    )
    tools, _, _ = _tools(tmp_path, registry=registry)

    result = await tools.execute(
        "forge_skill_search", {"query": "dem"}, caller_id="paos:test"
    )

    assert result.is_error is False
    assert result.details["skills"] == [
        {"name": "demo", "version": "1.0.0", "description": "Demo fixture."}
    ]
    assert "registry.test" not in result.content[0]["text"]


@pytest.mark.asyncio
async def test_install_verifies_bundle_and_node_digests_through_fake_registry(
    tmp_path: Path,
) -> None:
    node_archive = tmp_path / "gateway.tar.gz"
    _raw_archive(node_archive, {"gateway": b"#!/bin/sh\nexit 0\n"})
    node_lock = _node_lock(node_archive, "gateway-one")
    files = {
        "skill.yaml": yaml.safe_dump(
            {
                "manifest_version": 2,
                "name": "demo",
                "version": "1.0.0",
                "description": "Demo fixture.",
                "skill_document": "SKILL.md",
                "gateway_url": "http://127.0.0.1:19101",
                "required_tools": ["demo.query"],
                "profiles": {
                    "local": {
                        "dataflow": "profiles/local/dataflow.yaml",
                        "required_binaries": ["gateway"],
                    }
                },
                "artifacts": {
                    "resolver": "registry",
                    "nodes": {
                        "gateway": {
                            "artifact_id": node_lock.artifact_id,
                            "version": node_lock.version,
                            "platform": node_lock.platform,
                            "arch": node_lock.arch,
                            "artifact_type": node_lock.artifact_type,
                            "entrypoint": node_lock.entrypoint,
                            "sha256": node_lock.sha256,
                        }
                    },
                },
            },
            sort_keys=False,
        ).encode(),
        "SKILL.md": b"# Demo\n",
        "profiles/local/dataflow.yaml": b"nodes: []\n",
    }
    skill_archive = tmp_path / "demo.tar.gz"
    skill_digest = _distribution_archive(skill_archive, files)
    archive_bytes = {
        "/demo.tar.gz": skill_archive.read_bytes(),
        "/gateway.tar.gz": node_archive.read_bytes(),
    }
    skill_artifact = RegistryArtifact(
        "https://registry.test/demo.tar.gz",
        skill_digest,
        skill_archive.stat().st_size,
        name="demo",
        version="1.0.0",
    )
    node_artifact = RegistryArtifact(
        "https://registry.test/gateway.tar.gz",
        node_lock.sha256,
        node_archive.stat().st_size,
        name="gateway",
        version="1.0.0",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        payload = archive_bytes[request.url.path]
        return httpx.Response(
            200,
            headers={"Content-Length": str(len(payload))},
            content=payload,
        )

    def new_cache() -> DownloadCache:
        return DownloadCache(
            tmp_path / "cache",
            client=httpx.Client(transport=httpx.MockTransport(handler)),
        )

    skills = tmp_path / "skills"
    skills.mkdir()
    states = RuntimeStateStore(tmp_path / "state")
    catalog = SkillCatalog(skills)
    manager = _FakeManager(catalog)
    tools = SkillAgentTools(
        catalog=catalog,
        state_store=states,
        manager=manager,
        installer=SkillInstaller(skills, state_store=states),
        node_installer=NodeInstaller(tmp_path / "runtime", state_store=states),
        registry_factory=lambda: _FakeRegistry(
            skills={"demo": skill_artifact}, nodes={"gateway-one": node_artifact}
        ),
        cache_factory=new_cache,
    )

    result = await tools.execute(
        "forge_skill_install",
        {"name": "demo", "with_nodes": True},
        caller_id="paos:test",
    )

    assert result.is_error is False
    assert result.details["status"] == "installed"
    assert result.details["missing_nodes"] == []
    assert result.details["nodes"][0]["status"] == "installed"
    assert (skills / "demo" / "skill.yaml").is_file()
    installed_node = (
        tmp_path / "runtime" / "nodes" / "gateway" / "versions" / "gateway-one" / "gateway"
    )
    assert installed_node.read_bytes().startswith(b"#!/bin/sh")

    second = await tools.execute(
        "forge_skill_install", {"name": "demo"}, caller_id="paos:test"
    )
    assert second.is_error is False
    assert second.details["status"] == "already_installed"


@pytest.mark.asyncio
async def test_install_digest_mismatch_is_reported_without_commit(tmp_path: Path) -> None:
    node_archive = tmp_path / "gateway.tar.gz"
    _raw_archive(node_archive, {"gateway": b"binary"})
    node_lock = _node_lock(node_archive, "gateway-one")
    archive = tmp_path / "demo.tar.gz"
    _distribution_archive(
        archive,
        {
            "skill.yaml": yaml.safe_dump(
                {
                    "manifest_version": 2,
                    "name": "demo",
                    "version": "1.0.0",
                    "description": "Demo fixture.",
                    "skill_document": "SKILL.md",
                    "gateway_url": "http://127.0.0.1:19101",
                    "required_tools": ["demo.query"],
                    "profiles": {
                        "local": {
                            "dataflow": "flow.yaml",
                            "required_binaries": ["gateway"],
                        }
                    },
                    "artifacts": {
                        "resolver": "registry",
                        "nodes": {
                            "gateway": {
                                "artifact_id": node_lock.artifact_id,
                                "version": node_lock.version,
                                "platform": node_lock.platform,
                                "arch": node_lock.arch,
                                "artifact_type": node_lock.artifact_type,
                                "entrypoint": node_lock.entrypoint,
                                "sha256": node_lock.sha256,
                            }
                        },
                    },
                },
                sort_keys=False,
            ).encode(),
            "SKILL.md": b"# Demo\n",
            "flow.yaml": b"nodes: []\n",
        },
    )
    skill_digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    wrong_node = RegistryArtifact(
        "https://registry.test/gateway.tar.gz",
        "0" * 64,
        node_archive.stat().st_size,
    )
    skills = tmp_path / "skills"
    skills.mkdir()
    states = RuntimeStateStore(tmp_path / "state")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/demo.tar.gz":
            payload = archive.read_bytes()
            return httpx.Response(
                200,
                headers={"Content-Length": str(len(payload))},
                content=payload,
            )
        pytest.fail("node digest mismatch must not download")

    def new_cache() -> DownloadCache:
        return DownloadCache(
            tmp_path / "cache",
            client=httpx.Client(transport=httpx.MockTransport(handler)),
        )

    tools = SkillAgentTools(
        catalog=SkillCatalog(skills),
        state_store=states,
        manager=_FakeManager(SkillCatalog(skills)),
        installer=SkillInstaller(skills, state_store=states),
        node_installer=NodeInstaller(tmp_path / "runtime", state_store=states),
        registry_factory=lambda: _FakeRegistry(
            skills={
                "demo": RegistryArtifact(
                    "https://registry.test/demo.tar.gz",
                    skill_digest,
                    archive.stat().st_size,
                    version="1.0.0",
                )
            },
            nodes={"gateway-one": wrong_node},
        ),
        cache_factory=new_cache,
    )

    result = await tools.execute(
        "forge_skill_install", {"name": "demo"}, caller_id="paos:test"
    )

    assert result.is_error is True
    assert result.details["error"] == "install_error"
    assert not (skills / "demo").exists()


@pytest.mark.asyncio
async def test_start_refuses_second_managed_runtime_and_notifies_host(
    tmp_path: Path,
) -> None:
    manager = _FakeManager(SkillCatalog(tmp_path / "unused"))
    tools, catalog, states = _tools(tmp_path, manager=manager)
    _write_skill(catalog.root, "demo")
    _write_skill(catalog.root, "other")
    states.save(
        RuntimeState(
            skill_name="other",
            profile="local",
            status="running",
            flow_name="paos-other-local",
            gateway_url="http://127.0.0.1:19102",
        )
    )
    refreshed: list[str] = []
    tools.on_runtime_change = refreshed.append

    conflict = await tools.execute(
        "forge_runtime_start",
        {"name": "demo", "profile": "local"},
        caller_id="paos:test",
    )
    assert conflict.is_error is True
    assert conflict.details["error"] == "runtime_conflict"
    assert manager.calls == []

    states.save(
        RuntimeState(
            skill_name="other",
            profile="local",
            status="stopped",
            flow_name="paos-other-local",
            gateway_url="http://127.0.0.1:19102",
        )
    )
    started = await tools.execute(
        "forge_runtime_start",
        {"name": "demo", "profile": "local"},
        caller_id="paos:test",
    )
    assert started.is_error is False
    assert started.details["runtime_changed"] is True
    assert started.details["ready"] is True
    assert refreshed == ["demo"]

    stopped = await tools.execute(
        "forge_runtime_stop", {"name": "demo"}, caller_id="paos:test"
    )
    assert stopped.is_error is False
    assert stopped.details["runtime_changed"] is True
    assert stopped.details["state"]["status"] == "stopped"
    assert refreshed == ["demo", "demo"]
    assert manager.calls == [
        ("start", "demo", "local"),
        ("stop", "demo"),
    ]


@pytest.mark.asyncio
async def test_runtime_manager_error_is_structured(tmp_path: Path) -> None:
    manager = _FakeManager(SkillCatalog(tmp_path / "unused"), fail_status="demo")
    tools, catalog, _ = _tools(tmp_path, manager=manager)
    _write_skill(catalog.root, "demo")

    result = await tools.execute(
        "forge_runtime_status", {"name": "demo"}, caller_id="paos:test"
    )

    assert result.is_error is True
    assert result.details["error"] == "runtime_error"
    assert "synthetic status failure" in result.details["message"]


@pytest.mark.asyncio
async def test_doctor_reports_missing_locked_node_without_starting_runtime(
    tmp_path: Path,
) -> None:
    tools, catalog, _ = _tools(tmp_path)
    missing_lock = NodeLock(
        node_id="gateway",
        artifact_id="gateway-one",
        version="1.0.0",
        platform=normalize_platform(),
        arch=normalize_arch(),
        artifact_type="executable_tar_gz",
        entrypoint="gateway",
        sha256="a" * 64,
    )
    _write_skill(catalog.root, "demo", nodes={"gateway": missing_lock})

    result = await tools.execute(
        "forge_skill_doctor", {"name": "demo"}, caller_id="paos:test"
    )

    assert result.is_error is False
    assert result.details["ok"] is False
    assert any(
        finding["code"] == "node_missing"
        for finding in result.details["findings"]
    )


def test_cli_local_install_uses_shared_workflow(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    archive = tmp_path / "demo.tar.gz"
    _distribution_archive(
        archive,
        {
            "skill.yaml": yaml.safe_dump(
                {
                    "manifest_version": 2,
                    "name": "demo",
                    "version": "1.0.0",
                    "description": "Demo fixture.",
                    "skill_document": "SKILL.md",
                    "gateway_url": "http://127.0.0.1:19101",
                    "required_tools": ["demo.query"],
                    "profiles": {"local": {"dataflow": "flow.yaml"}},
                },
                sort_keys=False,
            ).encode(),
            "SKILL.md": b"# Demo\n",
            "flow.yaml": b"nodes: []\n",
        },
    )

    result = CliRunner().invoke(
        app, ["skill", "install", str(archive), "--yes"]
    )

    assert result.exit_code == 0, result.output
    assert "Installed Skill" in result.output
    installed = tmp_path / "home" / ".PhyAgentOS" / "skills" / "demo" / "skill.yaml"
    assert installed.is_file()

    second = CliRunner().invoke(
        app, ["skill", "install", str(archive), "--yes"]
    )
    assert second.exit_code == 0, second.output
    assert "already ready" in second.output
