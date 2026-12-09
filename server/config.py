"""Configuration loading (CLI > Env > JSON > defaults) and cached LAN address detection."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import platform
import re
import socket
import subprocess
import threading
import time

REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / "static"


@dataclass
class ServerConfig:
    host: str = "0.0.0.0"
    port: int = 8765
    projects_root: Path = Path.cwd()
    proxy_cache_dir: Path = REPO_ROOT / ".proxy_cache"
    proxy_max_height: int = 1080
    proxy_video_bitrate: str = "5M"
    auth_token: str = ""
    scan_ttl_s: float = 5.0
    static_dir: Path = STATIC_DIR


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="video-review-tool: High-speed local & LAN Video + Cover Review Server with Figma-style Spatial Pins"
    )
    ap.add_argument("--config", default=None, help="Path to JSON config file (default: ./config.json if present)")
    ap.add_argument("--root", default=None, help="Root folder containing video/cover projects")
    ap.add_argument("--host", default=None, help="Bind host (default: 0.0.0.0)")
    ap.add_argument("--port", type=int, default=None, help="Bind port (default: 8765)")
    ap.add_argument("--cache-dir", default=None, help="Directory for 1080p proxy & metadata cache")
    ap.add_argument("--token", default=None, help="Optional auth token for remote access")
    return ap


def load_config(args: argparse.Namespace) -> ServerConfig:
    raw: dict = {
        "host": "0.0.0.0",
        "port": 8765,
        "projects_root": str(Path.cwd()),
        "proxy_cache_dir": str(REPO_ROOT / ".proxy_cache"),
        "proxy_max_height": 1080,
        "proxy_video_bitrate": "5M",
        "auth_token": "",
        "scan_ttl_s": 5.0,
    }

    cfg_path_raw = args.config or os.environ.get("REVIEW_CONFIG") or ""
    cfg_path = Path(cfg_path_raw).expanduser() if cfg_path_raw else (REPO_ROOT / "config.json")
    if cfg_path.is_file():
        loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            for path_key in ("projects_root", "proxy_cache_dir"):
                if path_key in loaded and loaded[path_key]:
                    p = Path(str(loaded[path_key])).expanduser()
                    if not p.is_absolute():
                        loaded[path_key] = str((cfg_path.parent / p).resolve())
            raw.update(loaded)

    if os.environ.get("REVIEW_HOST"):
        raw["host"] = os.environ["REVIEW_HOST"]
    if os.environ.get("REVIEW_PORT"):
        raw["port"] = int(os.environ["REVIEW_PORT"])
    if os.environ.get("REVIEW_PROJECTS_ROOT"):
        raw["projects_root"] = str(Path(os.environ["REVIEW_PROJECTS_ROOT"]).expanduser().resolve())
    if os.environ.get("REVIEW_CACHE_DIR"):
        raw["proxy_cache_dir"] = str(Path(os.environ["REVIEW_CACHE_DIR"]).expanduser().resolve())
    if os.environ.get("REVIEW_AUTH_TOKEN") is not None:
        raw["auth_token"] = os.environ["REVIEW_AUTH_TOKEN"]

    if args.host is not None:
        raw["host"] = args.host
    if args.port is not None:
        raw["port"] = int(args.port)
    if args.root is not None:
        raw["projects_root"] = str(Path(args.root).expanduser().resolve())
    if args.cache_dir is not None:
        raw["proxy_cache_dir"] = str(Path(args.cache_dir).expanduser().resolve())
    if args.token is not None:
        raw["auth_token"] = args.token

    return ServerConfig(
        host=str(raw["host"]),
        port=int(raw["port"]),
        projects_root=Path(raw["projects_root"]).resolve(),
        proxy_cache_dir=Path(raw["proxy_cache_dir"]).resolve(),
        proxy_max_height=int(raw.get("proxy_max_height", 1080)),
        proxy_video_bitrate=str(raw.get("proxy_video_bitrate", "5M")),
        auth_token=str(raw.get("auth_token", "") or "").strip(),
        scan_ttl_s=float(raw.get("scan_ttl_s", 5.0)),
    )


_NET_LOCK = threading.Lock()
_NET_CACHE: tuple[float, dict] = (0.0, {})


def get_local_addresses(*, ttl_s: float = 15.0) -> dict:
    """Return local Bonjour hostname and LAN/Tailscale IPs, cached briefly to avoid subprocess overhead."""
    global _NET_CACHE
    now = time.monotonic()
    with _NET_LOCK:
        ts, cached = _NET_CACHE
        if cached and (now - ts) < ttl_s:
            return cached

    ips: list[dict] = []
    seen: set[str] = set()

    if platform.system() == "Darwin":
        try:
            out = subprocess.check_output(["/sbin/ifconfig"], text=True, stderr=subprocess.DEVNULL, timeout=2)
            cur_if = ""
            for line in out.splitlines():
                if line and not line[0].isspace():
                    cur_if = line.split(":")[0]
                elif "inet " in line and "127.0.0.1" not in line:
                    m = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+)", line)
                    if m:
                        ip = m.group(1)
                        if ip in seen or ip.startswith("169.254.") or ip.startswith("198.18."):
                            continue
                        seen.add(ip)
                        kind = "tailscale" if ip.startswith("100.") else "lan"
                        ips.append({"interface": cur_if, "ip": ip, "kind": kind})
        except Exception:
            pass
        try:
            local_host = subprocess.check_output(
                ["/usr/sbin/scutil", "--get", "LocalHostName"], text=True, stderr=subprocess.DEVNULL, timeout=2
            ).strip()
        except Exception:
            local_host = socket.gethostname().split(".")[0]
    else:
        local_host = socket.gethostname().split(".")[0]
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("8.8.8.8", 80))
                ip = s.getsockname()[0]
                if ip and not ip.startswith("127.") and not ip.startswith("169.254."):
                    kind = "tailscale" if ip.startswith("100.") else "lan"
                    ips.append({"interface": "default", "ip": ip, "kind": kind})
        except Exception:
            pass

    result = {"local_hostname": f"{local_host}.local", "addresses": ips}
    with _NET_LOCK:
        _NET_CACHE = (now, result)
    return result
