import assert from "node:assert/strict";
import test from "node:test";
import type { Context } from "@paos/agent-model/runtime/ai";
import type { ModelConfig } from "@paos/agent-model";
import {
	createPaosModelRuntime,
	PAOS_AGENT_IDENTITY,
} from "../src/model_runtime.ts";

test("openai-compatible runtime resolves env keys and sends PAOS identity", async () => {
	const previousKey = process.env.PAOS_TEST_MODEL_KEY;
	const previousFetch = globalThis.fetch;
	process.env.PAOS_TEST_MODEL_KEY = "test-secret";
	let capturedUrl = "";
	let capturedHeaders: Headers | undefined;
	globalThis.fetch = (async (input: unknown, init?: RequestInit) => {
		capturedUrl = String(input);
		capturedHeaders = new Headers(init?.headers);
		const body = `data: ${JSON.stringify({
			id: "chunk-1",
			object: "chat.completion.chunk",
			created: 1,
			model: "test-model",
			choices: [{ index: 0, delta: { content: "ok" }, finish_reason: "stop" }],
		})}\n\ndata: [DONE]\n\n`;
		return new Response(body, {
			status: 200,
			headers: { "content-type": "text/event-stream" },
		});
	}) as typeof fetch;
	try {
		const runtime = await createPaosModelRuntime({
			provider: "openai-compatible",
			model: "test-model",
			baseUrl: "http://model.test/v1",
			apiKeyEnv: "PAOS_TEST_MODEL_KEY",
		});
		const message = await runtime.runtime
			.streamSimple(runtime.model, {
				messages: [{ role: "user", content: [{ type: "text", text: "hi" }], timestamp: 1 }],
			})
			.result();
		assert.equal(message.stopReason, "stop");
		assert.equal(capturedUrl, "http://model.test/v1/chat/completions");
		assert.equal(capturedHeaders?.get("authorization"), "Bearer test-secret");
		assert.equal(capturedHeaders?.get("user-agent"), "paos-agent/1.2.0.post3");
		assert.equal(capturedHeaders?.get("http-referer"), null);
		assert.deepEqual(PAOS_AGENT_IDENTITY.attribution, null);
	} finally {
		globalThis.fetch = previousFetch;
		if (previousKey === undefined) delete process.env.PAOS_TEST_MODEL_KEY;
		else process.env.PAOS_TEST_MODEL_KEY = previousKey;
	}
});

test("built-in providers resolve from the model catalog", async () => {
	const runtime = await createPaosModelRuntime({
		provider: "openai",
		model: "gpt-4o-mini",
	});
	assert.equal(runtime.model.provider, "openai");
	assert.equal(runtime.model.id, "gpt-4o-mini");
	await assert.rejects(
		createPaosModelRuntime({ provider: "no-such-provider", model: "x" }),
		/unsupported model provider/,
	);
});

function userMessage(text: string) {
	return { role: "user" as const, content: text, timestamp: 1 };
}

function imageToolContext(): Context {
	return {
		messages: [
			userMessage("look"),
			{
				role: "assistant",
				content: [{ type: "toolCall", id: "call-1", name: "image", arguments: {} }],
				api: "openai-completions",
				provider: "paos-openai-compatible",
				model: "test-model",
				usage: {
					input: 0,
					output: 0,
					cacheRead: 0,
					cacheWrite: 0,
					totalTokens: 0,
					cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
				},
				stopReason: "toolUse",
				timestamp: 2,
			},
			{
				role: "toolResult",
				toolCallId: "call-1",
				toolName: "image",
				content: [
					{ type: "text", text: "loaded" },
					{ type: "image", data: "aGVsbG8=", mimeType: "image/png" },
				],
				isError: false,
				timestamp: 3,
			},
		],
	};
}

async function captureOpenAIChatRequest(
	config: ModelConfig,
	context: Context,
): Promise<{ payload: Record<string, unknown>; stopReason: string; hasToolCall: boolean }> {
	const previous = process.env.PAOS_TEST_MODEL_KEY;
	process.env.PAOS_TEST_MODEL_KEY = "test-key";
	try {
		const runtime = await createPaosModelRuntime(config);
		const captured: string[] = [];
		const body = `data: ${JSON.stringify({
			id: "chunk-1",
			object: "chat.completion.chunk",
			created: 1,
			model: "test-model",
			choices: [{ index: 0, delta: { content: "ok" }, finish_reason: "stop" }],
		})}\n\ndata: [DONE]\n\n`;
		const mockFetch = (async (_url: unknown, init?: RequestInit) => {
			captured.push(typeof init?.body === "string" ? init.body : "");
			return new Response(body, {
				status: 200,
				headers: { "content-type": "text/event-stream" },
			});
		}) as unknown as typeof fetch;
		const message = await runtime.runtime
			.streamSimple(runtime.model, context, { fetch: mockFetch })
			.result();
		assert.equal(captured.length, 1);
		return {
			payload: JSON.parse(captured[0]) as Record<string, unknown>,
			stopReason: message.stopReason,
			hasToolCall: message.content.some((block) => block.type === "toolCall"),
		};
	} finally {
		if (previous === undefined) delete process.env.PAOS_TEST_MODEL_KEY;
		else process.env.PAOS_TEST_MODEL_KEY = previous;
	}
}

