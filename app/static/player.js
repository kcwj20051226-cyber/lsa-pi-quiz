(() => {
  const LETTERS = ["A", "B", "C", "D"];
  const STORAGE_KEY = "lsa_quiz_player";

  const $ = (id) => document.getElementById(id);

  let saved = loadSaved();
  let activeSessionId = null;
  let renderedRoundKey = null;
  let submitting = false;
  let latestPlayerData = null;
  const pCardFlip = {
    lastDrawnTs: null,
    shuffling: false,
    timer: null,
  };

  function loadSaved() {
    try {
      return JSON.parse(localStorage.getItem(STORAGE_KEY) || "null") || {};
    } catch (_) {
      return {};
    }
  }

  function saveState(obj) {
    saved = obj;
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(obj));
    } catch (_) {
      // Ignore storage errors
    }
  }

  function setOffline(isOffline) {
    $("offline-banner").classList.toggle("hidden", !isOffline);
  }

  function showOnly(viewId) {
    [
      "p-view-nosession",
      "p-view-join",
      "p-view-lobby",
      "p-view-question",
      "p-view-reveal",
      "p-view-race",
      "p-view-finished",
    ].forEach((id) => {
      $(id).classList.toggle("hidden", id !== viewId);
    });
  }

  async function joinGame() {
    const nickname = $("input-nickname").value.trim();
    const errEl = $("join-error");
    errEl.classList.add("hidden");

    if (!nickname) {
      errEl.textContent = "請輸入暱稱！";
      errEl.classList.remove("hidden");
      return;
    }

    try {
      const res = await fetch("/api/join", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: activeSessionId,
          nickname,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        errEl.textContent = data.message || data.error || "加入失敗";
        errEl.classList.remove("hidden");
        return;
      }

      saveState({
        session_id: data.session_id,
        player_id: data.player_id,
        nickname: data.nickname,
      });
      renderedRoundKey = null;
      await pollState();
    } catch (_) {
      setOffline(true);
    }
  }

  async function submitChoice(roundId, choice) {
    if (submitting || !saved.player_id || !activeSessionId) return;
    submitting = true;
    try {
      const res = await fetch("/api/answer", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: activeSessionId,
          round_id: roundId,
          player_id: saved.player_id,
          choice,
          source: "web",
        }),
      });
      if (res.ok || res.status === 409) {
        await pollState();
      }
    } catch (_) {
      setOffline(true);
    } finally {
      submitting = false;
    }
  }

  async function rollRaceDice() {
    if (submitting || !saved.player_id || !activeSessionId) return;
    submitting = true;
    const btn = $("btn-player-roll");
    btn.disabled = true;
    btn.textContent = "🎲 擲骰中…";
    try {
      const res = await fetch("/api/race/roll", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: activeSessionId,
          player_id: saved.player_id,
        }),
      });
      if (res.ok) await pollState();
    } catch (_) {
      setOffline(true);
    } finally {
      submitting = false;
      btn.disabled = false;
      btn.textContent = "🎲 擲骰子！";
    }
  }

  async function submitRaceAnswer(choice) {
    if (submitting || !saved.player_id || !activeSessionId) return;
    submitting = true;
    try {
      const res = await fetch("/api/race/answer", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: activeSessionId,
          player_id: saved.player_id,
          choice,
        }),
      });
      if (res.ok) await pollState();
    } catch (_) {
      setOffline(true);
    } finally {
      submitting = false;
    }
  }

  async function drawRaceCard() {
    if (submitting || !saved.player_id || !activeSessionId) return;
    submitting = true;
    const btn = $("btn-player-draw");
    btn.disabled = true;
    try {
      const res = await fetch("/api/race/draw-card", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_id: String(activeSessionId),
          player_id: String(saved.player_id),
        }),
      });
      if (res.ok) await pollState();
    } catch (_) {
      setOffline(true);
    } finally {
      submitting = false;
      btn.disabled = false;
    }
  }

  function renderRacePlayer(race, me) {
    showOnly("p-view-race");
    const isMoving = race.phase === "moving";
    const movingSuffix = isMoving ? "（移動中…）" : "";
    $("pr-pos-badge").innerHTML = `<span class="color-dot" style="background:${me.color};margin-right:6px;"></span>目前在 ${me.position} / ${race.finish_tile} 格${movingSuffix}`;
    $("pr-rank-badge").textContent = `目前第 ${me.rank} 名`;

    const curTurnId =
      race.current_turn_player && race.current_turn_player.player_id != null
        ? String(race.current_turn_player.player_id)
        : "";
    const myId = saved.player_id != null ? String(saved.player_id) : String(me.player_id || "");
    const isMyTurn = Boolean(me.is_my_turn) || (curTurnId !== "" && curTurnId === myId && race.phase !== "finished");

    const isMyRoll = !isMoving && isMyTurn && race.phase === "awaiting_roll";
    const isMyQ = !isMoving && isMyTurn && race.phase === "question" && Boolean(race.active_question);
    const isMyDraw = !isMoving && isMyTurn && race.phase === "waiting_draw_card";
    const isCardReveal = !isMoving && race.phase === "card_reveal" && Boolean(race.pending_card);

    $("pr-moving").classList.toggle("hidden", !isMoving);
    $("pr-my-roll").classList.toggle("hidden", !isMyRoll);
    $("pr-my-question").classList.toggle("hidden", !isMyQ);
    $("pr-my-draw").classList.toggle("hidden", !isMyDraw);
    $("pr-card-reveal").classList.toggle("hidden", !isCardReveal);
    $("pr-waiting").classList.toggle("hidden", isMoving || isMyRoll || isMyQ || isMyDraw || isCardReveal);

    if (isMyDraw) {
      const isFate = race.pending_card_kind === "fate";
      $("pr-draw-heading").textContent = isFate
        ? "⚡ 你踩到命運格了！"
        : "🍀 答錯了！請抽取機會卡";
      const btn = $("btn-player-draw");
      btn.textContent = isFate ? "🎴 抽取命運卡" : "🍀 抽取機會卡";
      btn.className = `btn ${isFate ? "btn-draw-fate" : "btn-draw-chance"} btn-block`;
    }

    if (isCardReveal) {
      const card = race.pending_card;
      const isFate = card.card_kind === "fate";
      const styleClass = isFate
        ? "stage-fate"
        : card.effect === "stay"
          ? "stage-chance-safe"
          : "stage-chance-penalty";
      $("pr-card-reveal").className = `card-stage-panel ${styleClass}`;

      if (card.drawn_ts !== pCardFlip.lastDrawnTs) {
        pCardFlip.lastDrawnTs = card.drawn_ts;
        pCardFlip.shuffling = true;
        if (pCardFlip.timer) clearTimeout(pCardFlip.timer);
        pCardFlip.timer = setTimeout(() => {
          pCardFlip.shuffling = false;
          if (latestPlayerData) renderState(latestPlayerData);
        }, 800);
      }

      $("pr-card-shuffling").classList.toggle("hidden", !pCardFlip.shuffling);
      $("pr-card-content").classList.toggle("hidden", pCardFlip.shuffling);
      if (!pCardFlip.shuffling) {
        $("pr-card-badge").textContent = isFate
          ? `⚡ 命運降臨（${card.drawer_name}）`
          : card.effect === "stay"
            ? `🍀 奇蹟逃生！機會卡（${card.drawer_name}）`
            : `🍀 答錯！機會卡（${card.drawer_name}）`;
        $("pr-card-title").textContent = card.title;
        $("pr-card-desc").textContent = card.desc;
      }
    }

    if (isMyQ) {
      const q = race.active_question;
      $("pr-q-timer").textContent = `${race.question_remaining_seconds.toFixed(1)} 秒`;
      const pct = Math.max(
        0,
        Math.min(100, (race.question_remaining_seconds / race.question_duration) * 100)
      );
      const fill = $("pr-q-fill");
      fill.style.width = `${pct}%`;
      fill.classList.toggle("danger", race.question_remaining_seconds <= 5);
      $("pr-q-text").textContent = q.question;

      const key = `race-${activeSessionId}-${q.id}`;
      if (renderedRoundKey !== key) {
        renderedRoundKey = key;
        const container = $("pr-q-options");
        container.innerHTML = "";
        q.options.forEach((optText, idx) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = `opt-btn opt-${idx + 1}`;
          btn.innerHTML = `<span class="opt-label">${LETTERS[idx]}</span><span>${escapeHtml(optText)}</span>`;
          btn.addEventListener("click", () => submitRaceAnswer(idx + 1));
          container.appendChild(btn);
        });
      }
    } else if (!isMyRoll && !isMyDraw && !isCardReveal) {
      const cur = race.current_turn_player;
      const curName = cur ? cur.nickname : "其他玩家";
      if (race.phase === "question") {
        $("pr-waiting-text").textContent = `目前輪到 ${curName} 挑戰問題格…`;
      } else if (race.phase === "waiting_draw_card") {
        const kindTxt = race.pending_card_kind === "fate" ? "命運卡" : "機會卡";
        $("pr-waiting-text").textContent = `等待 ${curName} 抽取${kindTxt}…`;
      } else {
        $("pr-waiting-text").textContent = `目前輪到 ${curName} 擲骰子…`;
      }
    }

    const evCard = $("pr-event-card");
    if (race.last_event && !isCardReveal && !isMoving) {
      const ev = race.last_event;
      evCard.className = "race-event-card";
      if (ev.type === "fate") {
        evCard.classList.add("ev-fate");
      } else if (ev.type === "chance") {
        evCard.classList.add(ev.card_effect === "stay" ? "ev-chance-safe" : "ev-chance-penalty");
      } else if (ev.type === "question_result") {
        evCard.classList.add(ev.is_correct ? "ev-correct" : "ev-wrong");
      }
      $("pr-event-title").textContent = ev.title || "";
      $("pr-event-detail").textContent = ev.detail || "";
      evCard.classList.remove("hidden");
    } else {
      evCard.classList.add("hidden");
    }
  }

  function renderState(data) {
    latestPlayerData = data;
    const badge = $("player-header-badge");

    if (!data.has_session) {
      activeSessionId = null;
      badge.classList.add("hidden");
      showOnly("p-view-nosession");
      return;
    }

    const s = data.session;
    activeSessionId = s.id;

    // Check if player is joined in THIS session
    const isJoined = Boolean(data.me && saved.session_id === s.id);

    if (!isJoined) {
      badge.classList.add("hidden");
      if (s.status === "finished") {
        showOnly("p-view-nosession");
        return;
      }
      if (saved.nickname && !$("input-nickname").value) {
        $("input-nickname").value = saved.nickname;
      }
      showOnly("p-view-join");
      return;
    }

    const me = data.me;
    const isRace = s.game_mode === "race";
    if (isRace && data.race && data.race.started) {
      const mvTag = data.race.phase === "moving" ? "（移動中…）" : "";
      badge.textContent = `${me.nickname}｜第 ${me.position} 格${mvTag}`;
    } else {
      const streakText = me.streak >= 2 ? ` 🔥${me.streak}連勝` : "";
      badge.textContent = `${me.nickname}｜${me.score} 分${streakText}`;
    }
    badge.classList.remove("hidden");

    if (s.status === "lobby") {
      const modeDesc = isRace ? `🎲 衝刺大富翁（終點 ${s.total_rounds} 格）` : "⚡ 經典搶答";
      $("lobby-welcome").textContent = `你好，${me.nickname}！（${modeDesc}）`;
      showOnly("p-view-lobby");
      return;
    }

    if (isRace && s.status === "playing" && data.race && data.race.started) {
      renderRacePlayer(data.race, me);
      return;
    }

    if (s.status === "question") {
      showOnly("p-view-question");
      const q = data.question;
      $("p-round-counter").textContent = `第 ${s.current_round} / ${s.total_rounds} 題`;
      $("p-timer-text").textContent = `${s.remaining_seconds.toFixed(1)} 秒`;
      const pct = Math.max(0, Math.min(100, (s.remaining_seconds / s.round_duration) * 100));
      const fill = $("p-timer-fill");
      fill.style.width = `${pct}%`;
      fill.classList.toggle("danger", s.remaining_seconds <= 3);
      $("p-question-text").textContent = q.question;

      const roundKey = `${s.id}-${s.current_round}-${me.answered_current_round}`;
      if (renderedRoundKey !== roundKey) {
        renderedRoundKey = roundKey;
        const container = $("p-options");
        container.innerHTML = "";
        const lockedChoice = me.last_answer ? me.last_answer.choice : null;

        q.options.forEach((optText, idx) => {
          const choiceNum = idx + 1;
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = `opt-btn opt-${choiceNum}`;
          if (me.answered_current_round) {
            btn.disabled = true;
            if (lockedChoice === choiceNum) {
              btn.classList.add("opt-selected");
            } else {
              btn.classList.add("opt-dim");
            }
          }
          btn.innerHTML = `<span class="opt-label">${LETTERS[idx]}</span><span>${escapeHtml(optText)}</span>`;
          btn.addEventListener("click", () => submitChoice(s.current_round, choiceNum));
          container.appendChild(btn);
        });
      }

      $("p-locked-banner").classList.toggle("hidden", !me.answered_current_round);
      return;
    }

    if (s.status === "reveal") {
      showOnly("p-view-reveal");
      const banner = $("p-result-banner");
      const q = data.question;

      if (!me.last_answer) {
        banner.className = "result-banner result-wrong";
        banner.innerHTML = `<h3>⏰ 時間到，本題未作答</h3><p>+0 分</p>`;
      } else if (me.last_answer.is_correct) {
        banner.className = "result-banner result-correct";
        let comboHtml = "";
        if (me.streak >= 2) {
          const hotClass = me.streak >= 3 ? " combo-hot" : "";
          const label =
            me.streak >= 3 ? `🔥 ${me.streak} 連勝 SUPER COMBO！` : `🔥 ${me.streak} 連勝！`;
          comboHtml = `<div class="combo-banner${hotClass}">${label}</div>`;
        }
        banner.innerHTML = `<h3>🎉 答對了！</h3><p style="font-size: 1.4rem; font-weight: 900;">+${me.last_answer.score_earned} 分</p>${comboHtml}`;
      } else {
        banner.className = "result-banner result-wrong";
        banner.innerHTML = `<h3>❌ 答錯了</h3><p>你選了 ${LETTERS[me.last_answer.choice - 1]}，+0 分</p>`;
      }

      const exp = $("p-explanation");
      if (q && q.explanation) {
        exp.innerHTML = `<strong>正解：${LETTERS[q.answer - 1]}</strong> — ${escapeHtml(q.explanation)}`;
        exp.classList.remove("hidden");
      } else {
        exp.classList.add("hidden");
      }

      $("p-total-score").textContent = me.score;
      $("p-rank").textContent = me.rank;
      return;
    }

    if (s.status === "finished") {
      showOnly("p-view-finished");
      $("p-final-rank").textContent = `第 ${me.rank} 名`;
      const finishTile = data.race ? data.race.finish_tile : s.total_rounds;
      $("p-final-score").textContent = isRace
        ? `最終位置：第 ${me.position} / ${finishTile} 格`
        : `最終總分：${me.score} 分`;
    }
  }

  function escapeHtml(str) {
    return String(str)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  async function pollState() {
    try {
      const qs = saved.player_id ? `?player_id=${encodeURIComponent(saved.player_id)}` : "";
      const res = await fetch(`/api/state${qs}`, { cache: "no-store" });
      if (!res.ok) throw new Error("HTTP " + res.status);
      const data = await res.json();
      setOffline(false);
      renderState(data);
    } catch (_) {
      setOffline(true);
    }
  }

  $("btn-join").addEventListener("click", joinGame);
  $("btn-player-roll").addEventListener("click", rollRaceDice);
  $("btn-player-draw").addEventListener("click", drawRaceCard);
  $("input-nickname").addEventListener("keydown", (e) => {
    if (e.key === "Enter") joinGame();
  });

  pollState();
  setInterval(pollState, 600);
})();
