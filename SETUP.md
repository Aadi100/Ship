# Setting up Ship

## 1. Get a server
Any Ubuntu 22.04/24.04 or Debian 12 VPS with 2 GB RAM or more works (4 GB if you'll run n8n, Metabase or several apps).
For example a Hetzner CX22/CX23 is about €4 to €6 a month.

## 2. Install
Copy the `radixyn-deploy` folder to the server (or unzip the kit there), then:

```
cd radixyn-deploy
sudo bash install.sh
```

It installs Docker from Docker's official repository if missing, creates the private `rdeploy` network, opens ports
80 and 443 in ufw if ufw is on, builds the image and starts it. At the end it prints a **setup code**.

## 3. Open the dashboard
The dashboard only listens on the server itself, so nobody else can reach it. From your own computer:

```
ssh -L 8800:127.0.0.1:8800 root@YOUR_SERVER_IP
```

Then open http://localhost:8800, enter the setup code and create the owner account. Turn on two-step sign-in
right away (Account > Two-step sign-in).

## 4. Give it a domain (optional, recommended)
1. At your DNS provider add an A record, for example `deploy.yourdomain.com`, pointing to the server's IP.
2. In Settings, put it under **Dashboard domain** and save. HTTPS is issued automatically.
3. In `.env` set `RDEPLOY_PUBLIC_URL=https://deploy.yourdomain.com`, then `docker compose up -d`.
4. For app addresses like `shop.apps.yourdomain.com`, add a wildcard A record `*.apps.yourdomain.com` and set
   **Base domain for new apps** to `apps.yourdomain.com`.

## 5. Turn on the AI
Put your DeepSeek key in `.env` next to `docker-compose.yml`:

```
DEEPSEEK_API_KEY=sk-...
```

then `docker compose up -d`. The key never shows in the dashboard. A failed-build diagnosis costs a fraction of a cent
on deepseek-flash; Settings shows the last 30 days' spend.

## 6. Push to deploy
Open the app > Settings > Push to deploy. In GitHub: repo Settings > Webhooks > Add webhook, paste the Payload URL,
content type `application/json`, the secret from "Show the secret", and just the push event. This needs the dashboard
domain from step 4 so GitHub can reach it.

## 7. Alerts
Settings > Alerts. For WhatsApp, install Evolution API from One-click apps, connect your number there, then enter its address
(`http://rd-<name>:8080` works from the same server), instance, API key and your own number. For Telegram, create a
bot with @BotFather and paste its token and your chat id. Press **Send a test**.

## 8. More servers
Servers > Add server. Copy the one-line command it shows and run it on the new VPS, then press Connect. The new server
needs Docker installed (`install.sh` on it, or Docker's official instructions).

## Updating
```
cd radixyn-deploy && git pull   # or unzip the new kit over it
docker compose up -d --build
```
Your data lives in two volumes and survives updates: `rdeploy-pg` (the PostgreSQL database: apps, settings, users) and `rdeploy-data` (`secret.key` and work files).

## Backups of the platform itself
Back up the database and `secret.key`. Without `secret.key` stored secrets can't be read, so keep a copy somewhere safe:

```
docker exec rdeploy-db pg_dump -U ship ship | gzip > ship-db.sql.gz
```

```
docker run --rm -v rdeploy-data:/d -v $PWD:/out alpine tar czf /out/rdeploy-data.tgz -C /d .
```
