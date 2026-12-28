/** Host/Core JSONL protocol types and validation. */

import type { ModelConfig } from "@paos/agent-model";

export type { FakeResponse, ModelConfig } from "@paos/agent-model";

export const PROTOCOL_VERSION = 2;

/**
 * Maximum UTF-8 byte length of one encoded JSONL protocol line, including its
 * trailing newline. Intentionally much larger than asyncio's 64 KiB default:
 * one line can carry a base64 image tool result or user message (~13.4 MiB for
 * a 10 MiB image), a large streamed assistant/thinking or compaction payload,
 * or an export-sized diagnostic. Both sides reject over-limit lines clearly
 * instead of truncating them.
 */
export const MAX_PROTOCOL_LINE_BYTES = 64 * 1024 * 1024;

/** Bounded read-only session export page limits (response stays far below one line). */
export const DEFAULT_SESSION_EXPORT_MAX_ENTRIES = 20;
export const MAX_SESSION_EXPORT_MAX_ENTRIES = 200;
export const DEFAULT_SESSION_EXPORT_MAX_BYTES = 8 * 1024 * 1024;
export const MAX_SESSION_EXPORT_MAX_BYTES = 32 * 1024 * 1024;

export interface TextBlock {
	type: "text";
	text: string;
}

export interface ImageBlock {
	type: "image";
	data: string;
	mimeType: string;
}

export type ContentBlock = TextBlock | ImageBlock;

export interface ThinkingBlock {
	type: "thinking";
	thinking: string;
}

export interface ToolCallBlock {
	type: "toolCall";
	id: string;
	name: string;
	arguments: Record<string, unknown>;
}

export type AssistantContent = TextBlock | ThinkingBlock | ToolCallBlock;

export interface UserMessage {
	role: "user";
	content: ContentBlock[];
	timestamp: number;
}

export interface AssistantMessage {
	role: "assistant";
	content: AssistantContent[];
	stopReason: string;
	timestamp: number;
	errorMessage?: string;
	api?: string;
	provider?: string;
	model?: string;
	usage?: unknown;
}

export interface HistoryToolResultMessage {
	role: "toolResult";
	toolCallId: string;
	toolName: string;
	content: ContentBlock[];
	isError: boolean;
	timestamp: number;
	details?: unknown;
}

export interface CompactionSummaryHistoryMessage {
	role: "compactionSummary";
	summary: string;
	tokensBefore: number;
	timestamp: number;
}

export type HistoryMessage =
	| UserMessage
	| AssistantMessage
	| HistoryToolResultMessage
	| CompactionSummaryHistoryMessage;

export interface ToolDeclaration {
	name: string;
	description: string;
	parameters: Record<string, unknown>;
}

export interface OpenMigration {
	source: string;
	version: number;
	history: HistoryMessage[];
}

export interface MigrationMarker {
	source: string;
	version: number;
}

export interface OpenMessage {
	type: "open";
	protocol_version: number;
	conversation_id: string;
	system_prompt: string;
	/** Host-owned PAOS Forge/Skill context; replaced by every refresh. */
	system_context?: string;
	/** Explicitly bound Core session id; opens that exact session or fails. */
	core_session_id?: string;
	/** One-time explicit migration for an unbound legacy Host conversation. */
	migration?: OpenMigration;
	tools: ToolDeclaration[];
	model: ModelConfig;
	/** Working directory for built-in coding tools and resource discovery. */
	cwd?: string;
	/** PAOS-owned agent configuration and session directory. */
	agent_dir?: string;
	/** Enable built-in coding tools in addition to Host tools. */
	coding_tools?: boolean;
}

export interface PromptMessage {
	type: "prompt";
	run_id: string;
	message: UserMessage;
}

export interface SteerMessage {
	type: "steer";
	run_id: string;
	input_id?: string;
	message: UserMessage;
}

export interface FollowUpMessage {
	type: "follow_up";
	run_id: string;
	message: UserMessage;
}

export interface CompactMessage {
	type: "compact";
	run_id: string;
	custom_instructions?: string;
}

