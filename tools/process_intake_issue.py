"""安全预检社区插件收录 Issue；不会执行或自动收录插件。"""

from __future__ import annotations

import json
import os
import re
import sys
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

CENTRAL = "PallasBot/community-plugin-index"
BOT_MARKER = "<!-- community-plugin-intake -->"
VALID_COMMENT = (
    f"{BOT_MARKER}\n"
    "收到社区插件收录申请。表单格式预检通过；这不代表已审核或收录。"
    "维护者仍需人工检查插件源码与元数据后决定。请勿在 Issue 发布密钥。"
)
INVALID_COMMENT = (
    f"{BOT_MARKER}\n"
    "表单格式预检未通过。请检查并完整填写必填项后编辑 Issue。"
    "本检查不会下载或运行插件代码，也不会自动收录插件。"
)
FIELDS = (
    "GitHub 仓库 URL",
    "插件 ID",
    "插件名称",
    "一句话说明",
    "作者 / 组织",
    "默认分支",
    "最低 Pallas-Bot 版本",
    "当前插件版本",
    "插件目录",
)
PLUGIN_ID_RE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
SEMVER_RE = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\Z")
DIRECTORY_RE = re.compile(r"(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\Z")
AUTHOR_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?\Z")
REF_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,99}\Z")


class GitHub:
    def __init__(
        self,
        token: str,
        api_url: str = "https://api.github.com",
    ):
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
            raise RuntimeError(f"GitHub API request failed (HTTP {exc.code})") from exc
        return json.loads(raw) if raw else None


def valid_repository(value: str) -> bool:
    parsed = urlsplit(value)
    match = re.fullmatch(r"/([A-Za-z0-9-]+)/([A-Za-z0-9_.-]+)(?:\.git)?", parsed.path)
    return bool(
        parsed.scheme == "https"
        and parsed.netloc.casefold() == "github.com"
        and not parsed.username
        and not parsed.password
        and not parsed.query
        and not parsed.fragment
        and match
        and not match.group(1).startswith("-")
        and not match.group(1).endswith("-")
        and match.group(2) not in {".", ".."}
    )


def parse_intake_body(body: object) -> tuple[dict[str, str] | None, list[str]]:
    if not isinstance(body, str):
        return None, []
    sections: dict[str, list[list[str]]] = {}
    current: list[str] | None = None
    for line in body.splitlines():
        heading = re.fullmatch(r"### ([^\r\n]+?)\s*", line)
        if heading:
            label = heading.group(1)
            if label in sections:
                sections[label].append([])
            else:
                sections[label] = [[]]
            current = sections[label][-1]
            continue
        if current is not None:
            current.append(line)
    recognized = any(label in sections for label in FIELDS)
    if not recognized:
        return None, []

    values = {}
    errors = []
    for label in FIELDS:
        matches = sections.get(label, [])
        if len(matches) != 1:
            errors.append(label)
            continue
        value = "\n".join(matches[0]).strip()
        if not value or "\n" in value:
            errors.append(label)
            continue
        values[label] = value

    repository = values.get("GitHub 仓库 URL", "")
    if repository and not valid_repository(repository):
        errors.append("repository")
    plugin_id = values.get("插件 ID", "")
    if plugin_id and not PLUGIN_ID_RE.fullmatch(plugin_id):
        errors.append("plugin_id")
    name = values.get("插件名称", "")
    if name and (
        len(name) > 80
        or any(ord(char) < 32 for char in name)
        or any(char in name for char in "|[]<>")
    ):
        errors.append("name")
    description = values.get("一句话说明", "")
    if description and (
        len(description) > 300
        or any(ord(char) < 32 for char in description)
        or any(char in description for char in "[]<>")
    ):
        errors.append("description")
    author = values.get("作者 / 组织", "")
    if author and not AUTHOR_RE.fullmatch(author):
        errors.append("author")
    ref = values.get("默认分支", "")
    if ref and (
        not REF_RE.fullmatch(ref)
        or ".." in ref
        or "//" in ref
        or "@{" in ref
        or ref.endswith(("/", ".", ".lock"))
    ):
        errors.append("ref")
    min_version = values.get("最低 Pallas-Bot 版本", "")
    if min_version and not SEMVER_RE.fullmatch(min_version):
        errors.append("min_pallas_version")
    version = values.get("当前插件版本", "")
    if version and not SEMVER_RE.fullmatch(version):
        errors.append("version")
    directory = values.get("插件目录", "")
    if directory and (
        not DIRECTORY_RE.fullmatch(directory)
        or "\\" in directory
        or (directory != "." and "." in directory.split("/"))
        or ".." in directory.split("/")
    ):
        errors.append("directory")
    return values, errors


def validate_intake_body(body: object) -> tuple[bool, list[str]]:
    values, errors = parse_intake_body(body)
    return values is not None, errors


def upsert_comment(api: GitHub, issue_number: int, body: str) -> None:
    page = 1
    while True:
        comments = api.request(
            "GET",
            f"repos/{CENTRAL}/issues/{issue_number}/comments?per_page=100&page={page}",
        )
        if not isinstance(comments, list):
            raise TypeError("Issue comments 响应无效")
        for comment in comments:
            if (
                isinstance(comment, dict)
                and isinstance(comment.get("user"), dict)
                and comment["user"].get("login") == "github-actions[bot]"
                and isinstance(comment.get("body"), str)
                and BOT_MARKER in comment["body"]
            ):
                comment_id = comment.get("id")
                if type(comment_id) is not int or comment_id < 1:
                    raise ValueError("机器人评论缺少有效 ID")
                api.request(
                    "PATCH",
                    f"repos/{CENTRAL}/issues/comments/{comment_id}",
                    {"body": body},
                )
                return
        if len(comments) < 100:
            break
        page += 1
    api.request(
        "POST",
        f"repos/{CENTRAL}/issues/{issue_number}/comments",
        {"body": body},
    )


def process_issue_event(event: object, api: GitHub, repository: str) -> bool:
    if repository.casefold() != CENTRAL.casefold() or not isinstance(event, dict):
        return False
    if event.get("action") not in {"opened", "edited", "reopened"}:
        return False
    issue = event.get("issue")
    if not isinstance(issue, dict):
        return False
    recognized, errors = validate_intake_body(issue.get("body"))
    if not recognized:
        return False
    number = issue.get("number")
    if type(number) is not int or number < 1:
        raise ValueError("Issue number 无效")
    upsert_comment(api, number, VALID_COMMENT if not errors else INVALID_COMMENT)
    return True


def main() -> int:
    try:
        event_path = os.environ["GITHUB_EVENT_PATH"]
        repository = os.environ["GITHUB_REPOSITORY"]
        token = os.environ["GITHUB_TOKEN"]
        api_url = os.environ.get("GITHUB_API_URL", "https://api.github.com")
        with open(event_path, encoding="utf-8") as source:
            event = json.load(source)
        handled = process_issue_event(event, GitHub(token, api_url), repository)
        print("intake preflight completed" if handled else "not an intake form")
        return 0
    except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        print(f"process_intake_issue: 预检失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
