import subprocess
from types import SimpleNamespace
from typing import Any

import pytest
from test_skill_runtime_manager import _manager

from PhyAgentOS.skill_runtime.manager import RuntimeManager, RuntimeManagerError
from PhyAgentOS.skill_runtime.state import RuntimeState, RuntimeStateStore


def _state(manager, status="running"):
    state = RuntimeState(
        skill_name="move-arm-by-ee",
        profile="mujoco",
        status=status,
        flow_name="paos-move-arm-by-ee-mujoco",
        gateway_url="http://127.0.0.1:19002",
    )
    manager.state_store.save(state)
    return state


@pytest.mark.parametrize("status", ["running", "stopped"])
def test_missing_cli_cannot_report_a_successful_stop(tmp_path, monkeypatch, status):
    manager = _manager(tmp_path)
    _state(manager, status)
    monkeypatch.setattr("shutil.which", lambda _: None)
    with pytest.raises(RuntimeManagerError, match="dora"):
        manager.stop("move-arm-by-ee")
    assert manager.state_store.load("move-arm-by-ee").status == "failed"


@pytest.mark.parametrize("output,code", [("garbage", 0), ("[]", 1)])
def test_failed_observation_is_not_an_absent_flow(tmp_path, monkeypatch, output, code):
    manager = _manager(tmp_path)
    monkeypatch.setattr("shutil.which", lambda _: "/fake/dora")
    monkeypatch.setattr(
        manager, "_run", lambda *args, **kwargs: subprocess.CompletedProcess(args, code, output, "")
    )
    with pytest.raises(RuntimeManagerError, match="Cannot confirm"):
        manager._flow_running("probe")


def test_successful_cli_exit_with_live_flow_is_failed_stop(tmp_path, monkeypatch):
    manager = _manager(tmp_path)
    _state(manager)
    monkeypatch.setattr("shutil.which", lambda _: "/fake/dora")
    monkeypatch.setattr(
        manager, "_run", lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, "", "")
    )
    monkeypatch.setattr(manager, "_flow_running", lambda _: True)
    with pytest.raises(RuntimeManagerError, match="still running"):
        manager.stop("move-arm-by-ee")
    assert manager.state_store.load("move-arm-by-ee").status == "failed"


def test_force_stop_cleans_owned_processes_even_if_dora_times_out(tmp_path, monkeypatch):
    manager = _manager(tmp_path)
    _state(manager)
    calls = []

    class Processes:
        def __init__(self, root, identity):
            calls.append((root, identity))
            self.live = True

        def snapshot(self):
            return {123: "owned-start-time"} if self.live else {}

        def terminate(self):
            calls.append("terminate")
            self.live = False
            return {}

    monkeypatch.setattr("PhyAgentOS.skill_runtime.manager.RuntimeProcessTracker", Processes)
    monkeypatch.setattr(
        manager,
        "_stop_flow",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeManagerError("timeout")),
    )
    monkeypatch.setattr(manager, "_flow_running", lambda _: False)
    assert manager.stop("move-arm-by-ee", force=True).status == "stopped"
    assert calls[-1] == "terminate"


def test_force_stop_attempts_remote_controls_and_audits_unknown_effects(
    tmp_path, monkeypatch
):
    states = RuntimeStateStore(tmp_path / "states")
    states.save(
        RuntimeState(
            skill_name="runtime-skill",
            profile="local",
            status="running",
            flow_name="paos-runtime-skill-local",
            gateway_url="http://127.0.0.1:19092",
            gateway_identity="gateway-one",
            active_invocations=("action-one",),
            active_sessions=("session-one",),
            active_task_bindings=("binding-one",),
        )
    )

    class Catalog:
        @staticmethod
        def get(_name: str) -> Any:
            return SimpleNamespace(gateway_url="http://127.0.0.1:19092")

    manager = RuntimeManager(
        catalog=Catalog(),  # type: ignore[arg-type]
        state_store=states,
        runtime_root=tmp_path / "runtime",
        logs_root=tmp_path / "logs",
    )
    controls: list[tuple[str, str, str]] = []

    def control(url: str, *, reference: str, operation: str) -> dict[str, Any]:
        controls.append((url, reference, operation))
        return {
            "reference": reference,
            "operation": operation,
            "outcome": "accepted",
            "terminal_proven": False,
        }

    monkeypatch.setattr(manager, "_gateway_snapshot", lambda _: {
        "ok": True, "data": {"gateway_identity": "gateway-one"},
    })
    monkeypatch.setattr(manager, "_request_gateway_control", control)
    monkeypatch.setattr(manager, "_stop_flow", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(manager, "_flow_running", lambda *_args: False)

    stopped = manager.stop("runtime-skill", force=True)

    assert controls == [
        (
            "http://127.0.0.1:19092/invocations/action-one/cancel",
            "action-one",
            "cancel",
        ),
        (
            "http://127.0.0.1:19092/invocations/session-one/stop",
            "session-one",
            "stop",
        ),
    ]
    assert stopped.status == "stopped"
    assert not stopped.active_invocations
    assert not stopped.active_sessions
    assert not stopped.active_task_bindings
    event = stopped.audit_events[-1]
    assert event["event"] == "force_stop_with_active_references"
    assert event["references"] == ["action-one", "binding-one", "session-one"]
    assert all(item["terminal_proven"] is False for item in event["control_attempts"])



@pytest.mark.parametrize("observed", ["replacement", None])
def test_force_stop_skips_remote_controls_for_unverified_gateway(tmp_path, monkeypatch, observed):
    manager = _manager(tmp_path)
    manager.state_store.save(RuntimeState(
        skill_name="move-arm-by-ee",
        profile="mujoco",
        status="running",
        flow_name="paos-move-arm-by-ee-mujoco",
        gateway_url="http://127.0.0.1:19002",
        gateway_identity="original",
        active_invocations=("action-one",),
        active_sessions=("session-one",),
    ))
    snapshot = {"ok": True, "data": {"gateway_identity": observed}} if observed else None
    monkeypatch.setattr(manager, "_gateway_snapshot", lambda _: snapshot)
    monkeypatch.setattr(manager, "_request_gateway_control", lambda *a, **kw: pytest.fail("unexpected POST"))
    monkeypatch.setattr(manager, "_stop_flow", lambda *a, **kw: None)
    monkeypatch.setattr(manager, "_flow_running", lambda _: False)
    stopped = manager.stop("move-arm-by-ee", force=True)
    assert stopped.status == "stopped"
    attempts = stopped.audit_events[-1]["control_attempts"]
    assert [item["operation"] for item in attempts] == ["cancel", "stop"]
    assert all(item["outcome"] == "skipped" and not item["terminal_proven"] for item in attempts)
