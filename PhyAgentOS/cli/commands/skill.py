"""``paos skill`` commands for installing and managing Skill runtimes."""

from __future__ import annotations

from pathlib import Path

import typer
from rich.table import Table

from PhyAgentOS.cli.common import command_error, console
from PhyAgentOS.interfaces.tui import download_progress

skill_app = typer.Typer(help="Manage installed Skill runtimes")


@skill_app.command("search")
def skill_search(
    query: str = typer.Argument("", help="Skill name or search text"),
    index: str | None = typer.Option(
        None,
        "--index",
        help="Schema-v3 static package index path or URL",
    ),
):
    """Search Skills in a static index or the configured Resource Registry."""
    from PhyAgentOS.skill_runtime.registry import RegistryClient, StaticPackageIndex

    try:
        source = StaticPackageIndex(index) if index else RegistryClient()
        with source:
            items = source.search_skills(query)
    except Exception as error:
        command_error(error)
        return
    table = Table(title="Registry Skills")
    table.add_column("Skill", style="cyan")
    table.add_column("Version")
    table.add_column("Description")
    for item in items:
        table.add_row(
            str(item.get("name", "")),
            str(item.get("version", "")),
            str(item.get("description", "")),
        )
    console.print(table)


def _install_skill_bundle(
    archive: Path,
    *,
    expected_sha256: str,
    expected_version: str | None = None,
    index: str | None = None,
) -> None:
    from PhyAgentOS.skill_runtime.catalog import SkillCatalog
    from PhyAgentOS.skill_runtime.installation import install_skill_bundle
    from PhyAgentOS.skill_runtime.installer import NodeInstaller, SkillInstaller
    from PhyAgentOS.skill_runtime.registry import DownloadCache, StaticPackageIndex
    from PhyAgentOS.skill_runtime.state import RuntimeStateStore

    state_store = RuntimeStateStore()
    with download_progress(console) as report:
        cache = DownloadCache(progress=report)
        try:
            outcome = install_skill_bundle(
                archive,
                expected_sha256=expected_sha256,
                expected_version=expected_version,
                source_factory=(
                    (lambda: StaticPackageIndex(index)) if index else None
                ),
                cache=cache,
                catalog=SkillCatalog(),
                installer=SkillInstaller(state_store=state_store),
                node_installer=NodeInstaller(state_store=state_store),
            )
        finally:
            cache.close()
    if outcome.status == "already_installed":
        if outcome.missing_nodes:
            names = ", ".join(outcome.missing_nodes)
            console.print(
                f"[yellow]Skill [cyan]{outcome.name}[/cyan] is installed; "
                f"install locked Node(s) locally before start: {names}[/yellow]"
            )
        else:
            console.print(
                f"[green]✓[/green] Skill [cyan]{outcome.name}[/cyan] "
                f"{outcome.version} is already ready"
            )
        return
    console.print(
        f"[green]✓[/green] Installed Skill [cyan]{outcome.name}[/cyan] {outcome.version}"
    )
    if outcome.missing_nodes:
        names = ", ".join(outcome.missing_nodes)
        console.print(
            f"[yellow]Install locked Node(s) locally before start: {names}[/yellow]"
        )


def _confirm_skill_install(name: str, source: str, size: int) -> bool:
    size_mib = size / (1024 * 1024)
    console.print(
        f"[bold]Skill:[/bold] [cyan]{name}[/cyan]\n"
        f"[bold]Source:[/bold] {source}\n"
        f"[bold]Skill Bundle:[/bold] {size_mib:.1f} MiB ({size} bytes)\n"
        "[yellow]Additional locked Forge Node archives may be downloaded after the "
        "Skill Bundle is inspected.[/yellow]"
    )
    return typer.confirm("Continue with installation and downloads?", default=False)


def _install_skill_from_registry(
    name: str,
    *,
    version: str | None,
    index: str | None,
    ask_confirmation: bool,
) -> None:
    from PhyAgentOS.skill_runtime.registry import (
        DownloadCache,
        RegistryClient,
        StaticPackageIndex,
    )

    source = StaticPackageIndex(index) if index else RegistryClient()
    with source:
        artifact = source.skill(name, version)
    assert artifact.sha256 is not None and artifact.size is not None
    if ask_confirmation and not _confirm_skill_install(name, artifact.url, artifact.size):
        console.print("[yellow]Installation cancelled.[/yellow]")
        return
    with download_progress(console) as report:
        cache = DownloadCache(progress=report)
        try:
            archive = cache.download(artifact)
        finally:
            cache.close()
    _install_skill_bundle(
        archive,
        expected_sha256=artifact.sha256,
        expected_version=version,
        index=index,
    )


