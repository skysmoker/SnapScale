from __future__ import annotations

import ctypes
import sys

from PyQt6.QtGui import QIcon
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import QApplication

from app.paths import resource_path
from app.ui import SnapScaleWindow

INSTANCE_SERVER_NAME = "SnapScale.SingleInstance.v1"


def _set_windows_app_id() -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SnapScale.App")
        except Exception:
            pass


def _try_forward_to_existing(paths: list[str]) -> bool:
    import time

    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline:
        socket = QLocalSocket()
        socket.connectToServer(INSTANCE_SERVER_NAME)
        if socket.waitForConnected(200):
            if paths:
                payload = ("\n".join(paths)).encode("utf-8")
                socket.write(payload)
                socket.flush()
                socket.waitForBytesWritten(500)
            socket.disconnectFromServer()
            return True
        time.sleep(0.08)
    return False


def main() -> int:
    _set_windows_app_id()
    app = QApplication(sys.argv)
    app.setApplicationName("SnapScale")

    initial_paths = sys.argv[1:]
    if _try_forward_to_existing(initial_paths):
        return 0

    icon_path = resource_path("assets", "snapscale.ico")
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    window = SnapScaleWindow(initial_paths=initial_paths)

    server = QLocalServer(app)
    if not server.listen(INSTANCE_SERVER_NAME):
        QLocalServer.removeServer(INSTANCE_SERVER_NAME)
        server.listen(INSTANCE_SERVER_NAME)
    if server.isListening():
        def _handle_new_connection() -> None:
            conn = server.nextPendingConnection()
            if conn is None:
                return
            conn.waitForReadyRead(300)
            raw = bytes(conn.readAll()).decode("utf-8", errors="ignore")
            incoming = [line.strip() for line in raw.splitlines() if line.strip()]
            window.paths_received.emit(incoming)
            conn.close()

        server.newConnection.connect(_handle_new_connection)

    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