export interface RefreshMessage {
	type: "refresh";
	/** Full replacement of the Host-owned system context section. */
	system_context?: string;
	/** Full replacement of the model-visible and executable tool set. */
	tools: ToolDeclaration[];
}

export interface SessionExportRequestMessage {
	type: "session_export";
	request_id: string;
	conversation_id: string;
	core_session_id: string;
	cursor?: string;
	max_entries?: number;
	max_bytes?: number;
}

export interface SessionExportResultMessage {
	type: "session_export_result";
	request_id: string;
	conversation_id: string;
	core_session_id: string;
	messages: HistoryMessage[];
	next_cursor: string | null;
}

export interface ToolResultWireMessage {
	type: "tool_result";
	run_id: string;
	tool_call_id: string;
	tool_name: string;
	content: ContentBlock[];
	is_error: boolean;
	details?: unknown;
}

export interface LocalToolAuthorizationMessage {
	type: "local_tool_authorization";
	run_id: string;
	tool_call_id: string;
	approved: boolean;
	approved_by?: string;
	reason?: string;
}

export interface AbortMessage {
	type: "abort";
	run_id: string;
}

export interface CloseMessage {
	type: "close";
}

export type IncomingMessage =
	| OpenMessage
	| PromptMessage
	| SteerMessage
	| FollowUpMessage
	| CompactMessage
	| RefreshMessage
	| SessionExportRequestMessage
	| ToolResultWireMessage
	| LocalToolAuthorizationMessage
	| LocalToolResultWireMessage
	| AbortMessage
	| CloseMessage;

export interface ReadyWireMessage {
	type: "ready";
	protocol_version: number;
	steering_receipts?: boolean;
}

export type InputStatusWireMessage = {
	type: "input_status";
	run_id: string;
	input_id: string;
} & (
	| { status: "applied"; message: UserMessage }
	| { status: "rejected" | "handled" | "invalidated" }
);

export interface OpenedWireMessage {
	type: "opened";
	conversation_id: string;
	core_session_id: string;
	session_source: "existing" | "created" | "migrated";
	migration?: MigrationMarker;
}

export interface TextDeltaWireMessage {
	type: "text_delta";
	run_id: string;
	delta: string;
}

export interface ThinkingDeltaWireMessage {
	type: "thinking_delta";
	run_id: string;
	delta: string;
}

export interface AssistantDisplayToolCall {
	id: string;
	name: string;
	arguments: Record<string, unknown>;
}

/**
 * Lightweight user-visible projection of one assistant message. It carries
 * display text, tool-call audit metadata, stop reason, usage, and errors, but
 * never the model-context thinking blocks or complete session history.
 */
export interface AssistantDisplayWireMessage {
	type: "assistant_display";
	run_id: string;
	text: string;
	stopReason: string;
	timestamp: number;
	toolCalls?: AssistantDisplayToolCall[];
	usage?: unknown;
	errorMessage?: string;
}

export interface ToolCallWireMessage {
	type: "tool_call";
	run_id: string;
	tool_call_id: string;
	name: string;
	arguments: Record<string, unknown>;
}

export interface LocalToolCallWireMessage {
	type: "local_tool_call";
	run_id: string;
	tool_call_id: string;
	name: string;
	arguments: Record<string, unknown>;
	mutating: boolean;
}

export interface LocalToolResultWireMessage {
	type: "local_tool_result";
	run_id: string;
	tool_call_id: string;
	name: string;
	arguments: Record<string, unknown>;
	content: ContentBlock[];
	is_error: boolean;
	approved_by?: string;
}

export interface RunSettledWireMessage {
	type: "run_settled";
	run_id: string;
	status: "completed" | "failed" | "aborted";
	error?: string;
}

export interface RetryWireMessage {
	type: "retry";
	run_id: string;
	status: "start" | "end";
	attempt?: number;
	maxAttempts?: number;
	delayMs?: number;
	success?: boolean;
	errorMessage?: string;
	finalError?: string;
}

export interface CompactionWireMessage {
	type: "compaction";
	run_id: string;
	status: "start" | "end";
	reason: "manual" | "threshold" | "overflow";
	aborted?: boolean;
	willRetry?: boolean;
	tokensBefore?: number;
	summary?: string;
	errorMessage?: string;
}

