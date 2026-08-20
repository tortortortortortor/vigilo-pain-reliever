# Vigilo Pain Reliever

[Vigilo](https://vigilo.no) is the platform Norwegian schools and barnehager use
to talk to parents. It sends a lot. Most of it is a weekly newsletter or photos
from the sandpit. Some of it is a consent form with a Friday deadline, or "bring
boots tomorrow", or your child hit their head.

Telling those apart costs a BankID login, every time.

This checks Vigilo for you a few times a day and sends **one** macOS
notification when something actually needs you — and nothing at all when nothing
does.

```
$ vigilo check
2 barn, 367 uleste, 3 nye — varsel sendt

$ vigilo
# Vigilo — torsdag 20. august 10:26

## <child>
### [TRENGER DEG] Påmelding leksehjelp
_tir 18.08 14:50_ · <sender> · **frist 2026-08-20**
> Påmelding til leksehjelp må svarast på i Vigilo innan torsdag
```

## How it gets around the login

Parents can only authenticate through ID-porten/BankID. That cannot be
automated, and this tool does not try: **you do BankID by hand, once.**

What it avoids is *repeating* it. Vigilo's parent portal uses OIDC implicit
flow, so renewing a token is a single HTTP GET whose answer arrives in a
`Location` header:

```
GET /connect/authorize?…&prompt=none
  → 302 …/login/sso-token/#access_token=…            (session still alive)
  → 302 …/login/sso-token/#error=login_required      (time to sign in again)
```

So the scheduled runs need no browser at all — just the SSO cookie from your
login and `httpx`. A browser opens exactly once, for BankID. In practice a check
takes about eight seconds.

## Requirements

- **macOS** — notifications use `osascript`, scheduling uses `launchd`
- **Python 3.11+**
- **A Vigilo parent account** at a municipality that uses the standard parent
  portal (`web-parent.prod.vigilo-oas.no`)
- **[Claude Code](https://claude.com/claude-code)** — the `claude` CLI is used
  for relevance judging, so no separate API key is needed

## Install

```sh
git clone https://github.com/tortortortortortor/vigilo-pain-reliever
cd vigilo-pain-reliever
python3 -m venv .venv
./.venv/bin/pip install -e .
./.venv/bin/playwright install chromium
```

## First run

```sh
./.venv/bin/vigilo login     # opens a browser; do BankID
./.venv/bin/vigilo check     # seeds a baseline, silently
```

The first `check` marks everything currently unread as seen without notifying —
otherwise you would get a notification about months of backlog. From then on it
reports only what arrives after that point.

Then tell it about your household by editing
`~/.vigilo-pain-reliever/profile.md`: the children's names, ages, schools and
classes, and what you consider urgent versus noise. That file is sent to Claude
with each batch of new messages, and it is the tuning surface — when triage gets
something wrong, edit the profile, not the code.

```sh
./.venv/bin/vigilo install-schedule    # launchd, 07:00 / 12:00 / 16:00
```

## Commands

| Command | What it does |
|---|---|
| `vigilo login` | BankID, interactively. The only command that opens a browser. |
| `vigilo check` | Fetch, triage, notify if warranted. The scheduled entry point. |
| `vigilo review --days 7` | Catch up on a period, ignoring read and seen state. Never notifies. |
| `vigilo` | Print the last digest. |
| `vigilo status` | Auth state, token TTL, cookie lifetimes. |
| `vigilo probe` | Is the session still alive? |
| `vigilo doctor` | Permissions audit, and whether the portal changed under us. |
| `vigilo discover` | One-shot capture of the live API, for debugging. |

Verdicts are `act` (needs you), `note` (worth knowing) and `ignore` (noise).
Only the first two ever produce a notification.

## Design commitments

**It never writes.** The API client has exactly one primitive, `_get`, and no
`_post`/`_put`/`_delete` — enforced by a test, not by convention. Vigilo exposes
`PUT /message-threads/{id}/read-status`, and calling it would mark your own inbox
read, destroying the exact signal you rely on. It is also why this reads the
JSON API rather than driving the web app: rendering a thread there fires that
PUT as a side effect. Checking never disturbs your unread state, or anyone
else's who shares the account.

**One request per child, not per thread.** Each thread in the list embeds its
`lastMessage` with the full body, so triage reads the list and stops. With
several hundred threads per child, fetching each one would make this a crawler.

**Silence is never a failure mode.** A tool you stop checking manually must not
be able to fail quietly. Three independent guards: typed errors, so an auth
failure exits 10 with a message and can never render as "no new messages"; a
staleness watchdog that speaks up if no run has succeeded in 18 hours, whatever
the current run believes; and a canary that treats a fetch returning zero
children as a fault rather than an empty inbox.

**Triage fails noisy, not quiet.** If the model's answer cannot be parsed, every
message is surfaced as `note` rather than dropped. An extra notification is
recoverable; a swallowed consent form is not.

**It drops data it does not need.** `/children/my` returns fødselsnummer, home
addresses and contact details. None of that is required to decide whether a
message matters, so it is discarded at the boundary rather than carried into
state files or prompts.

**Secrets stay in files, not the Keychain.** `~/.vigilo-pain-reliever/` is
`0700`, tokens and cookies `0600`. Keychain ACLs are per-binary, so rebuilding
the venv triggers a GUI prompt — and from a `launchd` job that is an invisible
dialog and a hung run, which is precisely the silent failure this tool exists to
prevent. All secret I/O goes through `storage.py`, so swapping backends is a
small change.

## Known limitations

- **Attachments are not read.** Several messages a week put the substance in a
  PDF or DOCX. The tool names the file; you open it.
- **Session lifetime is not yet characterised.** Vigilo runs IdentityServer 3,
  whose cookie default is 10 hours, non-sliding. How often you actually need to
  redo BankID depends on your municipality's configuration — `vigilo probe` is
  how you find out. If it turns out to be hours rather than days, the fallback is
  the Android OAuth client, which does issue a long-lived refresh token;
  `auth.py` has a seam for that swap.
- **Tested against one municipality.** The OIDC client id and API shapes were
  read from the live portal and are re-checked by `vigilo doctor`, but other
  tenants may differ.
- **macOS only**, for notifications and scheduling. The fetch and triage layers
  are portable.

## Is this allowed?

vigilo.no's *bruksvilkår* prohibit automated collection **for commercial use**
and state the material is for your personal use. This is a personal, local tool
that reads only your own children's messages with your own credentials, at a far
lower rate than a person refreshing the app, and it never writes anything. That
sits on the permitted side of that clause. Your municipality may have its own
terms; the judgement is yours.

Nothing identifying is committed to this repository. Your household's details
live in `~/.vigilo-pain-reliever/profile.md`, outside it.

## Layout

| file | role |
|---|---|
| `config.py` | verified constants + live drift detection |
| `oidc.py` | pure: build authorize URL, parse implicit fragment, decode JWT |
| `auth.py` | the ladder: cached token → silent renew → BankID → escalate |
| `session.py` | the only Playwright code; interactive login only |
| `client.py` | GET-only web BFF client |
| `triage.py` | `claude -p` relevance judging |
| `status.py` | the anti-silent-failure state machine |
| `notify.py` | digest rendering + the single notification |

`DESIGN.md` records what was verified against the live portal, and why the
persistent-browser-profile approach was rejected.

`CLAUDE.md` and `.claude/skills/` teach Claude Code how to operate and modify
this — clone it, run `claude`, and say "check vigilo".

## Development

```sh
./.venv/bin/python -m pytest tests/ -m "not live"   # offline
./.venv/bin/python -m pytest tests/ -m live         # calls the real claude CLI
```

Built with [Claude Code](https://claude.com/claude-code).

## Licence

MIT — see `LICENSE`.
