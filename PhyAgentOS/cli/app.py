"""Forge and Skill runtime CLI for PhyAgentOS."""

import os
import sys

# Force UTF-8 encoding for Windows console
if sys.platform == "win32":
    if sys.stdout.encoding != "utf-8":
        os.environ["PYTHONIOENCODING"] = "utf-8"
        # Re-open stdout/stderr with UTF-8 encoding
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

import typer

from PhyAgentOS import __logo__, __version__
from PhyAgentOS.cli.commands.agent import agent_chat
from PhyAgentOS.cli.commands.agent_setup import agent_setup
from PhyAgentOS.cli.commands.forge_node import forge_node_app
from PhyAgentOS.cli.commands.skill import skill_app
from PhyAgentOS.cli.common import console

app = typer.Typer(
    name="paos",
    help=f"{__logo__} PhyAgentOS - Forge and Skill runtime",
    no_args_is_help=True,
)

app.command("agent")(agent_chat)
app.command("setup")(agent_setup)
app.add_typer(skill_app, name="skill")
app.add_typer(forge_node_app, name="forge-node")


def version_callback(value: bool):
    if value:
        console.print(f"{__logo__} PhyAgentOS v{__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(
        None, "--version", "-v", callback=version_callback, is_eager=True
    ),
):
    """PhyAgentOS - Forge and Skill runtime."""
    pass


__all__ = ["app"]
