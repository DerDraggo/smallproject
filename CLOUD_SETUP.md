# ☁️ 100 % kostenloses 24/7 Cloud-Hosting (GitHub Pages + GitHub Actions)

Damit läuft dein Live Deal-Tracker **rund um die Uhr auf den Servern von GitHub (0,00 €, keine Kreditkarte nötig)** – dein PC kann komplett aus sein, du bekommst trotzdem **sofort Push-Nachrichten aufs Handy** und kannst alle Deals jederzeit auf deiner eigenen Website abchecken!

## Einrichtung in 3 Minuten:

1. **Neues GitHub-Repo erstellen:**
   - Gehe auf `https://github.com/new`, erstelle ein **Public** Repository (z. B. `mein-deal-tracker` – bei Public Repos sind GitHub Actions & GitHub Pages **unbegrenzt kostenlos**!).
   - Lade alle Dateien aus dem Ordner `c:\AI\AntiGravity\deal-tracker\` dort hoch (inkl. dem versteckten Ordner `.github/workflows/deal-scan.yml` und dem Ordner `docs/`!).

2. **Website einschalten (GitHub Pages):**
   - Im Repo auf **Settings → Pages** gehen.
   - Bei *Build and deployment → Source*: **Deploy from a branch** wählen.
   - Branch: **`main`**, Ordner: **`/docs`** → **Save**.
   - Nach ~1 Minute ist dein Live-Dashboard 24/7 erreichbar unter:
     `https://<DEIN-GITHUB-NAME>.github.io/mein-deal-tracker/`

3. **Handy-Push / Discord einschalten (Secrets):**
   - Lade dir die kostenlose App **ntfy** (iOS/Android) herunter und abonniere ein eigenes geheimes Topic (z. B. `anima-deals-84729`).
   - Gehe im GitHub-Repo auf **Settings → Secrets and variables → Actions → New repository secret**:
     - Name: `NTFY_TOPIC_URL` | Value: `https://ntfy.sh/anima-deals-84729`
     - *(Optional)* Name: `DISCORD_WEBHOOK_URL` | Value: deine Discord-Webhook-URL
     - *(Optional)* `TELEGRAM_BOT_TOKEN` & `TELEGRAM_CHAT_ID`

4. **Ersten Scan testen:**
   - Gehe im Repo auf **Actions → 24/7 Hardware Deal Scanner → Run workflow**.
   - Ab sofort scannt GitHub alle **15 Minuten** vollautomatisch, schickt dir bei jedem Insane Deal eine Push-Nachricht aufs Handy und aktualisiert deine Website!
