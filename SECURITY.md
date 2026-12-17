# Security and data boundaries

This release candidate is for a single trusted user on a Mac. It has no team access controls. Keep the listener on loopback and the launch link private. Do not expose it through a tunnel, relay, shared desktop or reverse proxy.

## What stays on your computer

- The web server binds to 127.0.0.1 on a random port. Its browser link includes a random bearer secret in the fragment. The UI removes the fragment and keeps the key in session storage. The application checks the local host, origin and key for browser API access.
- Real room data is stored in plaintext in `~/Library/Application Support/Axioma Brainstorm Community/`. This includes room text, decisions, client IDs, model settings and work directories. Stop the server before deleting that directory. Copies retained by system backups, clients or providers have separate lifecycles.
- Demo mode uses a temporary directory, scripted replies and no client integrations. A normal shutdown removes the directory. A crash may leave temporary files behind.
- At startup the real app checks for executables. Model discovery starts when you click **Load models**. Opening the session picker checks supported local session metadata. No history is preselected.

### Optional native window

The local Mac build contains an explicit list of source files. It runs the bundled server with a separately installed Python runtime. It checks the local listener's owner, working directory, lock and interface before using the private launch link. A nonpersistent WebKit view accepts navigation only to this local service. The app uses the same Community storage as the browser version and does not install a login item. Number labels contain no room text. A client may still create a title from the first message on its own.

## When data leaves the app

The local clients can contact their providers for sign-in, catalogs and generation. Shared messages, pinned decisions and relevant room history go to participating clients. A reply can carry information from a chosen branch or a paired window into the shared transcript and onward to other providers. An @mention selects a speaker. It does not create a private channel. Stop or skip cannot withdraw a request already sent.

The adapters request discussion-only behavior and use different restrictions. Codex is asked for a read-only session with web search disabled. Claude Code is launched with an empty tool list and strict MCP configuration. The Antigravity adapter requests a restricted guest, plan mode and a direct Gemini selection. The app rejects unexpected actions where the client protocol exposes them. These checks cannot certify everything the client does internally. In particular, read-only access can still include reads. Client settings, plugins, previous sessions, account policies, model availability and automatic context loading can matter.

Use an isolated account and fresh sessions with fictional inputs first. Do not share customer material, account secrets or data you are not allowed to submit to all participating providers. Treat model suggestions as untrusted and verify before acting. This app does not require a provider key in its configuration. You are responsible for using clients and accounts permitted for this workflow.

## Optional original-window access

The experimental MCP connector is off by default. The one-time invitation is a capability. The connector cannot attest the identity of the window holding it or enforce its tool policy. Only enable it in a setting where all other tools and workspace access are restricted independently. See [MCP.md](MCP.md).

## Reporting

Use the repository's private vulnerability reporting channel when enabled, or contact the maintainer privately. Do not open a public issue containing sensitive details. Include the version, operating system and a minimal synthetic reproduction.
