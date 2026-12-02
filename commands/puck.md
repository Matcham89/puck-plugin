---
description: Hand a ticket to an autonomous puck worker (a fresh harness that opens a draft PR)
argument-hint: <ticket key, link, or just a description of the change>
allowed-tools: Bash(puck:*), Bash(git:*), Bash(gh:*), Bash(ls:*)
---
Puck jobs so far (never pass the arguments to a shell command; they are free text): !`puck status`

Hand this ticket to a puck worker: $ARGUMENTS

1. If a job for this ticket is listed above, do not start another. Run `puck status <KEY>` for it: it shows the PR's live state on GitHub, which can differ from the recorded status (a PR may have been closed since). Tell me both, and the options. Still running: `puck wait <KEY>`. Finished or failed: `puck resume <KEY> "what to change"` continues the same worker on the same branch. If its PR was closed (`pr-closed`), resume opens a fresh PR; to start over from scratch instead, `puck clean <KEY>`, and then it can be started again (if `puck start` says the remote branch exists, use a different `--slug`). Do not run any of these without my say-so.
2. Otherwise decide what I gave you. A ticket key or link: read it with whichever MCP fits (Jira, Linear, ...). Plain text describing a change: that text is the ticket, so use it verbatim and do not look anything up. Invent a short key for it (letters, digits, `.` `_` `-`, for example `TASK-<yyyymmdd>-<word>`).
3. Work out which repo it belongs to from the ticket's labels, links and text, then find my local checkout (`gh repo view` or `glab repo view`, the directories I work in, git remotes). If two repos fit, ask me once.
4. Start the worker, giving the ticket title, description and acceptance criteria verbatim (or my own text, if that is all there is):

   puck start <repo-path> <KEY> --slug <3-5-word-kebab-name-for-the-change> <<'EOF'
   <ticket text>
   EOF

5. Tell me the job id in one line. Do not make the change yourself: the worker does.
6. Stay informed: run `puck wait <KEY>` so this conversation hears how it ends. If you can run a command in the background and be notified when it finishes, do that. If not, run it in the foreground with `--timeout 540` and run it again each time it says it is still running. It prints progress lines as the worker submits, publishes and waits for CI.
7. When it finishes, tell me in a few lines: the PR link (or branch), whether CI passed, and the points the PR description asks a reviewer to check. If it ended failed or needs-human, say why, quoting the last progress lines and the failing check, and suggest `puck resume <KEY> "..."`. Do not claim success beyond what `puck wait` printed.
