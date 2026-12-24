"""Installs Docker on a connected Ubuntu or Debian server, from Docker's official apt repository."""

INSTALL_DOCKER = r"""set -e
if command -v docker >/dev/null 2>&1; then echo "Docker is already installed."; exit 0; fi
SUDO=""; [ "$(id -u)" -ne 0 ] && SUDO="sudo -n"
. /etc/os-release
case "$ID" in ubuntu|debian) ;; *) echo "Automatic install supports Ubuntu and Debian only (this is $ID)."; exit 3;; esac
$SUDO apt-get update -y -q
$SUDO apt-get install -y -q ca-certificates curl
$SUDO install -m 0755 -d /etc/apt/keyrings
$SUDO curl -fsSL "https://download.docker.com/linux/$ID/gpg" -o /etc/apt/keyrings/docker.asc
$SUDO chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/$ID $VERSION_CODENAME stable" | $SUDO tee /etc/apt/sources.list.d/docker.list >/dev/null
$SUDO apt-get update -y -q
$SUDO apt-get install -y -q docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
$SUDO systemctl enable --now docker
if [ "$(id -u)" -ne 0 ]; then $SUDO usermod -aG docker "$(id -un)" || true; fi
docker version --format 'Docker {{.Server.Version}} installed.' 2>/dev/null || $SUDO docker version --format 'Docker {{.Server.Version}} installed.'
"""
