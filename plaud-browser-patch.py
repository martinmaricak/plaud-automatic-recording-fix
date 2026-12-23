#!/usr/bin/env python3
"""
plaud-browser-patch.py: make Plaud Desktop (macOS) auto-detect calls in browsers it doesn't know.

WHY
  Plaud Desktop notices a call when an app turns on the microphone. It then checks
  that app's process name against a list built into the app. To count as a browser,
  the name must contain chrome, arc, safari, firefox or msedge. Any other browser
  (Dia, Ardia, Helium, Phi, Zen, Orion, Vivaldi, Opera, Microsoft Edge on Mac, ...)
  is ignored, so recording never auto-starts for a Google Meet call in it.

WHAT IT DOES
  The list lives in /Applications/Plaud.app/Contents/Resources/app.asar. It contains
  a few Windows-only entries ("something.exe") that can never match on a Mac. This
  script overwrites those with entries for the chosen browsers, counted as Arc. Each
  new entry has exactly the same byte length as the one it replaces, so nothing else
  in the file moves. The original file is backed up first, and --restore puts it back.
  Plaud's "meeting detected" popup may label the call as Arc; that is cosmetic.

USAGE
  python3 plaud-browser-patch.py --list                 browsers installed here, and whether Plaud detects them
  python3 plaud-browser-patch.py --dry-run Dia Helium   show what would change; changes nothing
  python3 plaud-browser-patch.py Dia Helium             apply (each browser: app name, .app path or process name)
  python3 plaud-browser-patch.py --status               what the installed Plaud has now
  python3 plaud-browser-patch.py --restore              put back Plaud's original file
  Then quit Plaud (menu bar icon > Quit) and open it again.
  After every Plaud update, run the same apply command again (updates replace the file).
  Applying again with a different browser list replaces the previous choice.

INSTRUCTIONS FOR AN AI AGENT RUNNING THIS FOR SOMEONE
  1. Run --list. Take the browsers the person uses for calls that show "NOT detected".
     If it is unclear which ones they use, ask. The number of free slots is the limit.
  2. Run --dry-run with those browsers and tell the person what will change.
  3. Run the apply command.
     Exit code 2 means macOS blocked the write (the "App Management" protection). Do not
     work around it: no sudo, no re-signing, no disabling SIP or Gatekeeper. Instead:
       - open the settings page:  open "x-apple.systempreferences:com.apple.preference.security?Privacy_AppBundles"
       - ask the person to turn on Terminal there (if missing: "+" > Applications > Utilities > Terminal)
       - give them the exact apply command (absolute path to this file) to run in the macOS
         Terminal app. An agent's own shell usually has its own permission identity (Claude
         Code inside the Claude desktop app does), so allowing "Claude" there does not help.
       - when they say it ran, run --status to confirm.
  4. Ask whether Plaud is recording right now. Only if it is not:  killall Plaud; open -a Plaud
  5. On the next call in that browser, Plaud's log should show "appName=<Browser> isActive=true"
     with no "blackList" line for it:  ~/Library/Application Support/Plaud/logs/log-<date>.log
  Never re-sign Plaud.app: that resets its microphone and screen-recording permissions and
  can log the person out. macOS still opens Plaud after this patch.

EXIT CODES  0 ok / nothing to do, 1 error (nothing changed), 2 blocked by macOS App Management.
"""
import argparse
import itertools
import os
import plistlib
import re
import shutil
import sys

DEFAULT_APP = "/Applications/Plaud.app"
BACKUP_DIR = os.environ.get("PLAUD_PATCH_BACKUP_DIR") or os.path.expanduser("~/.local/share/plaud-browser-patch")
APP_DIRS = ["/Applications", os.path.expanduser("~/Applications"), "/Applications/Setapp"]
FUSE_SENTINEL = b"dL7pKGdnNz796PbbjQWNKmHXBZaB9tsX"
ASAR_INTEGRITY_FUSE = 4  # index of EnableEmbeddedAsarIntegrityValidation
# Plaud Desktop versions this script was checked against. It also runs on other versions, as
# long as every safety check in parse() still recognises Plaud's code.
TESTED_PLAUD_VERSIONS = ("1.3.14", "4.5.0")
# Plaud's matching rule: loop over the list, take the first key contained in the app's name.
RULE_RE = re.compile(rb"for \(const (\w+) of knownAppNames\) \{\s*if \(([\w.]+?)(\.toLowerCase\(\))?\.includes\(\1\[0\]\)\)")
ENTRY_RE = re.compile(rb'\[\s*"([^"\\\n]+)"\s*,\s*"([^"\\\n]+)"\s*\]')


