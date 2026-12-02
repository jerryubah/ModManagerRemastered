"""Finding the mod behind a crash for certain, by switching halves off.

A crash inside the game's own program does not say which mod caused it. What always works is the
method people use by hand: switch half of the mods off, start the game, see whether it still
crashes, and repeat with the half that is guilty. This module is that method as a small state
machine, so the manager can do the switching and the bookkeeping and the player only has to start
the game and say what happened. About log2(n) starts for n mods.

Words used here:
  atom    one thing that can be switched: a mod (with all its parts) or an add-on file
  group   atoms that are tested together because they need each other (a merged-files folder and
          the mods merged into it, a mod and the library it uses). A group can have a "base":
          atoms the others cannot load without (ReShade for its add-ons, an ASI loader for .asi files)
  test    a set of atoms that are ON while the player starts the game once

Nothing here touches a file. It only decides which atoms should be on next; core.py applies that.
The search assumes one cause. The last step checks it (everything on except the suspect): if the
game still crashes then, it says so instead of naming a culprit that is not the whole story.
"""

import math
import time


def new(atoms, groups, likely=()):
    """Start a search.

    atoms:  {id: {"name": str, "kind": "mod" | "addon"}}, everything that is switched on now
    groups: [{"label": str, "base": [ids], "rest": [ids]}], every atom in exactly one group
    likely: atom ids to test first (what changed since the game last worked)
    """
    ids = set(atoms)
    clean = []
    seen = set()
    def fresh(names):
        out = []
        for a in names or []:
            if a in ids and a not in seen:
                seen.add(a)
                out.append(a)
        return out

    for n, group in enumerate(groups):
        base = fresh(group.get("base"))
        rest = fresh(group.get("rest"))
        if base or rest:
            if not rest:
                base, rest = [], base
            clean.append({"id": "g%d" % n, "label": group.get("label") or atoms[(base + rest)[0]]["name"], "base": base, "rest": rest})
    for a in sorted(ids - seen):                        # anything left out gets a group of its own
        clean.append({"id": "s:" + a, "label": atoms[a]["name"], "base": [], "rest": [a]})
    likely = set(likely) & ids
    hot = [g["id"] for g in clean if likely & set(g["base"] + g["rest"])]
    cold = [g["id"] for g in clean if g["id"] not in hot]
    state = {
        "v": 1, "started": time.time(), "atoms": atoms, "groups": clean,
        "pool": hot + cold, "likely": hot if hot and cold else [],
        "unknown": [], "cleared": [], "inner": None, "candidate": None, "culprits": [],
        "phase": "baseline", "saw_crash": False, "steps": 0, "log": [], "result": None, "test": None,
    }
    _plan(state)
    return state


def _group(state, gid):
    return next(g for g in state["groups"] if g["id"] == gid)


def _atoms_of(state, gids):
    out = []
    for gid in gids:
        g = _group(state, gid)
        out += g["base"] + g["rest"]
    return out


def _halve(seq, first=None):
    """(the part to switch on, the part to leave off) of a list of at least two."""
    if first and 0 < len(first) < len(seq):
        return list(first), [x for x in seq if x not in first]
    cut = (len(seq) + 1) // 2
    return seq[:cut], seq[cut:]


def _plan(state):
    """Work out the next test from the state and store it in state['test']."""
    everything = set(state["atoms"])
    off = set(state["culprits"])
    phase = state["phase"]
    if phase == "baseline":
        on, what = set(), "everything switched off"
    elif phase == "groups":
        pool = state["pool"]
        half, rest = _halve(pool, state["likely"])
        state["half"] = half
        off |= set(_atoms_of(state, rest)) | set(_atoms_of(state, state["unknown"]))
        on = everything - off
        what = "half of the suspects switched on"
    elif phase == "inner":
        inner = state["inner"]
        group = _group(state, inner["group"])
        off |= set(_atoms_of(state, state["unknown"])) | set(inner["aside"])
        if inner["stage"] == "base":
            off |= set(group["rest"])
            what = "only what the others in this group need"
        else:
            half, rest = _halve(inner["pool"])
            inner["half"] = half
            off |= set(rest)
            what = "half of this group switched on"
        on = everything - off
    elif phase == "confirm":
        on, what = everything - off, "everything switched on again"
    elif phase == "verify":
        on, what = everything - off - {state["candidate"]}, "everything on except the suspect"
    else:
        state["test"] = None
        return
    state["test"] = {"on": sorted(on), "what": what}


def _candidate(state, atom):
    state["candidate"] = atom
    state["phase"] = "verify" if state["saw_crash"] else "confirm"


def _enter_group(state, gid):
    group = _group(state, gid)
    members = group["base"] + group["rest"]
    if len(members) == 1:
        _candidate(state, members[0])
        return
    state["phase"] = "inner"
    if group["base"]:
        state["inner"] = {"group": gid, "stage": "base", "pool": [], "aside": []}
    else:
        state["inner"] = {"group": gid, "stage": "atoms", "pool": list(group["rest"]), "aside": []}


