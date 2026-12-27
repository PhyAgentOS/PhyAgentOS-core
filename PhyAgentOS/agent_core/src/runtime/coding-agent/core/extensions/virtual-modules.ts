import * as bundledAgentCore from "@paos/agent-core/runtime/agent";
import * as bundledModelCatalog from "@paos/agent-model/runtime/ai/models";
import * as bundledModelOauth from "@paos/agent-model/runtime/ai/oauth";
import * as bundledProviderCatalog from "@paos/agent-model/runtime/ai/providers/all";
import * as bundledModelCompat from "@paos/agent-model/runtime/ai/compat";
import * as bundledTerminalUi from "@paos/agent-core/runtime/tui";
import * as bundledTypebox from "typebox";
import * as bundledTypeboxCompile from "typebox/compile";
import * as bundledTypeboxValue from "typebox/value";
// This import is safe because loader.ts exports are not re-exported from index.ts.
// Extensions can therefore import from @paos/agent-core/runtime/coding-agent.
import * as bundledCodingRuntime from "../../index.ts";

/** Modules available to extensions in source and compiled binary runtimes. */
export const VIRTUAL_MODULES: Record<string, unknown> = {
	typebox: bundledTypebox,
	"typebox/compile": bundledTypeboxCompile,
	"typebox/value": bundledTypeboxValue,
	"@sinclair/typebox": bundledTypebox,
	"@sinclair/typebox/compile": bundledTypeboxCompile,
	"@sinclair/typebox/value": bundledTypeboxValue,
	"@paos/agent-core/runtime/agent": bundledAgentCore,
	"@paos/agent-core/runtime/tui": bundledTerminalUi,
	// Extensions resolve the PAOS model runtime root to the compat entrypoint (a strict
	// superset of the core entrypoint) plus TypeBox's Type, Static and TSchema:
	// existing extensions using the old global API and PAOS model runtime's former TypeBox
	// re-exports keep working.
	"@paos/agent-model/runtime/ai": bundledModelCompat,
	"@paos/agent-model/runtime/ai/compat": bundledModelCompat,
	"@paos/agent-model/runtime/ai/models": bundledModelCatalog,
	"@paos/agent-model/runtime/ai/oauth": bundledModelOauth,
	"@paos/agent-model/runtime/ai/providers/all": bundledProviderCatalog,
	"@paos/agent-core/runtime/coding-agent": bundledCodingRuntime,
};
