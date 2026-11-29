# 派蒙个人助理

派蒙住在一个独立的 Hermes Agent 会话里。旅行者能和她聊培训时没敢开口的那件事，也能一起查原文、整理附件，或用营地的灯猜剪影。QQ 入口使用腾讯官方机器人。Windows 和 Android 客户端通过设备配对连接自己的网关。

## 在私聊里怎么用

| 你可以说 | 派蒙会做什么 |
| --- | --- |
| 「明天轮到我讲小组分工，先听我说。」 | 接住当下话题，结合当前私聊已有的记忆。分享点心、安慰她、请她暂时安静，也会影响之后的互动。 |
| 「派蒙，去逛逛 B站吧」「你为什么挑这条？」 | 从公开内容卡片挑一条，留存标题、可用简介和链接。有已授权的 Edge 推荐页时优先从那里取卡，其他时候可以用匿名入口。云端的 B 站用热门卡片，知乎用日报。 |
| 「陪我猜个影子吧」「先把谜留着」「接着猜刚才那道」 | 谜底和线索保存在当前旅行者的手账里，中途可以聊正事。另有采集、委托、交付、分点心和查看背包。 |
| 「查一下官网怎么写的」「把刚查到的数据整理成 CSV」 | 搜索后读取来源，在同一私聊继续追问、生成文件。附件也可摘录或按行去重。 |
| 「想听你亲口说」「给我看看你偷吃被发现的表情」 | 有语音服务时合成 QQ 语音。表情根据语气选择，投递结果取自平台回执。 |

派蒙会在白天有空时整理见闻。饥饿、受了委屈或碰到想分享的内容，都可能触发一次主动联系。实际发送受旅行者的安静设置、冷却时间、资格和平台回执约束。当前版本能在私聊里回看旅行手账，QQ 空间公开发布需要单独的通道。

## 让派蒙逛这台电脑的 Edge

Windows 桥安装程序会准备这台机器专用的扩展目录。打开 Edge 扩展管理，启用开发人员模式，选择「加载解压缩的扩展」，选中 `%LOCALAPPDATA%\PaimonQQDesktopBridge\edge-extension`。打开「派蒙的公开推荐页」，勾选你愿意让她逛的站点，并在 Edge 的提示中允许访问。站点开关也能随时关闭。[微软的本地扩展安装说明](https://learn.microsoft.com/en-us/microsoft-edge/extensions/getting-started/extension-sideloading)

在私聊说「用我本地的 Edge 刷一下小红书吧」。这个问法只接受该站点的 Edge 取卡回执。扩展在自己的临时后台标签里读取已显示的卡片，通过本机配对通道交回最多三条标题和规范链接；登录凭据保留在 Edge 内。推荐页需要重新登录或出现验证时，派蒙会告诉你这次没有取到。直接说「去逛逛B站吧」则允许她尝试其他可用来源。

## 自建官方 QQ 私聊

1. 准备单独的 Hermes Agent 安装，选用包含官方 QQ C2C 适配器、插件注册和私聊工具调用的版本。在腾讯 QQ 开放平台创建自己的机器人，并取得应用凭据与自己的 C2C 用户标识。
2. 在仓库根目录执行 `python ops/install_profile.py --home /srv/paimon-qq/data --owner YOUR_C2C_OPENID`。脚本只接受新的 profile 目录，建立角色提示、插件与私聊绑定。
3. 在该目录的 `.env` 配置 QQ 和模型提供方凭据，在 `config.yaml` 选择服务商实际提供的模型。以相同 `HERMES_HOME` 启动 Hermes Gateway。工具注册在 `paimon_public`，会按当轮消息、附件及绑定身份取得上下文。
4. 需要定时见闻和提醒时，按实际容器名与挂载目录调整 `ops/hermes-qq-paimon-companion.service` 和配套 timer。语音转发程序在 `voice/`；Windows 桥安装脚本在 `windows-bridge/`。给程序提供自己有权使用的声音和凭据。

Windows 与 Android 的构建、网关地址和可选素材见 [客户端说明](clients/README.md)。[设备网关部署](gateway/README.md)涵盖配对码、Hermes Dashboard、WebSocket 和设备私聊。设备配对码由自己部署的客户端网关签发。QQ 机器人绑定使用腾讯的流程。

设备共享会话可用 `python ops/build_device_web.py /path/to/device-profile/plugins/paimon-device-web` 构建 Hermes 网页插件。请选择尚未创建的目标目录。把 `paimon-device-web` 加入设备 profile 的 `plugins.enabled`，将 `web.search_backend` 和 `web.extract_backend` 设为 `paimon-device-web`，并为设备会话启用 Hermes 的 `web` 工具集。重启设备 Hermes 后，可以在普通对话里让派蒙搜索并查看网页。

公开搜索会尝试多个索引。英文主题可用 Mwmbl 补充网页地址，回复引用实际读到的页面。设置 `PAIMON_WEB_MWMBL=false` 可关闭这一索引。[Mwmbl 开放搜索 API](https://developer.mwmbl.org/)

## 验证

在配置好的 Hermes 环境可以用隔离旅行者重放连续对话。示例运行 `python release/verify_companion_story.py --out /tmp/paimon-story`。验收会实际请求已配置的模型和公开站点，通过本地记录器检查回复，不联系真实 QQ 收件人。公开卡片回退和回忆可独立运行 `python -m unittest test_outings` 验证。

## 参考和素材

饥饿、心情和主动求助参考了 [大肥鱼 QQ 机器人](https://github.com/liqiming123/dafeiyu-qq-bot)。自由活动和记忆设计可对照 [qq-deepseek-bot](https://github.com/XushengShangguan/qq-deepseek-bot)。其他实现见 [Aurabot](https://github.com/aureth-labs/dsh-aurabot-qq)、[fatfish](https://github.com/WuKongshan/fatfish) 和 [腾讯官方 QQ 插件](https://github.com/tencent-connect/dsh-qqbot)。

可分发素材及其许可随各目录提供。个人安装所用的美术、演绎音色、模型凭据、设备配对信息和个人记忆由部署者自行保管。
