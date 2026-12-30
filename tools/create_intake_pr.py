"""Create a draft index PR from a manually approved intake Issue."""

from __future__ import annotations

import base64
import json
import os
import re
import sys
from datetime import UTC, datetime
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from tools.process_intake_issue import (
    AUTHOR_RE,
    CENTRAL,
    PLUGIN_ID_RE,
    parse_intake_body,
    valid_repository,
)

MAIN_BRANCH = "main"
SHA_RE = re.compile(r"[0-9a-f]{40}\Z")
ISSUE_NUMBER_RE = re.compile(r"[1-9][0-9]{0,8}\Z")
PR_URL_RE = re.compile(
    rf"https://github\.com/(?ai:{re.escape(CENTRAL)})/pull/[1-9][0-9]*\Z"
)


class NotFound(RuntimeError):
    """GitHub API returned HTTP 404."""


class GitHub:
    def __init__(self, token: str, api_url: str = "https://api.github.com"):
        self.token = token
        self.api_url = api_url.rstrip("/")

    def request(self, method: str, path: str, data: object | None = None) -> object:
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self.token}",
            "User-Agent": "Pallas-community-plugin-intake",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        body = None
        if data is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(data).encode()
        request = Request(
            f"{self.api_url}/{path}", data=body, headers=headers, method=method
        )
        try:
            with urlopen(request, timeout=30) as response:
                raw = response.read()
        except HTTPError as exc:
            if exc.code == 404:
                raise NotFound(path) from exc
            raise RuntimeError(f"GitHub API request failed (HTTP {exc.code})") from exc
        return json.loads(raw) if raw else None


def parse_issue_number(value: object) -> int:
    if type(value) is int:
        value = str(value)
    if not isinstance(value, str) or not ISSUE_NUMBER_RE.fullmatch(value):
        raise ValueError("Issue number 必须是正整数")
    return int(value)


def validate_runtime_context(context: object) -> None:
    if not isinstance(context, dict):
        raise TypeError("workflow context 无效")
    repository = context.get("repository")
    if not isinstance(repository, str) or repository.casefold() != CENTRAL.casefold():
        raise ValueError("只允许在官方索引仓运行")
    if context.get("ref") != "refs/heads/main":
        raise ValueError("只允许从默认分支 main 运行")
    if context.get("event_name") != "workflow_dispatch":
        raise ValueError("收录候选 PR 只能由 workflow_dispatch 触发")
    actor = context.get("actor")
    if not isinstance(actor, str) or not AUTHOR_RE.fullmatch(actor):
        raise ValueError("缺少有效的 GitHub 操作者身份")
    if not isinstance(context.get("token"), str) or not context["token"].strip():
        raise ValueError("缺少 GitHub Actions token")
    if not isinstance(context.get("sha"), str) or not SHA_RE.fullmatch(context["sha"]):
        raise ValueError("缺少固定的 main commit SHA")
    api_url = context.get("api_url", "https://api.github.com")
    if not isinstance(api_url, str) or api_url.rstrip("/") != "https://api.github.com":
        raise ValueError("GitHub API URL 必须是官方 api.github.com")


def build_candidate(index: object, issue: object, issue_number: int) -> dict:
    issue_number = parse_issue_number(issue_number)
    if (
        not isinstance(issue, dict)
        or type(issue.get("number")) is not int
        or issue.get("number") != issue_number
    ):
        raise ValueError("Issue number 与请求不匹配")
    if issue.get("state") != "open" or "pull_request" in issue:
        raise ValueError("Issue 必须保持开启，且不能是 Pull Request")
    if not isinstance(issue.get("updated_at"), str):
        raise TypeError("Issue 缺少可校验的 updated_at")
    values, errors = parse_intake_body(issue.get("body"))
    if values is None or errors:
        raise ValueError("Issue 表单未通过静态校验")

    if (
        not isinstance(index, dict)
        or type(index.get("version")) is not int
        or index.get("version") != 1
        or not isinstance(index.get("plugins"), list)
    ):
        raise ValueError("index.json 结构无效")
    repository = values["GitHub 仓库 URL"]
    if not valid_repository(repository):
        raise ValueError("仓库 URL 无效")
    if not AUTHOR_RE.fullmatch(values["作者 / 组织"]):
        raise ValueError("作者 / 组织必须是 GitHub 用户名或组织名")

    repo_url = repository.removesuffix(".git") + ".git"
    repo_key = repo_url.casefold().removesuffix(".git")
    plugin_id = values["插件 ID"]
    for plugin in index["plugins"]:
        if not isinstance(plugin, dict):
            raise TypeError("index.json 插件条目无效")
        existing_id = plugin.get("id")
        existing_repo = plugin.get("repository")
        if not isinstance(existing_id, str) or not PLUGIN_ID_RE.fullmatch(existing_id):
            raise ValueError("index.json 包含非法 plugin id")
        if existing_id == plugin_id:
            raise ValueError(f"plugin id [{plugin_id}] 已收录")
        if (
            isinstance(existing_repo, str)
            and existing_repo.casefold().removesuffix(".git") == repo_key
        ):
            raise ValueError("该 GitHub 仓库已收录")

    candidate = dict(index)
    candidate["updated_at"] = datetime.now(UTC).date().isoformat()
    candidate["plugins"] = [
        *index["plugins"],
        {
            "id": plugin_id,
            "name": values["插件名称"],
            "description": values["一句话说明"],
            "repository": repo_url,
            "ref": values["默认分支"],
            "version": values["当前插件版本"],
            "author": values["作者 / 组织"],
            "min_pallas_version": values["最低 Pallas-Bot 版本"],
        },
    ]
    return candidate


