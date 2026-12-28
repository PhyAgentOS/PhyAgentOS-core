/** Host/Core wire adapter around the PAOS agent session runtime. */

import { legacyToolDefinitions, localToolTarget } from "./legacy_tools.ts";
import { randomUUID } from "node:crypto";
import {
	existsSync,
	mkdirSync,
	readFileSync,
	readdirSync,
	writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { basename, join } from "node:path";
import { isDeepStrictEqual } from "node:util";
import type { AgentMessage, ThinkingLevel } from "@paos/agent-core/runtime/agent";
import {
	type Api,
	type AssistantMessage as RuntimeAssistantMessage,
	type ImageContent,
	type JsonObject,
	type JsonValue,
	type Message as RuntimeMessage,
	type Model,
	type TextContent,
	type ToolResultMessage,
	type Usage,
	type UserMessage as RuntimeUserMessage,
} from "@paos/agent-model/runtime/ai";
import {
	COMPACTION_SUMMARY_PREFIX,
	COMPACTION_SUMMARY_SUFFIX,
	createAgentSession,
	createCodemodeExtension,
	createMcpExtension,
	createToolSearchExtension,
	createBashToolDefinition,
	createEditToolDefinition,
	createFindToolDefinition,
	createGrepToolDefinition,
	createLsToolDefinition,
	createReadToolDefinition,
	createWriteToolDefinition,
	DefaultResourceLoader,
	loadMcpConfig,
	SessionManager,
	SettingsManager,
	type AgentSession,
	type AgentSessionEvent,
} from "@paos/agent-core/runtime/coding-agent";
import type { ModelConfig } from "@paos/agent-model";
import {
	replaceSessionCustomTools,
	wrapSessionContextTransform,
} from "./session_adapter.ts";
import {
	createPaosModelRuntime,
	type PaosModelRuntime,
	} from "./model_runtime.ts";
import {
	DEFAULT_SESSION_EXPORT_MAX_BYTES,
	DEFAULT_SESSION_EXPORT_MAX_ENTRIES,
	MAX_SESSION_EXPORT_MAX_BYTES,
	MAX_SESSION_EXPORT_MAX_ENTRIES,
	type AssistantContent,
	type AssistantDisplayToolCall,
	type ContentBlock,
	type HistoryMessage,
	type IncomingMessage,
	type MigrationMarker,
	type OpenMessage,
	type OutgoingMessage,
	type SessionExportRequestMessage,
	type ToolDeclaration,
	type ToolResultWireMessage,
	type LocalToolAuthorizationMessage,
	type UserMessage,
} from "./protocol.ts";

const EMPTY_USAGE: Usage = {
	input: 0,
	output: 0,
	cacheRead: 0,
	cacheWrite: 0,
	totalTokens: 0,
	cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
};

const BUILTIN_CODING_TOOL_NAMES = [
	"codemode",
	"read",
	"bash",
	"edit",
	"write",
	"grep",
	"find",
	"ls",
];
const HOST_TOOL_CALL_PREFIX = "paos_local:";

export interface CoreOptions {
	send: (message: OutgoingMessage) => Promise<void> | void;
	/** Test hook: replace the default PAOS model runtime. */
	modelRuntimeFactory?: (
		config: ModelConfig,
		context?: { agentDir: string },
	) => Promise<PaosModelRuntime>;
}

export interface AgentCore {
	handle(message: IncomingMessage): Promise<void>;
	close(): Promise<void>;
}

interface PendingToolResult {
	resolve: (message: ToolResultWireMessage) => void;
	reject: (error: Error) => void;
}

interface PendingLocalToolAuthorization {
	resolve: (message: LocalToolAuthorizationMessage) => void;
	reject: (error: Error) => void;
}

interface ActiveRun {
	runId: string;
	// Only prompt runs take corrections. A null entry reserves an input ID.
	inputs?: Map<string, RuntimeUserMessage | null>;
	modelInFlight?: boolean;
	hasTaskResult?: boolean;
	progressChecked?: boolean;
	pending: Map<string, PendingToolResult>;
	localToolAuthorizations: Map<string, PendingLocalToolAuthorization>;
	readOnlyLocalToolCalls: Set<string>;
	lastAssistant?: RuntimeAssistantMessage;
	aborted: boolean;
	compacted: boolean;
}

interface SessionContext {
	session: AgentSession;
	sessionManager: SessionManager;
	conversationId: string;
	codingTools: boolean;
	declarations: ToolDeclaration[];
	cwd: string;
	sessionSource: "existing" | "created" | "migrated";
	migration?: MigrationMarker;
}

const SESSION_BINDING_CUSTOM_TYPE = "paos_session_binding";
const CORE_SESSION_ID_PREFIX = "core_";

export function createAgentCore(options: CoreOptions): AgentCore {
	let opened = false;
	let context: SessionContext | null = null;
	let unsubscribe: (() => void) | null = null;
	let active: ActiveRun | null = null;
	let systemContext = "";
	const modelRuntimeFactory =
		options.modelRuntimeFactory ??
		((config: ModelConfig, runtimeContext?: { agentDir: string }) =>
			createPaosModelRuntime(config, runtimeContext));

	const outbox: OutgoingMessage[] = [];
	let draining = false;
	const drainOutbox = async (): Promise<void> => {
		if (draining) return;
		draining = true;
		try {
			while (outbox.length > 0) {
				const next = outbox[0]!;
				try {
					await options.send(next);
				} catch {
					// A closed Host pipe ends the run; there is no one left to notify.
					outbox.length = 0;
					return;
				}
				outbox.shift();
			}
		} finally {
			draining = false;
			if (outbox.length > 0) void drainOutbox();
		}
	};
	const send = (message: OutgoingMessage): void => {
		outbox.push(message);
		void drainOutbox();
	};

	const disposeSession = (): void => {
		unsubscribe?.();
		unsubscribe = null;
		const current = context?.session;
		context = null;
		try {
			current?.dispose();
		} catch {
			// Disposal is best effort on shutdown and tool refresh.
		}
	};

	const discardInputs = (run: ActiveRun, session: AgentSession): void => {
		if (!run.inputs?.size) return;
		const pending = new Set<RuntimeUserMessage>();
		for (const item of run.inputs.values()) {
			if (item && session.agent.isProvisionalSteering(item)) pending.add(item);
		}
		if (pending.size) session.discardSteering(pending);
	};

	// The session identifies delivered inputs. Context hooks may clone or filter
	// them, so check the outgoing messages in order before confirming delivery.
	const reconcileSteering = (
		run: ActiveRun, session: AgentSession, messages: AgentMessage[], signal?: AbortSignal,
	): boolean => {
		if (!run.inputs?.size) return false;
		signal?.throwIfAborted();
		const history = session.messages;
		const lastAssistant = history.findLastIndex((m) => m.role === "assistant");
		let next = 0;
		let steered = false;
		for (const [id, item] of run.inputs) {
			if (!item) continue;
			const pending = session.agent.isProvisionalSteering(item);
			const index = history.indexOf(item);
			if (index < 0 && pending) continue; // still queued
			const receipt = { type: "input_status" as const, run_id: run.runId, input_id: id };
			const match = messages.findIndex((m, i) =>
				i >= next && m.role === "user" && m.timestamp === item.timestamp && isDeepStrictEqual(m, item));
			if (index < 0 || match < 0) {
				if (pending) session.discardSteering(new Set([item]));
				run.inputs.set(id, null);
				send({ ...receipt, status: pending ? "rejected" : "invalidated" });
				continue;
			}
			// Include the cue on retries until an assistant reply follows the update.
			next = match + 1;
			steered ||= index > lastAssistant;
			if (!pending) continue;
			const message = toExportMessage(item);
			if (message?.role !== "user") throw new Error("Invalid steering input");
			session.commitSteering(item);
			send({ ...receipt, status: "applied", message });
		}
		return steered;
	};

	const handle = async (message: IncomingMessage): Promise<void> => {
		switch (message.type) {
			case "open": {
				abortActive();
				disposeSession();
				opened = false;
				systemContext = message.system_context ?? "";
				try {
					context = await openSession(message);
					opened = true;
				} catch (error) {
					send({ type: "error", message: errorText(error) });
					return;
				}
				send({
					type: "opened",
					conversation_id: message.conversation_id,
					core_session_id: context.sessionManager.getSessionId(),
					session_source: context.sessionSource,
					...(context.migration === undefined
						? {}
						: { migration: context.migration }),
				});
				return;
			}
			case "prompt": {
				if (!opened || !context) {
					send({ type: "error", message: "prompt arrived before open" });
					return;
				}
				if (active) {
					send({
						type: "error",
						message: `run ${message.run_id} rejected: another run is active`,
					});
					return;
				}
				const run = startRun(message.run_id);
				void runPrompt(run, message.message);
				return;
			}
			case "steer":
			case "follow_up": {
				const inputId = message.type === "steer" ? message.input_id : undefined;
				const run = active;
				// The Host settles unconfirmed IDs at run_settled. A later event
				// would be consumed by the next operation on the same stream.
				if (!opened || !context) {
					if (!inputId) send({ type: "error", message: `${message.type} arrived before open` });
					return;
				}
				if (!run || run.runId !== message.run_id) {
					if (!inputId) send({ type: "error", message: `${message.type} for inactive run ${message.run_id}` });
					return;
				}
				try {
					const { text, images } = userPromptInput(message.message);
					const attachments = images.length ? images : undefined;
					if (message.type === "follow_up") {
						await context.session.followUp(text, attachments);
					} else if (!inputId) {
						await context.session.steer(text, attachments);
					} else {
						const inputs = run.inputs;
						if (!inputs || run.aborted || inputs.has(inputId)) return;
						inputs.set(inputId, null);
						const result = await context.session.steer(text, attachments, {
							onBatchInput: (item) => {
								if (run !== active || run.aborted) throw new Error("Run ended during input");
								inputs.set(inputId, item);
							},
						});
						if (active !== run || run.aborted) return;
						if (result === "handled") {
							send({ type: "input_status", run_id: run.runId, input_id: inputId, status: "handled" });
						} else if (run.modelInFlight) {
							// Stop only this response. The session resumes with the queued input.
							context.session.agent.abort();
						}
					}
				} catch (error) {
					if (!inputId) send({ type: "error", message: errorText(error) });
					else if (active === run && !run.aborted) {
						send({ type: "input_status", run_id: run.runId, input_id: inputId, status: "rejected" });
					}
				}
				return;
			}
			case "compact": {
				if (!opened || !context) {
					send({ type: "error", message: "compact arrived before open" });
					return;
				}
				if (active) {
					send({
						type: "error",
						message: `run ${message.run_id} rejected: another run is active`,
					});
					return;
				}
				const run = startRun(message.run_id);
				void compactRun(run, message.custom_instructions);
				return;
			}
			case "session_export": {
				if (!opened || !context) {
					send({ type: "error", message: "session_export arrived before open" });
					return;
				}
				try {
					if (message.conversation_id !== context.conversationId) {
						throw new Error(
							`Core session identity mismatch: open conversation is ` +
								`${context.conversationId}, not ${message.conversation_id}`,
						);
					}
					verifyManagerIdentity(
						context.sessionManager,
						message.core_session_id,
						message.conversation_id,
					);
					const page = buildSessionExportPage(
						context.sessionManager,
						message,
					);
					send({
						type: "session_export_result",
						request_id: message.request_id,
						conversation_id: message.conversation_id,
						core_session_id: message.core_session_id,
						messages: page.messages,
						next_cursor: page.nextCursor,
					});
				} catch (error) {
					send({
						type: "error",
						message: errorText(error),
					});
				}
				return;
			}
			case "refresh": {
				if (!opened || !context) {
					send({ type: "error", message: "refresh arrived before open" });
					return;
				}
				systemContext = message.system_context ?? "";
				if (sameDeclarations(context.declarations, message.tools)) return;
				try {
					refreshHostTools(context, message.tools);
				} catch (error) {
					send({ type: "error", message: errorText(error) });
				}
				return;
			}
			case "tool_result": {
				// A Host tool can finish after its run became inactive. Dropping the
				// stale completion is harmless; reporting an error would make the
				// Host drop the Core and fail the next run.
				if (!active || active.runId !== message.run_id) return;
				const pending = active.pending.get(message.tool_call_id);
				if (!pending) {
					send({
						type: "error",
						message: `tool_result for unknown tool call ${message.tool_call_id}`,
					});
					return;
				}
				active.pending.delete(message.tool_call_id);
				const { details } = message;
				active.hasTaskResult ||= isRecordValue(details) &&
					(typeof details.task_id === "string" || details.semantics === "action");
				pending.resolve(message);
				return;
			}
			case "local_tool_authorization": {
				// An authorization for an inactive or different run is stale.
				if (!active || active.runId !== message.run_id) return;
				const pending = active.localToolAuthorizations.get(message.tool_call_id);
				if (pending) {
					active.localToolAuthorizations.delete(message.tool_call_id);
					pending.resolve(message);
					return;
				}
				// Read-only local calls are acknowledged without an authorization waiter.
				if (active.readOnlyLocalToolCalls.has(message.tool_call_id)) return;
				send({ type: "error", message: `authorization for unknown local tool call ${message.tool_call_id}` });
				return;
			}
			case "abort": {
				if (!active || active.runId !== message.run_id) return;
				active.aborted = true;
				if (context) void context.session.abort();
				return;
			}
			case "close": {
				abortActive();
				disposeSession();
				opened = false;
				return;
			}
		}
	};

	const startRun = (runId: string): ActiveRun => {
		const run: ActiveRun = {
			runId,
			pending: new Map(),
			localToolAuthorizations: new Map(),
			readOnlyLocalToolCalls: new Set(),
			aborted: false,
			compacted: false,
		};
		active = run;
		return run;
	};

	const openSession = async (message: OpenMessage): Promise<SessionContext> => {
		const persistent = typeof message.agent_dir === "string" && message.agent_dir.length > 0;
		const agentDir = persistent
			? message.agent_dir!
			: join(tmpdir(), "paos-agent-core");
		const cwd = message.cwd ?? agentDir;
		if (persistent) {
			mkdirSync(agentDir, { recursive: true });
			mkdirSync(cwd, { recursive: true });
		}
		const modelRuntime = await modelRuntimeFactory(message.model, { agentDir });
		const settingsManager = SettingsManager.inMemory(
			{
				compaction: {
					enabled: true,
					reserveTokens: message.model.reserveTokens ?? 16384,
					keepRecentTokens: message.model.keepRecentTokens ?? 20000,
				},
				retry: { enabled: true },
				enableProviderAttribution: false,
				enableAnalytics: false,
			},
			{ projectTrusted: false },
		);
		let resolved: ResolvedCoreSession;
		if (persistent) {
			const sessionDir = join(agentDir, "sessions");
			mkdirSync(sessionDir, { recursive: true });
			resolved = resolvePersistentSession(
				message,
				sessionDir,
				cwd,
				modelRuntime.model,
			);
		} else {
			if (message.core_session_id !== undefined) {
				throw new Error(
					"a bound Core session requires a persistent agent_dir; refusing to start an empty in-memory session",
				);
			}
			resolved = createInMemorySession(message, cwd, modelRuntime.model);
		}
		const resourceLoader = new DefaultResourceLoader({
			cwd,
			agentDir,
			settingsManager,
			systemPrompt: message.system_prompt,
			noContextFiles: true,
			noThemes: true,
			extensionFactories: [
				createCodemodeExtension(),
				createToolSearchExtension(),
				createMcpExtension({
					loadConfig: (extensionContext) =>
						loadMcpConfig({
							agentDir,
							cwd: extensionContext.cwd,
							projectTrusted: extensionContext.isProjectTrusted(),
						}),
				}),
			],
		});
		await resourceLoader.reload();
		return createSessionContext({
			cwd,
			agentDir,
			conversationId: message.conversation_id,
			codingTools: message.coding_tools === true,
			runtime: modelRuntime,
			settingsManager,
			resourceLoader,
			sessionManager: resolved.manager,
			sessionSource: resolved.source,
			migration: resolved.migration,
			thinkingLevel: message.model.thinkingLevel as ThinkingLevel | undefined,
			declarations: message.tools,
		});
	};

	const createSessionContext = async (input: {
		cwd: string;
		agentDir: string;
		conversationId: string;
		codingTools: boolean;
		runtime: PaosModelRuntime;
		settingsManager: SettingsManager;
		resourceLoader: DefaultResourceLoader;
		sessionManager: SessionManager;
		sessionSource: "existing" | "created" | "migrated";
		migration?: MigrationMarker;
		thinkingLevel: ThinkingLevel | undefined;
		declarations: ToolDeclaration[];
	}): Promise<SessionContext> => {
		const hostTools = createHostTools(input.declarations);
		const customTools = input.codingTools
			? ([...hostTools, ...createHostManagedCodingTools(input.cwd)] as never)
			: hostTools;
		const created = await createAgentSession({
			cwd: input.cwd,
			agentDir: input.agentDir,
			model: input.runtime.model,
			modelRuntime: input.runtime.runtime,
			settingsManager: input.settingsManager,
			sessionManager: input.sessionManager,
			resourceLoader: input.resourceLoader,
			customTools,
			thinkingLevel: input.thinkingLevel ?? "medium",
		});
		const nextSession = created.session;
		const builtinNames = new Set([...BUILTIN_CODING_TOOL_NAMES, "powershell"]);
		const initialActive = nextSession.getActiveToolNames().filter((name) => !builtinNames.has(name));
		nextSession.setActiveToolsByName([
			...new Set([
				...(input.codingTools ? BUILTIN_CODING_TOOL_NAMES : []),
				...initialActive,
				...customTools.map((tool) => tool.name),
			]),
		]);
		// A progress report may be plain text with no tool call, which normally
		// ends the loop. Allow one more decision on an observed live action,
		// without inventing a user message or authorizing a new start.
		const finishTurn = nextSession.agent.finishTurn;
		nextSession.agent.finishTurn = async (turn, signal) => {
			const decision = await finishTurn?.(turn, signal);
			if (decision) return decision;
			const run = active;
			if (!run || run.progressChecked || run.aborted || signal?.aborted ||
				turn.message.stopReason !== "stop" || turn.toolResults.length ||
				!hasAppliedInput(run, nextSession)) return;
			// A successful read leaves the action unchanged. All other results take precedence.
			const last = turn.newMessages.findLast(
				(m): m is ToolResultMessage => m.role === "toolResult" && !isSuccessfulQuery(m),
			);
			if (!last || last.isError || !isRecordValue(last.details)) return;
			const { semantics, terminal, status, invocation_id } = last.details;
			if (semantics !== "action" || terminal !== false ||
				(status !== "running" && status !== "pending") ||
				typeof invocation_id !== "string" || !invocation_id) return;
			run.progressChecked = true;
			return { action: "continue" };
		};
		wrapSessionContextTransform(nextSession, (contextMessages, signal) => {
			const messages = contextMessages as AgentMessage[];
			const run = context?.session === nextSession ? active : null;
			const steered = run ? reconcileSteering(run, nextSession, messages, signal) : false;
			if (run) run.modelInFlight = true;
			const taskUpdated = !!run?.hasTaskResult && hasAppliedInput(run, nextSession);
			return injectSystemContext(
				messages,
				systemContext,
				toolFailureRecoveryCue(messages, signal),
				actionVerificationCue(messages, signal),
				steered,
				taskUpdated,
			);
		});
		const nextContext: SessionContext = {
			session: nextSession,
			sessionManager: input.sessionManager,
			conversationId: input.conversationId,
			codingTools: input.codingTools,
			declarations: input.declarations,
			cwd: input.cwd,
			sessionSource: input.sessionSource,
			...(input.migration === undefined ? {} : { migration: input.migration }),
		};
		unsubscribe = nextSession.subscribe((event) => {
			handleSessionEvent(event);
		});
		return nextContext;
	};

	const refreshHostTools = (
		current: SessionContext,
		declarations: ToolDeclaration[],
	): void => {
		const hostTools = createHostTools(declarations);
		const previousHostNames = new Set(
			current.declarations.map((declaration) => declaration.name),
		);
		const preserved = current.session
			.getActiveToolNames()
			.filter((name) => !previousHostNames.has(name));
		const activeNames = [
			...new Set([
				...preserved,
				...(current.codingTools ? BUILTIN_CODING_TOOL_NAMES : []),
				...hostTools.map((tool) => tool.name),
			]),
		];
		const guardedCodingTools = current.codingTools
			? createHostManagedCodingTools(current.cwd)
			: [];
		replaceSessionCustomTools(
			current.session,
			[...hostTools, ...guardedCodingTools] as never,
			activeNames,
		);
		current.declarations = declarations;
	};

	const createHostManagedCodingTools = (cwd: string) => {
		const definitions = [
			createReadToolDefinition(cwd),
			createBashToolDefinition(cwd),
			createEditToolDefinition(cwd),
			createWriteToolDefinition(cwd),
			createGrepToolDefinition(cwd),
			createFindToolDefinition(cwd),
			createLsToolDefinition(cwd),
			...legacyToolDefinitions(cwd),
		];
		return definitions.map((definition) => ({
			...definition,
			async execute(
				toolCallId: string,
				args: never,
				signal: AbortSignal | undefined,
				onUpdate: never,
				toolContext: never,
			) {
				const run = active;
				if (!run) throw new Error("local coding tool call outside an active run");
				const toolName = definition.name;
				const toolCallIdForHost = `${HOST_TOOL_CALL_PREFIX}${toolCallId}`;
				const input = args as Record<string, unknown>;
				const mutating = ["bash", "edit", "write"].includes(localToolTarget(toolName));
				if (signal?.aborted) throw new Error("local coding tool call aborted before Host authorization");
				const authorizationPromise: Promise<LocalToolAuthorizationMessage> | undefined = mutating
					? new Promise<LocalToolAuthorizationMessage>((resolve, reject) => {
						const onAbort = () => {
							run.localToolAuthorizations.delete(toolCallIdForHost);
							reject(new Error("local tool approval aborted"));
						};
						run.localToolAuthorizations.set(toolCallIdForHost, {
							resolve: (message) => {
								signal?.removeEventListener("abort", onAbort);
								resolve(message);
							},
							reject: (error) => {
								signal?.removeEventListener("abort", onAbort);
								reject(error);
							},
						});
						signal?.addEventListener("abort", onAbort, { once: true });
					})
					: undefined;
				if (!mutating) {
					run.readOnlyLocalToolCalls.add(toolCallIdForHost);
				}
				send({
					type: "local_tool_call",
					run_id: run.runId,
					tool_call_id: toolCallIdForHost,
					name: toolName,
					arguments: input,
					mutating,
				});
				if (mutating) {
					const authorization = await authorizationPromise!;
					if (!authorization.approved) {
						const result = {
							content: [{ type: "text" as const, text: authorization.reason || "Host denied this operation." }],
							details: { approved: false, approved_by: authorization.approved_by ?? null },
							isError: true,
						};
					sendLocalToolResult(run, toolCallIdForHost, toolName, input, result.content, true, authorization.approved_by);
						return result as never;
					}
				}
				try {
					const result = await definition.execute(toolCallId, args, signal, onUpdate, toolContext);
					sendLocalToolResult(
						run,
						toolCallIdForHost,
						toolName,
						input,
						result.content.map((block) => block.type === "text"
							? { type: "text" as const, text: block.text }
							: { type: "image" as const, data: block.data, mimeType: block.mimeType }),
						result.isError === true,
						mutating ? (await authorizationPromise)?.approved_by : "host_policy",
					);
					return result;
				} catch (error) {
					sendLocalToolResult(
						run,
						toolCallIdForHost,
						toolName,
						input,
						[{ type: "text", text: errorText(error) }],
						true,
						mutating ? (await authorizationPromise)?.approved_by : "host_policy",
					);
					return {
						content: [{ type: "text", text: errorText(error) }],
						details: { error: errorText(error) },
						isError: true,
					} as never;
				}
			},
		}));
	};

	const sendLocalToolResult = (
		run: ActiveRun,
		toolCallId: string,
		name: string,
		arguments_: Record<string, unknown>,
		content: ContentBlock[],
		isError: boolean,
		approvedBy?: string,
	): void => {
		send({
						type: "local_tool_result",
			run_id: run.runId,
			tool_call_id: toolCallId,
			name,
			arguments: arguments_,
			content,
			is_error: isError,
			...(approvedBy === undefined ? {} : { approved_by: approvedBy }),
		});
	};

	const createHostTools = (declarations: ToolDeclaration[]) => {
		return declarations.map((declaration) => ({
			name: declaration.name,
			label: declaration.name,
			description: declaration.description,
			parameters: declaration.parameters as never,
			execute: async (
				toolCallId: string,
				params: unknown,
				signal: AbortSignal | undefined,
			) => {
				const run = active;
				if (!run) throw new Error("tool call outside an active run");
				const resultPromise = waitForToolResult(run, toolCallId, signal);
				send({
					type: "tool_call",
					run_id: run.runId,
					tool_call_id: toolCallId,
					name: declaration.name,
					arguments: (params ?? {}) as Record<string, unknown>,
				});
				const result = await resultPromise;
				return {
					content: toPaosContent(result.content),
					details: (result.details ?? {}) as JsonValue,
					isError: result.is_error,
				};
			},
		}));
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

	const runPrompt = async (run: ActiveRun, prompt: UserMessage): Promise<void> => {
		const current = context;
		if (!current) {
			send({ type: "run_settled", run_id: run.runId, status: "failed", error: "session is not open" });
			return;
		}
		const { text, images } = userPromptInput(prompt);
		run.inputs = new Map();
		let status: "completed" | "failed" | "aborted" = "completed";
		let error: string | undefined;
		try {
			await current.session.prompt(text, {
				...(images.length ? { images } : {}),
				// An abort can predate the session's own active-run flag.
				preflightResult: (result) => {
					if (result === "started" && run.aborted) void current.session.abort();
				},
			});
			const last = run.lastAssistant ?? lastAssistantMessage(current.session.messages);
			if (run.aborted || last?.stopReason === "aborted") {
				status = "aborted";
			} else if (last?.stopReason === "error" || current.session.agent.state.errorMessage) {
				status = "failed";
				error =
					(last?.errorMessage ?? current.session.agent.state.errorMessage) ||
					"agent run failed";
			}
		} catch (caught) {
			status = "failed";
			error = errorText(caught);
		} finally {
			discardInputs(run, current.session);
			for (const pending of run.pending.values()) {
				pending.reject(new Error("run settled"));
			}
			run.pending.clear();
			if (active === run) active = null;
		}
		if (current !== context) return;
		send({
			type: "run_settled",
			run_id: run.runId,
			status,
			...(error === undefined ? {} : { error }),
		});
	};

	const compactRun = async (run: ActiveRun, instructions?: string): Promise<void> => {
		const current = context;
		if (!current) {
			send({ type: "run_settled", run_id: run.runId, status: "failed", error: "session is not open" });
			return;
		}
		try {
			await current.session.compact(instructions);
			send({
				type: "run_settled",
				run_id: run.runId,
				status: "completed",
			});
		} catch (caught) {
			send({
				type: "run_settled",
				run_id: run.runId,
				status: "failed",
				error: errorText(caught),
			});
		} finally {
			if (active === run) active = null;
		}
	};

	const handleSessionEvent = (event: AgentSessionEvent): void => {
		const run = active;
		if (!run) return;
		switch (event.type) {
			case "message_update": {
				const update = event.assistantMessageEvent;
				if (update.type === "text_delta") {
					send({
						type: "text_delta",
						run_id: run.runId,
						delta: update.delta,
					});
				} else if (update.type === "thinking_delta") {
					send({
						type: "thinking_delta",
						run_id: run.runId,
						delta: update.delta,
					});
				}
				return;
			}
			case "message_end": {
				if (event.message.role !== "assistant") return;
				run.modelInFlight = false;
				const assistant = event.message as RuntimeAssistantMessage;
				run.lastAssistant = assistant;
				const toolCalls = assistantToolCalls(assistant);
				send({
					type: "assistant_display",
					run_id: run.runId,
					text: assistantText(assistant),
					stopReason: assistant.stopReason,
					timestamp: assistant.timestamp,
					...(toolCalls.length === 0 ? {} : { toolCalls }),
					...(assistant.usage === undefined ? {} : { usage: assistant.usage }),
					...(assistant.errorMessage === undefined
						? {}
						: { errorMessage: assistant.errorMessage }),
				});
				return;
			}
			case "auto_retry_start": {
				send({
					type: "retry",
					run_id: run.runId,
					status: "start",
					attempt: event.attempt,
					maxAttempts: event.maxAttempts,
					delayMs: event.delayMs,
					errorMessage: event.errorMessage,
				});
				return;
			}
			case "auto_retry_end": {
				send({
					type: "retry",
					run_id: run.runId,
					status: "end",
					attempt: event.attempt,
					success: event.success,
					...(event.finalError === undefined ? {} : { finalError: event.finalError }),
				});
				return;
			}
			case "compaction_start": {
				send({
					type: "compaction",
					run_id: run.runId,
					status: "start",
					reason: event.reason,
				});
				return;
			}
			case "compaction_end": {
				send({
					type: "compaction",
					run_id: run.runId,
					status: "end",
					reason: event.reason,
					aborted: event.aborted,
					willRetry: event.willRetry,
					...(event.result?.tokensBefore === undefined
						? {}
						: { tokensBefore: event.result.tokensBefore }),
					...(event.result?.summary === undefined ? {} : { summary: event.result.summary }),
					...(event.errorMessage === undefined ? {} : { errorMessage: event.errorMessage }),
				});
				if (event.result && !event.aborted) {
					run.compacted = true;
				}
				return;
			}
			case "queue_update": {
				send({
					type: "queue_update",
					run_id: run.runId,
					steering: [...event.steering],
					followUp: [...event.followUp],
				});
				return;
			}
			case "agent_settled": {
				run.aborted ||= event.aborted;
				if (event.aborted) {
					for (const pending of run.localToolAuthorizations.values()) {
						pending.reject(new Error("run aborted while waiting for local tool approval"));
					}
					run.localToolAuthorizations.clear();
				}
				return;
			}
			default:
				return;
		}
	};

	const abortActive = (): void => {
		const run = active;
		active = null;
		if (!run) return;
		for (const pending of run.pending.values()) {
			pending.reject(new Error("run aborted"));
		}
		run.pending.clear();
		for (const pending of run.localToolAuthorizations.values()) {
			pending.reject(new Error("run aborted"));
		}
		run.localToolAuthorizations.clear();
	};

	return {
		handle,
		async close() {
			abortActive();
			disposeSession();
			opened = false;
		},
	};
}

interface ResolvedCoreSession {
	manager: SessionManager;
	source: "existing" | "created" | "migrated";
	migration?: MigrationMarker;
}

interface SessionFileInfo {
	file: string;
	headerId: string;
	ownerConversationId?: string;
	migration?: Record<string, unknown>;
}

function newCoreSessionId(): string {
	return `${CORE_SESSION_ID_PREFIX}${randomUUID()}`;
}

function resolvePersistentSession(
	message: OpenMessage,
	sessionDir: string,
	cwd: string,
	model: Model<Api>,
): ResolvedCoreSession {
	if (message.core_session_id !== undefined) {
		const coreSessionId = message.core_session_id;
		const file = findSessionFileByCoreId(sessionDir, coreSessionId);
		if (file === undefined) {
			throw new Error(
				`Core session ${JSON.stringify(coreSessionId)} bound to conversation ` +
					`${JSON.stringify(message.conversation_id)} was not found in ${sessionDir}; ` +
					"refusing to create an empty session or reseed from Host history",
			);
		}
		const info = inspectSessionFile(file);
		verifySessionInfo(info, {
			expectedCoreSessionId: coreSessionId,
			expectedConversationId: message.conversation_id,
		});
		const manager = SessionManager.open(file, sessionDir, cwd);
		verifyManagerIdentity(manager, coreSessionId, message.conversation_id);
		return { manager, source: "existing" };
	}

	const existing = findConversationSession(sessionDir, message.conversation_id);
	if (existing !== undefined) {
		verifySessionInfo(existing, {
			expectedCoreSessionId: existing.headerId,
			expectedConversationId: message.conversation_id,
		});
		const manager = SessionManager.open(existing.file, sessionDir, cwd);
		verifyManagerIdentity(
			manager,
			existing.headerId,
			message.conversation_id,
		);
		// An existing usable Core session always wins; any legacy Host
		// migration payload is deliberately ignored.
		return { manager, source: "existing" };
	}

	return createPersistentSession(message, sessionDir, cwd, model);
}

function createPersistentSession(
	message: OpenMessage,
	sessionDir: string,
	cwd: string,
	model: Model<Api>,
): ResolvedCoreSession {
	const coreSessionId = newCoreSessionId();
	const manager = SessionManager.create(cwd, sessionDir, { id: coreSessionId });
	const file = manager.getSessionFile();
	if (!file) {
		throw new Error("failed to allocate a persistent Core session file");
	}
	const migration = message.migration;
	const metadata: Record<string, unknown> = {
		conversation_id: message.conversation_id,
		core_session_id: coreSessionId,
	};
	if (migration !== undefined) {
		metadata.migration = {
			source: migration.source,
			version: migration.version,
			lossless: false,
		};
	}
	manager.appendCustomEntry(SESSION_BINDING_CUSTOM_TYPE, metadata);
	if (migration !== undefined) {
		appendHistory(manager, migration.history, model);
	}
	// SessionManager defers creating its file until the first user/assistant
	// message. Persist the exact manager state now so an explicit Host binding
	// is always backed by an existing Core session record.
	writeSessionSnapshot(manager, file);
	const reopened = SessionManager.open(file, sessionDir, cwd);
	verifyManagerIdentity(reopened, coreSessionId, message.conversation_id);
	if (migration !== undefined) {
		return {
			manager: reopened,
			source: "migrated",
			migration: { source: migration.source, version: migration.version },
		};
	}
	return { manager: reopened, source: "created" };
}

function createInMemorySession(
	message: OpenMessage,
	cwd: string,
	model: Model<Api>,
): ResolvedCoreSession {
	const coreSessionId = newCoreSessionId();
	const manager = SessionManager.inMemory(cwd, { id: coreSessionId });
	const metadata: Record<string, unknown> = {
		conversation_id: message.conversation_id,
		core_session_id: coreSessionId,
	};
	if (message.migration !== undefined) {
		metadata.migration = {
			source: message.migration.source,
			version: message.migration.version,
			lossless: false,
		};
	}
	manager.appendCustomEntry(SESSION_BINDING_CUSTOM_TYPE, metadata);
	if (message.migration !== undefined) {
		appendHistory(manager, message.migration.history, model);
		return {
			manager,
			source: "migrated",
			migration: {
				source: message.migration.source,
				version: message.migration.version,
			},
		};
	}
	return { manager, source: "created" };
}

function writeSessionSnapshot(manager: SessionManager, file: string): void {
	const header = manager.getHeader();
	if (!header) throw new Error("Core session manager has no session header");
	const lines = [JSON.stringify(header)];
	for (const entry of manager.getEntries()) {
		lines.push(JSON.stringify(entry));
	}
	writeFileSync(file, `${lines.join("\n")}\n`, "utf8");
}

function listSessionFiles(sessionDir: string): string[] {
	if (!existsSync(sessionDir)) return [];
	return readdirSync(sessionDir)
		.filter((name) => name.endsWith(".jsonl"))
		.map((name) => join(sessionDir, name));
}

function inspectSessionFile(file: string): SessionFileInfo {
	const content = readFileSync(file, "utf8");
	let lineNumber = 0;
	let header: Record<string, unknown> | undefined;
	let ownerConversationId: string | undefined;
	let migration: Record<string, unknown> | undefined;
	for (const line of content.split(/\r?\n/)) {
		if (!line.trim()) continue;
		lineNumber++;
		let parsed: unknown;
		try {
			parsed = JSON.parse(line);
		} catch (error) {
			throw new Error(
				`Core session file ${file} is corrupt: invalid JSON on line ${lineNumber}: ${errorText(error)}`,
			);
		}
		if (!isRecordValue(parsed) || typeof parsed.type !== "string") {
			throw new Error(
				`Core session file ${file} is corrupt: line ${lineNumber} is not a session entry`,
			);
		}
		if (header === undefined) {
			if (
				parsed.type !== "session" ||
				typeof parsed.id !== "string" ||
				!parsed.id
			) {
				throw new Error(
					`Core session file ${file} is corrupt: missing a valid session header`,
				);
			}
			header = parsed;
			continue;
		}
		if (
			parsed.type === "custom" &&
			parsed.customType === SESSION_BINDING_CUSTOM_TYPE &&
			isRecordValue(parsed.data)
		) {
			const data = parsed.data;
			if (typeof data.conversation_id === "string") {
				ownerConversationId = data.conversation_id;
			}
			if (isRecordValue(data.migration)) {
				migration = data.migration;
			}
			if (
				typeof data.core_session_id === "string" &&
				data.core_session_id !== header.id
			) {
				throw new Error(
					`Core session file ${file} identity mismatch: metadata names ` +
						`${data.core_session_id}, header names ${String(header.id)}`,
				);
			}
		}
	}
	if (header === undefined) {
		throw new Error(`Core session file ${file} is corrupt: empty session file`);
	}
	return {
		file,
		headerId: header.id as string,
		...(ownerConversationId === undefined ? {} : { ownerConversationId }),
		...(migration === undefined ? {} : { migration }),
	};
}

function verifySessionInfo(
	info: SessionFileInfo,
	expected: { expectedCoreSessionId?: string; expectedConversationId?: string },
): void {
	if (
		expected.expectedCoreSessionId !== undefined &&
		info.headerId !== expected.expectedCoreSessionId
	) {
		throw new Error(
			`Core session identity mismatch: expected session ` +
				`${expected.expectedCoreSessionId}, found ${info.headerId} in ${info.file}`,
		);
	}
	if (
		expected.expectedConversationId !== undefined &&
		info.ownerConversationId !== undefined &&
		info.ownerConversationId !== expected.expectedConversationId
	) {
		throw new Error(
			`Core session identity mismatch: session ${info.headerId} belongs to ` +
				`conversation ${info.ownerConversationId}, not ${expected.expectedConversationId}`,
		);
	}
}

function verifyManagerIdentity(
	manager: SessionManager,
	expectedCoreSessionId: string,
	expectedConversationId: string,
): void {
	if (manager.getSessionId() !== expectedCoreSessionId) {
		throw new Error(
			`Core session identity mismatch: manager names ${manager.getSessionId()}, ` +
				`expected ${expectedCoreSessionId}`,
		);
	}
	const header = manager.getHeader();
	if (!header || header.id !== expectedCoreSessionId) {
		throw new Error(
			`Core session identity mismatch: header id is ${String(header?.id)}, ` +
				`expected ${expectedCoreSessionId}`,
		);
	}
	let ownerConversationId: string | undefined;
	for (const entry of manager.getEntries()) {
		if (
			entry.type === "custom" &&
			entry.customType === SESSION_BINDING_CUSTOM_TYPE &&
			isRecordValue(entry.data) &&
			typeof entry.data.conversation_id === "string"
		) {
			ownerConversationId = entry.data.conversation_id;
		}
	}
	if (
		ownerConversationId !== undefined &&
		ownerConversationId !== expectedConversationId
	) {
		throw new Error(
			`Core session identity mismatch: session ${expectedCoreSessionId} belongs ` +
				`to conversation ${ownerConversationId}, not ${expectedConversationId}`,
		);
	}
}

function findSessionFileByCoreId(
	sessionDir: string,
	coreSessionId: string,
): string | undefined {
	let match: string | undefined;
	for (const file of listSessionFiles(sessionDir)) {
		const name = basename(file);
		const nameMatch =
			name === `${coreSessionId}.jsonl` ||
			name.endsWith(`_${coreSessionId}.jsonl`);
		let info: SessionFileInfo;
		try {
			info = inspectSessionFile(file);
		} catch (error) {
			if (nameMatch) {
				throw new Error(
					`Core session file ${file} for bound session ${coreSessionId} is corrupt ` +
						`(${errorText(error)}); refusing to create an empty session`,
				);
			}
			continue;
		}
		if (info.headerId === coreSessionId) {
			if (match !== undefined) {
				throw new Error(
					`multiple Core session files claim session id ${coreSessionId}: ${match}, ${file}`,
				);
			}
			match = file;
		} else if (nameMatch) {
			throw new Error(
				`Core session identity mismatch: file ${file} is named for session ` +
					`${coreSessionId} but its header names ${info.headerId}`,
			);
		}
	}
	return match;
}

function findConversationSession(
	sessionDir: string,
	conversationId: string,
): SessionFileInfo | undefined {
	let match: SessionFileInfo | undefined;
	for (const file of listSessionFiles(sessionDir)) {
		const name = basename(file);
		const nameMatch =
			name === `${conversationId}.jsonl` ||
			name.endsWith(`_${conversationId}.jsonl`);
		let info: SessionFileInfo;
		try {
			info = inspectSessionFile(file);
		} catch (error) {
			if (nameMatch) {
				throw new Error(
					`Core session file ${file} for conversation ${conversationId} is corrupt: ${errorText(error)}`,
				);
			}
			continue;
		}
		const legacyMatch = info.headerId === conversationId;
		const ownedMatch = info.ownerConversationId === conversationId;
		if (!legacyMatch && !ownedMatch) {
			if (nameMatch) {
				throw new Error(
					`Core session identity mismatch: file ${file} is named for conversation ` +
						`${conversationId} but its header names session ${info.headerId}`,
				);
			}
			continue;
		}
		if (
			info.ownerConversationId !== undefined &&
			info.ownerConversationId !== conversationId
		) {
			throw new Error(
				`Core session identity mismatch: session ${info.headerId} belongs to ` +
					`conversation ${info.ownerConversationId}, not ${conversationId}`,
			);
		}
		if (match !== undefined) {
			throw new Error(
				`multiple Core sessions match conversation ${conversationId}: ` +
					`${match.file}, ${info.file}`,
			);
		}
		match = info;
	}
	return match;
}

function buildSessionExportPage(
	manager: SessionManager,
	request: SessionExportRequestMessage,
): { messages: HistoryMessage[]; nextCursor: string | null } {
	const messages: HistoryMessage[] = [];
	for (const message of manager.buildSessionProjection().messages) {
		const exported = toExportMessage(message);
		if (exported !== null) messages.push(exported);
	}
	let offset = 0;
	if (request.cursor !== undefined) {
		if (!/^(0|[1-9][0-9]*)$/.test(request.cursor)) {
			throw new Error(
				`invalid session_export cursor ${JSON.stringify(request.cursor)}`,
			);
		}
		offset = Number(request.cursor);
		if (!Number.isSafeInteger(offset) || offset > messages.length) {
			throw new Error(
				`session_export cursor ${JSON.stringify(request.cursor)} is out of range`,
			);
		}
	}
	const maxEntries = Math.min(
		request.max_entries ?? DEFAULT_SESSION_EXPORT_MAX_ENTRIES,
		MAX_SESSION_EXPORT_MAX_ENTRIES,
	);
	const maxBytes = Math.min(
		request.max_bytes ?? DEFAULT_SESSION_EXPORT_MAX_BYTES,
		MAX_SESSION_EXPORT_MAX_BYTES,
	);
	const page: HistoryMessage[] = [];
	let bytes = 0;
	let index = offset;
	while (index < messages.length && page.length < maxEntries) {
		const candidate = messages[index]!;
		const candidateBytes = Buffer.byteLength(JSON.stringify(candidate), "utf8");
		const separator = page.length === 0 ? 0 : 1;
		if (bytes + separator + candidateBytes > maxBytes) {
			if (page.length === 0) {
				throw new Error(
					`session_export message at cursor ${index} is ${candidateBytes} bytes, ` +
						`exceeding max_bytes ${maxBytes}`,
				);
			}
			break;
		}
		page.push(candidate);
		bytes += separator + candidateBytes;
		index++;
	}
	return {
		messages: page,
		nextCursor: index < messages.length ? String(index) : null,
	};
}

function toExportMessage(message: unknown): HistoryMessage | null {
	if (!isRecordValue(message)) return null;
	const role = message.role;
	const timestamp =
		typeof message.timestamp === "number" ? message.timestamp : Date.now();
	if (role === "system") return null;
	if (role === "compactionSummary") {
		return {
			role: "compactionSummary",
			summary: String(message.summary ?? ""),
			tokensBefore:
				typeof message.tokensBefore === "number" ? message.tokensBefore : 0,
			timestamp,
		};
	}
	if (role === "custom") {
		if (message.customType === "paos_compaction_summary") {
			const content =
				typeof message.content === "string"
					? message.content
					: (exportContentBlocks(message.content) ?? [])
							.map((block) => (block.type === "text" ? block.text : ""))
							.join("");
			let summary = content;
			if (
				summary.startsWith(COMPACTION_SUMMARY_PREFIX) &&
				summary.endsWith(COMPACTION_SUMMARY_SUFFIX)
			) {
				summary = summary.slice(
					COMPACTION_SUMMARY_PREFIX.length,
					summary.length - COMPACTION_SUMMARY_SUFFIX.length,
				);
			}
			const details = isRecordValue(message.details) ? message.details : {};
			return {
				role: "compactionSummary",
				summary,
				tokensBefore:
					typeof details.tokensBefore === "number"
						? details.tokensBefore
						: 0,
				timestamp,
			};
		}
		const blocks = exportContentBlocks(message.content);
		if (blocks !== null && blocks.length > 0) {
			return { role: "user", content: blocks, timestamp };
		}
		const text =
			typeof message.content === "string"
				? message.content
				: "(custom message)";
		return {
			role: "user",
			content: [{ type: "text", text: text || "(custom message)" }],
			timestamp,
		};
	}
	if (role === "branchSummary") {
		const summary = String(message.summary ?? "");
		return {
			role: "user",
			content: [
				{
					type: "text",
					text: summary || "(branch summary)",
				},
			],
			timestamp,
		};
	}
	if (role === "bashExecution") {
		const output = String(message.output ?? "");
		return {
			role: "user",
			content: [{ type: "text", text: output || "(bash execution)" }],
			timestamp,
		};
	}
	if (role === "user") {
		const content = exportContentBlocks(message.content) ?? [];
		return { role: "user", content, timestamp };
	}
	if (role === "assistant") {
		const content: AssistantContent[] = [];
		if (Array.isArray(message.content)) {
			for (const block of message.content) {
				if (!isRecordValue(block) || typeof block.type !== "string") continue;
				if (block.type === "text" && typeof block.text === "string") {
					if (block.text.length > 0) {
						content.push({ type: "text", text: block.text });
					}
				} else if (
					block.type === "thinking" &&
					typeof block.thinking === "string"
				) {
					content.push({ type: "thinking", thinking: block.thinking });
				} else if (
					block.type === "toolCall" &&
					typeof block.id === "string" &&
					typeof block.name === "string"
				) {
					content.push({
						type: "toolCall",
						id: block.id,
						name: block.name,
						arguments: isRecordValue(block.arguments)
							? (block.arguments as Record<string, unknown>)
							: {},
					});
				}
			}
		}
		const assistant: Record<string, unknown> = {
			role: "assistant",
			content,
			stopReason:
				typeof message.stopReason === "string" && message.stopReason
					? message.stopReason
					: "stop",
			timestamp,
		};
		for (const field of ["errorMessage", "api", "provider", "model"] as const) {
			if (typeof message[field] === "string") assistant[field] = message[field];
		}
		if (message.usage !== undefined) assistant.usage = message.usage;
		return assistant as unknown as HistoryMessage;
	}
	if (role === "toolResult") {
		const content = exportContentBlocks(message.content) ?? [];
		return {
			role: "toolResult",
			toolCallId: typeof message.toolCallId === "string" ? message.toolCallId : "",
			toolName: typeof message.toolName === "string" ? message.toolName : "",
			content,
			isError: message.isError === true,
			timestamp,
			...(message.details === undefined
				? {}
				: { details: message.details }),
		};
	}
	return null;
}

function exportContentBlocks(content: unknown): ContentBlock[] | null {
	if (typeof content === "string") {
		return content.length > 0
			? [{ type: "text", text: content }]
			: [];
	}
	if (!Array.isArray(content)) return null;
	const blocks: ContentBlock[] = [];
	for (const block of content) {
		if (!isRecordValue(block) || typeof block.type !== "string") continue;
		if (block.type === "text" && typeof block.text === "string") {
			if (block.text.length > 0) {
				blocks.push({ type: "text", text: block.text });
			}
		} else if (
			block.type === "image" &&
			typeof block.data === "string" &&
			block.data.length > 0 &&
			typeof block.mimeType === "string" &&
			block.mimeType.length > 0
		) {
			blocks.push({
				type: "image",
				data: block.data,
				mimeType: block.mimeType,
			});
		}
	}
	return blocks;
}

function isRecordValue(value: unknown): value is Record<string, unknown> {
	return typeof value === "object" && value !== null && !Array.isArray(value);
}

function appendHistory(
	manager: SessionManager,
	history: HistoryMessage[],
	model: Model<Api>,
): void {
	for (const entry of history) {
		if (entry.role === "compactionSummary") {
			manager.appendCustomMessageEntry(
				"paos_compaction_summary",
				COMPACTION_SUMMARY_PREFIX + entry.summary + COMPACTION_SUMMARY_SUFFIX,
				false,
				{ tokensBefore: entry.tokensBefore },
			);
			continue;
		}
		manager.appendMessage(toRuntimeMessage(entry, model) as never);
	}
}

function sameDeclarations(
	left: ToolDeclaration[],
	right: ToolDeclaration[],
): boolean {
	return JSON.stringify(left) === JSON.stringify(right);
}

function userPromptInput(message: UserMessage): {
	text: string;
	images: ImageContent[];
} {
	const textParts: string[] = [];
	const images: ImageContent[] = [];
	for (const block of message.content) {
		if (block.type === "text") textParts.push(block.text);
		else images.push({ type: "image", data: block.data, mimeType: block.mimeType });
	}
	return { text: textParts.join("\n"), images };
}

function toRuntimeMessage(message: HistoryMessage, model: Model<Api>): RuntimeMessage {
	if (message.role === "user") {
		const user: RuntimeUserMessage = {
			role: "user",
			content: message.content.map(toPaosContentBlock),
			timestamp: message.timestamp,
		};
		return user;
	}
	if (message.role === "toolResult") {
		const result: ToolResultMessage = {
			role: "toolResult",
			toolCallId: message.toolCallId,
			toolName: message.toolName,
			content: toPaosContent(message.content),
			isError: message.isError,
			timestamp: message.timestamp,
			...(message.details === undefined
				? {}
				: { details: message.details as JsonValue }),
		};
		return result;
	}
	if (message.role === "assistant") {
		const assistant: RuntimeAssistantMessage = {
			role: "assistant",
			content: message.content.map((block) => {
				if (block.type === "text") return { type: "text" as const, text: block.text };
				if (block.type === "thinking") {
					return { type: "thinking" as const, thinking: block.thinking };
				}
				return {
					type: "toolCall" as const,
					id: block.id,
					name: block.name,
					arguments: block.arguments as JsonObject,
				};
			}),
			api: message.api ?? model.api,
			provider: message.provider ?? model.provider,
			model: message.model ?? model.id,
			usage: (message.usage as Usage | undefined) ?? EMPTY_USAGE,
			stopReason: message.stopReason as RuntimeAssistantMessage["stopReason"],
			timestamp: message.timestamp,
			...(message.errorMessage === undefined ? {} : { errorMessage: message.errorMessage }),
		};
		return assistant;
	}
	throw new Error(`unsupported history role: ${message.role}`);
}

function toPaosContent(content: ContentBlock[]): Array<TextContent | ImageContent> {
	return content.map(toPaosContentBlock);
}

function toPaosContentBlock(block: ContentBlock): TextContent | ImageContent {
	return block.type === "text"
		? { type: "text", text: block.text }
		: { type: "image", data: block.data, mimeType: block.mimeType };
}

function assistantText(message: RuntimeAssistantMessage): string {
	const parts: string[] = [];
	for (const block of message.content) {
		if (block.type === "text") parts.push(block.text);
	}
	return parts.join("");
}

function assistantToolCalls(
	message: RuntimeAssistantMessage,
): AssistantDisplayToolCall[] {
	const calls: AssistantDisplayToolCall[] = [];
	for (const block of message.content) {
		if (block.type !== "toolCall") continue;
		calls.push({
			id: block.id,
			name: block.name,
			arguments: block.arguments,
		});
	}
	return calls;
}

function lastAssistantMessage(messages: unknown[]): RuntimeAssistantMessage | undefined {
	for (let index = messages.length - 1; index >= 0; index--) {
		const message = messages[index] as { role?: string } | undefined;
		if (message?.role === "assistant") return message as RuntimeAssistantMessage;
	}
	return undefined;
}

function errorText(error: unknown): string {
	return error instanceof Error ? error.message : String(error);
}

const PAOS_CONTEXT_SECTION = "paos_forge_skill_context";
const PAOS_TOOL_FAILURE_RECOVERY_SECTION = "paos_tool_failure_recovery";
const PAOS_ACTION_VERIFICATION_SECTION = "paos_action_verification";
const PAOS_STEERING_SECTION = "paos_steering";
const PAOS_UPDATED_GOAL_SECTION = "paos_updated_goal";
const PAOS_PROGRESS_SECTION = "paos_progress";

const TOOL_FAILURE_RECOVERY_CUE =
	"The immediately preceding tool batch returned at least one error result (isError=true). " +
	"That tool result message, including its text and details, is the evidence and provenance; this cue adds no facts. " +
	"Compare the observed outcome with your intended outcome before continuing. " +
	"Consider gathering fresh evidence, making a material change, retrying only if the observed evidence supports a safe and relevant retry, or stopping if the outcome cannot be supported. " +
	"Do not assume progress, retryability, or that an ambiguous operation had no effect.";

const ACTION_VERIFICATION_CUE =
	"The immediately preceding tool batch contains a Forge Action result reporting terminal execution success " +
	"(isError=false, details.semantics=\"action\", details.terminal=true, details.status=\"succeeded\"). " +
	"That proves only that the Action tool execution reached terminal success, not that the intended goal was achieved or that the environment now matches the intended effect. " +
	"The preceding tool result message, including its text and details, is the evidence and provenance; this cue adds no facts. " +
	"Before deciding the next action, obtain fresh relevant observation of the environment and compare the observed state with the intended outcome. " +
	"Then continue, adjust, or stop based on the observed evidence; do not claim task success from the Action result alone.";

const STEERING_CUE =
	"Follow the revised goal. Preserve unchanged steps and skip withdrawn or deferred ones. " +
	"Use fresh read-only calls for requested lookups. If asked, report verified progress first.";

const UPDATED_GOAL_CUE =
	"Do not resubmit work. Track pending Actions with forge_tool_action_result and the same invocation_id " +
	"until a terminal result, error, or stop request. " +
	"If the user withdraws the entire task before any tool execution, use forge_task_cancel instead of forge_task_finalize.";

const PROGRESS_CUE = "Recheck the existing Action before continuing.";

function hasAppliedInput(run: ActiveRun, session: AgentSession): boolean {
	for (const item of run.inputs?.values() ?? []) {
		if (item && !session.agent.isProvisionalSteering(item)) return true;
	}
	return false;
}

function isSuccessfulQuery(result: ToolResultMessage): boolean {
	return !result.isError && isRecordValue(result.details) && result.details.semantics === "query";
}

/**
 * Inject the latest Host-owned Forge/Skill context and any targeted
 * request-time recovery or Action verification cues into the request
 * projection. They are request-time only: they never enter the saved
 * transcript or tool history.
 */
function injectSystemContext(
	messages: AgentMessage[],
	context: string,
	toolFailureCue?: string,
	actionVerificationCue?: string,
	steered = false,
	taskUpdated = false,
): AgentMessage[] {
	const sections: Record<string, string> = {};
	if (context.trim().length > 0) sections[PAOS_CONTEXT_SECTION] = context;
	if (toolFailureCue !== undefined) {
		sections[PAOS_TOOL_FAILURE_RECOVERY_SECTION] = toolFailureCue;
	}
	if (actionVerificationCue !== undefined) {
		sections[PAOS_ACTION_VERIFICATION_SECTION] = actionVerificationCue;
	}
	if (steered) sections[PAOS_STEERING_SECTION] = STEERING_CUE;
	if (taskUpdated) sections[PAOS_UPDATED_GOAL_SECTION] = UPDATED_GOAL_CUE;
	if (Object.keys(sections).length === 0) return messages;
	const update: AgentMessage = {
		role: "system",
		content: "",
		sections,
		timestamp: 0,
	};
	if (taskUpdated && messages.at(-1)?.role === "assistant") {
		sections[PAOS_PROGRESS_SECTION] = PROGRESS_CUE;
		return [...messages, update];
	}
	// Keep the update after prior observations, next to the user's correction.
	// Never split an assistant's tool calls from their matching results.
	const index = steered
		? messages.findLastIndex((message) => message.role !== "user") + 1
		: messages.findIndex((message) => message.role !== "system");
	const projected = messages.toSpliced(index < 0 ? messages.length : index, 0, update);
	if (!steered) return projected;
	// Mark only the last batch in this request. Keep stored observations intact.
	for (let i = index - 1; i >= 0; i--) {
		const m = projected[i];
		if (m.role === "assistant") break;
		if (m.role !== "toolResult" || !isSuccessfulQuery(m)) continue;
		const note = { type: "text" as const, text: "[PAOS: Observation from the earlier request.]" };
		projected[i] = { ...m, content: [...m.content, note] };
	}
	return projected;
}

/**
 * Return the targeted decision cue only when the request immediately follows a
 * complete, matched tool batch containing an objective error result. Pending
 * results are not errors, aborted runs get no recovery request, and a new user
 * or assistant message ends the window so older failures are not reattached.
 */
function toolFailureRecoveryCue(
	messages: readonly unknown[],
	signal?: AbortSignal,
): string | undefined {
	if (signal?.aborted) return undefined;
	return precedingToolBatch(messages)?.some((result) => result.isError === true)
		? TOOL_FAILURE_RECOVERY_CUE
		: undefined;
}

/**
 * Return the verification cue only when the request immediately follows a
 * complete, matched tool batch containing a structured terminal-success Forge
 * Action result. Read-only Query successes, accepted/pending Actions, aborted
 * runs, and later turns do not match.
 */
function actionVerificationCue(
	messages: readonly unknown[],
	signal?: AbortSignal,
): string | undefined {
	if (signal?.aborted) return undefined;
	return precedingToolBatch(messages)?.some(isTerminalForgeActionSuccess)
		? ACTION_VERIFICATION_CUE
		: undefined;
}

function isTerminalForgeActionSuccess(result: Record<string, unknown>): boolean {
	if (result.isError !== false) return false;
	const details = result.details;
	if (!isRecordValue(details)) return false;
	return (
		details.semantics === "action" &&
		details.terminal === true &&
		details.status === "succeeded"
	);
}

function precedingToolBatch(
	messages: readonly unknown[],
): Record<string, unknown>[] | undefined {
	let index = messages.length - 1;
	while (index >= 0 && isRoleMessage(messages[index], "system")) index--;
	const results: Record<string, unknown>[] = [];
	while (index >= 0 && isRoleMessage(messages[index], "toolResult")) {
		const result = messages[index] as Record<string, unknown>;
		if (
			typeof result.isError !== "boolean" ||
			typeof result.toolCallId !== "string" ||
			result.toolCallId.length === 0
		) {
			return undefined;
		}
		results.unshift(result);
		index--;
	}
	if (results.length === 0) return undefined;
	const assistant = messages[index];
	if (!isRoleMessage(assistant, "assistant")) return undefined;
	const content = assistant.content;
	if (!Array.isArray(content)) return undefined;
	const toolCallIds = new Set<string>();
	for (const block of content) {
		if (
			isRecordValue(block) &&
			block.type === "toolCall" &&
			typeof block.id === "string" &&
			block.id.length > 0
		) {
			toolCallIds.add(block.id);
		}
	}
	if (toolCallIds.size === 0) return undefined;
	const resultIds = new Set<string>();
	for (const result of results) {
		const id = result.toolCallId as string;
		if (resultIds.has(id)) return undefined;
		resultIds.add(id);
	}
	if (resultIds.size !== toolCallIds.size) return undefined;
	for (const id of resultIds) {
		if (!toolCallIds.has(id)) return undefined;
	}
	return results;
}

function isRoleMessage(
	value: unknown,
	role: string,
): value is Record<string, unknown> {
	return isRecordValue(value) && value.role === role;
}
