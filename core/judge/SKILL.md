---
name: integrity-judge
description: Before saying a task is done, fixed or finished, have Codex judge the commit or range that holds the work (integrity-judge). VERDICT=DEFAUTS means fix the defects or tell the human what remains; never declare done on an untreated DEFAUTS. Use at the end of any coding task that produced a commit, and whenever about to claim "done", "fixed", "ready" or "shipped".
---

# integrity-judge: judged before "done"

Your own review finds what you already believe. Before you say the work is done,
a second model reads it cold, in a read-only sandbox.

## When

At the end of every task that produced a commit or a file, before the words
"done", "fixed", "finished", "ready" or "shipped".

## How

1. Commit the work.
2. Judge the commit (or the range of the task, or one file):

   ```
   integrity-judge HEAD --critere "<what the task had to do, in one sentence>"
   integrity-judge "<first>^..HEAD" --critere "..." --repo "<repo>"
   ```

3. Read the exit code and the last line:

   | rc | last line | what you do |
   |---|---|---|
   | 0 | `VERDICT=OK` | you may say done, and quote the verdict |
   | 1 | `VERDICT=DEFAUTS n` | treat each item (below) |
   | 2 | (refused) | fix the cause (codex missing, empty or too big matter), rerun |
   | 3 | (no verdict) | rerun once; if still none, tell the human the work is unjudged |
   | 124 | (timeout) | judge a shorter range, or tell the human the work is unjudged |

## Treating DEFAUTS

For each numbered item:

- A real defect: fix it, commit, and judge again (once).
- Not a defect: say why, with proof (a test, an output, a line of code).
- Not fixable now: name it to the human as what remains.

## Never

- Never say "done" on a `VERDICT=DEFAUTS` with an item left untreated.
- Never say "done" when the work was not judged (rc 2, 3 or 124): say it is unjudged.
- Never loop: one re-judge after the fixes. Remaining items go to the human.
