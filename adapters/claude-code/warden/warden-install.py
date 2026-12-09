#!/usr/bin/env python3
"""Warden (layer 9, machine side): an egress allow list as nftables rules.

Prints the ruleset for an `inet warden` table that drops outbound traffic to
any destination not in the allow list. DRY RUN BY DEFAULT: with no flag the
tool only prints, it never runs nft and never reads the firewall.

    warden-install.py --allow 140.82.112.3,185.199.108.0/22 [--dns 1.1.1.1] [--ports 443,80]
    warden-install.py --allow-file warden-allow.txt          # one IP or CIDR per line, # comments
    warden-install.py --allow ... --apply --yes               # root only; loads the ruleset with `nft -f -`

Allowed always: loopback, replies on connections opened from outside (`ct direction reply`), the DNS resolvers named
by --dns (udp/tcp 53), and the destinations of the allow list on --ports
(default 443,80). Everything else leaving the machine is logged (prefix
"warden: ") and dropped. Remove it with `nft delete table inet warden`.

Limits, said out loud: the list is IP addresses, not names (a name behind a
CDN changes address; resolve and re-run). Only IP traffic leaves through this
table; a container with its own network namespace needs the rules in its own
namespace. The default policy of the table is accept for input and forward,
the tool never touches them. Your SSH session's replies keep flowing (reply direction); every connection
THIS machine opens to an address you did not list is dropped, including one that was already open when the
rules were loaded.
"""
import argparse
import ipaddress
import os
import shutil
import subprocess
import sys


def parse_dest(text):
    """Validated, normalized IP or CIDR; ValueError otherwise (no shell metacharacter ever reaches the ruleset)."""
    return str(ipaddress.ip_network(text.strip(), strict=False))


def split(values):
    return [v for raw in values for v in raw.replace(" ", "").split(",") if v]


def build(allow, dns, ports):
    v4 = sorted({d for d in allow if ":" not in d})
    v6 = sorted({d for d in allow if ":" in d})
    dns4 = sorted({d for d in dns if ":" not in d})
    dns6 = sorted({d for d in dns if ":" in d})
    port_set = ", ".join(str(p) for p in sorted(set(ports)))
    lines = ["table inet warden {", "  chain egress {",
             "    type filter hook output priority 0; policy accept;",
             "    oifname \"lo\" accept",
             "    ct state established,related ct direction reply accept"]
    for fam, ips in (("ip", dns4), ("ip6", dns6)):
        if ips:
            lines.append("    %s daddr { %s } meta l4proto { udp, tcp } th dport 53 accept" % (fam, ", ".join(ips)))
    for fam, ips in (("ip", v4), ("ip6", v6)):
        if ips:
            lines.append("    %s daddr { %s } tcp dport { %s } accept" % (fam, ", ".join(ips), port_set))
    lines += ["    limit rate 5/minute log prefix \"warden: \" drop", "    drop", "  }", "}"]
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="print (or, with --apply --yes, load) an egress allow-list ruleset")
    ap.add_argument("--allow", action="append", default=[], help="comma separated IPs or CIDRs")
    ap.add_argument("--allow-file", help="file with one IP or CIDR per line")
    ap.add_argument("--dns", action="append", default=[], help="comma separated resolver IPs")
    ap.add_argument("--ports", default="443,80")
    ap.add_argument("--apply", action="store_true", help="load the ruleset (needs --yes and root)")
    ap.add_argument("--yes", action="store_true")
    a = ap.parse_args(argv)
    raw = split(a.allow)
    if a.allow_file:
        with open(a.allow_file) as f:
            raw += [ln.split("#", 1)[0].strip() for ln in f if ln.split("#", 1)[0].strip()]
    try:
        allow = [parse_dest(x) for x in raw]
        dns = [parse_dest(x) for x in split(a.dns)]
        ports = [int(p) for p in split([a.ports])]
        if not ports or not all(0 < p < 65536 for p in ports):
            raise ValueError("ports: give at least one, each between 1 and 65535")
    except ValueError as e:
        print("warden-install: %s" % e, file=sys.stderr)
        return 2
    if not allow:
        print("warden-install: an empty allow list would cut every outbound connection; give --allow or --allow-file",
              file=sys.stderr)
        return 2
    rules = build(allow, dns, ports)
    if not a.apply:
        sys.stdout.write("# DRY RUN: nothing was loaded. Add --apply --yes (as root) to load it.\n" + rules)
        return 0
    if not a.yes:
        print("warden-install: --apply needs --yes; nothing loaded", file=sys.stderr)
        return 2
    if os.geteuid() != 0 or not shutil.which("nft"):
        print("warden-install: --apply needs root and nft on PATH; nothing loaded", file=sys.stderr)
        return 2
    return subprocess.run(["nft", "-f", "-"], input=rules, text=True).returncode


if __name__ == "__main__":
    sys.exit(main())
