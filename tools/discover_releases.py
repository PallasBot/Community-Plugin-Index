"""发现已收录仓库中经 GitHub 检查的正式版本 tag，并发布只读快照。"""

from __future__ import annotations

import ast
import base64
import json
import os
import re
import sys
import tomllib
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, unquote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

CENTRAL = "PallasBot/community-plugin-index"
API_URL = "https://api.github.com"
RESULT_BRANCH = "results"
RESULT_PATH = "latest-releases.json"
ROOT = Path(__file__).resolve().parents[1]
SHA_RE = re.compile(r"[0-9a-f]{40}\Z")
PLUGIN_ID_RE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
SEMVER_RE = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\Z")
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
MAX_ERROR_BODY_BYTES = 4096
MAX_SOURCE_FILE_BYTES = 512 * 1024
MAX_STATIC_BYTES = 4 * 1024 * 1024
MAX_INIT_FILES = 200
MAX_TAG_PAGES = 100


def http_error_detail(exc: HTTPError) -> str:
    details: list[str] = []
    for header, label in (
        ("X-RateLimit-Remaining", "remaining"),
        ("X-RateLimit-Reset", "reset"),
        ("Retry-After", "retry-after"),
        ("X-Accepted-GitHub-Permissions", "accepted-permissions"),
        ("X-OAuth-Scopes", "oauth-scopes"),
    ):
        value = (exc.headers.get(header) or "").strip()
        if value:
            details.append(f"{label}={value}")
    try:
        raw = exc.read(MAX_ERROR_BODY_BYTES)
    except OSError:
        raw = b""
    if raw:
        try:
            payload = json.loads(raw)
        except (UnicodeDecodeError, ValueError):
            message = raw.decode(errors="replace")
        else:
            message = payload.get("message", "") if isinstance(payload, dict) else ""
        message = " ".join(str(message).split())[:300]
        if message:
            details.append(f"message={message}")
    return f"; {'; '.join(details)}" if details else ""


class NotFound(RuntimeError):
    """GitHub API returned HTTP 404."""


class FixedGitHubRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        target = urlsplit(new_url)
        if target.scheme != "https" or target.netloc.casefold() != "api.github.com":
            raise RuntimeError("GitHub API redirect left the fixed API host")
        return super().redirect_request(
            request, response, code, message, headers, new_url
        )


class GitHub:
    def __init__(
        self,
        token: str | None = None,
        api_url: str = API_URL,
        public_token: str | None = None,
    ):
        if api_url.rstrip("/") != API_URL:
            raise ValueError(
                "GitHub API must use the fixed host https://api.github.com"
            )
        self.token = token
        self.api_url = API_URL
        self.public_token = public_token
        self.open = build_opener(FixedGitHubRedirectHandler()).open

    def request(self, method: str, path: str, data: object | None = None) -> object:
        parsed_path = urlsplit(path)
        path_parts = unquote(parsed_path.path).split("/")
        if (
            parsed_path.scheme
            or parsed_path.netloc
            or parsed_path.fragment
            or "\\" in path
            or not parsed_path.path.startswith("repos/")
            or any(part in {"", ".", ".."} for part in path_parts)
            or "\x00" in parsed_path.path
        ):
            raise ValueError("GitHub API path is invalid")
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "Pallas-community-plugin-index",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token and path.startswith(f"repos/{CENTRAL}/"):
            headers["Authorization"] = f"Bearer {self.token}"
        elif self.public_token and path.startswith("repos/"):
            headers["Authorization"] = f"Bearer {self.public_token}"
        body = None
        if data is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(data).encode()
        request = Request(
            f"{self.api_url}/{path}", data=body, headers=headers, method=method
        )
        try:
            with self.open(request, timeout=30) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except HTTPError as exc:
            if exc.code == 404:
                raise NotFound(path) from exc
            raise RuntimeError(
                f"GitHub API request failed (HTTP {exc.code}){http_error_detail(exc)}"
            ) from exc
        if len(raw) > MAX_RESPONSE_BYTES:
            raise RuntimeError("GitHub API response exceeds the size limit")
        return json.loads(raw) if raw else None


