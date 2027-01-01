"""The local web server behind the window. It listens on 127.0.0.1 only, on a random port,
and answers only requests that carry the secret token made at start-up, so no other
program or web page on the PC can drive the manager.
"""

import hmac
import json
import mimetypes
import os
import queue
import secrets
import select
import socket
import threading
import time
import traceback
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import dialogs, util
from .installer import OpError

# The window may only load what the manager itself serves, plus pictures (mod pages keep theirs on https).
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https:; "
       "font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
MAX_JSON = 4 << 20
MAX_IMAGE = 12 << 20
TYPES = {
    ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
    ".gif": "image/gif", ".ico": "image/x-icon", ".woff2": "font/woff2", ".json": "application/json", ".txt": "text/plain; charset=utf-8",
}


class Server:
    def __init__(self, app, ui_dir, port=0, token=None, log=None, auto_exit=True):
        self.app = app
        self.ui_dir = ui_dir
        self.token = token or secrets.token_urlsafe(24)
        self.log = log or (lambda *a: None)
        self.auto_exit = auto_exit
        self.clients = {}           # id -> queue of events
        self.clients_lock = threading.Lock()
        self.ever_connected = False
        self.last_client_seen = time.time()
        self.started = time.time()
        self.done = threading.Event()
        self.uploads_dir = os.path.join(app.library.tmp_dir, "uploads")
        util.remove_tree(self.uploads_dir)
        handler = self._make_handler()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.origins = {"http://127.0.0.1:%d" % self.port, "http://localhost:%d" % self.port}
        self.hosts = {"127.0.0.1:%d" % self.port, "localhost:%d" % self.port}
        app.listeners.append(self.broadcast)

    @property
    def url(self):
        return "http://127.0.0.1:%d/?t=%s" % (self.port, self.token)

    def serve(self):
        threading.Thread(target=self.httpd.serve_forever, name="http", daemon=True).start()
        threading.Thread(target=self._watchdog, name="watchdog", daemon=True).start()

    def shutdown(self):
        self.done.set()
        try:
            self.httpd.shutdown()
        except Exception:
            pass

    def broadcast(self, event):
        with self.clients_lock:
            for q in self.clients.values():
                try:
                    q.put_nowait(event)
                except queue.Full:
                    pass

    def _watchdog(self):
        """Close the program when its window is gone."""
        while not self.done.wait(2.0):
            if not self.auto_exit:
                continue
            with self.clients_lock:
                connected = bool(self.clients)
            now = time.time()
            if connected:
                self.last_client_seen = now
            elif self.ever_connected and now - self.last_client_seen > 8:
                self.log("window closed: shutting down")
                self.shutdown()
            elif not self.ever_connected and now - self.started > 180:
                self.log("no window ever connected: shutting down")
                self.shutdown()

    # ------------------------------------------------------------------ requests

    def _make_handler(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            server_version = "MMR"
            sys_version = ""

            def log_message(self, fmt, *args):      # keep the console quiet
                return

            # -- helpers ---------------------------------------------------------

            def _send(self, code, body=b"", ctype="application/json", extra=None):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                for key, value in (extra or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                if body and self.command != "HEAD":
                    self.wfile.write(body)

            def _json(self, value, code=200):
                self._send(code, json.dumps(value, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

            def _error(self, message, code=400):
                self._json({"error": message}, code)

            def _allowed(self, query):
                if self.headers.get("Host", "") not in server.hosts:
                    return False
                origin = self.headers.get("Origin")
                if origin and origin not in server.origins:
                    return False
                given = self.headers.get("X-MMR-Token") or (query.get("t") or [""])[0]
                return hmac.compare_digest(given.encode("utf-8"), server.token.encode("utf-8"))

            def _body(self, limit):
                length = int(self.headers.get("Content-Length") or 0)
                if length < 0 or length > limit:
                    raise OpError("That is too much data.")
                return self.rfile.read(length) if length else b""

            # -- GET -------------------------------------------------------------

            def do_GET(self):
                parsed = urllib.parse.urlsplit(self.path)
                query = urllib.parse.parse_qs(parsed.query)
                path = urllib.parse.unquote(parsed.path)
                try:
                    if self.headers.get("Host", "") not in server.hosts:
                        return self._send(403, b"forbidden", "text/plain")
                    if path == "/":
                        if not self._allowed(query):
                            return self._send(403, b"This page belongs to Mod Manager Remastered. Start it from its own shortcut.", "text/plain")
                        with open(os.path.join(server.ui_dir, "index.html"), "rb") as f:
                            html = f.read().replace(b"{{TOKEN}}", server.token.encode("ascii"))
                        return self._send(200, html, TYPES[".html"], {"Content-Security-Policy": CSP, "Referrer-Policy": "no-referrer",
                                                                      "X-Frame-Options": "DENY"})
                    if path.startswith("/ui/"):
                        return self._static(server.ui_dir, path[4:], cache=False)
                    if not self._allowed(query):
                        return self._error("Not allowed.", 403)
                    if path.startswith("/cover/"):
                        return self._static(server.app.library.covers_dir, path[7:], cache=True)
                    if path == "/api/state":
                        return self._json(server.app.snapshot())
                    if path == "/api/events":
                        return self._events()
                    if path == "/api/item":
                        return self._json(server.app.item_details((query.get("id") or [""])[0]))
                    return self._error("Unknown address.", 404)
                except OpError as exc:
                    self._error(str(exc))
                except (BrokenPipeError, ConnectionError):
                    pass
                except Exception:
                    server.log("GET %s failed:\n%s" % (path, traceback.format_exc()))
                    try:
                        self._error("Something unexpected went wrong. Details are in the log (Settings > Open data folder).", 500)
                    except Exception:
                        pass

            def do_HEAD(self):
                self.do_GET()

            def _static(self, root, rel, cache):
                parts = util.rel_parts(rel)
                if parts is None:
                    return self._send(404, b"", "text/plain")
                full = os.path.join(root, *parts)
                if not util.is_inside(full, root) or not os.path.isfile(full):
                    return self._send(404, b"", "text/plain")
                ext = os.path.splitext(full)[1].casefold()
                ctype = TYPES.get(ext) or mimetypes.guess_type(full)[0] or "application/octet-stream"
                with open(full, "rb") as f:
                    data = f.read()
                extra = {"Cache-Control": "private, max-age=86400"} if cache else None
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Cache-Control", (extra or {}).get("Cache-Control", "no-store"))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)

            def _events(self):
                """Server-sent events: the window's live line to the manager."""
                client = uuid.uuid4().hex
                q = queue.Queue(maxsize=200)
                with server.clients_lock:
                    server.clients[client] = q
                    server.ever_connected = True
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Accel-Buffering", "no")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                self.close_connection = True
                try:
                    self.wfile.write(b"retry: 1500\n\n")
                    self.wfile.flush()
                    idle = 0
                    while not server.done.is_set():
                        try:
                            event = q.get(timeout=2)
                            payload = "data: %s\n\n" % json.dumps(event, ensure_ascii=False)
                            idle = 0
                        except queue.Empty:
                            # The window never sends anything on this line, so "readable" means it was closed.
                            # Noticing that at once lets the manager shut down seconds after its window.
                            if select.select([self.connection], [], [], 0)[0]:
                                try:
                                    if not self.connection.recv(1, socket.MSG_PEEK):
                                        break
                                except OSError:
                                    break
                            idle += 1
                            if idle % 5:
                                continue
                            payload = ": keep-alive\n\n"
                        self.wfile.write(payload.encode("utf-8"))
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionError, OSError):
                    pass
                finally:
                    with server.clients_lock:
                        server.clients.pop(client, None)
                        server.last_client_seen = time.time()

            # -- POST ------------------------------------------------------------

            def do_POST(self):
                parsed = urllib.parse.urlsplit(self.path)
                query = urllib.parse.parse_qs(parsed.query)
                path = parsed.path
                try:
                    if not self._allowed(query):
                        self.close_connection = True
                        return self._error("Not allowed.", 403)
                    if path == "/api/upload":
                        return self._json(self._upload(query))
                    if path == "/api/item/cover":
                        data = self._body(MAX_IMAGE)
                        server.app.set_cover((query.get("item") or [""])[0], data)
                        return self._json({"ok": True})
                    raw = self._body(MAX_JSON)
                    try:
                        body = json.loads(raw.decode("utf-8")) if raw else {}
                    except ValueError:
                        return self._error("Bad request.")
                    if not isinstance(body, dict):
                        return self._error("Bad request.")
                    result = server.dispatch(path, body)
                    self._json(result if result is not None else {"ok": True})
                except OpError as exc:
                    self.close_connection = True        # the request body may not have been read to its end
                    self._error(str(exc))
                except (BrokenPipeError, ConnectionError):
                    pass
                except Exception:
                    self.close_connection = True
                    server.log("POST %s failed:\n%s" % (path, traceback.format_exc()))
                    try:
                        self._error("Something unexpected went wrong. Details are in the log (Settings > Open data folder).", 500)
                    except Exception:
                        pass

            def _upload(self, query):
                """A file dropped onto the window arrives here and is saved next to the manager's data."""
                name = os.path.basename((query.get("name") or ["download.zip"])[0].replace("\\", "/"))
                if not util.safe_name(name):
                    name = "download" + os.path.splitext(name)[1][:5]
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0:
                    raise OpError("The file was empty.")
                folder = os.path.join(server.uploads_dir, uuid.uuid4().hex[:10])
                os.makedirs(folder, exist_ok=True)
                target = os.path.join(folder, name)
                remaining = length
                try:
                    with open(target, "wb") as out:
                        while remaining > 0:
                            block = self.rfile.read(min(4 << 20, remaining))
                            if not block:
                                raise OpError("The upload was cut short.")
                            out.write(block)
                            remaining -= len(block)
                except OSError as exc:
                    util.remove_tree(folder)
                    raise OpError("The file could not be saved: %s" % (exc.strerror or exc))
                return {"path": target}

        return Handler

    # ------------------------------------------------------------------- actions

    def _drop_upload(self, source):
        if source and util.is_inside(source, self.uploads_dir):
            util.remove_tree(os.path.dirname(source))

    def dispatch(self, path, body):
        app = self.app
        if path == "/api/scan":
            added, removed = app.rescan("manual")
            return {"added": added, "removed": removed}
        if path == "/api/game":
            if body.get("search"):
                from . import game as game_mod
                app.candidates = game_mod.find_games()
                return {"candidates": app.candidates}
            app.set_game(str(body.get("path") or ""))
            return {"ok": True}
        if path == "/api/pick":
            kind = str(body.get("kind") or "archive")
            start = ""
            if app.game is not None:
                start = {"folder": app.game.root, "exe": app.game.root}.get(kind, "")
            return dialogs.pick(kind, str(body.get("title") or ""), start)
        if path == "/api/toggle":
            return app.toggle([str(i) for i in body.get("items") or []], bool(body.get("on")))
        if path == "/api/uninstall":
            return app.uninstall([str(i) for i in body.get("items") or []])
        if path == "/api/order":
            app.set_order([str(n) for n in body.get("names") or []], clear=bool(body.get("clear")))
            return {"ok": True}
        if path == "/api/priority":
            value = body.get("priority")
            try:
                value = None if value in (None, "") else int(value)
            except (TypeError, ValueError):
                raise OpError("A priority is a whole number.")
            app.set_priority(str(body.get("name") or ""), value)
            return {"ok": True}
        if path == "/api/install/analyze":
            source = str(body.get("path") or "")
            try:
                return app.analyze(source)
            except OpError:
                self._drop_upload(source)
                raise
        if path == "/api/install/commit":
            plan_id = str(body.get("plan") or "")
            source = (app.ops.plans.get(plan_id) or {}).get("source") if app.ops else None
            try:
                return app.commit(plan_id, [str(k) for k in body.get("selected") or []],
                                  bool(body.get("bindings", True)), bool(body.get("priorities", True)),
                                  bool(body.get("then_remove")))
            finally:
                if app.ops and plan_id not in app.ops.plans:
                    self._drop_upload(source)
        if path == "/api/install/cancel":
            plan_id = str(body.get("plan") or "")
            source = (app.ops.plans.get(plan_id) or {}).get("source") if app.ops else None
            app.cancel_plan(plan_id)
            self._drop_upload(source)
            return {"ok": True}
        if path == "/api/trash/restore":
            return app.restore(str(body.get("id") or ""))
        if path == "/api/trash/purge":
            app.purge(str(body["id"]) if body.get("id") else None)
            return {"ok": True}
        if path == "/api/fix":
            return app.fix(str(body.get("key") or ""), alt=bool(body.get("alt")))
        if path == "/api/solve_all":
            return app.solve_all(errors_only=bool(body.get("errors")))
        if path == "/api/merger":
            return app.open_merger()
        if path == "/api/updates/check":
            app.check_updates()
            return {"ok": True}
        if path == "/api/item/skip_update":
            app.skip_update(str(body.get("item") or ""), str(body.get("mark") or ""))
            return {"ok": True}
        if path == "/api/update/dismiss":
            app.dismiss_update()
            return {"ok": True}
        if path == "/api/crash/refresh":
            app.refresh_crashes(wait=True)
            return {"ok": True}
        if path == "/api/crash/seen":
            app.crash_seen()
            return {"ok": True}
        if path == "/api/crash/report":
            return {"text": app.crash_report()}
        if path == "/api/crash/package":
            return {"path": app.crash_package()}
        if path == "/api/hunt/start":
            app.hunt_start(body.get("addons") if isinstance(body.get("addons"), bool) else None)
            return {"ok": True}
        if path == "/api/hunt/answer":
            if not isinstance(body.get("crashed"), bool):
                raise OpError("Say whether the game crashed.")
            app.hunt_answer(body["crashed"])
            return {"ok": True}
        if path == "/api/hunt/stop":
            app.hunt_stop()
            return {"ok": True}
        if path == "/api/hunt/clear":
            app.hunt_clear()
            return {"ok": True}
        if path == "/api/dismiss":
            app.dismiss(str(body.get("key") or ""), bool(body.get("on", True)))
            return {"ok": True}
        if path == "/api/settings":
            return {"settings": app.update_settings(body)}
        if path == "/api/launch":
            return app.launch(force=bool(body.get("force")))
        if path == "/api/open":
            return {"message": app.open(str(body.get("what") or ""), body.get("item"), body.get("url"))}
        if path == "/api/item/seen":
            app.mark_seen([str(i) for i in body["items"]] if isinstance(body.get("items"), list) else None)
            return {"ok": True}
        if path == "/api/item/rename":
            app.rename(str(body.get("item") or ""), str(body.get("name") or ""))
            return {"ok": True}
        if path == "/api/item/search":
            return {"results": app.search_pages(str(body.get("item") or ""), body.get("query"))}
        if path == "/api/item/link":
            return {"page": app.link_page(str(body.get("item") or ""), body.get("page"))}
        if path == "/api/item/cover/clear":
            app.set_cover(str(body.get("item") or ""), None)
            return {"ok": True}
        if path == "/api/pages/refresh":
            app.refresh_pages()
            return {"ok": True}
        if path == "/api/shortcut":
            try:
                return {"path": dialogs.create_shortcut(app.app_dir)}
            except RuntimeError as exc:
                raise OpError(str(exc))
        if path == "/api/quit":
            threading.Timer(0.3, self.shutdown).start()
            return {"ok": True}
        raise OpError("Unknown request.")
