# antigravity-statusline

[English](./README.md)

面向 **Antigravity CLI（`agy`）** 的单文件零依赖 Python 3 状态栏脚本。脚本从 `stdin` 读取 `agy` 传入的会话 JSON，向 `stdout` 输出 2～3 行状态栏，展示当前模型、上下文已用量、订阅档位、Linux 宿主机内存、多配额池剩余进度条及重置时间，以及当前会话目录与分支。

## 效果预览

宽终端（`>= 150` 列，中文模式 `--lang zh`；`RAM` 为宿主机实时内存）：

```text
Gemini 4 Neon (XHigh)  │  ctx ━━────── 已用28% 292k/1.0M  │  Ultra 剩25天(12-25)  │  RAM 15% 4.4/29G
▸ Gemini  5h ███████░ 剩91% ↻1h57m · 周 ████████ 剩97% ↻6d20h  │  ▹ Claude/GPT  5h ███████░ 剩90% ↻3h32m · 周 ████████ 剩95% ↻6d22h
~/projects/antigravity-statusline  │  git:main*
```

宽终端（`>= 150` 列，英文模式 `--lang en`）：

```text
Gemini 4 Neon (XHigh)  │  ctx ━━────── 28% used 292k/1.0M  │  Ultra 25d left (12-25)  │  RAM 15% 4.4/29G
▸ Gemini  5h ███████░ 91% left ↻1h57m · 7d ████████ 97% left ↻6d20h  │  ▹ Claude/GPT  5h ███████░ 90% left ↻3h32m · 7d ████████ 95% left ↻6d22h
~/projects/antigravity-statusline  │  git:main*
```

窄终端（`75` 列）：

```text
Gemini 4 Neon (XHigh) │ ctx ━─── 用28% │ Ultra 剩25天 │ RAM 15%
▸ Gemini 5h █████ 剩91% ↻1h57m · 周 █████ 剩97% │ +1
~/projects/antigravity-statusline │ git:main*
```

## 核心特性

- **单文件 Python 3.9+ 标准库**：无需 `jq`、`gawk`、Node.js 或 Bash 4+。已在 Linux（Python 3.9 与 3.12）实测验证，典型耗时约 25～30 ms；由于不依赖平台专有工具，macOS 理论上兼容但暂未实机测试。
- **已用量与剩余量视觉隔离**：第一行用细轨（`━━──────`）表示上下文已用比例，第二行用实心方块（`███████░`）表示配额剩余比例，避免扫视误读；配色采用标准 16 色 ANSI 序列跟随终端主题，后台兼容 `NO_COLOR`。
- **活跃池聚焦与周额归零联动**：按当前模型将对应配额池置顶高亮（`▸`）、健康备用池降噪（`▹`）；同池 `7d` 周额耗尽时自动联动将短窗口标为红色 `0%`；窄屏折叠时优先预留空间展示 `< 20%` 的 `!池名 剩X%` 告警。
- **Linux 内存预警与管道防挂起**：直接读 `/proc/meminfo`（`MemTotal` / `MemAvailable`，非 Linux 自动跳过），按 `< 70%` 暗色、`>= 70%` 黄色、`>= 85%` 粗体红色预警（高危时在窄屏优先保留）；管道 `stdin` 采用短 `select()` 超时，避免宿主挂起导致状态栏卡死。
- **5 档响应式布局与中英切换**：按常规终端 1 列 Ambiguous 宽度规则将正值列宽严格限制在 `max(24, terminal_width) - 2` 列内（缺失或非正 `terminal_width` 默认按 `120` 列处理），支持 `en` / `zh` / `auto` 及命令行原子修改配置。

## 与官方内置状态栏对比

对比基线：Antigravity CLI `v1.5.24` 内置状态栏（若希望两者互补，可在 `~/.gemini/antigravity-cli/settings.json` 的 `statusLine` 中设置 `"stack_with_default": true` 上下叠放显示）。

