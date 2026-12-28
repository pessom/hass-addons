"use strict";
// Тексты приходят из эфира, поэтому вставляются только через textContent.
const $ = (id) => document.getElementById(id);
const STATES = { idle: "ожидает", running: "работает", queued: "в очереди" };
const RESULTS = { queued: "в очереди", running: "работает", done: "готово", failed: "ошибка", stopped: "остановлена", interrupted: "прервана перезапуском" };
const ORIGINS = { schedule: "по расписанию", manual: "вручную", startup: "при старте" };
const KINDS = { track: "песня", text: "текст", name: "название", traffic: "трафик", program: "тип программы" };
let messages = [];
let extended = false;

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
    td.colSpan = 6; tr.append(td); list.push(tr);
  }
  $(id).replaceChildren(...list);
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
    cell(time(m.ts), "num"), cell(`${mhz(m.khz)} ${m.station || ""}`), cell(KINDS[m.kind] || m.kind, "muted"), cell(m.text),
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
async function refresh() {
  try {
    const [status, stations, runs] = await Promise.all([get("api/status"), get("api/stations"), get("api/runs?limit=20")]);
    showError(status.config_error && `Ошибка в jobs.yaml: ${status.config_error}`);
    fill("jobs", status.jobs.map((j) => [
      cell(j.name), cell(j.enabled ? j.schedule || "вручную" : "выключена", "num"), cell(time(j.next), "num"),
      cell(j.detail || STATES[j.state]), cell(jobButton(j)),
    ]), "Джоб нет, добавьте их в jobs.yaml");
    fill("stations", stations.map((s) => [
      cell(mhz(s.khz), "num"), cell(s.name), cell(s.program), cell(s.level === null ? null : `${s.level} дБ`, "num"),
      cell(s.last_text), cell(time(s.last_seen), "num"),
    ]), "Станций пока нет, запустите джобу со сканированием");
    fill("runs", runs.map((r) => [
      cell(r.job), cell(ORIGINS[r.origin] || r.origin), cell(time(r.started), "num"), cell(time(r.finished), "num"),
      cell(r.error || RESULTS[r.status] || r.status, r.status === "failed" ? "bad" : ""),
    ]), "Запусков не было");
    const select = $("khz"), chosen = select.value;
    const options = stations.map((s) => new Option(`${mhz(s.khz)} ${s.name || ""}`, s.khz));
    if (document.activeElement !== select) {
      select.replaceChildren(new Option("все", ""), ...options);
      select.value = chosen;
    }
    if (!extended) await loadMessages(false);
  } catch (e) { showError(`Нет связи с приложением: ${e.message}`); }
}
const change = () => loadMessages(false).catch((e) => showError(e.message));
$("khz").addEventListener("change", change);
$("kinds").addEventListener("change", change);
$("more").addEventListener("click", () => loadMessages(true).catch((e) => showError(e.message)));
$("reload").addEventListener("click", () => post("api/reload"));
(async function poll() { if (!document.hidden) await refresh(); setTimeout(poll, 4000); })();
