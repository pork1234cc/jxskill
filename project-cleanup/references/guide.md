# 项目清理

找出项目里可以删的旧构建、旧安装包、旧备份、旧日志、缓存，按每个项目自己的规则删除。只用 Python 标准库，需要 Python 3.11+。

## 文件

都在本 Skill 的 `scripts/`。

| 文件 | 用途 |
|---|---|
| `cleanup.py` | 两条命令：`scan` 扫描给出候选，`run` 按规则删除 |
| `cleanup.example.toml` | 规则样例，每个字段都有注释 |

## 两条命令

```
python cleanup.py scan --root 项目目录          # 只看不删，列出候选
python cleanup.py run --config cleanup.toml      # 只列清单
python cleanup.py run --config cleanup.toml --apply          # 真删，删完检查服务
python cleanup.py run --config cleanup.toml --apply --quiet  # 只输出一行结果，供重启、打包脚本调用
```

**scan** 把候选分成几类，并标出哪些正在被进程用（★在用）。git 跟踪的文件、含跟踪文件的目录不归入任何类别，只在概览和未归类大目录的明细里标 [git]，所以误提交的垃圾要另外用 `git ls-files` 找。取不到进程命令行时输出开头有警告，★在用 标记不可靠：

| 类别 | 认法 |
|---|---|
| 同类多版本 | 同一目录下名字只差日期时间的一组（构建目录、安装包、重启记录） |
| 构建输出 | `dist`、`build`、`.next*`、`*.egg-info` 等 |
| 数据库与备份 | `.sqlite3`、`.db`、`.bak` 文件，名字带 backup/before/rehearsal/备份 的文件和目录 |
| 未归类大目录 | 扣掉上面几类后仍有 100M 以上的目录，通常是业务数据，要看代码判断 |
| 日志 | 攒了 3 个以上或合计 1M 以上日志的目录 |
| 缓存 | `__pycache__`、`.pytest_cache`、`.ruff_cache` 等 |

`.git`、`node_modules`、虚拟环境（含 `pyvenv.cfg` 的目录）不扫描，也不会被任何规则删除；里面含有它们的目录（包括 `.git` 是文件的 worktree、子模块）也不会被整删。

**run** 读 `cleanup.toml`，字段见 `cleanup.example.toml`。规则要点：

- 每条规则匹配到的东西按修改时间新到旧排，前 `keep` 份保留；`group` 让同一版本的多个文件一起算。
- `older_than_days` 未满天数的保留；`review = true` 的只列出来不删。
- 一律保留：进程命令行里出现的、`protect_json` 从记录文件读出来的、git 跟踪的（含跟踪文件的目录也算）。
- `protect` 保护匹配的路径及其下所有东西；里面含有受保护路径的上级目录也不整删（保留并写明原因），要清里面别的东西就把规则写到更细的路径。
- dry-run 清单逐项写路径、大小、原因；`refs` 会删掉的行在“引用文件里会一起删掉的行”里预览。
- `refs` 列出的文件里引用被删目录名的行一起删掉；JSON 文件顺手去掉多出来的结尾逗号，换行符保持原样。
- 配置先整体检查再动手：字段拼错、类型不对（如 `paths` 写成字符串）、路径越出项目、`root` 不存在、正则写错，都报“配置错误”且什么都不删。
- 取不到进程命令行时，dry-run 照常出清单并给警告，`--apply` 拒绝执行。

退出码：

| 码 | 含义 |
|---|---|
| 0 | 正常（dry-run 也是 0） |
| 1 | 有删除失败 |
| 2 | 删完服务检查不通过 |
| 3 | 配置或命令行参数错误，什么都没删 |
| 4 | 取不到进程命令行，拒绝 `--apply`，什么都没删 |

## 用法

平时不用接入：规则写在临时目录（`root` 填项目绝对路径），直接运行本 Skill 的 `scripts/cleanup.py`，项目里不留文件。

只有要在项目里自动清理时才接入：

1. 复制 `cleanup.py` 到项目的 `scripts/`，照 `cleanup.example.toml` 在项目根目录写 `cleanup.toml`，保留数量按项目情况定。
2. 先不带 `--apply` 跑一遍，把清单逐条给用户确认；以后每次新增或修改规则都要重新确认，自动清理只跑确认过的规则。
3. 在重启上线、打包成功之后调用 `python scripts/cleanup.py run --apply --quiet`；前一步失败时不调用，好留着退回去用的版本。调用方按上面的退出码处理。

## 踩坑

- 在用的构建目录可能只写在环境变量里（如 Next 的 `distDir`），进程命令行看不到。要从项目的重启记录读，用 `protect_json`。
- 同一目录下名字差不多但不是同一类的东西（如不同实验的样张），scan 会标“名字不完全相同”，不要直接按版本删。
- 名字不带备份字样的数据库可能是正式库，scan 只列出来，判断交给人。
- urllib 在 Windows 会读系统代理（Clash 等），健康检查已关掉代理。
