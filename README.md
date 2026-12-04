# ACG Image Tracer（二次元图片溯源工具）

跨平台（**Android + Windows PC + 可选 AI 服务端**）二次元插画 / 番剧截图 / 漫图溯源与自动归档套件，聚焦低流量、高速直出、多引擎协同与 AI 深度考据。

## 模块结构

- [`android-app/`](android-app)：原生 Android 应用（Kotlin + Jetpack Compose + Material 3 + JSch），全部基于 Android 标准系统接口实现，兼容各品牌机型。
- [`pc-app/`](pc-app)：Windows PC 端批量处理桌面程序（Python + PySide6 + Playwright），支持拖入文件夹批量搜图、安全归档、Orca CLI 协同，以及打包无终端窗口的独立 `.exe`。
- [`server/`](server)：可选的自建 FastAPI + SQLite AI 辅助溯源后端（支持 OpenAI 兼容网关 / Google GenAI 接口及出站代理），内含可独立调用的 `tracer_core` 与 `tracer_cli.py`。

---

## 核心特性

### 1. Android 端（[`android-app/`](android-app)）
- **通用系统分享与文档直选**：支持系统相册 / 截屏悬浮窗分享直达（`ACTION_SEND` / `ACTION_SEND_MULTIPLE`），以及内置 `OpenMultipleDocuments` 文件/相册选图（保留原始文件名）。
- **文件名极速识别 + 轻量元数据补全**：自动识别 `151703767_p0.png`、`pid_`、`drawn_by_`、`yande.re`、`Konachan`、`danbooru`、`gelbooru`、`safebooru`、`twitter/x` 及 32 位 MD5；命中高置信度文件名时优先展示出处卡片并暂停网页搜图以省电省流，同时后台轻量补全画师/作品/角色信息（可在设置关闭）。
- **13 个内置搜索引擎站源**：默认开启 7 路后台并行 WebView（SauceNAO、Ascii2d、Google 识图、Yandex、Trace.moe、搜图Bot、AnimeTrace），并按需提供 E-Hentai、Copyseeker、百度识图、IQDB、3D IQDB 与必应识图懒加载切换；内置区域裁剪重搜与 SauceNAO 限额耗尽提示。
- **高清原图直下、字段一键复制、Pixiv/X 账号联动与本地历史 / 画师收藏**：支持直接解析并下载 Danbooru / Safebooru / Yande.re / Konachan / Gelbooru / Pixiv 原图至系统相册 `Pictures/AcgImageTracer`；针对搜到或文件名识别到的 **作品 PID / 作者 ID / 画师用户名** 提供独立一键复制按钮，对 **Danbooru / Safebooru** 来源自动抓取出对应帖内的原始出处链接（Pixiv / X）；支持在设置中网页登录或导入会话 **联动 Pixiv 与 X 账号**，识别作者后直接检测是否已关注并在应用内一键关注 / 确认取关；点击 Pixiv / X 等出处链接（及内置网页内跳转）优先直接唤醒 **Pixiv Viewer / PixEz / Shaft / X** 等已安装的本地客户端；自动将所有溯源结果存入本地 SQLite 历史记录（含 360px 缩略图、星标保留与**清理未星标二次确认防误触弹窗**）。
- **可选远程 AI 考据与按需 SSH 隧道**：平时 0 后台连接；点击「AI 溯源」后按需通过内置 SSH 隧道（或直连/本地转发端口）唤醒服务端 Flash 快筛 / Pro 联网深搜；内置 VPN/本地代理检测，防止开梯子时误走服务器中转流量。

