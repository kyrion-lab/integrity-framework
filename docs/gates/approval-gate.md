# approval-gate

PreToolUse gate on `Bash`. Exit 2 = block, fail-open on a crash or an unreadable payload, every execution
logs one line to the gate-stats journal (`pass`, `block`, `skip-approved`, `skip-disabled`, `skip-not-bash`,
`fail-open`).

Layer 18, Human Approval: a risky gesture (production, money, destructive) starts only after a human gesture
the agent cannot make. Three parts, one mechanism.

## What it blocks

A simple command that starts (after `sudo`, `env`, `VAR=x` prefixes) with a risky gesture: `terraform apply|destroy`,
`kubectl delete|apply|replace|drain`, `helm upgrade|uninstall|rollback`, `npm|pnpm|yarn publish`, `cargo publish`,
`twine upload`, `docker push`, `gh release create|delete`, `aws|gcloud|az ... delete|terminate|destroy`,
`stripe ... refunds|payouts|charges create`, `psql|mysql ... DROP DATABASE|TABLE|SCHEMA`, `TRUNCATE TABLE`.
Add your own, one regex per line, in `HARNESS_APPROVAL_PATTERNS`.

It lets through everything else, and quoted text (`echo 'terraform apply'`): only a real command counts.

## The three parts

- **Panel.** On refusal the gate files a pending request. The human runs `approval-stamp.py list` in their own
  terminal and sees what waits.
- **Readback.** The refusal message tells the agent to read the exact command back to the human in plain words
  first. `approval-stamp.py approve <id>` prints the command again and makes the human retype the request id.
- **Key.** Approving signs the command hash and an expiry with `ssh-keygen -Y sign`
  (`HARNESS_APPROVAL_SIGNING_KEY`). The gate verifies the signature against an `allowed_signers` file. With an
  `ed25519-sk` key (a FIDO key such as a YubiKey) every signature needs a physical touch.

An approval covers one exact command (sha256 of its exact text, no trimming), lasts 10 minutes (`HARNESS_APPROVAL_TTL`, capped at 600 s by the gate whatever the signed lifetime),
and is moved to `used/` by the first run it lets through; the hash of the consumed record is kept there, so the
same record is never accepted twice. Bash control words (`if`, `while`, `do`, `!`, `{`) in front of a risky
command do not hide it.

## Setup

1. `ssh-keygen -t ed25519-sk -f ~/.ssh/harness_approval` (or a plain `ed25519` key without hardware).
2. `echo "approver $(cat ~/.ssh/harness_approval.pub)" > $HARNESS_STATE_DIR/approval/allowed_signers`
3. In the human's shell: `export HARNESS_APPROVAL_SIGNING_KEY=~/.ssh/harness_approval`.

## Known limits

- A software key the agent can read is a key the agent can use: only a hardware key, or a key kept under
  another account, makes the signature unforgeable by the agent.
- The `allowed_signers` file and the approval directory must not be writable by the agent; this gate does not
  protect them (pair it with the settings and scope gates).
- A risky call hidden in `bash -c '...'`, `eval`, a script file or a command substitution is not seen.
- The pattern list is short on purpose; anything you care about and it does not name needs your own pattern.
- Without `ssh-keygen` or without the signers file, no approval can verify: the risky command is refused.
- The kill-switch `HARNESS_APPROVAL_GATE_DISABLE=1` is an environment variable: set where the agent controls
  its own environment, it is not a lock.
