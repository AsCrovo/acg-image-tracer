# AGENTS.md · ACG Image Tracer 架构速查卡

> 面向 AI / 开发者的开局速查。用户向说明与版本历史见 `README.md`；本文件只列「改代码与发版前必须知道的事实」。
> 当前版本：PC `v1.3.0`（`APP_VERSION`）· Android `v1.3.0`（`versionCode 4`）· Server `1.0.0`（含 v1.3.0 安全与性能加固）。

## 1. 仓库定位与拓扑

- **定位**：跨平台二次元图片溯源与自动归档套件，包含三个独立子模块（无共享代码库，仅通过 HTTP / CLI / Intent 协议协作）：
  - `android-app/`：原生 Android（Kotlin + Jetpack Compose + Material 3 + JSch），支持系统分享直达、13 站源并行 WebView、高清原图直下、Pixiv/X 关注联动、本地 SQLite 历史、可选 SSH 隧道连 AI 服务端。
  - `pc-app/`：Windows PC 桌面批处理工具（Python 3.12 + PySide6 + Playwright + PicImageSearch），支持拖拽/剪贴板、四级加速管道、CDP 接管真实 Chrome 跑 Ascii2d、安全归档与无损元数据写回、Orca CLI 协同、PyInstaller 打包 `.exe`。
  - `server/`：可选自建 FastAPI + SQLite AI 辅助溯源后端（OpenAI 兼容网关 / Google GenAI 接口、dHash 缓存、多 Key SauceNAO 应急中转），含 `tracer_core` 与 `tracer_cli.py`。
- **Git 布局注意**：本机 `D:\orca\acg-image-tracer` 位于 `D:\orca` 单体仓库下（子目录无 `.git`）；远端独立仓库为 `https://github.com/AsCrovo/acg-image-tracer`（默认分支 `main`），发布时按 `acg-image-tracer/` 子树同步并打 tag。
- **跨 App 联动**：PhotoSweep（`com.photosweep`）通过标准 `ACTION_SEND` + `EXTRA_ORIGINAL_FILENAME` + `EXTRA_SOURCE_APP` 单图移交 Android 端（`<queries>` 仅声明该包），两者零共享依赖。

## 2. 目录职责与关键文件锚点

### 2.1 `android-app/`（`app/src/main/java/com/ascrovo/acgtracer/`）

| 文件 / 目录 | 职责 |
|---|---|
| `AcgTracerApp.kt`、`MainActivity.kt` | 应用入口、`ACTION_SEND` / `ACTION_SEND_MULTIPLE` 接收、主题与 PhotoSweep 返回条驱动 |
| `data/SauceNaoKeySupport.kt` | 共享 SauceNAO 获取步骤、官方链接、Key 规范化与站源 `api_key` 注入 |
| `data/SearchSiteConfig.kt`、`SettingsRepository.kt` | 13 个内置站源定义；DataStore 持久化（主题、SauceNAO Key、服务端/SSH 参数） |
| `data/TraceHistoryDatabase.kt`、`TraceHistoryRepository.kt` | SQLite 本地溯源历史（缩略图、星标保留、清理未星标） |
| `network/FilenameMetadataEnricher.kt` | Danbooru / Safebooru / Gelbooru / Moebooru / Pixiv 轻量元数据与原始出处补全 |
| `network/OnDemandSshTunnel.kt`、`ProxyVpnDetector.kt`、`TracerServerClient.kt` | 按需 JSch SSH 隧道（默认 0 后台连接）、VPN/代理检测、AI 服务端 API 调用 |
| `network/OriginalImageDownloader.kt`、`PixivAccountClient.kt` | 各站高清原图下载至 `Pictures/AcgImageTracer`；Pixiv 关注检测与切换 |
| `ui/MainTracerScreen.kt`、`ui/theme/TracerTheme.kt` | 主界面、来源卡片、浅/深色主题 |
| `ui/components/*.kt` | 设置（`ServerSettingsSheet`）、站源管理（`SiteManagerSheet`）、AI 弹窗、裁剪、历史、社交登录、元数据复制条 |
| `ui/webview/ParallelWebViewPool.kt`、`WebViewUploadScripts.kt`、`XWebSessionHelper.kt` | 多路 WebView 池、上传令牌门控与 JS 注入、X 登录会话辅助 |
| `util/FilenameSourceParser.kt`、`WebResultExtractor.kt`、`ShareImageIngestor.kt`、`SourceAppContract.kt`、`ExternalAppLauncher.kt`、`SocialFollowModels.kt` | 文件名极速解析、Booru 网页出处提取、分享图片保留原始文件名（PhotoSweep 优先）、Intent 契约校验、外部客户端跳转、关注目标识别 |

