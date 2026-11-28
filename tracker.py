#!/usr/bin/env python3
"""
DE Hardware & Insane Deal Live-Tracker (Zero external dependencies!)
Monitors MyDealz, DealDoktor, Schnäppchenfuchs, Mein-Deal, China-Gadgets, Reddit DE
(covering Aldi, Lidl, MindStar, Amazon, eBay, Alternate, NBB, Galaxus, Preisfehler, etc.).

Features:
- Automatic price, TB/GB, €/TB, and €/GB extraction
- Category matching (GPU, RAM, HDD, SSD, PREBUILT, MINI-PC)
- Native Windows 11 Toast Notifications + optional Discord / ntfy.sh / Telegram alerts
- Local SQLite deduplication (deals.db)
- Live dark-mode Web Dashboard on http://localhost:8765
"""

import html
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
DB_PATH = BASE_DIR / "deals.db"

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) HardwareDealTracker/1.0"

state = {
    "last_scan": "Noch kein Scan",
    "scanning": False,
    "feed_errors": [],
    "total_checked": 0,
}


def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS deals (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            link TEXT NOT NULL,
            source TEXT NOT NULL,
            category TEXT NOT NULL,
            price REAL,
            unit_metric TEXT,
            is_insane INTEGER DEFAULT 0,
            reason TEXT,
            published TEXT,
            seen_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


def extract_price(text: str):
    """Extract lowest plausible EUR price from German deal titles/descriptions."""
    # Matches patterns like "82,99€", "1.349 €", "€ 299", "299,00 EUR", "ab 149€"
    patterns = [
        r"(?:ab\s*)?(\d{1,2}\.\d{3}(?:,\d{1,2})?)\s*(?:€|eur\b)",
        r"(?:ab\s*)?(\d{1,4}(?:,\d{1,2})?)\s*(?:€|eur\b)",
        r"(?:€|eur)\s*(\d{1,2}\.\d{3}(?:,\d{1,2})?)",
        r"(?:€|eur)\s*(\d{1,4}(?:,\d{1,2})?)",
    ]
    prices = []
    lower = text.lower()
    for pat in patterns:
        for m in re.finditer(pat, lower):
            raw = m.group(1).replace(".", "").replace(",", ".")
            try:
                val = float(raw)
                if 5.0 <= val <= 15000.0:
                    prices.append(val)
            except ValueError:
                pass
    return min(prices) if prices else None


def extract_capacity_tb(text: str):
    m = re.search(r"\b(\d{1,2}(?:[.,]\d)?)\s*tb\b", text.lower())
    if m:
        try:
            return float(m.group(1).replace(",", "."))
        except ValueError:
            return None
    return None


def extract_capacity_gb(text: str):
    m = re.search(r"\b(16|32|48|64|96|128|256)\s*gb\b", text.lower())
    if m:
        return int(m.group(1))
    return None


def classify_and_score(title: str, summary: str, default_cat: str, cfg: dict):
    text = f"{title} {summary}".lower()
    price = extract_price(title) or extract_price(summary)
    tb = extract_capacity_tb(title) or extract_capacity_tb(summary)
    gb = extract_capacity_gb(title)
    rules = cfg["rules"]

    matched_cat = None
    # Check specific categories in priority order
    for cat in ["GPU", "RAM", "HDD", "SSD", "MINI-PC", "PREBUILT"]:
        kws = rules.get(cat, {}).get("keywords", [])
        if any(kw in text for kw in kws):
            matched_cat = cat
            break

    if not matched_cat and default_cat != "ALL":
        matched_cat = default_cat

    if not matched_cat:
        return None  # Not relevant to tracked hardware categories

    is_insane = False
    reasons = []
    unit_metric = ""

    # Check global insane keywords (Preisfehler, MindStar, Aldi, etc.)
    for ikw in cfg.get("insane_keywords", []):
        if ikw in text:
            reasons.append(f"Keyword: {ikw}")
            if ikw in ("preisfehler", "mindstar", "tiefstpreis", "abverkauf"):
                is_insane = True

    # Category-specific scoring
    if matched_cat == "GPU" and price:
        for gpu_kw, max_p in rules["GPU"].get("insane_max_price_by_keyword", {}).items():
            if gpu_kw in text and price <= max_p:
                is_insane = True
                reasons.append(f"{gpu_kw.upper()} <= {max_p}€")

    elif matched_cat == "RAM" and price and gb:
        eur_per_gb = price / gb
        unit_metric = f"{eur_per_gb:.2f} €/GB ({gb} GB)"
        if "ddr4" in text and eur_per_gb <= rules["RAM"].get("max_eur_per_gb_ddr4", 3.5):
            is_insane = True
            reasons.append(f"DDR4 <= {rules['RAM']['max_eur_per_gb_ddr4']} €/GB")
        elif "ddr5" in text and eur_per_gb <= rules["RAM"].get("max_eur_per_gb_ddr5", 6.5):
            is_insane = True
            reasons.append(f"DDR5 <= {rules['RAM']['max_eur_per_gb_ddr5']} €/GB")

    elif matched_cat == "HDD" and tb:
        min_tb = rules["HDD"].get("min_tb", 8)
        if tb < min_tb:
            return None  # Ignore tiny HDDs
        if price:
            eur_per_tb = price / tb
            unit_metric = f"{eur_per_tb:.2f} €/TB ({tb:g} TB)"
            if eur_per_tb <= rules["HDD"].get("insane_max_eur_per_tb", 15.0):
                is_insane = True
                reasons.append(f"HDD <= {rules['HDD']['insane_max_eur_per_tb']} €/TB")

    elif matched_cat == "SSD" and tb:
        min_tb = rules["SSD"].get("min_tb", 2)
        if tb < min_tb:
            return None  # Ignore small <2TB SSDs
        if price:
            eur_per_tb = price / tb
            unit_metric = f"{eur_per_tb:.2f} €/TB ({tb:g} TB)"
            if eur_per_tb <= rules["SSD"].get("insane_max_eur_per_tb", 60.0):
                is_insane = True
                reasons.append(f"SSD <= {rules['SSD']['insane_max_eur_per_tb']} €/TB")

    elif matched_cat == "PREBUILT" and price:
        if price <= rules["PREBUILT"].get("insane_max_price", 2200):
            if any(k in text for k in ["5070 ti", "5080", "9070 xt", "7800x3d", "9800x3d", "4090"]):
                is_insane = True
                reasons.append(f"Starker Fertig-PC <= {rules['PREBUILT']['insane_max_price']}€")

    elif matched_cat == "MINI-PC" and price:
        if price <= rules["MINI-PC"].get("insane_max_price", 190):
            is_insane = True
            reasons.append(f"Mini-PC <= {rules['MINI-PC']['insane_max_price']}€")

    return {
        "category": matched_cat,
        "price": price,
        "unit_metric": unit_metric,
        "is_insane": 1 if is_insane else 0,
        "reason": " | ".join(reasons) if reasons else "Treffer in Watchlist",
    }


def fetch_feed(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=15) as resp:
        raw = resp.read()
    root = ET.fromstring(raw)
    items = []
    # RSS 2.0
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        desc = (item.findtext("description") or "").strip()
        pub = (item.findtext("pubDate") or "").strip()
        guid = (item.findtext("guid") or link or title).strip()
        # Strip HTML tags from description
        desc_clean = re.sub(r"<[^>]+>", " ", html.unescape(desc))
        items.append({"id": guid, "title": html.unescape(title), "link": link, "summary": desc_clean[:500], "published": pub})
    # Atom (e.g. Reddit)
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    for entry in root.findall(".//atom:entry", ns):
        title = (entry.findtext("atom:title", default="", namespaces=ns) or "").strip()
        link_el = entry.find("atom:link", ns)
        link = link_el.attrib.get("href", "") if link_el is not None else ""
        desc = (entry.findtext("atom:content", default="", namespaces=ns) or "").strip()
        pub = (entry.findtext("atom:updated", default="", namespaces=ns) or "").strip()
        guid = (entry.findtext("atom:id", default=link or title, namespaces=ns) or "").strip()
        desc_clean = re.sub(r"<[^>]+>", " ", html.unescape(desc))
        items.append({"id": guid, "title": html.unescape(title), "link": link, "summary": desc_clean[:500], "published": pub})
    return items


def send_windows_toast(title: str, body: str):
    if os.name != "nt":
        return
    t_esc = title.replace("'", "''").replace('"', "")[:100]
    b_esc = body.replace("'", "''").replace('"', "")[:200]
    ps_script = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
        "$xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
        "$nodes = $xml.GetElementsByTagName('text');"
        f"$nodes.Item(0).AppendChild($xml.CreateTextNode('{t_esc}')) > $null;"
        f"$nodes.Item(1).AppendChild($xml.CreateTextNode('{b_esc}')) > $null;"
        "$toast = [Windows.UI.Notifications.ToastNotification]::new($xml);"
        "$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Hardware Deal Tracker');"
        "$notifier.Show($toast);"
    )
    try:
        subprocess.Popen(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


def send_notifications(deal: dict, cfg: dict):
    notif = cfg.get("notifications", {})
    prefix = "🔥 INSANE DEAL" if deal["is_insane"] else f"🔔 [{deal['category']}]"
    price_str = f"{deal['price']:.2f} €" if deal["price"] else "Preis prüfen"
    metric_str = f" ({deal['unit_metric']})" if deal["unit_metric"] else ""
    short_title = f"{prefix} – {deal['category']} {price_str}"
    body = f"{deal['title']}{metric_str} [{deal['source']}]"

    if notif.get("windows_toast", True):
        send_windows_toast(short_title, body)

    # Discord Webhook
    webhook = notif.get("discord_webhook_url", "").strip()
    if webhook:
        payload = json.dumps({
            "embeds": [{
                "title": f"{prefix}: {deal['title'][:200]}",
                "url": deal["link"],
                "color": 15158332 if deal["is_insane"] else 3447003,
                "fields": [
                    {"name": "Kategorie", "value": deal["category"], "inline": True},
                    {"name": "Preis", "value": f"{price_str}{metric_str}", "inline": True},
                    {"name": "Quelle", "value": deal["source"], "inline": True},
                    {"name": "Grund", "value": deal["reason"], "inline": False},
                ],
            }]
        }).encode("utf-8")
        try:
            req = urllib.request.Request(webhook, data=payload, headers={"Content-Type": "application/json", "User-Agent": USER_AGENT})
            urllib.request.urlopen(req, timeout=10)
        except Exception:
            pass

    # ntfy.sh (kostenlose Handy-Push-App ohne Account!)
    ntfy_url = notif.get("ntfy_topic_url", "").strip()
    if ntfy_url:
        try:
            req = urllib.request.Request(
                ntfy_url,
                data=f"{body}\n{deal['link']}".encode("utf-8"),
                headers={
                    "Title": short_title.encode("latin-1", "ignore").decode("latin-1"),
                    "Click": deal["link"],
                    "Priority": "high" if deal["is_insane"] else "default",
                },
            )
            urllib.request.urlopen(req, timeout=10)
        except Exception:
            pass

    # Telegram Bot
    tg_token = notif.get("telegram_bot_token", "").strip()
    tg_chat = notif.get("telegram_chat_id", "").strip()
    if tg_token and tg_chat:
        msg = f"<b>{html.escape(short_title)}</b>\n{html.escape(deal['title'])}\n{html.escape(deal['reason'])}\n{deal['link']}"
        data = urllib.parse.urlencode({"chat_id": tg_chat, "text": msg, "parse_mode": "HTML"}).encode("utf-8")
        try:
            urllib.request.urlopen(f"https://api.telegram.org/bot{tg_token}/sendMessage", data=data, timeout=10)
        except Exception:
            pass


def scan_once(notify_new: bool = True):
    if state["scanning"]:
        return 0
    state["scanning"] = True
    cfg = load_config()
    errors = []
    new_count = 0
    checked = 0

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    for feed in cfg.get("feeds", []):
        try:
            entries = fetch_feed(feed["url"])
            checked += len(entries)
            for item in entries:
                cur.execute("SELECT 1 FROM deals WHERE id = ?", (item["id"],))
                if cur.fetchone():
                    continue
                scored = classify_and_score(item["title"], item["summary"], feed.get("default_cat", "ALL"), cfg)
                if not scored:
                    continue
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                deal = {
                    "id": item["id"],
                    "title": item["title"],
                    "link": item["link"],
                    "source": feed["name"],
                    "category": scored["category"],
                    "price": scored["price"],
                    "unit_metric": scored["unit_metric"],
                    "is_insane": scored["is_insane"],
                    "reason": scored["reason"],
                    "published": item["published"],
                    "seen_at": now_str,
                }
                cur.execute(
                    "INSERT OR IGNORE INTO deals VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        deal["id"], deal["title"], deal["link"], deal["source"],
                        deal["category"], deal["price"], deal["unit_metric"],
                        deal["is_insane"], deal["reason"], deal["published"], deal["seen_at"],
                    ),
                )
                new_count += 1
                if notify_new:
                    only_insane = cfg.get("notifications", {}).get("only_notify_insane_or_watched", True)
                    if deal["is_insane"] or not only_insane:
                        send_notifications(deal, cfg)
        except Exception as e:
            errors.append(f"{feed['name']}: {e}")

    conn.commit()
    conn.close()

    state["last_scan"] = datetime.now().strftime("%H:%M:%S")
    state["feed_errors"] = errors
    state["total_checked"] = checked
    state["scanning"] = False
    print(f"[{state['last_scan']}] Scan fertig: {checked} Einträge geprüft, {new_count} neue Treffer ({len(errors)} Feed-Fehler).")
    return new_count


