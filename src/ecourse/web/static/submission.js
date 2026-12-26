function bindSubmission() {
  const form = document.querySelector("#assignment-upload");
  if (!form) return;
  const input = form.querySelector("input");
  const button = form.querySelector("button[type=submit]");
  button.disabled = true;
  const status = form.querySelector("small");
  const en = document.body.dataset.locale === "en";
  const unknown = en ? "Submission unconfirmed. Check the original platform before trying again." : "尚未確認繳交成功。請先前往原平台核對，避免重複送出。";

  function failureMessage(response, body) {
    const code = response.status;
    const reason = {
      401: en ? "Sign in to eCourse again." : "請重新登入 eCourse。",
      403: en ? "Request blocked. Refresh the page and check your session." : "請求被拒絕，請重新整理並檢查登入狀態。",
      413: en ? "Upload too large. Reduce the attachment size." : "上傳超過限制，請縮小附件。",
      429: en ? "Too many requests. Please wait before trying again." : "請求過於頻繁，請稍候再試。"
    }[code];
    const retryable = code === 409 && body.retryable === true;
    const ref = response.headers?.get("X-Submission-Ref");
    const detail = body.message && !(en && reason) ? body.message : reason;
    const prefix = en && retryable ? "Not submitted. " : "";
    const fallback = code === 200
      ? (en ? "Receipt mismatch. " : "回執不符。") + unknown
      : unknown;
    return prefix + (detail || fallback) + " (HTTP " + code + (ref ? " · " + ref : "") + ")";
  }

  const answer = form.querySelector("textarea");
  const count = form.querySelector("#answer-length");
  const list = form.querySelector("#assignment-files");
  const limit = Number(input.dataset.total || 25);
  let files = [];
  let rules = null;
  const check = form.querySelector("#assignment-rules");
  const info = form.querySelector("#assignment-requirements");
  const mb = bytes => Number((bytes / 1048576).toPrecision(4)) + " MB";
  if (check) check.onclick = async () => {
    check.disabled = true;
    info.textContent = en ? "Checking eLearn…" : "正在讀取 eLearn 繳交規定…";
    refresh();
    try {
      const response = await fetch("/api/v1/items/" + encodeURIComponent(form.dataset.item) + "/submission-rules", {
        method: "POST", headers: {"X-CSRF-Token": document.body.dataset.csrf}
      });
      const body = await response.json();
      if (!response.ok) {
        if (body.retryable === false) rules = {files: false, text: false};
        info.textContent = body.message || unknown;
        return;
      }
      rules = body.data;
      const parts = [];
      if (rules.text) parts.push(en ? "Online text" : "線上文字");
      if (rules.files) parts.push(en ? "Attachments" : "提交檔案");
      if (rules.maxfiles) parts.push((en ? "Max files: " : "最多 ") + rules.maxfiles + (en ? "" : " 個檔案"));
      if (rules.maxbytes) parts.push((en ? "Per file: " : "每檔 ") + mb(rules.maxbytes));
      if (rules.areamaxbytes) parts.push((en ? "Total: " : "合計 ") + mb(rules.areamaxbytes));
      if (rules.extensions?.length) parts.push(rules.extensions.join(", "));
      info.textContent = parts.join(" · ");
      input.accept = rules.extensions?.join(",") || "";
    } catch {
      info.textContent = en ? "Unable to read eLearn requirements." : "無法讀取 eLearn 繳交規定。";
    } finally {
      check.disabled = false;
      refresh();
    }
  };
  function refresh() {
    const total = files.reduce((sum, file) => sum + file.size, 0);
    const empty = files.some(file => !file.size);
    const duplicate = new Set(files.map(file => file.name)).size !== files.length;
    const oversized = total > limit * 1024 * 1024;
    const incompatible = rules && ((!rules.text && answer.value.trim()) || (!rules.files && files.length)
      || (rules.maxfiles && files.length > rules.maxfiles)
      || (rules.maxbytes && files.some(f => f.size > rules.maxbytes))
      || (rules.areamaxbytes && total > rules.areamaxbytes)
      || (rules.extensions?.length && files.some(f => !rules.extensions.some(ext => f.name.toLowerCase().endsWith(ext.toLowerCase())))));
    const invalid = empty || duplicate || oversized || incompatible;
    if (rules) {
      for (const [field, allowed] of [[input, rules.files], [answer, rules.text]]) {
        const hide = !allowed && (field === input ? !files.length : !answer.value.trim());
        field.style.display = hide ? "none" : "";
        field.labels[0].style.display = hide ? "none" : "";
      }
    }
    count.textContent = answer.value.length.toLocaleString() + " / 20,000";
    button.disabled = check?.disabled || invalid || (!files.length && !answer.value.trim());
    status.classList.toggle("error", invalid);
    status.textContent = empty ? (en ? "Remove empty files." : "請移除空白檔案。")
      : duplicate ? (en ? "Duplicate filenames." : "附件檔名重複，請移除或重新命名。")
      : incompatible ? (en ? "Check the eLearn requirements above." : "內容或附件不符合上方的 eLearn 規定，請調整後再送出。")
      : oversized ? (en ? "Total size exceeds " : "附件總大小超過 ") + limit + " MB"
      : (list ? (en ? "Total" : "合計") : files[0]?.name || "") +
        (list || files.length ? " · " + (total / 1048576).toFixed(2) + " / " + limit + " MB" : "");
  }
  function renderFiles() {
    list?.replaceChildren(...files.map((file, index) => {
      const row = document.createElement("li");
      row.textContent = file.name + " · " + Math.ceil(file.size / 1024).toLocaleString() + " KB ";
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "secondary";
      remove.textContent = en ? "Remove" : "移除";
      remove.onclick = () => {
        if (input.disabled) return;
        files.splice(index, 1);
        renderFiles();
      };
      row.append(remove);
      return row;
    }));
    refresh();
  }
  input.addEventListener("change", () => {
    files = list ? files.concat([...input.files]) : [...input.files];
    if (list) input.value = "";
    renderFiles();
  });
  answer.addEventListener("input", refresh);
  refresh();

  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (button.disabled) return;
    const names = files.map(file => file.name);
    const text = answer.value.trim() ? answer.value : "";
    if (!files.length && !text) return;
    const {course, title, platform, item} = form.dataset;
    const question = en ? "Submit this assignment? This may be final." : "確定繳交這份作業？送出後可能無法修改。";
    const summary = [question, course, platform + " · " + title,
      (en ? "Text: " : "作業內容：") + (text ? text.slice(0, 160) + (text.length > 160 ? "…" : "") : "—"),
      (en ? "Attachment: " : "附件：") + (names.join("\n") || "—")];
    if (!confirm(summary.join("\n"))) return;
    const data = new FormData();
    if (text) data.append("text", text);
    for (const file of files) data.append("file", file);
    if (check) check.disabled = true;
    answer.readOnly = input.disabled = button.disabled = true;
    status.textContent = en ? "Submitting and verifying with the school…" : "正在繳交並向校方確認，請勿重複送出…";
    try {
      const response = await fetch("/api/v1/items/" + encodeURIComponent(item) + "/submission", {
        method: "POST", body: data,
        headers: {"X-CSRF-Token": document.body.dataset.csrf, "X-Confirm-Submission": "yes"}
      });
      const body = (await response.json().catch(() => null)) || {};
      if (!response.ok || JSON.stringify(body.data?.filenames) !== JSON.stringify(names) || !["submitted", "draft"].includes(body.data?.status)) {
        status.classList.add("error");
        if ((response.status === 409 || response.status === 429) && body.retryable === true) {
          if (check) check.disabled = false;
          answer.readOnly = input.disabled = button.disabled = false;
        }
        status.textContent = failureMessage(response, body);
        return;
      }
      const draft = body.data.status === "draft";
      const message = draft
        ? (en ? "Draft only. Finish submission on the original platform." : "校方只儲存了草稿，請到原平台完成正式繳交。")
        : (en ? "Submission confirmed by the school." : "校方已確認繳交。");
      status.textContent = message;
      saveFlash(message + (names.length ? " " + names.join(", ") : ""), draft);
      location.reload();
    } catch {
      status.classList.add("error");
      status.textContent = (en ? "Connection interrupted. " : "連線中斷。") + unknown;
    }
  });
}
bindSubmission();
document.addEventListener("ecourse:page", bindSubmission);
