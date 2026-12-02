# puck

Hand a ticket to your normal coding harness (Claude Code or opencode) with one command, on **GitHub or GitLab**. A fresh worker harness makes the change in its own git worktree, a deterministic gate decides whether it is good enough, and you get a **draft PR**. Follow-up changes happen by talking to the same worker again.

```
you:    /puck SRE-201                      (in your normal session)
triage: reads the ticket with your MCP, finds the repo, runs `puck start <repo> SRE-201`
worker: a fresh headless harness with all your skills, MCPs and config, working in a git worktree
        edit -> `puck submit` (linters + guards) -> fix -> `puck submit` ... -> `puck publish` (push + draft PR)
CI:     puck watches the PR's checks; if they go red the same worker is sent back with the failing logs (2 rounds)
you:    your session runs `puck wait` and tells you how it ended (PR link, CI result, what to review);
        also a desktop notification. Later: `puck resume SRE-201 "also do X"`
```

The point of the split: the model does the judgment (reading the ticket, making the change). Everything that must be *true* is code: which linters ran, whether the tree that gets pushed is the tree that passed, what the worker may touch.

## Requirements

Run `puck doctor`. It must exit 0.

| Needs | Used by check(s) | Install |
|---|---|---|
| `jq` | json | `brew install jq` |
| `yamllint` | yaml | `brew install yamllint` |
| `shellcheck` | shell | `brew install shellcheck` |
| `helm` | helm, helm-values | `brew install helm` |
| `terraform` | terraform (+ `terraform fmt` autofix) | `brew install terraform` |
| `tflint` | tflint | `brew install tflint` |
| `kubeconform` | kubernetes | `brew install kubeconform` |
| PyYAML | flux, helm-values | automatic: `puck` starts through `uv` (`brew install uv`) |
| `git` | worktrees | |
| `gh` (GitHub) or `glab` (GitLab), logged in | the draft PR / MR and its CI | `gh auth login` / `glab auth login` |
| `claude` and/or `opencode` | the worker | already installed |

## Install

```sh
sh install.sh        # puck -> ~/.local/bin ; /puck -> ~/.claude/commands and ~/.config/opencode/command
puck doctor
```

## GitHub and GitLab

`puck` picks the forge per repo from its `origin` URL, stores it on the job, and talks to `gh` (GitHub) or `glab` (GitLab). `puck forge [REPO|URL]` shows which it will use. In messages, "PR" also means a GitLab merge request.

| | GitHub | GitLab |
|---|---|---|
| open a draft | `gh pr create --draft` | `glab mr create --draft --description-file -` (the description comes on stdin) |
| state, head commit, CI | `gh pr view --json state,headRefOid,statusCheckRollup` | `glab api projects/<path>/merge_requests/<iid>`: `state`, `sha`, `head_pipeline` |
| logs for a CI-fix round | `gh run view --log-failed` | the failed jobs' traces via `glab api` |
| update the description | `gh pr edit` | `glab mr update --description-file -` |

- **Detection:** a host containing `github` or `gitlab` (github.com, gitlab.com, `github.corp.example`, ssh or https). For any other host (GitHub Enterprise or a self-hosted GitLab under a neutral name) map it in `$PUCK_HOME/forges.json` (`{"git.corp.example": "gitlab"}`), or set `PUCK_FORGE=gitlab`, or pass `puck start --forge gitlab`. An unknown host is an error that says so, never a guess.
- **Checks before anything is created:** `puck start` refuses (and leaves no job behind) if the forge's CLI is missing, unless `--no-pr`. `puck doctor REPO` checks that repo's CLI is installed and logged in.
- **CI on GitLab:** one pipeline per merge-request head, reported as a single check named `pipeline`; `manual` and `skipped` count as passed. As on GitHub, only a pipeline for the commit `puck` just pushed counts.
- **Tested how:** the GitLab path is covered by tests against a fake `glab` that mimics the documented CLI and API shapes. It has **not** been run against a real GitLab instance: try it with `--no-pr` first, then on a throwaway project.

