from __future__ import annotations

import unittest
from pathlib import Path


class RepositoryGuardTests(unittest.TestCase):
    def test_removed_agent_trees_and_imports_do_not_return(self) -> None:
        root = Path(__file__).resolve().parents[1]
        package = root / "PhyAgentOS"

        removed_trees = [
            "agent/experience",
            "agent/agent_core",
            "agent/node_modules",
            "bus",
            "channels",
            "cron",
            "heartbeat",
            "plugins",
            "providers",
            "session",
            "templates",
            "skills",
            "verification",
        ]
        self.assertEqual(
            [name for name in removed_trees if (package / name).exists()], []
        )
        removed_modules = [
            "agent/loop.py",
            "embodiment_registry.py",
            "forge/binding.py",
            "forge/evidence.py",
            "forge/observation.py",
            "forge/reconciliation.py",
            "forge/task.py",
            "forge/interaction",
        ]
        self.assertEqual(
            [name for name in removed_modules if (package / name).exists()], []
        )

        removed_tree = package / ("run" + "time")
        self.assertFalse(removed_tree.exists())

        forbidden_imports = [
            "PhyAgentOS." + part
            for part in (
                "agent.loop",
                "agent.experience",
                "bus",
                "channels",
                "cron",
                "heartbeat",
                "plugins",
                "providers",
                "run" + "time",
                "session",
                "verification",
            )
        ]
        offenders = []
        non_python = {"agent", "agent_core", "agent_model", "node_modules"}
        python_sources = (
            path for child in package.iterdir() if child.is_dir() and child.name not in non_python
            for path in child.rglob("*.py")
        )
        for path in [*package.glob("*.py"), *python_sources, *(root / "scripts").rglob("*.py")]:
            text = path.read_text(encoding="utf-8")
            if any(name in text for name in forbidden_imports):
                offenders.append(str(path.relative_to(root)))
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