- **Manifest / Gradle**：`android-app/app/build.gradle.kts`（`namespace/applicationId = com.ascrovo.acgtracer`，`minSdk 26`，`targetSdk 36`，`compileSdk 37 minorApiLevel 2`，JDK 17，`versionCode 4`，`versionName "1.3.0"`）。
- **默认 7 路并行站源 + 6 路按需懒加载**：SauceNAO、Ascii2d、Google 识图、Yandex、Trace.moe、搜图Bot、AnimeTrace；按需提供 E-Hentai、Copyseeker、百度识图、IQDB、3D IQDB、必应识图。
- **Android 单测路径**：`android-app/app/src/test/`（含 SauceNAO Key 注入、文件名/Booru 解析与 Intent 契约测试）。

### 2.2 `pc-app/`

- **四级加速管道**：① 文件名直出 + 轻量 Booru/Pixiv 元数据补全 → ② PNG/WebP 本地 AI 生成参数识别 → ③ SHA-256 / dHash 去重与 SQLite 缓存 → ④ 两阶段批搜（9 路快速 HTTP/API 引擎 + Playwright/真实 Chrome CDP 补搜），并可选对中低置信度候选执行缩略图 dHash 二次视觉复核。
- **CLI 子命令（`pc_cli.py`）**：`scan <paths...>`、`batch <paths...> [--output <dir>] [--no-browser]`、`apply-plan --manifest <json> --output <dir> --mode copy|move|report_only [--write-metadata]`、`orca-dispatch --manifest <json> ...`。

