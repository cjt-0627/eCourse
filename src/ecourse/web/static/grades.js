function bindGrades() {
  // 成績頁有兩個功能需要 JavaScript：目標試算的拉桿，和編輯成績的視窗。
  const placeKey = "ecourse_grades_place"; // sessionStorage 裡記住畫面位置用的名稱
  const editButton = id => document.querySelector(`[data-edit="${id}"]`); // 某一門課的「編輯成績」按鈕

  // 儲存後要重新載入才會有新的成績。先記下這門課在畫面上的高度和展開了哪些明細，載入後再放回去。
  const reloadInPlace = id => {
    const open = []; // 展開中的成績明細
    for (const details of document.querySelectorAll(".grade-details[open]")) open.push(details.id);
    const place = {id, open, top: editButton(id).getBoundingClientRect().top};
    try { sessionStorage.setItem(placeKey, JSON.stringify(place)); } catch {}
    location.reload();
  };

  // 把「平均要 {needed} 分」這種句子裡的 {名稱} 換成數字。句子由伺服器翻譯好，放在 data 屬性裡。
  const fillIn = (sentence, values) => sentence.replace(/\{(\w+)\}/g, (_match, name) => values[name]);

  // 目標試算：拖動拉桿時，算出還沒公布的成績平均要幾分，並移動進度條上的目標線。
  // 沒有 JavaScript 時整塊不顯示，其他內容不受影響。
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

  // 編輯成績：改的內容另外存，學校的成績不會被改掉。api、withForm、notice、saveFlash 在 app.js。
  for (const dialog of document.querySelectorAll("dialog.grade-edits")) {
    const form = dialog.querySelector("form");
    const list = form.querySelector(".grade-edit-list");
    const template = form.querySelector("template");
    const totalText = form.querySelector(".grade-edit-total");
    const errorText = form.querySelector(".grade-edit-error");
    let startTotal = 0; // 剛打開視窗時的比重合計

    const rows = () => list.querySelectorAll("[data-row]");
    const gradeInput = row => row.querySelector("input[data-grade]");
    const weightInput = row => row.querySelector("input[data-weight]");

    // 每一項用自己填的比重，留白就用學校的；準備刪除的不算。
    const total = () => {
      let sum = 0;
      for (const row of rows()) {
        if (!row.hidden) sum += Number(weightInput(row).value || row.dataset.schoolWeight || 0);
      }
      return Math.round(sum * 100) / 100;
    };
    const refresh = () => {
      for (const row of rows()) {
        const schoolLine = row.querySelector("[data-school-line]");
        if (schoolLine) schoolLine.hidden = gradeInput(row).value === "" && weightInput(row).value === "";
      }
      const over = total() > 100;
      totalText.textContent = fillIn(over ? totalText.dataset.over : totalText.dataset.total, {value: total()});
      totalText.classList.toggle("error", over);
      errorText.hidden = true;
    };

    // 刪除只是先藏起來，按「儲存」才會真的刪；按「取消」就會恢復。
    const setRemoved = (row, removed) => {
      row.hidden = removed;
      for (const input of row.querySelectorAll("input")) input.disabled = removed;
    };
    const restore = row => {
      gradeInput(row).value = "";
      weightInput(row).value = "";
    };
    const addRow = () => {
      list.append(template.content.cloneNode(true));
      const name = list.lastElementChild.querySelector("[data-name]");
      name.focus();
    };

    for (const button of document.querySelectorAll(`[data-edit="${dialog.id}"]`)) {
      button.addEventListener("click", () => {
        // 丟掉上次打開後沒有儲存的內容。
        for (const row of rows()) {
          if (row.dataset.key) setRemoved(row, false);
          else row.remove();
        }
        form.reset();
        refresh();
        startTotal = total();
        dialog.showModal();
        if (rows().length === 0) addRow();
      });
    }
    form.addEventListener("input", refresh);
    form.addEventListener("click", event => {
      const row = event.target.closest("[data-row]");
      if (event.target.closest("[data-add]")) addRow();
      else if (event.target.closest("[data-restore]")) restore(row);
      else if (event.target.closest("[data-restore-all]")) {
        for (const each of rows()) {
          if (each.querySelector("[data-school-line]")) restore(each);
        }
      } else if (event.target.closest("[data-remove]")) {
        if (row.dataset.key) setRemoved(row, true);
        else row.remove();
      } else return;
      refresh();
    });

    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (total() > 100 && total() > startTotal) return; // 合計那一行已經用紅字說明原因
      const items = []; // 每一項的成績和比重
      const removed = []; // 要刪除的自己新增的項目
      for (const row of rows()) {
        if (row.hidden) {
          removed.push(row.dataset.key);
          continue;
        }
        const grade = gradeInput(row);
        const weight = weightInput(row).value;
        const name = row.querySelector("[data-name]"); // 只有這次新增的項目才有
        if (name && name.value.trim() === "" && grade.value.trim() === "" && weight === "") continue;
        // 成績沒有動過，就保留當初看到的學校成績，這樣「學校已更新」的提醒才不會不見。
        const seen = grade.value === grade.defaultValue ? row.dataset.seenGrade : row.dataset.schoolGrade;
        items.push({
          key: row.dataset.key || null,
          name: name ? name.value : null,
          grade: grade.value.trim() || null,
          weight: weight === "" ? null : Number(weight),
          school_grade: seen || null,
        });
      }
      try {
        await withForm(form, () => api(form.dataset.path, {method: "PUT", body: JSON.stringify({items, removed})}));
        saveFlash(form.dataset.saved);
        reloadInPlace(dialog.id);
      } catch (error) {
        errorText.textContent = tr(error.message);
        errorText.hidden = false;
      }
    });
  }

  // 使用者改過成績之後，學校又更新了：選擇要用哪一個。
  for (const box of document.querySelectorAll(".grade-changed")) {
    for (const button of box.querySelectorAll("[data-choose]")) {
      button.addEventListener("click", async () => {
        const item = {
          key: box.dataset.key,
          grade: button.dataset.choose === "mine" ? box.dataset.mine : null,
          weight: box.dataset.weight === "" ? null : Number(box.dataset.weight),
          school_grade: box.dataset.schoolGrade,
        };
        button.disabled = true;
        try {
          await api(box.dataset.path, {method: "PUT", body: JSON.stringify({items: [item]})});
          saveFlash(box.dataset.saved);
          reloadInPlace(box.closest(".grade-course").querySelector("[data-edit]").dataset.edit);
        } catch (error) {
          button.disabled = false;
          notice(error.message, true);
        }
      });
    }
  }

  // 剛儲存完重新載入：放回原本的位置。要放在最後，等上面的試算區塊都顯示出來，高度才會對。
  try {
    const place = JSON.parse(sessionStorage.getItem(placeKey));
    sessionStorage.removeItem(placeKey);
    if (place && editButton(place.id)) {
      // 訊息原本在頁面最上面，留在原位就看不到，所以改成浮在畫面上方，幾秒後收起來。
      const message = document.querySelector("#notice");
      const shown = message.textContent;
      message.classList.add("notice-floating");
      setTimeout(() => {
        message.classList.remove("notice-floating");
        if (message.textContent === shown) message.hidden = true; // 已經換成別的訊息就留著
      }, 4000);
      for (const id of place.open) document.getElementById(id)?.setAttribute("open", "");
      window.scrollBy({top: editButton(place.id).getBoundingClientRect().top - place.top, behavior: "instant"});
    }
  } catch {}
}

bindGrades();
document.addEventListener("ecourse:page", bindGrades);
