#!/usr/bin/env bash
# Ship installer for a fresh Ubuntu or Debian server. Run as root from the unpacked folder:
#   sudo bash install.sh
set -euo pipefail
cd "$(dirname "$0")"
say() { printf '\n\033[1;32m==>\033[0m %s\n' "$*"; }
[ "$(id -u)" -eq 0 ] || { echo "Please run as root (sudo bash install.sh)."; exit 1; }

if ! command -v docker >/dev/null 2>&1; then
  say "Docker isn't installed. Installing it from Docker's official apt repository."
  apt-get update -y && apt-get install -y ca-certificates curl gnupg
  install -m 0755 -d /etc/apt/keyrings
  . /etc/os-release
  curl -fsSL "https://download.docker.com/linux/${ID}/gpg" -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/${ID} ${VERSION_CODENAME} stable" > /etc/apt/sources.list.d/docker.list
  apt-get update -y && apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  systemctl enable --now docker
fi

say "Preparing the private network and settings"
docker network inspect rdeploy >/dev/null 2>&1 || docker network create rdeploy
[ -f .env ] || cp .env.example .env
if ! grep -Eq '^POSTGRES_PASSWORD=.+' .env; then
  pw="$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')"
  if grep -q '^POSTGRES_PASSWORD=' .env; then sed -i "s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=$pw/" .env; else echo "POSTGRES_PASSWORD=$pw" >> .env; fi
fi
chmod 600 .env

if command -v ufw >/dev/null 2>&1 && ufw status | grep -q "Status: active"; then
  say "Opening ports 80 and 443 in the firewall (SSH stays as it is)"
  ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null; ufw allow 443/udp >/dev/null
fi

say "Building and starting Ship"
docker compose up -d --build

say "Waiting for it to start"
for i in $(seq 1 60); do
  if curl -fsS http://127.0.0.1:8800/api/state >/dev/null 2>&1; then break; fi; sleep 2
done
CODE=$(docker exec rdeploy cat /data/setup-token.txt 2>/dev/null || true)
IP=$(curl -fsS --max-time 5 https://api.ipify.org 2>/dev/null || hostname -I | awk '{print $1}')

cat <<MSG

  Ship is running.

  1. On your own computer, open a tunnel:   ssh -L 8800:127.0.0.1:8800 root@${IP}
  2. Then open:                              http://localhost:8800
  3. Setup code:                             ${CODE:-already used}

  To give the dashboard its own HTTPS address later: point a domain (for example deploy.yourdomain.com)
  at ${IP}, then enter it under Settings > Dashboard domain.

MSG
