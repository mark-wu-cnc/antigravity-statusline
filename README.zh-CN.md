# antigravity-statusline

[English](./README.md)

面向 **Antigravity CLI（`agy`）** 的单文件零依赖 Python 3 状态栏脚本。脚本从 `stdin` 读取 `agy` 传入的会话 JSON，向 `stdout` 输出 2～3 行状态栏，展示当前模型、上下文已用量、订阅档位、Linux 宿主机内存、多配额池剩余进度条及重置时间，以及当前会话目录与分支。

## 效果预览

**官方示例脚本（[`examples/statusline/statusline.sh`](https://github.com/google-antigravity/antigravity-cli/blob/main/examples/statusline/statusline.sh)，同一份 `160` 列输入）**：

```text
● READY ╱ Gemini 4 Neon (XHigh)  │   ctx ████··········· 27.8% · artifacts 0 · subagents 0 · tasks 0 · sandbox off
```

**`antigravity-statusline` 宽终端（`>= 150` 列，中文模式 `--lang zh`；`RAM` 为宿主机实时内存）**：

```text
Gemini 4 Neon (XHigh)  │  ctx ━━────── 已用28% 292k/1.0M  │  Ultra 剩25天(12-25)  │  RAM 15% 4.4/29G
▸ Gemini  5h ███████░ 剩91% ↻1h57m · 周 ████████ 剩97% ↻下周二14:30  │  ▹ Claude/GPT  5h ███████░ 剩90% ↻3h32m · 周 ████████ 剩95% ↻下周二16:05
~/projects/antigravity-statusline
```

**`antigravity-statusline` 宽终端（`160` 列，英文模式 `--lang en`）**：

```text
Gemini 4 Neon (XHigh)  │  ctx ━━────── 28% used 292k/1.0M  │  Ultra 25d left (12-25)  │  RAM 15% 4.4/29G
▸ Gemini  5h ███████░ 91% left ↻1h57m · 7d ████████ 97% left ↻Tue 14:30  │  ▹ Claude/GPT  5h ███████░ 90% left ↻3h32m · 7d ████████ 95% left ↻Tue 16:05
~/projects/antigravity-statusline
```

**`antigravity-statusline` 窄终端（`75` 列）**：

```text
Gemini 4 Neon (XHigh) │ ctx ━─── 用28% │ Ultra 剩25天 │ RAM 15%
▸ Gemini 5h █████ 剩91% ↻1h57m · 周 █████ 剩97% │ +1
~/projects/antigravity-statusline
```

## 核心特性

- **单文件 Python 3.9+ 标准库**：无需 `jq`、`gawk`、Node.js 或 Bash 4+。已在 Linux（Python 3.9 与 3.12）实测验证，典型耗时约 25～30 ms；由于不依赖平台专有工具，macOS 理论上兼容但暂未实机测试。
- **已用量与剩余量视觉隔离**：第一行用细轨（`━━──────`）表示上下文已用比例，第二行用实心方块（`███████░`）表示配额剩余比例，避免扫视误读；配色采用标准 16 色 ANSI 序列跟随终端主题，后台兼容 `NO_COLOR`。
- **活跃池聚焦与周额归零联动**：按当前模型将对应配额池置顶高亮（`▸`）、健康备用池降噪（`▹`）；同池 `7d` 周额耗尽时自动联动将短窗口标为红色 `0%`；窄屏折叠时优先预留空间展示 `< 20%` 的 `!池名 剩X%` 告警。
- **Linux 内存预警与管道防挂起**：直接读 `/proc/meminfo`（`MemTotal` / `MemAvailable`，非 Linux 自动跳过），按 `< 70%` 暗色、`>= 70%` 黄色、`>= 85%` 粗体红色预警（高危时在窄屏优先保留）；管道 `stdin` 采用短 `select()` 超时，避免宿主挂起导致状态栏卡死。
- **5 档响应式布局与中英切换**：按常规终端 1 列 Ambiguous 宽度规则将正值列宽严格限制在 `max(24, terminal_width) - 2` 列内（缺失或非正 `terminal_width` 默认按 `120` 列处理），支持 `en` / `zh` / `auto` 及命令行原子修改配置。

## 与官方示例脚本对比

对比基线：`google-antigravity/antigravity-cli` 官方仓库的 [`examples/statusline/statusline.sh`](https://github.com/google-antigravity/antigravity-cli/blob/main/examples/statusline/statusline.sh)（若希望同时保留 `agy` 内置底栏，可在 `~/.gemini/antigravity-cli/settings.json` 的 `statusLine` 中设置 `"stack_with_default": true` 上下叠放）。

| 维度 | 官方 `examples/statusline/statusline.sh` | `antigravity-statusline` |
| :--- | :--- | :--- |
| 依赖与防挂起 | 依赖 `bash` + 外部 `jq`，无 `stdin` 管道超时保护 | 单文件 Python 3.9+ 标准库零依赖，带 `select()` 管道防挂起 |
| 多池配额与重置时间 | 不显示（未解析 `.quota`） | 并排展示各池 `5h` + `周` 剩余进度条，活跃池置顶（`▸`）、周额归零联动、低额告警，默认 `smart` 自然周星期时刻（`下周二14:30` / `Tue 14:30`） |
| 上下文、路径与扩展信息 | 上下文 `%` 条、运行态、分支、sandbox 与产物/子代理/任务计数 | 上下文细轨 + 精确 token 比（`292k/1.0M`）、中间省略路径与分支、套餐到期倒计时、Linux 内存预警、活跃子代理/任务模型名（`TASK_META_DIR`） |
| 宽度防折行 | 仅 3 档固定断点（`>= 120` / `>= 80` / `< 80`），不做字符宽截断 | 5 档响应式布局（`wide_airy` → `tiny`），严格限制在 `max(24, terminal_width) - 2` 列内（兼容中英文/emoji 宽）并逐级降级 |
| 配置与双语 | 仅英文，修改需直接改脚本 | 支持 `en` / `zh` / `auto`、配置文件、环境变量覆盖与命令行原子改配置（`--lang`、`--reset-format`、`--tz`、`--ram`） |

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
~/.gemini/antigravity-cli/statusline.py --reset-format countdown  # smart | countdown | time | both
~/.gemini/antigravity-cli/statusline.py --expire 2027-01-25   # 传 "" 清空到期日
~/.gemini/antigravity-cli/statusline.py --config              # 查看当前生效配置
```

另支持 `--plan`、`--plan-label`、`--tz`、`--path`、`--abbrev-home`、`--task-meta-dir`、`--quota-cache-file` 与 `--set KEY=VALUE`（完整说明见 `--help`）。建议软链到 `~/.local/bin/agy-sl`，之后在任意终端敲 `agy-sl --lang en` 即可切换。

## 配置说明

查找顺序（命中首个存在的文件即停止）：`$AGY_SL_CONFIG`（设置且非空时独占，不回退）→ `~/.gemini/antigravity-cli/statusline.conf` → `statusline.py` 同目录（符号链接目录优先于真实目标目录）。全部配置项均支持 `AGY_SL_<KEY>` 环境变量覆盖。

| 配置项 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `LANG_MODE` | `auto` | `auto`（按 `LC_ALL` → `LC_MESSAGES` → `LANG` 推断）、`en` 或 `zh`。 |
| `SHOW_PLAN` | `true` | 是否在第一行显示订阅档位与可选到期倒计时。 |
| `PLAN_LABEL` | `""` | 自定义套餐标签（如 `Ultra 5x`）；留空时自动去掉 `plan_tier` 前缀 `Google AI ` / `AI `。 |
| `PLAN_EXPIRE_DATE` | `""` | 可选 `YYYY-MM-DD` 续费/到期日（`agy` 不下发账单日期）；留空时不显示倒计时。 |
| `PLAN_TZ` | `""` | 可选 IANA 时区（如 `Asia/Shanghai`、`UTC`），用于到期天数与具体重置时刻；留空或无效时用宿主机本地时区（跨时区 SSH 远程主机建议显式配置）。 |
| `SHOW_RAM` | `always` | 第一行 Linux `/proc/meminfo` 内存水位：`always`（常驻）、`warn`（仅 `>= 70%` 弹出）或 `never`。 |
| `RESET_FORMAT` | `smart` | 重置时间格式：`smart`（默认，`5h`/`日` 保持倒计时，`周` 按 `PLAN_TZ` 显示当日或自然周星期与时刻，如 `今日16:00`、`周六16:00`、`下周二14:30`）、`countdown`（`1h57m`、`6d20h`）、`time`（全部显示时刻/星期，超过下个自然周退回 `MM-DD HH:MM`）或 `both`（`下周二14:30(6d20h)`）；宽度紧张时按完整格式 → 纯时刻 → 紧凑星期 → 倒计时逐级降级，`compact` 模式隐藏重置时间。 |
| `SHOW_PATH` | `true` | 第三行显示当前目录与可选 VCS 分支（含 `vcs.branch`/`vcs.ref` 且空间允许时显示，前缀取 `vcs.type` 或 `git`）；设为 `false` 时宽屏（`>= 125` 列）且空间允许下仅 VCS 分支回退到第一行。 |
| `ABBREV_HOME` | `true` | 第三行路径是否将 `$HOME` 前缀缩写为 `~`。 |
| `TASK_META_DIR` | `""` | 可选后台 worker 运行态 `<pid>.json` 目录；设置且 `task_count > 0` 时在 `task:<N>` 旁显示对应模型名（留空则不读磁盘）。 |
| `QUOTA_CACHE_FILE` | `""` | 可选配额快照 JSON 导出路径；设置后在渲染输出之后以 `0600` 权限原子写入最新快照（含 `schema_version: 1`、`updated_at_*`、`tz`、`active_model`、`plan_tier` 及 `pools.<pool>` 下的 `min_remaining_*`、`exhausted` 与 `windows[]`，周额归零联动时窗口条目附带 `weekly_capped`）；输入缺少 `.quota` 时保留已有快照不覆盖（留空不写盘）。 |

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
{"terminal_width":160,"model":{"id":"gemini-4-neon-xhigh","display_name":"Gemini 4 Neon (XHigh)"},"plan_tier":"Google AI Ultra","vcs":{"type":"git"},"workspace":{"current_dir":"/home/user/my-project"},"context_window":{"used_percentage":27.8,"context_window_size":1048576},"quota":{"gemini-5h":{"remaining_fraction":0.905,"reset_in_seconds":7042},"gemini-weekly":{"remaining_fraction":0.968,"reset_in_seconds":593842},"3p-5h":{"remaining_fraction":0.896,"reset_in_seconds":12746},"3p-weekly":{"remaining_fraction":0.948,"reset_in_seconds":599546}}}
EOF
```

## 开源协议

[MIT](./LICENSE)
