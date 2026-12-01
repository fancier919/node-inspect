"""Client-Server IPC and daemon management for fast startup."""

import json
import os
import socket
import sys
from typing import List, Optional, Tuple

from node_inspect.core.config import ConfigManager, DEFAULT_SERVER_PORT

CONFIG_DIR = os.path.expanduser("~/.node-inspect")
SERVER_INFO_PATH = os.path.join(CONFIG_DIR, "server.json")


def _allow_set_foreground_window(server_pid: int) -> None:
    """Delegate Windows foreground window permission from client process to daemon server."""
    if sys.platform == "win32":
        try:
            import ctypes
            ASFW_ANY = -1
            # Grant to specific server PID if known, otherwise ASFW_ANY
            target_pid = int(server_pid) if server_pid > 0 else ASFW_ANY
            ctypes.windll.user32.AllowSetForegroundWindow(target_pid)
        except Exception:
            pass


def _get_candidate_endpoints() -> List[Tuple[int, int, bool]]:
    """Return candidate (port, pid, from_info_file) endpoints to try connecting to."""
    candidates: List[Tuple[int, int, bool]] = []
    seen_ports = set()

    if os.path.isfile(SERVER_INFO_PATH):
        try:
            with open(SERVER_INFO_PATH, "r", encoding="utf-8") as f:
                info = json.load(f)
            port = int(info.get("port", 0))
            pid = int(info.get("pid", 0))
            if port > 0:
                candidates.append((port, pid, True))
                seen_ports.add(port)
        except Exception:
            pass

    configured_port = ConfigManager.get_server_port()
    if configured_port > 0 and configured_port not in seen_ports:
        candidates.append((configured_port, 0, False))

    return candidates


def is_server_running(connect_timeout: float = 0.2) -> bool:
    """Check if an active NodeInspect daemon server is already listening."""
    for port, _, _ in _get_candidate_endpoints():
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(connect_timeout)
            sock.connect(("127.0.0.1", port))
            payload = {"action": "ping"}
            sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))
            resp = sock.recv(1024)
            sock.close()
            if resp.strip() == b"PONG":
                return True
        except Exception:
            pass
    return False


def send_to_server(file_path: Optional[str] = None, connect_timeout: float = 0.25, recv_timeout: float = 5.0) -> bool:
    """Send an open file request to the running daemon server.

    Returns:
        True if the message was successfully delivered and acknowledged by an active server,
        False otherwise.
    """
    for port, server_pid, from_info_file in _get_candidate_endpoints():
        sock = None
        try:
            _allow_set_foreground_window(server_pid)

            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(connect_timeout)
            sock.connect(("127.0.0.1", port))
            sock.settimeout(recv_timeout)

            payload = {
                "action": "open",
                "path": os.path.abspath(file_path) if file_path else "",
            }
            sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))
            resp = sock.recv(1024)
            sock.close()
            if resp.strip() == b"OK":
                # Give the server window a brief moment to complete foreground activation
                # while this client process is still alive
                import time
                time.sleep(0.08)
                return True
        except (ConnectionRefusedError, OSError) as e:
            if sock:
                try:
                    sock.close()
                except Exception:
                    pass
            # Only remove server.json if the port actively refused connection (not on recv timeout)
            if from_info_file and isinstance(e, ConnectionRefusedError):
                try:
                    if os.path.isfile(SERVER_INFO_PATH):
                        os.remove(SERVER_INFO_PATH)
                except Exception:
                    pass
        except Exception:
            if sock:
                try:
                    sock.close()
                except Exception:
                    pass

    return False


def stop_server(timeout: float = 2.0) -> bool:
    """Send shutdown command to running server."""
    for port, _, _ in _get_candidate_endpoints():
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(timeout)
            sock.connect(("127.0.0.1", port))

            payload = {"action": "stop"}
            sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))
            sock.recv(1024)
            sock.close()
            try:
                if os.path.isfile(SERVER_INFO_PATH):
                    os.remove(SERVER_INFO_PATH)
            except Exception:
                pass
            return True
        except Exception:
            if sock:
                try:
                    sock.close()
                except Exception:
                    pass

    try:
        if os.path.isfile(SERVER_INFO_PATH):
            os.remove(SERVER_INFO_PATH)
    except Exception:
        pass
    return False

