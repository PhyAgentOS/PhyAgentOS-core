/** Host/Core wire adapter around the imported pi Agent loop. */

import {
	Agent,
	type AgentEvent,
	type AgentMessage,
	type AgentTool,
} from "../vendor/pi-agent-core/src/index.ts";
import type {
	Api,
	AssistantMessage as PiAssistantMessage,
	ImageContent,
	JsonObject,
	JsonValue,
	Message,
	Model,
	TextContent,
	ToolResultMessage,
	Usage,
	UserMessage,
} from "@paos/agent-model";
import { createModelRuntime, type ModelRuntime } from "@paos/agent-model";
import {
	compactHistory,
	estimateContextTokens,
	resolveCompactionSettings,
	shouldCompact,
	toLlmMessages,
	type CoreMessage,
} from "./compaction.ts";
import type {
	AssistantMessage,
	ContentBlock,
	HistoryMessage,
	IncomingMessage,
	ModelConfig,
	OpenMessage,
	OutgoingMessage,
	ToolDeclaration,
	ToolResultWireMessage,
} from "./protocol.ts";

const EMPTY_USAGE: Usage = {
	input: 0,
	output: 0,
	cacheRead: 0,
	cacheWrite: 0,
	totalTokens: 0,
	cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
};

export interface CoreOptions {
	send: (message: OutgoingMessage) => Promise<void> | void;
	modelRuntimeFactory?: (config: ModelConfig) => ModelRuntime;
}

export interface AgentCore {
	handle(message: IncomingMessage): Promise<void>;
	close(): Promise<void>;
}

interface PendingToolResult {
	resolve: (message: ToolResultWireMessage) => void;
	reject: (error: Error) => void;
}

interface ActiveRun {
	runId: string;
	pending: Map<string, PendingToolResult>;
}

