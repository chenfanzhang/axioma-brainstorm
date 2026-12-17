# Contributing

Use a small synthetic example to describe the problem. For an adapter change, include the client version and a test using a simulated client. Never submit credentials, real messages, workspace paths, session IDs, private URLs or screenshots of real meetings.

From the repository root on macOS with Python 3.11 or newer, run

```sh
python3 -B -E -s -W error::ResourceWarning -m unittest -q
python3 -B -E -s tools/check_demo.py
python3 -B -E -s tools/check_pairing.py
node --check ui.js
node --check i18n.js
```

The first three checks use only Python and the local machine. Node is optional for validating the browser scripts. The demo test uses an ephemeral local HTTP listener. No provider credentials are needed.

Keep English and Chinese messages aligned. Preserve explicit source selection, one active speaker per room, cancellation, a bounded request count and clear separation of recommendations from user decisions. A failed resume must never silently create an unrelated session.

Use synthetic fixtures for browser captures. Report security concerns privately as described in [SECURITY.md](SECURITY.md).

### Optional native smoke check

On a Mac with Xcode Command Line Tools, run `bash tools/build_macos.sh` and then `python3 -B -E -s tools/check_macos.py` in a graphical session. The check uses a temporary home, exercises an empty room in a hidden WebKit view and verifies duplicate launch and shutdown handling. No provider turns are requested. Rebuild after changing the bundled source.

Run `node --test tools/check_ui.cjs` with a local Chrome or Chromium build for the six optional English and Chinese browser checks. Set `CHROME` to the executable path if needed. Each check uses a fresh temporary browser profile and a synthetic fixture.
