"use strict";
const $ = (id) => document.getElementById(id);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const state = { me: null, users: [], settings: null, uid: null, month: null, year: null, openDay: null, timer: null };

// ---------- Hilfen ----------
// Session-Token zusätzlich zum Cookie: im DSM-Fenster (iframe) blocken Browser Cookies oft
const session = {
  get() { try { return sessionStorage.getItem("ze_session") || ""; } catch (e) { return session.mem || ""; } },
  set(v) { session.mem = v; try { v ? sessionStorage.setItem("ze_session", v) : sessionStorage.removeItem("ze_session"); } catch (e) { /* egal */ } },
};
function authHeaders(extra = {}) {
  const t = session.get();
  const h = t ? { ...extra, "X-Session-Token": t } : { ...extra };
  if (SYNO_TOKEN) h["X-SYNO-TOKEN"] = SYNO_TOKEN;
  return h;
}
// Im DSM-Fenster läuft alles über app.cgi?p=… (gleicher Ursprung wie DSM, Single Sign-on)
const PROXY = window.ZE_PROXY || null;
const SYNO_TOKEN = (() => { try { return new URLSearchParams(location.search).get("SynoToken") || ""; } catch (e) { return ""; } })();
function url(path) {
  if (!PROXY) return path;
  return `${PROXY}?${SYNO_TOKEN ? "SynoToken=" + encodeURIComponent(SYNO_TOKEN) + "&" : ""}p=${encodeURIComponent("/" + path)}`;
}
async function api(path, opts = {}) {
  const method = (opts.method || "GET").toUpperCase();
  const extra = opts.body ? { "Content-Type": "application/json" } : {};
  let sendMethod = method;
  if (PROXY && ["PATCH", "PUT", "DELETE"].includes(method)) {
    // DSM reicht diese Methoden nicht an app.cgi durch → als POST mit Override schicken
    sendMethod = "POST";
    extra["X-HTTP-Method-Override"] = method;
  }
  let full = "api/v1/" + path;
  if (method === "GET") full += (full.includes("?") ? "&" : "?") + "_=" + Date.now();  // nie aus dem Cache
  const res = await fetch(url(full), {
    credentials: "same-origin",
    cache: "no-store",
    method: sendMethod,
    headers: authHeaders(extra),
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (res.status === 401 && path !== "auth/login") { session.set(""); showLogin(); throw new Error("Nicht angemeldet"); }
  const data = (res.headers.get("content-type") || "").includes("json") ? await res.json() : null;
  if (!res.ok) {
    const d = data && data.detail;
    const err = new Error(typeof d === "string" ? d : Array.isArray(d) ? d.map(x => x.msg).join(", ")
      : d && d.message ? d.message : "Fehler " + res.status);
    if (d && d.conflict) err.conflict = d.conflict;  // Überschneidung: andere Buchung zum Anspringen/Zusammenführen
    throw err;
  }
  return data;
}
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const p2 = (n) => String(n).padStart(2, "0");
const isoDay = (d) => `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())}`;
const todayIso = () => isoDay(new Date());
const deDate = (iso) => iso ? `${iso.slice(8, 10)}.${iso.slice(5, 7)}.${iso.slice(0, 4)}` : "";
const deShort = (iso) => iso ? `${iso.slice(8, 10)}.${iso.slice(5, 7)}.` : "";
const fmtDays = (n) => (Math.round(n * 2) / 2).toLocaleString("de-DE");
const signed = (s, txt) => `<span class="${s < 0 ? "neg" : s > 0 ? "pos" : ""}">${s > 0 ? "+" : ""}${txt}</span>`;
function minToHm(m) { const s = m < 0 ? "-" : m > 0 ? "+" : ""; m = Math.abs(m || 0); return `${s}${Math.floor(m / 60)}:${p2(m % 60)}`; }
function hmToMin(t) {
  t = (t || "").trim();
  if (!t) return 0;
  const m = t.match(/^([+-]?)(\d+)(?::(\d{1,2}))?$/);
  if (!m) throw new Error("Übertrag als Stunden:Minuten angeben, z. B. +3:30 oder -1:15");
  const v = Number(m[2]) * 60 + Number(m[3] || 0);
  return m[1] === "-" ? -v : v;
}
const ic = (n) => `<svg class="ic" aria-hidden="true"><use href="#i-${n}"/></svg>`;
const okMsg = (el, text) => { el.innerHTML = `<span class="pos">${esc(text)}</span>`; setTimeout(() => { if (el.textContent === text) el.textContent = ""; }, 4000); };
const isAdmin = () => state.me && state.me.is_admin;
const store = { get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
                set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* egal */ } } };

// ---------- Start, Login, Reiter ----------
function showLogin() {
  $("appView").classList.add("hidden"); $("loginView").classList.remove("hidden");
  clearInterval(state.timer);
}

async function login() {
  $("loginErr").textContent = "";
  try {
    const body = { username: $("lu").value, password: $("lp").value };
    if (!$("otpWrap").classList.contains("hidden")) body.otp_code = $("lo").value.trim();
    let r;
    try { r = await api("auth/login", { method: "POST", body }); }
    catch (e) {
      if (e.message === "otp_required") {
        $("otpWrap").classList.remove("hidden"); $("lo").focus();
        throw new Error("Bitte den Zwei-Faktor-Code deines DSM-Kontos eingeben.");
      }
      throw e;
    }
    session.set(r.session_token || "");
    $("lp").value = ""; $("lo").value = ""; $("otpWrap").classList.add("hidden");
    await start();
  } catch (e) { $("loginErr").textContent = e.message; }
}

async function start() {
  state.me = await api("me");
  state.settings = await api("settings");
  if (isAdmin()) $("lanWarn").classList.toggle("hidden", !state.settings.lan_access || state.settings.lan_warn_dismissed || !!state.settings.lan_allow);
  if (window.zeTheme) zeTheme(state.me.theme_effective || "classic");
  // „Problem melden“: GitHub-Issue mit App-, DSM- und Python-Version plus aktuellem Design
  if (state.me.report_url && document.getElementById("bugLink")) {
    const design = { classic: "Klassisch", dsm: "Synology DSM", dark: "Dunkel", warm: "Warm & groß" }[state.me.theme_effective] || "";
    document.getElementById("bugLink").href = state.me.report_url + (design ? "&design=" + encodeURIComponent(design) : "");
  }
  $("loginView").classList.add("hidden"); $("appView").classList.remove("hidden");
  $("who").textContent = state.me.display_name + (isAdmin() ? " · Admin" : "") + (state.me.via_dsm ? " · über DSM" : "");
  $("logoutBtn").classList.toggle("hidden", !!state.me.via_dsm);
  $("pwCard").classList.toggle("hidden", !state.me.has_password);
  $("docsHint").classList.toggle("hidden", !!PROXY);
  document.body.classList.toggle("is-admin", isAdmin());
  $$(".admin").forEach(el => el.classList.toggle("hidden", !isAdmin()));
  $("empTip").classList.toggle("hidden", isAdmin());
  $("httpWarn").classList.toggle("hidden", !state.me.insecure_http);
  state.uid = state.uid || state.me.id;
  const now = new Date();
  state.month = state.month || `${now.getFullYear()}-${p2(now.getMonth() + 1)}`;
  state.year = state.year || now.getFullYear();
  if (isAdmin()) await loadUsers();
  $("ySelKind").innerHTML = Object.entries(state.settings.absence_kinds).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("");
  $("ySelRqKind").innerHTML = $("lvKind").innerHTML;  // gleiche Arten wie „Urlaub beantragen“
  const [wanted, wantedSec] = ((location.hash || "").slice(1) || store.get("tab") || "home").split("/");
  if (wantedSec) store.set("asec", wantedSec);
  try { const lc = await api("leave/count"); state.canDecide = lc.can_decide; state.canCalendar = lc.can_calendar; }
  catch (e) { state.canDecide = false; state.canCalendar = false; }
  $$(".decider").forEach(el => el.classList.toggle("hidden", !state.canCalendar));
  const allowed = ["home", "month", "year", "admin", "me"].concat(state.canCalendar ? ["team"] : []);
  await showTab(allowed.includes(wanted) && (wanted !== "admin" || isAdmin()) ? wanted : "home");
  clearInterval(state.timer);
  refreshRequestCount();
  state.timer = setInterval(() => {
    if (state.tab === "home") refreshHome().catch(() => {});
    refreshRequestCount();
  }, 60000);
}

async function showTab(name) {
  state.tab = name;
  $$("#tabs button").forEach(b => b.classList.toggle("active", b.dataset.tab === name));
  $$(".page").forEach(p => p.classList.toggle("hidden", p.dataset.page !== name));
  store.set("tab", name);
  history.replaceState(null, "", "#" + name);
  try {
    if (name === "home") { await refreshHome(); loadLeave().catch(e => { $("lvErr").textContent = e.message; }); }
    if (name === "month") await loadMonth();
    if (name === "year") await loadYear();
    if (name === "team") await loadTeam();
    if (name === "admin") { showAdminSec(store.get("asec") || "mitarbeiter"); await loadAdmin(); }
    if (name === "me") { loadMeMail(); showPinState(); showThemes(); loadMyRequests().catch(e => { $("myRqErr").textContent = e.message; }); await loadTokens(); }
  } catch (e) { if (e.message !== "Nicht angemeldet") console.error(e); }
}

async function loadUsers() {
  state.users = await api("users");
  const opts = state.users.map(u => `<option value="${u.id}">${esc(u.display_name)}</option>`).join("");
  $$(".userSel, .userSel2").forEach(sel => { sel.innerHTML = opts; sel.value = String(state.uid); sel.classList.remove("hidden"); });
}

// ---------- Übersicht ----------
async function refreshHome() {
  const st = await api("clock/status");
  $("state").textContent = st.status === "in" ? "Eingestempelt" : "Ausgestempelt";
  $("state").className = "state " + st.status;
  $("since").textContent = st.since ? "seit " + new Date(st.since).toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" }) + " Uhr" : "";
  $("clockBtn").textContent = st.status === "in" ? "Gehen" : "Kommen";
  $("clockBtn").dataset.action = st.status === "in" ? "out" : "in";
  $("sToday").textContent = st.today_total + " h";

  const t = todayIso();
  const mine = await api(`reports/user?from=${t}&to=${t}`);
  const a = mine.account;
  $("sGleit").innerHTML = signed(a.gleitzeit_s, a.gleitzeit + " h");
  $("sUe").innerHTML = signed(a.ueberstunden_s, a.ueberstunden + " h");
  const v = mine.vacation;
  $("sVac").textContent = v ? `${fmtDays(v.remaining)} Tage` : "–";
  $("sVacLabel").textContent = v ? `Resturlaub ${v.year}` : "Resturlaub";
  $("sSince").textContent = `Konten seit ${deDate(a.since)}` + (a.carryover_s || a.carryover_overtime_s ? " inkl. Übertrag" : "") +
    (v && v.planned ? ` · ${fmtDays(v.planned)} Urlaubstage geplant` : "");

  if (isAdmin()) {
    const ov = await api(`reports/overview?from=${t}&to=${t}`);
    $("teamTable").innerHTML = `<thead><tr><th></th><th>Name</th><th class="num">Heute</th><th class="num">Gleitzeit</th><th class="num">Überstunden</th><th class="num">Resturlaub</th></tr></thead><tbody>` +
      ov.users.map(u => `<tr><td><span class="dot ${u.present ? "in" : ""}" title="${u.present ? "anwesend" : "nicht da"}"></span></td>
        <td>${esc(u.display_name)}</td><td class="num">${u.worked}</td>
        <td class="num">${signed(u.account_gleitzeit_s, u.account_gleitzeit)}</td>
        <td class="num">${signed(u.account_ueberstunden_s, u.account_ueberstunden)}</td>
        <td class="num">${u.vacation_remaining == null ? "" : fmtDays(u.vacation_remaining)}</td></tr>`).join("") + "</tbody>";
  }
}

async function clockAction() {
  const btn = $("clockBtn"); btn.disabled = true;
  try {
    const result = await api("clock/" + btn.dataset.action, { method: "POST", body: { source: "web" } });
    if (!result.changed) alert(result.message);
    await refreshHome();
  }
  catch (e) { alert(e.message); } finally { btn.disabled = false; }
}

// ---------- Monat ----------
function monthRange() {
  const [y, m] = state.month.split("-").map(Number);
  return { from: `${y}-${p2(m)}-01`, to: `${y}-${p2(m)}-${p2(new Date(y, m, 0).getDate())}` };
}

function shiftMonth(delta) {
  const [y, m] = state.month.split("-").map(Number);
  const d = new Date(y, m - 1 + delta, 1);
  state.month = `${d.getFullYear()}-${p2(d.getMonth() + 1)}`;
  state.openDay = null;
  loadMonth();
}

async function loadMonth() {
  $("mMonth").value = state.month;
  const { from, to } = monthRange();
  const [rep, entries, cl, reqs] = await Promise.all([
    api(`reports/user?user_id=${state.uid}&from=${from}&to=${to}`),
    api(`entries?user_id=${state.uid}&from=${from}&to=${to}`),
    api(`closings?user_id=${state.uid}&month=${state.month}`),
    api(`requests?user_id=${state.uid}&status=offen`),
  ]);
  state.openReqs = {};
  reqs.forEach(r => { (state.openReqs[r.day] = state.openReqs[r.day] || []).push(r); });
  state.openReqEntries = new Set(reqs.filter(r => r.entry_id).map(r => r.entry_id));
  state.monthClosed = !!cl.closed;
  if (state.monthClosed) state.openDay = null;
  showClosing(cl);
  state.monthEntries = Object.fromEntries(entries.map(e => [e.id, e]));
  state.monthDays = Object.fromEntries(rep.days.map(d => [d.date, d]));
  const t = rep.totals;
  $("mStats").innerHTML = `
    <div class="stat"><span class="muted">Ist / Soll</span><b>${t.worked} / ${t.target}</b></div>
    <div class="stat"><span class="muted">Saldo Monat</span><b>${signed(t.diff_s, t.diff)}</b></div>
    <div class="stat"><span class="muted">davon Gleitzeit / Überstunden</span><b>${signed(t.gleitzeit_s, t.gleitzeit)} / ${signed(t.ueberstunden_s, t.ueberstunden)}</b></div>
    <div class="stat"><span class="muted">Urlaub im Monat</span><b>${fmtDays(rep.days.reduce((s, d) => s + d.vacation_days, 0))} Tage</b></div>`;
  // eigener Block unter den Kennzahlen (im Raster würde er die vier Kacheln zusammendrücken)
  $("mWarn").innerHTML = t.warnings ? `<span class="tag warn">${ic("alert")}${t.warnings} Hinweis${t.warnings === 1 ? "" : "e"} nach Arbeitszeitgesetz</span>
      <span class="muted small">über 10 Stunden am Tag oder weniger als 11 Stunden Ruhezeit – Details in der Tabelle</span>` : "";
  if (t.overlaps) $("mWarn").innerHTML += `${t.warnings ? "<br>" : ""}<span class="tag warn">${ic("alert")}${t.overlaps} Tag${t.overlaps === 1 ? "" : "e"} mit überlappenden Buchungen</span>
      <span class="muted small">diese Zeit zählt sonst doppelt – Tag antippen und korrigieren oder zusammenführen</span>`;
  const invalidDays = rep.days.filter(d => d.invalid_entry_ids?.length);
  if (invalidDays.length) {
    const count = invalidDays.reduce((n, d) => n + d.invalid_entry_ids.length, 0);
    $("mWarn").innerHTML += `<div class="row"><span class="tag warn">${ic("alert")}${count} Buchung${count === 1 ? "" : "en"} ohne gültige Dauer</span>
      <span class="muted small">Nicht als Arbeitszeit gezählt</span>
      ${invalidDays.map(d => state.monthClosed ? deShort(d.date) :
        `<button class="mini" data-review="${d.date}">${deShort(d.date)} prüfen</button>`).join(" ")}</div>`;
  }
  const today = todayIso();
  const rows = rep.days.map(d => {
    const off = (!d.workday || d.before_start) && !d.worked_s;
    const diff = d.diff_s ? signed(d.diff_s, d.diff) : "";
    const showUe = d.worked_s || d.target_s || d.overtime_day;
    const ue = isAdmin() && !state.monthClosed
      ? (showUe ? `<button class="ue ${d.overtime_day ? "on" : ""}" data-ue="${d.date}" title="Zeit über dem Tagessoll ins Überstunden-Konto">Ü</button>` : "")
      : (d.overtime_day || d.absence === "mehrarbeit" ? `<span class="ue ${d.diff_ueberstunden_s ? "on" : ""}">Ü</span>` : "");
    const info = d.absence_label ? `<span class="tag k k-${esc(d.absence)}">${esc(d.absence_label)}</span>` :
      (d.before_start && d.workday ? '<span class="muted small">vor Erfassungsbeginn</span>' : "");
    const brk = (d.breaks ? ` <span class="tag" title="Pause für diesen Tag nachgetragen – ersetzt den Standardabzug">${ic("pencil")}Pause ${esc(breakText(d.breaks))}</span>`
                : d.break_deducted_s ? ` <span class="muted small">−${Math.round(d.break_deducted_s / 60)} min Pause</span>` : "") +
      (d.travel_min ? ` <span class="tag" title="beim Stempeln dazugerechnete Wegezeit">+${d.travel_min} min Weg</span>` : "");
    // alle Stempelblöcke untereinander (Kommen- und Gehen-Spalte)
    const bl = d.blocks && d.blocks.length ? d.blocks : [];
    const kommen = bl.map(b => esc(b.in)).join("<br>");
    const gehen = bl.map(b => b.out ? esc(b.out) : "läuft").join("<br>");
    const warn = (d.warnings || []).map(w => `<span class="tag warn" title="${w.code === "max10"
      ? "Mehr als 10 Stunden Arbeitszeit an einem Tag (§ 3 Arbeitszeitgesetz)"
      : w.code === "pause" ? "Gesetzliche Mindestpause nicht erreicht (§ 4 Arbeitszeitgesetz: über 6 h 30 min, über 9 h 45 min) – Tag antippen, um Pausen nachzutragen"
      : "Weniger als 11 Stunden Ruhezeit seit dem letzten Arbeitstag (§ 5 Arbeitszeitgesetz)"}">${ic("alert")}${esc(w.text)}</span> `).join("");
    const pend = (state.openReqs[d.date] || []).length
      ? `<span class="tag pending" title="Korrekturantrag wartet auf Entscheidung">${ic("hourglass")}Antrag offen</span> ` : "";
    const invalid = d.invalid_entry_ids?.length ? '<span class="tag warn">Ungültige Dauer</span> ' : "";
    const ovl = d.overlap ? '<span class="tag warn" title="Zwei Buchungen laufen gleichzeitig – die Zeit zählt doppelt. Tag antippen und korrigieren oder zusammenführen.">' + ic("alert") + 'Überschneidung</span> ' : "";
    const check = d.needs_check ? '<span class="tag warn" title="Ausstempeln vergessen – die Buchung wurde automatisch beendet. Bitte Gehen-Zeit prüfen und korrigieren.">' + ic("alert") + 'bitte prüfen</span> ' : "";
    const row = `<tr class="day ${off ? "weekend" : ""} ${d.date === today ? "today" : ""}" data-day="${d.date}">
      <td>${d.weekday} ${deShort(d.date)}</td><td class="stamps">${kommen}</td><td class="stamps">${gehen}</td>
      <td class="num">${d.worked_s ? d.worked : ""}</td><td class="num">${d.target_s ? d.target : ""}</td>
      <td class="num">${diff}</td><td>${ue}</td><td>${pend}${invalid}${ovl}${check}${warn}${info}${brk}</td></tr>`;
    return row + (state.openDay === d.date ? (isAdmin() ? detailRow(d) : requestRow(d)) : "");
  }).join("");
  $("mTable").innerHTML = `<thead><tr><th>Tag</th><th>Kommen</th><th>Gehen</th><th class="num">Ist</th><th class="num">Soll</th><th class="num">Saldo</th><th></th><th></th></tr></thead>
    <tbody>${rows}</tbody><tfoot><tr><th>Summe</th><th></th><th></th><th class="num">${t.worked}</th><th class="num">${t.target}</th><th class="num">${signed(t.diff_s, t.diff)}</th><th></th><th></th></tr></tfoot>`;
}