### 2. PC 端（[`pc-app/`](pc-app)）
- **四级加速管道与 9 路快速引擎**：文件名直出 + 轻量元数据补全 → PNG/WebP 本地 AI 生成参数识别 → SHA-256 / dHash 感知哈希相似图去重与 SQLite 断点缓存 → 两阶段批搜（SauceNAO / Ascii2d / Trace.moe / IQDB / Google Lens / Yandex 及基于 `PicImageSearch` 集成的 E-Hentai / Copyseeker / 百度识图 + Playwright 浏览器补搜）；第二阶段支持 Ascii2d `color + bovw` 双检索，并支持一键「重跑疑似/未找到」保留已确定缓存。
- **Ascii2d 系统浏览器直连（CDP）**：第二阶段的 Ascii2d 默认改为**调用你自己的 Chrome / Edge**（可指定可执行文件与独立 `--user-data-dir` 配置目录，通过 `--remote-debugging-port` + CDP 接管标签页），程序只负责上传图片、等待结果页并回读 `color` / `bovw` 结果，单张耗时约 4–7 秒；**不注入反检测脚本、不伪装指纹、不自动点击或破解人机验证、不复用验证 Cookie** —— 万一站点弹验证，只把窗口切到前台由你本人点一次，之后配置目录里的正常会话会持续生效。设置页可开关该直连、浏览选择浏览器路径与 profile 目录（删掉目录即可重置）。
- **缩略图 dHash 二次视觉复核**：对中低置信度或泛化结果自动拉取缩略图计算感知 dHash，视觉一致自动提权命中，构图不符自动过滤误判。
- **SauceNAO 多 API Key 轮换、限流暂歇与耗尽告警**：支持配置多个 SauceNAO API Key，自动区分 30 秒短限与 24 小时日限；遇到速率限制立即暂时停用 SauceNAO（冷却后自动恢复，也可在界面一键手动暂停/恢复本批 SauceNAO），不阻塞其他引擎并支持实时逐张流式刷新、多维度排序与横向滚动审阅。
- **Ctrl+V 剪贴板粘贴与 Windows 右键菜单**：支持 `Ctrl+V` / 按钮粘贴剪贴板截图或图片直链立即搜图；设置页支持一键安装/卸载当前用户（HKCU，免管理员权限）Windows 资源管理器右键菜单，单图右键 `--auto-start` 自动开搜。
- **高清原图安全替换、账号关注联动与标准元数据无损写回**：支持对 **PID / 作者 ID / 用户名** 一键分字段复制、自动解析 **Danbooru / Safebooru** 条目的原始 Pixiv / X 出处链接；支持 **联动 Pixiv / X 账号**（网页登录或粘贴本机 `PHPSESSID`），在详情面板直接检测作者是否已关注并一键关注 / 取关；并支持解析下载各站原图，可选将低清原图备份至 `_replaced_backup/` + 生成 `undo_replace.ps1` 后安全替换；归档时可选将画师、标题、作品/角色与出处链接无损写入标准 PNG `iTXt`/`XMP`、JPEG `EXIF+XMP`、WebP `RIFF EXIF+XMP`（仅标准通用元数据，不绑定专有图库格式）。
- **安全确定性归档与 Orca CLI 协同**：按来源作品/画师归类，支持「复制 / 移动（自动生成 PowerShell 一键撤销脚本）/ 仅生成文档报告」，生成离线 HTML 画廊与 Markdown/CSV 清单，支持调用本机 Orca Agent 并提供 `build_exe.py` 打包独立 `AcgImageTracerPC.exe`。

### 3. 自建 AI 服务端（[`server/`](server)）
- FastAPI + SQLite dHash 相似缓存 + Flash 结构化快筛（OCR/角色）+ Danbooru/Trace.moe 确定性反查 + Pro Search-Grounding 深搜 + 多 Key SauceNAO 应急中转。

---

## 快速开始

### 一、Android 端编译安装

```bash
cd android-app
./gradlew :app:testDebugUnitTest :app:assembleDebug
```

生成的 Debug 安装包位于：`android-app/app/build/outputs/apk/debug/app-debug.apk`。
安装到手机后即可直接使用本地并行搜图与文件名识别；如需连接自建 AI 服务端，在右上角 **「设置」** 填入服务器 IP / 域名、SSH 凭据（推荐默认按需 SSH 隧道）与 `TRACER_API_TOKEN` 即可。

### 二、PC 端运行与打包 `.exe`

```bash
cd pc-app
pip install -r requirements.txt
python main.py
```

运行单元测试：

```bash
cd pc-app
python -m pytest -v
```

打包为无控制台窗口的独立 Windows `.exe`（`dist/AcgImageTracerPC/AcgImageTracerPC.exe`）：

```bash
cd pc-app
pip install pyinstaller
python build_exe.py
```

### 三、可选：自建 Linux AI 服务端部署

将 `server/` 目录上传至任意 Ubuntu/Debian 服务器后运行一键部署脚本：

```bash
scp -r ./server user@<YOUR_SERVER_IP>:/tmp/acg-tracer-src
ssh user@<YOUR_SERVER_IP> "cd /tmp/acg-tracer-src && bash deploy_server.sh"
```

脚本会安装至 `/opt/acg-tracer`、配置仅监听 `127.0.0.1:8090` 的受限内存 `acg-tracer.service`（匹配手机端模式 A 按需 SSH 隧道，无需暴露公网端口），并在 `/var/lib/acg-tracer/.env` 中生成随机 `TRACER_API_TOKEN`（可按需配置 `AISTUDIO_API_KEY`、`TRACER_OUTBOUND_PROXY` 与多组 `SAUCENAO_API_KEYS`）。
