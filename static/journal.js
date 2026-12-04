"use strict";

const $ = selector => document.querySelector(selector);
const screen = $("#screen");
const sheet = $("#sheet");
const e = value => String(value ?? "").replace(/[&<>"']/g, char => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
})[char]);
const fmt = value => value == null ? "—" : Number(value).toLocaleString(undefined, { maximumFractionDigits: 1 });
const groups = { breakfast: "Breakfast", lunch: "Lunch", dinner: "Dinner", snack: "Snacks" };
const macros = [["protein_g", "Protein", "green"], ["carbs_g", "Carbs", "teal"], ["fat_g", "Fat", "violet"]];
const targets = [["goal_kcal", "Calorie goal (kcal)"], ["expenditure_kcal", "Estimated burn (kcal)"],
  ["protein_g", "Protein (g)"], ["carbs_g", "Carbs (g)"], ["fat_g", "Fat (g)"]];
let profile, currentDay, view, renderId = 0, busy = false;
let dateCursor, shownDate;
const sheetBody = $("#sheet-body");

async function api(path, method = "GET", body, headers = {}, signal) {
  const options = { method, cache: "no-store", headers: { ...headers }, signal };
  if (body instanceof FormData) options.body = body;
  else if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  if (response.status === 401) {
    if (path !== "/api/account") location.replace("/login");
    throw new Error("Please check your password and sign in again.");
  }
  if (response.status === 204) return;
  const data = await response.json();
  if (!response.ok) throw new Error(data.error?.message || data.error || "Something went wrong. Try again.");
  return data;
}

function dateParts(instant, zone = profile.timezone || "America/New_York") {
  return Object.fromEntries(new Intl.DateTimeFormat("en-US", { timeZone: zone, year: "numeric",
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit",
    hourCycle: "h23" }).formatToParts(instant).map(part => [part.type, part.value]));
}
function today() {
  const { year, month, day } = dateParts(new Date());
  return [year, month, day].join("-");
}
function shift(iso, count) {
  const day = new Date(iso + "T12:00:00Z");
  day.setUTCDate(day.getUTCDate() + count);
  return day.toISOString().slice(0, 10);
}
function formatDay(iso, options) {
  return new Intl.DateTimeFormat(undefined, { ...options, timeZone: "UTC" }).format(new Date(iso + "T12:00:00Z"));
}
const fullDay = iso => formatDay(iso, { weekday: "long", month: "long", day: "numeric", year: "numeric" });
const shortDay = iso => formatDay(iso, { weekday: "short", month: "short", day: "numeric" });
const dayTitle = iso => iso === today() ? "Today" : iso === shift(today(), -1) ? "Yesterday" : shortDay(iso);
const localTime = stamp => stamp ? new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit",
  timeZone: profile.timezone }).format(new Date(stamp)) : "";
function inputTime(stamp) {
  if (!stamp) return "";
  const { hour, minute } = dateParts(new Date(stamp));
  return hour + ":" + minute;
}
// Resolve the wall clock in the journal's timezone, including on daylight-saving boundaries.
function toInstant(day, time) {
  if (!time) return null;
  const target = Date.parse(day + "T" + time + ":00Z");
  let guess = target;
  for (let i = 0; i < 4; i++) {
    const p = dateParts(new Date(guess));
    const represented = Date.parse(p.year + "-" + p.month + "-" + p.day + "T" + p.hour + ":" + p.minute + ":00Z");
    if (target === represented) return new Date(guess).toISOString();
    guess += target - represented;
  }
  throw new Error("That local time falls in a daylight-saving change. Choose a different time.");
}