// Monatsabschluss in der Monatsansicht
function showClosing(cl) {
  const fmt = (iso) => new Date(iso).toLocaleDateString("de-DE");
  let html = "";
  if (cl.closed) {
    html = `<span class="tag lock">${ic("lock")}abgeschlossen am ${fmt(cl.closed.closed_at)}${cl.closed.closed_by_name ? " von " + esc(cl.closed.closed_by_name) : ""}</span>
      <span class="muted small">Gleitzeit ${signed(cl.closed.gleitzeit_s, minToHm(Math.round(cl.closed.gleitzeit_s / 60)).replace("+", ""))} ·
      Überstunden ${signed(cl.closed.ueberstunden_s, minToHm(Math.round(cl.closed.ueberstunden_s / 60)).replace("+", ""))} festgeschrieben</span>`;
    if (isAdmin() && cl.can_reopen) html += ' <button class="mini" id="mReopen">Wieder öffnen</button>';
  } else if (isAdmin() && cl.can_close) {
    html = '<button class="mini" id="mClose">' + ic("lock") + 'Monat abschließen</button> <span class="muted small">sperrt Änderungen und schreibt die Kontostände fest</span>';
  } else if (isAdmin() && cl.next_month && cl.next_month < state.month && cl.last_closed !== undefined) {
    html = `<span class="muted small">Abschluss der Reihe nach – als Nächstes offen: ${esc(cl.next_month.slice(5))}/${esc(cl.next_month.slice(0, 4))}</span>`;
  }
  $("mClosing").innerHTML = html;
  const c = $("mClose"), r = $("mReopen");
  if (c) c.onclick = async () => {
    if (!confirm("Monat abschließen? Danach sind Buchungen, Abwesenheiten und Ü-Tage in diesem Monat gesperrt.")) return;
    try { await api("closings", { method: "POST", body: { user_id: state.uid, month: state.month } }); await loadMonth(); }
    catch (e) { $("mMsg").textContent = e.message; }
  };
  if (r) r.onclick = async () => {
    const reason = prompt("Begründung für das Wiederöffnen (steht im Änderungsprotokoll):");
    if (reason === null) return;
    try { await api("closings/reopen", { method: "POST", body: { user_id: state.uid, month: state.month, reason } }); await loadMonth(); }
    catch (e) { $("mMsg").textContent = e.message; }
  };
}

// Monatsabschluss in der Verwaltung
async function loadClosings() {
  const rows = await api("closings/overview");
  const lh = state.settings.close_last_day_hour ?? "";
  if (!$("clLastHour").options.length) {
    $("clLastHour").innerHTML = '<option value="">nein – erst ab dem 1.</option>' +
      Array.from({ length: 24 }, (_, h) => `<option value="${h}">ab ${p2(h)}:00 Uhr</option>`).join("");
  }
  $("clLastHour").value = String(lh);
  if (!$("clUntil").value) {
    const now = new Date(), tomorrow = new Date(now.getTime() + 864e5);
    // am letzten Tag ab der eingestellten Uhrzeit: laufenden Monat vorschlagen, sonst den Vormonat
    const lastDay = tomorrow.getDate() === 1 && lh !== "" && now.getHours() >= Number(lh);
    const d = lastDay ? now : new Date(now.getFullYear(), now.getMonth(), 0);
    $("clUntil").value = `${d.getFullYear()}-${p2(d.getMonth() + 1)}`;
  }
  $("clTable").innerHTML = `<thead><tr><th>Mitarbeiter</th><th>abgeschlossen bis</th><th>am</th><th>nächster offener Monat</th></tr></thead><tbody>` +
    rows.map(r => `<tr><td>${esc(r.display_name)}</td><td>${r.last_closed ? esc(r.last_closed.label) : '<span class="muted">–</span>'}</td>
      <td>${r.last_closed ? new Date(r.last_closed.closed_at).toLocaleDateString("de-DE") : ""}</td>
      <td>${r.next_month ? esc(r.next_month.slice(5) + "/" + r.next_month.slice(0, 4)) : ""}</td></tr>`).join("") + "</tbody>";
}
// Monatszusammenfassung aller Mitarbeiter (Download / sofort verschicken)
function sumMonth() {
  if (!$("sumMonth").value) {
    const d = new Date(); d.setDate(0);  // Vormonat
    $("sumMonth").value = `${d.getFullYear()}-${p2(d.getMonth() + 1)}`;
  }
  return $("sumMonth").value;
}
// Auswahl: "" = alle, "l<id>" = Verteiler, "b<id>" = Filiale
async function loadSumScope() {
  const keep = $("sumScope").value;
  const [lists, branches] = await Promise.all([api("summary-lists"), api("branches")]);
  state.sumLists = lists;
  $("sumScope").innerHTML = '<option value="">Alle Mitarbeiter</option>' +
    (lists.length ? `<optgroup label="Verteiler">${lists.map(l => `<option value="l${l.id}">${esc(l.name)} (${esc(l.scope)})</option>`).join("")}</optgroup>` : "") +
    (branches.length ? `<optgroup label="Filiale">${branches.map(b => `<option value="b${b.id}">${esc(b.name)}</option>`).join("")}</optgroup>` : "");
  if ([...$("sumScope").options].some(o => o.value === keep)) $("sumScope").value = keep;
  sumScopeChanged();
}
function sumScopeChanged() {
  const v = $("sumScope").value;
  const lists = state.sumLists || [];
  $("sumSend").disabled = v.startsWith("b") || (!v && !lists.length);
  $("sumSend").title = v.startsWith("b") ? "Verschickt wird an Verteiler – für eine Filiale bitte unter Verwaltung → Mail einen Verteiler anlegen"
    : !v ? "An alle Verteiler schicken" : "An diesen Verteiler schicken";
  $("sumSend").textContent = v.startsWith("l") ? "An diesen Verteiler schicken" : "An alle Verteiler schicken";
}
function sumQuery() {
  const v = $("sumScope").value;
  return v.startsWith("l") ? `&list_id=${v.slice(1)}` : v.startsWith("b") ? `&branch_id=${v.slice(1)}` : "";
}
async function sumDownload(file) {
  $("sumErr").textContent = "";
  const m = sumMonth();
  const opt = $("sumScope").selectedOptions[0];
  const suffix = $("sumScope").value ? "_" + (opt.textContent.split(" (")[0]).replace(/[^A-Za-z0-9ÄÖÜäöüß_-]+/g, "_") : "";
  const name = (file === "reports" ? `Arbeitszeitnachweise_${m}` : `Monatszusammenfassung_${m}`) + suffix + (file === "xlsx" ? ".xlsx" : ".pdf");
  try { await downloadFile(`api/v1/reports/summary?period=${m}&file=${file}${sumQuery()}`, name); }
  catch (e) { $("sumErr").textContent = e.message; }
}
async function sumSend() {
  $("sumErr").textContent = "";
  const m = sumMonth();
  const v = $("sumScope").value;
  const lists = (state.sumLists || []).filter(l => v ? "l" + l.id === v : l.recipients);
  if (!lists.length) { $("sumErr").textContent = "Noch kein Verteiler mit Adresse – bitte unter Verwaltung → Mail anlegen."; return; }
  const label = new Date(m + "-01T12:00").toLocaleDateString("de-DE", { month: "long", year: "numeric" });
  if (!confirm(`Monatszusammenfassung ${label} jetzt verschicken?\n\n` + lists.map(l => `• ${l.name}: ${l.recipients}`).join("\n"))) return;
  $("sumSend").disabled = true;
  try {
    const r = await api("reports/summary/mail", { method: "POST", body: { period: m, list_id: v ? Number(v.slice(1)) : null } });
    const ok = r.sent.map(x => `${x.list} (${x.to.join(", ")})`).join(" · ");
    if (r.errors.length) $("sumErr").textContent = "Verschickt: " + ok + " – Fehler: " + r.errors.join(" · ");
    else okMsg($("sumErr"), "Verschickt: " + ok + ".");
  }
  catch (e) { $("sumErr").textContent = e.message; }
  finally { sumScopeChanged(); }
}

// Verteiler (Verwaltung → Mail)
async function loadSumLists() {
  const [lists, branches] = await Promise.all([api("summary-lists"), api("branches")]);
  state.sumLists = lists; state.branches = branches;
  $("slList").innerHTML = lists.map(slBox).join("") || '<p class="muted small">Noch kein Verteiler.</p>';
  slWire();
}
function slBox(l) {
  const users = (state.allUsers || state.users || []).filter(u => u.active !== false || (l.user_ids || []).includes(u.id));
  const branches = state.branches || [];
  const id = l.id || "neu";
  const sel = !l.all_users;
  return `<div class="detailbox sumlist" data-slid="${id}">
    <div class="row">
      <label>Name <input class="slName" value="${esc(l.name || "")}" placeholder="z. B. Steuerbüro" style="width:180px"></label>
      <label>an <input class="slTo" value="${esc(l.recipients || "")}" placeholder="lohn@steuerbuero.de, chef@firma.de" style="width:300px"></label>
    </div>
    <div class="row">
      <label class="inline"><input type="radio" name="slAll${id}" class="slAll" value="1" ${sel ? "" : "checked"}> alle Mitarbeiter</label>
      <label class="inline"><input type="radio" name="slAll${id}" class="slAll" value="0" ${sel ? "checked" : ""}> Auswahl</label>
      <label class="inline"><input type="checkbox" class="slRep" ${l.with_reports !== false ? "checked" : ""}> Arbeitszeitnachweise mitschicken</label>
      <label class="inline"><input type="checkbox" class="slAuto" ${l.auto ? "checked" : ""}> automatisch verschicken</label>
      <label>wann <select class="slWhen">
        <option value="first" ${l.send_when !== "last" ? "selected" : ""}>am 1. des Folgemonats</option>
        <option value="last" ${l.send_when === "last" ? "selected" : ""}>am letzten Tag des Monats</option></select></label>
      <label>ab <select class="slHour">${Array.from({ length: 24 }, (_, h) =>
        `<option value="${h}" ${(l.send_hour ?? 6) === h ? "selected" : ""}>${p2(h)}:00</option>`).join("")}</select> Uhr</label>
    </div>
    <div class="slSel ${sel ? "" : "hidden"}">
      ${branches.length ? `<div class="row"><span class="muted small">Filialen:</span>${branches.map(b => `<label class="inline"><input type="checkbox" class="slB" value="${b.id}" ${(l.branch_ids || []).includes(b.id) ? "checked" : ""}> ${esc(b.name)}</label>`).join("")}</div>` : ""}
      <div class="row"><span class="muted small">${branches.length ? "und/oder einzelne Mitarbeiter:" : "Mitarbeiter:"}</span>${users.map(u => `<label class="inline"><input type="checkbox" class="slU" value="${u.id}" ${(l.user_ids || []).includes(u.id) ? "checked" : ""}> ${esc(u.display_name)}</label>`).join("")}</div>
    </div>
    <div class="row">
      ${l.id ? `<span class="muted small">${esc(l.scope || "")}</span>` : ""}
      <button class="mini primary" data-slact="save">Speichern</button>
      ${l.id ? '<button class="mini danger" data-slact="del">Löschen</button>' : '<button class="mini" data-slact="cancel">Abbrechen</button>'}
    </div>
  </div>`;
}
function slWire() {
  $$("#slList .sumlist").forEach(box => {
    $$(".slAll", box).forEach(r => r.onchange = () => box.querySelector(".slSel").classList.toggle("hidden", box.querySelector(".slAll:checked").value === "1"));
    $$("[data-slact]", box).forEach(b => b.onclick = () => slAction(b, box));
  });
}
async function slAction(btn, box) {
  $("slErr").textContent = "";
  const id = box.dataset.slid;
  try {
    if (btn.dataset.slact === "cancel") { box.remove(); return; }
    if (btn.dataset.slact === "del") {
      if (!confirm("Verteiler löschen? Er bekommt dann keine Zusammenfassung mehr.")) return;
      await api("summary-lists/" + id, { method: "DELETE" });
    } else {
      const body = { name: box.querySelector(".slName").value.trim(), recipients: box.querySelector(".slTo").value.trim(),
        all_users: box.querySelector(".slAll:checked").value === "1",
        branch_ids: $$(".slB", box).filter(c => c.checked).map(c => Number(c.value)),
        user_ids: $$(".slU", box).filter(c => c.checked).map(c => Number(c.value)),
        with_reports: box.querySelector(".slRep").checked, auto: box.querySelector(".slAuto").checked,
        send_when: box.querySelector(".slWhen").value, send_hour: Number(box.querySelector(".slHour").value) };
      await api(id === "neu" ? "summary-lists" : "summary-lists/" + id, { method: id === "neu" ? "POST" : "PUT", body });
      okMsg($("slErr"), "Verteiler gespeichert.");
    }
    await loadSumLists();
  } catch (e) { $("slErr").textContent = e.message; }
}
$("slAdd").onclick = () => {
  if (document.querySelector('#slList [data-slid="neu"]')) return;
  const first = !(state.sumLists || []).length;
  $("slList").insertAdjacentHTML(first ? "afterbegin" : "beforeend", slBox({ all_users: true, with_reports: true }));
  if (first) $$("#slList > p").forEach(p => p.remove());
  slWire();
};
$("sumScope").onchange = sumScopeChanged;
$("sumPdf").onclick = () => sumDownload("pdf");
$("sumXlsx").onclick = () => sumDownload("xlsx");
$("sumReports").onclick = () => sumDownload("reports");
$("sumSend").onclick = sumSend;
$("sumToMail").onclick = (ev) => { ev.preventDefault(); const b = document.querySelector('.atabs button[data-asec="mail"], button[data-asec="mail"]'); if (b) b.click(); };

$("clLastHour").onchange = async () => {
  try { state.settings = await api("settings", { method: "PATCH", body: { close_last_day_hour: $("clLastHour").value } });
        okMsg($("clErr"), $("clLastHour").value === "" ? "Abschluss wieder erst ab dem 1." : `Laufender Monat lässt sich am letzten Tag ab ${p2(Number($("clLastHour").value))}:00 Uhr abschließen.`); }
  catch (e) { $("clErr").textContent = e.message; }
};

async function closeAll() {
  const until = $("clUntil").value;
  $("clErr").textContent = "";
  if (!until) return;
  const label = new Date(until + "-01T12:00").toLocaleDateString("de-DE", { month: "long", year: "numeric" });
  if (!confirm(`Für alle aktiven Mitarbeiter alle offenen Monate bis einschließlich ${label} abschließen?`)) return;
  try {
    const r = await api("closings/all", { method: "POST", body: { until } });
    const errs = r.results.filter(x => x.error);
    const n = r.results.reduce((s, x) => s + x.closed.length, 0);
    await loadClosings();
    if (errs.length) $("clErr").innerHTML = `${n} Monat(e) abgeschlossen. Nicht möglich bei: ` +
      errs.map(x => `<b>${esc(x.display_name)}</b> – ${esc(x.error)}`).join("; ");
    else okMsg($("clErr"), `${n} Monat(e) abgeschlossen.`);
  } catch (e) { $("clErr").textContent = e.message; }
}

const SOURCE_LABEL = { web: "Web", shortcut: "Kurzbefehl", watch: "Apple Watch", kiosk: "Kiosk", nfc: "NFC", link: "Stempel-Link",
  manual: "nachgetragen", api: "API", import: "Import", correction: "Korrektur" };

// Buchungen, die sich mit einer anderen Buchung desselben Tages überschneiden
function overlapIds(entries) {
  entries = entries.filter(e => !e.invalid_duration);
  const ids = new Set();
  const t = (x, open) => x ? new Date(x).getTime() : open;
  for (let i = 0; i < entries.length; i++) for (let j = i + 1; j < entries.length; j++) {
    const a = entries[i], b = entries[j];
    if (t(a.start) < t(b.end, Infinity) && t(b.start) < t(a.end, Infinity)) { ids.add(a.id); ids.add(b.id); }
  }
  return ids;
}

// Fehlermeldung bei Überschneidung: Text + „Zur anderen Buchung“ (+ „Zusammenführen“ für Admins)
function conflictHtml(err, entryId) {
  const c = err.conflict;
  const other = c.day !== state.openDay;
  return `${esc(err.message)}
    <div class="row" style="margin-top:6px">
      ${other ? `<button class="mini" data-cf="goto" data-day="${esc(c.day)}">Zur anderen Buchung (${deDate(c.day)})</button>` : ""}
      ${entryId && isAdmin() ? `<button class="mini primary" data-cf="merge" data-id="${entryId}" data-with="${c.id}"
        title="Eine Buchung vom frühesten Beginn bis zum spätesten Ende – die andere wird gelöscht">Zu einer Buchung zusammenführen</button>` : ""}
      ${!other && !entryId ? '<span class="muted small">Die andere Buchung steht oben in diesem Tag.</span>' : ""}
    </div>`;
}

async function conflictAction(btn) {
  const box = btn.closest(".detailbox");
  const errEl = box.querySelector("[data-err]");
  try {
    if (btn.dataset.cf === "goto") {
      const day = btn.dataset.day;
      state.openDay = day;
      if (day.slice(0, 7) !== state.month) state.month = day.slice(0, 7);
      await loadMonth();
      const tr = document.querySelector(`#mTable tr.day[data-day="${day}"]`);
      if (tr) tr.scrollIntoView({ block: "center", behavior: "smooth" });
      return;
    }
    const row = box.querySelector(`[data-entry="${btn.dataset.id}"]`);
    const body = { with_id: Number(btn.dataset.with) };
    if (row) {
      body.start = row.querySelector(".es").value;
      if (row.querySelector(".ee").value) body.end = row.querySelector(".ee").value;
    }
    if (!confirm("Beide Buchungen zu einer zusammenführen? Die andere Buchung wird dabei gelöscht (steht im Änderungsprotokoll).")) return;
    await api(`entries/${btn.dataset.id}/merge`, { method: "POST", body });
    await loadMonth();
  } catch (e) {
    if (e.conflict) errEl.innerHTML = conflictHtml(e, null); else errEl.textContent = e.message;
  }
}

function durationWarning(e) {
  if (!e.invalid_duration) return "";
  return `<span class="tag warn">${ic("alert")}#${e.id} · Ungültige Dauer · ${esc(e.start.slice(11, 19))}–${esc(e.end.slice(11, 19))}</span>`;
}

