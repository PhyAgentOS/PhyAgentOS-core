/** Host/Core JSONL protocol types and validation. */

import type { ModelConfig } from "@paos/agent-model";

export type { FakeResponse, ModelConfig } from "@paos/agent-model";

export const PROTOCOL_VERSION = 1;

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

export interface ToolCallBlock {
	type: "toolCall";
	id: string;
	name: string;
	arguments: Record<string, unknown>;
}

export type AssistantContent = TextBlock | ToolCallBlock;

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

export interface OpenMessage {
	type: "open";
	protocol_version: number;
	conversation_id: string;
	system_prompt: string;
	/** Host-owned PAOS Forge/Skill context; replaced by every refresh. */
	system_context?: string;
	history: HistoryMessage[];
	tools: ToolDeclaration[];
	model: ModelConfig;
}

export interface PromptMessage {
	type: "prompt";
	run_id: string;
	message: UserMessage;
}

export interface RefreshMessage {
	type: "refresh";
	/** Full replacement of the Host-owned system context section. */
	system_context?: string;
	/** Full replacement of the model-visible and executable tool set. */
	tools: ToolDeclaration[];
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
	| RefreshMessage
	| ToolResultWireMessage
	| AbortMessage
	| CloseMessage;

export interface ReadyWireMessage {
	type: "ready";
	protocol_version: number;
}

export interface OpenedWireMessage {
	type: "opened";
	conversation_id: string;
}

export interface TextDeltaWireMessage {
	type: "text_delta";
	run_id: string;
	delta: string;
}

export interface MessageWireMessage {
	type: "message";
	run_id: string;
	message: AssistantMessage;
}

export interface ToolCallWireMessage {
	type: "tool_call";
	run_id: string;
	tool_call_id: string;
	name: string;
	arguments: Record<string, unknown>;
}

export interface RunSettledWireMessage {
	type: "run_settled";
	run_id: string;
	status: "completed" | "failed" | "aborted";
	error?: string;
}

/** Replacement history after older messages were summarized and compacted. */
export interface HistoryCompactedWireMessage {
	type: "history_compacted";
	run_id: string;
	messages: HistoryMessage[];
}

export interface ErrorWireMessage {
	type: "error";
	message: string;
	code?: string;
}

export type OutgoingMessage =
	| ReadyWireMessage
	| OpenedWireMessage
	| TextDeltaWireMessage
	| MessageWireMessage
	| ToolCallWireMessage
	| RunSettledWireMessage
	| HistoryCompactedWireMessage
	| ErrorWireMessage;

export class ProtocolError extends Error {}

export function decodeIncomingMessage(line: string): IncomingMessage {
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
		case "refresh":
			return validateRefresh(parsed);
		case "tool_result":
			return validateToolResult(parsed);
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

export function encodeOutgoingMessage(message: OutgoingMessage): string {
	return `${JSON.stringify(message)}\n`;
}

function validateOpen(value: Record<string, unknown>): OpenMessage {
	if (value.protocol_version !== PROTOCOL_VERSION) {
		throw new ProtocolError(
			`unsupported protocol_version ${String(value.protocol_version)}; expected ${PROTOCOL_VERSION}`,
		);
	}
	const history = value.history;
	if (!Array.isArray(history)) throw new ProtocolError("open.history must be an array");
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
	return {
		type: "open",
		protocol_version: PROTOCOL_VERSION,
		conversation_id: requiredString(value, "conversation_id"),
		system_prompt: typeof value.system_prompt === "string" ? value.system_prompt : fail("open.system_prompt must be a string"),
		...(typeof value.system_context === "string" ? { system_context: value.system_context } : {}),
		history: history.map((entry) => validateHistoryMessage(entry)),
		tools: tools.map((entry) => validateToolDeclaration(entry)),
		model: model as unknown as ModelConfig,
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

function validatePrompt(value: Record<string, unknown>): PromptMessage {
	const message = validateHistoryMessage(value.message);
	if (message.role !== "user") {
		throw new ProtocolError("prompt.message must be a user message");
	}
	return {
		type: "prompt",
		run_id: requiredString(value, "run_id"),
		message,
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
			errorMessage: typeof value.errorMessage === "string" ? value.errorMessage : undefined,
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