export interface QueueUpdateWireMessage {
	type: "queue_update";
	run_id: string;
	steering: string[];
	followUp: string[];
}

export interface ErrorWireMessage {
	type: "error";
	message: string;
	code?: string;
}

export type OutgoingMessage =
	| ReadyWireMessage
	| InputStatusWireMessage
	| OpenedWireMessage
	| TextDeltaWireMessage
	| ThinkingDeltaWireMessage
	| AssistantDisplayWireMessage
	| ToolCallWireMessage
	| LocalToolCallWireMessage
	| LocalToolResultWireMessage
	| RunSettledWireMessage
	| SessionExportResultMessage
	| RetryWireMessage
	| CompactionWireMessage
	| QueueUpdateWireMessage
	| ErrorWireMessage;

export class ProtocolError extends Error {}

export function decodeIncomingMessage(
	line: string,
	maxBytes: number = MAX_PROTOCOL_LINE_BYTES,
): IncomingMessage {
	const size = Buffer.byteLength(line, "utf8");
	if (size > maxBytes) {
		throw new ProtocolError(
			`protocol line is ${size} bytes, exceeding the ${maxBytes}-byte limit`,
		);
	}
	let parsed: unknown;
	try {
		parsed = JSON.parse(line);
	} catch (error) {
		throw new ProtocolError(`protocol line is not valid JSON: ${String(error)}`);
	}
	if (!isRecord(parsed) || typeof parsed.type !== "string") {
		throw new ProtocolError("protocol message must be a JSON object with a type");
	}
	switch (parsed.type) {
		case "open":
			return validateOpen(parsed);
		case "prompt":
			return validatePrompt(parsed);
		case "steer": {
			const inputId = parsed.input_id === undefined ? undefined : requiredString(parsed, "input_id");
			if (inputId?.trim() === "") throw new ProtocolError("input_id must not be blank");
			return {
				type: "steer",
				run_id: requiredString(parsed, "run_id"),
				message: validatePromptUser(parsed),
				...(inputId === undefined ? {} : { input_id: inputId }),
			};
		}
		case "follow_up":
			return { type: "follow_up", run_id: requiredString(parsed, "run_id"), message: validatePromptUser(parsed) };
		case "compact":
			if (
				parsed.custom_instructions !== undefined &&
				typeof parsed.custom_instructions !== "string"
			) {
				throw new ProtocolError("compact.custom_instructions must be a string");
			}
			return {
				type: "compact",
				run_id: requiredString(parsed, "run_id"),
				...(typeof parsed.custom_instructions === "string"
					? { custom_instructions: parsed.custom_instructions }
					: {}),
			};
		case "refresh":
			return validateRefresh(parsed);
		case "session_export":
			return validateSessionExportRequest(parsed);
		case "tool_result":
			return validateToolResult(parsed);
		case "local_tool_authorization":
			if (typeof parsed.approved !== "boolean") {
				throw new ProtocolError("local_tool_authorization.approved must be a boolean");
			}
			return {
				type: "local_tool_authorization",
				run_id: requiredString(parsed, "run_id"),
				tool_call_id: requiredString(parsed, "tool_call_id"),
				approved: parsed.approved,
				...(typeof parsed.approved_by === "string" ? { approved_by: parsed.approved_by } : {}),
				...(typeof parsed.reason === "string" ? { reason: parsed.reason } : {}),
			};
		case "local_tool_result":
			return validateLocalToolResult(parsed);
		case "abort":
			return {
				type: "abort",
				run_id: requiredString(parsed, "run_id"),
			};
		case "close":
			return { type: "close" };
		default:
			throw new ProtocolError(`unknown Host message type: ${parsed.type}`);
	}
}

export function encodeOutgoingMessage(
	message: OutgoingMessage,
	maxBytes: number = MAX_PROTOCOL_LINE_BYTES,
): string {
	const line = `${JSON.stringify(message)}\n`;
	const size = Buffer.byteLength(line, "utf8");
	if (size > maxBytes) {
		throw new ProtocolError(
			`outgoing protocol line is ${size} bytes, exceeding the ${maxBytes}-byte limit`,
		);
	}
	return line;
}

