from __future__ import annotations

import os
import threading
import time

import uvicorn


def run() -> None:
    try:
        import webview
    except ImportError as error:
        raise RuntimeError(
            "Desktop mode requires the optional dependency. Install OASIS with "
            "`py -m pip install -e \".[desktop]\"`."
        ) from error

    port = int(os.environ.get("OASIS_PORT", "8000"))
    server = uvicorn.Server(uvicorn.Config(
        "oasis.web:app",
        host="127.0.0.1",
        port=port,
        log_level=os.environ.get("OASIS_LOG_LEVEL", "warning"),
    ))
    server_thread = threading.Thread(target=server.run, name="oasis-web", daemon=True)
    server_thread.start()
    deadline = time.monotonic() + 20
    while server_thread.is_alive() and not server.started and time.monotonic() < deadline:
        time.sleep(0.1)
    if not server.started:
        server.should_exit = True
        server_thread.join(timeout=5)
        raise RuntimeError(f"OASIS web service did not start on 127.0.0.1:{port}.")

    try:
        webview.create_window(
            "OASIS · Test Automation Workspace",
            f"http://127.0.0.1:{port}",
            width=1440,
            height=940,
            min_size=(960, 680),
        )
        webview.start()
    finally:
        server.should_exit = True
        server_thread.join(timeout=10)


def main() -> None:
    run()


if __name__ == "__main__":
    main()
