"""Storage layer for textbook transcripts, per-user preferences, and Telegram audio file_id cache."""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from pathlib import Path, PureWindowsPath

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_JSON = ROOT / "data" / "transcripts_db.json"
AUDIO_DIR = ROOT / "data" / "audio"
USER_DB_SQLITE = ROOT / "bot_users.db"


class UserPrefs:
    """Stores each Telegram user's classifier mode, saved pagination offset, and cached audio file_ids."""

    def __init__(self, db_path: Path = USER_DB_SQLITE) -> None:
        self.db_path = db_path
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS user_prefs (
                    user_id INTEGER PRIMARY KEY,
                    mode TEXT NOT NULL DEFAULT 'page',
                    menu_offset INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS audio_cache (
                    track_id INTEGER PRIMARY KEY,
                    file_id TEXT NOT NULL
                )
                """
            )
            cols = {row[1] for row in conn.execute("PRAGMA table_info(user_prefs)").fetchall()}
            if "menu_offset" not in cols:
                conn.execute("ALTER TABLE user_prefs ADD COLUMN menu_offset INTEGER NOT NULL DEFAULT 0")
            conn.commit()

    def get_mode(self, user_id: int) -> str:
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute("SELECT mode FROM user_prefs WHERE user_id = ?", (user_id,)).fetchone()
            return row[0] if row else "page"

    def set_mode(self, user_id: int, mode: str) -> None:
        if mode not in ("page", "lesson"):
            raise ValueError(f"Invalid mode: {mode}")
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO user_prefs (user_id, mode, menu_offset) VALUES (?, ?, 0)
                ON CONFLICT(user_id) DO UPDATE SET mode = excluded.mode, menu_offset = 0
                """,
                (user_id, mode),
            )
            conn.commit()

    def toggle_mode(self, user_id: int) -> str:
        new_mode = "lesson" if self.get_mode(user_id) == "page" else "page"
        self.set_mode(user_id, new_mode)
        return new_mode

    def get_offset(self, user_id: int) -> int:
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute("SELECT menu_offset FROM user_prefs WHERE user_id = ?", (user_id,)).fetchone()
            return int(row[0]) if row else 0

    def set_offset(self, user_id: int, offset: int) -> None:
        offset = max(0, int(offset))
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO user_prefs (user_id, mode, menu_offset) VALUES (?, 'page', ?)
                ON CONFLICT(user_id) DO UPDATE SET menu_offset = excluded.menu_offset
                """,
                (user_id, offset),
            )
            conn.commit()

    def get_audio_file_id(self, track_id: int) -> str | None:
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute("SELECT file_id FROM audio_cache WHERE track_id = ?", (track_id,)).fetchone()
            return row[0] if row else None

    def set_audio_file_id(self, track_id: int, file_id: str) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO audio_cache (track_id, file_id) VALUES (?, ?)
                ON CONFLICT(track_id) DO UPDATE SET file_id = excluded.file_id
                """,
                (track_id, file_id),
            )
            conn.commit()


class TranscriptCatalog:
    """Loads transcripts_db.json and indexes entries by page and by lesson."""

    def __init__(self, json_path: Path = DEFAULT_DB_JSON) -> None:
        self.json_path = json_path
        self.items: list[dict] = []
        self.by_id: dict[int, dict] = {}
        self.by_page: dict[int, list[dict]] = defaultdict(list)
        self.by_lesson: dict[str, list[dict]] = defaultdict(list)
        self.lessons: list[str] = []
        self.pages: list[int] = []
        self.reload()

    def reload(self) -> int:
        self.items = []
        self.by_id = {}
        self.by_page = defaultdict(list)
        self.by_lesson = defaultdict(list)
        self.lessons = []
        self.pages = []

        if not self.json_path.exists():
            return 0

        data = json.loads(self.json_path.read_text(encoding="utf-8"))
        for item in data:
            tid = int(item["id"])
            page = int(item.get("printed_page") or item.get("pdf_page") or 0)
            lesson = str(item.get("lesson") or f"Стр. {page}").strip()
            raw_audio = str(item.get("audio_file") or "")
            audio_name = PureWindowsPath(raw_audio).name if raw_audio else ""
            item["resolved_audio_path"] = str(AUDIO_DIR / audio_name) if audio_name else ""

            self.items.append(item)
            self.by_id[tid] = item
            self.by_page[page].append(item)
            self.by_lesson[lesson].append(item)
            if lesson not in self.lessons:
                self.lessons.append(lesson)

        self.pages = sorted(self.by_page.keys())
        return len(self.items)
