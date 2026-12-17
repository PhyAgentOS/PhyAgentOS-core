import assert from "node:assert/strict";
import test from "node:test";
import { runAgentLoop } from "../vendor/pi-agent-core/src/index.ts";
import { createAgentCore } from "../src/loop.ts";
import { createModelRuntime, type ModelRuntime } from "@paos/agent-model";
import type {
	FakeResponse,
	IncomingMessage,
	ModelConfig,
	OpenMessage,
	OutgoingMessage,
	UserMessage,
} from "../src/protocol.ts";
import type { TranscriptContext } from "@paos/agent-model";

interface Harness {
	send: (message: IncomingMessage) => Promise<void>;
	events: OutgoingMessage[];
	requests: TranscriptContext[];
	waitFor: (
		predicate: (message: OutgoingMessage) => boolean,
		timeoutMs?: number,
	) => Promise<OutgoingMessage>;
}

function openMessage(
	fakeResponses: FakeResponse[],
	overrides: Partial<OpenMessage> = {},
): OpenMessage {
	return {
		type: "open",
		protocol_version: 1,
		conversation_id: "conv-1",
		system_prompt: "system",
		history: [],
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

function createHarness(runtimeFactory?: (config: ModelConfig) => ModelRuntime): Harness {
	const events: OutgoingMessage[] = [];
	const requests: TranscriptContext[] = [];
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
		modelRuntimeFactory: (config) => {
			const runtime = runtimeFactory?.(config) ?? createModelRuntime(config);
			const originalStream = runtime.streamFn;
			runtime.streamFn = (model, context, options) => {
				requests.push(context);
				return originalStream(model, context, options);
			};
			return runtime;
		},
	});
	return {
		events,
		requests,
		send: (message) => core.handle(message),
		waitFor(predicate, timeoutMs = 2000) {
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
	};
}

function settledStatus(message: OutgoingMessage): string {
	assert.equal(message.type, "run_settled");
	return (message as Extract<OutgoingMessage, { type: "run_settled" }>).status;
}

test("opens with the imported Agent without starting a model request", async () => {
	const harness = createHarness();
	await harness.send(openMessage([]));
	const opened = await harness.waitFor((message) => message.type === "opened");
	assert.equal(opened.type, "opened");
	assert.equal(harness.requests.length, 0);
});

test("runs a plain turn through the imported Agent loop", async () => {
	const harness = createHarness();
	await harness.send(openMessage([{ text: "hello" }], { history: [user("earlier", 1)] }));
	await harness.send(prompt("hi", "run-1"));
	const settled = await harness.waitFor((message) => message.type === "run_settled");

	assert.equal(settledStatus(settled), "completed");
	assert.equal(harness.requests.length, 1);
	assert.deepEqual(
		harness.requests[0].messages.map((message) => message.role),
		["system", "user", "user"],
	);
	const message = await harness.waitFor((event) => event.type === "message");
	assert.equal(message.type, "message");
	assert.deepEqual(
		(message as Extract<OutgoingMessage, { type: "message" }>).message.content,
		[{ type: "text", text: "hello" }],
	);
	const delta = harness.events.find((event) => event.type === "text_delta");
	assert.deepEqual(delta, { type: "text_delta", run_id: "run-1", delta: "hello" });
});

test("runs a tool call through the imported AgentTool bridge", async () => {
	const harness = createHarness();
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
			{
				tools: [
					{
						name: "forge_query_sim",
						description: "read-only query",
						parameters: { type: "object", properties: {} },
					},
				],
			},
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
	assert.equal(
		(last as Extract<TranscriptContext["messages"][number], { role: "toolResult" }>)
			.toolCallId,
		"call-1",
	);
	assert.equal(
		(last as Extract<TranscriptContext["messages"][number], { role: "toolResult" }>)
			.isError,
		false,
	);
	assert.deepEqual(
		(last as Extract<TranscriptContext["messages"][number], { role: "toolResult" }>)
			.content,
		[{ type: "text", text: "piper" }],
	);
});

test("passes image tool results through to the model context", async () => {
	const harness = createHarness();
	await harness.send(
		openMessage(
			[
				{
					toolCalls: [{ id: "call-image", name: "image", arguments: { image_path: "/tmp/a.png" } }],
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
	assert.deepEqual(
		(last as Extract<TranscriptContext["messages"][number], { role: "toolResult" }>)
			.content,
		[{ type: "text", text: "loaded image" }, image],
	);
});

test("passes an error tool result back into the imported loop", async () => {
	const harness = createHarness();
	await harness.send(
		openMessage(
			[
				{
					toolCalls: [{ id: "call-err", name: "forge_query_sim", arguments: {} }],
				},
				{ text: "the query failed" },
			],
			{
				tools: [
					{
						name: "forge_query_sim",
						description: "read-only query",
						parameters: { type: "object", properties: {} },
					},
				],
			},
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
	assert.equal(
		(last as Extract<TranscriptContext["messages"][number], { role: "toolResult" }>).isError,
		true,
	);
});

test("settles model errors as failed without a successful assistant message", async () => {
	const harness = createHarness();
	await harness.send(
		openMessage([{ stopReason: "error", errorMessage: "provider exploded" }]),
	);
	await harness.send(prompt("hello"));
	const settled = await harness.waitFor((event) => event.type === "run_settled");
	assert.equal(settledStatus(settled), "failed");
	assert.equal(
		(settled as Extract<OutgoingMessage, { type: "run_settled" }>).error,
		"provider exploded",
	);
	assert.equal(harness.events.some((event) => event.type === "message"), false);
});

test("aborts a tool wait through the imported Agent abort path", async () => {
	const harness = createHarness();
	await harness.send(
		openMessage(
			[
				{
					toolCalls: [{ id: "call-abort", name: "forge_query_sim", arguments: {} }],
				},
			],
			{
				tools: [
					{
						name: "forge_query_sim",
						description: "read-only query",
						parameters: { type: "object", properties: {} },
					},
				],
			},
		),
	);
	await harness.send(prompt("query", "run-abort"));
	const toolCallEvent = await harness.waitFor((event) => event.type === "tool_call");
	const call = toolCallEvent as Extract<OutgoingMessage, { type: "tool_call" }>;
	await harness.send({ type: "abort", run_id: call.run_id });
	const settled = await harness.waitFor((event) => event.type === "run_settled");
	assert.equal(settledStatus(settled), "aborted");
});

test("does not execute tool calls from a length-truncated assistant message", async () => {
	const harness = createHarness();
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
			{
				tools: [
					{
						name: "forge_query_sim",
						description: "read-only query",
						parameters: { type: "object", properties: {} },
					},
				],
			},
		),
	);
	await harness.send(prompt("query", "run-length"));
	const settled = await harness.waitFor(
		(event) => event.type === "run_settled",
		5000,
	);
	assert.equal(
		harness.events.some((event) => event.type === "tool_call"),
		false,
	);
	assert.equal(
		harness.requests.some((context) =>
			context.messages.some(
				(message) =>
					message.role === "toolResult" && message.isError,
			),
		),
		true,
	);
	assert.equal(settledStatus(settled), "completed");
});

test("a second prompt is rejected while a run is active", async () => {
	const harness = createHarness();
	await harness.send(
		openMessage(
			[
				{
					toolCalls: [{ id: "call-active", name: "forge_query_sim", arguments: {} }],
				},
			],
			{
				tools: [
					{
						name: "forge_query_sim",
						description: "read-only query",
						parameters: { type: "object", properties: {} },
					},
				],
			},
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
});

test("the directly imported runAgentLoop executes an AgentTool", async () => {
	const runtime = createModelRuntime({
		provider: "fake",
		model: "fake",
		fakeResponses: [
			{ toolCalls: [{ id: "call-direct", name: "echo", arguments: {} }] },
			{ text: "done" },
		],
	});
	let executed = 0;
	const tool = {
		name: "echo",
		label: "echo",
		description: "echo tool",
		parameters: { type: "object", properties: {} },
		execute: async () => {
			executed++;
			return { content: [{ type: "text" as const, text: "ok" }], details: {} };
		},
	};
	const events: string[] = [];
	const messages = await runAgentLoop(
		[{ role: "user", content: [{ type: "text", text: "hi" }], timestamp: 1 }],
		{ messages: [], tools: [tool] },
		{
			model: runtime.model,
			convertToLlm: (items) =>
				items.filter(
					(message) =>
						message.role === "system" ||
						message.role === "user" ||
						message.role === "assistant" ||
						message.role === "toolResult",
				),
			toolExecution: "sequential",
		},
		(event) => {
			events.push(event.type);
		},
		undefined,
		runtime.streamFn,
	);
	assert.equal(executed, 1);
	assert.equal(events.includes("tool_execution_start"), true);
	assert.equal(events.includes("tool_execution_end"), true);
	assert.equal(
		messages.some(
			(message) =>
				message.role === "toolResult" && message.toolCallId === "call-direct",
		),
		true,
	);
});
