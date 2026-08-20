# Design notes — verified facts

Everything here was fetched live and confirmed, not inferred. Re-verify with
`vigilo doctor` if the portal changes.

## OIDC

Provider is **IdentityServer 3** at `https://auth.prod.vigilo-oas.no`
(`/login?signin=<hex>`, AngularJS error page with `#modelJson`, `/.well-known/jwks`).

From `https://web-parent.prod.vigilo-oas.no/settings.js`:

    apiRoot   = https://web-parent.prod.vigilo-oas.no/api
    authority = https://auth.prod.vigilo-oas.no

From the SPA bundle `/static/js/main.<hash>.js`:

    client_id      = fc442667-55b1-4072-ad4d-937133874514.WEB
    response_type  = id_token token          <-- IMPLICIT
    scope          = openid vigiloprofile    <-- NO offline_access
    redirect_uri   = <origin>/login/sso-token/
    silent_redirect_uri = <origin>/silent_renew.html
    automaticSilentRenew = true

### Consequences

1. **There is no refresh token on the web path, ever.** Implicit flow does not
   issue one, and `offline_access` is not requested. The only durable artifact
   is the IdentityServer SSO cookie (`idsrv`).
2. **Silent re-auth is one HTTP GET.** Verified live:

       GET /connect/authorize?client_id=…&redirect_uri=…&response_type=id_token%20token
           &scope=openid%20vigiloprofile&state=…&nonce=…&prompt=none
       -> 302 Location: …/login/sso-token/#error=login_required&state=…   (no session)
       -> 302 Location: …/login/sso-token/#access_token=…&expires_in=…     (with session)

   The answer is in the `Location` header. No page render, no DOM, no iframe.
   Read it with `max_redirects=0` / `follow_redirects=False`.
3. **Playwright is therefore not needed in the scheduled path at all.** It is
   used once, headed, for the BankID ceremony, and to export the cookie jar.
   Every subsequent run is plain `httpx` carrying those cookies. This removes
   the single biggest source of fragility from the cron path.

### Rejected: persistent browser profile

The original plan used `launch_persistent_context` with a shared `user_data_dir`.
Abandoned, for cause:

- Chromium does not persist *session* cookies across persistent-context launches
  (playwright#36139, closed as an upstream Chromium bug).
- There is a macOS-specific report of a headless persistent launch failing to
  read cookies written by a headed session on the same `userDataDir`, plus
  `SingletonLock` residue corrupting the profile (playwright#35466).

That is precisely our scenario — headed once, headless after, same dir, macOS.
We use `context.storage_state()` JSON instead, which captures httpOnly and
session cookies (`expires: -1`) and restores into a fresh context. It also makes
the run-lock protect two small JSON files rather than a browser profile.

## Web BFF

`https://web-parent.prod.vigilo-oas.no/api`, bearer-protected
(`GET /children/my` -> 401 `www-authenticate: Bearer`). No `appVersion` header —
that is an Android-gateway quirk.

Read endpoints:

    GET /children/my
    GET /children-counters
    GET /message-threads?childIds=&startDate=&endDate=&includeAfterSchoolMessages=
    GET /message-threads/{id}?childPersonId={id}
    GET /message-threads/{id}/attachments/{attachmentId}

Write endpoints exist and **must never be called**:

    PUT  /message-threads/{id}/read-status      <-- would mark your own inbox read
    POST /message-threads   DELETE …/messages/{mid}   …/archive  …/importance  …/reply

`client.py` deliberately has no write primitive. This is a reviewable safety
property, not a convention. It is also why we do not scrape the DOM: rendering a
thread in the real SPA fires `PUT read-status` and destroys the human's own
unread state.

## The open risk that decides the project

IdentityServer 3 cookie defaults are `ExpireTimeSpan = 10 hours`,
`SlidingExpiration = false`, with remember-me extending to 30 days. The login
page model reports `allowRememberMe: true` but `loginUrl: null` and
`externalProviders: []` — and IdSrv3 renders the remember-me checkbox as part of
the *local* login form, which does not exist here.

If there is no checkbox in the ID-porten flow, the SSO cookie is a browser
session cookie with a 10-hour non-sliding ticket, i.e. BankID roughly twice a
day. That is not a pain reliever.

**This is measured, not guessed** — `vigilo probe` records how long silent auth
keeps working. If the window is short, the fallback is the Android OAuth client,
which does use `authorization_code` + `offline_access` and gets a 30–90 day
refresh token. The `TokenSource` seam exists so that swap is one file. The
"browser can't follow `app://…`" objection dissolves the same way silent auth
did: we read the `Location` header rather than following it.

---

## Confirmed against the live API (first real session)

Everything in this section was observed, not inferred.

### `/children/my`

Returns `{"items": [...]}`. Each child has `id`, `firstName`, `lastName`, and
`organizationalUnits[].name` / `.groups[].name`.

**It also returns `socialSecurityNumber`, `residentialAddress` and
`contactInformation`.** We do not need any of those, so `Child.from_api` drops
them on the way in (`models._SENSITIVE`). Anything retained can end up in a
state file, a digest, or a prompt; the cheapest way not to leak a fødselsnummer
is never to hold one.

### `/message-threads`

**One child id per request.** Passing several is rejected outright:

    {"validationErrors": {"childIds": {"errorCode": "invalid_child_ids",
                          "message": "Only one child id is supported"}}}

`startDate` / `endDate` are optional. A comma-separated `childIds` returns 403,
not 400 -- worth knowing, since 403 reads like an auth problem and is not one.

Response is `{"items": [...], "count": n}`. **`count` is not the item count** --
it was 0 alongside 451 items. Do not use it for pagination or totals.

Each item: `messageThreadId`, `title`, `sender`, `createdAt`, `isRead`,
`numberOfUnreadMessages`, `hasAttachments`, `recipients`, `child`, and
`lastMessage`.

### `lastMessage` is the whole point

`lastMessage` embeds `{id, body, sender, createdAt, isDeleted}` -- the **full
body**, not a preview. So the thread list alone is enough for triage, and the
tool makes **one request per child** rather than one per thread. With ~540
threads per child that is the difference between a working tool and a crawler.

### `/message-threads/{id}`

Requires `childPersonId`. Without it: 404. With `childId` instead: 404.
Returns `{messageThreadId, title, messages, recipients, createdAt, ...}`.
Only needed for full conversation history, which triage does not use.

### Read-state

`isRead` and `numberOfUnreadMessages` are exposed, so Vigilo's own read-state is
the primary "is this new" signal, with our seen-set as a second filter. That
means anything already read in the app never comes back as news here.

Observed on the first real run: 2 children, ~540 threads each, **367 unread**.
Which is the problem this tool exists to solve, stated numerically.
