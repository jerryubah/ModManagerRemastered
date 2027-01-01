"""Finds each mod's page and picture.

Nexus Mods' public GraphQL API needs no key or sign-in for reading mod pages, and it can also list
the files inside every upload. A mod is tied to a page only when that is backed by its files:
  1. the user's own choice;
  2. the MD5 of the download the manager installed it from, which Nexus knows exactly;
  3. an upload on the page that holds this mod's folder with the same files at the same sizes.
A name, a readme link or the number in a download's name only says where to look; on its own it
never ties a mod to a page, because other mods share names and readmes link to requirements.
Mods from the in-game Mods menu already carry their mod.io name and logo.
When nothing fits, the UI draws a title card instead, so this module may come back empty-handed.
"""

import difflib
import hashlib
import json
import os
import re
import shutil
import ssl
import threading
import time
import urllib.error
import urllib.request

from . import APP_ID, VERSION, util

API = "https://api.nexusmods.com/v2/graphql"
GAME = "witcher3"
GAME_ID = 952                         # The Witcher 3 in Nexus Mods' numbering
RULE = 2                              # links made by an older, looser rule are checked again
PAGE = "https://www.nexusmods.com/witcher3/mods/%d"
HEADERS = {
    "User-Agent": "%s/%s (mod manager; +local)" % (APP_ID, VERSION),
    "Application-Name": APP_ID, "Application-Version": VERSION,
}
MOD_FIELDS = ("modId name summary version author uploader { name } pictureUrl thumbnailUrl thumbnailLargeUrl "
              "updatedAt adultContent status endorsements modCategory { name }")
# without a count Nexus answers for the first 20 only
Q_IDS = "query($ids:[CompositeDomainWithIdInput!]!){ legacyModsByDomain(ids:$ids, count:50){ nodes { %s } } }" % MOD_FIELDS
Q_SEARCH = ("query($f:ModsFilter){ mods(filter:$f, count:30, sort:[{relevance:{direction:DESC}}]){ nodes { %s } } }"
            % MOD_FIELDS)
Q_HASH = ("query($m:[String!]!){ fileHashes(md5s:$m){ md5 modFile { fileId version game { domainName } mod { %s } } } }"
          % MOD_FIELDS)
STOP = {"mod", "mods", "the", "a", "an", "of", "for", "and", "to", "in", "tw3", "w3", "witcher", "next", "gen", "nextgen",
        "ng", "nge", "remastered", "remaster", "edition", "classic", "version", "compatible", "update", "updated", "5", "0", "x"}
# pages that hang off another mod's page: translations, patches, add-ons
DERIVED = re.compile(r"\b(translat\w*|traduc\w*|tradu[cç][aã]o|[uü]bersetzung|locali[sz]ation|patch(es)?|compatib\w*|add-?on|"
                     r"supplement|outdated|obsolete|arabic|czech|russian|chinese|polish|turkish|french|german|spanish|"
                     r"portuguese|italian|japanese|korean|hungarian|ukrainian|brazilian)\b|перевод|汉化|翻译|翻訳")
# newest uploads first: when more uploads hold a file than can be listed, the installed version is most likely recent
Q_CONTENTS = ("query($f:ModFileContentSearchFilter, $n:Int, $o:Int){ modFileContents(filter:$f, count:$n, offset:$o, "
              "sort:[{fileId:{direction:DESC}}]){ totalCount nodes { modId fileId filePath fileSize } } }")
CONTENTS_PAGE = 80                    # Nexus returns at most this many file entries per request
CONTENTS_PAGES = 4
WRAPPERS = {"mods", "mod", "dlc", "dlcs"}   # folders an upload may put around the mod's own folder
# file names and kinds that many unrelated mods have, often at the same size: on their own they prove little
GENERIC_NAMES = {"metadata.store", "blob0.bundle", "texture.cache", "collision.cache", "dep.cache", "info.json"}
GENERIC_KINDS = (".w3strings", ".bundle", ".cache", ".store")
IMAGE_TYPES = {b"\x89PNG": ".png", b"\xff\xd8\xff": ".jpg", b"GIF8": ".gif", b"RIFF": ".webp"}
STALE_AFTER = 14 * 86400
CHECK_BATCH = 40                      # mod pages asked about in one request when looking for updates
SAME_UPLOADS = 20                     # uploads remembered when several hold the same files
NARROW_UPLOADS = 6                    # of those, the newest ones compared file by file
# what a link knows about the installed files, kept when the page's details are fetched again
OWN_FIELDS = ("file_version", "file_id", "md5", "upload", "uploads", "sample_key", "named")


