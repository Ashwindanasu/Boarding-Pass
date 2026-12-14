async function loadStats() {
  try {
    const res = await fetch("/api/dashboard/stats");
    const data = await res.json();
    document.getElementById("stat-product").textContent = data.default_product || "TRAVRAYSINDIA";
    document.getElementById("stat-sent").textContent = data.total_sent;
    document.getElementById("stat-sent-today").textContent = data.sent_today ?? 0;
    document.getElementById("stat-bp-available").textContent = data.total_boarding_passes_available;
    document.getElementById("stat-bp-total").textContent = data.total_boarding_passes_all;

    const tbody = document.getElementById("recent-body");
    if (!data.recent || !data.recent.length) {
      tbody.innerHTML = '<tr class="empty-row"><td colspan="7">No messages sent yet.</td></tr>';
      return;
    }
    const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
    const cnt = document.getElementById("recent-count");
    if (cnt) { cnt.textContent = data.recent.length; cnt.hidden = false; }
    tbody.innerHTML = data.recent.map(r => {
      const badgeClass = r.Status === "Success" ? "badge-success" : "badge-failed";
      const ini = ((r.FirstName || "").trim()[0] || "") + ((r.LastName || "").trim()[0] || "");
      return `<tr>
        <td><span class="ws-pax"><span class="ws-av">${esc(ini.toUpperCase() || "?")}</span>${esc(r.FirstName || "—")}</span></td>
        <td>${esc(r.LastName || "")}</td>
        <td class="ws-ph">${esc(formatPhone(r.PhoneNumber))}</td>
        <td>${r.PdfFileName ? `<span class="ws-pdf" title="${esc(r.PdfFileName)}"><b>PDF</b><span>${esc(r.PdfFileName)}</span></span>` : ""}</td>
        <td class="ws-prod">${esc(r.ProductName || "")}</td>
        <td><span class="badge ${badgeClass}">${esc(r.Status || "")}</span></td>
        <td class="ws-when">${esc(r.SentDate || "")}</td>
      </tr>`;
    }).join("");
  } catch (e) {
    document.getElementById("recent-body").innerHTML =
      '<tr class="empty-row"><td colspan="7">Could not load dashboard stats.</td></tr>';
  }
}

loadStats();
