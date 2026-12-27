"""Read-only recovery of task-owned Forge invocation identities.

Recovery only issues Gateway GETs. A lost Action or Session start response is
never turned into a second POST: the stored invocation identity is queried, and
when no identity was learned the record stays ``unknown``.
"""

from __future__ import annotations

import asyncio
from collections.abc import MutableSet, Sequence
from dataclasses import dataclass, field
from typing import Any

from PhyAgentOS.forge.agent_task import (
    REMOTE_TERMINAL_STATUSES,
    AgentTaskError,
    AgentTaskStatus,
    AgentTaskStore,
    utc_now,
)
from PhyAgentOS.forge.invocation import read_invocation, tool_status_from_response
from PhyAgentOS.forge.tool_client import ForgeToolClient, gateway_identity


@dataclass
class ReconciliationReport:
    """Facts repaired by recovery and references that remain unresolved."""

    reconciled: list[str] = field(default_factory=list)
    released_invocations: list[str] = field(default_factory=list)
    released_sessions: list[str] = field(default_factory=list)
    released_bindings: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)


async def reconcile_tasks(
    *,
    tasks: AgentTaskStore,
    client: ForgeToolClient,
    task_ids: Sequence[str] | None = None,
    invocation_ids: MutableSet[str] | None = None,
    session_ids: MutableSet[str] | None = None,
    task_binding_ids: MutableSet[str] | None = None,
    expected_gateway_identity: str | None = None,
    gateway_url: str | None = None,
    runtime_instance_id: str | None = None,
    skill_name: str | None = None,
    runtime_profile: str | None = None,
    timeout_s: float = 10.0,
) -> ReconciliationReport:
    """Repair execution facts using GETs; report leftovers instead of raising."""
    report = ReconciliationReport()
    if isinstance(task_ids, (str, bytes)):
        raise TypeError("task_ids must be a sequence of task identifiers")
    try:
        await asyncio.wait_for(
            _reconcile(
                tasks=tasks,
                client=client,
                task_ids=task_ids,
                invocation_ids=invocation_ids,
                session_ids=session_ids,
                task_binding_ids=task_binding_ids,
                expected_gateway_identity=expected_gateway_identity,
                gateway_url=gateway_url,
                runtime_instance_id=runtime_instance_id,
                skill_name=skill_name,
                runtime_profile=runtime_profile,
                report=report,
            ),
            timeout=max(0.1, float(timeout_s)),
        )
    except asyncio.TimeoutError:
        report.unresolved.append("reconciliation timed out")
    except Exception as exc:  # noqa: BLE001 - recovery must not block the caller
        report.unresolved.append(f"{type(exc).__name__}: {exc}")
    return report


async def reconcile_runtime_references(
    skill_name: str,
    *,
    states: Any,
    tasks: AgentTaskStore,
    client: ForgeToolClient | None = None,
    timeout_s: float = 10.0,
) -> ReconciliationReport:
    """Recover references retained by one Runtime, under its lifecycle lock."""
    report = ReconciliationReport()
    try:
        from PhyAgentOS.skill_runtime.integration import (
            PersistentInvocationSet,
            PersistentSessionSet,
            PersistentTaskBindingSet,
        )
        from PhyAgentOS.skill_runtime.locking import SkillOperationLock

        with SkillOperationLock(states.root, skill_name):
            state = states.load(skill_name)
            if state is None:
                report.unresolved.append(f"{skill_name}: no Runtime state")
                return report
            if not state.gateway_identity:
                report.unresolved.append(
                    f"{skill_name}: Runtime has no Gateway identity; references retained"
                )
                return report
            candidates = tasks.bound_tasks(set(state.active_task_bindings))
            active = tasks.active()
            if active is not None and all(
                task.task_id != active.task_id for task in candidates
            ):
                candidates.append(active)
            task_ids = [task.task_id for task in candidates]
            if not task_ids:
                _report_leftover_state(state, report)
                return report
            owned_client = client is None
            active_client = client or ForgeToolClient(
                state.gateway_url,
                timeout_s=min(max(0.1, timeout_s), 3.0),
            )
            try:
                recovered = await reconcile_tasks(
                    tasks=tasks,
                    client=active_client,
                    task_ids=task_ids,
                    invocation_ids=PersistentInvocationSet(skill_name, states),
                    session_ids=PersistentSessionSet(skill_name, states),
                    task_binding_ids=PersistentTaskBindingSet(skill_name, states),
                    expected_gateway_identity=state.gateway_identity,
                    gateway_url=state.gateway_url,
                    runtime_instance_id=state.runtime_instance_id,
                    skill_name=state.skill_name,
                    runtime_profile=state.profile,
                    timeout_s=timeout_s,
                )
            finally:
                if owned_client:
                    await active_client.close()
            _merge_report(report, recovered)
            updated = states.load(skill_name)
            if updated is not None:
                _report_leftover_state(updated, report)
    except Exception as exc:  # noqa: BLE001 - recovery must not block start/stop
        report.unresolved.append(f"{type(exc).__name__}: {exc}")
    return report


