# antigravity-statusline

[中文文档](./README.zh-CN.md)

A single-file, zero-dependency Python 3 statusline for **Antigravity CLI (`agy`)**. It reads the JSON payload piped by `agy` on `stdin` and renders a 2-to-3-line status bar with model/context info, subscription tier, Linux host RAM, multi-pool quota bars with reset times, and the current session directory.

## Preview

**Official example script ([`examples/statusline/statusline.sh`](https://github.com/google-antigravity/antigravity-cli/blob/main/examples/statusline/statusline.sh), same `160`-column input):**

```text
● READY ╱ Gemini 4 Neon (XHigh)  │   ctx ████··········· 27.8% · artifacts 0 · subagents 0 · tasks 0 · sandbox off
```

**`antigravity-statusline` — wide terminal (`160` columns, English; `RAM` reflects the live Linux host):**

```text
Gemini 4 Neon (XHigh)  │  ctx ━━────── 28% used 292k/1.0M  │  Ultra 25d left (12-25)  │  RAM 15% 4.4/29G
▸ Gemini  5h ███████░ 91% left ↻1h57m · 7d ████████ 97% left ↻Tue 14:30  │  ▹ Claude/GPT  5h ███████░ 90% left ↻3h32m · 7d ████████ 95% left ↻Tue 16:05
~/projects/antigravity-statusline
```

**`antigravity-statusline` — wide terminal (`>= 150` columns, Chinese via `--lang zh`):**

```text
Gemini 4 Neon (XHigh)  │  ctx ━━────── 已用28% 292k/1.0M  │  Ultra 剩25天(12-25)  │  RAM 15% 4.4/29G
▸ Gemini  5h ███████░ 剩91% ↻1h57m · 周 ████████ 剩97% ↻下周二14:30  │  ▹ Claude/GPT  5h ███████░ 剩90% ↻3h32m · 周 ████████ 剩95% ↻下周二16:05
~/projects/antigravity-statusline
```

**`antigravity-statusline` — narrow terminal (`75` columns):**

```text
Gemini 4 Neon (XHigh) │ ctx ━─── 28% │ Ultra 25d left │ RAM 15%
▸ Gemini 5h █████ 91% ↻1h57m · 7d █████ 97% │ +1
~/projects/antigravity-statusline
```

## Highlights

- **Single-file stdlib Python 3.9+**: No `jq`, `gawk`, Node.js, or Bash 4+. Verified on Linux (Python 3.9 & 3.12, ~25–30 ms/render); standard-library implementation is expected to work on macOS (untested on macOS).
- **Zero visual confusion**: Thin rail (`━━──────`) for **context used** on Line 1 vs. solid blocks (`███████░`) for **quota remaining** on Line 2. Standard 16-color ANSI adapts to any terminal theme (honors `NO_COLOR`).
- **Active pool focus & weekly-cap linkage**: Highlights the active model's pool first (`▸`), dims healthy standby pools (`▹`), automatically mirrors weekly `0%` exhaustion onto shorter windows in the same pool, and reserves space for `!Pool <pct>%` alerts when a hidden pool drops below `20%`.
- **Host RAM & stalled-pipe safety**: Reads Linux `/proc/meminfo` (`MemTotal` / `MemAvailable`, silently skipped off Linux) with `< 70%` dim / `>= 70%` yellow / `>= 85%` bold red alerts prioritized on narrow screens; uses non-blocking `select()` timeouts on piped `stdin` so an idle host pipe never hangs `agy`.
- **5-tier responsive layout & bilingual UI**: Strictly bounded to `max(24, terminal_width) - 2` columns for positive widths (missing or non-positive `terminal_width` defaults to `120`; standard 1-cell Ambiguous width), with `en` / `zh` / `auto` detection and built-in CLI flags for atomic config updates.

## Comparison with Official Example Script

Baseline: official [`examples/statusline/statusline.sh`](https://github.com/google-antigravity/antigravity-cli/blob/main/examples/statusline/statusline.sh) from `google-antigravity/antigravity-cli` (to also keep `agy`'s built-in bar above your custom status line, set `"stack_with_default": true` inside `"statusLine"` in `~/.gemini/antigravity-cli/settings.json`).

| Dimension | Official `examples/statusline/statusline.sh` | `antigravity-statusline` |
| :--- | :--- | :--- |
| Dependencies & I/O safety | `bash` + external `jq`; no `stdin` pipe timeout | Single-file Python 3.9+ stdlib only (no `jq`), with `select()` stalled-pipe timeout |
| Multi-pool quotas & reset times | Not shown (does not parse `.quota`) | Side-by-side `5h` + `7d` remaining bars for every pool, active-pool pinning (`▸`), weekly `0%` linkage, low-quota alerts, and default `smart` ISO-week reset clock (`Tue 14:30` / `下周二14:30`) |
| Context, path & extra signals | Context `%` bar, state, branch, sandbox, and artifact/subagent/task counts | Thin context-used rail + exact token ratio (`292k/1.0M`), middle-truncated path + branch, plan/expiry countdown, Linux RAM alerts, and active subagent/task model labels (`TASK_META_DIR`) |
| Width safety | 3 fixed breakpoints (`>= 120` / `>= 80` / `< 80`) without display-width truncation | 5 responsive tiers (`wide_airy` → `tiny`) strictly bounded to `max(24, terminal_width) - 2` cols (CJK/emoji aware) with multi-step degradation |
| Configuration & locale | English only; edit script to customize | `en` / `zh` / `auto`, config file + env overrides + atomic CLI flags (`--lang`, `--reset-format`, `--tz`, `--ram`) |

## Setup

Requires **Antigravity CLI (`agy`)** and **Python 3.9+**.

```bash
mkdir -p ~/.gemini/antigravity-cli
curl -fsSL https://raw.githubusercontent.com/mark-wu-cnc/antigravity-statusline/main/statusline.py \
  -o ~/.gemini/antigravity-cli/statusline.py
chmod +x ~/.gemini/antigravity-cli/statusline.py
```

(Or clone this repository and copy `statusline.py` into `~/.gemini/antigravity-cli/`.)

Enable inside Antigravity CLI:

```text
/statusline ~/.gemini/antigravity-cli/statusline.py
```

Or edit `~/.gemini/antigravity-cli/settings.json` and restart `agy` (or run `/statusline on`; avoid bare `/statusline`, which toggles the current enabled state):

```json
{
  "statusLine": {
    "type": "command",
    "command": "~/.gemini/antigravity-cli/statusline.py",
    "enabled": true
  }
}
```

### Quick Configuration

Create `~/.gemini/antigravity-cli/statusline.conf` from [`statusline.conf.example`](./statusline.conf.example), or update it atomically via CLI flags (changes apply on the next refresh across open `agy` sessions using the same config file without conflicting `AGY_SL_*` env overrides):

```bash
~/.gemini/antigravity-cli/statusline.py --lang en             # auto | en | zh
~/.gemini/antigravity-cli/statusline.py --ram warn            # always | warn | never
~/.gemini/antigravity-cli/statusline.py --reset-format countdown  # smart | countdown | time | both
~/.gemini/antigravity-cli/statusline.py --expire 2027-01-25   # "" clears countdown
~/.gemini/antigravity-cli/statusline.py --config              # show active config
```

Also supports `--plan`, `--plan-label`, `--tz`, `--path`, `--abbrev-home`, `--task-meta-dir`, `--quota-cache-file`, and `--set KEY=VALUE` (see `--help`). Tip: symlink into `~/.local/bin/agy-sl` for short commands like `agy-sl --lang en`.

## Configuration Reference

Lookup order (first existing file wins): `$AGY_SL_CONFIG` (exclusive when set and non-empty) → `~/.gemini/antigravity-cli/statusline.conf` → `statusline.conf` beside `statusline.py` (symlink dir, then target dir). Any key can also be overridden via `AGY_SL_<KEY>` env vars.

| Key | Default | Description |
| :--- | :--- | :--- |
| `LANG_MODE` | `auto` | `auto` (`LC_ALL` → `LC_MESSAGES` → `LANG`), `en`, or `zh`. |
| `SHOW_PLAN` | `true` | Show subscription tier (and optional expiry countdown) on Line 1. |
| `PLAN_LABEL` | `""` | Custom plan label (e.g., `Ultra 5x`). Empty strips `Google AI ` / `AI ` from `.plan_tier`. |
| `PLAN_EXPIRE_DATE` | `""` | Optional `YYYY-MM-DD` renewal date (`agy` does not emit billing dates). Empty hides countdown. |
| `PLAN_TZ` | `""` | Optional IANA timezone (e.g., `Asia/Shanghai`, `UTC`) for `PLAN_EXPIRE_DATE` and clock reset times; empty/invalid uses host local time (set this on remote/SSH hosts in another timezone). |
| `SHOW_RAM` | `always` | Linux `/proc/meminfo` host RAM pressure on Line 1: `always`, `warn` (`>= 70%` only), or `never`. |
| `RESET_FORMAT` | `smart` | Quota reset display: `smart` (default; countdown on `5h`/`1d` + today/weekday clock on `7d`, e.g. `Today 16:00`, `Tue 14:30`, `Next Fri 14:20` / `今日16:00`, `周六16:00`, `下周二14:30`), `countdown` (`1h57m`, `6d20h`), `time` (clock/weekday for all windows, falling back to `MM-DD HH:MM` beyond next ISO week), or `both` (`Tue 14:30(6d20h)`); gracefully steps down (`full` → `clock` → compact weekday → countdown) as width narrows, while compact modes omit timers. |
| `SHOW_PATH` | `true` | Show Line 3 directory and VCS branch (when `vcs.branch`/`vcs.ref` is present and space permits; prefixed with `vcs.type` or `git`). When `false`, only the VCS branch falls back to Line 1 on wide screens (`>= 125` cols) if space permits. |
| `ABBREV_HOME` | `true` | Replace `$HOME` prefix with `~` on Line 3. |
| `TASK_META_DIR` | `""` | Optional directory of active background worker `<pid>.json` files; when set and `task_count > 0`, shows active model labels next to `task:<N>` (empty disables disk reads). |
| `QUOTA_CACHE_FILE` | `""` | Optional JSON file path to atomically export the latest quota snapshot (`schema_version: 1`, `updated_at_*`, `tz`, `active_model`, `plan_tier`, and `pools.<pool>` with `min_remaining_*`, `exhausted`, and `windows[]` entries including optional `weekly_capped`, mode `0600`) after rendering; payloads without `.quota` leave any previous snapshot untouched (empty disables writes). |

## Responsive Width Tiers

Preferred layout per terminal width (missing or non-positive `terminal_width` defaults to `120`; pools automatically step down when extra buckets exceed the line budget):

| Tier | Columns | Ctx / Quota Bars | Preferred Layout |
| :--- | :--- | :--- | :--- |
| `wide_airy` | `>= 150` | 8 / 8 | Full bars, token ratio, and reset timers for both main pools (extra pools shown as space permits; `% left` in English). |
| `wide_std` | `125–149` | 6 / 6 | Compact separators fitting full bars and reset timers for both main pools. |
| `med` | `90–124` | 5 / 5 | Active pool full; standby pools in compact percentage mode. |
| `narrow` | `60–89` | 4 / 5 | Active pool with `5h`/`1d` timers; hidden pools as `+N` or prioritized `!Pool <pct>%` (`< 20%`). |
| `tiny` | `< 60` | none | Barless percentages (`5h`/`1d` timers), compact badges, `+N` / low-quota alerts (`24`-col floor). |

## Quick Local Test

```bash
python3 ~/.gemini/antigravity-cli/statusline.py <<'EOF'
{"terminal_width":160,"model":{"id":"gemini-4-neon-xhigh","display_name":"Gemini 4 Neon (XHigh)"},"plan_tier":"Google AI Ultra","vcs":{"type":"git"},"workspace":{"current_dir":"/home/user/my-project"},"context_window":{"used_percentage":27.8,"context_window_size":1048576},"quota":{"gemini-5h":{"remaining_fraction":0.905,"reset_in_seconds":7042},"gemini-weekly":{"remaining_fraction":0.968,"reset_in_seconds":593842},"3p-5h":{"remaining_fraction":0.896,"reset_in_seconds":12746},"3p-weekly":{"remaining_fraction":0.948,"reset_in_seconds":599546}}}
EOF
```

## License

[MIT](./LICENSE)
