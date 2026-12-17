/** Model adapter built on the vendored pi-ai Models/provider protocol. */

import {
	type Api,
	type ApiKeyAuth,
	type AssistantMessageEventStream,
	createModels,
	createProvider,
	envApiKeyAuth,
	fauxAssistantMessage,
	fauxProvider,
	fauxText,
	fauxToolCall,
	type FauxContentBlock,
	type JsonObject,
	type Model,
	type MutableModels,
	type SimpleStreamOptions,
	type StopReason,
	type TranscriptContext,
} from "../vendor/pi-ai/src/index.ts";
import {
	stream as openAICompletionsStream,
	streamSimple as openAICompletionsStreamSimple,
} from "../vendor/pi-ai/src/api/openai-completions.ts";
import type { FakeResponse, ModelConfig } from "./config.ts";

const ZERO_COST = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 };
const DEFAULT_MODEL_INPUT: Array<"text" | "image"> = ["text", "image"];

export type ModelStreamFn = (
	model: Model<Api>,
	context: TranscriptContext,
	options?: SimpleStreamOptions,
) => AssistantMessageEventStream | Promise<AssistantMessageEventStream>;

export interface ModelRuntime {
	model: Model<Api>;
	models: MutableModels;
	streamFn: ModelStreamFn;
}

export function createModelRuntime(config: ModelConfig): ModelRuntime {
	if (config.provider === "fake") {
		return createFakeRuntime(config);
	}
	if (config.provider === "openai-compatible") {
		return createOpenAICompatibleRuntime(config);
	}
	throw new Error(`unsupported model provider: ${config.provider}`);
}

function createOpenAICompatibleRuntime(config: ModelConfig): ModelRuntime {
	const baseUrl = config.baseUrl?.replace(/\/+$/, "");
	if (!baseUrl) {
		throw new Error("openai-compatible model requires baseUrl");
	}
	const providerId = "paos-openai-compatible";
	const model: Model<"openai-completions"> = {
		id: config.model,
		name: config.model,
		api: "openai-completions",
		provider: providerId,
		baseUrl,
		reasoning: false,
		input: config.input ?? DEFAULT_MODEL_INPUT,
		cost: ZERO_COST,
		contextWindow: config.contextWindow ?? 128000,
		maxTokens: config.maxTokens ?? 8192,
		...(config.temperature === undefined
			? {}
			: { samplingParams: { temperature: config.temperature } }),
	};
	const auth = config.apiKeyEnv
		? { apiKey: envApiKeyAuth("PAOS model API key", [config.apiKeyEnv]) }
		: { apiKey: keylessAuth() };
	const provider = createProvider({
		id: providerId,
		name: "PAOS OpenAI-compatible model",
		baseUrl,
		auth,
		models: [model],
		api: {
			stream: openAICompletionsStream,
			streamSimple: openAICompletionsStreamSimple,
		},
	});
	const models = createModels();
	models.setProvider(provider);
	return {
		model,
		models,
		streamFn: (requestModel, context, options) =>
			models.streamSimple(requestModel, context, options),
	};
}

function createFakeRuntime(config: ModelConfig): ModelRuntime {
	const faux = fauxProvider({
		provider: "fake",
		api: "fake",
		models: [
			{
				id: config.model || "fake",
				name: "Fake model",
				...(config.contextWindow === undefined
					? {}
					: { contextWindow: config.contextWindow }),
			},
		],
	});
	faux.setResponses((config.fakeResponses ?? []).map(toFauxResponse));
	const models = createModels();
	models.setProvider(faux.provider);
	const model = faux.getModel();
	if (!model) {
		throw new Error("fake model runtime has no model");
	}
	return {
		model,
		models,
		streamFn: (requestModel, context, options) =>
			models.streamSimple(requestModel, context, options),
	};
}

function toFauxResponse(response: FakeResponse) {
	if (response.stopReason === "error" || response.errorMessage) {
		return fauxAssistantMessage([], {
			stopReason: "error",
			errorMessage: response.errorMessage ?? "fake model error",
		});
	}
	const content: FauxContentBlock[] = [];
	if (response.text) content.push(fauxText(response.text));
	for (const call of response.toolCalls ?? []) {
		content.push(
			fauxToolCall(call.name, call.arguments as JsonObject, call.id ? { id: call.id } : {}),
		);
	}
	return fauxAssistantMessage(content, {
		stopReason:
			(response.stopReason as StopReason | undefined) ??
			(content.some((block) => block.type === "toolCall") ? "toolUse" : "stop"),
	});
}

function keylessAuth(): ApiKeyAuth {
	return {
		name: "Keyless endpoint",
		resolve: async () => ({ auth: {} }),
	};
}
