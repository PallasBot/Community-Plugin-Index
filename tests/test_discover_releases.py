import base64
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from tools.discover_releases import (
    CENTRAL,
    FixedGitHubRedirectHandler,
    GitHub,
    NotFound,
    api_failure,
    discover_releases,
    refresh_results,
    resolve_tag_commit,
    validate_snapshot,
)
from tools.discover_releases import main as discover_main

SHA = "a" * 40
OTHER_SHA = "b" * 40
MAIN_SHA = "e" * 40
ROOT = Path(__file__).resolve().parents[1]


def content(value):
    raw = value if isinstance(value, str) else json.dumps(value)
    return {
        "encoding": "base64",
        "content": base64.b64encode(raw.encode()).decode(),
        "sha": "c" * 40,
    }


def plugin_index(version="1.2.0"):
    return {
        "version": 1,
        "plugins": [
            {
                "id": "sample",
                "repository": "https://github.com/owner/plugin.git",
                "version": version,
            }
        ],
    }


def published(version="1.2.0", sha=SHA):
    return {
        "schema_version": 2,
        "plugins": {
            "sample": {
                "repository": "https://github.com/owner/plugin",
                "version": version,
                "tag": f"v{version}",
                "commit": sha,
            }
        },
    }


def legacy_published(version="1.2.0", sha=SHA):
    return {
        "schema_version": 1,
        "plugins": {
            "sample": {"version": version, "tag": f"v{version}", "commit": sha}
        },
    }


class API:
    def __init__(self, tag_version="1.2.0", tag_commit=SHA):
        self.calls = []
        self.source_api = TagAPI(version=tag_version, commit=tag_commit)
        self.tag_api_error = False
        self.results = None
        self.results_blob_sha = None
        self.results_branch_exists = False

    def request(self, method, path, data=None):
        self.calls.append((method, path, data))
        if path == "repos/owner/plugin":
            return {"full_name": "owner/plugin", "private": False}
        if (
            path
            == "repos/PallasBot/community-plugin-index/contents/latest-releases.json?ref=results"
        ):
            if self.results is None:
                raise NotFound(path)
            return content(self.results) | {"sha": self.results_blob_sha or "c" * 40}
        if path == f"repos/{CENTRAL}/git/ref/heads/results":
            if not self.results_branch_exists:
                raise NotFound(path)
            return {"object": {"sha": "d" * 40}}
        if path == f"repos/{CENTRAL}/git/ref/heads/main":
            return {"object": {"sha": MAIN_SHA}}
        if method == "POST" and path == f"repos/{CENTRAL}/git/refs":
            self.results_branch_exists = True
            return {}
        if method == "PUT" and path == f"repos/{CENTRAL}/contents/latest-releases.json":
            self.results = json.loads(base64.b64decode(data["content"]).decode())
            self.results_blob_sha = "f" * 40
            self.results_branch_exists = True
            return {}
        if self.tag_api_error and path.startswith("repos/owner/plugin/tags?"):
            raise RuntimeError("temporary API failure")
        return self.source_api.request(method, path, data)


