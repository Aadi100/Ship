"""Runs commands on a server: this machine (local) or another one over SSH.

Commands are argument lists. The local executor never uses a shell. Over SSH the remote side does use a shell, so
every argument is quoted with shlex before it's joined, and values were already checked by `security` validators.
"""
from __future__ import annotations

import os
import shlex
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


class ExecError(RuntimeError):
    def __init__(self, msg: str, rc: int = 1, output: str = ""):
        super().__init__(msg)
        self.rc, self.output = rc, output


@dataclass
class Out:
    rc: int
    out: str

    @property
    def ok(self) -> bool:
        return self.rc == 0


class Executor:
    work_root: str = "/var/lib/rdeploy"
    label: str = "server"

    def argv(self, args: list[str]) -> list[str]:
        raise NotImplementedError

    def run(self, args: list[str], input: str | None = None, timeout: float = 120, check: bool = False) -> Out:
        try:
            p = subprocess.run(self.argv(args), input=input, capture_output=True, text=True, timeout=timeout, cwd=self.cwd())
        except subprocess.TimeoutExpired:
            if check:
                raise ExecError(f"Timed out after {int(timeout)}s: {args[0]}", 124) from None
            return Out(124, f"timed out after {int(timeout)}s")
        except FileNotFoundError as e:
            raise ExecError(f"Couldn't start {args[0]}: {e}", 127) from None
        out = (p.stdout or "") + (p.stderr or "")
        if check and p.returncode != 0:
            raise ExecError(f"{args[0]} {args[1] if len(args) > 1 else ''} failed (exit {p.returncode})", p.returncode, out)
        return Out(p.returncode, out)

    def stream(self, args: list[str], on_line: Callable[[str], None], cancel: threading.Event | None = None,
               timeout: float = 3600) -> int:
        """Runs a long command (a build), calling on_line for every output line. Returns the exit code."""
        p = subprocess.Popen(self.argv(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             bufsize=1, errors="replace", cwd=self.cwd())
        timer = threading.Timer(timeout, p.kill)
        timer.start()
        stopper = None
        if cancel is not None:
            def watch():
                cancel.wait()
                if p.poll() is None:
                    p.kill()
            stopper = threading.Thread(target=watch, daemon=True)
            stopper.start()
        try:
            assert p.stdout
            for line in p.stdout:
                on_line(line.rstrip("\n"))
            return p.wait()
        finally:
            timer.cancel()

    def cwd(self) -> str:
        """Commands run from a folder that always exists (the server's own folder can vanish under it)."""
        d = self.work_root if os.path.isdir(self.work_root) else tempfile.gettempdir()
        return d

    def write_file(self, path: str, content: str, mode: int = 0o600) -> None:
        raise NotImplementedError

    def remove(self, path: str) -> None:
        self.run(["rm", "-rf", "--", path])

    def mkdir(self, path: str) -> None:
        self.run(["mkdir", "-p", "--", path], check=True)


class LocalExecutor(Executor):
    label = "this server"

    def __init__(self, work_root: str):
        self.work_root = str(work_root)
        Path(self.work_root).mkdir(parents=True, exist_ok=True)

    def argv(self, args):
        return list(args)

    def write_file(self, path, content, mode=0o600):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        with os.fdopen(fd, "w") as f:
            f.write(content)
        os.chmod(path, mode)


class SSHExecutor(Executor):
    """Connects with a per-server key and a pinned host key (no trust-on-every-connect)."""

    def __init__(self, host: str, port: int, user: str, private_key: str, known_host_line: str,
                 work_root: str = "/var/lib/rdeploy"):
        self.host, self.port, self.user = host, int(port or 22), user
        self.work_root = work_root
        self.label = f"{user}@{host}"
        self._dir = tempfile.mkdtemp(prefix="rdeploy-ssh-")
        os.chmod(self._dir, 0o700)
        self.key_file = os.path.join(self._dir, "id")
        fd = os.open(self.key_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(private_key.strip() + "\n")
        self.kh_file = os.path.join(self._dir, "known_hosts")
        Path(self.kh_file).write_text((known_host_line or "").strip() + "\n")
        self.strict = "yes" if known_host_line else "accept-new"

    def base(self) -> list[str]:
        return ["ssh", "-i", self.key_file, "-p", str(self.port), "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
                "-o", f"StrictHostKeyChecking={self.strict}", "-o", f"UserKnownHostsFile={self.kh_file}",
                "-o", "ConnectTimeout=15", "-o", "ServerAliveInterval=20", f"{self.user}@{self.host}"]

    def argv(self, args):
        return self.base() + ["--", shlex.join(args)]

    def cwd(self):
        return tempfile.gettempdir()

    def write_file(self, path, content, mode=0o600):
        d = os.path.dirname(path)
        script = f"umask 077 && mkdir -p {shlex.quote(d)} && cat > {shlex.quote(path)} && chmod {mode:o} {shlex.quote(path)}"
        p = subprocess.run(self.base() + ["--", script], input=content, capture_output=True, text=True, timeout=60)
        if p.returncode != 0:
            raise ExecError(f"Couldn't write {path} on {self.label}", p.returncode, p.stderr)

    def host_key(self) -> str:
        """Reads the host key the first time a server is added, so it can be pinned."""
        try:
            p = subprocess.run(["ssh-keyscan", "-p", str(self.port), "-T", "10", self.host], capture_output=True,
                               text=True, timeout=20)
        except FileNotFoundError:
            raise ExecError("SSH tools aren't installed where Ship runs (install openssh-client).", 127) from None
        lines = [ln for ln in p.stdout.splitlines() if ln and not ln.startswith("#") and "ed25519" in ln]
        lines = lines or [ln for ln in p.stdout.splitlines() if ln and not ln.startswith("#")]
        return lines[0] if lines else ""

    def close(self):
        import shutil
        shutil.rmtree(self._dir, ignore_errors=True)


def ssh_keygen() -> tuple[str, str]:
    """Makes a fresh ed25519 key pair for a server. Returns (private, public)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    k = Ed25519PrivateKey.generate()
    priv = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                           serialization.NoEncryption()).decode()
    pub = k.public_key().public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH).decode()
    return priv, pub + " radixyn-deploy"
