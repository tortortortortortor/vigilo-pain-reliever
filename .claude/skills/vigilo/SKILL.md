---
name: vigilo
description: Check Vigilo (the Norwegian school/barnehage platform) for messages that need attention, review a period, or interpret what came back. Use when asked to "check vigilo", "sjekk vigilo", "anything new from school", "noe nytt fra skolen", "did I miss anything this week", "gå gjennom denne veka", or when asked to draft a message to a co-parent about school matters.
---

# Checking Vigilo

Vigilo is a closed portal behind BankID that sends far more messages than
matter. This repo holds a tool that reads it and reports only what needs a
human. Your job is usually to run the tool and turn its output into an answer.

Run commands with the repo venv: `./.venv/bin/vigilo …`

## Which command

| Ask | Command |
|---|---|
| "check vigilo", "anything new" | `vigilo check` |
| "what did I miss this week" | `vigilo review --days 7` |
| "is it still working" | `vigilo status` |
| "did the portal change" | `vigilo doctor` |
| "is the session still alive" | `vigilo probe` |

`check` reports only what is new since the last run and updates state.
`review` re-reads a window and ignores both Vigilo's read flag and our seen-set,
so it is the right tool for catching up. `review` never notifies and never
records — it is safe to run repeatedly.

## Exit codes carry meaning

| Code | Meaning | What to say |
|---|---|---|
| 0 | ran fine | report what it found |
| 10 | the session expired, or nothing has succeeded in a long time | the user must run `vigilo login` themselves — BankID cannot be automated, so do not attempt it |
| 11 | another run held the lock | nothing is wrong; the other run did the work |
| 20 | network/5xx | transient, offer to retry |
| 30 | the portal changed under us, or a request was malformed | run `vigilo doctor` and read `DESIGN.md` |

A non-zero exit is never "nothing new". If auth fails, say so plainly rather
than reporting a quiet inbox — the entire design exists to keep those
distinguishable.

## Who the children are

`~/.vigilo-pain-reliever/profile.md` names the children, their schools and
classes, and what this household treats as important. Read it before
summarising so you can attribute a message to the right child and school. It
lives outside the repo and is never committed.

Messages are often in nynorsk, and a household may have children at more than
one school.

## Turning output into an answer

The digest is grouped by child and sorted by verdict. Do not simply paste it
back.

- **Lead with anything that has a deadline**, and say whether it has passed.
- **Collapse a repeated topic into one item.** School offices often send four or
  five messages about one thing. Report the story once with the single practical
  action, not once per message.
- **Attribute to the right child**, using the profile.
- **Say when the substance is in an attachment.** The tool reads message bodies,
  not PDFs or DOCX files. When a message says "vedlagt følgjer", name the file
  and say it has to be opened by hand; do not guess at what it contains.
- Distinguish a real task from an FYI. "Ring X for rutetider" is an action;
  "the school has no route overview" is not.

If triage marks most of a batch as `act`, that is the tool failing at its job.
Say so, and offer to tune `profile.md` — that file is the tuning surface, not
the code.

## Reading never marks anything read

The client is GET-only and cannot call `PUT /read-status`; the thread-detail GET
does not mark read either (verified). So checking on the user's behalf never
disturbs their unread state, or what anyone else sharing the account sees. If
asked, this is safe to confirm — and worth re-verifying by comparing unread
counts before and after rather than asserting it from memory.

## Drafting messages to a co-parent

School decisions often need a joint decision, so a common follow-up is "write
this up for the other parent". Match the user's own voice rather than imposing
one — check earlier messages in the conversation for register, language
(bokmål/nynorsk/English) and formatting.

Group items under each child's name, keep it to what genuinely needs a decision,
and close by naming which item is most urgent. Offer a shorter variant.

## Personal data

`/children/my` returns national identity numbers (fødselsnummer), home
addresses and contact details. The tool discards these on ingest. Never print
them, and when writing an ad-hoc probe script, print keys and counts rather than
dumping raw API responses.
