---
name: vigilo-dev
description: Change, debug or extend the vigilo-pain-reliever code. Use when modifying anything under vigilo/, when a request fails with 400/403/404, when adding an endpoint or a command, when auth stops working, or when asked to make the tool read attachments.
---

# Working on the tool

Read `DESIGN.md` first — it records what was verified against the live portal
and, more usefully, what was tried and rejected. Re-deriving those the hard way
costs a BankID login each time.

## Two invariants that are not style preferences

**The client cannot write.** `client.py` has one primitive, `_get`, and no
`_post`/`_put`/`_delete`; a test asserts this. Vigilo exposes
`PUT /message-threads/{id}/read-status`, and calling it would mark the user's own
inbox read — destroying the signal the tool exists to surface, silently and
irreversibly. If a feature seems to need a write, it does not; say so.

For the same reason, do not drive the SPA to read messages. Rendering a thread
in the real web app fires that PUT as a side effect. Use the JSON API.

**Silence must never be reachable by accident.** A tool nobody checks manually
must not be able to fail quietly. Concretely: no blanket `except Exception` in
`auth.py` or `client.py`; an empty result may only come from a 200 with an empty
array; every failure gets a typed error from `errors.py` with its own exit code.
When triage output cannot be parsed, messages fall back to `note` (surfaced,
unjudged), never `ignore`.

## API facts worth not rediscovering

- `/message-threads` takes **one** child id. Several → 400 `invalid_child_ids`.
  A comma-separated list → **403**, which reads like auth and is not.
- The response is `{items, count}` and **`count` is not the item count** —
  observed as 0 next to 451 items.
- Each thread item embeds `lastMessage` with the **full body**. That is why the
  tool makes one request per child rather than one per thread; with ~500 threads
  per child, per-thread fetching would make it a crawler.
- `/message-threads/{id}` needs `childPersonId`. `childId`, or no param, → 404.
- `/children/my` returns fødselsnummer and addresses. `models._SENSITIVE` drops
  them at the boundary. Keep it that way; anything retained reaches state files.

## Auth

The web client is **implicit flow** (`response_type=id_token token`, scope
`openid vigiloprofile`). There is no refresh token and there never will be on
this path. Renewal is a single GET to `/connect/authorize?…&prompt=none` whose
answer is in the `Location` header — no browser. Playwright is used only for the
interactive BankID login.

Do not reintroduce a persistent browser profile. Chromium does not reliably
persist session cookies across persistent-context launches, and there is a
macOS headed→headless failure; `DESIGN.md` has the issue links. The cookie jar
is exported as JSON instead.

If silent renew starts failing, distinguish the two causes before debugging:
`/connect/authorize` answers a valid request with a 302 and an invalid one with
a 200 HTML page. A 200 means our client parameters drifted, not that the session
died — `config.check_config_drift()` re-derives them from the live bundle.

## Verifying a change

```sh
./.venv/bin/python -m pytest tests/ -m "not live"   # offline
./.venv/bin/python -m pytest tests/ -m live         # calls the real claude CLI
./.venv/bin/vigilo doctor                           # permissions + portal drift
```

The triage bar is asymmetric on purpose: `act` messages must never be missed,
while noise drifting up to `note` is acceptable. Assert accordingly.

When probing the live API, write a throwaway script that prints **keys and
counts, not content**, and redact identifiers. Raw dumps of `/children/my` put
national ID numbers on screen.

## Known gaps

- **Attachments are not read.** Several messages a week put the substance in a
  PDF or DOCX ("vedlagt følgjer"). `GET /message-threads/{id}/attachments/{aid}`
  returns the blob. Reading them would need a text extractor and a decision
  about sending attachment content to the model.
- **Session lifetime is unmeasured.** Vigilo runs IdentityServer 3, whose cookie
  default is 10h non-sliding. `vigilo probe` is how you find out how long one
  login really lasts. If it turns out to be hours, the fallback is the Android
  OAuth client, which does issue a refresh token — `TokenSource`-shaped seam in
  `auth.py` exists for that swap.
