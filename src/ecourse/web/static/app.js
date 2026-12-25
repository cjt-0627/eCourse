const pdfAssetBase = new URL("ui/pdf/", document.currentScript.src).href;
const csrf = document.body.dataset.csrf || "";
const locale = document.body.dataset.locale || "zh-Hant";
const englishMessages = {
  "切換至 EmbedPDF": "Switch to EmbedPDF", "切換至一般 PDF": "Switch to standard PDF",
  "操作處理中，請稍候。": "An operation is already in progress. Please wait.",
  "重新嘗試": "Try again", "校方登入驗證碼": "School verification code", "驗證碼": "Verification code",
  "提交驗證碼": "Submit code", "換一張": "New image", "答案已送出，正在驗證…": "Answer sent. Verifying…",
  "自動辨識未完成，請輸入圖片中的驗證碼。": "Automatic recognition was incomplete. Enter the code shown in the image.",
  "登入完成，資料同步已繼續。": "Signed in. Data sync has resumed.", "正在登入，自動辨識驗證碼中…": "Signing in and recognizing the verification code…",
  "背景同步已停止，請重新啟動 eCourse 後再重試。": "Background sync has stopped. Restart eCourse, then try again.",
  "目前沒有可同步的平台。": "There are no platforms available to sync.", "同步進行中；首次抓取所有課程可能需要幾分鐘…": "Syncing. The first full course fetch may take a few minutes…",
  "同步正在等待驗證碼，請到連接設定完成驗證。": "Sync is waiting for a verification code. Complete verification in Connection settings.", "前往連接設定": "Open Connection settings",
  "同步未完成，請查看系統狀態。": "Sync did not complete. Check System status.", "同步部分完成，部分資料未能更新。": "Sync partially completed; some data could not be updated.", "同步完成。": "Sync complete.",
  "新增手動事件": "Add manual event", "編輯手動事件": "Edit manual event",
  "帳密已更新，正在重新連接平台。": "Credentials updated. Reconnecting platforms.",
  "全選": "Select all", "取消全選": "Deselect all", "下載已選教材": "Download selected",
  "正在載入預覽…": "Loading preview…",
  "這份教材無法直接預覽。請下載原檔或前往原平台。": "No preview is available. Download the original or open the course platform.",
  "預覽載入失敗，請重試。": "Could not load the preview. Please try again.",
  "平台連線已過期，請到連接設定重新登入。": "Your platform session expired. Sign in again in Connection settings.",
  "找不到教材，請更新課程。": "Material not found. Refresh the course.",
  "下載失敗，請稍後再試。": "Download failed. Please try again.",
  "準備下載教材…": "Preparing materials…",
  "教材下載逾時，請稍後再試。": "Material download timed out. Please try again.",
  "請填新項目的名稱。": "Enter a name for the new item.",
  "已經有同名的項目，請直接改那一項，或換一個名稱。": "An item with this name already exists. Edit that one or choose another name.",
  "成績請填數字，例如 83 或 43/50。": "Enter the grade as a number, such as 83 or 43/50.",
  "比重加起來超過 100%，請檢查後再儲存。": "The weights add up to more than 100%. Check them and save again.",
  "資料已變更，請重新整理。": "The data has changed. Reload the page.",
  "請檢查輸入欄位。": "Check the fields you filled in."
};
const tr = message => locale === "en" ? (englishMessages[message] || message) : message;
const pendingWrites = new Set();
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));

function notice(message, error = false) {
  const element = document.querySelector("#notice");
  if (!element) return;
  element.textContent = tr(message);
  element.classList.toggle("error", error);
  element.hidden = false;
}

function saveFlash(message, error = false) {
  try { sessionStorage.setItem("ecourse_flash", JSON.stringify({message, error})); } catch {}
}

try {
  const saved = sessionStorage.getItem("ecourse_flash");
  if (saved) {
    sessionStorage.removeItem("ecourse_flash");
    const flash = JSON.parse(saved);
    notice(flash.message, Boolean(flash.error));
  }
} catch {}

async function api(path, options = {}) {
  const method = options.method || "GET";
  const write = !["GET", "HEAD"].includes(method);
  const key = `${method}:${path}:${options.body || ""}`;
  if (write && pendingWrites.has(key)) throw new Error(tr("操作處理中，請稍候。"));
  if (write) pendingWrites.add(key);
  try {
    const headers = {"Content-Type": "application/json", ...(options.headers || {})};
    if (write) headers["X-CSRF-Token"] = csrf;
    const response = await fetch(path, {...options, method, headers});
    let body = {};
    try { body = await response.json(); } catch {}
    if (!response.ok) {
      const detail = typeof body.detail === "string" ? body.detail : "";
      throw new Error(body.message || detail || `操作失敗（HTTP ${response.status}），請稍後再試。`);
    }
    return body.data;
  } finally {
    if (write) pendingWrites.delete(key);
  }
}

async function withForm(form, operation) {
  const button = form.querySelector("button[type=submit]");
  if (button?.disabled) return;
  if (button) button.disabled = true;
  try { return await operation(); }
  finally { if (button) button.disabled = false; }
}

const attemptTokens = new Map();
const challengeBox = platform => document.querySelector(`[data-challenge-platform="${CSS.escape(platform)}"]`);
function challengeText(platform, text) {
  const box = challengeBox(platform);
  if (!box) return;
  box.replaceChildren();
  const paragraph = document.createElement("p");
  paragraph.textContent = text;
  box.append(paragraph);
}

function retryChallenge(platform) {
  const box = challengeBox(platform);
  if (!box || !platform) return;
  const button = document.createElement("button");
  button.textContent = tr("重新嘗試");
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      const result = await api(`/api/v1/connections/${platform}/retry`, {method: "POST", body: "{}"});
      await beginAttempt(result.attempt_id, platform);
    } catch (error) {
      notice(error.message, true);
    } finally {
      button.disabled = false;
    }
  });
  box.append(button);
}

function renderChallenge(attemptId, platform) {
  const box = challengeBox(platform);
  if (!box) return;
  box.replaceChildren();
  const image = document.createElement("img");
  image.src = `/api/v1/login-attempts/${encodeURIComponent(attemptId)}/challenge-image`;
  image.alt = tr("校方登入驗證碼");
  image.className = "captcha";
  const form = document.createElement("form");
  const label = document.createElement("label");
  label.textContent = tr("驗證碼");
  const input = document.createElement("input");
  input.required = true;
  input.autocomplete = "off";
  label.append(input);
  const submit = document.createElement("button");
  submit.type = "submit";
  submit.textContent = tr("提交驗證碼");
  const refresh = document.createElement("button");
  refresh.type = "button";
  refresh.className = "secondary";
  refresh.textContent = tr("換一張");
  refresh.addEventListener("click", async () => {
    refresh.disabled = true;
    try {
      await api(`/api/v1/login-attempts/${encodeURIComponent(attemptId)}/refresh`, {method: "POST", body: "{}"});
      await beginAttempt(attemptId, platform);
    } catch (error) { notice(error.message, true); }
    finally { refresh.disabled = false; }
  });
  form.append(label, submit, refresh);
  form.addEventListener("submit", event => {
    event.preventDefault();
    withForm(form, async () => {
      try {
        await api(`/api/v1/login-attempts/${encodeURIComponent(attemptId)}/answer`, {method: "POST", body: JSON.stringify({answer: input.value, request_id: crypto.randomUUID()})});
        challengeText(platform, tr("答案已送出，正在驗證…"));
        await delay(1200);
        await beginAttempt(attemptId, platform);
      } catch (error) { notice(error.message, true); }
    });
  });
  box.append(image, form);
}

