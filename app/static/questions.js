(() => {
  const LETTERS = ["A", "B", "C", "D"];
  const $ = (id) => document.getElementById(id);

  let allQuestions = [];

  function escapeHtml(str) {
    return String(str)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function showFeedback(el, message, isError) {
    el.className = isError ? "error-msg" : "success-msg";
    el.innerHTML = message;
    el.classList.remove("hidden");
  }

  function setAuthed(authed) {
    $("auth-card").classList.toggle("hidden", authed);
    $("admin-area").classList.toggle("hidden", !authed);
    $("btn-logout").classList.toggle("hidden", !authed);
  }

  async function checkAuth() {
    try {
      const res = await fetch("/api/admin/auth", { cache: "no-store" });
      const data = await res.json();
      setAuthed(Boolean(data.authenticated));
      if (data.authenticated) {
        await loadQuestions();
      }
    } catch (_) {
      setAuthed(false);
    }
  }

  async function login() {
    const errEl = $("login-error");
    errEl.classList.add("hidden");
    const password = $("input-password").value;
    try {
      const res = await fetch("/api/admin/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password }),
      });
      const data = await res.json();
      if (!res.ok) {
        errEl.textContent = data.message || "密碼錯誤";
        errEl.classList.remove("hidden");
        return;
      }
      $("input-password").value = "";
      setAuthed(true);
      await loadQuestions();
    } catch (_) {
      errEl.textContent = "連線失敗，請稍後再試";
      errEl.classList.remove("hidden");
    }
  }

  async function logout() {
    await fetch("/api/admin/logout", { method: "POST" });
    setAuthed(false);
  }

  async function loadQuestions() {
    const res = await fetch("/api/admin/questions", { cache: "no-store" });
    if (res.status === 401) {
      setAuthed(false);
      return;
    }
    const data = await res.json();
    allQuestions = data.questions || [];
    $("q-total").textContent = data.total || 0;

    const filterSel = $("filter-category");
    const prevVal = filterSel.value;
    filterSel.innerHTML = `<option value="all">全部分類（${data.total} 題）</option>`;
    for (const [cat, count] of Object.entries(data.categories || {})) {
      const opt = document.createElement("option");
      opt.value = cat;
      opt.textContent = `${cat}（${count} 題）`;
      filterSel.appendChild(opt);
    }
    if ([...filterSel.options].some((o) => o.value === prevVal)) {
      filterSel.value = prevVal;
    }
    renderTable();
  }

  function renderTable() {
    const tbody = $("q-tbody");
    const selectedCat = $("filter-category").value;
    const filtered =
      selectedCat === "all"
        ? allQuestions
        : allQuestions.filter((q) => q.category === selectedCat);

    tbody.innerHTML = "";
    if (!filtered.length) {
      tbody.innerHTML = `<tr><td colspan="3" class="muted">目前沒有題目，請新增或匯入 CSV。</td></tr>`;
      return;
    }

    filtered.forEach((q) => {
      const tr = document.createElement("tr");
      const optsHtml = q.options
        .map((opt, idx) => {
          const isAns = idx + 1 === q.answer;
          return `<div class="${isAns ? "q-opt-ans" : ""}">${LETTERS[idx]}. ${escapeHtml(opt)}${isAns ? " ✓" : ""}</div>`;
        })
        .join("");

      const expHtml = q.explanation
        ? `<div class="muted" style="font-size: 0.85rem; margin-top: 4px;">解析：${escapeHtml(q.explanation)}</div>`
        : "";

      tr.innerHTML = `
        <td><span class="badge">${escapeHtml(q.category)}</span></td>
        <td>
          <div style="font-weight: 700;">${escapeHtml(q.question)}</div>
          <div class="q-opts-preview">${optsHtml}</div>
          ${expHtml}
        </td>
        <td>
          <div class="q-actions">
            <button class="btn btn-secondary btn-sm btn-edit">編輯</button>
            <button class="btn btn-danger btn-sm btn-del">刪除</button>
          </div>
        </td>
      `;

      tr.querySelector(".btn-edit").addEventListener("click", () => startEdit(q));
      tr.querySelector(".btn-del").addEventListener("click", () => deleteQuestion(q));
      tbody.appendChild(tr);
    });
  }

  function startEdit(q) {
    $("edit-qid").value = q.id;
    $("form-title").textContent = "✏️ 編輯題目";
    $("q-category").value = q.category;
    $("q-answer").value = String(q.answer);
    $("q-text").value = q.question;
    $("q-opt-a").value = q.options[0] || "";
    $("q-opt-b").value = q.options[1] || "";
    $("q-opt-c").value = q.options[2] || "";
    $("q-opt-d").value = q.options[3] || "";
    $("q-explanation").value = q.explanation || "";
    $("btn-cancel-edit").classList.remove("hidden");
    $("form-feedback").classList.add("hidden");
    $("form-title").scrollIntoView({ behavior: "smooth", block: "center" });
  }

  function resetForm() {
    $("edit-qid").value = "";
    $("form-title").textContent = "➕ 新增題目";
    $("q-text").value = "";
    $("q-opt-a").value = "";
    $("q-opt-b").value = "";
    $("q-opt-c").value = "";
    $("q-opt-d").value = "";
    $("q-explanation").value = "";
    $("q-answer").value = "1";
    $("btn-cancel-edit").classList.add("hidden");
  }

  async function saveQuestion() {
    const qid = $("edit-qid").value.trim();
    const fb = $("form-feedback");
    const payload = {
      category: $("q-category").value.trim() || "未分類",
      question: $("q-text").value.trim(),
      options: [
        $("q-opt-a").value.trim(),
        $("q-opt-b").value.trim(),
        $("q-opt-c").value.trim(),
        $("q-opt-d").value.trim(),
      ],
      answer: Number($("q-answer").value),
      explanation: $("q-explanation").value.trim(),
    };

    const url = qid ? `/api/admin/questions/${encodeURIComponent(qid)}` : "/api/admin/questions";
    const method = qid ? "PUT" : "POST";

    const res = await fetch(url, {
      method,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      showFeedback(fb, escapeHtml(data.message || "儲存失敗"), true);
      return;
    }

    resetForm();
    showFeedback(fb, qid ? "✅ 題目已更新！" : "✅ 新題目已新增！", false);
    await loadQuestions();
  }

  async function deleteQuestion(q) {
    if (!confirm(`確定要刪除這題嗎？\n\n${q.question}`)) return;
    const res = await fetch(`/api/admin/questions/${encodeURIComponent(q.id)}`, {
      method: "DELETE",
    });
    if (res.ok) {
      if ($("edit-qid").value === q.id) resetForm();
      await loadQuestions();
    }
  }

  async function importCsv() {
    const fileInput = $("input-csv-file");
    const mode = $("sel-import-mode").value;
    const fb = $("csv-feedback");

    if (!fileInput.files || !fileInput.files.length) {
      showFeedback(fb, "請先選擇要上傳的 CSV 檔案！", true);
      return;
    }
    if (mode === "replace" && !confirm("確定要「覆蓋現有題庫」嗎？原本的題目會全部清空並替換成這份 CSV。")) {
      return;
    }

    const formData = new FormData();
    formData.append("file", fileInput.files[0]);
    formData.append("mode", mode);

    const res = await fetch("/api/admin/questions/import", {
      method: "POST",
      body: formData,
    });
    const data = await res.json();
    if (!res.ok) {
      const detail = (data.errors || []).map((e) => `<li>${escapeHtml(e)}</li>`).join("");
      const html = `${escapeHtml(data.message || "匯入失敗")}${detail ? `<ul style="margin-top:6px;padding-left:20px;">${detail}</ul>` : ""}`;
      showFeedback(fb, html, true);
      return;
    }

    fileInput.value = "";
    const modeLabel = mode === "replace" ? "覆蓋匯入" : "追加匯入";
    showFeedback(
      fb,
      `✅ ${modeLabel}成功！本次匯入 <strong>${data.imported}</strong> 題，目前題庫共 <strong>${data.total}</strong> 題。`,
      false
    );
    await loadQuestions();
  }

  // Event listeners
  $("btn-login").addEventListener("click", login);
  $("input-password").addEventListener("keydown", (e) => {
    if (e.key === "Enter") login();
  });
  $("btn-logout").addEventListener("click", logout);
  $("btn-save-q").addEventListener("click", saveQuestion);
  $("btn-cancel-edit").addEventListener("click", resetForm);
  $("btn-import-csv").addEventListener("click", importCsv);
  $("filter-category").addEventListener("change", renderTable);

  checkAuth();
})();
