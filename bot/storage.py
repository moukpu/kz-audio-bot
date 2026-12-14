"""Storage layer for Part 1 & Part 2 textbook transcripts, per-user preferences, and audio file_id cache."""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from pathlib import Path, PureWindowsPath

ROOT = Path(__file__).resolve().parent.parent
USER_DB_SQLITE = ROOT / "bot_users.db"

PART_SOURCES = {
    1: (ROOT / "data" / "transcripts_db.json", ROOT / "data" / "audio"),
    2: (ROOT / "data" / "part2" / "transcripts_db.json", ROOT / "data" / "part2" / "audio"),
}


class UserPrefs:
    """Stores each user's active part (1/2), classifier mode ('page'/'lesson'), menu_offset, and audio file_id cache."""

    def __init__(self, db_path: Path = USER_DB_SQLITE) -> None:
        self.db_path = db_path
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS user_prefs (
                    user_id INTEGER PRIMARY KEY,
                    part INTEGER NOT NULL DEFAULT 1,
                    mode TEXT NOT NULL DEFAULT 'page',
                    menu_offset INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS audio_cache_v2 (
                    part INTEGER NOT NULL,
                    track_id INTEGER NOT NULL,
                    file_id TEXT NOT NULL,
                    PRIMARY KEY (part, track_id)
                )
                """
            )
            cols = {row[1] for row in conn.execute("PRAGMA table_info(user_prefs)").fetchall()}
            if "menu_offset" not in cols:
                conn.execute("ALTER TABLE user_prefs ADD COLUMN menu_offset INTEGER NOT NULL DEFAULT 0")
            if "part" not in cols:
                conn.execute("ALTER TABLE user_prefs ADD COLUMN part INTEGER NOT NULL DEFAULT 1")
            conn.commit()

    def get_state(self, user_id: int) -> tuple[int, str, int]:
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT part, mode, menu_offset FROM user_prefs WHERE user_id = ?", (user_id,)
            ).fetchone()
            return (int(row[0]), str(row[1]), int(row[2])) if row else (1, "page", 0)

    def get_part(self, user_id: int) -> int:
        return self.get_state(user_id)[0]

    def set_part(self, user_id: int, part: int) -> None:
        part = 2 if int(part) == 2 else 1
        _, mode, _ = self.get_state(user_id)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO user_prefs (user_id, part, mode, menu_offset) VALUES (?, ?, ?, 0)
                ON CONFLICT(user_id) DO UPDATE SET part = excluded.part, menu_offset = 0
                """,
                (user_id, part, mode),
            )
            conn.commit()

    def get_mode(self, user_id: int) -> str:
        return self.get_state(user_id)[1]

    def toggle_mode(self, user_id: int) -> str:
        part, mode, _ = self.get_state(user_id)
        new_mode = "lesson" if mode == "page" else "page"
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO user_prefs (user_id, part, mode, menu_offset) VALUES (?, ?, ?, 0)
                ON CONFLICT(user_id) DO UPDATE SET mode = excluded.mode, menu_offset = 0
                """,
                (user_id, part, new_mode),
            )
            conn.commit()
        return new_mode

    def get_offset(self, user_id: int) -> int:
        return self.get_state(user_id)[2]

    def set_offset(self, user_id: int, offset: int) -> None:
        part, mode, _ = self.get_state(user_id)
        offset = max(0, int(offset))
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO user_prefs (user_id, part, mode, menu_offset) VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET menu_offset = excluded.menu_offset
                """,
                (user_id, part, mode, offset),
            )
            conn.commit()

    def get_audio_file_id(self, part: int, track_id: int) -> str | None:
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT file_id FROM audio_cache_v2 WHERE part = ? AND track_id = ?", (part, track_id)
            ).fetchone()
            return row[0] if row else None

    def set_audio_file_id(self, part: int, track_id: int, file_id: str) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO audio_cache_v2 (part, track_id, file_id) VALUES (?, ?, ?)
                ON CONFLICT(part, track_id) DO UPDATE SET file_id = excluded.file_id
                """,
                (part, track_id, file_id),
            )
            conn.commit()


class PartCatalog:
    """Index of transcripts for a single textbook part."""

    def __init__(self, part: int, json_path: Path, audio_dir: Path) -> None:
        self.part = part
        self.items: list[dict] = []
        self.by_id: dict[int, dict] = {}
        self.by_page: dict[int, list[dict]] = defaultdict(list)
        self.by_lesson: dict[str, list[dict]] = defaultdict(list)
        self.lessons: list[str] = []
        self.pages: list[int] = []

        if not json_path.exists():
            return

        data = json.loads(json_path.read_text(encoding="utf-8"))
        for item in data:
            tid = int(item["id"])
            page = int(item.get("printed_page") or item.get("pdf_page") or 0)
            lesson = str(item.get("lesson") or f"Стр. {page}").strip()
            raw_audio = str(item.get("audio_file") or "")
            audio_name = PureWindowsPath(raw_audio).name if raw_audio else ""
            item["part"] = part
            item["resolved_audio_path"] = str(audio_dir / audio_name) if audio_name else ""

            self.items.append(item)
            self.by_id[tid] = item
            self.by_page[page].append(item)
            self.by_lesson[lesson].append(item)
            if lesson not in self.lessons:
                self.lessons.append(lesson)

        self.pages = sorted(self.by_page.keys())


class MultiPartCatalog:
    """Holds Part 1 (27 tracks) and Part 2 (28 tracks) cleanly."""

    def __init__(self) -> None:
        self.parts: dict[int, PartCatalog] = {}
        self.reload()

    def reload(self) -> int:
        self.parts = {p: PartCatalog(p, jpath, adir) for p, (jpath, adir) in PART_SOURCES.items()}
        return sum(len(pc.items) for pc in self.parts.values())

    def get(self, part: int) -> PartCatalog:
        return self.parts.get(part, self.parts[1])

    def get_item(self, part: int, tid: int) -> dict | None:
        return self.get(part).by_id.get(tid)