async def _reconcile(
    *,
    tasks: AgentTaskStore,
    client: ForgeToolClient,
    task_ids: Sequence[str] | None,
    invocation_ids: MutableSet[str] | None,
    session_ids: MutableSet[str] | None,
    task_binding_ids: MutableSet[str] | None,
    expected_gateway_identity: str | None,
    gateway_url: str | None,
    runtime_instance_id: str | None,
    skill_name: str | None,
    runtime_profile: str | None,
    report: ReconciliationReport,
) -> None:
    explicit = task_ids is not None
    if expected_gateway_identity is not None:
        try:
            snapshot = await client.list_tools()
        except Exception as exc:
            report.unresolved.append(
                f"Gateway identity check failed: {type(exc).__name__}: {exc}"
            )
            return
        observed = gateway_identity(snapshot)
        if observed != expected_gateway_identity:
            report.unresolved.append(
                "Gateway identity changed; retained references were not queried"
            )
            return

    selected: list[Any] = []
    if explicit:
        for task_id in task_ids or ():
            try:
                selected.append(tasks.get(task_id))
            except AgentTaskError as exc:
                report.unresolved.append(str(exc))
    else:
        selected = tasks.list_tasks()

    seen_invocations: set[str] = set()
    seen_sessions: set[str] = set()
    seen_bindings: set[str] = set()
    for task in selected:
        binding = task.primary_skill_binding
        if not _binding_matches(
            binding,
            gateway_url,
            runtime_instance_id,
            skill_name,
            runtime_profile,
            expected_gateway_identity,
        ):
            if explicit:
                report.unresolved.append(
                    f"{task.task_id}: binding does not belong to this Runtime/Gateway"
                )
            continue
        seen_bindings.add(binding.binding_id)
        if not task.terminal and task_binding_ids is not None:
            _add_reference(task_binding_ids, binding.binding_id, report, "task binding")
        for record in list(task.execution_records):
            if record.semantics == "query":
                continue
            if record.semantics == "session":
                if record.invocation_id:
                    seen_sessions.add(record.invocation_id)
            elif record.invocation_id:
                seen_invocations.add(record.invocation_id)
            tracker = (
                session_ids if record.semantics == "session" else invocation_ids
            )
            report_list = (
                report.released_sessions
                if record.semantics == "session"
                else report.released_invocations
            )
            if record.status in REMOTE_TERMINAL_STATUSES:
                if tracker is not None and record.invocation_id:
                    _discard_reference(tracker, record.invocation_id, report, "invocation")
                continue
            if not record.invocation_id:
                _mark_record(
                    tasks,
                    task.task_id,
                    record.record_id,
                    status="unknown",
                    error={
                        "type": "RecoveryUnknown",
                        "message": (
                            "dispatch intent has no remote invocation identity; "
                            "the request was not resent"
                        ),
                    },
                    event_type="execution_recovery_unknown",
                    report=report,
                )
                report.unresolved.append(
                    f"{record.record_id}: no remote invocation identity; retained"
                )
                continue
            invocation_id = record.invocation_id
            if (
                tracker is not None
                and not task.terminal
                and record.status not in REMOTE_TERMINAL_STATUSES
            ):
                _add_reference(tracker, invocation_id, report, "invocation")
            observation_received = False
            try:
                response = await read_invocation(client, invocation_id)
                status = tool_status_from_response(response, default="unknown")
                observation_received = True
                saved = _mark_record(
                    tasks,
                    task.task_id,
                    record.record_id,
                    status=status,
                    response=response,
                    event_type="execution_reconciled",
                    report=report,
                    payload={"invocation_id": invocation_id, "phase": status},
                )
                if not saved:
                    continue
                if status in REMOTE_TERMINAL_STATUSES:
                    if tracker is None or _discard_reference(tracker, invocation_id, report, "invocation"):
                        report_list.append(invocation_id)
                else:
                    report.unresolved.append(
                        f"{invocation_id}: remote state is {status}"
                    )
            except Exception as exc:
                if not observation_received and not task.terminal:
                    _mark_record(
                        tasks,
                        task.task_id,
                        record.record_id,
                        status="unknown",
                        error={"type": type(exc).__name__, "message": str(exc)},
                        event_type="execution_recovery_unknown",
                        report=report,
                    )
                report.unresolved.append(
                    f"{invocation_id}: {type(exc).__name__}: {exc}"
                )

        current = tasks.get(task.task_id)
        remote_records = [
            item
            for item in current.execution_records
            if item.semantics in {"action", "session"}
        ]
        if (
            current.status == AgentTaskStatus.CANCELLING
            and current.cancellation_requested
            and all(item.terminal or not item.task_owned_remote for item in remote_records)
        ):
            # Older journals may already have the final observation but no verdict.
            current = tasks.update(
                task.task_id, lambda _: None, event_type="task_cancellation_reconciled"
            )
        if current.terminal:
            if all(item.status in REMOTE_TERMINAL_STATUSES for item in remote_records):
                if task_binding_ids is None or _discard_reference(
                    task_binding_ids, binding.binding_id, report, "task binding"
                ):
                    report.released_bindings.append(binding.binding_id)
            else:
                report.unresolved.append(
                    f"{task.task_id}: task is terminal but execution state is not terminal"
                )
        else:
            report.unresolved.append(
                f"{task.task_id}: task is still {current.status.value}; binding retained"
            )

    if explicit:
        return
    for reference in sorted(set(invocation_ids or ()) - seen_invocations):
        report.unresolved.append(f"{reference}: no matching Action execution record")
    for reference in sorted(set(session_ids or ()) - seen_sessions):
        report.unresolved.append(f"{reference}: no matching Session execution record")
    for reference in sorted(set(task_binding_ids or ()) - seen_bindings):
        report.unresolved.append(f"{reference}: no matching AgentTask binding")


