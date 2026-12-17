/**
 * Context compaction adapted from pi's coding-agent compaction core.
 *
 * Source: pi/packages/coding-agent/src/core/compaction/{compaction.ts,utils.ts}
 * (earendil-works/pi, MIT). PAOS keeps a linear Host history instead of pi's
 * session-entry tree, so cut points are found directly over message indexes.
 * Session branches, extensions, and coding-agent file tracking are not ported.
 */

import {
	contentText,
	normalizeContext,
	type AssistantMessage,
	type Message,
	type ModelConfig,
	type ModelRuntime,
	type SystemMessage,
	type Usage,
} from "@paos/agent-model";
import type { CompactionSummaryHistoryMessage } from "./protocol.ts";

export type CoreMessage = Message | CompactionSummaryHistoryMessage;

export const COMPACTION_SUMMARY_PREFIX =
	"The conversation history before this point was compacted into the following summary:\n\n<summary>\n";
export const COMPACTION_SUMMARY_SUFFIX = "\n</summary>";

export interface CompactionSettings {
	enabled: boolean;
	reserveTokens: number;
	keepRecentTokens: number;
}

export const DEFAULT_COMPACTION_SETTINGS: CompactionSettings = {
	enabled: true,
	reserveTokens: 16384,
	keepRecentTokens: 20000,
};

export function resolveCompactionSettings(
	config: Pick<ModelConfig, "reserveTokens" | "keepRecentTokens">,
): CompactionSettings {
	return {
		enabled: true,
		reserveTokens: config.reserveTokens ?? DEFAULT_COMPACTION_SETTINGS.reserveTokens,
		keepRecentTokens:
			config.keepRecentTokens ?? DEFAULT_COMPACTION_SETTINGS.keepRecentTokens,
	};
}

/** Convert PAOS history messages into pi-ai model messages. */
export function toLlmMessages(messages: CoreMessage[]): Message[] {
	const llm: Message[] = [];
	for (const message of messages) {
		if (message.role === "compactionSummary") {
			llm.push({
				role: "user",
				content: [
					{
						type: "text",
						text: COMPACTION_SUMMARY_PREFIX + message.summary + COMPACTION_SUMMARY_SUFFIX,
					},
				],
				timestamp: message.timestamp,
			});
			continue;
		}
		llm.push(message);
	}
	return llm;
}

// ============================================================================
// Token estimation (pi compaction heuristic: chars / 4)
// ============================================================================

export interface ContextUsageEstimate {
	tokens: number;
	usageTokens: number;
	trailingTokens: number;
	lastUsageIndex: number | null;
}

const ESTIMATED_IMAGE_CHARS = 4800;

function estimateTextAndImageContentChars(
	content: string | Array<{ type: string; text?: string }>,
): number {
	if (typeof content === "string") return content.length;
	let chars = 0;
	for (const block of content) {
		if (block.type === "text" && block.text) chars += block.text.length;
		else if (block.type === "image") chars += ESTIMATED_IMAGE_CHARS;
	}
	return chars;
}

export function estimateTokens(message: CoreMessage): number {
	let chars = 0;
	switch (message.role) {
		case "system": {
			const system = message as SystemMessage;
			chars = estimateTextAndImageContentChars(
				system.content as string | Array<{ type: string; text?: string }>,
			);
			if (system.sections) {
				for (const section of Object.values(system.sections)) {
					if (section) chars += section.length;
				}
			}
			if (system.toolsAdded) chars += JSON.stringify(system.toolsAdded).length;
			return Math.ceil(chars / 4);
		}
		case "user": {
			chars = estimateTextAndImageContentChars(
				message.content as string | Array<{ type: string; text?: string }>,
			);
			return Math.ceil(chars / 4);
		}
		case "assistant": {
			for (const block of message.content) {
				if (block.type === "text") chars += block.text.length;
				else if (block.type === "thinking") chars += block.thinking.length;
				else if (block.type === "toolCall") {
					chars += block.name.length + JSON.stringify(block.arguments).length;
				}
			}
			return Math.ceil(chars / 4);
		}
		case "toolResult": {
			chars = estimateTextAndImageContentChars(
				message.content as string | Array<{ type: string; text?: string }>,
			);
			return Math.ceil(chars / 4);
		}
		case "compactionSummary": {
			return Math.ceil(message.summary.length / 4);
		}
	}
	return 0;
}

