"""SQLite-backed 'Race to the Finish' (30/15-tile Monopoly) engine for Phase 5B.4.

- Board layout ratio: Question : Fate : Normal = 3 : 3 : 4
  - 30-tile board (1..29): 9 Question, 9 Fate, 11 Normal
  - 15-tile board (1..14): 4 Question, 4 Fate, 6 Normal
- Synchronized `moving` phase:
  - Both dice rolls and card movements enter `phase = 'moving'` first.
  - Phones show "角色移動中，請看大螢幕…" until Host finishes hopping and calls
    `POST /api/race/move-done` (with a 7-second backend auto-timeout failsafe).
  - Question 20s countdown starts ONLY when `move-done` enters `phase = 'question'`.
- Interactive card flow:
  - `waiting_draw_card`: ONLY the active player can draw on their phone.
  - `card_reveal`: card is flipped and shown to all; Host clicks confirm to apply.
  - Card movements that relocate the active player chain-trigger the new tile
    (capped at `MAX_CHAIN_COUNT = 3` per turn in SQLite to prevent infinite loops).
"""

from __future__ import annotations

import json
import os
import random
import sqlite3
import time
from pathlib import Path
from typing import Any

from app.audio import audio_player
from app.db import BASE_DIR

DEFAULT_BOARD_LENGTH = 30
SUPPORTED_BOARD_LENGTHS = (15, 30)
DEFAULT_QUESTION_DURATION = 20
MOVING_TIMEOUT_SECONDS = 7.0
MAX_CHAIN_COUNT = 1
DEFAULT_CARDS_PATH = BASE_DIR / "data" / "cards.json"

VALID_EFFECTS = {
    "move",
    "stay",
    "skip_next",
    "extra_turn",
    "swap_leader",
    "swap_last",
    "swap_random",
    "leader_back",
    "others_back",
    "all_forward",
    "all_back",
}

PLAYER_COLORS = [
    "#ef4444",  # red
    "#3b82f6",  # blue
    "#eab308",  # yellow
    "#22c55e",  # green
    "#a855f7",  # purple
    "#f97316",  # orange
    "#ec4899",  # pink
    "#14b8a6",  # teal
    "#6366f1",  # indigo
    "#84cc16",  # lime
    "#06b6d4",  # cyan
    "#f43f5e",  # rose
]

# Interleaved 3 : 3 : 4 (Question : Fate : Normal) board layouts
BOARD_LAYOUTS: dict[int, dict[str, set[int]]] = {
    15: {
        "question": {2, 5, 9, 12},                       # 4 / 14
        "fate": {3, 7, 10, 13},                          # 4 / 14
        # Remaining 6 / 14 are 'normal': {1, 4, 6, 8, 11, 14}
    },
    30: {
        "question": {2, 5, 8, 12, 15, 19, 22, 25, 28},   # 9 / 29
        "fate": {3, 6, 10, 13, 16, 20, 23, 26, 29},      # 9 / 29
        # Remaining 11 / 29 are 'normal': {1, 4, 7, 9, 11, 14, 17, 18, 21, 24, 27}
    },
}


def load_cards_config() -> dict[str, list[dict[str, Any]]]:
    """Load and validate fate_cards and chance_cards from data/cards.json."""
    path = Path(os.environ.get("QUIZ_CARDS_PATH", DEFAULT_CARDS_PATH))
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("cards.json root must be an object with fate_cards and chance_cards")

    validated: dict[str, list[dict[str, Any]]] = {}
    for deck_name in ("fate_cards", "chance_cards"):
        deck = raw.get(deck_name)
        if not isinstance(deck, list) or not deck:
            raise ValueError(f"cards.json must contain a non-empty '{deck_name}' list")
        clean_deck: list[dict[str, Any]] = []
        for idx, card in enumerate(deck):
            if not isinstance(card, dict):
                raise ValueError(f"{deck_name}[{idx}] must be an object")
            effect = str(card.get("effect", "")).strip()
            if effect not in VALID_EFFECTS:
                raise ValueError(f"{deck_name}[{idx}] has invalid effect '{effect}'")
            clean_deck.append(
                {
                    "id": str(card.get("id") or f"{deck_name}_{idx}"),
                    "title": str(card.get("title") or "神秘事件").strip(),
                    "desc": str(card.get("desc") or "").strip(),
                    "effect": effect,
                    "value": int(card.get("value", 0)),
                    "tts": str(card.get("tts") or card.get("title") or "").strip(),
                }
            )
        validated[deck_name] = clean_deck
    return validated


CARDS_CONFIG = load_cards_config()


def get_cards(deck_name: str) -> list[dict[str, Any]]:
    """Reload cards from disk so edits to data/cards.json take effect smoothly."""
    return load_cards_config()[deck_name]


def normalize_board_length(length: Any) -> int:
    try:
        val = int(length)
    except (TypeError, ValueError):
        return DEFAULT_BOARD_LENGTH
    return val if val in SUPPORTED_BOARD_LENGTHS else DEFAULT_BOARD_LENGTH


def sprint_threshold(board_length: int) -> int:
    """Final sprint zone starts 5 tiles before the finish line."""
    return max(1, board_length - 5)


def build_board(board_length: int = DEFAULT_BOARD_LENGTH) -> list[dict[str, Any]]:
    length = normalize_board_length(board_length)
    layout = BOARD_LAYOUTS[length]
    q_tiles = layout["question"]
    f_tiles = layout["fate"]

    board: list[dict[str, Any]] = []
    for idx in range(length + 1):
        if idx == 0:
            t = "start"
        elif idx == length:
            t = "finish"
        elif idx in q_tiles:
            t = "question"
        elif idx in f_tiles:
            t = "fate"
        else:
            t = "normal"
        board.append({"index": idx, "type": t})
    return board


def _clamp_pos(pos: int, board_length: int) -> int:
    return max(0, min(board_length, pos))


def _append_log(logs: list[dict[str, Any]], text: str) -> list[dict[str, Any]]:
    logs.append({"text": text, "ts": round(time.time(), 2)})
    return logs[-14:]


