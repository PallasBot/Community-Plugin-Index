import base64
import json
import unittest
from datetime import UTC, datetime
from unittest.mock import patch

from tools.create_intake_pr import (
    CENTRAL,
    NotFound,
    build_candidate,
    create_candidate_pr,
    create_draft_pr,
    parse_issue_number,
    validate_runtime_context,
)
from tools.process_intake_issue import FIELDS

MAIN_SHA = "a" * 40
BLOB_SHA = "b" * 40
TREE_SHA = "c" * 40
COMMIT_SHA = "d" * 40


def intake_body(
    repository="https://github.com/example/pallas-plugin-example",
    plugin_id="example",
    name="Example plugin",
    description="A short description.",
    author="example",
    ref="main",
    min_version="4.0.0",
    version="0.1.0",
    directory=".",
):
    values = (
        repository,
        plugin_id,
        name,
        description,
        author,
        ref,
        min_version,
        version,
        directory,
    )
    return "\n\n".join(
        f"### {field}\n\n{value}" for field, value in zip(FIELDS, values, strict=True)
    )


def issue(body=None):
    return {
        "number": 17,
        "state": "open",
        "body": body or intake_body(),
        "created_at": "2026-12-13T12:00:00Z",
        "updated_at": "2026-12-13T12:30:00Z",
    }


def index_data():
    return {
        "version": 1,
        "updated_at": "2026-12-12",
        "description": "Existing index.",
        "plugins": [
            {
                "id": "existing",
                "name": "Existing",
                "description": "Existing entry.",
                "repository": "https://github.com/owner/existing.git",
                "ref": "main",
                "version": "1.0.0",
                "author": "owner",
                "min_pallas_version": "4.0.0",
            }
        ],
    }


def contents(value):
    return {
        "encoding": "base64",
        "content": base64.b64encode(
            json.dumps(value, ensure_ascii=False, indent=2).encode()
        ).decode(),
        "sha": BLOB_SHA,
    }


class API:
    def __init__(self, current_issue=None, existing_pulls=None, pull_url=None):
        self.current_issue = current_issue or issue()
        self.existing_pulls = existing_pulls or []
        self.pull_url = pull_url or f"https://github.com/{CENTRAL}/pull/123"
        self.calls = []
        self.issue_reads = 0
        self.branch_exists = False

    def request(self, method, path, data=None):
        self.calls.append((method, path, data))
        if path == f"repos/{CENTRAL}/issues/17":
            self.issue_reads += 1
            return self.current_issue
        if path == f"repos/{CENTRAL}/git/ref/heads/main":
            return {"object": {"sha": MAIN_SHA}}
        if path == f"repos/{CENTRAL}/contents/index.json?ref={MAIN_SHA}":
            return contents(index_data())
        if (
            path
            == f"repos/{CENTRAL}/pulls?state=all&head=PallasBot:intake/issue-17&base=main&per_page=100&page=1"
        ):
            return self.existing_pulls
        if path == f"repos/{CENTRAL}/git/ref/heads/intake/issue-17":
            if self.branch_exists:
                return {"object": {"sha": COMMIT_SHA}}
            raise NotFound(path)
        if path == f"repos/{CENTRAL}/git/commits/{MAIN_SHA}":
            return {"sha": MAIN_SHA, "tree": {"sha": TREE_SHA}}
        if method == "POST" and path == f"repos/{CENTRAL}/git/blobs":
            return {"sha": BLOB_SHA}
        if method == "POST" and path == f"repos/{CENTRAL}/git/trees":
            return {"sha": "e" * 40}
        if method == "POST" and path == f"repos/{CENTRAL}/git/commits":
            return {"sha": COMMIT_SHA}
        if method == "POST" and path == f"repos/{CENTRAL}/git/refs":
            self.branch_exists = True
            return {}
        if method == "POST" and path == f"repos/{CENTRAL}/pulls":
            return {
                "html_url": self.pull_url,
                "head": {"ref": "intake/issue-17"},
                "base": {"ref": "main"},
                "draft": True,
            }
        if method == "POST" and path == f"repos/{CENTRAL}/issues/17/comments":
            return {"html_url": f"https://github.com/{CENTRAL}/issues/17#issuecomment-1"}
        raise AssertionError((method, path, data))