def semver(value: object) -> tuple[int, int, int]:
    if not isinstance(value, str) or len(value) > 254 or not SEMVER_RE.fullmatch(value):
        raise ValueError("版本不是严格的正式 X.Y.Z")
    return tuple(map(int, value.split(".")))  # type: ignore[return-value]


def github_repo(repository: object) -> str:
    if not isinstance(repository, str):
        raise TypeError("repository 无效")
    parsed = urlsplit(repository)
    match = re.fullmatch(r"/([A-Za-z0-9-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?", parsed.path)
    if (
        parsed.scheme != "https"
        or parsed.netloc.casefold() != "github.com"
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or not match
        or match.group(1).startswith("-")
        or match.group(1).endswith("-")
        or match.group(2) in {".", ".."}
    ):
        raise ValueError("repository 必须是规范的 https://github.com/owner/repo URL")
    return f"{match.group(1)}/{match.group(2)}"


def decode_content(value: object) -> str:
    if not isinstance(value, dict) or value.get("encoding") != "base64":
        raise ValueError("GitHub contents 响应不是 base64 文件")
    content = value.get("content")
    if not isinstance(content, str):
        raise TypeError("GitHub contents 响应缺少文件内容")
    try:
        encoded = "".join(content.split())
        return base64.b64decode(encoded, validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError("GitHub contents 文件编码无效") from exc


def validate_snapshot(value: object) -> dict:
    if (
        not isinstance(value, dict)
        or set(value) != {"schema_version", "plugins"}
        or type(value.get("schema_version")) is not int
        or value["schema_version"] not in {1, 2}
        or not isinstance(value.get("plugins"), dict)
    ):
        raise ValueError("已发布版本快照结构无效")
    for plugin_id, release in value["plugins"].items():
        if not isinstance(plugin_id, str) or not PLUGIN_ID_RE.fullmatch(plugin_id):
            raise ValueError("已发布版本快照包含非法 plugin id")
        expected_keys = {"version", "tag", "commit"}
        if value["schema_version"] == 2:
            expected_keys.add("repository")
        if not isinstance(release, dict) or set(release) != expected_keys:
            raise ValueError("已发布版本快照包含无效 Release 条目")
        if value["schema_version"] == 2:
            repository = release.get("repository")
            repo = github_repo(repository)
            if repository != f"https://github.com/{repo}":
                raise ValueError("快照 repository 必须是 canonical GitHub URL")
        semver(release.get("version"))
        if release.get("tag") != f"v{release['version']}":
            raise ValueError("已发布版本快照 tag 与 version 不匹配")
        if not isinstance(release.get("commit"), str) or not SHA_RE.fullmatch(
            release["commit"]
        ):
            raise ValueError("已发布版本快照缺少完整 commit SHA")
    return value


def resolve_accepted_tag(api: GitHub, repo: str, tag: str) -> tuple[str, str]:
    if not tag.startswith("v"):
        raise ValueError("Git tag 必须使用 vX.Y.Z")
    semver(tag[1:])
    ref = api.request("GET", f"repos/{repo}/git/ref/tags/{tag}")
    if not isinstance(ref, dict) or ref.get("ref") != f"refs/tags/{tag}":
        raise ValueError("Git tag ref 不匹配")
    obj = ref.get("object")
    if (
        not isinstance(obj, dict)
        or obj.get("type") != "tag"
        or not isinstance(obj.get("sha"), str)
        or not SHA_RE.fullmatch(obj["sha"])
    ):
        raise ValueError("Git tag 必须是 annotated tag")
    tag_object_sha = obj["sha"]
    annotated = api.request("GET", f"repos/{repo}/git/tags/{tag_object_sha}")
    if not isinstance(annotated, dict) or annotated.get("tag") != tag:
        raise ValueError("annotated tag 名称不匹配")
    verification = annotated.get("verification")
    reason = verification.get("reason") if isinstance(verification, dict) else None
    reason_label = (
        reason
        if isinstance(reason, str) and re.fullmatch(r"[a-z_]{1,64}", reason)
        else "missing"
    )
    verified = verification.get("verified") if isinstance(verification, dict) else None
    if not (
        (verified is True and reason == "valid")
        or (verified is False and reason == "unsigned")
    ):
        raise ValueError(
            f"tag signature is not verified by GitHub (reason: {reason_label})"
        )
    if reason == "valid":
        if (
            not isinstance(verification.get("signature"), str)
            or not verification["signature"]
            or not isinstance(verification.get("payload"), str)
            or not verification["payload"]
        ):
            raise ValueError(
                "GitHub tag verification response lacks signature or payload"
            )
    elif verification.get("signature") not in (None, ""):
        raise ValueError("GitHub classified a signed tag as unsigned")
    obj = annotated.get("object")
    if (
        not isinstance(obj, dict)
        or obj.get("type") != "commit"
        or not isinstance(obj.get("sha"), str)
        or not SHA_RE.fullmatch(obj["sha"])
    ):
        raise ValueError("annotated tag must point directly to a commit")
    commit_sha = obj["sha"]
    commit = api.request("GET", f"repos/{repo}/git/commits/{commit_sha}")
    tree = commit.get("tree") if isinstance(commit, dict) else None
    if (
        not isinstance(commit, dict)
        or commit.get("sha") != commit_sha
        or not isinstance(tree, dict)
        or not isinstance(tree.get("sha"), str)
        or not SHA_RE.fullmatch(tree["sha"])
    ):
        raise ValueError("tag 最终对象不是有效 commit/tree")
    return commit_sha, tree["sha"]


def resolve_tag_commit(api: GitHub, repo: str, tag: str) -> str:
    """兼容调用方，返回通过 GitHub tag verification policy 的 commit。"""
    return resolve_accepted_tag(api, repo, tag)[0]


def index_plugins(index: object) -> list[dict]:
    if not isinstance(index, dict) or not isinstance(index.get("plugins"), list):
        raise TypeError("index.json 缺少 plugins 数组")
    result = []
    seen = set()
    for plugin in index["plugins"]:
        if not isinstance(plugin, dict):
            raise TypeError("index.json 插件条目必须是对象")
        plugin_id = plugin.get("id")
        if not isinstance(plugin_id, str) or not PLUGIN_ID_RE.fullmatch(plugin_id):
            raise ValueError("index.json 包含非法 plugin id")
        if plugin_id in seen:
            raise ValueError(f"index.json 包含重复 plugin id：{plugin_id}")
        seen.add(plugin_id)
        if plugin.get("version") is not None:
            semver(plugin["version"])
        result.append(plugin)
    return result


def verify_public_repo(api: GitHub, repo: str) -> str:
    metadata = api.request("GET", f"repos/{repo}")
    if not isinstance(metadata, dict) or metadata.get("private") is not False:
        raise ValueError(f"{repo} 不是可验证的公开 GitHub 仓库")
    full_name = metadata.get("full_name")
    if not isinstance(full_name, str):
        raise TypeError("GitHub 仓库元数据缺少 full_name")
    canonical = f"https://github.com/{full_name}"
    if github_repo(canonical).casefold() != full_name.casefold():
        raise ValueError("GitHub 仓库元数据 full_name 无效")
    return canonical


def list_version_tags(api: GitHub, repo: str) -> dict[str, str]:
    tags = {}
    for page in range(1, MAX_TAG_PAGES + 1):
        response = api.request("GET", f"repos/{repo}/tags?per_page=100&page={page}")
        if not isinstance(response, list) or len(response) > 100:
            raise ValueError("GitHub tags 响应结构无效")
        for item in response:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("name"), str)
                or not item["name"]
                or len(item["name"]) > 255
                or not isinstance(item.get("commit"), dict)
            ):
                raise ValueError("GitHub tags 响应包含无效条目")
            name = item["name"]
            commit = item["commit"].get("sha")
            if not isinstance(commit, str) or not SHA_RE.fullmatch(commit):
                raise ValueError("GitHub tags 响应缺少完整 commit SHA")
            if name in tags:
                raise ValueError("GitHub tags 分页包含重复 tag")
            if name.startswith("v"):
                try:
                    semver(name[1:])
                except ValueError:
                    continue
                tags[name] = commit
        if len(response) < 100:
            return tags
    raise ValueError("GitHub tags 分页超过安全上限")


