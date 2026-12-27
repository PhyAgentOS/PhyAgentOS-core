"""The ``paos agent`` command: create one PAOS conversation over the Node Core."""

from __future__ import annotations

import json
import os
from pathlib import Path

import typer

from PhyAgentOS.cli.common import console


def agent_chat(
    message: str | None = typer.Option(
        None, "--message", "-m", help="Send one message and exit"
    ),
    conversation: str | None = typer.Option(
        None, "--conversation", "-c", help="Conversation ID to open or resume"
    ),
    provider: str | None = typer.Option(
        None,
        "--provider",
        help="Model provider (openai-compatible, fake, or a built-in provider such as openai or anthropic)",
    ),
    model: str | None = typer.Option(None, "--model", help="Model name"),
    base_url: str | None = typer.Option(
        None, "--base-url", help="OpenAI-compatible base URL"
    ),
    api_key_env: str | None = typer.Option(
        None, "--api-key-env", help="Environment variable holding the model API key"
    ),
    model_input: str | None = typer.Option(
        None,
        "--model-input",
        help="Comma-separated model input modalities (text,image); default: detect or text,image",
    ),
    context_window: int | None = typer.Option(
        None,
        "--context-window",
        help="Model context window in tokens (default: 1048576)",
    ),
    reserve_tokens: int | None = typer.Option(
        None,
        "--reserve-tokens",
        help="Compact history when context tokens exceed contextWindow - reserveTokens (default: 248576)",
    ),
    keep_recent_tokens: int | None = typer.Option(
        None,
        "--keep-recent-tokens",
        help="Recent tokens kept verbatim by compaction (default: 20000)",
    ),
    reasoning: bool | None = typer.Option(
        None,
        "--reasoning/--no-reasoning",
        help="Whether the configured model supports thinking/reasoning",
    ),
    thinking_level: str | None = typer.Option(
        None,
        "--thinking-level",
        help="Reasoning level (off, minimal, low, medium, high, xhigh, max)",
    ),
    coding_tools: bool | None = typer.Option(
        None,
        "--coding-tools/--no-coding-tools",
        help=(
            "Enable or disable built-in coding tools (read, bash, edit, write, grep, "
            "find, ls) in the task workspace (default: enabled via agentHost.codingTools); "
            "local coding tools run without per-call approval prompts"
        ),
    ),
    fake_response: list[str] | None = typer.Option(
        None,
        "--fake-response",
        help="Scripted text reply for --provider fake; repeatable",
    ),
    system_prompt: str | None = typer.Option(
        None, "--system-prompt", help="Override the default agent system prompt"
    ),
):
    """Talk to the PAOS agent through the Python Host and Node Core."""
    import asyncio

    from PhyAgentOS.agent_host import (
        AgentHost,
        ApprovalDecision,
        ConversationStore,
        ModelConfig,
        load_skill_agent_tools,
    )
    from PhyAgentOS.agent_host.config import (
        normalize_model_input_modalities,
        resolve_model_input_modalities,
    )
    from PhyAgentOS.agent_host.worker import WorkerStartError
    from PhyAgentOS.cli.commands.agent_setup import (
        can_prompt,
        configure_model,
        resolve_credential,
    )
    from PhyAgentOS.config.loader import load_config
    from PhyAgentOS.config.paths import get_data_subdir
    from PhyAgentOS.interfaces.tui import AgentChatTUI
    from PhyAgentOS.skill_runtime.catalog import SkillCatalog
    from PhyAgentOS.skill_runtime.integration import (
        ActiveRuntimeRegistry,
        discover_active_runtime,
    )
    from PhyAgentOS.skill_runtime.state import RuntimeStateStore

    try:
        settings = load_config().agent_host
        selected_key_env = api_key_env if api_key_env is not None else settings.model.api_key_env
        credential = resolve_credential(
            provider or settings.model.provider,
            base_url or settings.model.base_url,
            selected_key_env,
        )
        if credential is None:
            model_override = any(
                value is not None for value in (provider, model, base_url, api_key_env)
            )
            if message is not None or model_override or not can_prompt():
                typer.echo(
                    "Missing model credentials. Run `paos setup` in a terminal "
                    "or supply an API key through the configured environment variable.",
                    err=True,
                )
                raise typer.Exit(1)
            settings.model = configure_model(settings.model)
            selected_key_env = settings.model.api_key_env
            credential = resolve_credential(
                settings.model.provider, settings.model.base_url, selected_key_env
            )
            if credential is None:
                raise ValueError("Model credentials are unavailable after setup.")
    except (OSError, ValueError) as error:
        typer.echo(f"Model setup error: {error}", err=True)
        raise typer.Exit(1) from error
    selected_provider = provider or settings.model.provider
    selected_model_name = model or settings.model.model
    selected_base_url = base_url or settings.model.base_url
    selected_context_window = (
        context_window
        if context_window is not None
        else settings.model.context_window
    )
    selected_reserve_tokens = (
        reserve_tokens
        if reserve_tokens is not None
        else settings.model.reserve_tokens
    )
    selected_keep_recent_tokens = (
        keep_recent_tokens
        if keep_recent_tokens is not None
        else settings.model.keep_recent_tokens
    )
    selected_reasoning = (
        reasoning if reasoning is not None else settings.model.reasoning
    )
    selected_thinking_level = (
        thinking_level
        if thinking_level is not None
        else settings.model.thinking_level
    )
    selected_coding_tools = (
        settings.coding_tools if coding_tools is None else coding_tools
    )
    try:
        if model_input is not None:
            configured_input = normalize_model_input_modalities(
                [part.strip() for part in model_input.split(",") if part.strip()]
            )
        elif settings.model.input is not None:
            configured_input = normalize_model_input_modalities(settings.model.input)
        else:
            configured_input = None
        resolved_input = configured_input
        if resolved_input is None and selected_provider == "openai-compatible":
            api_key = None
            if selected_key_env:
                api_key = (credential or {}).get(selected_key_env) or os.environ.get(
                    selected_key_env
                )
            resolved_input = resolve_model_input_modalities(
                None,
                base_url=selected_base_url,
                model=selected_model_name,
                api_key=api_key,
            )
    except ValueError as error:
        typer.echo(f"Model input error: {error}", err=True)
        raise typer.Exit(1) from error
    try:
        if selected_context_window is not None and selected_context_window <= 0:
            raise ValueError("contextWindow must be positive")
        if selected_reserve_tokens is not None and selected_reserve_tokens <= 0:
            raise ValueError("reserveTokens must be positive")
        if selected_keep_recent_tokens is not None and selected_keep_recent_tokens <= 0:
            raise ValueError("keepRecentTokens must be positive")
        if (
            selected_context_window is not None
            and selected_reserve_tokens is not None
            and selected_reserve_tokens >= selected_context_window
        ):
            raise ValueError("reserveTokens must be smaller than contextWindow")
        selected_model = ModelConfig(
            provider=selected_provider,
            model=selected_model_name,
            base_url=selected_base_url,
            api_key_env=selected_key_env,
            temperature=settings.model.temperature,
            max_tokens=settings.model.max_tokens,
            context_window=selected_context_window,
            reserve_tokens=selected_reserve_tokens,
            keep_recent_tokens=selected_keep_recent_tokens,
            reasoning=selected_reasoning,
            thinking_level=selected_thinking_level,
            input=resolved_input,
        )
    except ValueError as error:
        typer.echo(f"Model configuration error: {error}", err=True)
        raise typer.Exit(1) from error
    if selected_model.provider == "fake":
        if not fake_response:
            console.print(
                "[red]Error: --provider fake requires at least one --fake-response[/red]"
            )
            raise typer.Exit(1)
        from dataclasses import replace

        selected_model = replace(
            selected_model,
            fake_responses=tuple({"text": text} for text in fake_response),
        )
    store = ConversationStore(
        Path(settings.conversation_dir).expanduser()
        if settings.conversation_dir
        else None
    )
    selected_prompt = system_prompt or settings.system_prompt

    catalog = SkillCatalog()
    state_store = RuntimeStateStore()
    try:
        active_runtime = discover_active_runtime(
            catalog=catalog, state_store=state_store
        )
    except Exception as error:
        console.print(f"[red]Error: {error}[/red]")
        raise typer.Exit(1)
    registry = ActiveRuntimeRegistry(
        active_runtime,
        catalog=catalog,
        state_store=state_store,
        auto_refresh=True,
    )

    def reconcile_skill_runtime(_skill_name: str) -> None:
        # SkillAgentTools calls this after a lifecycle operation, before the
        # tool result is returned. Force the registry to observe the persisted
        # RuntimeState so the Host never dispatches the next Query to the old
        # runtime generation.
        registry.current()

    try:
        skill_tools = load_skill_agent_tools(
            on_runtime_change=reconcile_skill_runtime
        )
    except Exception as error:
        console.print(f"[red]Error: cannot load Skill management tools: {error}[/red]")
        raise typer.Exit(1)
    if active_runtime is None:
        console.print(
            "[dim]No active Skill runtime; Forge Query tools are unavailable until "
            "a Skill runtime is started.[/dim]"
        )
    else:
        console.print(
            f"[dim]Forge Skill: {active_runtime.skill_name} "
            f"({active_runtime.gateway_url})[/dim]"
        )
    if skill_tools is None:  # pragma: no cover - factory may explicitly return None
        console.print(
            "[yellow]Skill management tools are unavailable in this build.[/yellow]"
        )
    else:
        console.print("[dim]Skill management tools enabled.[/dim]")

    chat = AgentChatTUI(console)

    async def approve_skill_request(request):
        skill_name = getattr(request, "skill_name", None)
        profile = getattr(request, "profile", None)
        console.print(
            f"[bold yellow]Host approval required:[/bold yellow] {request.action} "
            f"{skill_name or ''}"
            + (f" profile={profile}" if profile else "")
        )
        task_id = getattr(request, "task_id", None)
        tool_id = getattr(request, "tool_id", None)
        if task_id:
            console.print(f"[dim]AgentTask: {task_id}[/dim]")
        if tool_id:
            console.print(f"[dim]Forge tool: {tool_id}[/dim]")
        console.print(
            "[dim]Arguments: "
            + json.dumps(request.arguments, ensure_ascii=False, sort_keys=True)
            + "[/dim]"
        )
        if request.action == "install":
            console.print(
                "[yellow]This downloads and installs a Skill bundle (code and assets).[/yellow]"
            )
        elif request.action == "start":
            console.print(
                "[yellow]This starts a Skill runtime that can execute local Skill code.[/yellow]"
            )
        elif request.action == "stop":
            console.print("[yellow]This stops the running Skill runtime.[/yellow]")
        elif request.action == "start_action":
            console.print(
                "[yellow]This can launch a physical Forge Action. Approval starts "
                "the task-bound call; admission is not completion.[/yellow]"
            )
        elif request.action == "start_session":
            console.print(
                "[yellow]This opens a task-bound Forge Session that can receive "
                "physical execution updates.[/yellow]"
            )
        elif request.action == "execute_local_tool":
            console.print(
                "[yellow]This runs a local coding tool in the agent workspace and may "
                "change files or execute shell commands.[/yellow]"
            )
        if not can_prompt():
            return ApprovalDecision(
                False, "host approval requires an interactive terminal"
            )
        try:
            subject = (
                "Forge"
                if task_id
                else "local coding tool"
                if request.action == "execute_local_tool"
                else "Skill"
            )
            prompt = f"Allow {subject} {request.action}?"
            if message is None:
                approved = await chat.confirm(prompt)
            else:
                approved = await asyncio.to_thread(typer.confirm, prompt, default=False)
        except (EOFError, KeyboardInterrupt):
            approved = False
        return ApprovalDecision(
            approved,
            "" if approved else "denied in terminal",
            approved_by="terminal",
        )

    class TerminalSkillApproval:
        async def approve(self, request):
            return await approve_skill_request(request)

    approval = TerminalSkillApproval() if can_prompt() else None
    task_workspace = str(get_data_subdir("agent"))

    async def run() -> None:
        from PhyAgentOS.agent_host.config import DEFAULT_SYSTEM_PROMPT
        from PhyAgentOS.agent_host.worker import SubprocessCoreTransport, default_worker_command

        async def start_worker() -> SubprocessCoreTransport:
            return await SubprocessCoreTransport.start(default_worker_command(), env=credential)

        host: AgentHost | None = None
        try:
            host = await AgentHost.create(
                store=store,
                conversation_id=conversation,
                model=selected_model,
                active_runtime=active_runtime,
                system_prompt=selected_prompt or DEFAULT_SYSTEM_PROMPT,
                transport_factory=start_worker if credential else None,
                skill_tools=skill_tools,
                runtime_provider=registry.current,
                approval=approval,
                catalog=catalog,
                state_store=state_store,
                task_workspace=task_workspace,
                coding_tools=selected_coding_tools,
                cleanup_timeout_s=60.0,
            )
            exit_code = await chat.run(host, message)
            if exit_code:
                raise typer.Exit(exit_code)
        except WorkerStartError as error:
            console.print(f"[red]Error: {error}[/red]")
            raise typer.Exit(1)
        except typer.Exit:
            raise
        except Exception as error:
            console.print(f"[red]Error: {error}[/red]")
            raise typer.Exit(1)
        finally:
            if host is not None:
                await host.close()
                if host.cleanup_warning:
                    console.print(host.cleanup_warning, style="yellow", markup=False)
            for client in registry.clients_for_close():
                await client.close()

    try:
        asyncio.run(run())
    except typer.Exit:
        raise
    except KeyboardInterrupt:
        console.print()
        raise typer.Exit(130)