class RetryAPI(API):
    def __init__(
        self,
        *,
        branch_exists=False,
        parent_sha=MAIN_SHA,
        extra_tree_change=False,
        mismatched_index=False,
    ):
        super().__init__()
        self.pull_attempts = 0
        self.candidate_index = build_candidate(index_data(), self.current_issue, 17)
        self.branch_exists = branch_exists
        self.parent_sha = parent_sha
        self.extra_tree_change = extra_tree_change
        self.mismatched_index = mismatched_index

    def request(self, method, path, data=None):
        if method == "POST" and path == f"repos/{CENTRAL}/pulls":
            self.pull_attempts += 1
            if self.pull_attempts == 1:
                self.calls.append((method, path, data))
                raise RuntimeError("simulated network failure after ref creation")
        if (
            path == f"repos/{CENTRAL}/git/ref/heads/intake/issue-17"
            and self.branch_exists
        ):
            self.calls.append((method, path, data))
            return {"object": {"type": "commit", "sha": COMMIT_SHA}}
        if path == f"repos/{CENTRAL}/git/commits/{COMMIT_SHA}":
            self.calls.append((method, path, data))
            return {
                "sha": COMMIT_SHA,
                "tree": {"sha": "e" * 40},
                "parents": [{"sha": self.parent_sha}],
            }
        if path == f"repos/{CENTRAL}/git/trees/{TREE_SHA}?recursive=1":
            self.calls.append((method, path, data))
            return {
                "sha": TREE_SHA,
                "truncated": False,
                "tree": [
                    {
                        "path": "README.md",
                        "mode": "100644",
                        "type": "blob",
                        "sha": "1" * 40,
                        "size": 1,
                    },
                    {
                        "path": "index.json",
                        "mode": "100644",
                        "type": "blob",
                        "sha": "2" * 40,
                        "size": 1,
                    },
                ],
            }
        if path == f"repos/{CENTRAL}/git/trees/{'e' * 40}?recursive=1":
            self.calls.append((method, path, data))
            return {
                "sha": "e" * 40,
                "truncated": False,
                "tree": [
                    {
                        "path": "README.md",
                        "mode": "100644",
                        "type": "blob",
                        "sha": "9" * 40 if self.extra_tree_change else "1" * 40,
                        "size": 1,
                    },
                    {
                        "path": "index.json",
                        "mode": "100644",
                        "type": "blob",
                        "sha": BLOB_SHA,
                        "size": 1,
                    },
                ],
            }
        if path == f"repos/{CENTRAL}/contents/index.json?ref={COMMIT_SHA}":
            self.calls.append((method, path, data))
            index = self.candidate_index
            if self.mismatched_index:
                index = index | {"plugins": index["plugins"][:-1]}
            raw = json.dumps(index, ensure_ascii=False, indent=2) + "\n"
            return {
                "encoding": "base64",
                "content": base64.b64encode(raw.encode()).decode(),
                "sha": BLOB_SHA,
            }
        return super().request(method, path, data)