function detailRow(d) {
  const kinds = state.settings.absence_kinds;
  const entries = d.entry_ids.map(id => state.monthEntries[id]).filter(Boolean);
  const ovl = overlapIds(entries);
  const ent = entries.map(e => `
    <div class="row ${ovl.has(e.id) ? "ovl" : ""}" data-entry="${e.id}">
      ${durationWarning(e)}
      <input type="datetime-local" class="es" ${e.invalid_duration ? 'step="1"' : ""} value="${e.start.slice(0, e.invalid_duration ? 19 : 16)}">
      <span>–</span>
      <input type="datetime-local" class="ee" ${e.invalid_duration ? 'step="1"' : ""} value="${e.end ? e.end.slice(0, e.invalid_duration ? 19 : 16) : ""}" ${e.end ? "" : 'placeholder="läuft"'}>
      <input class="en" placeholder="Notiz" value="${esc(e.note || "")}" style="width:180px">
      <button class="mini" data-act="save-entry">Speichern</button>
      <button class="mini danger" data-act="del-entry">Löschen</button>
      <span class="muted small">${esc(SOURCE_LABEL[e.source] || e.source)}${e.travel_in_min || e.travel_out_min ? ` · Weg +${e.travel_in_min}/+${e.travel_out_min} min` : ""}${e.edited ? " · korrigiert" : ""}</span>
      ${ovl.has(e.id) ? `<span class="tag warn">${ic("alert")}überschneidet sich</span>` : ""}
    </div>`).join("") || '<span class="muted small">Keine Buchungen an diesem Tag.</span>';
  const ovlHint = ovl.size === 2 && isAdmin()
    ? `<div class="row"><span class="muted small">Zwei Buchungen laufen gleichzeitig – Zeiten korrigieren oder</span>
        <button class="mini" data-cf="merge" data-id="${[...ovl][0]}" data-with="${[...ovl][1]}">zu einer zusammenführen</button></div>` : "";
  const kindOpts = Object.entries(kinds).map(([k, v]) => `<option value="${k}" ${d.absence_id && d.absence === k ? "selected" : ""}>${esc(v)}</option>`).join("");
  return `<tr class="detail"><td colspan="8"><div class="detailbox">
    <b>${d.weekday} ${deDate(d.date)}${d.holiday ? " · " + esc(d.holiday) : ""}</b>
    ${ent}
    ${ovlHint}
    <div class="row">
      <span class="muted small">Nachtragen:</span>
      <input type="time" class="ns" value="08:00"> <span>–</span> <input type="time" class="ne" value="16:00">
      <input class="nn" placeholder="Notiz" style="width:180px">
      <button class="mini primary" data-act="add-entry">Hinzufügen</button>
      <span class="muted small">Ende vor Beginn = über Mitternacht</span>
    </div>
    <div class="row">
      <span class="muted small">Abwesenheit:</span>
      <select class="ak">${kindOpts}</select>
      <label class="inline"><input type="checkbox" class="ah" ${d.half_day ? "checked" : ""}> halber Tag</label>
      <button class="mini" data-act="set-abs">${d.absence_id ? "Ändern" : "Eintragen"}</button>
      ${d.absence_id ? '<button class="mini danger" data-act="del-abs">Entfernen</button>' : ""}
    </div>
    ${breakEditor(d)}
    <div class="err" data-err></div>
  </div></td></tr>`;
}

// ---------- Pausen je Tag ----------
function breakText(list) {
  return (list || []).map(b => b.start ? `${b.start}–${b.end}` : b.minutes ? `${b.minutes} min` : "keine").join(", ");
}
function breakRowHtml(b) {
  b = b || {};
  return `<div class="row brow">
    <input type="time" class="bs" value="${b.start || ""}"><span>–</span><input type="time" class="be" value="${b.end || ""}">
    <span class="muted small">oder</span>
    <input type="number" class="bm w80" min="0" max="600" placeholder="min" value="${!b.start && b.minutes != null ? b.minutes : ""}">
    <button class="mini" data-brk="del" title="Diese Pause entfernen">✕</button>
  </div>`;
}
function breakEditor(d) {
  if (!d.worked_s && !d.breaks && !(d.entry_ids || []).length) return "";
  const self = (state.settings && state.settings.break_self_service) || "approval";
  const mine = !isAdmin();
  if (mine && self === "off") {
    return `<div class="brk"><span class="muted small">Pausen: ${d.breaks ? esc(breakText(d.breaks)) + " (nachgetragen)" : "Standard"} –
      nachtragen können bei euch nur Administratoren.</span></div>`;
  }
  const taken = Math.round((d.break_taken_s || 0) / 60);
  const status = d.breaks ? `nachgetragen: <b>${esc(breakText(d.breaks))}</b> – ersetzt den Standardabzug`
    : `Standard${d.break_deducted_s ? ` (−${Math.round(d.break_deducted_s / 60)} min abgezogen)` : ""}${taken ? `, ausgestempelt ${taken - Math.round((d.break_deducted_s || 0) / 60)} min` : ""}`;
  const rows = (d.breaks && d.breaks.length ? d.breaks : [null]).map(breakRowHtml).join("");
  const hint = mine && self === "approval" ? "Wird als Antrag gestellt und gilt nach der Freigabe." : mine ? "Wird sofort übernommen und protokolliert." : "";
  return `<div class="brk" data-day="${d.date}">
    <div class="row"><span class="muted small">Pausen an diesem Tag – ${status}</span></div>
    <div class="brows">${rows}</div>
    <div class="row">
      <button class="mini" data-brk="add">+ weitere Pause</button>
      ${mine && self === "approval" ? '<input class="br" placeholder="Begründung (optional)" maxlength="300" style="width:220px">' : ""}
      <button class="mini primary" data-brk="save">${mine && self === "approval" ? "Pausen beantragen" : "Pausen speichern"}</button>
      ${d.breaks ? `<button class="mini" data-brk="reset">${mine && self === "approval" ? "Standard beantragen" : "Standard wiederherstellen"}</button>` : ""}
      <span class="muted small">${hint} Uhrzeit von–bis oder nur die Dauer; ausgestempelte Pausen zählen automatisch mit.</span>
    </div>
  </div>`;
}
async function breakAction(btn) {
  const box = btn.closest(".brk");
  const errEl = btn.closest(".detailbox").querySelector("[data-err]");
  errEl.textContent = "";
  const act = btn.dataset.brk;
  if (act === "add") { box.querySelector(".brows").insertAdjacentHTML("beforeend", breakRowHtml()); return; }
  if (act === "del") { btn.closest(".brow").remove(); return; }
  let list = null;
  if (act === "save") {
    list = [];
    for (const r of box.querySelectorAll(".brow")) {
      const s = r.querySelector(".bs").value, e = r.querySelector(".be").value, m = r.querySelector(".bm").value;
      if (s || e) list.push({ start: s, end: e });
      else if (m !== "") list.push({ minutes: Number(m) });
    }
    if (!list.length) { errEl.textContent = "Bitte mindestens eine Pause eintragen – für „keine Pause“ 0 Minuten."; return; }
  } else if (!confirm("Für diesen Tag wieder den Standard-Pausenabzug verwenden?")) return;
  try {
    const reasonEl = box.querySelector(".br");
    const r = await api("breaks", { method: "PUT", body: { user_id: state.uid, day: box.dataset.day, breaks: list,
      reason: reasonEl ? reasonEl.value.trim() || null : null } });
    await loadMonth();
    if (r.status === "requested") { refreshRequestCount(); okMsg($("mMsg"), "Pausen beantragt – sie gelten, sobald der Antrag freigegeben ist."); }
  } catch (e) { errEl.textContent = e.message; }
}

async function onMonthClick(e) {
  const ueBtn = e.target.closest("[data-ue]");
  if (ueBtn) {
    e.stopPropagation();
    await api("dayflags", { method: "PUT", body: { user_id: state.uid, day: ueBtn.dataset.ue, overtime: !ueBtn.classList.contains("on") } });
    return loadMonth();
  }
  const brkBtn = e.target.closest("[data-brk]");
  if (brkBtn) return breakAction(brkBtn);
  const cfBtn = e.target.closest("[data-cf]");
  if (cfBtn) return conflictAction(cfBtn);
  const rqBtn = e.target.closest("[data-rq]");
  if (rqBtn) return requestAction(rqBtn);
  const actBtn = e.target.closest("[data-act]");
  if (actBtn) return detailAction(actBtn);
  if (e.target.closest("tr.detail")) return;
  const tr = e.target.closest("tr.day");
  if (!tr || state.monthClosed) return;
  // Admins bearbeiten direkt; Mitarbeiter stellen für ihre eigenen Tage einen Antrag
  if (!isAdmin() && (state.uid !== state.me.id || tr.dataset.day > todayIso())) return;
  state.openDay = state.openDay === tr.dataset.day ? null : tr.dataset.day;
  loadMonth();
}

// ---------- Korrekturanträge (Mitarbeiter) ----------
function requestRow(d) {
  const entries = d.entry_ids.map(id => state.monthEntries[id]).filter(Boolean);
  const pending = state.openReqs[d.date] || [];
  const ovl = overlapIds(entries);
  const ent = entries.map(e => {
    const busy = state.openReqEntries.has(e.id);
    return `<div class="row ${ovl.has(e.id) ? "ovl" : ""}" data-entry="${e.id}">
      ${durationWarning(e)}
      <input type="datetime-local" class="es" ${e.invalid_duration ? 'step="1"' : ""} value="${e.start.slice(0, e.invalid_duration ? 19 : 16)}">
      <span>–</span>
      <input type="datetime-local" class="ee" ${e.invalid_duration ? 'step="1"' : ""} value="${e.end ? e.end.slice(0, e.invalid_duration ? 19 : 16) : ""}">
      ${busy ? '<span class="tag pending">' + ic("hourglass") + 'Antrag offen</span>'
             : `<button class="mini" data-rq="change">Änderung beantragen</button>
                <button class="mini danger" data-rq="delete">Löschung beantragen</button>`}
    </div>`;
  }).join("");
  const pend = pending.map(r => `<div class="small">${ic("hourglass")}<b>${esc(r.kind_label)}</b> ${esc(r.new_text || r.old_text)} – „${esc(r.reason)}“
      <button class="mini" data-rq="withdraw" data-rid="${r.id}">Zurückziehen</button></div>`).join("");
  return `<tr class="detail"><td colspan="8"><div class="detailbox">
    <b>${d.weekday} ${deDate(d.date)}</b> <span class="muted small">– Korrektur beantragen</span>
    ${ent || '<div class="muted small">Keine Buchung an diesem Tag.</div>'}
    <div class="row">
      <span class="muted small">Nachtragen:</span>
      <input type="time" class="ns" value="07:00"><span>–</span><input type="time" class="ne" value="15:30">
      <button class="mini" data-rq="add">Nachtrag beantragen</button>
      <span class="muted small">Gehen vor Kommen = über Mitternacht</span>
    </div>
    <div class="row"><input class="rr" placeholder="Begründung (Pflicht), z. B. „Stempeln vergessen“" style="flex:1;min-width:240px" maxlength="300"></div>
    ${pend}
    ${breakEditor(d)}
    <div class="err" data-err></div>
  </div></td></tr>`;
}

async function requestAction(btn) {
  const box = btn.closest(".detailbox");
  const errEl = box.querySelector("[data-err]");
  const day = state.openDay;
  const reason = box.querySelector(".rr").value.trim();
  errEl.textContent = "";
  try {
    const kind = btn.dataset.rq;
    if (kind === "withdraw") {
      await api(`requests/${btn.dataset.rid}/withdraw`, { method: "POST" });
    } else {
      if (reason.length < 3) throw new Error("Bitte eine kurze Begründung eintragen.");
      const body = { kind, reason };
      if (kind === "add") {
        const s = box.querySelector(".ns").value, en = box.querySelector(".ne").value;
        if (!s || !en) throw new Error("Bitte Kommen und Gehen angeben");
        let endDay = day;
        if (en === s && !confirm("Gleiche Uhrzeiten ergeben eine 24-Stunden-Schicht. Fortfahren?")) return;
        if (en <= s) { const d = new Date(day + "T12:00"); d.setDate(d.getDate() + 1); endDay = isoDay(d); }
        body.start = `${day}T${s}`; body.end = `${endDay}T${en}`;
      } else {
        const row = btn.closest("[data-entry]");
        body.entry_id = Number(row.dataset.entry);
        if (kind === "change") {
          body.start = row.querySelector(".es").value; body.end = row.querySelector(".ee").value;
          if (!body.start || !body.end) throw new Error("Bitte Kommen und Gehen angeben");
        } else if (!confirm("Löschung dieser Buchung beantragen?")) return;
      }
      await api("requests", { method: "POST", body });
    }
    await loadMonth();
    refreshRequestCount();
  } catch (e) { if (e.conflict) errEl.innerHTML = conflictHtml(e, null); else errEl.textContent = e.message; }
}

const RQ_STATUS = { offen: "offen", genehmigt: "✓ genehmigt", abgelehnt: "✗ abgelehnt", zurueckgezogen: "zurückgezogen" };
const fmtDT = (iso) => iso ? new Date(iso).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" }) : "";
function rqChange(r) {
  if (r.kind === "breaks") return `Pausen am ${deDate(r.day)}: ${esc(r.old_text)}<br>→ ${esc(r.new_text)}`;
  return r.kind === "add" ? `neu: ${esc(r.new_text)}` : r.kind === "delete" ? `löschen: ${esc(r.old_text)}`
    : `${esc(r.old_text)}<br>→ ${esc(r.new_text)}`;
}

async function loadMyRequests() {
  const rows = await api("requests?limit=50");
  $("myRqTable").innerHTML = rows.length ? `<thead><tr><th>gestellt</th><th>Art</th><th>Änderung</th><th>Begründung</th><th>Status</th><th></th></tr></thead><tbody>` +
    rows.map(r => `<tr><td>${fmtDT(r.created_at)}</td><td>${esc(r.kind_label)}</td><td class="small">${rqChange(r)}</td>
      <td class="small">${esc(r.reason)}</td>
      <td class="st-${esc(r.status)}">${RQ_STATUS[r.status] || esc(r.status)}${r.decision_note ? `<div class="muted small">${esc(r.decision_note)}</div>` : ""}</td>
      <td>${r.status === "offen" ? `<button class="mini" data-wd="${r.id}">Zurückziehen</button>` : ""}</td></tr>`).join("") + "</tbody>"
    : '<tbody><tr><td class="muted">Noch keine Anträge.</td></tr></tbody>';
  $$("#myRqTable [data-wd]").forEach(b => b.onclick = async () => {
    try { await api(`requests/${b.dataset.wd}/withdraw`, { method: "POST" }); await loadMyRequests(); refreshRequestCount(); }
    catch (e) { $("myRqErr").textContent = e.message; }
  });
}

// ---------- Korrekturanträge (Verwaltung) ----------
async function loadAdminRequests() {
  const rows = await api(`requests?all_users=true${$("rqDone").checked ? "&limit=60" : "&status=offen"}`);
  $("rqTable").innerHTML = rows.length ? `<thead><tr><th>Mitarbeiter</th><th>gestellt</th><th>Art</th><th>Änderung</th><th>Begründung</th><th></th></tr></thead><tbody>` +
    rows.map(r => `<tr><td>${esc(r.display_name)}</td><td>${fmtDT(r.created_at)}</td><td>${esc(r.kind_label)}</td>
      <td class="small">${rqChange(r)}</td><td class="small">${esc(r.reason)}</td>
      <td>${r.status === "offen"
        ? `<button class="mini primary" data-ok="${r.id}">Genehmigen</button> <button class="mini danger" data-no="${r.id}">Ablehnen</button>`
        : `<span class="st-${esc(r.status)}">${RQ_STATUS[r.status] || esc(r.status)}</span>
           <div class="muted small">${r.decided_by_name ? esc(r.decided_by_name) + ", " : ""}${fmtDT(r.decided_at)}${r.decision_note ? " – " + esc(r.decision_note) : ""}</div>`}</td></tr>`).join("") + "</tbody>"
    : '<tbody><tr><td class="muted">Keine offenen Anträge.</td></tr></tbody>';
  $$("#rqTable [data-ok]").forEach(b => b.onclick = () => decideRequest(b.dataset.ok, true));
  $$("#rqTable [data-no]").forEach(b => b.onclick = () => decideRequest(b.dataset.no, false));
}
async function decideRequest(id, ok) {
  $("rqErr").textContent = "";
  const note = ok ? "" : prompt("Warum wird der Antrag abgelehnt? (geht per Mail an den Mitarbeiter)");
  if (!ok && !note) return;
  try {
    await api(`requests/${id}/${ok ? "approve" : "reject"}`, { method: "POST", body: { note } });
    okMsg($("rqErr"), ok ? "Genehmigt und übernommen." : "Abgelehnt.");
    await loadAdminRequests(); refreshRequestCount();
  } catch (e) { $("rqErr").textContent = e.message; }
}

// ---------- Änderungsprotokoll ----------
const AUDIT_PAGE = 100;
const audit = { rows: [], last: null };
async function initAudit() {
  if (!$("alCat").dataset.ready) {
    const cats = await api("audit/categories");
    $("alCat").innerHTML = '<option value="">alle</option>' + Object.entries(cats).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("");
    $("alCat").dataset.ready = "1";
  }
  const cur = $("alUser").value;
  $("alUser").innerHTML = '<option value="">alle</option>' + state.users.map(u => `<option value="${u.id}">${esc(u.display_name)}</option>`).join("");
  $("alUser").value = cur;
  await loadAudit(false);
}
function auditFilter() {
  const p = new URLSearchParams();
  for (const [k, id] of [["user_id", "alUser"], ["from", "alFrom"], ["to", "alTo"], ["category", "alCat"], ["q", "alQ"]]) {
    const v = $(id).value.trim(); if (v) p.set(k, v);
  }
  return p;
}
async function loadAudit(more) {
  $("alErr").textContent = "";
  const p = auditFilter(); p.set("limit", AUDIT_PAGE);
  if (more && audit.last) p.set("before_id", audit.last);
  const rows = await api("audit?" + p.toString());
  audit.rows = more ? audit.rows.concat(rows) : rows;
  audit.last = rows.length ? rows[rows.length - 1].id : audit.last;
  const fmt = (iso) => iso ? new Date(iso).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" }) : "";
  $("alTable").innerHTML = audit.rows.length ? `<thead><tr><th>Zeitpunkt</th><th>Wer</th><th>Betrifft</th><th>Aktion</th><th>Details</th></tr></thead><tbody>` +
    audit.rows.map(r => `<tr class="cat-${esc(r.category)}"><td class="nowrap">${fmt(r.ts_local)}</td>
      <td>${r.actor ? esc(r.actor) : '<span class="muted">System</span>'}</td>
      <td>${r.subject && r.subject !== r.actor ? esc(r.subject) : r.subject ? '<span class="muted">selbst</span>' : ""}</td>
      <td class="nowrap">${esc(r.label)}</td><td class="small">${esc(r.text)}</td></tr>`).join("") + "</tbody>"
    : '<tbody><tr><td class="muted">Keine Einträge für diese Auswahl.</td></tr></tbody>';
  $("alMore").classList.toggle("hidden", rows.length < AUDIT_PAGE);
  $("alCount").textContent = audit.rows.length ? `${audit.rows.length} Einträge angezeigt` : "";
}

// ---------- Kiosk ----------
async function loadKiosks() {
  const [list, branches] = await Promise.all([api("kiosks"), api("branches")]);
  state.branches = branches;
  const fmt = (iso) => iso ? new Date(iso).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" }) : "noch nie";
  const brOpts = (sel) => `<option value="">alle Mitarbeiter</option>` +
    branches.map(b => `<option value="${b.id}" ${b.id === sel ? "selected" : ""}>${esc(b.name)}</option>`).join("");
  $("kBranchWrap").classList.toggle("hidden", !branches.length);
  $("kBranch").innerHTML = brOpts(null);
  const lay = { tiles: "große Kacheln", small: "kleine Kacheln", list: "Liste" };
  const secs = [2, 3, 4, 5, 7, 10, 15];
  $("kTable").innerHTML = list.length ? `<thead><tr><th>Tablet</th>${branches.length ? "<th>Filiale</th>" : ""}<th>Darstellung</th><th>Bestätigung</th><th>freigeschaltet</th><th>zuletzt benutzt</th><th></th></tr></thead><tbody>` +
    list.map(k => `<tr data-kid="${k.id}"><td>${esc(k.name)}</td>${branches.length ? `<td><select data-kset="branch_id">${brOpts(k.branch_id)}</select></td>` : ""}
      <td class="nowrap"><select data-kset="layout">${Object.entries(lay).map(([v, t]) => `<option value="${v}" ${k.layout === v ? "selected" : ""}>${t}</option>`).join("")}</select>
        <label class="inline small"><input type="checkbox" data-kset="present_first" ${k.present_first ? "checked" : ""}> Anwesende zuerst</label></td>
      <td><select data-kset="done_seconds" title="So lange bleibt „Hallo …“ / „Tschüss …“ stehen. Antippen schließt sofort.">${secs.map(n => `<option value="${n}" ${k.done_seconds === n ? "selected" : ""}>${n} Sek.</option>`).join("")}</select></td>
      <td>${fmt(k.created_at)}</td><td>${fmt(k.last_used_at)}</td>
      <td><button class="mini danger" data-kdel="${k.id}">Sperren</button></td></tr>`).join("") + "</tbody>"
    : '<tbody><tr><td class="muted">Noch kein Tablet freigeschaltet.</td></tr></tbody>';
  $$("#kTable [data-kdel]").forEach(b => b.onclick = async () => {
    if (!confirm("Dieses Tablet sperren? Es zeigt danach „nicht freigeschaltet“.")) return;
    try { await api("kiosks/" + b.dataset.kdel, { method: "DELETE" }); await loadKiosks(); } catch (e) { $("kErr").textContent = e.message; }
  });
  $$("#kTable [data-kset]").forEach(el => el.onchange = async () => {
    const f = el.dataset.kset;
    const v = f === "present_first" ? el.checked : f === "layout" ? el.value : f === "branch_id" ? (el.value ? Number(el.value) : null) : Number(el.value);
    try { await api("kiosks/" + el.closest("tr").dataset.kid, { method: "PATCH", body: { [f]: v } });
          okMsg($("kErr"), "Gespeichert – das Tablet übernimmt es innerhalb von 30 Sekunden."); }
    catch (e) { $("kErr").textContent = e.message; }
  });
  showBranches();
}

