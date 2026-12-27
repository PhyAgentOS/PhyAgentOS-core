from __future__ import annotations

import hashlib
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).parents[1]))

from PhyAgentOS.skill_runtime.catalog import SkillCatalog  # noqa: E402
from PhyAgentOS.skill_runtime.installer import NodeInstaller  # noqa: E402
from PhyAgentOS.skill_runtime.manager import RuntimeManager, RuntimeManagerError  # noqa: E402
from PhyAgentOS.skill_runtime.runtime_manifest import (  # noqa: E402
    normalize_arch,
    normalize_platform,
)
from PhyAgentOS.skill_runtime.state import RuntimeState, RuntimeStateStore, StateError  # noqa: E402


def _setup(tmp_path: Path) -> tuple[SkillCatalog, Path, Path, RuntimeStateStore]:
    bundles = tmp_path / "bundles"
    bundle = bundles / "move-arm-by-ee"
    bundle.mkdir(parents=True)
    (bundle / "SKILL.md").write_text("# Move arm\n", encoding="utf-8")
    profile = bundle / "profiles" / "mujoco"
    (bundle / "assets").mkdir()
    profile.mkdir(parents=True)
    (profile / "dataflow.yaml").write_text(
        "nodes:\n  - id: gateway\n    path: ${FORGE_RUNTIME_BIN}/gateway\n",
        encoding="utf-8",
    )
    (bundle / "assets" / "scene.xml").write_text("<mujoco/>\n", encoding="utf-8")
    marker = b"#!/bin/sh\n"
    source = tmp_path / "gateway"
    source.write_bytes(marker)
    archive = tmp_path / "gateway.tar.gz"
    with tarfile.open(archive, "w:gz") as bundle_archive:
        bundle_archive.add(source, arcname="gateway")
    archive_sha256 = hashlib.sha256(archive.read_bytes()).hexdigest()
    manifest = {
        "manifest_version": 2,
        "name": "move-arm-by-ee",
        "version": "1.0.0",
        "description": "Move an arm.",
        "skill_document": "SKILL.md",
        "gateway_url": "http://127.0.0.1:19002",
        "required_tools": ["motion.resolve_relative_pose", "motion.move_pose"],
        "profiles": {
            "mujoco": {
                "dataflow": "profiles/mujoco/dataflow.yaml",
                "required_binaries": ["gateway"],
                "required_assets": ["assets/scene.xml"],
            }
        },
        "artifacts": {
            "resolver": "registry",
            "nodes": {
                "gateway": {
                    "artifact_id": "gateway-one",
                    "version": "1.0.0",
                    "platform": normalize_platform(),
                    "arch": normalize_arch(),
                    "artifact_type": "executable_tar_gz",
                    "entrypoint": "gateway",
                    "sha256": archive_sha256,
                }
            },
        },
    }
    (bundle / "skill.yaml").write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")

    runtime = tmp_path / "runtime"
    states = RuntimeStateStore(tmp_path / "state")
    catalog = SkillCatalog(bundles)
    NodeInstaller(runtime, state_store=states).install(
        archive, catalog.get("move-arm-by-ee").artifacts.nodes["gateway"]
    )
    return catalog, runtime, tmp_path / "logs", states


def _manager(tmp_path: Path) -> RuntimeManager:
    catalog, runtime, logs, states = _setup(tmp_path)
    return RuntimeManager(
        catalog=catalog,
        state_store=states,
        runtime_root=runtime,
        logs_root=logs,
        health_timeout_s=0.1,
        poll_interval_s=0,
    )