function calculateContextTokens(usage: Usage): number {
	return usage.totalTokens || usage.input + usage.output + usage.cacheRead + usage.cacheWrite;
}

function getAssistantUsage(message: CoreMessage): Usage | undefined {
	if (message.role === "assistant") {
		const assistant = message as AssistantMessage;
		if (
			assistant.stopReason !== "aborted" &&
			assistant.stopReason !== "error" &&
			assistant.usage &&
			calculateContextTokens(assistant.usage) > 0
		) {
			return assistant.usage;
		}
	}
	return undefined;
}

function getLastAssistantUsageInfo(
	messages: CoreMessage[],
): { usage: Usage; index: number } | undefined {
	for (let i = messages.length - 1; i >= 0; i--) {
		const usage = getAssistantUsage(messages[i]!);
		if (usage) return { usage, index: i };
	}
	return undefined;
}

export function estimateContextTokens(messages: CoreMessage[]): ContextUsageEstimate {
	const usageInfo = getLastAssistantUsageInfo(messages);
	let lastCompactionTimestamp = Number.NEGATIVE_INFINITY;
	for (let i = messages.length - 1; i >= 0; i--) {
		const message = messages[i]!;
		if (message.role === "compactionSummary") {
			lastCompactionTimestamp = message.timestamp;
			break;
		}
	}
	// Assistant usage captured before the latest compaction describes the old
	// pre-compaction context, even when that message is kept after the summary.
	if (usageInfo) {
		const usageMessage = messages[usageInfo.index]!;
		const usageIsFresh =
			usageMessage.role === "assistant" &&
			usageMessage.timestamp >= lastCompactionTimestamp;
		if (usageIsFresh) {
			const usageTokens = calculateContextTokens(usageInfo.usage);
			let trailingTokens = 0;
			for (let i = usageInfo.index + 1; i < messages.length; i++) {
				trailingTokens += estimateTokens(messages[i]!);
			}
			return {
				tokens: usageTokens + trailingTokens,
				usageTokens,
				trailingTokens,
				lastUsageIndex: usageInfo.index,
			};
		}
	}
	let tokens = 0;
	for (const message of messages) tokens += estimateTokens(message);
	return { tokens, usageTokens: 0, trailingTokens: tokens, lastUsageIndex: null };
}

export function shouldCompact(
	contextTokens: number,
	contextWindow: number,
	settings: CompactionSettings,
): boolean {
	if (!settings.enabled) return false;
	return contextTokens > contextWindow - settings.reserveTokens;
}

// ============================================================================
// Cut point detection
// ============================================================================

function isCutPointMessage(message: CoreMessage): boolean {
	return message.role === "user" || message.role === "assistant";
}

function isTurnStartMessage(message: CoreMessage): boolean {
	return message.role === "user";
}

function findValidCutPoints(
	messages: CoreMessage[],
	startIndex: number,
	endIndex: number,
): number[] {
	const cutPoints: number[] = [];
	for (let i = startIndex; i < endIndex; i++) {
		const message = messages[i]!;
		if (message.role !== "compactionSummary" && isCutPointMessage(message)) {
			cutPoints.push(i);
		}
	}
	return cutPoints;
}

export function findTurnStartIndex(
	messages: CoreMessage[],
	messageIndex: number,
	startIndex: number,
): number {
	for (let i = messageIndex; i >= startIndex; i--) {
		if (isTurnStartMessage(messages[i]!)) return i;
	}
	return -1;
}

export interface CutPointResult {
	firstKeptEntryIndex: number;
	turnStartIndex: number;
	isSplitTurn: boolean;
}

