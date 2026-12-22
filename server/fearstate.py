"""Fear state file format, shared by the server and scripts/set_fear.py.

Mirrors extension/fear-tracker@local/state.js; keep the two in sync.
"""

import json
import os
import re
import tempfile
import time
from pathlib import Path

DEFAULT_MAX = 12
MAX_LIMIT = 30
MAX_COUNTDOWNS = 3
COUNTDOWN_LIMIT = 30
NAME_LIMIT = 32
SHORT_RESTS = 2  # short rests allowed per long rest
MONTHS = ("Praios", "Rondra", "Efferd", "Travia", "Boron", "Hesinde", "Firun",
          "Tsa", "Phex", "Peraine", "Ingerimm", "Rahja", "Namenloser")
COUNTDOWN_ID = re.compile(r"[A-Za-z0-9_-]{1,16}")
JSON_NAME = "fear.json"
TXT_NAME = "fear.txt"
TABLE_NAME = "table.json"
DEFAULT_TABLE_PORT = 8766


def default_state_dir() -> Path:
    if env := os.environ.get("FEAR_STATE_DIR"):
        return Path(env).expanduser()
    config = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(config) / "fear-tracker"


def default_state() -> dict:
    return {"fear": 0, "max": DEFAULT_MAX, "updated": 0, "countdowns": [],
            "shortRests": SHORT_RESTS, "longRestAt": 0, "date": normalize_date(None)}


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def clamp(value: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, value))


def normalize_countdowns(raw) -> list:
    """Return the valid countdowns (at most MAX_COUNTDOWNS), dropping bad entries."""
    if not isinstance(raw, list):
        return []
    result, seen = [], set()
    for c in raw:
        if len(result) == MAX_COUNTDOWNS:
            break
        if not isinstance(c, dict) or not _is_int(c.get("start")):
            continue
        cid = c.get("id")
        if not isinstance(cid, str) or not COUNTDOWN_ID.fullmatch(cid) or cid in seen:
            continue
        start = clamp(c["start"], 1, COUNTDOWN_LIMIT)
        value = c.get("value")
        name = c.get("name")
        result.append({
            "id": cid,
            "name": name.strip()[:NAME_LIMIT] if isinstance(name, str) else "",
            "start": start,
            "value": clamp(value, 0, start) if _is_int(value) else start,
            "kind": "progress" if c.get("kind") == "progress" else "consequence",
        })
        seen.add(cid)
    return result


def days_in_month(month: int) -> int:
    """Every month (1-13) has 30 days, except the thirteenth (Namenloser) with 5."""
    return 5 if month == len(MONTHS) else 30


def normalize_date(raw) -> dict:
    """Return a valid {day, month} (both 1-based); anything unusable becomes 1."""
    raw = raw if isinstance(raw, dict) else {}
    day, month = raw.get("day"), raw.get("month")
    month = clamp(month, 1, len(MONTHS)) if _is_int(month) else 1
    return {"day": clamp(day, 1, days_in_month(month)) if _is_int(day) else 1, "month": month}


def normalize(raw) -> dict | None:
    """Return a clamped {fear, max, updated, countdowns, shortRests, longRestAt, date}
    dict, or None if unusable.

    shortRests is how many short rests are left before a long rest is due (0-2);
    longRestAt is the time (unix ms) of the last long rest, 0 if none was taken.
    """
    if not isinstance(raw, dict) or not _is_int(raw.get("fear")):
        return None
    max_ = clamp(raw["max"], 1, MAX_LIMIT) if _is_int(raw.get("max")) else DEFAULT_MAX
    updated = raw.get("updated")
    short_rests = raw.get("shortRests")
    long_rest_at = raw.get("longRestAt")
    return {
        "fear": clamp(raw["fear"], 0, max_),
        "max": max_,
        "updated": updated if _is_int(updated) else 0,
        "countdowns": normalize_countdowns(raw.get("countdowns")),
        "shortRests": clamp(short_rests, 0, SHORT_RESTS) if _is_int(short_rests) else SHORT_RESTS,
        "longRestAt": long_rest_at if _is_int(long_rest_at) and long_rest_at > 0 else 0,
        "date": normalize_date(raw.get("date")),
    }


def read_state(state_dir: Path) -> dict | None:
    try:
        raw = json.loads((state_dir / JSON_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return normalize(raw)


def pip_text(fear: int, max_: int) -> str:
    return "●" * fear + "○" * (max_ - fear)


def _write_atomic(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def normalize_table_config(raw) -> dict:
    """Return {enabled, port} for the table view; anything unusable means disabled."""
    if not isinstance(raw, dict):
        return {"enabled": False, "port": DEFAULT_TABLE_PORT}
    port = raw.get("port")
    return {
        "enabled": raw.get("enabled") is True,
        "port": port if _is_int(port) and 1024 <= port <= 65535 else DEFAULT_TABLE_PORT,
    }


def read_table_config(state_dir: Path) -> dict:
    try:
        raw = json.loads((state_dir / TABLE_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = None
    return normalize_table_config(raw)


def write_table_config(state_dir: Path, enabled: bool, port: int = DEFAULT_TABLE_PORT) -> dict:
    """Atomically write table.json (the extension's "Table view" setting)."""
    config = normalize_table_config({"enabled": bool(enabled), "port": port})
    state_dir.mkdir(parents=True, exist_ok=True)
    _write_atomic(state_dir / TABLE_NAME, json.dumps(config) + "\n")
    return config


def write_state(state_dir: Path, fear: int, max_: int, countdowns=(),
                short_rests: int = SHORT_RESTS, long_rest_at: int = 0,
                date: dict | None = None) -> dict:
    """Clamp and atomically write fear.json and fear.txt. Returns the state."""
    max_ = clamp(max_, 1, MAX_LIMIT)
    state = {
        "fear": clamp(fear, 0, max_),
        "max": max_,
        "updated": int(time.time() * 1000),
        "countdowns": normalize_countdowns(list(countdowns)),
        "shortRests": clamp(short_rests, 0, SHORT_RESTS),
        "longRestAt": max(0, long_rest_at),
        "date": normalize_date(date),
    }
    state_dir.mkdir(parents=True, exist_ok=True)
    _write_atomic(state_dir / JSON_NAME, json.dumps(state, separators=(",", ":")) + "\n")
    _write_atomic(state_dir / TXT_NAME, pip_text(state["fear"], state["max"]))
    return state
