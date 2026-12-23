# Fix Plaud's automatic recording
Make **Plaud Desktop on macOS** start recording automatically for calls in browsers it doesn't recognise.

> Unofficial. Not affiliated with or endorsed by PLAUD. This changes a file inside Plaud.app on your Mac. Read [What it changes](#what-it-changes) first and use it at your own risk.

## The problem

Plaud Desktop starts recording, or offers to, when it sees a call begin. For a call in a browser (e.g. Google Meet), that only works in a few recognised browsers. Switch to another browser and Plaud stays quiet.

Plaud notices a call when an app turns on the microphone. It then checks that app's process name against a list built into the app. To count as a browser, the lowercased name must contain `chrome`, `arc`, `safari`, `firefox` or `msedge`. Every other browser goes on Plaud's ignore list, and its log says so:

```
audioSessionDetector monitorObj notifyType=1 appName=Helium isActive=true
audioSessionDetector blackList reason=blacklisted app=Helium
```

## What it does

Plaud's list includes a few Windows-only entries, such as `"tblive.exe"`, that can never match on a Mac. The script replaces them with entries for your browsers, counted as Arc. Each new entry has exactly the same byte length as the one it replaces, so nothing else in Plaud's file moves.

## Requirements

- macOS with Plaud Desktop, in one of the [tested versions](#tested-plaud-versions). Tested on macOS 26.
- `python3` (3.9 or newer). If it's missing, macOS offers to install Apple's command line tools the first time you run it.

## Tested Plaud versions

| Plaud Desktop | Patch applies and restores | Patched Plaud starts | Real calls recorded automatically |
|---|---|---|---|
| **4.5.0** | yes | yes | not confirmed yet |
| **1.3.14** | yes | yes | yes |

`python3 plaud-browser-patch.py --status` shows your Plaud version and whether it's a tested one. On any other version the script still checks Plaud's code before it writes. It goes ahead with a note if everything looks as expected, and otherwise stops without changing anything.

## Use

```bash
python3 plaud-browser-patch.py --list                 # browsers on this Mac, and whether Plaud detects them
python3 plaud-browser-patch.py --dry-run Dia Helium   # show what would change; changes nothing
python3 plaud-browser-patch.py Dia Helium             # apply
python3 plaud-browser-patch.py --status               # what the installed Plaud has now
python3 plaud-browser-patch.py --restore              # put back Plaud's original file
```

Name each browser by its app name (`Dia`), its `.app` path, or the exact process name. Then quit Plaud (menu bar icon → Quit) and open it again.

Running it again with a different list of browsers replaces the earlier choice. Both tested versions have room for **4** extra browsers.

### macOS may block it: App Management

macOS protects installed apps from being changed by other apps. If the script prints "macOS blocked the write" (exit code 2), nothing was changed:

1. Open System Settings → Privacy & Security → App Management.
2. Turn on **Terminal**. If it isn't listed, click "+" and pick Applications → Utilities → Terminal.
3. Run the same command again in the Terminal app.

AI coding agents usually run commands under their own identity for these permissions. Claude Code inside the Claude desktop app is one example. Turning on the agent's main app may not cover them, so running the command in Terminal yourself is the reliable route.

### After a Plaud update

Updates replace the patched file. Run the same apply command again, then quit and reopen Plaud. If a new Plaud version changes the code this script relies on, the script stops and changes nothing.

## Using it with an AI agent

The top of `plaud-browser-patch.py` has step-by-step instructions written for an agent. Hand it the file with something like:

> Attached is plaud-browser-patch.py. It makes Plaud Desktop on my Mac start recording automatically for calls in browsers Plaud doesn't recognise. Read the instructions at the top of the file and follow them. Include these browsers: **Dia, Zen**. If you're not sure which I use for calls, run `--list` and ask me. Show me the dry run first, then apply it, and restart Plaud only after checking I'm not recording.

## What it changes

- **One file:** `/Applications/Plaud.app/Contents/Resources/app.asar`. The original is copied to `~/.local/share/plaud-browser-patch/app.asar.<version>.orig` first, and `--restore` puts it back.
- **Plaud's code signature no longer matches.** macOS still opens Plaud once it's been approved, and its microphone and screen-recording permissions and your login stay as they are. Don't re-sign the app: that would reset those permissions.
- **Before writing, the script checks that:**
  - Plaud's app-name list, matching rule and browser rules look the way it expects
  - this Plaud build doesn't verify its own files at launch (Electron's `EnableEmbeddedAsarIntegrityValidation` fuse is off). If it did, a patched Plaud wouldn't start.
  - after the change, every browser you asked for would be detected
- **It writes the new file in one step.** A running Plaud keeps using the old copy until you restart it.
- **Short names match broadly.** Plaud checks whether the process name *contains* the entry. With an entry like `dia`, any app whose name contains "dia" and uses the microphone counts as a browser call. The script warns about names shorter than 4 letters.
- **Cosmetic:** Plaud's "meeting detected" popup may call the browser "Arc".

This repository contains no Plaud code. The script edits your installed copy in place.

## How to check it worked

Start a Google Meet call in the browser you added. Plaud should react the way it does for Chrome. Its log, at `~/Library/Application Support/Plaud/logs/log-<date>.log`, shows `appName=<Browser> isActive=true` with no `blackList` line for that browser.

## Testing on a copy

To try the script without touching your installed Plaud, point it at a copy of the app:

```bash
PLAUD_PATCH_BACKUP_DIR=/tmp/plaud-test-backups python3 plaud-browser-patch.py --app /path/to/copy/Plaud.app Dia
```

## License

MIT. See [LICENSE](LICENSE).
