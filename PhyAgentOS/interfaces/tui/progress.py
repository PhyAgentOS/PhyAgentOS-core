"""Rich download progress display for Resource Registry artifacts."""

from contextlib import contextmanager

from rich.console import Console
from rich.progress import (
    BarColumn,
    DownloadColumn,
    Progress,
    TextColumn,
    TimeRemainingColumn,
    TransferSpeedColumn,
)


@contextmanager
def download_progress(console: Console):
    tasks: dict[str, int] = {}
    with Progress(
        TextColumn("[cyan]{task.description}"),
        BarColumn(),
        DownloadColumn(),
        TransferSpeedColumn(),
        TimeRemainingColumn(),
        console=console,
    ) as progress:

        def report(event, artifact, downloaded: int, total: int | None) -> None:
            label = artifact.name or artifact.version or "artifact"
            task_id = tasks.get(artifact.url)
            if event == "cached":
                progress.console.print(
                    f"[green]✓[/green] Using cached [cyan]{label}[/cyan] "
                    f"({downloaded} bytes)"
                )
                return
            if task_id is None:
                progress.console.print(
                    f"[bold]Downloading[/bold] [cyan]{label}[/cyan]\n"
                    f"[dim]{artifact.url}[/dim]"
                )
                task_id = progress.add_task(label, total=total, completed=downloaded)
                tasks[artifact.url] = task_id
            else:
                progress.update(task_id, total=total)
            if event in {"advance", "complete"}:
                progress.update(task_id, completed=downloaded)

        yield report


__all__ = ["download_progress"]
