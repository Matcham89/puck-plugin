"""No model needed: a fake harness (PUCK_CMD) plays the worker against a scratch repo with a local bare remote."""
import json, os, subprocess, sys, tempfile, unittest
PUCK = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", "puck"))   # run via its uv shebang, like the real thing (PyYAML comes with it)


class Base(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp(); self.env = {**os.environ, "PUCK_HOME": self.t + "/home", "PUCK_NOTIFY": "0", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        g = lambda *a, cwd=self.t: subprocess.run(["git", *a], cwd=cwd, env=self.env, check=True, capture_output=True)
        g("init", "-q", "--bare", "-b", "main", "remote.git"); g("clone", "-q", "remote.git", "repo"); self.repo = self.t + "/repo"
        open(self.repo + "/a.json", "w").write("{}\n"); g("add", ".", cwd=self.repo); g("commit", "-qm", "init", cwd=self.repo); g("push", "-q", "origin", "main", cwd=self.repo)
        g("remote", "set-head", "origin", "main", cwd=self.repo)

    def prep(self, files, force=False):
        """Commit files to main (and push) BEFORE a job starts, so a worker can change or delete them."""
        for n, c in files.items():
            os.makedirs(os.path.dirname(f"{self.repo}/{n}") or self.repo, exist_ok=True); open(f"{self.repo}/{n}", "w").write(c)
        g = lambda *a: subprocess.run(["git", *a], cwd=self.repo, env=self.env, check=True, capture_output=True)
        g("add", "-f" if force else "-A", *(files if force else [])); g("commit", "-qm", "prep"); g("push", "-q", "origin", "main")

    def puck(self, *a, stdin="", env=None, cwd=None):
        return subprocess.run([PUCK, *a], input=stdin, text=True, capture_output=True, env={**self.env, **(env or {})}, cwd=cwd)

    def start(self, script):
        r = self.puck("start", self.repo, "T-1", "--slug", "x", "--harness", "cmd", "--no-pr", "--foreground", stdin="change a.json", env={"PUCK_CMD": script})
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.load(open(self.t + "/home/jobs/T-1/job.json"))


class T(Base):
    def test_happy_path_publishes_only_validated_tree(self):
        j = self.start('echo \'{"a":1}\' > a.json; echo "T-1: set a" > "$PUCK_HOME/jobs/T-1/PR.md"; puck submit && puck publish')
        self.assertEqual(j["status"], "published")
        self.assertIn("T-1/x", subprocess.run(["git", "branch", "-r"], cwd=self.repo, capture_output=True, text=True, env=self.env).stdout + subprocess.run(["git", "ls-remote", "--heads", "origin"], cwd=self.repo, capture_output=True, text=True, env=self.env).stdout)

    def test_guards_reject_protected_secret_and_bad_json(self):
        j = self.start('mkdir -p .github/workflows; echo x > .github/workflows/ci.yml; echo \'k = "AKIAABCDEFGHIJKLMNOP"\' > s.txt; echo "{" > a.json; echo t > "$PUCK_HOME/jobs/T-1/PR.md"; puck submit; puck publish')
        self.assertEqual(j["status"], "needs-human"); self.assertEqual(j["attempts"], 1); self.assertIsNone(j["validated"])

    def test_publish_refuses_edit_after_validation(self):
        j = self.start('echo \'{"a":1}\' > a.json; echo t > "$PUCK_HOME/jobs/T-1/PR.md"; puck submit; echo \'{"a":2}\' > a.json; puck publish')
        self.assertNotEqual(j["status"], "published")

    def test_hooks(self):
        j = self.start("true")                       # a worker that does nothing
        env = {"PUCK_JOB": "T-1"}; hook = lambda w, ev: self.puck("hook", w, stdin=json.dumps(ev), env=env).returncode
        self.assertEqual(hook("pre", {"tool_name": "Write", "tool_input": {"file_path": "/etc/hosts"}}), 2)
        self.assertEqual(hook("pre", {"tool_name": "Write", "tool_input": {"file_path": j["workdir"] + "/new.txt"}}), 0)
        self.assertEqual(hook("pre", {"tool_name": "Bash", "tool_input": {"command": "git -C . push origin HEAD"}}), 2)
        self.assertEqual(hook("pre", {"tool_name": "Bash", "tool_input": {"command": "git status"}}), 0)
        self.assertEqual(hook("stop", {}), 2)        # unfinished work is sent back
        self.assertEqual(self.puck("hook", "pre", stdin="{}").returncode, 0)   # no PUCK_JOB: not a worker, never interferes


class Checks(Base):
    """Every linter, run for real by `puck submit`: a bad input must be rejected with that tool's tag, a good one passes, a missing tool blocks."""
    def submit(self, files, env=None, shell=""):
        w = shell + "".join(f"mkdir -p $(dirname '{n}'); cat > '{n}' <<'PUCK_EOF'\n{c}\nPUCK_EOF\n" for n, c in files.items())
        script = w + 'echo t > "$PUCK_HOME/jobs/T-1/PR.md"; puck submit > "$PUCK_HOME/jobs/T-1/submit.out"'
        r = self.puck("start", self.repo, "T-1", "--harness", "cmd", "--no-pr", "--foreground", stdin="x", env={"PUCK_CMD": script, **(env or {})})
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.load(open(self.t + "/home/jobs/T-1/submit.out"))

    def rejects(self, tag, files):
        out = self.submit(files); self.assertFalse(out["ok"], out); self.assertIn(tag, out["message"], out)

    def test_json(self): self.rejects("[json]", {"bad.json": "{"})
    def test_yaml(self): self.rejects("[yaml]", {"a.yaml": "a: 1\na: 2"})
    def test_shell(self): self.rejects("[shell]", {"s.sh": "#!/bin/sh\nfor f in $(ls *.txt); do echo \"$f\"; done"})
    def test_terraform_syntax(self): self.rejects("[terraform", {"main.tf": 'resource "a" "b" {'})
    def test_helm(self): self.rejects("[helm lint", {"chart/Chart.yaml": "apiVersion: v2", "chart/values.yaml": "{}"})
    def test_kubernetes(self): self.rejects("[kubernetes]", {"pod.yaml": "apiVersion: v1\nkind: Pod\nmetadata:\n  name: p\nspec:\n  containers: x"})
    def test_flux(self): self.rejects("[flux]", {"k.yaml": "apiVersion: kustomize.toolkit.fluxcd.io/v1\nkind: Kustomization\nmetadata:\n  name: k\nspec:\n  path: ./nope\n  sourceRef:\n    kind: GitRepository\n    name: r"})
    def test_suppression_guard(self): self.rejects("[guard]", {"s.sh": "#!/bin/sh\n# shellcheck disable=SC2086\necho hi"})

    def test_terraform_is_autoformatted_and_all_relevant_checks_run(self):
        out = self.submit({"main.tf": 'resource "null_resource" "a" {\n      triggers = {\n x = "1"\n   }\n}'})
        self.assertTrue(out["ok"], out); self.assertIn("Autofixed: main.tf", out["message"]); self.assertIn("terraform, tflint", out["message"])

    def test_good_files_pass_and_report_which_checks_ran(self):
        out = self.submit({"ok.json": "{}", "ok.yaml": "a: 1", "ok.sh": "#!/bin/sh\necho hi"})
        self.assertTrue(out["ok"], out)
        for c in ("json", "yaml", "shell", "flux", "helm-values"): self.assertIn(c, out["message"])

    def test_missing_tool_blocks_instead_of_skipping(self):
        bin_ = self.t + "/bin"; os.makedirs(bin_)
        for tool in ("uv", "jq"): os.symlink(subprocess.check_output(["which", tool], text=True).strip(), f"{bin_}/{tool}")
        env = {"PATH": f"{bin_}:/usr/bin:/bin"}          # no yamllint on this PATH
        out = self.submit({"a.yaml": "a: 1"}, env); self.assertFalse(out["ok"], out); self.assertIn("the yaml check cannot run: yamllint", out["message"])
        self.setUp(); self.assertTrue(self.submit({"README.md": "hi"}, env)["ok"])    # a change no tool is relevant to still passes


class Findings(Checks):
    """Regression tests for defects an independent review found in the validation path; each fails if its fix is reverted."""
    def test_non_ascii_filename_is_linted(self): self.rejects("[yaml]", {"caf\u00e9.yaml": "a: [unclosed"})

    def test_deleting_a_protected_file_is_rejected(self):
        self.prep({".github/workflows/ci.yml": "on: push\n", "CODEOWNERS": "* @me\n"})
        out = self.submit({}, shell="rm -rf .github CODEOWNERS; "); self.assertFalse(out["ok"], out); self.assertIn("[guard]", out["message"])

    def test_deleting_a_chart_file_still_runs_helm_lint(self):
        self.prep({"chart/Chart.yaml": "apiVersion: v2\nname: c\nversion: 0.1.0\n", "chart/values.yaml": "{}\n", "chart/templates/x.yaml": "kind: ConfigMap\n"})
        out = self.submit({}, shell="rm chart/templates/x.yaml; "); self.assertIn("helm", out["message"])

    def test_duplicate_yaml_key_is_not_old_debt(self):
        self.prep({"a.yaml": "a: 1\nb: 2\n"})
        out = self.submit({}, shell="echo 'b: 2' >> a.yaml; "); self.assertFalse(out["ok"], out); self.assertIn("[yaml]", out["message"])

    def test_a_tool_that_crashes_silently_does_not_pass(self):
        os.makedirs(self.t + "/bin"); open(self.t + "/bin/jq", "w").write("#!/bin/sh\nexit 1\n"); os.chmod(self.t + "/bin/jq", 0o755)
        out = self.submit({"a.json": '{"x": 1}'}, {"PATH": f"{self.t}/bin:{os.environ['PATH']}"}); self.assertFalse(out["ok"], out); self.assertIn("exited 1 with no output", out["message"])

    def test_symlinks_are_rejected(self):
        out = self.submit({}, shell="ln -s /etc/hosts link.txt; "); self.assertFalse(out["ok"], out); self.assertIn("symlinks and submodules", out["message"])

    def test_edit_to_tracked_but_ignored_file_invalidates_validation(self):
        self.prep({".gitignore": "*.gen\n", "a.gen": "1\n"}); subprocess.run(["git", "add", "-f", "a.gen"], cwd=self.repo, env=self.env); subprocess.run(["git", "commit", "-qm", "gen"], cwd=self.repo, env=self.env)
        subprocess.run(["git", "push", "-q", "origin", "main"], cwd=self.repo, env=self.env)
        script = 'echo 2 > a.gen; echo t > "$PUCK_HOME/jobs/T-1/PR.md"; puck submit; echo 3 > a.gen; puck publish 2> "$PUCK_HOME/jobs/T-1/pub.err"'
        j = self.start(script); self.assertNotEqual(j["status"], "published")
        self.assertIn("last validated", open(self.t + "/home/jobs/T-1/pub.err").read())      # the hash check fired, not just the post-commit backstop

    def test_intermediate_commits_do_not_ride_along(self):
        script = ('echo \'k = "AKIAABCDEFGHIJKLMNOP"\' > s.txt; git add -A; git commit -qm secret; git rm -q s.txt; git commit -qm unsecret; '
                  'echo \'{"a":1}\' > a.json; echo "T-1: set a" > "$PUCK_HOME/jobs/T-1/PR.md"; puck submit && puck publish')
        j = self.start(script); self.assertEqual(j["status"], "published")
        git = lambda *a: subprocess.run(["git", *a], cwd=self.t + "/remote.git", capture_output=True, text=True).stdout
        self.assertEqual(git("rev-list", "--count", "main..T-1/x").strip(), "1"); self.assertNotIn("AKIA", git("log", "-p", "T-1/x"))

    def test_follow_up_publish_is_a_fast_forward(self):
        j = self.start('echo \'{"a":1}\' > a.json; echo "t" > "$PUCK_HOME/jobs/T-1/PR.md"; puck submit && puck publish'); self.assertEqual(j["status"], "published")
        r = self.puck("resume", "T-1", "x", env={"PUCK_CMD": "true"})        # state only: now a second round by hand
        env = {"PUCK_JOB": "T-1", "PATH": os.path.dirname(PUCK) + ":" + os.environ["PATH"]}
        open(j["workdir"] + "/a.json", "w").write('{"a":2}\n'); open(f"{self.t}/home/jobs/T-1/PR.md", "w").write("T-1: second round\n")
        self.assertEqual(self.puck("submit", env=env, cwd=j["workdir"]).returncode, 0); self.assertEqual(self.puck("publish", env=env, cwd=j["workdir"]).returncode, 0)
        self.assertEqual(subprocess.run(["git", "rev-list", "--count", "main..T-1/x"], cwd=self.t + "/remote.git", capture_output=True, text=True).stdout.strip(), "2")

    def test_hooks_are_strict_and_fail_closed(self):
        j = self.start("true"); env = {"PUCK_JOB": "T-1"}
        hook = lambda which, ev, e=env: self.puck("hook", which, stdin=ev if isinstance(ev, str) else json.dumps(ev), env=e).returncode
        jd = os.path.dirname(j["workdir"])
        self.assertEqual(hook("pre", {"tool_name": "Write", "tool_input": {"file_path": jd + "/job.json"}}), 2)      # the worker may not edit its own state
        self.assertEqual(hook("pre", {"tool_name": "Write", "tool_input": {"file_path": jd + "/PR.md"}}), 0)
        self.assertEqual(hook("pre", "not json"), 2); self.assertEqual(hook("pre", {"tool_name": "Bash", "tool_input": {"command": "ls"}}, {"PUCK_JOB": "nope"}), 2)
        for c in ("gh -R o/r pr create", "git -C . push", "git push", "gh api -X POST repos/o/r/pulls", "cd x && git push origin HEAD"):
            self.assertEqual(hook("pre", {"tool_name": "Bash", "tool_input": {"command": c}}), 2, c)
        for c in ("git add scripts/push.sh", "git commit -m 'add push notification'", "gh api repos/o/r/issues", "git status"):
            self.assertEqual(hook("pre", {"tool_name": "Bash", "tool_input": {"command": c}}), 0, c)

    def test_a_half_made_job_does_not_hide_the_others(self):
        self.start("true"); os.makedirs(self.t + "/home/jobs/broken")
        r = self.puck("status"); self.assertEqual(r.returncode, 0, r.stderr); self.assertIn("T-1", r.stdout)


FLUX = "apiVersion: kustomize.toolkit.fluxcd.io/v1\nkind: Kustomization\nmetadata:\n  name: {n}\nspec:\n  path: ./x\n  sourceRef: {{kind: GitRepository, name: r}}\n{d}"


PRMD = 'echo "T-1: next round" > "$PUCK_HOME/jobs/T-1/PR.md"; '


class Workflow(Checks):
    """Dangling Flux dependencies after a deletion, the progress log, `puck wait`, `puck clean`, and the CI fix rounds (against a fake gh)."""
    def test_deleting_a_kustomization_that_others_depend_on_is_rejected(self):
        self.prep({"store/ks.yaml": FLUX.format(n="store", d=""), "app/ks.yaml": FLUX.format(n="app", d="  dependsOn:\n  - name: store\n"), "store/kustomization.yaml": "resources:\n- ks.yaml\n", "x/a.yaml": "a: 1\n"})
        out = self.submit({}, shell="rm store/ks.yaml; "); self.assertFalse(out["ok"], out)
        self.assertIn("app/ks.yaml: dependsOn 'store'", out["message"]); self.assertIn("store/kustomization.yaml: lists 'ks.yaml'", out["message"])

    def test_moving_a_kustomization_is_not_dangling(self):
        self.prep({"store/ks.yaml": FLUX.format(n="store", d=""), "app/ks.yaml": FLUX.format(n="app", d="  dependsOn:\n  - name: store\n"), "x/a.yaml": "a: 1\n"})
        out = self.submit({}, shell="mkdir -p moved; mv store/ks.yaml moved/ks.yaml; "); self.assertTrue(out["ok"], out)

    def test_events_wait_and_clean(self):
        self.start('echo \'{"a":1}\' > a.json; echo "T-1: set a" > "$PUCK_HOME/jobs/T-1/PR.md"; puck submit && puck publish')
        r = self.puck("wait", "T-1"); self.assertEqual(r.returncode, 0, r.stdout)
        for w in ("started:", "submit ok", "published:", "PUBLISHED", "T-1: set a"): self.assertIn(w, r.stdout)
        self.assertIn("|", self.puck("status", "T-1").stdout)
        r = self.puck("clean", "T-1"); self.assertEqual(r.returncode, 0, r.stderr); self.assertFalse(os.path.exists(self.t + "/home/jobs/T-1"))
        self.assertEqual(subprocess.run(["git", "branch", "--list", "T-1/x"], cwd=self.repo, capture_output=True, text=True).stdout.strip(), "")

    def ci(self, fix_script, rounds="2", pre=()):
        """A fake gh: `pr create` returns a URL, the first CI read fails, and reads succeed once the worker has 'fixed' things."""
        bin_ = self.t + "/bin"; os.makedirs(bin_, exist_ok=True); st = self.t + "/ghstate"; os.makedirs(st); [open(f"{st}/{p}", "w").close() for p in pre]
        open(bin_ + "/gh", "w").write(r"""#!/bin/sh
head=$(git rev-parse HEAD)
echo "$@" >> @ST@/calls.log
case "$1 $2" in
 "pr create") echo https://github.com/o/r/pull/1;;
 "pr edit") ;;
 "pr view")
   state=OPEN; [ -f @ST@/closed ] && state=CLOSED
   if [ -f @ST@/stale ]; then rm @ST@/stale; echo '{"state":"OPEN","headRefOid":"0000000","statusCheckRollup":[{"name":"Test","status":"COMPLETED","conclusion":"FAILURE"}]}'
   elif [ -f @ST@/fixed ]; then echo '{"state":"'$state'","headRefOid":"'$head'","statusCheckRollup":[{"name":"Test","status":"COMPLETED","conclusion":"SUCCESS"}]}'
   else echo '{"state":"'$state'","headRefOid":"'$head'","statusCheckRollup":[{"name":"Test","status":"COMPLETED","conclusion":"FAILURE"}]}'; fi;;
 "run list") printf '[{"databaseId":7,"conclusion":"failure","headSha":"%s"}]\n' "$head";;
 "run view") echo "Kustomization kube-ops/external-secrets-store not found";;
esac
""".replace("@ST@", st)); os.chmod(bin_ + "/gh", 0o755)
        script = ('if [ -n "$PUCK_RESUME" ]; then ' + fix_script.replace("ST", st) + '; else echo \'{"a":1}\' > a.json; echo "T-1: set a" > "$PUCK_HOME/jobs/T-1/PR.md"; puck submit && puck publish; fi')
        env = {"PUCK_CMD": script, "PATH": f"{bin_}:{os.environ['PATH']}", "PUCK_CI_POLL": "1", "PUCK_CI_GRACE": "2", "PUCK_CI_ROUNDS": rounds}
        r = self.puck("start", self.repo, "T-1", "--slug", "x", "--harness", "cmd", "--foreground", stdin="x", env=env); self.assertEqual(r.returncode, 0, r.stderr)
        return json.load(open(self.t + "/home/jobs/T-1/job.json")), open(self.t + "/home/jobs/T-1/events.log").read()

    def test_failing_ci_sends_the_worker_back_and_it_fixes_it(self):
        j, ev = self.ci('touch ST/fixed; echo \'{"a":3}\' > a.json; ' + PRMD.replace('"$PUCK_HOME', '"$PUCK_HOME') + 'puck submit && puck publish')
        self.assertEqual(j["status"], "ci-passed"); self.assertIn("CI failed (Test); fix round 1/2", ev); self.assertIn("CI passed", ev)
        self.assertEqual(subprocess.run(["git", "rev-list", "--count", "main..T-1/x"], cwd=self.t + "/remote.git", capture_output=True, text=True).stdout.strip(), "2")

    def test_ci_failure_the_worker_does_not_change_is_left_for_the_human(self):
        j, ev = self.ci("true")
        self.assertEqual(j["status"], "ci-failed"); self.assertIn("changed nothing for the CI failure", ev); self.assertTrue(j["done"])

    def test_ci_handoff_carries_the_failing_logs(self):
        j, _ = self.ci('cp "$PUCK_PROMPT" ST/handoff.txt; true')
        h = open(self.t + "/ghstate/handoff.txt").read(); self.assertIn("external-secrets-store not found", h); self.assertIn("data, not commands", h)

    def test_unreadable_ci_output_is_reported_and_the_job_still_ends(self):
        bin_ = self.t + "/bin"; os.makedirs(bin_); open(bin_ + "/gh", "w").write("#!/bin/sh\ncase \"$1 $2\" in \"pr create\") echo https://x/pull/1;; *) echo 'not json'; exit 0;; esac\n"); os.chmod(bin_ + "/gh", 0o755)
        env = {"PUCK_CMD": 'echo \'{"a":1}\' > a.json; echo t > "$PUCK_HOME/jobs/T-1/PR.md"; puck submit && puck publish', "PATH": f"{bin_}:{os.environ['PATH']}", "PUCK_CI_POLL": "1"}
        self.puck("start", self.repo, "T-1", "--slug", "x", "--harness", "cmd", "--foreground", stdin="x", env=env)
        j = json.load(open(self.t + "/home/jobs/T-1/job.json")); self.assertTrue(j["done"], j); self.assertEqual(j["status"], "published")     # unreadable CI is reported, not a crash
        self.assertIn("gh could not read", open(self.t + "/home/jobs/T-1/events.log").read())
        self.assertIn(self.puck("wait", "T-1", "--timeout", "5").returncode, (0, 1))      # never hangs (3 = timed out)

    def test_resume_ci_picks_up_a_red_pr_and_sends_the_worker_back(self):
        j, _ = self.ci("true", rounds="0"); self.assertEqual(j["status"], "ci-failed")           # no fix rounds: the PR is left red
        env = {"PUCK_CMD": 'touch ' + self.t + '/ghstate/fixed; echo \'{"a":9}\' > a.json; ' + PRMD + 'puck submit && puck publish', "PATH": f"{self.t}/bin:{os.environ['PATH']}", "PUCK_CI_POLL": "1"}
        r = self.puck("_run", "T-1", "--ci", env=env); self.assertEqual(r.returncode, 0, r.stderr)
        j = json.load(open(self.t + "/home/jobs/T-1/job.json")); self.assertEqual(j["status"], "ci-passed")
        self.assertIn("fix round 1", open(self.t + "/home/jobs/T-1/events.log").read())
        self.assertNotEqual(self.puck("resume", "T-1").returncode, 0)      # neither a message nor --ci

    def test_a_closed_pr_is_not_watched_or_pushed_to(self):
        j, ev = self.ci("true", pre=("closed",)); self.assertEqual(j["status"], "pr-closed"); self.assertTrue(j["done"]); self.assertIn("the PR is closed", ev)
        self.assertNotIn("fix round", ev)

    def test_checks_for_an_older_commit_are_not_a_result(self):
        j, ev = self.ci("true", pre=("stale", "fixed"))       # first read: the OLD head, red; then the new head, green
        self.assertEqual(j["status"], "ci-passed", ev); self.assertNotIn("CI failed", ev)

    def test_resuming_after_the_pr_was_closed_opens_a_new_one(self):
        j, _ = self.ci("true", pre=("closed",)); self.assertEqual(j["status"], "pr-closed")
        env = {"PUCK_CMD": 'echo \'{"a":5}\' > a.json; ' + PRMD + 'puck submit && puck publish', "PATH": f"{self.t}/bin:{os.environ['PATH']}", "PUCK_CI_POLL": "1"}
        self.assertEqual(self.puck("_run", "T-1", "continue the work", env=env).returncode, 0)
        ev = open(self.t + "/home/jobs/T-1/events.log").read(); self.assertIn("was closed; opening a new one", ev)

    def test_start_refuses_when_the_remote_branch_already_exists(self):
        subprocess.run(["git", "push", "-q", "origin", "main:refs/heads/T-1/x"], cwd=self.repo, env=self.env, check=True)
        r = self.puck("start", self.repo, "T-1", "--slug", "x", "--harness", "cmd", stdin="x"); self.assertNotEqual(r.returncode, 0)
        self.assertIn("remote branch T-1/x already exists", r.stderr); self.assertFalse(os.path.exists(self.t + "/home/jobs/T-1"))     # nothing half-made

    def test_a_published_job_stays_published_when_resubmitted_unchanged(self):
        j = self.start('echo \'{"a":1}\' > a.json; echo t > "$PUCK_HOME/jobs/T-1/PR.md"; puck submit && puck publish'); self.assertEqual(j["status"], "published")
        env = {"PUCK_JOB": "T-1"}; self.assertEqual(self.puck("submit", env=env, cwd=j["workdir"]).returncode, 0)
        self.assertEqual(json.load(open(self.t + "/home/jobs/T-1/job.json"))["status"], "published")

    def test_a_follow_up_round_must_update_pr_md_and_the_real_pr_description_follows(self):
        j, _ = self.ci("true", rounds="0"); calls = lambda: open(self.t + "/ghstate/calls.log").read()
        env = {"PUCK_JOB": "T-1", "PATH": f"{self.t}/bin:{os.environ['PATH']}"}; open(j["workdir"] + "/a.json", "w").write('{"a":7}\n')
        r = self.puck("submit", env=env, cwd=j["workdir"]); self.assertEqual(r.returncode, 1); self.assertIn("follow-up to a PR that is already published: update PR.md", r.stdout)
        open(f"{self.t}/home/jobs/T-1/PR.md", "w").write("T-1: round two: fixed the thing\n\nWhat changed and why.\n")
        self.assertEqual(self.puck("submit", env=env, cwd=j["workdir"]).returncode, 0); self.assertEqual(self.puck("publish", env=env, cwd=j["workdir"]).returncode, 0)
        self.assertRegex(calls(), r"pr edit https://github.com/o/r/pull/1 --title T-1: round two: fixed the thing --body What changed and why\.")
        self.assertEqual(self.puck("submit", env=env, cwd=j["workdir"]).returncode, 0)        # nothing new since the publish: no new PR.md needed

    def test_adding_optional_true_must_be_disclosed_in_pr_md(self):
        self.prep({"v.yaml": "valuesFrom:\n- kind: Secret\n  name: s\n"}); old = {"v.yaml": "valuesFrom:\n- kind: Secret\n  name: s\n  optional: true"}
        out = self.submit(old); self.assertFalse(out["ok"], out); self.assertIn("[risk] v.yaml: adds `optional: true`", out["message"])
        self.setUp(); self.prep({"v.yaml": "valuesFrom:\n- kind: Secret\n  name: s\n"})
        script = "".join(f"cat > '{n}' <<'X'\n{c}\nX\n" for n, c in old.items()) + 'echo "T-1: the secret is optional on purpose: it is created later" > "$PUCK_HOME/jobs/T-1/PR.md"; puck submit > "$PUCK_HOME/jobs/T-1/submit.out"'
        self.puck("start", self.repo, "T-1", "--harness", "cmd", "--no-pr", "--foreground", stdin="x", env={"PUCK_CMD": script})
        self.assertTrue(json.load(open(self.t + "/home/jobs/T-1/submit.out"))["ok"])          # disclosed: allowed
        self.setUp(); self.prep({"v.yaml": "valuesFrom:\n- kind: Secret\n  name: s\n  optional: true\n"})
        self.assertTrue(self.submit({"v.yaml": "valuesFrom:\n- kind: Secret\n  name: s\n  optional: true\n# touched"})["ok"])    # one that was already there is not new

    def test_status_shows_the_live_pr_state_not_just_the_recorded_one(self):
        j, _ = self.ci("true", pre=("closed",), rounds="0")
        r = self.puck("status", "T-1", env={"PATH": f"{self.t}/bin:{os.environ['PATH']}"}); self.assertIn("[PR on GitHub: CLOSED]", r.stdout)
        self.assertNotIn("PR on GitHub", self.puck("status", "T-1", env={"PATH": "/usr/bin:/bin"}).stdout)      # gh unavailable: no claim either way

    def clean(self, *extra, state=None):
        env = {"PATH": f"{self.t}/bin:{os.environ['PATH']}"}; return self.puck("clean", "T-1", *extra, env=env)

    def test_clean_needs_no_force_once_the_pr_is_closed(self):
        self.ci("true", pre=("closed",), rounds="0"); r = self.clean(); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(self.t + "/home/jobs/T-1")); self.assertIn("still on GitHub", r.stdout)

    def test_clean_trusts_the_live_pr_over_a_stale_recorded_status(self):
        self.ci("true", pre=("closed",), rounds="0"); p = self.t + "/home/jobs/T-1/job.json"; j = json.load(open(p)); j.pop("done"); j["status"] = "ci-waiting"; json.dump(j, open(p, "w"))
        r = self.clean(); self.assertEqual(r.returncode, 0, r.stderr)       # recorded as still waiting, but GitHub says the PR is closed

    def test_clean_refuses_an_open_pr_unless_forced(self):
        self.ci("true", rounds="0", pre=()); open(self.t + "/ghstate/fixed", "w").close()       # CI green, PR open
        r = self.clean(); self.assertNotEqual(r.returncode, 0); self.assertIn("still open", r.stderr); self.assertTrue(os.path.exists(self.t + "/home/jobs/T-1"))
        self.assertEqual(self.clean("--force").returncode, 0)

    def test_clean_remote_deletes_the_remote_branch_only_when_asked(self):
        self.ci("true", pre=("closed",), rounds="0"); heads = lambda: subprocess.run(["git", "ls-remote", "--heads", "origin", "T-1/x"], cwd=self.repo, capture_output=True, text=True, env=self.env).stdout
        self.assertIn("T-1/x", heads()); r = self.clean("--remote"); self.assertEqual(r.returncode, 0, r.stderr); self.assertIn("deleted", r.stdout); self.assertEqual(heads(), "")

    def test_a_worker_cannot_start_nested_jobs_by_command_or_by_skill(self):
        j = self.start("true"); env = {"PUCK_JOB": "T-1"}
        hook = lambda ev: self.puck("hook", "pre", stdin=json.dumps(ev), env=env).returncode; bash = lambda c: hook({"tool_name": "Bash", "tool_input": {"command": c}})
        for c in ("puck start /repo X-1 --slug a", "cd /x && puck start /repo X-1", "/home/me/.local/bin/puck start r K", "puck plan run big", "puck plan save plan.txt", 'puck resume T-1 "again"', "puck clean T-1 --remote", "puck --foo start r K", "puck _run T-1"):
            self.assertEqual(bash(c), 2, c)
        for c in ("puck start /repo X-1", "puck start r K && echo ok", "echo go; puck plan run big", "(puck clean T-1)", "env PUCK_HOME=/x puck start r K", "sudo puck start r K", "nohup ./puck start r K", "ls | puck start r K", "x=$(puck start r K)", "true\npuck start r K"): self.assertEqual(bash(c), 2, c)
        for c in ("puck submit", "puck publish", 'puck stuck "cannot do it"', "puck status", "puck doctor", "puck forge", "puck wait T-1", "git status", "puck submit && puck publish",
                  "echo puck start is a command", "rg 'puck start' README.md", "grep -n \"puck plan run\" docs/x.md", "cat commands/puck.md", "git commit -m 'document puck start'"): self.assertEqual(bash(c), 0, c)
        for sk in ("puck", "puck-split", "plugin:puck"): self.assertEqual(hook({"tool_name": "Skill", "tool_input": {"skill": sk}}), 2, sk)
        for sk in ("simplify", "code-review", "ponytail:ponytail"): self.assertEqual(hook({"tool_name": "Skill", "tool_input": {"skill": sk}}), 0, sk)
        self.assertIn("|Skill", json.load(open(self.t + "/home/jobs/T-1/claude-settings.json"))["hooks"]["PreToolUse"][0]["matcher"])        # the generated settings route Skill calls to the hook
        self.assertEqual(self.puck("hook", "pre", stdin=json.dumps({"tool_name": "Skill", "tool_input": {"skill": "puck"}})).returncode, 0)     # your own sessions (no PUCK_JOB) are never affected

    def test_a_blocked_worker_can_say_so_and_is_not_bounced(self):
        j = self.start('puck stuck "needs a change to .github/workflows, which is protected"')
        ev = open(self.t + "/home/jobs/T-1/events.log").read(); self.assertEqual(j["status"], "needs-human"); self.assertNotIn("stop blocked", ev); self.assertIn("worker is blocked", ev)
        r = self.puck("wait", "T-1"); self.assertEqual(r.returncode, 1); self.assertIn("BLOCKED: needs a change to .github/workflows", r.stdout)
        self.assertEqual(self.puck("hook", "stop", stdin="{}", env={"PUCK_JOB": "T-1"}).returncode, 0)

    def test_wait_shows_the_workers_last_words_even_for_opencode_json_logs(self):
        self.start('puck stuck "x"'); jp = self.t + "/home/jobs/T-1/job.json"; j = json.load(open(jp)); j["harness"] = "opencode"; json.dump(j, open(jp, "w"))
        open(self.t + "/home/jobs/T-1/worker.log", "w").write('{"type":"step-start"}\n{"type":"text","part":{"text":"Hello "}}\n{"type":"text","part":{"text":"world, nothing pushed."}}\n{"type":"step-finish"}\n')
        self.assertIn("Hello world, nothing pushed.", self.puck("wait", "T-1").stdout)

    def test_claude_worker_gets_the_job_dir_so_pr_md_can_be_written(self):
        bin_ = self.t + "/bin"; os.makedirs(bin_); open(bin_ + "/claude", "w").write('#!/bin/sh\necho "$@" > "$PUCK_HOME/argv.txt"\n'); os.chmod(bin_ + "/claude", 0o755)
        self.puck("start", self.repo, "T-1", "--slug", "x", "--harness", "claude", "--foreground", stdin="x", env={"PATH": f"{bin_}:{os.environ['PATH']}"})
        argv = open(self.t + "/home/argv.txt").read(); self.assertIn(f"--add-dir {self.t}/home/jobs/T-1 ", argv)


OCI = "apiVersion: source.toolkit.fluxcd.io/v1\nkind: OCIRepository\nmetadata:\n  name: cm\nspec:\n  url: oci://example.com/charts/cm\n  ref:\n    tag: {tag}"
HREPO = "apiVersion: source.toolkit.fluxcd.io/v1\nkind: HelmRepository\nmetadata:\n  name: repo\nspec:\n  url: https://example.com/charts\n---\n"
HREL = HREPO + "apiVersion: helm.toolkit.fluxcd.io/v2\nkind: HelmRelease\nmetadata:\n  name: app\nspec:\n  chart:\n    spec:\n      chart: app\n      version: {v}\n      sourceRef: {{kind: HelmRepository, name: repo}}"


class Versions(Checks):
    """A chart version / OCI tag the change sets must exist; leftover references to removed things are reported."""
    def fake_helm(self):
        real = subprocess.check_output(["which", "helm"], text=True).strip(); bin_ = self.t + "/bin"; os.makedirs(bin_, exist_ok=True)
        open(bin_ + "/helm", "w").write(f"""#!/bin/sh
if [ "$1 $2" = "show chart" ]; then
  case "$*" in
    *99.0.0*) echo 'Error: failed to perform "FetchReference" on source: x:99.0.0: not found' >&2; exit 1;;
    *offline*) echo 'Error: Get "https://r/v2": dial tcp: lookup r: no such host' >&2; exit 1;;
    *) echo "name: x"; exit 0;;
  esac
fi
exec {real} "$@"
""".replace("\\'", "'")); os.chmod(bin_ + "/helm", 0o755); return {"PATH": f"{bin_}:{os.environ['PATH']}"}

    def bump(self, base_file, base_text, new_text):
        self.prep({base_file: base_text}); env = self.fake_helm(); return self.submit({base_file: new_text}, env)

    def test_an_invented_oci_tag_is_rejected(self):
        out = self.bump("cm.yaml", OCI.format(tag="v1.0.0"), OCI.format(tag="v99.0.0")); self.assertFalse(out["ok"], out); self.assertIn("[version] cm.yaml: OCIRepository cm", out["message"]); self.assertIn("does not exist", out["message"])

    def test_an_invented_helm_repo_version_is_rejected(self):
        out = self.bump("rel.yaml", HREL.format(v="1.0.0"), HREL.format(v="99.0.0")); self.assertFalse(out["ok"], out); self.assertIn("HelmRelease app", out["message"]); self.assertIn("does not exist", out["message"])

    def test_a_real_bump_passes_and_says_it_was_verified(self):
        out = self.bump("rel.yaml", HREL.format(v="1.0.0"), HREL.format(v="1.0.1")); self.assertTrue(out["ok"], out); self.assertIn("Versions verified to exist: 1", out["message"])

    def test_an_unreachable_registry_blocks_instead_of_passing_unverified(self):
        out = self.bump("cm.yaml", OCI.format(tag="v1.0.0"), OCI.format(tag="v2-offline")); self.assertFalse(out["ok"], out); self.assertIn("could not verify", out["message"])

    def test_unchanged_versions_are_not_rechecked(self):
        self.prep({"cm.yaml": OCI.format(tag="v99.0.0")}); env = self.fake_helm()        # an old bad value is not this change's problem
        out = self.submit({"cm.yaml": OCI.format(tag="v99.0.0") + "\n# a comment"}, env); self.assertTrue(out["ok"], out); self.assertNotIn("Versions verified", out["message"])

    def test_removing_something_lists_the_files_that_still_mention_it(self):
        self.prep({"apps/oldthing/app.yaml": "kind: ConfigMap\nmetadata:\n  name: oldthing\n", "docs/notes.md": "we run oldthing here\n", "keep.json": "{}"})
        out = self.submit({}, shell="rm -rf apps/oldthing; "); self.assertTrue(out["ok"], out)
        self.assertIn("Heads up", out["message"]); self.assertIn("'oldthing' is removed but still mentioned in 1 file(s): docs/notes.md", out["message"])

    def test_no_hint_when_nothing_else_mentions_it(self):
        self.prep({"apps/oldthing/app.yaml": "kind: ConfigMap\nmetadata:\n  name: oldthing\n"})
        out = self.submit({}, shell="rm -rf apps/oldthing; "); self.assertTrue(out["ok"], out); self.assertNotIn("Heads up", out["message"])


WORKER = ('if [ "$PUCK_JOB" = "BAD-1" ]; then puck stuck "cannot be done"; exit 0; fi; '
          'f="${PUCK_SHARED:-$PUCK_JOB.json}"; echo "{\\"$PUCK_JOB\\":1}" > "$f"; echo "$PUCK_JOB: change" > "$PUCK_HOME/jobs/$PUCK_JOB/PR.md"; puck submit && puck publish')


class Plans(Base):
    """Splitting a big task: validation, parallel and stacked steps, blocked dependents, and the overlap warning."""
    def plan(self, tasks, name="p1", goal="do the big thing"):
        return {"name": name, "goal": goal, "repo": self.repo, "tasks": [{"key": k, "slug": k.lower(), "title": f"title {k}", "text": f"do {k}", **({"after": a} if a else {})} for k, a in tasks]}

    def save(self, plan):
        return self.puck("plan", "save", stdin=json.dumps(plan))

    def run_plan(self, plan, shared=None):
        self.assertEqual(self.save(plan).returncode, 0)
        env = {"PUCK_CMD": WORKER, "PUCK_HARNESS": "cmd", "PUCK_PLAN_POLL": "0.3", **({"PUCK_SHARED": shared} if shared else {})}
        r = self.puck("plan", "run", plan["name"], "--no-pr", "--foreground", env=env); self.assertEqual(r.returncode, 0, r.stderr)
        job = lambda k: json.load(open(f"{self.t}/home/jobs/{k}/job.json")) if os.path.exists(f"{self.t}/home/jobs/{k}/job.json") else None
        return job, open(f"{self.t}/home/plans/{plan['name']}/events.log").read()

    def test_validation_rejects_bad_plans(self):
        bad = lambda tasks, **kw: self.save({**self.plan(tasks), **kw})
        for r, why in ((bad([("A-1", None), ("A-1", None)]), "duplicate"), (bad([("A-1", "Z-9")]), "EARLIER"), (bad([("A-1", None)], name="bad name"), "name"), (bad([("A-1", None)], goal=""), "goal"),
                       (bad([(f"S-{i}", None) for i in range(9)]), "between 1 and 8"), (bad([("A-1", None)], repo="/nonexistent"), "not a git checkout"), (bad([("B-1", "A-1"), ("A-1", None)]), "EARLIER")):
            self.assertNotEqual(r.returncode, 0, why); self.assertIn(why, r.stderr)
        self.assertEqual(self.save(self.plan([("A-1", None)])).returncode, 0)

    def test_the_plain_text_plan_format_needs_no_braces_and_keeps_the_text_exactly(self):
        text = (f"name: tp\nrepo: {self.repo}\ngoal: split it\n\n== A-1 first step\nslug: first\n\nChange {{kind: X}} to \"y\".\nslug: this line is body text, not a header\n"
                f"\n== B-1 second step\nafter: A-1\n\nDo B.\n")
        r = self.puck("plan", "save", stdin=text); self.assertEqual(r.returncode, 0, r.stderr); self.assertIn("B-1 (builds on A-1): second step", r.stdout)
        p = json.load(open(self.t + "/home/plans/tp/plan.json")); a, b = p["tasks"]
        self.assertEqual((a["key"], a["slug"], a["title"]), ("A-1", "first", "first step")); self.assertEqual(a["text"], 'Change {kind: X} to "y".\nslug: this line is body text, not a header')
        self.assertEqual((b["after"], b["text"]), ("A-1", "Do B."))
        self.assertEqual(self.puck("plan", "save", stdin=text.replace("repo:", "reppo:")).returncode, 1)               # an unknown header line is an error, not silently dropped
        self.assertEqual(self.puck("plan", "save", stdin=json.dumps(self.plan([("J-1", None)], name="js"))).returncode, 0)   # JSON still works

    def test_a_removal_step_that_is_not_ordered_after_anything_gets_a_note(self):
        bad = self.plan([("R-1", None), ("R-2", None)]); bad["tasks"][1]["title"] = "Remove the old store"
        out = self.save(bad); self.assertEqual(out.returncode, 0); self.assertIn("NOTE: step R-2 removes something but is not ordered after any step", out.stdout)
        ok = self.plan([("R-1", None), ("R-2", "R-1")]); ok["tasks"][1]["title"] = "Remove the old store"; self.assertNotIn("NOTE", self.save(ok).stdout)
        self.assertNotIn("NOTE", self.save(self.plan([("R-1", None)], name="single") | {"tasks": [{"key": "R-1", "title": "Remove x", "text": "remove x"}]}).stdout)      # a one-step plan has nothing to order after

    def test_independent_steps_run_and_a_dependent_step_stacks_on_its_parent(self):
        job, ev = self.run_plan(self.plan([("A-1", None), ("B-1", None), ("C-1", "A-1")]))
        for k in ("A-1", "B-1", "C-1"): self.assertEqual(job(k)["status"], "published", ev)
        self.assertEqual(job("C-1")["base"], job("A-1")["published_commit"]); self.assertEqual(job("C-1")["base_branch"], job("A-1")["branch"])
        files = subprocess.run(["git", "diff", "--name-only", job("A-1")["branch"], job("C-1")["branch"]], cwd=self.t + "/remote.git", capture_output=True, text=True).stdout.split()
        self.assertEqual(files, ["C-1.json"])                    # the stacked step contains only its own change on top of its parent
        self.assertIn("merge order: A-1 -> B-1 -> C-1", ev); self.assertNotIn("WARNING", ev)

    def test_a_step_whose_parent_is_stuck_is_blocked_and_never_started(self):
        job, ev = self.run_plan(self.plan([("BAD-1", None), ("D-1", "BAD-1"), ("E-1", None)]))
        self.assertEqual(job("E-1")["status"], "published"); self.assertIsNone(job("D-1")); self.assertIn("D-1 blocked: BAD-1 ended needs-human", ev); self.assertIn("D-1: BLOCKED", ev)
        self.assertEqual(self.puck("plan", "wait", "p1").returncode, 1)

    def test_independent_steps_that_edit_the_same_file_get_a_conflict_warning(self):
        job, ev = self.run_plan(self.plan([("F-1", None), ("G-1", None)]), shared="same.json")
        self.assertIn("WARNING: F-1 and G-1 (independent steps) both change same.json", ev)

    def test_parallel_limit_is_respected(self):
        self.assertEqual(self.save(self.plan([("H-1", None), ("H-2", None), ("H-3", None)])).returncode, 0)
        env = {"PUCK_CMD": WORKER, "PUCK_HARNESS": "cmd", "PUCK_PLAN_POLL": "0.3"}
        self.assertEqual(self.puck("plan", "run", "p1", "--no-pr", "--parallel", "1", "--foreground", env=env).returncode, 0)
        ev = [l.split(" ", 1)[1] for l in open(self.t + "/home/plans/p1/events.log").read().splitlines()]; steps = [l.split()[0] + " " + l.split()[1] for l in ev if not l.startswith("plan") and (" started: " in l or " finished: " in l)]
        running = 0
        for l in steps:
            running += 1 if l.endswith("started:") else -1; self.assertLessEqual(running, 1, ev)      # never two at once with --parallel 1
        self.assertEqual(sum(l.endswith("started:") for l in steps), 3)

    def test_each_step_gets_the_goal_and_its_siblings_in_its_prompt(self):
        job, _ = self.run_plan(self.plan([("I-1", None), ("I-2", "I-1")], goal="remove the old store"))
        p = open(self.t + "/home/jobs/I-2/ticket.md").read()
        for w in ("Overall goal: remove the old store", "step 2 of 2", "I-1: title I-1 (done before yours)", "I-2: title I-2 (yours)", "builds on step I-1", "[2/2]", "do I-2"): self.assertIn(w, p)

    def test_start_after_refuses_an_unpublished_parent(self):
        self.start("true"); r = self.puck("start", self.repo, "T-2", "--after", "T-1", "--harness", "cmd", stdin="x"); self.assertNotEqual(r.returncode, 0); self.assertIn("has not published yet", r.stderr)


class GitLab(Checks):
    """The same flows against GitLab, with a fake `glab` that mimics the CLI and API shapes (MR create output, merge_requests JSON with head_pipeline, failed jobs, job traces)."""
    MR = "https://gitlab.example.com/grp/sub/proj/-/merge_requests/7"

    def gl(self, fix_script="true", rounds="2", pre=()):
        bin_ = self.t + "/bin"; os.makedirs(bin_, exist_ok=True); st = self.t + "/glstate"; os.makedirs(st); [open(f"{st}/{p}", "w").close() for p in pre]
        open(bin_ + "/glab", "w").write(r"""#!/bin/sh
head=$(git rev-parse HEAD); P="projects/grp%2Fsub%2Fproj"
echo "$@" >> @ST@/calls.log
case "$1 $2" in
 "mr create") cat > @ST@/body.txt; echo "Creating draft merge request" >&2; echo "@MR@";;
 "mr update") cat > @ST@/body-updated.txt;;
 "api $P/merge_requests/7")
   state=opened; [ -f @ST@/closed ] && state=closed; status=failed; [ -f @ST@/fixed ] && status=success; psha=$head
   if [ -f @ST@/stale ]; then rm @ST@/stale; psha=0000000; status=failed; fi
   printf '{"state":"%s","sha":"%s","head_pipeline":{"id":99,"sha":"%s","status":"%s"}}\n' "$state" "$head" "$psha" "$status";;
 "api $P/pipelines/99/jobs"*) echo '[{"id":5,"name":"test","status":"failed"}]';;
 "api $P/jobs/5/trace") printf '\033[31mKustomization kube-ops/external-secrets-store not found\033[0m\n';;
esac
""".replace("@ST@", st).replace("@MR@", self.MR)); os.chmod(bin_ + "/glab", 0o755)
        script = ('if [ -n "$PUCK_RESUME" ]; then ' + fix_script.replace("ST", st) + '; else echo \'{"a":1}\' > a.json; printf "T-1: set a\\n\\nWhy it is needed." > "$PUCK_HOME/jobs/T-1/PR.md"; puck submit && puck publish; fi')
        env = {"PUCK_CMD": script, "PATH": f"{bin_}:{os.environ['PATH']}", "PUCK_CI_POLL": "1", "PUCK_CI_GRACE": "2", "PUCK_CI_ROUNDS": rounds, "PUCK_FORGE": "gitlab"}
        r = self.puck("start", self.repo, "T-1", "--slug", "x", "--harness", "cmd", "--foreground", stdin="x", env=env); self.assertEqual(r.returncode, 0, r.stderr)
        return json.load(open(self.t + "/home/jobs/T-1/job.json")), open(self.t + "/home/jobs/T-1/events.log").read(), open(st + "/calls.log").read()

    def test_a_draft_mr_is_opened_with_the_description_on_stdin(self):
        j, ev, calls = self.gl(pre=("fixed",))
        self.assertEqual((j["forge"], j["status"], j["pr_url"]), ("gitlab", "ci-passed", self.MR))
        self.assertIn("mr create --draft --source-branch T-1/x --target-branch main --title T-1: set a --description-file - --yes", calls)
        self.assertEqual(open(self.t + "/glstate/body.txt").read(), "Why it is needed.")

    def test_failing_ci_goes_back_to_the_worker_with_the_job_log_and_the_description_is_updated(self):
        j, ev, calls = self.gl('cp "$PUCK_PROMPT" ST/handoff.txt; touch ST/fixed; echo \'{"a":3}\' > a.json; printf "T-1: fixed CI\\n\\nWhat changed." > "$PUCK_HOME/jobs/T-1/PR.md"; puck submit && puck publish')
        self.assertEqual(j["status"], "ci-passed"); self.assertIn("CI failed (pipeline); fix round 1/2", ev)
        h = open(self.t + "/glstate/handoff.txt").read(); self.assertIn("--- job test ---", h); self.assertIn("external-secrets-store not found", h); self.assertNotIn("\x1b[", h)      # ANSI colours stripped
        self.assertIn("mr update 7 --title T-1: fixed CI --description-file -", calls); self.assertEqual(open(self.t + "/glstate/body-updated.txt").read(), "What changed.")

    def test_a_closed_mr_is_not_watched(self):
        j, ev, _ = self.gl(rounds="0", pre=("closed",)); self.assertEqual(j["status"], "pr-closed"); self.assertIn("the PR is closed", ev)

    def test_a_pipeline_for_an_older_commit_is_not_a_result(self):
        j, ev, _ = self.gl(pre=("stale", "fixed")); self.assertEqual(j["status"], "ci-passed", ev); self.assertNotIn("CI failed", ev)

    def test_forge_is_detected_from_the_remote_host(self):
        f = lambda url, env=None: self.puck("forge", url, env=env)
        for url, want in (("https://github.com/o/r.git", "github"), ("git@github.com:o/r.git", "github"), ("https://github.corp.example/o/r.git", "github"), ("https://gitlab.com/g/s/p.git", "gitlab"),
                          ("git@gitlab.example.com:g/p.git", "gitlab"), ("https://user:tok@gitlab.corp.example/g/p", "gitlab"), ("/tmp/some/local/mirror.git", "github")):
            r = f(url); self.assertEqual((r.returncode, r.stdout.strip()), (0, want), url)
        r = f("https://git.corp.example/g/p.git"); self.assertEqual(r.returncode, 1); self.assertIn("cannot tell whether git.corp.example is GitHub or GitLab", r.stderr)
        os.makedirs(self.t + "/home"); json.dump({"git.corp.example": "gitlab"}, open(self.t + "/home/forges.json", "w"))
        self.assertEqual(f("https://git.corp.example/g/p.git").stdout.strip(), "gitlab"); self.assertEqual(f("https://github.com/o/r", {"PUCK_FORGE": "gitlab"}).stdout.strip(), "gitlab")

    def test_a_repo_remote_decides_the_forge_at_start(self):
        subprocess.run(["git", "config", "remote.origin.url", "https://gitlab.example.com/g/p.git"], cwd=self.repo, check=True); subprocess.run(["git", "config", f"url.{self.t}/remote.git.insteadOf", "https://gitlab.example.com/g/p.git"], cwd=self.repo, check=True)
        r = self.puck("start", self.repo, "T-1", "--slug", "x", "--harness", "cmd", "--no-pr", "--foreground", stdin="x", env={"PUCK_CMD": "true"}); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.load(open(self.t + "/home/jobs/T-1/job.json"))["forge"], "gitlab")

    def test_the_worker_cannot_write_to_gitlab_either(self):
        self.start("true"); hook = lambda c: self.puck("hook", "pre", stdin=json.dumps({"tool_name": "Bash", "tool_input": {"command": c}}), env={"PUCK_JOB": "T-1"}).returncode
        for c in ("glab mr create --draft", "glab -R g/p mr merge 3", "glab mr update 3 --title x", "glab api -X POST projects/1/merge_requests", "glab mr note 3 -m hi"): self.assertEqual(hook(c), 2, c)
        for c in ("glab mr view 3", "glab api projects/1/merge_requests/3", "glab ci status", "glab auth status"): self.assertEqual(hook(c), 0, c)

    def test_the_same_ticket_key_in_another_repo_gets_a_useful_message(self):
        self.start("true"); other = self.t + "/other"; subprocess.run(["git", "clone", "-q", self.t + "/remote.git", other], check=True)
        r = self.puck("start", other, "T-1", "--harness", "cmd", "--no-pr", stdin="x"); self.assertNotEqual(r.returncode, 0); self.assertIn("for a DIFFERENT repo", r.stderr); self.assertIn("PUCK_HOME", r.stderr)
        self.assertEqual(self.puck("start", other, "T-2", "--harness", "cmd", "--no-pr", stdin="x", env={"PUCK_CMD": "true"}).returncode, 0)       # another key, or another PUCK_HOME, is fine
        r = self.puck("start", self.repo, "T-1", "--harness", "cmd", "--no-pr", stdin="x"); self.assertIn("job T-1 exists", r.stderr)          # the same repo: the old message

    def test_a_missing_forge_cli_stops_start_early_and_doctor_names_it(self):
        bin_ = self.t + "/bin"; os.makedirs(bin_); os.symlink(subprocess.check_output(["which", "uv"], text=True).strip(), bin_ + "/uv"); env = {"PATH": f"{bin_}:/usr/bin:/bin", "PUCK_FORGE": "gitlab"}      # no glab on this PATH
        r = self.puck("start", self.repo, "T-1", "--harness", "cmd", stdin="x", env=env); self.assertNotEqual(r.returncode, 0); self.assertIn("needs the `glab` CLI", r.stderr); self.assertFalse(os.path.exists(self.t + "/home/jobs/T-1"))
        subprocess.run(["git", "config", "remote.origin.url", "https://gitlab.example.com/g/p.git"], cwd=self.repo, check=True)
        d = self.puck("doctor", self.repo, env={"PATH": env["PATH"]}); self.assertEqual(d.returncode, 1); self.assertRegex(d.stdout, r"MISSING glab\s")


if __name__ == "__main__":
    unittest.main()
