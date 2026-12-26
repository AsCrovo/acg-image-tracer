# ACG Image Tracer（二次元图片溯源工具）

跨平台（**Android + Windows PC + 可选 AI 服务端**）二次元插画 / 番剧截图 / 漫图溯源与自动归档套件，聚焦低流量、高速直出、多引擎协同与 AI 深度考据。

**当前版本：`v1.3.0`**（PC 端 / Android 端 / 服务端全面安全加固、体验与视觉升级及 URL 直链粘贴搜图版） · [下载最新版本](https://github.com/AsCrovo/acg-image-tracer/releases/latest)

## 模块结构

- [`android-app/`](android-app)：原生 Android 应用（Kotlin + Jetpack Compose + Material 3 + JSch），全部基于 Android 标准系统接口实现，兼容各品牌机型。
- [`pc-app/`](pc-app)：Windows PC 端批量处理桌面程序（Python + PySide6 + Playwright），支持拖入文件夹批量搜图、安全归档、Orca CLI 协同，以及打包无终端窗口的独立 `.exe`。
- [`server/`](server)：可选的自建 FastAPI + SQLite AI 辅助溯源后端（支持 OpenAI 兼容网关 / Google GenAI 接口及出站代理），内含可独立调用的 `tracer_core` 与 `tracer_cli.py`。

---

## 下载安装

前往 [Releases](https://github.com/AsCrovo/acg-image-tracer/releases) 页面下载。本次 `v1.3.0` 同步更新 Windows PC 端、Android APK 与可选自建服务端：

| 文件 | 适用平台 | 说明 |
|:--|:--|:--|
| `AcgImageTracerPC-v1.3.0-win64-setup.exe` | Windows 10 / 11 (x64) | **推荐**：标准 Windows 安装包（简体中文向导，免 UAC 管理员弹窗），默认安装至 `%LOCALAPPDATA%\Programs\AcgImageTracerPC`，支持自定义路径、开始菜单/桌面快捷方式、覆盖升级与标准卸载。 |
| `AcgImageTracer-v1.3.0-android.apk` | Android 8.0+（`minSdk 26`） | **沿用 debug 签名**，可原地覆盖安装，本地历史、收藏与设置完整保留。 |
| `SHA256SUMS.txt` | 通用 | `v1.3.0` 发布产物的 SHA-256 校验值。 |

校验完整性：

```powershell
# Windows PowerShell
Get-FileHash .\AcgImageTracerPC-v1.3.0-win64-setup.exe -Algorithm SHA256
Get-FileHash .\AcgImageTracer-v1.3.0-android.apk -Algorithm SHA256
```

```bash
# macOS / Linux
sha256sum -c SHA256SUMS.txt
```

> **关于签名**：自 `v1.1.0` 起 Android Release APK 复用 debug 签名配置（`signingConfig = signingConfigs.getByName("debug")`），保证 release / debug 两种构建的 `applicationId` 与签名身份一致，**可原地覆盖升级而不丢失本地数据**。`v1.3.0` 继续沿用同一签名，证书 SHA-256 固定为 `62346eb743643b20fc5b6ea3a715eb1c8ec0dbd56d66ce5fa0eb86e692d16db8`。

---

## 核心特性

### 1. Android 端（[`android-app/`](android-app)）
- **通用系统分享与文档直选**：支持系统相册 / 截屏悬浮窗分享直达（`ACTION_SEND` / `ACTION_SEND_MULTIPLE`），以及内置 `OpenMultipleDocuments` 文件/相册选图（保留原始文件名）。
- **文件名极速识别 + 轻量元数据补全**：自动识别 `151703767_p0.png`、`pid_`、`drawn_by_`、`yande.re`、`Konachan`、`danbooru`、`gelbooru`、`safebooru`、`twitter/x` 及 32 位 MD5；命中高置信度文件名时优先展示出处卡片并暂停网页搜图以省电省流，同时后台轻量补全画师/作品/角色信息（可在设置关闭）。
- **13 个内置搜索引擎站源**：默认开启 7 路后台并行 WebView（SauceNAO、Ascii2d、Google 识图、Yandex、Trace.moe、搜图Bot、AnimeTrace），并按需提供 E-Hentai、Copyseeker、百度识图、IQDB、3D IQDB 与必应识图懒加载切换；内置区域裁剪重搜与 SauceNAO 限额耗尽提示。
- **高清原图直下、字段一键复制、Pixiv/X 账号联动与本地历史 / 画师收藏**：支持直接解析并下载 Danbooru / Safebooru / Yande.re / Konachan / Gelbooru / Pixiv 原图至系统相册 `Pictures/AcgImageTracer`；针对搜到或文件名识别到的 **作品 PID / 作者 ID / 画师用户名** 提供独立一键复制按钮，对 **Danbooru / Safebooru / Gelbooru** 来源自动抓取出对应帖内的原始出处链接（Pixiv / X）；支持在设置中网页登录或导入会话 **联动 Pixiv 与 X 账号**，识别作者后直接检测是否已关注并在应用内一键关注 / 确认取关；点击 Pixiv / X 等出处链接（及内置网页内跳转）优先直接唤醒 **Pixiv Viewer / PixEz / Shaft / X** 等已安装的本地客户端；自动将所有溯源结果存入本地 SQLite 历史记录（含 360px 缩略图、星标保留与**清理未星标二次确认防误触弹窗**）。
- **可选远程 AI 考据与按需 SSH 隧道**：平时 0 后台连接；点击「AI 溯源」后按需通过内置 SSH 隧道（或直连/本地转发端口）唤醒服务端 Flash 快筛 / Pro 联网深搜；内置 VPN/本地代理检测，防止开梯子时误走服务器中转流量。

### 2. PC 端（[`pc-app/`](pc-app)）
- **四级加速管道与 9 路快速引擎**：文件名直出 + 轻量元数据补全 → PNG/WebP 本地 AI 生成参数识别 → SHA-256 / dHash 感知哈希相似图去重与 SQLite 断点缓存 → 两阶段批搜（SauceNAO / Ascii2d / Trace.moe / IQDB / Google Lens / Yandex 及基于 `PicImageSearch` 集成的 E-Hentai / Copyseeker / 百度识图 + Playwright 浏览器补搜）；第二阶段支持 Ascii2d `color + bovw` 双检索，并支持一键「重跑疑似/未找到」保留已确定缓存。
- **Ascii2d 系统浏览器直连（CDP）**：第二阶段的 Ascii2d 默认改为**调用你自己的 Chrome / Edge**（可指定可执行文件与独立 `--user-data-dir` 配置目录，通过 `--remote-debugging-port` + CDP 接管标签页），程序只负责上传图片、等待结果页并回读 `color` / `bovw` 结果，单张耗时约 4–7 秒；**不注入反检测脚本、不伪装指纹、不自动点击或破解人机验证、不复用验证 Cookie** —— 万一站点弹验证，只把窗口切到前台由你本人点一次，之后配置目录里的正常会话会持续生效。设置页可开关该直连、浏览选择浏览器路径与 profile 目录（删掉目录即可重置）。
- **缩略图 dHash 二次视觉复核**：对中低置信度或泛化结果自动拉取缩略图计算感知 dHash，视觉一致自动提权命中，构图不符自动过滤误判。
- **SauceNAO 多 API Key 轮换、限流暂歇与耗尽告警**：支持配置多个 SauceNAO API Key，自动区分 30 秒短限与 24 小时日限；遇到速率限制立即暂时停用 SauceNAO（冷却后自动恢复，也可在界面一键手动暂停/恢复本批 SauceNAO），不阻塞其他引擎并支持实时逐张流式刷新、多维度排序与横向滚动审阅。
- **Ctrl+V 剪贴板粘贴与 Windows 右键菜单**：支持 `Ctrl+V` / 按钮粘贴剪贴板截图或图片直链立即搜图；设置页支持一键安装/卸载当前用户（HKCU，免管理员权限）Windows 资源管理器右键菜单，单图右键 `--auto-start` 自动开搜。
- **高清原图安全替换、账号关注联动与标准元数据无损写回**：支持对 **PID / 作者 ID / 用户名** 一键分字段复制、自动解析 **Danbooru / Safebooru / Gelbooru** 条目的原始 Pixiv / X 出处链接；支持 **联动 Pixiv / X 账号**（网页登录或粘贴本机 `PHPSESSID`），在详情面板直接检测作者是否已关注并一键关注 / 取关；并支持解析下载各站原图，可选将低清原图备份至 `_replaced_backup/` + 生成 `undo_replace.ps1` 后安全替换；归档时可选将画师、标题、作品/角色与出处链接无损写入标准 PNG `iTXt`/`XMP`、JPEG `EXIF+XMP`、WebP `RIFF EXIF+XMP`（仅标准通用元数据，不绑定专有图库格式）。
- **安全确定性归档与 Orca CLI 协同**：按来源作品/画师归类，支持「复制 / 移动（自动生成 PowerShell 一键撤销脚本）/ 仅生成文档报告」，生成离线 HTML 画廊与 Markdown/CSV 清单，支持调用本机 Orca Agent 并提供 `build_exe.py` 打包独立 `AcgImageTracerPC.exe`。

### 3. 自建 AI 服务端（[`server/`](server)）
- FastAPI + SQLite dHash 相似缓存 + Flash 结构化快筛（OCR/角色）+ Danbooru/Trace.moe 确定性反查 + Pro Search-Grounding 深搜 + 多 Key SauceNAO 应急中转。

---

## v1.3.0 新特性

### 新增功能：粘贴图片 URL 直链搜图（PC & Android）

- **PC 端**：在「输入路径」框直接粘贴 `http://` / `https://` 图片直链后回车或点「开始批量溯源」，或剪贴板含图片链接时直接点「📋 粘贴图片」/ `Ctrl+V`，程序自动安全拉取到本地缓存并立即开搜（带 SSRF 内网/回环 IP 拦截、重定向逐跳校验、30MB 体积上限、`Content-Type: image/*` 与图片头验证、常用图床 `Referer` 自动适配）。
- **Android 端**：首页新增「粘贴图片链接」按钮与弹窗（打开时自动识别剪贴板图片链接并拉取），全程流式写入私有缓存（30MB 上限、SSRF 拦截、`Content-Type` 校验与常用 `Referer`），拉取后立即进入多引擎并行搜图。

### 安全与稳定性修复（全部 P0）

- **PC 端**：详情面板 `QTextBrowser` HTML 转义与 `http/https` scheme 过滤；回滚脚本 `undo_organize.ps1` / `undo_replace.ps1` 改为单引号 + `-LiteralPath`（修复 `[pixiv]` 通配符失效与命令注入）；移除托管 Chrome `--remote-allow-origins=*`；统一配置写入路径并改为原子替换（损坏自动备份 `.corrupt.<ts>`）；修复 Ascii2d 将 X/Twitter 主页误判为原帖命中（要求 `/status/<id>`）。
- **Android 端**：关闭 `allowBackup` 与全局明文 HTTP（`network_security_config.xml` 仅对 `127.0.0.1`/`localhost` 放行 SSH 隧道）；新增 `CredentialVault`（Android Keystore AES-256-GCM 加密 SSH 凭据/Token/`PHPSESSID`/SauceNAO Key，平滑兼容旧明文）；`ParallelWebViewPool` 关闭 `allowFileAccess` 并为 JS Bridge 增加站点域名门控、外链跳转增加手势检查；`OriginalImageDownloader` 改为 64KB 流式写入 MediaStore 并校验 `Content-Type` 与体积上限防 OOM。
- **Server 端**：`verify_auth` 改用 `hmac.compare_digest` 并对非回环地址强制要求 `TRACER_API_TOKEN`；上传读图改为 64KB 分块上限防 300MB 内存 OOM；`deploy_server.sh` 默认不再打印明文 Token；`search_saucenao_relay` 精确区分 30 秒短限流与 24 小时日限，API Key 冷却键改 SHA-256 摘要。

### 体验、性能与视觉升级（全部 P1）

- **PC 端**：快速引擎网络/代理异常自诊断提示（不再静默全批变未找到）；`PcTracerStore` 开启 WAL/`busy_timeout`、两段式 dHash 缓存查询、SQL 预筛选与批量删除；`_read_orca_reply()` 异步化不阻塞主界面；`DARK_STYLE` 补齐 `:disabled` 与 `QToolTip`，修复浅色禁用态已勾选白勾隐身，关注按钮支持状态配色；结果表与历史表启用交替行色、中文化彩色分级徽章与相似度色阶；预览图适配 HiDPI `devicePixelRatio` 与窗口缩放，加入 LRU 缓存与 `Ctrl+O` / `M` / `U` / 双击打开原出处快捷键；缩略图复核补 `Referer` 与 2MB 体积上限；批搜复用共享 `httpx.AsyncClient` 连接池；批搜占用 CDP 时推迟后台 X 关注检测防冲突；JPEG/WebP 元数据原子写回、PNG 保留 `icc_profile`/`dpi`；高清原图下载支持透传 Pixiv `PHPSESSID`。
- **Android 端**：提升顶栏按钮触控热区并在 Tab 下方增加细进度条；历史缩略图生成补齐 EXIF 方向校正，列表改用 Coil `AsyncImage` 缓存；高清原图解析支持透传 Pixiv `PHPSESSID`；`AiAssistBottomSheet` 集成轻量 Markdown 渲染器（告别裸 `**`）；新增 `values-night/themes.xml` 消除暗色冷启动白闪；首页增加历史记录快捷入口按钮。
- **Server 端**：`TraceCache` 开启 WAL、两段式 dHash 查找并新增 5000 条自动淘汰；PIL 哈希与图像压缩移入 `asyncio.to_thread` 避免阻塞事件循环。

### 质量声明

- **PC 端单元测试**：`50 passed`（含 v1.3.0 安全、评分、URL 校验与 UI 隔离回归测试）。
- **服务端单元测试**：`7 passed`（含 30s 短限、Fail-Closed、流式 413 限额与缓存淘汰测试）。
- **Android 端**：`37 passed`（`SourceAppContractTest` 12 + `TracerCoreLogicTest` 25，含 URL 校验与 Referer 测试）；`versionName='1.3.0'`、`versionCode='4'`，沿用 debug 签名可覆盖升级。

## v1.2.2 新特性

### Windows PC 端

- **统一浏览器复用架构（优先接管已有 Chrome / Edge 远程调试）**：
  - 自动读取 Chrome / Edge 用户目录下的 `DevToolsActivePort`（兼容 Chrome 136+ / 159 内置 `chrome://inspect/#remote-debugging`：`/json/version` 返回 404 时改用 TCP 存活探测并直连 `ws://127.0.0.1:<port><ws_path>`），也支持手动填写自定义 CDP 地址。
  - **严格安全护栏**：接管已有浏览器时**绝不关闭外部浏览器、默认上下文或已有标签页**，每次操作仅新开自有标签页并在完成后关闭该标签页；设置页被动检测不触发 Playwright 弹窗授权。
  - **全量统一接入**：Pixiv / X 浏览器登录（已有浏览器含有效 Cookie 时直接秒提取并验证，无需新开登录页）、X 关注检测/关注/取关、Ascii2d 批搜与单图搜图、Google Lens / Yandex 补搜全部接入同一管理器；未开启远程调试或连接失败时自动优雅回退到**单一统一专属配置目录 `browser_profile`**（合并原 3 个割裂目录）。
  - 设置页新增「优先复用已开启远程调试的 Chrome / Edge」「CDP 地址」与「检测调试端口」按钮及说明。
- **修复账号联动 UI 显示与按钮错位**：
  - 修复 `Pixiv / X 账号联动` GroupBox 标题未转义 `&` 被 Qt 当作助记符吞字的问题（改为「与」）。
  - 修复 `Pixiv 状态:` 折行文字上下裁切（移入 `pixiv_panel` 的 `QVBoxLayout`，与 X 面板一致），并顺手修复 Orca 页 `handoff_hint` 在 `QFormLayout` 中宽度被压窄的隐患。
  - 拆分 Pixiv 与 X 各自独立的「✅ 我已完成浏览器登录，保存」和「取消登录」按钮，点击哪个平台登录仅在该平台行下方显示。
- **版本常量**：`pc-app/core/config.py` `APP_VERSION` 递增为 `"1.2.2"`。

## v1.2.1 新特性

### Windows PC 端

- **修复「Ascii2d 搜此图」永久卡在「⏳ Ascii2d 搜图中...」**：
  - 修复 `_open_selected_in_ascii2d` 读取不存在属性 `self.chk_enrich_filename`（应为 `self.chk_fn_enrich`）导致的同步 `AttributeError`，异常发生在线程启动前使按钮永远禁用。
  - 修复 `SingleAscii2dThread` 与 `BatchWorkerThread` 人机验证等待路径使用 `asyncio.to_thread(event.wait)` 无超时的问题：新增可取消、带超时的 `wait_human_verify_event`，避免页面轮询器胜出或取消后 `asyncio.run` 退出时死锁在 `shutdown_default_executor`。
  - 增加启动异常兜底、`finished` 信号兜底、防重入与 `done_signal` 单次发射保护；搜图期间切换选中图片不再覆盖用户当前查看项。
- **优化主窗口最小尺寸与自适应缩放**：
  - 引入可换行与垂直居中的 `FlowLayout` / `make_flow_row`，为设置页、详情面板及 Orca 参数子页添加 `QScrollArea`，为组合框与标签设置合理 `SizeAdjustPolicy` / `wordWrap`。
  - 主窗口最小尺寸由 `1686×1446` 降至 **`617×518`**，可舒适缩放到 `860×560` 及更小且不重叠裁切，默认启动尺寸仍为 `1240×820`。
- **版本常量**：`pc-app/core/config.py` 新增 `APP_VERSION = "1.2.1"`，窗口标题同步显示版本号。

### 质量声明

- **PC 端单元测试**：`43 passed`（新增人机验证等待/轮询胜出/超时、单图 Ascii2d 状态机与切图、主窗口最小尺寸回归测试）。
- **服务端单元测试**：`4 passed`。
- **Android 端 / 服务端**：本版本无代码改动，Android 继续使用 `v1.2.0` APK（`versionCode 3`，同一 debug 签名）。

## v1.2.0 新特性

### Android 端

- **SauceNAO API Key 获取引导与配置**：新增 `SauceNaoSettings`（持久化到 DataStore）与 `SauceNaoKeySupport`（共享获取步骤、官方链接、Key 规范化与内置 SauceNAO 站源的 `api_key` 注入）。设置页新增「🔑 SauceNAO API Key」卡片，支持粘贴保存、从剪贴板导入、一键打开 SauceNAO API 页面与账号页；首页未配置 Key 时显示获取引导卡片；站源管理与限额提示也会指向设置。未配置时继续使用网页匿名额度。
- **搜索站源与 WebView 细节同步**：主界面改为把注入 Key 后的**启用站源**同步给 `ParallelWebViewPool`，确保配置 SauceNAO API Key 后 WebView 使用带 `api_key` 的新地址与隐藏字段；SauceNAO 日限 / 30 秒限流提示文案同步引导用户到「设置」填入免费 API Key 提升额度。

### Windows PC 端

- **SauceNAO API Key 获取引导**：设置页「SauceNAO API Keys」输入框下方新增获取步骤、额度提示与「🌐 打开 SauceNAO API 页面获取 Key」「注册 / 登录账号」按钮；限额告警横幅新增「去浏览器获取 API Key」一键跳转；未配置提示文案更清晰（多 Key 轮换等既有能力保持不变）。

### 自建 AI 服务端

- `deploy_server.sh` 与 `tracer_core/config.py` 补充 SauceNAO API Key 的获取步骤与免费账号额度说明（每 30 秒及每日请求限制）。

### 质量声明

- **Android 单元测试**：新增 SauceNAO Key 引导与 multipart `api_key` 注入测试，全部通过。
- **PC 端单元测试**：新增 SauceNAO 引导文案与系统浏览器跳转 smoke 测试，全部通过。
- **APK Manifest 核验**：`versionName='1.2.0'`、`versionCode='3'`，与 `v1.1.0` 同签名（debug 签名），可直接覆盖安装。

## v1.1.0 新特性

### Android 端

- **Booru 溯源元数据补全**：`FilenameMetadataEnricher` 新增 **Gelbooru / Moebooru** 帖子 HTML 解析（`li` 区块、`href` 属性、tag 查询），使**没有 Source 字段**的 booru 帖子也能解析出原始 X / Pixiv 出处；`WebResultExtractor` 的出处解析从 Danbooru / Safebooru 扩展到 **Gelbooru、Yande.re、Konachan**，并修复「未解析的文件名线索把已识别的网页结果压掉」的问题；`SocialFollowModels` 在无 Source URL 时把 `Twitter @handle` / `X @handle` 画师标签识别为可关注目标。
- **浅色 / 深色主题模式**：新增 `AppThemeMode`（跟随系统 / 浅色 / 深色）并持久化到 DataStore，设置页新增主题选择卡片。
- **WebView 上传前条件门控**：从 `ParallelWebViewPool` 中抽出 `WebSearchDispatchPolicy`，统一管理**上传令牌、导航过滤与同步门控**；`WebViewUploadScripts` 把上传令牌带入注入脚本，确保图片在正确的页面上下文里上传，避免竞态导致的空搜。
- **接收 PhotoSweep 跨 App 联动及顶部一键返回**：新增 `util/SourceAppContract`，以纯逻辑校验 `EXTRA_ORIGINAL_FILENAME`（只取最后一段路径、剥离路径穿越与控制字符、空值拒绝）并解析 `EXTRA_SOURCE_APP`。`ShareImageIngestor` 在单图 `ACTION_SEND` 时**让发送方的原始文件名优先于 resolver 的 `DISPLAY_NAME`**，使 `151703767_p0.png` 穿过 FileProvider URI 后依然完整，本地解析器可瞬间命中；多图分享与无该 extra 的场景行为完全不变。顶部新增一条**「返回整理器」**细条，仅在来自 PhotoSweep 时显示，点击通过结束 tracer 任务回到 PhotoSweep（若其任务已不存在则将其带回前台）。
- **Release 沿用 debug 签名，支持覆盖安装**：release 与 debug 构建签名身份一致，可原地升级而不丢失本地数据。
- Manifest 新增 `<queries><package android:name="com.photosweep" /></queries>`，让 Android 11+ 能正确探测 PhotoSweep 是否仍在安装。

### Windows PC 端

- **Booru 原图与出处解析扩展**：`filename_parser` 新增 **Gelbooru / Moebooru** HTML 解析（tag 提取、命名空间标签、source 链接规范化），与既有 Danbooru 路径并行；`batch_engine` 把出处补全的正则从 Danbooru / Safebooru 扩展到 **Gelbooru、Yande.re、Konachan**，并统一走 `enrich_booru_post_url`。
- **本地历史管理与主题切换**：`store` 新增完整历史管理 API——整批与单项星标、备注、删除批/项、清理已缺失文件、清空缓存、重跑重置与导出；界面新增**历史标签页**与**日间 / 夜间主题切换**，并支持高清下载、社交账号关注操作、单图 Ascii2d 查图与 Orca 刷新/派发线程。`config` 新增 `theme_mode` 设置，主窗口扩展为四个标签页，传入命令行路径时不再自动加载最近历史。
- **通过 CDP 接管用户真实 Chrome 运行 Ascii2d 搜图**：Ascii2d 第二阶段不再默认启动 Playwright 自带的 Chromium，而是**接管你自己的 Chrome / Edge**——可指定可执行文件与独立 `--user-data-dir` 配置目录，通过 `--remote-debugging-port` + CDP 附加到真实浏览器标签页，程序只负责上传图片、等待结果页并回读 `color` / `bovw`。**不注入反检测脚本、不伪装浏览器指纹、不自动点击或破解人机验证、不复用验证 Cookie**：遇到验证只把窗口切前台由你本人操作一次，之后该配置目录里的正常会话持续生效。`.gitignore` 同步忽略 CDP Chrome 配置目录与 `dist_staging` 输出。

---

## 快速开始

### 〇、可选：获取并配置 SauceNAO API Key

SauceNAO 不填 API Key 也能使用网页匿名额度，但额度较少、容易触发「30 秒频次限制 / 今日额度已用尽」。注册免费账号并填入 API Key 可以提升额度（PC 端与自建服务端还会在多个 Key 之间自动轮换）：

1. 打开 [SauceNAO 账号页](https://saucenao.com/user.php)，没有账号先 **Register** 注册并登录；
2. 登录后打开 [SauceNAO API 页面](https://saucenao.com/user.php?page=search-api)，复制页面上显示的 **API Key**（一串字母数字）；
3. 把 API Key 填入软件：
   - **Android 端**：右上角「设置」→「SauceNAO API Key」卡片粘贴并保存（同一卡片内提供「打开 SauceNAO API 页面」「注册 / 登录账号」「从剪贴板粘贴」与展开式获取步骤；首页在未配置时也会显示获取引导卡片）；
   - **PC 端**：「3. 引擎与代理设置」→「SauceNAO API Keys」粘贴后保存（支持每行一个或用逗号分隔多个 Key；输入框下方有获取步骤与「🌐 打开 SauceNAO API 页面获取 Key」按钮，限流告警横幅中也可一键跳转）；
   - **自建服务端**：在 `/var/lib/acg-tracer/.env` 中设置 `SAUCENAO_API_KEYS=<key1>,<key2>`（或 `SAUCENAO_API_KEY`）后重启 `acg-tracer.service`。

> **额度提示**：免费账号存在 **每 30 秒的短时频次限制** 以及 **每日请求总额度**（常见口径约为每 30 秒 4 次、每日 100 次，具体以 [API 页面](https://saucenao.com/user.php?page=search-api) 与账号当前显示为准）。额度耗尽后 SauceNAO 会暂时不可用，本软件会自动切换其他引擎（Ascii2d / Google / Yandex / Trace.moe 等）或稍后重试；请勿把 API Key 提交到公开仓库或分享给他人。

### 一、Android 端编译安装

```bash
cd android-app
./gradlew :app:testDebugUnitTest :app:assembleDebug
```

生成的 Debug 安装包位于：`android-app/app/build/outputs/apk/debug/app-debug.apk`。
安装到手机后即可直接使用本地并行搜图与文件名识别；如需连接自建 AI 服务端，在右上角 **「设置」** 填入服务器 IP / 域名、SSH 凭据（推荐默认按需 SSH 隧道）与 `TRACER_API_TOKEN` 即可。

### 二、PC 端运行、构建安装包与打包 `.exe`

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

一键构建标准 Windows 安装包（Inno Setup，推荐）：

```powershell
# 若尚未安装 Inno Setup 6：
winget install --id JRSoftware.InnoSetup -e --scope user

cd pc-app
.\build_installer.ps1
```

脚本会自动执行：PyInstaller 打包 → 隐私清单审计 → `--smoke-test` 校验 → Inno Setup 编译，并将最新安装包固定输出到：

`D:\orca\acg-image-tracer\dist\AcgImageTracerPC-v<version>-win64-setup.exe`

写入新包前会自动清理该目录下旧版本的 `AcgImageTracerPC-*-setup.exe`（`dist/` 已在 `.gitignore` 中排除），确保本地只保留最新一版方便直接双击安装。

> **覆盖安装与数据持久化**：安装包固定 `AppId`，后续版本直接双击新 `Setup.exe` 即可识别并覆盖替换旧程序（无重复卸载项/快捷方式）；默认免管理员安装到 `%LOCALAPPDATA%\Programs\AcgImageTracerPC`。**用户配置（`pc_config.json`、SauceNAO Key）、SQLite 历史库（`pc_tracer.db`）与浏览器会话目录均安全存放在 `%LOCALAPPDATA%\AcgImageTracerPC`**，覆盖升级或卸载重装均不会被清空或覆盖（若检测到旧安装目录内有遗留数据，首次启动会自动安全迁移且不覆盖现有数据）。

打包为无控制台窗口的便携版 `.exe`（默认 `pc-app/dist/AcgImageTracerPC/AcgImageTracerPC.exe`）：

```bash
cd pc-app
pip install pyinstaller
python build_exe.py
```

可用 `--distpath <目录>` 把产物输出到仓库之外，避免污染工作树：

```bash
python build_exe.py --distpath %TEMP%\acg-pc-build\dist
```

### 三、可选：自建 Linux AI 服务端部署

将 `server/` 目录上传至任意 Ubuntu/Debian 服务器后运行一键部署脚本：

```bash
scp -r ./server user@<YOUR_SERVER_IP>:/tmp/acg-tracer-src
ssh user@<YOUR_SERVER_IP> "cd /tmp/acg-tracer-src && bash deploy_server.sh"
```

脚本会安装至 `/opt/acg-tracer`、配置仅监听 `127.0.0.1:8090` 的受限内存 `acg-tracer.service`（匹配手机端模式 A 按需 SSH 隧道，无需暴露公网端口），并在 `/var/lib/acg-tracer/.env` 中生成随机 `TRACER_API_TOKEN`（可按需配置 `AISTUDIO_API_KEY`、`TRACER_OUTBOUND_PROXY` 与多组 `SAUCENAO_API_KEYS`）。

---

## 与 PhotoSweep 联动

PhotoSweep（[`AsCrovo/PhotoSweep`](https://github.com/AsCrovo/PhotoSweep)）整理相册时，底栏与长按菜单提供**「图片溯源」**按钮，会把当前照片连同原始文件名通过标准 `ACTION_SEND` 交给本应用。两者之间**没有任何共享模块或依赖**，只靠 Intent 通信，因此各自独立发布、独立授权。

收到联动请求后，本应用顶部会出现**「返回整理器」**细条，溯源完成即可一键回到 PhotoSweep 继续整理。

---

## 隐私说明

- 本应用需要联网（`INTERNET` / `ACCESS_NETWORK_STATE`）以调用搜图站点、下载原图与可选的 AI 服务端，这是其功能前提。
- **仓库与发布包中不包含任何个人数据**：不含浏览器配置目录（如 `ascii2d_chrome_profile`）、不含用户历史数据库（`*.db` / `*.sqlite`）、不含 API Key / Cookie / 会话文件、不含运行日志。上述路径均已在 `.gitignore` 中排除，Release ZIP 打包时亦经过逐文件清单审计。
- 你自己的 `pc_config.json`（含 SauceNAO Key 等）与历史库只存在于本机运行目录，不会随发布包分发。
