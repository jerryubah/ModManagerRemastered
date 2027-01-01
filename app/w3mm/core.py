"""The application itself: holds the chosen game, the latest scan and its findings, runs the
automatic re-scan, and offers every action the interface can ask for as one method each.
"""

import os
import threading
import time
import traceback

from . import (APP_NAME, VERSION, analysis, compat, covers, crash, game as game_mod, hunt, installer, scanner, scripts,
               updates, util)
from .installer import OpError
from .library import DEFAULT_SETTINGS

POLL_SECONDS = 3.0
CHECK_EVERY = 86400             # seconds between automatic looks for newer versions of the mods
GOOD_RUN_SECONDS = 300          # a run this long that ends without a crash counts as "the game worked"


class App:
    def __init__(self, library, app_dir=None, log=None):
        self.library = library
        self.app_dir = app_dir
        self.log = log or (lambda *a: None)
        self.lock = threading.RLock()           # one scan or change at a time
        self.game = None
        self.ops = None
        self.scan = None
        self.findings = []
        self.game_index = scripts.GameIndex()
        self.listeners = []                     # callables taking an event dict
        self.revision = 0
        self.candidates = []
        self.last_scan_ms = 0
        self.busy_text = ""
        self.covers = covers.Covers(library, self._covers_changed, self._updates_checked)
        self._stop = threading.Event()
        self._running = False
        self._writable = True
        self._last_signature = None
        self._pending_signature = None
        self._watcher = None
        self.decls = compat.GameDecls()
        self._crashes = []              # what is known about the game's crashes, newest first
        self._crash_info = None
        self._crash_lock = threading.Lock()
        self._events_checked = False
        self._addons = []
        self._session = None            # the game run that is going on, as far as the manager knows
        self._last_track = 0.0
        self._kept = None

    # ------------------------------------------------------------------- start up

    def start(self, game_path=None):
        path = game_path or self.library.settings.get("game") or ""
        root = game_mod.game_root_of(path) if path else None
        if not root:
            self.candidates = game_mod.find_games()
            if len(self.candidates) == 1 or (self.candidates and not self.library.settings.get("onboarded")):
                root = self.candidates[0]
        if root:
            self.set_game(root, announce=False)
        self._watcher = threading.Thread(target=self._watch, name="watcher", daemon=True)
        self._watcher.start()

    def stop(self):
        self._stop.set()
        self.library.save_if_dirty()

    def set_game(self, path, announce=True):
        root = game_mod.game_root_of(path)
        if not root:
            raise OpError("That is not a Witcher 3 game folder. Pick the folder that holds \"bin\" and \"content\", "
                          "or the witcher3.exe inside it.")
        with self.lock:
            self.game = game_mod.Game(root, self.library.settings.get("docs") or None)
            self.ops = installer.Ops(self.game, self.library, self.app_dir)
            self.library.settings["game"] = root
            self.library.settings["onboarded"] = True
            self.library.save()
            self.game_index = scripts.GameIndex()
            self.decls = compat.GameDecls()
            self._crashes, self._crash_info, self._session, self._kept = [], None, None, None
            try:
                self.ops.clean_tmp()
            except OSError:
                pass
            self.rescan("game", announce=announce)
        self.refresh_crashes()

    # ------------------------------------------------------------------ scanning

    def rescan(self, reason="manual", announce=True):
        """Read the folders again and rebuild the list. Returns the names of mods that appeared and vanished."""
        if self.game is None:
            return [], []
        with self.lock:
            started = time.time()
            before = {i.id: self._display_name(i) for i in self.scan.items} if self.scan else None
            if self.game_index.empty or self.game_index.signature != (
                    scripts.scripts_signature(self.game.scripts_dir) if os.path.isdir(self.game.scripts_dir) else None):
                self.game_index = scripts.build_game_index(self.game.scripts_dir, self.library.cache_path("game_scripts.json"))
            if self.decls.empty or self.decls.signature != self.game_index.signature:
                self.decls = compat.build_game_decls(self.game.scripts_dir, self.library.cache_path("game_decls.json"))
            scan = scanner.scan(self.game, self.library)
            running = game_mod.is_running()
            writable = self.game.writable()
            findings = analysis.analyze(scan, self.game_index, self.library, running=running, writable=writable,
                                        decls=self.decls)
            self._addons = crash.addon_files(self.game)
            self._crash_info = None
            self._note_game_version()
            self._keep_originals(scan)
            self.scan, self.findings = scan, findings
            self._running, self._writable = running, writable

            present = {i.id for i in scan.items}
            first_run = not self.library.baseline_done
            for item in scan.items:
                record = self.library.item(item.id)
                if first_run:
                    record["seen"] = True          # everything already there on first start is not "new"
                    born = [util.created(part.path) for part in item.mods + item.dlcs]
                    if any(born):                  # when its folder was made, not when the manager first ran
                        record["first_seen"] = min(b for b in born if b)
            self.library.baseline_done = True
            self.library.forget_missing(present)
            # drop install records whose files are all gone (the mod was deleted by hand)
            for pid in list(self.library.packages):
                if "p:" + pid not in present:
                    del self.library.packages[pid]
            self.library.save()

            added, removed = [], []
            if before is not None:
                now = {i.id: self._display_name(i) for i in scan.items}
                added = [now[i] for i in now if i not in before]
                removed = [before[i] for i in before if i not in now]
            self._last_signature = scanner.quick_signature(self.game)
            self._pending_signature = None
            self.revision += 1
            self.last_scan_ms = int((time.time() - started) * 1000)
            self.covers.request(self._cover_jobs(scan))
        if announce:
            self.emit({"type": "state", "reason": reason, "added": added, "removed": removed})
        return added, removed

    def _watch(self):
        """Notice changes made outside the manager (a mod copied in by hand) and re-scan once they settle."""
        while not self._stop.wait(POLL_SECONDS):
            if self.game is None:
                continue
            try:
                self._track_game()
            except Exception:
                self.log("watching the game failed:\n" + traceback.format_exc())
            try:
                self._daily_check()
            except Exception:
                self.log("looking for updates failed:\n" + traceback.format_exc())
            if not self.library.settings.get("auto_scan", True):
                continue
            if not self.lock.acquire(blocking=False):
                continue                    # an install or scan is running; look again next round
            try:
                signature = scanner.quick_signature(self.game)
                if signature == self._last_signature:
                    self._pending_signature = None
                    continue
                if signature != self._pending_signature:
                    self._pending_signature = signature     # still changing (a copy in progress): wait
                    continue
            except Exception:
                self.log("watch failed:\n" + traceback.format_exc())
                continue
            finally:
                self.lock.release()
            try:
                self.rescan("auto")
            except Exception:
                self.log("auto scan failed:\n" + traceback.format_exc())

    # -------------------------------------------------------------------- events

    def emit(self, event):
        event.setdefault("revision", self.revision)
        for listener in list(self.listeners):
            try:
                listener(event)
            except Exception:
                pass

    def progress(self, text, fraction=None):
        self.busy_text = text or ""
        self.emit({"type": "progress", "text": text, "fraction": fraction})

    def _covers_changed(self):
        self.revision += 1
        self.emit({"type": "meta"})

    # ------------------------------------------------------------------- updates of mods

    def check_updates(self):
        """Ask Nexus Mods now for the files on every linked page, whatever was remembered from before."""
        self._need_game()
        if not self.library.settings.get("online"):
            raise OpError("Looking mods up on Nexus Mods is switched off in Settings, so updates cannot be checked.")
        self.covers.request_check([i.id for i in self.scan.items], manual=True)

    def _daily_check(self):
        """The same once a day, and in between only for pages whose files are not known yet (a new mod)."""
        settings, status = self.library.settings, self.covers.status()
        if self.scan is None or not settings.get("online") or not settings.get("update_check") \
                or status["busy"] or status["pending"] or status["checking"] or status["offline"]:
            return
        items = [i.id for i in self.scan.items]
        if time.time() - status["checked"] >= CHECK_EVERY:
            self.covers.request_check(items)
            return
        fresh = []
        for item_id in items:
            record = self.library.peek(item_id)
            nexus = covers.trusted(record.get("nexus")) if not record.get("nexus_dismissed") else None
            if nexus and str(nexus["id"]) not in self.covers.files:
                fresh.append(item_id)
        if fresh:
            self.covers.request_check(fresh, full=False)

    def _updates_checked(self, manual, error):
        if error:
            self.log("looking for updates failed: " + error)
        self.revision += 1
        self.emit({"type": "updates", "manual": manual, "error": error})

    def _update_json(self, item, nexus, package, version):
        """What is known about a newer version of one mod: {'state': 'update' | 'skipped' | 'current' | 'unknown', ...}."""
        if item.kind != "local" or not nexus or any(f.merged for f in item.mods):
            return {"state": "unknown"}
        files = self.covers.files.get(str(nexus["id"]))
        if files is None or nexus.get("status") not in (None, "", "published"):
            return {"state": "unknown"}
        uploads = []
        if self._link_fits(nexus, package):
            uploads = [nexus["file_id"]] if nexus.get("file_id") else nexus.get("uploads") or []
        labels = [installer.parse_nexus_filename((package or {}).get("source") or "")[0], (package or {}).get("name"), item.folder_name]
        state, newer, installed = updates.find(files, uploads, version, labels, nexus.get("version", ""),
                                    lambda name: covers.edition_bonus(name, self.game.edition))
        if newer is None:
            return {"state": state, "installed": installed}
        mark = "%s:%s" % (newer["id"], newer["version"])
        url = covers.PAGE % nexus["id"] + "?tab=files" + ("&file_id=%d" % newer["id"] if newer["id"] else "")
        return {"state": "skipped" if self.library.peek(item.id).get("skip_update") == mark else "update", "mark": mark,
                "version": newer["version"], "installed": installed, "file": newer["name"], "date": newer["date"], "url": url}

    @staticmethod
    def _link_fits(nexus, package):
        """False while the link still describes an earlier download than the one installed last."""
        md5 = (package or {}).get("md5")
        return not md5 or nexus.get("md5", md5) == md5

    def skip_update(self, item_id, mark):
        """Stop announcing one newer version of a mod ('' announces it again). The version after it is announced."""
        with self.lock:
            self._item(item_id)
            self.library.update_item(item_id, skip_update=mark or None)
            self.library.save()
            self.revision += 1

    # --------------------------------------------------------------------- names

    def _display_name(self, item):
        """The name shown for an item: the user's own, then the mod's own, then a page its files are on."""
        record = self.library.peek(item.id)
        if record.get("custom_name"):
            return record["custom_name"]
        if item.kind == "modio":
            return item.modio["name"]
        nexus = covers.trusted(record.get("nexus")) if not record.get("nexus_dismissed") else None
        if nexus and nexus.get("match") == "user" and nexus.get("name"):
            return nexus["name"]
        for folder in item.mods:
            info = folder.data.get("info") or {}
            if info.get("name") and info["name"].casefold() != (info.get("id") or "").casefold():
                return info["name"]
        if nexus and nexus.get("name"):
            return nexus["name"]
        if item.package:
            label = (self.library.packages.get(item.package) or {}).get("name")
            if label:
                return label
        for folder in item.mods:
            info = folder.data.get("info") or {}
            if info.get("name") and not info["name"].islower():
                return info["name"]
        return util.pretty_name(item.folder_name)

    def _cover_jobs(self, scan):
        return [self._cover_job(item) for item in scan.items]

    def _cover_job(self, item):
        """What the page finder needs to know about one item. The files decide; the rest says where to look."""
        record = self.library.peek(item.id)
        if item.kind == "modio":
            return {"item": item.id, "modio": item.modio}
        job = {"item": item.id, "names": [], "edition": self.game.edition, "hints": [],
               "folders": [{"name": f.name, "sample": f.data.get("sample") or [], "files": f.data["files"], "size": f.data["size"],
                            "path": f.path}
                           for f in (item.mods + item.dlcs)[:3]]}
        if any(f.merged for f in item.mods):
            job["local_only"] = True
        package = self.library.packages.get(item.package) if item.package else None
        if package:
            if package.get("nexus_id"):
                job["hints"].append([int(package["nexus_id"]), "install"])
            if package.get("md5"):
                job["md5"] = package["md5"]
        for folder in item.mods + item.dlcs:
            for number in folder.data.get("nexus_ids") or []:
                if int(number) not in [h[0] for h in job["hints"]]:
                    job["hints"].append([int(number), "readme"])
        job["hints"] = job["hints"][:6]
        names = []
        if record.get("custom_name"):
            names.append(record["custom_name"])
        for folder in item.mods:
            info = folder.data.get("info") or {}
            if info.get("name"):
                names.append(info["name"])
        if package and package.get("name"):
            names.append(package["name"])
        names.append(util.pretty_name(item.folder_name))
        for name in names:
            if name and name.casefold() not in [n.casefold() for n in job["names"]]:
                job["names"].append(name)
        return job

    # ------------------------------------------------------------------ snapshot

    def snapshot(self):
        """Everything the interface shows, as plain data."""
        with self.lock:
            base = {
                "app": {"name": APP_NAME, "version": VERSION},
                "revision": self.revision, "settings": dict(self.library.settings),
                "candidates": self.candidates, "online": self.covers.status(),
            }
            if self.game is None or self.scan is None:
                base.update({"game": None, "items": [], "findings": [], "order": [], "trash": [], "summary": {}})
                return base
            scan = self.scan
            issues = {}
            for finding in self.findings:
                if finding.key in self.library.dismissed:
                    continue                # handled: no badge on the mod any more
                for item_id in finding.mods:
                    issues.setdefault(item_id, {"error": 0, "warning": 0, "info": 0})[finding.severity] += 1
            items = [self._item_json(item, issues.get(item.id)) for item in scan.items]
            findings = []
            for finding in self.findings:
                data = finding.to_json()
                data["dismissed"] = finding.key in self.library.dismissed
                findings.append(data)
            order = []
            for folder in scan.mod_folders:
                order.append({
                    "name": folder.name, "disk": folder.disk_name, "item": folder.item.id if folder.item else None,
                    "title": self._display_name(folder.item) if folder.item else folder.name,
                    "modio": folder.modio_id is not None, "enabled": folder.enabled, "priority": folder.priority,
                    "order": folder.order, "valid": folder.valid_name,
                })
            visible = [f for f in findings if not f["dismissed"]]
            base.update({
                "game": dict(self.game.describe(), running=self._running, writable=self._writable,
                             switches=scan.switches, modio_root=scan.modio["root"],
                             label=game_mod.version_label(self.game.version()),
                             has_mods_settings=scan.settings.exists if scan.settings else False),
                "items": items, "findings": findings, "order": order, "trash": self.ops.list_trash(),
                "crash": self.crash_info(items), "update": self._update_notice(),
                "summary": {
                    "total": len(items),
                    "enabled": sum(1 for i in items if i["enabled"] is True),
                    "disabled": sum(1 for i in items if i["enabled"] is not True),
                    "new": sum(1 for i in items if i["new"]),
                    "modio": sum(1 for i in items if i["kind"] == "modio"),
                    "updates": sum(1 for i in items if i["update"]["state"] == "update"),
                    "unchecked": sum(1 for i in items if i["kind"] == "local" and i["type"] != "merged" and i["update"]["state"] == "unknown"),
                    "errors": sum(1 for f in visible if f["severity"] == "error"),
                    "warnings": sum(1 for f in visible if f["severity"] == "warning"),
                    "notes": sum(1 for f in visible if f["severity"] == "info"),
                    "scan_ms": self.last_scan_ms, "scanned": scan.time,
                    "size": sum(i["stats"]["size"] for i in items),
                },
            })
            return base

    def _item_json(self, item, issues):
        record = self.library.peek(item.id)
        nexus = covers.trusted(record.get("nexus")) if not record.get("nexus_dismissed") else None
        package = self.library.packages.get(item.package) if item.package else None
        stats = {"files": 0, "size": 0, "scripts": 0, "overrides": 0, "annotations": 0, "bundles": 0, "bundle_files": 0,
                 "strings": 0, "blobs": 0, "caches": 0, "menus": len(item.menus), "dlcs": len(item.dlcs)}
        modified = 0.0
        created = 0.0
        info_first = {}
        for part in item.mods + item.dlcs:
            data = part.data
            born = util.created(part.path)
            if born:
                created = born if not created else min(created, born)
            stats["files"] += data["files"]
            stats["size"] += data["size"]
            stats["scripts"] += len(data["scripts"])
            stats["bundles"] += len(data["bundles"])
            stats["bundle_files"] += len(data["bundle_files"])
            stats["strings"] += len(data["strings"])
            stats["blobs"] += data["blobs"]
            stats["caches"] += len(data["caches"])
            stats["annotations"] += len((data.get("script") or {}).get("annotations") or [])
            stats["overrides"] += sum(1 for r in data["scripts"] if r in self.game_index.files)
            modified = max(modified, data["mtime"])
            if not info_first and data.get("info"):
                info_first = data["info"]
        states = [f.enabled for f in item.mods] + [d.enabled for d in item.dlcs]
        enabled = True if states and all(states) else False if not any(states) else "partial"
        if any(d.partial for d in item.dlcs):
            enabled = "partial"             # some of a DLC folder's files are disabled and some are not

        has_scripts = stats["scripts"] or stats["blobs"]
        has_assets = stats["bundle_files"] or stats["caches"]
        if any(f.merged for f in item.mods):
            mod_type = "merged"
        elif item.dlcs and (has_scripts or has_assets):
            mod_type = "content"
        elif has_scripts and has_assets:
            mod_type = "overhaul"
        elif has_scripts:
            mod_type = "scripts"
        elif stats["caches"] and not stats["bundle_files"]:
            mod_type = "textures"
        elif has_assets:
            mod_type = "assets"
        elif stats["strings"]:
            mod_type = "text"
        else:
            mod_type = "other"

        cover, cover_kind = None, None
        if record.get("custom_cover") and os.path.isfile(self.covers.cover_path(record["custom_cover"])):
            cover, cover_kind = record["custom_cover"], "custom"
        elif record.get("cover") and os.path.isfile(self.covers.cover_path(record["cover"])) and (
                item.kind == "modio" or (nexus and record["cover"].startswith("nx-%d." % nexus["id"]))):
            cover, cover_kind = record["cover"], "modio" if item.kind == "modio" else "nexus"
        if cover:
            try:
                cover = "%s?v=%d" % (cover, int(os.path.getmtime(self.covers.cover_path(cover.split("?")[0]))))
            except OSError:
                cover = None

        page = None
        summary = ""
        version = (package or {}).get("version") or info_first.get("version") or ""
        author = info_first.get("author") or ""
        category = ""
        if item.kind == "modio":
            mod = item.modio
            page = {"source": "mod.io", "url": mod["url"], "name": mod["name"], "match": "modio", "id": mod["id"]}
            summary, version, author = mod["summary"], mod["version"] or version, mod["author"] or author
        elif nexus:
            page = {"source": "Nexus Mods", "url": covers.PAGE % nexus["id"], "name": nexus["name"], "match": nexus.get("match"),
                    "id": nexus["id"], "adult": nexus.get("adult", False), "score": nexus.get("score")}
            summary = nexus.get("summary", "")
            author = nexus.get("author") or author
            category = nexus.get("category", "")
            if nexus.get("file_version") and self._link_fits(nexus, package):
                version = nexus["file_version"]
        summary = summary or info_first.get("description") or ""

        update = self._update_json(item, nexus, package, version)
        version = update.get("installed") or version        # the page's own record of the file that is installed
        primary = item.primary
        return {
            "id": item.id, "kind": item.kind, "name": self._display_name(item), "folder": item.folder_name,
            "type": mod_type, "enabled": enabled,
            "priority": primary.priority if primary else None, "order": primary.order if primary else None,
            "folders": [{"name": f.name, "disk": f.disk_name, "enabled": f.enabled, "tilde": f.tilde,
                         "settings_off": not f.settings_enabled, "priority": f.priority, "order": f.order,
                         "valid": f.valid_name, "path": f.path} for f in item.mods],
            "dlcs": [{"name": d.name, "enabled": d.enabled, "path": d.path} for d in item.dlcs],
            "menus": [{"file": m["file"], "enabled": m["enabled"], "error": m["error"],
                       "pages": sorted({g["display"] for g in m["groups"] if g["display"]}),
                       "options": sum(len(g["vars"]) for g in m["groups"])} for m in item.menus],
            "bin": list((package or {}).get("bin", [])),
            "version": version, "author": author, "summary": summary, "category": category, "page": page,
            "update": update,
            "cover": cover, "cover_kind": cover_kind,
            "stats": stats, "modified": modified, "created": created,
            "added": record.get("first_seen", 0), "new": not record.get("seen", False),
            "source": "modio" if item.kind == "modio" else "manager" if item.package else "manual",
            "archive": (package or {}).get("source", ""),
            "custom_name": record.get("custom_name", ""),
            "issues": issues or {"error": 0, "warning": 0, "info": 0},
            "has_readme": bool((package or {}).get("readme") or any(p.data.get("readme") for p in item.mods + item.dlcs)),
            "has_keys": bool((package or {}).get("bindings") or any(p.data.get("bindings") for p in item.mods)),
        }

    def item_details(self, item_id):
        """The long parts of one mod, fetched only when its panel opens."""
        with self.lock:
            item = self._item(item_id)
            package = self.library.packages.get(item.package) if item.package else None
            readme = (package or {}).get("readme") or ""
            scripts_list, overrides, annotations, bundle_files, strings, deps = [], [], [], [], set(), []
            for part in item.mods + item.dlcs:
                data = part.data
                readme = readme or data.get("readme") or ""
                for rel in sorted(data["scripts"]):
                    scripts_list.append(rel)
                    if rel in self.game_index.files:
                        overrides.append(rel)
                for kind, target, name in (data.get("script") or {}).get("annotations") or []:
                    annotations.append("@%s %s" % (kind if kind in ("addMethod", "addField") else kind + "Method",
                                                   (target + "." if target else "") + name))
                bundle_files += [b[0] for b in data["bundle_files"]]
                strings |= set(data["strings"])
                deps += (data.get("info") or {}).get("dependencies") or []
            return {
                "id": item_id, "readme": readme[:6000], "scripts": scripts_list[:400], "scripts_total": len(scripts_list),
                "overrides": overrides[:200], "annotations": sorted(set(annotations))[:300],
                "bundle_files": sorted(bundle_files)[:300], "bundle_total": len(bundle_files),
                "languages": sorted(strings), "dependencies": deps,
                "findings": [f.to_json() for f in self.findings if item_id in f.mods],
            }

    # ------------------------------------------------------------------- actions

    def _item(self, item_id):
        item = self.scan.item_by_id(item_id) if self.scan else None
        if item is None:
            raise OpError("That mod is no longer in the list. The list was refreshed.")
        return item

    def _need_game(self):
        if self.game is None:
            raise OpError("Choose the game folder first.")

    def toggle(self, item_ids, on):
        self._need_game()
        with self.lock:
            soft, failed = [], []
            for item_id in item_ids:
                item = self._item(item_id)
                try:
                    soft += self.ops.set_enabled(item, on)["soft"]
                except OpError as exc:
                    failed.append("%s: %s" % (self._display_name(item), exc))
            self.rescan("toggle")
            if failed and len(failed) == len(item_ids):
                raise OpError(failed[0] if len(failed) == 1 else "\n".join(failed[:5]))
            return {"soft": soft, "failed": failed}

    def uninstall(self, item_ids):
        self._need_game()
        with self.lock:
            done, failed = [], []
            for item_id in item_ids:
                item = self._item(item_id)
                name = self._display_name(item)
                try:
                    self.ops.uninstall(item)
                    done.append(name)
                except OpError as exc:
                    failed.append("%s: %s" % (name, exc))
            self.rescan("uninstall")
            if failed and not done:
                raise OpError(failed[0] if len(failed) == 1 else "\n".join(failed[:5]))
            return {"removed": done, "failed": failed}

    def restore(self, trash_id):
        self._need_game()
        with self.lock:
            title = self.ops.restore_trash(trash_id)
            self.rescan("restore")
            return {"title": title}

    def purge(self, trash_id=None):
        self._need_game()
        with self.lock:
            self.ops.purge_trash(trash_id)
            self.emit({"type": "state", "reason": "trash", "added": [], "removed": []})

    def set_order(self, names=None, clear=False):
        self._need_game()
        with self.lock:
            if clear:
                self.ops.clear_order()
            else:
                self.ops.set_order(names or [])
            self.rescan("order")

    def set_priority(self, name, priority):
        self._need_game()
        with self.lock:
            self.ops.set_priority(name, priority)
            self.rescan("order")

    def analyze(self, path):
        self._need_game()
        with self.lock:
            try:
                plan = self.ops.analyze(path, self.progress)
            finally:
                self.progress("")
            return self._plan_json(plan)

    def _plan_json(self, plan):
        return {
            "id": plan["id"], "label": plan["label"], "source": plan["source"], "kind": plan["kind"],
            "components": [dict({k: v for k, v in c.items() if k != "entries"},
                                **({"entries": [e["target"] for e in c["entries"]]} if "entries" in c else {}))
                           for c in plan["components"]],
            "notes": plan["notes"], "bindings_count": plan["bindings_count"], "priorities": plan["priorities"],
            "nexus_id": plan.get("nexus_id"), "version": plan.get("version", ""), "inside_game": plan["inside_game"],
            "readme": plan.get("readme", "")[:3000],
        }

    def commit(self, plan_id, selected, bindings=True, priorities=True, then_remove=False):
        self._need_game()
        with self.lock:
            try:
                summary = self.ops.commit(plan_id, selected, bindings, priorities, then_remove, self.progress)
            finally:
                self.progress("")
            item_id = summary.get("item")
            self.rescan("install")
            if item_id and self.scan.item_by_id(item_id):
                self.library.update_item(item_id, seen=False)
                self.library.save()
            return summary

    def cancel_plan(self, plan_id):
        if self.ops:
            self.ops.discard(plan_id)

    def fix(self, key, alt=False):
        """Apply a finding's solution: the recommended one, or its second way out (alt)."""
        self._need_game()
        with self.lock:
            finding = next((f for f in self.findings if f.key == key), None)
            chosen = (finding.alt if alt else finding.fix) if finding is not None else None
            if not chosen:
                raise OpError("That problem is no longer in the list.")
            action, args = chosen["action"], chosen.get("args", {})
            result = {"action": action}
            if action == "enable_switches":
                self.ops.enable_switches()
                result["message"] = "Mods are switched on in the game's settings."
            elif action == "add_prefix":
                result["message"] = "Renamed to %s." % self.ops.add_prefix(args["folder"])
            elif action == "sync_item":
                self.ops.set_enabled(self._item(args["item"]), True)
                result["message"] = "All parts are enabled."
            elif action == "enable_item":
                self.ops.set_enabled(self._item(args["item"]), True)
                result["message"] = "Enabled."
            elif action == "fix_order":
                count = self.ops.fix_order(self.scan, args["pairs"])
                result["message"] = "Load order fixed: %d mods now have an explicit priority." % count
            elif action == "pin_first":
                self.ops.pin_first(self.scan, args["folder"])
                result["message"] = "%s now loads first." % args["folder"]
            elif action == "clean_settings":
                self.ops.clean_settings(args["names"])
                result["message"] = "Removed %d old entries from mods.settings." % len(args["names"])
            elif action == "apply_bindings":
                merged = self.ops.apply_bindings(self._item(args["item"]))
                result["message"] = "Added %d key line%s to input.settings." % (merged["added"], "" if merged["added"] == 1 else "s")
            elif action == "remove_menu":
                self.ops.remove_menu(args["file"])
                result["message"] = "Moved to the trash."
            elif action == "install_path":
                result["install"] = {"path": args["path"], "then_remove": bool(args.get("then_remove"))}
                return result           # the interface runs the normal install dialog for this path
            elif action == "open_merger":
                result.update(self.open_merger())
                return result
            elif action == "disable_items":
                names = []
                for item_id in args.get("items") or []:
                    item = self._item(item_id)
                    self.ops.set_enabled(item, False)
                    names.append(item.folder_name)
                result["message"] = "Switched off %s. Nothing was deleted." % ", ".join(names)
            elif action == "acknowledge":
                self.library.dismissed.add(key)
                self.library.save()
                result["message"] = "Marked as handled."
            elif action == "trash_folder":
                self.ops.trash_folder(args["folder"])
                result["message"] = "Moved %s to the trash." % args["folder"]
            elif action == "keep_order":
                names = [f.name for f in sorted(self.scan.local_folders(), key=lambda f: f.position or 0)]
                self.ops.set_order(names)
                result["message"] = "The order the game uses now is written into mods.settings."
            elif action == "open_url":
                self.open("url", url=args.get("url"))
                result["message"] = "Opened the page."
                return result
            elif action == "open_install":
                result["install"] = {"path": None, "then_remove": False}
                return result
            elif action == "rescan":
                result["message"] = "Checked again."
            else:
                raise OpError("This fix is not available.")
            self.rescan("fix")
            return result

    def solve_all(self, errors_only=False):
        """Apply the recommended solution of every problem and warning that needs no decision from the user
        (errors_only: only of what would stop the game). Returns what was done and what is left for the user."""
        self._need_game()
        done, left, tried = [], [], set()
        rank = {"auto": 0, "ack": 1, "off": 2}
        levels = (analysis.ERROR,) if errors_only else (analysis.ERROR, analysis.WARNING)
        with self.lock:
            for _ in range(80):
                todo = [f for f in self.findings
                        if f.severity in levels and f.key not in self.library.dismissed
                        and f.key not in tried and f.fix and f.fix.get("kind") in rank and f.key != "not_writable"]
                if not todo:
                    break
                # real repairs first, switching things off last: a repair often makes switching off unnecessary
                todo.sort(key=lambda f: rank[f.fix["kind"]])
                finding = todo[0]
                tried.add(finding.key)
                try:
                    result = self.fix(finding.key)
                    done.append({"title": finding.title, "message": result.get("message", "")})
                except OpError as exc:
                    left.append({"title": finding.title, "message": str(exc)})
            for finding in self.findings:
                if finding.severity in levels and finding.key not in self.library.dismissed \
                        and finding.key not in tried:
                    left.append({"title": finding.title, "message": finding.fix.get("explain", "") if finding.fix else ""})
        return {"done": done, "left": left}

    def dismiss(self, key, on=True):
        with self.lock:
            if on:
                self.library.dismissed.add(key)
            else:
                self.library.dismissed.discard(key)
            self.library.save()
            self.revision += 1

    def update_settings(self, changes):
        with self.lock:
            rescan = False
            for key, value in changes.items():
                if key not in DEFAULT_SETTINGS or key == "game":
                    continue
                if isinstance(DEFAULT_SETTINGS[key], bool):
                    value = bool(value)
                elif not isinstance(value, str):
                    continue
                if key == "docs" and value != self.library.settings.get("docs"):
                    if value and not os.path.isdir(value):
                        raise OpError("That folder does not exist.")
                    rescan = True
                self.library.settings[key] = value
            self.library.save()
            if rescan and self.game is not None:
                self.set_game(self.game.root)
            elif "online" in changes or "show_adult_images" in changes:
                if self.scan:
                    if "show_adult_images" in changes:
                        for item in self.scan.items:        # fetch or drop pictures to match the new choice
                            record = self.library.peek(item.id)
                            if (record.get("nexus") or {}).get("adult"):
                                self.library.update_item(item.id, cover=None)
                                record["nexus"]["fetched"] = 0
                    self.covers.request(self._cover_jobs(self.scan))
            self.revision += 1
            return dict(self.library.settings)

    def mark_seen(self, item_ids=None):
        with self.lock:
            ids = item_ids if item_ids is not None else [i.id for i in (self.scan.items if self.scan else [])]
            for item_id in ids:
                if not self.library.peek(item_id).get("seen"):
                    self.library.update_item(item_id, seen=True)
            self.library.save_if_dirty()
            self.revision += 1

    def rename(self, item_id, name):
        with self.lock:
            self._item(item_id)
            self.library.update_item(item_id, custom_name=name.strip()[:120] or None)
            self.library.save()
            self.revision += 1

    def search_pages(self, item_id, query=None):
        item = self._item(item_id)
        query = (query or self._display_name(item)).strip()
        if not query:
            return []
        try:
            results = self.covers.search(query, edition=self.game.edition)
        except covers.Offline as exc:
            raise OpError("Nexus Mods could not be reached (%s)." % exc)
        with self.lock:
            job = self._cover_job(item)
        return self.covers.mark_holders(job, results)

    def link_page(self, item_id, reference):
        """Tie a mod to a Nexus page given as a number or a link; '' removes the tie."""
        with self.lock:
            self._item(item_id)
            reference = str(reference or "").strip()
            if not reference:
                self.library.update_item(item_id, nexus=None, cover=None, nexus_dismissed=True)
                self.library.save()
                self.revision += 1
                return None
            m = scanner.NEXUS_URL.search(reference)
            number = m.group(1) if m else reference if reference.isdigit() else None
            if not number:
                raise OpError("Give the page's link (nexusmods.com/witcher3/mods/1234) or just its number.")
        try:
            meta = self.covers.link(item_id, int(number))
        except covers.Offline as exc:
            raise OpError(str(exc))
        self.revision += 1
        return meta

    def refresh_pages(self):
        """Look every mod up again, including the ones nothing was found for."""
        with self.lock:
            if not self.scan:
                return
            for item in self.scan.items:
                record = self.library.peek(item.id)
                if record.get("nexus") and record["nexus"].get("match") != "user":
                    record["nexus"]["fetched"] = 0
                record.pop("nexus_checked", None)
            self.covers.offline_until = 0
            jobs = self._cover_jobs(self.scan)
            for job in jobs:
                job["force"] = True
            self.covers.request(jobs)

    def set_cover(self, item_id, data=None):
        with self.lock:
            self._item(item_id)
            if data is None:
                self.library.update_item(item_id, custom_cover=None)
                self.library.save()
            else:
                try:
                    self.covers.set_custom_cover(item_id, data)
                except ValueError as exc:
                    raise OpError(str(exc))
            self.revision += 1

    def launch(self, force=False):
        """Start the game. Unless forced, look for problems first and hand them back instead of starting."""
        self._need_game()
        if game_mod.is_running():
            raise OpError("The game is already running.")
        with self.lock:
            if self.library.extra.get("hunt_active") and not self.library.extra.get("hunt_applied", True):
                self._hunt_apply()          # a search test whose switching did not go through: finish it first
        if not force and self.library.settings.get("launch_check", True):
            self.rescan("launch", announce=False)
            with self.lock:
                blockers = [f.to_json() for f in self.findings
                            if f.severity == analysis.ERROR and f.key not in self.library.dismissed]
            if blockers:
                self.emit({"type": "state", "reason": "launch", "added": [], "removed": []})
                return {"blocked": True, "findings": blockers}
        try:
            how = game_mod.launch(self.game, self.library.settings.get("launch_command", ""))
        except (OSError, RuntimeError) as exc:
            raise OpError("The game could not be started: %s" % exc)
        with self.lock:
            self._session = {"start": time.time(), "fp": self._fingerprint(), "seen": False}
            self._last_track = 0.0
        return {"how": how}

    # ------------------------------------------------------- the game's version and runs

    def _note_game_version(self):
        """Notice a game update: the version in witcher3.exe differs from the one seen last time."""
        version = self.game.version()
        if not version:
            return
        seen = self.library.extra.get("game_seen") or {}
        if seen.get("root") == self.game.root and seen.get("version") and seen["version"] != version:
            self.library.extra["update"] = {"from": seen["version"], "to": version, "time": time.time()}
        if seen.get("version") != version or seen.get("root") != self.game.root:
            self.library.extra["game_seen"] = {"version": version, "root": self.game.root}
            self.library.touch()

    def _update_notice(self):
        note = self.library.extra.get("update")
        if not note or note.get("dismissed"):
            return None
        return {"from": game_mod.version_label(note["from"]), "to": game_mod.version_label(note["to"]), "time": note["time"]}

    def dismiss_update(self):
        with self.lock:
            if self.library.extra.get("update"):
                self.library.extra["update"]["dismissed"] = True
                self.library.save()
                self.revision += 1

    def _keep_originals(self, scan):
        """Keep the game's own copy of every script a mod replaces, per game version (see compat.py)."""
        folders = scan.local_folders()
        key = (self.game.version(), tuple(sorted({r for f in folders for r in f.data["scripts"]})))
        if key == self._kept:
            return
        self._kept = key
        try:
            compat.keep_originals(self.game, folders, self.library.folder, self.game.version())
        except Exception:
            self.log("keeping the game's scripts failed:\n" + traceback.format_exc())

    def _fingerprint(self, items=None):
        items = items if items is not None else [self._item_json(i, None) for i in self.scan.items]
        return crash.fingerprint(items, self._addons, self.game.version())

    def _track_game(self):
        """Follow the game's runs: when one ends, look for a crash; a long run without one is a known-good moment."""
        now = time.time()
        if now - self._last_track < (POLL_SECONDS if self._session else 20):
            return
        self._last_track = now
        running = game_mod.is_running()
        session = self._session
        if running:
            if session is None:
                with self.lock:
                    self._session = {"start": now, "fp": self._fingerprint() if self.scan else None, "seen": True}
            else:
                session["seen"] = True
            if not self._running:
                self._running = True
                self.emit({"type": "state", "reason": "game", "added": [], "removed": []})
            return
        if session is None:
            return
        if not session["seen"]:
            if now - session["start"] > 240:
                self._session = None            # it was started but never showed up
            return
        self._session = None
        self._running = False
        self.game_ended(session, now)

    def game_ended(self, session, now=None):
        now = now or time.time()
        self.refresh_crashes(wait=True)
        with self.lock:
            # a record counts for this run when it is from after its start; a report that only gives the minute
            # gets a minute of slack, so that the crash of the test before is not taken for this one's
            crashed = any((c.get("time") or 0) >= session["start"] - (5 if c.get("time_second") else 60)
                          for c in self._crashes)
            seconds = int(now - session["start"])
            if not crashed and seconds >= GOOD_RUN_SECONDS and session.get("fp") and not self.library.extra.get("hunt_active"):
                good = dict(session["fp"], time=now, how="the game ran for %d minutes and closed without a crash" % (seconds // 60))
                self.library.extra["good"] = good
            state = self.library.extra.get("hunt")
            if state and not state.get("result"):
                self.library.extra["hunt_seen"] = {"crashed": crashed, "seconds": seconds, "time": now}
            self._crash_info = None
            self.library.save()
            self.revision += 1
        self.emit({"type": "state", "reason": "game", "added": [], "removed": []})

    # ------------------------------------------------------------------- crashes

    def refresh_crashes(self, wait=False, events=True):
        """Read what the game's crashes left behind (in the background unless wait is set)."""
        def work():
            with self._crash_lock:
                game = self.game
                if game is None:
                    return
                try:
                    reports = crash.read_reports(game)
                    found = crash.windows_events(30) if events else []
                    addons = crash.addon_files(game)
                    merged = [crash.classify(c, addons) for c in crash.merge(reports, found)]
                except Exception:
                    self.log("reading crash records failed:\n" + traceback.format_exc())
                    return
                with self.lock:
                    if game is not self.game:
                        return
                    self._crashes = merged
                    self._events_checked = bool(events and util.IS_WINDOWS)
                    self._crash_info = None
                    history = {int(c.get("time") or 0): c for c in self.library.extra.get("crashes") or []}
                    for c in merged:
                        history[int(c.get("time") or 0)] = crash.summary_of(c)
                    self.library.extra["crashes"] = sorted(history.values(), key=lambda c: -(c.get("time") or 0))[:40]
                    self.library.save()
                    self.revision += 1
            self.emit({"type": "meta"})

        if wait:
            work()
        else:
            threading.Thread(target=work, name="crashes", daemon=True).start()

    def crash_info(self, items=None):
        """What the Crashes page shows."""
        if self.game is None or self.scan is None:
            return None
        with self.lock:
            if self._crash_info is None:
                self._crash_info = self._build_crash_info(items)
            info = dict(self._crash_info)
            state = self.library.extra.get("hunt")
            info["hunt"] = hunt.describe(state) if state else None
            if info["hunt"] is not None:
                info["hunt"]["seen"] = self.library.extra.get("hunt_seen")
                info["hunt"]["drift"] = self.library.extra.get("hunt_drift")
            return info

    def _build_crash_info(self, items=None):
        items = items if items is not None else [self._item_json(i, None) for i in self.scan.items]
        addons = self._addons
        extra = self.library.extra
        latest = self._crashes[0] if self._crashes else None
        save_time, save_name = crash.last_save(self.game)
        good = extra.get("good")
        good_time, good_how, base = 0, "", None
        if good and good.get("time"):
            good_time, good_how, base = good["time"], good.get("how") or "the game ran and closed without a crash", good
        if save_time > good_time:
            good_time, good_how, base = save_time, "the newest save game (%s) was written then" % save_name, None
        changes, removed = {}, []
        if base is not None:
            delta = crash.diff(base, crash.fingerprint(items, addons, self.game.version()))
            for ident in delta["added"] + delta["addons_added"]:
                changes[ident] = "added"
            for ident in delta["changed"] + delta["addons_changed"]:
                changes[ident] = "changed"
            for ident in delta["switched_on"]:
                changes[ident] = "switched on"
            removed = [base["items"][i]["name"] for i in delta["removed"]] + [base["addons"][i]["name"] for i in delta["addons_removed"]]
        elif good_time:
            changes = crash.changed_since(items, addons, self.library.items, good_time)
        names = {i["id"]: (i["name"], "mod") for i in items}
        names.update({a["id"]: (a["name"], "addon") for a in addons})
        findings = [dict(f.to_json(), dismissed=f.key in self.library.dismissed) for f in self.findings]
        same = [c for c in extra.get("crashes") or [] if latest and c.get("module") == latest.get("module")
                and c.get("offset") == latest.get("offset")]
        shown = None
        if latest:
            shown = {k: v for k, v in latest.items() if k not in ("raw", "mods", "stack")}
            shown["stack_depth"] = len(latest.get("stack") or [])
        hits, indexes = [], 0
        if latest and latest.get("registers"):
            parts = [(item.id, self._display_name(item), part.name, os.path.join(part.path, "content"))
                     for item in self.scan.items for part in item.mods + item.dlcs]
            try:
                hits, indexes = crash.pointed(latest, parts)
            except Exception:                           # reading other people's files must never take the page down
                self.log("looking for the file behind the crash address failed:\n" + traceback.format_exc())
        result = (extra.get("hunt") or {}).get("result")
        hunt_text = ""
        if result and result["kind"] in ("found", "more", "not_these"):
            described = hunt.describe(extra["hunt"])["result"]
            hunt_text = "%s (%d test starts, %s)" % (described["text"], described["steps"], crash._date(result["time"]))
        return {
            "latest": shown,
            "new": bool(latest and latest["time"] > extra.get("crash_seen", 0) + 1 and latest["time"] > good_time),
            "facts": crash.facts(latest, hits) if latest else [],
            "pointed": hits, "indexes": indexes,
            "address": crash.address_parts(latest) if latest else None,
            "repeats": len(same), "days": 30, "history": (extra.get("crashes") or [])[:12],
            "good_time": good_time, "good_how": good_how,
            "changes": [{"id": i, "kind": names[i][1], "name": names[i][0], "what": what}
                        for i, what in sorted(changes.items(), key=lambda kv: names.get(kv[0], ("",))[0].casefold()) if i in names],
            "removed": removed,
            "suspects": crash.suspects(latest, items, addons, changes, findings, hits),
            "addons": [{k: v for k, v in a.items() if k != "disk"} for a in addons],
            "sources": {"w3crashfix": any(c["source"] == "W3CrashFix" for c in self._crashes) or bool(crash.find_crash_files(self.game)),
                        "windows": self._events_checked},
            "update": extra.get("update"), "hunt_result": hunt_text,
        }

    def crash_seen(self):
        """The user has read about the latest crash: stop announcing it."""
        with self.lock:
            if self._crashes:
                self.library.extra["crash_seen"] = self._crashes[0]["time"]
                self.library.save()
            self._crash_info = None
            self.revision += 1

    def crash_report(self):
        """The whole situation as text, written so that an assistant such as Claude can work from it."""
        with self.lock:
            state = self.snapshot()
            info = dict(state["crash"] or {})
            if self._crashes:
                info["latest"] = self._crashes[0]
            return crash.build_report(state, info)

    def crash_package(self):
        """A zip with the report and the files that go with it, ready to attach. Returns its path."""
        self._need_game()
        with self.lock:
            text = self.crash_report()
            files = []
            for path, _mtime in crash.find_crash_files(self.game)[:6]:
                files.append((path, "crash/" + os.path.basename(path)))
            exe_dir = os.path.dirname(self.game.exe) if self.game.exe else ""
            for name in ("W3CrashFix.activity.log", "W3CrashFix.log", "ReShade.log"):
                if exe_dir:
                    files.append((os.path.join(exe_dir, name), "crash/" + name))
            for path in (self.game.mods_settings_path(), self.game.user_settings_path(), self.game.input_settings_path()):
                files.append((path, "settings/" + os.path.basename(path)))
            files.append((os.path.join(self.library.folder, "logs", "manager.log"), "manager.log"))
            wanted = set()
            for finding in self.findings:
                files += finding.files
                wanted |= {name[len("game-now/"):] for _p, name in finding.files if name.startswith("game-now/")}
            for folder in self.scan.local_folders():           # every copy of a game script, with the game's own
                for rel in folder.data["scripts"]:
                    if rel in self.game_index.files:
                        files.append((compat.mod_script_path(folder, rel), "mods/%s/%s" % (folder.name, rel)))
                        wanted.add(rel)
            for rel in sorted(wanted):
                files.append((util.ci_path(self.game.scripts_dir, *rel.split("\\")), "game-now/" + rel))
            originals = os.path.join(self.library.folder, "originals")
            if os.path.isdir(originals):
                for version in sorted(os.listdir(originals)):
                    if version == self.game.version():
                        continue
                    for rel in sorted(wanted):
                        files.append((os.path.join(originals, version, *rel.split("\\")), "game-before/%s/%s" % (version, rel)))
            for menu in self.scan.menus:
                if menu["error"]:
                    files.append((menu["path"], "menus/" + menu["disk_name"]))
            path = crash.write_package(os.path.join(self.library.folder, "reports"), text, files)
        util.open_in_shell(os.path.dirname(path))
        return path

    # -------------------------------------------------------------- the crash finder

    def _hunt_atoms(self, with_addons):
        atoms = {}
        for item in self.scan.items:
            if item.kind != "local" or "#" in item.id:
                continue
            states = [f.enabled for f in item.mods] + [d.enabled for d in item.dlcs]
            if states and all(states) and not any(d.partial for d in item.dlcs):
                atoms[item.id] = {"name": self._display_name(item), "kind": "mod"}
        parent = {a: a for a in atoms}

        def find(a):
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a

        for a, b in analysis.dependency_pairs(self.scan, self.game_index):
            if a in atoms and b in atoms:
                parent[find(a)] = find(b)
        sets = {}
        for a in atoms:
            sets.setdefault(find(a), []).append(a)
        groups = []
        for members in sets.values():
            members.sort(key=lambda a: atoms[a]["name"].casefold())
            label = atoms[members[0]]["name"]
            if len(members) > 1:
                label += " and %d that work with it" % (len(members) - 1)
            groups.append({"label": label, "base": [], "rest": members})
        groups.sort(key=lambda g: g["label"].casefold())
        if with_addons:
            files = [a for a in crash.addon_files(self.game) if a["enabled"] and not a.get("twin")]
            for a in files:
                atoms[a["id"]] = {"name": a["name"], "kind": "addon"}
            if files:
                groups.append({"label": "Add-on files next to witcher3.exe",
                               "base": [a["id"] for a in files if a["kind"] == "loader"],
                               "rest": [a["id"] for a in files if a["kind"] != "loader"]})
        info = self.crash_info() or {}
        likely = {c["id"] for c in info.get("changes") or []} | {x["id"] for x in info.get("suspects") or []}
        return atoms, groups, likely

    def hunt_start(self, addons=None):
        """Begin the search for the mod behind a crash. The first test has everything switched off."""
        self._need_game()
        with self.lock:
            if (self.library.extra.get("hunt") or {}).get("result") is None and self.library.extra.get("hunt"):
                raise OpError("A search is already running.")
            if game_mod.is_running():
                raise OpError("Close the game first.")
            switches = self.scan.switches
            if switches.get("enabled") is False or switches.get("local") is False:
                raise OpError("Mods are switched off in the game's settings. Turn them on first (the red bar at the top).")
            if addons is None:
                addons = bool(self.library.settings.get("hunt_addons", True))
            atoms, groups, likely = self._hunt_atoms(bool(addons))
            if not atoms:
                raise OpError("Nothing is switched on, so there is nothing to search.")
            self.library.extra["hunt"] = hunt.new(atoms, groups, likely)
            self.library.extra["hunt_active"] = True
            self.library.extra.pop("hunt_seen", None)
            self.library.extra.pop("hunt_drift", None)
            self.library.save()
            self._hunt_apply()

    def hunt_answer(self, crashed):
        self._need_game()
        with self.lock:
            state = self.library.extra.get("hunt")
            if not state or state.get("result"):
                raise OpError("No search is running.")
            if game_mod.is_running():
                raise OpError("Close the game first.")
            if not self.library.extra.get("hunt_applied", True):
                # the switching for this test did not go through (a file was in use): the test that was just
                # run was not the one the search asked for, so its answer must not be counted
                self._hunt_apply()
                raise OpError("Everything is switched for this test now. Start the game, then answer.")
            self.rescan("hunt", announce=False)
            drift = self._hunt_drift(state)
            hunt.answer(state, bool(crashed))
            if drift:
                self.library.extra["hunt_drift"] = {"step": state["steps"], "names": drift[:12], "count": len(drift)}
            else:
                self.library.extra.pop("hunt_drift", None)
            self._hunt_settle(state)

    def _hunt_drift(self, state):
        """Mods the test wanted on that are off now. The game does that itself to a mod whose scripts cannot
        be built while a mod it needs is off; the next test switches them back on where it wants them."""
        wanted = hunt.wanted_on(state)
        names = []
        for ident in wanted:
            atom = state["atoms"].get(ident) or {}
            if atom.get("kind") != "mod":
                continue
            item = self.scan.item_by_id(ident)
            if item is None:
                continue
            states = [f.enabled for f in item.mods] + [d.enabled for d in item.dlcs]
            if states and not all(states):
                names.append(atom["name"])
        return sorted(names, key=str.casefold)

    def hunt_stop(self):
        self._need_game()
        with self.lock:
            state = self.library.extra.get("hunt")
            if not state:
                return
            if state.get("result") is None:
                if game_mod.is_running():
                    raise OpError("Close the game first.")
                hunt.stop(state)
                self._hunt_settle(state)
            else:
                self.hunt_clear()

    def _hunt_settle(self, state):
        self.library.extra.pop("hunt_seen", None)
        if state.get("result"):
            self.library.extra.pop("hunt_active", None)
        self.library.save()
        self._hunt_apply()

    def hunt_clear(self):
        """Put the finished search's result away."""
        with self.lock:
            state = self.library.extra.get("hunt")
            if state and state.get("result") is None:
                raise OpError("The search is still running. Stop it first.")
            for key in ("hunt", "hunt_active", "hunt_seen", "hunt_drift", "hunt_applied"):
                self.library.extra.pop(key, None)
            self.library.save()
            self._crash_info = None
            self.revision += 1

    def _hunt_apply(self):
        """Switch mods and add-on files so that exactly what the search wants is on."""
        state = self.library.extra["hunt"]
        wanted = hunt.wanted_on(state)
        addons = {a["id"]: a for a in crash.addon_files(self.game)}
        failed = []
        self.library.extra["hunt_applied"] = False
        self.library.save()
        for ident, atom in state["atoms"].items():
            on = ident in wanted
            if atom["kind"] == "mod":
                item = self.scan.item_by_id(ident)
                if item is None:
                    continue
                states = [f.enabled for f in item.mods] + [d.enabled for d in item.dlcs]
                if (on and not all(states)) or (not on and any(states)):
                    try:
                        self.ops.set_enabled(item, on)
                    except OpError as exc:
                        failed.append("%s (%s)" % (atom["name"], exc))
            else:
                addon = addons.get(ident)
                if addon is not None and addon["enabled"] != on:
                    try:
                        crash.set_addon_enabled(addon, on)
                    except OSError as exc:
                        failed.append("%s (%s)" % (atom["name"], exc.strerror or exc))
        self.rescan("hunt")
        if failed:
            raise OpError("Could not switch %s. Close the game and anything else using these files, then press Start "
                          "the game or an answer button: the switching is done first, and the press is not counted "
                          "as an answer." % "; ".join(failed[:4]))
        self.library.extra["hunt_applied"] = True
        self.library.save()

    def open_merger(self):
        """Start Script Merger. Returns {'missing': True} when it has to be located first."""
        merger = self.library.settings.get("script_merger") or ""
        if not merger or not os.path.isfile(merger):
            merger = find_script_merger(self.game) if self.game is not None else None
            if merger:
                self.library.settings["script_merger"] = merger         # found once: no search next time
                self.library.save()
        if not merger or not os.path.isfile(merger):
            return {"missing": True, "message": "Script Merger was not found."}
        import subprocess
        try:
            subprocess.Popen([merger], cwd=os.path.dirname(merger))
        except OSError as exc:
            raise OpError("Script Merger could not be started: %s" % (exc.strerror or exc))
        return {"started": True, "message": "Script Merger started."}

    def open(self, what, item_id=None, url=None):
        """Open a folder or page outside the manager."""
        target = None
        if what == "url" and url and url.startswith(("https://", "http://")):
            target = url
        elif what == "data":
            target = self.library.folder
        elif self.game is not None:
            if what == "game":
                target = self.game.root
            elif what == "mods":
                os.makedirs(self.game.mods_dir, exist_ok=True)
                target = self.game.mods_dir
            elif what == "dlc":
                target = self.game.dlc_dir
            elif what == "menus":
                target = self.game.menu_dir
            elif what == "docs":
                target = self.game.docs
            elif what == "trash":
                target = os.path.join(self.game.root, installer.WORK_FOLDER, "trash")
            elif what == "merger":
                result = self.open_merger()
                if result.get("missing"):
                    raise OpError("Script Merger was not found. Download \"Script Merger - Remastered\" from Nexus Mods, "
                                  "then set its location under Settings.")
                return result["message"]
            elif what == "reports":
                target = os.path.join(self.library.folder, "reports")
                os.makedirs(target, exist_ok=True)
            elif what == "item" and item_id:
                item = self._item(item_id)
                part = (item.mods + item.dlcs)[0] if (item.mods or item.dlcs) else None
                target = part.path if part else None
            elif what == "page" and item_id:
                page = self._item_json(self._item(item_id), None)["page"]
                target = page["url"] if page else None
        if not target or (not target.startswith("http") and not os.path.exists(target)):
            raise OpError("There is nothing to open.")
        if not util.open_in_shell(target):
            raise OpError("Windows could not open %s." % target)
        return "Opened."


def find_script_merger(game, seconds=4.0):
    """Look for Script Merger in the places people usually unpack it: inside the game folder (where Vortex
    and its own instructions put it), next to the game folder, Documents, Downloads and the Desktop.
    Gives up after a few seconds: the interface then asks for the path instead."""
    home = os.path.expanduser("~")
    roots = [(game.root, 3), (os.path.dirname(game.root), 2), (os.path.dirname(game.docs), 3),
             (os.path.join(home, "Downloads"), 3), (os.path.join(home, "Desktop"), 3)]
    skip = ("content", "mods", "dlc", "node_modules", "gamesaves", "_modmanager", "dlc-tombstones")
    deadline = time.monotonic() + seconds
    for root, depth in roots:
        if not os.path.isdir(root):
            continue
        base_depth = root.rstrip(os.sep).count(os.sep)
        for current, dirs, files in os.walk(root):
            if time.monotonic() > deadline:
                return None
            if current.count(os.sep) - base_depth >= depth:
                dirs[:] = []
            dirs[:] = [d for d in dirs if d.casefold() not in skip]
            for name in files:
                low = name.casefold()
                if low.endswith(".exe") and "merger" in low:
                    return os.path.join(current, name)
    return None