export function createAgentCore(options: CoreOptions): AgentCore {
	let opened: OpenMessage | null = null;
	let runtime: ModelRuntime | null = null;
	let agent: Agent | null = null;
	let unsubscribe: (() => void) | null = null;
	let active: ActiveRun | null = null;
	let systemContext = "";
	const modelRuntimeFactory = options.modelRuntimeFactory ?? createModelRuntime;

	const send = async (message: OutgoingMessage): Promise<void> => {
		await options.send(message);
	};

	const handle = async (message: IncomingMessage): Promise<void> => {
		switch (message.type) {
			case "open": {
				abortActive();
				agent?.abort();
				unsubscribe?.();
				agent = null;
				runtime = null;
				opened = null;
				systemContext = message.system_context ?? "";
				let nextRuntime: ModelRuntime;
				try {
					nextRuntime = modelRuntimeFactory(message.model);
				} catch (error) {
					await send({ type: "error", message: errorText(error) });
					return;
				}
				const nextAgent = new Agent({
					initialState: {
						systemPrompt: message.system_prompt,
						messages: message.history.map((entry) =>
							toAgentMessage(entry, nextRuntime.model),
						) as AgentMessage[],
						model: nextRuntime.model,
						tools: message.tools.map((tool) => createHostTool(tool)),
					},
					streamFn: nextRuntime.streamFn,
					toolExecution: "sequential",
					convertToLlm: (messages) => toLlmMessages(messages as CoreMessage[]),
					transformContext: async (messages) =>
						injectSystemContext(messages, systemContext),
					prepareRequest: async (request, signal) => {
						const settings = resolveCompactionSettings(message.model);
						const projected = injectSystemContext(
							request.context.messages,
							systemContext,
						);
						const contextTokens = estimateContextTokens(projected as CoreMessage[]).tokens;
						if (!shouldCompact(contextTokens, nextRuntime.model.contextWindow, settings)) {
							return;
						}
						const compacted = await compactHistory(
							request.context.messages as CoreMessage[],
							nextRuntime,
							settings,
							signal,
						);
						if (compacted === undefined) return;
						nextAgent.state.messages = compacted as AgentMessage[];
						const run = active;
						if (run) {
							await safeSend({
								type: "history_compacted",
								run_id: run.runId,
								messages: toWireHistory(compacted),
							});
						}
						return {
							context: {
								...request.context,
								messages: compacted as AgentMessage[],
							},
						};
					},
					prepareNextTurnWithContext: async (turn) => ({
						context: {
							...turn.context,
							tools: nextAgent.state.tools.slice(),
						},
					}),
				});
				unsubscribe = nextAgent.subscribe(async (event) => {
					await handleAgentEvent(event);
				});
				runtime = nextRuntime;
				agent = nextAgent;
				opened = message;
				await send({
					type: "opened",
					conversation_id: message.conversation_id,
				});
				return;
			}
			case "prompt": {
				if (!opened || !agent) {
					await send({ type: "error", message: "prompt arrived before open" });
					return;
				}
				if (active) {
					await send({
						type: "error",
						message: `run ${message.run_id} rejected: another run is active`,
					});
					return;
				}
				const run: ActiveRun = { runId: message.run_id, pending: new Map() };
				active = run;
				void runPrompt(run, message.message, agent).catch(async (error) => {
					if (active === run) {
						await safeSend({
							type: "run_settled",
							run_id: run.runId,
							status: "failed",
							error: errorText(error),
						});
						active = null;
					}
				});
				return;
			}
			case "refresh": {
				if (!opened || !agent) {
					await send({ type: "error", message: "refresh arrived before open" });
					return;
				}
				systemContext = message.system_context ?? "";
				agent.state.tools = message.tools.map((tool) =>
					createHostTool(tool),
				);
				return;
			}
			case "tool_result": {
				if (!active || active.runId !== message.run_id) {
					await send({
						type: "error",
						message: `tool_result for inactive run ${message.run_id}`,
					});
					return;
				}
				const pending = active.pending.get(message.tool_call_id);
				if (!pending) {
					await send({
						type: "error",
						message: `tool_result for unknown tool call ${message.tool_call_id}`,
					});
					return;
				}
				active.pending.delete(message.tool_call_id);
				pending.resolve(message);
				return;
			}
			case "abort": {
				if (!active || active.runId !== message.run_id) return;
				agent?.abort();
				return;
			}
			case "close": {
				abortActive();
				agent?.abort();
				unsubscribe?.();
				agent = null;
				runtime = null;
				opened = null;
				return;
			}
		}
	};

	const runPrompt = async (
		run: ActiveRun,
		prompt: HistoryMessage,
		currentAgent: Agent,
	): Promise<void> => {
		const user = prompt.role === "user" ? toAgentMessage(prompt, currentAgent.state.model) : null;
		if (!user || user.role !== "user") throw new Error("prompt must be a user message");
		try {
			await currentAgent.prompt(user);
			if (active !== run) return;
			const lastAssistant = lastAssistantMessage(currentAgent.state.messages);
			const error = currentAgent.state.errorMessage;
			const status =
				lastAssistant?.stopReason === "aborted" || currentAgent.signal?.aborted
					? "aborted"
					: error
						? "failed"
						: "completed";
			await safeSend({
				type: "run_settled",
				run_id: run.runId,
				status,
				...(error === undefined ? {} : { error }),
			});
		} catch (error) {
			if (active === run) {
				await safeSend({
					type: "run_settled",
					run_id: run.runId,
					status: "failed",
					error: errorText(error),
				});
			}
		} finally {
			if (active === run) {
				for (const pending of run.pending.values()) {
					pending.reject(new Error("run settled"));
				}
				run.pending.clear();
				active = null;
			}
		}
	};

	const handleAgentEvent = async (event: AgentEvent): Promise<void> => {
		if (!active) return;
		if (event.type === "message_update") {
			const update = event.assistantMessageEvent;
			if (update.type === "text_delta") {
				await safeSend({
					type: "text_delta",
					run_id: active.runId,
					delta: update.delta,
				});
			}
			return;
		}
		if (event.type !== "message_end" || event.message.role !== "assistant") {
			return;
		}
		if (event.message.stopReason === "error" || event.message.stopReason === "aborted") {
			return;
		}
		await safeSend({
			type: "message",
			run_id: active.runId,
			message: toWireAssistant(event.message),
		});
	};

	const createHostTool = (declaration: ToolDeclaration): AgentTool => {
		return {
			name: declaration.name,
			label: declaration.name,
			description: declaration.description,
			parameters: declaration.parameters,
			execute: async (toolCallId, params, signal) => {
				const run = active;
				if (!run) throw new Error("tool call outside an active run");
				const resultPromise = waitForToolResult(
					run,
					toolCallId,
					signal,
				);
				await safeSend({
					type: "tool_call",
					run_id: run.runId,
					tool_call_id: toolCallId,
					name: declaration.name,
					arguments: params as Record<string, unknown>,
				});
				const result = await resultPromise;
				return {
					content: result.content,
					details: (result.details ?? {}) as JsonValue,
					isError: result.is_error,
				};
			},
		};
	};

	const waitForToolResult = (
		run: ActiveRun,
		toolCallId: string,
		signal: AbortSignal | undefined,
	): Promise<ToolResultWireMessage> => {
		return new Promise((resolve, reject) => {
			const onAbort = () => {
				run.pending.delete(toolCallId);
				reject(new Error("run aborted while waiting for the tool result"));
			};
			if (signal?.aborted) {
				reject(new Error("run aborted before the tool call"));
				return;
			}
			signal?.addEventListener("abort", onAbort, { once: true });
			run.pending.set(toolCallId, {
				resolve: (message) => {
					signal?.removeEventListener("abort", onAbort);
					resolve(message);
				},
				reject: (error) => {
					signal?.removeEventListener("abort", onAbort);
					reject(error);
				},
			});
		});
	};

	const abortActive = (): void => {
		const run = active;
		active = null;
		if (!run) return;
		for (const pending of run.pending.values()) {
			pending.reject(new Error("run aborted"));
		}
		run.pending.clear();
	};

	const safeSend = async (message: OutgoingMessage): Promise<void> => {
		try {
			await options.send(message);
		} catch {
			// A closed Host pipe ends the run; there is no one left to notify.
		}
	};

	return {
		handle,
		async close() {
			abortActive();
			agent?.abort();
			unsubscribe?.();
			agent = null;
			runtime = null;
			opened = null;
		},
	};
}