// Filialen: Name + Mitarbeiter-Häkchen
function showBranches() {
  const users = (state.allUsers || state.users || []).filter(u => u.active !== false);
  $("brList").innerHTML = (state.branches || []).map(b => `<div class="detailbox branch" data-bid="${b.id}">
      <div class="row"><input class="brn" value="${esc(b.name)}" style="width:180px">
        <span class="muted small">${b.user_ids.length} Mitarbeiter</span>
        <button class="mini primary" data-bract="save">Speichern</button>
        <button class="mini danger" data-bract="del">Löschen</button></div>
      <div class="row">${users.map(u => `<label class="inline"><input type="checkbox" class="bru" value="${u.id}" ${b.user_ids.includes(u.id) ? "checked" : ""}> ${esc(u.display_name)}</label>`).join("")}</div>
    </div>`).join("") || '<p class="muted small">Noch keine Filialen – alle Tablets zeigen alle Mitarbeiter.</p>';
}
async function branchAction(btn) {
  const box = btn.closest(".branch"); const id = box.dataset.bid; $("brErr").textContent = "";
  try {
    if (btn.dataset.bract === "del") {
      if (!confirm("Filiale löschen? Tablets dieser Filiale zeigen danach wieder alle Mitarbeiter.")) return;
      state.branches = await api("branches/" + id, { method: "DELETE" });
    } else {
      state.branches = await api("branches/" + id, { method: "PATCH", body: { name: box.querySelector(".brn").value.trim(),
        user_ids: $$(".bru", box).filter(c => c.checked).map(c => Number(c.value)) } });
      okMsg($("brErr"), "Gespeichert.");
    }
    await loadKiosks();
  } catch (e) { $("brErr").textContent = e.message; }
}
async function newBranch() {
  $("brErr").textContent = "";
  try {
    await api("branches", { method: "POST", body: { name: $("brName").value.trim() } });
    $("brName").value = "";
    await loadKiosks();
  } catch (e) { $("brErr").textContent = e.message; }
}
async function newKiosk() {
  $("kErr").textContent = "";
  try {
    const r = await api("kiosks", { method: "POST", body: { name: $("kName").value.trim() || "Tablet", host_hint: location.hostname,
      branch_id: $("kBranch").value ? Number($("kBranch").value) : null } });
    $("kBox").innerHTML = `<div>${r.qr_svg.replace(/<\?xml[^>]*>/, "")}</div>
      <div><b>Mit dem Tablet scannen</b> oder den Link dort öffnen. Danach ist das Tablet dauerhaft freigeschaltet –
        den Link nicht weitergeben.<br><span class="small muted">iPad: den Link in Safari öffnen und <b>von dort</b> über
        Teilen → „Zum Home-Bildschirm“ speichern – dann steckt der Schlüssel im Symbol.</span><br><br><code>${esc(r.url)}</code><br><br>
        <button class="mini" id="kCopy">Link kopieren</button></div>`;
    $("kBox").classList.remove("hidden");
    $("kCopy").onclick = async () => { try { await navigator.clipboard.writeText(r.url); $("kCopy").textContent = "Kopiert ✓"; } catch (e) { prompt("Link:", r.url); } };
    await loadKiosks();
  } catch (e) { $("kErr").textContent = e.message; }
}
function showPinState() {
  $("pinState").innerHTML = state.me.has_pin ? '<b class="pos">PIN ist gesetzt.</b>' : "<b>Noch keine PIN gesetzt.</b>";
  $("pinDel").classList.toggle("hidden", !state.me.has_pin);
}
async function savePin(remove) {
  $("pinErr").textContent = "";
  try {
    if (!remove) {
      const a = $("pinNew").value.trim(), b = $("pinNew2").value.trim();
      if (!/^\d{4,6}$/.test(a)) throw new Error("Die PIN muss aus 4 bis 6 Ziffern bestehen.");
      if (a !== b) throw new Error("Die beiden PINs stimmen nicht überein.");
      await api("me/pin", { method: "PUT", body: { pin: a } });
    } else {
      if (!confirm("PIN entfernen? Du erscheinst dann nicht mehr am Kiosk-Tablet.")) return;
      await api("me/pin", { method: "PUT", body: { pin: null } });
    }
    $("pinNew").value = $("pinNew2").value = "";
    state.me = await api("me"); showPinState();
    okMsg($("pinErr"), remove ? "PIN entfernt." : "PIN gespeichert.");
  } catch (e) { $("pinErr").textContent = e.message; }
}

async function refreshRequestCount() {
  try {
    const [c, l] = await Promise.all([api("requests/count"), api("leave/count")]);
    const set = (el, n) => { el.textContent = n || ""; el.classList.toggle("hidden", !n); };
    set($("badgeAdmin"), c.all || 0);
    set($("badgeAntraege"), c.all || 0);
    set($("badgeMe"), c.mine || 0);
    set($("badgeHome"), l.decide || 0);
    state.canDecide = l.can_decide;
    state.canCalendar = l.can_calendar;
    $$(".decider").forEach(el => el.classList.toggle("hidden", !l.can_calendar));
  } catch (e) { /* egal */ }
}

// ---------- Urlaubsanträge ----------
const LV_STATUS = { offen: '<span class="tag">offen</span>', genehmigt: '<span class="pos">genehmigt</span>',
                    abgelehnt: '<span class="neg">abgelehnt</span>', zurueckgezogen: '<span class="muted">zurückgezogen</span>' };
async function loadLeave() {
  const [mine, cnt] = await Promise.all([api("leave"), api("leave/count")]);
  state.canDecide = cnt.can_decide;
  $("lvWho").textContent = state.me.manager_name ? `Der Antrag geht an ${state.me.manager_name} (Vorgesetzte/r).`
                                                 : "Der Antrag geht an die Administratoren.";
  $("lvMine").innerHTML = mine.length ? "<thead><tr><th>Art</th><th>Zeitraum</th><th class=\"num\">Tage</th><th>Status</th><th>Bemerkung</th><th></th></tr></thead><tbody>" +
    mine.map(r => `<tr><td>${esc(r.kind_label)}</td><td>${esc(r.span)}</td><td class="num">${fmtDays(r.days)}</td>
      <td>${LV_STATUS[r.status] || esc(r.status)}${r.decided_by_name ? ` <span class="muted small">(${esc(r.decided_by_name)})</span>` : ""}</td>
      <td class="small">${esc(r.decision_note || r.note || "")}</td>
      <td>${r.status === "offen" ? `<button class="mini" data-lvw="${r.id}">Zurückziehen</button>` : ""}</td></tr>`).join("") + "</tbody>"
    : '<tbody><tr><td class="muted">Noch keine Anträge.</td></tr></tbody>';
  $$("#lvMine [data-lvw]").forEach(b => b.onclick = async () => {
    if (!confirm("Antrag zurückziehen?")) return;
    try { await api(`leave/${b.dataset.lvw}/withdraw`, { method: "POST" }); await loadLeave(); } catch (e) { $("lvErr").textContent = e.message; }
  });
  $("lvDecideCard").classList.toggle("hidden", !cnt.can_decide);
  if (cnt.can_decide) await loadLeaveDecide();
  refreshRequestCount();
}
async function loadLeaveDecide() {
  const list = await api("leave?scope=decide" + ($("lvDecideAll").checked ? "" : "&status=offen"));
  $("lvDecide").innerHTML = list.length ? "<thead><tr><th>Mitarbeiter</th><th>Art</th><th>Zeitraum</th><th class=\"num\">Tage</th><th class=\"num\">Resturlaub</th><th>Bemerkung</th><th>Status</th><th></th></tr></thead><tbody>" +
    list.map(r => `<tr><td>${esc(r.display_name)}</td><td>${esc(r.kind_label)}</td><td>${esc(r.span)}${ovlHtml(r)}</td><td class="num">${fmtDays(r.days)}</td>
      <td class="num">${r.vacation_remaining != null ? fmtDays(r.vacation_remaining) : ""}</td>
      <td class="small">${esc(r.decision_note || r.note || "")}</td><td>${LV_STATUS[r.status] || esc(r.status)}</td>
      <td class="nowrap">${r.can_decide ? `<button class="mini primary" data-lva="${r.id}">Genehmigen</button>
        <button class="mini danger" data-lvr="${r.id}">Ablehnen</button>` : ""}</td></tr>`).join("") + "</tbody>"
    : '<tbody><tr><td class="muted">Keine offenen Anträge.</td></tr></tbody>';
  $$("#lvDecide [data-lva]").forEach(b => b.onclick = () => decideLeave(b.dataset.lva, true));
  $$("#lvDecide [data-tmgo]").forEach(a => a.onclick = e => {
    e.preventDefault(); state.teamMonth = a.dataset.tmgo; state.teamHl = Number(a.dataset.uid); showTab("team");
  });
  $$("#lvDecide [data-lvr]").forEach(b => b.onclick = () => decideLeave(b.dataset.lvr, false));
}
function ovlHtml(r) {
  const o = r.overlap;
  if (!o) return "";
  const go = `<a href="#team" data-tmgo="${r.from.slice(0, 7)}" data-uid="${r.user_id}">im Kalender ansehen</a>`;
  if (!o.absent.length) return `<div class="ovl">Im Zeitraum fehlt sonst niemand (${esc(o.group)}) · ${go}</div>`;
  const who = o.absent.map(a => `<b>${esc(a.name)}</b> (${esc(a.kinds)} ${esc(a.span)}${a.pending ? ", beantragt" : ""})`).join(", ");
  const busy = o.absent.length * 2 >= o.size - 1;
  return `<div class="ovl${busy ? " busy" : ""}">Gleichzeitig weg: <b class="cnt">${o.absent.length} von ${o.size - 1}</b> (${esc(o.group)}): ${who} · ${go}</div>`;
}

// ---------- Abwesenheitskalender ----------
const TM_SHORT = { urlaub: "U", krank: "K", gleittag: "G", mehrarbeit: "Ü", bildungsurlaub: "B", sonstiges: "S",
                   berufsschule: "BS", elternzeit: "EZ", kind_krank: "KK", schulung: "SCH", abwesend: "A" };
async function loadTeam() {
  $("tmErr").textContent = "";
  if (!state.teamMonth) state.teamMonth = state.month || todayIso().slice(0, 7);
  const [y, m] = state.teamMonth.split("-").map(Number);
  $("tmLabel").textContent = new Date(y, m - 1, 1).toLocaleDateString("de-DE", { month: "long", year: "numeric" });
  const q = new URLSearchParams({ month: state.teamMonth });
  if (state.teamBranch) q.set("branch_id", state.teamBranch);
  let d;
  try { d = await api("leave/calendar?" + q.toString()); } catch (e) { $("tmErr").textContent = e.message; return; }
  // Filiale
  const bsel = $("tmBranch");
  bsel.classList.toggle("hidden", !d.branches.length);
  bsel.innerHTML = '<option value="">Alle Filialen</option>' + d.branches.map(b => `<option value="${b.id}">${esc(b.name)}</option>`).join("");
  bsel.value = state.teamBranch || "";
  // Mitarbeiter-Auswahl (gemerkt pro Browser)
  const picked = new Set((store.get("teamPick") || "").split(",").filter(Boolean).map(Number));
  $("tmPickList").innerHTML = `<label><input type="checkbox" data-pall ${picked.size ? "" : "checked"}> <b>Alle</b></label>` +
    d.users.map(u => `<label><input type="checkbox" data-pick="${u.id}" ${picked.has(u.id) ? "checked" : ""}> ${esc(u.name)}</label>`).join("");
  const users = picked.size ? d.users.filter(u => picked.has(u.id)) : d.users;
  $("tmPickLabel").textContent = picked.size ? `${users.length} ausgewählt` : "Alle Mitarbeiter";
  $$("#tmPickList [data-pick]").forEach(c => c.onchange = () => {
    const ids = $$("#tmPickList [data-pick]").filter(x => x.checked).map(x => x.dataset.pick);
    store.set("teamPick", ids.join(",")); loadTeam();
  });
  const all = document.querySelector("#tmPickList [data-pall]");
  if (all) all.onchange = () => { store.set("teamPick", ""); loadTeam(); };
  // Tabelle
  const today = todayIso();
  const workdays = new Set(d.workdays || [1, 2, 3, 4, 5]);
  const isWork = day => workdays.has(day.weekday + 1);
  const cls = day => (day.holiday ? " hol" : (!isWork(day) ? " we" : "")) + (day.date === today ? " today" : "");
  const head = `<thead><tr><th class="nm">Mitarbeiter</th>` + d.days.map(day =>
    `<th class="d${cls(day)}" title="${esc(day.holiday || "")}">${WD[day.weekday]}<br>${Number(day.date.slice(8))}</th>`).join("") + "</tr></thead>";
  const count = {};
  const rows = users.map(u => {
    const cells = d.cells[u.id] || {}, off = new Set(u.off);
    return `<tr class="${u.id === state.teamHl ? "hl" : ""}"><td class="nm" title="${esc(u.name)}">${esc(u.name)}${u.branches.length ? `<small>${esc(u.branches.join(", "))}</small>` : ""}</td>` +
      d.days.map(day => {
        const c = cells[day.date];
        if (c && c.status !== "beantragt") count[day.date] = (count[day.date] || 0) + 1;
        const inner = c ? `<span class="ab k-${c.kind}${c.half ? " half" : ""}${c.status === "beantragt" ? " pend" : ""}"
          title="${esc(c.label)}${c.half ? " (halber Tag)" : ""} – ${c.status === "beantragt" ? "beantragt, noch offen" : "eingetragen"}">${TM_SHORT[c.kind] || "•"}</span>` : "";
        return `<td class="d${cls(day)}${!c && off.has(day.date) && !day.holiday && isWork(day) ? " off" : ""}">${inner}</td>`;
      }).join("") + "</tr>";
  }).join("");
  const many = Math.max(2, Math.ceil(users.length / 2));
  const sum = users.length ? `<tr class="sum"><td class="nm">abwesend</td>` + d.days.map(day => {
    const n = count[day.date] || 0;
    return `<td class="d${cls(day)}${n >= many ? " many" : ""}">${n || ""}</td>`;
  }).join("") + "</tr>" : "";
  $("tmTable").innerHTML = head + "<tbody>" + (rows || `<tr><td class="muted nm" colspan="${d.days.length + 1}">Keine Mitarbeiter in dieser Auswahl.</td></tr>`) + sum + "</tbody>";
  const kinds = Object.entries(TM_SHORT).filter(([k]) => k in state.settings.absence_kinds);
  $("tmLegend").innerHTML = (d.detail === "mixed" ? `<span><span class="ab k-abwesend">A</span>abwesend (Kollegen, ohne Art)</span>` : "") +
    kinds.map(([k, s]) => `<span><span class="ab k-${k}">${s}</span>${esc(state.settings.absence_kinds[k])}</span>`).join("") +
    `<span><span class="ab k-urlaub pend">U</span>beantragt (offen)</span><span><span class="ab k-urlaub half">U</span>halber Tag</span>` +
    `<span><span class="ab offsw">&nbsp;</span>arbeitsfreier Tag (Teilzeit)</span>`;
  const hl = document.querySelector("#tmTable tr.hl");
  if (hl) hl.scrollIntoView({ block: "nearest" });
  $("calAdminRow").classList.toggle("hidden", !isAdmin());
  $("calBranch").innerHTML = '<option value="">Alle Mitarbeiter</option>' + d.branches.map(b => `<option value="${b.id}">${esc(b.name)}</option>`).join("");
  loadCalFeeds();
}

async function loadCalFeeds() {
  let list;
  try { list = await api("calendar/feeds"); } catch (e) { $("calErr").textContent = e.message; return; }
  $("calTable").innerHTML = list.length ? `<thead><tr><th>Link</th><th>Inhalt</th><th>angelegt</th><th>zuletzt abgerufen</th><th></th></tr></thead><tbody>` +
    list.map(f => `<tr><td>${f.kind === "branch" ? "Filiale: " + esc(f.branch || "alle Mitarbeiter") : "persönlich"}${f.owner_id !== state.me.id ? ` <span class="muted small">(${esc(f.owner)})</span>` : ""}</td>
      <td class="small">${f.show_kinds ? "mit Art" : "nur „abwesend“"}${f.include_pending ? ", mit offenen Anträgen" : ""}</td>
      <td>${fmtDT(f.created_at)}</td><td>${f.last_used_at ? fmtDT(f.last_used_at) : "–"}</td>
      <td><button class="mini danger" data-caldel="${f.id}">Löschen</button></td></tr>`).join("") + "</tbody>"
    : '<tbody><tr><td class="muted small">Noch kein Abo-Link angelegt.</td></tr></tbody>';
  $$("#calTable [data-caldel]").forEach(b => b.onclick = async () => {
    if (!confirm("Diesen Abo-Link löschen? Kalender, die ihn abonniert haben, bekommen danach keine Daten mehr.")) return;
    try { await api("calendar/feeds/" + b.dataset.caldel, { method: "DELETE" }); loadCalFeeds(); } catch (e) { $("calErr").textContent = e.message; }
  });
}

async function newCalFeed(body) {
  $("calErr").textContent = "";
  try {
    const f = await api("calendar/feeds", { method: "POST", body: { ...body, host_hint: location.hostname } });
    $("calUrl").value = f.url; $("calNewBox").classList.remove("hidden"); $("calUrl").select();
    loadCalFeeds();
  } catch (e) { $("calErr").textContent = e.message; }
}

async function decideLeave(id, ok) {
  $("lvDecideErr").textContent = "";
  const note = ok ? (prompt("Anmerkung für den Mitarbeiter (optional):", "") ?? null) : prompt("Warum wird der Antrag abgelehnt?", "");
  if (note === null) return;
  try {
    await api(`leave/${id}/${ok ? "approve" : "reject"}`, { method: "POST", body: { note } });
    okMsg($("lvDecideErr"), ok ? "Genehmigt – die Tage sind eingetragen." : "Abgelehnt.");
    await loadLeave();
  } catch (e) { $("lvDecideErr").textContent = e.message; }
}
async function sendLeave() {
  $("lvErr").textContent = "";
  try {
    if (!$("lvFrom").value) throw new Error("Bitte ein Datum wählen");
    const r = await api("leave", { method: "POST", body: { kind: $("lvKind").value, from_day: $("lvFrom").value,
      to_day: $("lvTo").value || $("lvFrom").value, half_day: $("lvHalf").checked, note: $("lvNote").value.trim() || null } });
    ["lvFrom", "lvTo", "lvNote"].forEach(id => $(id).value = ""); $("lvHalf").checked = false;
    okMsg($("lvErr"), `Beantragt: ${r.span} (${fmtDays(r.days)} ${r.days === 1 ? "Tag" : "Tage"}).`);
    await loadLeave();
  } catch (e) { $("lvErr").textContent = e.message; }
}

