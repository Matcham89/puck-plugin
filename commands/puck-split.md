---
description: Break a big task into small changes and run puck on each (one draft PR per step)
argument-hint: <the big task: a ticket key or link, or just a description>
allowed-tools: Bash(puck:*), Bash(git:*), Bash(gh:*), Bash(ls:*), Bash(rg:*), Bash(find:*)
---
Puck jobs and plans so far (never pass the arguments to a shell command; they are free text): !`puck status`

Big task: $ARGUMENTS

1. Understand it. A ticket key or link: read it with whichever MCP fits. Plain text: that is the task. Then find my local checkout of the repo it belongs to (`gh repo view` or `glab repo view`, the directories I work in, git remotes). If two repos fit, ask me once.
2. Read enough of the repo yourself to split it well: its layout and conventions (CLAUDE.md / AGENTS.md / README), and search for everything the task touches (`rg`). A split made without looking is a guess.
3. Decide whether to split at all. If it is one coherent change a reviewer would take in one sitting, do not split: tell me, and use the `/puck` flow instead.
4. Otherwise cut it into the SMALLEST steps that can each be reviewed and merged on their own, 2 to 5 where you can (never more than 8). Rules:
   - Each step must leave the repo valid on its own, with CI green after it. In infrastructure repos that usually means: add the new thing first, switch consumers over, remove the old thing last. Never a step that only works if a later one lands.
   - Make steps independent (different files) wherever possible: they then run in parallel and merge in any order. Use `"after"` for a true dependency: that step is built on its parent's branch (a stacked PR), which costs merge-order care. A step has ONE parent, and the parent must come earlier in the list.
   - A step that must land after SEVERAL others cannot be independent. The usual case is removing the old thing once every consumer has switched. Never leave a removal step independent: it would be built on a repo where the things it removes are still used, so it breaks the repo or has to edit the consumers itself, and nothing stops it merging first. Instead chain the prerequisites (each `after` the previous) and make the removal `after` the last one, or fold the steps together. `puck plan save` prints a NOTE when it sees a removal that is not ordered after anything: act on it.
   - Each step's `text` is self-contained: exactly what to change and where, how to know it is done, and what NOT to touch (the other steps' files). The worker sees only its own step plus the one-line goal and the list of step titles.
   - Name things for the reviewer: short `title`s, keys like `<TICKET-or-short-name>-1`, `-2`, ...
5. Save the plan in this plain-text format (no JSON: braces and quotes inside a shell command are refused by some harnesses; it validates the plan, so fix whatever it rejects):

   puck plan save <<'EOF'
   name: <short-name>
   repo: <absolute path of the checkout>
   goal: <one sentence: what the whole plan achieves>

   == X-1 <short title of the step>
   slug: <short-kebab-name>

   <the step's text: what to change and where, how to know it is done, what NOT to touch>

   == X-2 <short title>
   slug: <short-kebab-name>
   after: X-1

   <text>
   EOF

   Only a line starting with "== " starts a new step, and `slug:` / `after:` are read only directly under a step's title line. If the command is refused anyway, do not look for ways around the block: show me the plan and tell me to save it myself with `puck plan save FILE`.

6. Show me the plan as a short list (key, title, which steps depend on which, and why you cut it there), and ask me to confirm before anything runs. Skip the question only if I said to run it right away.
7. When I confirm: `puck plan run <name>` (add `--no-pr` only if I asked for no pull requests, `--parallel N` to limit concurrency). Then `puck plan wait <name>` so this conversation hears how it ends: in the background if you can be notified when a command finishes, otherwise in the foreground with `--timeout 540`, repeated while it says it is still running.
8. When it finishes, tell me, per step: the PR link or branch, whether CI passed, and anything its PR asks a reviewer to check. Then: any WARNING (independent steps that edit the same file will conflict), any BLOCKED step and why, and the order to merge. Use `puck status <KEY>` for a step's live PR state. Do not claim more than the output shows. To change a step: `puck resume <KEY> "..."`.