| 维度 | 官方内置状态栏（`agy v1.5.24`） | `antigravity-statusline` |
| :--- | :--- | :--- |
| 排版与侧重点 | 单行紧凑展示，侧重当前轮次实时运行态（思考/工具计时、定时任务倒计时、步骤进度及下方清单、模式/Vim 标识） | 2～3 行常驻仪表盘：第一行模型/上下文/套餐/内存，第二行多池配额，第三行目录与 VCS 分支 |
| 多配额池进度条 | 紧凑配额与 AI credits 预警提示 | 并排展示各池 `5h` + `周` 剩余进度条，活跃池置顶高亮（`▸`）、备用池降噪（`▹`）及周额归零联动 |
| 重置时间展示 | 内置默认格式 | 支持 `countdown` / `smart` / `time` / `both` 四档，按 `PLAN_TZ` 显示 `今日` / 本周 / 下周星期与时刻，窄屏逐级降级 |
| 上下文与配额区分 | 文本提示 | 细轨（`━━──────`）表上下文已用 vs. 实心块（`███████░`）表配额剩余，避免扫视混淆 |
| 套餐、内存与后台任务 | CLI 界面展示子代理与任务列表 | 支持订阅到期倒计时（`PLAN_EXPIRE_DATE`）、Linux `/proc/meminfo` 内存预警与后台 worker 模型名（`TASK_META_DIR`） |
| 宽度保护与双语 | 由 CLI TUI 内置管理 | 5 档响应式布局（`wide_airy` → `tiny`）、窄屏低额告警空间预留与 `en` / `zh` / `auto` 切换 |

## 安装与启用

运行要求：**Antigravity CLI（`agy`）** 与 **Python 3.9+**。

```bash
mkdir -p ~/.gemini/antigravity-cli
curl -fsSL https://raw.githubusercontent.com/mark-wu-cnc/antigravity-statusline/main/statusline.py \
  -o ~/.gemini/antigravity-cli/statusline.py
chmod +x ~/.gemini/antigravity-cli/statusline.py
```

（或克隆本仓库后将 `statusline.py` 复制到 `~/.gemini/antigravity-cli/`。）

在 Antigravity CLI 内直接执行即可完成配置并启用：

```text
/statusline ~/.gemini/antigravity-cli/statusline.py
```

或手动编辑 `~/.gemini/antigravity-cli/settings.json`，改完后重启会话或运行 `/statusline on`（注意无参 `/statusline` 会反转当前开关状态）：

```json
{
  "statusLine": {
    "type": "command",
    "command": "~/.gemini/antigravity-cli/statusline.py",
    "enabled": true
  }
}
```

### 快捷配置与切换

可将 [`statusline.conf.example`](./statusline.conf.example) 复制到 `~/.gemini/antigravity-cli/statusline.conf`，或直接带参数运行脚本原子更新配置（对使用同一配置文件且未被 `AGY_SL_*` 环境变量覆盖的已开启 `agy` 会话，在下次刷新时自动生效）：

```bash
~/.gemini/antigravity-cli/statusline.py --lang en             # auto | en | zh
~/.gemini/antigravity-cli/statusline.py --ram warn            # always | warn | never
~/.gemini/antigravity-cli/statusline.py --reset-format smart  # countdown | smart | time | both
~/.gemini/antigravity-cli/statusline.py --expire 2027-01-25   # 传 "" 清空到期日
~/.gemini/antigravity-cli/statusline.py --config              # 查看当前生效配置
```

另支持 `--plan`、`--plan-label`、`--tz`、`--path`、`--abbrev-home`、`--task-meta-dir` 与 `--set KEY=VALUE`（完整说明见 `--help`）。建议软链到 `~/.local/bin/agy-sl`，之后在任意终端敲 `agy-sl --lang en` 即可切换。

## 配置说明

查找顺序（命中首个存在的文件即停止）：`$AGY_SL_CONFIG`（设置且非空时独占，不回退）→ `~/.gemini/antigravity-cli/statusline.conf` → `statusline.py` 同目录（符号链接目录优先于真实目标目录）。全部配置项均支持 `AGY_SL_<KEY>` 环境变量覆盖。