export function findCutPoint(
	messages: CoreMessage[],
	startIndex: number,
	endIndex: number,
	keepRecentTokens: number,
): CutPointResult {
	const cutPoints = findValidCutPoints(messages, startIndex, endIndex);
	if (cutPoints.length === 0) {
		return { firstKeptEntryIndex: startIndex, turnStartIndex: -1, isSplitTurn: false };
	}
	let accumulatedTokens = 0;
	let cutIndex = cutPoints[0]!;
	for (let i = endIndex - 1; i >= startIndex; i--) {
		const messageTokens = estimateTokens(messages[i]!);
		if (messageTokens === 0) continue;
		accumulatedTokens += messageTokens;
		if (accumulatedTokens >= keepRecentTokens) {
			cutIndex = cutPoints.find((candidate) => candidate >= i) ?? cutPoints[cutPoints.length - 1]!;
			break;
		}
	}
	const cutMessage = messages[cutIndex]!;
	const startsTurn = isTurnStartMessage(cutMessage);
	const turnStartIndex = startsTurn ? -1 : findTurnStartIndex(messages, cutIndex, startIndex);
	return {
		firstKeptEntryIndex: cutIndex,
		turnStartIndex,
		isSplitTurn: !startsTurn && turnStartIndex !== -1,
	};
}

// ============================================================================
// Summarization
// ============================================================================

const SUMMARIZATION_SYSTEM_PROMPT = `You are a context summarization assistant. Your task is to read a conversation between a user and an AI assistant, then produce a structured summary following the exact format specified.

Do NOT continue the conversation. Do NOT respond to any questions in the conversation. ONLY output the structured summary.`;

const SUMMARIZATION_PROMPT = `The messages above are a conversation to summarize. Create a structured context checkpoint summary that another LLM will use to continue the work.

Use this EXACT format:

## Goal
[What is the user trying to accomplish? Can be multiple items if the session covers different tasks.]

## Constraints & Preferences
- [Any constraints, preferences, or requirements mentioned by user]
- [Or "(none)" if none were mentioned]

## Progress
### Done
- [x] [Completed tasks/changes]

### In Progress
- [ ] [Current work]

### Blocked
- [Issues preventing progress, if any]

## Key Decisions
- **[Decision]**: [Brief rationale]

## Next Steps
1. [Ordered list of what should happen next]

## Critical Context
- [Any data, examples, or references needed to continue]
- [Or "(none)" if not applicable]

Keep each section concise. Preserve exact file paths, function names, and error messages.`;

const UPDATE_SUMMARIZATION_INSTRUCTIONS = `Update the existing structured summary with new information. RULES:
- PRESERVE all existing information from the previous summary
- ADD new progress, decisions, and context from the new messages
- UPDATE the Progress section: move items from "In Progress" to "Done" when completed
- UPDATE "Next Steps" based on what was accomplished
- PRESERVE exact file paths, function names, and error messages
- If something is no longer relevant, you may remove it

Use this EXACT format:

## Goal
[Preserve existing goals, add new ones if the task expanded]

## Constraints & Preferences
- [Preserve existing, add new ones discovered]

## Progress
### Done
- [x] [Include previously done items AND newly completed items]

### In Progress
- [ ] [Current work - update based on progress]

### Blocked
- [Current blockers - remove if resolved]

## Key Decisions
- **[Decision]**: [Brief rationale] (preserve all previous, add new)

## Next Steps
1. [Update based on current state]

## Critical Context
- [Preserve important context, add new if needed]

Keep each section concise. Preserve exact file paths, function names, and error messages.`;

const UPDATE_SUMMARIZATION_PROMPT = `The messages above are NEW conversation messages to incorporate into the existing summary provided in <previous-summary> tags.

${UPDATE_SUMMARIZATION_INSTRUCTIONS}`;

const TURN_PREFIX_SUMMARIZATION_PROMPT = `The messages above are earlier context from an ongoing conversation. Later messages are stored separately and do not need to be reconstructed.

Create a concise checkpoint of the user's request and the progress shown above. This checkpoint will be placed before the later messages so the conversation can continue with the necessary context.

## Original Request
[What did the user ask for?]

## Progress So Far
- [Key decisions and work completed in these messages]

## Context Needed to Continue
- [Information from these messages needed to understand the later work]

Only summarize information explicitly present above. Do not infer or recreate later messages.`;

/** Maximum characters for a tool result in serialized summaries. */
const TOOL_RESULT_MAX_CHARS = 2000;

function isHighSurrogate(code: number): boolean {
	return code >= 0xd800 && code <= 0xdbff;
}

function isLowSurrogate(code: number): boolean {
	return code >= 0xdc00 && code <= 0xdfff;
}

