"""Command line entry points.

  vigilo                 show the last digest
  vigilo login           headed BankID (the only command allowed to open a browser)
  vigilo check           the scheduled run
  vigilo status          auth state, token TTL, cookie expiry
  vigilo doctor          config-drift + permissions audit
  vigilo discover        one-shot capture of the live API shapes
  vigilo install-schedule / uninstall-schedule
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime

from . import auth, notify, seen, status, storage
from .config import DEFAULT_CLIENT_CONFIG, MAX_QUIET_HOURS, STATE_DIR
from .errors import AlreadyRunning, TokenRejected, VigiloError
from .locking import exclusive_run_lock


def _print_err(msg: str) -> None:
    print(msg, file=sys.stderr)


def cmd_login(args: argparse.Namespace) -> int:
    print("Åpner nettleser for BankID-innlogging. Fullfør pålogging i vinduet …")
    bundle = auth.interactive_login(timeout_s=args.timeout)
    status.record_login()
    mins = bundle.seconds_remaining() / 60
    print(f"Innlogget. Token gyldig i {mins:.0f} minutter.")
    report = storage.cookie_report(storage.load_cookie_state())
    persistent = [c for c in report if c["persistent"]]
    print(f"Lagret {len(report)} cookie(s); {len(persistent)} er varige.")
    if not persistent:
        print(
            "\nMerk: alle cookies er sesjonscookies. Vigilos IdP bruker da\n"
            "sannsynligvis en kort levetid (~10 timer). `vigilo status` viser\n"
            "hvor lenge den faktisk holder."
        )
    return 0


def _collect(token) -> tuple[list, list]:
    """Fetch children and their unread messages. Returns (children, messages).

    Only unread threads are considered. Vigilo's own read-state is a better
    signal than our bookkeeping alone: if the user already read something in the app,
    it should not come back as news here.
    """
    from .client import VigiloClient

    with VigiloClient(token) as client:
        children = client.children()
        if not children:
            return [], []
        return children, client.unread_messages(children)


def cmd_check(args: argparse.Namespace) -> int:
    try:
        with exclusive_run_lock():
            return _check(args)
    except AlreadyRunning:
        return 0


def _check(args: argparse.Namespace) -> int:
    from .triage import Verdict, triage

    try:
        token = auth.get_access_token(
            allow_interactive=False, notify=notify.notify_problem
        )
    except VigiloError as exc:
        status.record_failure(
            "needs_human" if exc.exit_code == 10 else "transient", str(exc)
        )
        _print_err(f"vigilo: {exc}")
        return exc.exit_code

    try:
        children, messages = _collect(token)
    except TokenRejected as exc:
        # Our token was refused despite looking valid. Drop it so the next run
        # re-authenticates instead of retrying the same dead token forever.
        storage.clear_token()
        status.record_failure("needs_human", str(exc))
        notify.notify_problem("Vigilo avviste tokenet - kjør `vigilo login`")
        _print_err(f"vigilo: {exc}")
        return exc.exit_code
    except VigiloError as exc:
        status.record_failure("transient", str(exc))
        _print_err(f"vigilo: {exc}")
        return exc.exit_code

    canary = status.check_canary(len(children))
    if canary:
        status.record_failure("drift", canary)
        notify.notify_problem(canary)
        _print_err(f"vigilo: {canary}")
        return 30

    state = seen.load()
    first_run = not state.get("messages")
    fresh_ids = seen.unseen_ids(state, [m.id for m in messages])
    fresh = [m for m in messages if m.id in set(fresh_ids)]

    if first_run:
        # Everything in the archive is technically "new" to us. Adopt it as the
        # baseline rather than triaging months of backlog and notifying about it.
        seen.save(seen.record(state, [Verdict(m.id, "ignore", "baseline") for m in messages]))
        status.record_success(len(children), f"baseline seeded with {len(messages)} unread message(s)")
        notify.write_digest(
            f"# Vigilo\n\nFørste kjøring: {len(messages)} uleste meldinger "
            "er markert som sett.\nFra nå av varsles du kun om nye.\n"
        )
        print(
            f"Første kjøring: {len(children)} barn, {len(messages)} uleste "
            "meldinger markert som sett. Varsler kun om nye fra nå av."
        )
        return 0

    warning = None
    if fresh:
        verdicts, warning = triage(fresh, model=args.model)
        seen.save(seen.record(state, verdicts))
    else:
        verdicts = []

    digest = notify.render_digest(fresh, verdicts, warning=warning)
    notify.write_digest(digest)
    status.record_success(len(children), f"{len(fresh)} new message(s)")

    sent = notify.notify_summary(verdicts) if not args.quiet else False
    if args.print_digest:
        print(digest)
    else:
        print(
            f"{len(children)} barn, {len(messages)} uleste, {len(fresh)} nye"
            + (" — varsel sendt" if sent else " — ingenting som haster")
        )
    if warning:
        _print_err(f"vigilo: {warning}")
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    """Catch-up: triage a time window regardless of read- or seen-state.

    Distinct from `check`, which reports only what is new since the last run.
    This answers "did I miss anything this week", so it deliberately ignores
    both Vigilo's read flag and our own seen-set, and never notifies or records.
    """
    from datetime import timedelta, timezone as _tz

    from .client import VigiloClient
    from .triage import triage

    since = datetime.now(_tz.utc) - timedelta(days=args.days)
    token = auth.get_access_token(allow_interactive=False, notify=notify.notify_problem)

    with VigiloClient(token) as client:
        children = client.children()
        messages = client.collect_messages(
            children, only_unread=args.unread_only, since=since
        )

    if not messages:
        print(f"Ingen meldinger siste {args.days} døgn.")
        return 0

    verdicts, warning = triage(messages, model=args.model)
    digest = notify.render_digest(messages, verdicts, warning=warning)
    print(digest)
    if warning:
        _print_err(f"vigilo: {warning}")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    if storage.DIGEST_PATH.exists():
        print(storage.DIGEST_PATH.read_text(encoding="utf-8"))
    else:
        print("Ingen digest ennå. Kjør `vigilo check`.")
    if status.should_escalate(MAX_QUIET_HOURS):
        stale = status.staleness_hours()
        _print_err(
            "\nvigilo: ADVARSEL — ingen vellykket kjøring på "
            + (f"{stale:.1f} timer." if stale else "noe tid.")
            + " Stillhet her betyr kanskje ikke at alt er rolig."
        )
        return 10
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    s = status.load()
    token = storage.load_token()
    print(f"tilstand:          {s.state}")
    if s.last_success_ts:
        age = status.staleness_hours(s) or 0
        when = datetime.fromtimestamp(s.last_success_ts).astimezone()
        print(f"siste suksess:     {when:%Y-%m-%d %H:%M} ({age:.1f} t siden)")
    else:
        print("siste suksess:     aldri")
    print(f"feil på rad:       {s.consecutive_failures}")
    print(f"barn sist sett:    {s.children_seen}")
    if s.message:
        print(f"melding:           {s.message}")
    if token:
        left = token.seconds_remaining() / 60
        print(f"token:             {'gyldig' if token.is_usable() else 'utløpt'}, {left:.0f} min igjen")
    else:
        print("token:             ingen lagret")

    report = storage.cookie_report(storage.load_cookie_state())
    print(f"cookies:           {len(report)}")
    for c in report:
        if c["expires"] and c["expires"] > 0:
            exp = datetime.fromtimestamp(c["expires"]).astimezone()
            life = f"utløper {exp:%Y-%m-%d %H:%M}"
        else:
            life = "sesjonscookie (dør når nettleseren lukkes)"
        print(f"  - {c['name']:24} {c['domain']:34} {life}")
    print(f"\neskalerer nå:      {status.should_escalate(MAX_QUIET_HOURS)}")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    import httpx

    from .config import USER_AGENT, check_config_drift

    problems = 0
    print(f"state-katalog:     {STATE_DIR}")
    if STATE_DIR.exists():
        mode = oct(STATE_DIR.stat().st_mode & 0o777)
        ok = mode == "0o700"
        print(f"  rettigheter:     {mode} {'ok' if ok else 'FEIL — bør være 0o700'}")
        problems += 0 if ok else 1
        for p in (storage.TOKEN_PATH, storage.COOKIES_PATH):
            if p.exists():
                m = oct(p.stat().st_mode & 0o777)
                good = m == "0o600"
                print(f"  {p.name:16} {m} {'ok' if good else 'FEIL — bør være 0o600'}")
                problems += 0 if good else 1
    else:
        print("  finnes ikke ennå (kjør `vigilo login`)")

    print("\nsjekker om portalen har endret seg …")
    try:
        with httpx.Client(headers={"user-agent": USER_AGENT}) as h:
            drifts = check_config_drift(h)
        if drifts:
            problems += len(drifts)
            for d in drifts:
                print(f"  DRIFT: {d}")
        else:
            print("  ingen endringer — våre konstanter stemmer med portalen")
    except Exception as exc:  # noqa: BLE001 - doctor reports, never crashes
        problems += 1
        print(f"  kunne ikke sjekke: {exc}")

    print(f"\n{'alt ser bra ut' if not problems else f'{problems} problem(er)'}")
    return 0 if not problems else 30


def cmd_discover(args: argparse.Namespace) -> int:
    from .discover import run_discovery

    return run_discovery(timeout_s=args.timeout)


def cmd_probe(args: argparse.Namespace) -> int:
    """Answer the question the whole design hinges on: how long does the session last?"""
    from .errors import SilentAuthFailed

    try:
        bundle = auth.silent_renew()
    except SilentAuthFailed as exc:
        print(f"sesjonen er borte: {exc.oidc_error}")
        print("Det er svaret på spørsmålet — noter tidspunktet.")
        return 10
    age_h = (time.time() - (storage.load_token().obtained_at or time.time())) / 3600
    print(f"stille fornyelse OK ({age_h:.1f} t siden forrige token)")
    print(f"nytt token gyldig i {bundle.seconds_remaining() / 60:.0f} min")
    return 0


def cmd_install_schedule(args: argparse.Namespace) -> int:
    from .schedule import install

    return install(hours=args.hours)


def cmd_uninstall_schedule(args: argparse.Namespace) -> int:
    from .schedule import uninstall

    return uninstall()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="vigilo", description="Vigilo, uten smerten.")
    sub = p.add_subparsers(dest="command")

    s = sub.add_parser("login", help="logg inn med BankID (åpner nettleser)")
    s.add_argument("--timeout", type=int, default=600)
    s.set_defaults(func=cmd_login)

    s = sub.add_parser("check", help="hent nye meldinger og varsle ved behov")
    s.add_argument("--model", default="claude-opus-5")
    s.add_argument("--quiet", action="store_true", help="ikke send macOS-varsel")
    s.add_argument("--print-digest", action="store_true")
    s.set_defaults(func=cmd_check)

    s = sub.add_parser("review", help="gå gjennom en periode (ignorerer lest/sett)")
    s.add_argument("--days", type=int, default=7)
    s.add_argument("--unread-only", action="store_true", help="bare uleste")
    s.add_argument("--model", default="claude-opus-5")
    s.set_defaults(func=cmd_review)

    s = sub.add_parser("show", help="vis siste digest")
    s.set_defaults(func=cmd_show)

    s = sub.add_parser("status", help="vis auth-tilstand og levetider")
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("doctor", help="sjekk rettigheter og om portalen har endret seg")
    s.set_defaults(func=cmd_doctor)

    s = sub.add_parser("discover", help="engangs-kartlegging av API-et (krever innlogging)")
    s.add_argument("--timeout", type=int, default=600)
    s.set_defaults(func=cmd_discover)

    s = sub.add_parser("probe", help="test om sesjonen fortsatt lever")
    s.set_defaults(func=cmd_probe)

    s = sub.add_parser("install-schedule", help="installer launchd-jobb")
    s.add_argument("--hours", default="7,12,16", help="klokkeslett, f.eks. 7,12,16")
    s.set_defaults(func=cmd_install_schedule)

    s = sub.add_parser("uninstall-schedule", help="fjern launchd-jobb")
    s.set_defaults(func=cmd_uninstall_schedule)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        return cmd_show(args)
    try:
        return args.func(args)
    except VigiloError as exc:
        _print_err(f"vigilo: {exc}")
        return exc.exit_code
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
