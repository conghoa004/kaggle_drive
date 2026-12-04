#!/usr/bin/env python3
"""
Kaggle Cloud Drive - Production Launcher
FastAPI + Cloudflare Tunnel
"""

import sys
import re
import time
import signal
import socket
import argparse
import ipaddress
import subprocess
import threading
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent))

# Auto-install dependencies if missing (optimized for Python 3.10 - 3.13+)
def ensure_dependencies():
    package_specs = {
        "fastapi>=0.115.0": "fastapi",
        "uvicorn>=0.30.0": "uvicorn",
        "itsdangerous>=2.2.0": "itsdangerous",
        "python-multipart>=0.0.12": "multipart",
        "pydantic>=2.9.0": "pydantic",
        "python-dotenv>=1.0.1": "dotenv",
        "psutil>=6.0.0": "psutil",
        "httpx>=0.27.0": "httpx",
        "websockets>=14.0": "websockets",
        "rarfile>=4.1": "rarfile",
    }
    missing_packages = []
    for pkg_spec, mod_name in package_specs.items():
        try:
            __import__(mod_name)
        except ImportError:
            missing_packages.append(pkg_spec)

    if missing_packages:
        print(f"[*] Installing required dependencies for Python {sys.version.split()[0]}: {', '.join(missing_packages)}...")
        subprocess.run([sys.executable, "-m", "pip", "install", "-q"] + missing_packages, check=True)


import urllib.request