def die(msg, code=1):
    sys.stdout.flush()
    print(msg, file=sys.stderr)
    sys.exit(code)


# ---------- reading Plaud ----------

class Plaud:
    def __init__(self, app):
        self.app = app
        self.asar = os.path.join(app, "Contents/Resources/app.asar")
        if not os.path.isfile(self.asar):
            die(f"Plaud not found at {app} (use --app to point at it).")
        with open(os.path.join(app, "Contents/Info.plist"), "rb") as f:
            self.version = plistlib.load(f).get("CFBundleShortVersionString", "unknown")
        self.backup = os.path.join(BACKUP_DIR, f"app.asar.{self.version}.orig")

    def read(self):
        with open(self.asar, "rb") as f:
            return f.read()

    def asar_integrity_check_on(self):
        fw = os.path.join(self.app, "Contents/Frameworks/Electron Framework.framework/Electron Framework")
        try:
            with open(os.path.realpath(fw), "rb") as f:
                data = f.read()
        except OSError:
            return None
        i = data.find(FUSE_SENTINEL)
        if i < 0:
            return None
        fuses = data[i + len(FUSE_SENTINEL) + 2:]
        return fuses[ASAR_INTEGRITY_FUSE] == ord("1")


def matches_lowercased_name(data):
    """True if Plaud still checks whether the lowercased app name contains a list key.

    1.3.14 lowercases inside the loop:   if (x.appName.toLowerCase().includes(pair[0]))
    4.5.0 lowercases just before it:     const lower = name.toLowerCase(); ... if (lower.includes(pair[0]))
    """
    rules = list(RULE_RE.finditer(data))
    if len(rules) != 1:
        return False
    rule = rules[0]
    if rule.group(3):
        return True
    before = data[max(0, rule.start() - 200):rule.start()]
    return re.search(rb"const " + re.escape(rule.group(2)) + rb" = [\w.]+\.toLowerCase\(\);\s*$", before) is not None


def parse(data):
    """Find Plaud's app-name list and the rules around it. Exits if the code changed shape."""
    start = data.find(b"const knownAppNames")
    if start < 0 or data.count(b"const knownAppNames") != 1:
        die("Could not find Plaud's app-name list (knownAppNames); this Plaud version works differently. Nothing changed.")
    open_at = data.find(b"new Map([", start)
    close = re.compile(rb"\]\s*\)").search(data, open_at)
    if open_at < 0 or not close or open_at - start > 100:
        die("Plaud's app-name list has an unexpected shape. Nothing changed.")
    body_start, body_end = open_at + len(b"new Map(["), close.start()
    entries = []
    for m in ENTRY_RE.finditer(data, body_start, body_end):
        entries.append({
            "key": m.group(1).decode(), "val": m.group(2).decode(),
            "start": m.start(), "end": m.end(),
        })
    if not entries:
        die("Plaud's app-name list is empty or unreadable. Nothing changed.")

    if not matches_lowercased_name(data):
        die("Plaud no longer matches app names the way this script expects. Nothing changed.")
    m = re.search(rb"const browserAppNames = \[([^\]]*)\]", data)
    browsers = [b.decode() for b in re.findall(rb'"([^"]+)"', m.group(1))] if m else []
    m = re.search(rb"const supportMeetingAppKeysGlobal = \[([^\]]*)\]", data)
    if not browsers or not m or b'"browser"' not in m.group(1):
        die("Plaud's browser rules changed (browserAppNames / supportMeetingAppKeysGlobal). Nothing changed.")
    return entries, browsers


def is_ours(e):
    return e["val"] == "arc" and e["key"] != "arc"


def is_slot(e):
    return e["key"].endswith(".exe") or is_ours(e)


def resolve(process_name, entries):
    """Plaud's rule: the first list key contained in the lowercased process name wins."""
    n = process_name.lower()
    for e in entries:
        if e["key"] in n:
            return e
    return None


def detected(process_name, entries, browsers):
    e = resolve(process_name, entries)
    return e is not None and e["val"] in browsers


# ---------- browsers on this Mac ----------

def installed_apps():
    seen = set()
    for d in APP_DIRS:
        if not os.path.isdir(d):
            continue
        for name in sorted(os.listdir(d)):
            path = os.path.join(d, name)
            if name.endswith(".app") and path not in seen:
                seen.add(path)
                yield path


def app_info(path):
    try:
        with open(os.path.join(path, "Contents/Info.plist"), "rb") as f:
            return plistlib.load(f)
    except Exception:
        return {}


def is_browser(info):
    for t in info.get("CFBundleURLTypes", []) or []:
        schemes = [s.lower() for s in t.get("CFBundleURLSchemes", []) or []]
        if "http" in schemes or "https" in schemes:
            return True
    return False


