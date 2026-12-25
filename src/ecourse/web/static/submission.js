function bindSubmission() {
  const form = document.querySelector("#assignment-upload");
  if (!form) return;
  const input = form.querySelector("input");
  const button = form.querySelector("button");
  button.disabled = true;
  const status = form.querySelector("small");
  const en = document.body.dataset.locale === "en";
  const unknown = en ? "Submission unconfirmed. Check the original platform before trying again." : "尚未確認繳交成功。請先前往原平台核對，避免重複送出。";

  const answer = form.querySelector("textarea");
  const count = form.querySelector("#answer-length");
  function refresh() {
    const file = input.files[0];
    const invalid = file && (!file.size || file.size > 25 * 1024 * 1024);
    count.textContent = answer.value.length.toLocaleString() + " / 20,000";
    button.disabled = Boolean(invalid || (!file && !answer.value.trim()));
    status.classList.toggle("error", Boolean(invalid));
    status.textContent = !file ? "" : invalid
      ? (en ? "Choose a non-empty file up to 25 MB." : "請選擇非空白且不超過 25 MB 的檔案。")
      : file.name + " · " + Math.ceil(file.size / 1024).toLocaleString() + " KB";
  }
  input.addEventListener("change", refresh);
  answer.addEventListener("input", refresh);
  refresh();

  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (button.disabled) return;
    const file = input.files[0];
    const text = answer.value.trim() ? answer.value : "";
    if (!file && !text) return;
    const {course, title, platform, item} = form.dataset;
    const question = en ? "Submit this assignment? This may be final." : "確定繳交這份作業？送出後可能無法修改。";
    const summary = [question, course, platform + " · " + title,
      (en ? "Text: " : "作業內容：") + (text ? text.slice(0, 160) + (text.length > 160 ? "…" : "") : "—"),
      (en ? "Attachment: " : "附件：") + (file?.name || "—")];
    if (!confirm(summary.join("\n"))) return;
    const data = new FormData();
    if (text) data.append("text", text);
    if (file) data.append("file", file);
    answer.readOnly = input.disabled = button.disabled = true;
    status.textContent = en ? "Submitting and verifying with the school…" : "正在繳交並向校方確認，請勿重複送出…";
    try {
      const response = await fetch("/api/v1/items/" + encodeURIComponent(item) + "/submission", {
        method: "POST", body: data,
        headers: {"X-CSRF-Token": document.body.dataset.csrf, "X-Confirm-Submission": "yes"}
      });
      const body = await response.json();
      if (!response.ok || body.data?.filename !== (file?.name || "") || !["submitted", "draft"].includes(body.data?.status)) {
        status.classList.add("error");
        if (response.status === 409 && body.retryable === true) {
          answer.readOnly = input.disabled = button.disabled = false;
        }
        status.textContent = (!en && body.message) || unknown;
        return;
      }
      const draft = body.data.status === "draft";
      const message = draft
        ? (en ? "Draft only. Finish submission on the original platform." : "校方只儲存了草稿，請到原平台完成正式繳交。")
        : (en ? "Submission confirmed by the school." : "校方已確認繳交。");
      status.textContent = message;
      saveFlash(message + (file ? " " + file.name : ""), draft);
      location.reload();
    } catch {
      status.classList.add("error");
      status.textContent = unknown;
    }
  });
}
bindSubmission();
document.addEventListener("ecourse:page", bindSubmission);
