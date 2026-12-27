"""Shared Skill installation workflow for the CLI and Agent tools.

The CLI and the model-facing Skill tools need the same verification order:
preview the bundle, install only SHA-256-pinned node artifacts, refuse to
replace a running Skill, and commit the bundle last. This module owns that
sequence; callers provide the package source and, when they need progress
output, the download cache.
"""

from __future__ import annotations

import tempfile
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Protocol

from PhyAgentOS.skill_runtime.catalog import SkillCatalog, SkillNotFoundError
from PhyAgentOS.skill_runtime.installer import (
    InstallerError,
    NodeInstaller,
    SkillInstaller,
)
from PhyAgentOS.skill_runtime.manifest import NodeLock, SkillManifest
from PhyAgentOS.skill_runtime.registry import (
    DownloadCache,
    RegistryArtifact,
    RegistryClient,
    RegistryError,
)
from PhyAgentOS.skill_runtime.state import RuntimeStateStore


class SkillPackageSource(Protocol):
    """The subset of RegistryClient/StaticPackageIndex used for installation."""

    def skill(self, name: str, version: str | None = None) -> RegistryArtifact: ...

    def node(
        self,
        artifact_id: str,
        *,
        expected_sha256: str | None = None,
    ) -> RegistryArtifact: ...


@dataclass(frozen=True)
class NodeInstallRecord:
    """What happened to one node lock during a Skill installation."""

    node_id: str
    artifact_id: str
    status: str
    entrypoint: str
    sha256: str


@dataclass(frozen=True)
class SkillInstallOutcome:
    """Structured result shared by the CLI and model-facing install tool."""

    name: str
    version: str
    status: str
    previous_version: str | None
    bundle_sha256: str
    requested_version: str | None
    nodes: tuple[NodeInstallRecord, ...]
    missing_nodes: tuple[str, ...]


