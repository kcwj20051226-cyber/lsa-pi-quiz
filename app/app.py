"""Flask backend and game engine for LSA-Pi-Quiz."""

from __future__ import annotations

import io
import json
import os
import random
import socket
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import qrcode
from flask import Flask, Response, jsonify, redirect, render_template, request, url_for

from app.audio import VALID_SOUNDS, audio_player
from app.db import BASE_DIR, get_connection, init_db

app = Flask(__name__)

DEFAULT_QUESTIONS_PATH = BASE_DIR / "data" / "questions.json"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_questions() -> list[dict[str, Any]]:
    path = Path(os.environ.get("QUIZ_QUESTIONS_PATH", DEFAULT_QUESTIONS_PATH))
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list) or not data:
        raise ValueError("questions.json must be a non-empty list")
    return data


def get_question_map() -> dict[str, dict[str, Any]]:
    return {q["id"]: q for q in load_questions()}


def _get_session(conn: sqlite3.Connection, session_id: str | None = None) -> sqlite3.Row | None:
    if session_id:
        return conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    return conn.execute("SELECT * FROM sessions ORDER BY created_at DESC LIMIT 1").fetchone()


def _remaining_seconds(session: sqlite3.Row, now: float | None = None) -> float:
    if session["status"] != "question" or session["round_started_at"] is None:
        return 0.0
    now_ts = time.time() if now is None else now
    elapsed = now_ts - float(session["round_started_at"])
    return max(0.0, float(session["round_duration"]) - elapsed)


def _auto_advance_if_expired(conn: sqlite3.Connection, session: sqlite3.Row) -> sqlite3.Row:
    """Transition question -> reveal automatically once the timer expires."""
    if session["status"] == "question" and _remaining_seconds(session) <= 0.0:
        conn.execute(
            "UPDATE sessions SET status = 'reveal' WHERE id = ? AND status = 'question'",
            (session["id"],),
        )
        conn.commit()
        refreshed = conn.execute("SELECT * FROM sessions WHERE id = ?", (session["id"],)).fetchone()
        if refreshed is not None:
            return refreshed
    return session


def _compute_streaks(
    conn: sqlite3.Connection,
    session_id: str,
    current_round: int,
    status: str,
) -> dict[str, int]:
    """Compute each player's current consecutive-correct streak from SQLite."""
    rows = conn.execute(
        """
        SELECT player_id, round_id, is_correct
        FROM answers
        WHERE session_id = ?
        ORDER BY round_id ASC
        """,
        (session_id,),
    ).fetchall()

    by_player: dict[str, dict[int, int]] = {}
    for r in rows:
        by_player.setdefault(r["player_id"], {})[int(r["round_id"])] = int(r["is_correct"])

    streaks: dict[str, int] = {}
    for pid, round_map in by_player.items():
        if status in ("reveal", "finished") or current_round in round_map:
            last_round = current_round
        else:
            last_round = max(0, current_round - 1)
        streak = 0
        for rnd in range(1, last_round + 1):
            if round_map.get(rnd) == 1:
                streak += 1
            else:
                streak = 0
        streaks[pid] = streak
    return streaks


# Ensure SQLite schema exists when imported (including under Gunicorn)
init_db()


def _detect_lan_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.168.4.1", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        return None
    return None


def _get_join_url() -> str:
    public_url = os.environ.get("QUIZ_PUBLIC_URL", "").strip().rstrip("/")
    if public_url:
        return f"{public_url}/play"

    host = request.host
    scheme = request.scheme
    if host.startswith("127.0.0.1") or host.startswith("localhost"):
        lan_ip = _detect_lan_ip()
        if lan_ip:
            port = host.split(":")[1] if ":" in host else ""
            host = f"{lan_ip}:{port}" if port else lan_ip
    return f"{scheme}://{host}/play"


@app.get("/")
def index():
    return redirect(url_for("player_page"))


@app.get("/host")
def host_page():
    return render_template("host.html")


@app.get("/play")
def player_page():
    return render_template("player.html")


@app.get("/api/join-info")
def join_info():
    return jsonify({"join_url": _get_join_url()})


