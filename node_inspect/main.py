import sys
import os

# Ensure package root is in sys.path so it works without pip install
current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
if parent_dir not in sys.path:
    sys.path.insert(0, parent_dir)

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt

from node_inspect.ui.main_window import MainWindow


def main():
    # High DPI scaling support
    if hasattr(Qt.ApplicationAttribute, "AA_EnableHighDpiScaling"):
        QApplication.setAttribute(Qt.ApplicationAttribute.AA_EnableHighDpiScaling, True)
    # Set Windows AppUserModelID so taskbar displays application icon instead of default python.exe
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("NodeInspect.Viewer")
        except Exception:
            pass

    # Handle command-line arguments for server mode / stop
    args = sys.argv[1:]

    # 1. Check if user explicitly wants to stop running server
    if "--stop" in args:
        from node_inspect.core.ipc import stop_server
        if stop_server():
            print("NodeInspect server stopped.")
        else:
            print("No running NodeInspect server found.")
        sys.exit(0)

    is_server_mode = "--server" in args
    target_file = None
    for arg in args:
        if arg not in ("--server", "--daemon"):
            clean = arg.strip().strip('"').strip("'")
            if os.path.isfile(clean):
                target_file = clean
                break

    # 2. If not running in explicit server mode, check if a daemon server is already active
    # If active, delegate opening to it and exit immediately
    if not is_server_mode:
        from node_inspect.core.ipc import send_to_server
        if send_to_server(target_file):
            # Successfully sent to server, exit immediately
            sys.exit(0)
    else:
        # If starting in --server mode, check if a server is already running
        from node_inspect.core.ipc import is_server_running, send_to_server
        if is_server_running():
            if target_file:
                send_to_server(target_file)
            sys.exit(0)

    # 3. Otherwise, launch GUI / server
    app = QApplication(sys.argv)
    app.setApplicationName("NodeInspect")
    app.setOrganizationName("NodeInspect")

    from node_inspect.ui.app_icon import create_app_icon
    app_icon = create_app_icon()
    app.setWindowIcon(app_icon)

    # Ensure ~/.node-inspect/config.json exists immediately on startup
    from node_inspect.core.config import ConfigManager
    ConfigManager.ensure_config()

    if is_server_mode:
        from node_inspect.core.server import NodeInspectServer
        server = NodeInspectServer(app, app_icon, preload=True)
        if target_file:
            server.open_new_window(target_file)
        app.setQuitOnLastWindowClosed(False)
    else:
        # Standalone fallback window: do NOT create NodeInspectServer or overwrite server.json
        from node_inspect.core.server import force_foreground_window
        win = MainWindow()
        win.setWindowIcon(app_icon)
        force_foreground_window(win)
        if target_file and os.path.isfile(target_file):
            win.load_file(target_file)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