def metadata_files(
    api: GitHub, repo: str, commit: str, tree_sha: str
) -> dict[str, str]:
    tree = api.request("GET", f"repos/{repo}/git/trees/{tree_sha}?recursive=1")
    if (
        not isinstance(tree, dict)
        or tree.get("sha") != tree_sha
        or tree.get("truncated") is not False
        or not isinstance(tree.get("tree"), list)
    ):
        raise ValueError("固定 commit 的 Git tree 不完整或无效")
    candidates = {}
    init_count = 0
    for entry in tree["tree"]:
        if not isinstance(entry, dict):
            raise TypeError("Git tree entry 不是对象")
        if not isinstance(entry.get("path"), str):
            raise TypeError("Git tree path 不是字符串")
        path = entry["path"]
        is_init = path == "__init__.py" or path.endswith("/__init__.py")
        if (
            path
            not in {
                "community-index.entry.json",
                "pyproject.toml",
                "CHANGELOG.md",
            }
            and not is_init
        ):
            continue
        if (
            not path
            or len(path) > 1024
            or path.startswith("/")
            or "\\" in path
            or any(part in {"", ".", ".."} for part in path.split("/"))
        ):
            raise ValueError("版本元数据包含不安全路径")
        if path in candidates:
            raise ValueError("Git tree 包含重复元数据路径")
        if entry.get("type") != "blob" or entry.get("mode") not in {
            "100644",
            "100755",
        }:
            raise ValueError(f"版本元数据不是普通文件：{path}")
        size = entry.get("size")
        if type(size) is not int or not 0 <= size <= MAX_SOURCE_FILE_BYTES:
            raise ValueError(f"版本元数据文件超出大小限制：{path}")
        sha = entry.get("sha")
        if not isinstance(sha, str) or not SHA_RE.fullmatch(sha):
            raise ValueError(f"Git tree 元数据 blob SHA 无效：{path}")
        candidates[path] = (sha, size)
        init_count += is_init
    if init_count > MAX_INIT_FILES:
        raise ValueError("Python 插件元数据文件超过安全上限")
    if "CHANGELOG.md" not in candidates:
        raise ValueError("tag commit 缺少根目录 CHANGELOG.md")

    result = {}
    total_size = 0
    for path, (expected_sha, expected_size) in candidates.items():
        encoded_path = quote(path, safe="/")
        response = api.request(
            "GET",
            f"repos/{repo}/contents/{encoded_path}?ref={commit}",
        )
        if not isinstance(response, dict) or response.get("sha") != expected_sha:
            raise ValueError(f"版本元数据不属于固定 commit：{path}")
        source = decode_content(response)
        actual_size = len(source.encode("utf-8"))
        if response.get("size") != expected_size or actual_size != expected_size:
            raise ValueError(f"版本元数据大小与 Git tree 不一致：{path}")
        total_size += actual_size
        if total_size > MAX_STATIC_BYTES:
            raise ValueError("版本元数据总大小超过安全上限")
        result[path] = source
    return result


