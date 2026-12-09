# self-repair -- detect, repair, prove

A known fault is only repaired when a probe says so. `tools/self-repair tour` walks a registry of recipes; for each
one it runs the detector, and when the detector fails it plays the gesture, then re-runs the proof.

| Recipe key | Meaning |
|---|---|
| `nom` | fault name (also the name of an alert file) |
| `detecteur` | bash command, rc != 0 means the fault is present |
| `geste` | bash command that repairs; must be reversible |
| `preuve` | bash command, rc 0 means the repair holds |
| `copies` | optional glob of the copies the gesture leaves behind |
| `retour` | bash command that undoes this repair; `{copie}` is the exact copy this repair created |

`SR_HOME` is the HOME to heal (default `$HOME`). `SR_RECETTES` names another registry file. The shipped
`tools/self-repair.recettes.json` holds one example: an unreadable `~/.claude/settings.json` is kept as a copy and
the last good `.bak` is restored.

## Journal

`$SR_HOME/.claude/self-repair/journal.jsonl`, one line per fault handled: `resultat` is `prouve` (gesture played,
proof rc 0), `echec-preuve` (proof failed), `echec-geste` (gesture timed out) or `sans-recette` (an alert file
`$SR_HOME/.claude/self-repair/alerts/<name>.txt` with no recipe: it is left as it is). Each line carries the frozen
`retour` command. At most 2 attempts per fault per day; a 3rd prints `plafond` and plays nothing. rc 1 when any
fault is not proved.

## Never a recipe

Destructive, payable or remote gestures. They stay a human's call.

## Known limits

- Aucune panne réelle n'a encore été prouvée réparée au Dell (brief 144, point 10). In English: no real fault has yet been proved repaired; the loop is proved on forged faults
  in a throwaway HOME, not on a live one.
- A recipe is only as good as its probe; a probe that always returns 0 makes every repair "prouve". The test suite
  has a red control for exactly that (unplugged probe).
- The tour is one-shot; scheduling it (cron, systemd timer) is left to the operator.