function sliceHead(text: string, maxUnits: number): string {
	const end = Math.max(0, maxUnits);
	return isHighSurrogate(text.charCodeAt(end - 1)) && isLowSurrogate(text.charCodeAt(end))
		? text.slice(0, end - 1)
		: text.slice(0, end);
}

function truncateForSummary(text: string, maxChars: number): string {
	if (text.length <= maxChars) return text;
	const truncatedChars = text.length - maxChars;
	return `${sliceHead(text, maxChars)}\n\n[... ${truncatedChars} more characters truncated]`;
}

/** Serialize LLM messages to text for one summarization request. */
export function serializeConversation(messages: Message[]): string {
	const parts: string[] = [];
	for (const msg of messages) {
		if (msg.role === "user") {
			const content = contentText(msg.content, "");
			if (content) parts.push(`[User]: ${content}`);
		} else if (msg.role === "assistant") {
			const toolCalls: string[] = [];
			for (const block of msg.content) {
				if (block.type === "toolCall") {
					const args = block.arguments as Record<string, unknown>;
					const argsStr = Object.entries(args)
						.map(([key, value]) => `${key}=${JSON.stringify(value)}`)
						.join(", ");
					toolCalls.push(`${block.name}(${argsStr})`);
				}
			}
			if (msg.content.some((block) => block.type === "text")) {
				parts.push(`[Assistant]: ${contentText(msg.content)}`);
			}
			if (toolCalls.length > 0) {
				parts.push(`[Assistant tool calls]: ${toolCalls.join("; ")}`);
			}
		} else if (msg.role === "toolResult") {
			const content = contentText(msg.content, "");
			if (content) {
				parts.push(`[Tool result]: ${truncateForSummary(content, TOOL_RESULT_MAX_CHARS)}`);
			}
		}
	}
	return parts.join("\n\n");
}

/** Returns an error when a summarization response cannot be persisted. */
export function getSummarizationFailure(
	response: AssistantMessage,
	label: string,
): string | undefined {
	if (response.stopReason === "error") {
		return `${label} failed: ${response.errorMessage || "Unknown error"}`;
	}
	if (response.stopReason === "length") {
		return `${label} failed: generation hit the token cap and the summary is incomplete`;
	}
	if (response.stopReason === "aborted") {
		return `${label} failed: aborted`;
	}
	return undefined;
}

function buildSummarizationContext(promptText: string) {
	return normalizeContext({
		systemPrompt: SUMMARIZATION_SYSTEM_PROMPT,
		messages: [
			{
				role: "user",
				content: [{ type: "text", text: promptText }],
				timestamp: Date.now(),
			},
		],
	});
}

async function completeSummary(
	runtime: ModelRuntime,
	context: ReturnType<typeof buildSummarizationContext>,
	signal: AbortSignal | undefined,
	label: string,
): Promise<string> {
	const stream = await runtime.streamFn(
		runtime.model,
		context,
		signal === undefined ? { cacheRetention: "none" } : { cacheRetention: "none", signal },
	);
	const response = await stream.result();
	const failure = getSummarizationFailure(response, label);
	if (failure) throw new Error(failure);
	if (response.content.some((block) => block.type === "toolCall")) {
		throw new Error(`${label} attempted to call a tool`);
	}
	return contentText(response.content);
}

async function generateSummary(
	messages: CoreMessage[],
	runtime: ModelRuntime,
	previousSummary: string | undefined,
	signal: AbortSignal | undefined,
): Promise<string> {
	const basePrompt = previousSummary ? UPDATE_SUMMARIZATION_PROMPT : SUMMARIZATION_PROMPT;
	const conversationText = serializeConversation(toLlmMessages(messages));
	let promptText = `<conversation>\n${conversationText}\n</conversation>\n\n`;
	if (previousSummary) {
		promptText += `<previous-summary>\n${previousSummary}\n</previous-summary>\n\n`;
	}
	promptText += basePrompt;
	return completeSummary(
		runtime,
		buildSummarizationContext(promptText),
		signal,
		"Summarization",
	);
}

async function generateTurnPrefixSummary(
	messages: CoreMessage[],
	runtime: ModelRuntime,
	signal: AbortSignal | undefined,
): Promise<string> {
	const conversationText = serializeConversation(toLlmMessages(messages));
	const promptText = `# Conversation\n${conversationText}\n\n# Instructions\n${TURN_PREFIX_SUMMARIZATION_PROMPT}`;
	return completeSummary(
		runtime,
		buildSummarizationContext(promptText),
		signal,
		"Turn prefix summarization",
	);
}

