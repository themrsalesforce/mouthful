"use strict";
const $ = selector => document.querySelector(selector);
const dialog = $("#confirm-dialog");
const form = $("#action-form");
const {password, typed} = form.elements;
let pending;

// Times arrive as UTC "YYYY-MM-DD HH:MM:SS" (or epoch seconds); show them in local time.
const parse = el => el.dataset.epoch ? new Date(el.dataset.epoch * 1000) : new Date(el.dataset.utc.replace(" ", "T") + "Z");
const sameDay = (a, b) => a.toDateString() === b.toDateString();
function relative(date) {
  const minutes = Math.round((Date.now() - date) / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return minutes + " min ago";
  if (minutes < 1440) return Math.round(minutes / 60) + " h ago";
  const days = Math.round(minutes / 1440);
  return days < 30 ? days + (days === 1 ? " day ago" : " days ago") : "on " + date.toLocaleDateString(undefined, {month: "short", day: "numeric", year: "numeric"});
}
function stamp(date) {
  const time = date.toLocaleTimeString(undefined, {hour: "numeric", minute: "2-digit"});
  const yesterday = new Date(Date.now() - 864e5);
  if (sameDay(date, new Date())) return "Today " + time;
  if (sameDay(date, yesterday)) return "Yesterday " + time;
  return date.toLocaleDateString(undefined, {month: "short", day: "numeric"}) + ", " + time;
}
for (const el of document.querySelectorAll("time[data-utc], time[data-epoch]")) {
  const date = parse(el);
  if (isNaN(date)) continue;
  el.dateTime = date.toISOString();
  el.title = date.toLocaleString();
  el.textContent = ({
    relative: relative(date),
    date: date.toLocaleDateString(undefined, {month: "short", day: "numeric", year: "numeric"}),
    time: "at " + date.toLocaleTimeString(undefined, {hour: "numeric", minute: "2-digit"}),
    stamp: stamp(date)
  })[el.dataset.format] || date.toLocaleString();
}

// Member search
const search = $("#member-search");
if (search) search.addEventListener("input", () => {
  const q = search.value.trim().toLowerCase();
  let shown = 0;
  for (const li of document.querySelectorAll(".member")) {
    const hit = li.dataset.name.toLowerCase().includes(q);
    li.hidden = !hit;
    shown += hit;
  }
  $("#no-match").hidden = shown > 0;
});

// Close an open "more" menu when clicking elsewhere
document.addEventListener("click", event => {
  for (const menu of document.querySelectorAll("details.menu[open]"))
    if (!menu.contains(event.target)) menu.open = false;
});

const COPY = {
  impersonate: ["Open {name}’s journal", "You’ll see the journal exactly as {name} does. Use Return to admin at the top of the journal when you’re done.", "Open journal"],
  password: ["Reset password for {name}", "Choose a new password and share it with {name} privately. They’ll be signed out everywhere.", "Set password"],
  suspend: ["Suspend {name}", "{name} will be signed out everywhere and can’t sign in until you reactivate the account. Their journal is kept.", "Suspend"],
  reactivate: ["Reactivate {name}", "{name} will be able to sign in again.", "Reactivate"],
  delete: ["Delete {name}", "This permanently deletes the account and every meal, photo and chat in it. It can’t be undone.", "Delete forever"]
};

document.addEventListener("click", event => {
  const button = event.target.closest("[data-action]");
  if (!button) return;
  const row = button.closest(".member").dataset;
  button.closest("details")?.removeAttribute("open");
  pending = {id: row.id, username: row.name, action: button.dataset.action};
  const [title, detail, verb] = COPY[pending.action].map(text => text.replaceAll("{name}", row.name));
  form.reset();
  $("#action-title").textContent = title;
  $("#detail").textContent = detail;
  $("#confirm").textContent = verb;
  $("#confirm").classList.toggle("destructive", pending.action === "delete" || pending.action === "suspend");
  password.disabled = pending.action !== "password";
  password.required = !password.disabled;
  $("#password-field").hidden = password.disabled;
  typed.disabled = pending.action !== "delete";
  typed.required = !typed.disabled;
  $("#typed-field").hidden = typed.disabled;
  $("#typed-name").textContent = row.name;
  $("#error").textContent = "";
  dialog.showModal();
  (password.disabled ? (typed.disabled ? $("#confirm") : typed) : password).focus();
});
$("#cancel").onclick = $("#cancel-x").onclick = () => dialog.close();

form.onsubmit = async event => {
  event.preventDefault();
  if (!typed.disabled && typed.value.trim() !== pending.username) {
    $("#error").textContent = "Type the username exactly to confirm.";
    return;
  }
  const confirm = $("#confirm");
  confirm.disabled = true;
  try {
    const payload = {username: pending.username};
    if (!password.disabled) payload.password = password.value;
    const response = await fetch("/api/admin/users/" + pending.id + "/" + pending.action, {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload)
    });
    if (!response.ok) throw new Error((await response.json().catch(() => ({}))).error || "That didn’t work. Try again.");
    if (pending.action === "impersonate") return location.replace("/");
    sessionStorage.setItem("admin-notice", ({
      password: "Password updated for ", suspend: "Suspended ", reactivate: "Reactivated ", delete: "Deleted "
    })[pending.action] + pending.username + ".");
    location.assign("/admin");
  } catch (err) {
    $("#error").textContent = err.message;
  } finally {
    confirm.disabled = false;
  }
};

try {
  const notice = sessionStorage.getItem("admin-notice");
  if (notice) {
    sessionStorage.removeItem("admin-notice");
    $("#status").textContent = notice;
    $("#status").hidden = false;
  }
} catch {}

$("#logout").onclick = async () => {
  const result = await fetch("/api/logout", {method: "POST"});
  if (result.ok) location.replace("/login");
  else { $("#status").textContent = "Sign out failed. Try again."; $("#status").hidden = false; }
};
