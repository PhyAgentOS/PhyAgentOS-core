import { existsSync, readFileSync } from "fs";
import { createRequire } from "module";
import { homedir } from "os";
import { basename, dirname, join, resolve } from "path";
import { fileURLToPath } from "url";
import { normalizePath } from "./utils/paths.ts";

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);

/** Whether the current module is running from a Bun compiled binary. */
export const isBunBinary =
	import.meta.url.includes("$bunfs") || import.meta.url.includes("~BUN") || import.meta.url.includes("%7EBUN");

/** Whether this is the esbuild-bundled Node.js distribution. */
declare const PAOS_BUNDLED_NODE: boolean;
export const isBundledNode = typeof PAOS_BUNDLED_NODE !== "undefined" && PAOS_BUNDLED_NODE;

/** Find the nearest package root, ignoring generated metadata inside dist/. */
export function findNodePackageDir(startDir: string): string {
	let dir = startDir;
	while (dir !== dirname(dir)) {
		if (existsSync(join(dir, "package.json"))) {
			const parent = dirname(dir);
			if (basename(dir) === "dist" && existsSync(join(parent, "package.json"))) {
				return parent;
			}
			return dir;
		}
		dir = dirname(dir);
	}
	return startDir;
}

/** Resolve the package root used for shipped runtime assets. */
export function getPackageDir(): string {
	if (isBundledNode) return dirname(fileURLToPath(import.meta.url));
	const envDir = process.env.PAOS_PACKAGE_DIR;
	if (envDir) return normalizePath(envDir);
	if (isBunBinary) return dirname(process.execPath);
	return findNodePackageDir(__dirname);
}

/** Resolve the directory containing the built-in themes. */
export function getThemesDir(): string {
	if (isBunBinary) return join(getPackageDir(), "theme");
	const packageDir = getPackageDir();
	const srcOrDist = existsSync(join(packageDir, "src")) ? "src" : "dist";
	return join(packageDir, srcOrDist, "runtime", "coding-agent", "modes", "interactive", "theme");
}

export function getPackageJsonPath(): string {
	return join(getPackageDir(), "package.json");
}

export function getReadmePath(): string {
	return resolve(join(getPackageDir(), "README.md"));
}

export function getDocsPath(): string {
	return resolve(join(getPackageDir(), "docs"));
}

export function getExamplesPath(): string {
	return resolve(join(getPackageDir(), "examples"));
}

let quickJSWasmPath: string | undefined;

/** Set the QuickJS wasm path supplied by a bundled release. */
export function setEmbeddedQuickJSWasmPath(path: string): void {
	quickJSWasmPath = path;
}

/** Resolve the QuickJS wasm used to execute codemode scripts. */
export function getQuickJSWasmPath(): string {
	quickJSWasmPath ??= createRequire(import.meta.url).resolve("quickjs-wasi/quickjs.wasm");
	return quickJSWasmPath;
}

/** Resolve the codemode worker entry for the current release layout. */
export function resolveCodemodeWorkerSpecifier(
	runtime: "bun-binary" | "bundled-node" | "unbundled",
	moduleUrl: string,
): string | URL | undefined {
	if (runtime === "bun-binary") return "./runtime/codemode/runtime/worker.ts";
	if (runtime === "bundled-node") return new URL("./codemode-worker.js", moduleUrl);
	const extension = moduleUrl.endsWith(".ts") ? "ts" : "js";
	return new URL(`../codemode/runtime/worker.${extension}`, moduleUrl);
}

let codemodeWorkerDataUrl: URL | undefined;

/** Resolve the standalone codemode worker without relying on package node_modules. */
export function getCodemodeWorkerSpecifier(): string | URL | undefined {
	const runtime = isBunBinary ? "bun-binary" : isBundledNode ? "bundled-node" : "unbundled";
	const specifier = resolveCodemodeWorkerSpecifier(runtime, import.meta.url);
	if (runtime !== "bundled-node" || !(specifier instanceof URL)) return specifier;
	codemodeWorkerDataUrl ??= new URL(`data:text/javascript;base64,${readFileSync(specifier).toString("base64")}`);
	return codemodeWorkerDataUrl;
}

export const APP_NAME = "paos";
export const APP_TITLE = "PAOS";
export const CONFIG_DIR_NAME = ".PhyAgentOS";
export const VERSION = "1.2.0.post2";
export const ENV_AGENT_DIR = `${APP_NAME.toUpperCase()}_CODING_AGENT_DIR`;
export const ENV_SESSION_DIR = `${APP_NAME.toUpperCase()}_CODING_AGENT_SESSION_DIR`;

export function expandTildePath(path: string): string {
	return normalizePath(path);
}

/** Resolve the user-level PAOS agent configuration directory. */
export function getAgentDir(): string {
	const envDir = process.env[ENV_AGENT_DIR];
	if (envDir) return expandTildePath(envDir);
	return join(homedir(), CONFIG_DIR_NAME, "agent");
}

export function getCustomThemesDir(): string {
	return join(getAgentDir(), "themes");
}

export function getModelsPath(): string {
	return join(getAgentDir(), "models.json");
}

export function getAuthPath(): string {
	return join(getAgentDir(), "auth.json");
}

export function getSettingsPath(): string {
	return join(getAgentDir(), "settings.json");
}

export function getToolsDir(): string {
	return join(getAgentDir(), "tools");
}

export function getBinDir(): string {
	return join(getAgentDir(), "bin");
}

export function getPromptsDir(): string {
	return join(getAgentDir(), "prompts");
}

export function getSessionsDir(): string {
	return join(getAgentDir(), "sessions");
}

export function getDebugLogPath(): string {
	return join(getAgentDir(), `${APP_NAME}-debug.log`);
}