// ============================================================================
// Preparation and compaction
// ============================================================================

export interface CompactionPreparation {
	firstKeptIndex: number;
	messagesToSummarize: CoreMessage[];
	turnPrefixMessages: CoreMessage[];
	isSplitTurn: boolean;
	previousSummary?: string;
}

export function prepareCompaction(
	conversation: CoreMessage[],
	settings: CompactionSettings,
): CompactionPreparation | undefined {
	let previousIndex = -1;
	for (let i = conversation.length - 1; i >= 0; i--) {
		if (conversation[i]!.role === "compactionSummary") {
			previousIndex = i;
			break;
		}
	}
	const previousSummary =
		previousIndex >= 0
			? (conversation[previousIndex] as CompactionSummaryHistoryMessage).summary
			: undefined;
	const boundaryStart = previousIndex + 1;
	const boundaryEnd = conversation.length;
	if (boundaryStart >= boundaryEnd) return undefined;

	const cutPoint = findCutPoint(
		conversation,
		boundaryStart,
		boundaryEnd,
		settings.keepRecentTokens,
	);
	const historyEnd = cutPoint.isSplitTurn
		? cutPoint.turnStartIndex
		: cutPoint.firstKeptEntryIndex;
	const messagesToSummarize = conversation
		.slice(boundaryStart, historyEnd)
		.filter((message) => message.role !== "compactionSummary");
	const turnPrefixMessages = cutPoint.isSplitTurn
		? conversation
				.slice(cutPoint.turnStartIndex, cutPoint.firstKeptEntryIndex)
				.filter((message) => message.role !== "compactionSummary")
		: [];
	if (messagesToSummarize.length === 0 && turnPrefixMessages.length === 0) {
		return undefined;
	}
	return {
		firstKeptIndex: cutPoint.firstKeptEntryIndex,
		messagesToSummarize,
		turnPrefixMessages,
		isSplitTurn: cutPoint.isSplitTurn,
		...(previousSummary === undefined ? {} : { previousSummary }),
	};
}

async function compact(
	preparation: CompactionPreparation,
	runtime: ModelRuntime,
	signal: AbortSignal | undefined,
): Promise<string> {
	const {
		messagesToSummarize,
		turnPrefixMessages,
		isSplitTurn,
		previousSummary,
	} = preparation;
	if (isSplitTurn && turnPrefixMessages.length > 0) {
		let historyText = previousSummary ?? "No prior history.";
		if (messagesToSummarize.length > 0) {
			historyText = await generateSummary(
				messagesToSummarize,
				runtime,
				previousSummary,
				signal,
			);
		}
		const turnPrefixText = await generateTurnPrefixSummary(
			turnPrefixMessages,
			runtime,
			signal,
		);
		return `${historyText}\n\n---\n\n**Turn Context (split turn):**\n\n${turnPrefixText}`;
	}
	return generateSummary(messagesToSummarize, runtime, previousSummary, signal);
}

/**
 * Replace older messages with one Pi-format compactionSummary message when the
 * caller has already decided to compact. Returns undefined when there is
 * nothing useful to compact.
 */
export async function compactHistory(
	messages: CoreMessage[],
	runtime: ModelRuntime,
	settings: CompactionSettings,
	signal?: AbortSignal,
): Promise<CoreMessage[] | undefined> {
	const systemMessages: SystemMessage[] = [];
	const conversation: CoreMessage[] = [];
	for (const message of messages) {
		if (message.role === "system") systemMessages.push(message);
		else conversation.push(message);
	}
	const preparation = prepareCompaction(conversation, settings);
	if (!preparation) return undefined;
	const tokensBefore = estimateContextTokens(messages).tokens;
	const summary = await compact(preparation, runtime, signal);
	const summaryMessage: CompactionSummaryHistoryMessage = {
		role: "compactionSummary",
		summary,
		tokensBefore,
		timestamp: Date.now(),
	};
	return [...systemMessages, summaryMessage, ...conversation.slice(preparation.firstKeptIndex)];
}