def plugin_metadata_versions(source: str, path: str) -> list[str]:
    if "PluginMetadata" not in source and "__plugin_meta__" not in source:
        return []
    try:
        module = ast.parse(source, filename=path)
    except SyntaxError as exc:
        raise ValueError(f"无法静态解析插件元数据：{path}") from exc
    metadata_names = {"PluginMetadata"}
    for node in ast.walk(module):
        if not isinstance(node, ast.ImportFrom):
            continue
        metadata_names.update(
            alias.asname or alias.name
            for alias in node.names
            if alias.name == "PluginMetadata"
        )

    def is_metadata_call(node: ast.AST) -> bool:
        if not isinstance(node, ast.Call):
            return False
        function = node.func
        return (isinstance(function, ast.Name) and function.id in metadata_names) or (
            isinstance(function, ast.Attribute) and function.attr == "PluginMetadata"
        )

    def rooted_in_plugin_meta(node: ast.AST) -> bool:
        while isinstance(node, (ast.Attribute, ast.Subscript)):
            node = node.value
        return isinstance(node, ast.Name) and node.id == "__plugin_meta__"

    initial_bindings = []
    for node in ast.walk(module):
        if isinstance(node, ast.Assign) and is_metadata_call(node.value):
            initial_bindings.extend(
                target
                for target in node.targets
                if isinstance(target, ast.Name) and target.id == "__plugin_meta__"
            )
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "__plugin_meta__"
            and is_metadata_call(node.value)
        ):
            initial_bindings.append(node.target)
    if len(initial_bindings) > 1:
        raise ValueError(f"PluginMetadata 存在无法静态确认的重复绑定/修改：{path}")
    initial_binding = id(initial_bindings[0]) if initial_bindings else None
    mutating_methods = {
        "__delitem__",
        "__ior__",
        "__setitem__",
        "clear",
        "pop",
        "popitem",
        "setdefault",
        "update",
    }
    for node in ast.walk(module):
        if isinstance(node, ast.Name) and node.id == "__plugin_meta__":
            if (
                isinstance(node.ctx, (ast.Store, ast.Del))
                and id(node) != initial_binding
            ):
                raise ValueError(f"PluginMetadata 存在无法静态确认的后续修改：{path}")
        elif (
            isinstance(node, (ast.Attribute, ast.Subscript))
            and isinstance(node.ctx, (ast.Store, ast.Del))
            and rooted_in_plugin_meta(node)
        ):
            raise ValueError(f"PluginMetadata 存在无法静态确认的后续修改：{path}")
        elif isinstance(node, ast.Call):
            function = node.func
            direct_mutation = isinstance(function, ast.Name) and function.id in {
                "delattr",
                "setattr",
            }
            object_mutation = (
                isinstance(function, ast.Attribute)
                and function.attr in {"__delattr__", "__setattr__"}
                and (
                    rooted_in_plugin_meta(function.value)
                    or (node.args and rooted_in_plugin_meta(node.args[0]))
                )
            )
            method_mutation = (
                isinstance(function, ast.Attribute)
                and function.attr in mutating_methods
                and rooted_in_plugin_meta(function.value)
            )
            builtin_mutation = (
                direct_mutation and node.args and rooted_in_plugin_meta(node.args[0])
            )
            if object_mutation or method_mutation or builtin_mutation:
                raise ValueError(f"PluginMetadata 存在无法静态确认的后续修改：{path}")

    versions = []
    for node in ast.walk(module):
        if not is_metadata_call(node):
            continue
        extra = next((kw.value for kw in node.keywords if kw.arg == "extra"), None)
        if extra is None:
            continue
        if not isinstance(extra, ast.Dict):
            raise TypeError(f"PluginMetadata.extra 不是静态字典：{path}")
        found = []
        for key, value in zip(extra.keys, extra.values):
            if key is None:
                raise ValueError(f"PluginMetadata.extra 含动态展开：{path}")
            if isinstance(key, ast.Constant) and key.value == "version":
                if not isinstance(value, ast.Constant) or not isinstance(
                    value.value, str
                ):
                    raise ValueError(
                        f"PluginMetadata.extra.version 不是静态字符串：{path}"
                    )
                found.append(value.value)
        if len(found) > 1:
            raise ValueError(f"PluginMetadata.extra.version 重复声明：{path}")
        versions.extend(found)
    return versions