def decode_index_source(response: object) -> str:
    if not isinstance(response, dict) or response.get("encoding") != "base64":
        raise ValueError("GitHub index.json 响应无效")
    content = response.get("content")
    if not isinstance(content, str):
        raise TypeError("GitHub index.json 缺少内容")
    try:
        return base64.b64decode("".join(content.split()), validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError("GitHub index.json 内容无效") from exc


def decode_index(response: object) -> dict:
    try:
        index = json.loads(decode_index_source(response))
    except json.JSONDecodeError as exc:
        raise ValueError("GitHub index.json 内容无效") from exc
    if not isinstance(index, dict):
        raise TypeError("GitHub index.json 根对象无效")
    return index


def require_main(api: GitHub, expected_sha: str) -> None:
    if not isinstance(expected_sha, str) or not SHA_RE.fullmatch(expected_sha):
        raise ValueError("缺少固定的 main commit SHA")
    response = api.request("GET", f"repos/{CENTRAL}/git/ref/heads/{MAIN_BRANCH}")
    actual_sha = (
        response.get("object", {}).get("sha") if isinstance(response, dict) else None
    )
    if actual_sha != expected_sha:
        raise ValueError("main 已变化，请重新触发并审批收录候选")


def get_issue(api: GitHub, number: int) -> dict:
    response = api.request("GET", f"repos/{CENTRAL}/issues/{number}")
    if not isinstance(response, dict):
        raise TypeError("GitHub Issue 响应无效")
    if response.get("number") != number:
        raise ValueError("GitHub Issue number 与请求不匹配")
    return response


def prepare_candidate(
    api: GitHub, number: int, expected_main_sha: str
) -> tuple[dict, str]:
    require_main(api, expected_main_sha)
    current_issue = get_issue(api, number)
    index = decode_index(
        api.request(
            "GET",
            f"repos/{CENTRAL}/contents/index.json?ref={expected_main_sha}",
        )
    )
    candidate = build_candidate(index, current_issue, number)

    branch = f"intake/issue-{number}"
    pulls = api.request(
        "GET",
        f"repos/{CENTRAL}/pulls?state=all&head=PallasBot:{branch}"
        f"&base={MAIN_BRANCH}&per_page=100&page=1",
    )
    if not isinstance(pulls, list):
        raise TypeError("GitHub Pull Request 列表响应无效")
    if pulls:
        raise ValueError(f"Issue #{number} 的候选 PR 已存在")
    latest_issue = get_issue(api, number)
    if any(
        current_issue.get(field) != latest_issue.get(field)
        for field in ("number", "state", "body", "updated_at", "pull_request")
    ):
        raise ValueError("Issue 在生成候选 PR 期间已变化；请重新审批")
    candidate = build_candidate(index, latest_issue, number)
    require_main(api, expected_main_sha)
    return candidate, branch


def encode_index(index: dict) -> str:
    return json.dumps(index, ensure_ascii=False, indent=2) + "\n"


def create_index_commit(api: GitHub, candidate: dict, expected_main_sha: str) -> str:
    content = encode_index(candidate)
    blob = api.request(
        "POST",
        f"repos/{CENTRAL}/git/blobs",
        {
            "content": base64.b64encode(content.encode()).decode(),
            "encoding": "base64",
        },
    )
    blob_sha = blob.get("sha") if isinstance(blob, dict) else None
    if not isinstance(blob_sha, str) or not SHA_RE.fullmatch(blob_sha):
        raise ValueError("GitHub 未返回有效的 index.json blob SHA")

    base_commit = api.request("GET", f"repos/{CENTRAL}/git/commits/{expected_main_sha}")
    tree_sha = (
        base_commit.get("tree", {}).get("sha")
        if isinstance(base_commit, dict)
        else None
    )
    if not isinstance(tree_sha, str) or not SHA_RE.fullmatch(tree_sha):
        raise ValueError("GitHub main commit 缺少有效 tree SHA")
    tree = api.request(
        "POST",
        f"repos/{CENTRAL}/git/trees",
        {
            "base_tree": tree_sha,
            "tree": [
                {
                    "path": "index.json",
                    "mode": "100644",
                    "type": "blob",
                    "sha": blob_sha,
                }
            ],
        },
    )
    candidate_tree_sha = tree.get("sha") if isinstance(tree, dict) else None
    if not isinstance(candidate_tree_sha, str) or not SHA_RE.fullmatch(
        candidate_tree_sha
    ):
        raise ValueError("GitHub 未返回有效的候选 tree SHA")
    commit = api.request(
        "POST",
        f"repos/{CENTRAL}/git/commits",
        {
            "message": "feat: add approved community plugin intake",
            "tree": candidate_tree_sha,
            "parents": [expected_main_sha],
        },
    )
    commit_sha = commit.get("sha") if isinstance(commit, dict) else None
    if not isinstance(commit_sha, str) or not SHA_RE.fullmatch(commit_sha):
        raise ValueError("GitHub 未返回有效的候选 commit SHA")
    return commit_sha


def tree_entries(api: GitHub, tree_sha: str) -> dict[str, dict]:
    response = api.request("GET", f"repos/{CENTRAL}/git/trees/{tree_sha}?recursive=1")
    if (
        not isinstance(response, dict)
        or response.get("sha") != tree_sha
        or response.get("truncated") is not False
        or not isinstance(response.get("tree"), list)
    ):
        raise ValueError("候选分支 Git tree 不完整或无效")
    entries = {}
    for entry in response["tree"]:
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("path"), str)
            or not entry["path"]
            or not isinstance(entry.get("sha"), str)
            or not SHA_RE.fullmatch(entry["sha"])
            or entry["path"] in entries
        ):
            raise ValueError("候选分支 Git tree entry 无效或重复")
        entries[entry["path"]] = entry
    return entries


