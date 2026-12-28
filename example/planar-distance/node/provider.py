"""A single, read-only Forge 1.x Query provider, driven by Dora timer ticks."""

import asyncio
import math
import time
from uuid import uuid4

from dora import Node
from forge_msgs import ToolMessage
from forge_tool import (
    TOOL_ENDPOINT_PROTOCOL,
    ToolEndpointDescriptor,
    ToolEndpointError,
    ToolEndpointHandler,
    ToolError,
    ToolOperationDescriptor,
    ToolResult,
    make_registration_envelope,
    make_unregister_envelope,
)
from forge_tool.dora import (
    DoraToolEndpointBinding,
    tool_envelope_to_message,
    tool_message_to_envelope,
)

ENDPOINT = "geometry.planar"
DESCRIPTOR = ToolEndpointDescriptor(
    protocol_version=TOOL_ENDPOINT_PROTOCOL,
    endpoint_id=ENDPOINT,
    operations=(ToolOperationDescriptor(name="distance", semantics="query", max_concurrency=1),),
)


def distance(args):
    if set(args) != {"dx_m", "dy_m"}:
        raise ValueError("Supply dx_m and dy_m")
    pair = [args[k] for k in ("dx_m", "dy_m")]
    if any(type(v) not in (int, float) or not -10000 <= v <= 10000 for v in pair):
        raise ValueError("Each component must be a number in [-10000, 10000] m")
    return math.hypot(*pair)


class PlanarQuery:
    async def query(self, request, context):
        try:
            result = distance(request.arguments)
        except ValueError as exc:
            raise ToolEndpointError(
                ToolError(
                    code="invalid_argument",
                    message=str(exc),
                    retryable=False,
                    details={},
                )
            ) from exc
        return ToolResult(status="succeeded", outputs={"distance_m": result})


async def run():
    node = Node()
    instance = str(uuid4())
    handler = ToolEndpointHandler(
        DESCRIPTOR,
        endpoint_instance_id=instance,
        operations={"distance": PlanarQuery()},
    )
    wire = DoraToolEndpointBinding(handler)
    pending = None
    register_at = 0.0

    def emit(envelope):
        node.send_output("tool_out", tool_envelope_to_message(envelope).to_arrow())

    try:
        for event in node:
            if event["type"] == "STOP":
                break
            if event["type"] == "ERROR":
                raise RuntimeError(event.get("error", "Dora transport error"))
            if event["type"] != "INPUT":
                continue
            now = time.monotonic()
            if event["id"] == "tick" and now >= register_at:
                pending = str(uuid4())
                emit(
                    make_registration_envelope(
                        DESCRIPTOR,
                        endpoint_instance_id=instance,
                        request_id=pending,
                    )
                )
                register_at = now + 2.0
            elif event["id"] == "tool_in":
                batch = event["value"]
                msg = tool_message_to_envelope(ToolMessage.from_arrow(batch))
                if msg.message_type == "endpoint.registry.response":
                    if msg.request_id != pending:
                        continue
                    pending = None
                    if msg.payload["status"] == "accepted":
                        ttl = msg.payload["lease_ttl_ms"]
                        register_at = now + ttl / 3000.0
                    elif not (msg.payload.get("error") or {}).get("retryable"):
                        raise RuntimeError(f"Registration rejected: {msg.payload}")
                else:
                    for output in await wire.dispatch_input(batch):
                        node.send_output("tool_out", output)
    finally:
        try:
            emit(
                make_unregister_envelope(
                    endpoint_id=ENDPOINT,
                    endpoint_instance_id=instance,
                    request_id=str(uuid4()),
                )
            )
        except RuntimeError:
            # Dora can close the output before delivering STOP. The lease then expires.
            pass


if __name__ == "__main__":
    asyncio.run(run())