class TagAPI:
    def __init__(
        self,
        version="1.2.0",
        commit=SHA,
        verified=True,
        reason="valid",
        entry_version=None,
        pyproject_version=None,
        init_version=None,
        repo="owner/plugin",
    ):
        self.calls = []
        self.repo = repo
        self.version = version
        self.commit = commit
        self.tree_sha = "f" * 40
        self.tag_object_sha = "d" * 40
        self.verification = {
            "verified": verified,
            "reason": reason,
            "signature": "signed payload" if reason != "unsigned" else None,
            "payload": "tag payload" if reason != "unsigned" else None,
        }
        self.fail_path = None
        self.tags_by_page = {1: []}
        self.tag_versions = {}
        if version is not None:
            self.tags_by_page[1] = [{"name": f"v{version}", "commit": {"sha": commit}}]
            self.tag_versions[f"v{version}"] = {
                "sha": self.tag_object_sha,
                "commit": commit,
                "verification": self.verification,
            }
        static_version = version or "1.2.0"
        self.files = {
            "community-index.entry.json": json.dumps(
                {"version": static_version if entry_version is None else entry_version}
            ),
            "CHANGELOG.md": f"# Changelog\n\n## [{static_version}] - 2026-01-01\n",
        }
        if pyproject_version is not None:
            self.files["pyproject.toml"] = (
                f'[project]\nname = "sample"\nversion = "{pyproject_version}"\n'
            )
        if init_version is not None:
            self.files["__init__.py"] = (
                "from nonebot.plugin import PluginMetadata\n"
                "__plugin_meta__ = PluginMetadata(\n"
                f'    extra={{"version": "{init_version}"}},\n'
                ")\n"
            )

    def add_tag(self, version, commit, tag_object_sha=None):
        tag = f"v{version}"
        tag_object_sha = tag_object_sha or ("f" * 40)
        self.tags_by_page.setdefault(1, []).append(
            {"name": tag, "commit": {"sha": commit}}
        )
        self.tag_versions[tag] = {
            "sha": tag_object_sha,
            "commit": commit,
            "verification": self.verification,
        }

    def request(self, method, path, data=None):
        self.calls.append((method, path, data))
        if method != "GET" or data is not None:
            raise AssertionError((method, path, data))
        if path == f"repos/{self.repo}":
            return {"full_name": self.repo, "private": False}
        if path == self.fail_path:
            raise RuntimeError("temporary API failure")
        parsed = urlsplit(path)
        if parsed.path == f"repos/{self.repo}/tags":
            page = int(parse_qs(parsed.query)["page"][0])
            return self.tags_by_page.get(page, [])
        prefix = f"repos/{self.repo}/git/ref/tags/"
        if parsed.path.startswith(prefix):
            tag = parsed.path.removeprefix(prefix)
            value = self.tag_versions.get(tag)
            if value is None:
                raise NotFound(path)
            return {
                "ref": f"refs/tags/{tag}",
                "object": {"type": "tag", "sha": value["sha"]},
            }
        prefix = f"repos/{self.repo}/git/tags/"
        if parsed.path.startswith(prefix):
            tag_sha = parsed.path.removeprefix(prefix)
            for tag, value in self.tag_versions.items():
                if value["sha"] == tag_sha:
                    return {
                        "tag": tag,
                        "object": {"type": "commit", "sha": value["commit"]},
                        "verification": value["verification"],
                    }
        prefix = f"repos/{self.repo}/git/commits/"
        if parsed.path.startswith(prefix):
            commit = parsed.path.removeprefix(prefix)
            return {"sha": commit, "tree": {"sha": self.tree_sha}}
        prefix = f"repos/{self.repo}/git/trees/"
        if parsed.path.startswith(prefix):
            tree_sha = parsed.path.removeprefix(prefix)
            if tree_sha != self.tree_sha:
                raise AssertionError(("unexpected tree SHA", tree_sha))
            return {
                "sha": tree_sha,
                "truncated": False,
                "tree": [
                    {
                        "type": "blob",
                        "mode": "100644",
                        "path": name,
                        "sha": f"{index:040x}",
                        "size": len(value.encode()),
                    }
                    for index, (name, value) in enumerate(
                        sorted(self.files.items()), start=1
                    )
                ],
            }
        prefix = f"repos/{self.repo}/contents/"
        if parsed.path.startswith(prefix):
            name = parsed.path.removeprefix(prefix)
            if parse_qs(parsed.query).get("ref") != [self.commit]:
                raise AssertionError(("content not pinned to commit", path))
            value = self.files.get(name)
            if value is None:
                raise NotFound(path)
            return {
                "encoding": "base64",
                "content": base64.b64encode(value.encode()).decode(),
                "sha": next(
                    f"{index:040x}"
                    for index, (candidate, _) in enumerate(
                        sorted(self.files.items()), start=1
                    )
                    if candidate == name
                ),
                "size": len(value.encode()),
            }
        raise AssertionError((method, path, data))