class Offline(Exception):
    pass


# Mozilla's list of certificate authorities (certifi 2026.11.20, unchanged), for the case below.
CA_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "certs", "cacert.pem")
_extra_roots = [False]


def _context(extra=False):
    """Checks certificates against the roots Windows has stored, and with extra=True also against CA_FILE."""
    try:
        context = ssl.create_default_context()
        if extra:
            context.load_verify_locations(cafile=CA_FILE)
        return context
    except Exception:
        return None


def _fetch(url, data=None, headers=None, limit=8 << 20, timeout=15):
    """The bytes of an https answer.

    Python checks certificates against the roots Windows has already stored, and Windows fetches some roots
    only when one of its own programs first needs them. When that is why the check fails, the request is made
    again with Mozilla's list of certificate authorities (certs/cacert.pem in the download) trusted as well.
    Certificate checking is never switched off.
    """
    headers = headers or {}
    if not url.startswith("https://"):
        raise Offline("not an https address")
    while True:
        extra = _extra_roots[0]
        context = _context(extra)
        if context is None:
            raise Offline("no way to check the site's certificate")
        req = urllib.request.Request(url, data=data, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=context) as response:
                return response.read(limit + 1)
        except urllib.error.HTTPError as exc:
            raise Offline("HTTP %s" % exc.code)
        except urllib.error.URLError as exc:
            if extra or not isinstance(exc.reason, ssl.SSLCertVerificationError) or not os.path.isfile(CA_FILE):
                raise Offline(str(exc.reason))
            _extra_roots[0] = True          # and once more, with Mozilla's list as well
        except (OSError, ValueError) as exc:
            raise Offline(str(exc))


def http_get(url, limit=6 << 20, timeout=15):
    data = _fetch(url, headers={"User-Agent": HEADERS["User-Agent"]}, limit=limit, timeout=timeout)
    if len(data) > limit:
        raise Offline("too large")
    return data


def gql(query, variables, timeout=15):
    body = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    headers = dict(HEADERS)
    headers["Content-Type"] = "application/json"
    try:
        data = json.loads(_fetch(API, body, headers, timeout=timeout).decode("utf-8", "replace"))
    except ValueError as exc:
        raise Offline(str(exc))
    if not isinstance(data, dict) or data.get("errors") or not isinstance(data.get("data"), dict):
        raise Offline("unexpected answer from Nexus Mods")
    return data["data"]


def image_ext(data):
    for magic, ext in IMAGE_TYPES.items():
        if data.startswith(magic):
            if ext == ".webp" and data[8:12] != b"WEBP":
                continue
            return ext
    return None


def tokens(text):
    """The words of a mod name that tell mods apart: no filler, no game name, no version numbers."""
    text = re.sub(r"\b(?:the\s+)?witcher\s*(?:3|iii)\b", " ", text, flags=re.I)
    text = re.sub(r"\bv?\d+(?:\.\d+)+[a-z]?\b", " ", text, flags=re.I)
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    words = re.findall(r"[a-z0-9]+", text.casefold())
    return [w for w in words if w not in STOP]


def match_score(query, candidate):
    """0..1: how well a Nexus page title fits a mod's local name."""
    q_tokens, c_tokens = tokens(query), tokens(candidate)
    qk, ck = "".join(q_tokens), "".join(c_tokens)
    if not qk or not ck:
        return 0.0
    if qk == ck:
        return 1.0
    score = 0.0
    qs, cs = set(q_tokens), set(c_tokens)
    if qs and cs:
        overlap = len(qs & cs)
        # every word of the local name appears in the title: good; extra title words cost a little
        coverage = overlap / len(qs)
        precision = overlap / len(cs)
        score = coverage * (0.72 + 0.28 * precision)
    # folder names are often one lower-case run: 'brothersinarms' against 'Brothers In Arms - ...'
    q_all, c_all = util.norm_key(query), util.norm_key(candidate)
    if len(q_all) >= 8 and c_all.startswith(q_all):
        score = max(score, 0.88 + 0.12 * len(q_all) / len(c_all))
    elif len(q_all) >= 10 and q_all in c_all:
        score = max(score, 0.74 + 0.2 * len(q_all) / len(c_all))
    score = max(score, difflib.SequenceMatcher(None, qk, ck).ratio() * 0.9)
    return min(score, 1.0)