def test_start_uses_named_attached_launcher_for_relative_mujoco_dataflow(
    tmp_path: Path, monkeypatch
) -> None:
    manager = _manager(tmp_path)
    commands: list[tuple[list[str], Path | None]] = []
    launched: list[tuple[list[str], Path | None, dict[str, str] | None]] = []

    def fake_run(command, *, cwd=None, env=None, timeout):
        commands.append((command, cwd))
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    snapshots = iter([None, {"ok": True}, {"ok": True}])

    class FakeProcess:
        def poll(self):
            return None

    def fake_popen(command, *, cwd=None, env=None, **kwargs):
        launched.append((command, cwd, env))
        return FakeProcess()

    monkeypatch.setattr("shutil.which", lambda name: "dora")
    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    monkeypatch.setattr(manager, "_run", fake_run)
    monkeypatch.setattr(manager, "_gateway_snapshot", lambda manifest: next(snapshots))
    monkeypatch.setattr(manager, "_flow_running", lambda flow_name: True)
    monkeypatch.setattr(
        manager,
        "_tool_context_readiness",
        lambda manifest, tools: {tool_id: True for tool_id in tools},
    )

    state = manager.start("move-arm-by-ee", "mujoco")

    assert state.status == "running"
    start_command, cwd, env = launched[0]
    assert start_command[1:] == [
        "start",
        "--name",
        state.flow_name,
        "dataflow.yaml",
    ]
    assert cwd == manager.runtime_root.parent / "launch" / "profiles" / "mujoco"
    assert env is not None
    assert env["FORGE_RUNTIME_BIN"] == str(manager.runtime_root)
    assert (manager.runtime_root / "gateway").is_file()
    assert env["PAOS_SKILL_ROOT"] == str(manager.catalog.root / "move-arm-by-ee")
    rendered = (cwd / "dataflow.yaml").read_text()
    assert "${FORGE_RUNTIME_BIN}" not in rendered
    assert f"path: {manager.runtime_root}/gateway" in rendered
    assert (
        yaml.safe_load(rendered)["nodes"][0]["env"]["PAOS_RUNTIME_INSTANCE_ID"]
        == state.runtime_instance_id
    )


def test_start_is_idempotent_when_live_runtime_is_ready(tmp_path: Path, monkeypatch) -> None:
    manager = _manager(tmp_path)
    state = RuntimeState(
        skill_name="move-arm-by-ee",
        profile="mujoco",
        status="running",
        flow_name="paos-move-arm-by-ee-mujoco",
        gateway_url="http://127.0.0.1:19002",
    )
    manager.state_store.save(state)
    monkeypatch.setattr(manager, "_flow_running", lambda flow_name: True)
    monkeypatch.setattr(manager, "_gateway_snapshot", lambda manifest: {"ok": True})
    monkeypatch.setattr(
        manager,
        "_tool_context_readiness",
        lambda manifest, tools: {tool_id: True for tool_id in tools},
    )
    monkeypatch.setattr(manager, "_start_flow", lambda *args: pytest.fail("started twice"))

    assert manager.start("move-arm-by-ee", "mujoco").status == "running"


def test_status_marks_stale_running_state_failed(tmp_path: Path, monkeypatch) -> None:
    manager = _manager(tmp_path)
    manager.state_store.save(
        RuntimeState(
            skill_name="move-arm-by-ee",
            profile="mujoco",
            status="running",
            flow_name="paos-move-arm-by-ee-mujoco",
            gateway_url="http://127.0.0.1:19002",
        )
    )
    monkeypatch.setattr(manager, "_flow_running", lambda flow_name: False)
    monkeypatch.setattr(manager, "_gateway_snapshot", lambda manifest: None)

    report = manager.status("move-arm-by-ee")

    assert report.state is not None
    assert report.state.status == "failed"
    assert "Dora flow is not running" in (report.state.last_error or "")