class IntakePRTests(unittest.TestCase):
    def test_candidate_pr_url_allows_repository_case_variation_only(self):
        url = "https://github.com/pallasbot/Community-Plugin-Index/pull/123"
        self.assertEqual(
            create_draft_pr(API(pull_url=url), 17, "intake/issue-17"), url
        )

        for invalid_url in (
            "https://github.com.evil/PallasBot/community-plugin-index/pull/123",
            "https://github.com/PallasBot/another-repo/pull/123",
            "https://github.com/PallaſBot/community-plugin-index/pull/123",
            "https://github.com/PallasBot/community-plugin-index/issues/123",
            "https://github.com/PallasBot/community-plugin-index/pull/0",
            "https://github.com/PallasBot/community-plugin-index/pull/123?x=1",
        ):
            with self.subTest(url=invalid_url), self.assertRaises(ValueError):
                create_draft_pr(API(pull_url=invalid_url), 17, "intake/issue-17")

    def test_issue_number_and_runtime_identity_are_strict(self):
        self.assertEqual(parse_issue_number("17"), 17)
        for value in ("0", "-1", "17;echo bad", "17/../../pulls", " 17", "1e2"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_issue_number(value)

        context = {
            "repository": CENTRAL,
            "ref": "refs/heads/main",
            "event_name": "workflow_dispatch",
            "actor": "maintainer",
            "token": "secret-token",
            "sha": MAIN_SHA,
        }
        validate_runtime_context(context)
        for key, value in (
            ("repository", "attacker/fork"),
            ("ref", "refs/heads/attacker"),
            ("event_name", "issues"),
            ("actor", "maintainer;echo bad"),
            ("token", ""),
            ("sha", "not-a-sha"),
            ("api_url", "https://attacker.example"),
        ):
            bad_context = context | {key: value}
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_runtime_context(bad_context)

    def test_local_candidate_contains_only_validated_entry_and_index_file(self):
        with patch("tools.create_intake_pr.datetime") as datetime_mock:
            datetime_mock.now.return_value = datetime(2026, 12, 13, tzinfo=UTC)
            candidate = build_candidate(index_data(), issue(), 17)
        self.assertEqual(candidate["updated_at"], "2026-12-13")
        self.assertEqual(len(candidate["plugins"]), 2)
        self.assertEqual(
            candidate["plugins"][-1],
            {
                "id": "example",
                "name": "Example plugin",
                "description": "A short description.",
                "repository": "https://github.com/example/pallas-plugin-example.git",
                "ref": "main",
                "version": "0.1.0",
                "author": "example",
                "min_pallas_version": "4.0.0",
            },
        )
        with self.assertRaises(ValueError):
            build_candidate(index_data(), issue(intake_body(plugin_id="existing")), 17)
        with self.assertRaises(ValueError):
            build_candidate(
                index_data(),
                issue(intake_body(repository="https://github.com.evil/owner/repo")),
                17,
            )
        for repository in (
            "https://github.com/owner/repo/../../target",
            "https://github.com/owner/%2e%2e%2ftarget",
            "https://attacker@github.com/owner/repo",
            "https://github.com/owner/repo?path=../../target",
        ):
            with self.subTest(repository=repository), self.assertRaises(ValueError):
                build_candidate(
                    index_data(), issue(intake_body(repository=repository)), 17
                )
        with self.assertRaises(ValueError):
            build_candidate(index_data(), issue(intake_body(ref="../../main")), 17)
        with self.assertRaises(ValueError):
            build_candidate(
                index_data(), issue(intake_body(version="0.1.0;echo bad")), 17
            )
        with self.assertRaises(ValueError):
            build_candidate(
                index_data(), issue(intake_body(author="../../attacker")), 17
            )
        with self.assertRaises(ValueError):
            build_candidate(
                index_data(),
                issue(intake_body(repository="https://github.com/owner/existing")),
                17,
            )
        with self.assertRaises(ValueError):
            build_candidate(index_data(), issue() | {"state": "closed"}, 17)
        with self.assertRaises(ValueError):
            build_candidate(
                index_data(), issue() | {"pull_request": {"url": "https://evil"}}, 17
            )

    def test_candidate_pr_is_draft_and_changes_only_index_json(self):
        api = API()
        url = create_candidate_pr(api, 17, MAIN_SHA)
        self.assertEqual(url, f"https://github.com/{CENTRAL}/pull/123")
        tree = next(
            data
            for method, path, data in api.calls
            if method == "POST" and path.endswith("/git/trees")
        )
        self.assertEqual(
            tree["tree"],
            [{"path": "index.json", "mode": "100644", "type": "blob", "sha": BLOB_SHA}],
        )
        pull = next(
            data
            for method, path, data in api.calls
            if method == "POST" and path.endswith("/pulls")
        )
        self.assertEqual(pull["base"], "main")
        self.assertEqual(pull["head"], "intake/issue-17")
        self.assertTrue(pull["draft"])
        self.assertIn("Closes #17", pull["body"])
        comment = next(
            data
            for method, path, data in api.calls
            if method == "POST" and path.endswith("/issues/17/comments")
        )
        self.assertIn("已生成收录候选 PR", comment["body"])
        self.assertNotIn("merge", [path.rsplit("/", 1)[-1] for _, path, _ in api.calls])
        self.assertTrue(
            all(path.startswith(f"repos/{CENTRAL}/") for _, path, _ in api.calls)
        )

    def test_candidate_branch_can_be_safely_reused_after_pull_creation_network_error(
        self,
    ):
        api = RetryAPI()
        with self.assertRaisesRegex(RuntimeError, "simulated network failure"):
            create_candidate_pr(api, 17, MAIN_SHA)

        url = create_candidate_pr(api, 17, MAIN_SHA)

        self.assertEqual(url, f"https://github.com/{CENTRAL}/pull/123")
        self.assertEqual(api.pull_attempts, 2)
        self.assertEqual(
            sum(
                method == "POST" and path == f"repos/{CENTRAL}/git/refs"
                for method, path, _ in api.calls
            ),
            1,
        )

    def test_issue_is_refetched_after_approval_and_edits_abort_before_writes(self):
        original = issue()
        changed = issue(intake_body(name="Edited after approval"))

        class EditedAPI(API):
            def request(self, method, path, data=None):
                if path == f"repos/{CENTRAL}/issues/17" and self.issue_reads:
                    self.calls.append((method, path, data))
                    self.issue_reads += 1
                    return changed
                return super().request(method, path, data)

        api = EditedAPI(current_issue=original)
        with self.assertRaisesRegex(ValueError, "Issue.*已变化"):
            create_candidate_pr(api, 17, MAIN_SHA)
        self.assertFalse(any(method == "POST" for method, _, _ in api.calls))

    def test_duplicate_issue_pr_is_not_created_again(self):
        api = API(
            existing_pulls=[
                {
                    "state": "open",
                    "head": {
                        "ref": "intake/issue-17",
                        "repo": {"full_name": CENTRAL},
                    },
                    "base": {"ref": "main", "repo": {"full_name": CENTRAL}},
                }
            ]
        )
        with self.assertRaisesRegex(ValueError, "已存在"):
            create_candidate_pr(api, 17, MAIN_SHA)
        self.assertFalse(any(method == "POST" for method, _, _ in api.calls))

    def test_existing_candidate_branch_is_not_overwritten(self):
        for api, message in (
            (RetryAPI(branch_exists=True, parent_sha="f" * 40), "未基于批准的 main"),
            (
                RetryAPI(branch_exists=True, extra_tree_change=True),
                "仅变更根目录 index.json",
            ),
            (
                RetryAPI(branch_exists=True, mismatched_index=True),
                "与当前 Issue 校验结果不一致",
            ),
        ):
            with (
                self.subTest(message=message),
                self.assertRaisesRegex(ValueError, message),
            ):
                create_candidate_pr(api, 17, MAIN_SHA)
            self.assertFalse(any(method == "POST" for method, _, _ in api.calls))

    def test_moving_main_aborts_before_any_write(self):
        class MovingMainAPI(API):
            main_reads = 0

            def request(self, method, path, data=None):
                if path == f"repos/{CENTRAL}/git/ref/heads/main":
                    self.calls.append((method, path, data))
                    self.main_reads += 1
                    sha = MAIN_SHA if self.main_reads == 1 else "f" * 40
                    return {"object": {"sha": sha}}
                return super().request(method, path, data)

        api = MovingMainAPI()
        with self.assertRaisesRegex(ValueError, "main 已变化"):
            create_candidate_pr(api, 17, MAIN_SHA)
        self.assertFalse(any(method == "POST" for method, _, _ in api.calls))