let statusTimer;
function status(text) {
  clearTimeout(statusTimer);
  if (text) statusTimer = setTimeout(() => status(""), 6000);
  $("#notice").textContent = text; $("#notice").hidden = !text;
}
function report(error) {
  const box = sheet.open ? $("#sheet-problem") : $("#problem");
  box.textContent = error.message; box.hidden = false;
}
function sheetView(title, html) {
  $("#sheet-title").textContent = title; sheetBody.innerHTML = html; $("#sheet-problem").textContent = "";
  if (!sheet.open) sheet.showModal();
  sheet.scrollTop = 0;
}
sheet.addEventListener("close", () => { endFlow(); sheetBody.replaceChildren(); $("#sheet-problem").textContent = ""; });
sheet.querySelector("[data-close]").onclick = () => sheet.close();
function percent(value, target) { return target > 0 ? Math.round(100 * value / target) : null; }
const fill = pct => Math.min(100, Math.max(0, Number(pct) || 0));
const styleFill = (color, pct) => 'style="--tone:var(--' + color + ');--fill:' + fill(pct) + '%"';
function rings(day) {
  const t = day.totals, goal = day.targets?.goal_kcal, burn = day.targets?.expenditure_kcal;
  const values = [
    ["Eaten", t.eaten_kcal, "teal", percent(t.eaten_kcal, goal)],
    ["Deficit", t.deficit_kcal, "amber", percent(t.deficit_kcal, burn)],
    ["Left to eat", t.remaining_kcal, "violet", t.remaining_kcal < 0 ? 100 : percent(t.remaining_kcal, goal)]
  ];
  return '<section class="panel"><h2>Energy summary</h2><div class="rings">' + values.map(([name, value, color, pct]) =>
    '<div class="ring"><div class="dial" ' + styleFill(color, pct) + '><span><strong class="' +
    (value < 0 ? "negative" : "") + '">' + fmt(value) + '</strong><small>kcal</small></span></div><b>' + name + '</b></div>'
  ).join("") + '</div><div class="figures">' + [[goal, "Goal"], [burn, "Calories burned (est.)"], [t.eaten_kcal, day.date === today() ? "Total today" : "Day total"]]
    .map(([v,l]) => '<div><strong>' + fmt(v) + '</strong><small>' + l + '</small></div>').join("") + '</div></section>';
}
function macroPanel(day) {
  return '<section class="panel"><h2>Macros</h2><div class="macros">' + macros.map(([key, name, color]) => {
    const target = day.targets?.[key], val = day.totals[key], pct = percent(val, target);
    return '<div><div class="macro-line"><strong>' + name + '</strong><span>' + fmt(val) + ' / ' + fmt(target) +
      ' g</span><span class="percent">' + (pct == null ? "—" : fmt(pct) + "%") +
      '</span></div><div class="track" aria-hidden="true" ' + styleFill(color, pct) + '><i></i></div></div>';
  }).join("") + '</div>' + (day.targets ? "" : '<a href="#settings" class="text-btn">Set daily targets</a>') + '</section>';
}
function mealRow(m) {
  const image = m.photos?.[0];
  const id = e(m.id);
  const thumb = image ? '<button data-photo="' + id + '" class="thumb" aria-label="Enlarge photo of ' + e(m.name) +
    '"><img src="' + e(image.thumb_url) + '" alt="" loading="lazy"></button>' :
    '<span class="photo-fallback" aria-hidden="true"><img src="/static/icon.png" alt=""></span>';
  const clock = localTime(m.eaten_at);
  return '<div class="meal">' + thumb + '<button class="meal-text" data-meal="' + id + '"><span><strong>' +
    e(m.name) + '</strong><small>' + (clock ? e(clock) + ' · ' : '') + 'P ' + fmt(m.protein_g) + ' · C ' +
    fmt(m.carbs_g) + ' · F ' + fmt(m.fat_g) + ' g</small>' +
    (m.note ? '<small class="meal-note">' + e(m.note) + '</small>' : '') +
    (m.status === "pending" ? '<span class="pending">Pending confirmation</span>' : '') +
    '</span><span class="meal-count"><strong>' + fmt(m.kcal) + '</strong><small>kcal</small></span></button></div>';
}
function dayScreen(day) {
  const groupCards = Object.entries(groups).map(([key, label], i) => {
    const items = day.meals.filter(m => m.meal_type === key);
    if (!items.length) return "";
    const sum = items.reduce((acc,m) => acc + (m.status === "confirmed" ? m.kcal : 0), 0);
    return '<section class="meal-group"><header><h3 class="group-title"><i style="--tone:var(--' +
      ["amber","green","violet","teal"][i] + ')"></i>' + label + '</h3><span class="group-total">' +
      fmt(sum) + ' kcal</span></header>' + items.map(mealRow).join("") + '</section>';
  }).join("");
  return '<div class="day-head"><div><h1><button class="day-title" data-date aria-label="' + e(dayTitle(day.date)) + ', choose journal date">' +
    e(dayTitle(day.date)) + '<span aria-hidden="true" class="chevron"></span></button></h1><span class="day-date">' +
    e(fullDay(day.date)) + '</span></div><div class="arrows"><button class="round" data-day="' +
    shift(day.date, -1) + '" aria-label="Previous day">‹</button><button class="round" data-day="' +
    shift(day.date, 1) + '" aria-label="Next day" ' + (day.date >= today() ? "disabled" : "") +
    '>›</button></div></div><div class="capture-actions"><button class="primary" data-camera>' +
    '<svg aria-hidden="true" width="23" height="23" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M3 7h4l2-3h6l2 3h4v13H3z"/><circle cx="12" cy="13" r="3.5"/></svg>Take a meal photo</button>' +
    '<button class="text-btn" data-library>Choose a photo</button></div><div class="summary">' + rings(day) + macroPanel(day) +
    '</div><div class="section-head"><h2>Meal diary</h2><button class="secondary" data-add>Add manually</button></div>' +
    (groupCards || '<div class="empty"><p>Nothing logged for this day.</p><p class="fine">Take a meal photo to review an estimate.</p>' +
      (day.date === today() && !profile.agents?.length && !profile.key_active
        ? '<p class="fine">Prefer to log meals in chat? <a href="#settings">Connect your AI agent in Settings</a>.</p>' : '') + '</div>') +
    '<p class="footnote">Estimates from photos and menus.</p>';
}
function historyScreen(days) {
  const rows = days.map(day => {
    const t = day.totals;
    const mini = macros.map(([key,, color]) => '<span ' + styleFill(color, percent(t[key],day.targets?.[key])) + '><i></i></span>').join("");
    return '<a class="history-item" href="#day/' + e(day.date) + '"><div><strong>' + e(shortDay(day.date)) +
      '</strong><small>' + (t.remaining_kcal == null ? "No target set" : fmt(Math.abs(t.remaining_kcal)) + (t.remaining_kcal < 0 ? " kcal over" : " kcal left")) +
      '</small><div class="mini" aria-hidden="true">' + mini + '</div></div><b>' + fmt(t.eaten_kcal) + ' kcal</b><span aria-hidden="true">›</span></a>';
  }).join("");
  return '<header class="page-head"><h1>History</h1><p class="day-date">Your logged days</p></header>' +
    (rows ? '<div class="history-list">' + rows + '</div>' : '<div class="empty">Your logged days will appear here.</div>');
}
function field(label, name, value, attrs = "") {
  return '<label>' + label + '<input name="' + name + '" value="' + e(value) + '" ' + attrs + '></label>';
}
function select(label, name, options, selected) {
  return '<label>' + label + '<select name="' + name + '">' + options.map(([value, text]) =>
    '<option value="' + e(value) + '" ' + (selected === value ? "selected" : "") + '>' + e(text) + '</option>').join("") + '</select></label>';
}
function settingsScreen(p, current) {
  const targetFields = targets.map(([key, label]) => field(label, key, current?.[key], 'type="number" required max="1000000" min="' + (key.endsWith("_g") ? "0.1" : "1") + '" step="' +
    (key.endsWith("_g") ? '0.1" inputmode="decimal"' : '1" inputmode="numeric"'))).join("");
  const audit = (p.audit || []).map(row => '<li>' + e(String(row.action).replace(/[_-]/g," ")) + ' · ' +
    e(new Date(row.created_at).toLocaleString(undefined, {timeZone:p.timezone})) + '</li>').join("");
  return '<header class="page-head"><h1>Settings</h1><p class="day-date">Signed in as ' + e(p.username) +
    (p.admin_mode ? ' · <a href="/admin">Manage users</a>' : '') +
    (p.acting_as ? ' · Signed in by ' + e(p.acting_as) : '') +
    '</p></header><div class="settings-grid"><div class="settings-col"><section class="settings-panel"><h2>Daily targets</h2>' +
    '<p class="fine">Changes apply from the date you choose.</p><form id="targets-form">' +
    field("Effective from","effective_from",today(),'type="date" required') +
    '<div class="form-grid">' + targetFields + '</div><button class="primary">Save targets</button></form></section>' +
    '<section class="settings-panel"><h2>Preferences</h2><form id="profile-form">' +
    field("Timezone","timezone",p.timezone,'required maxlength="100" list="zone-list"') + '<datalist id="zone-list">' +
    (typeof Intl.supportedValuesOf === "function" ? Intl.supportedValuesOf("timeZone").map(z => '<option value="' + e(z) + '"></option>').join("") : "") +
    '</datalist>' + select("Units", "units", [["us","US customary"],["metric","Metric"]], p.units) +
    '<label>Dietary notes (optional)<textarea name="dietary_notes" maxlength="2000" rows="2">' + e(p.dietary_notes) +
    '</textarea></label><button class="primary">Save preferences</button></form></section></div><div class="settings-col">' +
    '<section class="settings-panel"><h2>Connect your AI agent</h2><p>Ask your agent to open <a href="/agent">' + e(location.origin) + '/agent</a> in its browser and send you the approval link.</p>' +
    '<a class="btn secondary" href="sms:?body=' + encodeURIComponent('Please open ' + location.origin + '/agent in your browser and send me the one-time approval link to connect my food journal.') + '">Message your agent</a>' +
    (p.agents || []).map(agent => '<p>Connected ' + e(new Date(agent.approved_at * 1000).toLocaleString()) +
      ' <button class="text-btn danger" data-disconnect="' + agent.id + '">Disconnect agent</button></p>').join('') +
    '<h3>Manual API key</h3><p><strong>' + (p.key_active ? "API key active" : "No active API key") +
    '</strong></p>' + (p.key_last_used ? '<p class="fine">Last used ' + e(new Date(p.key_last_used).toLocaleString(undefined,{timeZone:p.timezone})) + '</p>' : '') +
    '<p class="fine">An active key lets your assistant read days and write meals.</p><div class="actions"><button class="secondary" data-key>' +
    (p.key_active ? "Rotate API key" : "Create API key") + '</button>' +
    (p.key_active ? '<button class="text-btn danger" data-revoke>Revoke key</button>' : '') +
    '</div></section><section class="settings-panel"><h2>Your journal</h2><div class="stack">' +
    '<a class="btn secondary" href="/static/conversations.html">Open meal chats</a><a class="btn secondary" href="/api/export" download>Export data and photos</a>' +
    '<button class="secondary" data-logout>Sign out</button><button class="text-btn danger" data-delete-account>Delete account and data</button></div></section>' +
    '<section class="settings-panel"><h2>Access activity</h2>' +
    (audit ? '<ul class="audit">' + audit + '</ul>' : '<p class="fine">No access changes recorded.</p>') + '</section></div></div>';
}
function gallery(photos, name) {
  return photos.length ? '<div class="gallery" role="region" aria-label="Meal photos" tabindex="0">' +
    photos.map((p,i) => '<img class="detail-photo" src="' + e(p.url || p.thumb_url) + '" alt="' + e(name) +
      ', photo ' + (i+1) + ' of ' + photos.length + '">').join("") + '</div>' +
    (photos.length > 1 ? '<p class="fine">Scroll across for all ' + photos.length + ' photos.</p>' : '') : '';
}
function details(m) {
  const facts = [["Meal",groups[m.meal_type]],["When",shortDay(m.date) + (m.eaten_at ? " · " + localTime(m.eaten_at) : "")],
    ["Energy",fmt(m.kcal) + " kcal"], ...macros.map(([key,label]) => [label,fmt(m[key]) + " g"])];
  const pending = m.status === "pending";
  sheetView(m.name, '<div class="stack">' + gallery(m.photos || [],m.name) +
    (pending ? '<p class="flow-msg">Your assistant logged this meal. Confirm it to count it in today’s totals.</p>' : '') +
    '<dl class="facts">' + facts.map(([k,v]) => '<div><dt>' + k + '</dt><dd>' + e(v) + '</dd></div>').join("") + '</dl>' +
    (m.note ? '<p class="note">' + e(m.note) + '</p>' : '') + '<div class="actions">' +
    (pending ? '<button class="primary" data-confirm-meal="' + e(m.id) + '">Confirm meal</button>' : '') +
    '<button class="' + (pending ? "secondary" : "primary") + '" data-edit="' + e(m.id) + '">Edit meal</button><button class="secondary" data-attach="' + e(m.id) +
    '">Add photo</button><button class="text-btn danger" data-remove="' + e(m.id) + '">Delete meal</button></div></div>');
}
const PHOTO_ACCEPT = "image/jpeg,image/png,image/webp,image/heic,image/heif,.heic,.heif";
const numberAttrs = (step, required) => 'type="number" min="0" max="1000000" step="' + step + '" inputmode="' +
  (step === "1" ? "numeric" : "decimal") + '"' + (required ? " required" : "");
