"""Desks: one private folder per department or client. Settings, house rules, rulings, post ledger."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .engine import EngineError, read_json, write_json

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
VERDICTS = ("approve", "reject", "exceptional")
DEFAULTS = {
    "brief": "",
    "clips": 5,
    "min_seconds": 15,
    "max_seconds": 60,
    "pool": 40,
    "editor_model": "qwen3-vl:4b-instruct",
    "captions": True,
    "caption_color": "FFFFFF",
    "caption_font": "Arial Black",
    "title_font_file": "",
    "platforms": ["instagram", "youtube_shorts"],
    "post_days": ["mon", "wed", "fri"],
    "post_times": ["12:00"],
    "timezone": "",
}


def desk_folder(root, name):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", name):
        raise EngineError("Desk names use lowercase letters, numbers and dashes (example: night-show).")
    return root / "00_SYSTEM" / "Editorial_Rules" / "desks" / name


class Desk:
    def __init__(self, root, name="default"):
        self.name = name
        self.folder = desk_folder(root, name)
        self.file = self.folder / "desk.json"
        if name != "default" and not self.file.is_file():
            raise EngineError(f"Desk '{name}' does not exist yet. Create it with: desk {name} --create")
        self.settings = self.check(read_json(self.file) if self.file.is_file() else {})

    @classmethod
    def create(cls, root, name):
        """Never overwrites a file that is already there."""
        folder = desk_folder(root, name)
        if not (folder / "desk.json").exists():
            write_json(folder / "desk.json", DEFAULTS)
        if not (folder / "house.md").exists():
            (folder / "house.md").touch()
        return cls(root, name)

    def check(self, value):
        if not isinstance(value, dict):
            raise EngineError(f"{self.file} must contain a JSON object.")
        unknown = sorted(set(value) - set(DEFAULTS))
        if unknown:
            raise EngineError(f"Unknown setting in {self.file}: {', '.join(unknown)}")
        s = {**DEFAULTS, **value}

        def need(ok, message):
            if not ok:
                raise EngineError(f"{self.file}: {message}")
        for key, default in DEFAULTS.items():
            need(type(s[key]) is type(default), f"'{key}' has the wrong type")
        need(1 <= s["clips"] <= 20, "'clips' must be 1 to 20")
        need(2 <= s["min_seconds"] < s["max_seconds"] <= 600, "need 2 <= min_seconds < max_seconds <= 600")
        need(s["clips"] <= s["pool"] <= 400, "'pool' must be between 'clips' and 400")
        need(re.fullmatch(r"[0-9A-Fa-f]{6}", s["caption_color"]), "'caption_color' must look like FFFFFF")
        need(re.fullmatch(r"[\w -]{1,60}", s["caption_font"]), "'caption_font' must be a plain font name")
        need(s["platforms"] and all(isinstance(p, str) and re.fullmatch(r"[a-z0-9_]{2,30}", p) for p in s["platforms"]),
             "'platforms' must list names such as instagram")
        need(s["post_days"] and all(d in DAYS for d in s["post_days"]), "'post_days' must use mon..sun")
        need(s["post_times"] and all(isinstance(t, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t)
                                     for t in s["post_times"]), "'post_times' must look like 17:30")
        if s["timezone"]:
            try:
                ZoneInfo(s["timezone"])
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise EngineError(f"{self.file}: unknown timezone {s['timezone']}") from exc
        return s

    def zone(self):
        return ZoneInfo(self.settings["timezone"]) if self.settings["timezone"] else None

    def house_rules(self, limit=1200):
        path = self.folder / "house.md"
        if not path.is_file():
            return ""
        text = path.read_text(encoding="utf-8").strip()
        if len(text.encode("utf-8")) > limit:
            raise EngineError(f"{path} is longer than {limit} bytes. Shorten it so the local model can hold it.")
        return text

    def _read(self, name):
        path = self.folder / name
        rows = []
        if path.is_file():
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if line.strip():
                    try:
                        rows.append(json.loads(line))
                    except json.JSONDecodeError as exc:
                        raise EngineError(f"{path} line {number} is damaged. Fix or remove that line; nothing was changed.") from exc
        return rows

    def _append(self, name, rows):
        if not rows:
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        with (self.folder / name).open("a", encoding="utf-8") as out:
            out.writelines(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows)
            out.flush()
            os.fsync(out.fileno())

    def rulings(self):
        """Latest ruling per moment wins; the file keeps every earlier one."""
        latest = {}
        for row in self._read("rulings.jsonl"):
            latest.pop(row["moment_id"], None)
            latest[row["moment_id"]] = row
        return list(latest.values())

    def add_rulings(self, rows):
        fields = ("run_id", "moment_id", "verdict", "note", "start", "end", "title")
        known = {tuple(r.get(f) for f in fields) for r in self._read("rulings.jsonl")}
        fresh = [{"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **r}
                 for r in rows if tuple(r.get(f) for f in fields) not in known]
        self._append("rulings.jsonl", fresh)
        return len(fresh)

    def examples(self, limit=6):
        """Recent rulings with the strongest teaching value: exceptional, explained rejects, approvals."""
        rows = self.rulings()[::-1]
        groups = [[r for r in rows if r["verdict"] == "exceptional"],
                  [r for r in rows if r["verdict"] == "reject" and r.get("note")],
                  [r for r in rows if r["verdict"] == "approve"]]
        picked = []
        while len(picked) < limit and any(groups):
            for group in groups:
                if group and len(picked) < limit:
                    picked.append(group.pop(0))
        return [{"verdict": r["verdict"], "note": r.get("note", "")[:160], "excerpt": r.get("excerpt", "")[:140],
                 "title": r.get("title", "")} for r in picked]

    def posts(self):
        return self._read("posts.jsonl")

    def add_posts(self, rows):
        known = {(r["delivery"], r["moment_id"], r["platform"]) for r in self.posts()}
        self._append("posts.jsonl", [r for r in rows if (r["delivery"], r["moment_id"], r["platform"]) not in known])

    def scoreboard(self):
        board = {}
        for r in self.rulings():
            for editor in r.get("editors", ["unknown"]):
                row = board.setdefault(editor, {"approve": 0, "reject": 0, "exceptional": 0})
                row[r["verdict"]] += 1
        for row in board.values():
            total = sum(row[v] for v in VERDICTS)
            row["reviewed"] = total
            row["kept_percent"] = round(100 * (row["approve"] + row["exceptional"]) / total)
        return board