def verify_static_version(metadata: dict[str, str], version: str) -> None:
    declarations = []
    entry = metadata.get("community-index.entry.json")
    if entry is not None:
        document = json.loads(entry)
        if not isinstance(document, dict):
            raise ValueError("community-index.entry.json 结构无效")
        declarations.append(("community-index.entry.json", document.get("version")))
    pyproject = metadata.get("pyproject.toml")
    if pyproject is not None:
        document = tomllib.loads(pyproject)
        project = document.get("project")
        if not isinstance(project, dict) or not isinstance(project.get("version"), str):
            raise ValueError("pyproject.toml 的 [project].version 不是静态字符串")
        if "version" in project.get("dynamic", []):
            raise ValueError("pyproject.toml 的 version 被声明为 dynamic")
        declarations.append(("pyproject.toml", project["version"]))
    for path, source in metadata.items():
        if path == "__init__.py" or path.endswith("/__init__.py"):
            declarations.extend(
                (f"{path}: PluginMetadata.extra.version", value)
                for value in plugin_metadata_versions(source, path)
            )
    if not declarations:
        raise ValueError("未找到可静态核对的版本声明")
    for source, value in declarations:
        semver(value)
        if value != version:
            details = ", ".join(f"{name}={declared}" for name, declared in declarations)
            raise ValueError(
                f"version metadata conflict with tag v{version}: {details}"
            )


