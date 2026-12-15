"""Flask backend and game engine for LSA-Pi-Quiz."""

from __future__ import annotations

import csv
import hmac
import io
import json
import os
import random
import socket
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from functools import wraps
from typing import Any

import qrcode
from flask import (
    Flask,
    Response,
    jsonify,
    redirect,
    render_template,
    request,
    session as flask_session,
    url_for,
)

from app.audio import VALID_SOUNDS, audio_player
from app.db import (
    get_connection,
    get_or_create_secret_key,
    init_db,
)
from app import race as race_engine

app = Flask(__name__)
ASSET_VERSION = "5b.6"


@app.context_processor
def inject_asset_version():
    return {"asset_version": ASSET_VERSION}


@app.after_request
def add_no_cache_for_html(response: Response):
    if response.mimetype == "text/html":
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _get_host_password() -> str:
    return os.environ.get("QUIZ_HOST_PASSWORD", "lsa2026")


def _row_to_question(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "category": row["category"],
        "question": row["question"],
        "options": [row["option_1"], row["option_2"], row["option_3"], row["option_4"]],
        "answer": int(row["answer"]),
        "explanation": row["explanation"] or "",
    }


def load_questions() -> list[dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM questions ORDER BY created_at ASC, id ASC"
        ).fetchall()
    return [_row_to_question(r) for r in rows]


def get_question_map() -> dict[str, dict[str, Any]]:
    return {q["id"]: q for q in load_questions()}


def _parse_answer_choice(raw: Any) -> int | None:
    s = str(raw if raw is not None else "").strip().upper()
    mapping = {"1": 1, "2": 2, "3": 3, "4": 4, "A": 1, "B": 2, "C": 3, "D": 4}
    return mapping.get(s)


