# Pallas-Bot 社区插件索引

这里是 Pallas-Bot 控制台 **插件商店 → 社区插件** 使用的索引仓。

如果你只是想看看现在有什么社区插件可装，先看下面的 **插件列表**。
如果你想把自己的插件加入商店，再看后面的 **提交你的插件**。

## 插件列表

Bot 安装时读取 `index.json`；下表由 CI 根据 JSON 自动生成，请勿手工改表格。

<!-- PLUGIN_LIST_START -->
| 名称 | ID | 作者 | 说明 |
| --- | --- | --- | --- |
| [牛牛互动](https://github.com/TogetsuDo/pallas-community-plugin-interact) | `interact` | [@TogetsuDo](https://github.com/TogetsuDo) | 名片点赞、戳一戳回图、群主头衔与刷屏管理。社区插件开发示范。 |
| [牛牛爱发电](https://github.com/TogetsuDo/pallas-plugin-afdian) | `afdian` | [@TogetsuDo](https://github.com/TogetsuDo) | 通过爱发电为画画等功能提供可选额外额度与群共享额度。 |
| [牛牛表情](https://github.com/TogetsuDo/pallas-plugin-memes) | `memes` | [@TogetsuDo](https://github.com/TogetsuDo) | 对接 meme-generator-rs，制作各种沙雕表情包。 |
| [Git 监控](https://github.com/Blackish-Red/pallas-plugin-git-watch) | `git_watch` | [@Blackish-Red](https://github.com/Blackish-Red) | 定时轮询 GitHub，向指定群或好友推送仓库 Commit / Release 更新；预置 Pallas-Bot 与 WebUI。 |
| [明日方舟B站动态](https://github.com/Blackish-Red/pallas-plugin-bilibili) | `bilibili_dynamic` | [@Blackish-Red](https://github.com/Blackish-Red) | 订阅明日方舟官方 B站动态并推送到当前群。 |
| [牛牛冲击](https://github.com/TogetsuDo/Pallas-Plugin-bull-rush) | `bull_rush` | [@TogetsuDo](https://github.com/TogetsuDo) | 帕拉斯发起冲击，回应者随机承受牛角或源石法术。 |
| [推歌挑战](https://github.com/hoshinoick811/pallas-plugin-song-challenge) | `song_challenge` | [@hoshinoick811](https://github.com/hoshinoick811) | 30 天推歌挑战：群友按每日主题投稿歌曲，牛牛每天定时汇总推送。 |
| [森空岛](https://github.com/PallasBot/pallas-plugin-skland) | `skland` | [@TogetsuDo](https://github.com/TogetsuDo) | 通过森空岛查询明日方舟与终末地游戏数据（角色卡片、签到、肉鸽、抽卡记录）。 |
| [PRTS 语料](https://github.com/TogetsuDo/Pallas-Plugin-Prts) | `prts_corpus` | [@TogetsuDo](https://github.com/TogetsuDo) | 按需下载并检索 PRTS.chat 的明日方舟与终末地资料，为 LLM 提供带行号引用的原文检索。 |
<!-- PLUGIN_LIST_END -->

## 这份索引怎么用

这份仓库只保存“商店条目”，不保存插件代码本体。

| 层级 | 实际内容 | 放在哪里 |
| --- | --- | --- |
| 社区插件索引 | 插件名称、说明、仓库地址、最低版本等元数据 | 本仓 `index.json` |
| 插件源码 | 真正的 NoneBot 插件代码 | 各作者自己的仓库 |
| 安装结果 | Bot 拉取后的本地插件目录 | `local/plugins/<id>/` |

控制台安装社区插件时，Bot 会按索引里的仓库地址去拉代码，不会直接从这个仓库下载 zip。

## 申请收录你的插件

如果你想把自己的插件加入社区插件商店：

1. 准备一个公开可访问的 GitHub 插件仓库，并确认插件可以作为标准 NoneBot 插件加载。
2. 在本仓的 Issues 中选择「社区插件收录申请」表单，填写插件信息。
3. 自动化只做格式预检并回复固定结果，不下载或运行插件代码，也不会自动批准。
4. 维护者检查 Issue 后，在默认分支手动触发候选工作流，并通过受保护环境的审核门禁。
5. 工作流会重新读取并校验当前 Issue，只生成仅修改 `index.json` 的草稿 PR；维护者仍需检查和手动合并。

收录后，README 里的插件表会由 CI 自动同步，你不需要手工改。

## 已收录插件版本更新（尚未接入 Bot）

版本 tag 扫描会把已收录仓库的正式版本写入独立快照，但 **当前 Bot 尚未消费该快照**。在 Bot 消费端完成并启用前，它不能替代现有版本索引 PR 流程；作者仍需按当前流程提交版本 PR（现有手动发版工作流仅覆盖 `memes`）。

1. 插件仓创建指向发布 commit 的签名 annotated tag，名称严格为 `vX.Y.Z`。GitHub Release 页面不是版本来源，也不是必需项。
2. 定时任务分页读取 tag，排除预发布版本；只接受 GitHub API 标记为 `verified: true`、`reason: valid` 的签名 tag。
3. 在 tag 固定的 commit 上静态核对版本声明与 `CHANGELOG.md`，通过后写入独立 `results` 分支的 `latest-releases.json`；不会改动 `index.json`，也不会导入或执行插件代码。

首次至少有一个仓库通过完整校验后，预期快照地址为 [`results/latest-releases.json`](https://raw.githubusercontent.com/PallasBot/community-plugin-index/results/latest-releases.json)，内容形如：

```json
{
  "schema_version": 2,
  "plugins": {
    "example": {
      "repository": "https://github.com/ORG/example-plugin",
      "version": "1.2.3",
      "tag": "v1.2.3",
      "commit": "完整的 40 位 commit SHA"
    }
  }
}
```

每条快照都带上 GitHub API 验证后的 canonical `repository` URL；降级与 tag 移动检查只在同一仓库身份内比较。旧 `schema_version: 1` 条目没有仓库身份，会被视为未验证并重新发现，不会绑定到当前同 ID 插件；若无法从可信 tag 重新发现，旧条目不会进入迁移后的快照。索引仓库地址变更时不继承旧版本/commit；若 API 返回的 canonical 仓库与索引 URL 不一致，该插件会阻断并要求维护者审核更新索引。

`community-index.entry.json`、`pyproject.toml` 的 `[project].version`，以及插件 `PluginMetadata.extra.version` 中出现的静态版本声明必须彼此一致并与 tag 版本相同；`CHANGELOG.md` 必须含对应版本标题。`index.json` 中的 `version` 是最低审核基线，快照版本不得低于它或已发布快照。

静态检查只识别可直接从源码 AST 确认的声明和部分直接写入；不导入或执行插件代码，但不能穷尽别名、反射、间接调用或外部代码引发的运行时变化。因此它不保证运行态版本一致，也不构成沙箱或代码安全审查。

同一版本 tag 必须继续指向已发布的 commit；tag 删除、改指其他 commit、签名无效、静态版本冲突、CHANGELOG 不匹配、递归 tree 截断或 API 响应超限时，保留该仓上次快照并报告错误，不阻断其他插件的有效更新。单仓没有稳定 `vX.Y.Z` tag 时报告提示。首次扫描至少有一个仓通过全部校验时，会发布仅含通过仓的快照；失败仓不写入，并报告明确错误。部分成功不等于全成功：只要有仓报错，工作流仍以失败状态结束。首次扫描若没有任何通过校验的仓且存在错误，不写入空快照；已有快照时，异常仓保留旧记录，同时仍可更新其他通过校验的仓。

截至本次九仓只读复核，仍有三个仓库需要修复后才能全量通过：`git_watch` 的 `community-index.entry.json` 与 `PluginMetadata.extra.version` 冲突；`song_challenge` 的版本 tag 未签名；`skland` 的 tag 签名身份未获 GitHub 验证，且 `PluginMetadata.extra.version` 与 `pyproject.toml` / `CHANGELOG.md` 版本冲突。

schema v2 只保存 commit，不保存 annotated tag object SHA。因此，若同版本 tag 被重新签名，只要 GitHub 对当前 tag 明确返回有效签名且其 commit 与旧快照相同，就接受该签名更新；无法区分签名/注释对象是否变化。若 commit 改变则一律拒绝。快照契约见 [`schema/latest-releases.schema.json`](schema/latest-releases.schema.json)。

## 自动化启用说明

- Issue 表单和预检工作流需先合并到默认分支；预检使用仓库自带的 `GITHUB_TOKEN`，仅请求 `issues: write`。
- 收录候选工作流默认关闭。启用前须创建 `community-plugin-intake-approval` 环境并配置维护者为 required reviewers、禁止发起者自我批准；确认 Actions 可用 `contents: write`、`issues: read`、`pull-requests: write`，并允许 GitHub Actions 创建 PR 后，再设置仓库变量 `COMMUNITY_PLUGIN_INTAKE_ENABLED=true`。维护者从 `main` 手动运行 `Approve community plugin intake` 并填写 Issue 编号；获环境批准后，工作流才读取 Issue 并创建草稿 PR。工作流不会自动合并。由 `GITHUB_TOKEN` 创建的 PR，其 `pull_request` 检查可能处于待批准状态，需有写权限的维护者在 PR 页面批准工作流运行。
- 定时扫描需在默认分支启用 GitHub Actions，并允许工作流使用 `contents: write` 创建或更新 `results` 分支；保护规则也必须允许工作流直接更新该分支。还须配置可读取已收录公开仓库的只读机密 `COMMUNITY_PLUGIN_READ_TOKEN`；缺失时扫描会在 API 调用前失败，不退回匿名额度。单仓 API 错误会被报告并保留该仓前次结果。
- 快照首次生成前，`results` 分支 URL 尚不可用；需在工作流合并后等待定时运行或手动运行 `Discover verified plugin version tags`。Bot 消费端未部署前，不能依赖该快照实现版本自动更新。
- GitHub 可能延迟定时任务；公开仓库 60 天没有活动时，GitHub 会自动停用定时工作流。

## 收录要求

为避免商店里出现装不上、找不到、说明不清的条目，至少满足这些要求：

1. 仓库公开可访问，常见 Git 平台可以正常 clone。
2. 插件 `id` 以小写字母开头，只包含 `a-z`、`0-9`、`_`，并且和目录名一致。
3. 仓库里提供标准插件目录，根目录含 `__init__.py`。
4. `index.json` 里写明 `min_pallas_version`，当前建议从 `4.0.0` 起填。
5. 插件用途要能用一句人话说明清楚，不要只写仓库名或技术名词。
6. 仓库长期失效、无法安装或明显无人维护的条目，后续可能会被移除。

**推荐（非强制）**：维护版本与更新日志，给用户更好的「更新日志」分栏体验：

- 遵循[语义化版本](https://semver.org/lang/zh-CN/)，发布版本打 `vX.Y.Z` git tag，可在条目填可选字段 `version`。
- 仓库根目录维护 `CHANGELOG.md`（[Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 格式）。商店「更新日志」分栏优先展示它；缺失时只能按 git 提交历史兜底。
- 写法见 [Pallas-Bot · 社区插件开发者指南 · 版本与更新日志](https://github.com/PallasBot/Pallas-Bot/blob/dev/docs/guide/community-plugin-author.md#版本与更新日志)。

**无需手工改 README 插件表**：同源 PR 与合并到 `main` 后，CI 会运行 `tools/sync_readme.py` 并自动提交表格更新。

## 条目示例

```json
{
  "id": "my_plugin",
  "name": "示例插件",
  "description": "一句话说明功能。",
  "repository": "https://github.com/ORG/pallas-plugin-my-plugin.git",
  "ref": "main",
  "version": "0.1.0",
  "author": "作者名",
  "homepage": "https://github.com/ORG/pallas-plugin-my-plugin",
  "tags": ["工具"],
  "min_pallas_version": "4.0.0"
}
```

字段约束见 [`schema/index.schema.json`](schema/index.schema.json)。

## 站点如何覆盖这份索引

如果你在维护自己的站点，也可以不使用默认社区索引，改成自己的私有列表。

| 方式 | 路径 / 键 | 说明 |
| --- | --- | --- |
| 环境变量 | `COMMUNITY_PLUGIN_INDEX_URL` | 最高优先级，直接指定远程 JSON |
| 默认远程 | 本仓 `main/index.json` | 联网时默认使用 |
| 本地覆盖 | `data/pallas_config/community_plugin_index.json` | 远程失败或未设 URL 时使用 |
| 内置兜底 | Bot 主仓 `config/community_plugin_index.json` | 最后的保底列表 |

私有站点可以自建一个索引仓或静态 JSON，再把 `[env]` 里的 `COMMUNITY_PLUGIN_INDEX_URL` 指过去。

## 相关文档

- [Pallas-Bot · 社区插件商店](https://github.com/PallasBot/Pallas-Bot/blob/dev/docs/guide/community-plugin-store.md)
- [站点定制与 `local/plugins`](https://github.com/PallasBot/Pallas-Bot/blob/dev/docs/architecture/site-customization-and-updates.md)
