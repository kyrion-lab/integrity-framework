# airlock-gate

Layer 9, agent side. PreToolUse gate on `Bash` and `WebFetch`. Exit 2 = block, fail-open everywhere, every
execution logs one line to the gate-stats journal (`pass`, `block`, `skip-authorized`, `skip-disabled`,
`skip-not-bash`, `fail-open`). Its machine-side companion is the [Warden](../warden.md).

## What it blocks

When the destination host is not on the allow list:

- `curl` / `wget` that send data: `-d`, `--data*`, `-F`, `--form*`, `-T`, `--upload-file`, `--json`,
  `--post-data`, `--post-file`, `--body-data`, `--body-file`, `-X POST|PUT|PATCH|DELETE`;
- any `curl` / `wget` / `WebFetch` URL that carries a secret: `user:password@`, a query parameter named like
  `token`, `key`, `secret`, `password`, `auth`, `sig`, `session`, or a well-known token shape (`sk-...`,
  `ghp_...`, `AKIA...`, `xox?-...`, a JWT);
- any such URL with a shell expansion after the host (`$(...)`, backticks, `${...}`, `$VAR`): the shape of
  "read a file, put it in the URL";
- a destination that cannot be read from the command (`$TARGET`) when data is sent.

What it does NOT block: a plain GET with no secret and no expansion, every request to an allowed host, and
loopback (`localhost`, `127.0.0.1`, `::1`), which is always allowed.

## Configure the list

`HARNESS_AIRLOCK_ALLOW`, comma separated: `api.partner.example,corp.example`. An entry allows the host and its
subdomains (`evilcorp.example` is not `corp.example`). Empty means loopback only.

## Legitimate exception path

Send the data to a listed host, or add the host to the list. For a single call the human operator writes the tag
into the command:

    curl -d @report.json https://upload.example/in  # [AIRLOCK-AUTHORIZED reason=operator approved this upload]

The tag counts only in the same shell instruction as the call it covers; another call in the same command is judged on its own. Journaled `skip-authorized`; the journal keeps the tool and the host, never the URL or the command. Session kill-switch: `HARNESS_AIRLOCK_GATE_DISABLE=1` (journaled `skip-disabled`).

## Known limits

- The command is read as a plain shell line. A request hidden in `bash -c '...'`, `eval`, a script file, or sent
  by another tool (`python requests`, `nc`, `scp`, `rsync`, `git push`) is not seen.
- Only the host is judged, not the path: an allowed host that accepts anonymous uploads is an open door.
- A URL in single quotes that holds a literal `$VAR` is refused as if it were expanded (conservative).
- A hostname is not an address: `/etc/hosts`, a proxy (`-x`) or `--resolve` can point an allowed name elsewhere.
  The Warden closes that gap at the network level.
- Secret detection is shape-based (names and prefixes); an unlabeled random value in a query string passes.
- The tag is text: the gate cannot tell whether the operator or the agent wrote it. It is a tripwire, not authentication.
