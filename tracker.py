#!/usr/bin/env python3
"""
DE Hardware & Insane Deal Live-Tracker v2 (Zero external dependencies!)
- Exakte Preise & Händler direkt aus MyDealz XML (<pepper:merchant>)
- Filtert abgelaufene & alte Deals (> max_deal_age_days) automatisch raus
- Korrekte Kategorie-Priorität (Fertig-PCs & Mini-PCs VOR GPU/RAM/SSD!)
- Automatische Spec-Tags (Extern/Intern, TB/GB, €/TB, DDR4/DDR5, NVMe/SATA, CPU/GPU, Händler)
"""

import email.utils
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
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
DB_PATH = BASE_DIR / "deals.db"

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) HardwareDealTracker/2.0"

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
            merchant TEXT,
            category TEXT NOT NULL,
            price REAL,
            unit_metric TEXT,
            specs TEXT,
            is_insane INTEGER DEFAULT 0,
            reason TEXT,
            published TEXT,
            pub_ts INTEGER DEFAULT 0,
            seen_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


def parse_eur_string(raw: str):
    """Parse German/EU price string like '1.222€', '1180,93', '82.99 €' safely."""
    if not raw:
        return None
    s = raw.strip().replace("€", "").replace("EUR", "").replace("eur", "").strip()
    # Remove spaces
    s = re.sub(r"\s+", "", s)
    # Pattern 1: 1.234,56 or 1.234
    if re.fullmatch(r"\d{1,2}\.\d{3}(?:,\d{1,2})?", s):
        s = s.replace(".", "").replace(",", ".")
    # Pattern 2: 1234,56
    elif re.fullmatch(r"\d{1,5},\d{1,2}", s):
        s = s.replace(",", ".")
    # Pattern 3: plain integer or dot-decimal 1234.56
    elif re.fullmatch(r"\d{1,5}(?:\.\d{1,2})?", s):
        pass
    else:
        return None
    try:
        val = float(s)
        return val if 5.0 <= val <= 20000.0 else None
    except ValueError:
        return None


def extract_price(title: str, xml_price: str = ""):
    """Prefer exact XML merchant price; fallback ONLY to clean price patterns in title (never rabatt/gutschein)."""
    if xml_price:
        p = parse_eur_string(xml_price)
        if p:
            return p

    # Strip discount/cashback phrases from title so '30€ Rabatt' or '4% CB' isn't picked as price
    cleaned = re.sub(
        r"\d+[.,]?\d*\s*(?:€|eur)\s*(?:rabatt|gutschein|ersparnis|cashback|cb|günstiger|off|sparen)",
        " ",
        title,
        flags=re.IGNORECASE,
    )
    # Match full numbers with word boundary so '1180,93' is NEVER sliced into '180,93'
    patterns = [
        r"(?<!\d)(\d{1,2}\.\d{3}(?:,\d{1,2})?)\s*(?:€|eur\b)",
        r"(?<!\d)(\d{1,5}(?:,\d{1,2})?)\s*(?:€|eur\b)",
        r"(?:€|eur)\s*(\d{1,2}\.\d{3}(?:,\d{1,2})?)(?!\d)",
        r"(?:€|eur)\s*(\d{1,5}(?:,\d{1,2})?)(?!\d)",
    ]
    found = []
    for pat in patterns:
        for m in re.finditer(pat, cleaned, flags=re.IGNORECASE):
            val = parse_eur_string(m.group(1))
            if val:
                found.append(val)
    # Return the first valid price in title (usually the actual deal price, not comparison UVP)
    return found[0] if found else None


