# 🔥 DE Hardware & Insane Deal Live-Tracker

Überwacht alle 3 Minuten automatisch deutsche Deal- & Preisfehler-Quellen (**MyDealz** inkl. Aldi/Lidl/Medion/MindStar/Amazon/Alternate/eBay/Preisfehler, **DealDoktor**, **Schnäppchenfuchs**, **Mein-Deal**, **China-Gadgets** & **Reddit r/buildapcsalesDE**) – komplett ohne externe Python-Pakete und ohne API-Kosten!

## Schnellstart
1. Doppelklick auf **`START_TRACKER.bat`**.
2. Dein Browser öffnet das Live-Dashboard auf **`http://localhost:8765`**.
3. Bei einem **Insane Deal** (z. B. Preisfehler, HDD ≤ 15 €/TB, SSD ≤ 60 €/TB, RTX 5070 Ti ≤ 980 €, Mini-PC ≤ 190 €, Aldi/Lidl-Kracher) bekommst du sofort eine **Windows-11-Benachrichtigung** rechts unten.

## Handy-Push in 10 Sekunden einrichten (kostenlos, ohne Account!)
1. Lade dir die kostenlose App **ntfy** (iOS / Android) herunter und abonniere einen eigenen geheimen Kanalnamen (z. B. `mein-geheimer-deal-kanal-9842`).
2. Trage in `config.json` bei `"ntfy_topic_url"` ein: `"https://ntfy.sh/mein-geheimer-deal-kanal-9842"`.
3. Alternativ kannst du auch einfach eine **Discord Webhook URL** oder einen **Telegram Bot** in `config.json` eintragen.

## Schwellenwerte anpassen
Öffne `config.json` und passe Preise, €/TB-Grenzen, Keywords oder Feeds jederzeit an (werden automatisch beim nächsten Scan geladen).