def _resolve_local_bundle_path(name: str) -> Path:
    path = Path(name).expanduser()
    if not path.is_file():
        raise RuntimeError(f"Skill bundle file not found: {name!r}")
    if not str(path).endswith((".tar.gz", ".tgz")):
        raise RuntimeError("local Skill bundle must be a .tar.gz or .tgz archive")
    return path


def _install_skill_from_local_bundle(
    path: Path,
    *,
    index: str | None,
    ask_confirmation: bool,
) -> None:
    from PhyAgentOS.skill_runtime.archive import sha256_file

    size = path.stat().st_size
    if ask_confirmation and not _confirm_skill_install(path.name, str(path.resolve()), size):
        console.print("[yellow]Installation cancelled.[/yellow]")
        return
    _install_skill_bundle(
        path,
        expected_sha256=sha256_file(path),
        index=index,
    )


def _resolve_skill_install_source(name: str) -> str | Path:
    path = Path(name).expanduser()
    if path.exists() or name.endswith((".tar.gz", ".tgz")) or "/" in name or "\\" in name:
        return _resolve_local_bundle_path(name)
    return name


@skill_app.command("install")
def skill_install(
    name: str = typer.Argument(..., help="Registry Skill name or local .tar.gz bundle"),
    # Hidden until the Registry serves more than one version per Skill.
    version: str | None = typer.Option(
        None, "--version", "-v", help="Exact version", hidden=True
    ),
    index: str | None = typer.Option(
        None,
        "--index",
        help="Schema-v3 static package index path or URL",
    ),
    local: bool = typer.Option(False, "--local", help="Treat NAME as a local bundle path"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the install confirmation"),
):
    """Install a verified Skill from the Registry, static index, or local bundle."""
    try:
        source = _resolve_local_bundle_path(name) if local else _resolve_skill_install_source(name)
        if isinstance(source, Path):
            _install_skill_from_local_bundle(
                source, index=index, ask_confirmation=not yes
            )
        else:
            _install_skill_from_registry(
                source,
                version=version,
                index=index,
                ask_confirmation=not yes,
            )
    except Exception as error:
        command_error(error)


@skill_app.command("update")
def skill_update(
    name: str = typer.Argument(..., help="Installed Skill name"),
    # Hidden until the Registry serves more than one version per Skill.
    version: str | None = typer.Option(
        None, "--version", "-v", help="Target version", hidden=True
    ),
    index: str | None = typer.Option(
        None,
        "--index",
        help="Schema-v3 static package index path or URL",
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the update confirmation"),
):
    """Update an installed, stopped Skill while retaining a backup."""
    try:
        from PhyAgentOS.skill_runtime.catalog import SkillCatalog

        SkillCatalog().get(name)
        _install_skill_from_registry(
            name,
            version=version,
            index=index,
            ask_confirmation=not yes,
        )
    except Exception as error:
        command_error(error)


@skill_app.command("remove")
def skill_remove(name: str = typer.Argument(..., help="Installed Skill name")):
    """Remove a Skill unless it is running or owns invocations, Sessions, or tasks."""
    from PhyAgentOS.skill_runtime.installer import SkillInstaller

    try:
        SkillInstaller().remove(name)
    except Exception as error:
        command_error(error)
        return
    console.print(f"[green]✓[/green] Removed Skill [cyan]{name}[/cyan]")


@skill_app.command("list")
def skill_list():
    """List locally installed Skill bundles."""
    from PhyAgentOS.skill_runtime.catalog import SkillCatalog
    from PhyAgentOS.skill_runtime.state import RuntimeStateStore

    catalog = SkillCatalog()
    states = RuntimeStateStore()
    table = Table(title="Installed Skills")
    table.add_column("Skill", style="cyan")
    table.add_column("Version")
    table.add_column("Profiles")
    table.add_column("Runtime")
    try:
        manifests = catalog.list()
    except Exception as error:
        command_error(error)
        return
    for manifest in manifests:
        state = states.load(manifest.name)
        table.add_row(
            manifest.name,
            manifest.version,
            ", ".join(sorted(manifest.profiles)),
            state.status if state is not None else "not started",
        )
    for name, error in catalog.errors().items():
        table.add_row(name, "-", "-", f"[red]invalid: {error}[/red]")
    console.print(table)


@skill_app.command("inspect")
def skill_inspect(skill_name: str = typer.Argument(..., help="Installed Skill name")):
    """Inspect a Skill manifest and its last runtime state."""
    from PhyAgentOS.skill_runtime.catalog import SkillCatalog
    from PhyAgentOS.skill_runtime.state import RuntimeStateStore

    try:
        manifest = SkillCatalog().get(skill_name)
        state = RuntimeStateStore().load(skill_name)
    except Exception as error:
        command_error(error)
        return
    console.print(f"[bold cyan]{manifest.name}[/bold cyan] {manifest.version}")
    console.print(manifest.description)
    console.print(f"Document: {manifest.skill_document.as_posix()}")
    console.print(f"Gateway: {manifest.gateway_url}")
    console.print(
        f"Tools: {', '.join(manifest.required_tools)} (Skill-wide; profiles may override)"
    )
    profile_table = Table(title="Runtime Profiles")
    profile_table.add_column("Profile")
    profile_table.add_column("Dataflow")
    profile_table.add_column("Binaries")
    profile_table.add_column("Assets")
    profile_table.add_column("Tools")
    for name, profile in sorted(manifest.profiles.items()):
        profile_table.add_row(
            name,
            profile.dataflow.as_posix(),
            str(len(profile.required_binaries)),
            str(len(profile.required_assets)),
            ", ".join(manifest.tools_for_profile(name)),
        )
    console.print(profile_table)
    console.print(f"Runtime: {state.status if state is not None else 'not started'}")


@skill_app.command("start")
def skill_start(
    skill_name: str = typer.Argument(..., help="Installed Skill name"),
    profile: str = typer.Option(..., "--profile", "-p", help="Runtime profile"),
):
    """Start an installed Skill's named Dora dataflow."""
    from PhyAgentOS.skill_runtime.manager import RuntimeManager

    try:
        state = RuntimeManager().start(skill_name, profile)
    except Exception as error:
        command_error(error)
        return
    console.print(
        f"[green]✓[/green] Skill [cyan]{state.skill_name}[/cyan] is running "
        f"(profile={state.profile}, flow={state.flow_name})"
    )


@skill_app.command("status")
def skill_status(skill_name: str = typer.Argument(..., help="Installed Skill name")):
    """Reconcile persisted state with Dora and Gateway health."""
    from PhyAgentOS.skill_runtime.manager import RuntimeManager

    try:
        report = RuntimeManager().status(skill_name)
    except Exception as error:
        command_error(error)
        return
    if report.state is None:
        console.print(f"Skill [cyan]{skill_name}[/cyan]: not started")
        return
    state = report.state
    console.print(f"Skill: {state.skill_name}")
    console.print(f"State: {state.status}")
    console.print(f"Profile: {state.profile}")
    console.print(f"Dora flow: {state.flow_name} ({'running' if report.flow_running else 'down'})")
    console.print(f"Gateway GET /tools: {'ready' if report.gateway_ready else 'unavailable'}")
    for tool_id, ready in report.tool_contexts.items():
        console.print(f"Tool context {tool_id}: {'ready' if ready else 'not ready'}")
    if state.last_error:
        console.print(f"[red]Last error: {state.last_error}[/red]")


@skill_app.command("logs")
def skill_logs(
    skill_name: str = typer.Argument(..., help="Installed Skill name"),
    lines: int = typer.Option(200, "--lines", "-n", min=1, help="Lifecycle log lines"),
):
    """Show recent Skill runtime lifecycle logs."""
    from PhyAgentOS.skill_runtime.manager import RuntimeManager

    try:
        content = RuntimeManager().read_logs(skill_name, lines=lines)
    except Exception as error:
        command_error(error)
        return
    if content:
        console.print(content, end="")
    else:
        console.print("[dim]No lifecycle logs recorded.[/dim]")


@skill_app.command("stop")
def skill_stop(
    skill_name: str = typer.Argument(..., help="Installed Skill name"),
    force: bool = typer.Option(
        False,
        "--force",
        help="Force-stop despite active invocations, Sessions, or task bindings",
    ),
):
    """Stop a managed Skill dataflow without shutting down shared Dora services."""
    from PhyAgentOS.skill_runtime.manager import RuntimeManager

    try:
        state = RuntimeManager().stop(skill_name, force=force)
    except Exception as error:
        command_error(error)
        return
    console.print(
        f"[green]✓[/green] Skill [cyan]{state.skill_name}[/cyan] is {state.status}"
    )


@skill_app.command("reconcile")
def skill_reconcile(
    skill_name: str = typer.Argument(..., help="Skill whose execution journal to inspect"),
    cancel_task: str | None = typer.Option(None, "--cancel-task", help="Confirm ordered task cleanup"),
    retire_task: str | None = typer.Option(None, "--retire-task", help="Close a stale local task after retiring its Runtime"),
    wait_seconds: float = typer.Option(60.0, min=0.1, help="Maximum time to wait for stops"),
):
    """Reconcile via GET. Only a terminal operator can request cross-conversation cleanup."""
    import asyncio

    from PhyAgentOS.cli.commands.agent_setup import can_prompt
    from PhyAgentOS.config.paths import get_data_subdir
    from PhyAgentOS.forge.agent_task import AgentTaskCoordinator, AgentTaskStore
    from PhyAgentOS.forge.task_recovery import reconcile_runtime_references
    from PhyAgentOS.skill_runtime.catalog import SkillCatalog
    from PhyAgentOS.skill_runtime.integration import _make_active_runtime
    from PhyAgentOS.skill_runtime.locking import SkillOperationLock
    from PhyAgentOS.skill_runtime.state import RuntimeStateStore

    states = RuntimeStateStore()
    tasks = AgentTaskStore(get_data_subdir("agent"))
    task_id = cancel_task or retire_task
    if cancel_task and retire_task:
        raise typer.BadParameter("Choose one of --cancel-task and --retire-task")

    async def recover() -> None:
        if not task_id:
            report = await reconcile_runtime_references(skill_name, states=states, tasks=tasks)
            for item in report.unresolved:
                console.print(item, markup=False)
            for item in tasks.list_tasks():
                if item.primary_skill_binding.skill_name == skill_name and (
                    not item.terminal or any(r.task_owned_remote and not r.terminal for r in item.execution_records)
                ):
                    console.print(
                        f"{item.task_id}  {item.status.value}  conversation={item.origin_session_key}",
                        markup=False,
                    )
            console.print(f"Released {len(report.released_bindings)} task binding(s).")
            return

        task = tasks.get(task_id)
        if task.primary_skill_binding.skill_name != skill_name:
            raise ValueError("Task belongs to a different Skill")
        if not can_prompt():
            raise ValueError("Task cleanup requires an interactive terminal")
        operation = (
            "Mark the old task failed locally after independently verifying device state"
            if retire_task else "Cancel task-owned operations"
        )
        if not typer.confirm(
            f"{operation} for {skill_name} task {task_id} (conversation {task.origin_session_key})?"
        ):
            raise typer.Abort()
        with SkillOperationLock(states.root, skill_name):
            state = states.load(skill_name)
            if state is None:
                raise ValueError("No Runtime state to verify")
            if retire_task:
                if (state.runtime_instance_id == task.primary_skill_binding.runtime_instance_id
                        and state.status != "stopped"):
                    raise ValueError("The original Runtime has not been retired")
                tasks.retire_task(task_id)
                console.print("Local task retired. Original execution evidence retained.")
                return
            if state.status != "running" or not state.gateway_identity:
                raise ValueError("Task cleanup requires the original running Runtime and Gateway")
            runtime = _make_active_runtime(SkillCatalog().get(skill_name), state, states)
            try:
                coordinator = AgentTaskCoordinator(
                    workspace=tasks.workspace, store=tasks, client=runtime.client, runtime=runtime,
                    runtime_invocation_ids=runtime.invocation_ids,
                    runtime_session_ids=runtime.session_ids,
                    runtime_task_binding_ids=runtime.task_binding_ids,
                )
                result = await coordinator.cancel_and_wait(
                    task_id, reason="terminal_operator", timeout_s=wait_seconds
                )
            finally:
                await runtime.client.close()
        console.print(f"{result.task_id}: {result.status.value}")
        if any(item.task_owned_remote and not item.terminal for item in result.execution_records):
            raise RuntimeError(
                "Execution unresolved. Check device state and repeat cleanup when possible. "
                "Do not resubmit the task."
            )

    try:
        asyncio.run(recover())
    except (typer.Abort, typer.Exit):
        raise
    except Exception as error:
        command_error(error)
