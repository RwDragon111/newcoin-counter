"use strict";
const $ = (id) => document.getElementById(id);
const values = [1, 2, 5, 10, 20];
const counts = () => values.map((v) => Number($("count" + v).value));
let state = { houses: [], entries: [], profile: null },
  tab = "cash",
  mode = "row";
let proposal = null;
let stream,
  raw = "",
  result,
  points = [],
  manual = false,
  busy = false,
  reversal;
function show(id, visible) {
  $(id).hidden = !visible;
}
function say(message) {
  $("message").textContent = message;
  show("message", Boolean(message));
}
function action(id, fn) {
  $(id).addEventListener("click", () => run(fn));
}
async function run(fn) {
  if (busy) return;
  busy = true;
  $("workspace").inert = true;
  $("journal").inert = true;
  document.querySelector("header").inert = true;
  $("reverseSave").disabled = true;
  try {
    say("");
    await fn();
  } catch (error) {
    say(error.message || String(error));
  } finally {
    busy = false;
    $("workspace").inert = false;
    $("journal").inert = false;
    document.querySelector("header").inert = false;
    $("reverseSave").disabled = false;
    update();
  }
}
async function api(path, data) {
  const options =
    data === undefined
      ? {}
      : {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Newcoin": "1" },
          body: JSON.stringify(data),
        };
  let response;
  try {
    response = await fetch("/api/" + path, options);
  } catch {
    throw Error(
      "Касса недоступна. Проверьте локальный сервер и журнал перед повторной записью.",
    );
  }
  const body = await response.json();
  if (!response.ok)
    throw Error(body.error || body.message || "Ошибка локального сервера");
  return body;
}
function setCounts(numbers) {
  values.forEach((v, i) => ($("count" + v).value = numbers?.[i] ?? 0));
}
function clearScan() {
  proposal = null;
  result = null;
  manual = false;
  $("checked").checked = false;
  $("issues").textContent = "";
  setCounts([]);
}
function update() {
  $("manual").setAttribute("aria-pressed", manual);
  $("manual").textContent = manual ? "Выйти из ручного" : "Вручную";
  values.forEach((v) => ($("count" + v).readOnly = !manual));
  $("total").textContent = counts()
    .reduce((sum, n, i) => sum + (Number.isFinite(n) ? n : 0) * values[i], 0)
    .toLocaleString("ru-RU");
  show("noteLabel", manual);
  $("note").required = manual;
  $("confirm").disabled =
    busy ||
    !(manual || result?.ready) ||
    !counts().some((n) => n > 0) ||
    !$("checked").checked;
  $("analyze").disabled = !(raw || stream) || !state.profile?.calibrated;
  $("freeze").disabled = !stream;
  show("live", Boolean(raw && stream));
  show("camera", !stream);
  $("profileStatus").textContent = state.profile?.calibrated
    ? "Поле откалибровано · 5 номиналов"
    : "Для подсчёта по кадру завершите калибровку. Ручная касса доступна сразу.";
  $("fieldSave").disabled = points.length !== 4 || !raw;
  $("sampleSave").disabled = points.length !== 1 || !raw || !state.profile;
  const rowProfile = state.profile?.mode === "row";
  const twoSides = rowProfile && values.every(v => {
    const sides = state.profile.summary[v];
    return sides.front && sides.back;
  });
  show("flipLabel", rowProfile && !twoSides);
  if (!rowProfile || twoSides) $("flipRow").checked = false;
  $("rowPreview").disabled = !(raw || stream);
  show("rowSave", Boolean(proposal));
  $("rowHint").textContent = proposal
    ? "Сверьте все пять меток с монетами. Сохранение сделает этот профиль рабочим."
    : rowProfile && !twoSides
      ? "Для проверки второй стороны переверните те же монеты, сохраните порядок и снимите новый кадр."
      : "";
  show("pointStatus", mode !== "row");
  show("undo", mode !== "row");
  $("undo").disabled = !points.length;
  $("pointStatus").textContent =
    mode === "field"
      ? "Отмечено углов: " + points.length + " из 4"
      : points.length
        ? "Центр образца отмечен"
        : "Ожидается отметка центра";
}
function switchTab(next) {
  tab = next;
  show("workspace", next !== "journal");
  show("journal", next === "journal");
  show("cash", next === "cash");
  show("calibration", next === "calibration");
  show("freeze", next === "calibration");
  show("analyze", next === "cash");
  $("title").textContent = {
    cash: "Рабочая касса",
    calibration: "Калибровка",
    journal: "Журнал операций",
  }[next];
  for (const key of ["cash", "journal", "calibration"]) {
    const node = $(key + "Tab");
    if (key === next) node.setAttribute("aria-current", "page");
    else node.removeAttribute("aria-current");
  }
  if (next === "calibration" && raw) display(proposal?.annotation || raw);
  if (next === "cash" && raw) display(result?.annotation || raw);
  drawPoints();
  update();
}
function selectMode(next) {
  mode = next;
  proposal = null;
  if (raw) display(raw);
  show("rowControls", mode === "row");
  $("rowMode").setAttribute("aria-pressed", mode === "row");
  points = [];
  show("fieldControls", mode === "field");
  show("sampleControls", mode === "sample");
  $("fieldMode").setAttribute("aria-pressed", mode === "field");
  $("sampleMode").setAttribute("aria-pressed", mode === "sample");
  drawPoints();
  update();
}
function drawPoints() {
  $("markers").replaceChildren();
  if (tab !== "calibration") return;
  for (const [i, [x, y]] of points.entries()) {
    const dot = document.createElement("span");
    dot.className = "mark";
    dot.textContent = i + 1;
    dot.style.left = (100 * x) / $("still").naturalWidth + "%";
    dot.style.top = (100 * y) / $("still").naturalHeight + "%";
    $("markers").append(dot);
  }
}
function sizeFrame() {
  if (!raw || !$("still").naturalWidth || !$("stage").clientWidth) return;
  const img = $("still"),
    stage = $("stage"),
    ratio = Math.min(
      stage.clientWidth / img.naturalWidth,
      stage.clientHeight / img.naturalHeight,
    );
  $("frame").style.width = img.naturalWidth * ratio + "px";
  $("frame").style.height = img.naturalHeight * ratio + "px";
  drawPoints();
}
new ResizeObserver(sizeFrame).observe($("stage"));
$("still").onload = sizeFrame;
function display(src) {
  $("still").src = src;
  show("frame", true);
  show("video", false);
  show("empty", false);
}
async function setFrame(src, name) {
  const img = new Image();
  img.src = src;
  await img.decode();
  clearScan();
  raw = src;
  points = [];
  display(src);
  $("source").textContent = name;
  drawPoints();
}
function goLive() {
  clearScan();
  points = [];
  raw = "";
  show("frame", false);
  show("video", true);
  show("empty", false);
  $("source").textContent = "Камера в эфире";
  update();
}
action("camera", async () => {
  if (!navigator.mediaDevices?.getUserMedia)
    throw Error(
      "Браузер не предоставляет камеру. Откройте кассу на localhost или загрузите фото.",
    );
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: false,
      video: {
        facingMode: { ideal: "environment" },
        width: { ideal: 1280 },
        height: { ideal: 960 },
      },
    });
    $("video").srcObject = stream;
    await $("video").play();
  } catch (error) {
    stream?.getTracks().forEach((t) => t.stop());
    stream = null;
    throw Error(
      error.name === "NotAllowedError"
        ? "Доступ к камере закрыт. Разрешите камеру в настройках сайта или загрузите фото."
        : "Камера недоступна. Проверьте подключение или загрузите фото.",
    );
  }
  stream.getVideoTracks()[0].onended = () => {
    stream = null;
    if (!raw) {
      show("video", false);
      show("empty", true);
      $("source").textContent = "Без кадра";
    }
    say("Камера отключена.");
    update();
  };
  goLive();
});
action("live", goLive);
function canvasFrame(width, height) {
  const c = document.createElement("canvas");
  c.width = width;
  c.height = height;
  c.getContext("2d").drawImage($("video"), 0, 0, width, height);
  return c;
}
async function capture() {
  const video = $("video");
  if (!video.videoWidth || video.readyState < 2)
    throw Error("Подождите, пока появится изображение.");
  const preview = () =>
    canvasFrame(64, 48).getContext("2d").getImageData(0, 0, 64, 48).data;
  const initialTime = video.currentTime;
  const a = preview();
  await new Promise((resolve) => setTimeout(resolve, 120));
  if (video.currentTime === initialTime || stream?.getVideoTracks()[0]?.readyState !== "live")
    throw Error("Камера перестала обновлять кадр. Проверьте подключение.");
  const b = preview();
  let changed = 0;
  for (let i = 0; i < a.length; i += 4)
    if (
      Math.abs(a[i] - b[i]) +
        Math.abs(a[i + 1] - b[i + 1]) +
        Math.abs(a[i + 2] - b[i + 2]) >
      72
    )
      changed++;
  if (changed > 120) throw Error("В кадре движение. Уберите руки и повторите.");
  return canvasFrame(video.videoWidth, video.videoHeight).toDataURL(
    "image/jpeg",
    0.94,
  );
}
action("freeze", async () => setFrame(await capture(), "Снимок камеры"));
$("upload").onclick = () => $("photo").click();
$("photo").onchange = () =>
  run(async () => {
    const file = $("photo").files[0];
    $("photo").value = "";
    if (!file) return;
    if (file.size > 10 * 1024 * 1024)
      throw Error("Выберите фото размером до 10 МБ.");
    const url = URL.createObjectURL(file);
    try {
      const img = new Image();
      img.src = url;
      await img.decode();
      if (img.width * img.height > 20e6)
        throw Error("Максимальный размер снимка — 20 мегапикселей.");
      const c = document.createElement("canvas");
      c.width = img.width;
      c.height = img.height;
      c.getContext("2d").drawImage(img, 0, 0);
      await setFrame(
        file.type === "image/png"
          ? c.toDataURL("image/png")
          : c.toDataURL("image/jpeg", 0.94),
        "Загруженное фото",
      );
    } finally {
      URL.revokeObjectURL(url);
    }
  });
