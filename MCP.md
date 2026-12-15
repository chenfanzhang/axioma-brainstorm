# Optional original-window connector

Most users should start with a fresh session or choose a branch from the participant list. A branch inherits what that client can restore at the time of the fork. New private messages do not automatically sync.

**Experimental.** Original-window access is off by default. Only use a dedicated client configuration that limits the window to the three Brainstorm tools. If you cannot restrict file reads, shell commands and other tools in that client, leave this integration off. Joining a room never grants consent to access files. Replies can reveal prior context. Use a non-sensitive conversation.

1. Stop the normal server. From the repository root run `python3 -B -E -s brainstorm.py --enable-mcp`.
2. Start a new room. Choose a participant's source and select the original-window invitation. The dialog contains a configuration example using this installation's Python interpreter and the absolute path to `bridge.py`. Add it as a local stdio MCP server to a supported client. No API key is required by the bridge.
3. Confirm the window exposes only `brainstorm_join`, `brainstorm_wait` and `brainstorm_say`. Copy the private invitation to that specific window. Never paste the invitation into the group. Invite only one participant per independent tool process.
4. Wait for the participant to show as listening. The window must actively poll. A poll can wait up to 22 seconds. The client should continue waiting during a meeting and submit once for each valid turn. Brainstorm cannot wake a closed or idle client.
5. Unpair from the participant panel when done. If you started without the flag after an earlier pairing, unpair any expired seats or stop the server and restart with the flag.

Invitations expire after ten minutes and can be used once. A new invitation invalidates the old connection. Pairing tokens exist only in memory and expire on restart. Already shared text remains in the room. Turn IDs are specific to the seat. A submission after cancellation, revocation, timeout or a previous submission is rejected. A pairing proves possession of the invitation. It cannot verify model identity or limit the client's permissions.

See [SECURITY.md](SECURITY.md) before connecting a window.