def _validate_question_payload(payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    category = str(payload.get("category", "")).strip() or "未分類"
    question = str(payload.get("question", "")).strip()
    options = payload.get("options")
    if isinstance(options, list) and len(options) == 4:
        opts = [str(o).strip() for o in options]
    else:
        opts = [
            str(payload.get("option_a", payload.get("option_1", ""))).strip(),
            str(payload.get("option_b", payload.get("option_2", ""))).strip(),
            str(payload.get("option_c", payload.get("option_3", ""))).strip(),
            str(payload.get("option_d", payload.get("option_4", ""))).strip(),
        ]
    answer = _parse_answer_choice(payload.get("answer"))
    explanation = str(payload.get("explanation", "")).strip()

    if not question:
        return None, "題目內容不可為空"
    if any(not o for o in opts):
        return None, "A、B、C、D 四個選項都必須填寫"
    if answer is None:
        return None, "正確答案必須為 1~4 或 A~D"

    return (
        {
            "category": category,
            "question": question,
            "options": opts,
            "answer": answer,
            "explanation": explanation,
        },
        None,
    )


def require_host_auth(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not flask_session.get("host_authed"):
            return jsonify({"error": "unauthorized", "message": "請先輸入主持人密碼登入"}), 401
        return fn(*args, **kwargs)

    return wrapper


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


def _play_reveal_sound(conn: sqlite3.Connection, session_id: str, round_id: int) -> None:
    """Play correct.wav if at least one player answered right; else wrong.wav."""
    row = conn.execute(
        """
        SELECT COUNT(*) AS c
        FROM answers
        WHERE session_id = ? AND round_id = ? AND is_correct = 1
        """,
        (session_id, round_id),
    ).fetchone()
    has_correct = row is not None and int(row["c"]) > 0
    audio_player.play_sound("correct" if has_correct else "wrong")


def _auto_advance_if_expired(conn: sqlite3.Connection, session: sqlite3.Row) -> sqlite3.Row:
    """Transition question -> reveal automatically once the timer expires."""
    if session["status"] == "question" and _remaining_seconds(session) <= 0.0:
        cur = conn.execute(
            "UPDATE sessions SET status = 'reveal' WHERE id = ? AND status = 'question'",
            (session["id"],),
        )
        conn.commit()
        if cur.rowcount == 1:
            _play_reveal_sound(conn, session["id"], int(session["current_round"]))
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
app.secret_key = get_or_create_secret_key()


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


@app.get("/host/questions")
def host_questions_page():
    return render_template("questions.html")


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
    tts_text = str(payload.get("tts", "")).strip()
    if tts_text:
        queued = audio_player.speak(tts_text, lang="cmn", force=True)
        return jsonify({"ok": queued, "tts": tts_text, "status": audio_player.status()})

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
    game_mode = str(payload.get("game_mode", "quiz")).strip().lower() or "quiz"
    if game_mode not in ("quiz", "race"):
        return jsonify({"error": "invalid_game_mode"}), 400

    category = str(payload.get("category", "all")).strip() or "all"
    default_dur = 20 if game_mode == "race" else 10
    num_questions = int(payload.get("num_questions", 5))
    round_duration = int(payload.get("round_duration", default_dur))

    if num_questions < 1 or round_duration < 3:
        return jsonify({"error": "invalid_parameters"}), 400

    questions = load_questions()
    if category != "all":
        pool = [q for q in questions if q.get("category") == category]
    else:
        pool = list(questions)

    if not pool:
        return jsonify({"error": "no_questions_in_category", "category": category}), 400

    if game_mode == "race":
        question_ids = [q["id"] for q in pool]
        board_length = race_engine.normalize_board_length(payload.get("board_length", 30))
        total_rounds = board_length
    else:
        selected = random.sample(pool, k=min(num_questions, len(pool)))
        question_ids = [q["id"] for q in selected]
        total_rounds = len(question_ids)

    session_id = uuid.uuid4().hex[:6].upper()
    created_at = _utc_now_iso()

    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO sessions (
                id, game_mode, category, status, current_round, total_rounds,
                question_ids, round_started_at, round_duration, created_at
            ) VALUES (?, ?, ?, 'lobby', 0, ?, ?, NULL, ?, ?)
            """,
            (
                session_id,
                game_mode,
                category,
                total_rounds,
                json.dumps(question_ids),
                round_duration,
                created_at,
            ),
        )

    return (
        jsonify(
            {
                "session_id": session_id,
                "game_mode": game_mode,
                "category": category,
                "status": "lobby",
                "total_rounds": total_rounds,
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
            return jsonify({"error": "session_finished", "message": "本場比賽已結束"}), 400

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

        if session["game_mode"] == "race" and session["status"] != "lobby":
            return (
                jsonify(
                    {
                        "error": "race_already_started",
                        "message": "本場大富翁已開始，請等待下一場加入！",
                    }
                ),
                400,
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

        if session["game_mode"] == "race":
            if session["status"] == "lobby":
                try:
                    result = race_engine.start_race(conn, session)
                    return jsonify(result)
                except ValueError as exc:
                    return jsonify({"error": "cannot_start_race", "message": str(exc)}), 400
            return jsonify({"error": "use_race_endpoints", "status": session["status"]}), 400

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

        cur = conn.execute(
            """
            UPDATE sessions
            SET status = ?, current_round = ?, round_started_at = ?
            WHERE id = ? AND status = ?
            """,
            (new_status, new_round, started_at, session["id"], status),
        )
        if cur.rowcount == 1 and new_status == "reveal":
            _play_reveal_sound(conn, session["id"], new_round)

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

    # Neutral lock-in sound so early answers never spoil correctness for other players
    audio_player.play_sound("lock")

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

        game_mode = session["game_mode"] if "game_mode" in session.keys() else "quiz"
        if game_mode == "race":
            race_payload = race_engine.build_race_state_payload(conn, session, player_id)
            # Re-fetch session in case question timeout or finish updated status
            session = _get_session(conn, session["id"]) or session
            players = conn.execute(
                """
                SELECT id, nickname, score
                FROM players
                WHERE session_id = ?
                ORDER BY joined_at ASC
                """,
                (session["id"],),
            ).fetchall()
            lobby_list = [
                {
                    "rank": idx + 1,
                    "player_id": p["id"],
                    "nickname": p["nickname"],
                    "score": 0,
                    "streak": 0,
                }
                for idx, p in enumerate(players)
            ]
            me_basic = None
            if player_id:
                for p in players:
                    if p["id"] == player_id:
                        me_basic = {
                            "player_id": p["id"],
                            "nickname": p["nickname"],
                            "score": 0,
                            "rank": 1,
                            "streak": 0,
                        }
                        break
            return jsonify(
                {
                    "has_session": True,
                    "audio_muted": audio_player.is_muted(),
                    "session": {
                        "id": session["id"],
                        "game_mode": "race",
                        "category": session["category"],
                        "status": session["status"],
                        "current_round": int(session["current_round"]),
                        "total_rounds": int(session["total_rounds"]),
                        "round_duration": int(session["round_duration"]),
                        "remaining_seconds": race_payload.get("question_remaining_seconds", 0.0),
                    },
                    "total_players": len(players),
                    "leaderboard": race_payload.get("players", lobby_list) if race_payload.get("started") else lobby_list,
                    "me": race_payload.get("me") or me_basic,
                    "race": race_payload,
                }
            )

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
            raw_q = q_map.get(question_ids[current_round - 1])
            if raw_q is not None:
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
                "game_mode": "quiz",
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


# ---------------------------------------------------------------------------
# Phase 5A-2: Host Auth & Question Bank Management (CRUD + CSV Import)
# ---------------------------------------------------------------------------


@app.get("/api/admin/auth")
def admin_auth_status():
    return jsonify({"authenticated": bool(flask_session.get("host_authed"))})


@app.post("/api/admin/login")
def admin_login():
    payload = request.get_json(silent=True) or {}
    password = str(payload.get("password", ""))
    if hmac.compare_digest(password, _get_host_password()):
        flask_session["host_authed"] = True
        return jsonify({"ok": True, "authenticated": True})
    return jsonify({"ok": False, "error": "invalid_password", "message": "主持人密碼錯誤"}), 401


@app.post("/api/admin/logout")
def admin_logout():
    flask_session.pop("host_authed", None)
    return jsonify({"ok": True, "authenticated": False})


@app.get("/api/admin/questions")
@require_host_auth
def admin_list_questions():
    items = load_questions()
    counts: dict[str, int] = {}
    for q in items:
        cat = q["category"]
        counts[cat] = counts.get(cat, 0) + 1
    return jsonify({"total": len(items), "categories": counts, "questions": items})


@app.post("/api/admin/questions")
@require_host_auth
def admin_create_question():
    payload = request.get_json(silent=True) or {}
    clean, err = _validate_question_payload(payload)
    if err or clean is None:
        return jsonify({"error": "validation_error", "message": err}), 400

    qid = f"q_{uuid.uuid4().hex[:8]}"
    now_iso = _utc_now_iso()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO questions (
                id, category, question, option_1, option_2, option_3, option_4,
                answer, explanation, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                qid,
                clean["category"],
                clean["question"],
                clean["options"][0],
                clean["options"][1],
                clean["options"][2],
                clean["options"][3],
                clean["answer"],
                clean["explanation"],
                now_iso,
            ),
        )
    return jsonify({"ok": True, "question": {"id": qid, **clean}}), 201


@app.put("/api/admin/questions/<qid>")
@require_host_auth
def admin_update_question(qid: str):
    payload = request.get_json(silent=True) or {}
    clean, err = _validate_question_payload(payload)
    if err or clean is None:
        return jsonify({"error": "validation_error", "message": err}), 400

    with get_connection() as conn:
        cur = conn.execute(
            """
            UPDATE questions
            SET category = ?, question = ?, option_1 = ?, option_2 = ?,
                option_3 = ?, option_4 = ?, answer = ?, explanation = ?
            WHERE id = ?
            """,
            (
                clean["category"],
                clean["question"],
                clean["options"][0],
                clean["options"][1],
                clean["options"][2],
                clean["options"][3],
                clean["answer"],
                clean["explanation"],
                qid,
            ),
        )
        if cur.rowcount == 0:
            return jsonify({"error": "not_found", "message": "找不到該題目"}), 404

    return jsonify({"ok": True, "question": {"id": qid, **clean}})


@app.delete("/api/admin/questions/<qid>")
@require_host_auth
def admin_delete_question(qid: str):
    with get_connection() as conn:
        cur = conn.execute("DELETE FROM questions WHERE id = ?", (qid,))
        if cur.rowcount == 0:
            return jsonify({"error": "not_found", "message": "找不到該題目"}), 404
    return jsonify({"ok": True, "deleted_id": qid})


@app.get("/api/admin/questions/template.csv")
@require_host_auth
def admin_download_csv_template():
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["category", "question", "option_a", "option_b", "option_c", "option_d", "answer", "explanation"]
    )
    writer.writerow(
        [
            "Linux",
            "哪個指令可以即時檢視系統記憶體使用量？",
            "free -h",
            "mkdir -m",
            "touch -r",
            "chmod 777",
            "A",
            "free -h 可用人類易讀格式（MB/GB）顯示 RAM 與 Swap 使用狀況。",
        ]
    )
    writer.writerow(
        [
            "綜合常識",
            "LSA-Quiz-Arena 離線熱點的預設樹莓派閘道 IP 是？",
            "10.0.0.1",
            "192.168.4.1",
            "172.16.0.1",
            "127.0.0.1",
            "2",
            "hostapd + dnsmasq 將 wlan0 靜態 IP 設定為 192.168.4.1。",
        ]
    )
    csv_bytes = buf.getvalue().encode("utf-8-sig")
    return Response(
        csv_bytes,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=lsa_quiz_template.csv"},
    )


@app.post("/api/admin/questions/import")
@require_host_auth
def admin_import_csv():
    upload = request.files.get("file")
    mode = str(request.form.get("mode", "append")).strip().lower()
    if mode not in ("append", "replace"):
        return jsonify({"error": "invalid_mode", "message": "匯入模式僅支援 append 或 replace"}), 400
    if upload is None or not upload.filename:
        return jsonify({"error": "missing_file", "message": "請選擇要上傳的 CSV 檔案"}), 400

    raw_bytes = upload.read()
    if not raw_bytes:
        return jsonify({"error": "empty_file", "message": "上傳的 CSV 檔案是空的"}), 400

    # Decode UTF-8 with BOM (Excel UTF-8 CSV) first, then fallback to Big5/CP950
    text: str | None = None
    for enc in ("utf-8-sig", "utf-8", "cp950"):
        try:
            text = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        return jsonify({"error": "encoding_error", "message": "無法辨識檔案編碼，請存成 UTF-8 CSV"}), 400

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return jsonify({"error": "missing_header", "message": "CSV 缺少標題列"}), 400

    # Normalize header names (strip spaces/BOM, lowercase)
    normalized_fields = [f.strip().lstrip("\ufeff").lower() for f in reader.fieldnames if f]
    required_cols = {"question", "option_a", "option_b", "option_c", "option_d", "answer"}
    missing_cols = sorted(required_cols - set(normalized_fields))
    if missing_cols:
        return (
            jsonify(
                {
                    "error": "missing_columns",
                    "message": f"CSV 缺少必要欄位：{', '.join(missing_cols)}",
                }
            ),
            400,
        )

    parsed_rows: list[dict[str, Any]] = []
    errors: list[str] = []
    for line_no, raw_row in enumerate(reader, start=2):
        norm = {
            (k.strip().lstrip("\ufeff").lower() if k else ""): (v or "").strip()
            for k, v in raw_row.items()
        }
        # Skip completely blank lines
        if not any(norm.values()):
            continue
        clean, err = _validate_question_payload(norm)
        if err or clean is None:
            errors.append(f"第 {line_no} 列：{err}")
        else:
            parsed_rows.append(clean)

    if errors:
        return (
            jsonify(
                {
                    "ok": False,
                    "error": "row_validation_failed",
                    "message": f"共有 {len(errors)} 列格式錯誤，本次未寫入資料庫",
                    "errors": errors[:20],
                }
            ),
            400,
        )

    if not parsed_rows:
        return jsonify({"error": "no_valid_rows", "message": "CSV 檔案中沒有可匯入的題目列"}), 400

    now_iso = _utc_now_iso()
    with get_connection() as conn:
        if mode == "replace":
            conn.execute("DELETE FROM questions")
        for item in parsed_rows:
            qid = f"q_{uuid.uuid4().hex[:8]}"
            conn.execute(
                """
                INSERT INTO questions (
                    id, category, question, option_1, option_2, option_3, option_4,
                    answer, explanation, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    qid,
                    item["category"],
                    item["question"],
                    item["options"][0],
                    item["options"][1],
                    item["options"][2],
                    item["options"][3],
                    item["answer"],
                    item["explanation"],
                    now_iso,
                ),
            )
        total = conn.execute("SELECT COUNT(*) AS c FROM questions").fetchone()["c"]

    return jsonify({"ok": True, "imported": len(parsed_rows), "mode": mode, "total": int(total)})


# ---------------------------------------------------------------------------
# Phase 5B: Race to the Finish (30-Tile Monopoly) APIs
# ---------------------------------------------------------------------------


@app.post("/api/race/roll")
def race_roll():
    payload = request.get_json(silent=True) or {}
    session_id = payload.get("session_id")
    player_id = payload.get("player_id")
    as_host = bool(payload.get("as_host", False))

    with get_connection() as conn:
        session = _get_session(conn, session_id)
        if session is None or session["game_mode"] != "race":
            return jsonify({"error": "no_active_race_session"}), 404
        try:
            res = race_engine.roll_dice(conn, session, player_id, as_host=as_host)
            return jsonify(res)
        except PermissionError as exc:
            return jsonify({"error": "not_your_turn", "message": str(exc)}), 403
        except (ValueError, LookupError) as exc:
            return jsonify({"error": "cannot_roll", "message": str(exc)}), 400


@app.post("/api/race/answer")
def race_answer():
    payload = request.get_json(silent=True) or {}
    session_id = payload.get("session_id")
    player_id = payload.get("player_id")
    choice = payload.get("choice")

    if not player_id or choice is None:
        return jsonify({"error": "missing_required_fields"}), 400
    try:
        choice_int = int(choice)
    except (TypeError, ValueError):
        return jsonify({"error": "invalid_choice"}), 400

    with get_connection() as conn:
        session = _get_session(conn, session_id)
        if session is None or session["game_mode"] != "race":
            return jsonify({"error": "no_active_race_session"}), 404
        try:
            res = race_engine.answer_race_question(conn, session, str(player_id), choice_int)
            return jsonify(res)
        except PermissionError as exc:
            return jsonify({"error": "not_your_turn", "message": str(exc)}), 403
        except (ValueError, LookupError) as exc:
            return jsonify({"error": "cannot_answer", "message": str(exc)}), 400


@app.post("/api/race/move-done")
def race_move_done():
    payload = request.get_json(silent=True) or {}
    session_id = payload.get("session_id")
    move_seq = payload.get("move_seq")

    with get_connection() as conn:
        session = _get_session(conn, session_id)
        if session is None or session["game_mode"] != "race":
            return jsonify({"error": "no_active_race_session"}), 404
        try:
            res = race_engine.finish_move(conn, session, move_seq=move_seq)
            return jsonify(res)
        except (ValueError, LookupError) as exc:
            return jsonify({"error": "cannot_finish_move", "message": str(exc)}), 400


@app.post("/api/race/draw-card")
def race_draw_card():
    payload = request.get_json(silent=True) or {}
    session_id = payload.get("session_id")
    player_id = payload.get("player_id")

    with get_connection() as conn:
        session = _get_session(conn, session_id)
        if session is None or session["game_mode"] != "race":
            return jsonify({"error": "no_active_race_session"}), 404
        try:
            res = race_engine.draw_card(conn, session, player_id)
            return jsonify(res)
        except PermissionError as exc:
            return jsonify({"error": "not_your_turn", "message": str(exc)}), 403
        except ValueError as exc:
            return jsonify({"error": "cannot_draw", "message": str(exc)}), 400


@app.post("/api/race/confirm-card")
def race_confirm_card():
    payload = request.get_json(silent=True) or {}
    session_id = payload.get("session_id")

    with get_connection() as conn:
        session = _get_session(conn, session_id)
        if session is None or session["game_mode"] != "race":
            return jsonify({"error": "no_active_race_session"}), 404
        try:
            res = race_engine.confirm_card(conn, session)
            return jsonify(res)
        except ValueError as exc:
            return jsonify({"error": "cannot_confirm", "message": str(exc)}), 400


@app.post("/api/race/skip")
def race_skip():
    payload = request.get_json(silent=True) or {}
    session_id = payload.get("session_id")
    with get_connection() as conn:
        session = _get_session(conn, session_id)
        if session is None or session["game_mode"] != "race":
            return jsonify({"error": "no_active_race_session"}), 404
        try:
            res = race_engine.skip_turn(conn, session)
            return jsonify(res)
        except ValueError as exc:
            return jsonify({"error": "cannot_skip", "message": str(exc)}), 400


@app.post("/api/race/end")
def race_end():
    payload = request.get_json(silent=True) or {}
    session_id = payload.get("session_id")
    with get_connection() as conn:
        session = _get_session(conn, session_id)
        if session is None or session["game_mode"] != "race":
            return jsonify({"error": "no_active_race_session"}), 404
        res = race_engine.end_race(conn, session)
        return jsonify(res)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
