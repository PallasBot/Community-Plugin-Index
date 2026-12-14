# Pallas-Bot 社区插件索引

本仓库维护 Pallas-Bot 社区插件商店的公开索引。索引提供插件信息和来源地址；插件源码由各作者托管在公开 GitHub 仓库。

## 插件列表

列表由 `index.json` 自动生成，请勿手工编辑表格。

<!-- PLUGIN_LIST_START -->
| 名称 | ID | 作者 | 说明 |
| --- | --- | --- | --- |
| [牛牛互动](https://github.com/TogetsuDo/Pallas-Plugin-Interact) | `interact` | [@TogetsuDo](https://github.com/TogetsuDo) | 名片点赞、戳一戳回图、群主头衔与刷屏管理。社区插件开发示范。 |
| [牛牛爱发电](https://github.com/TogetsuDo/Pallas-Plugin-Afdian) | `afdian` | [@TogetsuDo](https://github.com/TogetsuDo) | 通过爱发电为画画等功能提供可选额外额度与群共享额度。 |
| [牛牛表情](https://github.com/TogetsuDo/Pallas-Plugin-Memes) | `memes` | [@TogetsuDo](https://github.com/TogetsuDo) | 对接 meme-generator-rs，制作各种沙雕表情包。 |
| [Git 监控](https://github.com/Blackish-Red/pallas-plugin-git-watch) | `git_watch` | [@Blackish-Red](https://github.com/Blackish-Red) | 定时轮询 GitHub，向指定群或好友推送仓库 Commit / Release 更新；预置 Pallas-Bot 与 WebUI。 |
| [明日方舟B站动态](https://github.com/Blackish-Red/pallas-plugin-bilibili) | `bilibili_dynamic` | [@Blackish-Red](https://github.com/Blackish-Red) | 订阅明日方舟官方 B站动态并推送到当前群。 |
| [牛牛冲击](https://github.com/TogetsuDo/Pallas-Plugin-Bull-Rush) | `bull_rush` | [@TogetsuDo](https://github.com/TogetsuDo) | 帕拉斯发起冲击，回应者随机承受牛角或源石法术。 |
| [推歌挑战](https://github.com/hoshinoick811/pallas-plugin-song-challenge) | `song_challenge` | [@hoshinoick811](https://github.com/hoshinoick811) | 30 天推歌挑战：群友按每日主题投稿歌曲，牛牛每天定时汇总推送。 |
| [森空岛](https://github.com/PallasBot/pallas-plugin-skland) | `skland` | [@TogetsuDo](https://github.com/TogetsuDo) | 通过森空岛查询明日方舟与终末地游戏数据（角色卡片、签到、肉鸽、抽卡记录）。 |
| [PRTS 语料](https://github.com/TogetsuDo/Pallas-Plugin-Prts) | `prts_corpus` | [@TogetsuDo](https://github.com/TogetsuDo) | 按需下载并检索 PRTS.chat 的明日方舟与终末地资料，为 LLM 提供带行号引用的原文检索。 |
| [媒体链接解析](https://github.com/TogetsuDo/Pallas-Plugin-ParseHub) | `media_link_parser` | [@TogetsuDo](https://github.com/TogetsuDo) | 群聊与私聊自动解析受支持的社交媒体分享链接，发送信息卡片与媒体。 |
<!-- PLUGIN_LIST_END -->

## 使用索引

Pallas-Bot 安装插件时，会从索引指定的 GitHub 仓库获取代码，并跟踪条目中的 `ref`；版本快照不会将安装固定到某个 tag 或 commit。正常联网且未设置自定义索引时，Bot 默认使用本仓库。自建站点可在 `[env]` 中设置 `COMMUNITY_PLUGIN_INDEX_URL`，指向自己的索引 JSON。

## 申请收录

请通过[社区插件收录申请表](https://github.com/PallasBot/community-plugin-index/issues/new?template=community-plugin-intake.yml)提交信息。自动检查仅进行格式预检，不会自动批准或下载、运行插件；维护者人工审核后，手动触发并批准 `Approve community plugin intake` 工作流，生成草稿 PR，最终由维护者复核并合并。

收录要求：

- 插件仓库须公开、可访问并可正常克隆。
- 插件 ID 以小写字母开头，仅含小写字母、数字和下划线，并与插件目录名一致。
- 提供可按标准方式加载的插件目录，目录根部包含 `__init__.py`。
- 说明插件用途，并填写最低 Pallas-Bot 版本 `min_pallas_version`。
- 长期失效、无法安装或明显无人维护的条目可能被移除。

作者可参阅[社区插件开发者指南](https://github.com/PallasBot/Pallas-Bot/blob/dev/docs/guide/community-plugin-author.md)。

## 版本快照

每日扫描已收录仓库的正式版本 tag。快照接受 GitHub 验证有效的签名 annotated tag（`verified: true`、`reason: valid`），以及 GitHub 明确标记为未签名的 annotated tag（`verified: false`、`reason: unsigned`），tag 名称为 `vX.Y.Z`；其他签名验证结果均拒绝，lightweight tag 不接受。扫描还会静态核对 tag 对应提交中的版本声明与 tag 一致、根目录 `CHANGELOG.md` 含对应版本标题；版本不得低于索引基线或已发布快照。通过校验的版本写入 [`latest-releases.json`](https://raw.githubusercontent.com/PallasBot/community-plugin-index/results/latest-releases.json)。Bot 消费端可用快照展示版本，但 schema v2 没有签名状态字段，不能据此声称每条 tag 都已签名或验签。安装仍按 `ref` 获取代码，不会固定到快照中的 tag 或 commit。

扫描未通过的插件会保留同仓库的旧版本记录；仓库身份变更或无法确认时不会继承旧记录。其他通过校验的插件仍可更新；只要存在失败项，本次扫描仍会标记为失败。

维护者需启用 Actions 并配置只读 `COMMUNITY_PLUGIN_READ_TOKEN`；首次成功发布前快照链接不可用。收录工作流另需配置 `community-plugin-intake-approval` 审批环境，并设置仓库变量 `COMMUNITY_PLUGIN_INTAKE_ENABLED=true`。

## 相关链接

- [Pallas-Bot 社区插件商店](https://github.com/PallasBot/Pallas-Bot/blob/dev/docs/guide/community-plugin-store.md)
- [站点定制与插件更新](https://github.com/PallasBot/Pallas-Bot/blob/dev/docs/maintainer/deploy/upgrade.md)