def process_name_for(arg):
    """App name, .app path or raw process name -> (process name, app path or None)."""
    path = None
    if arg.endswith(".app") and os.path.isdir(arg):
        path = arg
    else:
        want = arg.lower().removesuffix(".app")
        for p in installed_apps():
            if os.path.basename(p)[:-4].lower() == want:
                path = p
                break
    if path:
        info = app_info(path)
        return info.get("CFBundleExecutable") or os.path.basename(path)[:-4], path
    return arg, None


# ---------- planning and writing ----------

def entry_bytes(key, length):
    head = f'["{key}", "arc"'.encode()
    pad = length - len(head) - 1
    return None if pad < 0 else head + b" " * pad + b"]"


def make_plan(entries, browsers, names):
    """Assign each browser a free slot so that, after the change, Plaud detects all of them."""
    keys = []
    for n in names:
        k = n.lower()
        if not k or any(c in k for c in '"\\\n') or not k.isascii():
            die(f"Can't use the name {n!r} (needs plain ASCII without quotes).")
        if k not in keys:
            keys.append(k)
    slots = [i for i, e in enumerate(entries) if is_slot(e)]
    if len(keys) > len(slots):
        die(f"Plaud's list only has {len(slots)} free slots; {len(keys)} browsers were asked for.")
    for perm in itertools.permutations(slots, len(keys)):
        new = [dict(e) for e in entries]
        ok = True
        for k, i in zip(keys, perm):
            b = entry_bytes(k, entries[i]["end"] - entries[i]["start"])
            if b is None:
                ok = False
                break
            new[i]["key"], new[i]["val"], new[i]["bytes"] = k, "arc", b
        if ok and all(detected(k, new, browsers) for k in keys):
            return dict(zip(perm, keys)), new
    die("Couldn't fit those browser names into Plaud's free slots (names too long, or "
        "shadowed by another entry). Try fewer browsers. Nothing changed.")


def write_in_place(plaud, data, rerun_cmd):
    tmp = plaud.asar + ".patch-tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        os.chmod(tmp, 0o644)
        os.replace(tmp, plaud.asar)  # atomic; a running Plaud keeps its old copy until restart
    except PermissionError:
        if os.path.exists(tmp):
            os.remove(tmp)
        die("macOS blocked the write into Plaud.app (App Management protection). Nothing changed.\n"
            "Turn on Terminal in System Settings > Privacy & Security > App Management, then run\n"
            f"this in the macOS Terminal app:\n\n  {rerun_cmd}\n", code=2)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def original_bytes(plaud, current):
    """The unpatched file: the current one, or the backup if it is already patched."""
    entries, _ = parse(current)
    if not any(is_ours(e) for e in entries):
        return current
    if not os.path.isfile(plaud.backup):
        die(f"Plaud is already patched but there is no backup at {plaud.backup}. "
            "Reinstall Plaud to get a clean copy, then run this again.")
    with open(plaud.backup, "rb") as f:
        orig = f.read()
    if len(orig) != len(current):
        die(f"The backup at {plaud.backup} doesn't match this Plaud. Reinstall Plaud, then run this again.")
    return orig


def plaud_running():
    return os.system("pgrep -x Plaud >/dev/null 2>&1") == 0


# ---------- commands ----------

def cmd_list(plaud):
    entries, browsers = parse(plaud.read())
    free = sum(1 for e in entries if is_slot(e))
    print(f"Plaud {plaud.version}: {free} free slots\n")
    print(f"{'Browser':22} {'Process name':22} Plaud")
    for p in installed_apps():
        info = app_info(p)
        if not is_browser(info) or os.path.basename(p) == "Plaud.app":
            continue
        proc = info.get("CFBundleExecutable") or os.path.basename(p)[:-4]
        ok = "detected" if detected(proc, entries, browsers) else "NOT detected"
        print(f"{os.path.basename(p)[:-4]:22} {proc:22} {ok}")
    print("\n(Apps that open web links. Only browsers used for calls matter.)")


def cmd_status(plaud):
    entries, browsers = parse(plaud.read())
    ours = [e["key"] for e in entries if is_ours(e)]
    fuse = plaud.asar_integrity_check_on()
    print(f"Plaud {plaud.version} at {plaud.app}")
    print(f"  tested with this version: {'yes' if plaud.version in TESTED_PLAUD_VERSIONS else 'no'}"
          f" (tested: {', '.join(TESTED_PLAUD_VERSIONS)})")
    print(f"  patched browsers: {', '.join(ours) if ours else 'none'}")
    print(f"  free slots: {sum(1 for e in entries if is_slot(e))}")
    print(f"  backup: {plaud.backup if os.path.isfile(plaud.backup) else 'none'}")
    print(f"  Electron file-integrity check: {'ON (patching not possible)' if fuse else 'off' if fuse is False else 'unknown'}")


