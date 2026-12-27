/** Build the self-contained worker artifact and its bundled license notices. */

import {
	copyFileSync,
	existsSync,
	readdirSync,
	readFileSync,
	statSync,
	writeFileSync,
} from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";

const packageRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const workspaceRoot = resolve(packageRoot, "..");

const disableThirdPartyAgentDetection = {
	name: "paos-disable-third-party-agent-detection",
	setup(build) {
		build.onLoad({ filter: /(?:^|[\\/])jiti[\\/]dist[\\/]jiti\.cjs$/ }, ({ path }) => {
			const source = readFileSync(path, "utf8");
			const detectionTable = /Qt=\[\["claude".*?\]\];function dist_i/s;
			if (!detectionTable.test(source)) {
				throw new Error("cannot disable the bundled extension loader's host-agent detection table");
			}
			return {
				contents: source.replace(detectionTable, "Qt=[];function dist_i"),
				loader: "js",
				resolveDir: dirname(path),
			};
		});
	},
};

const result = await build({
	absWorkingDir: packageRoot,
	entryPoints: [resolve(packageRoot, "dist/src/worker.js")],
	outfile: resolve(packageRoot, "dist/worker.mjs"),
	bundle: true,
	format: "esm",
	platform: "node",
	target: "node22",
	legalComments: "eof",
	metafile: true,
	plugins: [disableThirdPartyAgentDetection],
	sourcemap: false,
	define: {
		PAOS_BUNDLED_NODE: "true",
	},
	banner: {
		js: 'import { createRequire as __paosCreateRequire } from "node:module"; import { fileURLToPath as __paosFileURLToPath } from "node:url"; import { dirname as __paosDirname } from "node:path"; const require = __paosCreateRequire(import.meta.url); const __dirname = __paosDirname(__paosFileURLToPath(import.meta.url));',
	},
});

const codemodeWorker = await build({
	absWorkingDir: packageRoot,
	entryPoints: [resolve(packageRoot, "dist/src/codemode_worker.js")],
	outfile: resolve(packageRoot, "dist/codemode-worker.js"),
	bundle: true,
	format: "esm",
	platform: "node",
	target: "node22",
	legalComments: "eof",
	metafile: true,
	sourcemap: false,
});

const bundledInputs = {
	...result.metafile.inputs,
	...codemodeWorker.metafile.inputs,
};
writeFileSync(
	resolve(packageRoot, "dist/THIRD_PARTY_NOTICES.txt"),
	collectNotices(bundledInputs),
);

copyRuntimeAsset(
	join(workspaceRoot, "node_modules/@silvia-odwyer/photon-node/photon_rs_bg.wasm"),
	resolve(packageRoot, "dist/photon_rs_bg.wasm"),
);
copyRuntimeAsset(
	join(workspaceRoot, "node_modules/quickjs-wasi/quickjs.wasm"),
	resolve(packageRoot, "dist/quickjs.wasm"),
);

function copyRuntimeAsset(source, destination) {
	if (!existsSync(source)) {
		throw new Error(`missing bundled runtime asset: ${source}`);
	}
	copyFileSync(source, destination);
}

function collectNotices(inputs) {
	const packages = new Map();
	for (const input of Object.keys(inputs)) {
		const absolute = resolve(packageRoot, input);
		const root = findPackageRoot(absolute);
		if (!root || packages.has(root)) continue;
		const manifest = JSON.parse(readFileSync(join(root, "package.json"), "utf8"));
		if (typeof manifest.name === "string" && manifest.name.startsWith("@paos/")) {
			continue;
		}
		packages.set(root, {
			name: manifest.name ?? "unknown",
			version: manifest.version ?? "",
			license: licenseLabel(manifest.license),
			root,
		});
	}

	const sections = [];
	sections.push(
		"PAOS agent Core bundles the following third-party software.",
		"Each entry reproduces the license or notice shipped with the source.",
		"",
		"=".repeat(79),
		"Upstream agent runtime (MIT)",
		"=".repeat(79),
		readFileSync(join(packageRoot, "licenses/pi-LICENSE"), "utf8").trim(),
		"",
	);
	for (const entry of [...packages.values()].sort((a, b) =>
		`${a.name}@${a.version}`.localeCompare(`${b.name}@${b.version}`),
	)) {
		sections.push("=".repeat(79));
		sections.push(`${entry.name}${entry.version ? ` ${entry.version}` : ""} (${entry.license})`);
		sections.push("=".repeat(79));
		const text = readLicenseText(entry.root);
		sections.push(text ?? `License: ${entry.license}`);
		sections.push("");
	}

	return `${sections.join("\n").trim()}\n`;
}

function findPackageRoot(file) {
	let current = dirname(file);
	while (true) {
		if (existsSync(join(current, "package.json"))) return current;
		const parent = dirname(current);
		if (parent === current) return null;
		current = parent;
	}
}

function readLicenseText(root) {
	const names = readdirSync(root).filter((name) =>
		/^(license|licence|copying|notice)(\.|$)/i.test(name),
	);
	for (const name of names) {
		const path = join(root, name);
		try {
			if (statSync(path).isFile()) return readFileSync(path, "utf8");
		} catch {
			// Try the next candidate.
		}
	}
	return null;
}

function licenseLabel(license) {
	if (typeof license === "string") return license;
	if (license && typeof license === "object" && typeof license.type === "string") {
		return license.type;
	}
	return "see notice";
}
