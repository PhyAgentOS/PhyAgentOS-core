"""CLI command groups for the PAOS Forge and Skill runtime."""

# Resolve the historical console entry point after command registration.
def __getattr__(name: str):
    if name == "app":
        from PhyAgentOS.cli.app import app

        return app
    raise AttributeError(name)
