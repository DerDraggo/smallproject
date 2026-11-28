#!/usr/bin/env python3
"""
Cloud-Scanner v2 für GitHub Actions + GitHub Pages (0 € / 24/7).
- Exakte MyDealz XML-Preise & Händler
- Entfernt abgelaufene / alte Deals (> max_deal_age_days) automatisch aus docs/deals.json
- Speichert Spec-Tags (Extern/Intern, TB, DDR4/5, CPU/GPU, Händler)
"""

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from tracker import classify_and_score, fetch_feed, load_config, send_notifications

BASE_DIR = Path(__file__).resolve().parent
DOCS_DIR = BASE_DIR / "docs"
DEALS_JSON = DOCS_DIR / "deals.json"
MAX_STORED_DEALS = 250


def load_existing():
    if not DEALS_JSON.exists():
        return {"last_scan": "Noch kein Scan", "total_checked": 0, "feed_errors": [], "deals": []}
    try:
        with open(DEALS_JSON, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"last_scan": "Noch kein Scan", "total_checked": 0, "feed_errors": [], "deals": []}


def apply_env_secrets(cfg: dict) -> dict:
    notif = cfg.setdefault("notifications", {})
    notif["windows_toast"] = False
    if os.environ.get("DISCORD_WEBHOOK_URL"):
        notif["discord_webhook_url"] = os.environ["DISCORD_WEBHOOK_URL"].strip()
    if os.environ.get("NTFY_TOPIC_URL"):
        notif["ntfy_topic_url"] = os.environ["NTFY_TOPIC_URL"].strip()
    if os.environ.get("TELEGRAM_BOT_TOKEN"):
        notif["telegram_bot_token"] = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    if os.environ.get("TELEGRAM_CHAT_ID"):
        notif["telegram_chat_id"] = os.environ["TELEGRAM_CHAT_ID"].strip()
    return cfg


def main():
    cfg = apply_env_secrets(load_config())
    if "--test" in sys.argv:
        sample = classify_and_score(
            "[MindStar] Toshiba MG09 18TB Intern SATA Enterprise HDD",
            "", "HDD", cfg, xml_price="229€", merchant="Mindfactory", pub_ts=int(time.time()),
        )
        print("Cloud-Test v2 OK:", sample)
        return

    existing = load_existing()
    max_age_sec = int(cfg.get("max_deal_age_days", 7)) * 86400
    now_ts = int(time.time())

    # Keep only fresh deals that already have v2 format (pub_ts & specs) — auto-purges old/buggy v1 entries!
    kept_old = [
        d for d in existing.get("deals", [])
        if d.get("pub_ts", 0) > 0 and (now_ts - d["pub_ts"]) <= max_age_sec
    ]
    seen_ids = {d["id"] for d in kept_old}
    new_deals = []
    errors = []
    checked = 0
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    for feed in cfg.get("feeds", []):
        try:
            entries = fetch_feed(feed["url"])
            checked += len(entries)
            for item in entries:
                if item["id"] in seen_ids:
                    continue
                scored = classify_and_score(
                    item["title"], item["summary"], feed.get("default_cat", "ALL"),
                    cfg, xml_price=item["xml_price"], merchant=item["merchant"], pub_ts=item["pub_ts"],
                )
                if not scored:
                    continue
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
                seen_ids.add(deal["id"])
                new_deals.append(deal)

                only_insane = cfg.get("notifications", {}).get("only_notify_insane_or_watched", True)
                if deal["is_insane"] or not only_insane:
                    send_notifications(deal, cfg)
        except Exception as e:
            errors.append(f"{feed['name']}: {e}")

    combined = sorted(new_deals + kept_old, key=lambda d: d.get("pub_ts", 0), reverse=True)[:MAX_STORED_DEALS]
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "last_scan": now_str,
        "total_checked": checked,
        "feed_errors": errors,
        "deals": combined,
    }
    with open(DEALS_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(f"[{now_str}] Cloud-Scan v2 fertig: {checked} geprüft, {len(new_deals)} neu, {len(combined)} aktiv, {len(errors)} Feed-Fehler.")


if __name__ == "__main__":
    main()
