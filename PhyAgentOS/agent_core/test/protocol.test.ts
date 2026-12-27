import assert from "node:assert/strict";
import test from "node:test";
import {
	decodeIncomingMessage,
	encodeOutgoingMessage,
	MAX_PROTOCOL_LINE_BYTES,
	ProtocolError,
	PROTOCOL_VERSION,
} from "../src/protocol.ts";

const open = {
	type: "open",
	protocol_version: PROTOCOL_VERSION,
	conversation_id: "conv-1",
	system_prompt: "system",
	core_session_id: "core-session-1",
	tools: [
		{
			name: "forge_query_sim",
			description: "read-only query",
			parameters: { type: "object", properties: {} },
		},
	],
	model: { provider: "fake", model: "fake" },
};

const migration = {
	source: "host_conversation_v1",
	version: 1,
	history: [
		{
			role: "user",
			content: [{ type: "text", text: "earlier" }],
			timestamp: 1,
		},
	],
};

test("decodes an open message with explicit session binding and tool declarations", () => {
	const decoded = decodeIncomingMessage(JSON.stringify(open));
	assert.equal(decoded.type, "open");
	if (decoded.type !== "open") return;
	assert.equal(decoded.core_session_id, "core-session-1");
	assert.equal(decoded.tools[0].name, "forge_query_sim");
	const migrated = decodeIncomingMessage(
		JSON.stringify({
			...open,
			core_session_id: undefined,
			migration,
		}),
	);
	assert.equal(migrated.type, "open");
	if (migrated.type === "open") {
		assert.equal(migrated.migration?.history[0]?.role, "user");
	}
});

test("rejects legacy history seeding and conflicting session fields", () => {
	assert.throws(
		() =>
			decodeIncomingMessage(
				JSON.stringify({ ...open, core_session_id: undefined, history: migration.history }),
			),
		/open\.history is no longer supported/,
	);
	assert.throws(
		() => decodeIncomingMessage(JSON.stringify({ ...open, migration })),
		/combine core_session_id with migration/,
	);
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

test("enforces an explicit protocol line byte bound without truncation", () => {
	const large = encodeOutgoingMessage({
		type: "assistant_display",
		run_id: "run-large",
		text: "x".repeat(70 * 1024),
		stopReason: "stop",
		timestamp: 1,
	});
	assert.ok(Buffer.byteLength(large, "utf8") > 64 * 1024);
	assert.ok(Buffer.byteLength(large, "utf8") < MAX_PROTOCOL_LINE_BYTES);
	assert.equal(JSON.parse(large).text.length, 70 * 1024);
	assert.throws(
		() =>
			encodeOutgoingMessage(
				{
					type: "assistant_display",
					run_id: "run-large",
					text: "x".repeat(200),
					stopReason: "stop",
					timestamp: 1,
				},
				64,
			),
		/exceeding the 64-byte limit/,
	);
	assert.throws(
		() => decodeIncomingMessage(JSON.stringify(open), 64),
		/exceeding the 64-byte limit/,
	);
});

test("decodes image content blocks in history and tool results", () => {
	const image = { type: "image", data: "aGVsbG8=", mimeType: "image/png" };
	const decodedOpen = decodeIncomingMessage(
		JSON.stringify({
			...open,
			core_session_id: undefined,
			migration: {
				source: "host_conversation_v1",
				version: 1,
				history: [
					{
						role: "user",
						content: [{ type: "text", text: "look" }, image],
						timestamp: 1,
					},
				],
			},
			model: { provider: "fake", model: "fake", input: ["text", "image"] },
		}),
	);
	assert.equal(decodedOpen.type, "open");
	if (decodedOpen.type === "open") {
		const first = decodedOpen.migration?.history[0];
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

test("decodes thinking blocks and new Host commands", () => {
	const decodedOpen = decodeIncomingMessage(
		JSON.stringify({
			...open,
			agent_dir: "/tmp/paos-agent",
			cwd: "/tmp/paos-workspace",
			coding_tools: true,
		}),
	);
	assert.equal(decodedOpen.type, "open");
	if (decodedOpen.type === "open") {
		assert.equal(decodedOpen.agent_dir, "/tmp/paos-agent");
		assert.equal(decodedOpen.coding_tools, true);
	}

	const decodedResult = decodeIncomingMessage(
		JSON.stringify({
			type: "tool_result",
			run_id: "run-1",
			tool_call_id: "call-1",
			tool_name: "image",
			content: [],
			is_error: false,
		}),
	);
	assert.equal(decodedResult.type, "tool_result");

	const assistant = decodeIncomingMessage(
		JSON.stringify({
			type: "prompt",
			run_id: "run-1",
			message: {
				role: "user",
				content: [{ type: "text", text: "hi" }],
				timestamp: 1,
			},
		}),
	);
	assert.equal(assistant.type, "prompt");

	const steer = decodeIncomingMessage(
		JSON.stringify({
			type: "steer",
			run_id: "run-1",
			message: { role: "user", content: [{ type: "text", text: "steer" }], timestamp: 1 },
		}),
	);
	assert.equal(steer.type, "steer");

	const compact = decodeIncomingMessage(
		JSON.stringify({ type: "compact", run_id: "run-1", custom_instructions: "focus" }),
	);
	assert.equal(compact.type, "compact");

	const summary = decodeIncomingMessage(
		JSON.stringify({
			...open,
			core_session_id: undefined,
			migration: {
				source: "host_conversation_v1",
				version: 1,
				history: [
					{
						role: "assistant",
						content: [{ type: "thinking", thinking: "reason" }, { type: "text", text: "done" }],
						stopReason: "stop",
						timestamp: 2,
					},
				],
			},
		}),
	);
	assert.equal(summary.type, "open");
	if (summary.type === "open") {
		const first = summary.migration?.history[0];
		assert.equal(first?.role, "assistant");
		if (first?.role === "assistant") {
			assert.deepEqual(first.content[0], { type: "thinking", thinking: "reason" });
		}
	}
});

test("decodes bounded session export requests and rejects invalid bounds", () => {
	const request = decodeIncomingMessage(
		JSON.stringify({
			type: "session_export",
			request_id: "export-1",
			conversation_id: "conv-1",
			core_session_id: "core-1",
			cursor: "0",
			max_entries: 5,
			max_bytes: 1024,
		}),
	);
	assert.equal(request.type, "session_export");
	if (request.type === "session_export") {
		assert.equal(request.request_id, "export-1");
		assert.equal(request.cursor, "0");
		assert.equal(request.max_entries, 5);
		assert.equal(request.max_bytes, 1024);
	}
	assert.throws(
		() =>
			decodeIncomingMessage(
				JSON.stringify({
					type: "session_export",
					request_id: "export-1",
					conversation_id: "conv-1",
					core_session_id: "core-1",
					max_entries: 0,
				}),
			),
		/max_entries must be a positive integer/,
	);
	assert.throws(
		() =>
			decodeIncomingMessage(
				JSON.stringify({
					type: "session_export",
					request_id: "export-1",
					conversation_id: "conv-1",
					core_session_id: "core-1",
					max_bytes: -1,
				}),
			),
		/max_bytes must be a positive integer/,
	);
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
