---
name: desktop-ui
description: 新做或改版 Windows 桌面软件界面（pywebview + 本地 HTML/CSS/JS）时套用统一的界面方案：设计变量、组件样式、页面模板、窗口外壳（标题栏、主题、单实例、托盘）、程序图标、文案与验收规则。用于“做个桌面界面”“界面改版”“加一个设置页/列表页”“界面不好看”；不用于网页、官网、宣传图或 PPT。
---

# 桌面界面统一方案

样式、样板页和窗口外壳在本 Skill 的 `assets/`，规则在 `references/guide.md`。

## 开工前

1. 读 `references/guide.md`：技术方案、设计规则、禁用清单、验收步骤都在里面，照着做，不再和用户逐项讨论配色、组件、布局细节。
2. 新项目：把 `assets/tokens.css`、`assets/components.css` 复制进项目静态目录，按 `tokens.css → components.css → app.css` 引入；从 `assets/preview.html` 复制对应页面的结构开始写。
   窗口那一层复制 `assets/window.py`（保持文件名；标题栏只留三个按钮、跟随主题、不闪白、单实例、放行剪贴板读取、关闭收到托盘），照 `assets/app_sample.py` 的 `main()` 接入（`hide_caption` 等传 `window.native.Handle.ToInt64()`）；程序图标用 `assets/make_icon.py` 预先生成固定的 `app.ico`，不照抄样板运行时生成到临时目录的写法。规则见 guide 的“窗口外壳”“程序图标”。
   本地 HTTP 后端（令牌、CSP 响应头、注入 `data-theme` / `data-prefs`、偏好 JSON）没有样板，按 guide“技术方案”下的要点自己实现。
3. 已有项目改版：先读项目现有界面代码，布局和交互不动，只换视觉层；类名保持不变，免得牵动 JS。

依赖：pywebview、pythonnet；托盘用 pystray、Pillow。

## 只在这些情况问用户

- 换产品的品牌色。定下来后改全：`tokens.css` 三段（亮色、`@media` 暗色、`[data-theme="dark"]` 暗色）里的 `--brand*`、`--hot-bg` / `--hot-fg`、`--bubble-me`，以及 `make_icon.py` 的 `YELLOW`（见 guide“接入步骤”第 3 步）。
- 程序图标选哪个：先画三四个候选，出一张 256/64/32/16 四档、浅深两种背景的预览图让用户挑。
- 页面要新增模板里没有的布局。
- 改动会顺带改变功能或文案，不只是样式。

其余按 guide 的规则直接定，交付时说明做了哪些选择。

## 交付前

- 按 guide 的“验收”一节截图：亮色和暗色都截，宽度 1440 和 1200 都截，数据里要有未读数、长标题、失败提示。逐张看过、修完再交付。
- 动了标题栏、图标、窗口底色时，在真实窗口上用 PrintWindow 截图核对（验收第 7 步），浏览器截图看不到这些。
- 给用户看的设计稿写成本地 HTML 文件，放在项目的 `output/ui-preview/` 里。
- 在项目里改出了通用的改进，同步回本 Skill 的 `assets/`（样式和预览页一起改；窗口处理改 `window.py` 并跑本 Skill 的 `tests/`），并告诉用户。