def is_derived(title, query):
    """True for a translation, patch or add-on page when the mod itself is not one."""
    return bool(DERIVED.search(title.casefold())) and not DERIVED.search(query.casefold())


def rank(metas, query, edition):
    """Sort candidates best first: fit to the name, then the installed edition, main pages before their offshoots."""
    for meta in metas:
        meta["derived"] = is_derived(meta["name"], query)
        meta["rank"] = meta["score"] + edition_bonus(meta["name"], edition) - (0.3 if meta["derived"] else 0.0)
    metas.sort(key=lambda m: (round(m["rank"], 2), m["updated"]), reverse=True)
    return metas


def edition_bonus(title, edition):
    """A small push toward the page made for the installed edition of the game."""
    low = title.casefold()
    old = any(w in low for w in ("classic", "1.32", "1.31", "old gen", "oldgen"))
    nextgen = any(w in low for w in ("next gen", "next-gen", "nextgen", "4.04", "4.0"))
    remastered = "remaster" in low or "5.0" in low or "5.x" in low
    if edition == "remastered":
        return 0.04 if remastered else -0.05 if old else -0.02 if nextgen else 0.0
    if edition == "nextgen":
        return 0.04 if nextgen else -0.05 if old else -0.03 if remastered else 0.0
    if edition == "classic":
        return 0.04 if old else -0.04 if (nextgen or remastered) else 0.0
    return 0.0


def node_to_meta(node, match, score=1.0):
    return {
        "id": int(node["modId"]), "name": node.get("name") or "", "summary": node.get("summary") or "",
        "version": node.get("version") or "", "author": node.get("author") or ((node.get("uploader") or {}).get("name") or ""),
        "category": (node.get("modCategory") or {}).get("name") or "", "updated": node.get("updatedAt") or "",
        "adult": bool(node.get("adultContent")), "endorsements": node.get("endorsements") or 0,
        "image": node.get("thumbnailLargeUrl") or node.get("thumbnailUrl") or node.get("pictureUrl") or "",
        "status": node.get("status") or "", "match": match, "score": round(score, 3), "fetched": time.time(),
        "rule": RULE,
    }


def refreshed(meta, node):
    """A stored link with the page's details as they are now."""
    fresh = node_to_meta(node, meta.get("match", "user"), meta.get("score", 1.0))
    fresh.update({field: meta[field] for field in OWN_FIELDS if field in meta})
    fresh["rule"] = meta.get("rule", 0)
    return fresh


def trusted(meta):
    """A stored link that may be shown: the user's choice, or one made under the current rule.

    Links from version 1.0.0 that rested on a name or a readme link are not shown until their files
    have been checked, so a wrong title or picture never lingers while the manager is offline.
    """
    if not meta:
        return None
    if meta.get("match") in ("user", "file") or meta.get("rule", 0) >= RULE:
        return meta
    return None


def sample_key(folders):
    """A short fingerprint of the files a lookup was based on; when the files change, the link is checked again."""
    text = json.dumps([[f.get("name", "").casefold(), f.get("sample") or [], f.get("files"), f.get("size")]
                       for f in folders or []], sort_keys=True)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def contents_filter(folder, sample, mod_ids=None, by_folder=True):
    """Nexus file entries that have one of these names at the same size, inside a folder of this name."""
    pairs = [{"op": "AND", "filter": [{"fileNameWildcard": [{"value": rel.rsplit("/", 1)[-1], "op": "EQUALS"}]},
                                      {"fileSize": [{"value": str(int(size)), "op": "EQUALS"}]}]}
             for rel, size in sample]
    parts = [{"gameId": [{"value": GAME_ID, "op": "EQUALS"}]}]
    if by_folder:
        parts.append({"filePathPartsExact": [{"value": folder, "op": "EQUALS"}]})
    if mod_ids:
        parts.append({"op": "OR", "filter": [{"modId": [{"value": int(i), "op": "EQUALS"}]} for i in mod_ids]})
    parts.append({"op": "OR", "filter": pairs})
    return {"op": "AND", "filter": parts}


