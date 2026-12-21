import { type ClientIdentity, PAOS_ATTRIBUTION } from "@paos/agent-model/runtime/ai";
import { VERSION } from "../config.ts";
import type { SettingsManager } from "./settings-manager.ts";
import { isProviderAttributionEnabled } from "./telemetry.ts";

/**
 * How paos's requests identify it to providers: a detailed `User-Agent` with paos's version, and attribution to paos as a
 * CLI agent while install telemetry is enabled.
 */
export function getClientIdentity(settingsManager: SettingsManager): ClientIdentity {
	return {
		userAgent: "detailed",
		version: VERSION,
		attribution: isProviderAttributionEnabled(settingsManager) ? PAOS_ATTRIBUTION : null,
	};
}
