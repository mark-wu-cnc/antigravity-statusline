#!/usr/bin/env python3
"""Antigravity CLI responsive statusline (single-file Python 3.9+, stdlib only).

Renders a 2-to-3-line status bar from Antigravity CLI's stdin JSON:
  Line 1: Active model (+ mode/sandbox badges), context usage bar, plan tier
          (+ optional renewal countdown), Linux host RAM, and subagents/tasks.
  Line 2: Grouped quota pools (active pool first) with remaining bars, reset
          timers/clocks, weekly-cap linkage, and low-quota alerts.
  Line 3: Current session directory (middle-truncated) and VCS branch.

When invoked with CLI flags (e.g. --lang en, --config), updates statusline.conf
atomically in place instead of rendering. Verified on Linux (Python 3.9 & 3.12).
"""

import datetime
import json
import math
import os
import re
import select
import stat
import sys
import time
import unicodedata

# ─── Constants & Configuration Schema ─────────────────────────────────────────
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
CTRL_RE = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]+"
)
SURROGATE_RE = re.compile(r"[\ud800-\udfff]")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ISO_FRAC_RE = re.compile(r"\.([0-9]+)(?=(?:[Zz]|[+-][0-9]{2}:?[0-9]{2}|$))")
ISO_TZ_RE = re.compile(r"([+-][0-9]{2})([0-9]{2})$")
PLAN_PREFIX_RE = re.compile(r"^(?:google\s+)?ai\s+", re.IGNORECASE)
GPT_RE = re.compile(r"(^|[^a-z0-9])(gpt|openai|codex|o1|o3|o4)([^a-z0-9]|$)")
QUOTA_KEY_RE = re.compile(
    r"^(?:(?P<grp>.+?)[-_])?(?P<win>five[-_]hour|5h|daily|24h|1d|weekly|seven[-_]day|7d)$"
)
PID_STEM_RE = re.compile(r"[1-9][0-9]*")

DEFAULTS = {
    "LANG_MODE": "auto",         # auto | en | zh
    "SHOW_PLAN": "true",         # true | false
    "PLAN_LABEL": "",            # optional override; empty -> auto from .plan_tier
    "PLAN_EXPIRE_DATE": "",      # optional YYYY-MM-DD; empty -> omit countdown
    "PLAN_TZ": "",               # optional IANA TZ (e.g. Asia/Shanghai); empty -> local
    "SHOW_RAM": "always",        # always | warn | never (Linux /proc/meminfo)
    "RESET_FORMAT": "smart",     # countdown | smart | time | both
    "SHOW_PATH": "true",         # true | false (line 3 directory & branch)
    "ABBREV_HOME": "true",       # true | false (replace $HOME prefix with ~)
    "TASK_META_DIR": "",         # optional dir of active background worker <pid>.json files
    "QUOTA_CACHE_FILE": "",      # optional JSON file path to cache latest quota snapshot
}

CONFIG_ENUMS = {
    "LANG_MODE": ("auto", "en", "zh"),
    "SHOW_RAM": ("always", "warn", "never"),
    "RESET_FORMAT": ("countdown", "smart", "time", "both"),
    "SHOW_PLAN": ("true", "false"),
    "SHOW_PATH": ("true", "false"),
    "ABBREV_HOME": ("true", "false"),
}

GROUP_PRIORITY = (
    "gemini", "gemini-pro", "gemini-flash", "gemini-argon", "gemini-argon-wtu",
    "gemini-neon", "gemini-carbon", "gemini-hydrogen",
    "3p", "claude", "gpt", "openai", "default",
)

# (min_cols, tier_name, ctx_bar_w, quota_bar_w, sep_raw, group_pad)
WIDTH_TIERS = (
    (150, "wide_airy", 8, 8, "  │  ", "  "),
    (125, "wide_std",  6, 6, " │ ",   " "),
    (90,  "med",       5, 5, " │ ",   " "),
    (60,  "narrow",    4, 5, " │ ",   " "),
    (0,   "tiny",      0, 0, " │ ",   " "),
)

ANSI_CODES = {
    "RST": "\033[0m", "BOLD": "\033[1m", "DIM": "\033[2m",
    "RED": "\033[31m", "GREEN": "\033[32m", "YELLOW": "\033[33m",
    "BLUE": "\033[34m", "MAGENTA": "\033[35m", "CYAN": "\033[36m",
}

WEEKDAYS_ZH = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
WEEKDAYS_EN = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


# ─── Configuration & Locale ───────────────────────────────────────────────────
def parse_bool(val, default=False):
    s = str(val).strip().lower()
    return True if s in ("1", "true", "yes", "on") else (False if s in ("0", "false", "no", "off") else default)


def parse_enum(val, key):
    s = str(val).strip().lower()
    return s if s in CONFIG_ENUMS[key] else DEFAULTS[key]


def config_candidates():
    explicit = os.environ.get("AGY_SL_CONFIG", "").strip()
    if explicit:
        return [os.path.expanduser(explicit)]
    return [
        os.path.expanduser("~/.gemini/antigravity-cli/statusline.conf"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "statusline.conf"),
        os.path.join(os.path.dirname(os.path.realpath(__file__)), "statusline.conf"),
    ]


def load_config():
    cfg = dict(DEFAULTS)
    for path in config_candidates():
        if not (path and os.path.isfile(path)):
            continue
        try:
            with open(path, "r", encoding="utf-8-sig", errors="replace") as fp:
                for raw in fp:
                    line = raw.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = (part.strip() for part in line.split("=", 1))
                    if k not in cfg:
                        continue
                    if v and v[0] in ("'", '"'):
                        q = v[0]
                        m = re.match(rf"^{q}([^{q}]*){q}(?:\s*(?:#.*)?)?$", v)
                        v = (m.group(1) if m else v[1:]).strip()
                    else:
                        v = re.split(r"(?:^|\s+)#", v, maxsplit=1)[0].strip()
                    cfg[k] = v
        except OSError:
            pass
        break
    for k in cfg:
        if ("AGY_SL_" + k) in os.environ:
            cfg[k] = os.environ["AGY_SL_" + k]
        cfg[k] = clean_str(cfg[k])
    lm = cfg["LANG_MODE"].lower()
    cfg["LANG_MODE"] = "zh" if lm.startswith("zh") else ("en" if lm.startswith("en") else "auto")
    for k in ("SHOW_RAM", "RESET_FORMAT"):
        cfg[k] = parse_enum(cfg[k], k)
    for k in ("SHOW_PLAN", "SHOW_PATH", "ABBREV_HOME"):
        cfg[k] = "true" if parse_bool(cfg[k], True) else "false"
    return cfg


def resolve_lang(mode):
    m = mode.strip().lower()
    if m.startswith(("zh", "en")):
        return "zh" if m.startswith("zh") else "en"
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        val = os.environ.get(var, "").strip().lower()
        if val:
            return "zh" if val.startswith("zh") else "en"
    return "en"


def build_palette():
    return {k: "" for k in ANSI_CODES} if os.environ.get("NO_COLOR") else dict(ANSI_CODES)


# ─── Text Sanitization, Display Width & Truncation ────────────────────────────
def clean_str(val):
    if val is None:
        return ""
    return CTRL_RE.sub(" ", SURROGATE_RE.sub("\ufffd", str(val))).strip()


def get_str(obj, *keys):
    if not isinstance(obj, dict):
        return ""
    for k in keys:
        v = obj.get(k)
        if isinstance(v, str):
            s = clean_str(v)
            if s:
                return s
    return ""


def to_finite_num(val):
    if isinstance(val, bool) or val is None:
        return None
    try:
        f = float(val.strip()) if isinstance(val, str) else float(val)
    except (ValueError, TypeError, OverflowError):
        return None
    return f if math.isfinite(f) else None


def round_half_up(x):
    return int(math.floor(round(x, 9) + 0.5))


