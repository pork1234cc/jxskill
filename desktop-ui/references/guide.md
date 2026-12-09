# 桌面界面统一方案

Windows 桌面软件的统一界面方案。以后做桌面软件直接照这里来，不用再逐项讨论布局、配色和组件细节。

## 技术方案

| 层 | 做法 |
|---|---|
| 窗口 | pywebview（Windows 自带 WebView2），关闭按钮收到托盘；标题栏、主题、单实例等用 `window.py`，见“窗口外壳” |
| 后端 | Python 本地 HTTP 接口，只监听 127.0.0.1，带令牌 |
| 前端 | 原生 HTML + CSS + JS，不用构建工具、不用框架、不引 CDN，所有文件本地离线可用 |
| 安全 | 页面 CSP 为 `default-src 'self'`：HTML 里不写 `style="…"`、不写 `<style>` 和内联脚本；动态样式只能由 JS 经 `element.style.xxx` 设置；文本一律用 `textContent` 写入 |

**后端没有样板**：`assets/` 只有样式、预览页和窗口外壳，本地 HTTP 后端（令牌、CSP 响应头、注入 `data-theme` / `data-prefs`、偏好 JSON）要按下面要点在项目里自己实现：

- 监听 `127.0.0.1`、端口取 0 让系统分配；启动时用 `secrets.token_urlsafe()` 生成令牌，窗口打开的地址带上它（如 `/?t=令牌`），页面 JS 之后每个接口请求放进请求头。
- 除首页和静态文件外，接口请求都比对令牌（`hmac.compare_digest`），不对返回 403；同时校验 `Host` 是 `127.0.0.1:端口`，防 DNS 重绑定。
- 所有响应带 `Content-Security-Policy: default-src 'self'`，HTML 再加 `X-Content-Type-Options: nosniff`；静态文件只从固定目录读，拒绝 `..` 等越界路径。
- 返回 `index.html` 时把已存的主题和偏好写进 `<html data-theme="…" data-prefs="…">`（属性值做 HTML 转义，偏好是白名单过滤后的 JSON）。
- 偏好存数据目录的 JSON 文件：逐项白名单和取值校验，读改写加锁，写入先写临时文件再替换，文件坏了按默认值处理。

## 文件

都在本 Skill 的 `assets/`。

| 文件 | 用途 |
|---|---|
| `tokens.css` | 设计变量（颜色、圆角、阴影、字体），亮色和暗色两套（暗色写了两段，见“接入步骤”第 3 步）。**风格只由它决定** |
| `components.css` | 骨架与组件样式，只用 `tokens.css` 里的变量 |
| `preview.html` / `preview.css` | 全部页面模板与组件的预览，也是写新页面时照抄结构的样板。`preview.css` 只给预览页用 |
| `window.py` | 窗口外壳：标题栏只留三个按钮、标题栏跟随主题深浅、默认窗口尺寸、单实例唤醒、关闭收到托盘（`TrayWindow`）。复制进项目使用，文件名保持 `window.py`（`app_sample.py` 按这个名字导入） |
| `app_sample.py` | 窗口外壳接入样板，加载 `preview.html`：`python app_sample.py --theme dark`。接入新项目时照抄它的 `main()` |
| `make_icon.py` | 程序图标样板：一份图形生成 `app.ico` 和界面 Logo 用的 `logo.svg` |

## 接入步骤

1. 把 `tokens.css`、`components.css` 复制到项目的静态目录。
2. 页面按顺序引入：`tokens.css` → `components.css` → 项目自己的 `app.css`。项目特有的样式只写进 `app.css`，不改前两个文件；需要覆盖的地方在 `app.css` 里覆盖。
3. 换产品只改品牌色，位置要改全（漏一处会某个主题下还是黄色）：
   - `tokens.css` 共三段：`:root`（亮色）、`@media (prefers-color-scheme: dark)` 里的 `:root:not([data-theme="light"])`（跟随系统的暗色）、`:root[data-theme="dark"], .theme-dark`（强制暗色）。后两段内容要一致。
   - 每段里的品牌色变量：`--brand*` 一组（暗色段只写了 `--brand-hover`、`--brand-mark`、`--brand-soft`、`--brand-text`，`--brand`、`--brand-ink` 沿用亮色）、`--hot-bg` / `--hot-fg`（“需本人处理”标签的黑底黄字，暗色反过来）、`--bubble-me`（我方气泡）。
   - `make_icon.py` 的 `YELLOW`（图标主色），改后重新生成 `app.ico` 和 `logo.svg`，并替换页面品牌区里贴的整段 `logo.svg`（颜色写在 `fill` 里，不随 `tokens.css` 变）。
