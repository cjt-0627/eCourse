// 成績頁的目標試算：拖動拉桿時，算出還沒公布的成績平均要幾分，並移動進度條上的目標線。
// 沒有 JavaScript 時整塊不顯示，其他內容不受影響。

// 把「平均要 {needed} 分」這種句子裡的 {名稱} 換成數字。句子由伺服器翻譯好，放在 data 屬性裡。
const fillIn = (sentence, values) => sentence.replace(/\{(\w+)\}/g, (_match, name) => values[name]);

for (const box of document.querySelectorAll("[data-grade-goal]")) {
  const earned = Number(box.dataset.earned);       // 目前已經拿到的分數
  const remaining = Number(box.dataset.remaining); // 還沒公布的比重
  const scale = Number(box.dataset.scale);         // 進度條最右邊代表幾分，通常是 100
  const slider = box.querySelector("input");
  const message = box.querySelector("[data-message]"); // 主要的一句話
  const detail = box.querySelector("[data-detail]");   // 下面的小字說明
  const bar = box.closest(".grade-course").querySelector(".grade-progress");
  const marker = bar.querySelector(".grade-target"); // 進度條上的目標線

  const update = () => {
    const target = Number(slider.value);
    const needed = (target - earned) / remaining * 100; // 還沒公布的成績平均要幾分
    const position = target / scale * 100;              // 目標線在進度條上的位置（%）
    const reachable = needed <= 100;
    const values = {
      target,
      best: box.dataset.best,
      weight: box.dataset.remaining,
      // 無條件進位到小數一位，照著考才不會差一點點沒到目標；減掉極小的數是為了避開浮點誤差。
      needed: Math.max(0, Math.ceil(needed * 10 - 1e-6) / 10),
      points: Math.max(0, Math.round((target - earned) * 100) / 100),
    };

    box.querySelector("output").textContent = target;
    message.textContent = fillIn(reachable ? message.dataset.reachable : message.dataset.unreachable, values);
    detail.textContent = fillIn(detail.dataset.detail, values);
    detail.hidden = !reachable;
    marker.querySelector("b").textContent = target;
    marker.style.left = `${position}%`;
    // 靠近兩端時把文字往內移，避免超出卡片。
    marker.classList.toggle("near-start", position < 12);
    marker.classList.toggle("near-end", position > 88);
  };

  slider.addEventListener("input", update);
  update();
  box.hidden = false;
  marker.hidden = false;
  bar.classList.add("has-target");
}