function whenFields(date, time) {
  return '<div class="form-grid">' + field("Date","date",date,'type="date" required max="' + today() + '"') +
    field("Time (optional)","time",time,'type="time"') + '</div>';
}
const whenLabel = (date, time) => dayTitle(date) + (time ? " · " + new Intl.DateTimeFormat(undefined, {hour:"numeric",minute:"2-digit",timeZone:"UTC"})
  .format(new Date("2000-01-01T" + time + ":00Z")) : "");
// Manual entry and editing ask only for what a person knows; the journal fills in the bookkeeping fields.
function editMeal(m) {
  const macroFields = macros.map(([key,label]) => field(label + " (g)",key,m?.[key],numberAttrs("0.1"))).join("");
  sheetView(m ? "Edit meal" : "Add meal", '<form id="meal-form" data-id="' + e(m?.id) + '"><fieldset class="meal-fields">' +
    field("What did you eat?","name",m?.name,'required maxlength="200" placeholder="e.g. Turkey sandwich"') +
    '<div class="form-grid">' + field("Calories (kcal)","kcal",m?.kcal,numberAttrs("1", true)) +
    select("Meal","meal_type",Object.entries(groups),m?.meal_type || guessMealType()) + '</div>' +
    '<details class="adjust"' + (m ? " open" : "") + '><summary>Protein, carbs and fat' + (m ? "" : " (optional)") + '</summary><div class="form-grid">' + macroFields + '</div></details>' +
    '<details class="adjust"><summary class="when-summary">When: ' + e(whenLabel(m?.date || dateCursor, inputTime(m?.eaten_at) || (m ? "" : defaultTime()))) + '</summary>' +
    whenFields(m?.date || dateCursor, inputTime(m?.eaten_at) || (m ? "" : defaultTime())) + '</details>' +
    '<label>Note (optional)<textarea name="note" maxlength="500" rows="2">' + e(m?.note) + '</textarea></label>' +
    (m ? '' : '<label>Photos (optional, up to four)<input type="file" name="photo" multiple accept="' + PHOTO_ACCEPT + '"></label>') +
    '<button class="primary wide">Save meal</button></fieldset></form>');
}