| 文件 / 目录 | 职责 |
|---|---|
| `main.py` | PySide6 GUI 入口（支持 `--smoke-test`、`--auto-start` 与无控制台 `stdout/stderr` 兜底） |
| `pc_cli.py` | CLI 入口：`scan` / `batch` / `apply-plan` / `orca-dispatch` |
| `core/config.py` | `APP_VERSION`（当前 `"1.3.0"`）、`resolve_runtime_paths()`（源码 / 仓内 frozen / 便携 frozen / 安装版自动切至 `%LOCALAPPDATA%\AcgImageTracerPC`）、`migrate_legacy_user_data()`、`PcTracerConfig` 原子持久化与损坏备份（`pc_config.json`，含 `prefer_existing_cdp` / `cdp_endpoint_url`） |
| `core/scanner.py`、`core/filename_parser.py` | SHA-256 / dHash 感知哈希去重、PNG/WebP AI 参数检测、文件名与 Booru（Danbooru/Safebooru/Gelbooru/Yande.re/Konachan）出处解析 |
| `core/batch_engine.py`、`core/scorer.py`、`core/verifier.py` | 两阶段批搜调度、SauceNAO 限流暂歇与重跑未命中、共识评分分级、缩略图 dHash 二次视觉复核 |
| `core/engines/fast_engines.py`、`picimagesearch_adapter.py` | 9 路快速 HTTP/API 引擎、SauceNAO 多 Key 轮换池与额度解析、PicImageSearch 适配器 |
| `core/engines/browser_engines.py`、`chrome_bridge.py` | 统一浏览器会话管理器（自动发现 Chrome 136+/159 `DevToolsActivePort` `ws://` 与手动 CDP 接管，安全护栏仅开/关自有 tab；失败回退单一 `browser_profile`）、Playwright 补搜（Google Lens / Yandex / Ascii2d `color+bovw`）、`wait_human_verify_event` 可取消等待 |
| `core/hd_fetcher.py`、`core/metadata_writer.py`、`core/organizer.py`、`core/bundle.py` | 原图解析与备份替换、无损 PNG iTXt/XMP & JPEG/WebP EXIF+XMP 写回、确定性复制/移动归档与 `undo_organize.ps1`、离线 HTML/MD/CSV 报告生成 |
| `core/store.py` | SQLite 持久化（`pc_tracer.db`）：批次/条目、跨批 `image_cache`、星标/备注/失效清理/导出 |
| `core/social_accounts.py`、`core/orca_bridge.py`、`core/win_integration.py` | Pixiv/X 账号联动与关注、Orca CLI `launch`/`handoff`/状态查询、HKCU 右键菜单集成 |
| `ui/main_window.py` | 主窗口（4 个主标签页：结果审阅 / Orca 协同 / 设置 / 历史；`BatchWorkerThread`、`SingleAscii2dThread` 等后台线程） |
| `ui/flow_layout.py` | 可换行、子项垂直居中的 `FlowLayout` 与 `make_flow_row()` 工具函数 |
| `presets/agent_presets.py` | 内置 Orca Agent 任务提示词模板与变量渲染 |
| `build_exe.py` | 生成 `assets/app_icon.ico` 并调用 PyInstaller `--onedir --windowed` 打包 `AcgImageTracerPC.exe` |
| `build_installer.ps1`、`installer/acg_image_tracer.iss`、`installer/ChineseSimplified.isl`、`installer/installed.marker` | 一键构建 Inno Setup Windows 安装包（`AcgImageTracerPC-v<ver>-win64-setup.exe`），含隐私审计、`--smoke-test`、固定 `AppId` 覆盖升级与仅保留最新一版至 `dist/` |
| `tests/test_pc_app.py` | PC 端全部单元与 PySide6 offscreen GUI 测试（50 项） |

### 2.3 `server/`

| 文件 | 职责 |
|---|---|
| `app/main.py` | FastAPI 服务（`version="1.0.0"`），滑动窗口限流、鉴权、流量统计响应头 |
| `tracer_core/config.py`、`cache.py`、`image_hash.py` | 环境变量配置（`TRACER_*` / `AISTUDIO_*` / `SAUCENAO_API_KEYS`）、SQLite dHash 缓存 |
| `tracer_core/ai_pipeline.py`、`booru_search.py` | Flash 快筛 / Pro 深搜管线；SauceNAO 多 Key 轮换中转、IQDB、Trace.moe |
| `tracer_cli.py`、`deploy_server.sh` | 服务端 CLI；Ubuntu/Debian 一键部署脚本（默认监听 `127.0.0.1:8090` 配合 SSH 隧道） |
| `tests/test_server.py` | 服务端 FastAPI 与中转测试（7 项） |

## 3. 硬约束、签名与避坑清单

1. **Android 签名约定**：`release` 构建固定复用 `signingConfigs.getByName("debug")`（本机默认 debug keystore），使 release 与 debug 身份一致、支持原地覆盖升级不丢数据。证书 SHA-256 固定为：
   `62346eb743643b20fc5b6ea3a715eb1c8ec0dbd56d66ce5fa0eb86e692d16db8`。发版核验 APK 时须确认指纹一致，且绝不提交任何 keystore / 凭据。