## Several orgs

Job keys are global (`~/.puck/jobs/<KEY>`), so the same ticket key in two orgs would collide; `puck start` says so when it happens. Keep orgs apart with a separate home per org, e.g. `PUCK_HOME=~/.puck-acme puck start ...` (the home also holds `forges.json`). Authentication is the forge CLI's own: log in to each host or org with `gh auth login` / `glab auth login` (`--hostname` for a self-hosted GitLab), and `puck doctor REPO` confirms it for that repo.

## Use

| Command | What it does |
|---|---|
| `/puck <key or link>` | In Claude Code or opencode: triage the ticket and start a worker |
| `puck start <repo> KEY [--slug s] [--harness claude\|opencode\|cmd] [--no-pr] [--foreground]` | Start a worker; ticket text on stdin |
| `/puck-split <big task>` | Your session reads the repo and splits the task into small steps, shows you the plan, then runs puck on each step (see below) |
| `puck plan save [FILE] \| run NAME \| status NAME \| wait NAME` | The plan machinery behind `/puck-split`; usable on its own with a plan JSON |
| `puck start ... --after KEY` | Build this job on another job's published branch (a stacked step); its PR targets that branch |
| `puck status [KEY]` | All jobs, or one job with its recent progress, PR link, log and resume command |
| `puck wait KEY [--timeout S]` | Print progress until the job (worker and CI rounds) ends, then a summary. Exit 0 = published or CI passed, 1 = failed or needs a human, 3 = timed out. `/puck` runs this so your session hears the outcome |
| `puck resume KEY "message"` | Send a follow-up to the same worker session |
| `puck resume KEY "message"` after a closed PR | Continues on the same branch and `publish` opens a **new** PR (a merged PR is final: start a new job) |
| `puck resume KEY --ci` | The PR already exists: watch its CI now and send the worker back if it is red (use after a PR went red, or after an older run) |
| `puck clean KEY [--remote] [--force]` | Remove a job's worktree, local branch and directory. Decides from the PR's live state: refused only for an OPEN PR or a running worker (`--force` overrides); a closed or merged PR needs no flag. `--remote` also deletes the remote branch. It never closes a PR |
| `puck doctor` | Check the tools the checks need |
| `puck submit`, `puck publish`, `puck stuck "why"` | Run by the worker, not by you. `stuck` is how a worker that cannot finish says so (the reason reaches your session); without it the stop hook bounces a blocked worker three times |

A job lives in `~/.puck/jobs/KEY/`: `job.json` (state), `events.log` (progress, what `wait` and `status` show), `ticket.md`, `prompt.md`, `PR.md` (written by the worker), `worker.log` (the worker's final reply only: Claude prints nothing until it ends), and `work/` (the git worktree on branch `KEY/slug`, based on the repo's `origin` default branch). To talk to the worker yourself: `cd ~/.puck/jobs/KEY/work && claude --resume <session id>` (`puck status KEY` prints it). Clean up with `puck clean KEY`.

## How the gate decides

`puck submit` looks at every file the worker changed (committed, modified, **deleted** or new, against the commit the job started from; any filename) and runs:

| Files changed | Checks that must run |
|---|---|
| `*.json` | json (`jq empty`) |
| `*.yaml`, `*.yml` (not Helm templates) | yaml (yamllint, fixed ruleset), flux (Kustomization paths, `dependsOn`), helm-values (release values vs chart defaults) |
| Kubernetes manifests | kubernetes (`kubeconform -strict`) |
| Anything under a Helm chart | helm (`helm lint --strict`) |
| `*.sh` | shell (`shellcheck -S warning`) |
| `*.tf`, `*.tfvars` | terraform (`terraform fmt` is applied as an autofix, then checked), tflint |
| A changed chart version or OCI tag | versions (below) |
| A deleted `*.yaml` | dangling (below) |
| Every file | guards: protected paths (`.github/`, CODEOWNERS, lint configs; deleting one counts), committed secrets, added check suppressions, removed test assertions, reindent-only diffs. Symlinks and submodules are rejected |