def _normalize_ip_address(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        address = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        return address.ipv4_mapped
    return address


def _bind_host_addresses(host: str, port: int):
    normalized_host = host.strip()
    if normalized_host.startswith("[") and normalized_host.endswith("]"):
        normalized_host = normalized_host[1:-1]
    if normalized_host in ("", "*"):
        return (
            ipaddress.ip_address("0.0.0.0"),
            ipaddress.ip_address("::"),
        )

    address = _normalize_ip_address(normalized_host)
    if address is not None:
        return (address,)

    try:
        return tuple({
            address
            for result in socket.getaddrinfo(
                normalized_host, port, type=socket.SOCK_STREAM
            )
            if (address := _normalize_ip_address(result[4][0])) is not None
        })
    except OSError:
        return ()


def _listener_conflicts_with_bind_host(listener_host: str, bind_addresses) -> bool:
    listener_address = _normalize_ip_address(listener_host)
    if listener_address is None:
        return True

    for bind_address in bind_addresses:
        if bind_address == listener_address:
            return True
        if bind_address.is_unspecified and (
            bind_address.version == listener_address.version
            or bind_address.version == 6
            or listener_address.is_unspecified
        ):
            return True
        if listener_address.is_unspecified and (
            listener_address.version == bind_address.version
            or listener_address.version == 6
        ):
            return True
    return False


def is_port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    """Check listeners that conflict with the requested bind address."""
    bind_addresses = _bind_host_addresses(host, port)
    if not bind_addresses:
        return False

    try:
        import psutil
        connections = psutil.net_connections(kind="inet")
    except (ImportError, OSError):
        return True
    except Exception:
        return True

    for connection in connections:
        if connection.status != psutil.CONN_LISTEN or not connection.laddr:
            continue
        local_host = connection.laddr.ip if hasattr(connection.laddr, "ip") else connection.laddr[0]
        local_port = connection.laddr.port if hasattr(connection.laddr, "port") else connection.laddr[1]
        if local_port == port and _listener_conflicts_with_bind_host(local_host, bind_addresses):
            return True
    return False


def stop_previous_project_server(port: int, host: str = "127.0.0.1") -> tuple[bool, str]:
    """Stop a listener only when it is this project's previous run.py process."""
    try:
        import psutil
    except ImportError:
        return False, "psutil is unavailable, so the listener cannot be identified safely."

    try:
        bind_addresses = _bind_host_addresses(host, port)
        listeners = []
        for connection in psutil.net_connections(kind="inet"):
            if connection.status != psutil.CONN_LISTEN or not connection.laddr:
                continue
            local_host = (
                connection.laddr.ip
                if hasattr(connection.laddr, "ip")
                else connection.laddr[0]
            )
            local_port = (
                connection.laddr.port
                if hasattr(connection.laddr, "port")
                else connection.laddr[1]
            )
            if local_port == port and _listener_conflicts_with_bind_host(
                local_host, bind_addresses
            ):
                listeners.append(connection)
    except (psutil.AccessDenied, OSError) as exc:
        return False, f"Could not inspect port {port} safely: {exc}"

    project_dir = Path(__file__).resolve().parent
    expected_script = (project_dir / "run.py").resolve()
    project_processes = {}
    unidentified = []

    for connection in listeners:
        if connection.pid is None:
            unidentified.append("unknown PID")
            continue
        try:
            process = psutil.Process(connection.pid)
            cwd = Path(process.cwd()).resolve()
            command = process.cmdline()
            owns_project_script = any(
                Path(argument).name.lower() == "run.py"
                and (Path(argument) if Path(argument).is_absolute() else cwd / argument).resolve() == expected_script
                for argument in command
            )
            if cwd == project_dir and owns_project_script:
                project_processes[process.pid] = process
            else:
                unidentified.append(f"PID {process.pid}")
        except psutil.NoSuchProcess:
            continue
        except (psutil.AccessDenied, OSError, ValueError) as exc:
            unidentified.append(f"PID {connection.pid} (cannot verify: {exc})")

    if not project_processes:
        detail = ", ".join(unidentified) if unidentified else "listener process could not be identified"
        return False, f"Port {port} is occupied by {detail}; no process was terminated."

    stopped_pids = []
    for pid, process in project_processes.items():
        try:
            process.terminate()
            try:
                process.wait(timeout=5)
            except psutil.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
            stopped_pids.append(pid)
        except psutil.NoSuchProcess:
            stopped_pids.append(pid)
        except (psutil.AccessDenied, psutil.TimeoutExpired, OSError) as exc:
            return False, f"Could not stop project server PID {pid}: {exc}"

    deadline = time.monotonic() + 3
    while is_port_in_use(port, host) and time.monotonic() < deadline:
        time.sleep(0.1)
    if is_port_in_use(port, host):
        remaining = ", ".join(unidentified) if unidentified else "another listener"
        return False, f"Stopped project server PID(s) {stopped_pids}, but port {port} remains occupied by {remaining}."

    return True, f"Stopped previous Kaggle Cloud Drive process(es): {stopped_pids}."


def _local_server_url(bind_host: str, port: int) -> str:
    """Return a loopback URL for wildcard binds, or the configured address otherwise."""
    host = bind_host.strip()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None

    if address is not None and address.is_unspecified:
        host = "::1" if address.version == 6 else "127.0.0.1"

    authority = f"[{host.replace('%', '%25')}]" if ":" in host else host
    return f"http://{authority}:{port}"


def print_banner(
    public_url: str | None,
    username: str,
    password: str,
    root_dir: Path,
    lang: str = "vi",
    tunnel_active: bool = False,
):
    """Display modern terminal banner."""
    sep = "=" * 68
    lang_labels = {
        "vi": "Tiếng Việt (vi) 🇻🇳",
        "en": "English (en) 🇺🇸",
        "zh": "简体中文 (zh) 🇨🇳"
    }
    lang_str = lang_labels.get(lang, lang)
    print("\n" + sep)
    if public_url and tunnel_service.url_verified:
        ready_text = 'KAGGLE CLOUD DRIVE IS READY'
    elif public_url:
        ready_text = 'KAGGLE CLOUD DRIVE IS READY (TUNNEL ACTIVE)'
    elif tunnel_active:
        ready_text = 'KAGGLE CLOUD DRIVE IS READY (NAMED TUNNEL ACTIVE)'
    else:
        ready_text = 'KAGGLE CLOUD DRIVE IS READY (LOCAL ONLY)'
    print(f'           {ready_text}')
    print(sep)
    if public_url and tunnel_service.url_verified:
        print(f"  Public URL       : \033[92m{public_url}\033[0m")
    elif public_url:
        print(f"  Public URL       : \033[93m{public_url}\033[0m (self-check unverified)")
    elif tunnel_active:
        print("  Public URL       : active via Named Tunnel (set --tunnel-url or CLOUDFLARE_TUNNEL_URL to display)")
    else:
        print("  Public URL       : unavailable (local-only mode)")
    print(f"  Local URL        : {_local_server_url(settings.HOST, settings.PORT)}")
    print(f"  Username         : \033[96m{username}\033[0m")
    print(f"  Password         : \033[93m{password}\033[0m")
    print(f"  Default Language : \033[95m{lang_str}\033[0m")
    print(f"  Target Root      : {root_dir}")
    print(sep)
    print("  Tips:")
    print("  • Keep this cell running while you access the web interface.")
    print("  • Drag & drop any files into the browser to upload directly.")
    print("  • Edit code with Ctrl+S, preview images, videos & notebooks.")
    print("  • Switch language anytime via CLI (--lang vi|en|zh) or Topbar UI.")
    print(sep + "\n")


def main():
    ensure_dependencies()
    global settings, tunnel_service
    from app.config import settings
    from app.services.tunnel_service import tunnel_service
    from app.services.code_server_service import code_server_service

    parser = argparse.ArgumentParser(description="Kaggle Cloud Drive Server")
    parser.add_argument("--host", default=settings.HOST, help="Host to bind (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=settings.PORT, help="Port to bind (default: 8000)")
    parser.add_argument("--root", default=str(settings.ROOT_DIR), help="Root directory to manage")
    parser.add_argument("--username", default=settings.USERNAME, help="Admin username")
    parser.add_argument("--password", default=None, help="Admin password (leave blank to auto-generate)")
    parser.add_argument("-l", "--lang", "--language", dest="lang", default=settings.DEFAULT_LANG, choices=["vi", "en", "zh"], help="Default interface language: vi (Tiếng Việt), en (English), zh (简体中文) (default: en)")
    parser.add_argument("--no-tunnel", action="store_true", help="Disable Cloudflare Tunnel (local development)")
    parser.add_argument("--token", default=None, help="Cloudflare Tunnel Token (if using named tunnel)")
    parser.add_argument("--tunnel-url", default=None, help="Public HTTPS URL configured for a named Cloudflare Tunnel")

    args = parser.parse_args()

    # Apply CLI overrides to settings
    settings.HOST = args.host
    settings.PORT = args.port
    settings.ROOT_DIR = Path(args.root).resolve()
    settings.ROOT_DIR.mkdir(parents=True, exist_ok=True)
    settings.USERNAME = args.username

    if args.lang:
        settings.DEFAULT_LANG = args.lang.lower()

    if args.password:
        settings.PASSWORD = args.password

    if args.token:
        settings.TUNNEL_TOKEN = args.token.strip()

    if args.tunnel_url:
        settings.TUNNEL_URL = args.tunnel_url.strip()

    if args.no_tunnel:
        settings.ENABLE_TUNNEL = False

    if is_port_in_use(settings.PORT, settings.HOST):
        print(f"[*] Port {settings.PORT} is already in use; checking for a previous Kaggle Cloud Drive process...")
        freed, message = stop_previous_project_server(settings.PORT, settings.HOST)
        if freed:
            print(f"[OK] {message}")
        else:
            print(f"[!] {message} Choose another port or stop that process manually.")
            sys.exit(1)

    import uvicorn
    from app.main import app

    # Start FastAPI in a background thread
    print(f"[*] Starting FastAPI server on {settings.HOST}:{settings.PORT}...")
    config = uvicorn.Config(
        app,
        host=settings.HOST,
        port=settings.PORT,
        log_level="warning",
        access_log=False
    )
    server = uvicorn.Server(config)

    shutdown_requested = threading.Event()

    def handle_shutdown(signum, frame):
        if shutdown_requested.is_set():
            return
        shutdown_requested.set()
        print("\n[*] Shutting down Kaggle Cloud Drive...")
        server.should_exit = True
        tunnel_service.stop_tunnel()

    signal.signal(signal.SIGINT, handle_shutdown)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, handle_shutdown)

    server_thread = threading.Thread(target=server.run, daemon=True)
    server_thread.start()

    # Wait for FastAPI server to become healthy
    local_url = _local_server_url(settings.HOST, settings.PORT)
    health_url = f"{local_url}/health"
    started = False
    for _ in range(30):
        if shutdown_requested.is_set():
            break
        try:
            req = urllib.request.Request(health_url)
            with urllib.request.urlopen(req, timeout=1) as res:
                if res.status == 200:
                    started = True
                    break
        except Exception:
            time.sleep(0.5)

    if shutdown_requested.is_set():
        server_thread.join()
        return

    if not started:
        print("[!] Failed to verify FastAPI server startup.")
        server.should_exit = True
        tunnel_service.stop_tunnel()
        server_thread.join()
        sys.exit(1)

    print("[✓] FastAPI server is healthy and responding.")

    if settings.CODE_SERVER_ENABLED:
        try:
            code_server_service.start()
            print(f"[OK] VS Code Web is ready at {local_url}/ide/")
        except Exception as exc:
            print(f"[!] VS Code Web could not start: {exc}")
            print("[*] Kaggle Cloud Drive will continue without the IDE.")
    else:
        print("[*] VS Code Web is disabled (ENABLE_CODE_SERVER=false).")

    public_url = None
    print(f"LOCAL_READY {local_url}", flush=True)
    if settings.ENABLE_TUNNEL:
        try:
            public_url = tunnel_service.start_tunnel(
                settings.PORT, origin_url=local_url
            )
            if shutdown_requested.is_set():
                tunnel_service.stop_tunnel()
                server_thread.join()
                return
            process_alive = tunnel_service.process and tunnel_service.process.poll() is None
            if tunnel_service.url_verified and process_alive:
                print(f"PUBLIC_READY {public_url}", flush=True)
            elif process_alive:
                print("TUNNEL_RUNNING (public URL not verified)", flush=True)
                if public_url:
                    print(f"TUNNEL_URL_CONFIGURED {public_url}", flush=True)
            else:
                tunnel_service.stop_tunnel()
                public_url = None
                print("LOCAL_ONLY", flush=True)
        except Exception as e:
            tunnel_service.stop_tunnel()
            if shutdown_requested.is_set():
                server_thread.join()
                return
            print(f"[!] Cloudflare Tunnel error: {e}")
            print(f"[*] Continuing in local-only mode: {local_url}")
            print("LOCAL_ONLY", flush=True)
    else:
        print("LOCAL_ONLY", flush=True)

    if shutdown_requested.is_set():
        server_thread.join()
        return

    print_banner(
        public_url=public_url,
        username=settings.USERNAME,
        password=settings.PASSWORD,
        root_dir=settings.ROOT_DIR,
        lang=settings.DEFAULT_LANG,
        tunnel_active=bool(tunnel_service.process and tunnel_service.process.poll() is None),
    )

    # Keep the main thread alive until Uvicorn completes lifespan cleanup.
    tunnel_issue_pattern = re.compile(r"\b(ERR|FTL|WRN)\b|error|failed", re.IGNORECASE)
    tunnel_exit_reported = False
    try:
        # Stream cloudflared output or idle wait
        while server_thread.is_alive():
            if tunnel_service.process:
                line = tunnel_service.read_output(timeout=1)
                if line and tunnel_issue_pattern.search(line):
                    print(f"[Cloudflare] {line}", flush=True)
                exit_code = tunnel_service.process.poll()
                if exit_code is not None and not tunnel_exit_reported and not shutdown_requested.is_set():
                    tunnel_exit_reported = True
                    while True:
                        trailing = tunnel_service.read_output(timeout=0.05)
                        if trailing is None:
                            break
                        if trailing:
                            print(f"[Cloudflare] {trailing}", flush=True)
                    print(f"[!] Cloudflare Tunnel exited unexpectedly (exit code: {exit_code}).", flush=True)
            else:
                time.sleep(1)
    except KeyboardInterrupt:
        handle_shutdown(None, None)
    finally:
        server_thread.join(timeout=10)


if __name__ == "__main__":
    main()
