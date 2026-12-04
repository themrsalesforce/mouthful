"use strict";
const form = document.querySelector("#login-form");
form.onsubmit = async event => {
  event.preventDefault();
  const alert = document.querySelector("#auth-error");
  const submit = form.querySelector("button");
  submit.disabled = true;
  alert.textContent = "";
  try {
    const response = await fetch(form.action, {
      method: "POST", headers: {"Content-Type":"application/json"},
      body: JSON.stringify(Object.fromEntries(new FormData(form)))
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error?.message || data.error || "Unable to sign in.");
    location.replace(form.dataset.agent ? "/agent/approve/" + form.dataset.agent : "/");
  } catch (error) {
    alert.textContent = error.message;
  } finally {
    submit.disabled = false;
  }
};
