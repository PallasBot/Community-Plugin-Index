import unittest
from pathlib import Path

from tools.process_intake_issue import FIELDS

ROOT = Path(__file__).resolve().parents[1]


class WorkflowSecurityTests(unittest.TestCase):
    def test_readme_write_job_only_runs_for_trusted_pushes(self):
        workflow = (ROOT / ".github/workflows/validate-index.yml").read_text()
        sync_job = workflow.split("  sync-readme:", 1)[1]
        self.assertIn("if: github.event_name == 'push'", sync_job)
        self.assertIn("contents: write", sync_job)
        self.assertNotIn("pull_request.head.repo", sync_job)

    def test_issue_workflow_handles_only_issue_events_with_narrow_permissions(self):
        workflow = (ROOT / ".github/workflows/community-plugin-intake.yml").read_text()
        self.assertIn("issues:", workflow)
        self.assertIn("types: [opened, edited, reopened]", workflow)
        self.assertIn("issues: write", workflow)
        self.assertIn("ref: ${{ github.sha }}", workflow)
        self.assertIn("persist-credentials: false", workflow)
        self.assertNotIn("pull_request_target", workflow)

    def test_issue_form_labels_match_the_preflight_parser(self):
        template = (
            ROOT / ".github/ISSUE_TEMPLATE/community-plugin-intake.yml"
        ).read_text()
        for field in FIELDS:
            self.assertIn(f"label: {field}", template)

    def test_intake_description_uses_supported_textarea_validations(self):
        template = (
            ROOT / ".github/ISSUE_TEMPLATE/community-plugin-intake.yml"
        ).read_text()
        description = template.split("  - type: textarea\n    id: description\n", 1)[
            1
        ].split("\n  - type:", 1)[0]
        self.assertIn("required: true", description)
        self.assertNotIn("max_length:", description)

    def test_candidate_pr_requires_default_branch_dispatch_and_approval_environment(
        self,
    ):
        workflow = (
            ROOT / ".github/workflows/approve-community-plugin-intake.yml"
        ).read_text()
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn(
            "github.repository == 'PallasBot/community-plugin-index'", workflow
        )
        self.assertIn("github.ref == 'refs/heads/main'", workflow)
        self.assertIn("vars.COMMUNITY_PLUGIN_INTAKE_ENABLED == 'true'", workflow)
        self.assertIn("environment: community-plugin-intake-approval", workflow)
        self.assertIn("contents: write", workflow)
        self.assertIn("issues: read", workflow)
        self.assertIn("pull-requests: write", workflow)
        self.assertIn("ref: ${{ github.sha }}", workflow)
        self.assertIn("persist-credentials: false", workflow)
        self.assertIn("python -m tools.create_intake_pr", workflow)
        self.assertNotIn("issues:", workflow.split("jobs:", 1)[0])
        self.assertNotIn("pull_request_target", workflow)

    def test_release_publisher_is_main_only_and_uses_a_separate_results_branch(self):
        workflow = (ROOT / ".github/workflows/discover-releases.yml").read_text()
        self.assertIn("name: Discover verified plugin version tags", workflow)
        self.assertIn("schedule:", workflow)
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("github.ref == 'refs/heads/main'", workflow)
        self.assertIn("contents: write", workflow)
        self.assertNotIn("issues: write", workflow)
        self.assertNotIn("pull-requests: write", workflow)
        self.assertIn("COMMUNITY_PLUGIN_READ_TOKEN", workflow)
        self.assertIn("GITHUB_PUBLIC_READ_TOKEN", workflow)


if __name__ == "__main__":
    unittest.main()