async function detailAction(btn) {
  const box = btn.closest(".detailbox");
  const errEl = box.querySelector("[data-err]");
  const day = state.openDay;
  errEl.textContent = "";
  try {
    const act = btn.dataset.act;
    if (act === "save-entry" || act === "del-entry") {
      const row = btn.closest("[data-entry]"); const id = row.dataset.entry;
      if (act === "del-entry") {
        if (!confirm("Buchung wirklich löschen?")) return;
        await api("entries/" + id, { method: "DELETE" });
      } else {
        const body = { start: row.querySelector(".es").value, note: row.querySelector(".en").value };
        const end = row.querySelector(".ee").value;
        if (end) body.end = end;
        await api("entries/" + id, { method: "PATCH", body });
      }
    } else if (act === "add-entry") {
      const s = box.querySelector(".ns").value, en = box.querySelector(".ne").value;
      if (!s || !en) throw new Error("Bitte Kommen und Gehen angeben");
      let endDay = day;
      if (en === s && !confirm("Gleiche Uhrzeiten ergeben eine 24-Stunden-Schicht. Fortfahren?")) return;
      if (en <= s) { const d = new Date(day + "T12:00"); d.setDate(d.getDate() + 1); endDay = isoDay(d); }
      const start = `${day}T${s}`, end = `${endDay}T${en}`;
      const note = box.querySelector(".nn").value || null;
      const matches = (state.monthDays[day].invalid_entry_ids || []).map(id => state.monthEntries[id])
        .filter(e => e && e.start.slice(0, 16) >= start && e.start.slice(0, 16) < end);
      if (matches.length > 1) throw new Error("Mehrere ungültige Buchungen. Bitte die passende Zeile oben korrigieren.");
      if (matches.length) {
        const old = matches[0];
        const prompt = `Buchung #${old.id} hat keine gültige Dauer (${old.start.slice(11, 19)}–${old.end.slice(11, 19)}).\n` +
          `Auf ${deDate(day)} ${s} bis ${deDate(endDay)} ${en} korrigieren?`;
        if (!confirm(prompt)) return;
        const body = { start, end, repair_invalid: true };
        if (note) body.note = old.note ? `${old.note} · ${note}` : note;
        await api("entries/" + old.id, { method: "PATCH", body });
      } else {
        await api("entries", { method: "POST", body: { user_id: state.uid, start, end, note } });
      }
    } else if (act === "set-abs") {
      await api("absences", { method: "POST", body: { user_id: state.uid, from_day: day, kind: box.querySelector(".ak").value, half_day: box.querySelector(".ah").checked } });
    } else if (act === "del-abs") {
      await api("absences/" + state.monthDays[day].absence_id, { method: "DELETE" });
    }
    await loadMonth();
  } catch (e) {
    if (e.conflict) errEl.innerHTML = conflictHtml(e, btn.dataset.act === "save-entry" ? btn.closest("[data-entry]").dataset.entry : null);
    else errEl.textContent = e.message;
  }
}

// ---------- Jahr ----------
const sel = { a: null, b: null, dragging: false, pending: false, ptype: "mouse" };
const MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"];

async function loadYear() {
  $("yLabel").textContent = state.year;
  const own = state.uid === state.me.id;
  const [rep, reqs] = await Promise.all([api(`reports/year?user_id=${state.uid}&year=${state.year}`),
                                         own && !isAdmin() ? api("leave?status=offen") : Promise.resolve([])]);
  state.yearDays = Object.fromEntries(rep.days.map(d => [d.date, d]));
  state.yearVac = rep.vacation;
  // offene eigene Anträge: Tag → Antrag (nur Arbeitstage ohne Eintrag)
  state.yearReqs = reqs;
  state.reqByDay = {};
  for (const r of reqs) {
    for (const [iso, info] of Object.entries(state.yearDays)) {
      if (iso >= r.from && iso <= r.to && info.workday && !info.absence) state.reqByDay[iso] = r;
    }
  }
  const kinds = state.settings.absence_kinds;
  $("yLegend").innerHTML = Object.entries(kinds).map(([k, v]) => `<span><i class="k-${k}"></i>${esc(v)}</span>`).join("") +
    '<span><i style="background:var(--weekend)"></i>frei / Wochenende</span>' +
    '<span><i style="background:radial-gradient(circle at 50% 75%, var(--accent) 2px, var(--card) 2.5px)"></i>gearbeitet</span>' +
    (reqs.length ? '<span><i style="background:repeating-linear-gradient(135deg, var(--k-urlaub) 0 3px, transparent 3px 6px);box-shadow:inset 0 0 0 1.5px var(--k-urlaub)"></i>beantragt (offen)</span>' : "");
  const today = todayIso();
  let html = "";
  for (let m = 0; m < 12; m++) {
    const first = new Date(state.year, m, 1);
    const lead = (first.getDay() + 6) % 7;
    const days = new Date(state.year, m + 1, 0).getDate();
    let cells = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"].map(w => `<div class="wd">${w}</div>`).join("");
    cells += "<div></div>".repeat(lead);
    for (let d = 1; d <= days; d++) {
      const iso = `${state.year}-${p2(m + 1)}-${p2(d)}`;
      const info = state.yearDays[iso] || {};
      const cls = ["cell", "d"];
      if (!info.workday) cls.push("we");
      if (info.absence) cls.push("k-" + info.absence);
      if (info.half_day) cls.push("half");
      if (info.worked_s) cls.push("worked");
      if (info.before_start) cls.push("pre");
      if (iso === today) cls.push("today");
      const rq = state.reqByDay[iso];
      if (rq) { cls.push("req"); if (rq.half_day) cls.push("half"); }
      const title = [deDate(iso), info.absence_label || info.holiday, rq ? `${rq.kind_label} – beantragt` : "",
                     info.worked_s ? info.worked + " h gearbeitet" : ""].filter(Boolean).join(" · ");
      cells += `<div class="${cls.join(" ")}" data-date="${iso}" title="${esc(title)}"${rq ? ` style="--rq:var(--k-${rq.kind})"` : ""}>${d}</div>`;
    }
    html += `<div class="mon"><h4>${MONTHS[m]}</h4><div class="g">${cells}</div></div>`;
  }
  $("yGrid").innerHTML = html;
  paintSel();
  // Auf dem Handy direkt zum aktuellen Monat springen
  if (window.innerWidth < 720 && state.year === new Date().getFullYear() && !state.yearScrolled) {
    state.yearScrolled = true;
    const mon = $$("#yGrid .mon")[new Date().getMonth()];
    if (mon) mon.scrollIntoView({ block: "start" });
  }
  const v = rep.vacation, ad = rep.absence_days;
  $("yStats").innerHTML = (v ? `
    <div class="stat"><span class="muted">Urlaub ${v.year}: Anspruch + Übertrag</span><b>${fmtDays(v.entitlement)} + ${fmtDays(v.carryover)}</b></div>
    <div class="stat"><span class="muted">genommen / geplant</span><b>${fmtDays(v.taken)} / ${fmtDays(v.planned)}</b></div>
    <div class="stat"><span class="muted">Resturlaub</span><b>${signed(v.remaining, fmtDays(v.remaining) + " Tage")}</b></div>` : "") +
    Object.entries(kinds).filter(([k]) => k !== "urlaub" && ad[k]).map(([k, lab]) =>
      `<div class="stat"><span class="muted">${esc(lab)}</span><b>${fmtDays(ad[k])} Tage</b></div>`).join("");
}

function selRange() {
  if (!sel.a) return null;
  const b = sel.b || sel.a;
  return sel.a <= b ? [sel.a, b] : [b, sel.a];
}

function paintSel() {
  const r = selRange();
  $$("#yGrid .cell.d").forEach(c => c.classList.toggle("sel", !!r && c.dataset.date >= r[0] && c.dataset.date <= r[1]));
}

// Darf in der Jahresansicht markiert werden? Admins: eintragen · Mitarbeiter (eigene Ansicht): beantragen
const canSelectYear = () => isAdmin() || (state.me && state.uid === state.me.id);

function showSelBar() {
  const r = selRange();
  if (!r) { $("ySel").classList.add("hidden"); return; }
  const bar = $("ySel");
  const dates = Object.keys(state.yearDays).filter(d => d >= r[0] && d <= r[1]);
  const work = dates.filter(d => state.yearDays[d].workday && state.yearDays[d].absence !== "feiertag").length;
  const span = r[0] === r[1] ? `<b>${deDate(r[0])}</b>` : `<b>${deShort(r[0])} – ${deDate(r[1])}</b>`;
  const rq = !isAdmin() && r[0] === r[1] ? state.reqByDay[r[0]] : null;
  bar.classList.remove("mode-admin", "mode-req", "mode-wd");
  $("ySelInfo").textContent = "";
  if (rq) {
    // offenen Antrag angetippt
    bar.classList.add("mode-wd");
    state.selReq = rq;
    $("ySelText").innerHTML = `<b>${esc(rq.kind_label)} ${esc(rq.span)}</b> · ${fmtDays(rq.days)} ${rq.days === 1 ? "Tag" : "Tage"} · beantragt, noch offen`;
    bar.classList.remove("hidden");
    return;
  }
  bar.classList.add(isAdmin() ? "mode-admin" : "mode-req");
  $("ySelText").innerHTML = span + ` · ${dates.length} Tag${dates.length === 1 ? "" : "e"}, davon ${work} Arbeitstag${work === 1 ? "" : "e"}` +
    (sel.pending ? ' <span class="muted small">– letzten Tag antippen oder direkt ' + (isAdmin() ? "eintragen" : "beantragen") + "</span>" : "");
  $("ySelHalf").checked = false;
  if (!isAdmin()) updateSelInfo();
  bar.classList.remove("hidden");
}

// „Resturlaub danach“ – berücksichtigt offene Anträge und die Auswahl
function updateSelInfo() {
  const r = selRange(), v = state.yearVac;
  if (!r || isAdmin() || $("ySelRqKind").value !== "urlaub" || !v) { $("ySelInfo").textContent = ""; return; }
  const free = Object.keys(state.yearDays).filter(d => d >= r[0] && d <= r[1]).filter(d => {
    const i = state.yearDays[d];
    return i.workday && !i.absence && !i.holiday && !state.reqByDay[d];
  }).length;
  const n = $("ySelHalf").checked ? Math.min(free, 1) * 0.5 : free;
  const open = (state.yearReqs || []).filter(q => q.kind === "urlaub" && q.from.slice(0, 4) === String(state.year))
    .reduce((a, q) => a + q.days, 0);
  const after = v.remaining - open - n;
  $("ySelInfo").innerHTML = `Resturlaub danach: <b class="${after < 0 ? "neg" : ""}">${fmtDays(after)} Tage</b>` +
    (open ? ` <span class="muted">(inkl. ${fmtDays(open)} Tage aus offenen Anträgen)</span>` : "") +
    (state.me.manager_name ? ` · der Antrag geht an ${esc(state.me.manager_name)}` : " · der Antrag geht an die Administratoren");
}

function clearSel() { sel.a = sel.b = null; sel.pending = false; state.selReq = null; paintSel(); $("ySel").classList.add("hidden"); }

function setupYearSelection() {
  const grid = $("yGrid");
  grid.addEventListener("pointerdown", e => {
    sel.ptype = e.pointerType;
    const c = e.target.closest(".cell.d");
    if (!c || !canSelectYear() || e.pointerType !== "mouse") return;
    e.preventDefault();
    sel.dragging = true; sel.pending = false; sel.a = sel.b = c.dataset.date; paintSel();
  });
  grid.addEventListener("pointerover", e => {
    if (!sel.dragging) return;
    const c = e.target.closest(".cell.d");
    if (c && c.dataset.date !== sel.b) { sel.b = c.dataset.date; paintSel(); }
  });
  document.addEventListener("pointerup", () => { if (sel.dragging) { sel.dragging = false; showSelBar(); } });
  grid.addEventListener("click", e => {
    if (!canSelectYear() || sel.ptype === "mouse") return;
    const c = e.target.closest(".cell.d");
    if (!c) return;
    if (!sel.pending && !isAdmin() && state.reqByDay[c.dataset.date]) { sel.a = sel.b = c.dataset.date; sel.pending = false; }
    else if (!sel.pending) { sel.a = sel.b = c.dataset.date; sel.pending = true; }
    else { sel.b = c.dataset.date; sel.pending = false; }
    paintSel(); showSelBar();
  });
  $("ySelCancel").onclick = clearSel;
  $("ySelSet").onclick = async () => {
    const r = selRange(); $("yErr").textContent = "";
    try {
      const res = await api("absences", { method: "POST", body: { user_id: state.uid, from_day: r[0], to_day: r[1], kind: $("ySelKind").value, half_day: $("ySelHalf").checked } });
      clearSel(); await loadYear();
      okMsg($("yErr"), `${res.days} Tag${res.days === 1 ? "" : "e"} eingetragen` + (res.skipped ? `, ${res.skipped} freie Tage übersprungen` : ""));
    } catch (e) { $("yErr").textContent = e.message; }
  };
  $("ySelReq").onclick = async () => {
    const r = selRange(); $("yErr").textContent = "";
    try {
      const res = await api("leave", { method: "POST", body: { kind: $("ySelRqKind").value, from_day: r[0], to_day: r[1],
        half_day: $("ySelHalf").checked, note: $("ySelNote").value.trim() || null } });
      $("ySelNote").value = "";
      clearSel(); await loadYear(); refreshRequestCount();
      okMsg($("yErr"), `Beantragt: ${res.span} (${fmtDays(res.days)} ${res.days === 1 ? "Tag" : "Tage"}). Du siehst den Antrag gestreift im Kalender.`);
    } catch (e) { $("yErr").textContent = e.message; }
  };
  $("ySelWd").onclick = async () => {
    const rq = state.selReq; $("yErr").textContent = "";
    if (!rq || !confirm(`Antrag ${rq.kind_label} ${rq.span} zurücknehmen?`)) return;
    try { await api(`leave/${rq.id}/withdraw`, { method: "POST" }); clearSel(); await loadYear(); okMsg($("yErr"), "Antrag zurückgenommen."); }
    catch (e) { $("yErr").textContent = e.message; }
  };
  $("ySelRqKind").onchange = updateSelInfo;
  $("ySelHalf").addEventListener("change", updateSelInfo);
  $("ySelDel").onclick = async () => {
    const r = selRange(); $("yErr").textContent = "";
    try {
      const res = await api(`absences?user_id=${state.uid}&from=${r[0]}&to=${r[1]}`, { method: "DELETE" });
      clearSel(); await loadYear();
      okMsg($("yErr"), `${res.days} Eintrag/Einträge entfernt`);
    } catch (e) { $("yErr").textContent = e.message; }
  };
  document.addEventListener("keydown", e => { if (e.key === "Escape") clearSel(); });
}

// ---------- Verwaltung ----------
// Verwaltung: Unterbereiche (nur einer sichtbar), gemerkt pro Browser
const ADMIN_SECS = ["mitarbeiter", "antraege", "abschluss", "kiosk", "einstellungen", "mail", "system", "protokoll"];
function showAdminSec(key) {
  if (!ADMIN_SECS.includes(key)) key = "mitarbeiter";
  $$("#adminNav [data-asec]").forEach(b => b.classList.toggle("active", b.dataset.asec === key));
  $$('[data-page="admin"] section.asec').forEach(sec => sec.classList.toggle("hidden", sec.dataset.asec !== key));
  store.set("asec", key);
  if (state.tab === "admin") history.replaceState(null, "", "#admin/" + key);
}

async function loadAdmin() {
  await loadUsers();
  state.allUsers = await api("users?include_inactive=true");
  const ov = await api("reports/overview?from=" + todayIso() + "&to=" + todayIso());
  const bal = Object.fromEntries(ov.users.map(u => [u.id, u]));
  // Kompakte Liste – Details klappen per „Bearbeiten“ unter der Zeile auf
  $("usersTable").innerHTML = `<thead><tr><th>Name</th><th>Arbeitszeit</th><th>Vorgesetzter</th><th class="num">Gleitzeit</th>
      <th class="num">Überstunden</th><th class="num">Resturlaub</th><th></th></tr></thead><tbody>` +
    state.allUsers.map(u => {
      const b = bal[u.id] || {};
      const mgr = state.allUsers.find(m => m.id === u.manager_id);
      return `<tr class="urow ${u.active ? "" : "inactive"}" data-id="${u.id}" data-username="${esc(u.username)}">
        <td><b>${esc(u.display_name)}</b> <span class="muted small">${esc(u.username)}</span>${u.active ? "" : ' <span class="tag off">deaktiviert</span>'}${u.is_admin ? ' <span class="tag">Admin</span>' : ""}${u.has_password ? "" : ' <span class="tag" title="meldet sich mit dem DSM-Konto an">DSM</span>'}</td>
        <td>${fmtNum(u.weekly_hours)} h · ${daysLabel(u.workdays)}${u.day_hours ? ' <span class="muted small">(je Tag)</span>' : ""}</td>
        <td>${mgr ? esc(mgr.display_name) : '<span class="muted">–</span>'}</td>
        <td class="num">${b.account_gleitzeit != null ? signed(b.account_gleitzeit_s, b.account_gleitzeit) : ""}</td>
        <td class="num">${b.account_ueberstunden != null ? signed(b.account_ueberstunden_s, b.account_ueberstunden) : ""}</td>
        <td class="num">${b.vacation_remaining != null ? fmtDays(b.vacation_remaining) : ""}</td>
        <td class="nowrap num"><button class="mini uedit-btn">Bearbeiten</button> <button class="mini usched" title="Wochenarbeitszeit, Stunden und Pausen je Tag – mit gilt-ab-Datum">Arbeitszeit</button></td></tr>`;
    }).join("") + "</tbody>";
  if (state.editUid) {
    const tr = $("usersTable").querySelector(`tr.urow[data-id="${state.editUid}"]`);
    if (tr) openUserEdit(tr); else state.editUid = null;
  }
  $("nm").innerHTML = '<option value="">–</option>' + state.allUsers.filter(m => m.active)
    .map(m => `<option value="${m.id}">${esc(m.display_name)}</option>`).join("");
  await loadSettingsForm();
  loadUpdates().catch(() => {});
  loadBackups().catch(e => { $("bkErr").textContent = e.message; });
  loadClosings().catch(e => { $("clErr").textContent = e.message; });
  sumMonth();
  loadSumScope().catch(e => { $("sumErr").textContent = e.message; });
  loadAdminRequests().catch(e => { $("rqErr").textContent = e.message; });
  loadKiosks().catch(e => { $("kErr").textContent = e.message; });
  initAudit().catch(e => { $("alErr").textContent = e.message; });
}