def validate_skill_name(name: Any) -> str:
    """Reject empty names and filesystem-like names before any lookup."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Skill name must be a non-empty string")
    if name in {"", ".", ".."} or "/" in name or "\\" in name:
        raise ValueError("Skill name must be a directory-safe installed name")
    return name


def install_registry_skill(
    name: str,
    *,
    version: str | None = None,
    with_nodes: bool = True,
    source: SkillPackageSource | None = None,
    cache: DownloadCache | None = None,
    catalog: SkillCatalog | None = None,
    installer: SkillInstaller | None = None,
    node_installer: NodeInstaller | None = None,
) -> SkillInstallOutcome:
    """Install one Skill using the configured Registry unless a source is given.

    ``source`` is injected by the CLI when it uses a static index and by tests.
    The model-facing tool never receives a source or registry origin.
    """
    validate_skill_name(name)
    if version is not None and (not isinstance(version, str) or not version.strip()):
        raise ValueError("Skill version must be a non-empty string when provided")
    with ExitStack() as stack:
        active_source = source
        if active_source is None:
            active_source = stack.enter_context(_owned_source(RegistryClient))
        artifact = active_source.skill(name, version)
        if artifact.sha256 is None or artifact.size is None:
            raise RegistryError(
                "registry Skill artifact is missing sha256 or size metadata"
            )
        if (
            version is not None
            and artifact.version is not None
            and artifact.version != version
        ):
            raise RegistryError(
                f"Registry returned Skill version {artifact.version!r}; "
                f"requested version was {version!r}"
            )
        owned_cache = cache is None
        active_cache = cache or DownloadCache()
        try:
            archive = active_cache.download(artifact)
            return install_skill_bundle(
                archive,
                expected_sha256=artifact.sha256,
                expected_version=version,
                source=active_source,
                with_nodes=with_nodes,
                cache=active_cache,
                catalog=catalog,
                installer=installer,
                node_installer=node_installer,
            )
        finally:
            if owned_cache:
                active_cache.close()


def install_skill_bundle(
    archive: Path,
    *,
    expected_sha256: str,
    expected_version: str | None = None,
    source: SkillPackageSource | None = None,
    source_factory: Callable[[], SkillPackageSource] | None = None,
    with_nodes: bool = True,
    cache: DownloadCache | None = None,
    catalog: SkillCatalog | None = None,
    installer: SkillInstaller | None = None,
    node_installer: NodeInstaller | None = None,
) -> SkillInstallOutcome:
    """Preview, verify, install nodes, and atomically commit one bundle."""
    if not isinstance(expected_sha256, str) or not expected_sha256:
        raise ValueError("expected_sha256 is required for Skill installation")
    active_installer = installer or SkillInstaller()
    active_catalog = catalog or SkillCatalog(active_installer.root)
    active_node_installer = node_installer or NodeInstaller(
        state_store=active_installer.state_store
    )
    owned_cache = cache is None
    active_cache = cache or DownloadCache()
    try:
        with tempfile.TemporaryDirectory(prefix="paos-skill-preview-") as directory:
            preview_root = Path(directory)
            preview = SkillInstaller(
                preview_root / "skills",
                state_store=RuntimeStateStore(preview_root / "run"),
            ).install(archive, expected_sha256=expected_sha256)
            if expected_version is not None and preview.version != expected_version:
                raise InstallerError(
                    f"Registry returned Skill {preview.name!r} version "
                    f"{preview.version!r}; requested version was {expected_version!r}"
                )
            nodes, missing = _ensure_nodes(
                preview,
                node_installer=active_node_installer,
                source=source,
                source_factory=source_factory,
                with_nodes=with_nodes,
                cache=active_cache,
            )
            try:
                local = active_catalog.get(preview.name)
            except SkillNotFoundError:
                local = None
            if local == preview:
                return SkillInstallOutcome(
                    name=preview.name,
                    version=preview.version,
                    status="already_installed",
                    previous_version=local.version,
                    bundle_sha256=expected_sha256.lower(),
                    requested_version=expected_version,
                    nodes=nodes,
                    missing_nodes=missing,
                )
            installed = active_installer.install(
                archive, expected_sha256=expected_sha256
            )
            return SkillInstallOutcome(
                name=installed.name,
                version=installed.version,
                status="installed",
                previous_version=None if local is None else local.version,
                bundle_sha256=expected_sha256.lower(),
                requested_version=expected_version,
                nodes=nodes,
                missing_nodes=missing,
            )
    finally:
        if owned_cache:
            active_cache.close()


def _ensure_nodes(
    manifest: SkillManifest,
    *,
    node_installer: NodeInstaller,
    source: SkillPackageSource | None,
    source_factory: Callable[[], SkillPackageSource] | None,
    with_nodes: bool,
    cache: DownloadCache,
) -> tuple[tuple[NodeInstallRecord, ...], tuple[str, ...]]:
    """Install missing node locks from the configured source when requested."""
    statuses: dict[str, str] = {}
    for node_id, lock in sorted(manifest.artifacts.nodes.items()):
        statuses[node_id] = (
            "already_present" if node_installer.satisfies(lock) else "pending"
        )
    pending = {
        node_id: lock
        for node_id, lock in manifest.artifacts.nodes.items()
        if statuses[node_id] == "pending"
    }
    if pending and not with_nodes:
        for node_id in pending:
            statuses[node_id] = "skipped"
    elif pending:
        with ExitStack() as stack:
            active_source = source
            if (
                active_source is not None
                and source_factory is None
                and manifest.artifacts.resolver != "registry"
            ):
                # A Registry-installed bundle with a local node resolver keeps
                # the CLI behaviour: report missing nodes instead of fetching
                # unlisted artifacts from the Registry.
                active_source = None
            if active_source is None and source_factory is not None:
                active_source = stack.enter_context(_owned_source(source_factory))
            elif active_source is None and manifest.artifacts.resolver == "registry":
                active_source = stack.enter_context(_owned_source(RegistryClient))
            if active_source is None:
                for node_id in pending:
                    statuses[node_id] = "missing"
            else:
                for node_id, lock in sorted(pending.items()):
                    _install_node(
                        node_id,
                        lock,
                        source=active_source,
                        cache=cache,
                        node_installer=node_installer,
                    )
                    statuses[node_id] = "installed"

    nodes = tuple(
        NodeInstallRecord(
            node_id=node_id,
            artifact_id=lock.artifact_id,
            status=statuses[node_id],
            entrypoint=lock.entrypoint,
            sha256=lock.sha256,
        )
        for node_id, lock in sorted(manifest.artifacts.nodes.items())
    )
    missing = tuple(
        record.node_id for record in nodes if record.status in {"missing", "skipped"}
    )
    return nodes, missing


@contextmanager
def _owned_source(
    factory: Callable[[], SkillPackageSource],
) -> Iterator[SkillPackageSource]:
    source = factory()
    try:
        yield source
    finally:
        close = getattr(source, "close", None)
        if callable(close):
            close()


def _install_node(
    node_id: str,
    lock: NodeLock,
    *,
    source: SkillPackageSource,
    cache: DownloadCache,
    node_installer: NodeInstaller,
) -> None:
    artifact = source.node(lock.artifact_id, expected_sha256=lock.sha256)
    if artifact.sha256 != lock.sha256:
        raise InstallerError(
            f"Registry digest for Node {node_id!r} does not match Skill lock"
        )
    if artifact.size is None:
        raise RegistryError(
            f"Registry Node {node_id!r} artifact is missing size metadata"
        )
    archive = cache.download(artifact)
    node_installer.install(archive, lock)
    if not node_installer.satisfies(lock):
        raise InstallerError(
            f"Installed Node executable for {node_id!r} does not satisfy the Skill lock"
        )


__all__ = [
    "NodeInstallRecord",
    "SkillInstallOutcome",
    "SkillPackageSource",
    "install_registry_skill",
    "install_skill_bundle",
    "validate_skill_name",
]
