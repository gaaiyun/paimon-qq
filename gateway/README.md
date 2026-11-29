# Paimon Hermes Gateway

此服务连接同一个 Hermes Dashboard，向 Windows、Android 和浏览器客户端提供设备配对、WebSocket 对话与会话恢复。可另外配置设备隔离的加密私聊，以及语音合成和识别。客户端可以单独离线玩手账与营地猜谜。

## 准备 Hermes

在自己管理的主机上安装 Hermes Agent，设置模型供应商，用 Hermes 完成一次真实对话。网关需要 Dashboard 的口令登录、WebSocket ticket 和 JSON-RPC 会话接口。本项目核对过的上游源码版本是 `a5396765a2d40b114475edde66d1203a22dbc8ea`。[Hermes 安装与模型配置](https://github.com/NousResearch/hermes-agent) · [该版本 Dashboard 文档](https://github.com/NousResearch/hermes-agent/blob/a5396765a2d40b114475edde66d1203a22dbc8ea/website/docs/user-guide/features/web-dashboard.md)

为 Dashboard 配置 `HERMES_DASHBOARD_BASIC_AUTH_USERNAME`、`HERMES_DASHBOARD_BASIC_AUTH_PASSWORD` 和持久化的 `HERMES_DASHBOARD_BASIC_AUTH_SECRET`。在受控的私网接口上运行 `hermes dashboard --host <私网接口地址> --port 9119 --no-open`。Dashboard 的 `/api/status` 应显示 `auth_required=true`，且认证提供方包含 `basic`。对上游采用容器隔离时，容器可以监听所有接口，将宿主机的 9119 映射限制到回环即可。

## 启动网关

1. 复制 `.env.example` 为 `.env`。填入网关能访问的 `HERMES_HTTP_URL`、相同的 Dashboard 账号和密码，以及 Hermes 进程有权访问的 `HERMES_SESSION_CWD`。设置独立的 `PAIMON_PAIRING_CODE`，可用 `python -c "import secrets; print(secrets.token_urlsafe(24))"` 生成。
2. 在 Linux 服务器使用本目录的 `docker compose up --build -d`。模板采用主机网络，Gateway 监听宿主机回环 8788，数据库保存在命名卷。若要一并托管网页版，先把客户端的 `dist/` 内容复制到本目录的 `web/`，再构建镜像。
3. 请求 `http://127.0.0.1:8788/health` 检查 `hermes_connected`。通过自己的 HTTPS 反向代理将该服务提供给获准使用的设备，代理同时转发 HTTP 和 WebSocket。保留 `PAIMON_SECURE_COOKIES=true`。网页版跨域访问时，将实际网页来源加入 `PAIMON_ALLOWED_ORIGINS`。
4. 在客户端设置中填写自己的 HTTPS 网关地址，用配对码连接。在「会话管理」选择「共享主对话」并实际发送一条消息。安卓和桌面可以分别配对到这台服务。

## 设备私聊和语音

客户端默认的设备私聊需要单独的 OpenAI 兼容供应商。设置 `PAIMON_PRIVATE_OPENAI_BASE_URL`、`PAIMON_PRIVATE_OPENAI_API_KEY`、`PAIMON_PRIVATE_ALLOWED_MODELS` 和 `PAIMON_PRIVATE_DEFAULT_MODEL`。允许列表用英文逗号分隔，默认模型填写该账号实际可调用的模型 ID。用 `python -c "import base64,secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"` 生成 `PAIMON_PRIVATE_DATA_KEY`。保管好这个密钥及数据卷，恢复时两者都需要。

云端语音通过 `NOIZ_API_KEY` 和用户获准使用的 `NOIZ_VOICE_ID` 配置。连接自己的本地语音实现时，在网关和本机 worker 上配置相同的 `PAIMON_VOICE_WORKER_TOKEN`。运行 `python worker/voice_worker.py --help` 可查看 Gateway、TTS、ASR 服务地址参数。

## 开发验证

```sh
uv sync --frozen --group dev
uv run pytest -q
uv run ruff check src tests worker
```

可以在 Python 3.11 或更新版本上运行 `uv run paimon-gateway`。使用这一方式时，由启动环境注入 `.env` 中的变量，例如使用 `uv run --env-file .env paimon-gateway`。集成测试使用合成账户和模拟 Hermes，覆盖设备配对、会话 ticket、WebSocket 消息、私聊及角色上下文。实际模型、语音服务和收件设备需使用部署者自己的配置验收。
