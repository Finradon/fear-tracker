#!/usr/bin/env python3
"""Serve the Fear overlays and /state on 127.0.0.1 (stdlib only).

When the table view is switched on (table.json in the state directory, written by
the extension's preferences or `set_fear.py --table on`), a second, read-only
listener serves table.html and /state to the local network, for a phone or tablet
on the table.

Usage: fear_server.py [--port N] [--state-dir DIR] [--verbose]
Environment: FEAR_PORT, FEAR_STATE_DIR
"""

import argparse
import ipaddress
import json
import os
import socket
import sys
import threading
import time
from functools import partial
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from fearstate import default_state, default_state_dir, read_state, read_table_config

HOST = "127.0.0.1"
TABLE_HOST = "0.0.0.0"
TABLE_PATHS = {"/table.html", "/state"}
TABLE_POLL_S = 1.0
TABLE_RETRY_S = 10.0
DEFAULT_PORT = 8765
OVERLAY_DIR = Path(__file__).resolve().parent.parent / "overlay"
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}


class FearHandler(SimpleHTTPRequestHandler):
    server_version = "FearOverlay/1.0"
    sys_version = ""
    index = "/overlay.html"

    def __init__(self, *args, state_dir: Path, verbose: bool, **kwargs):
        self.state_dir = state_dir
        self.verbose = verbose
        super().__init__(*args, **kwargs)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def do_GET(self):
        self._dispatch(head=False)

    def do_HEAD(self):
        self._dispatch(head=True)

    def _dispatch(self, head: bool):
        # Reject foreign Host headers (DNS rebinding from a web page).
        if not self._host_allowed(self.headers.get("Host") or ""):
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        url = urlsplit(self.path)
        path = url.path
        if not self._path_allowed(path):
            self.send_error(HTTPStatus.NOT_FOUND)
        elif path == "/state":
            self._send_state(head)
        elif path == "/":
            self.send_response(HTTPStatus.FOUND)
            # Keep the query, so /?theme=frost works like /table.html?theme=frost.
            self.send_header("Location", self.index + (f"?{url.query}" if url.query else ""))
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif self._escapes_root():
            self.send_error(HTTPStatus.NOT_FOUND)
        elif head:
            super().do_HEAD()
        else:
            super().do_GET()

    def _host_allowed(self, host_header: str) -> bool:
        return split_host(host_header) in ALLOWED_HOSTS

    def _path_allowed(self, path: str) -> bool:
        return True

    def _send_state(self, head: bool):
        state = read_state(self.state_dir) or default_state()
        body = json.dumps(state).encode()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def _escapes_root(self) -> bool:
        # The base class already drops '..' segments; additionally refuse
        # anything that resolves (e.g. via symlinks) outside overlay/.
        root = os.path.realpath(self.directory)
        resolved = os.path.realpath(self.translate_path(self.path))
        return resolved != root and not resolved.startswith(root + os.sep)

    def list_directory(self, path):
        self.send_error(HTTPStatus.NOT_FOUND)
        return None

    def log_message(self, format, *args):
        if self.verbose:
            super().log_message(format, *args)


def split_host(host_header: str) -> str:
    """'Host' header value without the port, lower-cased ('[::1]:80' -> '::1')."""
    host = host_header.strip().lower()
    if host.startswith("["):
        return host[1:].split("]", 1)[0]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


class TableHandler(FearHandler):
    """Read-only view for other devices on the network: table.html and /state only."""

    index = "/table.html"

    def _host_allowed(self, host_header: str) -> bool:
        # Players type an IP address or this machine's name. Refusing other names
        # keeps web pages from reading the state through DNS rebinding.
        host = split_host(host_header)
        try:
            ipaddress.ip_address(host)
            return True
        except ValueError:
            pass
        name = socket.gethostname().lower()
        return host in ALLOWED_HOSTS or host == name or host.startswith(name + ".")

    def _path_allowed(self, path: str) -> bool:
        return path == "/" or path in TABLE_PATHS


class TableSwitch:
    """Starts and stops the table-view listener to follow table.json."""

    def __init__(self, state_dir: Path, verbose: bool = False, host: str = TABLE_HOST):
        self.state_dir = state_dir
        self.verbose = verbose
        self.host = host
        self.server = None
        self.port = None
        self._failed = None  # (port, monotonic time) of the last failed bind
        self._stop = threading.Event()
        self._thread = None

    def sync(self) -> None:
        """Bring the listener in line with table.json once."""
        config = read_table_config(self.state_dir)
        want = config["port"] if config["enabled"] else None
        if want == self.port:
            return
        self._close()
        if want is None:
            print("Table view: off", flush=True)
            return
        if self._failed and self._failed[0] == want and \
                time.monotonic() - self._failed[1] < TABLE_RETRY_S:
            return
        try:
            server = make_server(want, self.state_dir, self.verbose,
                                 host=self.host, handler_class=TableHandler)
        except OSError as e:
            if not self._failed or self._failed[0] != want:
                print(f"Table view: cannot bind {self.host}:{want}: {e.strerror}",
                      file=sys.stderr, flush=True)
            self._failed = (want, time.monotonic())
            return
        self._failed = None
        self.server, self.port = server, want
        threading.Thread(target=server.serve_forever, daemon=True).start()
        shown = (lan_address() or "<this-ip>") if self.host == TABLE_HOST else self.host
        print(f"Table view: http://{shown}:{want}/", flush=True)

    def _close(self) -> None:
        if self.server:
            self.server.shutdown()
            self.server.server_close()
        self.server = self.port = None

    def start(self) -> None:
        def loop():
            while not self._stop.is_set():
                try:
                    self.sync()
                except Exception as e:  # keep watching whatever happens
                    print(f"Table view: {e}", file=sys.stderr, flush=True)
                self._stop.wait(TABLE_POLL_S)

        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join()
        self._close()


def lan_address() -> str | None:
    """This machine's address on the network that has the default route."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # UDP: picks a route, sends nothing
            return s.getsockname()[0]
    except OSError:
        return None


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int,
                        default=int(os.environ.get("FEAR_PORT", DEFAULT_PORT)),
                        help=f"port on {HOST} (default: $FEAR_PORT or {DEFAULT_PORT})")
    parser.add_argument("--state-dir", type=Path, default=default_state_dir(),
                        help="directory containing fear.json (default: ~/.config/fear-tracker)")
    parser.add_argument("--no-table", action="store_true",
                        help="never start the table view, whatever table.json says")
    parser.add_argument("-v", "--verbose", action="store_true", help="log every request")
    return parser.parse_args(argv)


def make_server(port: int, state_dir: Path, verbose: bool = False, host: str = HOST,
                handler_class=FearHandler) -> ThreadingHTTPServer:
    handler = partial(handler_class, directory=str(OVERLAY_DIR),
                      state_dir=state_dir, verbose=verbose)
    return ThreadingHTTPServer((host, port), handler)


def main(argv=None):
    args = parse_args(argv)
    try:
        server = make_server(args.port, args.state_dir.expanduser(), args.verbose)
    except OSError as e:
        sys.exit(f"fear_server: cannot bind {HOST}:{args.port}: {e.strerror}")
    host, port = server.server_address[:2]
    print(f"Fear overlay: http://{host}:{port}/overlay.html  (state: {args.state_dir})",
          flush=True)
    table = None
    if not args.no_table:
        table = TableSwitch(args.state_dir.expanduser(), args.verbose)
        table.start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if table:
            table.stop()
        server.server_close()


if __name__ == "__main__":
    main()