function toAgentMessage(message: HistoryMessage, model: Model<Api>): CoreMessage {
	if (message.role === "user") {
		const user: UserMessage = {
			role: "user",
			content: message.content,
			timestamp: message.timestamp,
		};
		return user;
	}
	if (message.role === "compactionSummary") {
		return {
			role: "compactionSummary",
			summary: message.summary,
			tokensBefore: message.tokensBefore,
			timestamp: message.timestamp,
		};
	}
	if (message.role === "toolResult") {
		const result: ToolResultMessage = {
			role: "toolResult",
			toolCallId: message.toolCallId,
			toolName: message.toolName,
			content: message.content,
			isError: message.isError,
			timestamp: message.timestamp,
			...(message.details === undefined
				? {}
				: { details: message.details as JsonValue }),
		};
		return result;
	}
	const assistant: PiAssistantMessage = {
		role: "assistant",
		content: message.content.map((block) =>
			block.type === "text"
				? { type: "text" as const, text: block.text }
				: {
						type: "toolCall" as const,
						id: block.id,
						name: block.name,
						arguments: block.arguments as JsonObject,
					},
		),
		api: message.api ?? model.api,
		provider: message.provider ?? model.provider,
		model: message.model ?? model.id,
		usage: (message.usage as Usage | undefined) ?? EMPTY_USAGE,
		stopReason: message.stopReason as PiAssistantMessage["stopReason"],
		timestamp: message.timestamp,
		...(message.errorMessage === undefined ? {} : { errorMessage: message.errorMessage }),
	};
	return assistant;
}

function toWireAssistant(message: PiAssistantMessage): AssistantMessage {
	const content = message.content
		.filter((block) => block.type === "text" || block.type === "toolCall")
		.map((block) =>
			block.type === "text"
				? { type: "text" as const, text: block.text }
				: {
						type: "toolCall" as const,
						id: block.id,
						name: block.name,
						arguments: block.arguments,
					},
		);
	return {
		role: "assistant",
		content,
		stopReason: message.stopReason,
		timestamp: message.timestamp,
		api: message.api,
		provider: message.provider,
		model: message.model,
		usage: message.usage,
		...(message.errorMessage === undefined ? {} : { errorMessage: message.errorMessage }),
	};
}

function toWireContent(
	content: string | Array<TextContent | ImageContent>,
): ContentBlock[] {
	const blocks =
		typeof content === "string"
			? [{ type: "text" as const, text: content }]
			: content;
	return blocks.map((block) =>
		block.type === "text"
			? { type: "text", text: block.text }
			: { type: "image", data: block.data, mimeType: block.mimeType },
	);
}

function toWireHistory(messages: CoreMessage[]): HistoryMessage[] {
	const history: HistoryMessage[] = [];
	for (const message of messages) {
		if (message.role === "system") continue;
		if (message.role === "compactionSummary") {
			history.push({
				role: "compactionSummary",
				summary: message.summary,
				tokensBefore: message.tokensBefore,
				timestamp: message.timestamp,
			});
		} else if (message.role === "user") {
			history.push({
				role: "user",
				content: toWireContent(message.content),
				timestamp: message.timestamp,
			});
		} else if (message.role === "assistant") {
			history.push(toWireAssistant(message));
		} else {
			history.push({
				role: "toolResult",
				toolCallId: message.toolCallId,
				toolName: message.toolName,
				content: toWireContent(message.content),
				isError: message.isError,
				timestamp: message.timestamp,
				...(message.details === undefined ? {} : { details: message.details }),
			});
		}
	}
	return history;
}

function lastAssistantMessage(messages: CoreMessage[]): PiAssistantMessage | undefined {
	for (let index = messages.length - 1; index >= 0; index--) {
		const message = messages[index];
		if (message?.role === "assistant") return message as PiAssistantMessage;
	}
	return undefined;
}

function errorText(error: unknown): string {
	return error instanceof Error ? error.message : String(error);
}

const PAOS_CONTEXT_SECTION = "paos_forge_skill_context";

/**
 * Inject the latest Host-owned Forge/Skill context into the request projection.
 * It is request-time only: it never enters the saved transcript or tool history.
 */
function injectSystemContext(
	messages: AgentMessage[],
	context: string,
): AgentMessage[] {
	if (context.trim().length === 0) return messages;
	const update: AgentMessage = {
		role: "system",
		content: "",
		sections: { [PAOS_CONTEXT_SECTION]: context },
		timestamp: 0,
	};
	const firstNonSystem = messages.findIndex((message) => message.role !== "system");
	const index = firstNonSystem === -1 ? messages.length : firstNonSystem;
	return [...messages.slice(0, index), update, ...messages.slice(index)];
}