2. **隐私与 gitignore 红线**：仓库与发布 ZIP 严禁包含 `pc_config.json`、`*.db`、`*.sqlite`、`clipboard_cache/`、`browser_profile/`、`ascii2d_*_profile/`、`social_browser_profile/`、`pc_app_error.log`、`build/`、`dist/`、`dist_staging/`。打包发布前须逐项审计 ZIP 文件清单。
3. **禁止在协程中无超时阻塞等待 `threading.Event`**：后台 `QThread` 人机验证等待必须走 `core.engines.browser_engines.wait_human_verify_event(...)`（轮询小步 `asyncio.sleep`，响应取消与超时）。禁止用 `await asyncio.to_thread(event.wait)`，否则 `poll_task` 胜出或取消时 `asyncio.run` 会永久死锁在 `shutdown_default_executor`。
4. **Ascii2d 浏览器原则**：系统 Chrome CDP 直连仅负责上传与读取结果，不注入反检测脚本、不伪装指纹、不自动点击或破解人机验证、不复用验证 Cookie。
5. **PC 端 UI 最小尺寸约束**：新增工具栏/按钮排优先使用 `ui.flow_layout.make_flow_row(...)` 而非长 `QHBoxLayout`；表单与长面板放在 `QScrollArea` 中，下拉框设置 `AdjustToMinimumContentsLengthWithIcon`。主窗口 `minimumSizeHint()` 与 `minimumSize()` 须保持 `<= 860×560`（当前 `617×518`），默认启动尺寸 `1240×820`。
6. **单图后台线程防护**：修改 `AcgTracerPcWindow._open_selected_in_ascii2d` / `SingleAscii2dThread` 时须保证：按钮禁用后有 `try/except` 与 `worker.finished` 双重兜底恢复、`done_signal` 最多发射一次、防重入、用户切图时保留新选中项。
7. **版本位置同步**：发版时检查 `pc-app/core/config.py`（`APP_VERSION`）、`android-app/app/build.gradle.kts`（`versionCode`/`versionName`，有 Android 改动时递增）以及 `README.md` 版本与更新日志。
8. **SauceNAO API Key 引导**：不硬编码任何真实 Key；设置页、横幅、`deploy_server.sh` 统一引导用户自行在 `saucenao.com/user.php?page=search-api` 获取。

## 4. 构建、测试与发布命令

Windows PowerShell 下执行：

```powershell
# 1) PC 端测试（50 passed）
cd D:\orca\acg-image-tracer\pc-app
python -m pytest -v

# 2) Server 端测试（7 passed）
cd D:\orca\acg-image-tracer\server
python -m pytest -v

# 3) Android 单元测试与打包（仅改 Android 时执行）
cd D:\orca\acg-image-tracer\android-app
.\gradlew.bat :app:testDebugUnitTest :app:assembleRelease
# 产物核验（按本机 build-tools 路径调整）
# apksigner.bat verify --print-certs app\build\outputs\apk\release\app-release.apk
# aapt2.exe dump badging app\build\outputs\apk\release\app-release.apk | Select-Object -First 4

# 4) PC Windows 安装包（Inno Setup，推荐日常分发与覆盖升级）
# 若未安装 Inno Setup：winget install --id JRSoftware.InnoSetup -e --scope user
cd D:\orca\acg-image-tracer\pc-app
.\build_installer.ps1
# 固定输出至 D:\orca\acg-image-tracer\dist\AcgImageTracerPC-v<ver>-win64-setup.exe（自动清理旧版 *-setup.exe，仅留最新一版）
# 默认安装目录：%LOCALAPPDATA%\Programs\AcgImageTracerPC（免 UAC）；用户数据固定保存在 %LOCALAPPDATA%\AcgImageTracerPC

# 5) PC 便携版打包（输出到仓库外避免污染工作树）
cd D:\orca\acg-image-tracer\pc-app
python build_exe.py --distpath "$env:TEMP\acg-pc-build\dist"
# 冒烟测试打包产物
& "$env:TEMP\acg-pc-build\dist\AcgImageTracerPC\AcgImageTracerPC.exe" --smoke-test
# 压缩为 AcgImageTracerPC-v<ver>-win64.zip 并生成 SHA256SUMS.txt
Compress-Archive -Path "$env:TEMP\acg-pc-build\dist\AcgImageTracerPC" -DestinationPath "$env:TEMP\acg-pc-build\AcgImageTracerPC-v1.2.1-win64.zip" -Force
Get-FileHash "$env:TEMP\acg-pc-build\AcgImageTracerPC-v1.2.1-win64.zip" -Algorithm SHA256

# 6) 发布到 GitHub Release（独立仓库 AsCrovo/acg-image-tracer）
# 同步 acg-image-tracer/ 目录至独立克隆的 main 分支、提交并推送附注 tag v<ver>，然后：
gh release create v1.2.1 --repo AsCrovo/acg-image-tracer --title "ACG Image Tracer v1.2.1" --notes-file <notes.md> <setup.exe> <zip> SHA256SUMS.txt
```

