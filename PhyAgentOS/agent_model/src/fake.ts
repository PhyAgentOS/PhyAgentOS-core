/** Conversion from PAOS fake-model scripts to PAOS model runtime faux assistant messages. */

import {
	fauxAssistantMessage,
	fauxText,
	fauxThinking,
	fauxToolCall,
	type AssistantMessage,
	type FauxContentBlock,
	type JsonObject,
	type StopReason,
} from "./runtime/ai/index.ts";
import type { FakeResponse } from "./config.ts";

export function fakeResponseToAssistantMessage(
	response: FakeResponse,
): AssistantMessage {
	if (response.stopReason === "error" || response.errorMessage) {
		return fauxAssistantMessage([], {
			stopReason: "error",
			errorMessage: response.errorMessage ?? "fake model error",
		});
	}
	const content: FauxContentBlock[] = [];
	if (response.thinking) content.push(fauxThinking(response.thinking));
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
