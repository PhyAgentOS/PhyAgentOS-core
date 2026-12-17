/** Model configuration carried from the PAOS Host to the model adapter. */

export interface FakeResponse {
	text?: string;
	toolCalls?: Array<{
		id?: string;
		name: string;
		arguments: Record<string, unknown>;
	}>;
	stopReason?: string;
	errorMessage?: string;
}

export interface ModelConfig {
	provider: string;
	model: string;
	baseUrl?: string;
	apiKeyEnv?: string;
	temperature?: number;
	maxTokens?: number;
	contextWindow?: number;
	reserveTokens?: number;
	keepRecentTokens?: number;
	input?: Array<"text" | "image">;
	fakeResponses?: FakeResponse[];
}

