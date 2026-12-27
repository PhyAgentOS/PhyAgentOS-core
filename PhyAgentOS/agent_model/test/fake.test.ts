import assert from "node:assert/strict";
import test from "node:test";
import { fakeResponseToAssistantMessage } from "../src/fake.ts";

test("fake responses map thinking, text, tool calls and errors", () => {
	const thinking = fakeResponseToAssistantMessage({
		thinking: "considering",
		text: "hello",
	});
	assert.equal(thinking.stopReason, "stop");
	assert.deepEqual(thinking.content, [
		{ type: "thinking", thinking: "considering" },
		{ type: "text", text: "hello" },
	]);

	const call = fakeResponseToAssistantMessage({
		toolCalls: [{ id: "call-1", name: "echo", arguments: { text: "hi" } }],
	});
	assert.equal(call.stopReason, "toolUse");
	assert.deepEqual(call.content[0], {
		type: "toolCall",
		id: "call-1",
		name: "echo",
		arguments: { text: "hi" },
	});

	const failed = fakeResponseToAssistantMessage({
		stopReason: "error",
		errorMessage: "provider exploded",
	});
	assert.equal(failed.stopReason, "error");
	assert.equal(failed.errorMessage, "provider exploded");
});
