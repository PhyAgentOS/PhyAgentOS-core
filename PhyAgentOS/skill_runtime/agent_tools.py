"""Model-facing Skill discovery and lifecycle tools owned by the PAOS Host.

These tools are deliberately independent of any active Forge Gateway: they can
be declared and used on a cold host to inspect what is installed, read a Skill's
instructions, diagnose dependencies, install a Registry Skill, and explicitly
start or stop one managed Runtime.

The Host decides whether an operation is authorized before calling
``execute``. These tools never accept approval flags, local paths, static-index
paths, or Registry origins from model arguments.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import shutil
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterator

from PhyAgentOS.forge.agent_tools import ForgeToolResult
from PhyAgentOS.skill_runtime.catalog import SkillCatalog, SkillNotFoundError
from PhyAgentOS.skill_runtime.installation import (
    SkillInstallOutcome,
    SkillPackageSource,
    install_registry_skill,
    validate_skill_name,
)
from PhyAgentOS.skill_runtime.installer import (
    InstallerError,
    NodeInstaller,
    SkillInstaller,
)
from PhyAgentOS.skill_runtime.manager import RuntimeManager, RuntimeManagerError
from PhyAgentOS.skill_runtime.manifest import ManifestError, SkillManifest
from PhyAgentOS.skill_runtime.registry import (
    DownloadCache,
    RegistryClient,
    RegistryError,
    get_registry_base_url,
)
from PhyAgentOS.skill_runtime.state import RuntimeState, RuntimeStateStore, StateError

_READ_LIMIT_BYTES = 256 * 1024
_SEARCH_LIMIT = 100
_RUNTIME_ACTIVE_STATUSES = {"starting", "running", "stopping"}

RegistryFactory = Callable[[], SkillPackageSource]
CacheFactory = Callable[[], DownloadCache]
RuntimeChangeCallback = Callable[[str], Awaitable[None] | None]


class _ArgumentError(ValueError):
    """A model-supplied argument violates this tool's fixed contract."""


class _RuntimeConflictError(RuntimeError):
    """Starting would create a second managed Runtime."""


@dataclass(frozen=True)
class _Outcome:
    text: str
    payload: dict[str, Any]


def _schema(
    properties: dict[str, Any] | None = None,
    required: tuple[str, ...] = (),
) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties or {},
        "additionalProperties": False,
    }
    if required:
        schema["required"] = list(required)
    return schema


def _name_property() -> dict[str, Any]:
    return {
        "type": "string",
        "minLength": 1,
        "description": "Installed Skill name, not a filesystem path.",
    }


def _profile_property() -> dict[str, Any]:
    return {
        "type": "string",
        "minLength": 1,
        "description": "Runtime profile name declared by the Skill manifest.",
    }


