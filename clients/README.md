# 派蒙角色伴侣 1.5.6

Windows 桌宠、Android 应用和浏览器共用一套 React 界面。点开「冒险手账」可以认领一件小事、交付后跟同伴聊聊，也可以通过线索猜营地食材。关闭应用后可在同一设备继续。点「聊聊这次交付」会把内容加进已有草稿，由你发送。

公开示例使用原创的旅行罗盘代表桌宠，默认保留派蒙聊天人格。可选的其他角色清单描述了如何绑定外观、主题和声音。应用会检查本机已有的美术资源，再列出可用外观。

## 运行

在本目录使用 Node.js 22 LTS（22.13 以上）或 Node.js 24 LTS。

```sh
npm ci
npm test
npm run build
npm run dev
```

浏览器打开终端显示的本地地址即可使用手账。要启用聊天，在设置中填写自己管理的兼容 Paimon Hermes Gateway 地址，再输入该服务签发的设备配对码。也可以在构建前设置 `VITE_HERMES_GATEWAY_URL`。设备私聊、共享 Hermes 会话、语音和视觉取决于所连接网关提供的能力。此仓库的 QQ 消息适配器使用另一套接口。

## Windows 和 Android

公开版使用独立的 Windows 和 Android 应用标识，可与个人素材版并存。Windows 需要 Tauri 2 的 MSVC/Rust、Windows SDK 和 WebView2 构建环境。运行 `npm run tauri -- build --bundles nsis` 生成桌面程序及安装包。手动启动自建 GPT-SoVITS 服务时，使用 `PAIMON_VOICE_PYTHON` 和 `PAIMON_VOICE_SERVICE_DIR` 指定 Python 环境及含 `gptsovits_server:app` 的服务目录。

Android 需要 JDK 21、Android SDK 36 和 Gradle 8.14.3。运行 `npm run android:sync` 后，使用 `gradle -p android assembleDebug` 构建测试 APK。发布版通过环境变量 `PAIMON_ANDROID_KEYSTORE_PATH`、`PAIMON_ANDROID_KEYSTORE_PASSWORD`、`PAIMON_ANDROID_KEY_ALIAS`、`PAIMON_ANDROID_KEY_PASSWORD` 读取构建者的签名，再运行 `npm run android:apk`。

## 素材和许可

本目录的客户端代码和原创几何罗盘按 ISC 许可提供。公开源码包内含 Android 和 Windows 构建所需的罗盘图标。第三方角色名称及商标权利归各自权利人。个人安装版使用的角色美术、音色和模型权重由使用者在获得相应权利后自行提供。带有这些素材的个人安装包仅留在本地。

本机人脸关键点分析是可选功能。如需启用，把所用版本的 MediaPipe Tasks Vision WASM 文件放入 `public/mediapipe/wasm/`，把自行取得的 Face Landmarker 模型放入 `public/mediapipe/models/face_landmarker.task`，再重新构建。来源见 [MediaPipe 说明](public/mediapipe/NOTICE.txt)。