function validateOpen(value: Record<string, unknown>): OpenMessage {
	if (value.protocol_version !== PROTOCOL_VERSION) {
		throw new ProtocolError(
			`unsupported protocol_version ${String(value.protocol_version)}; expected ${PROTOCOL_VERSION}`,
		);
	}
	if ("history" in value) {
		throw new ProtocolError(
			"open.history is no longer supported; use open.migration.history for a one-time migration",
		);
	}
	const coreSessionId = value.core_session_id;
	if (
		coreSessionId !== undefined &&
		(typeof coreSessionId !== "string" || !coreSessionId)
	) {
		throw new ProtocolError("open.core_session_id must be a non-empty string");
	}
	let migration: OpenMigration | undefined;
	if (value.migration !== undefined) {
		if (coreSessionId !== undefined) {
			throw new ProtocolError(
				"open cannot combine core_session_id with migration history",
			);
		}
		migration = validateOpenMigration(value.migration);
	}
	const tools = value.tools;
	if (!Array.isArray(tools)) throw new ProtocolError("open.tools must be an array");
	const model = value.model;
	if (!isRecord(model)) throw new ProtocolError("open.model must be an object");
	if (typeof model.provider !== "string" || !model.provider) {
		throw new ProtocolError("open.model.provider must be a non-empty string");
	}
	if (typeof model.model !== "string" || !model.model) {
		throw new ProtocolError("open.model.model must be a non-empty string");
	}
	if (model.baseUrl !== undefined && typeof model.baseUrl !== "string") {
		throw new ProtocolError("open.model.baseUrl must be a string");
	}
	if (model.apiKeyEnv !== undefined && typeof model.apiKeyEnv !== "string") {
		throw new ProtocolError("open.model.apiKeyEnv must be a string");
	}
	if (model.fakeResponses !== undefined && !Array.isArray(model.fakeResponses)) {
		throw new ProtocolError("open.model.fakeResponses must be an array");
	}
	if (value.system_context !== undefined && typeof value.system_context !== "string") {
		throw new ProtocolError("open.system_context must be a string");
	}
	for (const field of ["cwd", "agent_dir"] as const) {
		if (value[field] !== undefined && (typeof value[field] !== "string" || !value[field])) {
			throw new ProtocolError(`open.${field} must be a non-empty string`);
		}
	}
	if (value.coding_tools !== undefined && typeof value.coding_tools !== "boolean") {
		throw new ProtocolError("open.coding_tools must be a boolean");
	}
	return {
		type: "open",
		protocol_version: PROTOCOL_VERSION,
		conversation_id: requiredString(value, "conversation_id"),
		system_prompt: typeof value.system_prompt === "string" ? value.system_prompt : fail("open.system_prompt must be a string"),
		...(typeof value.system_context === "string" ? { system_context: value.system_context } : {}),
		...(typeof value.core_session_id === "string"
			? { core_session_id: value.core_session_id }
			: {}),
		...(migration === undefined ? {} : { migration }),
		...(typeof value.cwd === "string" ? { cwd: value.cwd } : {}),
		...(typeof value.agent_dir === "string" ? { agent_dir: value.agent_dir } : {}),
		...(typeof value.coding_tools === "boolean" ? { coding_tools: value.coding_tools } : {}),
		tools: tools.map((entry) => validateToolDeclaration(entry)),
		model: model as unknown as ModelConfig,
	};
}

function validateOpenMigration(value: unknown): OpenMigration {
	if (!isRecord(value)) throw new ProtocolError("open.migration must be an object");
	const source = requiredString(value, "source");
	const version = value.version;
	if (typeof version !== "number" || !Number.isInteger(version) || version < 1) {
		throw new ProtocolError("open.migration.version must be a positive integer");
	}
	if (!Array.isArray(value.history)) {
		throw new ProtocolError("open.migration.history must be an array");
	}
	return {
		source,
		version,
		history: value.history.map((entry) => validateHistoryMessage(entry)),
	};
}