async function beginAttempt(attemptId, platform) {
  const token = Symbol(platform);
  attemptTokens.set(platform, token);
  return watchAttempt(attemptId, platform, token);
}

async function watchAttempt(attemptId, platform, token) {
  if (!attemptId || !challengeBox(platform)) return;
  try {
    while (true) {
      if (attemptTokens.get(platform) !== token) return;
      const attempt = await api(`/api/v1/login-attempts/${encodeURIComponent(attemptId)}`);
      if (attemptTokens.get(platform) !== token) return;
      if (attempt.worker_available === false && ["queued", "authenticating", "challenge_required"].includes(attempt.state)) {
        challengeText(platform, tr("背景同步已停止，請重新啟動 eCourse 後再重試。"));
        return;
      }
      if (attempt.state === "challenge_required") {
        renderChallenge(attemptId, platform);
        const box = challengeBox(platform);
        const hint = document.createElement("p");
        hint.className = "fine";
        hint.textContent = tr("自動辨識未完成，請輸入圖片中的驗證碼。");
        box?.prepend(hint);
        return;
      }
      if (["connected", "succeeded", "complete"].includes(attempt.state)) {
        saveFlash(tr("登入完成，資料同步已繼續。"));
        location.reload();
        return;
      }
      if (["failed", "credentials_invalid", "expired"].includes(attempt.state)) {
        challengeText(platform, `登入未完成：${attempt.error_code || attempt.state}`);
        retryChallenge(platform);
        return;
      }
      challengeText(platform, tr("正在登入，自動辨識驗證碼中…"));
      await delay(1500);
    }
  } catch (error) {
    if (attemptTokens.get(platform) !== token) return;
    challengeText(platform, error.message);
    retryChallenge(platform);
  }
}

async function watchSync(jobs) {
  const page = pageController;
  if (!jobs.length) { notice("目前沒有可同步的平台。", true); return; }
  const startedAt = Date.now();
  notice("同步進行中；首次抓取所有課程可能需要幾分鐘…");
  while (true) {
    let states;
    try {
      states = await Promise.all(jobs.map(job => api(`/api/v1/sync/jobs/${encodeURIComponent(job.id)}`)));
    } catch (error) {
      notice(error.message, true);
      throw error;
    }
    if (page.signal.aborted) return;
    if (states.some(job => job.state === "waiting_user")) {
      notice("同步正在等待驗證碼，請到連接設定完成驗證。", true);
      const link = document.createElement("a");
      link.href = "/settings/connections";
      link.textContent = tr("前往連接設定");
      link.className = "button secondary";
      document.querySelector("#notice")?.append(" ", link);
      return;
    }
    if (states.every(job => ["succeeded", "partial", "failed", "cancelled"].includes(job.state))) {
      const partial = states.some(job => job.state === "partial");
      const failed = states.some(job => ["failed", "cancelled"].includes(job.state));
      saveFlash(failed ? "同步未完成，請查看系統狀態。" : partial ? "同步部分完成，部分資料未能更新。" : "同步完成。", failed || partial);
      location.reload();
      return;
    }
    const elapsed = Math.max(1, Math.floor((Date.now() - startedAt) / 1000));
    const percents = states.map(job => Number(job.progress?.percent ?? (["succeeded", "partial", "failed", "cancelled"].includes(job.state) ? 100 : 0)));
    const avg = percents.length ? Math.round(percents.reduce((sum, n) => sum + n, 0) / percents.length) : 0;
    notice(avg > 0 ? `同步進行中（${avg}% · 已過 ${elapsed} 秒）；可離開此頁，背景仍會繼續。` : `同步進行中（已過 ${elapsed} 秒）；可離開此頁，背景仍會繼續。`);
    await delay(1000);
  }
}

const login = document.querySelector("#login-form");
const setup = document.querySelector("#setup-form");
setup?.addEventListener("submit", event => {
  event.preventDefault();
  withForm(setup, async () => {
    const error = document.querySelector("#setup-error");
    error.textContent = "";
    try {
      await api("/api/v1/setup", {method: "POST", body: JSON.stringify(Object.fromEntries(new FormData(setup)))});
      location.reload();
    } catch (reason) { error.textContent = reason.message; }
  });
});
const EXP_PROGRESS_K = 2.5;
const EXP_PROGRESS_DENOM = Math.expm1(EXP_PROGRESS_K);
// Normalized exponential ease-in: f(x) = (e^(k*x) - 1) / (e^k - 1), slower early and faster near 100%.
function expProgress(rawPercent, done = false) {
  if (done) return 100;
  const x = Math.max(0, Math.min(1, Number(rawPercent || 0) / 100));
  if (x <= 0) return 0;
  if (x >= 1) return 100;
  return Math.min(99, Math.max(1, Math.round((Math.expm1(EXP_PROGRESS_K * x) / EXP_PROGRESS_DENOM) * 100)));
}

function renderLoginProgress(box, rawPercent, label, done = false) {
  let wrap = box.querySelector(".login-progress");
  if (!wrap) {
    box.replaceChildren();
    wrap = document.createElement("div");
    wrap.className = "login-progress";
    const head = document.createElement("div");
    head.className = "login-progress-head";
    const text = document.createElement("span");
    text.dataset.role = "label";
    const pct = document.createElement("strong");
    pct.dataset.role = "percent";
    head.append(text, pct);
    const bar = document.createElement("progress");
    bar.className = "sync-progress";
    bar.max = 100;
    wrap.append(head, bar);
    box.append(wrap);
  }
  const value = expProgress(rawPercent, done);
  const textEl = wrap.querySelector('[data-role="label"]');
  const pctEl = wrap.querySelector('[data-role="percent"]');
  const barEl = wrap.querySelector("progress");
  if (textEl) textEl.textContent = label;
  if (pctEl) pctEl.textContent = `${value}%`;
  if (barEl) {
    barEl.value = value;
    barEl.classList.toggle("is-done", done);
  }
}