def telling(name):
    """True for a file name few unrelated mods share."""
    low = name.casefold()
    return low not in GENERIC_NAMES and not low.endswith(GENERIC_KINDS)


def tally(folders, entries):
    """Per mod page, its best upload and how much of the sampled files that upload holds.

    folders: [{"name", "sample": [[path inside the folder, size], ...]}]
    entries: Nexus file entries {"modId", "fileId", "filePath", "fileSize"}
    An entry counts for a sampled file only when its path ends with the same path inside the folder and its
    size is the same. "named" says the upload keeps the folder under the same name; "depth" counts the folders
    an upload puts around the mod's folder besides Mods and dlc (a pack of many mods has more).
    """
    total = sum(len(f.get("sample") or []) for f in folders)
    wanted = {}
    for f in folders:
        for rel, size in f.get("sample") or []:
            rel_parts = [p.casefold() for p in rel.split("/") if p]
            wanted.setdefault(rel_parts[-1], []).append((f["name"].casefold(), rel_parts, int(size)))
    uploads = {}
    for entry in entries:
        parts = [p for p in str(entry.get("filePath") or "").replace("\\", "/").split("/") if p]
        try:
            size, mod_id, file_id = int(entry.get("fileSize")), int(entry["modId"]), int(entry["fileId"])
        except (TypeError, ValueError, KeyError):
            continue
        if not parts:
            continue
        low = [p.casefold() for p in parts]
        for folder, rel_parts, want in wanted.get(low[-1], []):
            n = len(rel_parts)
            if size != want or len(low) < n or low[-n:] != rel_parts:
                continue
            above = low[:-n]
            named = bool(above) and above[-1] == folder
            depth = len([p for p in (above[:-1] if above else []) if p not in WRAPPERS])
            up = uploads.setdefault((mod_id, file_id), {"hits": {}, "named": set(), "telling": set()})
            key = (folder, "/".join(rel_parts))
            if telling(low[-1]):
                up["telling"].add(key)
            up["hits"][key] = min(up["hits"].get(key, 99), depth)
            if named:
                up["named"].add(key)
    pages = {}
    alike = {}              # (page, how well an upload fits) -> the uploads that fit that well
    for (mod_id, file_id), up in uploads.items():
        hits = len(up["hits"])
        fraction = hits / total if total else 0.0
        named = len(up["named"])
        # the folder keeps its name and at least half the files are the same; or the user renamed the folder
        # and every sampled file is the same, at least two of them files with names few other mods use
        if not ((named and fraction >= 0.5) or (fraction >= 0.999 and len(up["telling"]) >= 2)):
            continue
        depth = max(up["hits"].values()) if up["hits"] else 0
        best = pages.get(mod_id)
        candidate = {"id": mod_id, "file": file_id, "fraction": round(fraction, 3), "hits": hits, "named": bool(named),
                     "depth": depth}
        alike.setdefault((mod_id, candidate["fraction"], candidate["named"], depth), []).append(file_id)
        if best is None or (candidate["fraction"], candidate["named"], -candidate["depth"], -file_id) > (
                best["fraction"], best["named"], -best["depth"], -best["file"]):
            pages[mod_id] = candidate
    for mod_id, best in pages.items():
        best["alike"] = sorted(alike[(mod_id, best["fraction"], best["named"], best["depth"])], reverse=True)[:SAME_UPLOADS]
    return pages


def page_order(found, node, edition, query):
    """Sort key for pages whose uploads hold the files: the best fit first."""
    name = node.get("name") or ""
    clean = 2 if found["depth"] == 0 else 1 if found["depth"] == 1 else 0
    return (found["fraction"], found["named"], clean, not is_derived(name, query), edition_bonus(name, edition), -found["file"])