function validateRefresh(value: Record<string, unknown>): RefreshMessage {
	if (value.system_context !== undefined && typeof value.system_context !== "string") {
		throw new ProtocolError("refresh.system_context must be a string");
	}
	const tools = value.tools;
	if (!Array.isArray(tools)) {
		throw new ProtocolError("refresh.tools must be an array");
	}
	const declarations = tools.map((entry) => validateToolDeclaration(entry));
	const names = new Set<string>();
	for (const declaration of declarations) {
		if (names.has(declaration.name)) {
			throw new ProtocolError(`duplicate tool declaration: ${declaration.name}`);
		}
		names.add(declaration.name);
	}
	return {
		type: "refresh",
		...(typeof value.system_context === "string" ? { system_context: value.system_context } : {}),
		tools: declarations,
	};
}

function validateSessionExportRequest(
	value: Record<string, unknown>,
): SessionExportRequestMessage {
	if (
		value.cursor !== undefined &&
		(typeof value.cursor !== "string" || !value.cursor)
	) {
		throw new ProtocolError("session_export.cursor must be a non-empty string");
	}
	for (const field of ["max_entries", "max_bytes"] as const) {
		const item = value[field];
		if (
			item !== undefined &&
			(typeof item !== "number" || !Number.isInteger(item) || item < 1)
		) {
			throw new ProtocolError(`session_export.${field} must be a positive integer`);
		}
	}
	return {
		type: "session_export",
		request_id: requiredString(value, "request_id"),
		conversation_id: requiredString(value, "conversation_id"),
		core_session_id: requiredString(value, "core_session_id"),
		...(typeof value.cursor === "string" ? { cursor: value.cursor } : {}),
		...(typeof value.max_entries === "number" ? { max_entries: value.max_entries } : {}),
		...(typeof value.max_bytes === "number" ? { max_bytes: value.max_bytes } : {}),
	};
}

function validatePromptUser(value: Record<string, unknown>): UserMessage {
	const message = validateHistoryMessage(value.message);
	if (message.role !== "user") {
		throw new ProtocolError("prompt.message must be a user message");
	}
	return message;
}

function validatePrompt(value: Record<string, unknown>): PromptMessage {
	return {
		type: "prompt",
		run_id: requiredString(value, "run_id"),
		message: validatePromptUser(value),
	};
}

function validateToolResult(value: Record<string, unknown>): ToolResultWireMessage {
	if (!Array.isArray(value.content)) {
		throw new ProtocolError("tool_result.content must be an array");
	}
	if (typeof value.is_error !== "boolean") {
		throw new ProtocolError("tool_result.is_error must be a boolean");
	}
	return {
		type: "tool_result",
		run_id: requiredString(value, "run_id"),
		tool_call_id: requiredString(value, "tool_call_id"),
		tool_name: requiredString(value, "tool_name"),
		content: value.content.map((block) => validateContentBlock(block)),
		is_error: value.is_error,
		details: value.details,
	};
}

function validateLocalToolResult(value: Record<string, unknown>): LocalToolResultWireMessage {
	if (!Array.isArray(value.content)) throw new ProtocolError("local_tool_result.content must be an array");
	if (typeof value.is_error !== "boolean") throw new ProtocolError("local_tool_result.is_error must be a boolean");
	if (!isRecord(value.arguments)) throw new ProtocolError("local_tool_result.arguments must be an object");
	return {
		type: "local_tool_result",
		run_id: requiredString(value, "run_id"),
		tool_call_id: requiredString(value, "tool_call_id"),
		name: requiredString(value, "name"),
		arguments: value.arguments,
		content: value.content.map((block) => validateContentBlock(block)),
		is_error: value.is_error,
		...(typeof value.approved_by === "string" ? { approved_by: value.approved_by } : {}),
	};
}