// Datensicherung
const fmtSize = (b) => b > 1048576 ? (b / 1048576).toFixed(1).replace(".", ",") + " MB" : Math.max(1, Math.round(b / 1024)) + " KB";
function showBackups(o) {
  if (!$("bkHour").options.length) $("bkHour").innerHTML = Array.from({ length: 24 }, (_, h) => `<option value="${h}">${p2(h)}:00</option>`).join("");
  $("bkEnabled").checked = o.enabled; $("bkHour").value = String(o.hour);
  $("bkDir").value = o.dir || ""; $("bkKeep").value = o.keep_days;
  const status = !o.last ? "noch keine Sicherung" :
    `letzte Sicherung: ${new Date(o.last).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" })}` +
    (o.last_status && o.last_status !== "ok" ? ` – <span class="neg">Ordner: ${esc(o.last_status)}</span>` : "");
  $("bkInfo").innerHTML = status + (o.dir ? "" : ' · <span class="neg">kein freigegebener Ordner – nur Paketordner</span>');
  const reasons = { "manuell": "von Hand", "vor-wiederherstellung": "vor Wiederherstellung", "vor-loeschen": "vor Löschen eines Mitarbeiters" };
  // die neueste Sicherung (erste Zeile) ist geschützt und lässt sich nicht löschen
  $("bkTable").innerHTML = o.backups.length ? `<thead><tr><th><input type="checkbox" id="bkAll" title="alle auswählen" ${o.backups.length < 2 ? "disabled" : ""}></th>` +
    `<th>Datum</th><th>Uhrzeit</th><th>Art</th><th class="num">Größe</th><th>liegt in</th><th></th></tr></thead><tbody>` +
    o.backups.map((b, i) => `<tr><td>${i === 0 ? '<span class="muted small" title="Die neueste Sicherung ist geschützt">🔒</span>'
                                               : `<input type="checkbox" data-bksel="${esc(b.name)}">`}</td>
      <td>${deDate(b.date)}</td><td>${b.time}</td><td>${esc(reasons[b.reason] || "automatisch")}${i === 0 ? ' <span class="muted small">(neueste)</span>' : ""}</td>
      <td class="num">${fmtSize(b.size)}</td><td>${b.where.map(w => w === "lokal" ? "Paketordner" : "Freigabe").join(", ")}</td>
      <td><button class="mini" data-bkdl="${esc(b.name)}">Herunterladen</button>
          <button class="mini danger" data-bkrs="${esc(b.name)}">Wiederherstellen</button>
          ${i === 0 ? "" : `<button class="mini danger" data-bkrm="${esc(b.name)}" title="Sicherung löschen" aria-label="Sicherung löschen">${ic("trash")}</button>`}</td></tr>`).join("") + "</tbody>"
    : '<tbody><tr><td class="muted">Noch keine Sicherungen.</td></tr></tbody>';
  const sel = () => $$("#bkTable [data-bksel]").filter(c => c.checked).map(c => c.dataset.bksel);
  const upd = () => { const n = sel().length; $("bkDel").classList.toggle("hidden", !n); $("bkDel").textContent = `${n} ausgewählte löschen`; };
  $$("#bkTable [data-bksel]").forEach(c => c.onchange = upd);
  if ($("bkAll")) $("bkAll").onchange = () => { $$("#bkTable [data-bksel]").forEach(c => { c.checked = $("bkAll").checked; }); upd(); };
  $("bkDel").onclick = () => deleteBackups(sel());
  $$("#bkTable [data-bkrm]").forEach(b => b.onclick = () => deleteBackups([b.dataset.bkrm]));
  upd();
  $$("#bkTable [data-bkdl]").forEach(b => b.onclick = () =>
    downloadFile(`api/v1/backups/${encodeURIComponent(b.dataset.bkdl)}/download`, b.dataset.bkdl).catch(e => { $("bkErr").textContent = e.message; }));
  $$("#bkTable [data-bkrs]").forEach(b => b.onclick = () => restoreBackup(b.dataset.bkrs));
}
async function loadBackups() { showBackups(await api("backups")); }
async function deleteBackups(names) {
  if (!names.length) return;
  const what = names.length === 1 ? `die Sicherung „${names[0]}“` : `${names.length} Sicherungen`;
  if (!confirm(`Wirklich ${what} löschen?\n\nSie wird im Paketordner und im freigegebenen Ordner entfernt und lässt sich nicht zurückholen.`)) return;
  $("bkErr").textContent = "";
  try {
    const r = await api("backups/delete", { method: "POST", body: { names } });
    showBackups(r);
    if (r.errors.length) $("bkErr").textContent = `${r.deleted.length} gelöscht, ${r.errors.length} nicht: ` + r.errors.map(e => e.error).join("; ");
    else okMsg($("bkErr"), r.deleted.length === 1 ? "Sicherung gelöscht." : `${r.deleted.length} Sicherungen gelöscht.`);
  } catch (e) { $("bkErr").textContent = e.message; }
}
async function saveBackups() {
  $("bkErr").textContent = "";
  try {
    showBackups(await api("backups/settings", { method: "PATCH", body: { enabled: $("bkEnabled").checked,
      hour: Number($("bkHour").value), keep_days: Number($("bkKeep").value || 30), dir: $("bkDir").value.trim() } }));
    okMsg($("bkErr"), "Gespeichert.");
  } catch (e) { $("bkErr").textContent = e.message; }
}
async function backupNow() {
  $("bkErr").textContent = ""; $("bkNow").disabled = true;
  try {
    const r = await api("backups", { method: "POST" });
    showBackups(r);
    if (r.shared_error) $("bkErr").textContent = "Im Paketordner gesichert, aber nicht im freigegebenen Ordner: " + r.shared_error;
    else okMsg($("bkErr"), r.shared ? "Gesichert: " + r.shared : "Gesichert (nur Paketordner).");
  } catch (e) { $("bkErr").textContent = e.message; }
  finally { $("bkNow").disabled = false; }
}
async function restoreBackup(name) {
  if (!confirm(`Sicherung „${name}“ wiederherstellen?\n\nAlle Änderungen seit dieser Sicherung gehen verloren. ` +
               "Der aktuelle Stand wird vorher automatisch gesichert und kann so wieder zurückgeholt werden.")) return;
  $("bkErr").textContent = "";
  try {
    const r = await api(`backups/${encodeURIComponent(name)}/restore`, { method: "POST", body: { confirm: name } });
    alert(`Wiederhergestellt. Der vorherige Stand liegt in „${r.safety_backup}“.` +
          (r.smtp_password_missing ? "\n\nDas Mail-Passwort wird aus Sicherheitsgründen nicht mitgesichert – bitte unter " +
                                     "Verwaltung → Mailserver (SMTP) neu eintragen." : ""));
    location.reload();
  } catch (e) { $("bkErr").textContent = e.message; }
}

// Updates (Paketquelle fürs Paket-Zentrum)
function showUpdates(u) {
  $("updSrc").textContent = u.feed_url;
  $("updLocal").textContent = u.source_url;
  const when = u.checked_at ? new Date(u.checked_at * 1000).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" }) : "noch nicht";
  let txt = `Installiert: <b>${esc(u.installed)}</b>`;
  if (u.latest) txt += ` · neueste auf GitHub: <b>${esc(u.latest)}</b>`;
  if (u.update_available) txt += u.ready ? ' · <span class="pos"><b>Update bereit</b> – im Paket-Zentrum „Aktualisieren“</span>'
                                         : " · wird heruntergeladen …";
  else if (u.latest) txt += ' · <span class="pos">aktuell</span>';
  txt += ` <span class="muted small">(geprüft: ${when})</span>`;
  $("updInfo").innerHTML = txt;
  $("updErr").textContent = u.error ? "GitHub nicht erreichbar: " + u.error : "";
}
async function loadUpdates() { showUpdates(await api("updates")); }
async function checkUpdates() {
  $("updCheck").disabled = true; $("updCheck").textContent = "Prüfe …";
  try { showUpdates(await api("updates/check", { method: "POST" })); }
  catch (e) { $("updErr").textContent = e.message; }
  finally { $("updCheck").disabled = false; $("updCheck").textContent = "Jetzt prüfen"; }
}

const WD = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"];
const fmtNum = (n) => String(n).replace(".", ",");
function daysLabel(days) {
  days = (days || []).slice().sort();
  if (days.join() === "1,2,3,4,5") return "Mo–Fr";
  const consecutive = days.every((d, i) => i === 0 || d === days[i - 1] + 1);
  return consecutive && days.length > 2 ? `${WD[days[0] - 1]}–${WD[days[days.length - 1] - 1]}` : days.map(d => WD[d - 1]).join(", ");
}

const BREAK_OPTS = [["", "Standard"], ["none", "keine"], ["arbzg", "ArbZG"], ["threshold", "ab Arbeitszeit"], ["actual", "tatsächlich"], ["fixed", "fest"]];
function breakLabel(b) {
  if (!b) return "";
  if (b === "none") return "keine Pause";
  if (b === "arbzg") return "ArbZG";
  if (b === "threshold") return "ab Arbeitszeit";
  if (b === "actual") return "tatsächlich";
  return b + " min";
}
function scheduleText(x) {
  let t = `${fmtNum(x.weekly_hours)} h`;
  if (x.day_hours) {
    const parts = []; let i = 0;
    while (i < 7) {
      if (!x.day_hours[i]) { i++; continue; }
      let j = i; while (j + 1 < 7 && x.day_hours[j + 1] === x.day_hours[i]) j++;
      parts.push(`${j - i >= 2 ? WD[i] + "–" + WD[j] : j > i ? WD[i] + ", " + WD[j] : WD[i]} ${fmtNum(x.day_hours[i])} h`);
      i = j + 1;
    }
    t += " · " + parts.join(", ");
  } else t += " · " + daysLabel(x.workdays);
  const br = (x.day_breaks || []).map((b, i) => b ? `${WD[i]} ${breakLabel(b)}` : "").filter(Boolean);
  if (br.length) t += ` <span class="muted small">· Pause: ${esc(br.join(", "))}</span>`;
  return t;
}

async function toggleSchedules(tr) {
  const next = tr.nextElementSibling;
  if (next && next.classList.contains("sched")) { next.remove(); return; }
  const uid = tr.dataset.id;
  const list = await api(`users/${uid}/schedules`);
  const last = list[list.length - 1];
  const perDay = !!last.day_hours;
  const row = document.createElement("tr");
  row.className = "detail sched"; row.dataset.uid = uid;
  const today = isoDay(new Date());
  const brSel = (b) => {
    const mode = !b ? "" : (b === "none" || b === "arbzg" || b === "threshold" || b === "actual") ? b : "fixed";
    return `<select class="sbm">${BREAK_OPTS.map(([v, l]) => `<option value="${v}" ${v === mode ? "selected" : ""}>${l}</option>`).join("")}</select>
      <input class="sbmin w48 ${mode === "fixed" ? "" : "hidden"}" type="number" min="0" max="120" step="5" value="${mode === "fixed" ? b : 30}" title="Minuten">`;
  };
  row.innerHTML = `<td colspan="7"><div class="detailbox">
    <b>Wochenarbeitszeit – Verlauf</b>
    <table style="width:auto"><tbody>${list.map(x => `<tr><td>${x.valid_from ? "ab " + deDate(x.valid_from) : "von Anfang an"}</td>
      <td>${scheduleText(x)}</td>
      <td>${x.valid_from ? `<button class="mini danger" data-sact="del" data-sid="${x.id}">Löschen</button>` : ""}</td>
      <td>${x.current ? '<span class="tag">gilt heute</span>' : ""}</td></tr>`).join("")}</tbody></table>
    <div class="row">
      <label>gilt ab <input type="date" class="sf" value="${today}"></label>
      <label class="inline"><input type="radio" name="smode${uid}" class="smode" value="even" ${perDay ? "" : "checked"}> gleichmäßig verteilen</label>
      <label class="inline"><input type="radio" name="smode${uid}" class="smode" value="day" ${perDay ? "checked" : ""}> Stunden je Tag</label>
    </div>
    <div class="row sEven ${perDay ? "hidden" : ""}">
      <label>Std./Woche <input type="number" class="sh w80" step="0.5" min="0" max="80" value="${last.weekly_hours}"></label>
      <span class="muted small">Arbeitstage:</span>
      ${WD.map((w, i) => `<label class="inline"><input type="checkbox" class="sd" value="${i + 1}" ${last.workdays.includes(i + 1) ? "checked" : ""}> ${w}</label>`).join("")}
    </div>
    <table class="sDays" style="width:auto"><thead><tr><th></th>${WD.map(w => `<th>${w}</th>`).join("")}<th></th></tr></thead><tbody>
      <tr class="sDayRow ${perDay ? "" : "hidden"}"><td class="small">Stunden</td>${WD.map((w, i) =>
        `<td><input class="sdh w56" type="number" step="0.25" min="0" max="24" value="${fmtIn(last.per_day_hours[i])}"></td>`).join("")}
        <td class="small nowrap">= <b class="ssum"></b> h/Woche</td></tr>
      <tr><td class="small">Pause</td>${WD.map((w, i) => `<td class="nowrap">${brSel((last.day_breaks || [])[i])}</td>`).join("")}<td></td></tr>
    </tbody></table>
    <div class="row"><button class="mini primary" data-sact="add">Speichern</button></div>
    <span class="muted small">Ändert die Arbeitszeit ab dem gewählten Tag; Tage davor werden weiter mit der alten gerechnet. Gleiches Datum ersetzt einen Eintrag.
      Pause „Standard“ = Einstellung unter Verwaltung → Einstellungen; „keine“ zieht an dem Tag nichts ab (z. B. Samstag).</span>
    <div class="err" data-serr></div>
  </div></td>`;
  tr.after(row);
  const sum = () => { row.querySelector(".ssum").textContent = fmtNum(Math.round($$(".sdh", row).reduce((a, i) => a + (Number(i.value) || 0), 0) * 100) / 100); };
  $$(".sdh", row).forEach(i => i.oninput = sum); sum();
  $$(".smode", row).forEach(r => r.onchange = () => {
    const day = row.querySelector(".smode:checked").value === "day";
    row.querySelector(".sEven").classList.toggle("hidden", day);
    row.querySelector(".sDayRow").classList.toggle("hidden", !day);
  });
  $$(".sbm", row).forEach(sel => sel.onchange = () => sel.nextElementSibling.classList.toggle("hidden", sel.value !== "fixed"));
}
const fmtIn = (n) => String(Math.round((n || 0) * 100) / 100);

async function scheduleAction(btn) {
  const row = btn.closest("tr.sched"); const uid = row.dataset.uid;
  const err = row.querySelector("[data-serr]"); err.textContent = "";
  try {
    if (btn.dataset.sact === "del") {
      if (!confirm("Diesen Eintrag löschen? Ab dem Datum gilt dann wieder der vorherige.")) return;
      await api(`users/${uid}/schedules/${btn.dataset.sid}`, { method: "DELETE" });
    } else {
      const body = { valid_from: row.querySelector(".sf").value };
      if (row.querySelector(".smode:checked").value === "day") {
        body.day_hours = $$(".sdh", row).map(i => Number(String(i.value).replace(",", ".")) || 0);
        if (!body.day_hours.some(h => h > 0)) throw new Error("Bitte für mindestens einen Tag Stunden eintragen");
      } else {
        body.workdays = $$(".sd", row).filter(c => c.checked).map(c => Number(c.value));
        if (!body.workdays.length) throw new Error("Bitte mindestens einen Arbeitstag wählen");
        body.weekly_hours = Number(row.querySelector(".sh").value);
      }
      body.day_breaks = $$(".sbm", row).map(sel => sel.value === "fixed" ? String(Number(sel.nextElementSibling.value) || 0) : sel.value);
      await api(`users/${uid}/schedules`, { method: "POST", body });
    }
    await loadAdmin();
    const tr = $("usersTable").querySelector(`tr.urow[data-id="${uid}"]`);
    if (tr) await toggleSchedules(tr);
  } catch (e) { err.textContent = e.message; }
}

// Bearbeiten-Bereich eines Mitarbeiters (unter seiner Zeile)
function openUserEdit(tr) {
  const next = tr.nextElementSibling;
  if (next && next.classList.contains("uedit")) { next.remove(); state.editUid = null; return; }
  $$("#usersTable tr.uedit").forEach(r => r.remove());
  const u = state.allUsers.find(x => String(x.id) === tr.dataset.id);
  state.editUid = u.id;
  const self = u.id === state.me.id;
  const row = document.createElement("tr");
  row.className = "detail uedit"; row.dataset.id = u.id; row.dataset.username = u.username;
  row.innerHTML = `<td colspan="7"><div class="detailbox uform">
    <div class="ugrid">
      <fieldset><legend>Zugang</legend>
        <label>E-Mail (Berichte) <input class="umail" type="email" value="${esc(u.email || "")}" placeholder="keine"></label>
        <label class="inline" title="Monats-/Jahresberichte automatisch per Mail"><input type="checkbox" class="urm"${u.report_mail ? " checked" : ""}> Berichte automatisch per Mail</label>
        <label>Neues Passwort <input class="up" type="password" placeholder="unverändert" autocomplete="new-password"></label>
        <div class="small">PIN fürs Kiosk-Tablet: ${u.has_pin ? '✓ gesetzt <button class="mini" data-pinreset title="Mitarbeiter setzt unter „Mein Zugang“ eine neue">löschen</button>' : '<span class="muted">keine</span>'}</div>
      </fieldset>
      <fieldset><legend>Rolle</legend>
        <label title="Bekommt die Urlaubsanträge zur Freigabe">Vorgesetzter (genehmigt Urlaub)
          <select class="umgr"><option value="">– keiner (Admins) –</option>${state.allUsers.filter(m => m.active && m.id !== u.id)
            .map(m => `<option value="${m.id}" ${m.id === u.manager_id ? "selected" : ""}>${esc(m.display_name)}</option>`).join("")}</select></label>
        ${u.is_admin ? '<div class="small muted">Abwesenheitskalender: sieht als Admin alles</div>' : `
        <label title="Was der Mitarbeiter im Reiter Abwesenheiten von Kollegen sieht – die eigenen Einträge sieht er immer vollständig">Abwesenheitskalender
          <select class="ucal">${[[0, "kein Zugriff"], [1, "nur „abwesend“"], [2, "mit Art – Krank/Kind krank als „abwesend“"], [3, "alles, auch Krank"]]
            .map(([v, t]) => `<option value="${v}" ${(u.calendar_access || 0) === v ? "selected" : ""}>${t}</option>`).join("")}</select></label>
        <label title="Welche Kollegen im Kalender erscheinen">Kollegen im Kalender
          <select class="ucalscope"><option value="branch" ${u.calendar_scope !== "all" ? "selected" : ""}>eigene Filiale(n)</option>
            <option value="all" ${u.calendar_scope === "all" ? "selected" : ""}>alle Mitarbeiter</option></select></label>`}
        <label class="inline"><input type="checkbox" class="uadm" ${u.is_admin ? "checked" : ""} ${self ? 'disabled title="Eigene Admin-Rechte kann man sich nicht selbst entziehen"' : ""}> Admin (darf alles verwalten)</label>
      </fieldset>
      <fieldset><legend>Konten</legend>
        <label>Erfassungsbeginn <input class="us" type="date" value="${u.tracking_start || ""}"></label>
        <div class="row">
          <label>Übertrag Gleitzeit <input class="uc w80" value="${minToHm(u.carryover_minutes)}"></label>
          <label>Übertrag Überstunden <input class="uo w80" value="${minToHm(u.carryover_overtime_minutes)}"></label>
        </div>
        <div class="row">
          <label>Urlaub/Jahr <input class="uv w64" type="number" step="0.5" min="0" max="60" value="${u.vacation_days_per_year}"></label>
          <label>Resturlaub-Übertrag <input class="ur w64" type="number" step="0.5" value="${u.carryover_vacation}"></label>
        </div>
        <div class="vy">
          <span class="muted small">Abweichender Anspruch in einzelnen Jahren, z. B. für Azubis – auch im Voraus:</span>
          <div class="vyrows">${Object.entries(u.vacation_years || {}).map(([y, d]) => vyRow(y, d)).join("")}</div>
          <button class="mini" data-vy="add">+ Jahr</button>
        </div>
      </fieldset>
    </div>
    <div class="row">
      <button class="primary usave">Speichern</button>
      <button class="ucancel">Schließen</button>
      <span style="flex:1"></span>
      ${self ? "" : u.active
        ? `<button data-uact="off" title="Kann sich nicht mehr anmelden, Daten bleiben erhalten">Deaktivieren</button>`
        : `<button data-uact="on">Aktivieren</button>`}
      ${self ? "" : `<button class="danger" data-uact="purge" title="Mit allen Buchungen endgültig löschen">Endgültig löschen</button>`}
    </div>
  </div></td>`;
  tr.after(row);
}

function vyRow(year, days) {
  return `<div class="row vyrow"><label>Jahr <input class="vyy w80" type="number" min="1990" max="2100" value="${year || ""}"></label>
    <label>Urlaubstage <input class="vyd w64" type="number" step="0.5" min="0" max="60" value="${days ?? ""}"></label>
    <button class="mini" data-vy="del" title="Jahr entfernen – dann gilt der Standard" aria-label="Jahr entfernen">${ic("trash")}</button></div>`;
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-vy]");
  if (!b) return;
  e.preventDefault();
  if (b.dataset.vy === "del") { b.closest(".vyrow").remove(); return; }
  const rows = b.closest(".vy").querySelector(".vyrows");
  const years = [...rows.querySelectorAll(".vyy")].map(i => Number(i.value)).filter(Boolean);
  const next = years.length ? Math.max(...years) + 1 : new Date().getFullYear() + 1;
  const std = b.closest("tr").querySelector(".uv").value;
  rows.insertAdjacentHTML("beforeend", vyRow(next, std));
});