def _fetch_race_players(conn: sqlite3.Connection, session_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT rp.player_id, p.nickname, rp.position, rp.color, rp.skip_next, rp.turn_order
        FROM race_players rp
        JOIN players p ON p.id = rp.player_id
        WHERE rp.session_id = ?
        ORDER BY rp.position DESC, rp.turn_order ASC
        """,
        (session_id,),
    ).fetchall()
    return [
        {
            "rank": idx + 1,
            "player_id": r["player_id"],
            "nickname": r["nickname"],
            "position": int(r["position"]),
            "color": r["color"],
            "skip_next": bool(r["skip_next"]),
            "turn_order": int(r["turn_order"]),
        }
        for idx, r in enumerate(rows)
    ]


def _get_player_pos(conn: sqlite3.Connection, session_id: str, player_id: str) -> int:
    row = conn.execute(
        "SELECT position FROM race_players WHERE session_id = ? AND player_id = ?",
        (session_id, player_id),
    ).fetchone()
    return int(row["position"]) if row else 0


def _pick_question(
    conn: sqlite3.Connection, category: str, used_ids: list[str]
) -> dict[str, Any] | None:
    if category and category != "all":
        rows = conn.execute(
            "SELECT * FROM questions WHERE category = ?", (category,)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM questions").fetchall()
    if not rows:
        rows = conn.execute("SELECT * FROM questions").fetchall()
    if not rows:
        return None

    used_set = set(used_ids)
    unused = [r for r in rows if r["id"] not in used_set]
    pool = unused if unused else rows
    chosen = random.choice(pool)
    return {
        "id": chosen["id"],
        "category": chosen["category"],
        "question": chosen["question"],
        "options": [
            chosen["option_1"],
            chosen["option_2"],
            chosen["option_3"],
            chosen["option_4"],
        ],
        "answer": int(chosen["answer"]),
        "explanation": chosen["explanation"] or "",
    }


def _get_question_by_id(conn: sqlite3.Connection, qid: str | None) -> dict[str, Any] | None:
    if not qid:
        return None
    r = conn.execute("SELECT * FROM questions WHERE id = ?", (qid,)).fetchone()
    if r is None:
        return None
    return {
        "id": r["id"],
        "category": r["category"],
        "question": r["question"],
        "options": [r["option_1"], r["option_2"], r["option_3"], r["option_4"]],
        "answer": int(r["answer"]),
        "explanation": r["explanation"] or "",
    }


def _question_remaining(rs: sqlite3.Row, now: float | None = None) -> float:
    if rs["phase"] != "question" or rs["question_started_at"] is None:
        return 0.0
    now_ts = time.time() if now is None else now
    dur = float(rs["question_duration"])
    elapsed = now_ts - float(rs["question_started_at"])
    return min(dur, max(0.0, dur - elapsed))


def _advance_turn_idx(
    conn: sqlite3.Connection,
    session_id: str,
    turn_order: list[str],
    current_idx: int,
    logs: list[dict[str, Any]],
    tts_queue: list[str],
) -> int:
    """Advance to next player, automatically honoring skip_next flags."""
    if not turn_order:
        return 0
    n = len(turn_order)
    next_idx = (current_idx + 1) % n
    for _ in range(n):
        pid = turn_order[next_idx]
        row = conn.execute(
            """
            SELECT rp.skip_next, p.nickname
            FROM race_players rp
            JOIN players p ON p.id = rp.player_id
            WHERE rp.session_id = ? AND rp.player_id = ?
            """,
            (session_id, pid),
        ).fetchone()
        if row and int(row["skip_next"]) == 1:
            conn.execute(
                "UPDATE race_players SET skip_next = 0 WHERE session_id = ? AND player_id = ?",
                (session_id, pid),
            )
            msg = f"⏸️ {row['nickname']} 本回合暫停一次，輪到下一位！"
            logs[:] = _append_log(logs, msg)
            tts_queue.append(f"{row['nickname']} 本回合暫停一次，換下一位！")
            next_idx = (next_idx + 1) % n
        else:
            break
    return next_idx


def _apply_card_effect(
    conn: sqlite3.Connection,
    session_id: str,
    active_pid: str,
    nickname: str,
    board_length: int,
    card: dict[str, Any],
    deck_label: str,
) -> dict[str, Any]:
    """Execute one of the 11 supported card effects with full edge-case guards."""
    effect = card["effect"]
    val = int(card.get("value", 0))
    cur_pos = _get_player_pos(conn, session_id, active_pid)

    extra_turn = False
    sound: str | None = None
    detail = card["desc"]
    tts_text = f"{nickname} 執行{deck_label}，{card['tts']}"

    if effect == "move":
        final_pos = _clamp_pos(cur_pos + val, board_length)
        conn.execute(
            "UPDATE race_players SET position = ? WHERE session_id = ? AND player_id = ?",
            (final_pos, session_id, active_pid),
        )
        detail = f"{card['desc']}（目前第 {final_pos} 格）"
        sound = "correct" if val > 0 else "wrong"

    elif effect == "stay":
        detail = f"{card['desc']}（維持第 {cur_pos} 格）"
        sound = "correct"

    elif effect == "skip_next":
        conn.execute(
            "UPDATE race_players SET skip_next = 1 WHERE session_id = ? AND player_id = ?",
            (session_id, active_pid),
        )
        detail = f"{card['desc']}（目前第 {cur_pos} 格）"
        sound = "wrong"

    elif effect == "extra_turn":
        extra_turn = True
        sound = "correct"

    elif effect == "swap_leader":
        all_p = _fetch_race_players(conn, session_id)
        others = [p for p in all_p if p["player_id"] != active_pid]
        if others and others[0]["position"] >= cur_pos:
            target = others[0]
            target_pos = target["position"]
            conn.execute(
                "UPDATE race_players SET position = ? WHERE session_id = ? AND player_id = ?",
                (target_pos, session_id, active_pid),
            )
            conn.execute(
                "UPDATE race_players SET position = ? WHERE session_id = ? AND player_id = ?",
                (cur_pos, session_id, target["player_id"]),
            )
            detail = f"與第一名 {target['nickname']} 交換位置！{nickname} 躍升至第 {target_pos} 格！"
            tts_text = f"{nickname} 發動 mv 指令，與 {target['nickname']} 交換位置！"
        else:
            final_pos = _clamp_pos(cur_pos + 1, board_length)
            conn.execute(
                "UPDATE race_players SET position = ? WHERE session_id = ? AND player_id = ?",
                (final_pos, session_id, active_pid),
            )
            detail = f"你已經是唯一第一名！額外獎勵前進 1 格（第 {final_pos} 格）！"
            tts_text = f"{nickname} 已經是第一名，額外獎勵前進一格！"
        sound = "correct"

    elif effect == "swap_last":
        all_p = _fetch_race_players(conn, session_id)
        others = [p for p in all_p if p["player_id"] != active_pid]
        if others and others[-1]["position"] <= cur_pos:
            target = others[-1]
            target_pos = target["position"]
            conn.execute(
                "UPDATE race_players SET position = ? WHERE session_id = ? AND player_id = ?",
                (target_pos, session_id, active_pid),
            )
            conn.execute(
                "UPDATE race_players SET position = ? WHERE session_id = ? AND player_id = ?",
                (cur_pos, session_id, target["player_id"]),
            )
            detail = f"與最後一名 {target['nickname']} 交換位置！{nickname} 移至第 {target_pos} 格！"
            tts_text = f"{nickname} 被拉進除錯地獄，與 {target['nickname']} 交換位置！"
        else:
            final_pos = _clamp_pos(cur_pos - 1, board_length)
            conn.execute(
                "UPDATE race_players SET position = ? WHERE session_id = ? AND player_id = ?",
                (final_pos, session_id, active_pid),
            )
            detail = f"你已經在最後一名了！改為倒退 1 格（目前第 {final_pos} 格）。"
            tts_text = f"{nickname} 已經在最後一名，改為倒退一格！"
        sound = "wrong"

    elif effect == "swap_random":
        all_p = _fetch_race_players(conn, session_id)
        others = [p for p in all_p if p["player_id"] != active_pid]
        if others:
            target = random.choice(others)
            target_pos = target["position"]
            conn.execute(
                "UPDATE race_players SET position = ? WHERE session_id = ? AND player_id = ?",
                (target_pos, session_id, active_pid),
            )
            conn.execute(
                "UPDATE race_players SET position = ? WHERE session_id = ? AND player_id = ?",
                (cur_pos, session_id, target["player_id"]),
            )
            detail = f"隨機與 {target['nickname']} 互換位置！{nickname} 來到第 {target_pos} 格！"
            tts_text = f"{nickname} 觸發隨機洗牌，與 {target['nickname']} 互換位置！"
            sound = "tick"
        else:
            detail = f"場上只有 1 位玩家，安全留在原地（第 {cur_pos} 格）！"
            tts_text = f"{nickname} 留在原地！"
            sound = "tick"

    elif effect == "leader_back":
        all_p = _fetch_race_players(conn, session_id)
        if all_p:
            leader = all_p[0]
            if leader["player_id"] == active_pid:
                final_pos = _clamp_pos(cur_pos - 1, board_length)
                conn.execute(
                    "UPDATE race_players SET position = ? WHERE session_id = ? AND player_id = ?",
                    (final_pos, session_id, active_pid),
                )
                detail = f"你就是目前第一名！自爆倒退 1 格（目前第 {final_pos} 格）！"
                tts_text = f"{nickname} 自己就是第一名，倒退一格！"
                sound = "wrong"
            else:
                new_l_pos = _clamp_pos(leader["position"] - max(1, val), board_length)
                conn.execute(
                    "UPDATE race_players SET position = ? WHERE session_id = ? AND player_id = ?",
                    (new_l_pos, session_id, leader["player_id"]),
                )
                detail = f"成功狙擊第一名 {leader['nickname']}，使其倒退 {max(1, val)} 格至第 {new_l_pos} 格！"
                tts_text = f"流量攻擊命中！第一名 {leader['nickname']} 倒退 {max(1, val)} 格！"
                sound = "correct"

    elif effect == "others_back":
        back_steps = max(1, val)
        conn.execute(
            """
            UPDATE race_players
            SET position = MAX(0, position - ?)
            WHERE session_id = ? AND player_id != ?
            """,
            (back_steps, session_id, active_pid),
        )
        sound = "correct"

    elif effect == "all_forward":
        fwd_steps = max(1, val)
        conn.execute(
            """
            UPDATE race_players
            SET position = MIN(?, position + ?)
            WHERE session_id = ?
            """,
            (board_length, fwd_steps, session_id),
        )
        sound = "correct"

    elif effect == "all_back":
        back_steps = max(1, val)
        conn.execute(
            """
            UPDATE race_players
            SET position = MAX(0, position - ?)
            WHERE session_id = ?
            """,
            (back_steps, session_id),
        )
        sound = "wrong"

    final_active_pos = _get_player_pos(conn, session_id, active_pid)
    return {
        "extra_turn": extra_turn,
        "sound": sound,
        "detail": detail,
        "tts": tts_text,
        "final_pos": final_active_pos,
    }


def _evaluate_rankings_and_finish(
    conn: sqlite3.Connection,
    session_id: str,
    mover_id: str,
    board_length: int,
    prev_leader_id: str | None,
    sprint_announced: list[str],
    logs: list[dict[str, Any]],
    tts_queue: list[str],
    sounds_queue: list[str],
) -> tuple[str | None, str | None, list[str]]:
    """Check finish condition, sprint zone, leader overtake, and falling behind."""
    players = _fetch_race_players(conn, session_id)
    if not players:
        return None, prev_leader_id, sprint_announced

    winners = [p for p in players if p["position"] >= board_length]
    if winners:
        winner = next((p for p in winners if p["player_id"] == mover_id), winners[0])
        msg = f"🏆 恭喜 {winner['nickname']} 率先抵達終點，奪得冠軍！"
        logs[:] = _append_log(logs, msg)
        sounds_queue.append("finish")
        tts_queue.append(f"恭喜 {winner['nickname']} 率先抵達終點，奪得冠軍！")
        return winner["player_id"], winner["player_id"], sprint_announced

    s_thresh = sprint_threshold(board_length)
    mover = next((p for p in players if p["player_id"] == mover_id), None)
    sprint_triggered = False
    if mover and mover["position"] >= s_thresh and mover_id not in sprint_announced:
        sprint_announced = list(sprint_announced) + [mover_id]
        remain = board_length - mover["position"]
        msg = f"🔥 {mover['nickname']} 進入最後衝刺區，距離終點只剩 {remain} 格！"
        logs[:] = _append_log(logs, msg)
        tts_queue.append(f"{mover['nickname']} 進入最後衝刺區，距離終點只剩 {remain} 格！")
        sprint_triggered = True

    top_pos = players[0]["position"]
    top_group = [p for p in players if p["position"] == top_pos]
    new_leader_id = prev_leader_id
    overtake_triggered = False

    if top_pos > 0:
        if len(top_group) == 1:
            candidate = top_group[0]
            if prev_leader_id and prev_leader_id != candidate["player_id"]:
                old_leader = next(
                    (p for p in players if p["player_id"] == prev_leader_id), None
                )
                old_name = old_leader["nickname"] if old_leader else "原本第一名"
                msg = f"⚡ 注意！{candidate['nickname']} 超越了 {old_name}，目前暫居第一名！"
                logs[:] = _append_log(logs, msg)
                tts_queue.append(
                    f"注意！{candidate['nickname']} 超越了 {old_name}，目前暫居第一名！"
                )
                overtake_triggered = True
            new_leader_id = candidate["player_id"]
        elif prev_leader_id is None:
            new_leader_id = top_group[0]["player_id"]

    if (
        mover
        and len(players) >= 2
        and not sprint_triggered
        and not overtake_triggered
        and mover["player_id"] == players[-1]["player_id"]
        and (top_pos - mover["position"]) >= 4
    ):
        msg = f"💪 {mover['nickname']} 目前暫時落後，加油急起直追！"
        logs[:] = _append_log(logs, msg)
        tts_queue.append(f"{mover['nickname']} 目前暫時落後，加油急起直追！")

    return None, new_leader_id, sprint_announced


def _flush_audio(sounds_queue: list[str], tts_queue: list[str]) -> None:
    for s in sounds_queue:
        audio_player.play_sound(s)
    for t in tts_queue:
        audio_player.speak(t, lang="cmn")


def start_race(conn: sqlite3.Connection, session: sqlite3.Row) -> dict[str, Any]:
    """Shuffle joined players and initialize SQLite race_state + race_players."""
    players = conn.execute(
        "SELECT id, nickname FROM players WHERE session_id = ? ORDER BY joined_at ASC",
        (session["id"],),
    ).fetchall()
    if not players:
        raise ValueError("至少需要 1 位玩家加入大廳才能開始大富翁！")

    board_length = normalize_board_length(session["total_rounds"])
    shuffled = list(players)
    random.shuffle(shuffled)
    turn_order = [p["id"] for p in shuffled]
    board = build_board(board_length)

    conn.execute("DELETE FROM race_players WHERE session_id = ?", (session["id"],))
    for idx, p in enumerate(shuffled):
        color = PLAYER_COLORS[idx % len(PLAYER_COLORS)]
        conn.execute(
            """
            INSERT INTO race_players (session_id, player_id, position, color, skip_next, turn_order)
            VALUES (?, ?, 0, ?, 0, ?)
            """,
            (session["id"], p["id"], color, idx),
        )

    first_name = shuffled[0]["nickname"]
    logs = _append_log(
        [], f"🎲 衝刺大富翁（{board_length} 格）開賽！第一位由 {first_name} 先攻！"
    )
    q_duration = max(10, int(session["round_duration"] or DEFAULT_QUESTION_DURATION))

    conn.execute(
        """
        INSERT OR REPLACE INTO race_state (
            session_id, board_length, board_json, turn_order_json, current_turn_idx, phase,
            last_roll, last_roll_player_id, last_event_json,
            active_question_id, question_started_at, question_duration,
            used_question_ids_json, pending_card_kind, pending_card_json,
            move_seq, last_move_json, moving_started_at, moving_context_json, chain_count,
            leader_id, sprint_announced_json, logs_json, winner_id
        ) VALUES (?, ?, ?, ?, 0, 'awaiting_roll', NULL, NULL, NULL, NULL, NULL, ?, '[]', NULL, NULL, 0, NULL, NULL, NULL, 0, NULL, '[]', ?, NULL)
        """,
        (
            session["id"],
            board_length,
            json.dumps(board),
            json.dumps(turn_order),
            q_duration,
            json.dumps(logs, ensure_ascii=False),
        ),
    )
    conn.execute(
        "UPDATE sessions SET status = 'playing', current_round = 1 WHERE id = ?",
        (session["id"],),
    )
    conn.commit()

    audio_player.play_sound("tick")
    audio_player.speak(f"大富翁比賽開始，第一位由 {first_name} 先攻！", lang="cmn")
    return {
        "session_id": session["id"],
        "status": "playing",
        "board_length": board_length,
        "first_player": first_name,
        "turn_order": turn_order,
    }


def check_moving_timeout(conn: sqlite3.Connection, session: sqlite3.Row) -> bool:
    """Failsafe: auto-complete `moving` phase if Host hasn't called move-done within 7s."""
    rs = conn.execute(
        "SELECT phase, moving_started_at FROM race_state WHERE session_id = ?",
        (session["id"],),
    ).fetchone()
    if rs is None or rs["phase"] != "moving" or rs["moving_started_at"] is None:
        return False
    if (time.time() - float(rs["moving_started_at"])) < MOVING_TIMEOUT_SECONDS:
        return False
    finish_move(conn, session, trigger_source="timeout")
    return True


def check_question_timeout(conn: sqlite3.Connection, session_id: str) -> bool:
    """Auto-resolve an expired race question atomically -> waiting_draw_card (chance)."""
    rs = conn.execute("SELECT * FROM race_state WHERE session_id = ?", (session_id,)).fetchone()
    if rs is None or rs["phase"] != "question" or rs["question_started_at"] is None:
        return False

    if _question_remaining(rs) > 0.0:
        return False

    cur = conn.execute(
        "UPDATE race_state SET phase = 'waiting_draw_card' WHERE session_id = ? AND phase = 'question'",
        (session_id,),
    )
    if cur.rowcount != 1:
        return False

    turn_order = json.loads(rs["turn_order_json"])
    cur_idx = int(rs["current_turn_idx"])
    pid = turn_order[cur_idx]
    p_row = conn.execute("SELECT nickname FROM players WHERE id = ?", (pid,)).fetchone()
    nickname = p_row["nickname"] if p_row else "玩家"
    q = _get_question_by_id(conn, rs["active_question_id"])
    pos = _get_player_pos(conn, session_id, pid)

    logs = json.loads(rs["logs_json"])
    logs = _append_log(logs, f"⏰ 時間到！{nickname} 未於限時內作答，請在手機抽取🍀機會卡！")

    last_event = {
        "type": "question_result",
        "player_id": pid,
        "nickname": nickname,
        "is_correct": False,
        "timeout": True,
        "correct_answer": q["answer"] if q else None,
        "explanation": q["explanation"] if q else "",
        "title": "⏰ 作答超時！請抽取🍀機會卡",
        "detail": f"{nickname} 未於時間內作答，請在手機點擊按鈕抽取機會卡！",
        "moved_tile": pos,
        "ts": round(time.time(), 2),
    }

    conn.execute(
        """
        UPDATE race_state
        SET phase = 'waiting_draw_card', pending_card_kind = 'chance', pending_card_json = NULL,
            active_question_id = NULL, question_started_at = NULL,
            last_event_json = ?, logs_json = ?
        WHERE session_id = ?
        """,
        (
            json.dumps(last_event, ensure_ascii=False),
            json.dumps(logs, ensure_ascii=False),
            session_id,
        ),
    )
    conn.commit()
    _flush_audio(["wrong"], [f"時間到，{nickname} 請在手機抽取機會卡！"])
    return True


def roll_dice(
    conn: sqlite3.Connection,
    session: sqlite3.Row,
    player_id: str | None = None,
    *,
    as_host: bool = False,
    forced_roll: int | None = None,
) -> dict[str, Any]:
    """Roll 1..6, record trajectory, and enter `moving` phase until Host calls move-done."""
    rs = conn.execute(
        "SELECT * FROM race_state WHERE session_id = ?", (session["id"],)
    ).fetchone()
    if rs is None:
        raise LookupError("race_not_started")
    if rs["phase"] != "awaiting_roll":
        raise ValueError(f"目前階段為 {rs['phase']}，無法擲骰子")

    board_length = normalize_board_length(rs["board_length"])
    turn_order = json.loads(rs["turn_order_json"])
    cur_idx = int(rs["current_turn_idx"])
    active_pid = turn_order[cur_idx]

    if not as_host and player_id != active_pid:
        raise PermissionError("還沒輪到你擲骰子！")

    p_row = conn.execute(
        """
        SELECT rp.position, p.nickname
        FROM race_players rp JOIN players p ON p.id = rp.player_id
        WHERE rp.session_id = ? AND rp.player_id = ?
        """,
        (session["id"], active_pid),
    ).fetchone()
    nickname = p_row["nickname"]
    old_pos = int(p_row["position"])

    roll = int(forced_roll) if forced_roll is not None else random.randint(1, 6)
    new_pos = _clamp_pos(old_pos + roll, board_length)
    conn.execute(
        "UPDATE race_players SET position = ? WHERE session_id = ? AND player_id = ?",
        (new_pos, session["id"], active_pid),
    )

    new_move_seq = int(rs["move_seq"] or 0) + 1
    last_move = {
        "seq": new_move_seq,
        "kind": "dice",
        "roll": roll,
        "actor_id": active_pid,
        "actor_name": nickname,
        "is_swap": False,
        "moves": [
            {
                "player_id": active_pid,
                "nickname": nickname,
                "from_pos": old_pos,
                "to_pos": new_pos,
            }
        ],
    }

    moving_ctx = {
        "kind": "dice",
        "roll": roll,
        "actor_moved": True,
        "extra_turn": False,
    }
    logs = _append_log(
        json.loads(rs["logs_json"]),
        f"🎲 {nickname} 擲出 {roll} 點，正從第 {old_pos} 格前往第 {new_pos} 格…",
    )

    conn.execute(
        """
        UPDATE race_state
        SET phase = 'moving', last_roll = ?, last_roll_player_id = ?,
            active_question_id = NULL, question_started_at = NULL,
            pending_card_kind = NULL, pending_card_json = NULL,
            move_seq = ?, last_move_json = ?,
            moving_started_at = ?, moving_context_json = ?, chain_count = 0,
            logs_json = ?
        WHERE session_id = ?
        """,
        (
            roll,
            active_pid,
            new_move_seq,
            json.dumps(last_move, ensure_ascii=False),
            time.time(),
            json.dumps(moving_ctx, ensure_ascii=False),
            json.dumps(logs, ensure_ascii=False),
            session["id"],
        ),
    )
    conn.commit()
    audio_player.play_sound("lock")
    return {
        "ok": True,
        "roll": roll,
        "phase": "moving",
        "move_seq": new_move_seq,
        "last_move": last_move,
    }


def finish_move(
    conn: sqlite3.Connection,
    session: sqlite3.Row,
    *,
    move_seq: int | None = None,
    trigger_source: str = "move-done",
) -> dict[str, Any]:
    """Called by Host after animation ends (or by 7s timeout) to resolve the landing tile."""
    rs = conn.execute(
        "SELECT * FROM race_state WHERE session_id = ?", (session["id"],)
    ).fetchone()
    if rs is None:
        raise LookupError("race_not_started")
    if rs["phase"] != "moving":
        return {"ok": True, "already_resolved": True, "phase": rs["phase"]}
    if move_seq is not None and int(move_seq) != int(rs["move_seq"] or 0):
        return {"ok": True, "stale_seq": True, "phase": rs["phase"]}

    # Atomic claim so duplicate move-done requests never double-resolve
    cur = conn.execute(
        "UPDATE race_state SET phase = 'resolving_move' WHERE session_id = ? AND phase = 'moving'",
        (session["id"],),
    )
    if cur.rowcount != 1:
        refreshed = conn.execute(
            "SELECT phase FROM race_state WHERE session_id = ?", (session["id"],)
        ).fetchone()
        return {"ok": True, "already_resolved": True, "phase": refreshed["phase"] if refreshed else "awaiting_roll"}

    board_length = normalize_board_length(rs["board_length"])
    board = json.loads(rs["board_json"])
    turn_order = json.loads(rs["turn_order_json"])
    cur_idx = int(rs["current_turn_idx"])
    active_pid = turn_order[cur_idx]
    ctx = json.loads(rs["moving_context_json"]) if rs["moving_context_json"] else {}
    kind = ctx.get("kind", "dice")
    actor_moved = bool(ctx.get("actor_moved", False))
    extra_turn = bool(ctx.get("extra_turn", False))
    roll = ctx.get("roll")
    chain_count = int(rs["chain_count"] or 0)

    p_row = conn.execute(
        """
        SELECT rp.position, p.nickname
        FROM race_players rp JOIN players p ON p.id = rp.player_id
        WHERE rp.session_id = ? AND rp.player_id = ?
        """,
        (session["id"], active_pid),
    ).fetchone()
    nickname = p_row["nickname"]
    cur_pos = int(p_row["position"])

    logs = json.loads(rs["logs_json"])
    used_q_ids = json.loads(rs["used_question_ids_json"])
    sprint_ann = json.loads(rs["sprint_announced_json"])
    prev_leader = rs["leader_id"]
    sounds_queue: list[str] = []
    tts_queue: list[str] = []

    # 1. Check finish / sprint / overtake / lagging for ALL players
    winner_id, new_leader, sprint_ann = _evaluate_rankings_and_finish(
        conn,
        session["id"],
        active_pid,
        board_length,
        prev_leader,
        sprint_ann,
        logs,
        tts_queue,
        sounds_queue,
    )
    if winner_id:
        win_p = conn.execute("SELECT nickname FROM players WHERE id = ?", (winner_id,)).fetchone()
        win_name = win_p["nickname"] if win_p else nickname
        last_event = {
            "type": "finish",
            "player_id": winner_id,
            "nickname": win_name,
            "title": "🏁 抵達終點！",
            "detail": f"恭喜 {win_name} 率先衝過終點線奪冠！",
            "moved_tile": board_length,
            "ts": round(time.time(), 2),
        }
        conn.execute("UPDATE sessions SET status = 'finished' WHERE id = ?", (session["id"],))
        conn.execute(
            """
            UPDATE race_state
            SET phase = 'finished', moving_started_at = NULL, moving_context_json = NULL,
                last_event_json = ?, leader_id = ?, sprint_announced_json = ?,
                logs_json = ?, winner_id = ?
            WHERE session_id = ?
            """,
            (
                json.dumps(last_event, ensure_ascii=False),
                new_leader,
                json.dumps(sprint_ann),
                json.dumps(logs, ensure_ascii=False),
                winner_id,
                session["id"],
            ),
        )
        conn.commit()
        print(
            f"[Race] {trigger_source} -> finished (winner={win_name}, seq={rs['move_seq']})",
            flush=True,
        )
        _flush_audio(sounds_queue, tts_queue)
        return {"ok": True, "phase": "finished", "winner_id": winner_id, "event": last_event}

    # 2. Decide whether the active player triggers their current landing tile
    should_trigger_tile = False
    hit_chain_cap = False
    if kind == "dice":
        should_trigger_tile = True
    elif kind == "card" and actor_moved:
        if chain_count >= MAX_CHAIN_COUNT:
            hit_chain_cap = True
        else:
            chain_count += 1
            should_trigger_tile = True

    new_phase = "awaiting_roll"
    next_idx = cur_idx
    active_qid: str | None = None
    q_started_at: float | None = None
    pending_kind: str | None = None
    last_event: dict[str, Any] = (
        json.loads(rs["last_event_json"]) if rs["last_event_json"] else {}
    )

    if hit_chain_cap:
        msg = f"🔥 {nickname} 本回合連鎖次數已達上限，回合結束！"
        logs = _append_log(logs, msg)
        tts_queue.append("本回合連鎖次數已達上限，回合結束！")
        last_event = {
            "type": "normal",
            "player_id": active_pid,
            "nickname": nickname,
            "title": "🔥 本回合連鎖次數已達上限，回合結束！",
            "detail": f"{nickname} 停在第 {cur_pos} 格，換下一位玩家！",
            "moved_tile": cur_pos,
            "ts": round(time.time(), 2),
        }
        next_idx = cur_idx if extra_turn else _advance_turn_idx(
            conn, session["id"], turn_order, cur_idx, logs, tts_queue
        )
    elif should_trigger_tile:
        tile_type = board[cur_pos]["type"]
        chain_tag = f"（連鎖第 {chain_count} 次）" if kind == "card" else ""

        if tile_type == "question":
            q = _pick_question(conn, session["category"], used_q_ids)
            if q is not None:
                new_phase = "question"
                active_qid = q["id"]
                q_started_at = time.time()  # Full countdown starts right now!
                if q["id"] not in used_q_ids:
                    used_q_ids.append(q["id"])
                logs = _append_log(
                    logs, f"❓ {nickname} 來到第 {cur_pos} 格問題格{chain_tag}，開始作答！"
                )
                tts_queue.append(
                    f"{nickname} 來到第 {cur_pos} 格問題格，請準備作答！"
                )
                last_event = {
                    "type": "question_prompt",
                    "player_id": active_pid,
                    "nickname": nickname,
                    "roll": roll,
                    "title": f"❓ 第 {cur_pos} 格：知識問答挑戰{chain_tag}",
                    "detail": f"請 {nickname} 在 {rs['question_duration']} 秒內作答（答對安全過關／答錯抽🍀機會卡）",
                    "moved_tile": cur_pos,
                    "ts": round(time.time(), 2),
                }
            else:
                next_idx = cur_idx if extra_turn else _advance_turn_idx(
                    conn, session["id"], turn_order, cur_idx, logs, tts_queue
                )
        elif tile_type == "fate":
            new_phase = "waiting_draw_card"
            pending_kind = "fate"
            logs = _append_log(
                logs, f"⚡ {nickname} 來到第 {cur_pos} 格命運格{chain_tag}！請在手機抽取命運卡！"
            )
            tts_queue.append(f"{nickname} 踩到命運格，請在手機抽取命運卡！")
            last_event = {
                "type": "waiting_draw",
                "card_kind": "fate",
                "player_id": active_pid,
                "nickname": nickname,
                "roll": roll,
                "title": f"⚡ 第 {cur_pos} 格：命運降臨！{chain_tag}",
                "detail": f"請 {nickname} 在手機按下按鈕抽取命運卡！",
                "moved_tile": cur_pos,
                "ts": round(time.time(), 2),
            }
        else:
            # Normal safe tile or Start tile
            logs = _append_log(
                logs, f"⬜ {nickname} 抵達第 {cur_pos} 格空白安全格{chain_tag}，安全過關！"
            )
            last_event = {
                "type": "normal",
                "player_id": active_pid,
                "nickname": nickname,
                "roll": roll,
                "title": f"⬜ 第 {cur_pos} 格：空白安全格",
                "detail": f"{nickname} 安全過關，換下一位玩家！",
                "moved_tile": cur_pos,
                "ts": round(time.time(), 2),
            }
            next_idx = cur_idx if extra_turn else _advance_turn_idx(
                conn, session["id"], turn_order, cur_idx, logs, tts_queue
            )
    else:
        # Card moved OTHER players only (actor didn't move) -> end turn
        next_idx = cur_idx if extra_turn else _advance_turn_idx(
            conn, session["id"], turn_order, cur_idx, logs, tts_queue
        )

    conn.execute(
        """
        UPDATE race_state
        SET phase = ?, current_turn_idx = ?, active_question_id = ?, question_started_at = ?,
            used_question_ids_json = ?, pending_card_kind = ?, pending_card_json = NULL,
            moving_started_at = NULL, moving_context_json = NULL, chain_count = ?,
            last_event_json = ?, leader_id = ?, sprint_announced_json = ?, logs_json = ?
        WHERE session_id = ?
        """,
        (
            new_phase,
            next_idx,
            active_qid,
            q_started_at,
            json.dumps(used_q_ids),
            pending_kind,
            chain_count,
            json.dumps(last_event, ensure_ascii=False),
            new_leader,
            json.dumps(sprint_ann),
            json.dumps(logs, ensure_ascii=False),
            session["id"],
        ),
    )
    conn.commit()
    print(
        f"[Race] {trigger_source} -> phase={new_phase} (seq={rs['move_seq']}, chain={chain_count})",
        flush=True,
    )
    _flush_audio(sounds_queue, tts_queue)
    return {
        "ok": True,
        "phase": new_phase,
        "chain_count": chain_count,
        "trigger_source": trigger_source,
        "event": last_event,
    }


def answer_race_question(
    conn: sqlite3.Connection,
    session: sqlite3.Row,
    player_id: str,
    choice: int,
) -> dict[str, Any]:
    """Resolve question answer: correct = safe stay (no reward); wrong = waiting_draw_card."""
    if choice not in (1, 2, 3, 4):
        raise ValueError("choice_out_of_range")

    rs = conn.execute(
        "SELECT * FROM race_state WHERE session_id = ?", (session["id"],)
    ).fetchone()
    if rs is None or rs["phase"] != "question":
        raise ValueError("目前沒有進行中的大富翁問答")

    board_length = normalize_board_length(rs["board_length"])
    turn_order = json.loads(rs["turn_order_json"])
    cur_idx = int(rs["current_turn_idx"])
    active_pid = turn_order[cur_idx]
    if player_id != active_pid:
        raise PermissionError("只有目前行動的玩家可以作答！")

    if _question_remaining(rs) <= 0.0:
        check_question_timeout(conn, session["id"])
        raise ValueError("作答時間已過！")

    q = _get_question_by_id(conn, rs["active_question_id"])
    if q is None:
        raise LookupError("question_not_found")

    p_row = conn.execute(
        """
        SELECT rp.position, p.nickname
        FROM race_players rp JOIN players p ON p.id = rp.player_id
        WHERE rp.session_id = ? AND rp.player_id = ?
        """,
        (session["id"], active_pid),
    ).fetchone()
    nickname = p_row["nickname"]
    cur_pos = int(p_row["position"])
    logs = json.loads(rs["logs_json"])

    is_correct = choice == int(q["answer"])
    if not is_correct:
        logs = _append_log(logs, f"❌ {nickname} 答錯問題！請在手機抽取🍀機會卡！")
        last_event = {
            "type": "question_result",
            "player_id": active_pid,
            "nickname": nickname,
            "is_correct": False,
            "choice": choice,
            "correct_answer": q["answer"],
            "explanation": q["explanation"],
            "title": "❌ 答錯了！請抽取🍀機會卡",
            "detail": f"{nickname} 答錯問題，請在手機點擊按鈕抽取機會卡！",
            "moved_tile": cur_pos,
            "ts": round(time.time(), 2),
        }
        conn.execute(
            """
            UPDATE race_state
            SET phase = 'waiting_draw_card', pending_card_kind = 'chance', pending_card_json = NULL,
                active_question_id = NULL, question_started_at = NULL,
                last_event_json = ?, logs_json = ?
            WHERE session_id = ?
            """,
            (
                json.dumps(last_event, ensure_ascii=False),
                json.dumps(logs, ensure_ascii=False),
                session["id"],
            ),
        )
        conn.commit()
        _flush_audio(["wrong"], [f"可惜 {nickname} 答錯了，請在手機抽取機會卡！"])
        return {
            "ok": True,
            "is_correct": False,
            "new_position": cur_pos,
            "correct_answer": q["answer"],
            "explanation": q["explanation"],
            "phase": "waiting_draw_card",
            "pending_card_kind": "chance",
            "event": last_event,
        }

    # Correct -> safe stay (0 reward), end turn
    sounds_queue: list[str] = ["correct"]
    tts_queue: list[str] = [f"恭喜 {nickname} 答對了，安全過關！"]
    logs = _append_log(logs, f"✅ {nickname} 答對問題！安全過關（留在第 {cur_pos} 格）。")

    winner_id, new_leader, sprint_ann = _evaluate_rankings_and_finish(
        conn,
        session["id"],
        active_pid,
        board_length,
        rs["leader_id"],
        json.loads(rs["sprint_announced_json"]),
        logs,
        tts_queue,
        sounds_queue,
    )
    next_idx = _advance_turn_idx(conn, session["id"], turn_order, cur_idx, logs, tts_queue)

    last_event = {
        "type": "question_result",
        "player_id": active_pid,
        "nickname": nickname,
        "is_correct": True,
        "choice": choice,
        "correct_answer": q["answer"],
        "explanation": q["explanation"],
        "title": "✅ 答對了！安全過關！",
        "detail": f"{nickname} 答對挑戰，穩穩留在第 {cur_pos} 格！",
        "moved_tile": cur_pos,
        "ts": round(time.time(), 2),
    }

    conn.execute(
        """
        UPDATE race_state
        SET phase = 'awaiting_roll', current_turn_idx = ?, active_question_id = NULL,
            question_started_at = NULL, pending_card_kind = NULL, pending_card_json = NULL,
            last_event_json = ?, leader_id = ?, sprint_announced_json = ?, logs_json = ?, winner_id = ?
        WHERE session_id = ?
        """,
        (
            next_idx,
            json.dumps(last_event, ensure_ascii=False),
            new_leader,
            json.dumps(sprint_ann),
            json.dumps(logs, ensure_ascii=False),
            winner_id,
            session["id"],
        ),
    )
    conn.commit()
    _flush_audio(sounds_queue, tts_queue)
    return {
        "ok": True,
        "is_correct": True,
        "new_position": cur_pos,
        "correct_answer": q["answer"],
        "explanation": q["explanation"],
        "phase": "awaiting_roll",
        "event": last_event,
    }


def draw_card(
    conn: sqlite3.Connection,
    session: sqlite3.Row,
    player_id: str | None = None,
    *,
    forced_card_id: str | None = None,
) -> dict[str, Any]:
    """Phase B: STRICTLY active-player-only card draw -> `card_reveal` (no move yet)."""
    rs = conn.execute(
        "SELECT * FROM race_state WHERE session_id = ?", (session["id"],)
    ).fetchone()
    if rs is None or rs["phase"] != "waiting_draw_card":
        raise ValueError("目前不是抽卡階段")

    turn_order = json.loads(rs["turn_order_json"])
    cur_idx = int(rs["current_turn_idx"])
    active_pid = turn_order[cur_idx]
    if not player_id or player_id != active_pid:
        raise PermissionError("只能由當事玩家在手機上按下抽卡！")

    card_kind = rs["pending_card_kind"] or "fate"
    deck_name = "fate_cards" if card_kind == "fate" else "chance_cards"
    deck = get_cards(deck_name)
    if forced_card_id:
        card = next((c for c in deck if c["id"] == forced_card_id), deck[0])
    else:
        card = random.choice(deck)

    p_row = conn.execute("SELECT nickname FROM players WHERE id = ?", (active_pid,)).fetchone()
    nickname = p_row["nickname"] if p_row else "玩家"

    drawn_payload = {
        **card,
        "card_kind": card_kind,
        "drawer_id": active_pid,
        "drawer_name": nickname,
        "drawn_ts": round(time.time(), 2),
    }

    kind_label = "⚡ 命運卡" if card_kind == "fate" else "🍀 機會卡"
    logs = json.loads(rs["logs_json"])
    logs = _append_log(logs, f"🎴 {nickname} 抽中{kind_label}：【{card['title']}】等待主持人確認執行…")

    conn.execute(
        """
        UPDATE race_state
        SET phase = 'card_reveal', pending_card_json = ?, logs_json = ?
        WHERE session_id = ?
        """,
        (
            json.dumps(drawn_payload, ensure_ascii=False),
            json.dumps(logs, ensure_ascii=False),
            session["id"],
        ),
    )
    conn.commit()
    audio_player.play_sound("tick")
    return {"ok": True, "phase": "card_reveal", "card": drawn_payload}


def confirm_card(conn: sqlite3.Connection, session: sqlite3.Row) -> dict[str, Any]:
    """Phase C (Host confirm): Apply card; if positions changed, enter `moving` phase."""
    rs = conn.execute(
        "SELECT * FROM race_state WHERE session_id = ?", (session["id"],)
    ).fetchone()
    if rs is None or rs["phase"] != "card_reveal" or not rs["pending_card_json"]:
        raise ValueError("目前沒有待確認執行的卡片")

    board_length = normalize_board_length(rs["board_length"])
    turn_order = json.loads(rs["turn_order_json"])
    cur_idx = int(rs["current_turn_idx"])
    active_pid = turn_order[cur_idx]

    card = json.loads(rs["pending_card_json"])
    card_kind = card.get("card_kind") or rs["pending_card_kind"] or "fate"
    deck_label = "命運卡" if card_kind == "fate" else "機會卡"
    nickname = card.get("drawer_name") or "玩家"

    before_players = _fetch_race_players(conn, session["id"])
    before_pos = {p["player_id"]: p["position"] for p in before_players}
    name_map = {p["player_id"]: p["nickname"] for p in before_players}

    outcome = _apply_card_effect(
        conn, session["id"], active_pid, nickname, board_length, card, deck_label
    )

    after_players = _fetch_race_players(conn, session["id"])
    after_pos = {p["player_id"]: p["position"] for p in after_players}
    actor_moved = after_pos.get(active_pid) != before_pos.get(active_pid)

    moves = []
    for p in after_players:
        pid = p["player_id"]
        fp = before_pos.get(pid, p["position"])
        tp = p["position"]
        if fp != tp:
            moves.append(
                {
                    "player_id": pid,
                    "nickname": name_map.get(pid, p["nickname"]),
                    "from_pos": fp,
                    "to_pos": tp,
                }
            )

    logs = json.loads(rs["logs_json"])
    icon = "⚡" if card_kind == "fate" else "🍀"
    logs = _append_log(logs, f"{icon} 執行【{card['title']}】：{outcome['detail']}")

    sounds_queue: list[str] = []
    if outcome["sound"]:
        sounds_queue.append(outcome["sound"])
    tts_queue: list[str] = [outcome["tts"]]

    title_prefix = "⚡ 命運卡已執行：" if card_kind == "fate" else "🍀 機會卡已執行："
    last_event = {
        "type": card_kind,
        "card_kind": card_kind,
        "card_id": card["id"],
        "card_effect": card["effect"],
        "player_id": active_pid,
        "nickname": nickname,
        "title": f"{title_prefix}{card['title']}",
        "detail": outcome["detail"],
        "moved_tile": outcome["final_pos"],
        "ts": round(time.time(), 2),
    }

    move_seq = int(rs["move_seq"] or 0)

    # If ANY player moved, enter `moving` phase so Host animates step-by-step & calls move-done
    if moves:
        move_seq += 1
        last_move = {
            "seq": move_seq,
            "kind": "card",
            "card_kind": card_kind,
            "card_effect": card["effect"],
            "actor_id": active_pid,
            "actor_name": nickname,
            "is_swap": card["effect"] in ("swap_leader", "swap_last", "swap_random"),
            "moves": moves,
        }
        moving_ctx = {
            "kind": "card",
            "actor_moved": actor_moved,
            "extra_turn": outcome["extra_turn"],
        }
        conn.execute(
            """
            UPDATE race_state
            SET phase = 'moving', pending_card_kind = NULL, pending_card_json = NULL,
                move_seq = ?, last_move_json = ?,
                moving_started_at = ?, moving_context_json = ?,
                last_event_json = ?, logs_json = ?
            WHERE session_id = ?
            """,
            (
                move_seq,
                json.dumps(last_move, ensure_ascii=False),
                time.time(),
                json.dumps(moving_ctx, ensure_ascii=False),
                json.dumps(last_event, ensure_ascii=False),
                json.dumps(logs, ensure_ascii=False),
                session["id"],
            ),
        )
        conn.commit()
        _flush_audio(sounds_queue, tts_queue)
        return {
            "ok": True,
            "phase": "moving",
            "move_seq": move_seq,
            "last_move": last_move,
            "event": last_event,
        }

    # No player moved (e.g. stay, skip_next, extra_turn) -> end turn right away
    next_idx = cur_idx if outcome["extra_turn"] else _advance_turn_idx(
        conn, session["id"], turn_order, cur_idx, logs, tts_queue
    )
    conn.execute(
        """
        UPDATE race_state
        SET phase = 'awaiting_roll', current_turn_idx = ?,
            pending_card_kind = NULL, pending_card_json = NULL,
            moving_started_at = NULL, moving_context_json = NULL,
            last_event_json = ?, logs_json = ?
        WHERE session_id = ?
        """,
        (
            next_idx,
            json.dumps(last_event, ensure_ascii=False),
            json.dumps(logs, ensure_ascii=False),
            session["id"],
        ),
    )
    conn.commit()
    _flush_audio(sounds_queue, tts_queue)
    return {
        "ok": True,
        "phase": "awaiting_roll",
        "move_seq": move_seq,
        "last_move": None,
        "event": last_event,
    }


def skip_turn(conn: sqlite3.Connection, session: sqlite3.Row) -> dict[str, Any]:
    """Host failsafe: skip current turn from ANY active phase without getting stuck."""
    rs = conn.execute(
        "SELECT * FROM race_state WHERE session_id = ?", (session["id"],)
    ).fetchone()
    if rs is None or rs["phase"] == "finished":
        raise ValueError("目前無法跳過回合")

    turn_order = json.loads(rs["turn_order_json"])
    cur_idx = int(rs["current_turn_idx"])
    skipped_pid = turn_order[cur_idx]
    p_row = conn.execute(
        "SELECT nickname FROM players WHERE id = ?", (skipped_pid,)
    ).fetchone()
    skipped_name = p_row["nickname"] if p_row else "玩家"

    logs = json.loads(rs["logs_json"])
    logs = _append_log(logs, f"⏭️ 主持人跳過了 {skipped_name} 的回合。")
    tts_queue = [f"主持人跳過了 {skipped_name} 的回合，換下一位！"]
    next_idx = _advance_turn_idx(conn, session["id"], turn_order, cur_idx, logs, tts_queue)

    last_event = {
        "type": "skip",
        "player_id": skipped_pid,
        "nickname": skipped_name,
        "title": "⏭️ 強制跳過回合",
        "detail": f"已跳過 {skipped_name} 的回合，輪到下一位玩家。",
        "ts": round(time.time(), 2),
    }

    conn.execute(
        """
        UPDATE race_state
        SET phase = 'awaiting_roll', current_turn_idx = ?,
            active_question_id = NULL, question_started_at = NULL,
            pending_card_kind = NULL, pending_card_json = NULL,
            moving_started_at = NULL, moving_context_json = NULL, chain_count = 0,
            last_event_json = ?, logs_json = ?
        WHERE session_id = ?
        """,
        (
            next_idx,
            json.dumps(last_event, ensure_ascii=False),
            json.dumps(logs, ensure_ascii=False),
            session["id"],
        ),
    )
    conn.commit()
    _flush_audio(["tick"], tts_queue)
    return {"ok": True, "skipped_player": skipped_name, "next_turn_idx": next_idx}


def end_race(conn: sqlite3.Connection, session: sqlite3.Row) -> dict[str, Any]:
    """Host control: finish current race session so host can return to lobby/switch mode."""
    conn.execute("UPDATE sessions SET status = 'finished' WHERE id = ?", (session["id"],))
    rs = conn.execute(
        "SELECT logs_json FROM race_state WHERE session_id = ?", (session["id"],)
    ).fetchone()
    if rs is not None:
        players = _fetch_race_players(conn, session["id"])
        winner_id = players[0]["player_id"] if players else None
        logs = _append_log(json.loads(rs["logs_json"]), "🔄 主持人結束了本場大富翁比賽。")
        conn.execute(
            """
            UPDATE race_state
            SET phase = 'finished', active_question_id = NULL, question_started_at = NULL,
                pending_card_kind = NULL, pending_card_json = NULL,
                moving_started_at = NULL, moving_context_json = NULL,
                winner_id = COALESCE(winner_id, ?), logs_json = ?
            WHERE session_id = ?
            """,
            (winner_id, json.dumps(logs, ensure_ascii=False), session["id"]),
        )
    conn.commit()
    return {"ok": True, "status": "finished"}


def build_race_state_payload(
    conn: sqlite3.Connection,
    session: sqlite3.Row,
    player_id: str | None = None,
) -> dict[str, Any]:
    """Assemble full SQLite-backed race state for /api/state."""
    check_moving_timeout(conn, session)
    check_question_timeout(conn, session["id"])

    board_length = normalize_board_length(session["total_rounds"])
    rs = conn.execute(
        "SELECT * FROM race_state WHERE session_id = ?", (session["id"],)
    ).fetchone()
    if rs is None:
        return {
            "started": False,
            "board_length": board_length,
            "finish_tile": board_length,
            "sprint_tile": sprint_threshold(board_length),
            "board": build_board(board_length),
        }

    board_length = normalize_board_length(rs["board_length"])
    players = _fetch_race_players(conn, session["id"])
    last_move = json.loads(rs["last_move_json"]) if rs["last_move_json"] else None

    # During `moving`, mask displayed positions/ranks to pre-move `from_pos` so phones
    # and Host sidebar never spoil the dice/card result before animation finishes.
    if rs["phase"] == "moving" and last_move and last_move.get("moves"):
        from_map = {
            m["player_id"]: int(m["from_pos"]) for m in last_move["moves"]
        }
        masked_players = []
        for p in players:
            cp = dict(p)
            if cp["player_id"] in from_map:
                cp["position"] = from_map[cp["player_id"]]
            masked_players.append(cp)
        masked_players.sort(key=lambda x: (-x["position"], x["turn_order"]))
        for idx, cp in enumerate(masked_players):
            cp["rank"] = idx + 1
        players = masked_players

    by_pid = {p["player_id"]: p for p in players}
    turn_order_ids = json.loads(rs["turn_order_json"])
    cur_idx = int(rs["current_turn_idx"])
    active_pid = turn_order_ids[cur_idx] if turn_order_ids else None
    active_player = by_pid.get(active_pid)

    turn_order_list = [by_pid[pid] for pid in turn_order_ids if pid in by_pid]
    last_roll_player = by_pid.get(rs["last_roll_player_id"])
    winner = by_pid.get(rs["winner_id"])

    active_question = None
    remaining_sec = 0.0
    if rs["phase"] == "question" and rs["active_question_id"]:
        q = _get_question_by_id(conn, rs["active_question_id"])
        if q:
            active_question = {
                "id": q["id"],
                "category": q["category"],
                "question": q["question"],
                "options": q["options"],
            }
        remaining_sec = _question_remaining(rs)

    me_race = None
    if player_id and player_id in by_pid:
        me_p = by_pid[player_id]
        me_race = {
            **me_p,
            "is_my_turn": player_id == active_pid and rs["phase"] != "finished",
        }

    return {
        "started": True,
        "board_length": board_length,
        "finish_tile": board_length,
        "sprint_tile": sprint_threshold(board_length),
        "board": json.loads(rs["board_json"]),
        "phase": rs["phase"],
        "players": players,
        "turn_order": turn_order_list,
        "current_turn_idx": cur_idx,
        "current_turn_player": active_player,
        "last_roll": rs["last_roll"],
        "last_roll_player": last_roll_player,
        "last_event": json.loads(rs["last_event_json"]) if rs["last_event_json"] else None,
        "active_question": active_question,
        "question_duration": int(rs["question_duration"]),
        "question_remaining_seconds": round(remaining_sec, 1),
        "pending_card_kind": rs["pending_card_kind"],
        "pending_card": json.loads(rs["pending_card_json"]) if rs["pending_card_json"] else None,
        "move_seq": int(rs["move_seq"] or 0),
        "last_move": last_move,
        "chain_count": int(rs["chain_count"] or 0),
        "logs": json.loads(rs["logs_json"]),
        "winner": winner,
        "me": me_race,
    }