| 配置项 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `LANG_MODE` | `auto` | `auto`（按 `LC_ALL` → `LC_MESSAGES` → `LANG` 推断）、`en` 或 `zh`。 |
| `SHOW_PLAN` | `true` | 是否在第一行显示订阅档位与可选到期倒计时。 |
| `PLAN_LABEL` | `""` | 自定义套餐标签（如 `Ultra 5x`）；留空时自动去掉 `plan_tier` 前缀 `Google AI ` / `AI `。 |
| `PLAN_EXPIRE_DATE` | `""` | 可选 `YYYY-MM-DD` 续费/到期日（`agy` 不下发账单日期）；留空时不显示倒计时。 |
| `PLAN_TZ` | `""` | 可选 IANA 时区（如 `Asia/Shanghai`、`UTC`），用于到期天数与具体重置时刻；留空或无效时用本机时区。 |
| `SHOW_RAM` | `always` | 第一行 Linux `/proc/meminfo` 内存水位：`always`（常驻）、`warn`（仅 `>= 70%` 弹出）或 `never`。 |
| `RESET_FORMAT` | `countdown` | 重置时间格式：`countdown`（`1h57m`、`6d20h`）、`smart`（`5h`/`日` 保持倒计时，`周` 按 `PLAN_TZ` 显示当日或自然周星期与时刻，如 `今日16:00`、`周六16:00`、`下周四16:00`）、`time`（全部显示时刻/星期，超过下个自然周退回 `MM-DD HH:MM`）或 `both`（`下周四16:00(6d20h)`）；宽度紧张时按完整格式 → 纯时刻 → 紧凑星期 → 倒计时逐级降级，`compact` 模式隐藏重置时间。 |
| `SHOW_PATH` | `true` | 第三行显示当前目录与可选 VCS 分支（含 `vcs.branch`/`vcs.ref` 且空间允许时显示，前缀取 `vcs.type` 或 `git`）；设为 `false` 时宽屏（`>= 125` 列）且空间允许下仅 VCS 分支回退到第一行。 |
| `ABBREV_HOME` | `true` | 第三行路径是否将 `$HOME` 前缀缩写为 `~`。 |
| `TASK_META_DIR` | `""` | 可选后台 worker 运行态 `<pid>.json` 目录；设置且 `task_count > 0` 时在 `task:<N>` 旁显示对应模型名（留空则不读磁盘）。 |

## 响应式宽度档位

下表为各列宽档位下的优先布局（缺失或非正 `terminal_width` 默认按 `120` 列处理；当额外配额桶超宽时自动逐级降级）：

| 档位 | 终端列宽 | 上下文 / 配额条宽 | 优先排版策略 |
| :--- | :--- | :--- | :--- |
| `wide_airy` | `>= 150` | 8 / 8 | 完整双池进度条、token 比与重置时间（更多配额池按空间展示，英文附 `left`）。 |
| `wide_std` | `125～149` | 6 / 6 | 收紧分隔符，空间足够时双池均保留进度条与重置时间。 |
| `med` | `90～124` | 5 / 5 | 活跃池完整展示，备用池采用紧凑百分比。 |
| `narrow` | `60～89` | 4 / 5 | 活跃池保留 `5h`/`1d` 重置时间，隐藏池聚合为 `+N`（`< 20%` 优先露 `!池名 剩X%`）。 |
| `tiny` | `< 60` | 无 | 隐藏进度条（保留 `5h`/`1d` 重置时间），压缩标签，保留低额告警（`24` 列下限）。 |

## 本地快速自测

```bash
python3 ~/.gemini/antigravity-cli/statusline.py <<'EOF'
{"terminal_width":160,"model":{"id":"gemini-4-neon-xhigh","display_name":"Gemini 4 Neon (XHigh)"},"plan_tier":"Google AI Ultra","vcs":{"branch":"main","dirty":true},"workspace":{"current_dir":"/home/user/my-project"},"context_window":{"used_percentage":27.8,"context_window_size":1048576},"quota":{"gemini-5h":{"remaining_fraction":0.905,"reset_in_seconds":7042},"gemini-weekly":{"remaining_fraction":0.968,"reset_in_seconds":593842},"3p-5h":{"remaining_fraction":0.896,"reset_in_seconds":12746},"3p-weekly":{"remaining_fraction":0.948,"reset_in_seconds":599546}}}
EOF
```

## 开源协议

[MIT](./LICENSE)
