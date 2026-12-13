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
  let lastDiceEventTs = null;
  const selMode = $("sel-mode");
  const selCategory = $("sel-category");
  const selCount = $("sel-count");
  const selDuration = $("sel-duration");
  const groupCount = $("group-count");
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

  function renderRaceBoard(race) {
    const DICE_FACES = ["🎲", "⚀", "⚁", "⚂", "⚃", "⚄", "⚅"];
    const diceBox = $("race-dice-box");
    const rollNum = race.last_roll || 0;
    diceBox.textContent = rollNum >= 1 && rollNum <= 6 ? `${DICE_FACES[rollNum]} ${rollNum}` : "🎲";

    const evTs = race.last_event ? race.last_event.ts : null;
    if (evTs && evTs !== lastDiceEventTs) {
      lastDiceEventTs = evTs;
      diceBox.classList.remove("pop");
      void diceBox.offsetWidth;
      diceBox.classList.add("pop");
    }

    const curP = race.current_turn_player;
    if (curP) {
      const dot = `<span class="color-dot" style="background:${curP.color};"></span>`;
      if (race.phase === "question") {
        $("race-turn-title").innerHTML = `${dot} ${escapeHtml(curP.nickname)} 問題格作答中！`;
        $("race-turn-sub").textContent = "答對獎勵前進 1 格，答錯或超時倒退 2 格！";
      } else {
        $("race-turn-title").innerHTML = `${dot} 輪到 ${escapeHtml(curP.nickname)} 擲骰子！`;
        $("race-turn-sub").textContent = `目前位置：第 ${curP.position} / ${race.finish_tile} 格`;
      }
    }

    $("btn-race-host-roll").disabled = race.phase !== "awaiting_roll";

    // Event banner
    const evCard = $("race-event-card");
    if (race.last_event) {
      const ev = race.last_event;
      evCard.className = "race-event-card";
      if (ev.type === "chance") evCard.classList.add("ev-chance");
      else if (ev.type === "question_result") {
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

    // 31-tile board (0..30)
    const byPos = {};
    (race.players || []).forEach((p) => {
      if (!byPos[p.position]) byPos[p.position] = [];
      byPos[p.position].push(p);
    });

    const boardEl = $("race-board");
    boardEl.innerHTML = "";
    const ICON_MAP = { start: "🚩", finish: "🏁", question: "❓", chance: "🃏", normal: "" };
    (race.board || []).forEach((tile) => {
      const div = document.createElement("div");
      div.className = `race-tile tile-${tile.type}`;
      const tokens = (byPos[tile.index] || [])
        .map(
          (p) =>
            `<span class="race-token" style="background:${p.color};" title="${escapeHtml(p.nickname)}">${escapeHtml(p.nickname.slice(0, 4))}</span>`
        )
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
    if (typeof data.audio_muted === "boolean") {
      updateMuteButton(data.audio_muted);
    }

    if (!data.has_session) {
      currentSessionId = null;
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
        ? `終點 <strong>30</strong> 格`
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
            <span class="lb-score">第 ${p.position} / 30 格</span>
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
    selDuration.value = isRace ? "20" : "10";
  });
  $("btn-race-host-roll").addEventListener("click", raceHostRoll);
  $("btn-race-skip").addEventListener("click", raceSkipTurn);
  $("btn-race-end").addEventListener("click", raceEndGame);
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
