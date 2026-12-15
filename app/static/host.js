(() => {
  const LETTERS = ["A", "B", "C", "D"];
  let currentSessionId = null;

  const $ = (id) => document.getElementById(id);

  const offlineBanner = $("offline-banner");
  const sessionBadge = $("session-badge");
  const btnTestAudio = $("btn-test-audio");
  const btnToggleMute = $("btn-toggle-mute");
  const newSessionPanel = $("new-session-panel");
  let audioMuted = false;
  let latestPollData = null;
  const raceAnim = {
    sessionId: null,
    lastSeq: null,
    busy: false,
    displayPos: null,
    hoppingIds: new Set(),
    highlightTiles: new Set(),
  };
  const cardFlip = {
    lastDrawnTs: null,
    shuffling: false,
    timer: null,
  };
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const selMode = $("sel-mode");
  const selCategory = $("sel-category");
  const selCount = $("sel-count");
  const selBoardLength = $("sel-board-length");
  const selDuration = $("sel-duration");
  const groupCount = $("group-count");
  const groupBoardLength = $("group-board-length");
  const createError = $("create-error");

  const viewEmpty = $("view-empty");
  const viewLobby = $("view-lobby");
  const viewRound = $("view-round");
  const viewLeaderboard = $("view-leaderboard");
  const viewRace = $("view-race");
  const viewFinished = $("view-finished");

  function setOffline(isOffline) {
    offlineBanner.classList.toggle("hidden", !isOffline);
  }

  async function loadCategories() {
    try {
      const res = await fetch("/api/categories");
      if (!res.ok) return;
      const data = await res.json();
      selCategory.innerHTML = `<option value="all">全部題庫（共 ${data.total} 題）</option>`;
      for (const [cat, count] of Object.entries(data.categories)) {
        const opt = document.createElement("option");
        opt.value = cat;
        opt.textContent = `${cat}（${count} 題）`;
        selCategory.appendChild(opt);
      }
    } catch (_) {
      // Ignored; polling handles offline state
    }
  }

  async function loadJoinInfo() {
    try {
      const res = await fetch("/api/join-info");
      if (!res.ok) return;
      const data = await res.json();
      $("join-url-text").textContent = data.join_url;
    } catch (_) {
      // Ignored
    }
  }

  async function createSession() {
    createError.classList.add("hidden");
    try {
      const res = await fetch("/api/session", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          game_mode: selMode.value,
          category: selCategory.value,
          num_questions: Number(selCount.value),
          board_length: Number(selBoardLength.value),
          round_duration: Number(selDuration.value),
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        createError.textContent = data.error || "建立場次失敗";
        createError.classList.remove("hidden");
        return;
      }
      currentSessionId = data.session_id;
      newSessionPanel.classList.add("hidden");
      $("qr-img").src = `/api/qr.png?t=${Date.now()}`;
      await pollState();
    } catch (_) {
      setOffline(true);
    }
  }

  async function advanceHost() {
    if (!currentSessionId) return;
    try {
      const res = await fetch("/api/host/next", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: currentSessionId }),
      });
      if (res.ok) {
        await pollState();
      } else {
        const err = await res.json().catch(() => ({}));
        if (err.message) alert(err.message);
      }
    } catch (_) {
      setOffline(true);
    }
  }

  async function raceHostRoll() {
    if (!currentSessionId) return;
    try {
      const res = await fetch("/api/race/roll", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: currentSessionId, as_host: true }),
      });
      if (res.ok) await pollState();
    } catch (_) {
      setOffline(true);
    }
  }

  async function raceSkipTurn() {
    if (!currentSessionId) return;
    try {
      const res = await fetch("/api/race/skip", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: currentSessionId }),
      });
      if (res.ok) await pollState();
    } catch (_) {
      setOffline(true);
    }
  }

  async function raceEndGame() {
    if (!currentSessionId) return;
    if (!confirm("確定要結束本場大富翁並回到結算／開新場次畫面嗎？")) return;
    try {
      const res = await fetch("/api/race/end", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: currentSessionId }),
      });
      if (res.ok) await pollState();
    } catch (_) {
      setOffline(true);
    }
  }

  async function notifyMoveDone(moveSeq) {
    if (!currentSessionId) return;
    try {
      await fetch("/api/race/move-done", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: currentSessionId, move_seq: moveSeq }),
      });
    } catch (_) {
      setOffline(true);
    }
  }

  async function raceHostConfirmCard() {
    if (!currentSessionId) return;
    const btn = $("btn-host-confirm-card");
    btn.disabled = true;
    try {
      const res = await fetch("/api/race/confirm-card", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: currentSessionId }),
      });
      if (res.ok) await pollState();
    } catch (_) {
      setOffline(true);
    } finally {
      btn.disabled = false;
    }
  }

  function renderBoardTiles(race, posOverride, highlightSet, hoppingSet) {
    const byPos = {};
    (race.players || []).forEach((p) => {
      const pos = posOverride && posOverride[p.player_id] !== undefined ? posOverride[p.player_id] : p.position;
      if (!byPos[pos]) byPos[pos] = [];
      byPos[pos].push(p);
    });

    const boardEl = $("race-board");
    boardEl.className = race.finish_tile <= 15 ? "race-board board-15" : "race-board";
    boardEl.innerHTML = "";
    const ICON_MAP = { start: "🚩", finish: "🏁", question: "❓", fate: "⚡", chance: "⚡", normal: "" };
    (race.board || []).forEach((tile) => {
      const div = document.createElement("div");
      const hlClass = highlightSet && highlightSet.has(tile.index) ? " tile-highlight" : "";
      div.className = `race-tile tile-${tile.type}${hlClass}`;
      const tokens = (byPos[tile.index] || [])
        .map((p) => {
          const hopClass = hoppingSet && hoppingSet.has(p.player_id) ? " hopping" : "";
          return `<span class="race-token${hopClass}" style="background:${p.color};" title="${escapeHtml(p.nickname)}">${escapeHtml(p.nickname.slice(0, 4))}</span>`;
        })
        .join("");
      div.innerHTML = `
        <div class="race-tile-head">
          <span>${tile.index === 0 ? "起點" : tile.index}</span>
          <span>${ICON_MAP[tile.type] || ""}</span>
        </div>
        <div class="race-tokens">${tokens}</div>
      `;
      boardEl.appendChild(div);
    });
  }

  async function playMoveAnimation(data) {
    const race = data.race;
    const mv = race.last_move;
    if (!mv || !mv.moves || !mv.moves.length) return;

    raceAnim.busy = true;
    raceAnim.lastSeq = mv.seq;

    // Ensure Race board stays visible (even if this move just reached Finish!)
    viewEmpty.classList.add("hidden");
    viewLobby.classList.add("hidden");
    viewRound.classList.add("hidden");
    viewLeaderboard.classList.add("hidden");
    viewFinished.classList.add("hidden");
    viewRace.classList.remove("hidden");

    // Hide popups while dice/hopping plays out so nothing spoils early
    $("race-question-panel").classList.add("hidden");
    $("race-draw-panel").classList.add("hidden");
    $("race-reveal-panel").classList.add("hidden");

    // Build initial displayPos map using from_pos for every moved player
    const displayPos = {};
    (race.players || []).forEach((p) => {
      displayPos[p.player_id] = p.position;
    });
    mv.moves.forEach((m) => {
      displayPos[m.player_id] = m.from_pos;
    });
    raceAnim.displayPos = displayPos;
    renderBoardTiles(race, displayPos, new Set(), new Set());

    const DICE_FACES = ["🎲", "⚀", "⚁", "⚂", "⚃", "⚄", "⚅"];

    try {
      // 1. Dice spinner overlay (1.0s spin + 0.6s bold result hold)
      if (mv.kind === "dice" && mv.roll >= 1 && mv.roll <= 6) {
        const overlay = $("race-dice-overlay");
        const faceEl = $("dice-overlay-face");
        const labelEl = $("dice-overlay-label");
        $("dice-overlay-actor").textContent = `${mv.actor_name || "玩家"} 正在擲骰子…`;
        overlay.classList.remove("hidden");
        faceEl.className = "dice-big-face spinning";
        labelEl.textContent = "轉動中…";

        const spinSteps = 13; // ~1.0s
        for (let i = 0; i < spinSteps; i++) {
          const rf = 1 + Math.floor(Math.random() * 6);
          faceEl.textContent = DICE_FACES[rf];
          await sleep(75);
        }

        faceEl.className = "dice-big-face settled";
        faceEl.textContent = DICE_FACES[mv.roll];
        labelEl.textContent = `🎲 擲出 ${mv.roll} 點！`;
        $("race-dice-box").textContent = `${DICE_FACES[mv.roll]} ${mv.roll}`;
        await sleep(650);
        overlay.classList.add("hidden");
      }

      // 2. Step-by-step hopping (or swap highlight)
      if (mv.is_swap) {
        const fromSet = new Set(mv.moves.map((m) => m.from_pos));
        const ids = new Set(mv.moves.map((m) => m.player_id));
        renderBoardTiles(race, displayPos, fromSet, ids);
        await sleep(650);
        mv.moves.forEach((m) => {
          displayPos[m.player_id] = m.to_pos;
        });
        const toSet = new Set(mv.moves.map((m) => m.to_pos));
        renderBoardTiles(race, displayPos, toSet, ids);
        await sleep(600);
      } else {
        let movedAny = true;
        while (movedAny) {
          movedAny = false;
          const hopIds = new Set();
          const hlTiles = new Set();
          mv.moves.forEach((m) => {
            const cur = displayPos[m.player_id];
            if (cur !== m.to_pos) {
              const step = m.to_pos > cur ? 1 : -1;
              displayPos[m.player_id] = cur + step;
              hopIds.add(m.player_id);
              hlTiles.add(cur + step);
              movedAny = true;
            }
          });
          if (movedAny) {
            renderBoardTiles(race, displayPos, hlTiles, hopIds);
            await sleep(330);
          }
        }
        await sleep(150);
      }
      // Notify backend immediately that Host animation is complete
      await notifyMoveDone(mv.seq);
    } finally {
      raceAnim.busy = false;
      raceAnim.displayPos = null;
      await pollState();
    }
  }

  function renderRaceBoard(race) {
    const DICE_FACES = ["🎲", "⚀", "⚁", "⚂", "⚃", "⚄", "⚅"];
    const diceBox = $("race-dice-box");
    const rollNum = race.last_roll || 0;
    diceBox.textContent = rollNum >= 1 && rollNum <= 6 ? `${DICE_FACES[rollNum]} ${rollNum}` : "🎲";

    const curP = race.current_turn_player;
    if (curP) {
      const dot = `<span class="color-dot" style="background:${curP.color};"></span>`;
      if (race.phase === "moving") {
        $("race-turn-title").innerHTML = `${dot} ${escapeHtml(curP.nickname)} 棋子移動中…`;
        $("race-turn-sub").textContent = "等待移動動畫完成！";
      } else if (race.phase === "question") {
        $("race-turn-title").innerHTML = `${dot} ${escapeHtml(curP.nickname)} 問題格作答中！`;
        $("race-turn-sub").textContent = "答對安全過關，答錯或超時抽取🍀機會卡！";
      } else if (race.phase === "waiting_draw_card") {
        const isFate = race.pending_card_kind === "fate";
        $("race-turn-title").innerHTML = `${dot} ${escapeHtml(curP.nickname)} 準備抽取${isFate ? "⚡ 命運卡" : "🍀 機會卡"}！`;
        $("race-turn-sub").textContent = "僅限當事玩家在手機上按下抽卡按鈕！";
      } else if (race.phase === "card_reveal") {
        $("race-turn-title").innerHTML = `${dot} 卡片揭曉！等待主持人確認執行`;
        $("race-turn-sub").textContent = "按下「確認並執行效果」後才會套用卡片位移！";
      } else {
        $("race-turn-title").innerHTML = `${dot} 輪到 ${escapeHtml(curP.nickname)} 擲骰子！`;
        $("race-turn-sub").textContent = `目前位置：第 ${curP.position} / ${race.finish_tile} 格`;
      }
    }

    $("btn-race-host-roll").disabled = race.phase !== "awaiting_roll";
    $("race-finish-legend").textContent = `🏁 ${race.finish_tile} 終點`;

    // Event banner
    const evCard = $("race-event-card");
    if (race.last_event && race.phase !== "card_reveal") {
      const ev = race.last_event;
      evCard.className = "race-event-card";
      if (ev.type === "fate") {
        evCard.classList.add("ev-fate");
      } else if (ev.type === "chance") {
        evCard.classList.add(ev.card_effect === "stay" ? "ev-chance-safe" : "ev-chance-penalty");
      } else if (ev.type === "question_result") {
        evCard.classList.add(ev.is_correct ? "ev-correct" : "ev-wrong");
      }
      $("race-event-title").textContent = ev.title || "";
      $("race-event-detail").textContent = ev.detail || "";
      if (ev.explanation) {
        const ansLetter = ev.correct_answer ? LETTERS[ev.correct_answer - 1] : "";
        $("race-event-exp").textContent = `正解 ${ansLetter}：${ev.explanation}`;
      } else {
        $("race-event-exp").textContent = "";
      }
      evCard.classList.remove("hidden");
    } else {
      evCard.classList.add("hidden");
    }

    // Phase A: Waiting for active player to draw on phone (no Host draw button)
    const drawPanel = $("race-draw-panel");
    if (race.phase === "waiting_draw_card") {
      const isFate = race.pending_card_kind === "fate";
      const pName = curP ? curP.nickname : "玩家";
      drawPanel.className = `card-stage-panel ${isFate ? "stage-fate" : "stage-chance-penalty"}`;
      $("race-draw-title").textContent = isFate
        ? `⚡ ${pName} 踩到命運格！`
        : `🍀 ${pName} 答錯了！進入機會卡輪盤`;
      $("race-draw-sub").textContent = `⏳ 等待 ${pName} 在手機按下抽卡…`;
      drawPanel.classList.remove("hidden");
    } else {
      drawPanel.classList.add("hidden");
    }

    // Phase B & C: Card flip (0.8s) + Reveal + Host Confirm button
    const revealPanel = $("race-reveal-panel");
    if (race.phase === "card_reveal" && race.pending_card) {
      const card = race.pending_card;
      const isFate = card.card_kind === "fate";
      const styleClass = isFate
        ? "stage-fate"
        : card.effect === "stay"
          ? "stage-chance-safe"
          : "stage-chance-penalty";
      revealPanel.className = `card-stage-panel ${styleClass}`;
      revealPanel.classList.remove("hidden");

      if (card.drawn_ts !== cardFlip.lastDrawnTs) {
        cardFlip.lastDrawnTs = card.drawn_ts;
        cardFlip.shuffling = true;
        if (cardFlip.timer) clearTimeout(cardFlip.timer);
        cardFlip.timer = setTimeout(() => {
          cardFlip.shuffling = false;
          if (latestPollData) renderState(latestPollData);
        }, 800);
      }

      $("race-reveal-shuffling").classList.toggle("hidden", !cardFlip.shuffling);
      $("race-reveal-content").classList.toggle("hidden", cardFlip.shuffling);

      if (!cardFlip.shuffling) {
        $("race-reveal-badge").textContent = isFate
          ? `⚡ 命運降臨（${card.drawer_name}）`
          : card.effect === "stay"
            ? `🍀 奇蹟逃生！機會卡（${card.drawer_name}）`
            : `🍀 答錯！機會卡（${card.drawer_name}）`;
        $("race-reveal-title").textContent = card.title;
        $("race-reveal-desc").textContent = card.desc;
      }
    } else {
      revealPanel.classList.add("hidden");
    }

    // Active question panel
    const qPanel = $("race-question-panel");
    if (race.phase === "question" && race.active_question) {
      qPanel.classList.remove("hidden");
      const q = race.active_question;
      $("race-q-header").textContent = `❓ ${curP ? curP.nickname : ""} 的問題挑戰（${q.category}）`;
      $("race-q-timer").textContent = `剩餘 ${race.question_remaining_seconds.toFixed(1)} 秒`;
      const pct = Math.max(
        0,
        Math.min(100, (race.question_remaining_seconds / race.question_duration) * 100)
      );
      const fill = $("race-q-fill");
      fill.style.width = `${pct}%`;
      fill.classList.toggle("danger", race.question_remaining_seconds <= 5);
      $("race-q-text").textContent = q.question;

      const optBox = $("race-q-options");
      optBox.innerHTML = "";
      q.options.forEach((optText, idx) => {
        const div = document.createElement("div");
        div.className = `opt-card opt-${idx + 1}`;
        div.innerHTML = `<span class="opt-label">${LETTERS[idx]}</span><span>${escapeHtml(optText)}</span>`;
        optBox.appendChild(div);
      });
    } else {
      qPanel.classList.add("hidden");
    }

    // Render board tiles
    const hlSet = new Set();
    if (race.last_event && typeof race.last_event.moved_tile === "number") {
      hlSet.add(race.last_event.moved_tile);
    }
    renderBoardTiles(race, null, hlSet, null);

    // Turn order strip
    const strip = $("race-turn-strip");
    strip.innerHTML = "";
    (race.turn_order || []).forEach((p, idx) => {
      const span = document.createElement("span");
      span.className = `race-turn-pill${idx === race.current_turn_idx ? " active" : ""}`;
      span.innerHTML = `<span class="color-dot" style="background:${p.color};"></span>${escapeHtml(p.nickname)}${p.skip_next ? " ⏸️" : ""}`;
      strip.appendChild(span);
    });

    // Race leaderboard
    const lb = $("race-leaderboard");
    lb.innerHTML = "";
    (race.players || []).forEach((p) => {
      const li = document.createElement("li");
      li.className = "lb-item";
      li.style.padding = "8px 12px";
      li.style.fontSize = "0.95rem";
      li.innerHTML = `
        <span><span class="lb-rank">#${p.rank}</span><span class="color-dot" style="background:${p.color};margin-right:6px;"></span>${escapeHtml(p.nickname)}</span>
        <span class="lb-score">第 ${p.position} 格</span>
      `;
      lb.appendChild(li);
    });

    // Event log ticker (newest on top)
    const logEl = $("race-log-list");
    logEl.innerHTML = "";
    [...(race.logs || [])].reverse().forEach((entry) => {
      const li = document.createElement("li");
      li.textContent = entry.text;
      logEl.appendChild(li);
    });
  }

  function updateMuteButton(muted) {
    audioMuted = Boolean(muted);
    btnToggleMute.textContent = audioMuted ? "🔇 已靜音" : "🔊 音效開";
  }

  async function testAudio() {
    btnTestAudio.disabled = true;
    const orig = btnTestAudio.textContent;
    btnTestAudio.textContent = "🔊 播放中…";
    try {
      const res = await fetch("/api/audio/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sound: "correct" }),
      });
      if (res.ok) {
        btnTestAudio.textContent = "✅ 已送出音效";
      } else {
        btnTestAudio.textContent = "⚠️ 測試失敗";
      }
    } catch (_) {
      setOffline(true);
    } finally {
      setTimeout(() => {
        btnTestAudio.textContent = orig;
        btnTestAudio.disabled = false;
      }, 900);
    }
  }

  async function toggleMute() {
    try {
      const res = await fetch("/api/audio/mute", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ muted: !audioMuted }),
      });
      if (res.ok) {
        const data = await res.json();
        updateMuteButton(data.muted);
      }
    } catch (_) {
      setOffline(true);
    }
  }

  function renderLeaderboard(ulEl, list) {
    ulEl.innerHTML = "";
    if (!list.length) {
      ulEl.innerHTML = `<li class="lb-item"><span class="muted">尚無玩家</span></li>`;
      return;
    }
    list.forEach((p) => {
      const li = document.createElement("li");
      li.className = "lb-item";
      let comboHtml = "";
      if (p.streak >= 2) {
        const hotClass = p.streak >= 3 ? " combo-hot" : "";
        const label = p.streak >= 3 ? `🔥 ${p.streak} 連勝 COMBO` : `🔥 ${p.streak} 連勝`;
        comboHtml = `<span class="combo-badge${hotClass}">${label}</span>`;
      }
      li.innerHTML = `
        <span><span class="lb-rank">#${p.rank}</span>${escapeHtml(p.nickname)}${comboHtml}</span>
        <span class="lb-score">${p.score} 分</span>
      `;
      ulEl.appendChild(li);
    });
  }

  function escapeHtml(str) {
    return String(str)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function renderState(data) {
    latestPollData = data;
    if (typeof data.audio_muted === "boolean") {
      updateMuteButton(data.audio_muted);
    }

    if (raceAnim.busy) {
      return;
    }

    if (!data.has_session) {
      currentSessionId = null;
      raceAnim.sessionId = null;
      raceAnim.lastSeq = null;
      sessionBadge.textContent = "尚無進行中場次";
      viewEmpty.classList.remove("hidden");
      viewLobby.classList.add("hidden");
      viewRound.classList.add("hidden");
      viewLeaderboard.classList.add("hidden");
      viewRace.classList.add("hidden");
      viewFinished.classList.add("hidden");
      return;
    }

    const s = data.session;
    const isRace = s.game_mode === "race";
    currentSessionId = s.id;

    // Trigger step-by-step dice/card animation BEFORE revealing next panel or finish screen
    if (isRace && data.race && data.race.started) {
      if (raceAnim.sessionId !== s.id) {
        raceAnim.sessionId = s.id;
        // If Host opened/refreshed mid-move, still play animation & send move-done!
        if (data.race.phase === "moving" && data.race.last_move) {
          raceAnim.lastSeq = (data.race.move_seq || 1) - 1;
        } else {
          raceAnim.lastSeq = data.race.move_seq || 0;
        }
      }
      if (
        data.race.last_move &&
        (data.race.move_seq || 0) > (raceAnim.lastSeq || 0)
      ) {
        playMoveAnimation(data);
        return;
      }
    }
    const modeLabel = isRace ? "🎲 衝刺大富翁" : "⚡ 經典搶答";
    sessionBadge.textContent = `場次 ${s.id}｜${modeLabel}｜${s.status.toUpperCase()}`;

    viewEmpty.classList.add("hidden");
    viewLobby.classList.toggle("hidden", s.status !== "lobby");
    viewRound.classList.toggle("hidden", isRace || (s.status !== "question" && s.status !== "reveal"));
    viewLeaderboard.classList.toggle("hidden", isRace || s.status !== "reveal");
    viewRace.classList.toggle("hidden", !isRace || s.status !== "playing");
    viewFinished.classList.toggle("hidden", s.status !== "finished");

    if (s.status === "lobby") {
      $("lobby-mode-badge").textContent = modeLabel;
      $("lobby-category").textContent = s.category === "all" ? "全部題庫" : s.category;
      $("lobby-rounds-label").innerHTML = isRace
        ? `終點 <strong>${s.total_rounds}</strong> 格`
        : `共 <strong>${s.total_rounds}</strong> 題`;
      $("lobby-duration").textContent = s.round_duration;
      $("lobby-player-count").textContent = data.total_players;
      $("btn-start-game").textContent = isRace ? "🎲 開始衝刺大富翁！" : "🚀 開始比賽";

      const chips = $("lobby-players");
      chips.innerHTML = "";
      if (!data.leaderboard.length) {
        chips.innerHTML = `<span class="muted">等待玩家掃描 QR Code 加入…</span>`;
      } else {
        data.leaderboard.forEach((p) => {
          const span = document.createElement("span");
          span.className = "chip";
          span.textContent = p.nickname;
          chips.appendChild(span);
        });
      }
      return;
    }

    if (isRace && s.status === "playing" && data.race) {
      renderRaceBoard(data.race);
      return;
    }

    if (s.status === "question" || s.status === "reveal") {
      const q = data.question;
      $("round-counter").textContent = `第 ${s.current_round} / ${s.total_rounds} 題（${q.category}）`;

      const pct = Math.max(0, Math.min(100, (s.remaining_seconds / s.round_duration) * 100));
      const fill = $("timer-fill");
      fill.style.width = `${pct}%`;
      fill.classList.toggle("danger", s.remaining_seconds <= 3 && s.status === "question");
      $("timer-text").textContent =
        s.status === "question" ? `剩餘 ${s.remaining_seconds.toFixed(1)} 秒` : "本題時間到！";

      $("question-text").textContent = q.question;

      const optContainer = $("options-container");
      optContainer.innerHTML = "";
      q.options.forEach((optText, idx) => {
        const choiceNum = idx + 1;
        const div = document.createElement("div");
        div.className = `opt-card opt-${choiceNum}`;
        if (s.status === "reveal") {
          if (choiceNum === q.answer) {
            div.classList.add("opt-correct");
          } else {
            div.classList.add("opt-dim");
          }
        }
        div.innerHTML = `<span class="opt-label">${LETTERS[idx]}</span><span>${escapeHtml(optText)}</span>`;
        optContainer.appendChild(div);
      });

      const expBox = $("explanation-box");
      if (s.status === "reveal" && q.explanation) {
        expBox.innerHTML = `<strong>正解：${LETTERS[q.answer - 1]}</strong> — ${escapeHtml(q.explanation)}`;
        expBox.classList.remove("hidden");
      } else {
        expBox.classList.add("hidden");
      }

      $("answered-summary").textContent = `已鎖定：${data.answered_count} / ${data.total_players} 人`;
      $("answered-names").textContent = data.answered_players.length
        ? data.answered_players.join("、")
        : "";

      const btnNext = $("btn-next-step");
      if (s.status === "question") {
        btnNext.textContent = "提早公布答案";
        btnNext.className = "btn btn-secondary btn-lg";
      } else if (s.current_round < s.total_rounds) {
        btnNext.textContent = "下一題 →";
        btnNext.className = "btn btn-success btn-lg";
      } else {
        btnNext.textContent = "🏆 查看最終冠軍";
        btnNext.className = "btn btn-success btn-lg";
      }

      if (s.status === "reveal") {
        renderLeaderboard($("leaderboard-list"), data.leaderboard.slice(0, 5));
      }
      return;
    }

    if (s.status === "finished") {
      if (isRace && data.race && data.race.started) {
        const champ = data.race.winner || (data.race.players && data.race.players[0]);
        if (champ) {
          $("champion-name").textContent = champ.nickname;
          $("champion-score").textContent = `衝線冠軍！抵達第 ${champ.position} 格`;
        } else {
          $("champion-name").textContent = "無參賽者";
          $("champion-score").textContent = "";
        }
        const finalUl = $("final-leaderboard");
        finalUl.innerHTML = "";
        (data.race.players || []).forEach((p) => {
          const li = document.createElement("li");
          li.className = "lb-item";
          li.innerHTML = `
            <span><span class="lb-rank">#${p.rank}</span><span class="color-dot" style="background:${p.color};margin-right:8px;"></span>${escapeHtml(p.nickname)}</span>
            <span class="lb-score">第 ${p.position} / ${data.race.finish_tile} 格</span>
          `;
          finalUl.appendChild(li);
        });
      } else {
        if (data.leaderboard.length) {
          const champ = data.leaderboard[0];
          $("champion-name").textContent = champ.nickname;
          $("champion-score").textContent = `總分 ${champ.score} 分`;
        } else {
          $("champion-name").textContent = "無參賽者";
          $("champion-score").textContent = "";
        }
        renderLeaderboard($("final-leaderboard"), data.leaderboard);
      }
    }
  }

  async function pollState() {
    try {
      const res = await fetch("/api/state", { cache: "no-store" });
      if (!res.ok) throw new Error("HTTP " + res.status);
      const data = await res.json();
      setOffline(false);
      renderState(data);
    } catch (_) {
      setOffline(true);
    }
  }

  // Event bindings
  btnTestAudio.addEventListener("click", testAudio);
  btnToggleMute.addEventListener("click", toggleMute);
  selMode.addEventListener("change", () => {
    const isRace = selMode.value === "race";
    groupCount.classList.toggle("hidden", isRace);
    groupBoardLength.classList.toggle("hidden", !isRace);
    selDuration.value = isRace ? "20" : "10";
  });
  $("btn-race-host-roll").addEventListener("click", raceHostRoll);
  $("btn-race-skip").addEventListener("click", raceSkipTurn);
  $("btn-race-end").addEventListener("click", raceEndGame);
  $("btn-host-confirm-card").addEventListener("click", raceHostConfirmCard);
  $("btn-toggle-new").addEventListener("click", () => {
    newSessionPanel.classList.toggle("hidden");
  });
  $("btn-empty-create").addEventListener("click", () => {
    newSessionPanel.classList.remove("hidden");
  });
  $("btn-play-again").addEventListener("click", () => {
    newSessionPanel.classList.remove("hidden");
    window.scrollTo({ top: 0, behavior: "smooth" });
  });
  $("btn-create-session").addEventListener("click", createSession);
  $("btn-start-game").addEventListener("click", advanceHost);
  $("btn-next-step").addEventListener("click", advanceHost);

  // Init
  loadCategories();
  loadJoinInfo();
  pollState();
  setInterval(pollState, 600);
})();