@app.get("/api/qr.png")
def qr_png():
    join_url = _get_join_url()
    img = qrcode.make(join_url)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return Response(buf.getvalue(), mimetype="image/png")


@app.get("/api/health")
def health():
    return jsonify({"status": "ok", "timestamp": _utc_now_iso()})


@app.get("/api/audio/status")
def audio_status():
    return jsonify(audio_player.status())


@app.post("/api/audio/test")
def audio_test():
    payload = request.get_json(silent=True) or {}
    sound = str(payload.get("sound", "correct")).strip() or "correct"
    if sound not in VALID_SOUNDS:
        return jsonify({"error": "invalid_sound", "valid": list(VALID_SOUNDS)}), 400
    queued = audio_player.play_sound(sound, force=True)
    return jsonify({"ok": queued, "sound": sound, "status": audio_player.status()})


@app.post("/api/audio/mute")
def audio_mute():
    payload = request.get_json(silent=True) or {}
    if "muted" in payload:
        muted = bool(payload["muted"])
    else:
        muted = not audio_player.is_muted()
    audio_player.set_muted(muted)
    return jsonify({"ok": True, "muted": muted})


@app.get("/api/categories")
def list_categories():
    questions = load_questions()
    counts: dict[str, int] = {}
    for q in questions:
        cat = q.get("category", "未分類")
        counts[cat] = counts.get(cat, 0) + 1
    return jsonify({"total": len(questions), "categories": counts})