class Covers:
    """Background worker that fills in mod pages and pictures, and tells the app when something changed."""

    def __init__(self, library, on_change, on_checked=None):
        self.library = library
        self.on_change = on_change
        self.on_checked = on_checked or (lambda manual, error: None)
        self.files_path = library.cache_path("nexus_files.json")
        known = util.read_json(self.files_path, {})
        self.files = known if isinstance(known, dict) else {}      # page number (as text) -> its files
        self.check = None                   # the update check that is waiting or running
        self.queue = []
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.offline_until = 0.0
        self.last_error = ""
        self.busy = False
        self.thread = threading.Thread(target=self._run, name="covers", daemon=True)
        self.thread.start()

    # -- public ------------------------------------------------------------------------

    def request(self, jobs):
        """jobs: list of dicts describing items (see App._cover_jobs)."""
        with self.lock:
            known = {j["item"] for j in self.queue}
            for job in jobs:
                if job["item"] not in known:
                    self.queue.append(job)
        self.wake.set()

    def status(self):
        return {"online": bool(self.library.settings.get("online")), "busy": self.busy,
                "offline": time.time() < self.offline_until, "error": self.last_error, "pending": len(self.queue),
                "checking": self.check is not None, "checked": self.library.extra.get("updates_checked", 0)}

    def request_check(self, item_ids, manual=False, full=True):
        """Ask Nexus for the files on these mods' pages. full: this is every mod, so the next daily check can wait."""
        with self.lock:
            if manual:
                self.offline_until = 0.0
            waiting = self.check or {"manual": False, "full": False}
            self.check = {"items": list(item_ids), "manual": manual or waiting["manual"], "full": full or waiting["full"]}
        self.wake.set()

    def cover_path(self, name):
        return os.path.join(self.library.covers_dir, name)

    def search(self, query, limit=8, edition="remastered"):
        """Pages matching a name, best first: for the 'find the page' dialog, and as places to check for the files."""
        data = gql(Q_SEARCH, {"f": {"gameDomainName": [{"value": GAME, "op": "EQUALS"}],
                                    "name": [{"value": query, "op": "WILDCARD"}]}})
        nodes = (data.get("mods") or {}).get("nodes") or []
        metas = [node_to_meta(n, "search", match_score(query, n.get("name") or "")) for n in nodes
                 if n.get("status") in (None, "", "published")]
        return rank(metas, query, edition)[:limit]

    def fetch_ids(self, ids):
        data = gql(Q_IDS, {"ids": [{"gameDomain": GAME, "modId": int(i)} for i in ids]})
        return {int(n["modId"]): n for n in (data.get("legacyModsByDomain") or {}).get("nodes") or []}

    def link(self, item_id, nexus_id, match="user"):
        """Tie an item to a Nexus page chosen by the user and fetch its picture now."""
        nodes = self.fetch_ids([nexus_id])
        if int(nexus_id) not in nodes:
            raise Offline("Nexus Mods has no Witcher 3 mod with the number %s." % nexus_id)
        meta = node_to_meta(nodes[int(nexus_id)], match)
        self.library.update_item(item_id, nexus=meta, nexus_dismissed=None, cover=None)
        self._download_cover(item_id, meta)
        self.library.save()
        return meta

    def set_custom_cover(self, item_id, data):
        ext = image_ext(data)
        if not ext:
            raise ValueError("That file is not a PNG, JPG, WEBP or GIF picture.")
        name = "custom-%s%s" % (re.sub(r"[^a-z0-9]+", "-", item_id.casefold()).strip("-")[:60], ext)
        for old in os.listdir(self.library.covers_dir):
            if old.startswith(name.rsplit(".", 1)[0] + "."):
                try:
                    os.remove(self.cover_path(old))
                except OSError:
                    pass
        util.write_bytes_atomic(self.cover_path(name), data)
        self.library.update_item(item_id, custom_cover=name)
        self.library.save()
        return name

    # -- worker ------------------------------------------------------------------------

    def _run(self):
        while True:
            self.wake.wait()
            self.wake.clear()
            changed = False
            last_notice = time.time()
            while True:
                with self.lock:
                    job = self.queue.pop(0) if self.queue else None
                if job is None:
                    break
                self.busy = True
                try:
                    if self._process(job):
                        changed = True
                except Offline as exc:
                    # no connection: stop asking for a while, keep only what needs no network
                    self.last_error = str(exc)
                    self.offline_until = time.time() + 300
                    with self.lock:
                        self.queue = [j for j in self.queue if j.get("modio")]
                except Exception as exc:            # a bad answer must never stop the worker
                    self.last_error = "%s: %s" % (type(exc).__name__, exc)
                if changed and time.time() - last_notice > 1.5:
                    self._notify()
                    changed = False
                    last_notice = time.time()
                time.sleep(0.2)
            if self.check is not None:
                self._check_updates()
                changed = True
            self.busy = False
            if changed:
                self._notify()
            else:
                self.library.save_if_dirty()

    def _notify(self):
        try:
            self.library.save()
            self.on_change()
        except Exception:
            pass

    def _check_updates(self):
        """Fetch the page details and file lists of linked mods, whatever their age, many pages per request."""
        with self.lock:
            check = self.check
        error = ""
        ids = []
        for item_id in check["items"]:
            record = self.library.peek(item_id)
            meta = trusted(record.get("nexus")) if not record.get("nexus_dismissed") else None
            if meta and meta["id"] not in ids:
                ids.append(meta["id"])
        try:
            if not self.library.settings.get("online"):
                raise Offline("looking mods up on Nexus Mods is switched off")
            if time.time() < self.offline_until:
                raise Offline(self.last_error or "no connection")
            nodes, files = {}, {}
            for start in range(0, len(ids), CHECK_BATCH):
                batch = ids[start:start + CHECK_BATCH]
                nodes.update(self.fetch_ids(batch))
                files.update(self.fetch_files(batch))
            self._refresh_links(check["items"], nodes)
            self.files = files if check["full"] else dict(self.files, **files)
            util.write_json(self.files_path, self.files)
            if check["full"]:
                self.library.extra["updates_checked"] = time.time()
                self.library.touch()
        except Offline as exc:
            error = self.last_error = str(exc)
            self.offline_until = time.time() + 300
        except Exception as exc:                        # a bad answer must never stop the worker
            error = self.last_error = "%s: %s" % (type(exc).__name__, exc)
            self.offline_until = time.time() + 300
        with self.lock:
            if self.check is check:                     # not replaced by a newer request meanwhile
                self.check = None
            else:
                self.wake.set()
        self.on_checked(check["manual"], error)

    def _refresh_links(self, item_ids, nodes):
        with self.library.lock:
            for item_id in item_ids:
                meta = self.library.peek(item_id).get("nexus")
                if meta and meta["id"] in nodes:
                    self.library.update_item(item_id, nexus=refreshed(meta, nodes[meta["id"]]))

    def fetch_files(self, ids):
        """{page number as text: [{'id', 'name', 'version', 'category', 'date'}]}, in one request."""
        data = gql("{ %s }" % " ".join('m%d: modFiles(modId:"%d", gameId:"%d"){ fileId name version category date }'
                                       % (int(i), int(i), GAME_ID) for i in ids), {}, timeout=30)
        return {str(int(i)): [{"id": int(f["fileId"]), "name": f.get("name") or "", "version": f.get("version") or "",
                               "category": f.get("category") or "", "date": int(f.get("date") or 0)}
                              for f in data.get("m%d" % int(i)) or []] for i in ids}

    def _process(self, job):
        item_id = job["item"]
        record = self.library.item(item_id)
        # mods from the in-game Mods menu bring their own logo
        if job.get("modio"):
            return self._modio_cover(item_id, job["modio"], record)
        if not self.library.settings.get("online") or time.time() < self.offline_until:
            return False
        if record.get("nexus_dismissed"):
            return False
        meta = record.get("nexus")
        key = sample_key(job.get("folders"))
        if job.get("local_only") and not (meta and meta.get("match") == "user"):
            # files made on this PC (a script merge) come from no mod page
            if meta or record.get("cover"):
                self.library.update_item(item_id, nexus=None, cover=None)
                return True
            return False
        if meta and (meta.get("match") == "user" or (
                trusted(meta) and meta.get("sample_key", key) == key and not job.get("force")
                and meta.get("md5", "") == job.get("md5", ""))):        # not installed from another download since
            return self._keep(item_id, record, meta)
        if not meta and not job.get("force") and time.time() - record.get("nexus_checked", 0) < 7 * 86400:
            return False                                # looked recently and found nothing
        found = self._find(job)
        if found is None:
            if meta:                                    # an older link that the files do not back up
                self.library.update_item(item_id, nexus=None, cover=None, nexus_checked=time.time())
                return True
            self.library.update_item(item_id, nexus_checked=time.time())
            return False
        found["sample_key"] = key
        found["md5"] = job.get("md5", "")
        if meta and meta.get("id") == found["id"] and record.get("cover"):
            self.library.update_item(item_id, nexus=found)
        else:                                           # another page: never leave the old page's picture behind
            self.library.update_item(item_id, nexus=found, cover=None)
            self._download_cover(item_id, found)
        return True

    def _keep(self, item_id, record, meta):
        """A link that stands: refresh the page's details now and then, and fetch a missing picture."""
        changed = False
        if time.time() - meta.get("fetched", 0) >= STALE_AFTER:
            node = self.fetch_ids([meta["id"]]).get(meta["id"])
            if node:
                meta = refreshed(meta, node)
            else:
                meta = dict(meta, fetched=time.time())
            self.library.update_item(item_id, nexus=meta)
            changed = True
        if not record.get("cover") and meta.get("image"):
            return self._download_cover(item_id, meta) or changed
        return changed

    def _find(self, job):
        """The page this mod's files came from, or None. Only a match backed by the files themselves counts."""
        if job.get("md5"):                              # the exact download is known to Nexus: certain
            data = gql(Q_HASH, {"m": [job["md5"]]})
            for hit in data.get("fileHashes") or []:
                mod_file = hit.get("modFile") or {}
                mod = mod_file.get("mod") or {}
                if ((mod_file.get("game") or {}).get("domainName") or "").casefold() == GAME and mod \
                        and mod.get("status") in (None, "", "published"):
                    found = node_to_meta(mod, "file")
                    found["file_version"] = mod_file.get("version") or ""
                    found["file_id"] = int(mod_file.get("fileId") or 0)
                    return found
        found, complete = self.holders(job)
        if not complete:
            # so many uploads share these files that one lookup cannot list them all: check the likely pages
            # (the download's number, readme links, pages with the same name) one by one as well
            ids = [int(h[0]) for h in job.get("hints") or []]
            for query in job.get("names", [])[:2]:
                if len(util.norm_key(query)) >= 5:
                    ids += [m["id"] for m in self.search(query, limit=3, edition=job.get("edition", "remastered"))
                            if m["score"] >= 0.6]
            ids = [i for n, i in enumerate(ids) if i not in ids[:n] and i not in found][:8]
            if ids:
                more, _ = self.holders(job, ids)
                found.update(more)
            # a better upload may be among those not listed, so only an upload with every sampled file counts
            found = {k: v for k, v in found.items() if v["fraction"] >= 0.999}
        return self._best(found, job)

    def holders(self, job, mod_ids=None):
        """Pages with an upload that holds this mod's files ({page number: what matched}), and whether
        Nexus listed every matching file entry."""
        folders = [f for f in job.get("folders") or [] if f.get("sample")]
        if not folders:
            return {}, True
        entries, complete = [], True
        for folder in folders:
            got, whole = self.contents(contents_filter(folder["name"], folder["sample"], mod_ids))
            entries += got
            complete = complete and whole
        found = tally(folders, entries)
        if not found:
            # the folder may have been renamed, or its letters' case changed: look for the files alone. Only
            # files with telling names are looked for and counted; common ones are in thousands of uploads.
            folders = [dict(f, sample=[e for e in f["sample"] if telling(e[0].rsplit("/", 1)[-1])]) for f in folders]
            folders = [f for f in folders if f["sample"]]
            entries = []
            for folder in folders:
                got, whole = self.contents(contents_filter(folder["name"], folder["sample"], mod_ids, by_folder=False))
                entries += got
                complete = complete and whole
            found = tally(folders, entries)
        return found, complete

    def contents(self, flt):
        """File entries matching a filter, newest uploads first, and whether that is all of them."""
        entries = []
        for page in range(CONTENTS_PAGES):
            data = gql(Q_CONTENTS, {"f": flt, "n": CONTENTS_PAGE, "o": page * CONTENTS_PAGE})
            block = data.get("modFileContents") or {}
            got = block.get("nodes") or []
            entries += got
            total = int(block.get("totalCount") or 0)
            if len(entries) >= total or len(got) < CONTENTS_PAGE:
                return entries, len(entries) >= total
            time.sleep(0.1)
        return entries, False

    def _best(self, found, job):
        if not found:
            return None
        likely = sorted(found.values(), key=lambda f: (-f["fraction"], f["file"]))[:12]
        nodes = self.fetch_ids([f["id"] for f in likely])
        query = (job.get("names") or [""])[0]
        edition = job.get("edition", "remastered")
        usable = [(f, nodes[f["id"]]) for f in likely
                  if f["id"] in nodes and nodes[f["id"]].get("status") in (None, "", "published")]
        if not usable:
            return None
        best, node = max(usable, key=lambda pair: page_order(pair[0], pair[1], edition, query))
        meta = node_to_meta(node, "files", best["fraction"])
        meta["upload"] = best["file"]
        meta["named"] = best["named"]
        if best["fraction"] >= 0.999:               # every file looked for is there: one of these is installed
            meta["uploads"] = self._narrow(best, job)
        return meta

    def _narrow(self, best, job):
        """Of the uploads that hold the few files looked for, those whose whole file list is closest to the
        installed one: two versions of a mod often differ in a single small file."""
        uploads = best["alike"]
        folders = [f for f in job.get("folders") or [] if f.get("path")]
        if len(uploads) < 2 or not best["named"] or not folders:
            return uploads
        here = {(f["name"].casefold(), re.sub(r"\.disabled$", "", rel.casefold()), os.path.getsize(path))
                for f in folders for rel, path in util.walk_files(f["path"])}
        names = {f["name"].casefold() for f in folders}
        differences = {}
        for file_id in uploads[:NARROW_UPLOADS]:
            entries, whole = self.contents({"op": "AND", "filter": [
                {"gameId": [{"value": GAME_ID, "op": "EQUALS"}]}, {"modId": [{"value": best["id"], "op": "EQUALS"}]},
                {"fileId": [{"value": file_id, "op": "EQUALS"}]}]})
            if not whole:
                return uploads                      # too many files to list: leave it open
            there = set()
            for entry in entries:
                parts = [p.casefold() for p in str(entry.get("filePath") or "").replace("\\", "/").split("/") if p]
                at = next((i for i, p in enumerate(parts[:-1]) if p in names), None)
                if at is not None:
                    there.add((parts[at], "/".join(parts[at + 1:]), int(entry.get("fileSize") or 0)))
            differences[file_id] = len(here ^ there)
        closest = min(differences.values())
        return [file_id for file_id in differences if differences[file_id] == closest]

    def mark_holders(self, job, metas):
        """For the 'find the page' dialog: note on each result how much of this mod's files its uploads hold,
        and put the ones that hold them first."""
        ids = [m["id"] for m in metas]
        if not ids or not any(f.get("sample") for f in job.get("folders") or []):
            return metas
        try:
            found, _ = self.holders(job, ids)
        except Offline:
            return metas
        for meta in metas:
            meta["files"] = found[meta["id"]]["fraction"] if meta["id"] in found else 0
        metas.sort(key=lambda m: -m["files"])
        return metas

    def _download_cover(self, item_id, meta):
        if not meta.get("image"):
            return False
        if meta.get("adult") and not self.library.settings.get("show_adult_images"):
            self.library.update_item(item_id, cover=None)
            return True
        data = http_get(meta["image"])
        ext = image_ext(data)
        if not ext:
            return False
        name = "nx-%d%s" % (meta["id"], ext)
        util.write_bytes_atomic(self.cover_path(name), data)
        self.library.update_item(item_id, cover=name)
        return True

    def _modio_cover(self, item_id, mod, record):
        name_base = "io-%d" % mod["id"]
        if record.get("cover") and os.path.isfile(self.cover_path(record["cover"])):
            return False
        source = mod.get("logo_file")
        if source and os.path.isfile(source):
            ext = os.path.splitext(source)[1].casefold() or ".png"
            shutil.copyfile(source, self.cover_path(name_base + ext))
            self.library.update_item(item_id, cover=name_base + ext)
            return True
        if mod.get("logo_url") and self.library.settings.get("online") and time.time() >= self.offline_until:
            data = http_get(mod["logo_url"])
            ext = image_ext(data)
            if ext:
                util.write_bytes_atomic(self.cover_path(name_base + ext), data)
                self.library.update_item(item_id, cover=name_base + ext)
                return True
        return False