- **PC `build_exe.py` 与 `build_installer.ps1` 产物路径**：`build_exe.py` 默认输出 `pc-app/dist/AcgImageTracerPC/AcgImageTracerPC.exe`（已 gitignore）；`build_installer.ps1` 固定将最新安装包输出至 `D:\orca\acg-image-tracer\dist\AcgImageTracerPC-v<ver>-win64-setup.exe`（`dist/` 已 gitignore），写入前自动清理旧版 `AcgImageTracerPC-*-setup.exe` 并清理 `%TEMP%` 临时构建目录。
- **安装版数据持久化与覆盖升级**：`installer/acg_image_tracer.iss` 使用固定 `AppId`（`{94B4DCB9-C486-4E41-A993-0978526DEF7D}`），`PrivilegesRequired=lowest`，默认安装至 `%LOCALAPPDATA%\Programs\AcgImageTracerPC`；安装版通过 `installed.marker` / `unins000.exe` / 安装目录识别，用户配置（`pc_config.json`）、历史库（`pc_tracer.db`）与浏览器 profile 固定存放在 `%LOCALAPPDATA%\AcgImageTracerPC`，覆盖安装或卸载重装均不删除用户数据。
- **打包清单审计**：打包与压缩前均确认目录内不含 `pc_config.json`、`*.db`、`*.sqlite`、`*_profile`、`clipboard_cache` 或个人日志。
- **发布校验清单（Release Gate）**：
  1. `pc-app` 与 `server` 的 `pytest` 全绿；若改动 Android 须跑 `:app:testDebugUnitTest :app:assembleRelease` 并核验 APK manifest 与 debug 签名指纹；
  2. 独立克隆同步时排除 `.gitignore` 列表中的所有缓存/配置/构建目录，推送 `main` 与附注 tag `v<ver>`；
  3. 用 `AcgImageTracerPC.exe --smoke-test` 验证打包产物可启动、无控制台黑框、4 个主标签页与 Orca 2 个子标签页初始化正常；
  4. `SHA256SUMS.txt` 使用小写十六进制哈希 + 双空格 + 文件名格式（兼容 `sha256sum -c`）；
  5. 确认 `D:\orca` 主仓库与发布后临时目录均干净无残留。

## 5. 常用排障速查

- **「Ascii2d 搜此图」按钮卡住**：先检查 `ui/main_window.py` 的 `_open_selected_in_ascii2d` 是否仍保留 `try/except` 与 `worker.finished` 兜底，再查是否误引了不存在的 UI 属性（历史回归：`chk_enrich_filename` vs `chk_fn_enrich`），以及 `SingleAscii2dThread._await_verify` 是否走 `wait_human_verify_event`。
- **主窗口被撑大拖不小**：运行 offscreen 脚本打印各 Tab 与 `QSplitter` 子面板的 `minimumSizeHint()`，优先定位非换行 `QHBoxLayout`、未加 `wordWrap` 的长 `QLabel`、`QComboBox` 未设 `AdjustToMinimumContentsLengthWithIcon` 或未进 `QScrollArea` 的长表单。
- **SauceNAO 限流/耗尽**：区分 30 秒短限与 24 小时日限；PC 端多 Key 用 `saucenao_api_keys` 轮换，遇限流自动暂歇并交由 Ascii2d / Trace.moe / IQDB / 搜图Bot / AnimeTrace / Copyseeker / 百度接管。
- **系统 Chrome CDP 启动失败**：确认未开启占用同一 `--user-data-dir` 的残留浏览器进程；必要时清空 `chrome_profile_dir` 即可重置为干净会话。

