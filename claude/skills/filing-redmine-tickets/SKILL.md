---
name: filing-redmine-tickets
description: Use when asked to create, file or draft a Suricata Redmine ticket, to relate tickets, or to find the Redmine id of a user or group.
---

# Filing Redmine tickets

The hook blocks `scdev issue create` (also with `--dry-run`): write the description to a file,
then give the user the command. Never hand over a shorter form than this one:

```sh
scdev issue create -y --project Suricata --tracker Bug \
  --subject "<module>: <neutral summary>" \
  --description-file <absolute path>/<name>.textile \
  --status Triaged --assignee 7121 --target-version 9.0.0-beta1
```

- `--tracker`, `--status`, `--target-version` take names: `scdev redmine trackers`,
  `scdev redmine statuses`, `scdev redmine versions`. Target `main` work at the next 9 release,
  or `TBD` when the user has not decided.
- `--assignee` takes the numeric id (table below). Default to the user, 7121, unless told
  otherwise.
- `-y` skips the confirmation prompt, which a non-interactive shell cannot answer. For a preview
  the user replaces it with `--dry-run`.
- One command per ticket, each with its own description file. Search for duplicates first
  (`scdev issues -s <word> --include-closed`, `--body <identifier>`).

`scdev` cannot set the *Affected Versions* field or relations. List both after the commands for
the user to add in the web UI: the versions, and "relate #new to #a, #b".

## Description

Redmine renders Textile, not Markdown. Keep the fields (tracker, subject, version) out of the
body and convert the rest:

| Markdown | Textile |
|---|---|
| `## Heading` | `h2. Heading` (blank line after) |
| `` `code` `` | `@code@` |
| fenced code block | `<pre>` ... `</pre>` |
| `- item` / `1. item` | `* item` / `# item` |
| `**bold**` / `*italic*` | `*bold*` / `_italic_` |
| `[text](url)` | `"text":url` |

- A single newline is a line break: put each paragraph and each list item on one line.
- `#1234` links a ticket. Outside `@...@`, underscores and hyphens around a word turn into
  emphasis and strike-through, so keep identifiers and option names in `@...@`.
- Reproducer scripts and pcaps go in with `--attach <path>` (repeatable) when the user wants
  them on the ticket; a path into a scratchpad means nothing to a reader.

## User and group ids

| id | login | name |
|---|---|---|
| 7121 | lukas.sismis | Lukas Sismis (the user) |
| 18 | oisf-dev | OISF Dev (unassigned team work) |
| 70 | community | Community Ticket (open for contributors) |
| 330 | norg | Andreas Herz |
| 7020 | cthomas | Corey Thomas |
| 198 | glongo | Giuseppe Longo |
| 9 | jish | Jason Ish |
| 2518 | Jlucovsky | Jeff Lucovsky |
| 6858 | jufajardini | Juliana Fajardini Reichow |
| 62 | pevma | Peter Manev |
| 1820 | catenacyber | Philippe Antoine |
| 2194 | unixia | Shivani Bhardwaj |
| 4 | vjulien | Victor Julien |
| 7712 | oisf-ticketbot | OISF Ticketbot (creates the backport tickets) |

The people are the accounts with the "OISF Team" role in the Suricata project, as of 2026-11-24.

Looking up an id that is not listed: the user's API key is not an admin key, so
`scdev redmine users ls`, `scdev redmine users get <login>` and `scdev redmine groups` return
403. What works:

```sh
# id -> name, login and project roles ("OISF Team" marks a member)
scdev redmine users get <id> [--json]

# name -> id, from a ticket the person wrote, is assigned to or watches
scdev issue <ticket> --json | jq -r '.author, .assigned_to, .watchers[] | "\(.id)\t\(.name)"'

# name -> id, among ticket authors
scdev issues --include-closed --created-since "18 months" --json |
  jq -r '[.[].author] | unique_by(.id)[] | select(.name | test("<name>"; "i")) | "\(.id)\t\(.name)"'
```
