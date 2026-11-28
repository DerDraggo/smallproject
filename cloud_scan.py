#!/usr/bin/env python3
"""
Cloud-Scanner für GitHub Actions + GitHub Pages (0 € / 24/7 ohne eigenen PC!).
Liest docs/deals.json, scannt alle Feeds aus config.json, verschickt Push-Alarme
(ntfy.sh / Discord / Telegram via GitHub Secrets oder config.json) und schreibt
docs/deals.json für das Live-Web-Dashboard (docs/index.html) zurück.
"""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from tracker import classify_and_score, fetch_feed, load_config, send_notifications

BASE_DIR = Path(__file__).resolve().parent
DOCS_DIR = BASE_DIR / "docs"
DEALS_JSON = DOCS_DIR / "deals.json"
MAX_STORED_DEALS = 300


def load_existing():
    if not DEALS_JSON.exists():
        return {"last_scan": "Noch kein Scan", "total_checked": 0, "feed_errors": [], "deals": []}
    try:
        with open(DEALS_JSON, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"last_scan": "Noch kein Scan", "total_checked": 0, "feed_errors": [], "deals": []}


def apply_env_secrets(cfg: dict) -> dict:
    """In GitHub Actions kommen Webhook/ntfy/Telegram-Daten sicher aus Environment Secrets."""
    notif = cfg.setdefault("notifications", {})
    notif["windows_toast"] = False  # Auf Linux-Cloud-Runner deaktivieren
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
        sample = classify_and_score("WD Elements 18TB HDD 219€ bei Aldi", "", "HDD", cfg)
        print("Cloud-Test OK:", sample)
        return

    existing = load_existing()
    seen_ids = {d["id"] for d in existing.get("deals", [])}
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
                scored = classify_and_score(item["title"], item["summary"], feed.get("default_cat", "ALL"), cfg)
                if not scored:
                    continue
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
                seen_ids.add(deal["id"])
                new_deals.append(deal)

                only_insane = cfg.get("notifications", {}).get("only_notify_insane_or_watched", True)
                if deal["is_insane"] or not only_insane:
                    send_notifications(deal, cfg)
        except Exception as e:
            errors.append(f"{feed['name']}: {e}")

    combined = (new_deals + existing.get("deals", []))[:MAX_STORED_DEALS]
    # Insane deals first within recent items, or purely newest first (dashboard can filter)
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "last_scan": now_str,
        "total_checked": checked,
        "feed_errors": errors,
        "deals": combined,
    }
    with open(DEALS_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(f"[{now_str}] Cloud-Scan fertig: {checked} geprüft, {len(new_deals)} neu, {len(errors)} Feed-Fehler.")


if __name__ == "__main__":
    main()
