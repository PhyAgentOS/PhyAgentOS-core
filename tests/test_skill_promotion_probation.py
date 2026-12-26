from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

from PhyAgentOS.agent.experience.contracts import (
    ExperienceAssessment,
    LineageOutcome,
    RevisionOutcome,
    RevisionProbation,
    ScopedLesson,
    SkillActivation,
    SkillWorkflowProposal,
    TaskEpisode,
    TaskOutcomeEnvelope,
)
from PhyAgentOS.agent.experience.coordinator import ExperienceCoordinator
from PhyAgentOS.agent.experience.evolution import SkillEvolutionError, SkillEvolutionManager
from PhyAgentOS.agent.experience.store import ExperienceStore
from PhyAgentOS.agent.skills import SkillsLoader
from PhyAgentOS.config.schema import AgentEvolutionConfig

SKILL_TEXT = """---
name: demo-workflow
description: Use for repeatable demo workflows.
always: false
---

# Demo Workflow

Human-authored instructions must survive evolution.
"""


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def document_sha256(workspace: Path, name: str = "demo-workflow") -> str:
    path = workspace / "skills" / name / "SKILL.md"
    return hashlib.sha256(path.read_bytes()).hexdigest()


def activation(
    name: str = "demo-workflow",
    *,
    source: str = "workspace",
    content_sha256: str | None = None,
) -> SkillActivation:
    return SkillActivation(
        activation_id=f"activation_{name}",
        skill_name=name,
        role="primary",
        source=source,
        content_sha256=content_sha256 or sha256_text(SKILL_TEXT),
    )


def outcome(
    root: str,
    *,
    verdict: str = "success",
    include_failed_attempt: bool = False,
) -> TaskOutcomeEnvelope:
    lineage = []
    if include_failed_attempt:
        lineage.append(
            LineageOutcome(
                session_ref=f"{root}-parent",
                action_semantics="physical-action",
                semantic_verdict="replan_required",
                reason="first workflow missed the target",
            )
        )
    lineage.append(
        LineageOutcome(
            session_ref=root,
            action_semantics="physical-action",
            semantic_verdict=verdict,
        )
    )
    status = "satisfied" if verdict == "success" else "unsatisfied"
    if verdict == "inconclusive":
        status = "unknown"
    return TaskOutcomeEnvelope(
        task_id=root,
        root_task_id=root,
        goal="complete the demo",
        success_criteria=["demo is complete"],
        final_verdict=verdict,
        criteria_statuses={"demo is complete": status},
        lineage=lineage,
    )


def episode(
    root: str,
    *,
    verdict: str = "success",
    include_failed_attempt: bool = False,
    skill: SkillActivation | None = None,
    document: str | None = None,
    activations: list[SkillActivation] | None = None,
) -> TaskEpisode:
    if activations is None:
        activations = [skill or activation()]
    return TaskEpisode(
        episode_id=f"episode_{root}",
        root_task_id=root,
        task_summary="run the repeatable demo",
        goal="complete the demo",
        success_criteria=["demo is complete"],
        skill_activations=activations,
        skill_document_sha256=document if document is not None else sha256_text(SKILL_TEXT),
        outcome=outcome(
            root, verdict=verdict, include_failed_attempt=include_failed_attempt
        ),
    )


def proposal(
    *,
    skill_name: str = "demo-workflow",
    workflow_key: str = "verified-demo-workflow",
    operation: str = "update",
) -> SkillWorkflowProposal:
    return SkillWorkflowProposal(
        operation=operation,
        skill_name=skill_name,
        workflow_key=workflow_key,
        description="Run repeatable demo workflows with verification.",
        preconditions=["The live environment is ready"],
        steps=["Inspect live capabilities", "Execute the selected high-level action"],
        verification_checkpoints=["Verify the task-level goal from evidence"],
        recovery_guidance=["Use scoped failure evidence to re-plan"],
        applicability_boundaries=["Only use for the repeatable demo workflow"],
    )


def success_assessment(**proposal_kwargs) -> ExperienceAssessment:
    return ExperienceAssessment(
        outcome="success",
        reusable=True,
        confidence=0.95,
        rationale="The complete workflow succeeded with semantic evidence.",
        skill_candidate=proposal(**proposal_kwargs),
    )


def failure_assessment() -> ExperienceAssessment:
    return ExperienceAssessment(
        outcome="failure",
        reusable=False,
        confidence=0.8,
        rationale="The task failed; no reusable workflow change is proposed.",
    )


def ignored_assessment() -> ExperienceAssessment:
    return ExperienceAssessment(
        outcome="ignored",
        reusable=False,
        confidence=0.5,
        rationale="The outcome is diagnostic only.",
    )


class ProbationEvolutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp.name)
        skill_path = self.workspace / "skills" / "demo-workflow" / "SKILL.md"
        skill_path.parent.mkdir(parents=True)
        skill_path.write_text(SKILL_TEXT, encoding="utf-8")
        self.store = ExperienceStore(self.workspace)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def manager(self, **kwargs) -> SkillEvolutionManager:
        defaults = {"promotion_mode": "probation"}
        defaults.update(kwargs)
        return SkillEvolutionManager(
            workspace=self.workspace, store=self.store, **defaults
        )

    def promote(self, manager: SkillEvolutionManager, **proposal_kwargs) -> None:
        for index in range(3):
            manager.apply(episode(f"support-{index}"), success_assessment(**proposal_kwargs))

    def probation_episode(
        self,
        root: str,
        *,
        verdict: str = "success",
        include_failed_attempt: bool = False,
        name: str = "demo-workflow",
        document: str | None = None,
    ) -> TaskEpisode:
        digest = document or document_sha256(self.workspace, name)
        return episode(
            root,
            verdict=verdict,
            include_failed_attempt=include_failed_attempt,
            skill=activation(name, content_sha256=digest),
            document=digest,
        )

    def test_promotion_starts_probation_with_document_attribution(self) -> None:
        manager = self.manager()
        self.promote(manager)
        candidate = self.store.list_candidates()[0]
        self.assertEqual(candidate.status, "probation")
        self.assertIsNotNone(candidate.probation_id)
        probation = self.store.get_probation(candidate.probation_id)
        self.assertEqual(probation.status, "probation")
        self.assertEqual(probation.document_sha256, document_sha256(self.workspace))
        self.assertEqual(probation.baseline_kind, "workspace_revision")
        baseline = (
            self.workspace
            / ".paos"
            / "evolution"
            / "revisions"
            / "demo-workflow"
            / probation.baseline_archive
        )
        self.assertEqual(baseline.read_text(encoding="utf-8"), SKILL_TEXT)
        evolved = (self.workspace / "skills" / "demo-workflow" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("Human-authored instructions must survive", evolved)
        self.assertIn("paos:learned-workflow:start", evolved)
        events = self.store.list_events(event_type="revision_probation_started")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["payload"]["skill"], "demo-workflow")

    def test_independent_successes_adopt_without_changing_the_document(self) -> None:
        manager = self.manager()
        self.promote(manager)
        before = (self.workspace / "skills" / "demo-workflow" / "SKILL.md").read_bytes()
        for index in range(3):
            manager.apply(self.probation_episode(f"adopt-{index}"), success_assessment())
            manager.record_episode_outcome(self.probation_episode(f"adopt-{index}"))
        probation = self.store.list_probations()[0]
        self.assertEqual(probation.status, "adopted")
        self.assertIsNotNone(probation.decided_at)
        candidate = self.store.get_candidate(probation.candidate_id)
        self.assertEqual(candidate.status, "adopted")
        self.assertEqual(
            (self.workspace / "skills" / "demo-workflow" / "SKILL.md").read_bytes(),
            before,
        )
        self.assertEqual(len(self.store.list_revision_outcomes(probation.probation_id)), 3)
        events = self.store.list_events(event_type="revision_adopted")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["payload"]["successes"], 3)

    def test_failure_threshold_reverts_to_archived_baseline_byte_for_byte(self) -> None:
        manager = self.manager()
        self.promote(manager)
        probation = self.store.list_probations()[0]
        probation_document = (
            self.workspace / "skills" / "demo-workflow" / "SKILL.md"
        ).read_bytes()
        for index in range(2):
            item = self.probation_episode(f"fail-{index}", verdict="failure")
            manager.apply(item, failure_assessment())
            manager.record_episode_outcome(item)
        stored = self.store.get_probation(probation.probation_id)
        self.assertEqual(stored.status, "reverted")
        candidate = self.store.get_candidate(probation.candidate_id)
        self.assertEqual(candidate.status, "reverted")
        skill_path = self.workspace / "skills" / "demo-workflow" / "SKILL.md"
        self.assertEqual(skill_path.read_bytes(), SKILL_TEXT.encode("utf-8"))
        baseline = (
            self.workspace
            / ".paos"
            / "evolution"
            / "revisions"
            / "demo-workflow"
            / probation.baseline_archive
        )
        self.assertEqual(skill_path.read_bytes(), baseline.read_bytes())
        loaded = SkillsLoader(self.workspace).resolve_skill(
            "demo-workflow", require_available=False
        )
        self.assertEqual(Path(loaded["path"]).resolve(), skill_path.resolve())
        reverted_archive = (
            self.workspace
            / ".paos"
            / "evolution"
            / "revisions"
            / "demo-workflow"
            / f"r{probation.target_revision}-"
            f"{hashlib.sha256(probation_document).hexdigest()[:12]}.md"
        )
        self.assertEqual(reverted_archive.read_bytes(), probation_document)
        outcomes = self.store.list_revision_outcomes(probation.probation_id)
        self.assertEqual(len(outcomes), 2)
        self.assertEqual([item.outcome for item in outcomes], ["failure", "failure"])
        events = self.store.list_events(event_type="revision_reverted")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["payload"]["failures"], 2)
        self.assertEqual(events[0]["payload"]["baseline_kind"], "workspace_revision")
        self.assertEqual(
            events[0]["payload"]["restored_sha256"], sha256_text(SKILL_TEXT)
        )

    def test_duplicate_root_task_is_counted_once(self) -> None:
        manager = self.manager()
        self.promote(manager)
        probation = self.store.list_probations()[0]
        first = self.probation_episode("dup-root", verdict="failure")
        manager.apply(first, failure_assessment())
        manager.record_episode_outcome(first)
        duplicate = first.model_copy(update={"episode_id": "episode_duplicate_delivery"})
        manager.record_episode_outcome(duplicate)
        self.assertEqual(
            len(self.store.list_revision_outcomes(probation.probation_id)), 1
        )
        self.assertEqual(self.store.get_probation(probation.probation_id).status, "probation")
        second = self.probation_episode("other-root", verdict="failure")
        manager.record_episode_outcome(second)
        self.assertEqual(self.store.get_probation(probation.probation_id).status, "reverted")

    def test_one_failure_below_threshold_still_adopts(self) -> None:
        manager = self.manager()
        self.promote(manager)
        failure = self.probation_episode("single-failure", verdict="failure")
        manager.record_episode_outcome(failure)
        for index in range(3):
            manager.record_episode_outcome(self.probation_episode(f"recover-{index}"))
        probation = self.store.list_probations()[0]
        self.assertEqual(probation.status, "adopted")
        successes, failures, total = self.store.revision_outcome_window(
            probation.probation_id, probation.window_episodes
        )
        self.assertEqual((successes, failures, total), (3, 1, 4))

    def test_recovered_success_counts_as_success_and_retains_recovery_flag(self) -> None:
        manager = self.manager()
        self.promote(manager)
        for index in range(3):
            manager.record_episode_outcome(
                self.probation_episode(f"recovered-{index}", include_failed_attempt=True)
            )
        probation = self.store.list_probations()[0]
        self.assertEqual(probation.status, "adopted")
        outcomes = self.store.list_revision_outcomes(probation.probation_id)
        self.assertEqual([item.outcome for item in outcomes], ["success"] * 3)
        self.assertTrue(all(item.recovered for item in outcomes))

    def test_old_document_and_inconclusive_episodes_are_not_attributed(self) -> None:
        manager = self.manager()
        self.promote(manager)
        probation = self.store.list_probations()[0]
        stale = episode(
            "stale-document",
            skill=activation(content_sha256=sha256_text(SKILL_TEXT)),
            document=sha256_text(SKILL_TEXT),
        )
        manager.record_episode_outcome(stale)
        inconclusive = self.probation_episode("inconclusive", verdict="inconclusive")
        manager.apply(inconclusive, ignored_assessment())
        manager.record_episode_outcome(inconclusive)
        self.assertEqual(self.store.list_revision_outcomes(probation.probation_id), [])
        self.assertEqual(self.store.get_probation(probation.probation_id).status, "probation")

    def test_activation_hash_is_the_attribution_fallback(self) -> None:
        manager = self.manager()
        self.promote(manager)
        digest = document_sha256(self.workspace)
        for index in range(3):
            item = episode(
                f"fallback-{index}",
                skill=activation(content_sha256=digest),
                document=None,
            ).model_copy(update={"skill_document_sha256": None})
            manager.record_episode_outcome(item)
        self.assertEqual(self.store.list_probations()[0].status, "adopted")

    def test_window_slides_and_older_failures_leave_the_decision(self) -> None:
        manager = self.manager(
            probation_window_episodes=3, probation_max_failures=2, probation_min_successes=3
        )
        self.promote(manager)
        probation = self.store.list_probations()[0]
        manager.record_episode_outcome(
            self.probation_episode("early-failure", verdict="failure")
        )
        for index in range(3):
            manager.record_episode_outcome(self.probation_episode(f"late-success-{index}"))
        stored = self.store.get_probation(probation.probation_id)
        self.assertEqual(stored.status, "adopted")
        successes, failures, total = self.store.revision_outcome_window(
            probation.probation_id, stored.window_episodes
        )
        self.assertEqual((successes, failures, total), (3, 0, 3))
        self.assertEqual(len(self.store.list_revision_outcomes(probation.probation_id)), 4)

    def test_builtin_baseline_revert_removes_the_workspace_override(self) -> None:
        manager = self.manager()
        skill_name = "summarize"
        info = manager.skills.resolve_skill(skill_name, require_available=False)
        builtin_content = Path(info["path"]).read_text(encoding="utf-8")
        builtin_activation = activation(
            skill_name, source="builtin", content_sha256=sha256_text(builtin_content)
        )
        for index in range(3):
            manager.apply(
                episode(
                    f"builtin-support-{index}",
                    skill=builtin_activation,
                    document=sha256_text(builtin_content),
                ),
                success_assessment(
                    skill_name=skill_name, workflow_key="summarize-verified"
                ),
            )
        probation = self.store.list_probations()[0]
        self.assertEqual(probation.baseline_kind, "builtin")
        workspace_skill = self.workspace / "skills" / skill_name / "SKILL.md"
        self.assertTrue(workspace_skill.exists())
        for index in range(2):
            item = episode(
                f"builtin-fail-{index}",
                verdict="failure",
                skill=activation(
                    skill_name, content_sha256=document_sha256(self.workspace, skill_name)
                ),
                document=document_sha256(self.workspace, skill_name),
            )
            manager.apply(item, failure_assessment())
            manager.record_episode_outcome(item)
        self.assertEqual(self.store.get_probation(probation.probation_id).status, "reverted")
        self.assertFalse(workspace_skill.exists())
        loaded = SkillsLoader(self.workspace).resolve_skill(
            skill_name, require_available=False
        )
        self.assertEqual(loaded["source"], "builtin")
        self.assertEqual(Path(loaded["path"]).read_text(encoding="utf-8"), builtin_content)
        archives = list(
            (
                self.workspace / ".paos" / "evolution" / "revisions" / skill_name
            ).glob("baseline-builtin-*.md")
        )
        self.assertEqual(len(archives), 1)
        self.assertEqual(archives[0].read_text(encoding="utf-8"), builtin_content)

    def test_created_skill_revert_removes_the_workspace_file(self) -> None:
        manager = self.manager()
        new_name = "new-verified-skill"
        for index in range(3):
            manager.apply(
                episode(f"create-support-{index}", activations=[]).model_copy(
                    update={"skill_document_sha256": None}
                ),
                success_assessment(
                    skill_name=new_name,
                    workflow_key="new-verified-workflow",
                    operation="create",
                ),
            )
        probation = self.store.list_probations()[0]
        self.assertEqual(probation.baseline_kind, "created")
        workspace_skill = self.workspace / "skills" / new_name / "SKILL.md"
        self.assertTrue(workspace_skill.exists())
        for index in range(2):
            item = self.probation_episode(
                f"create-fail-{index}", verdict="failure", name=new_name
            )
            manager.apply(item, failure_assessment())
            manager.record_episode_outcome(item)
        self.assertEqual(self.store.get_probation(probation.probation_id).status, "reverted")
        self.assertFalse(workspace_skill.exists())
        self.assertIsNone(
            SkillsLoader(self.workspace).resolve_skill(new_name, require_available=False)
        )
        archives = list(
            (self.workspace / ".paos" / "evolution" / "revisions" / new_name).glob("r1-*.md")
        )
        self.assertEqual(len(archives), 1)
        self.assertIn("paos:learned-workflow:start", archives[0].read_text(encoding="utf-8"))

    def test_document_drift_supersedes_probation_and_unblocks_promotion(self) -> None:
        manager = self.manager()
        self.promote(manager)
        first = self.store.list_probations()[0]
        skill_path = self.workspace / "skills" / "demo-workflow" / "SKILL.md"
        skill_path.write_text(
            skill_path.read_text(encoding="utf-8") + "\nHuman update during probation.\n",
            encoding="utf-8",
        )
        for index in range(3):
            item = self.probation_episode(f"drift-{index}")
            manager.apply(item, success_assessment())
            manager.record_episode_outcome(item)
        self.assertEqual(self.store.get_probation(first.probation_id).status, "superseded")
        old_candidate = self.store.get_candidate(first.candidate_id)
        self.assertEqual(old_candidate.status, "superseded")
        events = self.store.list_events(event_type="revision_probation_superseded")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["payload"]["reason"], "workspace_document_changed")
        open_probations = self.store.list_probations(status="probation")
        self.assertEqual(len(open_probations), 1)
        self.assertEqual(open_probations[0].target_revision, 2)
        self.assertEqual(
            open_probations[0].document_sha256, document_sha256(self.workspace)
        )

    def test_promotion_is_deferred_while_a_probation_is_open(self) -> None:
        manager = self.manager()
        self.promote(manager)
        first = self.store.list_probations()[0]
        other = success_assessment(workflow_key="another-demo-workflow")
        for index in range(3):
            item = self.probation_episode(f"other-workflow-{index}")
            manager.apply(item, other)
            manager.record_episode_outcome(item)
        deferred = self.store.list_events(event_type="candidate_promotion_deferred")
        self.assertTrue(deferred)
        candidates = {
            item.proposal.workflow_key: item for item in self.store.list_candidates()
        }
        self.assertEqual(candidates["another-demo-workflow"].status, "collecting")
        self.assertEqual(self.store.get_probation(first.probation_id).status, "adopted")
        manager.apply(self.probation_episode("after-adoption"), other)
        self.assertEqual(candidates["another-demo-workflow"].status, "collecting")
        refreshed = {
            item.proposal.workflow_key: item for item in self.store.list_candidates()
        }
        self.assertEqual(refreshed["another-demo-workflow"].status, "probation")
        self.assertEqual(len(self.store.list_probations(status="probation")), 1)

    def test_guarded_auto_default_behavior_is_unchanged(self) -> None:
        guarded = SkillEvolutionManager(workspace=self.workspace, store=self.store)
        self.promote(guarded)
        candidate = self.store.list_candidates()[0]
        self.assertEqual(candidate.status, "promoted")
        self.assertIsNone(candidate.probation_id)
        self.assertEqual(self.store.list_probations(), [])
        guarded.record_episode_outcome(self.probation_episode("guarded-success"))
        self.assertEqual(self.store.list_events(event_type="revision_outcome_recorded"), [])
        sidecar = (
            self.workspace / "skills" / "demo-workflow" / "references" / "LESSONS.md"
        ).read_text(encoding="utf-8")
        self.assertNotIn("Revision Probation", sidecar)
        guarded_document = (
            self.workspace / "skills" / "demo-workflow" / "SKILL.md"
        ).read_bytes()
        with tempfile.TemporaryDirectory() as directory:
            other_workspace = Path(directory)
            other_skill = other_workspace / "skills" / "demo-workflow" / "SKILL.md"
            other_skill.parent.mkdir(parents=True)
            other_skill.write_text(SKILL_TEXT, encoding="utf-8")
            other_store = ExperienceStore(other_workspace)
            probation_manager = SkillEvolutionManager(
                workspace=other_workspace, store=other_store, promotion_mode="probation"
            )
            for index in range(3):
                probation_manager.apply(
                    episode(f"support-{index}"), success_assessment()
                )
            self.assertEqual(other_skill.read_bytes(), guarded_document)

    def test_lesson_projection_reports_probation_and_syncs_after_revert(self) -> None:
        self.store.upsert_lesson(
            ScopedLesson(
                lesson_id="lesson_projection",
                skill_name="demo-workflow",
                workflow_key="another-demo-workflow",
                applies_when=["running the demo workflow"],
                does_not_apply_when=["another workflow"],
                failure_mode="A required check was omitted.",
                recommendation="Run the checkpoint before proceeding.",
            )
        )
        manager = self.manager()
        self.promote(manager)
        sidecar_path = (
            self.workspace / "skills" / "demo-workflow" / "references" / "LESSONS.md"
        )
        sidecar = sidecar_path.read_text(encoding="utf-8")
        self.assertIn("lesson_projection", sidecar)
        self.assertIn("Revision Probation", sidecar)
        self.assertIn("Status: probation", sidecar)
        for index in range(2):
            manager.record_episode_outcome(
                self.probation_episode(f"projection-fail-{index}", verdict="failure")
            )
        sidecar = sidecar_path.read_text(encoding="utf-8")
        self.assertIn("lesson_projection", sidecar)
        self.assertIn("Status: reverted", sidecar)
        self.assertIn("Independent failures: 2/2", sidecar)

    def test_revert_write_failure_restores_probation_document_and_stays_open(self) -> None:
        manager = self.manager()
        self.promote(manager)
        probation = self.store.list_probations()[0]
        skill_path = self.workspace / "skills" / "demo-workflow" / "SKILL.md"
        before = skill_path.read_bytes()
        with patch(
            "PhyAgentOS.agent.experience.evolution.SkillsLoader.resolve_skill",
            return_value=None,
        ):
            for index in range(2):
                manager.record_episode_outcome(
                    self.probation_episode(f"revert-fail-{index}", verdict="failure")
                )
        self.assertEqual(skill_path.read_bytes(), before)
        self.assertEqual(self.store.get_probation(probation.probation_id).status, "probation")
        self.assertEqual(
            len(self.store.list_events(event_type="revision_revert_failed")), 1
        )
        self.assertEqual(self.store.get_candidate(probation.candidate_id).status, "probation")

    def test_retry_after_write_recovers_true_baseline_and_reverts_correctly(self) -> None:
        manager = self.manager()
        self.promote(manager)
        candidate = self.store.list_candidates()[0]
        probation = self.store.list_probations()[0]
        revision_dir = (
            self.workspace / ".paos" / "evolution" / "revisions" / "demo-workflow"
        )
        # Simulate a crash after the workspace write but before the probation row
        # committed: the retry reads the promoted document as base.
        write_info = manager._write_skill(candidate)
        self.assertEqual(write_info["document_sha256"], document_sha256(self.workspace))
        recovered = revision_dir / write_info["baseline_archive"]
        self.assertEqual(recovered.read_text(encoding="utf-8"), SKILL_TEXT)
        self.assertEqual(len(list(revision_dir.glob("r0-*.md"))), 1)
        manager._start_probation(candidate, write_info)
        self.assertEqual(len(self.store.list_probations()), 1)
        self.assertEqual(
            len(self.store.list_events(event_type="revision_probation_started")), 1
        )
        for index in range(2):
            manager.record_episode_outcome(
                self.probation_episode(f"retry-fail-{index}", verdict="failure")
            )
        skill_path = self.workspace / "skills" / "demo-workflow" / "SKILL.md"
        self.assertEqual(skill_path.read_bytes(), SKILL_TEXT.encode("utf-8"))
        self.assertEqual(self.store.get_probation(probation.probation_id).status, "reverted")

    def test_retry_of_created_skill_recovers_created_baseline_and_reverts(self) -> None:
        manager = self.manager()
        new_name = "new-verified-skill"
        for index in range(3):
            manager.apply(
                episode(f"create-retry-support-{index}", activations=[]).model_copy(
                    update={"skill_document_sha256": None}
                ),
                success_assessment(
                    skill_name=new_name,
                    workflow_key="new-verified-workflow",
                    operation="create",
                ),
            )
        candidate = self.store.list_candidates()[0]
        probation = self.store.list_probations()[0]
        write_info = manager._write_skill(candidate)
        self.assertEqual(write_info["baseline_kind"], "created")
        self.assertIsNone(write_info["baseline_archive"])
        manager._start_probation(candidate, write_info)
        self.assertEqual(len(self.store.list_probations()), 1)
        for index in range(2):
            manager.record_episode_outcome(
                self.probation_episode(f"create-retry-fail-{index}", verdict="failure", name=new_name)
            )
        workspace_skill = self.workspace / "skills" / new_name / "SKILL.md"
        self.assertFalse(workspace_skill.exists())
        self.assertEqual(self.store.get_probation(probation.probation_id).status, "reverted")

    def test_retry_of_builtin_override_recovers_builtin_baseline(self) -> None:
        manager = self.manager()
        skill_name = "summarize"
        info = manager.skills.resolve_skill(skill_name, require_available=False)
        builtin_content = Path(info["path"]).read_text(encoding="utf-8")
        builtin_activation = activation(
            skill_name, source="builtin", content_sha256=sha256_text(builtin_content)
        )
        for index in range(3):
            manager.apply(
                episode(
                    f"builtin-retry-support-{index}",
                    skill=builtin_activation,
                    document=sha256_text(builtin_content),
                ),
                success_assessment(skill_name=skill_name, workflow_key="summarize-verified"),
            )
        candidate = self.store.list_candidates()[0]
        probation = self.store.list_probations()[0]
        write_info = manager._write_skill(candidate)
        self.assertEqual(write_info["baseline_kind"], "builtin")
        revision_dir = self.workspace / ".paos" / "evolution" / "revisions" / skill_name
        recovered = revision_dir / write_info["baseline_archive"]
        self.assertEqual(recovered.read_text(encoding="utf-8"), builtin_content)
        manager._start_probation(candidate, write_info)
        for index in range(2):
            item = episode(
                f"builtin-retry-fail-{index}",
                verdict="failure",
                skill=activation(
                    skill_name, content_sha256=document_sha256(self.workspace, skill_name)
                ),
                document=document_sha256(self.workspace, skill_name),
            )
            manager.record_episode_outcome(item)
        workspace_skill = self.workspace / "skills" / skill_name / "SKILL.md"
        self.assertFalse(workspace_skill.exists())
        self.assertEqual(self.store.get_probation(probation.probation_id).status, "reverted")
        loaded = SkillsLoader(self.workspace).resolve_skill(skill_name, require_available=False)
        self.assertEqual(loaded["source"], "builtin")

    def test_create_probation_is_idempotent_for_a_decided_row(self) -> None:
        manager = self.manager()
        self.promote(manager)
        probation = self.store.list_probations()[0]
        for index in range(3):
            manager.record_episode_outcome(self.probation_episode(f"idem-{index}"))
        decided = self.store.get_probation(probation.probation_id)
        self.assertEqual(decided.status, "adopted")
        again = self.store.create_probation(decided)
        self.assertEqual(again.status, "adopted")
        self.assertEqual(len(self.store.list_probations()), 1)
        self.assertEqual(
            len(self.store.list_events(event_type="revision_probation_started")), 1
        )

    def test_both_hashes_missing_is_not_attributed(self) -> None:
        manager = self.manager()
        self.promote(manager)
        probation = self.store.list_probations()[0]
        supporting = SkillActivation(
            activation_id="activation_supporting",
            skill_name="demo-workflow",
            role="supporting",
            source="workspace",
            content_sha256=document_sha256(self.workspace),
        )
        item = episode("no-primary", activations=[supporting]).model_copy(
            update={"skill_document_sha256": None}
        )
        manager.record_episode_outcome(item)
        self.assertEqual(self.store.list_revision_outcomes(probation.probation_id), [])
        self.assertEqual(self.store.get_probation(probation.probation_id).status, "probation")

    def test_installed_source_different_digest_is_not_attributed(self) -> None:
        manager = self.manager()
        self.promote(manager)
        probation = self.store.list_probations()[0]
        item = episode(
            "installed-shadow",
            skill=activation(source="installed", content_sha256=sha256_text(SKILL_TEXT)),
        ).model_copy(update={"skill_document_sha256": None})
        manager.record_episode_outcome(item)
        self.assertEqual(self.store.list_revision_outcomes(probation.probation_id), [])
        self.assertEqual(self.store.get_probation(probation.probation_id).status, "probation")

    def test_both_thresholds_met_in_window_success_wins(self) -> None:
        manager = self.manager(
            probation_min_successes=2, probation_max_failures=2, probation_window_episodes=10
        )
        self.promote(manager)
        probation = self.store.list_probations()[0]
        for root, kind in (("seed-s1", "success"), ("seed-s2", "success"), ("seed-f1", "failure")):
            self.store.record_revision_outcome(
                RevisionOutcome(
                    probation_id=probation.probation_id,
                    episode_id=f"episode_{root}",
                    root_task_id=root,
                    outcome=kind,
                )
            )
        self.assertEqual(self.store.get_probation(probation.probation_id).status, "probation")
        manager.record_episode_outcome(
            self.probation_episode("deciding-failure", verdict="failure")
        )
        stored = self.store.get_probation(probation.probation_id)
        self.assertEqual(stored.status, "adopted")
        self.assertEqual(len(self.store.list_events(event_type="revision_adopted")), 1)
        self.assertEqual(len(self.store.list_events(event_type="revision_reverted")), 0)

    def test_duplicate_delivery_does_not_refire_outcome_event(self) -> None:
        manager = self.manager()
        self.promote(manager)
        probation = self.store.list_probations()[0]
        first = self.probation_episode("dup-event", verdict="failure")
        manager.record_episode_outcome(first)
        created_at = self.store.list_revision_outcomes(probation.probation_id)[0].created_at
        duplicate = first.model_copy(update={"episode_id": "episode_duplicate_delivery"})
        manager.record_episode_outcome(duplicate)
        self.assertEqual(
            len(self.store.list_events(event_type="revision_outcome_recorded")), 1
        )
        outcomes = self.store.list_revision_outcomes(probation.probation_id)
        self.assertEqual(len(outcomes), 1)
        self.assertEqual(outcomes[0].created_at, created_at)

    def test_old_schema_database_migrates_additively(self) -> None:
        manager = self.manager()
        self.promote(manager)
        candidate = self.store.list_candidates()[0]
        old_record = json.loads(candidate.model_dump_json())
        old_record.pop("probation_id", None)
        old_record["status"] = "promoted"
        with sqlite3.connect(self.store.path) as connection:
            connection.execute(
                "UPDATE skill_candidates SET record_json = ?, status = ? WHERE candidate_id = ?",
                (json.dumps(old_record), "promoted", candidate.candidate_id),
            )
            connection.execute("DROP TABLE revision_probations")
            connection.execute("DROP TABLE revision_outcomes")
            connection.execute("DROP INDEX IF EXISTS probations_skill_status_idx")
            connection.execute("DROP INDEX IF EXISTS revision_outcomes_recent_idx")
            connection.commit()
        reopened = ExperienceStore(self.workspace)
        migrated = reopened.get_candidate(candidate.candidate_id)
        self.assertIsNotNone(migrated)
        self.assertIsNone(migrated.probation_id)
        self.assertEqual(migrated.status, "promoted")
        self.assertEqual(reopened.list_probations(), [])

    def test_projection_refreshes_after_supersession(self) -> None:
        manager = self.manager()
        self.promote(manager)
        sidecar = (
            self.workspace / "skills" / "demo-workflow" / "references" / "LESSONS.md"
        )
        self.assertIn("Status: probation", sidecar.read_text(encoding="utf-8"))
        skill_path = self.workspace / "skills" / "demo-workflow" / "SKILL.md"
        skill_path.write_text(
            skill_path.read_text(encoding="utf-8") + "\nHuman update during probation.\n",
            encoding="utf-8",
        )
        manager._reconcile_probations("demo-workflow")
        refreshed = sidecar.read_text(encoding="utf-8")
        self.assertIn("Status: superseded", refreshed)
        self.assertNotIn("Status: probation", refreshed)

    def test_projection_caps_decided_probations(self) -> None:
        manager = self.manager()
        self.promote(manager)
        open_probation = self.store.list_probations()[0]
        for index in range(7):
            decided = RevisionProbation(
                probation_id=f"probation_decided_{index}",
                candidate_id=f"candidate_decided_{index}",
                skill_name="demo-workflow",
                workflow_key="verified-demo-workflow",
                target_revision=index + 2,
                document_sha256=hashlib.sha256(f"doc-{index}".encode()).hexdigest(),
                baseline_kind="workspace_revision",
                status="adopted",
                min_successes=3,
                max_failures=2,
                window_episodes=12,
            )
            self.store.create_probation(decided)
        manager.write_lesson_projection("demo-workflow")
        sidecar = (
            self.workspace / "skills" / "demo-workflow" / "references" / "LESSONS.md"
        ).read_text(encoding="utf-8")
        self.assertEqual(sidecar.count("### probation_"), 6)
        self.assertIn(f"### {open_probation.probation_id}", sidecar)
        self.assertEqual(sidecar.count("### probation_decided_"), 5)

    def test_crlf_archive_is_byte_exact(self) -> None:
        path = self.workspace / "skills/demo-workflow/SKILL.md"
        original = SKILL_TEXT.replace("\n", "\r\n").encode()
        path.write_bytes(original)
        manager = self.manager(probation_max_failures=1)
        self.promote(manager)
        manager.record_episode_outcome(self.probation_episode("bad", verdict="failure"))
        self.assertEqual(path.read_bytes(), original)

    def test_window_uses_completion_order_after_restart(self) -> None:
        manager = self.manager(probation_max_failures=2, probation_window_episodes=2)
        self.promote(manager)
        late = self.probation_episode("old", verdict="failure")
        manager.record_episode_outcome(self.probation_episode("middle"))
        newest = self.probation_episode("new", verdict="failure")
        self.manager(promotion_mode="guarded_auto").record_episode_outcome(newest)
        row = self.store.list_probations()[0]
        self.assertEqual(len(self.store.list_revision_outcomes(row.probation_id)), 1)
        self.store = ExperienceStore(self.workspace)
        manager = self.manager()
        manager.record_episode_outcome(newest)
        manager.record_episode_outcome(late)
        row = self.store.list_probations()[0]
        self.assertEqual(row.status, "probation")
        self.assertEqual(self.store.revision_outcome_window(row.probation_id, 2), (1, 1, 2))

    def test_drift_during_claim_keeps_new_document(self) -> None:
        manager = self.manager(probation_max_failures=1)
        self.promote(manager)
        path = self.workspace / "skills/demo-workflow/SKILL.md"
        claim = self.store.claim_probation_transition

        def edit(row, **kwargs):
            result = claim(row, **kwargs)
            path.write_bytes(b"human replacement")
            return result

        with patch.object(self.store, "claim_probation_transition", side_effect=edit):
            manager.record_episode_outcome(self.probation_episode("bad", verdict="failure"))
        self.assertEqual(path.read_bytes(), b"human replacement")
        self.assertEqual(self.store.list_probations()[0].status, "superseded")
        self.assertFalse(self.store.list_events(event_type="revision_reverted"))

    def test_corrupt_archive_and_duplicate_retry(self) -> None:
        manager = self.manager(probation_max_failures=1)
        self.promote(manager)
        row = self.store.list_probations()[0]
        archive = manager.revisions_dir / row.skill_name / row.baseline_archive
        path = self.workspace / "skills/demo-workflow/SKILL.md"
        live = path.read_bytes()
        bad = self.probation_episode("bad", verdict="failure")
        archive.unlink()
        manager.record_episode_outcome(bad)
        self.assertEqual(path.read_bytes(), live)
        archive.write_bytes(b"tampered")
        manager.record_episode_outcome(bad)
        self.assertEqual(path.read_bytes(), live)
        self.assertEqual(len(self.store.list_events(event_type="revision_revert_failed")), 2)
        archive.write_text(SKILL_TEXT)
        manager.record_episode_outcome(bad)
        self.assertEqual(path.read_bytes(), SKILL_TEXT.encode())
        self.assertEqual(len(self.store.list_events(event_type="revision_outcome_recorded")), 1)

    def test_failed_ledger_write_restores_file_and_rolls_back_claim(self) -> None:
        manager = self.manager(probation_max_failures=1)
        self.promote(manager)
        path = self.workspace / "skills/demo-workflow/SKILL.md"
        live = path.read_bytes()
        with patch.object(self.store, "update_candidate", side_effect=sqlite3.OperationalError):
            with self.assertRaises(sqlite3.OperationalError):
                manager.record_episode_outcome(self.probation_episode("bad", verdict="failure"))
        self.assertEqual(path.read_bytes(), live)
        self.assertEqual(self.store.list_probations()[0].status, "probation")
        self.assertFalse(self.store.list_events(event_type="revision_reverted"))

    def test_retry_after_insert_does_not_create_another_candidate(self) -> None:
        manager = self.manager(min_successful_episodes=1)
        item = episode("retry")
        with patch.object(self.store, "update_candidate", side_effect=sqlite3.OperationalError):
            with self.assertRaises(sqlite3.OperationalError):
                manager.apply(item, success_assessment())
        self.store = ExperienceStore(self.workspace)
        manager = self.manager(min_successful_episodes=1)
        manager.apply(item, success_assessment())
        manager.apply(item, success_assessment())
        self.assertEqual([c.status for c in self.store.list_candidates()], ["probation"])
        self.assertEqual(len(self.store.list_events(event_type="candidate_promoted")), 1)

    def test_older_task_with_identical_digest_is_ignored(self) -> None:
        old = episode("before")
        manager = self.manager(probation_min_successes=1)
        self.promote(manager)
        old.skill_document_sha256 = document_sha256(self.workspace)
        manager.record_episode_outcome(old)
        self.assertEqual(self.store.list_probations()[0].status, "probation")

    def test_lost_claim_does_not_touch_the_workspace(self) -> None:
        manager = self.manager(probation_max_failures=1)
        self.promote(manager)
        before = document_sha256(self.workspace)
        with patch.object(self.store, "claim_probation_transition", return_value=False):
            manager.record_episode_outcome(self.probation_episode("bad", verdict="failure"))
        self.assertEqual(document_sha256(self.workspace), before)
        self.assertFalse(self.store.list_events(event_type="revision_reverted"))
        self.assertEqual(self.store.list_probations()[0].status, "probation")

    def test_edit_during_reload_survives_compensation(self) -> None:
        manager = self.manager(probation_max_failures=1)
        self.promote(manager)
        path = self.workspace / "skills/demo-workflow/SKILL.md"

        def replace(*args, **kwargs):
            path.write_bytes(b"another revision")
            return None

        with patch.object(SkillsLoader, "resolve_skill", side_effect=replace):
            manager.record_episode_outcome(self.probation_episode("bad", verdict="failure"))
        self.assertEqual(path.read_bytes(), b"another revision")
        self.assertEqual(self.store.list_probations()[0].status, "superseded")
        self.assertFalse(self.store.list_events(event_type="revision_reverted"))

    def test_retry_after_write_ignores_unrelated_archive(self) -> None:
        manager = self.manager(min_successful_episodes=1, probation_max_failures=1)
        item = episode("crash")
        with patch.object(self.store, "create_probation", side_effect=sqlite3.OperationalError):
            with self.assertRaises(sqlite3.OperationalError):
                manager.apply(item, success_assessment())
        self.assertFalse(self.store.list_probations())
        (manager.revisions_dir / "demo-workflow/r0-000000000000.md").write_bytes(b"stale")
        manager.apply(item, success_assessment())
        manager.record_episode_outcome(self.probation_episode("bad", verdict="failure"))
        self.assertEqual(document_sha256(self.workspace), sha256_text(SKILL_TEXT))

    def test_failed_release_rolls_back_the_whole_decision(self) -> None:
        manager = self.manager(probation_max_failures=1)
        self.promote(manager)
        before = document_sha256(self.workspace)
        claim = self.store.claim_probation_transition

        def refuse_release(row, **kwargs):
            if kwargs.get("expected_status") == "reverted":
                return False
            return claim(row, **kwargs)

        with (
            patch.object(self.store, "claim_probation_transition", side_effect=refuse_release),
            patch.object(SkillsLoader, "resolve_skill", return_value=None),
            self.assertRaisesRegex(SkillEvolutionError, "release"),
        ):
            manager.record_episode_outcome(self.probation_episode("bad", verdict="failure"))
        self.assertEqual(document_sha256(self.workspace), before)
        self.assertEqual(self.store.list_probations()[0].status, "probation")
        self.assertEqual(self.store.list_candidates()[0].status, "probation")
        self.assertFalse(self.store.list_events(event_type="revision_reverted"))

    def test_archive_write_error_leaves_revision_intact(self) -> None:
        manager = self.manager(probation_max_failures=1)
        self.promote(manager)
        before = document_sha256(self.workspace)
        with patch("PhyAgentOS.agent.experience.evolution.atomic_write_bytes", side_effect=OSError):
            manager.record_episode_outcome(self.probation_episode("bad", verdict="failure"))
        self.assertEqual(document_sha256(self.workspace), before)
        self.assertEqual(self.store.list_probations()[0].status, "probation")
        self.assertEqual(len(self.store.list_events(event_type="revision_revert_failed")), 1)

    def test_window_of_one_and_unreachable_success_threshold(self) -> None:
        manager = self.manager(
            probation_window_episodes=1, probation_min_successes=2, probation_max_failures=1
        )
        self.promote(manager)
        for root in ("one", "two"):
            manager.record_episode_outcome(self.probation_episode(root))
        self.assertEqual(self.store.list_probations()[0].status, "probation")
        manager.record_episode_outcome(self.probation_episode("bad", verdict="replan_required"))
        row = self.store.list_probations()[0]
        self.assertEqual(row.status, "reverted")
        self.assertEqual(self.store.revision_outcome_window(row.probation_id, 1), (0, 1, 1))

    def test_publication_respects_concurrent_save(self) -> None:
        path = self.workspace.resolve() / "skills/demo-workflow/SKILL.md"
        manager = self.manager(min_successful_episodes=1)
        rename = Path.rename

        def edit(source, target):
            if source == path:
                source.write_bytes(b"editor saved")
            return rename(source, target)

        with patch.object(Path, "rename", edit):
            manager.apply(episode("save"), success_assessment())
        self.assertEqual(path.read_bytes(), b"editor saved")
        self.assertFalse(self.store.list_probations())
        self.assertTrue(self.store.list_events(event_type="revision_publication_conflict"))

    def test_delete_before_publication_is_not_recreated(self) -> None:
        path = self.workspace.resolve() / "skills/demo-workflow/SKILL.md"
        manager = self.manager(min_successful_episodes=1)
        rename = Path.rename

        def delete(source, target):
            if source == path:
                source.unlink()
            return rename(source, target)

        with patch.object(Path, "rename", delete):
            manager.apply(episode("delete"), success_assessment())
        self.assertFalse(path.exists())
        self.assertFalse(self.store.list_probations())
        self.assertFalse(list(manager.revisions_dir.rglob("candidate_*.json")))
        path.write_text(SKILL_TEXT + "Human replacement.")
        manager.apply(episode("delete"), success_assessment())
        self.assertEqual(path.read_text(), SKILL_TEXT + "Human replacement.")
        manager.apply(episode("fresh"), success_assessment())
        self.assertIn("Human replacement.", path.read_text())
        self.assertEqual(len(self.store.list_probations()), 1)

    def test_failed_promotion_commit_compensates_before_retry(self) -> None:
        path = self.workspace.resolve() / "skills/demo-workflow/SKILL.md"
        manager = self.manager(min_successful_episodes=1)
        connect = self.store._connect

        def deny_commit():
            connection = connect()
            connection.set_authorizer(
                lambda action, arg, *_: sqlite3.SQLITE_DENY
                if action == sqlite3.SQLITE_TRANSACTION and arg == "COMMIT"
                else sqlite3.SQLITE_OK
            )
            return connection

        with patch.object(self.store, "_connect", deny_commit), self.assertRaises(sqlite3.DatabaseError):
            manager.apply(episode("denied"), success_assessment())
        self.assertEqual(path.read_text(), SKILL_TEXT)
        self.assertFalse(self.store.list_probations())
        self.assertFalse((path.parent / "references/LESSONS.md").exists())
        fresh = success_assessment()
        fresh.skill_candidate.steps = ["Fresh independent plan"]
        manager.apply(episode("fresh"), fresh)
        self.assertIn("Fresh independent plan", path.read_text())
        self.assertEqual(self.store.list_candidates()[0].supporting_episode_ids, ["episode_fresh"])

    def test_adoption_rechecks_document_after_claim(self) -> None:
        manager = self.manager(probation_min_successes=1)
        self.promote(manager)
        path = self.workspace.resolve() / "skills/demo-workflow/SKILL.md"
        claim = self.store.claim_probation_transition

        def edit(row, **kwargs):
            if row.status == "adopted":
                path.write_bytes(b"editor saved")
            return claim(row, **kwargs)

        with patch.object(self.store, "claim_probation_transition", edit):
            manager.record_episode_outcome(self.probation_episode("good"))
        self.assertEqual(self.store.list_probations()[0].status, "superseded")
        self.assertFalse(self.store.list_events(event_type="revision_adopted"))

    def test_decided_replay_refreshes_failed_projection(self) -> None:
        manager = self.manager(probation_max_failures=1)
        self.promote(manager)
        item = self.probation_episode("bad", verdict="failure")
        with patch.object(manager, "write_lesson_projection", side_effect=OSError), self.assertRaises(OSError):
            manager.record_episode_outcome(item)
        manager.record_episode_outcome(item)
        projection = self.workspace / "skills/demo-workflow/references/LESSONS.md"
        self.assertIn("Status: reverted", projection.read_text())
        self.assertEqual(len(self.store.list_events(event_type="revision_reverted")), 1)

    def test_exclusive_restore_preserves_both_concurrent_saves(self) -> None:
        manager = self.manager(probation_max_failures=1)
        self.promote(manager)
        path = self.workspace.resolve() / "skills/demo-workflow/SKILL.md"
        rename, link = Path.rename, Path.hardlink_to

        def edit(source, target):
            if source == path:
                source.write_bytes(b"edit one")
            return rename(source, target)

        def edit_again(dest, source):
            if dest == path and source.name == "previous":
                dest.write_bytes(b"edit two")
            return link(dest, source)

        with patch.object(Path, "rename", edit), patch.object(Path, "hardlink_to", edit_again):
            manager.record_episode_outcome(self.probation_episode("bad", verdict="failure"))
        self.assertEqual(path.read_bytes(), b"edit two")
        self.assertIn(b"edit one", [p.read_bytes() for p in path.parent.glob("*/previous")])

    def test_pending_publication_requires_original_support_and_proposal(self) -> None:
        manager = self.manager(min_successful_episodes=1)
        path = self.workspace.resolve() / "skills/demo-workflow/SKILL.md"
        item = episode("original")
        captured = {}

        def interrupt(row):
            intent = manager.revisions_dir / row.skill_name / f"{row.candidate_id}.json"
            captured[intent] = intent.read_bytes()
            captured[path] = path.read_bytes()
            raise sqlite3.OperationalError

        with patch.object(self.store, "create_probation", interrupt), self.assertRaises(sqlite3.OperationalError):
            manager.apply(item, success_assessment())
        # Reconstruct the exact pre-commit files left by abrupt termination.
        for target, data in captured.items():
            target.write_bytes(data)
        self.store = ExperienceStore(self.workspace)
        manager = self.manager(min_successful_episodes=1)
        manager.apply(episode("other"), success_assessment())
        changed = success_assessment()
        changed.skill_candidate.steps = ["Different proposal"]
        manager.apply(item, changed)
        self.assertFalse(self.store.list_candidates())
        self.assertFalse(self.store.list_probations())
        self.assertEqual(path.read_bytes(), captured[path])
        manager.apply(item, success_assessment())
        self.assertEqual(self.store.list_probations()[0].status, "probation")
        self.assertEqual(self.store.list_candidates()[0].supporting_episode_ids, [item.episode_id])

    def test_stage_error_retries_without_stale_intent(self) -> None:
        manager = self.manager(min_successful_episodes=1)
        item = episode("stage")
        path = self.workspace / "skills/demo-workflow/SKILL.md"
        with patch("PhyAgentOS.agent.experience.evolution.atomic_write_bytes", side_effect=OSError):
            with self.assertRaises(OSError):
                manager.apply(item, success_assessment())
        self.assertEqual(path.read_text(), SKILL_TEXT)
        self.assertFalse(list(manager.revisions_dir.rglob("candidate_*.json")))
        self.store = ExperienceStore(self.workspace)
        self.manager(min_successful_episodes=1).apply(item, success_assessment())
        self.assertEqual(len(self.store.list_probations()), 1)

    def test_link_preflight_before_displacement(self) -> None:
        manager = self.manager(min_successful_episodes=1)
        path = self.workspace / "skills/demo-workflow/SKILL.md"
        with patch.object(Path, "hardlink_to", side_effect=OSError), self.assertRaises(OSError):
            manager.apply(episode("links"), success_assessment())
        self.assertEqual(path.read_text(), SKILL_TEXT)
        self.assertFalse(list(path.parent.glob("*/previous")))
        self.assertFalse(list(manager.revisions_dir.rglob("candidate_*.json")))

    def test_projection_does_not_hold_ledger_writer(self) -> None:
        manager = self.manager()
        self.promote(manager)
        published = manager._publish_projection

        def check(skill):
            with sqlite3.connect(self.store.path, timeout=0) as other:
                other.execute("BEGIN IMMEDIATE")
                other.rollback()
            published(skill)

        with patch.object(manager, "_publish_projection", check):
            manager.write_lesson_projection("demo-workflow")
        self.assertFalse(self.store.list_events(event_type="lesson_projection_failed"))

    def test_failed_install_restores_original_and_retires_only_own_intent(self) -> None:
        manager = self.manager(min_successful_episodes=1)
        path = self.workspace.resolve() / "skills/demo-workflow/SKILL.md"
        link = Path.hardlink_to

        def deny(dest, source):
            if dest == path and source.name == "replacement":
                raise PermissionError
            return link(dest, source)

        with patch.object(Path, "hardlink_to", deny), self.assertRaises(PermissionError):
            manager.apply(episode("install"), success_assessment())
        self.assertEqual(path.read_text(), SKILL_TEXT)
        self.assertFalse(list(manager.revisions_dir.rglob("candidate_*.json")))
        manager.apply(episode("install"), success_assessment())
        self.assertEqual(len(self.store.list_probations()), 1)

    def test_changed_intent_is_preserved_on_failed_install(self) -> None:
        manager = self.manager(min_successful_episodes=1)
        path = self.workspace.resolve() / "skills/demo-workflow/SKILL.md"
        link = Path.hardlink_to

        def change(dest, source):
            if dest == path and source.name == "replacement":
                intent, = manager.revisions_dir.rglob("candidate_*.json")
                intent.write_text('{"attempt":"different"}')
                raise PermissionError
            return link(dest, source)

        with patch.object(Path, "hardlink_to", change):
            manager.apply(episode("install"), success_assessment())
        manager.apply(episode("other"), success_assessment())
        intent, = manager.revisions_dir.rglob("candidate_*.json")
        self.assertEqual(intent.read_text(), '{"attempt":"different"}')
        self.assertEqual(path.read_text(), SKILL_TEXT)
        self.assertFalse(self.store.list_probations())

    def test_extra_files_after_install_do_not_change_publication_or_revert(self) -> None:
        manager = self.manager(min_successful_episodes=1, probation_max_failures=1)
        path = self.workspace.resolve() / "skills/demo-workflow/SKILL.md"
        link = Path.hardlink_to
        extras = []

        def after_link(dest, source):
            link(dest, source)
            if dest == path:
                extra = source.parent / "sidecar"
                extra.write_bytes(b"keep")
                extras.append(extra)

        with patch.object(Path, "hardlink_to", after_link):
            manager.apply(episode("publish"), success_assessment())
            row, = self.store.list_probations()
            self.assertEqual(row.document_sha256, document_sha256(self.workspace))
            intent = manager.revisions_dir / row.skill_name / f"{row.candidate_id}.json"
            self.assertTrue(json.loads(intent.read_text())["installed"])
            item = self.probation_episode("bad", verdict="failure")
            manager.record_episode_outcome(item)
        self.store = ExperienceStore(self.workspace)
        self.manager().record_episode_outcome(item)
        self.assertEqual([p.read_bytes() for p in extras], [b"keep", b"keep"])
        self.assertEqual(path.read_bytes(), SKILL_TEXT.encode())
        self.assertEqual(self.store.get_candidate(row.candidate_id).status, "reverted")
        self.assertEqual(self.store.get_probation(row.probation_id).status, "reverted")
        self.assertEqual(len(self.store.list_events(event_type="revision_reverted")), 1)
        self.assertFalse(self.store.list_events(event_type="revision_revert_failed"))
        self.assertIn("Status: reverted", (path.parent / "references/LESSONS.md").read_text())

    def test_cleanup_failure_preserves_original_install_error(self) -> None:
        manager = self.manager(min_successful_episodes=1)
        path = self.workspace.resolve() / "skills/demo-workflow/SKILL.md"
        link, unlink = Path.hardlink_to, Path.unlink

        def deny_install(dest, source):
            if dest == path and source.name == "replacement":
                raise PermissionError("installation denied")
            link(dest, source)

        def deny_cleanup(target, **kwargs):
            if target.name == "replacement":
                raise OSError("cleanup denied")
            unlink(target, **kwargs)

        with (
            patch.object(Path, "hardlink_to", deny_install),
            patch.object(Path, "unlink", deny_cleanup),
            self.assertRaisesRegex(PermissionError, "installation denied"),
        ):
            manager.apply(episode("publish"), success_assessment())
        self.assertEqual(path.read_text(), SKILL_TEXT)
        self.assertFalse(self.store.list_probations())

    def test_intent_changed_after_install_cannot_be_confirmed(self) -> None:
        manager = self.manager(min_successful_episodes=1)
        path = self.workspace.resolve() / "skills/demo-workflow/SKILL.md"
        link = Path.hardlink_to

        def change_attempt(dest, source):
            link(dest, source)
            if dest == path and dest.read_bytes() != SKILL_TEXT.encode():
                intent, = manager.revisions_dir.rglob("candidate_*.json")
                data = json.loads(intent.read_text())
                data["attempt"] = "foreign"
                intent.write_text(json.dumps(data))

        with patch.object(Path, "hardlink_to", change_attempt):
            manager.apply(episode("publish"), success_assessment())
        intent, = manager.revisions_dir.rglob("candidate_*.json")
        self.assertEqual(json.loads(intent.read_text())["attempt"], "foreign")
        self.assertEqual(path.read_text(), SKILL_TEXT)
        self.assertFalse(self.store.list_probations())
        self.assertTrue(self.store.list_events(event_type="revision_publication_conflict"))

    def test_config_defaults_aliases_and_validation(self) -> None:
        config = AgentEvolutionConfig()
        self.assertEqual(config.promotion_mode, "guarded_auto")
        self.assertEqual(config.probation_min_successes, 3)
        self.assertEqual(config.probation_max_failures, 2)
        self.assertEqual(config.probation_window_episodes, 12)
        aliases = config.model_dump(by_alias=True)
        self.assertEqual(aliases["promotionMode"], "guarded_auto")
        self.assertEqual(aliases["probationMinSuccesses"], 3)
        self.assertEqual(aliases["probationMaxFailures"], 2)
        self.assertEqual(aliases["probationWindowEpisodes"], 12)
        opted_in = AgentEvolutionConfig.model_validate(
            {"promotionMode": "probation", "probationMaxFailures": 1}
        )
        self.assertEqual(opted_in.promotion_mode, "probation")
        self.assertEqual(opted_in.probation_max_failures, 1)
        with self.assertRaises(ValidationError):
            AgentEvolutionConfig(promotion_mode="unguarded")
        with self.assertRaises(ValidationError):
            AgentEvolutionConfig(probation_min_successes=0)
        with self.assertRaises(ValidationError):
            AgentEvolutionConfig(probation_window_episodes=0)


