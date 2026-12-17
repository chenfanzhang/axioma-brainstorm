# Axioma Brainstorm

**Put Codex, Claude Code and Gemini in one room.** Ask once, jump in while they discuss, and let a chair follow up on disagreements.

[中文说明](README.zh-CN.md) · [How sessions work](#where-the-context-comes-from) · [Security](SECURITY.md) · [Contributing](CONTRIBUTING.md)

![Scripted demo of a Friday launch decision, a human comment and a follow-up to Gemini](docs/demo.gif)

*Scripted walkthrough of the real interface. The demo uses no AI accounts. [View the final recommendation](docs/decision.png).*

## Try it on macOS

Download and unpack the source. You need **Python 3.11 or newer** and a browser. The app uses the Python standard library. No pip install, browser extension or build step is required.

**No client accounts?** Double-click **Try Demo.command** or run this in the project folder.

```sh
python3 -B -E -s brainstorm.py --demo
```

Click **Load the demo question**, then **Run demo**. Decide whether to invite ten testers or open a public beta. Type a comment as the replies arrive. The chair asks Gemini for a release threshold and posts a recommendation. The replies follow a fixed script even if you change the question. Stopping the demo server clears its temporary room on a normal exit.

**Use real clients.** Start a separate live server with **Start Brainstorm.command** or run

```sh
python3 -B -E -s brainstorm.py
```

Keep the terminal open. Press Control+C to stop. For a terminal-only launch add `--no-open` and keep the printed URL secret. If macOS restricts a downloaded launcher, inspect the source and use the Python command.

### Optional Mac app

Use an up-to-date Mac with recent Xcode Command Line Tools. The app targets macOS 12 or newer and needs system WebKit support for `dialog.showModal()` and `crypto.randomUUID()`. Older systems have not been tested. Run this command once from the source folder.

```sh
bash tools/build_macos.sh
```

Open **build/Brainstorm Community.app**. The local build bundles the interface and server source and uses Python 3.11+ from Homebrew or python.org. It is signed locally for your Mac. Quit an existing Community terminal server before switching. The red close button hides the window and preserves the draft. Choose Quit or press ⌘Q to stop the server the app started. Finish or stop active discussions first. The optional original-window connector stays disabled in this app. Use the browser launcher for the scripted demo and the opt-in connector.

## Your first live discussion

1. **Check your clients.** Install and sign in to the participants you want to use. For the full discussion, start with all three. If only one is available, address it with `@Codex`, `@Claude` or `@Gemini` at the start of your message.
2. **Start fresh or choose a source.** Each seat starts empty. Before its first turn, **Choose** lets you opt into a compatible session. **Load models** queries the clients for model options and may contact their services. **Auto** leaves selection to the adapter and client.
3. **Pick a chair and ask.** In **Discussion**, each participant gets a turn. The chair can then ask one or two participants a targeted question, make a recommendation, name missing evidence or ask you for a decision. A skipped or failed turn is never a vote.
4. **Join in.** Press Enter to send and Shift+Enter for a newline. The current speaker can finish. The next speaker receives your message. A pending chair assessment is refreshed before publication if you add new information. **Pin a decision** records your choice without contacting a model.

Try a small decision with an observable answer.

> Our meetup has a budget of 5000 points. The large room costs 4100 and the small room costs 3000. Both fit. Prefer the large room if affordable. Ask Claude to check the arithmetic before deciding.

While someone is speaking, add **“The final budget is 3500 points.”** A good result recommends the small room and reports 500 points left.

## Returning to a discussion

Each room has a stable local number, such as **#005**, even when two titles are identical. Each participating client resumes its own session by ID in that room. For supported new sessions, the app requests the display name `Brainstorm-005` without an extra model turn. Titles are cosmetic. The app preserves existing names on resume. A client can decline a rename without losing its reply.

## Where the context comes from

| Client | Local integration | Continuity |
| --- | --- | --- |
| [Codex](https://developers.openai.com/codex/app-server/) | Codex app server over stdio, using the bundled macOS executable if available or `codex` on PATH | Fork a selected thread and resume the room's thread |
| [Claude Code](https://code.claude.com/docs/en/cli-reference) | `claude` in print mode | Fork a selected session and resume the resulting session |
| [Gemini via Antigravity](https://antigravity.google/docs/cli/acp/) | `agy acp` with a direct Gemini model | Fork or resume a compatible agy session |

Support depends on client versions, permissions and sign-in. A branch inherits the history the client can restore at fork time. Later private messages do not sync. A failed resume is surfaced. Change the source by starting a new room. An optional [experimental MCP connector](MCP.md) can invite an original window and is off by default.

## Boundaries

- **Local interface, provider-backed generation.** Real clients may submit room content to their services and use account quotas. A branch or paired window can reveal previous context in its reply. Check that the material can be shared with every participant. Never paste secrets.
- **One speaker at a time.** A discussion allows five rounds and up to 17 requests including assessment updates and one possible format retry. Skip and Stop cannot retract requests already submitted. Use **One round** or **Peer review** for a fixed format.
- **You decide.** A recommendation has no approval or execution authority. An incomplete discussion may end without a recommendation. Client permissions and internal behavior vary.
- **Local history.** Live rooms use plaintext SQLite under `~/Library/Application Support/Axioma Brainstorm Community/`. [Read storage, cleanup and permission details](SECURITY.md).

This is a single-user macOS release candidate. The clients are installed separately. This independent project is not affiliated with their providers.

## Development

[Run the offline checks](CONTRIBUTING.md) · [Release notes](CHANGELOG.md) · [MIT license](LICENSE)
