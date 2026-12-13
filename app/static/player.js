(() => {
  const LETTERS = ["A", "B", "C", "D"];
  const STORAGE_KEY = "lsa_quiz_player";

  const $ = (id) => document.getElementById(id);

  let saved = loadSaved();
  let activeSessionId = null;
  let renderedRoundKey = null;
  let submitting = false;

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

  function renderState(data) {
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
    const streakText = me.streak >= 2 ? ` 🔥${me.streak}連勝` : "";
    badge.textContent = `${me.nickname}｜${me.score} 分${streakText}`;
    badge.classList.remove("hidden");

    if (s.status === "lobby") {
      $("lobby-welcome").textContent = `你好，${me.nickname}！`;
      showOnly("p-view-lobby");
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
      $("p-final-score").textContent = `最終總分：${me.score} 分`;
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
  $("input-nickname").addEventListener("keydown", (e) => {
    if (e.key === "Enter") joinGame();
  });

  pollState();
  setInterval(pollState, 600);
})();