4. 从 `preview.html` 复制对应页面的结构开始写。
5. 窗口外壳：复制 `window.py`，照 `app_sample.py` 接入（见下文“窗口外壳”）。
6. 程序图标：复制 `make_icon.py` 改图形和颜色，生成 `app.ico` 与 `logo.svg`（见下文“程序图标”）。
7. 在项目里改出了通用的改进（新组件、修样式问题、窗口处理），同步回本 Skill 的 `assets/` 并更新预览页。

## 设计规则

**布局**
- 整体：左栏（224px）与画布同色，内容区是浮在灰色画布上的白色圆角面板，面板之间留 8px。
- 左栏：品牌 → 对象列表（账号、店铺等，可滚动）→ 底部功能导航。当前项是浮起的白色卡片，不加左侧竖线。
- 四种页面模板：工作台（多栏面板并排）、列表页（页头 + 说明 + 面板内标签页 / 表格 / 分页）、设置页（左侧分类 + 右侧表单面板 + 底部操作栏）、对话框。
- 设置页里的 AI 设置（接 ai-generation Skill 时）：作为左侧的一个分类“AI”，右侧表单区上下两组（文本模型、图片模型）单列排布；视觉按本方案，分类里的具体内容按 ai-generation 的 `references/guide.md`“设置页界面”。
- 窗口宽度低于 1360px 时，右侧信息栏收成抽屉；低于 760px 时上下排列。

**颜色：一种颜色只承担一件事**
- 品牌色（黄）只用于主按钮、开关打开、标签页选中短线、我方气泡。
- 选中行、选中分类一律用中性灰（`--selected`），不用品牌色。
- 红色只表示未读数、错误、危险操作、价格。
- 进度标签分四级：需本人立即处理的用实底（`.chip.hot` 黑底黄字、`.chip.bad-solid` 红底白字）；进行中用浅底（`info` / `ok` / `warn`）；未开始用描边（`outline`）；已结束用虚线（`dashed`）。
- 提示框 `.notice` 默认黄色（提醒、可恢复的情况）；任务失败、操作出错用 `.notice.bad`（红色），和红色“失败”标签保持一致。

**尺寸**
- 正文 14px，次要文字 12～13px，不小于 11px。列表标题 17px，页面标题 20px。
- 圆角：面板 12px，控件 8px，标签 6px。按钮高 32px，小按钮 28px，主操作整行按钮 36px。
- 间距按 4 的倍数取。

**文案**
- 标题、按钮、字段名能说清楚的，不再加副标题、说明和引导语。
- 只在三种地方加一句说明：操作不可逆、出错时告诉用户怎么处理、不说明就很可能操作错。
- 报错给使用者看的是怎么处理，不出现接口路径、状态码、异常名。技术细节写日志。比特浏览器的报错用 bitbrowser Skill 里的 `plain_failure`。

**状态要做全**：每个列表和面板都要有空状态、加载中、成功、出错四种状态，不能只做有数据的样子。

**交互**
- 危险操作（删除、解绑、清空）放进 `.danger-zone` 或用对话框二次确认，按钮用 `.btn.danger`。
- 需要重启才生效的设置项，标签后面加 `.tag`（“重启生效”），底部操作栏写明。
- 长标题一行省略，鼠标悬停（`title` 属性）显示全文；后缀（价格、数量）始终完整，见 `.title-line`。
- 设置页保存后出现的“重启生效”按钮和“重启服务后生效”提示，在服务重启或启动成功后自动收起，恢复原提示；重启失败时保留，方便再试。
- 翻页栏统一为：上一页 / 第 X / Y 页 / 下一页 / 每页条数（10、20、50）/ 共 N 条（单位按列表改，如“共 25 个账号”）。
- 互斥的几个选项点选即生效时用分段按钮 `.seg`（如主题）；一行末尾的几个按钮用 `.row-acts` 收成一组靠右。
- 每行一组参数的表格（如每台设备一行）用 `.table.edit`：输入框灰底无边框，像可直接改的单元格，整表不再是一格格方框。
- 开关类选项（功能打开 / 关闭）用 `.switch`，不用勾选框；勾选框只用于选中列表里的对象。
- 对话框用 `<dialog>`，布局写在里面的 `form` 或内层容器上（同 `components.css` 的 `dialog form`）。要给 dialog 本身设 `display` 时只写在 `dialog[open]` 上：写在基础规则里会盖掉浏览器“关闭的 dialog 不显示”，关掉后弹窗仍留在页面底部，看起来关不掉（2026-12-07 踩过）。