// Photo flow: pick → analyzing → result card (or a recoverable failure) → Log it.
let flow = null;
function defaultTime() {
  if (dateCursor !== today()) return "";
  const { hour, minute } = dateParts(new Date());
  return hour + ":" + minute;
}
function guessMealType(time = defaultTime()) {
  const hour = Number((time || "12:00").slice(0, 2));
  return hour < 11 ? "breakfast" : hour < 15 ? "lunch" : hour >= 17 && hour < 22 ? "dinner" : "snack";
}
function pickPhotos(mode) {
  const input = document.createElement("input");
  input.type = "file";
  if (mode === "camera") { input.accept = "image/*"; input.capture = "environment"; }
  else { input.accept = PHOTO_ACCEPT; input.multiple = true; }
  input.onchange = () => { if (input.files.length) startPhotoFlow([...input.files]); };
  input.click();
}
// Read when a photo was taken from its EXIF block (JPEG and HEIC both carry "Exif\0\0" + a TIFF header).
async function photoTakenAt(file) {
  try {
    const bytes = new Uint8Array(await file.slice(0, 4 * 1024 ** 2).arrayBuffer());
    let start = -1;
    for (let i = 0; i < bytes.length - 10; i++) {
      if (bytes[i] === 0x45 && bytes[i+1] === 0x78 && bytes[i+2] === 0x69 && bytes[i+3] === 0x66 && bytes[i+4] === 0 && bytes[i+5] === 0 &&
          ((bytes[i+6] === 0x49 && bytes[i+7] === 0x49) || (bytes[i+6] === 0x4d && bytes[i+7] === 0x4d))) { start = i + 6; break; }
    }
    if (start < 0) return null;
    const view = new DataView(bytes.buffer, start), little = bytes[start] === 0x49;
    const u16 = at => view.getUint16(at, little), u32 = at => view.getUint32(at, little);
    const tags = ifd => {
      const found = {};
      for (let n = u16(ifd), i = 0; i < n; i++) {
        const entry = ifd + 2 + i * 12, count = u32(entry + 4);
        const at = count > 4 ? u32(entry + 8) : entry + 8;
        found[u16(entry)] = u16(entry + 2) === 2 ? String.fromCharCode(...new Uint8Array(view.buffer, start + at, count)).replace(/\0.*$/s, "") : u32(entry + 8);
      }
      return found;
    };
    const base = tags(u32(4)), detail = base[0x8769] ? tags(base[0x8769]) : {};
    const stamp = detail[0x9003] || detail[0x9004] || base[0x0132];
    const m = /^(\d{4}):(\d\d):(\d\d) (\d\d):(\d\d)/.exec(stamp || "");
    if (!m) return null;
    const offset = /^[+-]\d\d:\d\d$/.test(detail[0x9011] || "") ? detail[0x9011] : null;
    return { day: m[1] + "-" + m[2] + "-" + m[3], time: m[4] + ":" + m[5], offset };
  } catch { return null; }
}
// Place the photo's capture time on the journal's clock. Without a recorded offset, the clock is the journal's own.
function photoWhen(taken) {
  if (!taken) return null;
  let day = taken.day, time = taken.time;
  if (taken.offset) {
    const instant = new Date(taken.day + "T" + taken.time + ":00" + taken.offset);
    if (!Number.isFinite(instant.getTime())) return null;
    const p = dateParts(instant);
    day = p.year + "-" + p.month + "-" + p.day; time = p.hour + ":" + p.minute;
  }
  return day <= today() && day >= "2000-01-01" ? { day, time } : null;
}
async function startPhotoFlow(files) {
  if (files.length > 4) return report(new Error("Choose up to four photos of the same meal."));
  if (files.some(file => file.size > 10 * 1024 ** 2)) return report(new Error("Each photo must be 10 MiB or smaller."));
  const taken = (await Promise.all(files.map(file => photoTakenAt(file).then(photoWhen))))
    .filter(Boolean).sort((a, b) => (a.day + a.time).localeCompare(b.day + b.time))[0];
  const time = taken ? taken.time : defaultTime();
  flow = { files, urls: files.map(file => URL.createObjectURL(file)), portion: 1, note: "", date: taken ? taken.day : dateCursor, time,
    meal_type: guessMealType(time), fromPhotoTime: Boolean(taken), base: null, reply: "", problem: "" };
  analyzePhotos();
}
function endFlow() {
  if (!flow) return;
  flow.controller?.abort(); clearTimeout(flow.slowTimer);
  flow.urls.forEach(url => URL.revokeObjectURL(url));
  flow = null;
}
function shot(analyzing) {
  const more = flow.urls.length - 1;
  return '<div class="shot' + (analyzing ? " analyzing" : "") + '"><img src="' + e(flow.urls[0]) + '" alt="Your meal photo" onerror="this.hidden=true">' +
    (more ? '<span class="shot-count">+' + more + ' photo' + (more > 1 ? "s" : "") + '</span>' : '') +
    (analyzing ? '<span class="scan" aria-hidden="true"></span>' : '') + '</div>';
}
async function analyzePhotos() {
  const f = flow;
  f.problem = "";
  sheetView("New meal", '<div class="stack">' + shot(true) + '<p class="analyzing-text" role="status"><strong>Reading your plate…</strong>' +
    '<small id="slow-note">This usually takes a few seconds.</small></p><button type="button" class="text-btn" data-close>Cancel</button></div>');
  f.slowTimer = setTimeout(() => { const n = $("#slow-note"); if (n) n.textContent = "Still working. Busy plates take a little longer."; }, 8000);
  f.controller = new AbortController();
  const data = new FormData();
  f.files.forEach(file => data.append("photo", file));
  data.append("note", f.note);
  try {
    const result = await api("/api/estimate", "POST", data, {}, f.controller.signal);
    if (flow !== f) return;
    f.reply = result.reply || "";
    const s = result.suggestion;
    if (s) {
      f.base = { name: s.title, kcal: s.calories, protein_g: s.protein_g, carbs_g: s.carbs_g, fat_g: s.fat_g };
      // The time the photo was taken is a better guide to the meal than the food alone.
      if (!f.fromPhotoTime) f.meal_type = s.category.toLowerCase();
      f.portion = 1;
      showResult();
    } else showRecovery(f.reply || "Tell me a little about this meal and I’ll estimate it.", false);
  } catch (error) {
    if (flow !== f || error.name === "AbortError") return;
    showRecovery(error.message, true);
  } finally { clearTimeout(f.slowTimer); }
}
function showRecovery(message, failed) {
  sheetView(failed ? "Couldn’t read that photo" : "One quick question", '<form id="describe-form" class="stack">' + shot(false) +
    '<p class="flow-msg' + (failed ? " problem" : "") + '">' + e(message) + '</p>' +
    '<label>Describe your meal<textarea name="note" maxlength="500" rows="2" placeholder="e.g. chicken caesar salad, large bowl">' + e(flow.note) + '</textarea></label>' +
    '<button class="primary wide">' + (failed && !flow.note ? "Try again" : "Estimate it") + '</button>' +
    '<button type="button" class="secondary wide" data-flow-manual>Enter it myself</button>' +
    '<button type="button" class="text-btn" data-close>Discard</button></form>');
}
const scaled = key => {
  const v = flow.base[key];
  if (v === "" || v == null) return "";
  return key === "kcal" ? Math.round(v * flow.portion) : Math.round(v * flow.portion * 10) / 10;
};
function showResult(manual = false) {
  const f = flow;
  const portions = [[0.5,"½×"],[1,"1×"],[1.5,"1½×"],[2,"2×"]];
  const seg = (attr, items, current, label) => '<div class="seg" role="group" aria-label="' + label + '">' + items.map(([v,t]) =>
    '<button type="button" ' + attr + '="' + v + '" aria-pressed="' + (String(v) === String(current)) + '">' + t + '</button>').join("") + '</div>';
  sheetView(manual ? "New meal" : "Here’s what I see", '<form id="photo-form" class="stack">' + shot(false) +
    (manual ? '' : '<div class="result-head"><h3 id="out-name">' + e(f.base.name) + '</h3><p class="big-kcal"><strong id="out-kcal">' +
      fmt(scaled("kcal")) + '</strong> kcal</p></div><div class="chips">' + macros.map(([key,label,color]) =>
      '<span class="chip" style="--tone:var(--' + color + ')">' + label + ' <b id="out-' + key + '">' + fmt(scaled(key)) + '</b> g</span>').join("") + '</div>' +
      (f.reply ? '<p class="fine ai-reply">' + e(f.reply) + '</p>' : '') +
      '<div class="seg-row"><span class="seg-label">Portion</span>' + seg("data-portion", portions, f.portion, "Portion") + '</div>') +
    '<div class="seg-row"><span class="seg-label">Meal</span>' + seg("data-meal-type", Object.entries(groups), f.meal_type, "Meal") + '</div>' +
    '<details class="adjust"><summary class="when-summary">When: ' + e(whenLabel(f.date, f.time)) + '</summary>' + whenFields(f.date, f.time) + '</details>' +
    (manual ? '' : '<details class="adjust"><summary>Not quite right? Describe it</summary><div class="stack">' +
      '<textarea name="note" maxlength="500" rows="2" aria-label="Describe your meal" placeholder="e.g. large bowl, no dressing, ate half">' + e(f.note) + '</textarea>' +
      '<button type="button" class="secondary" data-reestimate>Update estimate</button></div></details>') +
    '<details class="adjust"' + (manual ? " open" : "") + '><summary>' + (manual ? "Meal details" : "Edit numbers") + '</summary><div class="stack">' +
    field("What did you eat?","name",f.base.name,'required maxlength="200"') + '<div class="form-grid">' +
    field("Calories (kcal)","kcal",scaled("kcal"),numberAttrs("1", true)) +
    macros.map(([key,label]) => field(label + " (g)",key,scaled(key),numberAttrs("0.1"))).join("") + '</div></div></details>' +
    '<button class="primary wide">Log it</button><button type="button" class="text-btn" data-close>Discard</button></form>');
}
function refreshResult(form) {
  for (const key of ["kcal", ...macros.map(([k]) => k)]) {
    form.elements[key].value = scaled(key);
    const out = $("#out-" + key);
    if (out) out.textContent = fmt(scaled(key));
  }
}
sheetBody.addEventListener("input", event => {
  const form = event.target.form;
  const { name, value } = event.target;
  if ((name === "date" || name === "time") && form) {
    const summary = form.querySelector(".when-summary");
    if (summary) summary.textContent = "When: " + whenLabel(form.elements.date.value || dateCursor, form.elements.time.value);
  }
  if (!flow || form?.id !== "photo-form") return;
  if (name === "name") { flow.base.name = value; const out = $("#out-name"); if (out) out.textContent = value; }
  else if (name === "kcal" || name.endsWith("_g")) {
    flow.base[name] = value === "" ? "" : Number(value) / flow.portion;
    const out = $("#out-" + name); if (out) out.textContent = fmt(value === "" ? null : Number(value));
  } else if (name === "date" || name === "time") {
    flow[name] = value;
  } else if (name === "note") flow.note = value;
});
function confirmAction(title, description, label, action) {
  sheetView(title, '<p>' + e(description) + '</p><div class="actions confirm-actions"><button class="secondary" data-close>Cancel</button>' +
    '<button class="primary" data-confirm>' + e(label) + '</button></div>');
  sheetBody.querySelector("[data-confirm]").onclick = () => run(action);
}
function currentMeal(id) {
  const item = currentDay?.meals.find(m => m.id === id);
  if (!item) throw new Error("This meal has changed. Close and reopen it.");
  return item;
}
function route() {
  const hash = location.hash.slice(1);
  if (hash === "settings" || hash === "history") return {tab:hash};
  if (/^day\/\d{4}-\d{2}-\d{2}$/.test(hash)) {
    const date = hash.slice(4);
    if (date <= today() && Number.isFinite(Date.parse(date + "T12:00:00Z"))) return {tab:"today",date};
  }
  return {tab:"today",date:today()};
}
async function render({quiet = false} = {}) {
  const r = route(), id = ++renderId;
  view = r.tab;
  if (!quiet) {
    $("#problem").hidden = true; screen.setAttribute("aria-busy","true");
    if (shownDate !== r.date || screen.dataset.tab !== r.tab) screen.innerHTML = '<p class="muted">Loading…</p>';
  }
  document.querySelectorAll("nav a").forEach(a => {
    if (a.hash === "#" + view) a.setAttribute("aria-current","page");
    else a.removeAttribute("aria-current");
  });
  let html, data;
  try {
    if (view === "today") {
      data = await api("/v1/days/" + encodeURIComponent(r.date));
      if (id !== renderId) return;
      dateCursor = shownDate = r.date;
      currentDay = data;
      html = dayScreen(data);
    } else if (view === "history") {
      const history = await api("/api/history");
      if (id !== renderId) return;
      html = historyScreen(history.days);
    } else {
      const [me, day] = await Promise.all([api("/api/me"),api("/v1/days/" + today())]);
      if (id !== renderId) return;
      profile = me; html = settingsScreen(me, day.targets);
    }
    if (id !== renderId) return;
    if (!quiet || lastMarkup !== html) {
      screen.innerHTML = html;
      // Keep one render signature in memory so background updates preserve keyboard focus.
      screen.dataset.tab = r.tab; lastMarkup = html;
    }
  } catch (error) {
    if (id === renderId && !quiet) {
      screen.innerHTML = '<button data-retry class="secondary">Try again</button>';
      report(error);
    }
  } finally {
    if (id === renderId) screen.setAttribute("aria-busy","false");
  }
}
let lastMarkup = "";
function gotoDay(iso) {
  if (sheet.open) sheet.close();
  const next = iso === today() ? "#today" : "#day/" + iso;
  if (location.hash === next) return render();
  location.hash = next;
}
async function run(fn) {
  if (busy) return;
  busy = true;
  $("#problem").hidden = true; $("#sheet-problem").textContent = "";
  const submit = document.activeElement;
  const canDisable = submit instanceof HTMLButtonElement && !submit.disabled;
  if (canDisable) submit.disabled = true;
  try { await fn(); } catch(error) { report(error); }
  finally { if (canDisable) submit.disabled = false; busy = false; }
}
async function afterChange(message, day) {
  if (sheet.open) sheet.close();
  status(message);
  if (day && day !== dateCursor) await gotoDay(day);
  else await render();
}
async function newKey() {
  const result = await api("/api/key","POST",{});
  await render();
  sheetView("Save your API key", '<div class="stack"><p>This key is shown once. Save it in your password manager and share it with your assistant through a secure channel.</p>' +
    '<label>API key<input id="new-key" class="token secret" readonly autocomplete="off" spellcheck="false"></label>' +
    '<div class="actions"><button class="primary" data-copy>Copy key</button><button class="secondary" data-close>Done</button></div><p class="fine" id="copied" role="status"></p></div>');
  $("#new-key").value = result.key;
}
document.addEventListener("click", event => {
  const b = event.target.closest("button");
  if (!b || b.disabled) return;
  const a = b.dataset;
  if ("camera" in a || "library" in a) { pickPhotos("camera" in a ? "camera" : "library"); return; }
  if ("portion" in a && flow) {
    flow.portion = Number(a.portion); delete b.form.dataset.retryKey;
    b.parentElement.querySelectorAll("button").forEach(x => x.setAttribute("aria-pressed", String(x === b)));
    refreshResult(b.form); return;
  }
  if ("mealType" in a && flow) {
    flow.meal_type = a.mealType; delete b.form.dataset.retryKey;
    b.parentElement.querySelectorAll("button").forEach(x => x.setAttribute("aria-pressed", String(x === b)));
    return;
  }
  if ("reestimate" in a && flow) { flow.note = b.form.elements.note.value.trim(); analyzePhotos(); return; }
  if ("flowManual" in a && flow) {
    flow.note = b.form.elements.note.value.trim();
    flow.base = { name: "", kcal: "", protein_g: "", carbs_g: "", fat_g: "" }; flow.portion = 1; flow.reply = "";
    showResult(true); return;
  }
  if ("confirmMeal" in a) {
    run(async () => {
      await api("/v1/meals/" + encodeURIComponent(a.confirmMeal), "PATCH", { status: "confirmed" });
      await afterChange("Meal confirmed.");
    }); return;
  }
  if ("close" in a) { sheet.close(); return; }
  if ("day" in a) { gotoDay(a.day); return; }
  if ("date" in a) {
    sheetView("Choose a day", '<form id="date-form">' + field("Journal date","date",dateCursor,'type="date" required max="' + today() + '"') +
      '<button class="primary">Open day</button></form>'); return;
  }
  if ("add" in a) { editMeal(null); return; }
  if ("edit" in a) { editMeal(currentMeal(a.edit)); return; }
  if ("photo" in a) { const m = currentMeal(a.photo); sheetView(m.name, gallery(m.photos,m.name)); return; }
  if ("meal" in a) { details(currentMeal(a.meal)); return; }
  if ("attach" in a) {
    sheetView("Add meal photos", '<form id="attach-form" data-id="' + e(a.attach) + '"><label>Choose up to four photos' +
      '<input type="file" name="photo" accept="image/jpeg,image/png,image/webp,image/heic,image/heif,.heic,.heif" multiple required></label>' +
      '<button class="primary">Save photos</button></form>'); return;
  }
  if ("remove" in a) {
    const m = currentMeal(a.remove);
    confirmAction("Delete meal?", m.name + " will be removed from this day and its totals.", "Delete meal", async () => {
      await api("/v1/meals/" + encodeURIComponent(m.id),"DELETE"); await afterChange("Meal deleted.");
    }); return;
  }
  if ("deleteAccount" in a) {
    sheetView("Delete account and data?", '<form id="delete-form"><p>This permanently deletes your journal, photos and assistant access from the active account.</p>' +
      field("Confirm your password","password","","type=\"password\" autocomplete=\"current-password\" required") +
      '<div class="actions"><button type="button" data-close class="secondary">Cancel</button><button class="primary">Delete account and data</button></div></form>'); return;
  }
  if ("key" in a) {
    if (profile.key_active) confirmAction("Rotate API key?", "Your assistant’s current key will stop working immediately.", "Rotate key",newKey);
    else run(newKey);
    return;
  }
  if ("disconnect" in a) {
    confirmAction("Disconnect this AI agent?", "Its browser will lose journal access immediately.", "Disconnect", async () => {
      await api("/api/agents/" + a.disconnect, "DELETE");
      await afterChange("AI agent disconnected.");
    }); return;
  }
  if ("revoke" in a) {
    confirmAction("Revoke API key?", "Your assistant will lose access until you create and connect a new key.", "Revoke key", async () => {
      await api("/api/key","DELETE"); await afterChange("Assistant key revoked.");
    }); return;
  }
  if ("copy" in a) {
    run(async () => {
      const key = $("#new-key");
      try { await navigator.clipboard.writeText(key.value); $("#copied").textContent = "Key copied."; }
      catch { key.select(); $("#copied").textContent = "Select Copy to copy your key."; }
    }); return;
  }
  if ("returnAdmin" in a) {
    run(async () => { await api("/api/admin/return", "POST", {}); location.replace("/admin"); });
    return;
  }
  if ("logout" in a) { run(async () => { await api("/api/logout","POST",{}); location.replace("/login"); }); return; }
  if ("retry" in a) { render(); }
});