action("analyze", async () => {
  say("Идёт подсчёт…");
  if (!raw) await setFrame(await capture(), "Снимок камеры");
  clearScan();
  display(raw);
  const res = await api("analyze", { image: raw });
  result = res;
  say("");
  const nums = Array.isArray(res.counts)
    ? res.counts
    : values.map((v) => res.counts?.[v] || 0);
  setCounts(nums);
  if (res.annotation) display(res.annotation);
  $("source").textContent = "Проверка кадра";
  const concerns = (res.detections || [])
    .filter((d) => d.reason)
    .map((d) => "№ " + d.number + " · " + d.reason);
  $("issues").textContent = [
    res.ready
      ? "Сверьте разметку с монетами."
      : "Нужна проверка. Разложите монеты и повторите или пересчитайте всю партию вручную.",
    ...(res.issues || []),
    ...concerns,
  ].join("\n");
});
action("manual", () => {
  manual = !manual;
  $("checked").checked = false;
  if (!manual)
    setCounts(
      result?.counts && Array.isArray(result.counts)
        ? result.counts
        : values.map((v) => result?.counts?.[v] || 0),
    );
  else if (!result?.ready) setCounts([]);
});
$("still").onclick = (e) => {
  if (mode === "row" || tab !== "calibration" || busy || !raw) return;
  const r = $("still").getBoundingClientRect(),
    x = ((e.clientX - r.left) * $("still").naturalWidth) / r.width,
    y = ((e.clientY - r.top) * $("still").naturalHeight) / r.height;
  if (mode === "sample") points = [];
  if (points.length < 4) points.push([x, y]);
  drawPoints();
  update();
};
action("undo", () => {
  points.pop();
  drawPoints();
});
action("rowMode", () => selectMode("row"));
$("flipRow").onchange = () => { proposal = null; if (raw) display(raw); update(); };
action("rowPreview", async () => {
  proposal = null;
  if (!raw) await setFrame(await capture(), "Снимок камеры");
  display(raw);
  proposal = await api("row-preview", {image: raw, flip: $("flipRow").checked});
  display(proposal.annotation);
  $("source").textContent = "Проверка ряда";
});
action("rowSave", async () => {
  if (!proposal) return;
  await api("row-save", {token: proposal.token});
  clearScan();
  raw = "";
  show("frame", false);
  show("video", Boolean(stream));
  show("empty", !stream);
  $("source").textContent = stream ? "Камера в эфире" : "Без кадра";
  await refresh();
  say("Ряд сохранён. Откройте кассу и посчитайте новую порцию.");
});
action("fieldMode", () => selectMode("field"));
action("sampleMode", () => selectMode("sample"));
action("fieldSave", async () => {
  if (
    state.profile &&
    !window.confirm("Заменить поле? Потребуется заново собрать все образцы.")
  )
    return;
  await api("field", {
    image: raw,
    points,
    width: Number($("width").value),
    height: Number($("height").value),
  });
  clearScan();
  selectMode("sample");
  await refresh();
  say("Поле сохранено. Добавьте образцы обеих сторон.");
});
action("sampleSave", async () => {
  await api("sample", {
    image: raw,
    denom: Number($("denom").value),
    side: $("side").value,
    x: points[0][0],
    y: points[0][1],
  });
  clearScan();
  points = [];
  drawPoints();
  await refresh();
  say("Образец сохранён.");
});
function renderJournal() {
  $("journalRows").replaceChildren();
  show("journalEmpty", !state.entries.length);
  for (const e of state.entries) {
    const tr = document.createElement("tr"),
      house = state.houses.find((h) => h[0] === e.house_id);
    for (const val of [
      e.receipt + " / " + e.portion,
      house?.[1] || e.house_id,
      e.direction,
      e.total,
      e.method,
      {
        queued: "В очереди",
        attempting: "Отправляется",
        unknown: "Проверяем исход",
        review: "Требует сверки",
        sent: "Синхронизировано",
      }[e.status] || e.status,
    ]) {
      const td = tr.insertCell();
      td.textContent = val;
    }
    const td = tr.firstElementChild,
      details = document.createElement("details"),
      summary = document.createElement("summary");
    summary.textContent = td.textContent;
    details.append(summary);
    for (const line of [
      e.recorded_at,
      e.entry_id,
      e.operator,
      e.note,
      e.message,
    ]) {
      if (line) {
        const info = document.createElement("div");
        info.textContent = line;
        details.append(info);
      }
    }
    td.replaceChildren(details);
    if (e.method !== "сторно") {
      const btn = document.createElement("button");
      btn.textContent = "Сторно";
      btn.onclick = () => {
        reversal = e.entry_id;
        $("reverseTitle").textContent =
          e.receipt + " / " + e.portion + " · " + e.total + " ньюкоинов";
        $("reverseOperator").value = $("operator").value;
        $("reverseNote").value = "";
        $("reverseDialog").showModal();
      };
      tr.insertCell().append(btn);
    }
    $("journalRows").append(tr);
  }
}
async function refresh() {
  state = await api("state");
  if (state.profile_error)
    say("Ошибка чтения калибровки: " + state.profile_error);
  $("connection").textContent = "Локальная касса";
  $("sync").textContent = state.sync;
  const old = $("house").value;
  $("house").replaceChildren(new Option("Выберите дом", ""));
  for (const [id, name] of state.houses)
    $("house").add(new Option(name + " · " + id, id));
  $("house").value = old;
  $("samples").replaceChildren();
  for (const v of values) {
    const s = state.profile?.summary?.[v];
    const row = document.createElement("div");
    const label = document.createElement("b");
    label.textContent = v;
    row.append(
      label,
      document.createTextNode(
        "Лицо " + (s?.front || 0) + " · Оборот " + (s?.back || 0),
      ),
    );
    if (s?.area_min_px2 != null) {
      const range = document.createElement("small");
      range.textContent = Math.round(s.area_min_px2) + "–" + Math.round(s.area_max_px2) + " пикс²";
      row.append(range);
    }
    if (s?.area_min_mm2 != null) {
      const range = document.createElement("small");
      const diameter = area => (2 * Math.sqrt(area / Math.PI)).toFixed(1);
      range.textContent = Math.round(s.area_min_mm2) + "–" + Math.round(s.area_max_mm2)
        + " мм² · экв. Ø " + diameter(s.area_min_mm2) + "–" + diameter(s.area_max_mm2) + " мм";
      row.append(range);
    }
    $("samples").append(row);
  }
  renderJournal();
  update();
}
action("houseSave", async () => {
  const code = $("houseCode").value.trim();
  await api("house", { code, name: $("houseName").value.trim() });
  await refresh();
  $("house").value = code.toUpperCase();
  if (!$("house").value) $("house").value = code;
  $("newHouse").open = false;
  $("checked").checked = false;
  say("Торговый дом сохранён.");
});
$("transaction").onsubmit = (e) => {
  e.preventDefault();
  run(async () => {
    const receipt = $("receipt").value.trim(),
      portion = Number($("portion").value);
    const response = await api("confirm", {
      receipt,
      portion,
      house: $("house").value,
      direction: $("direction").value,
      operator: $("operator").value.trim(),
      method: manual ? "вручную" : "камера",
      counts: counts(),
      note: $("note").value.trim(),
      checked: $("checked").checked,
      scan_id: result?.scan_id || "",
    });
    clearScan();
    points = [];
    raw = "";
    show("frame", false);
    show("video", Boolean(stream));
    show("empty", !stream);
    $("source").textContent = stream ? "Камера в эфире" : "Без кадра";
    $("receipt").value = "";
    $("portion").value = "1";
    $("note").value = "";
    say(
      (response.created ? "Записано" : "Уже записано") +
        " · " +
        receipt +
        " / " +
        portion,
    );
    await refresh();
  });
};
action("reverseSave", async () => {
  if (!$("reverseNote").value.trim() || !$("reverseOperator").value.trim()) {
    $("reverseDialog").close();
    throw Error("Для сторно укажите кассира и причину.");
  }
  await api("reverse", {
    entry_id: reversal,
    operator: $("reverseOperator").value,
    note: $("reverseNote").value,
  });
  $("reverseDialog").close();
  await refresh();
  say("Сторно записано.");
});
for (const key of ["cash", "calibration", "journal"])
  action(key + "Tab", async () => {
    switchTab(key);
    if (key === "journal") await refresh();
  });
for (const v of values) {
  const label = document.createElement("label");
  label.textContent = v + " Н";
  const input = document.createElement("input");
  input.id = "count" + v;
  input.type = "number";
  input.min = 0;
  input.max = 100000;
  input.value = 0;
  input.setAttribute("aria-label", "Количество монет " + v);
  input.oninput = () => {
    $("checked").checked = false;
    update();
  };
  label.append(input);
  $("counts").append(label);
  $("denom").add(new Option(v, v));
}
$("transaction").oninput = (e) => {
  if (e.target.id !== "checked") $("checked").checked = false;
  update();
};
window.addEventListener("pagehide", () =>
  stream?.getTracks().forEach((t) => t.stop()),
);
selectMode("row");
switchTab("cash");
run(async () => {
  await refresh();
  if (!state.profile && !state.entries.length) switchTab("calibration");
});