def _declarations() -> list[dict[str, Any]]:
    return [
        {
            "name": "forge_skill_list",
            "description": (
                "List locally installed Forge Skills, their profiles, persisted "
                "runtime state, and bundles that could not be parsed. Read-only."
            ),
            "parameters": _schema(),
        },
        {
            "name": "forge_skill_search",
            "description": (
                "Search the configured Resource Registry for installable Forge "
                "Skills. Read-only; no registry origin or index can be supplied."
            ),
            "parameters": _schema(
                {"query": {"type": "string", "description": "Optional search text."}}
            ),
        },
        {
            "name": "forge_skill_inspect",
            "description": (
                "Inspect one installed Forge Skill: profiles, Tool allowlists, "
                "locked node artifacts, required assets and environment, and "
                "static readiness checks. Read-only."
            ),
            "parameters": _schema({"name": _name_property()}, ("name",)),
        },
        {
            "name": "forge_skill_read",
            "description": (
                "Read the installed instruction document (SKILL.md) of one "
                "Forge Skill. Read-only."
            ),
            "parameters": _schema({"name": _name_property()}, ("name",)),
        },
        {
            "name": "forge_skill_doctor",
            "description": (
                "Diagnose installed Forge Skills and the local runtime "
                "environment: Dora availability, Catalog errors, dataflow/assets, "
                "locked nodes, required environment variables, and runtime "
                "readiness. Read-only."
            ),
            "parameters": _schema(
                {
                    "name": {
                        **_name_property(),
                        "description": (
                            "Optional installed Skill name; omit to diagnose all."
                        ),
                    },
                    "profile": _profile_property(),
                }
            ),
        },
        {
            "name": "forge_runtime_status",
            "description": (
                "Reconcile and report one Skill's persisted runtime state, Dora "
                "flow, Gateway /tools, and Tool-context readiness. Read-only."
            ),
            "parameters": _schema({"name": _name_property()}, ("name",)),
        },
        {
            "name": "forge_runtime_logs",
            "description": (
                "Read the tail of one Skill's runtime lifecycle log. Read-only."
            ),
            "parameters": _schema(
                {
                    "name": _name_property(),
                    "lines": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 2000,
                        "default": 200,
                        "description": "Number of trailing log lines.",
                    },
                },
                ("name",),
            ),
        },
        {
            "name": "forge_skill_install",
            "description": (
                "Install or update one Forge Skill from the configured Resource "
                "Registry. Downloads are SHA-256/size verified; locked node "
                "artifacts are installed only from the configured Registry; a "
                "running Skill is never replaced. This call completes the install "
                "before returning a structured result. Host authorization is "
                "required before calling."
            ),
            "parameters": _schema(
                {
                    "name": _name_property(),
                    "version": {
                        "type": "string",
                        "minLength": 1,
                        "description": "Optional exact published version.",
                    },
                    "with_nodes": {
                        "type": "boolean",
                        "default": True,
                        "description": (
                            "Install missing locked node artifacts (default true)."
                        ),
                    },
                },
                ("name",),
            ),
        },
        {
            "name": "forge_runtime_start",
            "description": (
                "Start one installed Skill's declared runtime profile after the "
                "current RuntimeManager checks. Refuses to create a second "
                "managed Runtime. Host authorization is required before calling; "
                "the Host must refresh its active Runtime after this succeeds."
            ),
            "parameters": _schema(
                {"name": _name_property(), "profile": _profile_property()},
                ("name", "profile"),
            ),
        },
        {
            "name": "forge_runtime_stop",
            "description": (
                "Stop one managed Skill runtime through RuntimeManager without "
                "force. Refuses while non-terminal invocation/session/task "
                "references remain. Host authorization is required before "
                "calling; the Host must refresh its active Runtime afterward."
            ),
            "parameters": _schema({"name": _name_property()}, ("name",)),
        },
    ]


_ARGUMENTS: dict[str, dict[str, tuple[type, bool]]] = {
    "forge_skill_list": {},
    "forge_skill_search": {"query": (str, False)},
    "forge_skill_inspect": {"name": (str, True)},
    "forge_skill_read": {"name": (str, True)},
    "forge_skill_doctor": {"name": (str, False), "profile": (str, False)},
    "forge_runtime_status": {"name": (str, True)},
    "forge_runtime_logs": {"name": (str, True), "lines": (int, False)},
    "forge_skill_install": {
        "name": (str, True),
        "version": (str, False),
        "with_nodes": (bool, False),
    },
    "forge_runtime_start": {"name": (str, True), "profile": (str, True)},
    "forge_runtime_stop": {"name": (str, True)},
}