def verify_existing_candidate_branch(
    api: GitHub, branch: str, candidate: dict, expected_main_sha: str
) -> None:
    ref = api.request("GET", f"repos/{CENTRAL}/git/ref/heads/{branch}")
    target = ref.get("object") if isinstance(ref, dict) else None
    commit_sha = target.get("sha") if isinstance(target, dict) else None
    if (
        not isinstance(target, dict)
        or target.get("type") != "commit"
        or not isinstance(commit_sha, str)
        or not SHA_RE.fullmatch(commit_sha)
    ):
        raise ValueError("候选分支没有指向有效 commit，拒绝复用")

    commit = api.request("GET", f"repos/{CENTRAL}/git/commits/{commit_sha}")
    parents = commit.get("parents") if isinstance(commit, dict) else None
    tree = commit.get("tree") if isinstance(commit, dict) else None
    tree_sha = tree.get("sha") if isinstance(tree, dict) else None
    if (
        not isinstance(commit, dict)
        or commit.get("sha") != commit_sha
        or not isinstance(parents, list)
        or len(parents) != 1
        or not isinstance(parents[0], dict)
        or parents[0].get("sha") != expected_main_sha
        or not isinstance(tree_sha, str)
        or not SHA_RE.fullmatch(tree_sha)
    ):
        raise ValueError("候选分支 commit 未基于批准的 main，拒绝复用")

    main = api.request("GET", f"repos/{CENTRAL}/git/commits/{expected_main_sha}")
    main_tree = main.get("tree") if isinstance(main, dict) else None
    main_tree_sha = main_tree.get("sha") if isinstance(main_tree, dict) else None
    if (
        not isinstance(main, dict)
        or main.get("sha") != expected_main_sha
        or not isinstance(main_tree_sha, str)
        or not SHA_RE.fullmatch(main_tree_sha)
    ):
        raise ValueError("批准的 main commit tree 无效")
    base_entries = tree_entries(api, main_tree_sha)
    candidate_entries = tree_entries(api, tree_sha)
    changed_paths = {
        path
        for path in base_entries.keys() | candidate_entries.keys()
        if base_entries.get(path) != candidate_entries.get(path)
    }
    index_entry = candidate_entries.get("index.json")
    if (
        changed_paths != {"index.json"}
        or not isinstance(index_entry, dict)
        or index_entry.get("type") != "blob"
        or index_entry.get("mode") != "100644"
    ):
        raise ValueError("候选分支必须仅变更根目录 index.json，拒绝复用")

    source = api.request("GET", f"repos/{CENTRAL}/contents/index.json?ref={commit_sha}")
    if (
        not isinstance(source, dict)
        or source.get("sha") != index_entry["sha"]
        or decode_index_source(source) != encode_index(candidate)
    ):
        raise ValueError("候选分支 index.json 与当前 Issue 校验结果不一致")