test("model runtime applies the configured context window", async () => {
	const fake = await createPaosModelRuntime({
		provider: "fake",
		model: "fake",
		contextWindow: 4096,
	});
	assert.equal(fake.model.contextWindow, 4096);
	const openai = await createPaosModelRuntime({
		provider: "openai-compatible",
		model: "test-model",
		baseUrl: "http://model.test/v1",
		contextWindow: 1048576,
	});
	assert.equal(openai.model.contextWindow, 1048576);
	const defaults = await createPaosModelRuntime({ provider: "fake", model: "fake" });
	assert.equal(defaults.model.contextWindow, 128000);
});

test("openai-compatible provider preserves finish_reason=length with tool calls", async () => {
	const previous = process.env.PAOS_TEST_MODEL_KEY;
	process.env.PAOS_TEST_MODEL_KEY = "test-key";
	try {
		const runtime = await createPaosModelRuntime({
			provider: "openai-compatible",
			model: "test-model",
			baseUrl: "http://model.test/v1",
			apiKeyEnv: "PAOS_TEST_MODEL_KEY",
		});
		assert.deepEqual(runtime.model.input, ["text", "image"]);
		const events = [
			{
				id: "chunk-1",
				object: "chat.completion.chunk",
				created: 1,
				model: "test-model",
				choices: [
					{
						index: 0,
						delta: {
							role: "assistant",
							tool_calls: [
								{
									index: 0,
									id: "call-1",
									type: "function",
									function: { name: "forge_query_sim", arguments: '{"x":1}' },
								},
							],
						},
						finish_reason: null,
					},
				],
			},
			{
				id: "chunk-2",
				object: "chat.completion.chunk",
				created: 1,
				model: "test-model",
				choices: [{ index: 0, delta: {}, finish_reason: "length" }],
			},
		];
		const body = `${events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join("")}data: [DONE]\n\n`;
		const mockFetch = (async () =>
			new Response(body, {
				status: 200,
				headers: { "content-type": "text/event-stream" },
			})) as unknown as typeof fetch;
		const message = await runtime.runtime
			.streamSimple(runtime.model, { messages: [userMessage("hi")] }, { fetch: mockFetch })
			.result();
		assert.equal(message.stopReason, "length");
		assert.equal(message.content.some((block) => block.type === "toolCall"), true);
	} finally {
		if (previous === undefined) delete process.env.PAOS_TEST_MODEL_KEY;
		else process.env.PAOS_TEST_MODEL_KEY = previous;
	}
});

test("openai-compatible provider sends tool-result images as image_url", async () => {
	const { payload, stopReason } = await captureOpenAIChatRequest(
		{
			provider: "openai-compatible",
			model: "test-model",
			baseUrl: "http://model.test/v1",
			apiKeyEnv: "PAOS_TEST_MODEL_KEY",
			input: ["text", "image"],
		},
		imageToolContext(),
	);
	assert.equal(stopReason, "stop");
	const messages = payload.messages as Array<Record<string, unknown>>;
	const toolMessage = messages.find((message) => message.role === "tool");
	assert.equal(toolMessage?.content, "loaded");
	const attached = messages
		.filter((message) => message.role === "user" && Array.isArray(message.content))
		.flatMap((message) => message.content as Array<Record<string, unknown>>);
	const imagePart = attached.find((part) => part.type === "image_url") as
		| { image_url?: { url?: string } }
		| undefined;
	assert.equal(imagePart?.image_url?.url, "data:image/png;base64,aGVsbG8=");
});

test("openai-compatible provider downgrades tool-result images for text-only models", async () => {
	const { payload } = await captureOpenAIChatRequest(
		{
			provider: "openai-compatible",
			model: "test-model",
			baseUrl: "http://model.test/v1",
			apiKeyEnv: "PAOS_TEST_MODEL_KEY",
			input: ["text"],
		},
		imageToolContext(),
	);
	const messages = payload.messages as Array<Record<string, unknown>>;
	const toolMessage = messages.find((message) => message.role === "tool");
	assert.match(String(toolMessage?.content), /loaded/);
	assert.match(String(toolMessage?.content), /tool image omitted/);
	assert.equal(JSON.stringify(messages).includes("image_url"), false);
});