function withPhotos(form, meal) {
  const files = [...form.elements.photo.files];
  if (files.length > 4) throw new Error("Choose up to four photos.");
  if (files.some(file => file.size > 10 * 1024 ** 2)) throw new Error("Each photo must be 10 MiB or smaller.");
  if (!files.length) return meal;
  const data = new FormData();
  if (meal) data.append("meal", JSON.stringify(meal));
  files.forEach(file => data.append("photo",file));
  return data;
}
// Keep the same key for a retry after a dropped response. Editing the form starts a new write.
sheetBody.addEventListener("input", event => { if (event.target.form) delete event.target.form.dataset.retryKey; });
function retryHeaders(form) {
  if (!form.dataset.retryKey) form.dataset.retryKey = crypto.randomUUID();
  return {"Idempotency-Key":form.dataset.retryKey};
}
document.addEventListener("submit", event => {
  const form = event.target;
  event.preventDefault();
  run(async () => {
    const data = Object.fromEntries(new FormData(form));
    switch (form.id) {
      case "date-form": await gotoDay(data.date); break;
      case "profile-form":
        await api("/api/profile","PATCH",data); profile = await api("/api/me"); await afterChange("Preferences saved."); break;
      case "targets-form":
        for (const [key] of targets) data[key] = Number(data[key]);
        await api("/v1/targets","PUT",data); await afterChange("Targets saved from " + shortDay(data.effective_from) + "."); break;
      case "describe-form":
        flow.note = data.note.trim(); await analyzePhotos(); break;
      case "photo-form": {
        const meal = { name: data.name.trim(), meal_type: flow.meal_type, date: data.date,
          eaten_at: toInstant(data.date, data.time), kcal: Number(data.kcal), source: "photo",
          status: "confirmed", estimate_confidence: "medium", note: flow.note };
        for (const [key] of macros) meal[key] = Number(data[key] || 0);
        const body = new FormData();
        body.append("meal", JSON.stringify(meal));
        flow.files.forEach(file => body.append("photo", file));
        await api("/v1/meals", "POST", body, retryHeaders(form));
        await afterChange("Logged " + meal.name + ".", meal.date); break;
      }
      case "meal-form": {
        data.eaten_at = toInstant(data.date,data.time);
        delete data.time; delete data.photo;
        for (const key of ["kcal", ...macros.map(([key]) => key)]) data[key] = Number(data[key] || 0);
        const id = form.dataset.id;
        if (!id) Object.assign(data, { source: "manual", status: "confirmed" });
        await api(id ? "/v1/meals/" + encodeURIComponent(id) : "/v1/meals",id ? "PATCH" : "POST",
          id ? data : withPhotos(form,data),retryHeaders(form));
        await afterChange("Meal saved.",data.date); break;
      }
      case "attach-form":
        await api("/v1/meals/" + encodeURIComponent(form.dataset.id) + "/photos","POST",withPhotos(form),retryHeaders(form));
        await afterChange("Photos saved."); break;
      case "delete-form":
        await api("/api/account","DELETE",{password:data.password}); location.replace("/login"); break;
    }
  });
});

window.addEventListener("hashchange", () => {
  if (sheet.open) sheet.close();
  render();
  window.scrollTo(0,0);
});
function refreshVisible() {
  if (profile && view === "today" && !document.hidden && !sheet.open && !busy &&
      (!screen.contains(document.activeElement) || document.activeElement === screen)) render({quiet:true});
}
window.addEventListener("focus",refreshVisible);
document.addEventListener("visibilitychange",refreshVisible);
window.setInterval(refreshVisible,30000);
window.addEventListener("pageshow",event => { if (event.persisted) location.reload(); });
(async () => {
  try {
    profile = await api("/api/me");
    if (profile.admin_mode) $("#admin-settings").style.display = "";
    if (profile.acting_as) {
      $("#acting-user").textContent = "Viewing " + profile.username + "’s journal.";
      $("#acting-banner").hidden = false;
    }
    await render();
  }
  catch(error) {
    screen.setAttribute("aria-busy","false");
    screen.innerHTML = '<a class="btn secondary" href="/">Reload journal</a>';
    report(error);
  }
})();
