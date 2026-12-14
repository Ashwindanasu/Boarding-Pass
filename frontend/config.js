/* TeSePr frontend settings (Cloudflare Pages copy).
 * backend : fixed backend address, if you have your own domain (e.g. "https://api.ashflyer.in"). Leave "" if not.
 * linkUrl : Cloudflare Worker that tells the PC's current address (set by "python cloud_link.py setup").
 * When the PC serves the frontend itself (http://127.0.0.1:8800) this file is replaced by the PC: same address.
 */
window.ASH_CONFIG = { backend: "", linkUrl: "https://ashflyer-link.ashwin2303-sts.workers.dev" };
