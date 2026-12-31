"use strict";
// Тексты приходят из эфира, поэтому вставляются только через textContent.
const $ = (id) => document.getElementById(id);
const STATES = { idle: "ожидает", running: "работает", queued: "в очереди" };
const RESULTS = { queued: "в очереди", running: "работает", done: "готово", failed: "ошибка", stopped: "остановлена", interrupted: "прервана перезапуском" };
const ORIGINS = { schedule: "по расписанию", manual: "вручную", startup: "при старте" };
const KINDS = { track: "песня", text: "текст", ticker: "бегущая строка", name: "название", traffic: "трафик", program: "тип программы" };
let messages = [];
let extended = false;
let busy = false;

const time = (ts) => ts ? new Date(ts * 1000).toLocaleString("ru", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "—";
const mhz = (khz) => (khz / 1000).toFixed(khz % 100 ? 2 : 1);

function cell(value, className) {
  const td = document.createElement("td");
  if (value instanceof Node) td.append(value); else td.textContent = value ?? "—";
  if (className) td.className = className;
  return td;
}
function fill(id, rows, empty) {
  const list = rows.map((cells) => { const tr = document.createElement("tr"); tr.append(...cells); return tr; });
  if (!list.length) {
    const tr = document.createElement("tr"), td = cell(empty, "muted");
    td.colSpan = 8; tr.append(td); list.push(tr);
  }
  $(id).replaceChildren(...list);
}
const percent = (q) => q === null || q === undefined ? "—" : `${q}%`;
// Подтверждённое значение, а если его нет - принятые обрывки серым цветом
const unsure = (value, partial) => value || !partial ? cell(value) : cell(`${partial} (неточно)`, "muted");
function duration(seconds) {
  const s = Math.round(seconds), pad = (n) => String(n).padStart(2, "0");
  return s >= 3600 ? `${Math.floor(s / 3600)}:${pad(Math.floor(s / 60) % 60)}:${pad(s % 60)}` : `${Math.floor(s / 60)}:${pad(s % 60)}`;
}
function renderNow(status) {
  const c = status.current, l = c && c.listening;
  $("now").hidden = !l;
  if (!c) {
    const next = status.jobs.filter((j) => j.next).sort((a, b) => a.next - b.next)[0];
    $("now-title").textContent = next ? `Ничего не запущено. Следующая джоба: ${next.name}, ${time(next.next)}` : "Ничего не запущено";
    return;
  }
  const parts = [c.job, `шаг ${c.step} из ${c.steps}`, c.detail, `идёт ${duration(Math.max(0, Date.now() / 1000 - c.started))}`];
  if (l && l.left !== null) parts.push(`${l.stations.length > 1 ? "в окне" : "на станции"} ещё ${duration(l.left)}`);
  if (c.left !== null) parts.push(`до конца ${duration(c.left)}`);
  $("now-title").textContent = parts.filter(Boolean).join(" · ");
  if (!l) return;
  $("now-progress").hidden = l.total < 2;
  $("now-progress").value = l.number / l.total;
  fill("now-stations", l.stations.map((s) => [
    cell(mhz(s.khz), "num"), cell(qualityBar(s.quality), "num"), cell(s.pi, "num"), cell(s.program),
    cell(s.name || null, "mono"), cell(s.text || null, "mono"),
  ]), "");
}
function qualityBar(quality) {
  const box = document.createElement("span"), bar = document.createElement("meter");
  Object.assign(bar, { min: 0, max: 100, low: 40, high: 75, optimum: 100, value: quality ?? 0 });
  box.append(bar, ` ${quality === null ? "измеряется" : `${quality}%`}`);
  return box;
}
let lastLog = 0;
function renderLog(records) {
  const box = $("log"), newest = records.length ? records[records.length - 1].id : 0;
  if (newest === lastLog) return;
  const follow = !lastLog || box.scrollHeight - box.scrollTop - box.clientHeight < 40;
  lastLog = newest;
  box.replaceChildren(...records.map((r) => {
    const line = document.createElement("div");
    line.textContent = `${time(r.ts)}  ${r.text}`;
    if (r.level === "ERROR" || r.level === "WARNING") line.className = "bad";
    return line;
  }));
  if (follow) box.scrollTop = box.scrollHeight;
}
async function get(path) {
  const r = await fetch(path);
  if (!r.ok) throw new Error(await r.text());
  return r.json();
}
function showError(text) { $("error").textContent = text || ""; $("error").hidden = !text; }
async function post(path) {
  try {
    const r = await fetch(path, { method: "POST", headers: { "X-Requested-With": "sdr-scan" } });
    if (!r.ok) throw new Error(await r.text());
    await refresh();
  } catch (e) { showError(e.message); }
}
function jobButton(job) {
  const b = document.createElement("button"), idle = job.state === "idle";
  b.type = "button"; b.textContent = idle ? "Запустить" : "Остановить";
  b.addEventListener("click", () => { b.disabled = true; post(`api/jobs/${encodeURIComponent(job.name)}/${idle ? "start" : "stop"}`); });
  return b;
}
function renderMessages() {
  fill("messages", messages.map((m) => [
    cell(time(m.ts), "num"), cell(`${mhz(m.khz)} ${m.station || ""}`), cell((KINDS[m.kind] || m.kind) + (m.confirmed ? "" : ", не подтверждено"), "muted"), cell(m.text),
  ]), "Пока ничего не принято");
}
function messagesUrl(before) {
  const q = new URLSearchParams({ limit: "100" });
  if ($("khz").value) q.set("khz", $("khz").value);
  if ($("kinds").value) q.set("kinds", $("kinds").value);
  if (before) q.set("before", before);
  return `api/messages?${q}`;
}
async function loadMessages(more) {
  const url = messagesUrl(more && messages.length ? messages[messages.length - 1].id : null);
  const page = await get(url);
  messages = more ? messages.concat(page) : page;
  extended = Boolean(more);
  $("more").hidden = page.length < 100;
  renderMessages();
}
function renderRecords(records) {
  $("records-block").hidden = !records.length;
  $("records").replaceChildren(...records.map((r) => {
    const item = document.createElement("li"), link = document.createElement("a");
    Object.assign(link, { href: `api/records/${encodeURIComponent(r.name)}`, download: r.name, textContent: r.name });
    item.append(link, ` ${Math.round(r.size / 1e6)} МБ`);
    return item;
  }));
}
let songLimit = 100;
let songRequest = 0;
let openSong = null; // песня, у которой раскрыты проигрывания
function songQuery() {
  const q = new URLSearchParams({ order: $("song-order").value });
  if ($("song-search").value.trim()) q.set("q", $("song-search").value.trim());
  if ($("song-khz").value) q.set("khz", $("song-khz").value);
  if ($("song-days").value) q.set("days", $("song-days").value);
  return q;
}
function songButton(song) {
  const b = document.createElement("button"), opened = song.id === openSong;
  // Без исполнителя неизвестно, что в тексте название, поэтому он показан целиком
  Object.assign(b, { type: "button", className: "link", id: `song-${song.id}`, textContent: song.artist ? song.title || song.text : song.text });
  b.setAttribute("aria-expanded", opened);
  b.addEventListener("click", () => { openSong = opened ? null : song.id; loadSongs().catch((e) => showError(e.message)); });
  return b;
}
function searchLinks(song) {
  const box = document.createElement("span"), words = song.text.replace(/\s+[-–]\s+/g, " ");
  const links = {
    YouTube: `https://www.youtube.com/results?${new URLSearchParams({ search_query: words })}`,
    Spotify: `https://open.spotify.com/search/${encodeURIComponent(words)}`,
  };
  Object.entries(links).forEach(([name, href], index) => {
    const link = document.createElement("a");
    Object.assign(link, { href, target: "_blank", rel: "noopener noreferrer", textContent: name });
    box.append(index ? " " : "", link);
  });
  return box;
}
function playsRow(song, plays) {
  const row = document.createElement("tr"), td = cell("", "plays"), days = new Map();
  for (const p of plays) {
    const date = new Date(p.started * 1000), day = date.toLocaleDateString("ru", { weekday: "short", day: "numeric", month: "long", year: "numeric" });
    const at = date.toLocaleTimeString("ru", { hour: "2-digit", minute: "2-digit" });
    days.set(day, [...(days.get(day) || []), song.khz.length > 1 ? `${at} (${mhz(p.khz)})` : at]);
  }
  td.colSpan = 8;
  td.append(...[...days].map(([day, times]) => {
    const line = document.createElement("div");
    line.textContent = `${day}: ${times.reverse().join(", ")}`;
    return line;
  }));
  row.append(td);
  return row;
}
async function loadSongs() {
  const q = songQuery(), number = ++songRequest;
  $("song-csv").href = `api/songs.csv?${q}`;
  const found = Boolean(q.get("q") || q.get("khz") || q.get("days"));
  q.set("limit", songLimit);
  const page = await get(`api/songs?${q}`);
  const place = page.songs.findIndex((s) => s.id === openSong);
  const plays = place < 0 ? [] : await get(`api/songs/${openSong}/plays`);
  if (number !== songRequest) return; // пока ждали ответ, фильтр изменился
  const focused = document.activeElement.id; // таблица строится заново
  fill("songs", page.songs.map((s) => [
    cell(s.artist), cell(songButton(s)), cell(s.khz.map(mhz).join(", "), "num"),
    cell(s.plays, "num"), cell(time(s.last), "num"), cell(time(s.first), "num"), cell(searchLinks(s), "num"),
  ]), found ? "Ничего не найдено" : "Песен пока нет");
  if (place >= 0) $("songs").rows[place].after(playsRow(page.songs[place], plays));
  if (focused.startsWith("song-")) $(focused)?.focus({ preventScroll: true });
  $("song-more").hidden = !page.more;
  fillSelect($("song-khz"), page.stations.map((s) => new Option(`${mhz(s.khz)} ${s.name || ""}`, s.khz)));
}
function fillSelect(select, options) {
  if (document.activeElement === select) return;
  const chosen = select.value;
  select.replaceChildren(new Option("все", ""), ...options);
  select.value = chosen;
}
function renderJobs(jobs) {
  fill("jobs", jobs.map((j) => [
    cell(j.name), cell(j.enabled ? j.schedule || "вручную" : "выключена", "num"), cell(time(j.next), "num"),
    cell(j.detail || STATES[j.state]), cell(jobButton(j)),
  ]), "Джоб нет, добавьте их в jobs.yaml");
}
async function loadStations() {
  const all = await get("api/stations"), stations = all.filter((s) => s.pi || s.silent < 3);
  $("empty").hidden = stations.length === all.length;
  $("empty").textContent = `Скрыто частот, где RDS нет: ${all.length - stations.length}`;
  fill("stations", stations.map((s) => [
    cell(mhz(s.khz), "num"), cell(s.pi, "num"), unsure(s.name, s.partial_name), cell(s.program), cell(s.level === null ? null : `${s.level} дБ`, "num"), cell(percent(s.quality), "num"),
    unsure(s.last_text, s.partial_text), cell(time(s.last_seen), "num"),
  ]), "Станций пока нет, запустите джобу со сканированием");
  fillSelect($("khz"), stations.map((s) => new Option(`${mhz(s.khz)} ${s.name || s.partial_name || ""}`, s.khz)));
}
async function loadLog() {
  const [runs, log, records] = await Promise.all([get("api/runs?limit=20"), get("api/log"), get("api/records")]);
  renderRecords(records);
  fill("runs", runs.map((r) => [
    cell(r.job), cell(ORIGINS[r.origin] || r.origin), cell(time(r.started), "num"), cell(time(r.finished), "num"),
    cell(r.error || RESULTS[r.status] || r.status, r.status === "failed" ? "bad" : ""),
  ]), "Запусков не было");
  if (tab === "log") renderLog(log); // у скрытого журнала нельзя прокрутить к концу
}
// Загружаются данные только открытого раздела
const TABS = {
  now: async () => {},
  songs: loadSongs,
  stations: loadStations,
  history: async () => { await loadStations(); if (!extended) await loadMessages(false); },
  log: loadLog,
};
let tab = "now";
async function refresh() {
  try {
    const status = await get("api/status");
    showError(status.config_error && `Ошибка в jobs.yaml: ${status.config_error}`);
    renderNow(status);
    renderJobs(status.jobs);
    if (!uploading) $("database-state").textContent = status.import_waiting ? "База загружена. Перезапустите аддон: она заменит текущую." : "";
    busy = Boolean(status.current);
    await TABS[tab]();
  } catch (e) { showError(`Нет связи с приложением: ${e.message}`); }
}
function openTab(name) {
  tab = Object.hasOwn(TABS, name) ? name : "now";
  for (const key of Object.keys(TABS)) {
    const button = $(`tab-${key}`);
    button.setAttribute("aria-selected", key === tab);
    button.tabIndex = key === tab ? 0 : -1;
    $(`panel-${key}`).hidden = key !== tab;
  }
  if (tab === "log") lastLog = 0;
  return refresh();
}
const names = Object.keys(TABS);
names.forEach((name, index) => {
  $(`tab-${name}`).addEventListener("click", () => { location.hash = `/${name}`; });
  $(`tab-${name}`).addEventListener("keydown", (e) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (!step) return;
    const next = names[(index + step + names.length) % names.length];
    location.hash = `/${next}`;
    $(`tab-${next}`).focus();
  });
});
window.addEventListener("hashchange", () => openTab(location.hash.slice(2)));
let typing = 0;
const changeSongs = () => { songLimit = 100; return loadSongs().catch((e) => showError(e.message)); };
$("song-search").addEventListener("input", () => { clearTimeout(typing); typing = setTimeout(changeSongs, 250); });
$("song-khz").addEventListener("change", changeSongs);
$("song-days").addEventListener("change", changeSongs);
$("song-order").addEventListener("change", changeSongs);
$("song-more").addEventListener("click", () => { songLimit += 100; loadSongs().catch((e) => showError(e.message)); });
const change = () => loadMessages(false).catch((e) => showError(e.message));
$("khz").addEventListener("change", change);
$("kinds").addEventListener("change", change);
$("more").addEventListener("click", () => loadMessages(true).catch((e) => showError(e.message)));
let uploading = false;
$("database-choose").addEventListener("click", () => $("database-file").click());
$("database-file").addEventListener("change", async () => {
  const input = $("database-file"), file = input.files[0], state = $("database-state");
  input.value = ""; // чтобы тот же файл можно было выбрать снова
  if (!file || !confirm(`Загрузить ${file.name}? После перезапуска аддона эта база заменит текущие песни, историю и станции.`)) return;
  uploading = true; $("database-choose").disabled = true;
  state.className = ""; state.textContent = "Загрузка…";
  try {
    const r = await fetch("api/database", { method: "POST", headers: { "X-Requested-With": "sdr-scan", "Content-Type": "application/octet-stream" }, body: file });
    if (!r.ok) throw new Error(await r.text());
    uploading = false;
    await refresh();
  } catch (e) { state.className = "bad"; state.textContent = `База не загружена: ${e.message}`; }
  $("database-choose").disabled = false;
});
$("reload").addEventListener("click", () => post("api/reload"));
(async function start() {
  await openTab(location.hash.slice(2));
  (function next() { setTimeout(async () => { if (!document.hidden) await refresh(); next(); }, busy ? 1500 : 4000); })();
})();