@app.post("/api/session")
def create_session():
    payload = request.get_json(silent=True) or {}
    category = str(payload.get("category", "all")).strip() or "all"
    num_questions = int(payload.get("num_questions", 5))
    round_duration = int(payload.get("round_duration", 10))

    if num_questions < 1 or round_duration < 3:
        return jsonify({"error": "invalid_parameters"}), 400

    questions = load_questions()
    if category != "all":
        pool = [q for q in questions if q.get("category") == category]
    else:
        pool = list(questions)

    if not pool:
        return jsonify({"error": "no_questions_in_category", "category": category}), 400

    selected = random.sample(pool, k=min(num_questions, len(pool)))
    question_ids = [q["id"] for q in selected]

    session_id = uuid.uuid4().hex[:6].upper()
    created_at = _utc_now_iso()

    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO sessions (
                id, category, status, current_round, total_rounds,
                question_ids, round_started_at, round_duration, created_at
            ) VALUES (?, ?, 'lobby', 0, ?, ?, NULL, ?, ?)
            """,
            (
                session_id,
                category,
                len(question_ids),
                json.dumps(question_ids),
                round_duration,
                created_at,
            ),
        )

    return (
        jsonify(
            {
                "session_id": session_id,
                "category": category,
                "status": "lobby",
                "total_rounds": len(question_ids),
                "round_duration": round_duration,
            }
        ),
        201,
    )


@app.post("/api/join")
def join_session():
    payload = request.get_json(silent=True) or {}
    nickname = str(payload.get("nickname", "")).strip()
    session_id = payload.get("session_id")

    if not nickname or len(nickname) > 20:
        return jsonify({"error": "invalid_nickname", "message": "暱稱長度需為 1~20 字"}), 400

    with get_connection() as conn:
        session = _get_session(conn, session_id)
        if session is None:
            return jsonify({"error": "no_active_session"}), 404

        if session["status"] == "finished":
            return jsonify({"error": "session_finished"}), 400

        existing = conn.execute(
            "SELECT * FROM players WHERE session_id = ? AND nickname = ?",
            (session["id"], nickname),
        ).fetchone()
        if existing is not None:
            return jsonify(
                {
                    "player_id": existing["id"],
                    "session_id": existing["session_id"],
                    "nickname": existing["nickname"],
                    "score": existing["score"],
                    "rejoined": True,
                }
            )

        player_id = uuid.uuid4().hex[:8]
        conn.execute(
            """
            INSERT INTO players (id, session_id, nickname, score, joined_at)
            VALUES (?, ?, ?, 0, ?)
            """,
            (player_id, session["id"], nickname, _utc_now_iso()),
        )

    return (
        jsonify(
            {
                "player_id": player_id,
                "session_id": session["id"],
                "nickname": nickname,
                "score": 0,
                "rejoined": False,
            }
        ),
        201,
    )


@app.post("/api/host/next")
def host_next():
    payload = request.get_json(silent=True) or {}
    session_id = payload.get("session_id")

    with get_connection() as conn:
        session = _get_session(conn, session_id)
        if session is None:
            return jsonify({"error": "no_active_session"}), 404

        session = _auto_advance_if_expired(conn, session)
        status = session["status"]
        current_round = int(session["current_round"])
        total_rounds = int(session["total_rounds"])

        if status == "lobby":
            new_status = "question"
            new_round = 1
            started_at = time.time()
        elif status == "question":
            new_status = "reveal"
            new_round = current_round
            started_at = session["round_started_at"]
        elif status == "reveal":
            if current_round < total_rounds:
                new_status = "question"
                new_round = current_round + 1
                started_at = time.time()
            else:
                new_status = "finished"
                new_round = current_round
                started_at = None
        else:
            return jsonify({"error": "session_already_finished", "status": "finished"}), 400

        conn.execute(
            """
            UPDATE sessions
            SET status = ?, current_round = ?, round_started_at = ?
            WHERE id = ?
            """,
            (new_status, new_round, started_at, session["id"]),
        )

    if new_status == "question":
        audio_player.play_sound("tick")
    elif new_status == "finished":
        audio_player.play_sound("finish")

    return jsonify(
        {
            "session_id": session["id"],
            "status": new_status,
            "current_round": new_round,
            "total_rounds": total_rounds,
        }
    )


@app.post("/api/answer")
def submit_answer():
    """Idempotent answer submission API (shared by Web UI and optional voice plugin)."""
    payload = request.get_json(silent=True) or {}
    session_id = payload.get("session_id")
    round_id = payload.get("round_id")
    player_id = payload.get("player_id")
    choice = payload.get("choice")
    source = str(payload.get("source", "web")).strip() or "web"

    if not all([session_id, round_id is not None, player_id, choice is not None]):
        return jsonify({"error": "missing_required_fields"}), 400

    try:
        round_id = int(round_id)
        choice = int(choice)
    except (TypeError, ValueError):
        return jsonify({"error": "invalid_field_types"}), 400

    if choice not in (1, 2, 3, 4):
        return jsonify({"error": "choice_out_of_range"}), 400

    now_ts = time.time()
    q_map = get_question_map()

    with get_connection() as conn:
        session = _get_session(conn, str(session_id))
        if session is None:
            return jsonify({"error": "session_not_found"}), 404

        if session["status"] != "question":
            return jsonify({"error": "not_accepting_answers", "status": session["status"]}), 400

        if round_id != int(session["current_round"]):
            return (
                jsonify(
                    {
                        "error": "round_mismatch",
                        "expected_round": int(session["current_round"]),
                    }
                ),
                400,
            )

        remaining = _remaining_seconds(session, now_ts)
        if remaining <= 0.0:
            _auto_advance_if_expired(conn, session)
            return jsonify({"error": "round_expired"}), 400

        player = conn.execute(
            "SELECT * FROM players WHERE id = ? AND session_id = ?",
            (str(player_id), session["id"]),
        ).fetchone()
        if player is None:
            return jsonify({"error": "player_not_found"}), 404

        question_ids = json.loads(session["question_ids"])
        question = q_map[question_ids[round_id - 1]]

        is_correct = 1 if choice == int(question["answer"]) else 0
        if is_correct:
            duration = max(1.0, float(session["round_duration"]))
            speed_bonus = round(50 * (remaining / duration))
            score_earned = 100 + speed_bonus
        else:
            score_earned = 0

        try:
            conn.execute(
                """
                INSERT INTO answers (
                    session_id, round_id, player_id, choice, source,
                    is_correct, score_earned, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session["id"],
                    round_id,
                    player["id"],
                    choice,
                    source,
                    is_correct,
                    score_earned,
                    _utc_now_iso(),
                ),
            )
            if score_earned > 0:
                conn.execute(
                    "UPDATE players SET score = score + ? WHERE id = ?",
                    (score_earned, player["id"]),
                )
        except sqlite3.IntegrityError:
            return (
                jsonify(
                    {
                        "ok": False,
                        "duplicate": True,
                        "error": "already_answered",
                    }
                ),
                409,
            )

        updated_player = conn.execute(
            "SELECT score FROM players WHERE id = ?", (player["id"],)
        ).fetchone()
        streaks = _compute_streaks(conn, session["id"], round_id, "question")
        current_streak = streaks.get(player["id"], 0)

    audio_player.play_sound("correct" if is_correct else "wrong")

    return jsonify(
        {
            "ok": True,
            "duplicate": False,
            "round_id": round_id,
            "choice": choice,
            "source": source,
            "is_correct": bool(is_correct),
            "score_earned": score_earned,
            "total_score": int(updated_player["score"]),
            "streak": current_streak,
        }
    )