def verify_changelog(metadata: dict[str, str], version: str) -> None:
    pattern = re.compile(
        r"^[ \t]{0,3}#{1,6}[ \t]+(?:\[[ \t]*v?"
        + re.escape(version)
        + r"[ \t]*\]|v?"
        + re.escape(version)
        + r")(?=$|[ \t]|[-(:])",
        re.MULTILINE,
    )
    if not pattern.search(metadata["CHANGELOG.md"]):
        raise ValueError("CHANGELOG has no matching version heading")


def resolve_listed_tag(
    api: GitHub,
    repo: str,
    tags: dict[str, str],
    resolved: dict[str, tuple[str, str]],
    tag: str,
) -> tuple[str, str]:
    if tag not in resolved:
        commit, tree_sha = resolve_accepted_tag(api, repo, tag)
        if tags.get(tag) != commit:
            raise ValueError("tag moved during discovery")
        resolved[tag] = (commit, tree_sha)
    return resolved[tag]


def discover_tag_release(
    api: GitHub,
    repo: str,
    canonical_repository: str,
    index_version: str | None,
    previous_release: dict | None,
    tags: dict[str, str],
) -> dict | None:
    resolved = {}
    if previous_release is not None:
        previous_tag = previous_release["tag"]
        if previous_tag not in tags:
            raise ValueError("previously published tag is missing or moved")
        previous_commit, _ = resolve_listed_tag(api, repo, tags, resolved, previous_tag)
        if previous_commit != previous_release["commit"]:
            raise ValueError("previously published tag was moved")
    if not tags:
        return None

    tag = max(tags, key=lambda item: semver(item[1:]))
    version = tag[1:]
    version_order = semver(version)
    if index_version is not None and version_order < semver(index_version):
        raise ValueError("tag version is below the index.json baseline")
    if previous_release is not None and version_order < semver(
        previous_release["version"]
    ):
        raise ValueError("tag version is below the published snapshot")

    commit, tree_sha = resolve_listed_tag(api, repo, tags, resolved, tag)
    metadata = metadata_files(api, repo, commit, tree_sha)
    verify_static_version(metadata, version)
    verify_changelog(metadata, version)
    return {
        "repository": canonical_repository,
        "version": version,
        "tag": tag,
        "commit": commit,
    }


