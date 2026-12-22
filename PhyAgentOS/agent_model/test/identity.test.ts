import assert from "node:assert/strict";
import test from "node:test";
import { formatUserAgent, PAOS_ATTRIBUTION } from "../src/runtime/ai/utils/identity.ts";
import { PAOS_MODEL_RUNTIME_VERSION } from "../src/runtime/ai/utils/version.ts";

test("default client identity uses the PAOS product and runtime version", () => {
	assert.equal(PAOS_MODEL_RUNTIME_VERSION, "1.2.0.post2");
	assert.equal(formatUserAgent({ userAgent: "short" }), "paos-agent");
	assert.match(formatUserAgent(), /^paos-agent\/1\.2\.0\.post2 \(/);
	assert.deepEqual(PAOS_ATTRIBUTION, {
		name: "PAOS",
		url: "https://github.com/PhyAgentOS/PhyAgentOS-core",
		categories: ["cli-agent"],
	});
});
