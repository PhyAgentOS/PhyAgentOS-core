import assert from "node:assert/strict";
import {
	existsSync,
	mkdirSync,
	mkdtempSync,
	readdirSync,
	readFileSync,
	rmSync,
	writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import type { Context } from "@paos/agent-model/runtime/ai";
import { SessionManager } from "../src/runtime/coding-agent/core/session-manager.ts";
import { createAgentCore } from "../src/loop.ts";
import { createPaosModelRuntime } from "../src/model_runtime.ts";
import {
	PROTOCOL_VERSION,
	type FakeResponse,
	type HistoryMessage,
	type IncomingMessage,
	type OpenMessage,
	type OutgoingMessage,
	type ToolDeclaration,
	type UserMessage,
} from "../src/protocol.ts";

interface Harness {
	core: ReturnType<typeof createAgentCore>;
	send: (message: IncomingMessage) => Promise<void>;
	events: OutgoingMessage[];
	requests: Context[];
	waitFor: (
		predicate: (message: OutgoingMessage) => boolean,
		timeoutMs?: number,
	) => Promise<OutgoingMessage>;
	close: () => Promise<void>;
}

const echoTool: ToolDeclaration = {
	name: "forge_query_sim",
	description: "read-only query",
	parameters: { type: "object", properties: {} },
};

const actionTool: ToolDeclaration = {
	name: "forge_tool_start_action",
	description: "start a Forge Action",
	parameters: { type: "object", properties: {} },
};

function migrationHistory(history: HistoryMessage[]) {
	return {
		source: "host_conversation_v1",
		version: 1,
		history,
	};
}

function openMessage(
	fakeResponses: FakeResponse[],
	overrides: Partial<OpenMessage> = {},
): OpenMessage {
	return {
		type: "open",
		protocol_version: PROTOCOL_VERSION,
		conversation_id: "conv-1",
		system_prompt: "system",
		tools: [],
		model: { provider: "fake", model: "fake", fakeResponses },
		...overrides,
	};
}

function user(text: string, timestamp = 1): UserMessage {
	return { role: "user", content: [{ type: "text", text }], timestamp };
}

function prompt(text: string, runId = "run-1"): IncomingMessage {
	return { type: "prompt", run_id: runId, message: user(text, 3) };
}

function createHarness(): Harness {
	const events: OutgoingMessage[] = [];
	const requests: Context[] = [];
	const waiters: Array<{
		predicate: (message: OutgoingMessage) => boolean;
		resolve: (message: OutgoingMessage) => void;
	}> = [];
	const core = createAgentCore({
		send: (message) => {
			events.push(message);
			for (const waiter of [...waiters]) {
				if (waiter.predicate(message)) {
					waiters.splice(waiters.indexOf(waiter), 1);
					waiter.resolve(message);
				}
			}
		},
		modelRuntimeFactory: async (config) => {
			const runtime = await createPaosModelRuntime(config);
			const original = runtime.runtime.streamSimple.bind(runtime.runtime);
			runtime.runtime.streamSimple = ((model, context, options) => {
				requests.push(context);
				return original(model, context, options);
			}) as typeof runtime.runtime.streamSimple;
			return runtime;
		},
	});
	return {
		core,
		events,
		requests,
		send: (message) => core.handle(message),
		waitFor(predicate, timeoutMs = 3000) {
			const existing = events.find(predicate);
			if (existing) return Promise.resolve(existing);
			return new Promise((resolve, reject) => {
			const timer = setTimeout(() => {
				reject(new Error("timed out waiting for Core event"));
				}, timeoutMs);
				waiters.push({
					predicate,
					resolve: (message) => {
						clearTimeout(timer);
						resolve(message);
					},
				});
			});
		},
		close: () => core.close(),
	};
}

function settledStatus(message: OutgoingMessage): string {
	assert.equal(message.type, "run_settled");
	return (message as Extract<OutgoingMessage, { type: "run_settled" }>).status;
}

function failureCueSystemMessages(context: Context) {
	return context.messages.filter(
		(message) =>
			message.role === "system" &&
			message.sections?.["paos_tool_failure_recovery"] !== undefined,
	);
}

function actionVerificationCueSystemMessages(context: Context) {
	return context.messages.filter(
		(message) =>
			message.role === "system" &&
			message.sections?.["paos_action_verification"] !== undefined,
	);
}

test("opens a session without starting a model request", async () => {
	const harness = createHarness();
	try {
		await harness.send(openMessage([]));
		const opened = await harness.waitFor((message) => message.type === "opened");
		assert.equal(opened.type, "opened");
		assert.equal(harness.requests.length, 0);
	} finally {
		await harness.close();
	}
});

test("runs a plain turn through the session runtime with the Host system prompt", async () => {
	const harness = createHarness();
	try {
		await harness.send(
			openMessage([{ text: "hello" }], {
				migration: migrationHistory([user("earlier", 1)]),
			}),
		);
		await harness.send(prompt("hi", "run-1"));
		const settled = await harness.waitFor((message) => message.type === "run_settled");

		assert.equal(settledStatus(settled), "completed");
		assert.equal(harness.requests.length, 1);
		const system = harness.requests[0].messages.find((message) => message.role === "system");
		assert.match(JSON.stringify(system), /system/);
		const message = await harness.waitFor((event) => event.type === "assistant_display");
		assert.equal(message.type, "assistant_display");
		if (message.type === "assistant_display") {
			assert.equal(message.text, "hello");
			assert.equal(message.stopReason, "stop");
		}
		const delta = harness.events.find((event) => event.type === "text_delta");
		assert.equal(delta?.type, "text_delta");
		if (delta?.type === "text_delta") assert.equal(delta.delta, "hello");
	} finally {
		await harness.close();
	}
});

test("runs a tool call through the Host tool bridge", async () => {
	const harness = createHarness();
	try {
		await harness.send(
			openMessage(
				[
					{
						toolCalls: [
							{
								id: "call-1",
								name: "forge_query_sim",
								arguments: { detail: true },
							},
						],
					},
					{ text: "the robot is a piper" },
				],
				{ tools: [echoTool] },
			),
		);
		await harness.send(prompt("what robot?", "run-tool"));
		const toolCallEvent = await harness.waitFor((event) => event.type === "tool_call");
		const call = toolCallEvent as Extract<OutgoingMessage, { type: "tool_call" }>;
		assert.equal(call.name, "forge_query_sim");
		assert.deepEqual(call.arguments, { detail: true });
		await harness.send({
			type: "tool_result",
			run_id: call.run_id,
			tool_call_id: call.tool_call_id,
			tool_name: call.name,
			content: [{ type: "text", text: "piper" }],
			is_error: false,
		});
		const settled = await harness.waitFor((event) => event.type === "run_settled");
		assert.equal(settledStatus(settled), "completed");
		assert.equal(harness.requests.length, 2);
		const last = harness.requests[1].messages.at(-1);
		assert.equal(last?.role, "toolResult");
		if (last?.role === "toolResult") {
			assert.equal(last.toolCallId, "call-1");
			assert.equal(last.isError, false);
			assert.deepEqual(last.content, [{ type: "text", text: "piper" }]);
		}
	} finally {
		await harness.close();
	}
});

test("passes image tool results through to the model context", async () => {
	const harness = createHarness();
	try {
		await harness.send(
			openMessage(
				[
					{
						toolCalls: [
							{ id: "call-image", name: "image", arguments: { image_path: "/tmp/a.png" } },
						],
					},
					{ text: "I can see the frame" },
				],
				{
					tools: [
						{
							name: "image",
							description: "inspect a local image",
							parameters: { type: "object", properties: {} },
						},
					],
				},
			),
		);
		await harness.send(prompt("look at the image", "run-image"));
		const toolCallEvent = await harness.waitFor((event) => event.type === "tool_call");
		const call = toolCallEvent as Extract<OutgoingMessage, { type: "tool_call" }>;
		const image = { type: "image" as const, data: "aGVsbG8=", mimeType: "image/png" };
		await harness.send({
			type: "tool_result",
			run_id: call.run_id,
			tool_call_id: call.tool_call_id,
			tool_name: call.name,
			content: [{ type: "text", text: "loaded image" }, image],
			is_error: false,
		});
		const settled = await harness.waitFor((event) => event.type === "run_settled");
		assert.equal(settledStatus(settled), "completed");
		const last = harness.requests[1].messages.at(-1);
		assert.equal(last?.role, "toolResult");
		if (last?.role === "toolResult") {
			assert.deepEqual(last.content, [{ type: "text", text: "loaded image" }, image]);
		}
	} finally {
		await harness.close();
	}
});

test("passes an error tool result back into the loop", async () => {
	const harness = createHarness();
	try {
		await harness.send(
			openMessage(
				[
					{
						toolCalls: [{ id: "call-err", name: "forge_query_sim", arguments: {} }],
					},
					{ text: "the query failed" },
				],
				{ tools: [echoTool] },
			),
		);
		await harness.send(prompt("query", "run-error"));
		const toolCallEvent = await harness.waitFor((event) => event.type === "tool_call");
		const call = toolCallEvent as Extract<OutgoingMessage, { type: "tool_call" }>;
		await harness.send({
			type: "tool_result",
			run_id: call.run_id,
			tool_call_id: call.tool_call_id,
			tool_name: call.name,
			content: [{ type: "text", text: "gateway timed out" }],
			is_error: true,
		});
		await harness.waitFor((event) => event.type === "run_settled");
		const last = harness.requests[1].messages.at(-1);
		assert.equal(last?.role, "toolResult");
		if (last?.role === "toolResult") assert.equal(last.isError, true);
	} finally {
		await harness.close();
	}
});

test("settles model errors as failed without a successful assistant message", async () => {
	const harness = createHarness();
	try {
		await harness.send(
			openMessage([{ stopReason: "error", errorMessage: "provider exploded" }]),
		);
		await harness.send(prompt("hello"));
		const settled = await harness.waitFor(
			(event) => event.type === "run_settled",
			5000,
		);
		assert.equal(settledStatus(settled), "failed");
		assert.equal(
			(settled as Extract<OutgoingMessage, { type: "run_settled" }>).error,
			"provider exploded",
		);
		assert.equal(
			harness.events.some(
				(event) => event.type === "assistant_display" && event.text.length > 0,
			),
			false,
		);
	} finally {
		await harness.close();
	}
});

test("aborts a tool wait through the Host abort path", async () => {
	const harness = createHarness();
	try {
		await harness.send(
			openMessage(
				[
					{
						toolCalls: [{ id: "call-abort", name: "forge_query_sim", arguments: {} }],
					},
				],
				{ tools: [echoTool] },
			),
		);
		await harness.send(prompt("query", "run-abort"));
		const toolCallEvent = await harness.waitFor((event) => event.type === "tool_call");
		const call = toolCallEvent as Extract<OutgoingMessage, { type: "tool_call" }>;
		await harness.send({ type: "abort", run_id: call.run_id });
		const settled = await harness.waitFor(
			(event) => event.type === "run_settled",
			5000,
		);
		assert.equal(settledStatus(settled), "aborted");
		for (const request of harness.requests) {
			assert.equal(failureCueSystemMessages(request).length, 0);
			assert.equal(actionVerificationCueSystemMessages(request).length, 0);
			assert.equal(
				JSON.stringify(request.messages).includes("paos_tool_failure_recovery"),
				false,
			);
			assert.equal(
				JSON.stringify(request.messages).includes("paos_action_verification"),
				false,
			);
		}
	} finally {
		await harness.close();
	}
});

test("ignores stale Host tool completions after an aborted run settles", async () => {
	const harness = createHarness();
	try {
		await harness.send(
			openMessage(
				[
					{
						toolCalls: [
							{ id: "call-late", name: "forge_tool_start_action", arguments: {} },
						],
					},
				],
				{ tools: [actionTool] },
			),
		);
		await harness.send(prompt("query", "run-late"));
		const toolCallEvent = await harness.waitFor((event) => event.type === "tool_call");
		const call = toolCallEvent as Extract<OutgoingMessage, { type: "tool_call" }>;
		await harness.send({ type: "abort", run_id: call.run_id });
		const settled = await harness.waitFor(
			(event) => event.type === "run_settled",
			5000,
		);
		assert.equal(settledStatus(settled), "aborted");
		const requestsBeforeLateResult = harness.requests.length;
		await harness.send({
			type: "tool_result",
			run_id: call.run_id,
			tool_call_id: call.tool_call_id,
			tool_name: call.name,
			content: [{ type: "text", text: "late completion" }],
			is_error: false,
			details: {
				semantics: "action",
				status: "succeeded",
				terminal: true,
				remote_state: "succeeded",
				task_success_implied: false,
			},
		});
		await harness.send({
			type: "local_tool_authorization",
			run_id: call.run_id,
			tool_call_id: "paos_local:late",
			approved: true,
			approved_by: "test",
		});
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.equal(
			harness.events.some((event) => event.type === "error"),
			false,
		);
		assert.equal(harness.requests.length, requestsBeforeLateResult);
		for (const request of harness.requests) {
			assert.equal(failureCueSystemMessages(request).length, 0);
			assert.equal(actionVerificationCueSystemMessages(request).length, 0);
		}
	} finally {
		await harness.close();
	}
});

test("rejects unknown Host completions for the active run", async () => {
	const harness = createHarness();
	try {
		await harness.send(
			openMessage(
				[
					{
						toolCalls: [{ id: "call-active", name: "forge_query_sim", arguments: {} }],
					},
				],
				{ tools: [echoTool] },
			),
		);
		await harness.send(prompt("query", "run-active"));
		const toolCallEvent = await harness.waitFor((event) => event.type === "tool_call");
		const call = toolCallEvent as Extract<OutgoingMessage, { type: "tool_call" }>;
		await harness.send({
			type: "tool_result",
			run_id: call.run_id,
			tool_call_id: "call-unknown",
			tool_name: call.name,
			content: [{ type: "text", text: "unexpected" }],
			is_error: false,
		});
		await harness.waitFor(
			(event) => event.type === "error" && event.message.includes("unknown tool call"),
		);
		await harness.send({
			type: "local_tool_authorization",
			run_id: call.run_id,
			tool_call_id: "paos_local:unknown",
			approved: true,
			approved_by: "test",
		});
		await harness.waitFor(
			(event) => event.type === "error" && event.message.includes("unknown local tool call"),
		);
		await harness.send({ type: "abort", run_id: call.run_id });
		await harness.waitFor(
			(event) => event.type === "run_settled",
			5000,
		);
	} finally {
		await harness.close();
	}
});

test("a second prompt is rejected while a run is active", async () => {
	const harness = createHarness();
	try {
		await harness.send(
			openMessage(
				[
					{
						toolCalls: [{ id: "call-active", name: "forge_query_sim", arguments: {} }],
					},
				],
				{ tools: [echoTool] },
			),
		);
		await harness.send(prompt("first", "run-first"));
		await harness.waitFor((event) => event.type === "tool_call");
		await harness.send(prompt("second", "run-second"));
		const error = await harness.waitFor(
			(event) => event.type === "error" && event.message.includes("another run"),
		);
		assert.equal(error.type, "error");
		await harness.send({ type: "abort", run_id: "run-first" });
		await harness.waitFor((event) => event.type === "run_settled");
	} finally {
		await harness.close();
	}
});

test("refresh replaces Host tools during a run without dropping the run", async () => {
	const harness = createHarness();
	try {
		await harness.send(
			openMessage(
				[
					{
						toolCalls: [{ id: "call-refresh", name: "forge_query_sim", arguments: {} }],
					},
					{ text: "ok" },
				],
				{ tools: [echoTool] },
			),
		);
		await harness.send(prompt("query", "run-refresh"));
		const toolCallEvent = await harness.waitFor((event) => event.type === "tool_call");
		const call = toolCallEvent as Extract<OutgoingMessage, { type: "tool_call" }>;
		await harness.send({
			type: "refresh",
			tools: [
				echoTool,
				{
					name: "image",
					description: "inspect a local image",
					parameters: { type: "object", properties: {} },
				},
			],
			system_context: "runtime changed",
		});
		await harness.send({
			type: "tool_result",
			run_id: call.run_id,
			tool_call_id: call.tool_call_id,
			tool_name: call.name,
			content: [{ type: "text", text: "piper" }],
			is_error: false,
		});
		const settled = await harness.waitFor((event) => event.type === "run_settled");
		assert.equal(settledStatus(settled), "completed");
		assert.equal(
			harness.events.some(
				(event) => event.type === "error" && event.message.includes("refresh"),
			),
			false,
		);
	} finally {
		await harness.close();
	}
});

test("steer queues a user message during an active run", async () => {
	const harness = createHarness();
	try {
		await harness.send(
			openMessage(
				[
					{
						toolCalls: [{ id: "call-steer", name: "forge_query_sim", arguments: {} }],
					},
					{ text: "done" },
				],
				{ tools: [echoTool] },
			),
		);
		await harness.send(prompt("query", "run-steer"));
		const toolCallEvent = await harness.waitFor((event) => event.type === "tool_call");
		const call = toolCallEvent as Extract<OutgoingMessage, { type: "tool_call" }>;
		await harness.send({
			type: "steer",
			run_id: "run-steer",
			message: user("change plan", 4),
		});
		await harness.send({
			type: "tool_result",
			run_id: call.run_id,
			tool_call_id: call.tool_call_id,
			tool_name: call.name,
			content: [{ type: "text", text: "piper" }],
			is_error: false,
		});
		const settled = await harness.waitFor((event) => event.type === "run_settled");
		assert.equal(settledStatus(settled), "completed");
		const secondRequest = JSON.stringify(harness.requests[1].messages);
		assert.match(secondRequest, /change plan/);
	} finally {
		await harness.close();
	}
});

test("persists thinking blocks in wire messages and persists session across reopen", async () => {
	const dir = mkdtempSync(join(tmpdir(), "paos-core-session-"));
	const harness = createHarness();
	try {
		await harness.send(
			openMessage(
				[{ thinking: "considering", text: "hello" }],
				{
					conversation_id: "persist-probe",
					agent_dir: join(dir, ".paos-agent"),
					cwd: dir,
				},
			),
		);
		await harness.send(prompt("first", "run-1"));
		await harness.waitFor((event) => event.type === "run_settled");
		const message = harness.events.find((event) => event.type === "assistant_display");
		assert.ok(message && message.type === "assistant_display");
		assert.equal(message.text, "hello");
		assert.equal(JSON.stringify(message).includes("considering"), false);
		assert.equal(
			harness.events.some((event) => event.type === "thinking_delta"),
			true,
		);
		await harness.close();

		const second = createHarness();
		try {
			await second.send(
				openMessage([{ text: "second" }], {
					conversation_id: "persist-probe",
					agent_dir: join(dir, ".paos-agent"),
					cwd: dir,
				}),
			);
			await second.send(prompt("second prompt", "run-2"));
			const settled = await second.waitFor((event) => event.type === "run_settled");
			assert.equal(settledStatus(settled), "completed");
			const resumedContext = JSON.stringify(second.requests[0].messages);
			assert.match(resumedContext, /hello/);
			assert.match(resumedContext, /considering/);
		} finally {
			await second.close();
		}
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
});

test("auto-compacts old history in Core only and does not send replacement history", async () => {
	const dir = mkdtempSync(join(tmpdir(), "paos-core-compact-"));
	const harness = createHarness();
	try {
		await harness.send(
			openMessage([{ text: "summary text" }, { text: "final answer" }], {
				conversation_id: "compact-probe",
				agent_dir: join(dir, ".paos-agent"),
				cwd: dir,
				migration: migrationHistory([
					user("A".repeat(2000), 1),
					{
						role: "assistant",
						content: [{ type: "text", text: "old reply" }],
						stopReason: "stop",
						timestamp: 2,
					},
					user("recent note", 3),
				]),
				model: {
					provider: "fake",
					model: "fake",
					contextWindow: 1000,
					reserveTokens: 500,
					keepRecentTokens: 2,
					fakeResponses: [{ text: "summary text" }, { text: "final answer" }],
				},
			}),
		);
		await harness.send(prompt("next", "run-compact"));
		const settled = await harness.waitFor((event) => event.type === "run_settled");
		assert.equal(settledStatus(settled), "completed");
		assert.equal(
			harness.events.some(
				(event) => event.type === "compaction" && event.status === "end",
			),
			true,
		);
		assert.equal(
			harness.events.some((event) => (event as { type: string }).type === "history_compacted"),
			false,
		);
		const finalRequest = JSON.stringify(harness.requests.at(-1)?.messages ?? []);
		assert.match(finalRequest, /summary text/);
		assert.equal(finalRequest.includes("A".repeat(200)), false);
		const sessionFiles = readdirSync(join(dir, ".paos-agent", "sessions"));
		const session = readFileSync(
			join(dir, ".paos-agent", "sessions", sessionFiles[0]!),
			"utf8",
		);
		assert.equal(session.includes('"type":"compaction"'), true);
		assert.equal(session.includes('"summary":"summary text"'), true);
	} finally {
		await harness.close();
		rmSync(dir, { recursive: true, force: true });
	}
});

test("manual compact summarizes history and keeps compacted context Core-owned", async () => {
	const dir = mkdtempSync(join(tmpdir(), "paos-core-manual-compact-"));
	const harness = createHarness();
	try {
		await harness.send(
			openMessage([{ text: "manual summary" }], {
				conversation_id: "manual-compact-probe",
				agent_dir: join(dir, ".paos-agent"),
				cwd: dir,
				migration: migrationHistory([
					user("A".repeat(2000), 1),
					{
						role: "assistant",
						content: [{ type: "text", text: "old reply" }],
						stopReason: "stop",
						timestamp: 2,
					},
					user("recent note", 3),
				]),
				model: {
					provider: "fake",
					model: "fake",
					keepRecentTokens: 2,
					fakeResponses: [{ text: "manual summary" }],
				},
			}),
		);
		await harness.send({
			type: "compact",
			run_id: "compact-1",
			custom_instructions: "focus on robot state",
		});
		const settled = await harness.waitFor((event) => event.type === "run_settled");
		assert.equal(settledStatus(settled), "completed");
		assert.equal(
			harness.events.some((event) => (event as { type: string }).type === "history_compacted"),
			false,
		);
		assert.match(JSON.stringify(harness.requests[0].messages), /focus on robot state/);
		const sessionFiles = readdirSync(join(dir, ".paos-agent", "sessions"));
		const session = readFileSync(
			join(dir, ".paos-agent", "sessions", sessionFiles[0]!),
			"utf8",
		);
		assert.equal(session.includes('"summary":"manual summary"'), true);
	} finally {
		await harness.close();
		rmSync(dir, { recursive: true, force: true });
	}
});

test("coding_tools enables the built-in coding tools when opted in", async () => {
	const dir = mkdtempSync(join(tmpdir(), "paos-core-coding-tools-"));
	try {
		writeFileSync(join(dir, "note.txt"), "hello from workspace");
		const harness = createHarness();
		try {
			await harness.send(
				openMessage(
					[
						{
							toolCalls: [
								{
									id: "call-read",
									name: "read",
									arguments: { path: join(dir, "note.txt") },
								},
							],
						},
						{ text: "read complete" },
					],
					{
						conversation_id: "coding-tools-probe",
						agent_dir: join(dir, ".paos-agent"),
						cwd: dir,
						coding_tools: true,
					},
				),
			);
			await harness.send(prompt("read note", "run-read"));
			const settled = await harness.waitFor(
				(event) => event.type === "run_settled",
				5000,
			);
			assert.equal(settledStatus(settled), "completed");
			assert.equal(
				harness.events.some((event) => event.type === "tool_call"),
				false,
			);
			assert.match(
				JSON.stringify(harness.requests[1]?.messages ?? []),
				/hello from workspace/,
			);
		} finally {
			await harness.close();
		}
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
});

test("local coding tools request Host approval before mutation and report results", async () => {
	const dir = mkdtempSync(join(tmpdir(), "paos-core-local-approval-"));
	const harness = createHarness();
	try {
		await harness.send(
			openMessage(
				[
					{
						toolCalls: [
							{
								id: "call-write",
								name: "write",
								arguments: { path: "note.txt", content: "approved content" },
							},
						],
					},
					{ text: "write complete" },
				],
				{
					conversation_id: "coding-tool-approval",
					agent_dir: join(dir, ".paos-agent"),
					cwd: dir,
					coding_tools: true,
				},
			),
		);
		await harness.send(prompt("write", "run-local-write"));
		const call = await harness.waitFor((event) => event.type === "local_tool_call");
		assert.equal(call.type, "local_tool_call");
		assert.equal(call.mutating, true);
		assert.equal(existsSync(join(dir, "note.txt")), false);
		await harness.send({
			type: "local_tool_authorization",
			run_id: "run-local-write",
			tool_call_id: call.tool_call_id,
			approved: true,
			approved_by: "test",
		});
		const settled = await harness.waitFor((event) => event.type === "run_settled");
		assert.equal(settledStatus(settled), "completed");
		assert.equal(readFileSync(join(dir, "note.txt"), "utf8"), "approved content");
		assert.equal(
			harness.events.some((event) => event.type === "local_tool_result" && !event.is_error),
			true,
		);
	} finally {
		await harness.close();
		rmSync(dir, { recursive: true, force: true });
	}
});

test("local read tools are registered for Host audit without mutation approval", async () => {
	const dir = mkdtempSync(join(tmpdir(), "paos-core-local-read-audit-"));
	const harness = createHarness();
	try {
		writeFileSync(join(dir, "note.txt"), "host audited read");
		await harness.send(
			openMessage(
				[
					{
						toolCalls: [
							{
								id: "call-read",
								name: "read",
								arguments: { path: "note.txt" },
							},
						],
					},
					{ text: "read complete" },
				],
				{
					agent_dir: join(dir, ".paos-agent"),
					cwd: dir,
					coding_tools: true,
				},
			),
		);
		await harness.send(prompt("read note", "run-local-read"));
		const call = await harness.waitFor((event) => event.type === "local_tool_call");
		assert.equal(call.type, "local_tool_call");
		assert.equal(call.name, "read");
		assert.equal(call.mutating, false);
		await harness.send({
			type: "local_tool_authorization",
			run_id: "run-local-read",
			tool_call_id: call.tool_call_id,
			approved: true,
			approved_by: "host_policy",
		});
		const settled = await harness.waitFor((event) => event.type === "run_settled");
		assert.equal(settledStatus(settled), "completed");
		assert.equal(
			harness.events.some((event) => event.type === "local_tool_result" && event.name === "read"),
			true,
		);
		assert.equal(
			harness.events.some((event) => event.type === "error"),
			false,
		);
	} finally {
		await harness.close();
		rmSync(dir, { recursive: true, force: true });
	}
});

test("Code-mode nested mutation calls go through the same Host authorization", async () => {
	const dir = mkdtempSync(join(tmpdir(), "paos-core-codemode-approval-"));
	const harness = createHarness();
	try {
		await harness.send(
			openMessage(
				[
					{
						toolCalls: [
							{
								id: "call-codemode",
								name: "codemode",
								arguments: { code: "await tools.write({path:'note.txt',content:'nested'});" },
							},
						],
					},
				],
				{
					conversation_id: "nested-tool-approval",
					agent_dir: join(dir, ".paos-agent"),
					cwd: dir,
					coding_tools: true,
				},
			),
		);
		await harness.send(prompt("run nested tool", "run-codemode"));
		const call = await harness.waitFor((event) => event.type === "local_tool_call");
		assert.equal(call.type, "local_tool_call");
		assert.equal(call.name, "write");
		assert.equal(call.mutating, true);
		await harness.send({
			type: "local_tool_authorization",
			run_id: "run-codemode",
			tool_call_id: call.tool_call_id,
			approved: false,
			reason: "test denied",
		});
		const settled = await harness.waitFor((event) => event.type === "run_settled");
		assert.equal(settledStatus(settled), "failed");
		assert.equal(existsSync(join(dir, "note.txt")), false);
	} finally {
		await harness.close();
		rmSync(dir, { recursive: true, force: true });
	}
});

test("injects Host system_context per request and reflects refresh", async () => {
	const harness = createHarness();
	try {
		await harness.send(
			openMessage([{ text: "first" }, { text: "second" }], {
				system_context: "Forge context A",
			}),
		);
		await harness.send(prompt("one", "run-ctx-1"));
		await harness.waitFor((event) => event.type === "run_settled");
		assert.match(JSON.stringify(harness.requests[0]?.messages ?? []), /Forge context A/);
		await harness.send({
			type: "refresh",
			tools: [],
			system_context: "Forge context B",
		});
		await harness.send(prompt("two", "run-ctx-2"));
		await harness.waitFor(
			(event) => event.type === "run_settled" && event.run_id === "run-ctx-2",
		);
		const secondRequest = JSON.stringify(harness.requests[1]?.messages ?? []);
		assert.match(secondRequest, /Forge context B/);
		assert.equal(secondRequest.includes("Forge context A"), false);
	} finally {
		await harness.close();
	}
});

test("loads skills from the PAOS agent configuration directory", async () => {
	const dir = mkdtempSync(join(tmpdir(), "paos-core-skills-"));
	try {
		const skillDir = join(dir, ".paos-agent", "skills", "demo-skill");
		mkdirSync(skillDir, { recursive: true });
		writeFileSync(
			join(skillDir, "SKILL.md"),
			"---\nname: demo-skill\ndescription: Helpful robot skill\n---\n\n# Demo\n",
		);
		const harness = createHarness();
		try {
			await harness.send(
				openMessage([{ text: "ok" }], {
					conversation_id: "skill-probe",
					agent_dir: join(dir, ".paos-agent"),
					cwd: dir,
					coding_tools: true,
				}),
			);
			await harness.send(prompt("use demo skill", "run-skill"));
			const settled = await harness.waitFor((event) => event.type === "run_settled");
			assert.equal(settledStatus(settled), "completed");
			assert.match(JSON.stringify(harness.requests[0]?.messages ?? []), /demo-skill/);
		} finally {
			await harness.close();
		}
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
});

test("runs an openai-compatible model turn with PAOS headers", async () => {
	const previousKey = process.env.PAOS_CORE_TEST_KEY;
	const previousFetch = globalThis.fetch;
	process.env.PAOS_CORE_TEST_KEY = "core-secret";
	const captured: Array<{ url: string; headers: Headers }> = [];
	globalThis.fetch = (async (input: unknown, init?: RequestInit) => {
		captured.push({
			url: String(input),
			headers: new Headers(init?.headers),
		});
		const body = `data: ${JSON.stringify({
			id: "chunk-1",
			object: "chat.completion.chunk",
			created: 1,
			model: "test-model",
			choices: [{ index: 0, delta: { content: "provider ok" }, finish_reason: "stop" }],
		})}\n\ndata: [DONE]\n\n`;
		return new Response(body, {
			status: 200,
			headers: { "content-type": "text/event-stream" },
		});
	}) as typeof fetch;
	const harness = createHarness();
	try {
		await harness.send(
			openMessage([], {
				model: {
					provider: "openai-compatible",
					model: "test-model",
					baseUrl: "http://model.test/v1",
					apiKeyEnv: "PAOS_CORE_TEST_KEY",
					input: ["text"],
				},
			}),
		);
		await harness.send(prompt("hello", "run-provider"));
		const settled = await harness.waitFor((event) => event.type === "run_settled");
		assert.equal(settledStatus(settled), "completed");
		assert.equal(captured.length, 1);
		assert.equal(captured[0]?.url, "http://model.test/v1/chat/completions");
		assert.equal(captured[0]?.headers.get("authorization"), "Bearer core-secret");
		assert.equal(captured[0]?.headers.get("user-agent"), "paos-agent/1.2.0.post4");
	} finally {
		await harness.close();
		globalThis.fetch = previousFetch;
		if (previousKey === undefined) delete process.env.PAOS_CORE_TEST_KEY;
		else process.env.PAOS_CORE_TEST_KEY = previousKey;
	}
});

test("session lookup matches the exact conversation id", async () => {
	const dir = mkdtempSync(join(tmpdir(), "paos-core-session-id-"));
	try {
		const first = createHarness();
		try {
			await first.send(
				openMessage([{ text: "first reply" }], {
					conversation_id: "a_x",
					agent_dir: join(dir, ".paos-agent"),
					cwd: dir,
				}),
			);
			await first.send(prompt("first prompt", "run-1"));
			await first.waitFor((event) => event.type === "run_settled");
		} finally {
			await first.close();
		}

		const second = createHarness();
		try {
			await second.send(
				openMessage([{ text: "second reply" }], {
					conversation_id: "x",
					agent_dir: join(dir, ".paos-agent"),
					cwd: dir,
				}),
			);
			await second.send(prompt("x prompt", "run-2"));
			const settled = await second.waitFor((event) => event.type === "run_settled");
			assert.equal(settledStatus(settled), "completed");
			assert.equal(
				JSON.stringify(second.requests[0]?.messages ?? []).includes("first reply"),
				false,
			);
		} finally {
			await second.close();
		}
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
});

test("does not execute tool calls from a length-truncated assistant message", async () => {
	const harness = createHarness();
	try {
		await harness.send(
			openMessage(
				[
					{
						stopReason: "length",
						toolCalls: [
							{
								id: "call-truncated",
								name: "forge_query_sim",
								arguments: { detail: true },
							},
						],
					},
					{ text: "the arguments were truncated; not executed" },
				],
				{ tools: [echoTool] },
			),
		);
		await harness.send(prompt("query", "run-length"));
		const settled = await harness.waitFor(
			(event) => event.type === "run_settled",
			5000,
		);
		assert.equal(settledStatus(settled), "completed");
		assert.equal(
			harness.events.some((event) => event.type === "tool_call"),
			false,
		);
		assert.match(
			JSON.stringify(harness.requests[1]?.messages ?? []),
			/isError":true/,
		);
	} finally {
		await harness.close();
	}
});

test("retries transient model errors and emits retry events", async () => {
	const harness = createHarness();
	try {
		await harness.send(
			openMessage([
				{ stopReason: "error", errorMessage: "rate limit exceeded (429)" },
				{ text: "retried ok" },
			]),
		);
		await harness.send(prompt("hello", "run-retry"));
		const settled = await harness.waitFor(
			(event) => event.type === "run_settled",
			6000,
		);
		assert.equal(settledStatus(settled), "completed");
		assert.equal(
			harness.events.some(
				(event) => event.type === "retry" && event.status === "start",
			),
			true,
		);
		assert.equal(
			harness.events.some(
				(event) => event.type === "retry" && event.status === "end" && event.success === true,
			),
			true,
		);
	} finally {
		await harness.close();
	}
});

test("recovers from context overflow with compaction and retry", async () => {
	const harness = createHarness();
	try {
		await harness.send(
			openMessage([], {
				migration: migrationHistory([
					user("A".repeat(2000), 1),
					{
						role: "assistant",
						content: [{ type: "text", text: "old reply" }],
						stopReason: "stop",
						timestamp: 2,
					},
					user("recent note", 3),
				]),
				model: {
					provider: "fake",
					model: "fake",
					contextWindow: 100000,
					reserveTokens: 500,
					keepRecentTokens: 2,
					fakeResponses: [
						{ stopReason: "error", errorMessage: "prompt is too long: context_length_exceeded" },
						{ text: "overflow summary" },
						{ text: "turn prefix summary" },
						{ text: "recovered answer" },
					],
				},
			}),
		);
		await harness.send(prompt("next", "run-overflow"));
		const settled = await harness.waitFor(
			(event) => event.type === "run_settled",
			6000,
		);
		assert.equal(settledStatus(settled), "completed");
		assert.equal(
			harness.events.some(
				(event) =>
					event.type === "compaction" &&
					event.status === "end" &&
					event.reason === "overflow",
			),
			true,
		);
		assert.equal(
			harness.events.some((event) => (event as { type: string }).type === "history_compacted"),
			false,
		);
		const message = harness.events.find(
			(event) =>
				event.type === "assistant_display" && event.text.includes("recovered answer"),
		);
		assert.ok(message && message.type === "assistant_display");
	} finally {
		await harness.close();
	}
});

test("restarts with an identical model request prefix from the Core-owned session", async () => {
	const dir = mkdtempSync(join(tmpdir(), "paos-core-restart-prefix-"));
	const agentDir = join(dir, ".paos-agent");
	const first = createHarness();
	let firstMessages: unknown[];
	let coreSessionId: string;
	try {
		await first.send(
			openMessage([{ text: "first reply" }], {
				conversation_id: "restart-prefix",
				agent_dir: agentDir,
				cwd: dir,
			}),
		);
		const opened = await first.waitFor((event) => event.type === "opened");
		assert.equal(opened.type, "opened");
		if (opened.type !== "opened") return;
		assert.equal(opened.session_source, "created");
		coreSessionId = opened.core_session_id;
		await first.send(prompt("first prompt", "run-prefix-1"));
		await first.waitFor((event) => event.type === "run_settled");
		firstMessages = JSON.parse(JSON.stringify(first.requests[0]!.messages));
	} finally {
		await first.close();
	}

	const second = createHarness();
	try {
		await second.send(
			openMessage([{ text: "second reply" }], {
				conversation_id: "restart-prefix",
				agent_dir: agentDir,
				cwd: dir,
				core_session_id: coreSessionId!,
			}),
		);
		const opened = await second.waitFor((event) => event.type === "opened");
		assert.equal(opened.type, "opened");
		if (opened.type !== "opened") return;
		assert.equal(opened.session_source, "existing");
		assert.equal(opened.core_session_id, coreSessionId!);
		await second.send(prompt("second prompt", "run-prefix-2"));
		const settled = await second.waitFor((event) => event.type === "run_settled");
		assert.equal(settledStatus(settled), "completed");
		const resumedMessages = JSON.parse(
			JSON.stringify(second.requests[0]!.messages),
		) as unknown[];
		assert.deepEqual(
			resumedMessages.slice(0, firstMessages!.length),
			firstMessages,
		);
		assert.match(JSON.stringify(resumedMessages), /second prompt/);
	} finally {
		await second.close();
		rmSync(dir, { recursive: true, force: true });
	}
});

test("existing Core session wins over legacy migration history without overwriting it", async () => {
	const dir = mkdtempSync(join(tmpdir(), "paos-core-precedence-"));
	const agentDir = join(dir, ".paos-agent");
	let firstCoreSessionId: string;
	const first = createHarness();
	try {
		await first.send(
			openMessage([{ text: "core answer" }], {
				conversation_id: "precedence",
				agent_dir: agentDir,
				cwd: dir,
			}),
		);
		const opened = await first.waitFor((event) => event.type === "opened");
		assert.equal(opened.type, "opened");
		if (opened.type !== "opened") return;
		firstCoreSessionId = opened.core_session_id;
		await first.send(prompt("authoritative question", "run-precedence-1"));
		await first.waitFor((event) => event.type === "run_settled");
	} finally {
		await first.close();
	}

	const second = createHarness();
	try {
		await second.send(
			openMessage([{ text: "second answer" }], {
				conversation_id: "precedence",
				agent_dir: agentDir,
				cwd: dir,
				migration: migrationHistory([
					user("legacy host question", 1),
					{
						role: "assistant",
						content: [{ type: "text", text: "legacy host reply" }],
						stopReason: "stop",
						timestamp: 2,
					},
				]),
			}),
		);
		const opened = await second.waitFor((event) => event.type === "opened");
		assert.equal(opened.type, "opened");
		if (opened.type !== "opened") return;
		assert.equal(opened.session_source, "existing");
		assert.equal(opened.core_session_id, firstCoreSessionId);
		await second.send(prompt("next question", "run-precedence-2"));
		await second.waitFor((event) => event.type === "run_settled");
		const context = JSON.stringify(second.requests[0]!.messages);
		assert.match(context, /authoritative question/);
		assert.match(context, /core answer/);
		assert.equal(context.includes("legacy host question"), false);
	} finally {
		await second.close();
		rmSync(dir, { recursive: true, force: true });
	}
});

test("attaches to an existing legacy Core session keyed by conversation id", async () => {
	const dir = mkdtempSync(join(tmpdir(), "paos-core-legacy-id-"));
	const agentDir = join(dir, ".paos-agent");
	const sessionDir = join(agentDir, "sessions");
	mkdirSync(sessionDir, { recursive: true });
	const manager = SessionManager.create(dir, sessionDir, { id: "legacy-conv-id" });
	manager.appendMessage(user("legacy core question", 1) as never);
	const harness = createHarness();
	try {
		await harness.send(
			openMessage([{ text: "answer" }], {
				conversation_id: "legacy-conv-id",
				agent_dir: agentDir,
				cwd: dir,
				migration: migrationHistory([user("host legacy only", 1)]),
			}),
		);
		const opened = await harness.waitFor((event) => event.type === "opened");
		assert.equal(opened.type, "opened");
		if (opened.type !== "opened") return;
		assert.equal(opened.session_source, "existing");
		assert.equal(opened.core_session_id, "legacy-conv-id");
		await harness.send(prompt("next", "run-legacy-id"));
		await harness.waitFor((event) => event.type === "run_settled");
		const context = JSON.stringify(harness.requests[0]!.messages);
		assert.match(context, /legacy core question/);
		assert.equal(context.includes("host legacy only"), false);
	} finally {
		await harness.close();
		rmSync(dir, { recursive: true, force: true });
	}
});

test("migrates legacy Host history once with a marker and rejects missing or mismatched bindings", async () => {
	const dir = mkdtempSync(join(tmpdir(), "paos-core-migration-"));
	const agentDir = join(dir, ".paos-agent");
	const legacyHistory = [
		user("legacy prompt", 1),
		{
			role: "assistant" as const,
			content: [{ type: "text" as const, text: "legacy reply" }],
			stopReason: "stop",
			timestamp: 2,
		},
	];
	let migratedCoreSessionId: string;
	const first = createHarness();
	try {
		await first.send(
			openMessage([{ text: "migrated reply" }], {
				conversation_id: "legacy-conv",
				agent_dir: agentDir,
				cwd: dir,
				migration: migrationHistory(legacyHistory),
			}),
		);
		const opened = await first.waitFor((event) => event.type === "opened");
		assert.equal(opened.type, "opened");
		if (opened.type !== "opened") return;
		assert.equal(opened.session_source, "migrated");
		assert.deepEqual(opened.migration, {
			source: "host_conversation_v1",
			version: 1,
		});
		migratedCoreSessionId = opened.core_session_id;
		await first.send(prompt("after migration", "run-migrate-1"));
		await first.waitFor((event) => event.type === "run_settled");
		assert.match(
			JSON.stringify(first.requests[0]!.messages),
			/legacy prompt/,
		);
		const sessionFiles = readdirSync(join(agentDir, "sessions"));
		const sessionFile = sessionFiles.find((name) =>
			name.endsWith(`_${migratedCoreSessionId}.jsonl`),
		);
		assert.ok(sessionFile);
		const content = readFileSync(join(agentDir, "sessions", sessionFile!), "utf8");
		assert.match(content, /"conversation_id":"legacy-conv"/);
		assert.match(content, /"lossless":false/);
	} finally {
		await first.close();
	}

	const reopened = createHarness();
	try {
		await reopened.send(
			openMessage([{ text: "unused" }], {
				conversation_id: "legacy-conv",
				agent_dir: agentDir,
				cwd: dir,
				core_session_id: migratedCoreSessionId!,
			}),
		);
		const opened = await reopened.waitFor((event) => event.type === "opened");
		assert.equal(opened.type, "opened");
		if (opened.type === "opened") {
			assert.equal(opened.session_source, "existing");
			assert.equal(opened.core_session_id, migratedCoreSessionId!);
		}
	} finally {
		await reopened.close();
	}

	const missing = createHarness();
	try {
		await missing.send(
			openMessage([], {
				conversation_id: "missing-bound",
				agent_dir: agentDir,
				cwd: dir,
				core_session_id: "core_missing",
			}),
		);
		const error = await missing.waitFor((event) => event.type === "error");
		assert.equal(error.type, "error");
		if (error.type === "error") {
			assert.match(error.message, /not found/);
			assert.match(error.message, /refusing to create an empty session/);
		}
		assert.equal(missing.events.some((event) => event.type === "opened"), false);
	} finally {
		await missing.close();
	}

	const mismatch = createHarness();
	try {
		await mismatch.send(
			openMessage([], {
				conversation_id: "other-conversation",
				agent_dir: agentDir,
				cwd: dir,
				core_session_id: migratedCoreSessionId!,
			}),
		);
		const error = await mismatch.waitFor((event) => event.type === "error");
		assert.equal(error.type, "error");
		if (error.type === "error") {
			assert.match(error.message, /identity mismatch/);
			assert.match(error.message, /belongs to conversation legacy-conv/);
		}
	} finally {
		await mismatch.close();
	}
	rmSync(dir, { recursive: true, force: true });
});

test("rejects a corrupt bound Core session instead of opening an empty one", async () => {
	const dir = mkdtempSync(join(tmpdir(), "paos-core-corrupt-"));
	const agentDir = join(dir, ".paos-agent");
	try {
		const sessionDir = join(agentDir, "sessions");
		mkdirSync(sessionDir, { recursive: true });
		writeFileSync(
			join(sessionDir, "2026-01-01T00-00-00-000Z_core_corrupt.jsonl"),
			"{not json\n",
		);
		const harness = createHarness();
		try {
			await harness.send(
				openMessage([], {
					conversation_id: "corrupt-conv",
					agent_dir: agentDir,
					cwd: dir,
					core_session_id: "core_corrupt",
				}),
			);
			const error = await harness.waitFor((event) => event.type === "error");
			assert.equal(error.type, "error");
			if (error.type === "error") {
				assert.match(error.message, /corrupt/);
				assert.match(error.message, /refusing to create an empty session/);
			}
			assert.equal(harness.events.some((event) => event.type === "opened"), false);
		} finally {
			await harness.close();
		}
	} finally {
		rmSync(dir, { recursive: true, force: true });
	}
});

test("transports large assistant and thinking payloads and keeps later events aligned", async () => {
	const largeText = "A".repeat(70 * 1024);
	const largeThinking = "T".repeat(70 * 1024);
	const harness = createHarness();
	try {
		await harness.send(
			openMessage(
				[
					{ thinking: largeThinking, text: largeText },
					{ text: "after large payload" },
				],
			),
		);
		await harness.send(prompt("large first", "run-large-1"));
		const firstSettled = await harness.waitFor(
			(event) =>
				event.type === "run_settled" && event.run_id === "run-large-1",
		);
		assert.equal(settledStatus(firstSettled), "completed");
		const display = harness.events.find(
			(event) => event.type === "assistant_display",
		);
		assert.ok(display && display.type === "assistant_display");
		assert.equal(display.text.length, largeText.length);
		const thinking = harness.events
			.filter((event) => event.type === "thinking_delta")
			.map((event) => (event.type === "thinking_delta" ? event.delta : ""))
			.join("");
		assert.equal(thinking.length, largeThinking.length);
		await harness.send(prompt("large second", "run-large-2"));
		const secondSettled = await harness.waitFor(
			(event) =>
				event.type === "run_settled" && event.run_id === "run-large-2",
		);
		assert.equal(settledStatus(secondSettled), "completed");
		const secondDisplay = harness.events.find(
			(event) =>
				event.type === "assistant_display" && event.text === "after large payload",
		);
		assert.ok(secondDisplay);
	} finally {
		await harness.close();
	}
});

test("session export returns full thinking and tool details in bounded ordered pages", async () => {
	const dir = mkdtempSync(join(tmpdir(), "paos-core-export-"));
	const harness = createHarness();
	try {
		await harness.send(
			openMessage(
				[
					{
						thinking: "planning tool call",
						toolCalls: [
							{
								id: "call-export",
								name: "forge_query_sim",
								arguments: { detail: true },
							},
						],
					},
					{ thinking: "final reasoning", text: "export complete" },
					{ text: "after export turn" },
				],
				{
					conversation_id: "export-probe",
					agent_dir: join(dir, ".paos-agent"),
					cwd: dir,
					tools: [echoTool],
				},
			),
		);
		const opened = await harness.waitFor((event) => event.type === "opened");
		assert.equal(opened.type, "opened");
		if (opened.type !== "opened") return;
		const coreSessionId = opened.core_session_id;
		await harness.send(prompt("what robot?", "run-export"));
		const toolCallEvent = await harness.waitFor((event) => event.type === "tool_call");
		assert.equal(toolCallEvent.type, "tool_call");
		if (toolCallEvent.type !== "tool_call") return;
		await harness.send({
			type: "tool_result",
			run_id: toolCallEvent.run_id,
			tool_call_id: toolCallEvent.tool_call_id,
			tool_name: toolCallEvent.name,
			content: [{ type: "text", text: "piper" }],
			is_error: false,
			details: { robot: "piper", dof: 6 },
		});
		await harness.waitFor(
			(event) => event.type === "run_settled" && event.run_id === "run-export",
		);
		const sessionDir = join(dir, ".paos-agent", "sessions");
		const snapshotSessionFiles = () =>
			readdirSync(sessionDir)
				.sort()
				.map(
					(name) =>
						[name, readFileSync(join(sessionDir, name), "utf8")] as const,
				);
		const filesBefore = snapshotSessionFiles();
		const requestsBefore = harness.requests.length;

		const exported: Array<
			Extract<OutgoingMessage, { type: "session_export_result" }>["messages"][number]
		> = [];
		let cursor: string | undefined;
		let pageIndex = 0;
		while (true) {
			const requestId = `export-req-${pageIndex}`;
			const request: IncomingMessage = {
				type: "session_export",
				request_id: requestId,
				conversation_id: "export-probe",
				core_session_id: coreSessionId,
				max_entries: 1,
				...(cursor === undefined ? {} : { cursor }),
			};
			await harness.send(request);
			const result = await harness.waitFor(
				(event) =>
					event.type === "session_export_result" &&
					event.request_id === requestId,
			);
			assert.equal(result.type, "session_export_result");
			if (result.type !== "session_export_result") return;
			assert.equal(result.conversation_id, "export-probe");
			assert.equal(result.core_session_id, coreSessionId);
			assert.ok(result.messages.length > 0 && result.messages.length <= 1);
			exported.push(...result.messages);
			pageIndex++;
			if (result.next_cursor === null) break;
			cursor = result.next_cursor;
			assert.ok(pageIndex < 20);
		}

		assert.deepEqual(
			exported.map((message) => message.role),
			["user", "assistant", "toolResult", "assistant"],
		);
		const firstAssistant = exported[1];
		assert.equal(firstAssistant?.role, "assistant");
		if (firstAssistant?.role === "assistant") {
			assert.equal(
				firstAssistant.content.some(
					(block) => block.type === "thinking" && block.thinking === "planning tool call",
				),
				true,
			);
			const toolCall = firstAssistant.content.find(
				(block) => block.type === "toolCall",
			);
			assert.ok(toolCall && toolCall.type === "toolCall");
			if (toolCall?.type === "toolCall") {
				assert.equal(toolCall.name, "forge_query_sim");
				assert.deepEqual(toolCall.arguments, { detail: true });
			}
		}
		const toolResult = exported[2];
		assert.equal(toolResult?.role, "toolResult");
		if (toolResult?.role === "toolResult") {
			assert.deepEqual(toolResult.content, [{ type: "text", text: "piper" }]);
			assert.deepEqual(toolResult.details, { robot: "piper", dof: 6 });
		}
		const lastAssistant = exported[3];
		assert.equal(lastAssistant?.role, "assistant");
		if (lastAssistant?.role === "assistant") {
			assert.equal(
				lastAssistant.content.some(
					(block) => block.type === "thinking" && block.thinking === "final reasoning",
				),
				true,
			);
			assert.equal(
				lastAssistant.content.some(
					(block) => block.type === "text" && block.text === "export complete",
				),
				true,
			);
		}

		// Read-only export leaves the Core session files, model requests, and
		// model context unchanged.
		assert.deepEqual(snapshotSessionFiles(), filesBefore);
		assert.equal(harness.requests.length, requestsBefore);
		const previousRequest = JSON.parse(
			JSON.stringify(harness.requests[1]!.messages),
		) as unknown[];
		await harness.send(prompt("after export", "run-after-export"));
		const afterSettled = await harness.waitFor(
			(event) =>
				event.type === "run_settled" && event.run_id === "run-after-export",
		);
		assert.equal(settledStatus(afterSettled), "completed");
		const nextRequest = JSON.parse(
			JSON.stringify(harness.requests[2]!.messages),
		) as unknown[];
		assert.deepEqual(
			nextRequest.slice(0, previousRequest.length),
			previousRequest,
		);
		assert.match(JSON.stringify(nextRequest), /after export/);
	} finally {
		await harness.close();
		rmSync(dir, { recursive: true, force: true });
	}
});

test("session export paginates by byte budget and validates binding and cursor", async () => {
	const harness = createHarness();
	try {
		await harness.send(
			openMessage([], {
				migration: migrationHistory([
					user("first", 1),
					{
						role: "assistant",
						content: [{ type: "text", text: "A".repeat(300) }],
						stopReason: "stop",
						timestamp: 2,
					},
					user("second", 3),
					{
						role: "assistant",
						content: [{ type: "text", text: "B".repeat(300) }],
						stopReason: "stop",
						timestamp: 4,
					},
					user("third", 5),
				]),
			}),
		);
		const opened = await harness.waitFor((event) => event.type === "opened");
		assert.equal(opened.type, "opened");
		if (opened.type !== "opened") return;
		const coreSessionId = opened.core_session_id;
		const collected: Array<
			Extract<OutgoingMessage, { type: "session_export_result" }>["messages"][number]
		> = [];
		let cursor: string | undefined;
		let pages = 0;
		while (true) {
			const requestId = `byte-page-${pages}`;
			await harness.send({
				type: "session_export",
				request_id: requestId,
				conversation_id: "conv-1",
				core_session_id: coreSessionId,
				max_entries: 10,
				max_bytes: 600,
				...(cursor === undefined ? {} : { cursor }),
			});
			const result = await harness.waitFor(
				(event) =>
					event.type === "session_export_result" &&
					event.request_id === requestId,
			);
			assert.equal(result.type, "session_export_result");
			if (result.type !== "session_export_result") return;
			const serializedBytes = result.messages.reduce(
				(sum, message, index) =>
					sum +
					(index === 0 ? 0 : 1) +
					Buffer.byteLength(JSON.stringify(message), "utf8"),
				0,
			);
			assert.ok(serializedBytes <= 600);
			collected.push(...result.messages);
			pages++;
			if (result.next_cursor === null) break;
			cursor = result.next_cursor;
			assert.ok(pages < 10);
		}
		assert.ok(pages > 1);
		assert.deepEqual(
			collected.map((message) => message.role),
			["user", "assistant", "user", "assistant", "user"],
		);
		assert.match(JSON.stringify(collected), /A{300}/);
		assert.match(JSON.stringify(collected), /B{300}/);

		await harness.send({
			type: "session_export",
			request_id: "wrong-session",
			conversation_id: "conv-1",
			core_session_id: "core_wrong",
		});
		const wrongSession = await harness.waitFor(
			(event) => event.type === "error",
		);
		assert.equal(wrongSession.type, "error");
		if (wrongSession.type === "error") {
			assert.match(wrongSession.message, /identity mismatch/);
		}
		harness.events.length = 0;
		await harness.send({
			type: "session_export",
			request_id: "wrong-conversation",
			conversation_id: "other-conv",
			core_session_id: coreSessionId,
		});
		const wrongConversation = await harness.waitFor(
			(event) => event.type === "error",
		);
		assert.equal(wrongConversation.type, "error");
		if (wrongConversation.type === "error") {
			assert.match(wrongConversation.message, /identity mismatch/);
		}
		harness.events.length = 0;
		await harness.send({
			type: "session_export",
			request_id: "bad-cursor",
			conversation_id: "conv-1",
			core_session_id: coreSessionId,
			cursor: "not-a-cursor",
		});
		const badCursor = await harness.waitFor((event) => event.type === "error");
		assert.equal(badCursor.type, "error");
		if (badCursor.type === "error") {
			assert.match(badCursor.message, /invalid session_export cursor/);
		}
		harness.events.length = 0;
		await harness.send({
			type: "session_export",
			request_id: "too-small-bytes",
			conversation_id: "conv-1",
			core_session_id: coreSessionId,
			max_bytes: 10,
		});
		const tooSmall = await harness.waitFor((event) => event.type === "error");
		assert.equal(tooSmall.type, "error");
		if (tooSmall.type === "error") {
			assert.match(tooSmall.message, /exceeding max_bytes 10/);
		}
	} finally {
		await harness.close();
	}

	const unopened = createHarness();
	try {
		await unopened.send({
			type: "session_export",
			request_id: "before-open",
			conversation_id: "conv-1",
			core_session_id: "core-1",
		});
		const error = await unopened.waitFor((event) => event.type === "error");
		assert.equal(error.type, "error");
		if (error.type === "error") {
			assert.match(error.message, /session_export arrived before open/);
		}
	} finally {
		await unopened.close();
	}
});

test("opening a session does not mutate PAOS_CODING_AGENT_DIR", async () => {
	const dir = mkdtempSync(join(tmpdir(), "paos-core-agentdir-"));
	const previous = process.env.PAOS_CODING_AGENT_DIR;
	delete process.env.PAOS_CODING_AGENT_DIR;
	const harness = createHarness();
	try {
		await harness.send(
			openMessage([], {
				conversation_id: "agentdir-probe",
				agent_dir: join(dir, ".paos-agent"),
				cwd: dir,
			}),
		);
		await harness.waitFor((event) => event.type === "opened");
		assert.equal(process.env.PAOS_CODING_AGENT_DIR, undefined);
	} finally {
		await harness.close();
		rmSync(dir, { recursive: true, force: true });
		if (previous !== undefined) process.env.PAOS_CODING_AGENT_DIR = previous;
	}
});

test("adds a request-only failure recovery cue after an error tool result", async () => {
	const harness = createHarness();
	try {
		await harness.send(
			openMessage(
				[
					{
						toolCalls: [
							{ id: "call-fail", name: "forge_query_sim", arguments: {} },
						],
					},
					{ text: "recovered" },
				],
				{ tools: [echoTool] },
			),
		);
		await harness.send(prompt("query", "run-failure-cue"));
		const toolCallEvent = await harness.waitFor(
			(event) => event.type === "tool_call" && event.run_id === "run-failure-cue",
		);
		const call = toolCallEvent as Extract<OutgoingMessage, { type: "tool_call" }>;
		const errorText = "gateway timed out: SECRET_TOOL_OUTPUT";
		const details = { error: "timeout", remote_state: "unknown" };
		await harness.send({
			type: "tool_result",
			run_id: call.run_id,
			tool_call_id: call.tool_call_id,
			tool_name: call.name,
			content: [{ type: "text", text: errorText }],
			is_error: true,
			details,
		});
		const settled = await harness.waitFor(
			(event) => event.type === "run_settled" && event.run_id === "run-failure-cue",
		);
		assert.equal(settledStatus(settled), "completed");
		assert.equal(harness.requests.length, 2);
		assert.equal(failureCueSystemMessages(harness.requests[0]!).length, 0);

		const secondRequest = harness.requests[1]!;
		const cueMessages = failureCueSystemMessages(secondRequest);
		assert.equal(cueMessages.length, 1);
		const cueMessage = cueMessages[0]!;
		assert.equal(cueMessage.role, "system");
		if (cueMessage.role === "system") {
			const cue = cueMessage.sections?.["paos_tool_failure_recovery"];
			assert.equal(typeof cue, "string");
			assert.match(cue!, /immediately preceding tool batch/);
			assert.match(cue!, /isError=true/);
			assert.match(cue!, /observed outcome with your intended outcome/);
			assert.match(cue!, /fresh evidence/);
			assert.match(cue!, /material change/);
			assert.match(cue!, /retrying only if/);
			assert.match(cue!, /stopping/);
			assert.match(cue!, /ambiguous operation/);
			assert.equal(cue!.includes(errorText), false);
			assert.equal(cue!.includes("SECRET_TOOL_OUTPUT"), false);
		}
		const secondJson = JSON.stringify(secondRequest.messages);
		assert.equal(
			secondJson.split("paos_tool_failure_recovery").length - 1,
			1,
		);
		assert.equal(
			JSON.stringify(
				secondRequest.messages.filter((message) => message.role === "system"),
			).includes("SECRET_TOOL_OUTPUT"),
			false,
		);
		const last = secondRequest.messages.at(-1);
		assert.equal(last?.role, "toolResult");
		if (last?.role === "toolResult") {
			assert.equal(last.toolCallId, "call-fail");
			assert.equal(last.isError, true);
			assert.deepEqual(last.content, [{ type: "text", text: errorText }]);
			assert.deepEqual(last.details, details);
		}
	} finally {
		await harness.close();
	}
});

test("adds a request-only verification cue after a terminal-success Forge Action", async () => {
	const harness = createHarness();
	try {
		await harness.send(
			openMessage(
				[
					{
						toolCalls: [
							{
								id: "call-action-ok",
								name: "forge_tool_start_action",
								arguments: {},
							},
						],
					},
					{ text: "observed" },
				],
				{ tools: [actionTool] },
			),
		);
		await harness.send(prompt("move", "run-action-ok"));
		const toolCallEvent = await harness.waitFor(
			(event) =>
				event.type === "tool_call" && event.run_id === "run-action-ok",
		);
		const call = toolCallEvent as Extract<OutgoingMessage, { type: "tool_call" }>;
		const actionText =
			"Forge Action demo.action for AgentTask task-1 succeeded (invocation_id=inv-1). " +
			"Bounded observation returned terminal execution evidence directly; this is not semantic task success. " +
			"SECRET_ACTION_OUTPUT";
		const details = {
			task_id: "task-1",
			tool_id: "demo.action",
			semantics: "action",
			invocation_id: "inv-1",
			attempt_id: "attempt-1",
			status: "succeeded",
			terminal: true,
			remote_state: "succeeded",
			task_success_implied: false,
			response: { outcome: "completed", secret: "SECRET_ACTION_DETAIL" },
		};
		await harness.send({
			type: "tool_result",
			run_id: call.run_id,
			tool_call_id: call.tool_call_id,
			tool_name: call.name,
			content: [{ type: "text", text: actionText }],
			is_error: false,
			details,
		});
		const settled = await harness.waitFor(
			(event) =>
				event.type === "run_settled" && event.run_id === "run-action-ok",
		);
		assert.equal(settledStatus(settled), "completed");
		assert.equal(harness.requests.length, 2);
		assert.equal(
			actionVerificationCueSystemMessages(harness.requests[0]!).length,
			0,
		);

		const secondRequest = harness.requests[1]!;
		const cueMessages = actionVerificationCueSystemMessages(secondRequest);
		assert.equal(cueMessages.length, 1);
		const cueMessage = cueMessages[0]!;
		assert.equal(cueMessage.role, "system");
		if (cueMessage.role === "system") {
			const cue = cueMessage.sections?.["paos_action_verification"];
			assert.equal(typeof cue, "string");
			assert.match(cue!, /Forge Action result reporting terminal execution success/);
			assert.match(cue!, /not that the intended goal was achieved/);
			assert.match(cue!, /fresh relevant observation/);
			assert.match(cue!, /compare the observed state with the intended outcome/);
			assert.match(cue!, /continue, adjust, or stop/);
			assert.match(cue!, /observed evidence/);
			assert.match(cue!, /do not claim task success/);
			assert.equal(cueMessage.sections?.["paos_tool_failure_recovery"], undefined);
			assert.equal(cue!.includes("SECRET_ACTION_OUTPUT"), false);
			assert.equal(cue!.includes("SECRET_ACTION_DETAIL"), false);
			assert.equal(cue!.includes("inv-1"), false);
			assert.equal(cue!.includes("demo.action"), false);
		}
		const secondJson = JSON.stringify(secondRequest.messages);
		assert.equal(secondJson.split("paos_action_verification").length - 1, 1);
		assert.equal(
			JSON.stringify(
				secondRequest.messages.filter((message) => message.role === "system"),
			).includes("SECRET_ACTION"),
			false,
		);
		const last = secondRequest.messages.at(-1);
		assert.equal(last?.role, "toolResult");
		if (last?.role === "toolResult") {
			assert.equal(last.toolCallId, "call-action-ok");
			assert.equal(last.isError, false);
			assert.deepEqual(last.content, [{ type: "text", text: actionText }]);
			assert.deepEqual(last.details, details);
		}
	} finally {
		await harness.close();
	}
});

test("coexists with the failure cue for a mixed tool batch", async () => {
	const harness = createHarness();
	try {
		await harness.send(
			openMessage(
				[
					{
						toolCalls: [
							{
								id: "call-action-ok",
								name: "forge_tool_start_action",
								arguments: {},
							},
							{
								id: "call-query-fail",
								name: "forge_query_sim",
								arguments: {},
							},
						],
					},
					{ text: "handled mixed" },
				],
				{ tools: [actionTool, echoTool] },
			),
		);
		await harness.send(prompt("mixed", "run-mixed"));
		const actionCallEvent = await harness.waitFor(
			(event) =>
				event.type === "tool_call" &&
				event.run_id === "run-mixed" &&
				event.name === "forge_tool_start_action",
		);
		const queryCallEvent = await harness.waitFor(
			(event) =>
				event.type === "tool_call" &&
				event.run_id === "run-mixed" &&
				event.name === "forge_query_sim",
		);
		const actionCall =
			actionCallEvent as Extract<OutgoingMessage, { type: "tool_call" }>;
		const queryCall =
			queryCallEvent as Extract<OutgoingMessage, { type: "tool_call" }>;
		const actionDetails = {
			semantics: "action",
			status: "succeeded",
			terminal: true,
			remote_state: "succeeded",
			task_success_implied: false,
			invocation_id: "inv-mixed",
		};
		const failureText = "query failed: SECRET_MIXED_FAILURE";
		await harness.send({
			type: "tool_result",
			run_id: actionCall.run_id,
			tool_call_id: actionCall.tool_call_id,
			tool_name: actionCall.name,
			content: [{ type: "text", text: "Forge Action succeeded" }],
			is_error: false,
			details: actionDetails,
		});
		await harness.send({
			type: "tool_result",
			run_id: queryCall.run_id,
			tool_call_id: queryCall.tool_call_id,
			tool_name: queryCall.name,
			content: [{ type: "text", text: failureText }],
			is_error: true,
			details: { error: "gateway_error", message: failureText },
		});
		const settled = await harness.waitFor(
			(event) => event.type === "run_settled" && event.run_id === "run-mixed",
		);
		assert.equal(settledStatus(settled), "completed");
		assert.equal(harness.requests.length, 2);
		const secondRequest = harness.requests[1]!;
		assert.equal(failureCueSystemMessages(secondRequest).length, 1);
		assert.equal(actionVerificationCueSystemMessages(secondRequest).length, 1);
		const actionCueMessage = actionVerificationCueSystemMessages(secondRequest)[0]!;
		const failureCueMessage = failureCueSystemMessages(secondRequest)[0]!;
		assert.equal(actionCueMessage, failureCueMessage);
		assert.equal(actionCueMessage.role, "system");
		if (actionCueMessage.role === "system") {
			assert.equal(
				typeof actionCueMessage.sections?.["paos_action_verification"],
				"string",
			);
			assert.equal(
				typeof actionCueMessage.sections?.["paos_tool_failure_recovery"],
				"string",
			);
		}
		assert.equal(
			JSON.stringify(
				secondRequest.messages.filter((message) => message.role === "system"),
			).includes("SECRET_MIXED_FAILURE"),
			false,
		);
		const trailingResults = secondRequest.messages.slice(-2);
		assert.deepEqual(
			trailingResults.map((message) => message.role),
			["toolResult", "toolResult"],
		);
		if (trailingResults[0]?.role === "toolResult") {
			assert.equal(trailingResults[0].toolName, "forge_tool_start_action");
			assert.deepEqual(trailingResults[0].details, actionDetails);
		}
		if (trailingResults[1]?.role === "toolResult") {
			assert.equal(trailingResults[1].toolName, "forge_query_sim");
			assert.deepEqual(trailingResults[1].content, [
				{ type: "text", text: failureText },
			]);
		}
	} finally {
		await harness.close();
	}
});

test("does not add cue sections for successful queries or accepted/pending Actions", async () => {
	const harness = createHarness();
	try {
		await harness.send(
			openMessage(
				[
					{
						toolCalls: [{ id: "call-ok", name: "forge_query_sim", arguments: {} }],
					},
					{ text: "ok handled" },
					{
						toolCalls: [
							{ id: "call-accepted", name: "forge_query_sim", arguments: {} },
						],
					},
					{ text: "accepted handled" },
					{
						toolCalls: [
							{ id: "call-pending", name: "forge_query_sim", arguments: {} },
						],
					},
					{ text: "pending handled" },
				],
				{ tools: [echoTool] },
			),
		);
		await harness.send(prompt("ok", "run-ok"));
		const okCallEvent = await harness.waitFor(
			(event) => event.type === "tool_call" && event.run_id === "run-ok",
		);
		const okCall = okCallEvent as Extract<OutgoingMessage, { type: "tool_call" }>;
		const okText = "Forge Query demo.query completed for AgentTask task-ok.";
		const okDetails = {
			task_id: "task-ok",
			tool_id: "demo.query",
			semantics: "query",
			outcome: "completed",
			result_status: "succeeded",
			data: { response: "READ_ONLY_SECRET" },
		};
		await harness.send({
			type: "tool_result",
			run_id: okCall.run_id,
			tool_call_id: okCall.tool_call_id,
			tool_name: okCall.name,
			content: [{ type: "text", text: okText }],
			is_error: false,
			details: okDetails,
		});
		await harness.waitFor(
			(event) => event.type === "run_settled" && event.run_id === "run-ok",
		);

		await harness.send(prompt("accepted", "run-accepted"));
		const acceptedCallEvent = await harness.waitFor(
			(event) =>
				event.type === "tool_call" && event.run_id === "run-accepted",
		);
		const acceptedCall =
			acceptedCallEvent as Extract<OutgoingMessage, { type: "tool_call" }>;
		const acceptedText =
			"Forge Action accepted; still running. Poll status or result with the same invocation_id; do not start an identical action.";
		const acceptedDetails = {
			semantics: "action",
			status: "accepted",
			terminal: false,
			remote_state: "accepted",
			task_success_implied: false,
			invocation_id: "inv-accepted",
		};
		await harness.send({
			type: "tool_result",
			run_id: acceptedCall.run_id,
			tool_call_id: acceptedCall.tool_call_id,
			tool_name: acceptedCall.name,
			content: [{ type: "text", text: acceptedText }],
			is_error: false,
			details: acceptedDetails,
		});
		await harness.waitFor(
			(event) => event.type === "run_settled" && event.run_id === "run-accepted",
		);

		await harness.send(prompt("pending", "run-pending"));
		const pendingCallEvent = await harness.waitFor(
			(event) =>
				event.type === "tool_call" && event.run_id === "run-pending",
		);
		const pendingCall =
			pendingCallEvent as Extract<OutgoingMessage, { type: "tool_call" }>;
		const pendingText =
			"Forge Action is pending; still running. Poll status or result with the same invocation_id; do not start an identical action.";
		const pendingDetails = {
			semantics: "action",
			status: "running",
			terminal: false,
			remote_state: "running",
			task_success_implied: false,
			invocation_id: "inv-pending",
		};
		await harness.send({
			type: "tool_result",
			run_id: pendingCall.run_id,
			tool_call_id: pendingCall.tool_call_id,
			tool_name: pendingCall.name,
			content: [{ type: "text", text: pendingText }],
			is_error: false,
			details: pendingDetails,
		});
		await harness.waitFor(
			(event) =>
				event.type === "run_settled" && event.run_id === "run-pending",
		);

		assert.equal(harness.requests.length, 6);
		for (const request of harness.requests) {
			assert.equal(failureCueSystemMessages(request).length, 0);
			assert.equal(actionVerificationCueSystemMessages(request).length, 0);
			assert.equal(
				JSON.stringify(request.messages).includes("paos_tool_failure_recovery"),
				false,
			);
			assert.equal(
				JSON.stringify(request.messages).includes("paos_action_verification"),
				false,
			);
		}
		const okLast = harness.requests[1]!.messages.at(-1);
		assert.equal(okLast?.role, "toolResult");
		if (okLast?.role === "toolResult") {
			assert.equal(okLast.isError, false);
			assert.deepEqual(okLast.content, [{ type: "text", text: okText }]);
			assert.deepEqual(okLast.details, okDetails);
		}
		const acceptedLast = harness.requests[3]!.messages.at(-1);
		assert.equal(acceptedLast?.role, "toolResult");
		if (acceptedLast?.role === "toolResult") {
			assert.equal(acceptedLast.isError, false);
			assert.deepEqual(acceptedLast.content, [
				{ type: "text", text: acceptedText },
			]);
			assert.deepEqual(acceptedLast.details, acceptedDetails);
		}
		const pendingLast = harness.requests[5]!.messages.at(-1);
		assert.equal(pendingLast?.role, "toolResult");
		if (pendingLast?.role === "toolResult") {
			assert.equal(pendingLast.isError, false);
			assert.deepEqual(pendingLast.content, [
				{ type: "text", text: pendingText },
			]);
			assert.deepEqual(pendingLast.details, pendingDetails);
		}
	} finally {
		await harness.close();
	}
});

test("does not persist the failure cue or reattach it on later turns", async () => {
	const dir = mkdtempSync(join(tmpdir(), "paos-core-failure-cue-"));
	const harness = createHarness();
	try {
		await harness.send(
			openMessage(
				[
					{
						toolCalls: [
							{ id: "call-fail", name: "forge_query_sim", arguments: {} },
						],
					},
					{ text: "recovered" },
					{ text: "unrelated answer" },
				],
				{
					conversation_id: "failure-cue-projection",
					agent_dir: join(dir, ".paos-agent"),
					cwd: dir,
					tools: [echoTool],
				},
			),
		);
		const opened = await harness.waitFor((event) => event.type === "opened");
		assert.equal(opened.type, "opened");
		if (opened.type !== "opened") return;
		await harness.send(prompt("query", "run-fail"));
		const callEvent = await harness.waitFor(
			(event) => event.type === "tool_call" && event.run_id === "run-fail",
		);
		const call = callEvent as Extract<OutgoingMessage, { type: "tool_call" }>;
		await harness.send({
			type: "tool_result",
			run_id: call.run_id,
			tool_call_id: call.tool_call_id,
			tool_name: call.name,
			content: [{ type: "text", text: "gateway timed out" }],
			is_error: true,
			details: { error: "timeout", remote_state: "unknown" },
		});
		await harness.waitFor(
			(event) => event.type === "run_settled" && event.run_id === "run-fail",
		);
		await harness.send(prompt("unrelated", "run-unrelated"));
		await harness.waitFor(
			(event) =>
				event.type === "run_settled" && event.run_id === "run-unrelated",
		);

		assert.equal(harness.requests.length, 3);
		assert.equal(failureCueSystemMessages(harness.requests[0]!).length, 0);
		assert.equal(failureCueSystemMessages(harness.requests[1]!).length, 1);
		assert.equal(failureCueSystemMessages(harness.requests[2]!).length, 0);
		assert.equal(
			JSON.stringify(harness.requests[2]!.messages).includes(
				"Do not assume progress, retryability",
			),
			false,
		);

		const sessionFiles = readdirSync(join(dir, ".paos-agent", "sessions"));
		assert.equal(sessionFiles.length, 1);
		const sessionContent = readFileSync(
			join(dir, ".paos-agent", "sessions", sessionFiles[0]!),
			"utf8",
		);
		assert.equal(sessionContent.includes("paos_tool_failure_recovery"), false);
		assert.equal(
			sessionContent.includes("Do not assume progress, retryability"),
			false,
		);
		assert.match(sessionContent, /gateway timed out/);

		await harness.send({
			type: "session_export",
			request_id: "export-after-failure",
			conversation_id: "failure-cue-projection",
			core_session_id: opened.core_session_id,
		});
		const exported = await harness.waitFor(
			(event) =>
				event.type === "session_export_result" &&
				event.request_id === "export-after-failure",
		);
		assert.equal(exported.type, "session_export_result");
		if (exported.type !== "session_export_result") return;
		const exportedJson = JSON.stringify(exported.messages);
		assert.equal(exportedJson.includes("paos_tool_failure_recovery"), false);
		assert.equal(exportedJson.includes("Do not assume progress, retryability"), false);
		const exportedToolResult = exported.messages.find(
			(message) => message.role === "toolResult",
		);
		assert.ok(exportedToolResult && exportedToolResult.role === "toolResult");
		if (exportedToolResult?.role === "toolResult") {
			assert.equal(exportedToolResult.isError, true);
			assert.deepEqual(exportedToolResult.content, [
				{ type: "text", text: "gateway timed out" },
			]);
		}
	} finally {
		await harness.close();
		rmSync(dir, { recursive: true, force: true });
	}
});

test("does not persist the action verification cue or reattach it on later turns", async () => {
	const dir = mkdtempSync(join(tmpdir(), "paos-core-action-cue-"));
	const harness = createHarness();
	try {
		await harness.send(
			openMessage(
				[
					{
						toolCalls: [
							{
								id: "call-action-ok",
								name: "forge_tool_start_action",
								arguments: {},
							},
						],
					},
					{ text: "observed" },
					{ text: "unrelated answer" },
				],
				{
					conversation_id: "action-cue-projection",
					agent_dir: join(dir, ".paos-agent"),
					cwd: dir,
					tools: [actionTool],
				},
			),
		);
		const opened = await harness.waitFor((event) => event.type === "opened");
		assert.equal(opened.type, "opened");
		if (opened.type !== "opened") return;
		await harness.send(prompt("move", "run-action"));
		const callEvent = await harness.waitFor(
			(event) => event.type === "tool_call" && event.run_id === "run-action",
		);
		const call = callEvent as Extract<OutgoingMessage, { type: "tool_call" }>;
		const actionText =
			"Forge Action demo.action succeeded with OBSERVED_ACTION_MARKER";
		const details = {
			semantics: "action",
			status: "succeeded",
			terminal: true,
			remote_state: "succeeded",
			task_success_implied: false,
			invocation_id: "inv-persist",
		};
		await harness.send({
			type: "tool_result",
			run_id: call.run_id,
			tool_call_id: call.tool_call_id,
			tool_name: call.name,
			content: [{ type: "text", text: actionText }],
			is_error: false,
			details,
		});
		await harness.waitFor(
			(event) => event.type === "run_settled" && event.run_id === "run-action",
		);
		await harness.send(prompt("unrelated", "run-unrelated"));
		await harness.waitFor(
			(event) =>
				event.type === "run_settled" && event.run_id === "run-unrelated",
		);

		assert.equal(harness.requests.length, 3);
		assert.equal(
			actionVerificationCueSystemMessages(harness.requests[0]!).length,
			0,
		);
		assert.equal(
			actionVerificationCueSystemMessages(harness.requests[1]!).length,
			1,
		);
		assert.equal(
			actionVerificationCueSystemMessages(harness.requests[2]!).length,
			0,
		);
		const thirdRequestJson = JSON.stringify(harness.requests[2]!.messages);
		assert.equal(thirdRequestJson.includes("paos_action_verification"), false);
		assert.equal(thirdRequestJson.includes("fresh relevant observation"), false);

		const sessionFiles = readdirSync(join(dir, ".paos-agent", "sessions"));
		assert.equal(sessionFiles.length, 1);
		const sessionContent = readFileSync(
			join(dir, ".paos-agent", "sessions", sessionFiles[0]!),
			"utf8",
		);
		assert.equal(sessionContent.includes("paos_action_verification"), false);
		assert.equal(sessionContent.includes("fresh relevant observation"), false);
		assert.match(sessionContent, /OBSERVED_ACTION_MARKER/);

		await harness.send({
			type: "session_export",
			request_id: "export-after-action",
			conversation_id: "action-cue-projection",
			core_session_id: opened.core_session_id,
		});
		const exported = await harness.waitFor(
			(event) =>
				event.type === "session_export_result" &&
				event.request_id === "export-after-action",
		);
		assert.equal(exported.type, "session_export_result");
		if (exported.type !== "session_export_result") return;
		const exportedJson = JSON.stringify(exported.messages);
		assert.equal(exportedJson.includes("paos_action_verification"), false);
		assert.equal(exportedJson.includes("fresh relevant observation"), false);
		const exportedToolResult = exported.messages.find(
			(message) => message.role === "toolResult",
		);
		assert.ok(exportedToolResult && exportedToolResult.role === "toolResult");
		if (exportedToolResult?.role === "toolResult") {
			assert.equal(exportedToolResult.isError, false);
			assert.deepEqual(exportedToolResult.content, [
				{ type: "text", text: actionText },
			]);
			assert.deepEqual(exportedToolResult.details, details);
		}
	} finally {
		await harness.close();
		rmSync(dir, { recursive: true, force: true });
	}
});

test("legacy Skill aliases use the same local approval, audit and workspace after refresh", async () => {
	const dir = mkdtempSync(join(tmpdir(), "paos-legacy-"));
	const harness = createHarness();
	try {
		mkdirSync(join(dir, "results"));
		const path = "results/score.txt";
		const calls = [
			{ id: "w", name: "write_file", arguments: { path, content: "zero\nzero" } },
			{ id: "e", name: "edit_file", arguments: { path, old_text: "zero", new_text: "one", replace_all: true } },
			{ id: "r", name: "read_file", arguments: { path, offset: 2, limit: 1 } },
			{ id: "l", name: "list_dir", arguments: { path: "results", max_entries: 2 } },
			{ id: "tree", name: "list_dir", arguments: { path: ".", recursive: true, max_entries: 20 } },
			{ id: "x", name: "exec", arguments: { working_dir: "results", command: "cat score.txt", timeout: 5 } },
			{ id: "d", name: "write_file", arguments: { path, content: "denied" } },
		];
		await harness.send(openMessage([
			...calls.map((call) => ({ toolCalls: [call] })), { text: "done" },
		], { cwd: dir, agent_dir: join(dir, ".paos-agent"), coding_tools: true }));
		await harness.send({ type: "refresh", tools: [echoTool], system_context: "benchmark" });
		await harness.send(prompt("Check results", "legacy"));
		for (const { id, name } of calls) {
			const call = await harness.waitFor((e) => e.type === "local_tool_call" && e.tool_call_id === "paos_local:" + id);
			assert.equal(call.type, "local_tool_call");
			assert.equal(call.name, name);
			assert.equal(call.mutating, ["w", "e", "x", "d"].includes(id));
			if (call.mutating) {
				await harness.send({
					type: "local_tool_authorization", run_id: "legacy", tool_call_id: call.tool_call_id,
					approved: id !== "d", approved_by: "test",
				});
			}
			const result = await harness.waitFor((e) => e.type === "local_tool_result" && e.tool_call_id === call.tool_call_id);
			assert.equal(result.type, "local_tool_result");
			assert.equal(result.is_error, id === "d", JSON.stringify(result.content));
			if (id === "r") assert.match(JSON.stringify(result.content), /2\| one/);
			if (id === "x") assert.match(JSON.stringify(result.content), /one/);
			if (id === "l" || id === "tree") assert.match(JSON.stringify(result.content), /score.txt/);
		}
		await harness.waitFor((event) => event.type === "run_settled");
		assert.equal(readFileSync(join(dir, path), "utf8"), "one\none");
	} finally {
		await harness.close();
		rmSync(dir, { recursive: true, force: true });
	}
});

test("read_file returns a complete single-line benchmark result or an explicit error", async () => {
	const dir = mkdtempSync(join(tmpdir(), "paos-result-"));
	const harness = createHarness();
	try {
		const path = "result.json";
		const json = JSON.stringify({ padding: "x".repeat(65_000), scored_count: 78213 });
		writeFileSync(join(dir, path), json + "\r\n" + "z".repeat(128_001));
		await harness.send(openMessage([
			{ toolCalls: [{ name: "read_file", id: "score", arguments: { path } }] },
			{ toolCalls: [{ name: "read_file", id: "oversize", arguments: { path, offset: 2 } }] },
			{ text: "done" },
		], { cwd: dir, agent_dir: join(dir, ".paos-agent"), coding_tools: true }));
		await harness.send(prompt("Read the score", "benchmark"));
		await harness.waitFor((event) => event.type === "run_settled");
		const result = JSON.stringify(harness.requests[1].messages);
		assert.ok(result.includes(JSON.stringify("1| " + json).slice(1, -1)));
		assert.match(result, /offset=2/);
		const error = await harness.waitFor((e) => e.type === "local_tool_result" && e.tool_call_id === "paos_local:oversize");
		assert.equal(error.type, "local_tool_result");
		assert.equal(error.is_error, true);
		assert.match(JSON.stringify(error.content), /128,000/);
	} finally {
		await harness.close();
		rmSync(dir, { recursive: true, force: true });
	}
});

test("disabling coding tools also disables legacy aliases", async () => {
	const harness = createHarness();
	try {
		await harness.send(openMessage([
			{ toolCalls: [{ name: "read_file", id: "legacy-read", arguments: { path: "result.json" } }] },
			{ text: "done" },
		], { coding_tools: false }));
		await harness.send(prompt("read"));
		await harness.waitFor((event) => event.type === "run_settled");
		assert.equal(harness.events.some((e) => e.type === "local_tool_call"), false);
		assert.match(JSON.stringify(harness.requests[1].messages), /Tool read_file not found/);
	} finally {
		await harness.close();
	}
});
