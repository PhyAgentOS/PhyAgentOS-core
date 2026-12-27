import assert from "node:assert/strict";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { readPaosManifest } from "../src/runtime/coding-agent/core/paos-manifest.ts";

test("resource packages declare extensions through the PAOS manifest", () => {
	const directory = mkdtempSync(join(tmpdir(), "paos-manifest-test-"));
	try {
		const packageJson = join(directory, "package.json");
		writeFileSync(
			packageJson,
			JSON.stringify({ paos: { extensions: ["index.ts"], skills: ["skills/example"] } }),
		);
		assert.deepEqual(readPaosManifest(packageJson), {
			extensions: ["index.ts"],
			skills: ["skills/example"],
		});
		writeFileSync(packageJson, JSON.stringify({ name: "ordinary-package" }));
		assert.equal(readPaosManifest(packageJson), null);
	} finally {
		rmSync(directory, { recursive: true, force: true });
	}
});
