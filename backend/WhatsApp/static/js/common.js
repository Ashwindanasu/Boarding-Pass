// Shared display helpers (loaded on every page from base.html)

// "919876543211" / "9876543211" / "+91-98765 43211"  ->  "+91 9876543211"
// Display only - the stored/sent number is not changed.
function formatPhone(value) {
  const digits = String(value ?? "").replace(/\D/g, "");
  if (!digits) return "";
  if (digits.length === 10) return "+91 " + digits;
  if (digits.length === 12 && digits.startsWith("91")) return "+91 " + digits.slice(2);
  if (digits.length === 11 && digits.startsWith("0")) return "+91 " + digits.slice(1);
  return "+" + digits; // other countries: just add "+"
}
