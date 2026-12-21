import { formatUserAgent } from "@paos/agent-model/runtime/ai";

/** paos's `User-Agent` for its own network requests; the same detailed form PAOS model runtime sends to providers. */
export function getPaosUserAgent(version: string): string {
	return formatUserAgent({ userAgent: "detailed", version });
}
