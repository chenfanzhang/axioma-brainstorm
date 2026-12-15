# Changelog

## 0.1.0-rc.1

Initial macOS release candidate for local evaluation.

- Ask one question, join the conversation while someone is speaking and review the chair's recommendation or open questions.
- Use a fresh session for each participant or explicitly select a compatible native branch. Model choices are scoped to the room.
- Switch between English and Simplified Chinese. Pinned decisions carry over within the same room.
- Try the temporary scripted demo without installing model clients.
- Model discovery starts on demand. The experimental original-window bridge requires a separate launch flag.

### Limitations

This is a single-user Mac application. The local database is plaintext. Real exchanges can reach external providers. Session restoration and model availability vary across clients. The app neither monitors nor certifies every operation performed internally by a provider client. Original-window isolation has not been independently verified. See [security notes](SECURITY.md).