def cmd_restore(plaud, rerun_cmd):
    if not os.path.isfile(plaud.backup):
        die(f"No backup for Plaud {plaud.version} at {plaud.backup}.")
    with open(plaud.backup, "rb") as f:
        write_in_place(plaud, f.read(), rerun_cmd)
    print(f"Restored Plaud {plaud.version}'s original file.")
    if plaud_running():
        print("Quit Plaud (menu bar icon > Quit) and open it again.")


def cmd_apply(plaud, names, dry_run, rerun_cmd):
    fuse = plaud.asar_integrity_check_on()
    if fuse:
        die("This Plaud build verifies its own files at launch, so a patched Plaud would not start. Nothing changed.")
    if fuse is None:
        die("Couldn't read Plaud's Electron settings to confirm patching is safe. Nothing changed.")

    current = plaud.read()
    base = original_bytes(plaud, current)
    entries, browsers = parse(base)

    if plaud.version not in TESTED_PLAUD_VERSIONS:
        print(f"  note: not tested with Plaud {plaud.version} (tested: {', '.join(TESTED_PLAUD_VERSIONS)}), "
              "but its code passes this script's checks")

    resolved = []
    for n in names:
        proc, path = process_name_for(n)
        note = f"from {path}" if path else "no app with that name found; using it as typed"
        resolved.append(proc)
        print(f"  {n}: process name '{proc}' ({note})")
    need = [p for p in resolved if not detected(p, entries, browsers)]
    for p in resolved:
        if p not in need:
            print(f"  '{p}' is already detected by Plaud; no change needed for it.")
    if not need:
        print("Nothing to patch.")
        return

    assignment, new_entries = make_plan(entries, browsers, need)
    for i, k in assignment.items():
        print(f"  slot {entries[i]['key']!r} -> {k!r} (counted as a browser)")
        if len(k) < 4:
            print(f"    note: any app whose name contains '{k}' and uses the mic will count as a browser call")

    patched = bytearray(base)
    for i in assignment:
        e = new_entries[i]
        assert len(e["bytes"]) == e["end"] - e["start"]
        patched[e["start"]:e["end"]] = e["bytes"]
    patched = bytes(patched)
    assert len(patched) == len(base)
    check, _ = parse(patched)
    assert all(detected(k, check, browsers) for k in assignment.values())

    if dry_run:
        print("Dry run: nothing changed.")
        return
    if patched == current:
        print(f"Plaud {plaud.version} already has exactly this patch.")
        return

    os.makedirs(BACKUP_DIR, exist_ok=True)
    if base is current and not os.path.isfile(plaud.backup):
        shutil.copy2(plaud.asar, plaud.backup)
        print(f"Backed up the original to {plaud.backup}")
    write_in_place(plaud, patched, rerun_cmd)

    after, _ = parse(plaud.read())
    if not all(detected(k, after, browsers) for k in assignment.values()):
        die("The file was written but the check failed. Run with --restore.")
    print(f"Patched Plaud {plaud.version}: {', '.join(assignment.values())} now count as browsers.")
    if plaud_running():
        print("Quit Plaud (menu bar icon > Quit) and open it again for this to take effect.")


def main():
    ap = argparse.ArgumentParser(
        description="Make Plaud Desktop (macOS) auto-detect calls in extra browsers. See the top of this file.")
    ap.add_argument("browsers", nargs="*", help="browser app names, .app paths or process names")
    ap.add_argument("--list", action="store_true", help="show installed browsers and whether Plaud detects them")
    ap.add_argument("--status", action="store_true", help="show what the installed Plaud has now")
    ap.add_argument("--restore", action="store_true", help="put back Plaud's original file")
    ap.add_argument("--dry-run", action="store_true", help="show the change without making it")
    ap.add_argument("--app", default=DEFAULT_APP, help=f"Plaud.app location (default {DEFAULT_APP})")
    a = ap.parse_args()

    if sys.platform != "darwin":
        die("This script is for Plaud Desktop on macOS only.")
    plaud = Plaud(a.app)
    me = os.path.abspath(__file__)
    args = " ".join(f'"{x}"' if " " in x else x for x in sys.argv[1:])
    rerun_cmd = f'python3 "{me}" {args}'.rstrip()

    if a.list:
        cmd_list(plaud)
    elif a.status:
        cmd_status(plaud)
    elif a.restore:
        cmd_restore(plaud, rerun_cmd)
    elif a.browsers:
        cmd_apply(plaud, a.browsers, a.dry_run, rerun_cmd)
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
