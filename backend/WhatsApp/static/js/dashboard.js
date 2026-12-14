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
    tbody.innerHTML = "";
    data.recent.forEach(r => {
      const badgeClass = r.Status === "Success" ? "badge-success" : "badge-failed";
      tbody.innerHTML += `<tr>
        <td>${r.FirstName || ""}</td>
        <td>${r.LastName || ""}</td>
        <td style="white-space:nowrap;">${formatPhone(r.PhoneNumber)}</td>
        <td>${r.PdfFileName || ""}</td>
        <td>${r.ProductName || ""}</td>
        <td><span class="badge ${badgeClass}">${r.Status || ""}</span></td>
        <td>${r.SentDate || ""}</td>
      </tr>`;
    });
  } catch (e) {
    document.getElementById("recent-body").innerHTML =
      '<tr class="empty-row"><td colspan="7">Could not load dashboard stats.</td></tr>';
  }
}

loadStats();