class FakeAnalyzer:
    async def assess(self, episode, *, candidates, lessons, clusters, skill_catalog):
        return ExperienceAssessment(
            outcome="success",
            reusable=False,
            confidence=0.8,
            rationale="Verified, but not reusable enough to change a Skill.",
        )


class ProbationCoordinatorTests(unittest.IsolatedAsyncioTestCase):
    async def test_directory_in_place_of_projection_still_counts_outcome(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            path = workspace / "skills/demo-workflow/SKILL.md"
            path.parent.mkdir(parents=True)
            path.write_text(SKILL_TEXT)
            co = ExperienceCoordinator(
                workspace=workspace, analyzer=FakeAnalyzer(), promotion_mode="probation",
                min_successful_episodes=1, probation_min_successes=1,
            )
            co.evolution.apply(episode("first"), success_assessment())
            projection = path.parent / "references/LESSONS.md"
            projection.unlink()
            projection.mkdir()
            item = episode("next", document=document_sha256(workspace))
            co.store.create_episode(item, enqueue=True)
            with (
                patch.object(co.analyzer, "assess", return_value=success_assessment()),
                patch.object(co, "_schedule_job") as schedule,
                patch("asyncio.sleep"),
            ):
                await co._process_job("next")
            schedule.assert_not_called()
            self.assertEqual(co.calls, 1)
            self.assertEqual(co.store.job_attempts("next"), 1)
            self.assertEqual(co.store.get_episode_by_root("next").processing_status, "processed")
            self.assertEqual(co.store.list_probations()[0].status, "adopted")
            self.assertTrue(co.store.list_events(event_type="lesson_projection_failed"))
            projection.rmdir()
            co.evolution.record_episode_outcome(item)
            self.assertIn("Status: adopted", projection.read_text())
            self.assertEqual(len(co.store.list_events(event_type="revision_adopted")), 1)
            self.assertEqual(len(co.store.list_events(event_type="revision_outcome_recorded")), 1)
            co.stop()

    async def test_apply_ledger_failure_exhausts_only_reflection_retries(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            path = workspace / "skills/demo-workflow/SKILL.md"
            path.parent.mkdir(parents=True)
            path.write_text(SKILL_TEXT)
            coordinator = ExperienceCoordinator(
                workspace=workspace, analyzer=FakeAnalyzer(), promotion_mode="probation",
                min_successful_episodes=1,
            )
            store = coordinator.store
            store.create_episode(episode("job"), enqueue=True)
            with (
                patch.object(coordinator.analyzer, "assess", return_value=success_assessment()),
                patch.object(store, "create_probation", side_effect=sqlite3.OperationalError),
                patch.object(coordinator, "_schedule_job") as schedule,
                patch("asyncio.sleep"),
            ):
                for _ in range(3):
                    await coordinator._process_job("job")
            self.assertEqual(path.read_text(), SKILL_TEXT)
            self.assertEqual(schedule.call_count, 2)
            self.assertEqual(store.job_attempts("job"), 3)
            self.assertEqual(store.pending_jobs(), [])
            self.assertEqual(store.get_episode_by_root("job").outcome.final_verdict, "success")
            self.assertFalse(store.list_probations())
            coordinator.stop()

    async def test_gate_exception_fails_open_and_preserves_task_processing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            skill_path = workspace / "skills" / "demo-workflow" / "SKILL.md"
            skill_path.parent.mkdir(parents=True)
            skill_path.write_text(SKILL_TEXT, encoding="utf-8")
            coordinator = ExperienceCoordinator(
                workspace=workspace,
                analyzer=FakeAnalyzer(),
                promotion_mode="probation",
            )
            for index in range(3):
                coordinator.evolution.apply(episode(f"support-{index}"), success_assessment())
            probation = coordinator.store.list_probations()[0]
            digest = document_sha256(workspace)
            item = episode(
                "gate-failure",
                skill=activation(content_sha256=digest),
                document=digest,
            )
            coordinator.store.create_episode(item, enqueue=True)
            with patch.object(
                coordinator.store,
                "record_revision_outcome",
                side_effect=RuntimeError("probation ledger unavailable"),
            ):
                await coordinator.start()
                for _ in range(100):
                    stored = coordinator.store.get_episode_by_root("gate-failure")
                    if stored.processing_status == "processed":
                        break
                    await asyncio.sleep(0.01)
            self.assertEqual(stored.processing_status, "processed")
            self.assertEqual(stored.outcome.final_verdict, "success")
            self.assertEqual(coordinator.store.pending_jobs(), [])
            self.assertEqual(
                coordinator.store.list_revision_outcomes(probation.probation_id), []
            )
            self.assertEqual(
                coordinator.store.get_probation(probation.probation_id).status,
                "probation",
            )
            coordinator.stop()

    async def test_budget_exhaustion_defers_the_job_instead_of_failing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            skill_path = workspace / "skills" / "demo-workflow" / "SKILL.md"
            skill_path.parent.mkdir(parents=True)
            skill_path.write_text(SKILL_TEXT, encoding="utf-8")
            coordinator = ExperienceCoordinator(
                workspace=workspace,
                analyzer=FakeAnalyzer(),
                promotion_mode="probation",
                max_calls=1,
            )
            coordinator.calls = 1
            coordinator.store.create_episode(episode("budget-root"), enqueue=True)
            await coordinator.start()
            await asyncio.sleep(0.05)
            self.assertEqual(coordinator.store.pending_jobs(), ["budget-root"])
            stored = coordinator.store.get_episode_by_root("budget-root")
            self.assertEqual(stored.processing_status, "pending")
            self.assertEqual(coordinator.store.list_probations(), [])
            self.assertTrue(
                coordinator.store.list_events(event_type="evolution_budget_deferred")
            )
            coordinator.stop()

    async def test_coordinator_feeds_probation_outcomes_after_apply(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            skill_path = workspace / "skills" / "demo-workflow" / "SKILL.md"
            skill_path.parent.mkdir(parents=True)
            skill_path.write_text(SKILL_TEXT, encoding="utf-8")
            coordinator = ExperienceCoordinator(
                workspace=workspace,
                analyzer=FakeAnalyzer(),
                promotion_mode="probation",
                probation_min_successes=1,
            )
            for index in range(3):
                coordinator.evolution.apply(episode(f"support-{index}"), success_assessment())
            digest = document_sha256(workspace)
            item = episode(
                "coordinator-adopt",
                skill=activation(content_sha256=digest),
                document=digest,
            )
            coordinator.store.create_episode(item, enqueue=True)
            await coordinator.start()
            for _ in range(100):
                stored = coordinator.store.get_episode_by_root("coordinator-adopt")
                if stored.processing_status == "processed":
                    break
                await asyncio.sleep(0.01)
            self.assertEqual(stored.processing_status, "processed")
            probation = coordinator.store.list_probations()[0]
            self.assertEqual(probation.status, "adopted")
            outcomes = coordinator.store.list_revision_outcomes(probation.probation_id)
            self.assertEqual(len(outcomes), 1)
            self.assertEqual(outcomes[0].root_task_id, "coordinator-adopt")
            coordinator.stop()


if __name__ == "__main__":
    unittest.main()
