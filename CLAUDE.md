# vigilo-pain-reliever

A personal tool that reads Vigilo (Norwegian school portal) and surfaces only
the messages that need a human. See `README.md` for what it does and
`DESIGN.md` for what was verified against the live portal.

Skills: `vigilo` for operating it, `vigilo-dev` for changing it.

Run it with the repo venv: `./.venv/bin/vigilo …`

## Two things that must stay true

**The API client never writes.** One primitive, `_get`; no `_post`/`_put`/
`_delete`. Vigilo's `PUT /read-status` would mark the user's own inbox read and
destroy the signal this tool exists to surface. Never drive the SPA to read
messages either — rendering a thread fires that PUT as a side effect.

**Silence is never a valid failure mode.** An auth failure must never render as
"no new messages". Typed errors, distinct exit codes, a staleness watchdog and a
child-count canary all exist for this. Do not add blanket exception handlers to
`auth.py` or `client.py`.

## Personal data

`/children/my` returns fødselsnummer (Norwegian national identity numbers),
home addresses and contact details for the account's children. The tool discards
them on ingest. Never print them, and in any ad-hoc probe script print keys and
counts rather than raw API responses.

Household specifics — who the children are, which school each attends, what this
family treats as urgent — live in `~/.vigilo-pain-reliever/profile.md`, outside
the repo. Nothing identifying belongs in version control.
