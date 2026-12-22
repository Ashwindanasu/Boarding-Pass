// WhatsApp Sender -> Send Message: Single Upload (Name + Phone Number + Choose file -> Verify & Send -> Send / Cancel)
(function () {
  const $ = (id) => document.getElementById(id);
  if (!$("su-card")) return;
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  // rowData = list-la Pending row "Send" (Boarding Pass page-la kudutha Name + Phone); illana Single Upload form
  let rowData = null;
  const body = () => rowData || ({ name: $("su-name").value.trim(), phone: $("su-phone").value.trim(), file: $("su-file").value.trim() });
  const sendLabel = () => (rowData ? "Confirm" : "Send");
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
    $("su-edit").hidden = !rowData;   // Edit: row Send popup-la mattum (Single Upload form-laye maathalaam)
    $("su-send").disabled = false; $("su-send").textContent = sendLabel();
    $("su-modal").classList.add("show");
    $("su-send").focus();
  }
  function close() { $("su-modal").classList.remove("show"); rowData = null; editing = false; }

  // Edit: Name + Phone Number popup-laye maathalaam; Confirm = maathina details-ku anuppum
  let editing = false;
  $("su-edit").addEventListener("click", () => {
    if (!rowData || editing) return;
    editing = true; $("su-edit").hidden = true;
    const rows = $("su-dl").querySelectorAll("div");
    rows[0].querySelector("dd").outerHTML = `<dd class="ed"><input id="su-ename" maxlength="120" value="${esc(rowData.name)}" aria-label="Name"></dd>`;
    rows[1].querySelector("dd").outerHTML = `<dd class="ed ph"><b class="su-cc">+91</b><input id="su-ephone" inputmode="numeric" maxlength="10" value="${esc(rowData.phone)}" aria-label="Phone Number"></dd>`;
    $("su-ephone").addEventListener("input", (e) => { e.target.value = e.target.value.replace(/\D/g, "").slice(0, 10); showErr("su-merr", ""); });
    $("su-ename").addEventListener("input", () => showErr("su-merr", ""));
    $("su-ename").focus(); $("su-ename").select();
  });
  $("su-dl").addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.matches("input")) { e.preventDefault(); $("su-send").click(); } });

  // WhatsApp Sender list -> Pending row "Send": details popup (Cancel / Confirm). Confirm = anuppum, Cancel = onnum illa.
  window.waRowSend = async function (d, btn) {
    const say = (t, k) => (window.showAlert ? window.showAlert(t, k) : alert(t));
    if (btn) { btn.disabled = true; btn.dataset.t = btn.innerHTML; btn.innerHTML = "<span>Checking…</span>"; }
    try {
      const c = await fetch("/api/boardingpass/contact?file=" + encodeURIComponent(d.file), { cache: "no-store" });
      const cj = await c.json().catch(() => ({}));
      if (!c.ok) throw new Error(cj.error || "Could not find the phone number.");
      const b = { name: cj.name || d.name || "Passenger", phone: cj.phone, file: d.file };
      const r = await fetch("/api/single/verify", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.error || "Could not verify. Please try again.");
      rowData = b;
      open(j);
    } catch (e) { say(e.message, "error"); }
    finally { if (btn) { btn.disabled = false; btn.innerHTML = btn.dataset.t; } }
  };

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
    if (rowData && editing) {   // Edit panniyirundhaa: maathina Name / Phone check
      const name = $("su-ename").value.trim().replace(/\s+/g, " "), phone = $("su-ephone").value.trim();
      if (!name) { showErr("su-merr", "Enter the passenger name."); return $("su-ename").focus(); }
      if (!/^\d{10}$/.test(phone)) { showErr("su-merr", "Enter a valid 10-digit mobile number."); return $("su-ephone").focus(); }
      rowData = { ...rowData, name, phone };
    }
    const btn = $("su-send"); btn.disabled = true; btn.textContent = "Sending…"; $("su-cancel").disabled = true; $("su-edit").disabled = true;
    const fromRow = !!rowData;
    const ed = document.getElementById("editor-body");
    try {
      const r = await fetch("/api/single/send", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...body(), content: ed ? ed.innerText.trim() : "" }) });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.error || "Not sent. Please try again.");
      close();
      if (fromRow) { if (window.loadBoardingPassCounts) window.loadBoardingPassCounts(true); }
      else {
        ["su-name", "su-phone", "su-file"].forEach((id) => { $(id).value = ""; });
        const pn = $("pk-single-note"); if (pn) { pn.textContent = ""; pn.className = "sm-picknote"; }
        syncBtn();
      }
      if (window.showAlert) window.showAlert(j.message || "WhatsApp sent.", "success");
      else { const a = $("alert-box"); if (a) a.innerHTML = `<div class="alert alert-success">${esc(j.message || "WhatsApp sent.")}</div>`; }
    } catch (e) {
      showErr("su-merr", e.message);
      btn.disabled = false; btn.textContent = sendLabel();
    } finally { $("su-cancel").disabled = false; $("su-edit").disabled = false; }
  });

  syncBtn();
})();