class DiscoverReleasesTests(unittest.TestCase):
    def test_temporarily_skipped_plugin_retains_only_matching_previous_record(self):
        index = plugin_index()
        index["plugins"][0]["id"] = "song_challenge"
        previous = published()
        previous["plugins"]["song_challenge"] = previous["plugins"].pop("sample")
        api = API()

        result, issues = discover_releases(index, previous, api)

        self.assertEqual(result, previous)
        self.assertFalse(api.calls)
        self.assertTrue(any("warning: song_challenge:" in issue for issue in issues))

        index["plugins"][0]["repository"] = "https://github.com/other/plugin"
        result, _ = discover_releases(index, previous, API())
        self.assertEqual(result["plugins"], {})

    def test_signed_tag_and_static_metadata_are_discovered_without_release_api(self):
        api = TagAPI()
        result, issues = discover_releases(plugin_index(), None, api)

        self.assertEqual(result, published())
        self.assertEqual(issues, [])
        self.assertFalse(any("/releases/" in path for _, path, _ in api.calls))

    def test_unsigned_annotated_tag_is_accepted(self):
        api = TagAPI(verified=False, reason="unsigned")

        result, issues = discover_releases(plugin_index(), None, api)

        self.assertEqual(result, published())
        self.assertEqual(issues, [])

    def test_unsigned_reason_with_signature_is_rejected(self):
        api = TagAPI(verified=False, reason="unsigned")
        api.verification["signature"] = "unexpected signature"

        result, issues = discover_releases(plugin_index(), None, api)

        self.assertEqual(result, {"schema_version": 2, "plugins": {}})
        self.assertTrue(
            any("classified a signed tag as unsigned" in issue for issue in issues)
        )

    def test_signature_text_without_github_verification_is_rejected(self):
        api = TagAPI(verified=False, reason="unknown_key")
        previous = published()

        result, issues = discover_releases(plugin_index(), previous, api)

        self.assertEqual(result, previous)
        self.assertTrue(
            any("tag signature is not verified" in issue for issue in issues)
        )

    def test_invalid_signature_is_rejected_even_when_signature_text_exists(self):
        api = TagAPI(verified=False, reason="invalid")
        previous = published()

        result, issues = discover_releases(plugin_index(), previous, api)

        self.assertEqual(result, previous)
        self.assertTrue(
            any("tag signature is not verified" in issue for issue in issues)
        )

    def test_prerelease_tags_are_not_selected(self):
        api = TagAPI()
        api.tags_by_page[1].insert(
            0, {"name": "v9.0.0-rc.1", "commit": {"sha": OTHER_SHA}}
        )

        result, issues = discover_releases(plugin_index(), None, api)

        self.assertEqual(result, published())
        self.assertEqual(issues, [])
        self.assertFalse(any("/releases/" in path for _, path, _ in api.calls))

    def test_all_static_version_sources_must_match_tag(self):
        api = TagAPI(version="1.2.0", entry_version="1.2.0", pyproject_version="1.1.0")

        result, issues = discover_releases(plugin_index(), None, api)

        self.assertEqual(result, {"schema_version": 2, "plugins": {}})
        self.assertTrue(any("version metadata conflict" in issue for issue in issues))

    def test_plugin_metadata_version_conflict_is_rejected_statically(self):
        api = TagAPI(
            version="0.7.11",
            entry_version="0.7.11",
            pyproject_version="0.7.11",
            init_version="0.7.9",
        )

        result, issues = discover_releases(plugin_index("0.7.11"), None, api)

        self.assertEqual(result, {"schema_version": 2, "plugins": {}})
        self.assertTrue(any("version metadata conflict" in issue for issue in issues))

    def test_changelog_version_heading_cannot_cross_a_line_break(self):
        api = TagAPI()
        api.files["CHANGELOG.md"] = "# Changelog\n\n##\n1.2.0 - 2026-01-01\n"

        result, issues = discover_releases(plugin_index(), None, api)

        self.assertEqual(result, {"schema_version": 2, "plugins": {}})
        self.assertTrue(any("CHANGELOG" in issue for issue in issues))

    def test_plugin_source_is_parsed_without_execution(self):
        api = TagAPI(init_version="1.2.0")
        api.files["__init__.py"] = (
            "raise RuntimeError('plugin code must not execute')\n"
            "from nonebot.plugin import PluginMetadata\n"
            '__plugin_meta__ = PluginMetadata(extra={"version": "1.2.0"})\n'
        )

        result, issues = discover_releases(plugin_index(), None, api)

        self.assertEqual(result, published())
        self.assertEqual(issues, [])

    def test_plugin_metadata_version_reassignment_is_rejected_statically(self):
        modifications = (
            '__plugin_meta__.extra["version"] = get_runtime_version()\n',
            "__plugin_meta__.extra = get_runtime_extra()\n",
            '__plugin_meta__.extra.update({"version": get_runtime_version()})\n',
            "__plugin_meta__ = make_runtime_metadata()\n",
            'setattr(__plugin_meta__, "extra", get_runtime_extra())\n',
        )
        for modification in modifications:
            with self.subTest(modification=modification):
                api = TagAPI(init_version="1.2.0")
                api.files["__init__.py"] += modification

                result, issues = discover_releases(plugin_index(), None, api)

                self.assertEqual(result, {"schema_version": 2, "plugins": {}})
                self.assertTrue(
                    any(
                        "PluginMetadata" in issue and "修改" in issue
                        for issue in issues
                    )
                )

    def test_truncated_tree_is_rejected(self):
        class TruncatedAPI(TagAPI):
            def request(self, method, path, data=None):
                if path == f"repos/{self.repo}/git/trees/{self.tree_sha}?recursive=1":
                    return {
                        "sha": self.tree_sha,
                        "truncated": True,
                        "tree": [],
                    }
                return super().request(method, path, data)

        result, issues = discover_releases(plugin_index(), None, TruncatedAPI())

        self.assertEqual(result, {"schema_version": 2, "plugins": {}})
        self.assertTrue(any("Git tree 不完整" in issue for issue in issues))

    def test_changelog_must_contain_the_exact_tag_version(self):
        api = TagAPI()
        api.files["CHANGELOG.md"] = "# Changelog\n\n## [1.1.9] - 2026-01-01\n"

        result, issues = discover_releases(plugin_index(), None, api)

        self.assertEqual(result, {"schema_version": 2, "plugins": {}})
        self.assertTrue(
            any(
                "CHANGELOG has no matching version heading" in issue for issue in issues
            )
        )

    def test_same_version_tag_resigning_with_same_commit_is_accepted(self):
        api = TagAPI()
        api.tag_object_sha = "f" * 40
        api.tag_versions["v1.2.0"]["sha"] = api.tag_object_sha
        previous = published()

        result, issues = discover_releases(plugin_index(), previous, api)

        self.assertEqual(result, previous)
        self.assertEqual(issues, [])

    def test_moved_previous_tag_preserves_snapshot_even_when_newer_tag_exists(self):
        api = TagAPI(version="1.3.0", commit=OTHER_SHA)
        api.add_tag("1.2.0", OTHER_SHA)
        previous = published("1.2.0", SHA)

        result, issues = discover_releases(plugin_index(), previous, api)

        self.assertEqual(result, previous)
        self.assertTrue(
            any("previously published tag was moved" in issue for issue in issues)
        )

    def test_tag_moved_after_listing_is_rejected(self):
        api = TagAPI()
        api.tags_by_page[1][0]["commit"]["sha"] = OTHER_SHA
        previous = published()

        result, issues = discover_releases(plugin_index(), previous, api)

        self.assertEqual(result, previous)
        self.assertTrue(any("tag moved during discovery" in issue for issue in issues))

    def test_tag_pagination_scans_past_one_hundred_entries(self):
        api = TagAPI(version="1.3.0")
        api.tags_by_page = {
            1: [
                {"name": f"archive-{number}", "commit": {"sha": SHA}}
                for number in range(100)
            ],
            2: [{"name": "v1.3.0", "commit": {"sha": SHA}}],
        }
        api.tag_versions["v1.3.0"] = {
            "sha": api.tag_object_sha,
            "commit": SHA,
            "verification": api.verification,
        }

        result, issues = discover_releases(plugin_index(), None, api)

        self.assertEqual(result["plugins"]["sample"]["version"], "1.3.0")
        self.assertEqual(issues, [])
        self.assertTrue(
            any("tags?per_page=100&page=2" in path for _, path, _ in api.calls)
        )

    def test_pagination_api_failure_keeps_previous_record(self):
        api = TagAPI()
        api.tags_by_page[1] = [
            {"name": f"archive-{number}", "commit": {"sha": SHA}}
            for number in range(100)
        ]
        api.fail_path = "repos/owner/plugin/tags?per_page=100&page=2"
        previous = published()

        result, issues = discover_releases(plugin_index(), previous, api)

        self.assertEqual(result, previous)
        self.assertTrue(any("GitHub tag API failed" in issue for issue in issues))

    def test_public_read_token_is_only_used_for_source_repositories(self):
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

            def read(self, size=-1):
                return b"{}"

        api = GitHub(token="central-token", public_token="read-only-token")
        with patch.object(api, "open", return_value=Response()) as open_url:
            api.request("GET", "repos/owner/plugin")
            source_request = open_url.call_args.args[0]
            self.assertEqual(
                source_request.get_header("Authorization"), "Bearer read-only-token"
            )

            api.request("GET", f"repos/{CENTRAL}/git/ref/heads/main")
            central_request = open_url.call_args.args[0]
            self.assertEqual(
                central_request.get_header("Authorization"), "Bearer central-token"
            )

    def test_api_host_redirect_and_path_are_restricted(self):
        with self.assertRaisesRegex(ValueError, "fixed"):
            GitHub(api_url="https://attacker.example")
        api = GitHub()
        with patch.object(api, "open") as open_url:
            with self.assertRaisesRegex(ValueError, "path"):
                api.request("GET", "repos/owner/../attacker")
            with self.assertRaisesRegex(ValueError, "path"):
                api.request("GET", "repos/owner/%2e%2e/attacker")
            with self.assertRaisesRegex(ValueError, "path"):
                api.request("GET", "https://attacker.example/repos/owner/repo")
            open_url.assert_not_called()

        handler = FixedGitHubRedirectHandler()
        with self.assertRaisesRegex(RuntimeError, "left the fixed API host"):
            handler.redirect_request(
                None, None, 302, "Found", {}, "https://attacker.example/steal"
            )

    def test_api_response_size_is_bounded(self):
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

            def read(self, size=-1):
                return b"x" * size

        api = GitHub()
        with (
            patch.object(api, "open", return_value=Response()),
            patch("tools.discover_releases.MAX_RESPONSE_BYTES", 2),
            self.assertRaisesRegex(RuntimeError, "size limit"),
        ):
            api.request("GET", "repos/owner/plugin")

    def test_http_error_includes_github_message_and_rate_limit_headers(self):
        error = HTTPError(
            "https://api.github.com/repos/owner/plugin",
            403,
            "Forbidden",
            {
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": "1700000000",
                "Retry-After": "60",
                "X-Accepted-GitHub-Permissions": "metadata=read",
            },
            io.BytesIO(b'{"message":"API rate limit exceeded"}'),
        )
        api = GitHub()
        with (
            patch.object(api, "open", side_effect=error),
            self.assertRaisesRegex(
                RuntimeError,
                r"\(HTTP 403\); remaining=0; reset=1700000000; retry-after=60; "
                r"accepted-permissions=metadata=read; message=API rate limit exceeded",
            ),
        ):
            api.request("GET", "repos/owner/plugin")

    def test_api_failure_preserves_http_detail(self):
        detail = "GitHub API request failed (HTTP 403); message=API rate limit exceeded"
        self.assertEqual(api_failure(RuntimeError(detail)), detail)
        self.assertEqual(api_failure(NotFound("missing")), "HTTP 404")
        self.assertEqual(api_failure(ValueError("bad payload")), "ValueError")

    def test_tag_resolution_returns_an_accepted_full_commit_sha(self):
        api = API()
        self.assertEqual(resolve_tag_commit(api, "owner/plugin", "v1.2.0"), SHA)

    def test_annotated_tag_is_peeled_to_its_commit(self):
        tag_sha = "d" * 40

        class AnnotatedAPI(API):
            def request(self, method, path, data=None):
                if path == "repos/owner/plugin/git/ref/tags/v1.2.0":
                    return {
                        "ref": "refs/tags/v1.2.0",
                        "object": {"type": "tag", "sha": tag_sha},
                    }
                if path == f"repos/owner/plugin/git/tags/{tag_sha}":
                    return {
                        "tag": "v1.2.0",
                        "object": {"type": "commit", "sha": SHA},
                        "verification": {
                            "verified": True,
                            "reason": "valid",
                            "signature": "tag signature",
                            "payload": "signed tag payload",
                        },
                    }
                return super().request(method, path, data)

        self.assertEqual(
            resolve_tag_commit(AnnotatedAPI(), "owner/plugin", "v1.2.0"), SHA
        )

    def test_lightweight_tag_is_rejected(self):
        class LightweightAPI(API):
            def request(self, method, path, data=None):
                if path == "repos/owner/plugin/git/ref/tags/v1.2.0":
                    return {
                        "ref": "refs/tags/v1.2.0",
                        "object": {"type": "commit", "sha": SHA},
                    }
                return super().request(method, path, data)

        with self.assertRaisesRegex(ValueError, "annotated tag"):
            resolve_tag_commit(LightweightAPI(), "owner/plugin", "v1.2.0")

    def test_discovery_is_stable_and_keeps_the_commit_sha(self):
        api = API()
        result, issues = discover_releases(plugin_index(), None, api)
        self.assertEqual(result, published())
        self.assertEqual(issues, [])
        next_result, next_issues = discover_releases(plugin_index(), result, api)
        self.assertEqual(next_result, result)
        self.assertEqual(next_issues, [])

    def test_new_snapshot_requires_a_canonical_repository_identity(self):
        self.assertEqual(validate_snapshot(published()), published())
        self.assertEqual(validate_snapshot(legacy_published()), legacy_published())
        schema = json.loads(
            (ROOT / "schema/latest-releases.schema.json").read_text(encoding="utf-8")
        )
        self.assertEqual(schema["properties"]["schema_version"]["const"], 2)
        self.assertEqual(
            schema["$defs"]["release"]["required"],
            ["repository", "version", "tag", "commit"],
        )
        invalid = published()
        invalid["plugins"]["sample"]["repository"] = (
            "https://github.com.evil/owner/plugin"
        )
        with self.assertRaises(ValueError):
            validate_snapshot(invalid)
        missing = published()
        del missing["plugins"]["sample"]["repository"]
        with self.assertRaises(ValueError):
            validate_snapshot(missing)

    def test_legacy_snapshot_record_is_unverified_and_never_inherited(self):
        result, issues = discover_releases(
            plugin_index(), legacy_published(), API(tag_version=None)
        )
        self.assertEqual(result, {"schema_version": 2, "plugins": {}})
        self.assertTrue(any("legacy record is unverified" in issue for issue in issues))
        self.assertTrue(any("no formal vX.Y.Z tag" in issue for issue in issues))

        result, issues = discover_releases(plugin_index(), legacy_published(), API())
        self.assertEqual(result, published())
        self.assertFalse(any("tag was rewritten" in issue for issue in issues))

    def test_changed_repository_does_not_inherit_old_version_or_tag_sha(self):
        index = plugin_index()
        index["plugins"][0]["repository"] = "https://github.com/owner/new-plugin.git"
        previous = published("1.3.0", OTHER_SHA)

        class NewRepositoryAPI(API):
            def __init__(self):
                super().__init__()
                self.new_api = TagAPI(repo="owner/new-plugin")

            def request(self, method, path, data=None):
                if path.startswith("repos/owner/new-plugin"):
                    self.calls.append((method, path, data))
                    return self.new_api.request(method, path, data)
                return super().request(method, path, data)

        result, issues = discover_releases(index, previous, NewRepositoryAPI())
        self.assertEqual(
            result["plugins"]["sample"],
            {
                "repository": "https://github.com/owner/new-plugin",
                "version": "1.2.0",
                "tag": "v1.2.0",
                "commit": SHA,
            },
        )
        self.assertTrue(any("repository identity changed" in issue for issue in issues))
        self.assertFalse(
            any("previously published tag was moved" in issue for issue in issues)
        )

        class NoReleaseAPI(NewRepositoryAPI):
            def request(self, method, path, data=None):
                if path == "repos/owner/new-plugin/tags?per_page=100&page=1":
                    self.calls.append((method, path, data))
                    return []
                return super().request(method, path, data)

        result, issues = discover_releases(index, previous, NoReleaseAPI())
        self.assertEqual(result, {"schema_version": 2, "plugins": {}})
        self.assertTrue(any("repository identity changed" in issue for issue in issues))
        self.assertFalse(
            any("previously published tag was moved" in issue for issue in issues)
        )

    def test_github_canonical_rename_blocks_the_old_repository_record(self):
        class RenamedAPI(API):
            def request(self, method, path, data=None):
                if path == "repos/owner/plugin":
                    return {"full_name": "owner/renamed-plugin", "private": False}
                return super().request(method, path, data)

        result, issues = discover_releases(plugin_index(), published(), RenamedAPI())
        self.assertEqual(result, {"schema_version": 2, "plugins": {}})
        self.assertTrue(
            any("canonical repository changed" in issue for issue in issues)
        )

    def test_repository_404_is_reported_and_does_not_block_other_plugins(self):
        class MissingRepoAPI(API):
            def request(self, method, path, data=None):
                if path == "repos/owner/plugin":
                    raise NotFound(path)
                return super().request(method, path, data)

        result, issues = discover_releases(plugin_index(), None, MissingRepoAPI())
        self.assertEqual(result, {"schema_version": 2, "plugins": {}})
        self.assertTrue(any(issue.startswith("error: sample:") for issue in issues))

    def test_private_repository_keeps_only_its_same_identity_snapshot(self):
        class PrivateAPI(API):
            def request(self, method, path, data=None):
                if path == "repos/owner/plugin":
                    return {"full_name": "owner/plugin", "private": True}
                return super().request(method, path, data)

        previous = published()
        result, issues = discover_releases(plugin_index(), previous, PrivateAPI())
        self.assertEqual(result, previous)
        self.assertTrue(
            any("不是可验证的公开 GitHub 仓库" in issue for issue in issues)
        )

    def test_published_tag_rewrite_is_rejected(self):
        result, issues = discover_releases(
            plugin_index(), published(sha=OTHER_SHA), API()
        )
        self.assertEqual(result, published(sha=OTHER_SHA))
        self.assertTrue(any(issue.startswith("error: sample:") for issue in issues))

    def test_missing_published_tag_and_index_downgrade_are_rejected(self):
        result, issues = discover_releases(
            plugin_index("1.2.0"), published("1.3.0", SHA), API("1.2.0")
        )
        self.assertEqual(result, published("1.3.0", SHA))
        self.assertTrue(any(issue.startswith("error: sample:") for issue in issues))
        self.assertTrue(
            any(
                "previously published tag is missing or moved" in issue
                for issue in issues
            )
        )

        result, issues = discover_releases(plugin_index("1.3.0"), None, API("1.2.0"))
        self.assertEqual(result, {"schema_version": 2, "plugins": {}})
        self.assertTrue(any(issue.startswith("error: sample:") for issue in issues))
        self.assertTrue(
            any("below the index.json baseline" in issue for issue in issues)
        )

    def test_deleted_published_tag_preserves_existing_record_and_reports_error(self):
        state = published()
        result, issues = discover_releases(plugin_index(), state, API(tag_version=None))
        self.assertEqual(result, state)
        self.assertEqual(len(issues), 1)
        self.assertTrue(issues[0].startswith("error: sample:"))
        self.assertTrue("previously published tag is missing or moved" in issues[0])

    def test_refresh_publishes_once_and_is_idempotent(self):
        api = API()
        changed, issues = refresh_results(plugin_index(), api, MAIN_SHA)
        self.assertTrue(changed)
        self.assertEqual(issues, [])
        self.assertEqual(api.results, published())
        writes = [call for call in api.calls if call[0] in {"POST", "PUT"}]
        self.assertEqual([call[0] for call in writes], ["POST", "PUT"])

        api.calls.clear()
        changed, issues = refresh_results(plugin_index(), api, MAIN_SHA)
        self.assertFalse(changed)
        self.assertEqual(issues, [])
        self.assertFalse(any(method in {"POST", "PUT"} for method, _, _ in api.calls))

    def test_refresh_updates_existing_snapshot_with_its_blob_sha(self):
        api = API()
        api.results = published("1.1.0")
        api.results_blob_sha = "c" * 40
        api.results_branch_exists = True
        api.source_api.add_tag("1.1.0", SHA)
        changed, issues = refresh_results(plugin_index(), api, MAIN_SHA)
        self.assertTrue(changed)
        self.assertEqual(issues, [])
        writes = [call for call in api.calls if call[0] in {"POST", "PUT"}]
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0][0], "PUT")
        self.assertEqual(writes[0][2]["sha"], "c" * 40)
        self.assertEqual(api.results, published())

    def test_refresh_migrates_legacy_snapshot_from_an_accepted_tag_once(self):
        api = API()
        api.results = legacy_published(sha=OTHER_SHA)
        api.results_blob_sha = "c" * 40
        api.results_branch_exists = True

        changed, issues = refresh_results(plugin_index(), api, MAIN_SHA)
        self.assertTrue(changed)
        self.assertEqual(api.results, published())
        self.assertTrue(any("legacy record is unverified" in issue for issue in issues))

        api.calls.clear()
        changed, issues = refresh_results(plugin_index(), api, MAIN_SHA)
        self.assertFalse(changed)
        self.assertEqual(issues, [])
        self.assertFalse(any(method in {"POST", "PUT"} for method, _, _ in api.calls))

    def test_changed_results_branch_prevents_stale_overwrite(self):
        class RacingAPI(API):
            result_reads = 0

            def request(self, method, path, data=None):
                response = super().request(method, path, data)
                if path.endswith("/contents/latest-releases.json?ref=results"):
                    self.result_reads += 1
                    if self.result_reads == 2:
                        response["sha"] = "9" * 40
                return response

        api = RacingAPI()
        api.results = published("1.1.0")
        api.results_blob_sha = "c" * 40
        api.results_branch_exists = True
        api.source_api.add_tag("1.1.0", SHA)
        with self.assertRaisesRegex(ValueError, "results 分支已变化"):
            refresh_results(plugin_index(), api, MAIN_SHA)
        self.assertFalse(any(method in {"POST", "PUT"} for method, _, _ in api.calls))

    def test_invalid_main_sha_fails_before_api_calls(self):
        api = API()
        with self.assertRaisesRegex(ValueError, "main commit SHA"):
            refresh_results(plugin_index(), api, "not-a-sha")
        self.assertEqual(api.calls, [])

    def test_source_api_error_does_not_publish_partial_results(self):
        api = API()
        api.results = published()
        api.results_blob_sha = "c" * 40
        api.tag_api_error = True
        changed, issues = refresh_results(plugin_index(), api, MAIN_SHA)
        self.assertFalse(changed)
        self.assertTrue(any(issue.startswith("error: sample:") for issue in issues))
        self.assertFalse(any(method in {"POST", "PUT"} for method, _, _ in api.calls))

    def test_moving_main_prevents_results_publication(self):
        class MovingMainAPI(API):
            def request(self, method, path, data=None):
                if path == f"repos/{CENTRAL}/git/ref/heads/main":
                    self.calls.append((method, path, data))
                    return {"object": {"sha": "f" * 40}}
                return super().request(method, path, data)

        api = MovingMainAPI()
        with self.assertRaisesRegex(ValueError, "main 已变化"):
            refresh_results(plugin_index(), api, MAIN_SHA)
        self.assertFalse(any(method in {"POST", "PUT"} for method, _, _ in api.calls))

    def test_api_404_without_prior_snapshot_publishes_empty_stable_state(self):
        api = API(tag_version=None)
        changed, issues = refresh_results(plugin_index(), api, MAIN_SHA)
        self.assertTrue(changed)
        self.assertTrue(any(issue.startswith("warning: sample:") for issue in issues))
        self.assertEqual(api.results, {"schema_version": 2, "plugins": {}})

    def test_unsupported_plugin_does_not_block_valid_plugin_updates(self):
        class MixedAPI(API):
            def request(self, method, path, data=None):
                if path == "repos/owner/unsupported":
                    return {"full_name": "owner/unsupported", "private": False}
                if path == "repos/owner/unsupported/tags?per_page=100&page=1":
                    return [{"name": "release-2026", "commit": {"sha": SHA}}]
                return super().request(method, path, data)

        index = plugin_index()
        index["plugins"].append(
            {
                "id": "unsupported",
                "repository": "https://github.com/owner/unsupported",
                "version": "1.0.0",
            }
        )
        previous = {
            "schema_version": 2,
            "plugins": {
                "unsupported": {
                    "repository": "https://github.com/owner/unsupported",
                    "version": "1.0.0",
                    "tag": "v1.0.0",
                    "commit": OTHER_SHA,
                }
            },
        }
        result, issues = discover_releases(index, previous, MixedAPI())
        self.assertEqual(result["plugins"]["sample"], published()["plugins"]["sample"])
        self.assertEqual(
            result["plugins"]["unsupported"], previous["plugins"]["unsupported"]
        )
        self.assertTrue(
            any(issue.startswith("error: unsupported:") for issue in issues)
        )

    def test_api_error_for_one_plugin_does_not_freeze_other_plugins(self):
        class PartialAPI(API):
            def request(self, method, path, data=None):
                if path == "repos/owner/unsupported":
                    return {"full_name": "owner/unsupported", "private": False}
                if path == "repos/owner/unsupported/tags?per_page=100&page=1":
                    raise RuntimeError("HTTP 403 rate limit")
                return super().request(method, path, data)

        index = plugin_index()
        index["plugins"].append(
            {
                "id": "unsupported",
                "repository": "https://github.com/owner/unsupported",
                "version": "1.0.0",
            }
        )
        previous = {
            "schema_version": 2,
            "plugins": {
                "unsupported": {
                    "repository": "https://github.com/owner/unsupported",
                    "version": "1.0.0",
                    "tag": "v1.0.0",
                    "commit": OTHER_SHA,
                }
            },
        }
        result, issues = discover_releases(index, previous, PartialAPI())
        self.assertIn("sample", result["plugins"])
        self.assertEqual(
            result["plugins"]["unsupported"], previous["plugins"]["unsupported"]
        )
        self.assertTrue(
            any(issue.startswith("error: unsupported:") for issue in issues)
        )
        self.assertTrue(any("HTTP 403" in issue for issue in issues))

    def test_rate_limited_plugin_keeps_its_record_while_other_release_is_published(
        self,
    ):
        class PartialAPI(API):
            def request(self, method, path, data=None):
                if path == "repos/owner/unsupported":
                    return {"full_name": "owner/unsupported", "private": False}
                if path == "repos/owner/unsupported/tags?per_page=100&page=1":
                    raise RuntimeError("HTTP 403 rate limit")
                return super().request(method, path, data)

        index = plugin_index("1.1.0")
        index["plugins"].append(
            {
                "id": "unsupported",
                "repository": "https://github.com/owner/unsupported",
                "version": "1.0.0",
            }
        )
        previous = {
            "schema_version": 2,
            "plugins": {
                "sample": {
                    **published("1.1.0", OTHER_SHA)["plugins"]["sample"],
                },
                "unsupported": {
                    "repository": "https://github.com/owner/unsupported",
                    "version": "1.0.0",
                    "tag": "v1.0.0",
                    "commit": OTHER_SHA,
                },
            },
        }
        api = PartialAPI()
        api.results = previous
        api.results_blob_sha = "c" * 40
        api.results_branch_exists = True
        api.source_api.add_tag("1.1.0", OTHER_SHA)

        changed, issues = refresh_results(index, api, MAIN_SHA)
        self.assertTrue(changed)
        self.assertEqual(
            api.results["plugins"]["sample"], published()["plugins"]["sample"]
        )
        self.assertEqual(
            api.results["plugins"]["unsupported"],
            previous["plugins"]["unsupported"],
        )
        self.assertTrue(any("HTTP 403" in issue for issue in issues))

    def test_main_publishes_partial_scan_but_exits_with_failure(self):
        class PartialAPI(API):
            def request(self, method, path, data=None):
                if path == "repos/owner/unsupported":
                    return {"full_name": "owner/unsupported", "private": False}
                if path == "repos/owner/unsupported/tags?per_page=100&page=1":
                    raise RuntimeError("HTTP 403 rate limit")
                return super().request(method, path, data)

        index = plugin_index()
        index["plugins"].append(
            {
                "id": "unsupported",
                "repository": "https://github.com/owner/unsupported",
                "version": "1.0.0",
            }
        )
        api = PartialAPI()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "index.json").write_text(json.dumps(index), encoding="utf-8")
            with (
                patch("tools.discover_releases.ROOT", root),
                patch("tools.discover_releases.GitHub", return_value=api),
                patch.dict(
                    "os.environ",
                    {
                        "GITHUB_SHA": MAIN_SHA,
                        "GITHUB_PUBLIC_READ_TOKEN": "public-read-token",
                    },
                    clear=True,
                ),
            ):
                self.assertEqual(discover_main(), 1)
        self.assertEqual(api.results, published())

    def test_main_requires_public_read_token_before_api_calls(self):
        api = API()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "index.json").write_text(
                json.dumps(plugin_index()), encoding="utf-8"
            )
            with (
                patch("tools.discover_releases.ROOT", root),
                patch("tools.discover_releases.GitHub", return_value=api),
                patch.dict("os.environ", {"GITHUB_SHA": MAIN_SHA}, clear=True),
            ):
                self.assertEqual(discover_main(), 1)
        self.assertEqual(api.calls, [])

    def test_first_scan_with_only_errors_does_not_publish_an_empty_success(self):
        class InvalidTagAPI(API):
            def request(self, method, path, data=None):
                if path == "repos/owner/plugin/tags?per_page=100&page=1":
                    self.calls.append((method, path, data))
                    return [{"name": "v1.0.0", "commit": {"sha": "not-a-sha"}}]
                return super().request(method, path, data)

        api = InvalidTagAPI()
        changed, issues = refresh_results(plugin_index(), api, MAIN_SHA)
        self.assertFalse(changed)
        self.assertTrue(any(issue.startswith("error: sample:") for issue in issues))
        self.assertFalse(any(method in {"POST", "PUT"} for method, _, _ in api.calls))

    def test_first_scan_publishes_only_accepted_repositories_despite_errors(self):
        class PartialAPI(API):
            def request(self, method, path, data=None):
                if path == "repos/owner/unsupported":
                    return {"full_name": "owner/unsupported", "private": False}
                if path == "repos/owner/unsupported/tags?per_page=100&page=1":
                    raise RuntimeError("HTTP 403 rate limit")
                return super().request(method, path, data)

        index = plugin_index()
        index["plugins"].append(
            {
                "id": "unsupported",
                "repository": "https://github.com/owner/unsupported",
                "version": "1.0.0",
            }
        )
        api = PartialAPI()

        changed, issues = refresh_results(index, api, MAIN_SHA)

        self.assertTrue(changed)
        self.assertTrue(
            any(
                path.startswith("repos/owner/plugin/tags?")
                for _, path, _ in api.source_api.calls
            )
        )
        self.assertTrue(
            any(issue.startswith("error: unsupported:") for issue in issues)
        )
        self.assertEqual(api.results, published())
        self.assertEqual(
            [method for method, _, _ in api.calls if method in {"POST", "PUT"}],
            ["POST", "PUT"],
        )


if __name__ == "__main__":
    unittest.main()