async function watchSchoolLogin(initialRaw = 10) {
  const box = document.querySelector("#login-challenge");
  let raw = initialRaw;
  let authTicks = 0;
  if (box) renderLoginProgress(box, raw, "等待背景服務開始驗證…");
  while (box) {
    const state = await api("/api/v1/auth/school/status");
    if (state.state === "succeeded") {
      renderLoginProgress(box, 100, "驗證成功，正在進入系統…", true);
      await api("/api/v1/auth/school/complete", {method: "POST", body: "{}"});
      location.href = "/courses";
      return;
    }
    if (state.state === "challenge_required") {
      box.replaceChildren();
      const hint = document.createElement("p");
      hint.textContent = "請輸入校方驗證碼。";
      const image = document.createElement("img");
      image.src = "/api/v1/auth/school/challenge-image";
      image.alt = "校方登入驗證碼";
      image.className = "captcha";
      const form = document.createElement("form");
      const input = document.createElement("input");
      input.required = true;
      input.autocomplete = "off";
      input.setAttribute("aria-label", "驗證碼");
      const submit = document.createElement("button");
      submit.type = "submit";
      submit.textContent = "送出驗證碼";
      form.append(input, submit);
      form.addEventListener("submit", event => {
        event.preventDefault();
        withForm(form, async () => {
          try {
            await api("/api/v1/auth/school/challenge-answer", {method: "POST", body: JSON.stringify({answer: input.value, request_id: crypto.randomUUID()})});
            renderLoginProgress(box, 68, "正在驗證送出的驗證碼…");
            await watchSchoolLogin(68);
          } catch (error) { box.textContent = error.message; }
        });
      });
      box.append(hint, image, form);
      return;
    }
    if (["failed", "credentials_invalid", "expired"].includes(state.state)) {
      box.replaceChildren();
      throw new Error("登入資料不正確或校方暫時無法驗證。");
    }
    if (state.state === "authenticating") {
      authTicks += 1;
      raw = raw < 35 ? 35 : raw < 94 ? Math.min(94, raw + 6) : Math.min(98, raw + (98 - raw) * 0.25);
      renderLoginProgress(box, raw, "正在連線校務系統並自動辨識驗證碼…");
    } else {
      raw = Math.min(28, raw + 4);
      renderLoginProgress(box, raw, "等待背景服務開始驗證…");
    }
    await delay(500);
  }
}
login?.addEventListener("submit", event => {
  event.preventDefault();
  withForm(login, async () => {
    const error = document.querySelector("#login-error");
    error.textContent = "";
    try {
      const result = await api("/api/v1/auth/login", {method: "POST", body: JSON.stringify(Object.fromEntries(new FormData(login)))});
      if (result.signed_in) location.href = "/";
      else await watchSchoolLogin();
    } catch (reason) { error.textContent = reason.message; }
  });
});