async function saveUserRow(btn) {
  const tr = btn.closest("tr"); $("usersErr").textContent = "";
  try {
    const body = {
      tracking_start: tr.querySelector(".us").value || null,
      carryover_minutes: hmToMin(tr.querySelector(".uc").value),
      carryover_overtime_minutes: hmToMin(tr.querySelector(".uo").value),
      vacation_days_per_year: Number(tr.querySelector(".uv").value),
      carryover_vacation: Number(tr.querySelector(".ur").value),
      email: tr.querySelector(".umail").value.trim() || null,
      report_mail: tr.querySelector(".urm").checked,
      manager_id: tr.querySelector(".umgr").value ? Number(tr.querySelector(".umgr").value) : null,
    };
    if (tr.querySelector(".ucal")) { body.calendar_access = Number(tr.querySelector(".ucal").value); body.calendar_scope = tr.querySelector(".ucalscope").value; }
    if (!tr.querySelector(".uadm").disabled) body.is_admin = tr.querySelector(".uadm").checked;
    const pw = tr.querySelector(".up").value;
    if (pw) body.password = pw;
    await api("users/" + tr.dataset.id, { method: "PATCH", body });
    const vyBox = tr.querySelector(".vy");
    if (vyBox) {
      const years = {};
      for (const r of vyBox.querySelectorAll(".vyrow")) {
        const y = r.querySelector(".vyy").value, d = r.querySelector(".vyd").value;
        if (y && d !== "") years[y] = Number(d);
      }
      await api(`users/${tr.dataset.id}/vacation-years`, { method: "PUT", body: { years } });
    }
    if (Number(tr.dataset.id) === state.me.id) state.me = await api("me");
    await loadAdmin();
    okMsg($("usersErr"), "Gespeichert.");
  } catch (e) { $("usersErr").textContent = e.message; }
}

async function userAction(btn) {
  const tr = btn.closest("tr"); const uid = tr.dataset.id; const name = tr.dataset.username;
  $("usersErr").textContent = "";
  try {
    if (btn.dataset.uact === "off") {
      if (!confirm(`„${name}“ deaktivieren?\n\nDer Zugang wird gesperrt, alle Arbeitszeiten bleiben erhalten. Später wieder aktivierbar.`)) return;
      await api("users/" + uid, { method: "PATCH", body: { active: false } });
      okMsg($("usersErr"), "Deaktiviert.");
    } else if (btn.dataset.uact === "on") {
      await api("users/" + uid, { method: "PATCH", body: { active: true } });
      okMsg($("usersErr"), "Wieder aktiv.");
    } else {
      const typed = prompt(`„${name}“ ENDGÜLTIG löschen – mit allen Buchungen, Abwesenheiten, Anträgen und Monatsabschlüssen.\n\n` +
        "Arbeitszeitnachweise müssen meist eine Zeit lang aufbewahrt werden; für ausgeschiedene Mitarbeiter ist „Deaktivieren“ oft besser. " +
        "Vorher wird automatisch eine Datensicherung erstellt.\n\nZur Bestätigung den Benutzernamen eingeben:");
      if (typed === null) return;
      const r = await api(`users/${uid}/purge`, { method: "POST", body: { confirm: typed.trim() } });
      if (Number(uid) === Number(state.uid)) state.uid = state.me.id;
      okMsg($("usersErr"), `Gelöscht (${r.entries} Buchungen). Sicherung vorher: ${r.safety_backup}`);
    }
    await loadAdmin();
  } catch (e) { $("usersErr").textContent = e.message; }
}

async function newUser() {
  $("newUserErr").textContent = "";
  try {
    await api("users", { method: "POST", body: {
      username: $("nu").value.trim(), display_name: $("nd").value.trim(), password: $("np").value,
      weekly_hours: Number($("nh").value), vacation_days_per_year: Number($("nv").value),
      tracking_start: $("ns").value || null, email: $("ne").value.trim() || null,
      is_admin: $("na").checked, manager_id: $("nm").value ? Number($("nm").value) : null } });
    ["nu", "nd", "np", "ns", "ne"].forEach(id => $(id).value = ""); $("na").checked = false; $("nm").value = "";
    await loadAdmin();
    okMsg($("newUserErr"), "Angelegt.");
  } catch (e) { $("newUserErr").textContent = e.message; }
}

async function loadSettingsForm() {
  const s = state.settings = await api("settings");
  const blOpt = ([k, v]) => `<option value="${k}">${esc(v)}</option>`;
  const bl = Object.entries(s.bundeslaender);
  $("setBl").innerHTML = `<optgroup label="Deutschland">${bl.filter(([k]) => k !== "AT").map(blOpt).join("")}</optgroup>` +
    `<optgroup label="Österreich">${bl.filter(([k]) => k === "AT").map(blOpt).join("")}</optgroup>`;
  $("setBl").value = s.bundesland; $("setFree").value = s.company_free_days;
  showLan(s);
  $("setHalfVac").checked = s.half_free_vacation !== false;
  $("setTheme").innerHTML = Object.entries(s.themes || {}).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("");
  $("setTheme").value = s.theme_default || "classic";
  const cw = new Set(s.company_workdays || [1, 2, 3, 4, 5]);
  $("setWorkdays").innerHTML = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"].map((n, i) =>
    `<label class="inline"><input type="checkbox" class="cwd" value="${i + 1}" ${cw.has(i + 1) ? "checked" : ""}> ${n}</label>`).join("");
  applyBranding(state.branding || { company_name: "", logo: null });
  showRegional(s.bundesland, s.regional_holidays);
  $("setUrl").value = s.public_url || "";
  $("setTravIn").value = s.travel_in_minutes; $("setTravOut").value = s.travel_out_minutes;
  $$(".travSrc").forEach(c => { c.checked = (s.travel_sources || []).includes(c.value); });
  $("setDsmLogin").checked = s.dsm_login; $("setDsmCreate").checked = s.dsm_auto_create;
  $("setDsmAdmins").checked = s.dsm_admins; $("setDsmUrl").value = s.dsm_url || "";
  // im DSM-Fenster zeigt location auf DSM (Port 5000/5001) – die App selbst läuft auf ihrem eigenen Port
  $("setUrl").placeholder = s.public_url_env || "leer = nur im WLAN: " +
    (PROXY ? `http://${location.hostname}:${s.app_port}` : location.origin);
  $("setBreak").innerHTML = Object.entries(s.break_modes).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("");
  $("setBreak").value = s.break_mode; $("setMin").value = s.break_minutes;
  $("setOpenLimit").value = s.open_limit_hours; $("setOpenAuto").checked = s.open_auto_close;
  $("setArbzg").checked = s.arbzg_warnings;
  $("setAfter").value = (s.break_after_min ?? 360) / 60;
  $("setBrkSelf").value = s.break_self_service || "approval";
  breakFields();
  // Mailversand
  $("mailMonthly").checked = s.mail_monthly; $("mailYearly").checked = s.mail_yearly;
  $$(".mailFmt").forEach(c => { c.checked = (s.mail_formats || []).includes(c.value); });
  $("smtpHost").value = s.smtp_host || ""; $("smtpPort").value = s.smtp_port || 587;
  $("smtpSec").value = s.smtp_security || "starttls"; $("smtpUser").value = s.smtp_user || "";
  $("smtpPw").value = ""; $("smtpPw").placeholder = s.smtp_password_set ? "gespeichert – leer = unverändert" : "";
  $("smtpFrom").value = s.smtp_from || ""; $("smtpFromName").value = s.smtp_from_name || "";
  $$("input[name=mailTr]").forEach(r => r.checked = r.value === (s.mail_transport || "smtp"));
  $("mailTrExtLbl").classList.toggle("hidden", !s.mail_external && s.mail_transport !== "external");
  $("mailExternal").innerHTML = s.mail_external ? `Die Mails gehen an: <b>${esc(s.mail_external)}</b> (eingetragen in der config.env der NAS).`
    : "In der config.env ist kein eigener Mailweg eingetragen (ZE_MAIL_COMMAND oder ZE_MAIL_SOCKET).";
  $("grTenant").value = s.graph_tenant || ""; $("grClient").value = s.graph_client_id || "";
  $("grSecret").value = ""; $("grSecret").placeholder = s.graph_secret_set ? "gespeichert – leer = unverändert" : "";
  $("grSecretDel").classList.toggle("hidden", !s.graph_secret_set);
  $("grCertInfo").textContent = s.graph_cert_thumbprint ? "Zertifikat hinterlegt, Fingerabdruck " + s.graph_cert_thumbprint : "";
  $("grCertDel").classList.toggle("hidden", !s.graph_cert_thumbprint);
  $("grSaveSent").checked = !!s.graph_save_sent;
  showMailTr();
  if (!$("mailTestTo").value) $("mailTestTo").value = state.me.email || "";
  loadMailLog().catch(() => {});
  loadSumLists().catch(e => { $("slErr").textContent = e.message; });
  const h = await api("holidays");
  $("holYear").textContent = `${h.year} · ${esc(h.bundesland_name)}`;
  $("holTable").innerHTML = "<tbody>" + h.days.map(d => `<tr><td>${d.weekday} ${deDate(d.date)}</td><td>${esc(d.name)}</td></tr>`).join("") + "</tbody>";
}

// Regionale Feiertage (gelten nur in Teilen des Bundeslands) – Auswahl unter dem Bundesland
function showRegional(bl, active) {
  const opts = (state.settings.regional_by_land || {})[bl] || {};
  const keys = Object.keys(opts);
  $("setRegional").classList.toggle("hidden", !keys.length);
  const intro = bl === "AT"
    ? "Landespatrone – keine gesetzlichen Feiertage, nur ankreuzen, wenn sie bei euch frei sind (24.12. und 31.12. bei Bedarf unter „Betriebsfreie Tage“):"
    : "Regionale Feiertage (nur ankreuzen, wenn sie am Arbeitsort gelten):";
  $("setRegional").innerHTML = keys.length ? `<span class="muted">${intro}</span>` +
    keys.map(k => `<label class="inline" title="${esc(opts[k].info)}"><input type="checkbox" class="regHol" value="${k}"
      ${(active == null ? opts[k].default : active.includes(k)) ? "checked" : ""}> ${esc(opts[k].name)}
      <span class="muted">(${esc(opts[k].info)})</span></label>`).join("") : "";
}

async function saveSettings() {
  $("setErr").textContent = "";
  try {
    await api("settings", { method: "PATCH", body: { bundesland: $("setBl").value, company_free_days: $("setFree").value,
      half_free_vacation: $("setHalfVac").checked,
      regional_holidays: $$(".regHol").filter(c => c.checked).map(c => c.value),
      theme_default: $("setTheme").value,
      company_workdays: $$(".cwd").filter(c => c.checked).map(c => Number(c.value)),
      break_mode: $("setBreak").value, break_minutes: Number($("setMin").value || 0),
      break_after_min: Math.round(Number($("setAfter").value || 0) * 60),
      break_self_service: $("setBrkSelf").value, public_url: $("setUrl").value.trim(),
      dsm_login: $("setDsmLogin").checked, dsm_auto_create: $("setDsmCreate").checked, dsm_admins: $("setDsmAdmins").checked,
      dsm_url: $("setDsmUrl").value.trim() || null,
      travel_in_minutes: Number($("setTravIn").value || 0), travel_out_minutes: Number($("setTravOut").value || 0),
      travel_sources: $$(".travSrc").filter(c => c.checked).map(c => c.value),
      open_limit_hours: Number($("setOpenLimit").value || 0), open_auto_close: $("setOpenAuto").checked,
      arbzg_warnings: $("setArbzg").checked } });
    applyBranding(await api("branding", { method: "PATCH", body: { company_name: $("setCompany").value.trim() } }));
    await loadSettingsForm();
    state.me = await api("me"); if (window.zeTheme) zeTheme(state.me.theme_effective);
    okMsg($("setErr"), "Gespeichert.");
  } catch (e) { $("setErr").textContent = e.message; }
}

// Mailversand
async function saveMail() {
  $("mailErr").textContent = "";
  try {
    const body = { mail_monthly: $("mailMonthly").checked, mail_yearly: $("mailYearly").checked,
      mail_formats: $$(".mailFmt").filter(c => c.checked).map(c => c.value),
      smtp_host: $("smtpHost").value.trim(), smtp_port: Number($("smtpPort").value || 587), smtp_security: $("smtpSec").value,
      smtp_user: $("smtpUser").value.trim(), smtp_from: $("smtpFrom").value.trim(), smtp_from_name: $("smtpFromName").value.trim(),
      mail_transport: mailTr(), graph_tenant: $("grTenant").value.trim(), graph_client_id: $("grClient").value.trim(),
      graph_save_sent: $("grSaveSent").checked };
    if ($("smtpPw").value) body.smtp_password = $("smtpPw").value;
    if ($("grSecret").value) body.graph_secret = $("grSecret").value;
    if (state.grCertPem) body.graph_cert_pem = state.grCertPem;
    await api("settings", { method: "PATCH", body });
    state.grCertPem = null;
    await loadSettingsForm();
    okMsg($("mailErr"), "Gespeichert.");
  } catch (e) { $("mailErr").textContent = e.message; }
}
const mailTr = () => (document.querySelector("input[name=mailTr]:checked") || {}).value || "smtp";
function showMailTr() {
  const t = mailTr();
  $("mailSmtp").classList.toggle("hidden", t !== "smtp");
  $("mailGraph").classList.toggle("hidden", t !== "graph");
  $("mailExternal").classList.toggle("hidden", t !== "external");
}
$$("input[name=mailTr]").forEach(r => r.onchange = showMailTr);
$("grCertFile").onchange = () => {
  const f = $("grCertFile").files[0];
  if (!f) return;
  const rd = new FileReader();
  rd.onload = () => { state.grCertPem = String(rd.result); $("grCertInfo").textContent = f.name + " – wird beim Speichern geprüft"; };
  rd.readAsText(f);
};
const grClear = async (what) => {
  if (!confirm(what === "cert" ? "Zertifikat löschen?" : "Client-Secret löschen?")) return;
  try { await api("settings", { method: "PATCH", body: { graph_clear: what } }); await loadSettingsForm(); }
  catch (e) { $("mailErr").textContent = e.message; }
};
$("grSecretDel").onclick = () => grClear("secret");
$("grCertDel").onclick = () => grClear("cert");
async function testMail() {
  $("mailErr").textContent = "";
  const to = $("mailTestTo").value.trim();
  if (!to) { $("mailErr").textContent = "Bitte eine Adresse für die Testmail eintragen."; return; }
  $("mailTest").disabled = true; $("mailTest").textContent = "Sende …";
  try { const r = await api("settings/mail-test", { method: "POST", body: { to } }); okMsg($("mailErr"), r.message); }
  catch (e) { $("mailErr").textContent = e.message; }
  finally { $("mailTest").disabled = false; $("mailTest").textContent = "Testmail senden"; }
}
async function loadMailLog() {
  const rows = await api("reports/mail-log?limit=50");
  const fmt = (iso) => iso ? new Date(iso).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" }) : "";
  $("mailLog").innerHTML = rows.length ? `<thead><tr><th>Bericht</th><th>Mitarbeiter</th><th>an</th><th>Status</th><th>zuletzt</th></tr></thead><tbody>` +
    rows.map(r => `<tr><td>${esc(r.period)}</td><td>${r.summary ? `<i>${esc(r.display_name)}</i>` : esc(r.display_name)}</td><td>${esc(r.recipient || "")}</td>
      <td>${r.status === "sent" ? '<span class="pos">verschickt</span>' : `<span class="neg">Fehler (${r.attempts}×)</span> <span class="muted small">${esc(r.error || "")}</span>`}</td>
      <td>${fmt(r.sent_at || r.last_attempt)}</td></tr>`).join("") + "</tbody>"
    : '<tbody><tr><td class="muted">Noch keine automatischen Berichte verschickt.</td></tr></tbody>';
}

// Berichte: Download und Mail
async function downloadFile(path, fallbackName) {
  // per fetch statt Link, damit es auch im DSM-Fenster mit Header-Login klappt
  const res = await fetch(url(path), { credentials: "same-origin", cache: "no-store", headers: authHeaders() });
  if (!res.ok) {
    let msg = "Fehler " + res.status;
    try { const d = await res.json(); if (typeof d.detail === "string") msg = d.detail; } catch (e) { /* egal */ }
    throw new Error("Download fehlgeschlagen: " + msg);
  }
  const name = ((res.headers.get("content-disposition") || "").match(/filename="([^"]+)"/) || [])[1] || fallbackName;
  const blobUrl = URL.createObjectURL(await res.blob());
  const a = document.createElement("a"); a.href = blobUrl; a.download = name; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(blobUrl), 4000);
}
const reportPeriod = (scope) => scope === "year" ? String(state.year) : state.month;
const reportMsgEl = (scope) => scope === "year" ? $("yErr") : $("mMsg");
async function downloadReport(btn) {
  const scope = btn.dataset.scope, fmt = btn.dataset.fmt, el = reportMsgEl(scope);
  el.textContent = ""; btn.disabled = true;
  try { await downloadFile(`api/v1/reports/download?user_id=${state.uid}&period=${reportPeriod(scope)}&format=${fmt}`, `bericht.${fmt}`); }
  catch (e) { el.textContent = e.message; }
  finally { btn.disabled = false; }
}
async function mailReport(btn) {
  const scope = btn.dataset.scope, el = reportMsgEl(scope), period = reportPeriod(scope);
  el.textContent = "";
  const person = (state.users || []).find(u => u.id === state.uid) || (state.uid === state.me.id ? state.me : {});
  if (!person.email) {
    el.textContent = state.uid === state.me.id
      ? "Für dich ist keine E-Mail-Adresse hinterlegt – bitte unter „Mein Zugang“ eintragen."
      : `Für ${person.display_name || "diese Person"} ist keine E-Mail-Adresse hinterlegt – bitte unter Verwaltung → Mitarbeiter eintragen.`;
    return;
  }
  const what = scope === "year" ? `Jahresübersicht ${period}`
    : `Arbeitszeitnachweis ${new Date(period + "-01T12:00").toLocaleDateString("de-DE", { month: "long", year: "numeric" })}`;
  if (!confirm(`${what} an ${person.email} schicken?`)) return;
  btn.disabled = true;
  try { const r = await api("reports/mail", { method: "POST", body: { period, user_id: state.uid } }); okMsg(el, r.message); }
  catch (e) { el.textContent = e.message; }
  finally { btn.disabled = false; }
}

// Mein Zugang: eigene Mailadresse
// ---------- Design ----------
const THEME_SW = { classic: ["#f4f5f7", "#ffffff", "#0f766e"], dsm: ["#eef2f7", "#ffffff", "#057feb"],
                   dark: ["#0b0d10", "#15181d", "#f5a524"], warm: ["#f6efe4", "#fffdf9", "#b5400b"] };
const THEME_INFO = { classic: "Petrol, hell – bei dunklem Gerät automatisch dunkel", dsm: "Blau wie DSM 7, passt ins DSM-Fenster",
                     dark: "Immer dunkel – angenehm im Nachtdienst", warm: "Sandtöne, größere Schrift und Knöpfe" };
function showThemes() {
  const themes = state.settings.themes || {};
  const def = state.settings.theme_default || "classic";
  const mine = state.me.theme || "";
  const tile = (key, name, info, sw) => `<button class="theme-opt ${key === mine ? "on" : ""}" data-theme-key="${key}">
      <span class="sw">${sw.map(c => `<i style="background:${c}"></i>`).join("")}</span>
      <b>${esc(name)}</b><span class="muted small">${esc(info)}</span></button>`;
  $("themeList").innerHTML = tile("", "Standard der Firma", `zurzeit: ${themes[def] || def}`, THEME_SW[def] || THEME_SW.classic) +
    Object.entries(themes).map(([k, v]) => tile(k, v, THEME_INFO[k] || "", THEME_SW[k] || THEME_SW.classic)).join("");
  $$("#themeList [data-theme-key]").forEach(b => b.onclick = async () => {
    $("themeErr").textContent = "";
    const key = b.dataset.themeKey || null;
    if (window.zeTheme) zeTheme(key || def);            // sofort zeigen
    try {
      state.me = await api("me", { method: "PATCH", body: { theme: key } });
      if (window.zeTheme) zeTheme(state.me.theme_effective);
      showThemes();
    } catch (e) { $("themeErr").textContent = e.message; }
  });
}

