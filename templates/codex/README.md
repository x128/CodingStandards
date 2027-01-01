# Codex chat

When provisioning a Codex environment, include [chat.md](chat.md) once in the user's active
instructions under `CODEX_HOME` (default `~/.codex`). Use `AGENTS.md` in a fresh home. If
`AGENTS.override.md` is active, use that file instead. Keep existing instructions and skip
equivalent rules. This affects all projects in that Codex home.

Keep the text out of project instructions and shared skills. A checkout alone does not install user
instructions. A separate cloud environment needs its own provisioning.
