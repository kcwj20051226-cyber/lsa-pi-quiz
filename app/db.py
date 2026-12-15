"""SQLite persistence layer for LSA-Pi-Quiz."""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = BASE_DIR / "data" / "quiz.db"
DEFAULT_QUESTIONS_JSON = BASE_DIR / "data" / "questions.json"


def get_db_path() -> Path:
    env_path = os.environ.get("QUIZ_DB_PATH")
    if env_path:
        return Path(env_path)
    return DEFAULT_DB_PATH


def get_connection() -> sqlite3.Connection:
    db_path = get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def init_db() -> None:
    """Create tables if they do not exist."""
    with get_connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                game_mode TEXT NOT NULL DEFAULT 'quiz',
                category TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'lobby',
                current_round INTEGER NOT NULL DEFAULT 0,
                total_rounds INTEGER NOT NULL,
                question_ids TEXT NOT NULL,
                round_started_at REAL,
                round_duration INTEGER NOT NULL DEFAULT 10,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS players (
                id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                nickname TEXT NOT NULL,
                score INTEGER NOT NULL DEFAULT 0,
                joined_at TEXT NOT NULL,
                FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE,
                UNIQUE (session_id, nickname)
            );

            CREATE TABLE IF NOT EXISTS answers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                round_id INTEGER NOT NULL,
                player_id TEXT NOT NULL,
                choice INTEGER NOT NULL,
                source TEXT NOT NULL DEFAULT 'web',
                is_correct INTEGER NOT NULL,
                score_earned INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE,
                FOREIGN KEY (player_id) REFERENCES players(id) ON DELETE CASCADE,
                UNIQUE (session_id, round_id, player_id)
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS questions (
                id TEXT PRIMARY KEY,
                category TEXT NOT NULL DEFAULT '未分類',
                question TEXT NOT NULL,
                option_1 TEXT NOT NULL,
                option_2 TEXT NOT NULL,
                option_3 TEXT NOT NULL,
                option_4 TEXT NOT NULL,
                answer INTEGER NOT NULL CHECK (answer BETWEEN 1 AND 4),
                explanation TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS race_state (
                session_id TEXT PRIMARY KEY,
                board_length INTEGER NOT NULL DEFAULT 30,
                board_json TEXT NOT NULL,
                turn_order_json TEXT NOT NULL,
                current_turn_idx INTEGER NOT NULL DEFAULT 0,
                phase TEXT NOT NULL DEFAULT 'awaiting_roll',
                last_roll INTEGER,
                last_roll_player_id TEXT,
                last_event_json TEXT,
                active_question_id TEXT,
                question_started_at REAL,
                question_duration INTEGER NOT NULL DEFAULT 20,
                used_question_ids_json TEXT NOT NULL DEFAULT '[]',
                pending_card_kind TEXT,
                pending_card_json TEXT,
                move_seq INTEGER NOT NULL DEFAULT 0,
                last_move_json TEXT,
                moving_started_at REAL,
                moving_context_json TEXT,
                chain_count INTEGER NOT NULL DEFAULT 0,
                leader_id TEXT,
                sprint_announced_json TEXT NOT NULL DEFAULT '[]',
                logs_json TEXT NOT NULL DEFAULT '[]',
                winner_id TEXT,
                FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS race_players (
                session_id TEXT NOT NULL,
                player_id TEXT NOT NULL,
                position INTEGER NOT NULL DEFAULT 0,
                color TEXT NOT NULL,
                skip_next INTEGER NOT NULL DEFAULT 0,
                turn_order INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (session_id, player_id),
                FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE,
                FOREIGN KEY (player_id) REFERENCES players(id) ON DELETE CASCADE
            );
            """
        )
        # Backwards-compatible migrations for existing quiz.db
        cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(sessions)").fetchall()
        }
        if "game_mode" not in cols:
            conn.execute(
                "ALTER TABLE sessions ADD COLUMN game_mode TEXT NOT NULL DEFAULT 'quiz'"
            )
        race_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(race_state)").fetchall()
        }
        if "board_length" not in race_cols:
            conn.execute(
                "ALTER TABLE race_state ADD COLUMN board_length INTEGER NOT NULL DEFAULT 30"
            )
        if "pending_card_kind" not in race_cols:
            conn.execute("ALTER TABLE race_state ADD COLUMN pending_card_kind TEXT")
        if "pending_card_json" not in race_cols:
            conn.execute("ALTER TABLE race_state ADD COLUMN pending_card_json TEXT")
        if "move_seq" not in race_cols:
            conn.execute(
                "ALTER TABLE race_state ADD COLUMN move_seq INTEGER NOT NULL DEFAULT 0"
            )
        if "last_move_json" not in race_cols:
            conn.execute("ALTER TABLE race_state ADD COLUMN last_move_json TEXT")
        if "moving_started_at" not in race_cols:
            conn.execute("ALTER TABLE race_state ADD COLUMN moving_started_at REAL")
        if "moving_context_json" not in race_cols:
            conn.execute("ALTER TABLE race_state ADD COLUMN moving_context_json TEXT")
        if "chain_count" not in race_cols:
            conn.execute(
                "ALTER TABLE race_state ADD COLUMN chain_count INTEGER NOT NULL DEFAULT 0"
            )
    seed_questions_if_empty()


def seed_questions_if_empty(*, force_replace: bool = False) -> int:
    """Seed SQLite questions table from data/questions.json (optionally replacing all rows)."""
    json_path = Path(os.environ.get("QUIZ_QUESTIONS_PATH", DEFAULT_QUESTIONS_JSON))
    with get_connection() as conn:
        if force_replace:
            conn.execute("DELETE FROM questions")
        else:
            count = conn.execute("SELECT COUNT(*) AS c FROM questions").fetchone()["c"]
            if count > 0:
                return 0
        if not json_path.exists():
            return 0
        try:
            items = json.loads(json_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return 0
        if not isinstance(items, list):
            return 0

        now_iso = datetime.now(timezone.utc).isoformat()
        inserted = 0
        for item in items:
            opts = item.get("options") or []
            if len(opts) != 4:
                continue
            qid = str(item.get("id") or f"seed_{inserted + 1:03d}")
            ans = int(item.get("answer", 1))
            if ans not in (1, 2, 3, 4):
                continue
            conn.execute(
                """
                INSERT OR REPLACE INTO questions (
                    id, category, question, option_1, option_2, option_3, option_4,
                    answer, explanation, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    qid,
                    str(item.get("category") or "未分類").strip() or "未分類",
                    str(item.get("question") or "").strip(),
                    str(opts[0]).strip(),
                    str(opts[1]).strip(),
                    str(opts[2]).strip(),
                    str(opts[3]).strip(),
                    ans,
                    str(item.get("explanation") or "").strip(),
                    now_iso,
                ),
            )
            inserted += 1
        return inserted


def get_or_create_secret_key() -> str:
    """Ensure all Gunicorn workers share the same Flask session secret key."""
    env_key = os.environ.get("QUIZ_SECRET_KEY", "").strip()
    if env_key:
        return env_key
    with get_connection() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = 'flask_secret_key'").fetchone()
        if row is not None and row["value"]:
            return str(row["value"])
        new_key = secrets.token_hex(32)
        conn.execute(
            "INSERT OR IGNORE INTO settings (key, value) VALUES ('flask_secret_key', ?)",
            (new_key,),
        )
        row2 = conn.execute("SELECT value FROM settings WHERE key = 'flask_secret_key'").fetchone()
        return str(row2["value"]) if row2 is not None else new_key


def get_setting(key: str, default: str = "") -> str:
    with get_connection() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row is not None else default


def set_setting(key: str, value: str) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )


if __name__ == "__main__":
    import sys

    init_db()
    if "--reset-questions" in sys.argv:
        n = seed_questions_if_empty(force_replace=True)
        print(f"Reset questions table from data/questions.json: {n} questions loaded.")
    else:
        print("Database initialized. Use --reset-questions to replace all questions from data/questions.json.")
