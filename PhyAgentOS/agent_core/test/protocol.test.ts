import assert from "node:assert/strict";
import test from "node:test";
import {
	decodeIncomingMessage,
	encodeOutgoingMessage,
	ProtocolError,
	PROTOCOL_VERSION,
} from "../src/protocol.ts";

const open = {
	type: "open",
	protocol_version: PROTOCOL_VERSION,
	conversation_id: "conv-1",
	system_prompt: "system",
	history: [
		{
			role: "user",
			content: [{ type: "text", text: "earlier" }],
			timestamp: 1,
		},
	],
	tools: [
		{
			name: "forge_query_sim",
			description: "read-only query",
			parameters: { type: "object", properties: {} },
		},
	],
	model: { provider: "fake", model: "fake" },
};

test("decodes an open message with history and tool declarations", () => {
	const decoded = decodeIncomingMessage(JSON.stringify(open));
	assert.equal(decoded.type, "open");
	if (decoded.type !== "open") return;
	assert.equal(decoded.history[0].role, "user");
	assert.equal(decoded.tools[0].name, "forge_query_sim");
});

test("rejects an unsupported protocol version", () => {
	assert.throws(
		() => decodeIncomingMessage(JSON.stringify({ ...open, protocol_version: 99 })),
		ProtocolError,
	);
});

test("rejects unknown message types and malformed tool results", () => {
	assert.throws(
		() => decodeIncomingMessage(JSON.stringify({ type: "surprise" })),
		/unknown Host message type/,
	);
	assert.throws(
		() =>
			decodeIncomingMessage(
				JSON.stringify({
					type: "tool_result",
					run_id: "run-1",
					tool_call_id: "call-1",
					tool_name: "forge_query_sim",
					content: [],
					is_error: "yes",
				}),
			),
		/is_error must be a boolean/,
	);
});

test("rejects a prompt whose message is not a user message", () => {
	assert.throws(
		() =>
			decodeIncomingMessage(
				JSON.stringify({
					type: "prompt",
					run_id: "run-1",
					message: {
						role: "assistant",
						content: [],
						stopReason: "stop",
						timestamp: 1,
					},
				}),
			),
		/prompt.message must be a user message/,
	);
});

test("encodes one newline-delimited outgoing message", () => {
	const line = encodeOutgoingMessage({
		type: "run_settled",
		run_id: "run-1",
		status: "completed",
	});
	assert.equal(line.endsWith("\n"), true);
	assert.deepEqual(JSON.parse(line), {
		type: "run_settled",
		run_id: "run-1",
		status: "completed",
	});
});

test("decodes image content blocks in history and tool results", () => {
	const image = { type: "image", data: "aGVsbG8=", mimeType: "image/png" };
	const decodedOpen = decodeIncomingMessage(
		JSON.stringify({
			...open,
			history: [
				{
					role: "user",
					content: [{ type: "text", text: "look" }, image],
					timestamp: 1,
				},
			],
			model: { provider: "fake", model: "fake", input: ["text", "image"] },
		}),
	);
	assert.equal(decodedOpen.type, "open");
	if (decodedOpen.type === "open") {
		const first = decodedOpen.history[0];
		assert.equal(first?.role, "user");
		if (first?.role === "user") assert.deepEqual(first.content[1], image);
		assert.deepEqual(decodedOpen.model.input, ["text", "image"]);
	}

	const decodedResult = decodeIncomingMessage(
		JSON.stringify({
			type: "tool_result",
			run_id: "run-1",
			tool_call_id: "call-1",
			tool_name: "image",
			content: [{ type: "text", text: "loaded" }, image],
			is_error: false,
		}),
	);
	assert.equal(decodedResult.type, "tool_result");
	if (decodedResult.type === "tool_result") {
		assert.deepEqual(decodedResult.content[1], image);
	}
});

test("rejects malformed image content blocks", () => {
	const baseResult = {
		type: "tool_result",
		run_id: "run-1",
		tool_call_id: "call-1",
		tool_name: "image",
		is_error: false,
	};
	assert.throws(
		() =>
			decodeIncomingMessage(
				JSON.stringify({
					...baseResult,
					content: [{ type: "image", data: "aGVsbG8=" }],
				}),
			),
		/mimeType/,
	);
	assert.throws(
		() =>
			decodeIncomingMessage(
				JSON.stringify({
					...baseResult,
					content: [{ type: "image", mimeType: "image/png" }],
				}),
			),
		/data/,
	);
});
