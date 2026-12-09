# Warden

Layer 9, machine side. `adapters/claude-code/warden/warden-install.py` prints an nftables ruleset (table
`inet warden`, hook `output`) that logs and drops outbound traffic to every destination you did not list. The
[Airlock](gates/airlock-gate.md) refuses in the agent's hook; the Warden refuses on the wire, so a request the
hook never saw (a script, another tool) still hits the wall.

## Use

    python3 adapters/claude-code/warden/warden-install.py --allow 140.82.112.3,185.199.108.0/22 --dns 1.1.1.1

**Dry run by default**: it prints the rules and loads nothing. `--allow-file` reads one IP or CIDR per line
(`#` comments). `--ports` sets the allowed TCP ports (default `443,80`). To load: `--apply --yes`, as root, with
`nft` on PATH. To remove: `nft delete table inet warden`.

Always allowed: loopback, replies on connections opened from outside (`ct direction reply`), the `--dns` resolvers on port 53. The rule that drops
logs with the prefix `warden: ` (5 per minute). An empty allow list is refused: it would cut every connection.
Every address is validated as an IP or CIDR before it reaches the ruleset.

## Known limits

- The list is IP addresses, not names. A service behind a CDN changes address: resolve again and re-run.
- Only the host's own network namespace: a container with its own namespace needs the rules inside it.
- nftables only (no iptables output). Input and forward are not touched.
- A destination you list is trusted on every allowed port, for everything the agent sends there.
- Loading the rules over SSH on a remote machine without listing your own admin address can cut your session
  for NEW outbound connections; replies on your inbound SSH session keep flowing.
- A connection this machine opened before the rules were loaded is dropped too (only inbound replies pass).
- `--ports` needs at least one port.