export function validateHistoryMessage(value: unknown): HistoryMessage {
	if (!isRecord(value)) throw new ProtocolError("history message must be an object");
	const role = value.role;
	if (
		role !== "user" &&
		role !== "assistant" &&
		role !== "toolResult" &&
		role !== "compactionSummary"
	) {
		throw new ProtocolError(`unsupported history message role: ${String(role)}`);
	}
	if (typeof value.timestamp !== "number") {
		throw new ProtocolError("history message timestamp must be a number");
	}
	if (role === "compactionSummary") {
		if (typeof value.summary !== "string" || !value.summary) {
			throw new ProtocolError("compactionSummary.summary must be a non-empty string");
		}
		if (typeof value.tokensBefore !== "number") {
			throw new ProtocolError("compactionSummary.tokensBefore must be a number");
		}
		return {
			role,
			summary: value.summary,
			tokensBefore: value.tokensBefore,
			timestamp: value.timestamp,
		};
	}
	if (!Array.isArray(value.content)) {
		throw new ProtocolError("history message content must be an array");
	}
	if (role === "user") {
		return {
			role,
			content: value.content.map((block) => validateContentBlock(block)),
			timestamp: value.timestamp,
		};
	}
	if (role === "assistant") {
		return {
			role,
			content: value.content.map((block) => validateAssistantBlock(block)),
			stopReason: typeof value.stopReason === "string" ? value.stopReason : "stop",
			timestamp: value.timestamp,
			...(typeof value.errorMessage === "string" ? { errorMessage: value.errorMessage } : {}),
			...(typeof value.api === "string" ? { api: value.api } : {}),
			...(typeof value.provider === "string" ? { provider: value.provider } : {}),
			...(typeof value.model === "string" ? { model: value.model } : {}),
			...(value.usage === undefined ? {} : { usage: value.usage }),
		};
	}
	if (!Array.isArray(value.content)) {
		throw new ProtocolError("toolResult.content must be an array");
	}
	return {
		role,
		toolCallId: requiredString(value, "toolCallId"),
		toolName: requiredString(value, "toolName"),
		content: value.content.map((block) => validateContentBlock(block)),
		isError: typeof value.isError === "boolean" ? value.isError : fail("toolResult.isError must be a boolean"),
		timestamp: value.timestamp,
		details: value.details,
	};
}

function validateToolDeclaration(value: unknown): ToolDeclaration {
	if (!isRecord(value)) throw new ProtocolError("tool declaration must be an object");
	if (!isRecord(value.parameters)) {
		throw new ProtocolError("tool declaration parameters must be an object");
	}
	return {
		name: requiredString(value, "name"),
		description: typeof value.description === "string" ? value.description : "",
		parameters: value.parameters,
	};
}

function validateAssistantBlock(value: unknown): AssistantContent {
	if (!isRecord(value) || typeof value.type !== "string") {
		throw new ProtocolError("assistant content block must be an object with a type");
	}
	if (value.type === "text") {
		return validateTextBlock(value);
	}
	if (value.type === "thinking") {
		return {
			type: "thinking",
			thinking: typeof value.thinking === "string" ? value.thinking : fail("thinking.thinking must be a string"),
		};
	}
	if (value.type === "toolCall") {
		if (!isRecord(value.arguments)) {
			throw new ProtocolError("toolCall.arguments must be an object");
		}
		return {
			type: "toolCall",
			id: requiredString(value, "id"),
			name: requiredString(value, "name"),
			arguments: value.arguments,
		};
	}
	throw new ProtocolError(`unsupported assistant content block: ${value.type}`);
}

function validateTextBlock(value: unknown): TextBlock {
	if (!isRecord(value) || value.type !== "text") {
		throw new ProtocolError("text content block must have type 'text'");
	}
	return { type: "text", text: requiredString(value, "text") };
}

function validateContentBlock(value: unknown): ContentBlock {
	if (!isRecord(value) || typeof value.type !== "string") {
		throw new ProtocolError("message content block must be an object with a type");
	}
	if (value.type === "text") {
		return validateTextBlock(value);
	}
	if (value.type === "image") {
		return {
			type: "image",
			data: requiredString(value, "data"),
			mimeType: requiredString(value, "mimeType"),
		};
	}
	throw new ProtocolError("message content supports text and image blocks only");
}

function requiredString(value: Record<string, unknown>, field: string): string {
	const item = value[field];
	if (typeof item !== "string" || !item) {
		throw new ProtocolError(`${field} must be a non-empty string`);
	}
	return item;
}

function isRecord(value: unknown): value is Record<string, unknown> {
	return typeof value === "object" && value !== null && !Array.isArray(value);
}

function fail(message: string): never {
	throw new ProtocolError(message);
}