**使用教程**
- 给使用者的说明全部写在设置页“系统”分组最后的“使用教程”（`.guide` 面板）里，不另附说明文档；README 和 docs 只给开发者看。
- 写成**编号卡片**，让新手照着做就能用起来：小节用 `.group-title`（如 快速上手、常用功能、常见问题），每节一个 `<ol class="gcards">`，每张卡片 `<li class="gcard"><h4>标题</h4><p>说明</p></li>`。“快速上手”按从零到第一次跑通的顺序排。编号全篇连续，由 CSS 计数器生成，增删卡片不用改号。
- 界面上的按钮名、页面名用 `<b>` 标出，名称要和界面上一字不差；写给用户看的状态（如设备状态）要确认界面上真的有。
- 功能、默认参数、按钮名或页面名改了，同一次改动里同步改教程。

## 窗口外壳

`window.py` 提供下面这些处理，文件头列了踩坑；完整接入见 `app_sample.py`。

- **标题栏只留三个按钮**（参照 Telegram）：`hide_caption` 让系统标题栏不画图标和文字，任务栏、Alt+Tab 仍显示图标和名称。在 `window.events.shown` 里调用，参数是 int 窗口句柄：`hide_caption(window.native.Handle.ToInt64())`（`Handle` 是 .NET 的 IntPtr，直接传给 `wintypes.HWND` 会报错，样板里又用 `contextlib.suppress` 吞掉，表现为标题栏没变化；`set_title_bar_dark` 同理，见 `app_sample.py` 的 `on_shown`）。不要用空标题代替，那样任务栏也没有名称。Win11 上要三步一起用才隐藏图标（见文件头）。要在左上角显示程序名（和关闭按钮同一行）时传 `show_title=True`，只隐藏图标；窗口标题就是显示的文字，建议只写程序名、不带版本号。
- **窗口不闪白**：`create_window(background_color=…)` 传页面画布色（`CANVAS_COLORS`，与 `--canvas` 一致）。pywebview 默认白底，WebView2 画出页面前会闪一下。窗口先隐藏、载入后再显示的做法试过，仍会闪约 0.1 秒，不用。
- **标题栏跟着主题**：窗口显示时按已存主题调用 `set_title_bar_dark`；设置页切换主题后再调用一次。选“跟随系统”时，程序运行中 Windows 改了深浅色，页面靠 CSS 自动跟随，同时 JS 监听 `matchMedia("(prefers-color-scheme: dark)")` 的变化通知后端，后端用 `resolve_theme` 重读注册表并更新标题栏。
- **主题切换**：设置页“系统”分组下放“主题”，分段按钮“跟随系统 / 浅色 / 深色”，点选即生效。
- **界面记忆项存数据目录，不用 localStorage**：主题、每页条数、折叠状态等要跨次保留的设置，存到数据目录的 JSON 文件，逐项白名单校验，读改写加锁。桌面窗口每次启动端口随机，pywebview 又默认无痕模式，localStorage 重启就丢，只在浏览器里测会误以为能记住。服务端返回 `index.html` 时把保存的值写进 `<html data-theme data-prefs>`，页面第一次绘制就是所选主题，不闪系统配色。这部分没有样板，按“技术方案”下的后端要点自己实现。
- **单实例**：`claim_instance(instance_name(程序名, 数据目录))` 返回 False 时说明已有界面，它已被唤出，本次直接退出；抢到的一方在后台线程跑 `watch_show_requests(显示窗口函数, 退出事件)`。用命名互斥量，不按进程名查重：界面和后台服务常是同一个 EXE。
- **关闭收到托盘**：`TrayWindow(window, 标题, app.ico, on_quit=…)` 后 `start()`。点 × 只隐藏；托盘菜单“打开界面”（默认项，单击或双击）和“退出”。退出前要停后台服务时传 `on_quit`，返回字符串表示没停下来，窗口保持打开并提示该原因；菜单文字用 `open_label`、`quit_label` 改。
- **窗口尺寸**：`window_size(webview.screens)` 默认 1440×900，屏幕小时留边缩小，最小 1100×680。
- **右键菜单要自己画**：pywebview 非调试模式关掉了 WebView2 默认右键菜单，输入框连“粘贴”都没有。要右键操作的地方（输入框、聊天记录等）在 JS 里自绘菜单：剪切、复制用 `navigator.clipboard.writeText`，粘贴用 `navigator.clipboard.read()`，文字用 `document.execCommand("insertText")` 插入（可 Ctrl+Z 撤销）。点菜单时输入框会失焦，剪切前要用 `setSelectionRange` 把选区设回再删除。读剪贴板默认每次弹 WebView2 权限询问，在 `window.events.loaded` 里调用一次 `allow_clipboard_read(window.native)` 放行。

## 程序图标