def test_start_failure_rolls_back_flow_and_persists_diagnostic(tmp_path: Path, monkeypatch) -> None:
    manager = _manager(tmp_path)
    stopped: list[tuple[str, bool, bool]] = []
    monkeypatch.setattr("shutil.which", lambda name: "dora")
    monkeypatch.setattr(
        manager,
        "_run",
        lambda command, **kwargs: subprocess.CompletedProcess(command, 0, "", ""),
    )
    monkeypatch.setattr(manager, "_gateway_snapshot", lambda manifest: None)
    monkeypatch.setattr(
        manager,
        "_start_flow",
        lambda *args: (_ for _ in ()).throw(RuntimeManagerError("dora start failed")),
    )
    monkeypatch.setattr(
        manager,
        "_stop_flow",
        lambda flow, *, force, check: stopped.append((flow, force, check)),
    )

    with pytest.raises(RuntimeManagerError, match="dora start failed"):
        manager.start("move-arm-by-ee", "mujoco")

    state = manager.state_store.load("move-arm-by-ee")
    assert state is not None
    assert state.status == "failed"
    assert state.last_error == "dora start failed"
    assert stopped == [(state.flow_name, True, False)]
    assert state.flow_name.endswith(state.runtime_instance_id)


def test_stop_refuses_nonterminal_invocations_without_force(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    manager.state_store.save(
        RuntimeState(
            skill_name="move-arm-by-ee",
            profile="mujoco",
            status="running",
            flow_name="paos-move-arm-by-ee-mujoco",
            gateway_url="http://127.0.0.1:19002",
            active_invocations=("invocation-1",),
        )
    )

    with pytest.raises(RuntimeManagerError, match="non-terminal"):
        manager.stop("move-arm-by-ee")


def _previous_generation(manager: RuntimeManager, status: str = "stopped") -> None:
    manager.state_store.save(
        RuntimeState(
            skill_name="move-arm-by-ee",
            profile="mujoco",
            status=status,
            flow_name="paos-move-arm-by-ee-mujoco",
            gateway_url="http://127.0.0.1:19002",
        )
    )


@pytest.mark.parametrize("after_boot", ["absent", "live", "error"])
def test_start_restores_observation_before_replacing_previous_generation(
    tmp_path, monkeypatch, after_boot
):
    manager = _manager(tmp_path)
    _previous_generation(manager, status="running")
    old = manager.state_store.load("move-arm-by-ee")
    ready = False
    stops = []
    monkeypatch.setattr("shutil.which", lambda name: "dora")
    monkeypatch.setattr(
        manager, "_run", lambda command, **kw: subprocess.CompletedProcess(command, 0, "", "")
    )
    monkeypatch.setattr(manager, "_gateway_snapshot", lambda manifest: None)

    def ensure(*args):
        nonlocal ready
        ready = True

    def observe(flow):
        if not ready or after_boot == "error":
            raise RuntimeManagerError("Cannot confirm Runtime state: dora list failed")
        return after_boot == "live"

    monkeypatch.setattr(manager, "_ensure_dora_up", ensure)
    monkeypatch.setattr(manager, "_flow_running", observe)
    monkeypatch.setattr(manager, "_stop_flow", lambda flow, **kw: stops.append(flow))
    monkeypatch.setattr(
        manager,
        "_start_flow",
        lambda *args: (_ for _ in ()).throw(RuntimeManagerError("reached launch")),
    )
    expected = {
        "absent": "reached launch",
        "live": "Previous Dora flow",
        "error": "Cannot confirm",
    }[after_boot]
    with pytest.raises(RuntimeManagerError, match=expected):
        manager.start("move-arm-by-ee", "mujoco")
    assert ready
    current = manager.state_store.load("move-arm-by-ee")
    if after_boot == "absent":
        assert current.flow_name != old.flow_name
        assert current.flow_name.endswith(current.runtime_instance_id)
        assert stops == [current.flow_name]
    else:
        assert current == old
        assert not stops


def test_start_rejects_node_that_does_not_match_lock(tmp_path: Path) -> None:
    catalog, runtime, logs, states = _setup(tmp_path)
    bundle = catalog.root / "move-arm-by-ee"
    skill = yaml.safe_load((bundle / "skill.yaml").read_text())
    skill["artifacts"]["nodes"]["gateway"]["sha256"] = "0" * 64
    (bundle / "skill.yaml").write_text(yaml.safe_dump(skill))
    manager = RuntimeManager(
        catalog=catalog,
        state_store=states,
        runtime_root=runtime,
        logs_root=logs,
    )

    with pytest.raises(RuntimeManagerError, match="receipt does not match Skill lock"):
        manager.start("move-arm-by-ee", "mujoco")


def test_status_checks_the_profile_tool_list(tmp_path: Path, monkeypatch) -> None:
    manager = _manager(tmp_path)
    bundle = manager.catalog.root / "move-arm-by-ee"
    data = yaml.safe_load((bundle / "skill.yaml").read_text())
    data["profiles"]["mujoco"]["required_tools"] = ["motion.move_pose"]
    (bundle / "skill.yaml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    manager.state_store.save(
        RuntimeState(
            skill_name="move-arm-by-ee",
            profile="mujoco",
            status="running",
            flow_name="paos-move-arm-by-ee-mujoco",
            gateway_url="http://127.0.0.1:19002",
        )
    )
    checked: list[tuple[str, ...]] = []

    def fake_readiness(manifest, tools):
        checked.append(tools)
        return {tool_id: True for tool_id in tools}

    monkeypatch.setattr(manager, "_flow_running", lambda flow_name: True)
    monkeypatch.setattr(manager, "_gateway_snapshot", lambda manifest: {"ok": True})
    monkeypatch.setattr(manager, "_tool_context_readiness", fake_readiness)

    report = manager.status("move-arm-by-ee")

    # The profile override, not the Skill-wide list, is what readiness checks.
    assert checked == [("motion.move_pose",)]
    assert report.ready is True


def test_status_reports_profile_missing_from_installed_bundle(tmp_path: Path, monkeypatch) -> None:
    manager = _manager(tmp_path)
    manager.state_store.save(
        RuntimeState(
            skill_name="move-arm-by-ee",
            profile="mujoco-v2",
            status="running",
            flow_name="paos-move-arm-by-ee-mujoco-v2",
            gateway_url="http://127.0.0.1:19002",
        )
    )
    monkeypatch.setattr(manager, "_flow_running", lambda flow_name: True)

    report = manager.status("move-arm-by-ee")

    assert report.state is not None
    assert report.state.status == "failed"
    assert "mujoco-v2" in (report.state.last_error or "")


def test_start_hook_receives_profile_and_runtime_context(tmp_path, monkeypatch) -> None:
    manager = _manager(tmp_path)
    manifest = manager.catalog.get("move-arm-by-ee")
    hook = manifest.bundle_root / "start.sh"
    hook.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    captured: dict[str, object] = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["env"] = kwargs.get("env")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(subprocess, "run", fake_run)

    manager._run_start_hook(manifest, "mujoco")

    env = captured["env"]
    assert isinstance(env, dict)
    assert env["PAOS_SKILL_PROFILE"] == "mujoco"
    assert env["PAOS_HOOK_PYTHON"] == sys.executable
    assert env["PAOS_SKILL_ROOT"] == str(manifest.bundle_root)
    assert env["PAOS_SKILL_NAME"] == "move-arm-by-ee"
    assert env["PAOS_SKILL_VERSION"] == "1.0.0"
    assert captured["command"] == [
        "/usr/bin/bash",
        str(hook),
        "move-arm-by-ee",
        "1.0.0",
    ]


def test_runtime_state_v2_rejects_old_or_incomplete_records() -> None:
    state = RuntimeState(
        skill_name="runtime-skill",
        profile="local",
        status="running",
        flow_name="paos-runtime-skill-local",
        gateway_url="http://127.0.0.1:19094",
    ).to_dict()
    state["state_version"] = 1
    with pytest.raises(StateError, match="state_version must be 2"):
        RuntimeState.from_dict(state)

    state["state_version"] = 2
    del state["runtime_instance_id"]
    with pytest.raises(StateError, match="missing field.*runtime_instance_id"):
        RuntimeState.from_dict(state)
