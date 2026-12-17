import assert from "node:assert/strict";
import test from "node:test";
import { createModelRuntime } from "../src/runtime.ts";
import type { ModelConfig } from "../src/config.ts";
import type { Context } from "../vendor/pi-ai/src/index.ts";

function userMessage(text: string) {
	return { role: "user" as const, content: text, timestamp: 1 };
}

function imageToolContext(): Context {
	return {
		messages: [
			userMessage("look"),
			{
				role: "assistant",
				content: [
					{ type: "toolCall", id: "call-1", name: "image", arguments: {} },
				],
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
): Promise<Record<string, unknown>> {
	const previous = process.env.PAOS_TEST_MODEL_KEY;
	process.env.PAOS_TEST_MODEL_KEY = "test-key";
	try {
		const runtime = createModelRuntime(config);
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
		const message = await runtime.models
			.streamSimple(runtime.model, context, { fetch: mockFetch })
			.result();
		assert.equal(message.stopReason, "stop");
		assert.equal(captured.length, 1);
		return JSON.parse(captured[0]) as Record<string, unknown>;
	} finally {
		if (previous === undefined) delete process.env.PAOS_TEST_MODEL_KEY;
		else process.env.PAOS_TEST_MODEL_KEY = previous;
	}
}

test("fake model runtime comes from pi-ai's faux provider", async () => {
	const config: ModelConfig = {
		provider: "fake",
		model: "fake",
		fakeResponses: [{ text: "hello" }],
	};
	const runtime = createModelRuntime(config);
	const message = await runtime.models
		.streamSimple(runtime.model, { messages: [userMessage("hi")] })
		.result();
	assert.deepEqual(message.content, [{ type: "text", text: "hello" }]);
	assert.equal(message.stopReason, "stop");
});

test("model runtime applies the configured context window", () => {
	const fake = createModelRuntime({
		provider: "fake",
		model: "fake",
		contextWindow: 4096,
	});
	assert.equal(fake.model.contextWindow, 4096);
	const openai = createModelRuntime({
		provider: "openai-compatible",
		model: "test-model",
		baseUrl: "http://model.test/v1",
		contextWindow: 1048576,
	});
	assert.equal(openai.model.contextWindow, 1048576);
	assert.equal(
		createModelRuntime({ provider: "fake", model: "fake" }).model.contextWindow,
		128000,
	);
});

test("openai-compatible provider preserves finish_reason=length with tool calls", async () => {
	const previous = process.env.PAOS_TEST_MODEL_KEY;
	process.env.PAOS_TEST_MODEL_KEY = "test-key";
	try {
		const runtime = createModelRuntime({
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
									function: {
										name: "forge_query_sim",
										arguments: '{"x":1}',
									},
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
				choices: [
					{
						index: 0,
						delta: {},
						finish_reason: "length",
					},
				],
			},
		];
		const body = `${events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join("")}data: [DONE]\n\n`;
		const mockFetch = (async () =>
			new Response(body, {
				status: 200,
				headers: { "content-type": "text/event-stream" },
			})) as unknown as typeof fetch;
		const message = await runtime.models
			.streamSimple(
				runtime.model,
				{ messages: [userMessage("hi")] },
				{ fetch: mockFetch },
			)
			.result();
		assert.equal(message.stopReason, "length");
		assert.equal(
			message.content.some((block) => block.type === "toolCall"),
			true,
		);
	} finally {
		if (previous === undefined) delete process.env.PAOS_TEST_MODEL_KEY;
		else process.env.PAOS_TEST_MODEL_KEY = previous;
	}
});

test("openai-compatible provider sends tool-result images as image_url", async () => {
	const payload = await captureOpenAIChatRequest(
		{
			provider: "openai-compatible",
			model: "test-model",
			baseUrl: "http://model.test/v1",
			apiKeyEnv: "PAOS_TEST_MODEL_KEY",
			input: ["text", "image"],
		},
		imageToolContext(),
	);
	const messages = payload.messages as Array<Record<string, unknown>>;
	const toolMessage = messages.find((message) => message.role === "tool");
	assert.equal(toolMessage?.content, "loaded");
	const attached = messages
		.filter((message) => message.role === "user" && Array.isArray(message.content))
		.flatMap((message) => message.content as Array<Record<string, any>>);
	const imagePart = attached.find((part) => part.type === "image_url");
	assert.equal(imagePart?.image_url?.url, "data:image/png;base64,aGVsbG8=");
});

test("openai-compatible provider downgrades tool-result images for text-only models", async () => {
	const payload = await captureOpenAIChatRequest(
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
