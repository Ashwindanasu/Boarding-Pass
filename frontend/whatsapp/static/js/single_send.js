// WhatsApp Sender -> Send Message: Single Upload (Name + Phone Number + Choose file -> Verify & Send -> Send / Cancel)
(function () {
  const $ = (id) => document.getElementById(id);
  if (!$("su-card")) return;
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const body = () => ({ name: $("su-name").value.trim(), phone: $("su-phone").value.trim(), file: $("su-file").value.trim() });
  const showErr = (id, t) => { $(id).textContent = t || ""; $(id).hidden = !t; };

  $("su-phone").addEventListener("input", (e) => { e.target.value = e.target.value.replace(/\D/g, "").slice(0, 10); });
  ["su-name", "su-phone", "su-file"].forEach((id) => $(id).addEventListener("input", () => showErr("su-err", "")));
  // File upload pannina dhaan Verify & Send on
  const syncBtn = () => { $("su-verify").disabled = !$("su-file").value.trim(); $("su-verify").title = $("su-file").value.trim() ? "" : "Choose the boarding pass file first"; };
  $("su-file").addEventListener("input", syncBtn);

  function open(info) {
    $("su-dl").innerHTML = [["Name", info.name], ["Phone Number", "+" + info.phone.slice(0, 2) + " " + info.phone.slice(2)],
      ["File Name", info.file], ["From", info.product]].filter(([, v]) => v)
      .map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join("");
    showErr("su-merr", "");
    $("su-send").disabled = false; $("su-send").textContent = "Send";
    $("su-modal").classList.add("show");
    $("su-send").focus();
  }
  function close() { $("su-modal").classList.remove("show"); }

  $("su-verify").addEventListener("click", async () => {
    const b = body();
    if (!b.name) return showErr("su-err", "Enter the passenger name."), $("su-name").focus();
    if (!/^\d{10}$/.test(b.phone)) return showErr("su-err", "Enter a valid 10-digit mobile number."), $("su-phone").focus();
    if (!b.file) return showErr("su-err", "Choose the boarding pass file first."), $("pk-single-btn").focus();
    const btn = $("su-verify"); btn.disabled = true; btn.textContent = "Checking…";
    try {
      const r = await fetch("/api/single/verify", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.error || "Could not verify. Please try again.");
      open(j);
    } catch (e) { showErr("su-err", e.message); }
    finally { btn.innerHTML = "Verify &amp; Send"; syncBtn(); }
  });

  $("su-cancel").addEventListener("click", close);
  $("su-modal").addEventListener("click", (e) => { if (e.target === $("su-modal")) close(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && $("su-modal").classList.contains("show") && !$("su-send").disabled) close(); });

  $("su-send").addEventListener("click", async () => {
    const btn = $("su-send"); btn.disabled = true; btn.textContent = "Sending…"; $("su-cancel").disabled = true;
    const ed = document.getElementById("editor-body");
    try {
      const r = await fetch("/api/single/send", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...body(), content: ed ? ed.innerText.trim() : "" }) });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.error || "Not sent. Please try again.");
      close();
      ["su-name", "su-phone", "su-file"].forEach((id) => { $(id).value = ""; });
      const pn = $("pk-single-note"); if (pn) { pn.textContent = ""; pn.className = "sm-picknote"; }
      syncBtn();
      if (window.showAlert) window.showAlert(j.message || "WhatsApp sent.", "success");
      else { const a = $("alert-box"); if (a) a.innerHTML = `<div class="alert alert-success">${esc(j.message || "WhatsApp sent.")}</div>`; }
    } catch (e) {
      showErr("su-merr", e.message);
      btn.disabled = false; btn.textContent = "Send";
    } finally { $("su-cancel").disabled = false; }
  });

  syncBtn();
})();
