/** Build the agent ModelRuntime for one PAOS model configuration. */

import { existsSync } from "node:fs";
import { join } from "node:path";
import {
	fauxProvider,
	InMemoryCredentialStore,
	type Api,
	type ClientIdentity,
	type Model,
} from "@paos/agent-model/runtime/ai";
import { streamSimple as openAICompletionsStreamSimple } from "@paos/agent-model/runtime/ai/api/openai-completions";
import { ModelRuntime } from "@paos/agent-core/runtime/coding-agent";
import {
	fakeResponseToAssistantMessage,
	type ModelConfig,
} from "@paos/agent-model";
import { PAOS_USER_AGENT } from "./version.ts";

const ZERO_COST = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 };
const DEFAULT_MODEL_INPUT: Array<"text" | "image"> = ["text", "image"];
export const PAOS_AGENT_IDENTITY: ClientIdentity = {
	userAgent: { custom: PAOS_USER_AGENT },
	attribution: null,
};

export interface PaosModelRuntime {
	runtime: ModelRuntime;
	model: Model<Api>;
}

export async function createPaosModelRuntime(
	config: ModelConfig,
	options: { agentDir?: string } = {},
): Promise<PaosModelRuntime> {
	const authPath =
		options.agentDir && existsSync(join(options.agentDir, "auth.json"))
			? join(options.agentDir, "auth.json")
			: undefined;
	const modelsPath =
		options.agentDir && existsSync(join(options.agentDir, "models.json"))
			? join(options.agentDir, "models.json")
			: null;
	const runtime = await ModelRuntime.create({
		...(authPath === undefined
			? { credentials: new InMemoryCredentialStore() }
			: { authPath }),
		modelsPath,
		refreshOnCreate: false,
		allowModelNetwork: false,
	});

	const wrapStream = (
		original: ModelRuntime["streamSimple"],
	): ModelRuntime["streamSimple"] =>
		((model, context, options) =>
			original(model, context, {
				...options,
				identity: PAOS_AGENT_IDENTITY,
				cacheRetention: options?.cacheRetention ?? "short",
			})) as ModelRuntime["streamSimple"];
	const originalStreamSimple = runtime.streamSimple.bind(runtime) as ModelRuntime["streamSimple"];
	runtime.streamSimple = wrapStream(originalStreamSimple);

	if (config.provider === "fake") {
		return registerFakeProvider(runtime, config);
	}
	if (config.provider === "openai-compatible") {
		return registerOpenAICompatibleProvider(runtime, config, "paos-openai-compatible");
	}
	const builtin = runtime.getModel(config.provider, config.model);
	if (builtin) {
		return { runtime, model: builtin };
	}
	if (config.baseUrl) {
		return registerOpenAICompatibleProvider(runtime, config, config.provider);
	}
	throw new Error(`unsupported model provider: ${config.provider}`);
}

function registerOpenAICompatibleProvider(
	runtime: ModelRuntime,
	config: ModelConfig,
	providerId: string,
): PaosModelRuntime {
	const baseUrl = config.baseUrl?.replace(/\/+$/, "");
	if (!baseUrl) {
		throw new Error(`${config.provider} model requires baseUrl`);
	}
	const input = config.input ?? DEFAULT_MODEL_INPUT;
	runtime.registerProvider(providerId, {
		name:
			providerId === "paos-openai-compatible"
				? "PAOS OpenAI-compatible model"
				: providerId,
		baseUrl,
		api: "openai-completions",
		apiKey: config.apiKeyEnv ? `$${config.apiKeyEnv}` : "paos-keyless",
		streamSimple: openAICompletionsStreamSimple as never,
		models: [
			{
				id: config.model,
				name: config.model,
				api: "openai-completions",
				reasoning: config.reasoning ?? false,
				input,
				cost: ZERO_COST,
				contextWindow: config.contextWindow ?? 128000,
				maxTokens: config.maxTokens ?? 8192,
				...(config.temperature === undefined
					? {}
					: { samplingParams: { temperature: config.temperature } }),
			},
		],
	});
	const model = runtime.getModel(providerId, config.model);
	if (!model) {
		throw new Error(`failed to register model ${providerId}/${config.model}`);
	}
	return { runtime, model };
}

function registerFakeProvider(
	runtime: ModelRuntime,
	config: ModelConfig,
): PaosModelRuntime {
	const modelId = config.model || "fake";
	const faux = fauxProvider({
		provider: "fake",
		api: "fake",
		models: [
			{
				id: modelId,
				name: "Fake model",
				input: config.input ?? DEFAULT_MODEL_INPUT,
				...(config.contextWindow === undefined
					? {}
					: { contextWindow: config.contextWindow }),
			},
		],
	});
	faux.setResponses(
		(config.fakeResponses ?? []).map(fakeResponseToAssistantMessage),
	);
	runtime.registerProvider("fake", {
		name: "Fake model",
		baseUrl: "http://localhost:0",
		api: "fake",
		apiKey: "paos-fake",
		streamSimple: faux.provider.streamSimple,
		models: [
			{
				id: modelId,
				name: "Fake model",
				api: "fake",
				reasoning: false,
				input: config.input ?? DEFAULT_MODEL_INPUT,
				cost: ZERO_COST,
				contextWindow: config.contextWindow ?? 128000,
				maxTokens: config.maxTokens ?? 8192,
			},
		],
	});
	const model = runtime.getModel("fake", modelId);
	if (!model) {
		throw new Error("fake model runtime has no model");
	}
	return { runtime, model };
}
