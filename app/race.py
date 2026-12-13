"""SQLite-backed 'Race to the Finish' (30-tile Monopoly) game engine for Phase 5B.

All state is persisted in SQLite (`race_state` and `race_players`) so Gunicorn
multi-worker processes and systemd crash restarts stay 100% synchronized.
"""

from __future__ import annotations

import json
import random
import sqlite3
import time
from typing import Any

from app.audio import audio_player

FINISH_TILE = 30
SPRINT_TILE = 25
DEFAULT_QUESTION_DURATION = 20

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

# Fixed 31-tile track: 0 (start), 1..29 (10 question, 6 chance, 13 normal), 30 (finish)
QUESTION_TILES = {3, 6, 9, 12, 15, 18, 21, 24, 26, 28}
CHANCE_TILES = {4, 8, 13, 17, 22, 27}

CHANCE_CARDS: list[dict[str, Any]] = [
    {
        "id": "sudo_root",
        "title": "獲得 sudo Root 權限",
        "desc": "權限全開，加速前進 3 格！",
        "effect": "move",
        "value": 3,
        "tts": "獲得 Root 權限，前進三格！",
    },
    {
        "id": "wifi_full",
        "title": "Wi-Fi 訊號滿格",
        "desc": "連線超順暢，前進 2 格！",
        "effect": "move",
        "value": 2,
        "tts": "Wi-Fi 訊號滿格，前進兩格！",
    },
    {
        "id": "ssd_boost",
        "title": "SSD 升級成功",
        "desc": "讀取加速，穩健前進 1 格！",
        "effect": "move",
        "value": 1,
        "tts": "SSD 升級成功，前進一格！",
    },
    {
        "id": "forgot_save_reboot",
        "title": "忘記存檔直接 reboot",
        "desc": "進度遺失，心痛倒退 2 格！",
        "effect": "move",
        "value": -2,
        "tts": "忘記存檔直接重開機，倒退兩格！",
    },
    {
        "id": "packet_loss",
        "title": "遭遇嚴重封包遺失",
        "desc": "網路卡頓，倒退 3 格！",
        "effect": "move",
        "value": -3,
        "tts": "遭遇封包遺失，倒退三格！",
    },
    {
        "id": "infinite_loop",
        "title": "寫出無窮迴圈",
        "desc": "CPU 滿載發燙，倒退 1 格！",
        "effect": "move",
        "value": -1,
        "tts": "寫出無窮迴圈，倒退一格！",
    },
    {
        "id": "mv_swap_leader",
        "title": "mv 指令發動！",
        "desc": "與目前第一名交換位置！",
        "effect": "swap_leader",
        "value": 0,
        "tts": "發動 mv 指令，與目前第一名交換位置！",
    },
    {
        "id": "debug_hell_swap_last",
        "title": "被拉進除錯地獄",
        "desc": "與目前最後一名交換位置！",
        "effect": "swap_last",
        "value": 0,
        "tts": "被拉進除錯地獄，與最後一名交換位置！",
    },
    {
        "id": "overclock_extra_turn",
        "title": "系統超頻！",
        "desc": "效能爆發，立刻獲得再骰一次的機會！",
        "effect": "extra_turn",
        "value": 0,
        "tts": "系統超頻，立刻獲得再骰一次的機會！",
    },
    {
        "id": "global_throttle",
        "title": "觸發全場降速！",
        "desc": "除了你以外，所有玩家倒退 1 格！",
        "effect": "others_back",
        "value": 1,
        "tts": "觸發全場降速，其他所有玩家倒退一格！",
    },
    {
        "id": "kill_self",
        "title": "不小心 kill -9 自己",
        "desc": "行程強制終止，下回合暫停一次！",
        "effect": "skip_next",
        "value": 1,
        "tts": "不小心強制終止自己，下回合暫停一次！",
    },
]


def build_default_board() -> list[dict[str, Any]]:
    board: list[dict[str, Any]] = []
    for idx in range(FINISH_TILE + 1):
        if idx == 0:
            t = "start"
        elif idx == FINISH_TILE:
            t = "finish"
        elif idx in QUESTION_TILES:
            t = "question"
        elif idx in CHANCE_TILES:
            t = "chance"
        else:
            t = "normal"
        board.append({"index": idx, "type": t})
    return board


def _clamp_pos(pos: int) -> int:
    return max(0, min(FINISH_TILE, pos))


def _append_log(logs: list[dict[str, Any]], text: str) -> list[dict[str, Any]]:
    logs.append({"text": text, "ts": round(time.time(), 1)})
    return logs[-12:]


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


