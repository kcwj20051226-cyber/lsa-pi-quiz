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
  const selCategory = $("sel-category");
  const selCount = $("sel-count");
  const selDuration = $("sel-duration");
  const createError = $("create-error");

  const viewEmpty = $("view-empty");
  const viewLobby = $("view-lobby");
  const viewRound = $("view-round");
  const viewLeaderboard = $("view-leaderboard");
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
      }
    } catch (_) {
      setOffline(true);
    }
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
      viewFinished.classList.add("hidden");
      return;
    }

    const s = data.session;
    currentSessionId = s.id;
    sessionBadge.textContent = `場次 ${s.id}｜${s.status.toUpperCase()}`;

    viewEmpty.classList.add("hidden");
    viewLobby.classList.toggle("hidden", s.status !== "lobby");
    viewRound.classList.toggle("hidden", s.status !== "question" && s.status !== "reveal");
    viewLeaderboard.classList.toggle("hidden", s.status !== "reveal");
    viewFinished.classList.toggle("hidden", s.status !== "finished");

    if (s.status === "lobby") {
      $("lobby-category").textContent = s.category === "all" ? "全部題庫" : s.category;
      $("lobby-rounds").textContent = s.total_rounds;
      $("lobby-duration").textContent = s.round_duration;
      $("lobby-player-count").textContent = data.total_players;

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
