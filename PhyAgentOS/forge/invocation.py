"""Read and interpret Forge invocation evidence for live calls and recovery."""

from __future__ import annotations

from typing import Any

from PhyAgentOS.forge.tool_client import ForgeToolAPIError, ForgeToolClient


def response_data(payload: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    data = payload.get("data")
    return data if isinstance(data, dict) else payload


def check_invocation_id(invocation_id: str, response: dict[str, Any]) -> None:
    # Some Gateway versions omit the ID on a resource-specific response.
    # Validate every supplied ID before status and result envelopes are merged.
    data = response_data(response)
    for item in (response, data, data.get("result")):
        if isinstance(item, dict) and item.get("invocation_id", invocation_id) != invocation_id:
            raise ForgeToolAPIError("Gateway returned a different invocation identity")


async def read_invocation(
    client: ForgeToolClient, invocation_id: str, *, result: bool = False
) -> dict[str, Any]:
    """Read one invocation, following a bare completed phase to its result."""
    if result:
        response = await client.invocation_result(invocation_id)
    else:
        response = await client.invocation_status(invocation_id)
    check_invocation_id(invocation_id, response)
    if not result and _completed_phase_needs_result(response):
        detail = await client.invocation_result(invocation_id)
        check_invocation_id(invocation_id, detail)
        return _merge_status_and_result_response(response, detail)
    return response


def _completed_phase_needs_result(response: dict[str, Any]) -> bool:
    """Whether a status snapshot reports completion without result detail.

    A completed phase alone is not enough to persist a terminal status:
    the detailed result must be read first so success/failure and pending
    result availability are not collapsed into ``unknown``.
    """
    data = response_data(response)
    phase = data.get("phase") or data.get("state")
    status = data.get("status")
    completed = any(
        isinstance(value, str) and value.lower() == "completed"
        for value in (phase, status)
    )
    if not completed:
        return False
    return _result_detail_status(data.get("result")) is None


def _merge_status_and_result_response(
    status_response: dict[str, Any],
    result_response: dict[str, Any],
) -> dict[str, Any]:
    """Keep status context while attaching detailed result evidence."""
    result_data = response_data(result_response)
    result = result_data.get("result")
    if _result_detail_status(result) is None:
        return result_response
    if isinstance(status_response.get("data"), dict):
        merged = dict(status_response)
        data = dict(status_response["data"])
        data["result"] = result
        merged["data"] = data
        return merged
    merged = dict(result_response)
    if "data" in merged:
        data = dict(result_data)
        data["result"] = result
        merged["data"] = data
    return merged


def tool_status_from_response(response: dict[str, Any], *, default: str) -> str:
    """Map a Gateway status/result envelope to one local tool phase.

    A bare ``completed`` phase or a bare ``result.status`` is not enough to
    declare success: the Gateway may report completion before the detailed
    action outcome is available. Terminal success requires an explicit phase or
    a detailed result outcome/status that agrees with success.
    """
    data = response_data(response)
    phase = data.get("phase") or data.get("state")
    if isinstance(phase, str):
        normalized = phase.lower()
        if normalized == "completed":
            detail = _result_detail_status(data.get("result"))
            return detail if detail is not None else "unknown"
        mapped = _PHASE_STATUS_MAP.get(normalized)
        if mapped is not None:
            return mapped
    status = data.get("status")
    if isinstance(status, str):
        normalized = status.lower()
        if normalized == "available":
            detail = _result_detail_status(data.get("result"))
            if detail is not None:
                return detail
            return default
        if normalized == "completed":
            detail = _result_detail_status(data.get("result"))
            return detail if detail is not None else "unknown"
        mapped = _PHASE_STATUS_MAP.get(normalized)
        if mapped is not None:
            return mapped
    detail = _result_detail_status(data.get("result"))
    if detail is not None:
        return detail
    return default


def _result_detail_status(result: Any) -> str | None:
    if not isinstance(result, dict):
        return None
    outcome = result.get("outcome")
    if isinstance(outcome, str):
        mapped = _OUTCOME_STATUS_MAP.get(outcome.lower())
        if mapped is not None:
            return mapped
    status = result.get("status")
    if isinstance(status, str):
        mapped = _RESULT_STATUS_MAP.get(status.lower())
        if mapped is not None:
            return mapped
    return None


_PHASE_STATUS_MAP = {
    "pending": "pending",
    "queued": "pending",
    "dispatching": "pending",
    "starting": "pending",
    "accepted": "accepted",
    "running": "running",
    "stopping": "running",
    "succeeded": "succeeded",
    "failed": "failed",
    "cancelled": "cancelled",
    "canceled": "cancelled",
    "stopped": "stopped",
    "unknown": "unknown",
}

_OUTCOME_STATUS_MAP = {
    "success": "succeeded",
    "succeeded": "succeeded",
    "failure": "failed",
    "failed": "failed",
    "cancelled": "cancelled",
    "canceled": "cancelled",
    "stopped": "stopped",
    "unknown": "unknown",
}

_RESULT_STATUS_MAP = {
    "succeeded": "succeeded",
    "failed": "failed",
    "cancelled": "cancelled",
    "canceled": "cancelled",
    "stopped": "stopped",
    "unknown": "unknown",
    "pending": "pending",
    "queued": "pending",
    "accepted": "accepted",
    "running": "running",
    "stopping": "running",
}
