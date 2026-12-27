"""Output shared by the PAOS command groups."""

import typer
from rich.console import Console

console = Console()


def command_error(error: Exception) -> None:
    """Report one command failure and exit with status 1."""
    console.print(f"[red]Error: {error}[/red]")
    raise typer.Exit(1)
