"""Storage layer for textbook transcripts and per-user classifier preferences."""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_JSON = ROOT / "data" / "transcripts_db.json"
USER_DB_SQLITE = ROOT / "bot_users.db"


class UserPrefs:
    """Stores each Telegram user's chosen classifier mode ('page' or 'lesson')."""

    def __init__(self, db_path: Path = USER_DB_SQLITE) -> None:
        self.db_path = db_path
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS user_prefs (
                    user_id INTEGER PRIMARY KEY,
                    mode TEXT NOT NULL DEFAULT 'page'
                )
                """
            )
            conn.commit()

    def get_mode(self, user_id: int) -> str:
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT mode FROM user_prefs WHERE user_id = ?", (user_id,)
            ).fetchone()
            return row[0] if row else "page"

    def set_mode(self, user_id: int, mode: str) -> None:
        if mode not in ("page", "lesson"):
            raise ValueError(f"Invalid mode: {mode}")
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO user_prefs (user_id, mode) VALUES (?, ?)
                ON CONFLICT(user_id) DO UPDATE SET mode = excluded.mode
                """,
                (user_id, mode),
            )
            conn.commit()

    def toggle_mode(self, user_id: int) -> str:
        new_mode = "lesson" if self.get_mode(user_id) == "page" else "page"
        self.set_mode(user_id, new_mode)
        return new_mode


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
            self.items.append(item)
            self.by_id[tid] = item
            self.by_page[page].append(item)
            self.by_lesson[lesson].append(item)
            if lesson not in self.lessons:
                self.lessons.append(lesson)

        self.pages = sorted(self.by_page.keys())
        return len(self.items)