@app.get("/api/state")
def get_state():
    session_id = request.args.get("session_id")
    player_id = request.args.get("player_id")
    q_map = get_question_map()

    with get_connection() as conn:
        session = _get_session(conn, session_id)
        if session is None:
            return jsonify({"has_session": False, "audio_muted": audio_player.is_muted()})

        session = _auto_advance_if_expired(conn, session)
        status = session["status"]
        current_round = int(session["current_round"])
        total_rounds = int(session["total_rounds"])
        question_ids = json.loads(session["question_ids"])

        players = conn.execute(
            """
            SELECT id, nickname, score
            FROM players
            WHERE session_id = ?
            ORDER BY score DESC, joined_at ASC
            """,
            (session["id"],),
        ).fetchall()

        streaks = _compute_streaks(conn, session["id"], current_round, status)

        leaderboard = [
            {
                "rank": idx + 1,
                "player_id": p["id"],
                "nickname": p["nickname"],
                "score": int(p["score"]),
                "streak": streaks.get(p["id"], 0),
            }
            for idx, p in enumerate(players)
        ]

        answered_rows = []
        if current_round > 0:
            answered_rows = conn.execute(
                """
                SELECT a.player_id, p.nickname, a.choice, a.is_correct, a.score_earned, a.source
                FROM answers a
                JOIN players p ON p.id = a.player_id
                WHERE a.session_id = ? AND a.round_id = ?
                ORDER BY a.created_at ASC
                """,
                (session["id"], current_round),
            ).fetchall()

        question_payload = None
        if current_round > 0 and current_round <= len(question_ids):
            raw_q = q_map[question_ids[current_round - 1]]
            question_payload = {
                "id": raw_q["id"],
                "category": raw_q["category"],
                "question": raw_q["question"],
                "options": raw_q["options"],
            }
            if status in ("reveal", "finished"):
                question_payload["answer"] = raw_q["answer"]
                question_payload["explanation"] = raw_q["explanation"]

        me_payload = None
        if player_id:
            for item in leaderboard:
                if item["player_id"] == player_id:
                    my_ans = next((r for r in answered_rows if r["player_id"] == player_id), None)
                    me_payload = {
                        "player_id": item["player_id"],
                        "nickname": item["nickname"],
                        "score": item["score"],
                        "rank": item["rank"],
                        "streak": item["streak"],
                        "answered_current_round": my_ans is not None,
                        "last_answer": (
                            {
                                "choice": int(my_ans["choice"]),
                                "is_correct": bool(my_ans["is_correct"]),
                                "score_earned": int(my_ans["score_earned"]),
                                "source": my_ans["source"],
                            }
                            if my_ans is not None
                            else None
                        ),
                    }
                    break

    return jsonify(
        {
            "has_session": True,
            "audio_muted": audio_player.is_muted(),
            "session": {
                "id": session["id"],
                "category": session["category"],
                "status": status,
                "current_round": current_round,
                "total_rounds": total_rounds,
                "round_duration": int(session["round_duration"]),
                "remaining_seconds": round(_remaining_seconds(session), 1),
            },
            "question": question_payload,
            "answered_count": len(answered_rows),
            "total_players": len(leaderboard),
            "answered_players": [r["nickname"] for r in answered_rows],
            "leaderboard": leaderboard,
            "me": me_payload,
        }
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