def char_width(ch):
    if " " <= ch <= "~" or ch == "\u00ad":
        return 1
    if unicodedata.category(ch) in ("Cc", "Cf", "Mn", "Me"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def is_emoji_base(ch):
    cp = ord(ch)
    return (0x2600 <= cp <= 0x27BF) or (0x1F000 <= cp <= 0x1FAFF)


def split_clusters(s):
    """Group combining marks and emoji ZWJ sequences into atomic clusters."""
    clusters, join_next = [], False
    for ch in s:
        if join_next and clusters:
            if is_emoji_base(ch) or ch in ("\u200d", "\ufe0f") or unicodedata.category(ch) in ("Mn", "Me"):
                clusters[-1] += ch
                join_next = (ch == "\u200d")
                continue
            join_next = False
        if ch == "\u200d" and clusters and is_emoji_base(clusters[-1][0]):
            clusters[-1] += ch
            join_next = True
        elif clusters and (unicodedata.category(ch) in ("Mn", "Me") or "\ufe00" <= ch <= "\ufe0f"):
            clusters[-1] += ch
        else:
            clusters.append(ch)
    return clusters


def cluster_width(cl):
    if ("\u200d" in cl or "\ufe0f" in cl) and is_emoji_base(cl[0]):
        return 2
    return sum(char_width(ch) for ch in cl)


def str_width(s):
    plain = ANSI_RE.sub("", s) if "\x1b" in s else s
    if not plain:
        return 0
    if "\u200d" not in plain and "\ufe0f" not in plain:
        return sum(1 if " " <= ch <= "~" else char_width(ch) for ch in plain)
    return sum(cluster_width(c) for c in split_clusters(plain))


def _take_clusters(clusters, max_w, reverse=False):
    seq = reversed(clusters) if reverse else clusters
    out, used = [], 0
    for cl in seq:
        cw = cluster_width(cl)
        if used + cw > max_w:
            break
        out.append(cl)
        used += cw
    if reverse:
        out.reverse()
    return "".join(out), used, len(out)


def trunc_plain(s, max_w):
    if str_width(s) <= max_w:
        return s
    if max_w <= 1:
        return "…" if max_w == 1 else ""
    head, _, _ = _take_clusters(split_clusters(s), max_w - 1)
    return head + "…"


def trunc_middle(s, max_w):
    if str_width(s) <= max_w:
        return s
    if max_w <= 4:
        return trunc_plain(s, max_w)
    clusters = split_clusters(s)
    avail = max_w - 1
    head, used_l, cnt_l = _take_clusters(clusters, max(1, (avail * 45) // 100))
    tail, _, _ = _take_clusters(clusters[cnt_l:], avail - used_l, reverse=True)
    return f"{head}…{tail}"


def norm_path(p):
    p = re.sub(r"/+", "/", p or "")
    return p.rstrip("/") or ("/" if p.startswith("/") else "")


def format_project_dir(proj_dir, cur_dir, cwd, abbrev_home=True):
    target = norm_path(cur_dir) or norm_path(cwd) or norm_path(proj_dir)
    if target and abbrev_home:
        home = norm_path(os.path.expanduser("~"))
        if home and home != "/" and (target == home or target.startswith(home + "/")):
            return "~" + target[len(home):]
    return target


# ─── Metric Formatters (Tokens, Time, RAM, Plan, Quotas) ──────────────────────
def human_tokens(n):
    if n is None or n < 0:
        return "?"
    v = int(n)
    if v >= 999_500:
        t = (v + 50_000) // 100_000
        return f"{t // 10}.{t % 10}M"
    return f"{(v + 500) // 1_000}k" if v >= 1_000 else str(v)


def fmt_duration(sec):
    if sec is None:
        return ""
    if 0 < sec < 1:
        return "<1m"
    s = max(0, int(sec))
    d, rem = divmod(s, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    if d >= 1:
        return f"{d}d{h}h"
    if h >= 1:
        return f"{h}h{m}m"
    if m >= 1:
        return f"{m}m"
    return "<1m" if s > 0 else "0m"


def parse_iso_timestamp(ts):
    if not ts:
        return None
    # Pad fractional seconds to 6 digits for Python 3.9-3.10 fromisoformat().
    s = ISO_FRAC_RE.sub(lambda m: "." + m.group(1)[:6].ljust(6, "0"), ts.strip())
    s = (s[:-1] + "+00:00") if s.endswith(("Z", "z")) else ISO_TZ_RE.sub(r"\1:\2", s)
    try:
        dt = datetime.datetime.fromisoformat(s)
        return (dt.replace(tzinfo=datetime.timezone.utc) if dt.tzinfo is None else dt).timestamp()
    except ValueError:
        return None


def resolve_tzinfo(tz_name):
    if not tz_name:
        return None
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(tz_name)
    except Exception:
        return None


def fmt_reset_clock(reset_ts, now_ts, tz_obj, lang, order=3, compact=False):
    if reset_ts is None:
        return ""
    try:
        dt = datetime.datetime.fromtimestamp(reset_ts, tz=tz_obj)
        now_dt = datetime.datetime.fromtimestamp(now_ts, tz=tz_obj)
    except (OSError, OverflowError, ValueError):
        return ""
    hm = dt.strftime("%H:%M")
    now_d, dt_d = now_dt.date(), dt.date()
    day_delta = (dt_d - now_d).days
    if day_delta == 0:
        if order >= 3 and not compact:
            return f"今日{hm}" if lang == "zh" else f"Today {hm}"
        return hm
    if day_delta == 1 and order <= 2 and lang == "zh" and compact:
        return f"明{hm}"
    week_delta = (day_delta + now_d.weekday()) // 7
    if day_delta < 0 or week_delta > 1:
        return dt.strftime("%m-%d %H:%M")
    wd = (WEEKDAYS_ZH if lang == "zh" else WEEKDAYS_EN)[dt_d.weekday()]
    if lang == "zh":
        prefix = "下" if (week_delta == 1 and (not compact or day_delta >= 7)) else ""
        return f"{prefix}{wd}{hm}"
    if day_delta >= 7:
        return f"Next {wd} {hm}"
    return f"{wd} {hm}"


def fmt_reset_text(sec, reset_ts, now_ts, reset_fmt, tz_obj, lang="en", order=3, rst_mode="full"):
    dur = fmt_duration(sec) if sec is not None else ""
    if reset_fmt == "countdown":
        return dur
    if reset_fmt == "smart":
        use_clock = (order == 3) or (order > 3 and (sec is None or sec >= 86400))
        if not use_clock:
            return dur
    if rst_mode == "short":
        if reset_fmt == "both":
            return dur
        clk = fmt_reset_clock(reset_ts, now_ts, tz_obj, lang, order, compact=True)
        if dur and (not clk or str_width(dur) < str_width(clk)):
            return dur
        return clk or dur
    clk = fmt_reset_clock(reset_ts, now_ts, tz_obj, lang, order, compact=(rst_mode == "compact"))
    if reset_fmt == "both" and rst_mode == "full":
        return f"{clk}({dur})" if (clk and dur) else (clk or dur)
    return clk or dur


def read_linux_ram(meminfo_path="/proc/meminfo"):
    """Return (used_pct, used_gib, total_gib) from Linux /proc/meminfo, or None."""
    vals = {}
    try:
        with open(meminfo_path, "r", encoding="ascii", errors="ignore") as fp:
            for line in fp:
                if ":" not in line:
                    continue
                k, rest = line.split(":", 1)
                if k in ("MemTotal", "MemAvailable", "MemFree", "Buffers", "Cached"):
                    tok = rest.strip().split()[:1]
                    if tok and tok[0].isdigit():
                        vals[k] = int(tok[0])
                        if "MemTotal" in vals and "MemAvailable" in vals:
                            break
    except OSError:
        return None
    total = vals.get("MemTotal", 0)
    if total <= 0:
        return None
    avail = vals["MemAvailable"] if "MemAvailable" in vals else (
        vals.get("MemFree", 0) + vals.get("Buffers", 0) + vals.get("Cached", 0)
    )
    used = max(0, min(total, total - avail))
    return (round_half_up((used / total) * 100.0), used / 1048576.0, total / 1048576.0)


def ram_candidates(ram_info, ram_mode, tier, pal):
    if ram_mode == "never" or ram_info is None:
        return ()
    pct, used_g, total_g = ram_info
    if ram_mode == "warn" and pct < 70:
        return ()
    c = (pal["BOLD"] + pal["RED"]) if pct >= 85 else (pal["YELLOW"] if pct >= 70 else pal["DIM"])
    short_seg = f"{c}RAM {pct}%{pal['RST']}"
    if tier.startswith("wide_"):
        fmt_g = lambda g: f"{g:.1f}" if g < 10.0 else str(round_half_up(g))
        return (f"{c}RAM {pct}% {fmt_g(used_g)}/{fmt_g(total_g)}G{pal['RST']}", short_seg)
    return (short_seg,)


def parse_iso_date(date_str):
    if not date_str or not ISO_DATE_RE.match(date_str):
        return None
    try:
        return datetime.date.fromisoformat(date_str)
    except ValueError:
        return None


def compute_plan_days_left(expire_str, tz_name):
    exp_date = parse_iso_date(expire_str)
    if exp_date is None:
        return (None, None)
    tz_obj = resolve_tzinfo(tz_name)
    today = datetime.datetime.now(tz_obj).date() if tz_obj is not None else datetime.date.today()
    return ((exp_date - today).days, exp_date)


def render_bar(pct, width, color, fill_ch, empty_ch, pal):
    filled = (max(0, min(100, int(pct))) * width + 50) // 100
    empty = width - filled
    return (f"{color}{fill_ch * filled}{pal['RST']}" if filled else "") + (
        f"{pal['DIM']}{empty_ch * empty}{pal['RST']}" if empty else ""
    )


def used_color(pct, pal):
    return (pal["BOLD"] + pal["RED"]) if pct >= 80 else (pal["YELLOW"] if pct >= 50 else pal["GREEN"])


def rem_color(raw_frac, standby, pal):
    if raw_frac < 0.20:
        return pal["BOLD"] + pal["RED"]
    if raw_frac < 0.50:
        return pal["YELLOW"]
    return pal["DIM"] if standby else pal["GREEN"]


def render_plan(raw_tier, override_lbl, days, exp_date, style, lang, pal):
    auto_lbl = PLAN_PREFIX_RE.sub("", raw_tier).strip() if raw_tier else ""
    lbl = clean_str(override_lbl) or auto_lbl or (("套餐" if lang == "zh" else "Plan") if days is not None else "")
    if not lbl:
        return ""
    head = lbl.split()[0] if style == "tiny" else lbl
    if days is None:
        return f"{pal['MAGENTA']}{head}{pal['RST']}"

    short_date = exp_date.strftime("%m-%d") if exp_date is not None else ""
    if style == "tiny":
        if days < 0:
            msg = "到期" if lang == "zh" else " exp"
            return f"{pal['BOLD']}{pal['RED']}{head}{msg}{pal['RST']}"
        if days == 0:
            msg = "今日" if lang == "zh" else " today"
            return f"{pal['BOLD']}{pal['RED']}{head}{msg}{pal['RST']}"
        body, sfx = f"{days}d", ""
    elif lang == "zh":
        body = "已到期" if days < 0 else ("今日到期" if days == 0 else f"剩{days}天")
        sfx = f"({short_date})" if (style == "full" and short_date) else ""
    else:
        body = "expired" if days < 0 else ("expires today" if days == 0 else f"{days}d left")
        sfx = f" ({short_date})" if (style == "full" and short_date) else ""

    if days <= 3:
        return f"{pal['BOLD']}{pal['RED']}{head} {body}{sfx}{pal['RST']}"
    if days <= 7:
        return f"{pal['YELLOW']}{head} {body}{sfx}{pal['RST']}"
    return f"{pal['MAGENTA']}{head}{pal['RST']} {pal['DIM']}{body}{sfx}{pal['RST']}"


def parse_quota_key(raw_key, lang):
    k = re.sub(r"^antigravity[-_]", "", raw_key, flags=re.IGNORECASE)
    m = QUOTA_KEY_RE.match(k.lower())
    if not m:
        return ("other", k.replace("_", " "), 9)
    grp = re.sub(r"[-_]+", "-", m.group("grp") or "default").strip("-") or "default"
    win = m.group("win")
    if win in ("5h", "five-hour", "five_hour"):
        return (grp, "5h", 1)
    if win in ("1d", "24h", "daily"):
        return (grp, "日" if lang == "zh" else "1d", 2)
    return (grp, "周" if lang == "zh" else "7d", 3)


def fmt_amount(v):
    if v <= 0.0:
        return "0"
    if v >= 10_000:
        return human_tokens(round_half_up(v))
    if v < 0.01:
        return "<0.01"
    if v < 1.0:
        return f"{v:.2f}".rstrip("0").rstrip(".")
    return str(int(v)) if v == int(v) else f"{v:.1f}".rstrip("0").rstrip(".")


def group_label(gid, lang, groups=None):
    special = {
        "gemini": "Gemini",
        "gemini-argon-wtu": "Gemini Argon WTU" if (groups and "gemini-argon" in groups) else "Gemini Argon",
        "3p": "Claude/GPT",
        "claude": "Claude",
        "openai": "OpenAI" if (groups and "gpt" in groups) else "GPT",
        "gpt": "GPT",
        "default": "额度" if lang == "zh" else "Quota",
        "other": "其他" if lang == "zh" else "Other",
    }
    if gid in special:
        return special[gid]
    if gid.startswith("gemini-"):
        return "Gemini " + " ".join(p.capitalize() for p in gid[7:].split("-") if p)
    return gid.replace("_", " ").replace("-", " ")


def _match_group(text, groups):
    mlc = text.lower().strip()
    if not mlc:
        return ""
    mlc_pad = f"-{re.sub(r'[^a-z0-9]+', '-', mlc).strip('-')}-"
    if any(t in mlc for t in ("claude", "opus", "sonnet", "haiku")):
        for sub in ("opus", "sonnet", "haiku"):
            if sub in mlc:
                spec = next((g for g in sorted(groups) if "claude" in g and sub in g), "")
                if spec:
                    return spec
        return next((g for g in ("claude", "3p") if g in groups), "") or next(
            (g for g in sorted(groups) if "claude" in g), ""
        )
    if GPT_RE.search(mlc):
        spec = next(
            (g for g in sorted(groups, key=lambda x: (-len(x), x))
             if ("gpt" in g or "openai" in g) and f"-{g}-" in mlc_pad),
            "",
        )
        if spec:
            return spec
        return next((g for g in ("gpt", "openai", "3p") if g in groups), "") or next(
            (g for g in sorted(groups) if "gpt" in g or "openai" in g), ""
        )
    if any(t in mlc for t in ("gemini", "orchestrator", "neon", "carbon", "argon", "hydrogen")):
        for sub in ("argon", "carbon", "neon", "hydrogen", "flash", "pro"):
            if sub in mlc:
                exact = f"gemini-{sub}"
                specific = next(
                    (
                        g for g in sorted(groups, key=lambda x: (-len(x), x))
                        if g.startswith(exact + "-")
                        and all(f"-{tok}-" in mlc_pad for tok in g[len(exact) + 1:].split("-"))
                    ),
                    "",
                )
                if specific:
                    return specific
                if exact in groups:
                    return exact
                pref = next(
                    (g for g in sorted(groups) if g.startswith(exact + "-") or (g.startswith("gemini-") and sub in g)),
                    "",
                )
                if pref:
                    return pref
        direct = next(
            (g for g in sorted(groups, key=lambda x: (-len(x), x)) if g.startswith("gemini-") and f"-{g}-" in mlc_pad),
            "",
        )
        return direct or ("gemini" if "gemini" in groups else "")
    return ""


def detect_active_group(model_id, model_name, groups):
    return _match_group(model_id, groups) or _match_group(model_name, groups)


class LineBuilder:
    """Appends ANSI segments to a terminal line without exceeding max_w."""

    def __init__(self, max_w, sep, initial=""):
        self.max_w = max_w
        self.sep = sep
        self.sep_w = str_width(sep)
        self.text = initial
        self.width = str_width(initial)

    def add(self, seg, joiner=None, reserve=0):
        if not seg:
            return False
        limit = self.max_w - reserve
        sw = str_width(seg)
        if self.width == 0:
            if sw > limit:
                return False
            self.text, self.width = seg, sw
            return True
        j = self.sep if joiner is None else joiner
        jw = self.sep_w if joiner is None else str_width(j)
        if self.width + jw + sw <= limit:
            self.text += j + seg
            self.width += jw + sw
            return True
        return False

    def add_first(self, candidates, reserve=0):
        return any(self.add(seg, reserve=reserve) for seg in candidates)


# ─── Payload Extraction & Line Renderers ──────────────────────────────────────
def extract_payload(data, lang):
    if not isinstance(data, dict):
        data = {}

    m = data.get("model")
    if isinstance(m, dict):
        model_name = get_str(m, "display_name", "name", "id") or "Antigravity"
        model_id = get_str(m, "id")
    else:
        model_name = (clean_str(m) if isinstance(m, str) else "") or "Antigravity"
        model_id = ""

    ctx = data.get("context_window") if isinstance(data.get("context_window"), dict) else {}
    ctx_pct_f = to_finite_num(ctx.get("used_percentage"))
    if ctx_pct_f is None:
        rem_pct_f = to_finite_num(ctx.get("remaining_percentage"))
        if rem_pct_f is not None:
            ctx_pct_f = 100.0 - max(0.0, min(100.0, rem_pct_f))
    ctx_size_f = to_finite_num(ctx.get("context_window_size"))
    ctx_size = int(ctx_size_f) if ctx_size_f is not None and ctx_size_f >= 1.0 else None

    # Keep displayed token ratio consistent with used_percentage (never use cumulative total_input_tokens).
    ctx_used = None
    if ctx_pct_f is not None and ctx_size is not None:
        ctx_used = round_half_up((max(0.0, min(100.0, ctx_pct_f)) / 100.0) * ctx_size)
    else:
        cur_u = ctx.get("current_usage") if isinstance(ctx.get("current_usage"), dict) else {}
        cur_vals = [
            int(v) for v in (
                to_finite_num(cur_u.get(k))
                for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
            ) if v is not None and v >= 0
        ]
        if cur_vals:
            ctx_used = sum(cur_vals)
        if ctx_pct_f is None and ctx_used is not None and ctx_size is not None:
            ctx_pct_f = 100.0 if ctx_used >= ctx_size else (ctx_used / ctx_size) * 100.0

    vcs = data.get("vcs")
    if isinstance(vcs, dict):
        vcs_branch = get_str(vcs, "branch", "ref")
        vcs_dirty = vcs.get("dirty") is True or vcs.get("is_dirty") is True
        raw_vt = get_str(vcs, "type").lower()
        vcs_type = raw_vt if raw_vt and len(raw_vt) <= 8 else "git"
    else:
        vcs_branch = clean_str(vcs) if isinstance(vcs, str) else ""
        vcs_dirty, vcs_type = False, "git"

    sb = data.get("sandbox")
    sandbox = (
        ("sandbox" if sb else "") if isinstance(sb, bool)
        else ((get_str(sb, "mode") or "sandbox") if isinstance(sb, dict) and sb.get("enabled") is True else "")
    )

    now_ts = time.time()
    items = []
    raw_quota = data.get("quota") if isinstance(data.get("quota"), dict) else {}
    for k, v in raw_quota.items():
        if not isinstance(v, dict) or v.get("disabled") is True:
            continue
        ck = clean_str(k)
        grp, wlbl, order = parse_quota_key(ck, lang)
        rf = to_finite_num(v.get("remaining_fraction"))
        ra_num = to_finite_num(v.get("remaining_amount"))
        ra_raw = get_str(v, "remaining_amount")
        sec = to_finite_num(v.get("reset_in_seconds"))
        rt = get_str(v, "reset_time")
        reset_ts = parse_iso_timestamp(rt) if rt else None
        if sec is None and reset_ts is not None:
            sec = reset_ts - now_ts
        elif reset_ts is None and sec is not None:
            reset_ts = now_ts + max(0.0, sec)

        # Protobuf omits 0.0 floats; infer 0% only when has_frac=True or a valid reset exists.
        if rf is not None and v.get("has_frac") is not False:
            clamped = max(0.0, min(1.0, rf))
            kind, val, raw_frac = "frac", round_half_up(clamped * 100.0), clamped
        elif ra_num is not None:
            kind, val, raw_frac = "amt", max(0.0, ra_num), None
        elif ra_raw:
            kind, val, raw_frac = "amt_raw", ra_raw, None
        elif v.get("has_frac") is True or (sec is not None and v.get("has_frac") is not False):
            kind, val, raw_frac = "frac", 0, 0.0
        else:
            continue
        items.append({
            "g": grp, "o": order, "w": wlbl, "k": ck,
            "kind": kind, "val": val, "raw_frac": raw_frac, "sec": sec, "reset_ts": reset_ts,
        })
    items.sort(key=lambda x: (x["g"], x["o"], x["k"]))

    cols_f = to_finite_num(data.get("terminal_width"))
    tasks_f = to_finite_num(data.get("task_count"))
    ws = data.get("workspace") if isinstance(data.get("workspace"), dict) else {}
    subs = data.get("subagents")
    run_subs, sub_models = 0, []
    if isinstance(subs, list):
        for s in subs:
            if isinstance(s, dict) and s.get("status") == "running":
                run_subs += 1
                sm = get_str(s, "model")
                if sm:
                    sub_models.append(sm)
    return {
        "now_ts": now_ts,
        "model_name": model_name,
        "model_id": model_id,
        "plan_tier": get_str(data, "plan_tier"),
        "ctx_pct": round_half_up(max(0.0, min(100.0, ctx_pct_f))) if ctx_pct_f is not None else None,
        "ctx_used": ctx_used,
        "ctx_size": ctx_size,
        "cols": max(24, int(cols_f)) if cols_f is not None and cols_f > 0 else 120,
        "tasks": int(tasks_f) if tasks_f is not None and tasks_f > 0 else 0,
        "run_subs": run_subs,
        "sub_models": sub_models,
        "cycle_mode": get_str(data, "cycle_mode"),
        "vcs_type": vcs_type,
        "vcs_branch": vcs_branch,
        "vcs_dirty": vcs_dirty,
        "sandbox": sandbox,
        "ws_proj": get_str(ws, "project_dir"),
        "ws_cur": get_str(ws, "current_dir"),
        "raw_cwd": get_str(data, "cwd"),
        "quota_items": items,
    }


def short_model_name(raw, keep_version=False):
    s = clean_str(raw)
    if not s:
        return ""
    s = re.sub(r"\s*\(([^)]+)\)", r"-\1", s)
    gem_pat = r"^gemini[- ]+(?=\d|[a-z])" if keep_version else r"^gemini(?:[- ]+\d+(?:\.\d+)?)?[- ]+(?=[a-z])"
    s = re.sub(gem_pat, "", s, flags=re.IGNORECASE)
    s = re.sub(r"^gpt[- ]+(?=\d)", "", s, flags=re.IGNORECASE)
    s = re.sub(r"^claude[- ]+(?=[a-z])", "", s, flags=re.IGNORECASE)
    s = re.sub(r"[-\s]+", "-", s).strip("-")
    return trunc_plain(s, 18)


def _norm_dir(path):
    s = clean_str(path)
    if not s:
        return ""
    try:
        return os.path.realpath(os.path.expanduser(s))
    except OSError:
        return os.path.abspath(os.path.expanduser(s))


def _pid_matches_worker(pid, script_name):
    if not isinstance(pid, int) or isinstance(pid, bool) or not (1 <= pid <= 2147483647):
        return False
    if not script_name or "/" in script_name or "\\" in script_name or script_name in (".", ".."):
        return False
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError, OverflowError, OSError):
        return False
    proc_dir = f"/proc/{pid}"
    if not os.path.isdir(proc_dir):
        return False
    try:
        with open(f"{proc_dir}/stat", "r", encoding="utf-8", errors="replace") as fp:
            stat_txt = fp.read(4096)
        rparen = stat_txt.rfind(")")
        if rparen != -1:
            fields = stat_txt[rparen + 2:].split()
            if fields and fields[0] in ("Z", "X"):
                return False
    except OSError:
        return False
    try:
        with open(f"{proc_dir}/cmdline", "rb") as fp:
            raw_cmd = fp.read(65536)
        argv = [
            tok.decode("utf-8", errors="replace")
            for tok in raw_cmd.split(b"\x00")
            if tok
        ]
        if not any(os.path.basename(tok) == script_name for tok in argv[:4]):
            return False
    except OSError:
        return False
    return True


def _read_bounded_fd(fd, max_bytes):
    chunks, total = [], 0
    while True:
        buf = os.read(fd, max_bytes + 1 - total)
        if not buf:
            break
        chunks.append(buf)
        total += len(buf)
        if total > max_bytes:
            return None
    return b"".join(chunks)


def read_active_task_models(meta_dir, ws_cur, raw_cwd, ws_proj, max_tasks):
    if not meta_dir or max_tasks <= 0:
        return []
    c_cur = _norm_dir(ws_cur)
    c_raw = _norm_dir(raw_cwd)
    if c_cur and c_raw and c_cur != c_raw:
        return []
    session_cwd = c_cur or c_raw or _norm_dir(ws_proj)
    if not session_cwd:
        return []

    base = os.path.expanduser(meta_dir).rstrip("/") or "/"
    euid = os.geteuid() if hasattr(os, "geteuid") else None
    o_nofollow = getattr(os, "O_NOFOLLOW", 0)
    o_dir = getattr(os, "O_DIRECTORY", 0)
    o_nonblock = getattr(os, "O_NONBLOCK", 0)

    try:
        dir_fd = os.open(base, os.O_RDONLY | o_dir | o_nofollow)
    except OSError:
        return []

    matched, seen_pids = [], set()
    try:
        st_dir = os.fstat(dir_fd)
        if (
            not stat.S_ISDIR(st_dir.st_mode)
            or (st_dir.st_mode & 0o022) != 0
            or (euid is not None and st_dir.st_uid != euid)
        ):
            return []
        with os.scandir(dir_fd) as it:
            scanned = 0
            for entry in it:
                scanned += 1
                if scanned > 256:
                    return []
                name = entry.name
                if name.startswith(".") or not name.endswith(".json"):
                    continue
                stem = name[:-5]
                if not PID_STEM_RE.fullmatch(stem):
                    continue
                try:
                    expected_pid = int(stem)
                except ValueError:
                    continue
                if not (1 <= expected_pid <= 2147483647) or expected_pid in seen_pids:
                    continue
                fd = -1
                try:
                    fd = os.open(name, os.O_RDONLY | o_nofollow | o_nonblock, dir_fd=dir_fd)
                    st_f = os.fstat(fd)
                    if (
                        not stat.S_ISREG(st_f.st_mode)
                        or (st_f.st_mode & 0o022) != 0
                        or st_f.st_size > 8192
                        or (euid is not None and st_f.st_uid != euid)
                    ):
                        continue
                    raw = _read_bounded_fd(fd, 8192)
                    if raw is None:
                        continue
                    rec = json.loads(raw.decode("utf-8", errors="replace"))
                except (OSError, ValueError, RecursionError):
                    continue
                finally:
                    if fd >= 0:
                        try:
                            os.close(fd)
                        except OSError:
                            pass
                if not isinstance(rec, dict):
                    continue
                pid = rec.get("pid")
                if isinstance(pid, bool) or pid != expected_pid:
                    continue
                script_name = get_str(rec, "script")
                if not _pid_matches_worker(pid, script_name):
                    continue
                raw_model = get_str(rec, "model")
                if not raw_model or not short_model_name(raw_model):
                    continue
                target_cwd = _norm_dir(get_str(rec, "launch_cwd", "cwd"))
                if not target_cwd or target_cwd != session_cwd:
                    continue
                seen_pids.add(pid)
                started = to_finite_num(rec.get("started_at"))
                matched.append((started if started is not None else 0.0, pid, raw_model))
    except OSError:
        return []
    finally:
        try:
            os.close(dir_fd)
        except OSError:
            pass

    if len(matched) > max_tasks:
        return []
    matched.sort(key=lambda x: (x[0], x[1]))
    return [m for _, _, m in matched]


def format_activity_tiers(label, total, models):
    if total <= 0:
        return ()
    base = f"{label}:{total}"
    if not models:
        return (base,)
    counts, raw_by_key, short_by_key = {}, {}, {}
    for raw in models[:total]:
        cleaned = clean_str(raw)
        short = short_model_name(cleaned) if cleaned else ""
        if not short:
            continue
        k = cleaned.lower()
        if k not in counts:
            counts[k] = 0
            raw_by_key[k] = cleaned
            short_by_key[k] = short
        counts[k] += 1
    if not counts:
        return (base,)

    lbl_freq = {}
    for lbl in short_by_key.values():
        lk = lbl.lower()
        lbl_freq[lk] = lbl_freq.get(lk, 0) + 1
    for k in counts:
        if lbl_freq[short_by_key[k].lower()] > 1:
            alt = short_model_name(raw_by_key[k], keep_version=True)
            if alt:
                short_by_key[k] = alt

    parts = [f"{short_by_key[k]}×{c}" if c > 1 else short_by_key[k] for k, c in counts.items()]
    rem = total - sum(counts.values())
    if rem > 0:
        parts.append(f"+{rem}")
    full = f"{base} [{', '.join(parts)}]"
    cands = [full]
    if len(parts) > 1:
        first_c = next(iter(counts.values()))
        compact = f"{base} [{parts[0]} +{total - first_c}]"
        if compact != full:
            cands.append(compact)
    cands.append(base)
    return tuple(cands)


def build_activity_candidates(sub_n, sub_models, task_n, task_models):
    sub_t = format_activity_tiers("sub", sub_n, sub_models)
    task_t = format_activity_tiers("task", task_n, task_models)
    if not sub_t or not task_t:
        return sub_t or task_t
    return tuple(f"{s} {t}" for s in sub_t for t in task_t)


def render_line1(st, cfg, lang, pal, tier, ctx_w, sep, max_w, proj_label):
    m_cap = max(min(12, max_w), max_w // 2)
    if tier in ("narrow", "tiny"):
        m_cap = min(m_cap, 24 if tier == "narrow" else 18)

    lb = LineBuilder(max_w, sep, f"{pal['BOLD']}{pal['CYAN']}{trunc_plain(st['model_name'], m_cap)}{pal['RST']}")

    mode_lc = st["cycle_mode"].lower()
    if mode_lc not in ("", "default", "normal", "standard", "accept-edits"):
        if mode_lc in ("plan", "plan-mode"):
            lb.add(f"{pal['YELLOW']}[plan]{pal['RST']}", joiner=" ")
        elif mode_lc in ("auto", "yolo", "full-auto"):
            lb.add(f"{pal['BOLD']}{pal['RED']}[{st['cycle_mode']}]{pal['RST']}", joiner=" ")
        else:
            lb.add(f"{pal['DIM']}[{st['cycle_mode']}]{pal['RST']}", joiner=" ")
    if st["sandbox"]:
        lb.add(f"{pal['YELLOW']}[sandbox]{pal['RST']}", joiner=" ")

    ram_mode = parse_enum(cfg["SHOW_RAM"], "SHOW_RAM")
    ram_info = read_linux_ram() if ram_mode != "never" else None
    ram_cands = ram_candidates(ram_info, ram_mode, tier, pal)
    ram_crit = bool(ram_cands and ram_info is not None and ram_info[0] >= 85)
    sep_w = lb.sep_w
    ram_res = (sep_w + str_width(ram_cands[-1])) if ram_crit else 0

    task_models = (
        read_active_task_models(
            cfg["TASK_META_DIR"],
            st["ws_cur"],
            st["raw_cwd"],
            st["ws_proj"],
            st["tasks"],
        )
        if st["tasks"] > 0 and cfg["TASK_META_DIR"]
        else []
    )
    act_cands = build_activity_candidates(st["run_subs"], st["sub_models"], st["tasks"], task_models)
    act_res = (sep_w + str_width(act_cands[-1])) if act_cands else 0

    plan_cands = ()
    if parse_bool(cfg["SHOW_PLAN"], True):
        days, exp_date = compute_plan_days_left(cfg["PLAN_EXPIRE_DATE"], cfg["PLAN_TZ"])
        styles = ("full", "short", "tiny") if tier.startswith("wide_") else (
            ("short", "tiny") if tier in ("med", "narrow") else ("tiny",)
        )
        plan_cands = tuple(
            p for p in (render_plan(st["plan_tier"], cfg["PLAN_LABEL"], days, exp_date, s, lang, pal) for s in styles) if p
        )
    plan_min_res = (sep_w + str_width(plan_cands[-1])) if plan_cands else 0

    if st["ctx_pct"] is not None:
        r = st["ctx_pct"]
        c = used_color(r, pal)
        tok = (
            f" {pal['DIM']}{human_tokens(st['ctx_used'])}/{human_tokens(st['ctx_size'])}{pal['RST']}"
            if tier in ("wide_airy", "wide_std", "med") and st["ctx_used"] is not None and st["ctx_size"] is not None
            else ""
        )
        if lang == "zh":
            p_full = f"{c}{'已用' if tier.startswith('wide_') else '用'}{r}%{pal['RST']}"
            p_short = f"{c}用{r}%{pal['RST']}"
        else:
            p_full = f"{c}{r}% used{pal['RST']}" if tier.startswith("wide_") else f"{c}{r}%{pal['RST']}"
            p_short = f"{c}{r}%{pal['RST']}"
        if ctx_w > 0:
            bar = render_bar(r, ctx_w, c, "━", "─", pal)
            ctx_cands = (f"ctx {bar} {p_full}{tok}", f"ctx {bar} {p_short}", f"ctx {p_short}")
        else:
            ctx_cands = (f"ctx {p_short}",)
        if not (
            act_res
            and (
                lb.add_first(ctx_cands, reserve=ram_res + plan_min_res + act_res)
                or lb.add_first(ctx_cands, reserve=ram_res + act_res)
            )
        ):
            lb.add_first(ctx_cands, reserve=ram_res)

    if ram_crit:
        if not (act_res and lb.add_first(ram_cands, reserve=act_res)):
            lb.add_first(ram_cands)

    if plan_cands:
        if not (act_res and lb.add_first(plan_cands, reserve=act_res)):
            lb.add_first(plan_cands)

    if ram_cands and not ram_crit:
        lb.add_first(ram_cands, reserve=act_res)

    if act_cands:
        lb.add_first(f"{pal['YELLOW']}{c}{pal['RST']}" for c in act_cands)

    if not proj_label and st["vcs_branch"] and tier.startswith("wide_"):
        sfx, vt = ("*" if st["vcs_dirty"] else ""), st["vcs_type"]
        lb.add_first((
            f"{pal['DIM']}{vt}:{trunc_plain(st['vcs_branch'], 20)}{sfx}{pal['RST']}",
            f"{pal['DIM']}{vt}:{trunc_plain(st['vcs_branch'], 12)}{sfx}{pal['RST']}",
        ))
    return lb.text


def prepare_quota_groups(st):
    """Apply weekly-cap linkage, group items by pool, and compute ordering/minima."""
    items = [dict(it) for it in st["quota_items"]]
    weekly_empty = {
        it["g"] for it in items
        if it["o"] == 3 and ((it["kind"] == "frac" and it["raw_frac"] <= 0.0) or (it["kind"] == "amt" and it["val"] <= 0.0))
    }
    for it in items:
        if it["g"] in weekly_empty and it["o"] < 3:
            if it["kind"] == "frac" and it["raw_frac"] > 0.0:
                it["val"], it["raw_frac"], it["weekly_capped"] = 0, 0.0, True
            elif it["kind"] == "amt" and it["val"] > 0.0:
                it["val"], it["weekly_capped"] = 0.0, True
            elif it["kind"] == "amt_raw":
                it["kind"], it["val"], it["weekly_capped"] = "amt", 0.0, True

    grp_items, grp_min_pct, grp_min_frac, grp_zero_amt = {}, {}, {}, set()
    for it in items:
        g = it["g"]
        grp_items.setdefault(g, []).append(it)
        if it["kind"] == "frac" and (g not in grp_min_frac or it["raw_frac"] < grp_min_frac[g]):
            grp_min_frac[g], grp_min_pct[g] = it["raw_frac"], it["val"]
        elif it["kind"] == "amt" and it["val"] <= 0.0:
            grp_zero_amt.add(g)

    active_grp = detect_active_group(st["model_id"], st["model_name"], grp_items)
    ordered, seen = [], set()
    for g in (active_grp,) + GROUP_PRIORITY + tuple(x for x in grp_items if x != "other") + ("other",):
        if g and g in grp_items and g not in seen:
            ordered.append(g)
            seen.add(g)
    return grp_items, grp_min_pct, grp_min_frac, grp_zero_amt, active_grp, ordered


def render_line2(st, cfg, lang, pal, tier, q_bar_w, sep, g_pad, max_w, prepared=None):
    grp_items, grp_min_pct, grp_min_frac, grp_zero_amt, active_grp, ordered = (
        prepared if prepared is not None else prepare_quota_groups(st)
    )
    if not grp_items:
        return f"{pal['DIM']}{'额度 —' if lang == 'zh' else 'Quota —'}{pal['RST']}"

    reset_fmt = parse_enum(cfg["RESET_FORMAT"], "RESET_FORMAT")
    tz_obj = resolve_tzinfo(cfg["PLAN_TZ"]) if reset_fmt in ("smart", "time", "both") else None

    def is_low(gid):
        return (gid in grp_min_frac and grp_min_frac[gid] < 0.20) or (gid in grp_zero_amt)

    def low_val_str(gid, prefix_zh=True):
        pfx = "剩" if (lang == "zh" and prefix_zh) else ""
        if gid in grp_min_frac and grp_min_frac[gid] <= 0.0:
            return f"{pfx}0%"
        if gid in grp_zero_amt:
            return f"{pfx}0"
        if gid in grp_min_frac:
            pct_txt = "<1%" if grp_min_pct[gid] == 0 else f"{grp_min_pct[gid]}%"
            return f"{pfx}{pct_txt}"
        return ""

    def alert_variants(gid):
        name = group_label(gid, lang, grp_items)
        short_al = f"{pal['BOLD']}{pal['RED']}!{name} {low_val_str(gid, False)}{pal['RST']}"
        full_al = f"{pal['BOLD']}{pal['RED']}!{name} {low_val_str(gid, True)}{pal['RST']}"
        return (full_al, short_al) if full_al != short_al else (short_al,)

    def fmt_group(gid, is_act, layout, rst_mode):
        standby = (not is_act) and bool(active_grp)
        gname = group_label(gid, lang, grp_items)
        head = (
            f"{pal['BOLD']}{pal['CYAN']}▸ {gname}{pal['RST']}{g_pad}" if is_act
            else (f"{pal['DIM']}▹ {gname}{pal['RST']}{g_pad}" if standby else f"{pal['BOLD']}{gname}{pal['RST']}{g_pad}")
        )
        with_bars = layout in ("full", "active_5h")
        parts = []
        for it in grp_items[gid]:
            lbl = f"{pal['DIM']}{it['w']}{pal['RST']}" if standby else it["w"]
            show_rst = (layout == "full") or (layout in ("active_5h", "barless") and it["o"] <= 2)
            rtxt = (
                fmt_reset_text(it["sec"], it["reset_ts"], st["now_ts"], reset_fmt, tz_obj, lang, it["o"], rst_mode)
                if show_rst else ""
            )
            rst = f" {pal['DIM']}↻{rtxt}{pal['RST']}" if rtxt else ""

            if it["kind"] == "frac":
                qc = rem_color(it["raw_frac"], standby, pal)
                pct_txt = "<1%" if (it["raw_frac"] > 0.0 and it["val"] == 0) else f"{it['val']}%"
                vtxt = f"剩{pct_txt}" if lang == "zh" else (
                    f"{pct_txt} left" if (tier == "wide_airy" and with_bars) else pct_txt
                )
                bar_seg = f"{render_bar(it['val'], q_bar_w, qc, '█', '░', pal)} " if (with_bars and q_bar_w > 0) else ""
                parts.append(f"{lbl} {bar_seg}{qc}{vtxt}{pal['RST']}{rst}")
            elif it["kind"] == "amt":
                ac = (pal["BOLD"] + pal["RED"]) if it["val"] <= 0.0 else (pal["DIM"] if standby else pal["GREEN"])
                disp = fmt_amount(it["val"])
                parts.append(f"{lbl} {ac}{'剩' + disp if lang == 'zh' else disp + ' left'}{pal['RST']}{rst}")
            else:
                ac = pal["DIM"] if standby else pal["GREEN"]
                parts.append(f"{lbl} {ac}{'剩' + it['val'] if lang == 'zh' else it['val']}{pal['RST']}{rst}")

        return head + (" " if layout == "compact_tight" else f" {pal['DIM']}·{pal['RST']} ").join(parts)

    sep_w = str_width(sep)
    alerts = {g: alert_variants(g) for g in ordered if is_low(g)}
    alert_w = {g: sep_w + str_width(v[-1]) for g, v in alerts.items()}
    fmt_cache = {}
    full_rst_steps = (
        ("full", "clk", "compact", "short") if reset_fmt == "both"
        else (("full", "compact", "short") if reset_fmt in ("smart", "time") else ("full",))
    )
    short_rst_steps = full_rst_steps if reset_fmt in ("time", "both") else ("short",)

    def build_pass(reserve):
        lb = LineBuilder(max_w, sep)
        omitted, low_alerts, visible_crit = 0, [], set()
        for idx, gid in enumerate(ordered):
            is_act, is_pri = (gid == active_grp), (idx == 0)
            if tier in ("wide_airy", "wide_std"):
                pref = "full"
            elif tier == "med":
                pref = "full" if is_pri else "compact"
            else:
                pref = ("active_5h" if tier == "narrow" else "barless") if is_pri else "omit"

            placed = False
            if pref != "omit":
                pri_res = reserve if (is_pri and reserve > 0 and max_w - reserve >= 12) else 0
                # Keep trailing room for all pending/subsequent low-quota alerts before placing standbys.
                pending_res = (
                    sum(alert_w[g] for g in low_alerts)
                    + sum(alert_w[g] for g in ordered[idx + 1:] if g in alert_w)
                ) if (not is_pri and reserve > 0) else 0
                res = pri_res if is_pri else pending_res
                compact_tail = (("compact", "short"), ("compact_tight", "short"))
                if pref == "full":
                    full_chain = tuple(("full", r) for r in full_rst_steps)
                    if is_pri:
                        chain = (
                            full_chain
                            + tuple(("active_5h", r) for r in short_rst_steps)
                            + tuple(("barless", r) for r in short_rst_steps)
                            + compact_tail
                        )
                    else:
                        chain = full_chain + compact_tail
                elif pref == "active_5h":
                    chain = (
                        tuple(("active_5h", r) for r in short_rst_steps)
                        + tuple(("barless", r) for r in short_rst_steps)
                        + compact_tail
                    )
                elif pref == "barless":
                    chain = tuple(("barless", r) for r in short_rst_steps) + compact_tail
                else:
                    chain = compact_tail

                for layout, rst_mode in chain:
                    ck = (gid, is_act, layout, rst_mode)
                    cand = fmt_cache.get(ck)
                    if cand is None:
                        cand = fmt_group(gid, is_act, layout, rst_mode)
                        fmt_cache[ck] = cand
                    if lb.add(cand, reserve=res):
                        placed = True
                        break
                if not placed and is_pri:
                    lv = low_val_str(gid, True)
                    gname = group_label(gid, lang, grp_items)
                    summary = f"{gname} {lv}".strip()
                    if not lb.add(summary, reserve=pri_res):
                        bud = max_w - pri_res
                        lv_w = str_width(lv)
                        if lv and bud >= lv_w + 2:
                            lb.text = f"{trunc_plain(gname, bud - lv_w - 1)} {lv}"
                        else:
                            lb.text = trunc_plain(summary, bud)
                        lb.width = str_width(lb.text)
                    placed = True

            if placed:
                if is_low(gid):
                    visible_crit.add(gid)
            else:
                omitted += 1
                if is_low(gid):
                    low_alerts.append(gid)

        alerts_shown = 0
        for aidx, agid in enumerate(low_alerts):
            vars_ = alerts[agid]
            rem_al_w = sum(alert_w[g] for g in low_alerts[aidx + 1:])
            added = (
                lb.add(vars_[0], reserve=rem_al_w) or lb.add(vars_[-1])
                if len(vars_) > 1 else lb.add(vars_[0])
            )
            if added:
                alerts_shown += 1
                visible_crit.add(agid)
        if omitted > alerts_shown:
            lb.add(f"{pal['DIM']}+{omitted - alerts_shown}{pal['RST']}")
        return lb.text, low_alerts, alerts_shown, visible_crit

    text, low_alerts, alerts_shown, visible_crit = build_pass(0)
    if low_alerts and alerts_shown < len(low_alerts):
        unshown = [g for g in low_alerts if g not in visible_crit]
        standby_low_res = sum(alert_w[g] for g in ordered[1:] if g in alert_w)
        reserves = list(dict.fromkeys(
            ([standby_low_res] if standby_low_res > 0 else [])
            + [alert_w[g] for g in unshown]
        ))
        best_text, best_crit = text, len(visible_crit)
        for reserve in reserves:
            if max_w - reserve < 12:
                continue
            text2, _, _, visible_crit2 = build_pass(reserve)
            if len(visible_crit2) > best_crit:
                best_text, best_crit = text2, len(visible_crit2)
                if best_crit >= len(visible_crit) + len(unshown):
                    break
        return best_text
    return text


def render_line3(st, pal, sep, max_w, proj_label):
    if not proj_label:
        return ""
    sep_w, proj_full_w = str_width(sep), str_width(proj_label)
    sfx, vt = ("*" if st["vcs_dirty"] else ""), st["vcs_type"]
    git_cands = []
    if st["vcs_branch"]:
        g24 = f"{pal['DIM']}{vt}:{trunc_plain(st['vcs_branch'], 24)}{sfx}{pal['RST']}"
        g12 = f"{pal['DIM']}{vt}:{trunc_plain(st['vcs_branch'], 12)}{sfx}{pal['RST']}"
        git_cands = [g24] if g24 == g12 else [g24, g12]

    proj_avail, chosen_git = max_w, ""
    for cand in git_cands:
        rem = max_w - sep_w - str_width(cand)
        if rem >= proj_full_w or rem >= 20:
            proj_avail, chosen_git = rem, cand
            break

    disp = proj_label if proj_avail >= proj_full_w else trunc_middle(proj_label, proj_avail)
    lb = LineBuilder(max_w, sep, f"{pal['BLUE']}{disp}{pal['RST']}")
    lb.add(chosen_git) if chosen_git else lb.add_first(git_cands)
    return lb.text


def _fmt_iso_ts(ts, tz_obj=None, use_local=False):
    if ts is None:
        return None
    try:
        if tz_obj is not None:
            dt = datetime.datetime.fromtimestamp(ts, tz=tz_obj)
            return dt.isoformat(timespec="seconds")
        dt_utc = datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc)
        if use_local:
            return dt_utc.astimezone().isoformat(timespec="seconds")
        return dt_utc.isoformat(timespec="seconds").replace("+00:00", "Z")
    except (OSError, OverflowError, ValueError):
        return None


def _is_trusted_cache_dir(st_dir, euid):
    if not stat.S_ISDIR(st_dir.st_mode):
        return False
    mode = st_dir.st_mode
    sticky = bool(mode & stat.S_ISVTX)
    if (mode & 0o022) and not sticky:
        return False
    if euid is not None and st_dir.st_uid != euid:
        if not (sticky and st_dir.st_uid == 0):
            return False
    return True


def _protected_cache_targets():
    paths, file_ids = set(), set()
    for p in (__file__, os.path.realpath(__file__), *config_candidates()):
        if not p:
            continue
        try:
            exp = os.path.expanduser(p)
            paths.add(os.path.abspath(exp))
            paths.add(os.path.realpath(exp))
            st_f = os.stat(exp)
            file_ids.add((st_f.st_dev, st_f.st_ino))
        except OSError:
            pass
    return paths, file_ids


def write_quota_cache(st, cfg, prepared=None):
    """Atomically write latest quota snapshot JSON for external tools; never raises."""
    raw_path = clean_str(cfg.get("QUOTA_CACHE_FILE"))
    if not raw_path or not st["quota_items"]:
        return

    dir_fd = -1
    tmp_name = None
    try:
        import secrets

        exp_raw = os.path.expanduser(raw_path)
        seps = ("/", os.sep) + ((os.altsep,) if os.altsep else ())
        if not exp_raw or exp_raw.endswith(seps):
            return
        parent, base = os.path.split(exp_raw)
        if not base or base in (".", ".."):
            return
        parent = parent or "."

        os.makedirs(parent, mode=0o700, exist_ok=True)
        real_parent = os.path.realpath(parent)
        o_dir = getattr(os, "O_DIRECTORY", 0)
        o_nofollow = getattr(os, "O_NOFOLLOW", 0)
        dir_fd = os.open(real_parent, os.O_RDONLY | o_dir | o_nofollow)
        st_p = os.fstat(dir_fd)
        euid = os.geteuid() if hasattr(os, "geteuid") else None
        if not _is_trusted_cache_dir(st_p, euid):
            return

        target = os.path.join(real_parent, base)
        protected_paths, protected_ids = _protected_cache_targets()
        if target in protected_paths or os.path.realpath(target) in protected_paths:
            return
        try:
            st_t = os.lstat(base, dir_fd=dir_fd)
            if (
                not stat.S_ISREG(st_t.st_mode)
                or (euid is not None and st_t.st_uid != euid)
                or (st_t.st_dev, st_t.st_ino) in protected_ids
            ):
                return
        except FileNotFoundError:
            pass

        now_ts = st["now_ts"]
        tz_name = cfg.get("PLAN_TZ", "").strip()
        tz_obj = resolve_tzinfo(tz_name)
        use_local = tz_obj is None
        grp_items, grp_min_pct, grp_min_frac, grp_zero_amt, active_grp, ordered = (
            prepared if prepared is not None else prepare_quota_groups(st)
        )
        win_names = {1: "5h", 2: "1d", 3: "7d"}

        pools = {}
        for gid in ordered:
            windows = []
            for it in grp_items[gid]:
                entry = {
                    "key": it["k"],
                    "window": win_names.get(it["o"], it["k"]),
                    "kind": it["kind"],
                    "remaining_pct": it["val"] if it["kind"] == "frac" else None,
                    "remaining_fraction": it["raw_frac"] if it["raw_frac"] is not None else None,
                    "remaining_amount": it["val"] if it["kind"] != "frac" else None,
                    "reset_in_seconds": round(it["sec"], 1) if it["sec"] is not None else None,
                    "reset_at_utc": _fmt_iso_ts(it["reset_ts"]),
                    "reset_at_local": _fmt_iso_ts(it["reset_ts"], tz_obj=tz_obj, use_local=use_local),
                }
                if it.get("weekly_capped"):
                    entry["weekly_capped"] = True
                windows.append(entry)
            pools[gid] = {
                "min_remaining_pct": grp_min_pct.get(gid),
                "min_remaining_fraction": grp_min_frac[gid] if gid in grp_min_frac else None,
                "exhausted": (gid in grp_zero_amt) or (gid in grp_min_frac and grp_min_frac[gid] <= 0.0),
                "windows": windows,
            }

        if tz_obj is not None:
            tz_label = tz_name
        else:
            now_local = datetime.datetime.fromtimestamp(now_ts, tz=datetime.timezone.utc).astimezone()
            tz_label = now_local.tzname() or "UTC"

        snap = {
            "schema_version": 1,
            "updated_at_utc": _fmt_iso_ts(now_ts),
            "updated_at_local": _fmt_iso_ts(now_ts, tz_obj=tz_obj, use_local=use_local),
            "updated_at_epoch": round(now_ts, 3),
            "tz": tz_label,
            "active_model": {
                "id": st["model_id"],
                "display_name": st["model_name"],
                "pool": active_grp,
            },
            "plan_tier": st["plan_tier"],
            "pools": pools,
        }
        payload = json.dumps(snap, ensure_ascii=False, indent=2) + "\n"

        fd = -1
        open_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | o_nofollow
        for _ in range(8):
            cand = f".quota-cache.{secrets.token_hex(6)}.tmp"
            try:
                fd = os.open(cand, open_flags, 0o600, dir_fd=dir_fd)
                tmp_name = cand
                break
            except FileExistsError:
                continue
        if fd < 0:
            return
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
            tf = os.fdopen(fd, "w", encoding="utf-8")
        except Exception:
            os.close(fd)
            raise
        with tf:
            tf.write(payload)
        os.replace(tmp_name, base, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        tmp_name = None
    except Exception:
        pass
    finally:
        if tmp_name and dir_fd >= 0:
            try:
                os.unlink(tmp_name, dir_fd=dir_fd)
            except OSError:
                pass
        if dir_fd >= 0:
            try:
                os.close(dir_fd)
            except OSError:
                pass


def _render_with_cache_state(data, cfg):
    lang, pal = resolve_lang(cfg["LANG_MODE"]), build_palette()
    st = extract_payload(data, lang)
    prepared = prepare_quota_groups(st)
    cols = st["cols"]
    max_w = cols - 2

    _, tier, ctx_w, q_bar_w, sep_raw, g_pad = next(t for t in WIDTH_TIERS if cols >= t[0])
    sep = f"{pal['DIM']}{sep_raw}{pal['RST']}"
    proj_label = (
        format_project_dir(st["ws_proj"], st["ws_cur"], st["raw_cwd"], parse_bool(cfg["ABBREV_HOME"], True))
        if parse_bool(cfg["SHOW_PATH"], True) else ""
    )

    line1 = render_line1(st, cfg, lang, pal, tier, ctx_w, sep, max_w, proj_label)
    line2 = render_line2(st, cfg, lang, pal, tier, q_bar_w, sep, g_pad, max_w, prepared=prepared)
    line3 = render_line3(st, pal, sep, max_w, proj_label)
    text = f"{line1}\n{line2}\n{line3}\n" if line3 else f"{line1}\n{line2}\n"
    cache_args = (st, cfg, prepared) if (clean_str(cfg.get("QUOTA_CACHE_FILE")) and st["quota_items"]) else None
    return text, cache_args


def render_statusline(data, cfg):
    text, cache_args = _render_with_cache_state(data, cfg)
    if cache_args is not None:
        write_quota_cache(*cache_args)
    return text


# ─── Stdin Timeout Reader & CLI Config Editor ─────────────────────────────────
def read_stdin_safe(first_timeout=0.15, idle_timeout=0.05, total_timeout=0.35):
    """Read stdin with short timeouts on pipes so stalled hosts cannot hang us."""
    try:
        fd = sys.stdin.fileno()
        if stat.S_ISREG(os.fstat(fd).st_mode):
            return sys.stdin.buffer.read().decode("utf-8", errors="replace")
    except Exception:
        try:
            return (
                sys.stdin.buffer.read().decode("utf-8", errors="replace")
                if hasattr(sys.stdin, "buffer") else sys.stdin.read()
            )
        except Exception:
            return ""

    chunks, deadline, first = [], time.monotonic() + total_timeout, True
    while True:
        rem = deadline - time.monotonic()
        if rem <= 0:
            break
        try:
            ready, _, _ = select.select([fd], [], [], min(first_timeout if first else idle_timeout, rem))
            if not ready:
                if first:
                    break
                cur = b"".join(chunks).decode("utf-8", errors="replace")
                try:
                    json.loads(cur)
                    return cur
                except Exception:
                    continue
            chunk = os.read(fd, 65536)
        except (OSError, ValueError):
            break
        if not chunk:
            break
        chunks.append(chunk)
        first = False
    return b"".join(chunks).decode("utf-8", errors="replace")


def write_stdout_safe(text):
    if sys.stdout is None:
        return
    try:
        if hasattr(sys.stdout, "buffer"):
            sys.stdout.buffer.write(text.encode("utf-8", errors="replace"))
            sys.stdout.buffer.flush()
        else:
            sys.stdout.write(text)
            sys.stdout.flush()
    except BrokenPipeError:
        try:
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, sys.stdout.fileno())
            os.close(devnull)
        except Exception:
            pass
    except OSError:
        pass


def format_conf_value(val):
    s = clean_str(val)
    if not s or not any(ch in s for ch in (" ", "\t", "#", '"', "'")):
        return s
    if '"' not in s:
        return f'"{s}"'
    return f"'{s}'" if "'" not in s else f'"{s.replace(chr(34), chr(39))}"'


def _extract_inline_comment(rhs):
    s = rhs.lstrip()
    if s and s[0] in ("'", '"'):
        q = s[0]
        m = re.match(rf"^\s*{q}[^{q}]*{q}(\s*#.*)$", rhs)
    else:
        m = re.search(r"((?:^|\s+)#.*)$", rhs)
    if not m:
        return ""
    c = m.group(1)
    return c if c[0].isspace() else " " + c


def validate_conf_update(key, val):
    if key not in DEFAULTS:
        raise ValueError(f"Unknown key: {key} (valid: {', '.join(DEFAULTS)})")
    s = clean_str(val)
    if key in CONFIG_ENUMS:
        low = s.lower()
        if low not in CONFIG_ENUMS[key]:
            raise ValueError(f"Invalid {key}={val!r} (expected: {', '.join(CONFIG_ENUMS[key])})")
        return low
    if key == "PLAN_EXPIRE_DATE" and s and parse_iso_date(s) is None:
        raise ValueError(f"Invalid PLAN_EXPIRE_DATE={s!r} (expected YYYY-MM-DD or empty)")
    if key == "PLAN_TZ" and s and resolve_tzinfo(s) is None:
        raise ValueError(f"Invalid PLAN_TZ={s!r} (expected IANA timezone like Asia/Shanghai or empty)")
    return s


def update_config_file(path, updates):
    import tempfile

    target = os.path.realpath(path)
    parent = os.path.dirname(target)
    os.makedirs(parent, exist_ok=True)
    lines, orig_mode = [], None
    try:
        st_info = os.stat(target)
    except FileNotFoundError:
        st_info = None
    if st_info is not None:
        if not stat.S_ISREG(st_info.st_mode):
            raise OSError(f"Refusing to replace non-regular file: {target}")
        orig_mode = st_info.st_mode & 0o777
        with open(target, "r", encoding="utf-8-sig", errors="replace") as fp:
            lines = fp.readlines()

    out_lines, seen = [], set()
    for raw in lines:
        stripped = raw.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            k_part, rhs = raw.split("=", 1)
            k = k_part.strip()
            if k in updates:
                if k not in seen:
                    comment = _extract_inline_comment(rhs.rstrip("\r\n"))
                    out_lines.append(f"{k}={format_conf_value(updates[k])}{comment}\n")
                    seen.add(k)
                continue
        out_lines.append(raw if raw.endswith("\n") else raw + "\n")
    for k, v in updates.items():
        if k not in seen:
            out_lines.append(f"{k}={format_conf_value(v)}\n")

    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=parent, prefix=".statusline.conf.", delete=False
        ) as tf:
            tmp_path = tf.name
            tf.writelines(out_lines)
            tf.flush()
            os.fsync(tf.fileno())
        if orig_mode is not None:
            os.chmod(tmp_path, orig_mode)
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise


def handle_cli_args(argv):
    import argparse

    parser = argparse.ArgumentParser(
        prog=os.path.basename(sys.argv[0]) or "statusline.py",
        description="Antigravity CLI statusline (no args: render stdin JSON; flags: update statusline.conf).",
    )
    parser.add_argument("--config", action="store_true", help="Show active config path and effective settings")
    flag_specs = (
        ("--lang",         "LANG_MODE",        "UI language",                         CONFIG_ENUMS["LANG_MODE"],    None),
        ("--ram",          "SHOW_RAM",         "Host RAM indicator mode",             CONFIG_ENUMS["SHOW_RAM"],     None),
        ("--reset-format", "RESET_FORMAT",     "Quota reset display format",          CONFIG_ENUMS["RESET_FORMAT"], None),
        ("--plan",         "SHOW_PLAN",        "Show plan tier segment",              CONFIG_ENUMS["SHOW_PLAN"],    None),
        ("--plan-label",   "PLAN_LABEL",       "Custom plan label ('' clears)",       None,                         "TEXT"),
        ("--expire",       "PLAN_EXPIRE_DATE", "Renewal date YYYY-MM-DD ('' clears)", None,                         "DATE"),
        ("--tz",           "PLAN_TZ",          "IANA timezone ('' uses local)",       None,                         "TZ"),
        ("--path",          "SHOW_PATH",        "Show line 3 directory & branch",       CONFIG_ENUMS["SHOW_PATH"],    None),
        ("--abbrev-home",       "ABBREV_HOME",      "Abbreviate $HOME as ~",                 CONFIG_ENUMS["ABBREV_HOME"],  None),
        ("--task-meta-dir",     "TASK_META_DIR",    "Active task metadata dir ('' clears)",  None,                         "DIR"),
        ("--quota-cache-file",  "QUOTA_CACHE_FILE", "Quota snapshot JSON path ('' clears)",  None,                         "FILE"),
    )
    for flag, _, help_txt, choices, metavar in flag_specs:
        kw = {"help": help_txt}
        if choices:
            kw["choices"] = choices
        if metavar:
            kw["metavar"] = metavar
        parser.add_argument(flag, **kw)
    parser.add_argument("--set", dest="set_pairs", action="append", metavar="KEY=VALUE", help="Set any config key")

    args = parser.parse_args(argv)
    updates = {}
    try:
        for flag, key, _, _, _ in flag_specs:
            val = getattr(args, flag.lstrip("-").replace("-", "_"))
            if val is not None:
                updates[key] = validate_conf_update(key, val)
        for pair in args.set_pairs or ():
            if "=" not in pair:
                raise ValueError(f"Expected KEY=VALUE for --set, got: {pair!r}")
            k, v = pair.split("=", 1)
            updates[k.strip()] = validate_conf_update(k.strip(), v)
    except ValueError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2

    cands = config_candidates()
    conf_path = next((p for p in cands if p and os.path.isfile(p)), cands[0])
    if updates:
        try:
            update_config_file(conf_path, updates)
        except OSError as exc:
            sys.stderr.write(f"error writing {conf_path}: {exc}\n")
            return 1
        write_stdout_safe(
            f"Updated {clean_str(conf_path)}: "
            + ", ".join(f"{k}={format_conf_value(v)}" for k, v in updates.items()) + "\n"
        )

    if args.config or not updates:
        cfg = load_config()
        active = clean_str(next((p for p in cands if p and os.path.isfile(p)), "(defaults)"))
        write_stdout_safe(f"Config: {active}\n" + "".join(f"  {k}={cfg[k]}\n" for k in DEFAULTS))
    return 0


def main():
    if len(sys.argv) > 1:
        sys.exit(handle_cli_args(sys.argv[1:]))
    cfg = load_config()
    raw = read_stdin_safe()
    try:
        data = json.loads(raw) if raw.strip() else {}
    except Exception:
        data = {}

    text, cache_args = _render_with_cache_state(data, cfg)
    write_stdout_safe(text)
    if cache_args is not None:
        write_quota_cache(*cache_args)


if __name__ == "__main__":
    main()
