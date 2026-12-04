"use strict";
const [ticket, secret] = location.hash.slice(1).split(".");
history.replaceState(null, "", location.pathname);
const openButton = document.querySelector("#open");
const statusBox = document.querySelector("#status");
const details = document.querySelector("#details");
function bytes(value) {
  return Uint8Array.from(atob(value.replace(/-/g, "+").replace(/_/g, "/")), c => c.charCodeAt(0));
}
openButton.onclick = async () => {
  openButton.disabled = true;
  try {
    if (!/^[a-f0-9]{64}$/.test(ticket) || !secret) throw new Error();
    const key = await crypto.subtle.importKey("raw", bytes(secret), "AES-GCM", false, ["decrypt"]);
    const response = await fetch("/api/claim-connection", {method:"POST", headers:{"Content-Type":"application/json"},body:JSON.stringify({ticket})});
    if (!response.ok) throw new Error();
    const envelope = await response.json();
    const data = await crypto.subtle.decrypt({name:"AES-GCM",iv:bytes(envelope.iv)},key,bytes(envelope.data));
    details.value = new TextDecoder().decode(data);
    details.hidden = false;
    statusBox.textContent = "Save these details before closing this page.";
  } catch {
    statusBox.textContent = "This link is incomplete, expired or already opened. Ask the person who runs this journal for a fresh setup link.";
  }
};
window.addEventListener("pagehide", () => { details.value = ""; details.hidden = true; });
