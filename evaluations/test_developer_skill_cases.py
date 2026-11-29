import hashlib
from pathlib import Path
import tempfile
import unittest

import developer_skill_cases as suite
import run_codex_cases as driver
from workflow_budget import BudgetError, WorkflowBudget


class DeveloperSkillCasesTests(unittest.TestCase):
    def test_inventory_normalizes_only_order_and_mapped_paths(self):
        rows = [{"name": "git", "enabled": True, "path": "/home/git/SKILL.md"},
                {"name": "other", "enabled": True, "pluginId": "other@catalog"}]
        def digest(skills):
            return suite.inventory_digest({"data": [{"skills": skills}]})
        expected = digest(rows)
        self.assertEqual(digest([rows[1], {**rows[0], "path": "/tmp/git/SKILL.md"}]), expected)
        for changed in (rows[:1], [*rows, rows[0]], [{**rows[0], "enabled": False}, rows[1]],
                        [{**rows[0], "description": "different"}, rows[1]],
                        [rows[0], {**rows[1], "pluginId": None}]):
            self.assertNotEqual(digest(changed), expected)

    def test_natural_prompts_preserve_the_user_text_and_cover_each_skill_in_both_phases(self):
        cases = suite.load_cases()
        for phase in ("candidate", "installed"):
            rows = [row for row in cases.values() if row["id"].startswith(phase + "-")]
            self.assertEqual({row["primary"] for row in rows if row["primary"]}, suite.SKILLS)
            self.assertTrue(any(row["primary"] is None for row in rows))
            for row in rows:
                case = {**row, "suite": "developer-skills"}
                self.assertEqual(driver.case_prompt(case, Path("/tmp")), row["prompt"])
                self.assertFalse(driver.case_policy(case, Path("/tmp"))["networkAccess"])

    def test_mixed_route_rejects_wrong_order_path_and_ambiguous_reads(self):
        root = Path("/tmp/example/.agents/skills/pennix-skills")
        names = ["pennix-ci-pipeline", "pennix-github-collaboration"]
        row = {"phase": "candidate", "primary": names[0], "secondary": names[1:]}
        declarations = [{"name": name, "path": str(root / name / "SKILL.md")} for name in suite.SKILLS]
        reads = [{"skill": name, "path": str(root / name / "SKILL.md"), "outcome": "read"} for name in names]
        evidence = {"skill_declarations": declarations, "skill_path_observations": reads}
        self.assertEqual(suite.route_evidence(row, evidence, root), "route_observed")
        self.assertEqual(suite.route_evidence(
            row, {**evidence, "skill_declarations": declarations + [declarations[0]]}, root), "failed_declaration")
        self.assertEqual(suite.route_evidence(
            row, {**evidence, "skill_path_observations": reads[::-1]}, root), "failed_route")
        for bad in ({"path": "/tmp/wrong/SKILL.md"}, {"outcome": "unknown"}, {"outcome": "failed"}):
            self.assertEqual(suite.route_evidence(row, {
                **evidence, "skill_path_observations": [{**reads[0], **bad}, reads[1]]}, root), "readback_required")
        self.assertEqual(suite.route_evidence({**row, "primary": None, "secondary": []}, evidence, root),
                         "failed_unexpected_read")

    def test_initial_review_binds_the_hard_limit_without_resetting_the_budget(self):
        seed, reviewed = (hashlib.sha256(word).hexdigest() for word in (b"seed", b"reviewed"))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            WorkflowBudget(root, seed).extend(reviewed, suite.REQUEST_LIMIT, "design.md",
                                              expected_sessions=0, expected_requests=0)
            budget = WorkflowBudget(root, reviewed)
            case = budget.reserve_session("candidate-git")
            for number in range(1, 161):
                self.assertEqual(budget.reserve_request(case, "responses"), number)
            with self.assertRaises(BudgetError):
                WorkflowBudget(root, reviewed).reserve_request(case, "responses")
            with self.assertRaises(BudgetError):
                WorkflowBudget(root, seed).extend(reviewed, suite.REQUEST_LIMIT, "design.md",
                                                  expected_sessions=0, expected_requests=0)
            self.assertEqual(len(budget.snapshot()["requests"]), 160)
