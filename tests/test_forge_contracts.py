from __future__ import annotations

import unittest

from pydantic import ValidationError

from PhyAgentOS.config.schema import Config


class ForgeConfigContractTests(unittest.TestCase):
    def test_legacy_runtime_config_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValidationError, "legacy `runtime` configuration"):
            Config.model_validate({"runtime": {"enabled": True}})

    def test_forge_execution_endpoints_are_rejected(self) -> None:
        with self.assertRaisesRegex(ValidationError, "active installed Skill"):
            Config.model_validate(
                {
                    "forge": {
                        "enabled": True,
                        "apiVersion": "paos-forge-gateway-mvp-plus.v1",
                    }
                }
            )


class AgentConfigContractTests(unittest.TestCase):
    def test_agent_host_rejects_forge_urls(self) -> None:
        for key in ("gatewayUrl", "gateway_url", "forgeUrl", "forge_url"):
            with self.subTest(key=key):
                with self.assertRaisesRegex(ValidationError, "Forge Gateway URLs"):
                    Config.model_validate({"agentHost": {key: "http://gateway.test"}})

    def test_top_level_forge_url_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValidationError, "active installed Skill"):
            Config.model_validate({"forge": {"url": "http://gateway.test"}})


if __name__ == "__main__":
    unittest.main()