def parse_pub_timestamp(pub_str: str) -> int:
    if not pub_str:
        return int(time.time())
    try:
        dt = email.utils.parsedate_to_datetime(pub_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except Exception:
        pass
    # ISO-8601 fallback (Atom/Reddit)
    try:
        dt = datetime.fromisoformat(pub_str.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except Exception:
        return int(time.time())


def extract_capacity_tb(text: str):
    m = re.search(r"(?<!\d)(\d{1,2}(?:[.,]\d)?)\s*tb\b", text.lower())
    if m:
        try:
            return float(m.group(1).replace(",", "."))
        except ValueError:
            return None
    return None


def extract_capacity_gb(text: str):
    m = re.search(r"(?<!\d)(16|24|32|48|64|96|128|256)\s*gb\b", text.lower())
    if m:
        return int(m.group(1))
    return None


def extract_specs(category: str, title: str, summary: str, merchant: str) -> list:
    """Build concise, useful spec badges for the dashboard card."""
    text = f"{title} {summary}".lower()
    specs = []
    if merchant:
        specs.append(f"🏪 {merchant}")

    if category == "HDD":
        tb = extract_capacity_tb(title) or extract_capacity_tb(summary)
        if tb:
            specs.append(f"💾 {tb:g} TB")
        if any(k in text for k in ["extern", "external", "usb", "elements", "my book", "expansion", "portable"]):
            specs.append("📦 Extern")
        elif any(k in text for k in ["intern", "sata", "exos", "ironwolf", "wd red", "toshiba mg", "barracuda", "3,5", "3.5"]):
            specs.append("🔧 Intern")
        if any(k in text for k in ["exos", "enterprise", "toshiba mg", "ultrastar", "nas", "ironwolf", "wd red", "cmr"]):
            specs.append("🏭 NAS/Enterprise")
        if any(k in text for k in ["recertified", "refurbished", "generalüberholt"]):
            specs.append("♻️ Refurbished")

    elif category == "SSD":
        tb = extract_capacity_tb(title) or extract_capacity_tb(summary)
        if tb:
            specs.append(f"💾 {tb:g} TB")
        if any(k in text for k in ["extern", "external", "portable", "usb-c", "x10 pro", "t7", "t9"]):
            specs.append("📦 Extern USB")
        elif any(k in text for k in ["nvme", "m.2", "pcie"]):
            specs.append("🔌 Intern M.2 NVMe")
        elif "sata" in text:
            specs.append("🔌 Intern SATA")
        if "pcie 5" in text or "gen5" in text or "gen 5" in text:
            specs.append("⚡ PCIe 5.0")
        elif "pcie 4" in text or "gen4" in text or "gen 4" in text:
            specs.append("⚡ PCIe 4.0")

    elif category == "RAM":
        gb = extract_capacity_gb(title)
        if gb:
            specs.append(f"🧠 {gb} GB")
        if "ddr5" in text:
            specs.append("⚡ DDR5")
        elif "ddr4" in text:
            specs.append("⚡ DDR4")
        mhz = re.search(r"\b(3200|3600|4800|5200|5600|6000|6400|7200)\s*(?:mhz|mt/s)?\b", text)
        if mhz:
            specs.append(f"⏱️ {mhz.group(1)} MHz")
        cl = re.search(r"\b(cl\s*\d{2})\b", text)
        if cl:
            specs.append(cl.group(1).upper().replace(" ", ""))

    elif category == "GPU":
        vram = re.search(r"\b(8|10|12|16|20|24|32)\s*gb\b", text)
        if vram:
            specs.append(f"🎮 {vram.group(1)} GB VRAM")
        if "rtx" in text or "nvidia" in text:
            specs.append("🟢 NVIDIA CUDA")
        elif "rx " in text or "radeon" in text:
            specs.append("🔴 AMD Radeon")

    elif category == "PREBUILT":
        cpu = re.search(r"\b(9800x3d|7800x3d|9950x3d|7700|7500f|i9-\d+|i7-\d+|i5-\d+|ultra [579] \d+\w*)\b", text)
        if cpu:
            specs.append(f"🧠 {cpu.group(1).upper()}")
        gpu = re.search(r"\b(rtx\s*5090|rtx\s*5080|rtx\s*5070\s*ti|rtx\s*5070|rtx\s*5060\s*ti|rtx\s*4090|rx\s*9070\s*xt|rx\s*9070)\b", text)
        if gpu:
            specs.append(f"🎮 {gpu.group(1).upper()}")
        ram = re.search(r"\b(16|32|64)\s*gb\s*(?:ddr[45]|ram)\b", text)
        if ram:
            specs.append(f"⚡ {ram.group(1)} GB RAM")
        ssd = extract_capacity_tb(title)
        if ssd:
            specs.append(f"💾 {ssd:g} TB SSD")

    elif category == "MINI-PC":
        chip = re.search(r"\b(n100|n150|n95|raspberry pi [45]|orange pi 5|i5-\d+t|ryzen [579] \w+)\b", text)
        if chip:
            specs.append(f"🧠 {chip.group(1).upper()}")
        ram = re.search(r"\b(4|8|16|32)\s*gb\b", text)
        if ram:
            specs.append(f"⚡ {ram.group(1)} GB RAM")

    return specs


def classify_and_score(title: str, summary: str, default_cat: str, cfg: dict, xml_price: str = "", merchant: str = "", pub_ts: int = 0):
    text = f"{title} {summary}".lower()

    # 1. Filter expired / too old deals
    if any(exp in text for exp in ["[abgelaufen]", "abgelaufen", "deal abgelaufen", "ausverkauft", "nicht mehr verfügbar"]):
        return None
    max_age_days = int(cfg.get("max_deal_age_days", 7))
    if pub_ts and (time.time() - pub_ts) > max_age_days * 86400:
        return None

    # 2. Extract exact price (XML merchant price preferred!)
    price = extract_price(title, xml_price)
    tb = extract_capacity_tb(title) or extract_capacity_tb(summary)
    gb = extract_capacity_gb(title)
    rules = cfg["rules"]

    # 3. Classify in CORRECT priority order: PREBUILT & MINI-PC FIRST!
    matched_cat = None
    if default_cat in ("PREBUILT", "MINI-PC"):
        matched_cat = default_cat
    else:
        for cat in ["PREBUILT", "MINI-PC", "GPU", "RAM", "HDD", "SSD"]:
            kws = rules.get(cat, {}).get("keywords", [])
            if any(kw in text for kw in kws):
                matched_cat = cat
                break

    if not matched_cat and default_cat != "ALL":
        matched_cat = default_cat
    if not matched_cat:
        return None

    # Ignore accessories / cables / enclosures that sneak into storage/GPU feeds
    if matched_cat in ("HDD", "SSD") and any(k in title.lower() for k in ["gehäuse", "adapter", "kabel", "docking", "rahmen", "tasche"]):
        return None
    if matched_cat == "GPU" and any(k in title.lower() for k in ["halterung", "support", "riser", "wasserblock", "waterblock", "lüfter"]):
        return None

    # 4. Plausibility guard against bad coupon/accessory prices
    cat_rule = rules.get(matched_cat, {})
    is_preisfehler = "preisfehler" in text
    min_plausible = cat_rule.get("min_plausible_price", 0)
    if price and min_plausible and price < min_plausible and not is_preisfehler:
        return None

    is_insane = False
    reasons = []
    unit_metric = ""

    for ikw in cfg.get("insane_keywords", []):
        if ikw in text:
            reasons.append(f"Keyword: {ikw}")
            if ikw in ("preisfehler", "mindstar", "tiefstpreis", "abverkauf"):
                is_insane = True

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

    elif matched_cat == "HDD":
        min_tb = rules["HDD"].get("min_tb", 6)
        if tb and tb < min_tb:
            return None
        if price and tb:
            eur_per_tb = price / tb
            if eur_per_tb < rules["HDD"].get("min_plausible_eur_per_tb", 6.0) and not is_preisfehler:
                return None  # Reject bogus 30€ voucher / cable matches
            unit_metric = f"{eur_per_tb:.2f} €/TB ({tb:g} TB)"
            if eur_per_tb <= rules["HDD"].get("insane_max_eur_per_tb", 15.0):
                is_insane = True
                reasons.append(f"HDD <= {rules['HDD']['insane_max_eur_per_tb']} €/TB")

    elif matched_cat == "SSD":
        min_tb = rules["SSD"].get("min_tb", 2)
        if tb and tb < min_tb:
            return None
        if price and tb:
            eur_per_tb = price / tb
            if eur_per_tb < rules["SSD"].get("min_plausible_eur_per_tb", 20.0) and not is_preisfehler:
                return None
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

    specs = extract_specs(matched_cat, title, summary, merchant)

    return {
        "category": matched_cat,
        "price": price,
        "merchant": merchant,
        "unit_metric": unit_metric,
        "specs": specs,
        "is_insane": 1 if is_insane else 0,
        "reason": " | ".join(reasons) if reasons else "Aktueller Treffer",
    }


def fetch_feed(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=15) as resp:
        raw = resp.read()
    root = ET.fromstring(raw)
    items = []
    # RSS 2.0 (incl. MyDealz pepper:merchant!)
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        desc = (item.findtext("description") or "").strip()
        pub = (item.findtext("pubDate") or "").strip()
        guid = (item.findtext("guid") or link or title).strip()

        xml_price = ""
        merchant = ""
        for child in item:
            if child.tag.endswith("merchant"):
                xml_price = child.attrib.get("price", "") or xml_price
                merchant = child.attrib.get("name", "") or merchant

        # Extract [Merchant] prefix from MyDealz title if merchant tag missing
        if not merchant:
            m = re.match(r"^\[([^\]]{2,25})\]", title)
            if m:
                merchant = m.group(1)

        desc_clean = re.sub(r"<[^>]+>", " ", html.unescape(desc))
        items.append({
            "id": guid,
            "title": html.unescape(title),
            "link": link,
            "summary": desc_clean[:600],
            "published": pub,
            "pub_ts": parse_pub_timestamp(pub),
            "xml_price": xml_price,
            "merchant": merchant,
        })

    # Atom (Reddit)
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    for entry in root.findall(".//atom:entry", ns):
        title = (entry.findtext("atom:title", default="", namespaces=ns) or "").strip()
        link_el = entry.find("atom:link", ns)
        link = link_el.attrib.get("href", "") if link_el is not None else ""
        desc = (entry.findtext("atom:content", default="", namespaces=ns) or "").strip()
        pub = (entry.findtext("atom:updated", default="", namespaces=ns) or "").strip()
        guid = (entry.findtext("atom:id", default=link or title, namespaces=ns) or "").strip()
        desc_clean = re.sub(r"<[^>]+>", " ", html.unescape(desc))
        items.append({
            "id": guid,
            "title": html.unescape(title),
            "link": link,
            "summary": desc_clean[:600],
            "published": pub,
            "pub_ts": parse_pub_timestamp(pub),
            "xml_price": "",
            "merchant": "",
        })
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
    specs_str = " · ".join(deal.get("specs", []))
    short_title = f"{prefix} – {deal['category']} {price_str}"
    body = f"{deal['title']}{metric_str}\n{specs_str}"

    if notif.get("windows_toast", True):
        send_windows_toast(short_title, body)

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
                    {"name": "Specs", "value": specs_str or "-", "inline": False},
                    {"name": "Grund", "value": deal["reason"], "inline": False},
                ],
            }]
        }).encode("utf-8")
        try:
            req = urllib.request.Request(webhook, data=payload, headers={"Content-Type": "application/json", "User-Agent": USER_AGENT})
            urllib.request.urlopen(req, timeout=10)
        except Exception:
            pass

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

    tg_token = notif.get("telegram_bot_token", "").strip()
    tg_chat = notif.get("telegram_chat_id", "").strip()
    if tg_token and tg_chat:
        msg = f"<b>{html.escape(short_title)}</b>\n{html.escape(deal['title'])}\n{html.escape(specs_str)}\n{deal['link']}"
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
                scored = classify_and_score(
                    item["title"], item["summary"], feed.get("default_cat", "ALL"),
                    cfg, xml_price=item["xml_price"], merchant=item["merchant"], pub_ts=item["pub_ts"],
                )
                if not scored:
                    continue
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                deal = {
                    "id": item["id"],
                    "title": item["title"],
                    "link": item["link"],
                    "source": feed["name"],
                    "merchant": scored["merchant"],
                    "category": scored["category"],
                    "price": scored["price"],
                    "unit_metric": scored["unit_metric"],
                    "specs": scored["specs"],
                    "is_insane": scored["is_insane"],
                    "reason": scored["reason"],
                    "published": item["published"],
                    "pub_ts": item["pub_ts"],
                    "seen_at": now_str,
                }
                cur.execute(
                    "INSERT OR IGNORE INTO deals VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        deal["id"], deal["title"], deal["link"], deal["source"], deal["merchant"],
                        deal["category"], deal["price"], deal["unit_metric"], json.dumps(deal["specs"], ensure_ascii=False),
                        deal["is_insane"], deal["reason"], deal["published"], deal["pub_ts"], deal["seen_at"],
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
    print(f"[{state['last_scan']}] Scan fertig: {checked} geprüft, {new_count} neu ({len(errors)} Feed-Fehler).")
    return new_count


def background_loop():
    scan_once(notify_new=True)
    while True:
        cfg = load_config()
        interval = max(60, int(cfg.get("poll_interval_seconds", 180)))
        time.sleep(interval)
        scan_once(notify_new=True)


def main():
    cfg = load_config()
    if "--test" in sys.argv:
        now_ts = int(time.time())
        old_ts = now_ts - 28 * 86400
        tests = [
            ("Old RTX 5070 Ti (31 Oct, should be filtered!)", "[Amazon] PNY GeForce RTX 5070 Ti OC 16GB [1180,93 mit 4% Dealwise CB möglich]", "", "GPU", "1.222€", "Amazon", old_ts),
            ("Fresh RTX 5070 Ti (exact XML price 1.222€ -> NOT insane!)", "[Amazon] PNY GeForce RTX 5070 Ti OC 16GB [1180,93 mit 4% Dealwise CB möglich]", "", "GPU", "1.222€", "Amazon", now_ts),
            ("Bogus 30€ 8TB HDD (rejected by plausibility!)", "[Prime] Seagate 8TB Expansion Desktop-Festplatte", "30€ Rabatt mit Gutschein", "HDD", "30€", "Amazon", now_ts),
            ("Real 18TB Extern HDD 229€ (INSANE + Specs!)", "[MindStar] WD Elements 18TB Externe Festplatte USB 3.0", "", "HDD", "229€", "Mindfactory", now_ts),
            ("Fertig-PC with RTX 5070 Ti (must be PREBUILT, not GPU!)", "[Dubaro] Gaming PC Ryzen 7 7800X3D + RTX 5070 Ti 16GB + 32GB DDR5 + 2TB SSD", "", "PREBUILT", "2.149€", "Dubaro", now_ts),
        ]
        for label, t, s, c, xp, m, ts in tests:
            print(f"- {label}\n  => {classify_and_score(t, s, c, cfg, xml_price=xp, merchant=m, pub_ts=ts)}")
        return

    init_db()
    port = int(cfg.get("dashboard_port", 8765))
    t = threading.Thread(target=background_loop, daemon=True)
    t.start()
    print(f"🔥 Live Deal-Tracker läuft auf http://localhost:{port}")

    # Local server serves docs/index.html + live SQLite API
    class LocalHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path in ("/", "/index.html"):
                html_path = BASE_DIR / "docs" / "index.html"
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(html_path.read_bytes())
            elif parsed.path == "/deals.json":
                conn = sqlite3.connect(DB_PATH)
                conn.row_factory = sqlite3.Row
                rows = conn.execute("SELECT * FROM deals ORDER BY pub_ts DESC LIMIT 250").fetchall()
                conn.close()
                deals = []
                for r in rows:
                    d = dict(r)
                    try:
                        d["specs"] = json.loads(d.get("specs") or "[]")
                    except Exception:
                        d["specs"] = []
                    deals.append(d)
                out = {
                    "last_scan": state["last_scan"],
                    "total_checked": state["total_checked"],
                    "feed_errors": state["feed_errors"],
                    "deals": deals,
                }
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.end_headers()
                self.wfile.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))
            else:
                self.send_response(404)
                self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", port), LocalHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nBeendet.")


if __name__ == "__main__":
    main()