- 自己设计，**不和平台官方撞**：不用官方的标志、字标、吉祥物和主色底组合。例如平台官方是黄底加专属字标，自己的工具就用深色底，黄色只用在对话气泡上，也不用官方的图形和字。
- 图形简单，16 像素下仍能认出（预览时 256、64、32、16 四档在浅色、深色背景上各看一遍）。
- 用 `make_icon.py` 生成：`app.ico` 含 16～256 像素九档；`logo.svg` 整段贴进 `index.html` 品牌区，替换 `.logo`。改图形只改脚本，两份重新生成。
- `app_sample.py` 运行时把图标生成到临时目录，只为样板自带图标；接入项目时先用 `make_icon.py` 生成固定的 `app.ico` 放进项目资源目录，窗口、托盘、打包都用这一份，不在运行时生成。
- 一个图标用在四处：EXE 文件（PyInstaller `--icon`）、任务栏与 Alt+Tab（`webview.start(icon=…)`，源码运行时也不再显示 python.exe 图标）、托盘（Pillow 打开 `app.ico`，设 `size = (64, 64)` 后转 RGBA 交给 pystray）、界面左上角 Logo。
- 仓库的 `.gitattributes` 如果按目录把文件设成 `text eol=lf`，要加 `*.ico binary`、`*.png binary`，否则图标会被当文本改换行而损坏。

## 禁用清单

以下做法容易让界面一看就是 AI 做的，统一不用：
- 标题上面加一行全大写小标签
- 内容不是序列却加 01 / 02 / 03 编号
- 按钮文字后面带“→”
- 用 emoji 当图标（图标一律用内联描边 SVG，线宽 1.7）
- 圆角卡片配左侧彩色竖条
- 紫色渐变、霓虹发光、玻璃拟态
- 衬线标题字体（统一用 `--font`，即微软雅黑 UI 等系统字体）

## 验收

改完界面必须截图看过才算完成：

1. 用模拟数据启动真实服务（不要用真实账号），比特浏览器地址设成 `http://127.0.0.1:1`，避免碰到真实比特。
2. 用 Playwright 驱动本机 Edge：`p.chromium.launch(channel="msedge")`。本机有 Edge 时不用另下载 Chromium。项目环境里没装 Playwright 时，不用为截图去装：启动无头 Chrome `--headless=new --remote-debugging-port=9333`，用 Node 22 自带的 `WebSocket` 连 `http://127.0.0.1:9333/json/list` 里页面的 `webSocketDebuggerUrl`，发 `Runtime.evaluate`（点按钮、读文字）、`Emulation.setDeviceMetricsOverride`（改宽高）、`Page.captureScreenshot`（截图），三四十行脚本就够。
3. 亮色、暗色各截一套（`new_page(color_scheme="dark")`），宽度至少截 1440 和 1200 两种。
4. CSP 不允许 `unsafe-eval`，`page.wait_for_function("字符串")` 会报错，改用 `wait_for_selector("#id:not(:empty)")`。
5. 逐张看截图，找出最难看的三处修改后再截，直到挑不出问题。
6. 有未读数、长标题、失败提示的数据都要造出来看，不能只看理想数据。
7. 窗口外壳（标题栏、图标、窗口底色）要在真实窗口上看，浏览器截图看不到这些：运行 `app_sample.py`（项目里则用临时数据目录从源码启动窗口），用 EnumWindows 找类名以 `WindowsForms10` 开头的新窗口，再用 `PrintWindow(hwnd, …, 2)` 截图，浅色和深色主题各一次；任务栏图标截屏幕底部。不能用 `FindWindowW(None, 标题)` 找窗口：资源管理器有同标题的代理窗口。EXE 在终端后面抢不到前台，所以用 PrintWindow，不用屏幕截图。
   - venv 的 `Scripts\python.exe` 是启动器，窗口在子进程里：按进程号找窗口时要遍历整棵子进程树（`Win32_Process` 按 `ParentProcessId` 往下找），结束时也按树结束，但不要结束 `adb.exe` 这类其他程序共用的服务进程。
   - PrintWindow 截到的窗口四周约 7px 灰边是不可见的缩放边框，屏幕上看不到，不用改。
   - 截图、启动用的 .ps1 脚本含中文时要存成 UTF-8 带 BOM：Windows PowerShell 5.1 把不带 BOM 的脚本按 GBK 读，开头的中文注释会把下一行 `param(...)` 吞掉，参数全空。
8. 对话框验收要看关闭后是否真的不显示：`getComputedStyle(dlg).display` 应为 `none`，不能只看 `dlg.open`（样式盖掉默认隐藏时 `open` 已是 false，弹窗还在）。
9. 打包后的 EXE 也要能点界面验证：启动前设环境变量 `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9334`，WebView2 就会开调试端口，用第 2 步的 DevTools 脚本连 9334 即可操作 EXE 里的真实页面（只在测试时设，别写进程序）。
