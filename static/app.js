"use strict";

const el = (id) => document.getElementById(id);
const state = {
  username: "",
  register: false,
  meals: [],
  drafts: [],
  conversation: null,
  photo: "",
  busy: false,
};
const today = () => {
  const d = new Date();
  return [
    d.getFullYear(),
    String(d.getMonth() + 1).padStart(2, "0"),
    String(d.getDate()).padStart(2, "0"),
  ].join("-");
};
const formatDate = (iso) =>
  new Intl.DateTimeFormat(undefined, {
    weekday: "long",
    month: "long",
    day: "numeric",
    year: "numeric",
  }).format(new Date(iso + "T12:00:00"));
const node = (tag, text, className) => {
  const item = document.createElement(tag);
  if (text != null) item.textContent = text;
  if (className) item.className = className;
  return item;
};
async function api(path, body) {
  const options =
    body === undefined
      ? {}
      : {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        };
  const response = await fetch("/api/" + path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 401 && state.username) showLogin();
    const error = new Error(
      data.error || "The request failed. Please try again.",
    );
    error.status = response.status;
    throw error;
  }
  return data;
}
async function action(form, errorId, fn) {
  if (state.busy) return;
  state.busy = true;
  el(errorId).textContent = "";
  const controls = [
    ...form.querySelectorAll("button,input,select,textarea"),
  ].filter((x) => !x.disabled);
  controls.forEach((x) => {
    x.disabled = true;
  });
  form.setAttribute("aria-busy", "true");
  try {
    await fn();
  } catch (error) {
    el(errorId).textContent = error.message;
  } finally {
    controls.forEach((x) => {
      x.disabled = false;
    });
    form.removeAttribute("aria-busy");
    state.busy = false;
  }
}
function showLogin() {
  document.querySelectorAll("dialog[open]").forEach((x) => x.close());
  Object.assign(state, {
    username: "",
    meals: [],
    drafts: [],
    conversation: null,
    photo: "",
  });
  state.register = false;
  setAuthMode();
  el("pageError").textContent = "";
  el("auth").hidden = false;
  el("journal").hidden = true;
  el("accountButton").hidden = true;
  el("password").value = "";
  el("mealList").replaceChildren();
  el("draftList").replaceChildren();
  el("messages").replaceChildren();
  el("keyOutput").value = "";
  clearPhoto();
}
async function showJournal(username) {
  state.username = username;
  el("auth").hidden = true;
  el("accountButton").hidden = false;
  el("journal").hidden = false;
  el("password").value = "";
  el("journalDate").value = today();
  try {
    await refresh();
  } catch (error) {
    el("pageError").textContent = error.message;
  }
}
async function refresh() {
  const [a, b] = await Promise.all([api("meals"), api("conversations")]);
  state.meals = a.meals;
  state.drafts = b.conversations.filter((x) => !x.saved);
  renderJournal();
}
function renderJournal() {
  const date = el("journalDate").value || today();
  el("dayLabel").textContent = formatDate(date);
  el("logTitle").textContent = date === today() ? "Today’s meals" : "Meals";
  const meals = state.meals.filter((x) => x.date === date);
  const kcal = meals.reduce((sum, x) => sum + Number(x.calories), 0);
  el("total").textContent = kcal.toLocaleString() + " kcal estimated";
  const rows = meals.map((meal) => {
    const row = node("button", null, "meal-row");
    row.onclick = () =>
      action(el("journal"), "pageError", async () => {
        let chat;
        try {
          chat = await api("conversations/" + encodeURIComponent(meal.id));
        } catch (error) {
          if (error.status !== 404) throw error;
          // Meals logged through the journal API have no chat transcript.
          location.assign("/#day/" + encodeURIComponent(meal.date));
          return;
        }
        openChat(chat, false);
        el("chatTitle").textContent = meal.title;
        el("compose").hidden =
          el("review").hidden =
          el("manualToggle").hidden =
            true;
        if (!chat.messages.length) el("messages").replaceChildren();
        el("messages").prepend(
          node("p", meal.category + " · " + meal.calories + " kcal estimated"),
        );
      });
    const label = node("div");
    label.append(node("small", meal.category), node("strong", meal.title));
    row.append(
      label,
      node("span", Number(meal.calories).toLocaleString() + " kcal"),
    );
    return row;
  });
  el("mealList").replaceChildren(
    ...(rows.length
      ? rows
      : [node("p", "No meals logged for this day.", "empty")]),
  );
  const drafts = state.drafts.filter((x) => x.date === date);
  el("draftPanel").hidden = !drafts.length;
  el("draftList").replaceChildren(
    ...drafts.map((d, i) => {
      const btn = node("button", null, "draft-row");
      btn.append(
        node("span", d.suggestion?.title || d.title || "Meal chat " + (i + 1)),
        node("span", "Resume"),
      );
      btn.onclick = () =>
        action(el("journal"), "pageError", async () =>
          openChat(
            await api("conversations/" + encodeURIComponent(d.id)),
            false,
          ),
        );
      return btn;
    }),
  );
}
function setAuthMode() {
  el("authSubmit").textContent = state.register ? "Create account" : "Sign in";
  el("authSwitch").textContent = state.register
    ? "Sign in to an existing account"
    : "Create an account";
  el("password").autocomplete = state.register
    ? "new-password"
    : "current-password";
  el("password").minLength = state.register ? 8 : 1;
  el("password").placeholder = state.register ? "At least 8 characters" : "";
  el("authError").textContent = "";
}
el("authSwitch").onclick = () => {
  state.register = !state.register;
  setAuthMode();
};
el("authForm").onsubmit = (e) => {
  e.preventDefault();
  action(el("auth"), "authError", async () => {
    const username = el("username").value.trim();
    await api(state.register ? "register" : "login", {
      username,
      password: el("password").value,
    });
    await showJournal(username);
  });
};
el("journalDate").onchange = () => {
  if (!el("journalDate").value) el("journalDate").value = today();
  renderJournal();
};
function clearPhoto() {
  state.photo = "";
  el("photoInput").value = "";
  el("previewImage").removeAttribute("src");
  el("photoPreview").hidden = true;
}
function openChat(conversation, manual) {
  state.conversation = conversation || {
    date: el("journalDate").value,
    messages: [],
  };
  clearPhoto();
  el("chatText").value = "";
  el("chatError").textContent = "";
  el("review").reset();
  el("review").hidden = !manual;
  renderChat();
  if (manual) showManual();
  el("chatDialog").showModal();
}
function renderChat() {
  const c = state.conversation;
  el("chatDate").textContent = formatDate(c.date);
  el("chatTitle").textContent = "Meal chat";
  el("compose").hidden = false;
  el("messages").replaceChildren(
    ...c.messages.map((m) => {
      const b = node(
        "p",
        null,
        "bubble " + (m.role === "user" ? "user" : "assistant"),
      );
      if (
        typeof m.image === "string" &&
        /^data:image\/(jpeg|png|webp);base64,/.test(m.image)
      ) {
        const img = node("img");
        img.src = m.image;
        img.alt = "Meal photo";
        img.className = "chat-photo";
        b.append(img);
      }
      b.append(document.createTextNode(m.content || ""));
      return b;
    }),
  );
  if (!c.messages.length)
    el("messages").append(
      node("p", "What did you have? Add a meal photo, a description, or both."),
    );
  el("manualToggle").hidden = !!c.suggestion || !el("review").hidden;
  if (c.suggestion) {
    el("review").hidden = false;
    el("mealTitle").value = c.suggestion.title;
    el("category").value = c.suggestion.category;
    el("calories").value = c.suggestion.calories;
    for (const k of ["protein_g","carbs_g","fat_g"]) el(k).value = c.suggestion[k] ?? "";
  }
}
function showManual() {
  el("review").hidden = false;
  el("manualToggle").hidden = true;
  if (
    !state.conversation.messages.length &&
    !el("chatText").value &&
    !state.photo
  ) {
    el("compose").hidden = true;
    el("messages").replaceChildren();
    el("chatTitle").textContent = "Add a meal";
  }
  el("mealTitle").focus();
}
async function ensureDraft() {
  if (!state.conversation.id) {
    state.conversation = await api("conversations", {
      date: state.conversation.date,
    });
    state.drafts.unshift(state.conversation);
    renderJournal();
  }
  return "conversations/" + encodeURIComponent(state.conversation.id);
}
el("newChat").onclick = () => openChat(null, false);
el("newManual").onclick = () => openChat(null, true);
el("manualToggle").onclick = showManual;
el("removePhoto").onclick = clearPhoto;
el("photoInput").onchange = () => {
  const file = el("photoInput").files[0];
  if (!file) return;
  action(el("chatDialog"), "chatError", async () => {
    clearPhoto();
    const url = URL.createObjectURL(file);
    try {
      const image = new Image();
      image.src = url;
      try {
        await image.decode();
      } catch {
        throw new Error(
          "This photo could not be opened. Choose a JPEG, PNG, or WebP photo.",
        );
      }
      const ratio = Math.min(
        1,
        1600 / Math.max(image.naturalWidth, image.naturalHeight),
      );
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(image.naturalWidth * ratio));
      canvas.height = Math.max(1, Math.round(image.naturalHeight * ratio));
      const context = canvas.getContext("2d");
      context.fillStyle = "#fff";
      context.fillRect(0, 0, canvas.width, canvas.height);
      context.drawImage(image, 0, 0, canvas.width, canvas.height);
      state.photo = canvas.toDataURL("image/jpeg", 0.82);
      el("previewImage").src = state.photo;
      el("photoPreview").hidden = false;
    } finally {
      URL.revokeObjectURL(url);
    }
  });
};
el("compose").onsubmit = (e) => {
  e.preventDefault();
  action(el("chatDialog"), "chatError", async () => {
    const text = el("chatText").value.trim();
    if (!text && !state.photo)
      throw new Error("Add a photo or describe your meal first.");
    const path = await ensureDraft();
    const payload = { text };
    if (state.photo) payload.image = state.photo;
    el("sendMessage").textContent = "Thinking…";
    try {
      state.conversation = await api(path + "/messages", payload);
    } finally {
      el("sendMessage").textContent = "Send";
    }
    clearPhoto();
    el("chatText").value = "";
    el("review").hidden = !state.conversation.suggestion;
    renderChat();
    el("chatText").scrollIntoView({ block: "nearest" });
  });
};
el("review").onsubmit = (e) => {
  e.preventDefault();
  action(el("chatDialog"), "chatError", async () => {
    const path = await ensureDraft();
    const meal = await api(path + "/save", {
      title: el("mealTitle").value.trim(),
      category: el("category").value,
      calories: Number(el("calories").value),
      ...Object.fromEntries(["protein_g","carbs_g","fat_g"].map(k => [k,Number(el(k).value)])),
    });
    state.drafts = state.drafts.filter((x) => x.id !== state.conversation.id);
    state.meals.unshift(meal);
    renderJournal();
    el("chatDialog").close();
  });
};
el("accountButton").onclick = () => {
  el("signedIn").textContent = "Signed in as " + state.username + ".";
  el("accountError").textContent = "";
  el("accountDialog").showModal();
};
el("makeKey").onclick = () =>
  action(el("accountDialog"), "accountError", async () => {
    const { key } = await api("key", {});
    el("keyField").hidden = false;
    el("keyOutput").value = key;
    el("keyOutput").select();
  });
el("accountDialog").onclose = () => {
  el("keyField").hidden = true;
  el("keyOutput").value = "";
};
el("logout").onclick = () =>
  action(el("accountDialog"), "accountError", async () => {
    await api("logout", {});
    showLogin();
  });
document.querySelectorAll("[data-close]").forEach((x) => {
  x.onclick = () => x.closest("dialog").close();
});
document.querySelectorAll("dialog").forEach((x) => {
  x.oncancel = (e) => {
    if (state.busy) e.preventDefault();
  };
});
async function init() {
  try {
    const me = await api("me");
    await showJournal(me.username);
  } catch (error) {
    if (!state.username) showLogin();
    if (error.status !== 401) el("pageError").textContent = error.message;
  }
}
init();
