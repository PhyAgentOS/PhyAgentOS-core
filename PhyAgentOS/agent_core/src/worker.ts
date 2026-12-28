/** Node entry point for one long-lived PAOS agent Core process. */

import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { setEmbeddedQuickJSWasmPath } from "./runtime/coding-agent/config.ts";
import { createAgentCore } from "./loop.ts";
import {
	decodeIncomingMessage,
	encodeOutgoingMessage,
	MAX_PROTOCOL_LINE_BYTES,
	type OutgoingMessage,
	PROTOCOL_VERSION,
	ProtocolError,
} from "./protocol.ts";

let shuttingDown = false;

// The esbuild bundle places wasm assets next to worker.mjs. Unbundled builds
// have no sibling wasm and keep the runtime package's normal asset resolution.
const bundledQuickJSWasm = fileURLToPath(new URL("./quickjs.wasm", import.meta.url));
if (existsSync(bundledQuickJSWasm)) {
	setEmbeddedQuickJSWasmPath(bundledQuickJSWasm);
}

function writeRawLine(line: string): Promise<void> {
	return new Promise((resolve, reject) => {
		process.stdout.write(line, (error) => {
			if (error) reject(error);
			else resolve();
		});
	});
}

async function writeMessage(message: OutgoingMessage): Promise<void> {
	let line: string;
	try {
		line = encodeOutgoingMessage(message);
	} catch (error) {
		if (error instanceof ProtocolError) {
			// Surface a bounded over-limit failure instead of dropping the event
			// silently; the notice is small and fits the same explicit bound.
			await writeRawLine(
				encodeOutgoingMessage({
					type: "error",
					message: error.message,
					code: "line_too_large",
				}),
			);
		}
		throw error;
	}
	await writeRawLine(line);
}

function shutdown(code: number): void {
	if (shuttingDown) return;
	shuttingDown = true;
	process.exitCode = code;
	setImmediate(() => process.exit(code));
}

const core = createAgentCore({
	send: writeMessage,
});

void writeMessage({ type: "ready", protocol_version: PROTOCOL_VERSION, steering_receipts: true });

let queue: Promise<void> = Promise.resolve();
let inputFailed = false;

const enqueueLine = (line: string): void => {
	queue = queue.then(async () => {
		try {
			const message = decodeIncomingMessage(line);
			await core.handle(message);
			if (message.type === "close") {
				await core.close();
				shutdown(0);
			}
		} catch (error) {
			if (error instanceof ProtocolError) {
				await writeMessage({ type: "error", message: error.message }).catch(() => {});
				return;
			}
			await writeMessage({
				type: "error",
				message: error instanceof Error ? error.message : String(error),
			}).catch(() => {});
		}
	});
};

const failInput = (message: string): void => {
	if (inputFailed) return;
	inputFailed = true;
	process.stdin.pause();
	queue = queue.then(async () => {
		await writeMessage({
			type: "error",
			message,
			code: "line_too_large",
		}).catch(() => {});
		shutdown(1);
	});
};

// Bounded UTF-8 JSONL reader. Unlike Node readline without an explicit limit,
// this counts bytes before decoding and fails clearly on an over-limit line
// instead of buffering or truncating it.
let pending: Buffer<ArrayBufferLike> = Buffer.alloc(0);
process.stdin.on("data", (chunk: Buffer | string) => {
	if (inputFailed) return;
	const bytes = typeof chunk === "string" ? Buffer.from(chunk, "utf8") : chunk;
	pending = pending.length === 0 ? bytes : Buffer.concat([pending, bytes]);
	while (!inputFailed) {
		const newline = pending.indexOf(0x0a);
		if (newline === -1) {
			if (pending.length >= MAX_PROTOCOL_LINE_BYTES) {
				failInput(
					`incoming protocol line exceeds the explicit ${MAX_PROTOCOL_LINE_BYTES}-byte limit`,
				);
			}
			break;
		}
		const lineLength = newline + 1;
		if (lineLength > MAX_PROTOCOL_LINE_BYTES) {
			failInput(
				`incoming protocol line is at least ${lineLength} bytes, exceeding the explicit ${MAX_PROTOCOL_LINE_BYTES}-byte limit`,
			);
			break;
		}
		const line = pending.subarray(0, newline).toString("utf8");
		pending = pending.subarray(newline + 1);
		if (line.trim()) enqueueLine(line);
	}
});

process.stdin.on("end", () => {
	queue = queue.then(async () => {
		if (!inputFailed && pending.length > 0) {
			if (pending.length >= MAX_PROTOCOL_LINE_BYTES) {
				await writeMessage({
					type: "error",
					message: `incoming protocol line is ${pending.length} bytes, exceeding the explicit ${MAX_PROTOCOL_LINE_BYTES}-byte limit`,
					code: "line_too_large",
				}).catch(() => {});
				shutdown(1);
				return;
			}
			const line = pending.toString("utf8");
			pending = Buffer.alloc(0);
			if (line.trim()) {
				try {
					const message = decodeIncomingMessage(line);
					await core.handle(message);
					if (message.type === "close") {
						await core.close();
						shutdown(0);
						return;
					}
				} catch (error) {
					if (error instanceof ProtocolError) {
						await writeMessage({ type: "error", message: error.message }).catch(() => {});
					} else {
						await writeMessage({
							type: "error",
							message: error instanceof Error ? error.message : String(error),
						}).catch(() => {});
					}
				}
			}
		}
		await core.close();
		shutdown(0);
	});
});

process.on("uncaughtException", (error) => {
	void writeMessage({ type: "error", message: `uncaught Core exception: ${error.message}` })
		.catch(() => {})
		.finally(() => shutdown(1));
});

process.on("unhandledRejection", (reason) => {
	void writeMessage({
		type: "error",
		message: `unhandled Core rejection: ${reason instanceof Error ? reason.message : String(reason)}`,
	})
		.catch(() => {})
		.finally(() => shutdown(1));
});