def background_loop():
    # Erster Scan ohne 50 Popups auf einmal zu feuern (nur echte INSANE Deals melden!)
    scan_once(notify_new=True)
    while True:
        cfg = load_config()
        interval = max(60, int(cfg.get("poll_interval_seconds", 180)))
        time.sleep(interval)
        scan_once(notify_new=True)


DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="utf-8">
<title>DE Hardware Live Deal-Tracker</title>
<style>
  body { font-family: system-ui, -apple-system, sans-serif; background: #0f1117; color: #e6edf3; margin: 0; padding: 20px; }
  header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 18px; border-bottom: 1px solid #262c36; padding-bottom: 12px; }
  h1 { margin: 0; font-size: 1.4rem; }
  .status { font-size: 0.9rem; color: #8b949e; }
  .controls { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 16px; }
  button { background: #1c2128; color: #e6edf3; border: 1px solid #30363d; border-radius: 8px; padding: 7px 14px; cursor: pointer; font-weight: 600; }
  button:hover, button.active { background: #238636; border-color: #2ea043; }
  button.insane-btn.active { background: #da3633; border-color: #f85149; }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(360px, 1fr)); gap: 12px; }
  .card { background: #161b22; border: 1px solid #30363d; border-radius: 10px; padding: 14px; display: flex; flex-direction: column; gap: 8px; }
  .card.insane { border-color: #f85149; box-shadow: 0 0 12px rgba(248,81,73,0.22); }
  .top { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
  .badge { font-size: 0.75rem; font-weight: 700; padding: 3px 8px; border-radius: 6px; background: #1f6feb; }
  .badge.insane { background: #da3633; }
  .price { font-size: 1.15rem; font-weight: 800; color: #3fb950; }
  .title { font-size: 0.98rem; font-weight: 600; line-height: 1.35; }
  .title a { color: #e6edf3; text-decoration: none; }
  .title a:hover { color: #58a6ff; text-decoration: underline; }
  .meta { font-size: 0.8rem; color: #8b949e; display: flex; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
  .reason { font-size: 0.8rem; color: #f0b429; }
</style>
</head>
<body>
<header>
  <div>
    <h1>🔥 DE Hardware &amp; Insane Deal Live-Tracker</h1>
    <div class="status" id="status">Lade Status...</div>
  </div>
  <div>
    <button onclick="triggerScan()">🔄 Jetzt scannen</button>
  </div>
</header>
<div class="controls" id="filters">
  <button class="active" onclick="setFilter('ALL', this)">Alle</button>
  <button class="insane-btn" onclick="setFilter('INSANE', this)">🔥 Nur Insane Deals</button>
  <button onclick="setFilter('GPU', this)">Grafikkarten</button>
  <button onclick="setFilter('RAM', this)">RAM</button>
  <button onclick="setFilter('HDD', this)">Große HDDs</button>
  <button onclick="setFilter('SSD', this)">SSDs</button>
  <button onclick="setFilter('PREBUILT', this)">Fertig-PCs</button>
  <button onclick="setFilter('MINI-PC', this)">Mini-PCs / Pi</button>
</div>
<div class="grid" id="deals"></div>
<script>
let currentFilter = 'ALL';
function setFilter(f, btn) {
  currentFilter = f;
  document.querySelectorAll('#filters button').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
  loadDeals();
}
async function triggerScan() {
  document.getElementById('status').innerText = 'Scanne alle Feeds...';
  await fetch('/api/scan', {method: 'POST'});
  await loadDeals();
}
async function loadDeals() {
  const res = await fetch('/api/deals?filter=' + encodeURIComponent(currentFilter));
  const data = await res.json();
  document.getElementById('status').innerText =
    `Letzter Scan: ${data.last_scan} | Geprüfte Einträge: ${data.total_checked} | Angezeigt: ${data.deals.length}` +
    (data.feed_errors.length ? ` | Feed-Hinweise: ${data.feed_errors.length}` : '');
  const container = document.getElementById('deals');
  if (!data.deals.length) {
    container.innerHTML = '<p style="color:#8b949e">Noch keine Treffer in dieser Kategorie. Klicke auf "Jetzt scannen" oder passe config.json an.</p>';
    return;
  }
  container.innerHTML = data.deals.map(d => `
    <div class="card ${d.is_insane ? 'insane' : ''}">
      <div class="top">
        <span class="badge ${d.is_insane ? 'insane' : ''}">${d.is_insane ? '🔥 INSANE · ' : ''}${d.category}</span>
        <span class="price">${d.price ? d.price.toFixed(2) + ' €' : 'Preis im Link'}</span>
      </div>
      <div class="title"><a href="${d.link}" target="_blank" rel="noopener">${d.title}</a></div>
      ${d.unit_metric ? `<div class="reason">📊 ${d.unit_metric}</div>` : ''}
      <div class="reason">⚡ ${d.reason}</div>
      <div class="meta"><span>📡 ${d.source}</span><span>🕒 ${d.seen_at}</span></div>
    </div>
  `).join('');
}
loadDeals();
setInterval(loadDeals, 30000);
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(DASHBOARD_HTML.encode("utf-8"))
        elif parsed.path == "/api/deals":
            qs = urllib.parse.parse_qs(parsed.query)
            flt = qs.get("filter", ["ALL"])[0]
            conn = sqlite3.connect(DB_PATH)
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            if flt == "INSANE":
                rows = cur.execute("SELECT * FROM deals WHERE is_insane = 1 ORDER BY seen_at DESC LIMIT 150").fetchall()
            elif flt != "ALL":
                rows = cur.execute("SELECT * FROM deals WHERE category = ? ORDER BY is_insane DESC, seen_at DESC LIMIT 150", (flt,)).fetchall()
            else:
                rows = cur.execute("SELECT * FROM deals ORDER BY is_insane DESC, seen_at DESC LIMIT 150").fetchall()
            conn.close()
            out = {
                "last_scan": state["last_scan"],
                "total_checked": state["total_checked"],
                "feed_errors": state["feed_errors"],
                "deals": [dict(r) for r in rows],
            }
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps(out).encode("utf-8"))
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if self.path == "/api/scan":
            scan_once(notify_new=True)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok": true}')
        else:
            self.send_response(404)
            self.end_headers()


def main():
    init_db()
    cfg = load_config()
    port = int(cfg.get("dashboard_port", 8765))

    if "--test" in sys.argv:
        # Offline parser self-test
        samples = [
            ("Toshiba MG09 18TB Enterprise HDD für 229€ bei MindStar", "", "HDD"),
            ("RTX 5070 Ti 16GB Preisfehler 899,00€ bei Aldi", "", "GPU"),
            ("Beelink N150 Mini-PC 16GB/512GB 169€", "", "MINI-PC"),
            ("Crucial Pro 64GB DDR4-3200 Kit 189€", "", "RAM"),
        ]
        for t, s, c in samples:
            print(t, "=>", classify_and_score(t, s, c, cfg))
        return

    t = threading.Thread(target=background_loop, daemon=True)
    t.start()
    print(f"🔥 Live Deal-Tracker läuft auf http://localhost:{port}")
    print("Drücke Strg+C zum Beenden.")
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nBeendet.")


if __name__ == "__main__":
    main()