def api_failure(exc: Exception) -> str:
    if isinstance(exc, NotFound):
        return "HTTP 404"
    message = str(exc)
    return (
        message if re.search(r"\bHTTP [1-5][0-9]{2}\b", message) else type(exc).__name__
    )


def discover_releases(
    index: object, previous: object | None, api: GitHub
) -> tuple[dict, list[str]]:
    old = (
        validate_snapshot(previous)
        if previous is not None
        else {
            "schema_version": 2,
            "plugins": {},
        }
    )
    old_plugins = old["plugins"]
    current = {}
    issues = []
    for plugin in index_plugins(index):
        plugin_id = plugin["id"]
        try:
            repo = github_repo(plugin.get("repository"))
            indexed_repository = f"https://github.com/{repo}"
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            issues.append(
                f"error: {plugin_id}: indexed repository URL is unsupported "
                f"({type(exc).__name__}); previous record not inherited"
            )
            continue

        previous_release = old_plugins.get(plugin_id)
        if previous_release is not None and "repository" not in previous_release:
            issues.append(
                f"warning: {plugin_id}: legacy record is unverified and will be re-fetched"
            )
            previous_release = None
        elif (
            previous_release is not None
            and previous_release["repository"].casefold()
            != indexed_repository.casefold()
        ):
            issues.append(
                f"warning: {plugin_id}: repository identity changed; "
                "previous record not inherited"
            )
            previous_release = None
        retained_message = (
            "previous release record retained"
            if previous_release is not None
            else "no release record published"
        )

        # ponytail: 暂停该插件版本发现；静态版本声明修复后移除此分支。
        if plugin_id == "song_challenge":
            if previous_release is not None:
                current[plugin_id] = previous_release
            issues.append(f"warning: {plugin_id}: discovery temporarily skipped; {retained_message}")
            continue

        try:
            canonical_repository = verify_public_repo(api, repo)
        except NotFound:
            if previous_release is not None:
                current[plugin_id] = previous_release
            issues.append(
                f"error: {plugin_id}: source repository not found or inaccessible "
                f"(HTTP 404); {retained_message}"
            )
            continue
        except (OSError, RuntimeError) as exc:
            if previous_release is not None:
                current[plugin_id] = previous_release
            issues.append(
                f"error: {plugin_id}: public repository API failed "
                f"({api_failure(exc)}); {retained_message}"
            )
            continue
        except (TypeError, ValueError) as exc:
            if previous_release is not None:
                current[plugin_id] = previous_release
            issues.append(
                f"error: {plugin_id}: repository metadata is invalid "
                f"({exc}); {retained_message}"
            )
            continue
        if canonical_repository.casefold() != indexed_repository.casefold():
            issues.append(
                f"error: {plugin_id}: canonical repository changed from the indexed URL; "
                "old record discarded, update index.json after review"
            )
            continue
        if previous_release is not None:
            current[plugin_id] = previous_release

        try:
            tags = list_version_tags(api, repo)
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            detail = (
                str(exc)
                if isinstance(exc, (TypeError, ValueError))
                else api_failure(exc)
            )
            issues.append(
                f"error: {plugin_id}: GitHub tag API failed "
                f"({detail}); {retained_message}"
            )
            continue
        try:
            release = discover_tag_release(
                api,
                repo,
                canonical_repository,
                plugin.get("version"),
                previous_release,
                tags,
            )
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            detail = (
                str(exc)
                if isinstance(exc, (TypeError, ValueError))
                else api_failure(exc)
            )
            issues.append(
                f"error: {plugin_id}: tag or static metadata could not be verified "
                f"({detail}); {retained_message}"
            )
            continue
        if release is None:
            issues.append(
                f"warning: {plugin_id}: no formal vX.Y.Z tag; {retained_message}"
            )
        else:
            current[plugin_id] = release
    return {"schema_version": 2, "plugins": dict(sorted(current.items()))}, issues


