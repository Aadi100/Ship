"""Builds preview/index.html: the real dashboard with a demo backend, as one file for a hosted preview."""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from rdeploy import __version__, catalog  # noqa: E402

web = ROOT / "web"
tokens = (web / "css/tokens.css").read_text()
tokens = re.sub(r"@font-face \{[^}]*\}\n?", "", tokens)
css = tokens + "\n" + (web / "css/app.css").read_text()
css += "\n.demo-flag{position:fixed;bottom:16px;right:16px;z-index:45;padding:5px 12px;border-radius:999px;background:var(--warning-soft);color:var(--warning);font-size:12px;font-weight:600;box-shadow:var(--shadow-sm)}\n"
appjs = (web / "app.js").read_text()
appjs = appjs.replace('href="/api/apps/${a.id}/backups/${encodeURIComponent(f.file)}" download', 'href="#" data-demo-dl')
appjs = appjs.replace('localStorage.setItem("rd-theme", t);', 'try { localStorage.setItem("rd-theme", t); } catch (e) { /* preview */ }')
html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Ship preview</title>
<meta name="claude:search" content="A clickable preview of Ship, a self-hosted platform that deploys apps, databases and one-click tools to your own servers with automatic HTTPS. Browse apps, live deploy logs, an AI build doctor, usage charts, backups, security score and AI agent keys, all with sample data. Similar to Coolify, Dokploy or Railway dashboards.">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400..700&family=Noto+Naskh+Arabic:wght@400..700&display=swap" rel="stylesheet">
<style>{css}</style>
<script>(function(){{var t;try{{t=localStorage.getItem("rd-theme")}}catch(e){{}}var r=document.documentElement.dataset.theme;document.documentElement.dataset.theme=t||r||(matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light");}})();</script>
</head>
<body>
<div class="demo-flag">Preview with sample data</div>
<div id="app"></div>
<div class="toasts" id="toasts" aria-live="polite"></div>
<div id="modal-root"></div>
<script>window.RD_CATALOG = {json.dumps(catalog.public())};</script>
<script>{(ROOT / "preview/demo.js").read_text().replace("__RD_VERSION__", __version__).replace("__RD_QR__", json.dumps(__import__("segno").make("otpauth://totp/Ship:demo?secret=JBSWY3DPEHPK3PXPJBSWY3DP&issuer=Ship", error="m").svg_inline(scale=5, border=2, dark="#111111", light="#ffffff")))}</script>
<script>{(web / "i18n.js").read_text()}</script>
<script>{(web / "icons.js").read_text()}</script>
<script>{appjs}</script>
</body>
</html>
"""
html = html.replace('<small>v${esc(S.version)}</small>', '<small>v${esc(S.version)}</small>')
(ROOT / "preview/index.html").write_text(html)
print("wrote preview/index.html", len(html), "bytes, version", __version__)
