/**
 * Narrow compatibility layer for runtime session internals that the public API
 * does not expose yet. Kept local to the PAOS Core runtime;
 * agent_core/test/agent_core.test.ts covers tool refresh and context injection.
 */

import type { AgentSession } from "@paos/agent-core/runtime/coding-agent";

interface SessionInternals {
	_customTools: unknown;
	_refreshToolRegistry(options: {
		activeToolNames: string[];
		includeAllExtensionTools: boolean;
	}): void;
	agent: {
		transformContext?: (
			messages: unknown[],
			signal?: AbortSignal,
		) => Promise<unknown[]> | unknown[];
	};
}

export function replaceSessionCustomTools(
	session: AgentSession,
	tools: readonly unknown[],
	activeToolNames: string[],
): void {
	const internal = session as unknown as SessionInternals;
	internal._customTools = tools;
	internal._refreshToolRegistry({
		activeToolNames,
		includeAllExtensionTools: true,
	});
}

export function wrapSessionContextTransform(
	session: AgentSession,
	transform: (
		messages: unknown[],
		signal?: AbortSignal,
	) => Promise<unknown[]> | unknown[],
): void {
	const agent = (session as unknown as SessionInternals).agent;
	const previous = agent.transformContext;
	agent.transformContext = async (messages, signal) => {
		const transformed = previous ? await previous(messages, signal) : messages;
		return transform(transformed, signal);
	};
}