def load_published(api: GitHub) -> tuple[dict | None, str | None]:
    try:
        response = api.request(
            "GET",
            f"repos/{CENTRAL}/contents/{RESULT_PATH}?ref={RESULT_BRANCH}",
        )
    except NotFound:
        return None, None
    if not isinstance(response, dict):
        raise TypeError("GitHub contents 响应无效")
    blob_sha = response.get("sha")
    if not isinstance(blob_sha, str) or not SHA_RE.fullmatch(blob_sha):
        raise ValueError("已发布版本快照缺少有效 blob SHA")
    snapshot = validate_snapshot(json.loads(decode_content(response)))
    return snapshot, blob_sha


def require_main(api: GitHub, expected_main_sha: str) -> str:
    main_ref = api.request("GET", f"repos/{CENTRAL}/git/ref/heads/main")
    current = (
        main_ref.get("object", {}).get("sha") if isinstance(main_ref, dict) else None
    )
    if current != expected_main_sha:
        raise ValueError("中央 main 已变化，停止发布并请重新运行")
    return current


def publish_results(
    api: GitHub,
    snapshot: dict,
    expected_blob_sha: str | None,
    expected_main_sha: str,
) -> None:
    _, current_blob_sha = load_published(api)
    if current_blob_sha != expected_blob_sha:
        raise ValueError("results 分支已变化，停止覆盖并请重新运行")
    try:
        api.request("GET", f"repos/{CENTRAL}/git/ref/heads/{RESULT_BRANCH}")
    except NotFound:
        if expected_blob_sha is not None:
            raise ValueError("已发布快照存在，但 results 分支缺失")
        main_sha = require_main(api, expected_main_sha)
        api.request(
            "POST",
            f"repos/{CENTRAL}/git/refs",
            {"ref": f"refs/heads/{RESULT_BRANCH}", "sha": main_sha},
        )
    else:
        require_main(api, expected_main_sha)
    content = json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    payload = {
        "message": "chore: publish plugin tag snapshot",
        "content": base64.b64encode(content.encode()).decode(),
        "branch": RESULT_BRANCH,
    }
    if expected_blob_sha is not None:
        payload["sha"] = expected_blob_sha
    require_main(api, expected_main_sha)
    api.request(
        "PUT",
        f"repos/{CENTRAL}/contents/{RESULT_PATH}",
        payload,
    )


def refresh_results(
    index: object, api: GitHub, expected_main_sha: str
) -> tuple[bool, list[str]]:
    if not SHA_RE.fullmatch(expected_main_sha):
        raise ValueError("缺少固定的 main commit SHA")
    previous, blob_sha = load_published(api)
    candidate, issues = discover_releases(index, previous, api)
    if (
        previous is None
        and not candidate["plugins"]
        and any(issue.startswith("error:") for issue in issues)
    ):
        return False, issues
    if previous is not None and candidate == previous:
        return False, issues
    publish_results(api, candidate, blob_sha, expected_main_sha)
    return True, issues


def main() -> int:
    try:
        with (ROOT / "index.json").open(encoding="utf-8") as source:
            index = json.load(source)
        public_token = os.environ.get("GITHUB_PUBLIC_READ_TOKEN")
        if not public_token:
            raise RuntimeError(
                "缺少 GITHUB_PUBLIC_READ_TOKEN；tag 分页扫描需要认证的公开仓库读取额度"
            )
        api = GitHub(
            token=os.environ.get("GITHUB_TOKEN"),
            public_token=public_token,
        )
        changed, issues = refresh_results(index, api, os.environ.get("GITHUB_SHA", ""))
        for issue in issues:
            print(issue)
        error_count = sum(issue.startswith("error:") for issue in issues)
        warning_count = len(issues) - error_count
        outcome = "版本快照已更新" if changed else "版本快照无变化"
        print(f"{outcome}；仓库异常 {error_count} 项，暂无正式 tag {warning_count} 项")
        return 1 if error_count else 0
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        print(f"discover_releases: 版本发现失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
