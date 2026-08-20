# Vigilo Pain Reliever

Vigilo sends messages all day. Most of them are a weekly newsletter or photos
from the sandpit. A few are a consent form with a Friday deadline, or "bring
boots tomorrow", or your kid hit their head.

Telling those apart currently costs a BankID login.

This checks Vigilo for you a few times a day and sends **one** macOS
notification when something actually needs you — and nothing at all when
nothing does.

## How it gets around the login

Parents can only authenticate through ID-porten/BankID. That cannot be
automated, and this tool does not try to: **you do BankID by hand, once.**

What it does instead is stop *repeating* it. Vigilo's web portal uses OIDC
implicit flow, so renewing a token is a single HTTP GET whose answer arrives in
a `Location` header:

```
GET /connect/authorize?…&prompt=none
  → 302 …/login/sso-token/#access_token=…     (session still alive)
  → 302 …/login/sso-token/#error=login_required   (time to sign in again)
```

So the scheduled runs need no browser at all — just the SSO cookie from your
login and `httpx`. A browser opens exactly once, for BankID, when you run
`vigilo login`.

How long one login lasts is the open question, and the tool measures it rather
than guessing: see `vigilo probe` and the note in `DESIGN.md`.

## Install

```sh
python3 -m venv .venv
./.venv/bin/pip install -e .
./.venv/bin/playwright install chromium
```

## Use

```sh
vigilo login              # BankID, once. Opens a real browser.
vigilo check              # fetch, triage, notify if warranted
vigilo                    # read the last digest
vigilo status             # auth state, token TTL, cookie lifetimes
vigilo doctor             # permissions + "has the portal changed under us?"
vigilo probe              # is the session still alive?
vigilo install-schedule   # launchd, 07:00 / 12:00 / 16:00
```

## Tuning what counts as important

Edit `~/.vigilo-pain-reliever/profile.md`. It describes your children and what
matters to you, and is sent to Claude with each batch of new messages. When
triage gets something wrong, that file is the fix — not the code.

Verdicts are `act` (needs you), `note` (worth knowing), `ignore` (noise). Only
the first two ever produce a notification.

## Design commitments

**One request per child, not per thread.** Each thread in the list embeds its
`lastMessage` with the full body, so triage reads the list and stops. With ~540
threads per child, fetching each one would make this a crawler.

**It never writes.** The API client has exactly one primitive, `_get`, and no
`_post`/`_put`/`_delete`. This is enforced by a test, not by convention. Vigilo
exposes `PUT /message-threads/{id}/read-status`, and calling it would mark your
own inbox read — destroying the exact signal you rely on. It is also why this
reads the JSON API rather than scraping the SPA: rendering a thread in the real
app fires that PUT as a side effect.

**Silence is never a failure mode.** A tool you stop checking manually must not
be able to fail quietly. Three independent guards:

1. Typed errors — an auth failure exits 10 with a message; it can never be
   rendered as "no new messages".
2. A staleness watchdog — if no run has succeeded in 18 hours, `vigilo` and
   `vigilo show` say so and exit non-zero, whatever the current run believes.
3. A canary — a successful fetch must return at least one child, and the count
   must not silently shrink. Zero children is treated as a fault.

**Triage fails noisy, not quiet.** If the model's answer can't be parsed, every
message is surfaced as `note` rather than dropped. An extra notification is
recoverable; a swallowed consent form is not.

**It drops data it doesn't need.** `/children/my` returns fødselsnummer, home
addresses and contact details. None of that is required to decide whether a
message matters, so it is discarded at the boundary rather than carried into
state files or prompts.

**Secrets stay in files.** `~/.vigilo-pain-reliever/` is `0700`, tokens and
cookies `0600`. Not the Keychain — Keychain ACLs are per-binary, so rebuilding
the venv triggers a GUI prompt, and from a launchd job that is an invisible
dialog and a hung run. That is precisely the silent failure this tool exists to
prevent. All secret I/O goes through `storage.py`, so swapping backends later is
a small change.

## Is this allowed?

vigilo.no's *bruksvilkår* prohibit automated collection **for commercial use**
and state the material is for your personal use. This is a personal, local tool
reading only your own children's messages with your own credentials, at a much
lower rate than a person refreshing the app, and it never writes anything. That
sits on the permitted side of that clause. It is still your call.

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
