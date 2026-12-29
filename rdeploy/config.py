"""Settings, all from environment variables (or a .env file next to the data folder)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _bool(name: str, default: bool = False) -> bool:
    v = os.environ.get(name)
    return default if v is None else v.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Settings:
    data_dir: Path
    database_url: str = ""               # postgresql://user:pass@host:5432/dbname
    bind: str = "127.0.0.1"
    port: int = 8800
    public_url: str = ""                 # https://deploy.example.com when the dashboard has its own domain
    secret_key: str = ""                 # Fernet key; generated into data_dir/secret.key when empty
    deepseek_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    llm_model: str = "deepseek-flash"
    llm_provider: str = "auto"           # auto | deepseek | mock | none
    llm_timeout: float = 90
    acme_email: str = ""                 # for Let's Encrypt notices
    proxy_http_port: int = 80
    proxy_https_port: int = 443
    proxy_image: str = "caddy:2-alpine"
    docker_bin: str = "docker"
    allow_local_repos: bool = False      # tests only: lets file:// repositories through
    allow_host_mounts: bool = False      # owner must opt in before any app may mount a host folder
    secure_cookies: bool = False
    deploy_workers: int = 2
    keep_images: int = 5
    stacks_dir: str = ""                 # compose projects on this server; same path on the host when run in a container
    extra: dict = field(default_factory=dict)


def load() -> Settings:
    data = Path(os.environ.get("RDEPLOY_DATA_DIR", str(Path.home() / ".rdeploy"))).expanduser()
    data.mkdir(parents=True, exist_ok=True)
    _load_dotenv(data / ".env")
    pub = os.environ.get("RDEPLOY_PUBLIC_URL", "").rstrip("/")
    return Settings(
        data_dir=data,
        database_url=os.environ.get("RDEPLOY_DATABASE_URL", os.environ.get("DATABASE_URL", "")),
        bind=os.environ.get("RDEPLOY_BIND", "127.0.0.1"),
        port=int(os.environ.get("RDEPLOY_PORT", "8800")),
        public_url=pub,
        secret_key=os.environ.get("RDEPLOY_SECRET_KEY", ""),
        deepseek_key=os.environ.get("DEEPSEEK_API_KEY", ""),
        deepseek_base_url=os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
        llm_model=os.environ.get("RDEPLOY_LLM_MODEL", "deepseek-flash"),
        llm_provider=os.environ.get("RDEPLOY_LLM", "auto"),
        acme_email=os.environ.get("RDEPLOY_ACME_EMAIL", ""),
        proxy_http_port=int(os.environ.get("RDEPLOY_PROXY_HTTP_PORT", "80")),
        proxy_https_port=int(os.environ.get("RDEPLOY_PROXY_HTTPS_PORT", "443")),
        proxy_image=os.environ.get("RDEPLOY_PROXY_IMAGE", "caddy:2-alpine"),
        docker_bin=os.environ.get("RDEPLOY_DOCKER", "docker"),
        allow_local_repos=_bool("RDEPLOY_ALLOW_LOCAL_REPOS"),
        allow_host_mounts=_bool("RDEPLOY_ALLOW_HOST_MOUNTS"),
        secure_cookies=_bool("RDEPLOY_SECURE_COOKIES", pub.startswith("https://")),
        deploy_workers=int(os.environ.get("RDEPLOY_WORKERS", "2")),
        keep_images=int(os.environ.get("RDEPLOY_KEEP_IMAGES", "5")),
        stacks_dir=os.environ.get("RDEPLOY_STACKS_DIR", ""),
    )