class SkillAgentTools:
    """A stable Skill tool surface that does not depend on the Forge Gateway."""

    def __init__(
        self,
        *,
        catalog: SkillCatalog | None = None,
        state_store: RuntimeStateStore | None = None,
        manager: RuntimeManager | None = None,
        installer: SkillInstaller | None = None,
        node_installer: NodeInstaller | None = None,
        registry_factory: RegistryFactory | None = None,
        cache_factory: CacheFactory | None = None,
        on_runtime_change: RuntimeChangeCallback | None = None,
    ) -> None:
        if state_store is None and installer is not None:
            state_store = installer.state_store
        elif state_store is None and node_installer is not None:
            state_store = node_installer.state_store
        self.state_store = state_store or RuntimeStateStore()
        if catalog is not None:
            self.catalog = catalog
        elif installer is not None:
            self.catalog = SkillCatalog(installer.root)
        else:
            self.catalog = SkillCatalog()
        self.manager = manager or RuntimeManager(
            catalog=self.catalog, state_store=self.state_store
        )
        self.installer = installer or SkillInstaller(
            self.catalog.root, state_store=self.state_store
        )
        self.node_installer = node_installer or NodeInstaller(
            state_store=self.state_store
        )
        self.registry_factory = registry_factory or RegistryClient
        self.cache_factory = cache_factory or DownloadCache
        self.on_runtime_change = on_runtime_change
        self._handlers: dict[
            str, Callable[[dict[str, Any]], Awaitable[_Outcome]]
        ] = {
            "forge_skill_list": self._list,
            "forge_skill_search": self._search,
            "forge_skill_inspect": self._inspect,
            "forge_skill_read": self._read,
            "forge_skill_doctor": self._doctor,
            "forge_runtime_status": self._status,
            "forge_runtime_logs": self._logs,
            "forge_skill_install": self._install,
            "forge_runtime_start": self._start,
            "forge_runtime_stop": self._stop,
        }

    def declarations(self) -> list[dict[str, Any]]:
        """Return the fixed model declarations for this tool surface."""
        return _declarations()

    async def execute(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        caller_id: str,
    ) -> ForgeToolResult:
        """Execute one registered Skill tool and return a model-facing result."""
        handler = self._handlers.get(name) if isinstance(name, str) else None
        if handler is None:
            return _error_result(
                name if isinstance(name, str) else str(name),
                caller_id,
                "tool_not_available",
                f"Tool {name!r} is not a registered Skill tool. Do not claim it ran.",
            )
        if not isinstance(arguments, dict):
            return _error_result(
                name,
                caller_id,
                "invalid_arguments",
                "Tool arguments must be a JSON object.",
            )
        try:
            cleaned = self._clean_arguments(name, arguments)
            outcome = await handler(cleaned)
        except _ArgumentError as error:
            return _error_result(name, caller_id, "invalid_arguments", str(error))
        except SkillNotFoundError as error:
            return _error_result(name, caller_id, "skill_not_installed", str(error))
        except ManifestError as error:
            return _error_result(name, caller_id, "invalid_manifest", str(error))
        except _RuntimeConflictError as error:
            return _error_result(name, caller_id, "runtime_conflict", str(error))
        except RuntimeManagerError as error:
            return _error_result(name, caller_id, "runtime_error", str(error))
        except StateError as error:
            return _error_result(name, caller_id, "state_error", str(error))
        except InstallerError as error:
            return _error_result(name, caller_id, "install_error", str(error))
        except RegistryError as error:
            return _error_result(name, caller_id, "registry_error", str(error))
        except ValueError as error:
            return _error_result(name, caller_id, "invalid_arguments", str(error))
        except OSError as error:
            return _error_result(name, caller_id, "io_error", str(error))
        except Exception as error:  # pragma: no cover - defensive tool boundary
            return _error_result(
                name,
                caller_id,
                "internal_error",
                f"{type(error).__name__}: {error}",
            )
        details = {
            "tool": name,
            "caller_id": caller_id,
            "ok": True,
            **outcome.payload,
        }
        return ForgeToolResult(
            content=[{"type": "text", "text": outcome.text}],
            is_error=False,
            details=details,
        )

    def _clean_arguments(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        spec = _ARGUMENTS[name]
        unknown = sorted(set(arguments) - set(spec))
        if unknown:
            raise _ArgumentError(
                "Unexpected argument(s): "
                + ", ".join(unknown)
                + ". This tool accepts only its declared parameters."
            )
        cleaned: dict[str, Any] = {}
        for key, (expected, required) in spec.items():
            if key not in arguments:
                if required:
                    raise _ArgumentError(f"Missing required argument: {key}")
                continue
            value = arguments[key]
            if expected is int:
                if isinstance(value, bool) or not isinstance(value, int):
                    raise _ArgumentError(f"{key} must be an integer")
            elif not isinstance(value, expected):
                raise _ArgumentError(
                    f"{key} must be {expected.__name__}"
                )
            if isinstance(value, str):
                if key != "query" and not value.strip():
                    raise _ArgumentError(f"{key} must be a non-empty string")
                if key == "query":
                    value = value.strip()[:200]
            cleaned[key] = value
        if name == "forge_runtime_logs":
            lines = cleaned.get("lines", 200)
            if not 1 <= lines <= 2000:
                raise _ArgumentError("lines must be between 1 and 2000")
            cleaned["lines"] = lines
        if (
            name == "forge_skill_doctor"
            and "profile" in cleaned
            and "name" not in cleaned
        ):
            raise _ArgumentError("profile requires the Skill name")
        if "name" in cleaned:
            cleaned["name"] = validate_skill_name(cleaned["name"])
        if "profile" in cleaned:
            profile = cleaned["profile"].strip()
            if not profile:
                raise _ArgumentError("profile must be a non-empty string")
            cleaned["profile"] = profile
        if "version" in cleaned:
            version = cleaned["version"].strip()
            if not version:
                raise _ArgumentError("version must be a non-empty string")
            cleaned["version"] = version
        if "with_nodes" in cleaned and not isinstance(cleaned["with_nodes"], bool):
            raise _ArgumentError("with_nodes must be a boolean")
        return cleaned

    async def _list(self, arguments: dict[str, Any]) -> _Outcome:
        return await asyncio.to_thread(self._list_sync)

    def _list_sync(self) -> _Outcome:
        skills: list[dict[str, Any]] = []
        for manifest in self.catalog.list():
            state = self.state_store.load(manifest.name)
            skills.append(
                {
                    "name": manifest.name,
                    "version": manifest.version,
                    "description": manifest.description,
                    "profiles": sorted(manifest.profiles),
                    "required_tools": list(manifest.required_tools),
                    "runtime": _state_summary(state),
                }
            )
        invalid = self.catalog.errors()
        payload = {"skills": skills, "invalid": invalid}
        return _Outcome(
            _json_text(f"Installed Forge Skills: {len(skills)}", payload),
            payload,
        )

    async def _search(self, arguments: dict[str, Any]) -> _Outcome:
        query = arguments.get("query", "")
        return await asyncio.to_thread(self._search_sync, query)

    def _search_sync(self, query: str) -> _Outcome:
        with _open_source(self.registry_factory) as source:
            entries = source.search_skills(query)
        rows: list[dict[str, str]] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            row = {
                key: str(entry[key])[:500]
                for key in ("name", "version", "description")
                if entry.get(key) is not None
            }
            if row.get("name"):
                rows.append(row)
        truncated = len(rows) > _SEARCH_LIMIT
        rows = rows[:_SEARCH_LIMIT]
        payload = {"query": query, "skills": rows, "truncated": truncated}
        title = f"Registry Skills matching {query!r}: {len(rows)}"
        if truncated:
            title += f" (showing first {_SEARCH_LIMIT})"
        return _Outcome(_json_text(title, payload), payload)

    async def _inspect(self, arguments: dict[str, Any]) -> _Outcome:
        return await asyncio.to_thread(self._inspect_sync, arguments["name"])

    def _inspect_sync(self, name: str) -> _Outcome:
        manifest = self.catalog.get(name)
        state = self.state_store.load(name)
        profiles = self._profiles_payload(manifest)
        payload = {
            "name": manifest.name,
            "version": manifest.version,
            "description": manifest.description,
            "gateway_url": manifest.gateway_url,
            "skill_document": manifest.skill_document.as_posix(),
            "required_tools": list(manifest.required_tools),
            "profiles": profiles,
            "static_ok": all(
                profile["dataflow_present"]
                and all(binary["installed"] for binary in profile["required_binaries"])
                and all(asset["present"] for asset in profile["required_assets"])
                and not profile["missing_environment"]
                for profile in profiles.values()
            ),
            "artifacts": {
                "resolver": manifest.artifacts.resolver,
                "nodes": {
                    node_id: _node_lock_payload(lock)
                    for node_id, lock in sorted(manifest.artifacts.nodes.items())
                },
            },
            "runtime": _state_summary(state),
        }
        return _Outcome(
            _json_text(f"Forge Skill {name} {manifest.version}", payload), payload
        )

    async def _read(self, arguments: dict[str, Any]) -> _Outcome:
        return await asyncio.to_thread(self._read_sync, arguments["name"])

    def _read_sync(self, name: str) -> _Outcome:
        manifest = self.catalog.get(name)
        document = manifest.resolve_bundle_path(manifest.skill_document)
        size = document.stat().st_size
        with document.open("rb") as handle:
            data = handle.read(_READ_LIMIT_BYTES + 1)
        truncated = size > _READ_LIMIT_BYTES or len(data) > _READ_LIMIT_BYTES
        text = data[:_READ_LIMIT_BYTES].decode("utf-8", errors="replace")
        header = (
            f"Forge Skill {manifest.name} {manifest.version} "
            f"document {manifest.skill_document.as_posix()}\n\n"
        )
        if truncated:
            header += (
                f"[document truncated at {_READ_LIMIT_BYTES} bytes; "
                f"full size is {size} bytes]\n\n"
            )
        payload = {
            "name": manifest.name,
            "version": manifest.version,
            "document": manifest.skill_document.as_posix(),
            "size_bytes": size,
            "truncated": truncated,
        }
        return _Outcome(header + text, payload)

    async def _doctor(self, arguments: dict[str, Any]) -> _Outcome:
        return await asyncio.to_thread(
            self._doctor_sync, arguments.get("name"), arguments.get("profile")
        )

    def _doctor_sync(self, name: str | None, profile: str | None) -> _Outcome:
        findings: list[dict[str, Any]] = []
        dora = shutil.which("dora")
        if dora is None:
            findings.append(
                {
                    "severity": "warning",
                    "code": "dora_missing",
                    "message": "dora is not available on PATH; runtime start will fail.",
                }
            )
        try:
            get_registry_base_url()
            registry_configured = True
        except Exception:
            registry_configured = False
            findings.append(
                {
                    "severity": "warning",
                    "code": "registry_unconfigured",
                    "message": "Resource Registry URL is not configured.",
                }
            )
        catalog_errors = self.catalog.errors()
        for skill_name, message in sorted(catalog_errors.items()):
            findings.append(
                {
                    "severity": "error",
                    "code": "invalid_manifest",
                    "skill": skill_name,
                    "message": message,
                }
            )
        if name is not None:
            manifests = [self.catalog.get(name)]
            if profile is not None and profile not in manifests[0].profiles:
                available = ", ".join(sorted(manifests[0].profiles))
                raise _ArgumentError(
                    f"Unknown profile {profile!r}; available profiles: {available}"
                )
        else:
            manifests = self.catalog.list()
        skills: list[dict[str, Any]] = []
        for manifest in manifests:
            selected = [profile] if profile is not None else sorted(manifest.profiles)
            skill_payload: dict[str, Any] = {
                "name": manifest.name,
                "version": manifest.version,
                "runtime": _state_summary(self.state_store.load(manifest.name)),
                "profiles": {},
            }
            profiles = self._profiles_payload(manifest)
            for profile_name in selected:
                profile_payload = profiles[profile_name]
                skill_payload["profiles"][profile_name] = profile_payload
                if not profile_payload["dataflow_present"]:
                    findings.append(
                        {
                            "severity": "error",
                            "code": "dataflow_missing",
                            "skill": manifest.name,
                            "profile": profile_name,
                            "message": (
                                "Profile dataflow is missing: "
                                f"{profile_payload['dataflow']}"
                            ),
                        }
                    )
                for binary in profile_payload["required_binaries"]:
                    if not binary["installed"]:
                        findings.append(
                            {
                                "severity": "error",
                                "code": "node_missing",
                                "skill": manifest.name,
                                "profile": profile_name,
                                "message": (
                                    f"Required locked node is not installed: "
                                    f"{binary['name']}"
                                ),
                            }
                        )
                for asset in profile_payload["required_assets"]:
                    if not asset["present"]:
                        findings.append(
                            {
                                "severity": "error",
                                "code": "asset_missing",
                                "skill": manifest.name,
                                "profile": profile_name,
                                "message": (
                                    f"Required asset is missing: {asset['path']}"
                                ),
                            }
                        )
                for variable in profile_payload["missing_environment"]:
                    findings.append(
                        {
                            "severity": "error",
                            "code": "environment_missing",
                            "skill": manifest.name,
                            "profile": profile_name,
                            "message": (
                                f"Required environment variable is not set: {variable}"
                            ),
                        }
                    )
            try:
                report = self.manager.status(manifest.name)
            except Exception as error:
                findings.append(
                    {
                        "severity": "warning",
                        "code": "runtime_status_unavailable",
                        "skill": manifest.name,
                        "message": f"Cannot reconcile live runtime status: {error}",
                    }
                )
                skill_payload["runtime_report"] = {
                    "available": False,
                    "error": str(error),
                }
            else:
                skill_payload["runtime_report"] = _status_payload(report)
                if (
                    report.state is not None
                    and report.state.status == "running"
                    and not report.ready
                ):
                    findings.append(
                        {
                            "severity": "error",
                            "code": "runtime_not_ready",
                            "skill": manifest.name,
                            "message": "Runtime state is running but live readiness failed.",
                        }
                    )
            skills.append(skill_payload)
        payload = {
            "ok": not any(item["severity"] == "error" for item in findings),
            "environment": {
                "dora": dora,
                "registry_configured": registry_configured,
                "catalog_errors": catalog_errors,
            },
            "skills": skills,
            "findings": findings,
        }
        errors = sum(1 for item in findings if item["severity"] == "error")
        warnings = sum(1 for item in findings if item["severity"] == "warning")
        title = (
            f"Forge Skill doctor: {errors} error(s), {warnings} warning(s)"
            if findings
            else "Forge Skill doctor: no problems found"
        )
        return _Outcome(_json_text(title, payload), payload)

    async def _status(self, arguments: dict[str, Any]) -> _Outcome:
        return await asyncio.to_thread(self._status_sync, arguments["name"])

    def _status_sync(self, name: str) -> _Outcome:
        self.catalog.get(name)
        report = self.manager.status(name)
        payload = {"name": name, **_status_payload(report)}
        if report.state is None:
            text = f"Skill {name!r}: not started"
        else:
            text = _json_text(
                f"Skill {name!r} runtime: {report.state.status}", payload
            )
        return _Outcome(text, payload)

    async def _logs(self, arguments: dict[str, Any]) -> _Outcome:
        return await asyncio.to_thread(
            self._logs_sync, arguments["name"], arguments.get("lines", 200)
        )

    def _logs_sync(self, name: str, lines: int) -> _Outcome:
        content = self.manager.read_logs(name, lines=lines)
        payload = {
            "name": name,
            "lines_requested": lines,
            "content_length": len(content),
        }
        return _Outcome(
            content if content else "No runtime lifecycle logs recorded.", payload
        )

    async def _install(self, arguments: dict[str, Any]) -> _Outcome:
        return await asyncio.to_thread(
            self._install_sync,
            arguments["name"],
            arguments.get("version"),
            arguments.get("with_nodes", True),
        )

    def _install_sync(
        self, name: str, version: str | None, with_nodes: bool
    ) -> _Outcome:
        cache = self.cache_factory()
        try:
            with _open_source(self.registry_factory) as source:
                outcome = install_registry_skill(
                    name,
                    version=version,
                    with_nodes=with_nodes,
                    source=source,
                    cache=cache,
                    catalog=self.catalog,
                    installer=self.installer,
                    node_installer=self.node_installer,
                )
        finally:
            cache.close()
        payload = _install_payload(outcome)
        if outcome.status == "already_installed":
            text = (
                f"Forge Skill {outcome.name!r} {outcome.version} is already installed."
            )
        else:
            text = f"Installed Forge Skill {outcome.name!r} {outcome.version}."
        if outcome.missing_nodes:
            text += (
                " Missing locked Node(s); start remains blocked until they are "
                f"installed: {', '.join(outcome.missing_nodes)}."
            )
        else:
            installed_nodes = [
                record.node_id
                for record in outcome.nodes
                if record.status == "installed"
            ]
            if installed_nodes:
                text += f" Installed Node(s): {', '.join(installed_nodes)}."
        return _Outcome(text, payload)

    async def _start(self, arguments: dict[str, Any]) -> _Outcome:
        outcome = await asyncio.to_thread(
            self._start_sync, arguments["name"], arguments["profile"]
        )
        return await self._with_runtime_refresh(outcome)

    def _start_sync(self, name: str, profile: str) -> _Outcome:
        conflicts = []
        for manifest in self.catalog.list():
            if manifest.name == name:
                continue
            state = self.state_store.load(manifest.name)
            if state is not None and state.status in _RUNTIME_ACTIVE_STATUSES:
                conflicts.append(manifest.name)
        if conflicts:
            raise _RuntimeConflictError(
                "Another managed Skill runtime is active "
                f"({', '.join(sorted(conflicts))}); stop it before starting "
                f"{name!r}."
            )
        state = self.manager.start(name, profile)
        status_error: str | None = None
        report = None
        try:
            report = self.manager.status(name)
        except Exception as error:
            status_error = str(error)
        payload: dict[str, Any] = {
            "name": name,
            "profile": profile,
            "runtime_changed": True,
            "state": state.to_dict(),
            "ready": bool(report and report.ready),
        }
        if report is not None:
            payload.update(
                {
                    "flow_running": report.flow_running,
                    "gateway_ready": report.gateway_ready,
                    "tool_contexts": dict(report.tool_contexts),
                }
            )
        if status_error is not None:
            payload["status_error"] = status_error
        text = (
            f"Started Forge Skill {name!r} with profile {profile!r} "
            f"(flow={state.flow_name})."
        )
        if status_error is not None:
            text += f" Live readiness could not be reconciled: {status_error}."
        elif report is not None and not report.ready:
            text += (
                " The runtime started but live readiness is not confirmed; "
                "run forge_skill_doctor."
            )
        return _Outcome(text, payload)

    async def _stop(self, arguments: dict[str, Any]) -> _Outcome:
        outcome = await asyncio.to_thread(self._stop_sync, arguments["name"])
        return await self._with_runtime_refresh(outcome)

    def _stop_sync(self, name: str) -> _Outcome:
        state = self.manager.stop(name)
        payload: dict[str, Any] = {
            "name": name,
            "runtime_changed": True,
            "state": state.to_dict(),
        }
        text = f"Stopped Forge Skill {name!r}; runtime status is {state.status}."
        return _Outcome(text, payload)

    async def _with_runtime_refresh(self, outcome: _Outcome) -> _Outcome:
        name = outcome.payload.get("name")
        if not isinstance(name, str):
            return outcome
        refresh_error = await self._notify_runtime_change(name)
        if refresh_error is None:
            return outcome
        payload = {**outcome.payload, "refresh_error": refresh_error}
        text = (
            f"{outcome.text} Host runtime refresh failed: {refresh_error}."
        )
        return _Outcome(text, payload)

    def _profiles_payload(self, manifest: SkillManifest) -> dict[str, Any]:
        locks = {
            lock.entrypoint: lock for lock in manifest.artifacts.nodes.values()
        }
        profiles: dict[str, Any] = {}
        for profile_name, profile in sorted(manifest.profiles.items()):
            required_binaries = []
            for relative in profile.required_binaries:
                name = relative.as_posix()
                lock = locks.get(name)
                installed = False
                if lock is not None:
                    try:
                        installed = self.node_installer.satisfies(lock)
                    except Exception:
                        installed = False
                required_binaries.append(
                    {"name": name, "installed": installed, "locked": lock is not None}
                )
            required_assets = []
            for relative in profile.required_assets:
                required_assets.append(
                    {
                        "path": relative.as_posix(),
                        "present": _bundle_file_present(manifest, relative),
                    }
                )
            profiles[profile_name] = {
                "dataflow": profile.dataflow.as_posix(),
                "dataflow_present": _bundle_file_present(manifest, profile.dataflow),
                "startup_timeout_s": profile.startup_timeout_s,
                "tools": list(manifest.tools_for_profile(profile_name)),
                "required_binaries": required_binaries,
                "required_assets": required_assets,
                "required_environment": list(profile.required_environment),
                "missing_environment": [
                    variable
                    for variable in profile.required_environment
                    if not os.environ.get(variable)
                ],
                "environment_keys": sorted(profile.environment),
            }
        return profiles

    async def _notify_runtime_change(self, name: str) -> str | None:
        callback = self.on_runtime_change
        if callback is None:
            return None
        try:
            value = callback(name)
            if inspect.isawaitable(value):
                await value
        except Exception as error:
            return f"{type(error).__name__}: {error}"
        return None


@contextmanager
def _open_source(factory: RegistryFactory) -> Iterator[SkillPackageSource]:
    source = factory()
    try:
        yield source
    finally:
        close = getattr(source, "close", None)
        if callable(close):
            close()


def _bundle_file_present(manifest: SkillManifest, relative: Path) -> bool:
    try:
        return manifest.resolve_bundle_path(relative).is_file()
    except (ManifestError, OSError, ValueError):
        return False


def _node_lock_payload(lock: Any) -> dict[str, Any]:
    return {
        "artifact_id": lock.artifact_id,
        "version": lock.version,
        "platform": lock.platform,
        "arch": lock.arch,
        "artifact_type": lock.artifact_type,
        "entrypoint": lock.entrypoint,
        "sha256": lock.sha256,
    }


def _install_payload(outcome: SkillInstallOutcome) -> dict[str, Any]:
    return {
        "name": outcome.name,
        "version": outcome.version,
        "status": outcome.status,
        "previous_version": outcome.previous_version,
        "bundle_sha256": outcome.bundle_sha256,
        "requested_version": outcome.requested_version,
        "missing_nodes": list(outcome.missing_nodes),
        "nodes": [
            {
                "node_id": record.node_id,
                "artifact_id": record.artifact_id,
                "status": record.status,
                "entrypoint": record.entrypoint,
                "sha256": record.sha256,
            }
            for record in outcome.nodes
        ],
        "runtime_changed": False,
    }


def _state_summary(state: RuntimeState | None) -> dict[str, Any]:
    if state is None:
        return {"status": "not_started"}
    return {
        "status": state.status,
        "profile": state.profile,
        "runtime_instance_id": state.runtime_instance_id,
        "updated_at": state.updated_at,
        "last_error": state.last_error,
        "active_invocations": len(state.active_invocations),
        "active_sessions": len(state.active_sessions),
        "active_task_bindings": len(state.active_task_bindings),
    }


def _status_payload(report: Any) -> dict[str, Any]:
    return {
        "state": None if report.state is None else report.state.to_dict(),
        "ready": report.ready,
        "flow_running": report.flow_running,
        "gateway_ready": report.gateway_ready,
        "tool_contexts": dict(report.tool_contexts),
    }


def _json_text(title: str, payload: dict[str, Any]) -> str:
    rendered = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    return f"{title}\n{rendered}"


def _error_result(
    tool: str,
    caller_id: str,
    code: str,
    message: str,
) -> ForgeToolResult:
    return ForgeToolResult(
        content=[{"type": "text", "text": f"Tool {tool!r} failed ({code}): {message}"}],
        is_error=True,
        details={
            "tool": tool,
            "caller_id": caller_id,
            "ok": False,
            "error": code,
            "message": message,
        },
    )


__all__ = ["SkillAgentTools"]
