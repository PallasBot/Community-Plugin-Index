import unittest

from tools.process_intake_issue import (
    BOT_MARKER,
    INVALID_COMMENT,
    VALID_COMMENT,
    process_issue_event,
    validate_intake_body,
)


def form_body(
    repository="https://github.com/author/pallas-plugin-example",
    plugin_id="example",
    name="Example plugin",
    description="A short description.",
    author="author",
    ref="main",
    min_version="4.0.0",
    version="0.1.0",
    directory=".",
):
    return f"""### GitHub 仓库 URL

{repository}

### 插件 ID

{plugin_id}

### 插件名称

{name}

### 一句话说明

{description}

### 作者 / 组织

{author}

### 默认分支

{ref}

### 最低 Pallas-Bot 版本

{min_version}

### 当前插件版本

{version}

### 插件目录

{directory}
"""


class API:
    def __init__(self, comments=None):
        self.comments = comments or []
        self.calls = []

    def request(self, method, path, data=None):
        self.calls.append((method, path, data))
        if method == "GET":
            return self.comments
        if method == "POST":
            return {"id": 42}
        if method == "PATCH":
            return {"id": 41}
        raise AssertionError((method, path, data))


class ProcessIntakeIssueTests(unittest.TestCase):
    def test_description_length_limit_is_enforced_server_side(self):
        self.assertEqual(
            validate_intake_body(form_body(description="x" * 300)), (True, [])
        )
        recognized, errors = validate_intake_body(form_body(description="x" * 301))
        self.assertTrue(recognized)
        self.assertIn("description", errors)

    def test_valid_form_and_invalid_untrusted_values(self):
        recognized, errors = validate_intake_body(form_body())
        self.assertTrue(recognized)
        self.assertEqual(errors, [])

        for body in (
            form_body(repository="https://github.com.evil/author/plugin"),
            form_body(repository="https://github.com/author/plugin;echo injected"),
            form_body(repository="https://github.com/../plugin"),
            form_body(repository="https://github.com/author/.."),
            form_body(plugin_id="Example"),
            form_body(name="bad](https://evil.example)"),
            form_body(description="[click](javascript:alert(1))"),
            form_body(description="<img src=x onerror=alert(1)>"),
            form_body(min_version="4.0.0;echo injected"),
            form_body(ref="../../main"),
            form_body(directory="../../outside"),
        ):
            with self.subTest(body=body):
                recognized, errors = validate_intake_body(body)
                self.assertTrue(recognized)
                self.assertTrue(errors)

        recognized, errors = validate_intake_body(
            form_body() + "\n### 插件 ID\n\nother_plugin\n"
        )
        self.assertTrue(recognized)
        self.assertTrue(errors)

    def test_non_intake_issue_is_ignored(self):
        api = API()
        self.assertFalse(
            process_issue_event(
                {"action": "opened", "issue": {"number": 1, "body": "ordinary issue"}},
                api,
                "PallasBot/community-plugin-index",
            )
        )
        self.assertEqual(api.calls, [])

    def test_comment_is_fixed_and_does_not_echo_untrusted_issue_body(self):
        body = form_body(description="secret; run arbitrary command")
        api = API()
        process_issue_event(
            {"action": "opened", "issue": {"number": 7, "body": body}},
            api,
            "PallasBot/community-plugin-index",
        )
        method, path, payload = api.calls[-1]
        self.assertEqual(method, "POST")
        self.assertEqual(
            path, "repos/PallasBot/community-plugin-index/issues/7/comments"
        )
        self.assertIn(BOT_MARKER, payload["body"])
        self.assertNotIn(body, payload["body"])
        self.assertNotIn("secret", payload["body"])
        self.assertEqual(payload["body"], VALID_COMMENT)

    def test_invalid_form_gets_a_fixed_non_echoing_comment(self):
        body = form_body(repository="https://github.com.evil/owner/plugin")
        api = API()
        process_issue_event(
            {"action": "opened", "issue": {"number": 7, "body": body}},
            api,
            "PallasBot/community-plugin-index",
        )
        self.assertEqual(api.calls[-1][2]["body"], INVALID_COMMENT)
        self.assertNotIn("github.com.evil", api.calls[-1][2]["body"])

    def test_bot_comment_is_updated_instead_of_duplicated(self):
        body = form_body()
        api = API(
            comments=[
                {
                    "id": 41,
                    "body": f"{BOT_MARKER}\nold result",
                    "user": {"login": "github-actions[bot]"},
                }
            ]
        )
        process_issue_event(
            {"action": "edited", "issue": {"number": 7, "body": body}},
            api,
            "PallasBot/community-plugin-index",
        )
        self.assertEqual(api.calls[-1][0], "PATCH")
        self.assertEqual(
            api.calls[-1][1],
            "repos/PallasBot/community-plugin-index/issues/comments/41",
        )
        self.assertEqual(api.calls[-1][2]["body"], VALID_COMMENT)

    def test_user_cannot_make_the_bot_edit_their_comment(self):
        api = API(
            comments=[
                {
                    "id": 41,
                    "body": f"{BOT_MARKER}\nuser comment",
                    "user": {"login": "attacker"},
                }
            ]
        )
        process_issue_event(
            {
                "action": "opened",
                "issue": {"number": 7, "body": form_body()},
            },
            api,
            "PallasBot/community-plugin-index",
        )
        self.assertEqual(api.calls[-1][0], "POST")


if __name__ == "__main__":
    unittest.main()
