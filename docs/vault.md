# Vault (layer 19)

API keys and tokens live encrypted by [age](https://github.com/FiloSottile/age), never in clear in a settings
file or in the persistent environment. Two parts:

1. `adapters/claude-code/vault/harness-vault`: a small tool that stores and decrypts the secrets.
2. `adapters/claude-code/hooks/secret-plaintext-gate.py`: a hook that refuses an agent reading or writing a
   secret in clear.

## The tool

```
harness-vault init                  # new age identity + recipients file (or: init --recipient age1...)
printf %s "$VALUE" | harness-vault set ANTHROPIC_API_KEY
harness-vault list                  # names only
harness-vault run ANTHROPIC_API_KEY -- claude        # decrypt at launch, value in that child's environment only
harness-vault rm ANTHROPIC_API_KEY
```

- Files live in `$HARNESS_VAULT_DIR` (default `~/.config/harness-vault`): `recipients.txt`,
  `secrets/NAME.age`, and `identity.txt` (mode 600) when `init` made the identity.
- `set` reads the value on stdin, never on the command line (a command line lands in shell history and in the
  process list).
- There is no `get`: nothing prints a secret. `run` starts one child with the values added to its environment.
  Nothing is exported to the parent shell, nothing is written to a settings file.
- A launcher wraps the agent: `harness-vault run ANTHROPIC_API_KEY -- claude`.

## YubiKey (optional): PIN and touch

age can encrypt to a YubiKey through [age-plugin-yubikey](https://github.com/str4d/age-plugin-yubikey). The
tool never calls the plugin: `age -d` does, because the identity file points at it.

1. Install `age-plugin-yubikey` and plug the key in. Run `age-plugin-yubikey --generate` yourself, choose the
   PIN policy and the touch policy (`--pin-policy once|always`, `--touch-policy always|cached`), and keep the
   identity it prints in a file, for example `~/.config/harness-vault/yubikey-identity.txt`. Its recipient line
   starts with `age1yubikey1...`.
2. `harness-vault init --recipient age1yubikey1...` (the vault then holds no software identity).
3. `export HARNESS_VAULT_IDENTITY=~/.config/harness-vault/yubikey-identity.txt` in the launcher that calls
   `harness-vault run`. Each decryption now asks for the PIN and a touch.

Without a YubiKey the identity is a plain file protected by file mode 600: anyone who can read that file can
decrypt. That is the trade of the default; the YubiKey is what makes the key itself non-copyable.

## The gate: secret-plaintext

PreToolUse on Bash, Read, Write, Edit and MultiEdit. Exit 2 = block, fail-open everywhere, every execution
logs one line to the gate-stats journal (`pass`, `block`, `skip-authorized`, `skip-disabled`,
`skip-other-tool`, `fail-open`).

Blocks:

- Bash: a reader (`cat`, `head`, `tail`, `grep`, `sed`, `awk`, `less`, `bat`, `strings`, `base64` ...) on a
  secret file: `.env` and `.env.*`, `.netrc`, `~/.aws/credentials`, an SSH private key, the vault identity;
  `echo` or `printf` of a secret-named variable (`$ANTHROPIC_API_KEY`, `${GITHUB_TOKEN}`, `$DB_PASSWORD`);
  a dump of the environment (`env`, `printenv`, `export -p`, `declare -x`); `printenv <SECRET_NAME>`; a literal
  key written into a secret file by redirect or `tee`.
- Read: the same files.
- Write, Edit, MultiEdit: a literal key (`sk-...`, `AKIA...`, `ghp_...`, `xox?-...`, an `AGE-SECRET-KEY`, a PEM
  private key block), or a secret-named assignment with a literal value in a `.env` file, a shell profile
  (`.bashrc`, `.profile`, `.zshrc` ...), or a settings file.

Lets through: `.env.example`, `.env.sample`, `.env.template`; reads reduced to names or counts
(`cut -d= -f1 .env`, `sed 's/=.*//'`, `grep -c|-q|-l`, `| wc`); `${KEY:+set}`, `${#KEY}` and `[ -n "$KEY" ]`;
`ls`, `stat`, `test` on a secret file; values taken by reference (`$VAR`, `${VAR}`, `<placeholder>`);
`harness-vault run`.

The refusal has four parts (what, why, what to do instead, how a human overrides): names only, a presence
test, `harness-vault run NAME -- <command>`. Escape tag, in a Bash command:
`[SECRET-AUTHORIZED reason=<text>]`: it is logged, but it is not a proof of human origin (see Known limits).
Kill switch for one session, set by the operator before the session starts: `HARNESS_SECRET_PLAINTEXT_GATE_DISABLE=1`.

## Known limits

- The gate reads the command as a plain shell line. A read hidden in `bash -c '...'`, `eval`, a script file, or
  an interpreter (`python3 -c "print(open('.env').read())"`) is not seen. An unparsable command fails open.
- It names files and variables by shape (the name patterns above). A secret in `config.yaml`, or in a variable
  named `FOO`, is not recognised. It cannot tell a real key from a look-alike in a test fixture: build fixtures
  by concatenation, or use the `[SECRET-AUTHORIZED ...]` tag.
- `curl -H "Authorization: Bearer $TOKEN"` and `source .env` pass: the value is used, not printed. A tool that
  itself echoes the value (a verbose `curl -v`) is not covered.
- `harness-vault run` puts the value in the child's environment: that child, and anything it spawns, can read it
  (including through `/proc/<pid>/environ` by the same user). The vault removes the secret from files and from
  the parent shell, not from the process that needs it.
- The `[SECRET-AUTHORIZED ...]` tag is read from the command text, and a hook only sees that text: an agent can
  write the tag itself. It leaves a visible trace in the command and in the gate journal, nothing more. The
  only lever out of the agent's reach is the kill switch, exported by the operator before the session.
- The `Read` tool has no escape tag: only the kill switch lifts a refusal there.
- Without a YubiKey, the identity file is the weak point (see above). The tool is tested against software
  identities only; the YubiKey path rests on age-plugin-yubikey's own behaviour and was not exercised in this
  repository's tests.
- Needs the `age` and `age-keygen` binaries on PATH. Without them `harness-vault` refuses (rc 2) and its tests
  are skipped; the gate needs neither.