function loadMeMail() {
  const s = state.settings || {};
  $("meEmail").value = state.me.email || "";
  $("meReportMail").checked = state.me.report_mail !== false;
  const auto = [s.mail_monthly && "Monatsbericht am 1. des Monats", s.mail_yearly && "Jahresbericht im Januar"].filter(Boolean);
  $("meMailInfo").textContent = auto.length
    ? `Automatisch: ${auto.join(" und ")}. Einzelne Berichte kannst du jederzeit unter „Monat“ oder „Jahr“ mit „Mail“ schicken.`
    : "Der automatische Versand ist noch nicht eingeschaltet (Admin: Verwaltung → Berichte per Mail). Mit „Mail“ unter „Monat“ oder „Jahr“ geht es jederzeit von Hand.";
}
async function saveMeMail() {
  $("meMailErr").textContent = "";
  try {
    state.me = await api("me", { method: "PATCH", body: { email: $("meEmail").value.trim(), report_mail: $("meReportMail").checked } });
    loadMeMail();
    okMsg($("meMailErr"), "Gespeichert.");
  } catch (e) { $("meMailErr").textContent = e.message; }
}

// Import
const STATUS = { neu: "neu", doppelt: "schon vorhanden", konflikt: "Konflikt", fehler: "Fehler", "übersprungen": "übersprungen" };
async function runImport(commit) {
  $("impErr").textContent = "";
  const f = $("impFile").files[0];
  if (!f) { $("impErr").textContent = "Bitte eine CSV-Datei auswählen."; return; }
  try {
    const text = await f.text();
    const res = await api("import", { method: "POST", body: { user_id: Number($("impUser").value), kind: $("impKind").value, csv_text: text, commit } });
    const neu = res.summary.neu || 0;
    $("impSummary").innerHTML = Object.entries(res.summary).map(([k, v]) => `<span class="tag st-${esc(k)}">${v} ${esc(STATUS[k] || k)}</span>`).join(" ") +
      (commit ? ` <b class="pos">→ ${res.imported} übernommen</b>` : "");
    $("impCommit").textContent = `${neu} übernehmen`;
    $("impCommit").disabled = commit || neu === 0;
    const what = (r) => r.start ? `${esc(r.start)} – ${esc(r.end || "")}${r.hours ? ` (${String(r.hours).replace(".", ",")} h)` : ""}`
      : `${deDate(r.day)} ${r.label ? esc(r.label) : ""}${r.half_day ? " ½" : ""}`;
    $("impTable").innerHTML = `<thead><tr><th>Zeile</th><th>Status</th><th>Inhalt</th><th>Notiz / Hinweis</th></tr></thead><tbody>` +
      res.rows.map(r => `<tr><td class="muted">${r.line}</td><td class="st-${esc(r.status)}">${esc(STATUS[r.status] || r.status)}</td>
        <td>${r.start || r.day ? what(r) : `<code>${esc(r.raw)}</code>`}</td><td>${esc(r.message || r.note || "")}</td></tr>`).join("") + "</tbody>";
    $("impResult").classList.remove("hidden");
  } catch (e) { $("impErr").textContent = e.message; }
}

// ---------- Mein Zugang ----------
async function makeQr() {
  const uid = isAdmin() ? Number($("qrUser").value) : state.me.id;
  const path = uid === state.me.id ? "me/tokens" : `users/${uid}/tokens`;
  const r = await api(path, { method: "POST", body: { label: "iPhone Kurzbefehl", host_hint: location.hostname } });
  const lanOnly = !r.server_is_public;
  $("qrBox").innerHTML = `<div>${r.qr_svg.replace(/<\?xml[^>]*>/, "")}</div>
    <div><b>Mit der iPhone-Kamera scannen.</b> Es öffnet sich eine persönliche Einrichtungsseite mit
      Test-Knopf, Kopier-Knöpfen und Anleitung für die Kurzbefehle „Kommen“ und „Gehen“.<br><br>
      <a class="btn" href="${esc(r.setup_url)}" target="_blank" rel="noopener noreferrer">Einrichtungsseite öffnen</a>
      <button class="mini" id="qrCopy" style="margin-left:6px">Link kopieren</button><br><br>
      <span class="muted small">Adresse im Link: <b>${esc(r.setup.server)}</b>
      ${lanOnly ? `<br><span class="neg">Funktioniert nur im WLAN.</span> Für unterwegs eine https-Adresse (Reverse Proxy) unter
        ${isAdmin() ? "Verwaltung → Einstellungen → Öffentliche Adresse" : "den Einstellungen (Admin)"} eintragen und neuen QR-Code erzeugen.` :
        (isAdmin() ? " – ändern unter Verwaltung → Einstellungen → Öffentliche Adresse" : "")}</span><br>
      <span class="muted small">Der Link ist ein persönlicher Schlüssel – nicht weitergeben. Jeder neue QR-Code erzeugt einen
        weiteren Schlüssel; alte bleiben gültig, bis der Admin sie sperrt.</span></div>`;
  $("qrBox").classList.remove("hidden");
  loadTokens().catch(() => {});
  $("qrCopy").onclick = async () => {
    try { await navigator.clipboard.writeText(r.setup_url); $("qrCopy").textContent = "Kopiert ✓"; }
    catch (e) { prompt("Link kopieren:", r.setup_url); }
  };
}

function tokenOwner() { return isAdmin() ? Number($("qrUser").value) : state.me.id; }
async function loadTokens() {
  const uid = tokenOwner();
  const base = uid === state.me.id ? "me/tokens" : `users/${uid}/tokens`;
  const list = await api(base);
  const fmt = (iso) => iso ? new Date(iso).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" }) : "noch nie";
  $("tokTable").innerHTML = list.length ? `<thead><tr><th>Bezeichnung</th><th>erstellt</th><th>zuletzt benutzt</th><th></th></tr></thead><tbody>` +
    list.map(t => `<tr><td>${esc(t.label)}</td><td>${fmt(t.created_at)}</td><td>${fmt(t.last_used_at)}</td>
      <td><button class="mini danger" data-tok="${t.id}">Sperren</button></td></tr>`).join("") + "</tbody>"
    : '<tbody><tr><td class="muted">Noch keine Zugänge – oben einen QR-Code erzeugen.</td></tr></tbody>';
  $$("#tokTable [data-tok]").forEach(b => b.onclick = async () => {
    if (!confirm("Diesen Zugang sperren? Kurzbefehle mit diesem Schlüssel funktionieren dann nicht mehr.")) return;
    try { await api(`${base}/${b.dataset.tok}`, { method: "DELETE" }); await loadTokens(); okMsg($("tokErr"), "Gesperrt."); }
    catch (e) { $("tokErr").textContent = e.message; }
  });
}

async function changePw() {
  $("pwErr").textContent = "";
  try {
    await api("me/password", { method: "POST", body: { old_password: $("pwOld").value, new_password: $("pwNew").value } });
    okMsg($("pwErr"), "Geändert. Bitte neu anmelden.");
    setTimeout(showLogin, 1200);
  } catch (e) { $("pwErr").textContent = e.message; }
}

// ---------- Ereignisse ----------
$("loginBtn").onclick = login;
$("lp").addEventListener("keydown", e => e.key === "Enter" && login());
$("lo").addEventListener("keydown", e => e.key === "Enter" && login());
$("logoutBtn").onclick = async () => { try { await api("auth/logout", { method: "POST" }); } finally { session.set(""); showLogin(); } };
$("tabs").addEventListener("click", e => { const b = e.target.closest("button[data-tab]"); if (b) showTab(b.dataset.tab); });
$("clockBtn").onclick = clockAction;
$("mMonth").onchange = () => { if ($("mMonth").value) { state.month = $("mMonth").value; state.openDay = null; loadMonth(); } };
$("mPrev").onclick = () => shiftMonth(-1);
$("mNext").onclick = () => shiftMonth(1);
$("mWarn").addEventListener("click", async e => {
  const day = e.target.closest("[data-review]")?.dataset.review;
  if (!day || state.monthClosed) return;
  try {
    state.openDay = day;
    await loadMonth();
    $("mTable").querySelector("tr.detail")?.scrollIntoView({ block: "center" });
  } catch (err) { alert(err.message); }
});
$("mTable").addEventListener("click", e => onMonthClick(e).catch(err => alert(err.message)));
$("csvBtn").onclick = async () => {
  const { from, to } = monthRange();
  $("mMsg").textContent = "";
  try { await downloadFile(`api/v1/reports/export.csv?user_id=${state.uid}&from=${from}&to=${to}`, "zeiterfassung.csv"); }
  catch (e) { $("mMsg").textContent = e.message; }
};
$$(".dl").forEach(b => b.onclick = () => downloadReport(b));
$$(".mailRep").forEach(b => b.onclick = () => mailReport(b));
$("mailSave").onclick = saveMail;
$("updCheck").onclick = checkUpdates;
function showLan(s) {
  $("lanAccess").checked = !!s.lan_access_configured;
  $("lanWarn").classList.toggle("hidden", !s.lan_access || !!(state.settings && (state.settings.lan_warn_dismissed || state.settings.lan_allow)));
  $("lanAllow").value = (state.settings && state.settings.lan_allow) || "";
  $("lanDismissed").checked = !!(state.settings && state.settings.lan_warn_dismissed);
  $("lanErr").innerHTML = s.lan_access !== s.lan_access_configured
    ? '<span class="ok">Gespeichert – gilt nach dem Neustart des Pakets (Paket-Zentrum → Zeiterfassung → Stoppen, dann Ausführen).</span>' : "";
}
async function setLanDismissed(on) {
  state.settings = await api("settings", { method: "PATCH", body: { lan_warn_dismissed: on } });
  $("lanWarn").classList.toggle("hidden", on || !state.settings.lan_access);
  $("lanDismissed").checked = on;
}
$("lanDismiss").onclick = () => setLanDismissed(true).catch(e => alert(e.message));
$("lanAllowSave").onclick = async () => {
  $("lanErr").textContent = "";
  try {
    const r = await api("settings/lan-allow", { method: "POST", body: { allow: $("lanAllow").value.trim() } });
    state.settings.lan_allow = r.lan_allow; $("lanAllow").value = r.lan_allow;
    $("lanWarn").classList.toggle("hidden", !!r.lan_allow || state.settings.lan_warn_dismissed || !state.settings.lan_access);
    okMsg($("lanErr"), r.lan_allow ? `Direktzugriff nur noch von ${r.lan_allow} und der NAS selbst.` : "Direktzugriff wieder von allen Geräten im Netz.");
  } catch (e) { $("lanErr").textContent = e.message; }
};
$("lanDismissed").onchange = () => setLanDismissed($("lanDismissed").checked).catch(e => { $("lanErr").textContent = e.message; });
$("lanAccess").onchange = async () => {
  const lan = $("lanAccess").checked;
  const msg = lan ? "Direkten Zugriff im Netzwerk (http://NAS:8765, unverschlüsselt) einschalten?"
                  : "Direkten Zugriff im Netzwerk ausschalten?\n\nDanach geht es nur noch über das DSM-Fenster und den Reverse Proxy von DSM (https). Kiosk-Tablets, Kurzbefehle und NFC-Aufkleber mit http://NAS:8765 funktionieren dann nicht mehr.";
  if (!confirm(msg)) { $("lanAccess").checked = !lan; return; }
  try { showLan(await api("settings/lan", { method: "POST", body: { lan } })); }
  catch (e) { $("lanErr").textContent = e.message; $("lanAccess").checked = !lan; }
};
$("bkSave").onclick = saveBackups;
$("clAll").onclick = closeAll;
$("kNew").onclick = newKiosk;
$("lvSend").onclick = sendLeave;
$("lvDecideAll").onchange = () => loadLeaveDecide().catch(e => { $("lvDecideErr").textContent = e.message; });
$("lvFrom").onchange = () => { if (!$("lvTo").value || $("lvTo").value < $("lvFrom").value) $("lvTo").value = $("lvFrom").value; };
$("brNew").onclick = newBranch;
$("brList").addEventListener("click", e => { const b = e.target.closest("[data-bract]"); if (b) branchAction(b); });
$("pinSave").onclick = () => savePin(false);
$("pinDel").onclick = () => savePin(true);
$("alGo").onclick = () => loadAudit(false).catch(e => { $("alErr").textContent = e.message; });
$("alQ").addEventListener("keydown", e => { if (e.key === "Enter") $("alGo").click(); });
$("alMore").onclick = () => loadAudit(true).catch(e => { $("alErr").textContent = e.message; });
$("alCsv").onclick = () => downloadFile("api/v1/audit/export.csv?" + auditFilter().toString(), "aenderungsprotokoll.csv")
  .catch(e => { $("alErr").textContent = e.message; });
$("rqDone").onchange = () => loadAdminRequests().catch(e => { $("rqErr").textContent = e.message; });
$("bkNow").onclick = backupNow;
$("updCopy").onclick = async () => {
  const t = $("updSrc").textContent;
  try { await navigator.clipboard.writeText(t); $("updCopy").textContent = "Kopiert ✓"; } catch (e) { prompt("Adresse kopieren:", t); }
};
$("smtpSec").onchange = () => {  // passenden Standard-Port vorschlagen
  const port = { starttls: "587", ssl: "465", none: "25" }[$("smtpSec").value];
  if (["587", "465", "25", ""].includes($("smtpPort").value)) $("smtpPort").value = port;
};
$("mailTest").onclick = testMail;
$("meMailSave").onclick = saveMeMail;
const tmShift = n => { const [y, m] = state.teamMonth.split("-").map(Number); const d = new Date(y, m - 1 + n, 1);
  state.teamMonth = `${d.getFullYear()}-${p2(d.getMonth() + 1)}`; state.teamHl = null; loadTeam(); };
$("tmPrev").onclick = () => tmShift(-1);
$("calNew").onclick = () => newCalFeed({ kind: "personal", include_pending: $("calPend").checked });
$("calNewBranch").onclick = () => newCalFeed({ kind: "branch", branch_id: $("calBranch").value ? Number($("calBranch").value) : null,
  show_kinds: $("calKinds").checked, include_pending: $("calBPend").checked });
$("calCopy").onclick = () => { $("calUrl").select(); try { navigator.clipboard.writeText($("calUrl").value); } catch (e) {} $("calCopy").textContent = "Kopiert"; setTimeout(() => $("calCopy").textContent = "Kopieren", 1500); };
$("tmNext").onclick = () => tmShift(1);
$("tmBranch").onchange = () => { state.teamBranch = $("tmBranch").value || null; loadTeam(); };
$("yPrev").onclick = () => { state.year--; clearSel(); loadYear(); };
$("yNext").onclick = () => { state.year++; clearSel(); loadYear(); };
$$(".userSel").forEach(s => s.addEventListener("change", () => {
  state.uid = Number(s.value); state.openDay = null; clearSel();
  $$(".userSel").forEach(o => { o.value = s.value; });
  if (state.tab === "month") loadMonth(); else loadYear();
}));
$("usersTable").addEventListener("click", e => {
  const b = e.target.closest(".usave"); if (b) return saveUserRow(b);
  const ed = e.target.closest(".uedit-btn"); if (ed) return openUserEdit(ed.closest("tr"));
  const cl = e.target.closest(".ucancel"); if (cl) { cl.closest("tr").remove(); state.editUid = null; return; }
  const pr = e.target.closest("[data-pinreset]");
  if (pr) {
    const tr = pr.closest("tr");
    if (!confirm("PIN dieses Mitarbeiters löschen? Er setzt danach unter „Mein Zugang“ eine neue.")) return;
    return api(`users/${tr.dataset.id}/pin`, { method: "PUT", body: { pin: null } }).then(loadAdmin)
      .catch(err => { $("usersErr").textContent = err.message; });
  }
  const ua = e.target.closest("[data-uact]"); if (ua) return userAction(ua);
  const v = e.target.closest(".usched"); if (v) return toggleSchedules(v.closest("tr"));
  const a = e.target.closest("[data-sact]"); if (a) return scheduleAction(a);
});
$("newUserBtn").onclick = newUser;
$("adminNav").addEventListener("click", e => { const b = e.target.closest("[data-asec]"); if (b) { showAdminSec(b.dataset.asec); window.scrollTo(0, 0); } });
function breakFields() {
  const m = $("setBreak").value;
  $("setMinWrap").classList.toggle("hidden", m !== "fixed" && m !== "threshold");
  $("setAfterWrap").classList.toggle("hidden", m !== "threshold");
  $("setAfterHint").classList.toggle("hidden", m !== "threshold");
  $("setActualHint").classList.toggle("hidden", m !== "actual");
}
$("setBreak").onchange = () => {
  // sinnvolle Vorgabe beim Umschalten: 60 min ab über 6 h
  if ($("setBreak").value === "threshold" && state.settings && state.settings.break_mode !== "threshold") {
    if (!Number($("setAfter").value)) $("setAfter").value = 6;
    $("setMin").value = 60;
  }
  breakFields();
};
$("setBtn").onclick = saveSettings;
$("setBl").onchange = () => showRegional($("setBl").value, $("setBl").value === state.settings.bundesland ? state.settings.regional_holidays : null);
$("impPreview").onclick = () => runImport(false);
$("impCommit").onclick = () => runImport(true);
$("impFile").onchange = () => $("impResult").classList.add("hidden");
$("impKind").onchange = () => $("impResult").classList.add("hidden");
$("qrBtn").onclick = () => makeQr().catch(e => alert(e.message));
$("qrUser").addEventListener("change", () => { $("qrBox").classList.add("hidden"); loadTokens().catch(() => {}); });
$("pwBtn").onclick = changePw;
setupYearSelection();

// Firmenname und -logo (öffentlich, auch vor der Anmeldung)
async function loadBranding() {
  try {
    const res = await fetch(url("api/v1/branding"), { cache: "no-store" });
    if (res.ok) applyBranding(await res.json());
  } catch (e) { /* egal */ }
}
function applyBranding(b) {
  state.branding = b;
  const name = (b && b.company_name) || "Zeiterfassung";
  $$(".brandName").forEach(el => { el.textContent = name; });
  document.title = b && b.company_name ? `Zeiterfassung – ${b.company_name}` : "Zeiterfassung";
  const src = b && b.logo ? url(`api/v1/branding/logo?v=${b.logo.version}`) : "";
  $$(".brandLogo").forEach(img => { img.classList.toggle("hidden", !src); if (src) img.src = src; });
  $$(".brand").forEach(h => h.classList.toggle("has-logo", !!src));
  if ($("logoPrev")) {
    $("logoPrev").classList.toggle("hidden", !src); if (src) $("logoPrev").src = src;
    $("logoDel").classList.toggle("hidden", !src);
    if (document.activeElement !== $("setCompany")) $("setCompany").value = (b && b.company_name) || "";
  }
}
$("logoFile").onchange = () => {
  const f = $("logoFile").files[0]; $("logoErr").textContent = "";
  if (!f) return;
  if (f.size > 1024 * 1024) { $("logoErr").textContent = "Das Logo ist zu groß (höchstens 1 MB)"; return; }
  const rd = new FileReader();
  rd.onload = async () => {
    try { applyBranding(await api("branding/logo", { method: "PUT", body: { data_url: rd.result } })); okMsg($("logoErr"), "Logo gespeichert."); }
    catch (e) { $("logoErr").textContent = e.message; }
    $("logoFile").value = "";
  };
  rd.readAsDataURL(f);
};
$("logoDel").onclick = async () => {
  if (!confirm("Firmenlogo entfernen?")) return;
  try { applyBranding(await api("branding/logo", { method: "DELETE" })); } catch (e) { $("logoErr").textContent = e.message; }
};

loadBranding();
start().catch(showLogin);