def answer(state, crashed):
    """Record what happened in the current test and plan the next one. Returns the state."""
    if state["result"] or not state["test"]:
        return state
    crashed = bool(crashed)
    state["steps"] += 1
    state["log"].append({"what": state["test"]["what"], "on": len(state["test"]["on"]), "crashed": crashed})
    phase = state["phase"]
    if phase == "baseline":
        if crashed:
            return _finish(state, "not_these")
        state["phase"] = "groups"
        if len(state["pool"]) == 1:
            _enter_group(state, state["pool"][0])
    elif phase == "groups":
        half = state.pop("half")
        rest = [g for g in state["pool"] if g not in half]
        state["likely"] = []
        if crashed:
            state["saw_crash"] = True
            state["unknown"] += rest
            state["pool"] = half
        else:
            state["cleared"] += _atoms_of(state, half)
            state["pool"] = rest
        if len(state["pool"]) == 1:
            _enter_group(state, state["pool"][0])
    elif phase == "inner":
        inner = state["inner"]
        group = _group(state, inner["group"])
        if inner["stage"] == "base":
            if crashed:
                state["saw_crash"] = True
                inner["pool"], inner["aside"] = list(group["base"]), list(group["rest"])
            else:
                state["cleared"] += group["base"]
                inner["pool"] = list(group["rest"])
            inner["stage"] = "atoms"
        else:
            half = inner.pop("half")
            rest = [a for a in inner["pool"] if a not in half]
            if crashed:
                state["saw_crash"] = True
                inner["aside"] += rest
                inner["pool"] = half
            else:
                state["cleared"] += half
                inner["pool"] = rest
        if len(inner["pool"]) == 1:
            _candidate(state, inner["pool"][0])
    elif phase == "confirm":
        if not crashed:
            return _finish(state, "vanished")
        state["saw_crash"] = True
        state["phase"] = "verify"
    elif phase == "verify":
        state["culprits"].append(state["candidate"])
        return _finish(state, "more" if crashed else "found")
    _plan(state)
    return state


def _finish(state, kind):
    state["phase"] = "done"
    state["test"] = None
    state["result"] = {"kind": kind, "atoms": list(state["culprits"]), "time": time.time()}
    return state


def stop(state):
    """Give up: everything goes back to how it was."""
    if not state["result"]:
        state["culprits"] = []
        _finish(state, "stopped")
    return state


def wanted_on(state):
    """The atoms that should be switched on right now."""
    if state["test"]:
        return set(state["test"]["on"])
    return set(state["atoms"]) - set(state["culprits"])       # finished: everything back, the culprit stays off


def steps_left(state):
    """A fair guess of how many more starts the search needs."""
    if state["result"]:
        return 0
    phase = state["phase"]
    if phase in ("verify",):
        return 1
    if phase == "confirm":
        return 2
    if phase == "inner":
        inner = state["inner"]
        size = len(_group(state, inner["group"])["rest"]) if inner["stage"] == "base" else len(inner["pool"])
        return (1 if inner["stage"] == "base" else 0) + int(math.ceil(math.log(max(size, 1), 2))) + 1
    groups = len(state["pool"])
    biggest = max([len(g["base"] + g["rest"]) for g in state["groups"]] or [1])
    return (1 if phase == "baseline" else 0) + int(math.ceil(math.log(max(groups, 1), 2))) + (
        1 if biggest > 1 and groups <= 4 else 0) + 1


def describe(state):
    """What the interface shows about the search."""
    atoms = state["atoms"]
    result = state["result"]
    out = {
        "active": result is None, "phase": state["phase"], "step": state["steps"] + (0 if result else 1),
        "left": steps_left(state), "total": len(atoms), "started": state["started"],
        "mods": sum(1 for a in atoms.values() if a["kind"] == "mod"),
        "addons": sum(1 for a in atoms.values() if a["kind"] == "addon"),
        "log": state["log"][-12:], "result": None, "on": None, "what": None, "candidate": None,
    }
    if state["test"]:
        out["on"] = len(state["test"]["on"])
        out["what"] = state["test"]["what"]
    if state["candidate"] and not result:
        out["candidate"] = atoms[state["candidate"]]["name"]
    if result:
        names = [atoms[a]["name"] for a in result["atoms"]]
        out["result"] = {"kind": result["kind"], "names": names, "atoms": list(result["atoms"]),
                         "kinds": [atoms[a]["kind"] for a in result["atoms"]], "steps": state["steps"],
                         "text": result_text(result["kind"], names, [atoms[a]["kind"] for a in result["atoms"]])}
    return out


def result_text(kind, names, kinds):
    name = names[0] if names else ""
    thing = "add-on file" if kinds and kinds[0] == "addon" else "mod"
    if kind == "found":
        return ("Found it: the game crashes with %s switched on and runs without it. The %s is switched off now; "
                "everything else is back the way it was." % (name, thing))
    if kind == "more":
        return ("%s is part of it: the tests narrowed the crash down to this %s, but the game still crashed with only it "
                "switched off. So there is a second cause, or the crash needs two mods together. It is left switched off; "
                "run the search again to find the other one." % (name, thing))
    if kind == "not_these":
        return ("The game crashed even with everything in this search switched off, so none of these causes it. "
                "Everything is back the way it was.")
    if kind == "vanished":
        return ("The game no longer crashed with everything switched back on. Either the crash does not happen every time, "
                "or switching the mods off and on made the game rebuild its scripts and that cured it. Everything is back "
                "the way it was.")
    return "The search was stopped. Everything is back the way it was."