def create_draft_pr(api: GitHub, number: int, branch: str) -> str:
    pull = api.request(
        "POST",
        f"repos/{CENTRAL}/pulls",
        {
            "title": f"审核社区插件收录申请 #{number}",
            "head": branch,
            "base": MAIN_BRANCH,
            "body": (
                f"此草稿 PR 由人工批准的社区插件收录 Issue #{number} 生成。\n\n"
                f"Closes #{number}\n\n"
                f"Related issue: https://github.com/{CENTRAL}/issues/{number}"
            ),
            "draft": True,
        },
    )
    url = pull.get("html_url") if isinstance(pull, dict) else None
    head = pull.get("head") if isinstance(pull, dict) else None
    base = pull.get("base") if isinstance(pull, dict) else None
    if (
        not isinstance(url, str)
        or not PR_URL_RE.fullmatch(url)
        or pull.get("draft") is not True
        or not isinstance(head, dict)
        or head.get("ref") != branch
        or not isinstance(base, dict)
        or base.get("ref") != MAIN_BRANCH
    ):
        raise ValueError("GitHub 返回的候选 Pull Request 信息无效")
    return url


def comment_on_issue(api: GitHub, number: int, pull_url: str) -> None:
    api.request(
        "POST",
        f"repos/{CENTRAL}/issues/{number}/comments",
        {
            "body": (
                f"已生成收录候选 PR：{pull_url}\n\n"
                "请维护者完成审核后合并。合并后该申请 Issue 会自动关闭。"
            )
        },
    )


def create_candidate_pr(api: GitHub, issue_number: int, expected_main_sha: str) -> str:
    number = parse_issue_number(issue_number)
    candidate, branch = prepare_candidate(api, number, expected_main_sha)
    try:
        api.request("GET", f"repos/{CENTRAL}/git/ref/heads/{branch}")
    except NotFound:
        commit_sha = create_index_commit(api, candidate, expected_main_sha)
        api.request(
            "POST",
            f"repos/{CENTRAL}/git/refs",
            {"ref": f"refs/heads/{branch}", "sha": commit_sha},
        )
    else:
        verify_existing_candidate_branch(api, branch, candidate, expected_main_sha)
    require_main(api, expected_main_sha)
    pull_url = create_draft_pr(api, number, branch)
    try:
        comment_on_issue(api, number, pull_url)
    except (NotFound, RuntimeError) as exc:
        print(
            f"create_intake_pr: 候选 PR 已创建，但 Issue 状态评论未写入：{exc}",
            file=sys.stderr,
        )
    return pull_url


def main() -> int:
    try:
        context = {
            "repository": os.environ.get("GITHUB_REPOSITORY", ""),
            "ref": os.environ.get("GITHUB_REF", ""),
            "event_name": os.environ.get("GITHUB_EVENT_NAME", ""),
            "actor": os.environ.get("GITHUB_ACTOR", ""),
            "token": os.environ.get("GITHUB_TOKEN", ""),
            "sha": os.environ.get("GITHUB_SHA", ""),
            "api_url": os.environ.get("GITHUB_API_URL", "https://api.github.com"),
        }
        validate_runtime_context(context)
        number = parse_issue_number(os.environ.get("ISSUE_NUMBER", ""))
        api = GitHub(context["token"], context["api_url"])
        url = create_candidate_pr(api, number, context["sha"])
        print(f"已创建待审核草稿 PR：{url}")
        return 0
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        print(f"create_intake_pr: 候选 PR 未创建：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