def _evaluate_rankings_and_finish(
    conn: sqlite3.Connection,
    session_id: str,
    mover_id: str,
    prev_leader_id: str | None,
    sprint_announced: list[str],
    logs: list[dict[str, Any]],
    tts_queue: list[str],
    sounds_queue: list[str],
) -> tuple[str | None, str | None, list[str]]:
    """Check finish condition, sprint zone, leader overtake, and falling behind.

    Returns (winner_id, new_leader_id, updated_sprint_announced).
    """
    players = _fetch_race_players(conn, session_id)
    if not players:
        return None, prev_leader_id, sprint_announced

    # 1. Check if anyone reached or exceeded FINISH_TILE
    winners = [p for p in players if p["position"] >= FINISH_TILE]
    if winners:
        # Prefer the mover if they reached finish, otherwise top ranked
        winner = next((p for p in winners if p["player_id"] == mover_id), winners[0])
        msg = f"🏆 恭喜 {winner['nickname']} 率先抵達終點，奪得冠軍！"
        logs[:] = _append_log(logs, msg)
        sounds_queue.append("finish")
        tts_queue.append(f"恭喜 {winner['nickname']} 率先抵達終點，奪得冠軍！")
        return winner["player_id"], winner["player_id"], sprint_announced

    # 2. Sprint zone (>= 25) first-time alert
    mover = next((p for p in players if p["player_id"] == mover_id), None)
    sprint_triggered = False
    if mover and mover["position"] >= SPRINT_TILE and mover_id not in sprint_announced:
        sprint_announced = list(sprint_announced) + [mover_id]
        remain = FINISH_TILE - mover["position"]
        msg = f"🔥 {mover['nickname']} 進入最後衝刺區，距離終點只剩 {remain} 格！"
        logs[:] = _append_log(logs, msg)
        tts_queue.append(f"{mover['nickname']} 進入最後衝刺區，距離終點只剩 {remain} 格！")
        sprint_triggered = True

    # 3. Leader overtake detection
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

    # 4. Lagging behind encouragement (only if >= 2 players and no overtake/sprint just fired)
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

    shuffled = list(players)
    random.shuffle(shuffled)
    turn_order = [p["id"] for p in shuffled]
    board = build_default_board()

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
    logs = _append_log([], f"🎲 大富翁比賽開始！第一位由 {first_name} 先攻！")
    q_duration = max(10, int(session["round_duration"] or DEFAULT_QUESTION_DURATION))

    conn.execute(
        """
        INSERT OR REPLACE INTO race_state (
            session_id, board_json, turn_order_json, current_turn_idx, phase,
            last_roll, last_roll_player_id, last_event_json,
            active_question_id, question_started_at, question_duration,
            used_question_ids_json, leader_id, sprint_announced_json, logs_json, winner_id
        ) VALUES (?, ?, ?, 0, 'awaiting_roll', NULL, NULL, NULL, NULL, NULL, ?, '[]', NULL, '[]', ?, NULL)
        """,
        (
            session["id"],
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
        "first_player": first_name,
        "turn_order": turn_order,
    }


def check_question_timeout(conn: sqlite3.Connection, session_id: str) -> bool:
    """Auto-resolve an expired race question atomically."""
    rs = conn.execute("SELECT * FROM race_state WHERE session_id = ?", (session_id,)).fetchone()
    if rs is None or rs["phase"] != "question" or rs["question_started_at"] is None:
        return False

    elapsed = time.time() - float(rs["question_started_at"])
    if elapsed < float(rs["question_duration"]):
        return False

    # Atomic claim so concurrent polls never double-penalize
    cur = conn.execute(
        "UPDATE race_state SET phase = 'resolving' WHERE session_id = ? AND phase = 'question'",
        (session_id,),
    )
    if cur.rowcount != 1:
        return False

    turn_order = json.loads(rs["turn_order_json"])
    cur_idx = int(rs["current_turn_idx"])
    pid = turn_order[cur_idx]
    p_row = conn.execute(
        """
        SELECT rp.position, p.nickname
        FROM race_players rp JOIN players p ON p.id = rp.player_id
        WHERE rp.session_id = ? AND rp.player_id = ?
        """,
        (session_id, pid),
    ).fetchone()
    old_pos = int(p_row["position"])
    new_pos = _clamp_pos(old_pos - 2)
    nickname = p_row["nickname"]

    conn.execute(
        "UPDATE race_players SET position = ? WHERE session_id = ? AND player_id = ?",
        (new_pos, session_id, pid),
    )

    q = _get_question_by_id(conn, rs["active_question_id"])
    logs = json.loads(rs["logs_json"])
    logs = _append_log(logs, f"⏰ 時間到！{nickname} 未能作答，倒退 2 格至第 {new_pos} 格。")
    sounds_queue = ["wrong"]
    tts_queue = [f"時間到，{nickname} 倒退兩格！"]

    winner_id, new_leader, sprint_ann = _evaluate_rankings_and_finish(
        conn,
        session_id,
        pid,
        rs["leader_id"],
        json.loads(rs["sprint_announced_json"]),
        logs,
        tts_queue,
        sounds_queue,
    )
    next_idx = _advance_turn_idx(conn, session_id, turn_order, cur_idx, logs, tts_queue)

    last_event = {
        "type": "question_result",
        "player_id": pid,
        "nickname": nickname,
        "is_correct": False,
        "timeout": True,
        "title": "⏰ 作答超時！",
        "detail": f"{nickname} 未於時間內作答，倒退 2 格（目前第 {new_pos} 格）。",
        "correct_answer": q["answer"] if q else None,
        "explanation": q["explanation"] if q else "",
        "ts": round(time.time(), 1),
    }

    conn.execute(
        """
        UPDATE race_state
        SET phase = 'awaiting_roll', current_turn_idx = ?, active_question_id = NULL,
            question_started_at = NULL, last_event_json = ?,
            leader_id = ?, sprint_announced_json = ?, logs_json = ?, winner_id = ?
        WHERE session_id = ?
        """,
        (
            next_idx,
            json.dumps(last_event, ensure_ascii=False),
            new_leader,
            json.dumps(sprint_ann),
            json.dumps(logs, ensure_ascii=False),
            winner_id,
            session_id,
        ),
    )
    conn.commit()
    _flush_audio(sounds_queue, tts_queue)
    return True


def roll_dice(
    conn: sqlite3.Connection,
    session: sqlite3.Row,
    player_id: str | None = None,
    *,
    as_host: bool = False,
    forced_roll: int | None = None,
    forced_card_id: str | None = None,
) -> dict[str, Any]:
    """Roll 1..6 for the active player, move token, and resolve tile event."""
    rs = conn.execute(
        "SELECT * FROM race_state WHERE session_id = ?", (session["id"],)
    ).fetchone()
    if rs is None:
        raise LookupError("race_not_started")
    if rs["phase"] != "awaiting_roll":
        raise ValueError(f"目前階段為 {rs['phase']}，無法擲骰子")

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
    new_pos = _clamp_pos(old_pos + roll)
    conn.execute(
        "UPDATE race_players SET position = ? WHERE session_id = ? AND player_id = ?",
        (new_pos, session["id"], active_pid),
    )

    board = json.loads(rs["board_json"])
    tile_type = board[new_pos]["type"]
    logs = json.loads(rs["logs_json"])
    used_q_ids = json.loads(rs["used_question_ids_json"])
    sprint_ann = json.loads(rs["sprint_announced_json"])
    prev_leader = rs["leader_id"]

    sounds_queue: list[str] = ["lock"]
    tts_queue: list[str] = []
    last_event: dict[str, Any]
    new_phase = "awaiting_roll"
    next_idx = cur_idx
    active_qid: str | None = None
    q_started_at: float | None = None
    winner_id: str | None = None

    # Direct arrival at finish tile wins immediately!
    if new_pos >= FINISH_TILE:
        logs = _append_log(logs, f"🎲 {nickname} 骰出 {roll} 點，衝過終點線！")
        winner_id, prev_leader, sprint_ann = _evaluate_rankings_and_finish(
            conn, session["id"], active_pid, prev_leader, sprint_ann, logs, tts_queue, sounds_queue
        )
        new_phase = "finished"
        last_event = {
            "type": "finish",
            "player_id": active_pid,
            "nickname": nickname,
            "roll": roll,
            "title": "🏁 抵達終點！",
            "detail": f"恭喜 {nickname} 骰出 {roll} 點率先衝線奪冠！",
            "ts": round(time.time(), 1),
        }
        conn.execute("UPDATE sessions SET status = 'finished' WHERE id = ?", (session["id"],))
    elif tile_type == "question":
        q = _pick_question(conn, session["category"], used_q_ids)
        if q is not None:
            new_phase = "question"
            active_qid = q["id"]
            q_started_at = time.time()
            if q["id"] not in used_q_ids:
                used_q_ids.append(q["id"])
            logs = _append_log(
                logs, f"❓ {nickname} 骰出 {roll} 點來到第 {new_pos} 格，觸發問題挑戰！"
            )
            tts_queue.append(f"{nickname} 骰出 {roll} 點，踩到問題格，請準備作答！")
            last_event = {
                "type": "question_prompt",
                "player_id": active_pid,
                "nickname": nickname,
                "roll": roll,
                "title": f"❓ 第 {new_pos} 格：知識問答挑戰",
                "detail": f"請 {nickname} 在 {rs['question_duration']} 秒內作答（答對 +1 格／答錯 -2 格）",
                "ts": round(time.time(), 1),
            }
        else:
            # Fallback if question bank is empty
            logs = _append_log(logs, f"🎲 {nickname} 骰出 {roll} 點，安全來到第 {new_pos} 格。")
            winner_id, prev_leader, sprint_ann = _evaluate_rankings_and_finish(
                conn, session["id"], active_pid, prev_leader, sprint_ann, logs, tts_queue, sounds_queue
            )
            next_idx = _advance_turn_idx(conn, session["id"], turn_order, cur_idx, logs, tts_queue)
            last_event = {
                "type": "normal",
                "player_id": active_pid,
                "nickname": nickname,
                "roll": roll,
                "title": f"🎲 骰出 {roll} 點",
                "detail": f"{nickname} 前進至第 {new_pos} 格（安全過關）。",
                "ts": round(time.time(), 1),
            }
    elif tile_type == "chance":
        if forced_card_id:
            card = next((c for c in CHANCE_CARDS if c["id"] == forced_card_id), CHANCE_CARDS[0])
        else:
            card = random.choice(CHANCE_CARDS)

        extra_turn = False
        effect = card["effect"]
        card_detail = card["desc"]
        card_tts = f"{nickname} 抽到命運卡，{card['tts']}"

        if effect == "move":
            final_pos = _clamp_pos(new_pos + int(card["value"]))
            conn.execute(
                "UPDATE race_players SET position = ? WHERE session_id = ? AND player_id = ?",
                (final_pos, session["id"], active_pid),
            )
            card_detail = f"{card['desc']}（目前第 {final_pos} 格）"
            sounds_queue.append("correct" if int(card["value"]) > 0 else "wrong")
        elif effect == "swap_leader":
            all_p = _fetch_race_players(conn, session["id"])
            leader = all_p[0]
            if leader["player_id"] != active_pid:
                leader_pos = leader["position"]
                conn.execute(
                    "UPDATE race_players SET position = ? WHERE session_id = ? AND player_id = ?",
                    (leader_pos, session["id"], active_pid),
                )
                conn.execute(
                    "UPDATE race_players SET position = ? WHERE session_id = ? AND player_id = ?",
                    (new_pos, session["id"], leader["player_id"]),
                )
                card_detail = f"與第一名 {leader['nickname']} 交換位置！{nickname} 躍升至第 {leader_pos} 格！"
                card_tts = f"{nickname} 發動 mv 指令，與 {leader['nickname']} 交換位置！"
                sounds_queue.append("correct")
            else:
                final_pos = _clamp_pos(new_pos + 1)
                conn.execute(
                    "UPDATE race_players SET position = ? WHERE session_id = ? AND player_id = ?",
                    (final_pos, session["id"], active_pid),
                )
                card_detail = f"你已經是第一名了！額外獎勵前進 1 格（第 {final_pos} 格）！"
                card_tts = f"{nickname} 已經是第一名，額外獎勵前進一格！"
                sounds_queue.append("correct")
        elif effect == "swap_last":
            all_p = _fetch_race_players(conn, session["id"])
            last_p = all_p[-1]
            if last_p["player_id"] != active_pid:
                last_pos = last_p["position"]
                conn.execute(
                    "UPDATE race_players SET position = ? WHERE session_id = ? AND player_id = ?",
                    (last_pos, session["id"], active_pid),
                )
                conn.execute(
                    "UPDATE race_players SET position = ? WHERE session_id = ? AND player_id = ?",
                    (new_pos, session["id"], last_p["player_id"]),
                )
                card_detail = f"與最後一名 {last_p['nickname']} 交換位置！{nickname} 掉到第 {last_pos} 格！"
                card_tts = f"{nickname} 被拉進除錯地獄，與 {last_p['nickname']} 交換位置！"
                sounds_queue.append("wrong")
            else:
                final_pos = _clamp_pos(new_pos + 1)
                conn.execute(
                    "UPDATE race_players SET position = ? WHERE session_id = ? AND player_id = ?",
                    (final_pos, session["id"], active_pid),
                )
                card_detail = f"你已經在最後一名了！獲得系統安慰前進 1 格（第 {final_pos} 格）！"
                card_tts = f"{nickname} 已經在最後一名，獲得安慰前進一格！"
                sounds_queue.append("correct")
        elif effect == "extra_turn":
            extra_turn = True
            sounds_queue.append("correct")
        elif effect == "others_back":
            conn.execute(
                """
                UPDATE race_players
                SET position = MAX(0, position - ?)
                WHERE session_id = ? AND player_id != ?
                """,
                (int(card["value"]), session["id"], active_pid),
            )
            sounds_queue.append("correct")
        elif effect == "skip_next":
            conn.execute(
                "UPDATE race_players SET skip_next = 1 WHERE session_id = ? AND player_id = ?",
                (session["id"], active_pid),
            )
            sounds_queue.append("wrong")

        logs = _append_log(logs, f"🃏 {nickname} 骰出 {roll} 點踩到命運格：【{card['title']}】{card_detail}")
        tts_queue.append(card_tts)

        # Secondary movement never chains into another tile event; only check finish & rankings
        winner_id, prev_leader, sprint_ann = _evaluate_rankings_and_finish(
            conn, session["id"], active_pid, prev_leader, sprint_ann, logs, tts_queue, sounds_queue
        )
        if winner_id:
            new_phase = "finished"
            conn.execute("UPDATE sessions SET status = 'finished' WHERE id = ?", (session["id"],))
        elif extra_turn:
            next_idx = cur_idx
        else:
            next_idx = _advance_turn_idx(conn, session["id"], turn_order, cur_idx, logs, tts_queue)

        last_event = {
            "type": "chance",
            "player_id": active_pid,
            "nickname": nickname,
            "roll": roll,
            "card_id": card["id"],
            "title": f"🃏 命運卡：{card['title']}",
            "detail": card_detail,
            "ts": round(time.time(), 1),
        }
    else:
        # Normal safe tile
        logs = _append_log(logs, f"🎲 {nickname} 骰出 {roll} 點，安全前進至第 {new_pos} 格。")
        winner_id, prev_leader, sprint_ann = _evaluate_rankings_and_finish(
            conn, session["id"], active_pid, prev_leader, sprint_ann, logs, tts_queue, sounds_queue
        )
        if winner_id:
            new_phase = "finished"
            conn.execute("UPDATE sessions SET status = 'finished' WHERE id = ?", (session["id"],))
        else:
            next_idx = _advance_turn_idx(conn, session["id"], turn_order, cur_idx, logs, tts_queue)

        last_event = {
            "type": "normal",
            "player_id": active_pid,
            "nickname": nickname,
            "roll": roll,
            "title": f"🎲 {nickname} 骰出 {roll} 點",
            "detail": f"安全前進至第 {new_pos} 格。",
            "ts": round(time.time(), 1),
        }

    conn.execute(
        """
        UPDATE race_state
        SET current_turn_idx = ?, phase = ?, last_roll = ?, last_roll_player_id = ?,
            last_event_json = ?, active_question_id = ?, question_started_at = ?,
            used_question_ids_json = ?, leader_id = ?, sprint_announced_json = ?,
            logs_json = ?, winner_id = ?
        WHERE session_id = ?
        """,
        (
            next_idx,
            new_phase,
            roll,
            active_pid,
            json.dumps(last_event, ensure_ascii=False),
            active_qid,
            q_started_at,
            json.dumps(used_q_ids),
            prev_leader,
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
        "roll": roll,
        "tile_type": tile_type,
        "phase": new_phase,
        "event": last_event,
    }


def answer_race_question(
    conn: sqlite3.Connection,
    session: sqlite3.Row,
    player_id: str,
    choice: int,
) -> dict[str, Any]:
    """Resolve current active player's answer on a question tile."""
    if choice not in (1, 2, 3, 4):
        raise ValueError("choice_out_of_range")

    rs = conn.execute(
        "SELECT * FROM race_state WHERE session_id = ?", (session["id"],)
    ).fetchone()
    if rs is None or rs["phase"] != "question":
        raise ValueError("目前沒有進行中的大富翁問答")

    turn_order = json.loads(rs["turn_order_json"])
    cur_idx = int(rs["current_turn_idx"])
    active_pid = turn_order[cur_idx]
    if player_id != active_pid:
        raise PermissionError("只有目前行動的玩家可以作答！")

    # Check timeout first
    if rs["question_started_at"] is not None:
        elapsed = time.time() - float(rs["question_started_at"])
        if elapsed >= float(rs["question_duration"]):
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
    old_pos = int(p_row["position"])

    is_correct = choice == int(q["answer"])
    delta = 1 if is_correct else -2
    new_pos = _clamp_pos(old_pos + delta)

    conn.execute(
        "UPDATE race_players SET position = ? WHERE session_id = ? AND player_id = ?",
        (new_pos, session["id"], active_pid),
    )

    logs = json.loads(rs["logs_json"])
    sounds_queue: list[str] = ["correct" if is_correct else "wrong"]
    tts_queue: list[str] = []

    if is_correct:
        logs = _append_log(logs, f"✅ {nickname} 答對問題！獎勵前進 1 格至第 {new_pos} 格。")
        tts_queue.append(f"恭喜 {nickname} 答對了，獎勵前進一格！")
        title = "✅ 答對了！獎勵 +1 格"
        detail = f"{nickname} 答對挑戰，前進至第 {new_pos} 格！"
    else:
        logs = _append_log(logs, f"❌ {nickname} 答錯問題，倒退 2 格至第 {new_pos} 格。")
        tts_queue.append(f"可惜 {nickname} 答錯了，倒退兩格！")
        title = "❌ 答錯了！倒退 2 格"
        detail = f"{nickname} 答錯挑戰，退回第 {new_pos} 格。"

    winner_id, new_leader, sprint_ann = _evaluate_rankings_and_finish(
        conn,
        session["id"],
        active_pid,
        rs["leader_id"],
        json.loads(rs["sprint_announced_json"]),
        logs,
        tts_queue,
        sounds_queue,
    )

    if winner_id:
        new_phase = "finished"
        next_idx = cur_idx
        conn.execute("UPDATE sessions SET status = 'finished' WHERE id = ?", (session["id"],))
    else:
        new_phase = "awaiting_roll"
        next_idx = _advance_turn_idx(conn, session["id"], turn_order, cur_idx, logs, tts_queue)

    last_event = {
        "type": "question_result",
        "player_id": active_pid,
        "nickname": nickname,
        "is_correct": is_correct,
        "choice": choice,
        "correct_answer": q["answer"],
        "explanation": q["explanation"],
        "title": title,
        "detail": detail,
        "ts": round(time.time(), 1),
    }

    conn.execute(
        """
        UPDATE race_state
        SET phase = ?, current_turn_idx = ?, active_question_id = NULL,
            question_started_at = NULL, last_event_json = ?,
            leader_id = ?, sprint_announced_json = ?, logs_json = ?, winner_id = ?
        WHERE session_id = ?
        """,
        (
            new_phase,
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
        "is_correct": is_correct,
        "new_position": new_pos,
        "correct_answer": q["answer"],
        "explanation": q["explanation"],
        "phase": new_phase,
    }


def skip_turn(conn: sqlite3.Connection, session: sqlite3.Row) -> dict[str, Any]:
    """Host failsafe: forcefully skip the current player's turn."""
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
        "ts": round(time.time(), 1),
    }

    conn.execute(
        """
        UPDATE race_state
        SET phase = 'awaiting_roll', current_turn_idx = ?, active_question_id = NULL,
            question_started_at = NULL, last_event_json = ?, logs_json = ?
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
            SET phase = 'finished', active_question_id = NULL,
                question_started_at = NULL, winner_id = COALESCE(winner_id, ?), logs_json = ?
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
    check_question_timeout(conn, session["id"])

    rs = conn.execute(
        "SELECT * FROM race_state WHERE session_id = ?", (session["id"],)
    ).fetchone()
    if rs is None:
        return {"started": False, "board": build_default_board()}

    players = _fetch_race_players(conn, session["id"])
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
        if rs["question_started_at"] is not None:
            elapsed = time.time() - float(rs["question_started_at"])
            remaining_sec = max(0.0, float(rs["question_duration"]) - elapsed)

    me_race = None
    if player_id and player_id in by_pid:
        me_p = by_pid[player_id]
        me_race = {
            **me_p,
            "is_my_turn": player_id == active_pid and rs["phase"] != "finished",
        }

    return {
        "started": True,
        "board": json.loads(rs["board_json"]),
        "finish_tile": FINISH_TILE,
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
        "logs": json.loads(rs["logs_json"]),
        "winner": winner,
        "me": me_race,
    }