def _mark_record(
    tasks: AgentTaskStore,
    task_id: str,
    record_id: str,
    *,
    status: str,
    event_type: str,
    report: ReconciliationReport,
    response: dict[str, Any] | None = None,
    error: dict[str, Any] | None = None,
    payload: dict[str, Any] | None = None,
) -> bool:
    def mutate(current: Any) -> None:
        for item in current.execution_records:
            if item.record_id == record_id:
                if item.terminal and item.status != status:
                    raise AgentTaskError("Stale recovery observation of a terminal execution")
                item.status = status
                if response is not None:
                    item.response = response
                if error is not None:
                    item.error = error
                item.updated_at = utc_now()
                return
        raise AgentTaskError(f"Tool execution record not found: {record_id}")

    try:
        tasks.update(
            task_id,
            mutate,
            event_type=event_type,
            payload=payload or {"record_id": record_id, "status": status},
        )
        report.reconciled.append(record_id)
        return True
    except Exception as exc:  # noqa: BLE001 - report, do not abort recovery
        report.unresolved.append(f"{record_id}: local update failed: {exc}")
        return False


def _add_reference(
    tracker: MutableSet[str],
    reference: str,
    report: ReconciliationReport,
    label: str,
) -> None:
    try:
        tracker.add(reference)
    except Exception as exc:  # noqa: BLE001 - report, do not abort recovery
        report.unresolved.append(f"{reference}: {label} retention failed: {exc}")


def _discard_reference(
    tracker: MutableSet[str],
    reference: str,
    report: ReconciliationReport,
    label: str,
) -> bool:
    try:
        tracker.discard(reference)
        if reference in tracker:
            raise RuntimeError("reference still present")
        return True
    except Exception as exc:  # noqa: BLE001 - report, do not abort recovery
        report.unresolved.append(f"{reference}: {label} release failed: {exc}")
        return False


def _binding_matches(
    binding: Any,
    gateway_url: str | None,
    runtime_instance_id: str | None,
    skill_name: str | None,
    runtime_profile: str | None,
    expected_gateway_identity: str | None,
) -> bool:
    if expected_gateway_identity is not None and binding.gateway_identity != expected_gateway_identity:
        return False
    if gateway_url is not None and (
        binding.gateway_url.rstrip("/") != gateway_url.rstrip("/")
    ):
        return False
    if runtime_instance_id is not None and (
        binding.runtime_instance_id != runtime_instance_id
    ):
        return False
    if skill_name is not None and binding.skill_name != skill_name:
        return False
    if runtime_profile is not None and binding.runtime_profile != runtime_profile:
        return False
    return True


def _merge_report(target: ReconciliationReport, source: ReconciliationReport) -> None:
    for field_name in (
        "reconciled",
        "released_invocations",
        "released_sessions",
        "released_bindings",
        "unresolved",
    ):
        getattr(target, field_name).extend(getattr(source, field_name))


def _report_leftover_state(state: Any, report: ReconciliationReport) -> None:
    for reference in state.active_invocations:
        report.unresolved.append(f"{reference}: retained Runtime invocation reference")
    for reference in state.active_sessions:
        report.unresolved.append(f"{reference}: retained Runtime Session reference")
    for reference in state.active_task_bindings:
        report.unresolved.append(f"{reference}: retained Runtime task binding")


__all__ = ["ReconciliationReport", "reconcile_runtime_references", "reconcile_tasks"]