function taipeiInput(iso) {
  if (!iso) return "";
  const parts = new Intl.DateTimeFormat("en-CA", {timeZone: "Asia/Taipei", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23"}).formatToParts(new Date(iso));
  const get = type => parts.find(part => part.type === type)?.value;
  return `${get("year")}-${get("month")}-${get("day")}T${get("hour")}:${get("minute")}`;
}

document.addEventListener("click", async event => {
  const button = event.target.closest("[data-action]");
  if (!button || button.disabled) return;
  const action = button.dataset.action;
  if (action === "edit-event") {
    const form = document.querySelector("#event-form");
    form.dataset.id = button.dataset.id;
    form.elements.title.value = button.dataset.title;
    form.elements.date_precision.value = button.dataset.precision;
    form.elements.starts_at.value = taipeiInput(button.dataset.starts);
    form.elements.event_date.value = button.dataset.date;
    document.querySelector("#event-dialog h2").textContent = tr("編輯手動事件");
    document.querySelector("#event-dialog").showModal();
    return;
  }
  if (action === "open-delete-account") {
    const dialog = document.querySelector("#delete-account-dialog");
    const confirmBox = document.querySelector("#delete-account-confirm");
    const confirmButton = document.querySelector("#confirm-delete-account");
    dialog.querySelector("#delete-account-error").hidden = true;
    if (confirmBox) confirmBox.checked = false;
    if (confirmButton) confirmButton.disabled = true;
    dialog?.showModal();
    return;
  }
  if (action === "confirm-delete-account") {
    const dialog = button.closest("dialog");
    const box = dialog.querySelector("#delete-account-confirm");
    const error = dialog.querySelector("#delete-account-error");
    if (!dialog.open || !box.checked || box.disabled) return;
    error.hidden = true;
    box.disabled = button.disabled = true;
    try {
      const result = await api("/api/v1/auth/account", {method: "DELETE"});
      if (!result?.deleted) throw new Error(tr("無法完成請求。"));
      location.replace("/login");
    } catch (reason) {
      error.textContent = reason.message;
      error.hidden = false;
      box.disabled = false;
      button.disabled = !box.checked;
    }
    return;
  }
  button.disabled = true;
  try {
    if (action === "logout") { await api("/api/v1/auth/logout", {method: "POST", body: "{}"}); location.href = "/login"; }
    else if (action === "sync") await watchSync(await api("/api/v1/sync", {method: "POST", body: "{}"}));
    else if (action === "connect" || action === "retry-connect") {
      const platform = button.dataset.platform;
      const result = action === "connect" ? await api(`/api/v1/connections/${platform}/connect`, {method: "POST", body: JSON.stringify({credential_id: button.dataset.credential})}) : await api(`/api/v1/connections/${platform}/retry`, {method: "POST", body: "{}"});
      await beginAttempt(result.attempt_id, platform);
    } else if (action === "course-none") {
      const sources = button.querySelectorAll("[data-none-source]");
      for (const source of sources) {
        await api(`/api/v1/courses/${encodeURIComponent(button.dataset.course)}/selection`, {method: "PUT", body: JSON.stringify({source_id: source.dataset.noneSource, selection_state: "disabled", expected_version: Number(source.dataset.version)})});
      }
      location.reload();
    } else if (action === "course-selection") { await api(`/api/v1/courses/${encodeURIComponent(button.dataset.course)}/selection`, {method: "PUT", body: JSON.stringify({source_id: button.dataset.source, selection_state: button.dataset.state, expected_version: Number(button.dataset.version)})}); location.assign(`/courses/${encodeURIComponent(button.dataset.course)}`); }
    else if (action === "delete-event" && confirm("確定刪除這個手動事件？")) { await api(`/api/v1/manual-events/${encodeURIComponent(button.dataset.id)}`, {method: "DELETE"}); location.reload(); }
    else if (action === "disconnect" && confirm(`確定解除 ${button.dataset.platform} 連接？`)) { await api(`/api/v1/connections/${button.dataset.platform}`, {method: "DELETE"}); location.reload(); }
  } catch (error) { notice(error.message, true); }
  finally { button.disabled = false; }
});

let pageController;
function bindPage() {
  pageController?.abort();
  pageController = new AbortController();
  attemptTokens.clear();
  document.querySelectorAll("[data-dialog]").forEach(button => button.addEventListener("click", () => {
    const dialog = document.getElementById(button.dataset.dialog);
    const form = dialog.querySelector("form");
    form?.reset();
    if (form) delete form.dataset.id;
    const heading = dialog.querySelector("h2");
    if (heading) heading.textContent = tr("新增手動事件");
    dialog.showModal();
  }));
  document.querySelectorAll("[data-close]").forEach(button => button.addEventListener("click", () => button.closest("dialog").close()));
  const deleteAccountConfirm = document.querySelector("#delete-account-confirm");
  const confirmDeleteAccountButton = document.querySelector("#confirm-delete-account");
  deleteAccountConfirm?.addEventListener("change", () => {
    if (confirmDeleteAccountButton) confirmDeleteAccountButton.disabled = !deleteAccountConfirm.checked;
  });

  const credentials = document.querySelector("#credentials-form");
  credentials?.addEventListener("submit", event => {
    event.preventDefault();
    withForm(credentials, async () => {
      try {
        const saved = await api("/api/v1/settings/credentials", {method: "PUT", body: JSON.stringify(Object.fromEntries(new FormData(credentials)))});
        credentials.reset();
        const attempts = Object.entries(saved.attempts || {});
        notice("帳密已更新，正在重新連接平台。");
        await Promise.all(attempts.map(([platform, result]) => beginAttempt(result.attempt_id, platform)));
      } catch (error) { notice(error.message, true); }
    });
  });

  const eventForm = document.querySelector("#event-form");
  eventForm?.addEventListener("submit", event => {
    event.preventDefault();
    withForm(eventForm, async () => {
      const raw = Object.fromEntries(new FormData(eventForm));
      const body = {title: raw.title, kind: "exam", date_precision: raw.date_precision, starts_at: raw.starts_at ? `${raw.starts_at}:00+08:00` : null, event_date: raw.event_date || null};
      try {
        const id = eventForm.dataset.id;
        await api(id ? `/api/v1/manual-events/${encodeURIComponent(id)}` : "/api/v1/manual-events", {method: id ? "PATCH" : "POST", body: JSON.stringify(body)});
        location.reload();
      } catch (error) { notice(error.message, true); }
    });
  });

  const language = document.querySelector("#language-form");
  language?.querySelectorAll('[name="locale"]').forEach(input => input.addEventListener("change", async () => {
    if (!input.checked) return;
    input.disabled = true;
    try {
      await api("/api/v1/settings/language", {method: "PUT", body: JSON.stringify({locale: input.value})});
      location.reload();
    } catch (error) {
      input.disabled = false;
      notice(error.message, true);
    }
  }));

  const search = document.querySelector("#todo-search"), status = document.querySelector("#todo-status"), course = document.querySelector("#todo-course"), filterEmpty = document.querySelector("#todo-filter-empty");
  // "待處理": unsubmitted, unknown, or manually created — excludes overdue.
  const OPEN_TODO_STATES = new Set(["unknown", "manual", "unsubmitted"]);
  function filterTodos() {
    const query = (search?.value || "").trim().toLocaleLowerCase();
    const todos = document.querySelectorAll(".todo");
    let visible = 0;
    todos.forEach(element => {
      const matches = element.dataset.search.toLocaleLowerCase().includes(query) && (!status?.value || (status.value === "open" ? OPEN_TODO_STATES.has(element.dataset.status) : element.dataset.status === status.value)) && (!course?.value || element.dataset.course === course.value);
      element.hidden = !matches;
      // :first-of-type can't see the filter, so mark the first visible row ourselves.
      element.classList.toggle("first-visible", matches && visible === 0);
      if (matches) visible += 1;
    });
    if (filterEmpty) {
      if (!todos.length) filterEmpty.hidden = true;
      else filterEmpty.hidden = visible !== 0;
    }
  }
  search?.addEventListener("input", filterTodos); status?.addEventListener("change", filterTodos); course?.addEventListener("change", filterTodos);
  const requestedCourse = new URLSearchParams(location.search).get("course");
  if (course && requestedCourse && [...course.options].some(option => option.value === requestedCourse)) { course.value = requestedCourse; }
  // Deep links to one item or course must not be hidden by the default filter.
  if (status && (requestedCourse || new URLSearchParams(location.search).get("item") || new URLSearchParams(location.search).get("manual"))) status.value = "";
  filterTodos();
  document.querySelectorAll(".connection[data-attempt]").forEach(row => { const platform=row.querySelector("[data-platform]")?.dataset.platform;if(row.dataset.attempt&&platform)beginAttempt(row.dataset.attempt,platform); });
  const targetParams = new URLSearchParams(location.search), targetId = targetParams.get("item") || targetParams.get("manual");
  if (targetId) { const target = document.querySelector(`[data-id="${CSS.escape(targetId)}"]`)?.closest(".todo"); if (target) { target.classList.add("targeted"); target.scrollIntoView({block: "center"}); } }

  // Pointer events support both touch and mouse without making course links natively draggable.
  const courseGrid = document.querySelector('[data-course-grid]');
  if (courseGrid) {
    const key = `ecourse.course-order.v1:${courseGrid.dataset.owner}`;
    const cards = () => [...courseGrid.querySelectorAll('[data-course-id]')];
    const status = document.querySelector('[data-sort-status]');
    const syncOrderCookie = ids => {
      try {
        const encoded = encodeURIComponent(JSON.stringify({owner: courseGrid.dataset.owner, ids}));
        if (encoded.length <= 3800) {
          document.cookie = `ecourse_course_order=${encoded}; Path=/courses; Max-Age=31536000; SameSite=Lax${location.protocol === 'https:' ? '; Secure' : ''}`;
        }
      } catch {}
    };
    const overviewLane = document.createElement('div');
    overviewLane.dataset.courseLane = 'overview';
    courseGrid.append(overviewLane);
    const rank = new Map();
    function rememberOrder(ids) {
      rank.clear();
      for (const id of ids) if (typeof id === 'string' && !rank.has(id)) rank.set(id, rank.size);
    }
    try {
      const saved = JSON.parse(localStorage.getItem(key) || '[]');
      if (Array.isArray(saved) && saved.length) {
        syncOrderCookie(saved);
        rememberOrder(saved);
      }
    } catch {}
    function placeCards(rows, overview) {
      const position = card => rank.get(card.dataset.courseId) ?? Infinity;
      for (const card of rows.sort((a, b) => position(a) - position(b))) {
        const lane = overview ? overviewLane : courseGrid.querySelector(`[data-course-lane="${card.dataset.platform}"]`);
        lane.append(card);
      }
    }
    let showingOverview;
    const save = card => {
      const rows = cards();
      const ids = rows.map(row => row.dataset.courseId);
      rememberOrder(ids);
      syncOrderCookie(ids);
      try {
        localStorage.setItem(key, JSON.stringify(ids));
        status.textContent = locale === 'en' ? `Order saved · ${rows.indexOf(card) + 1} / ${rows.length}` : `排序已儲存 · 第 ${rows.indexOf(card) + 1} / ${rows.length} 門`;
      } catch {
        status.textContent = locale === 'en' ? 'Order changed. Browser storage is unavailable; reloading will reset it.' : '排序已調整，但瀏覽器無法儲存，重新整理後會還原。';
      }
    };
    const columns = [...courseGrid.querySelectorAll('[data-column]')];
    const editPlatforms = document.querySelector('[data-edit-platforms]');
    const toolbar = document.querySelector('.course-toolbar');
    let editing = false;
    const refreshBoard = () => {
      const rows = cards();
      const configured = rows.filter(card => card.dataset.platform !== 'pending').length;
      toolbar.querySelector('[data-progress]').textContent = configured;
      const busy = rows.some(card => card.ariaBusy === 'true');
      const complete = configured === rows.length && !busy;
      const overview = complete && !editing;
      if (showingOverview !== overview) {
        placeCards(rows, overview);
        showingOverview = overview;
      }
      for (const column of columns) {
        const count = column.querySelectorAll('[data-course-id]').length;
        column.querySelector('[data-count]').textContent = count;
      }
      courseGrid.toggleAttribute('data-overview', overview);
      toolbar.hidden = overview;
      editPlatforms.hidden = !complete && !editing;
      editPlatforms.disabled = busy;
      editPlatforms.setAttribute('aria-expanded', String(editing));
      editPlatforms.textContent = editing ? (locale === 'en' ? 'Done' : '完成設定')
        : (locale === 'en' ? 'Edit platforms' : '設定課程平台');
      if (overview) status.textContent = '';

    };
    editPlatforms.addEventListener('click', () => {
      editing = !editing;
      refreshBoard();
    });
    refreshBoard();
    function restorePosition({card, lane, original}) {
      // Other cards may have left the lane during a concurrent save.
      const next = original.slice(original.indexOf(card) + 1).find(row => row.parentElement === lane);
      lane.insertBefore(card, next ?? null);
    }
    function boardError(card, message) {
      card.querySelector('.assignment-error')?.remove();
      const error = document.createElement('p');
      error.className = 'assignment-error';
      error.setAttribute('role', 'alert');
      error.textContent = message;
      card.append(error);
    }
    async function assign(card, choice, drop = null) {
      if (card.ariaBusy === 'true' || choice.getAttribute('aria-pressed') === 'true') return;
      const platform = choice.dataset.choice;
      const target = courseGrid.querySelector(`[data-course-lane="${platform}"]`);
      const lane = card.parentElement;
      const previous = drop || {card, lane, original: [...lane.children]};
      const previousPlatform = card.dataset.platform;
      const selected = card.querySelector('[data-choice][aria-pressed=true]');
      const keepFocus = document.activeElement === choice && choice.matches(':focus-visible');
      const display = (value, pressed) => {
        card.dataset.platform = value;
        card.classList.toggle('needs-selection', value === 'pending');
        for (const button of card.querySelectorAll('[data-choice]')) {
          button.setAttribute('aria-pressed', String(button === pressed));
        }
        if (keepFocus) choice.focus({preventScroll: true});
        refreshBoard();
      };
      card.querySelector('.assignment-error')?.remove();
      card.ariaBusy = 'true';
      target.insertBefore(card, drop?.before ?? null);
      display(platform, choice);
      try {
        const result = await api(`/api/v1/courses/${encodeURIComponent(card.dataset.courseId)}/selection`, {
          method: 'PUT', body: JSON.stringify({
            source_id: choice.dataset.source,
            selection_state: platform === 'disabled' ? 'none' : 'selected',
            expected_version: Number(choice.dataset.version)
          })
        });
        for (const button of card.querySelectorAll('[data-choice]')) {
          button.dataset.version = result.source_versions[button.dataset.source];
        }
        if (!courseGrid.isConnected) return;
        save(card);
        status.textContent = card.querySelector('h2').textContent + ' → ' + choice.textContent;
      } catch (error) {
        restorePosition(previous);
        display(previousPlatform, selected);
        boardError(card, (locale === 'en' ? 'Could not save. ' : '未能儲存。') + error.message);
      } finally {
        card.ariaBusy = 'false';
        refreshBoard();
      }
    }
    courseGrid.addEventListener('click', event => {
      const choice = event.target.closest('[data-choice]');
      if (choice) assign(choice.closest('[data-course-id]'), choice);
    });
    // Touch users can scroll on the card or drag directly from the grip.
    const HOLD_MS = 380, SLOP = 8;
    let press = null, drag = null, suppressClick = false;
    const clearPress = () => { if (press) { clearTimeout(press.timer); press.card.classList.remove('pressing'); press = null; } };
    const follow = event => {
      drag.card.style.transform = 'none';
      const r = drag.card.getBoundingClientRect();
      drag.card.style.transform = `translate(${event.clientX - drag.dx - r.left}px, ${event.clientY - drag.dy - r.top}px)`;
    };
    courseGrid.addEventListener('keydown', event => {
      const link = event.target.closest('.course-tile-link');
      if (!link || !event.altKey) return;
      if (!['ArrowLeft','ArrowUp','ArrowRight','ArrowDown','Home','End'].includes(event.key)) return;
      event.preventDefault();
      const card = link.closest('[data-course-id]');
      const lane = card.closest('[data-course-lane]');
      const rows = [...lane.querySelectorAll('[data-course-id]')], index = rows.indexOf(card);
      const target = event.key === 'Home' ? 0 : event.key === 'End' ? rows.length - 1 : index + (['ArrowLeft','ArrowUp'].includes(event.key) ? -1 : 1);
      if (target < 0 || target >= rows.length || target === index) return;
      lane.insertBefore(card, target > index ? rows[target].nextSibling : rows[target]);
      link.focus(); save(card);
    });
    courseGrid.addEventListener('pointerdown', event => {
      if (!drag) suppressClick = false;
      const card = event.target.closest('[data-course-id]');
      if (!card || card.ariaBusy === 'true' || event.button !== 0 || drag || press) return;
      card.classList.add('pressing');
      press = {card, id: event.pointerId, x: event.clientX, y: event.clientY, lift: () => {
        clearTimeout(press.timer);
        const p = press; press = null;
        const r = p.card.getBoundingClientRect();
        p.card.classList.remove('pressing'); p.card.classList.add('sorting');
        drag = {card: p.card, id: p.id, lane: p.card.closest('[data-course-lane]'), original: [...p.card.closest('[data-course-lane]').querySelectorAll('[data-course-id]')], dx: p.x - r.left, dy: p.y - r.top, moved: false};
        suppressClick = true;
        try { courseGrid.setPointerCapture(p.id); } catch {}
        navigator.vibrate?.(12);
      }};
      if (!event.target.closest('button')) press.timer = setTimeout(press.lift, HOLD_MS);
      if (event.target.closest('.course-grip')) press.lift();
    });
    function locateDrop(event) {
      const hit = document.elementFromPoint(event.clientX, event.clientY);
      if (drag.lane === overviewLane) return hit?.closest('[data-course-id]');
      const column = hit?.closest('[data-column]');
      const platform = column?.dataset.column;
      const choices = [...drag.card.querySelectorAll('[data-choice]')].filter(button => button.dataset.choice === platform);
      drag.choice = choices.length === 1 ? choices[0] : null;
      drag.outside = column !== drag.lane.parentElement;
      for (const lane of columns) lane.classList.toggle('drop-ready', lane === column && drag.outside && !!drag.choice);
      const target = hit?.closest('[data-course-id]');
      drag.before = null;
      if (drag.outside && target && target.closest('[data-column]') === column) {
        const rect = target.getBoundingClientRect();
        drag.before = event.clientY < rect.top + rect.height / 2 ? target : target.nextElementSibling;
      }
      return target;
    }
    // A fast pointer can leave the board before the first movement is delivered.
    const pointerOptions = {signal: pageController.signal};
    document.addEventListener('pointermove', event => {
      if (press && event.pointerId === press.id && Math.hypot(event.clientX - press.x, event.clientY - press.y) > SLOP) {
        if (event.pointerType === 'mouse') press.lift();
        else clearPress();
      }
      if (!drag || event.pointerId !== drag.id) return;
      drag.moved = true;
      if (event.clientY > window.innerHeight - 65) window.scrollBy(0, 18);
      if (event.clientY < 65) window.scrollBy(0, -18);
      const target = locateDrop(event);
      if (target && target !== drag.card && target.closest('[data-course-lane]') === drag.lane) {
        const rows = [...drag.lane.querySelectorAll('[data-course-id]')];
        drag.lane.insertBefore(drag.card, rows.indexOf(target) > rows.indexOf(drag.card) ? target.nextSibling : target);
      }
      follow(event);
    }, pointerOptions);
    function finish(event, cancel = false) {
      if (press?.id === event.pointerId) clearPress();
      if (!drag || event.pointerId !== drag.id) return;
      if (!cancel && drag.moved) locateDrop(event);
      const current = drag; drag = null;
      for (const lane of columns) lane.classList.remove('drop-ready');
      current.card.classList.remove('sorting');
      current.card.style.transform = '';
      if (courseGrid.hasPointerCapture(current.id)) courseGrid.releasePointerCapture(current.id);
      if (cancel || (current.outside && !current.choice)) {
        restorePosition(current);
        if (!cancel) boardError(current.card, locale === 'en' ? 'Drop on an available platform.' : '請拖到這門課可用的平台欄位。');
      } else if (current.moved) {
        if (current.outside) assign(current.card, current.choice, current);
        else save(current.card);
      }
      setTimeout(() => { suppressClick = false; }, 60);
    }
    document.addEventListener('pointerup', event => finish(event), pointerOptions);
    document.addEventListener('pointercancel', event => finish(event, true), pointerOptions);
    courseGrid.addEventListener('lostpointercapture', event => {
      if (event.target === courseGrid) finish(event, true);
    });
    // Block page scroll once a card is lifted; before that, scrolling cancels the press.
    courseGrid.addEventListener('touchmove', event => { if (drag) event.preventDefault(); }, {passive: false});
    courseGrid.addEventListener('contextmenu', event => { if (press || drag) event.preventDefault(); });
    courseGrid.addEventListener('dragstart', event => event.preventDefault());
    courseGrid.addEventListener('click', event => { if (suppressClick) { event.preventDefault(); event.stopPropagation(); } }, true);
  }

  const materialsPanel = document.querySelector("#materials[data-course-id]");
  if (materialsPanel) {
    const courseId = materialsPanel.dataset.courseId;
    const enterButton = materialsPanel.querySelector('[data-material-action="enter-select"]');
    const toolbar = materialsPanel.querySelector("[data-material-toolbar]");
    const countLabel = materialsPanel.querySelector("[data-material-count]");
    const toggleAllButton = materialsPanel.querySelector('[data-material-action="toggle-all"]');
    const downloadButton = materialsPanel.querySelector('[data-material-action="download-selected"]');
    const exitButton = materialsPanel.querySelector('[data-material-action="exit-select"]');
    const rows = [...materialsPanel.querySelectorAll(".resource-row[data-material-id]")];

    const selected = new Set();
    let selecting = false;
    let downloading = false;
    let anchorIndex = null;

    const formatCount = n => locale === "en" ? `${n} selected` : `已選取 ${n} 項`;
    const formatProgress = (done, total) => locale === "en" ? `Downloading (${done}/${total})…` : `正在打包教材 (${done}/${total})…`;
    const formatSuccess = (downloaded, skipped) => {
      if (locale === "en") {
        return skipped > 0
          ? `Started downloading ${downloaded} materials (${skipped} could not be downloaded directly; details included).`
          : `Started downloading ${downloaded} material${downloaded === 1 ? "" : "s"}.`;
      }
      return skipped > 0
        ? `已開始下載 ${downloaded} 份教材，另有 ${skipped} 份無法直接下載（已附說明）。`
        : `已開始下載 ${downloaded} 份教材。`;
    };

    function syncSelectionUI() {
      rows.forEach((row, index) => {
        const isSelected = selected.has(index);
        row.classList.toggle("selected", selecting && isSelected);
        row.setAttribute("aria-selected", selecting && isSelected ? "true" : "false");
        const checkbox = row.querySelector(".material-checkbox");
        if (checkbox) {
          checkbox.checked = isSelected;
          checkbox.tabIndex = selecting ? 0 : -1;
        }
      });
      const count = selected.size;
      if (countLabel) countLabel.textContent = formatCount(count);
      if (toggleAllButton) {
        const allSelected = rows.length > 0 && count === rows.length;
        toggleAllButton.textContent = tr(allSelected ? "取消全選" : "全選");
      }
      if (downloadButton && !downloading) {
        downloadButton.disabled = count === 0;
        downloadButton.textContent = tr("下載已選教材");
      }
    }

    function enterSelectMode() {
      if (!rows.length) return;
      selecting = true;
      selected.clear();
      anchorIndex = null;
      materialsPanel.classList.add("selecting");
      if (enterButton) enterButton.hidden = true;
      if (toolbar) toolbar.hidden = false;
      syncSelectionUI();
    }

    function exitSelectMode() {
      if (downloading) return;
      selecting = false;
      selected.clear();
      anchorIndex = null;
      materialsPanel.classList.remove("selecting");
      if (enterButton) enterButton.hidden = false;
      if (toolbar) toolbar.hidden = true;
      syncSelectionUI();
    }

    function handleRowSelection(index, event) {
      if (!selecting || downloading) return;
      if (event.shiftKey && anchorIndex !== null) {
        const end = Math.max(anchorIndex, index);
        for (let i = Math.min(anchorIndex, index); i <= end; i++) selected.add(i);
      } else {
        if (selected.has(index)) selected.delete(index);
        else selected.add(index);
        anchorIndex = index;
      }
      syncSelectionUI();
    }

    enterButton?.addEventListener("click", enterSelectMode);
    exitButton?.addEventListener("click", exitSelectMode);

    toggleAllButton?.addEventListener("click", () => {
      if (!selecting || downloading) return;
      if (selected.size === rows.length) {
        selected.clear();
        anchorIndex = null;
      } else {
        rows.forEach((_, index) => selected.add(index));
        anchorIndex = rows.length ? 0 : null;
      }
      syncSelectionUI();
    });

    rows.forEach((row, index) => {
      const checkbox = row.querySelector(".material-checkbox");
      checkbox?.addEventListener("click", event => {
        event.stopPropagation();
        if (downloading) event.preventDefault();
        handleRowSelection(index, event);
      });
      row.addEventListener("click", event => {
        if (!selecting || downloading) return;
        if (event.target.closest("button, a, .material-checkbox")) return;
        handleRowSelection(index, event);
      });
    });

    document.addEventListener("keydown", event => {
      if (!selecting || downloading) return;
      const tag = (event.target?.tagName || "").toLowerCase();
      if (tag === "input" && !event.target.classList.contains("material-checkbox")) return;
      if (tag === "textarea" || tag === "select") return;
      if (event.key === "Escape") {
        exitSelectMode();
      } else if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "a") {
        event.preventDefault();
        rows.forEach((_, index) => selected.add(index));
        anchorIndex = rows.length ? 0 : null;
        syncSelectionUI();
      }
    }, {signal: pageController.signal});

    downloadButton?.addEventListener("click", async () => {
      if (!selecting || downloading || selected.size === 0) return;
      const materialIds = [...selected]
        .sort((a, b) => a - b)
        .map(index => rows[index].dataset.materialId)
        .filter(Boolean);
      if (!materialIds.length) return;

      if (materialIds.length > 50) {
        notice(locale === 'en' ? 'Choose up to 50 materials per download.' : '單次最多下載 50 份教材，請分批選取。', true);
        return;
      }
      const result = materialsPanel.querySelector('[data-download-result]');
      result.hidden = true;
      result.replaceChildren();
      for (const row of rows) row.querySelector('.download-reason')?.remove();
      downloading = true;
      downloadButton.disabled = true;
      if (toggleAllButton) toggleAllButton.disabled = true;
      if (exitButton) exitButton.disabled = true;
      downloadButton.textContent = tr("準備下載教材…");
      notice("準備下載教材…");

      try {
        let job = await api(`/api/v1/courses/${encodeURIComponent(courseId)}/materials/download`, {
          method: "POST",
          body: JSON.stringify({material_ids: materialIds}),
        });
        for (let attempt = 0; attempt < 360; attempt += 1) {
          if (job.status === "succeeded" || job.status === "failed") break;
          const progressText = formatProgress(job.completed || 0, job.total || materialIds.length);
          downloadButton.textContent = progressText;
          notice(progressText);
          await delay(500);
          job = await api(`/api/v1/downloads/${encodeURIComponent(job.id)}`);
        }
        for (const item of job.skipped || []) {
          const row = rows.find(row => row.dataset.materialId === item.id);
          if (!row) continue;
          const reason = document.createElement('small');
          reason.className = 'download-reason error';
          reason.textContent = item.reason;
          row.querySelector('.resource-main > div').append(reason);
        }
        if (job.status === "succeeded" && job.download_url) {
          const link = document.createElement("a");
          link.href = job.download_url;
          link.download = job.filename || "";
          link.textContent = locale === 'en' ? 'Download again' : '未自動下載？點此下載';
          result.append(link);
          result.hidden = false;
          link.click();
          notice(formatSuccess(job.downloaded_count || 0, (job.skipped || []).length));
          downloading = false;
          exitSelectMode();
          return;
        }
        if (job.status === "failed") {
          notice(job.error_message || "下載失敗，請稍後再試。", true);
        } else {
          notice("教材下載逾時，請稍後再試。", true);
        }
      } catch (error) {
        notice(error.message, true);
      } finally {
        downloading = false;
        if (toggleAllButton) toggleAllButton.disabled = false;
        if (exitButton) exitButton.disabled = false;
        syncSelectionUI();
      }
    });

    async function downloadMaterials(materialIds, onProgress) {
      onProgress(tr("準備下載教材…"));
      let job = await api(`/api/v1/courses/${encodeURIComponent(courseId)}/materials/download`, {
        method: "POST",
        body: JSON.stringify({material_ids: materialIds}),
      });
      for (let attempt = 0; attempt < 360; attempt += 1) {
        if (job.status === "succeeded" || job.status === "failed") break;
        const progressText = formatProgress(job.completed || 0, job.total || materialIds.length);
        onProgress(progressText);
        await delay(500);
        job = await api(`/api/v1/downloads/${encodeURIComponent(job.id)}`);
      }
      if (job.status === "succeeded" && job.download_url) {
        const link = document.createElement("a");
        link.href = job.download_url;
        link.download = job.filename || "";
        link.hidden = true;
        document.body.append(link);
        link.click();
        link.remove();
        return formatSuccess(job.downloaded_count || 0, (job.skipped || []).length);
      }
      if (job.status === "failed") throw new Error(job.error_message || tr("下載失敗，請稍後再試。"));
      throw new Error(tr("教材下載逾時，請稍後再試。"));
    }

    const preview = document.querySelector("#material-preview");
    if (preview) {
      const title = preview.querySelector("#preview-title");
      const previous = preview.querySelector("[data-preview-prev]");
      const next = preview.querySelector("[data-preview-next]");
      const retry = preview.querySelector("[data-preview-retry]");
      const content = preview.querySelector(".preview-content");
      const message = preview.querySelector(".preview-message");
      const original = preview.querySelector("[data-preview-download]");
      const downloadStatus = preview.querySelector(".preview-download-status");
      let current = 0;
      let request;
      let objectUrl;
      const alternate = preview.querySelector("[data-preview-alternate]");
      const cache = new Map();
      let cachedBytes = 0;
      let useEmbedPDF = false;

      // Keep only recent PDFs in this course view, never in persistent storage.
      function remember(url, blob) {
        if (cache.has(url)) {
          cachedBytes -= cache.get(url).size;
          cache.delete(url);
        }
        cache.set(url, blob);
        cachedBytes += blob.size;
        while (cache.size > 3 || cachedBytes > 100 * 1024 * 1024) {
          const oldest = cache.keys().next().value;
          cachedBytes -= cache.get(oldest).size;
          cache.delete(oldest);
        }
      }

      function clearPreview() {
        request?.abort();
        alternate.hidden = true;
        content.replaceChildren();
        if (objectUrl) URL.revokeObjectURL(objectUrl);
        objectUrl = null;
      }

      pageController.signal.addEventListener("abort", () => {
        clearPreview();
        cache.clear();
      }, {once: true});

      function showMessage(text, retryable = false) {
        content.hidden = true;
        message.hidden = false;
        message.querySelector("p").textContent = tr(text);
        retry.hidden = !retryable;
      }

      async function renderPdf(blob, signal) {
        alternate.textContent = useEmbedPDF ? tr("切換至一般 PDF") : tr("切換至 EmbedPDF");
        alternate.hidden = false;
        if (useEmbedPDF || navigator.pdfViewerEnabled) {
          const frame = document.createElement("iframe");
          frame.title = title.textContent;
          if (useEmbedPDF) {
            frame.src = new URL("../../pdf-viewer.html", pdfAssetBase).href;
            frame.addEventListener("load", () => {
              frame.contentWindow?.postMessage({
                pdf: blob, name: title.textContent.replace(/(\.pdf)?$/i, ".pdf"),
                language: locale === "en" ? "en" : "zh-TW",
                dark: document.documentElement.classList.contains("dark")
              }, location.origin);
            }, {once: true, signal});
            window.addEventListener("message", event => {
              if (event.origin === location.origin && event.source === frame.contentWindow &&
                  event.data === "embedpdf-error") alternate.click();
            }, {signal});
          } else {
            objectUrl = URL.createObjectURL(blob);
            frame.src = objectUrl + "#view=FitH";
          }
          content.replaceChildren(frame);
          content.hidden = false;
          message.hidden = true;
          return;
        }
        // Browsers without an inline viewer still get one continuous document.
        const base = pdfAssetBase;
        const [pdfjs, data] = await Promise.all([import(base + "pdf.min.mjs"), blob.arrayBuffer()]);
        if (signal.aborted) return;
        pdfjs.GlobalWorkerOptions.workerSrc = base + "pdf.worker.min.mjs";
        const task = pdfjs.getDocument({
          data, useWasm: false, wasmUrl: base + "wasm/", cMapUrl: base + "cmaps/",
          standardFontDataUrl: base + "standard_fonts/", cMapPacked: true,
        });
        const active = new Map();
        let observer;
        signal.addEventListener("abort", () => {
          observer?.disconnect();
          for (const job of active.values()) job.render?.cancel();
          active.clear();
          task.destroy().catch(() => {});
        }, {once: true});
        const pdf = await task.promise;
        if (signal.aborted) return;
        const first = await pdf.getPage(1);
        if (signal.aborted) return;
        const initial = first.getViewport({scale: 1});
        const viewer = document.createElement("div");
        viewer.className = "pdf-viewer";
        viewer.tabIndex = 0;
        viewer.setAttribute("aria-label", title.textContent);
        content.replaceChildren(viewer);
        message.hidden = true;
        content.hidden = false;

        async function draw(sheet) {
          const job = {};
          active.set(sheet, job);
          try {
            const page = await pdf.getPage(Number(sheet.dataset.page));
            if (active.get(sheet) !== job) return;
            const {width, height} = page.getViewport({scale: 1});
            sheet.style.aspectRatio = width + " / " + height;
            const scale = Math.min(4096 / width, 4096 / height, Math.sqrt(4000000 / width / height),
              Math.max(1100, sheet.clientWidth * devicePixelRatio) / width);
            const viewport = page.getViewport({scale});
            const canvas = document.createElement("canvas");
            canvas.width = Math.ceil(viewport.width);
            canvas.height = Math.ceil(viewport.height);
            canvas.setAttribute("aria-label", sheet.dataset.page + " / " + pdf.numPages);
            job.render = page.render({canvas, viewport});
            await job.render.promise;
            if (active.get(sheet) === job) sheet.replaceChildren(canvas);
            page.cleanup();
          } catch {
            if (active.get(sheet) === job) showMessage("預覽載入失敗，請重試。", true);
          }
        }
        // Render ahead of scrolling and release distant canvases on large PDFs.
        observer = new IntersectionObserver(entries => {
          if (signal.aborted) return;
          for (const {target, isIntersecting} of entries) {
            if (isIntersecting) {
              if (!active.has(target)) draw(target);
            } else {
              active.get(target)?.render?.cancel();
              active.delete(target);
              target.replaceChildren();
            }
          }
        }, {root: viewer, rootMargin: "100% 0px"});
        for (let n = 1; n <= pdf.numPages; n++) {
          const sheet = document.createElement("div");
          sheet.dataset.page = n;
          sheet.style.aspectRatio = initial.width + " / " + initial.height;
          viewer.append(sheet);
          observer.observe(sheet);
        }
      }

      async function showPreview(index) {
        const row = rows[index];
        if (!row) return;
        if (index === current && !preview.open && content.querySelector("iframe") && !content.hidden) {
          preview.showModal();
          return;
        }
        clearPreview();
        current = index;
        request = new AbortController();
        const {signal} = request;
        title.textContent = row.querySelector("strong").textContent;
        title.title = title.textContent;
        previous.disabled = index === 0;
        next.disabled = index === rows.length - 1;
        preview.querySelector("[data-preview-count]").textContent = `${index + 1} / ${rows.length}`;
        preview.querySelector("[data-preview-source]").href = row.dataset.sourceUrl;
        downloadStatus.hidden = true;
        showMessage("正在載入預覽…");
        if (!preview.open) preview.showModal();
        const url = `/api/v1/courses/${encodeURIComponent(courseId)}/materials/${encodeURIComponent(row.dataset.materialId)}/preview`;
        const unavailable = "這份教材無法直接預覽。請下載原檔或前往原平台。";
        try {
          const cached = cache.get(url);
          if (cached) {
            remember(url, cached);
            await renderPdf(cached, signal);
            return;
          }
          const response = await fetch(url, {method: "POST", headers: {"X-CSRF-Token": csrf}, signal});
          if (!response.ok) {
            const {code, message: detail} = await response.json();
            if (signal.aborted) return;
            if (code === "preview_unsupported") return showMessage(locale !== "en" && detail ? detail : unavailable);
            if (code === "session_expired") return showMessage("平台連線已過期，請到連接設定重新登入。", true);
            if (code === "not_found") return showMessage("找不到教材，請更新課程。");
            return showMessage("預覽載入失敗，請重試。", true);
          }
          const blob = await response.blob();
          if (signal.aborted) return;
          const mime = blob.type.split(";")[0].trim();
          if (mime === "application/pdf") {
            remember(url, blob);
            await renderPdf(blob, signal);
            return;
          }
          if (!/^image\/(png|jpeg|gif|webp)$/.test(mime)) return showMessage(unavailable);
          const viewer = document.createElement("img");
          viewer.alt = title.textContent;
          viewer.addEventListener("error", () => {
            if (!signal.aborted) showMessage("預覽載入失敗，請重試。", true);
          });
          objectUrl = URL.createObjectURL(blob);
          viewer.src = objectUrl;
          content.replaceChildren(viewer);
          message.hidden = true;
          content.hidden = false;
        } catch {
          if (!signal.aborted) showMessage("預覽載入失敗，請重試。", true);
        }
      }

      rows.forEach((row, index) => {
        row.querySelector('[data-material-action="preview"]').addEventListener("click", () => showPreview(index));
      });
      previous.addEventListener("click", () => showPreview(current - 1));
      next.addEventListener("click", () => showPreview(current + 1));
      retry.addEventListener("click", () => showPreview(current));
      document.addEventListener("keydown", event => {
        if (!preview.open || event.altKey || event.metaKey || event.ctrlKey || event.shiftKey) return;
        if (event.key === "ArrowLeft") previous.click();
        if (event.key === "ArrowRight") next.click();
      }, {signal: pageController.signal});
      preview.querySelector("[data-preview-close]").addEventListener("click", () => preview.close());
      alternate.addEventListener("click", () => {
        useEmbedPDF = !useEmbedPDF;
        showPreview(current);
      });
      preview.addEventListener("close", () => {
        if (!preview.open && !content.querySelector("iframe")) clearPreview();
      });
      original.addEventListener("click", async () => {
        const row = rows[current];
        original.disabled = true;
        function updateStatus(text) {
          if (preview.open && row === rows[current]) {
            downloadStatus.textContent = text;
            downloadStatus.hidden = false;
          } else notice(text);
        }
        try {
          updateStatus(await downloadMaterials([row.dataset.materialId], updateStatus));
        } catch (error) {
          updateStatus(error.message);
        } finally {
          original.disabled = false;
        }
      });
    }
  }
}

bindPage();
document.addEventListener("ecourse:page", bindPage);