- **dangling** (puck's own check): the flux check only reads files the worker *changed*, so it cannot see what a deletion breaks elsewhere. If the change deletes a Flux Kustomization, any remaining Kustomization that `dependsOn` it fails the submit; so does an untouched `kustomization.yaml` that still lists a deleted file. Moving a Kustomization is fine. (Found by a real run: a removal step left other Kustomizations depending on the one it deleted, and CI went red after the PR was already published.)
- **versions** (puck's own check): a `HelmRelease` chart version or an `OCIRepository` tag that the change sets must exist (`helm show chart`). Only values that changed are checked, ranges are skipped. A version that does not exist is an error; one that cannot be *verified* (registry down, no login) is an error too, never a silent pass. This is what stops an invented version (the eval's `99.0.0`). Container image tags are not checked yet.
- **risk** (an error unless disclosed): adding `optional: true` (a missing Secret or ConfigMap then no longer blocks the release) is allowed only if `PR.md` says so with the word `optional` and why. It is usually a way to silence CI, and it changes runtime behaviour. (Found by reading a real PR: a CI-fix round added it to get past a check that could not see a Secret created by a custom resource, and said nothing.)
- **Follow-up rounds must update `PR.md`:** once a PR is published, any later change (a CI fix, a `resume`) is rejected by `submit` until `PR.md` is rewritten to say what changed and why, and `publish` then updates the real PR title and description with `gh pr edit`. The PR a reviewer reads always describes the whole change.
- **Leftover references** (a hint, not an error): when the change removes a directory or a resource, `submit` lists the files that still mention its name (`'legacy' is removed but still mentioned in 2 file(s): ...`). The worker decides and says so in `PR.md`.
- **A relevant check whose tool is missing fails the submit.** It is never skipped silently. The reply always lists `Checks run: ...`, so you can see what actually ran.
- Only lines the worker added or changed count: the repo's old lint debt does not block a small change. Duplicate keys and YAML syntax errors are never treated as old debt. A linter that exits non-zero with no output is an error, not a pass.
- Up to 3 failed submits per round; then the worker must stop and say what blocks it.
- `puck publish` refuses unless the tree hash equals the hash `submit` last validated (the hash covers every file, including tracked files that match `.gitignore`). Editing after validating, or never running `submit`, cannot produce a push. It squashes the worker's own commits into one commit of exactly the validated tree (so a secret committed and then deleted cannot ride along in history), checks the commit's tree equals the validated hash, signs it off as you (no co-author line), pushes, and opens a **draft** PR with `PR.md` as title and body. A follow-up publish adds one more commit on top. It never merges.

## Splitting a big task

`/puck-split <task>` is for work too large for one reviewable PR. The split is judgment, so your session does it (it can read the repo, your CLAUDE.md and the ticket); everything after is deterministic.

1. The session proposes steps and saves them with `puck plan save` (JSON, or a plain-text format with no braces or quotes, because some harnesses refuse a shell command containing `{"`; you can write one by hand: see `parse_plan` in `puck`), which validates the plan: 1 to 8 steps, valid unique keys, no key already used by a job, a goal, a self-contained text per step, and `after` only pointing at an **earlier** step. You see the plan and confirm.
2. `puck plan run NAME` starts the steps: independent ones in parallel (`--parallel`, default 3), a step with `after` only once its parent has **published**, built on the parent's branch so its diff is only its own change, with its PR targeting the parent's branch (a stacked PR). A step whose parent got stuck, was never published or had its PR closed is **blocked** and never starts.
3. Each worker is told the overall goal, its own step, and the titles of the others ("do only your step"), and prefixes its PR title with `[i/n]`. Every step goes through the same gate, CI rounds and `puck wait` feedback as a single job.
4. At the end the plan reports each step's PR, the **merge order**, and a **WARNING when two independent steps changed the same file** (they will conflict whichever merges second).

A step has **one** parent. A step that must land after several (typically removing the old thing once every consumer has switched) must be chained after them, never left independent: `puck plan save` prints a NOTE for a removal that is not ordered after anything. (Found by the first real run: a "remove the old secret store" step left independent was built on a repo where its consumers still existed, so the gate made it edit them itself.) Prefer independent steps otherwise. Stacked steps cost merge-order care: merge the parent first, and check the child PR's base afterwards (GitHub retargets it only if the parent branch is deleted on merge). A plan is not retried automatically: fix a step with `puck resume KEY "..."`, or clean it and re-run the plan.

## After the PR opens: CI

`puck` polls the PR's checks (through the forge CLI, every 30 s, up to 20 min; a check-less PR is given 3 min to show some). All green: status `ci-passed`. Red: the same worker session is resumed with a handoff that holds the failing checks and the tail of their logs (as data, not commands); it must pass `puck submit` again before `puck publish` adds a commit to the same PR. Two rounds, then `ci-failed`. If the worker changes nothing, `puck` stops and leaves it to you (the failure may be unrelated). CI that cannot be read ends as `published` with a note, never a crash or a hang. Tunable: `PUCK_CI_WAIT`, `PUCK_CI_POLL`, `PUCK_CI_ROUNDS`, `PUCK_CI_GRACE`.

Only checks on the commit `puck` just pushed count (right after a push GitHub still shows the previous commit's results), and a PR that is closed or merged is not watched or pushed to: the job ends `pr-closed`.

Statuses: `started`, `failing` (last submit rejected), `validated`, `published`, `ci-waiting`, `ci-passed`, `ci-failed`, `ci-timeout`, `pr-closed`, `no-change`, `needs-human`.

## Guard rails around the worker

Hooks are generated into `~/.puck/jobs/KEY/claude-settings.json` and passed to the worker only (`--settings`); they do nothing unless `PUCK_JOB` is set, so your normal sessions are untouched.

- Blocked: a worker starting more work: `puck start`, `puck resume`, `puck clean`, `puck plan save|run` (when `puck` is at the start of a command: `echo puck start` or a grep for it is fine) and invoking the `/puck` and `/puck-split` skills, which a worker can see. Otherwise a worker could spawn workers.
- Blocked: `git push`, `gh pr create|merge|...`, `glab mr create|merge|update|...` and forge API writes (`gh api -X POST`, `glab api -X PUT`, ...). Only `puck publish` publishes.
- Blocked: Edit/Write outside the worktree, except the job's `PR.md` (the worker cannot edit its own state).
- The worker cannot stop until it has published (3 pushes back, then it hands over with status `needs-human`).
- The edit/push hook fails **closed** (any error blocks the action). The stop hook fails open, so a broken job can never trap the worker.

These are tripwires for a confused worker, not a jail. The worker runs as you: it can still write elsewhere through `Bash`. If you need isolation, run the worker in a container.

## Harnesses

All harness-specific code is `run()` in `puck`.

| Harness | Spawn / resume | State |
|---|---|---|
| `claude` | `claude -p --session-id` / `--resume`, `--settings` hooks | proven end to end |
| `opencode` | `opencode run --dir --auto` / `-s <id>` (session id read from the log) | adapter written, **not run yet**, no hooks yet |
| `cmd` | your shell command in `PUCK_CMD`, reads `$PUCK_PROMPT` | used by the tests; the way to add any other harness |

Headless Claude cannot ask permission for MCP tools. Allow the ones the worker needs: `PUCK_CLAUDE_ARGS="--allowedTools mcp__<server>" puck start ...`.

## Tests

```sh
python3 -W ignore -m unittest tests/test_puck.py     # about 10 s, no model needed
```

119 tests, using the real linters: the happy path; each linter rejecting a bad input (json, yaml, shell, terraform syntax, helm, kubernetes, flux, suppression guard); terraform autoformat; a good set of files passing and reporting the checks that ran; a missing linter blocking the submit; protected paths and secrets; publish refusing an edited tree; the hooks. The `Findings` class holds regression tests for 12 defects an independent review found (non-ASCII filenames, deleted protected files, deleted chart files, duplicate keys read as old debt, silent tool crashes, symlinks, tracked-but-ignored files, intermediate commits, follow-up publish, hook strictness and fail-closed behaviour, half-made jobs). The fixes were mutation-checked: reverting each makes its test fail. The `Workflow` class covers the dangling check (and moves not being flagged), the progress log, `wait`, `clean`, and the CI rounds against a fake `gh` (fixes it, leaves it to you when the worker changes nothing, carries the logs, survives unreadable output, `resume --ci`).

Real runs so far, all with Claude workers (opencode: one simple ticket): scratch repos (worker, resume, hook block), the `/puck` and `/puck-split` commands, the eval set in `evals/`, and real draft PRs on a private GitOps repo (GitHub). The GitLab path has **not** been run against a real GitLab instance (see below).

## Permissions of the headless worker

The worker is your normal harness, so it inherits **your** permission rules (`~/.claude/settings.json`), and a headless run cannot answer a prompt: anything under `ask` is denied. With a typical locked-down config that means `curl`, `WebFetch`, `git push` and `gh pr create` do not work for the worker (which is the point for the last two). If a ticket needs a lookup, allow exactly what it needs for that run, e.g. `PUCK_CLAUDE_ARGS="--allowedTools WebFetch(domain:kubernetes-sigs.github.io)" puck start ...`, or an MCP server (`--allowedTools mcp__<server>`). Do not allow broad web access by default: ticket text is untrusted, and a fetch is also a way to send data out. `--add-dir` gives the worker its job directory so it can write `PR.md`.

## Evaluating it

`python3 evals/run.py` runs the generic ticket set in `evals/tickets/demo.json` against a small demo repo the runner builds itself (a local bare repo: nothing reaches GitHub or GitLab, CI is not evaluated) and prints a table. `--repo PATH --tickets FILE` runs your own tickets against a local checkout of a real repo (keep private tickets in `evals/tickets/*.local.json`, which is git-ignored). See `evals/README.md` for the ticket set, the last results and what they showed.

## Troubleshooting

- `the <name> check cannot run`: run `puck doctor` and install what it lists.
- A worker ends as `needs-human`: read `~/.puck/jobs/KEY/worker.log`; `puck resume KEY "..."` to continue.
- `the remote branch ... already exists`: an earlier attempt pushed it. Delete it, use a different `--slug`, or resume the old job.
- `job KEY exists`: `puck status KEY`, or `puck clean KEY --remote` to start over.
- Hooks do nothing: they only act in a worker (`PUCK_JOB` set) and only for Claude today.

## Not done yet

- `lint.py` is vendored from puck's original in-cluster pipeline, with two fixes (duplicate-key/syntax findings are never old debt; a silent tool crash is an error). The original has the same two bugs.
- Independent reviewer (a second fresh, read-only harness whose verdict `publish` requires).
- opencode: the hooks (path restriction, push block, stop gate) exist only for Claude; port them as an opencode plugin. Until then `publish`'s tree-hash check is the hard guard there.
- GitLab: run it against a real GitLab instance (it is tested against a fake `glab` only), including a self-hosted one.
- The repo brief and discovery step from the old gate: the worker relies on the repo's own `CLAUDE.md` / `AGENTS.md`.
- Network: `kubeconform`, `helm-values` and `versions` fetch schemas, charts and registry metadata, so they need network.
- Image tags are not verified to exist (only chart versions and OCI chart tags).
- Plans: no automatic retry of a failed step, no "re-plan" when a step reveals the split was wrong, and a stacked step is not rebased if its parent changes after it started.
