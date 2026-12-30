# Automated Releases with release-please Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Tag and release `v0.1.0` and `v0.2.0`, remove the stale `categories-chart` branch, and hand every later release to release-please.

**Architecture:** `0.1.0` and `0.2.0` are released by hand from their `CHANGELOG.md` sections. A release-please workflow on `main` then runs in manifest mode from `0.2.0`, keeps one release pull request open, and on merge bumps the version strings, writes the changelog, tags `v<version>` and publishes the release.

**Tech Stack:** GitHub Actions, `googleapis/release-please-action@v5` (release-please 17), `gh` CLI, pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-12-30-release-please-design.md`

## Global Constraints

- Repository `GRP99/Despesas`. `main` accepts only squash-merged pull requests that pass `Lint`, `Tests (ubuntu-latest|windows-latest, Python 3.12|3.13)` and CodeQL.
- Tags are `v<version>`. `v*` tags are never moved or deleted.
- Release notes for `v0.1.0` and `v0.2.0` are their `CHANGELOG.md` section bodies, unchanged.
- Run tests: `.venv/bin/python -m pytest -q`. Lint: `.venv/bin/ruff check despesas tests`.
- Commit steps: show the diff and the message, ask the user to confirm, then commit. Subject only (no ticket), imperative, under 50 characters, no trailing period, trailer `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`. Stage by explicit path: `git add -- <paths> && git commit -m "<subject>" -- <paths>`.
- Branch commits use plain imperative subjects. Pull request titles use Conventional Commits.
- Pull request bodies use `.github/pull_request_template.md` with every heading and checklist item kept.
- Scripts go in `/tmp` and are deleted after use. Never print the `gh` token.

## Review Focus

1. A release PR misses a version string, so its smoke test fails. Pinned by the `--release-as` dry run in Task 4 Step 8.
2. release-please searches for `despesas-v0.2.0`, finds nothing and errors with `Expected 1 releases, only found 0`. Pinned by the plain dry run in Task 4 Step 8 and the first workflow run in Task 4 Step 11.
3. A generated entry lands above a stale `## [Unreleased]` or inside the file header. Pinned by the insertion-point check in Task 3 Step 4 and Task 4 Step 5.
4. `GITHUB_TOKEN` is refused when creating the release PR ("GitHub Actions is not permitted to create or approve pull requests"). Pinned by the settings check in Task 4 Step 7.
5. The tag ruleset blocks release-please from creating `v0.3.0`. Pinned by the ruleset rule check in Task 4 Step 7 (creation is not restricted).

---

### Task 1: Release v0.1.0

**Files:** none in the repository. Helper `/tmp/changelog-section.py`.

**Interfaces:**
- Produces: `/tmp/changelog-section.py <changelog path> <version>`: prints the body of `## [<version>]` (lines after the heading up to the next `## ` heading or the first link reference `[x]: url`), with leading and trailing blank lines stripped. Task 3 reuses it.

- [ ] **Step 1: Write `/tmp/changelog-section.py` and extract the notes**

Run: `python3 /tmp/changelog-section.py CHANGELOG.md 0.1.0 > /tmp/notes-0.1.0.md && cat /tmp/notes-0.1.0.md`
Expected: starts with `### Added`, then the 8 bullets from `Movements: add, edit, delete...` to `Launcher python -m despesas...`.

- [ ] **Step 2: Create the release**

Run: `gh release create v0.1.0 --repo GRP99/Despesas --target "$(git rev-parse 97c69fe)" --title v0.1.0 --notes-file /tmp/notes-0.1.0.md`
Expected: prints `https://github.com/GRP99/Despesas/releases/tag/v0.1.0`.

- [ ] **Step 3: Verify**

Run: `git ls-remote --tags origin v0.1.0` and `curl -s -o /dev/null -w '%{http_code}\n' https://github.com/GRP99/Despesas/releases/tag/v0.1.0`
Expected: the tag SHA equals `git rev-parse 97c69fe`, and `200`.

### Task 2: Sync main and delete categories-chart

**Files:** none. The untracked spec and plan files stay in the working tree.

- [ ] **Step 1: Prove the branch holds nothing unmerged**

Run: `git diff --quiet origin/main categories-chart && echo same-tree; git log --oneline origin/categories-chart..categories-chart | wc -l`
Expected: `same-tree` and `0`.

- [ ] **Step 2: Switch and fast-forward**

Run: `git switch main && git pull --ff-only && git rev-parse --short HEAD`
Expected: `e548714`.

- [ ] **Step 3: Delete the branch locally and on GitHub**

Run: `git branch -D categories-chart && git push origin --delete categories-chart`

- [ ] **Step 4: Verify**

Run: `git branch -a`
Expected: only `main`, `remotes/origin/HEAD -> origin/main` and `remotes/origin/main`.

### Task 3: Release 0.2.0

**Files:**
- Modify: `tests/test_smoke.py:7`, `despesas/__init__.py:1`, `pyproject.toml:7`, `CHANGELOG.md`

**Interfaces:**
- Consumes: `/tmp/changelog-section.py` (Task 1).
- Produces: release `v0.2.0` on the squash commit of this PR. Task 4 bootstraps release-please from it.

- [ ] **Step 1: Branch**

Run: `git switch -c chore/release-0.2.0`

- [ ] **Step 2: Write the failing test**

In `tests/test_smoke.py` change the assertion to `assert despesas.__version__ == "0.2.0"`.
Run: `.venv/bin/python -m pytest tests/test_smoke.py -q`
Expected: FAIL, `AssertionError` comparing `'0.1.0'` with `'0.2.0'`.

- [ ] **Step 3: Bump the version**

Set `__version__ = "0.2.0"` in `despesas/__init__.py` and `version = "0.2.0"` in `pyproject.toml`.
Run: `.venv/bin/python -m pytest tests/test_smoke.py -q`
Expected: PASS.

- [ ] **Step 4: Move the changelog section**

In `CHANGELOG.md`: `## [Unreleased]` becomes `## [0.2.0] - 2026-12-30`. No new `[Unreleased]` heading. The link `[Unreleased]: https://github.com/GRP99/Despesas/compare/v0.1.0...HEAD` becomes `[0.2.0]: https://github.com/GRP99/Despesas/releases/tag/v0.2.0`.
Check: `grep -c Unreleased CHANGELOG.md` prints `0`, and `python3 -c "import re;s=open('CHANGELOG.md').read();m=re.search(r'\n###? v?[0-9[]',s,re.S);print(repr(s[m.start():m.start()+12]))"` prints `'\n## [0.2.0]'` (release-please's insertion point).

- [ ] **Step 5: Run all checks**

Run: `.venv/bin/python -m pytest -q && .venv/bin/ruff check despesas tests`
Expected: all pass, `All checks passed!`.

- [ ] **Step 6: Commit (after the user confirms)**

Paths: `CHANGELOG.md despesas/__init__.py pyproject.toml tests/test_smoke.py`. Subject: `Release 0.2.0`.

- [ ] **Step 7: Push and open the pull request**

Run: `git push -u origin chore/release-0.2.0 && gh pr create --base main --title "chore: Release 0.2.0" --body-file /tmp/pr-0.2.0.md`
Body: the template. Summary: moves `Unreleased` to `0.2.0` and bumps the version ahead of release-please. How it was tested: the Step 2 to 5 commands and results.

- [ ] **Step 8: Wait for checks and merge**

Run: `gh pr checks <N> --watch --required` then `gh pr merge <N> --squash --delete-branch`
Expected: every required check `pass`, then the merge succeeds and the local branch is gone.

- [ ] **Step 9: Release v0.2.0**

Run: `git switch main && git pull --ff-only && git log -1 --format='%H %s'`
Expected: subject `chore: Release 0.2.0 (#<N>)`.
Run: `python3 /tmp/changelog-section.py CHANGELOG.md 0.2.0 > /tmp/notes-0.2.0.md && gh release create v0.2.0 --repo GRP99/Despesas --target "$(git rev-parse HEAD)" --title v0.2.0 --notes-file /tmp/notes-0.2.0.md`
Verify: `gh release list --repo GRP99/Despesas` shows `v0.2.0` as `Latest` and `v0.1.0`. The tag SHA from `git ls-remote --tags origin v0.2.0` equals `HEAD`.

### Task 4: Hand releases to release-please

**Files:**
- Create: `.github/workflows/release-please.yml`, `release-please-config.json`, `.release-please-manifest.json`
- Modify: `tests/test_smoke.py:7`, `CHANGELOG.md` (header lines 3-5), `.github/CONTRIBUTING.md`, `.github/pull_request_template.md:15`, `.github/copilot-instructions.md` (section `Commits`), `.github/dependabot.yml`
- Add: `docs/superpowers/specs/2026-12-30-release-please-design.md`, `docs/superpowers/plans/2026-12-30-release-please.md`

**Interfaces:**
- Consumes: release `v0.2.0` (Task 3).

- [ ] **Step 1: Branch**

Run: `git switch -c ci/release-please`

- [ ] **Step 2: Workflow**

`.github/workflows/release-please.yml`: name `Release Please`, trigger `push` on `branches: [main]`, top-level `permissions` `contents: write`, `pull-requests: write`, `issues: write`, one job `release-please` on `ubuntu-latest` with the single step `uses: googleapis/release-please-action@v5` and no inputs (manifest mode with the default file names, default `GITHUB_TOKEN`).

- [ ] **Step 3: Config and manifest**

```json
{
  "$schema": "https://raw.githubusercontent.com/googleapis/release-please/main/schemas/config.json",
  "release-type": "python",
  "include-component-in-tag": false,
  "packages": {
    ".": {
      "extra-files": ["tests/test_smoke.py"]
    }
  }
}
```

`.release-please-manifest.json`: `{ ".": "0.2.0" }`.

- [ ] **Step 4: Version marker**

`tests/test_smoke.py:7` becomes `    assert despesas.__version__ == "0.2.0"  # x-release-please-version`.

- [ ] **Step 5: Changelog header**

Replace lines 3-5 with: the project uses Semantic Versioning, entries after `0.2.0` are written by release-please from the Conventional Commit titles of merged pull requests, and earlier entries follow Keep a Changelog. No line of the header may start with `#`.
Check: the Task 3 Step 4 regex still prints `'\n## [0.2.0]'`.

- [ ] **Step 6: Contributor docs and Dependabot**

- `.github/CONTRIBUTING.md`: step 4 drops `CHANGELOG.md` (keep "update `README.md` if usage changes" and say release-please writes the changelog). Section `Commits and pull requests` adds: titles follow Conventional Commits (`feat:`, `fix:`, `docs:`, `chore:`, `ci:`, `test:`, `refactor:`, `!` for breaking), the squash commit and the changelog line come from the title. New section `Releases`: release-please keeps a release PR open, its checks start after **Approve workflows to run**, merging it bumps the version, updates `CHANGELOG.md`, tags `v<version>` and publishes the release.
- `.github/pull_request_template.md:15`: the checkbox reads "The title follows Conventional Commits, and `README.md` is updated if usage changed."
- `.github/copilot-instructions.md`, section `Commits`: replace the `CHANGELOG.md`/`Unreleased` sentence with: pull request titles follow Conventional Commits, release-please writes `CHANGELOG.md` from them, never edit it by hand.
- `.github/dependabot.yml`: `commit-message: {prefix: deps}` for `pip`, `commit-message: {prefix: ci}` for `github-actions`.

- [ ] **Step 7: Local checks and the repository setting**

Run: `.venv/bin/python -m pytest -q && .venv/bin/ruff check despesas tests`. Expected: pass.
Run `/tmp/check-release-please.sh`: both JSON files parse; `release-please-config.json` validates against the `$schema` URL (temporary venv with `jsonschema`); both YAML files parse (`npx -y js-yaml <file>`). Expected: no errors.
Run: `gh api -X PUT repos/GRP99/Despesas/actions/permissions/workflow -f default_workflow_permissions=read -F can_approve_pull_request_reviews=true`, then `gh api repos/GRP99/Despesas/actions/permissions/workflow`. Expected: `{"default_workflow_permissions":"read","can_approve_pull_request_reviews":true}`.
Run: `gh api repos/GRP99/Despesas/rulesets/30898169 --jq '[.rules[].type]'`. Expected: `["deletion","update"]`.

- [ ] **Step 8: Commit (after the user confirms), push, dry-run**

Commits, by path:
1. `Add release-please workflow and config`: workflow, config, manifest, `tests/test_smoke.py`, `CHANGELOG.md`.
2. `Require Conventional Commit PR titles`: `CONTRIBUTING.md`, `pull_request_template.md`, `copilot-instructions.md`.
3. `Prefix Dependabot commit messages`: `dependabot.yml`.
4. `Add release-please design and plan`: the spec and this plan.

Run: `git push -u origin ci/release-please`.
Dry run 1: `npx -y release-please@17 release-pr --dry-run --repo-url=GRP99/Despesas --target-branch=ci/release-please --token="$(gh auth token)"`. Expected: finds release `v0.2.0`, no `Expected 1 releases` error, no pull request proposed (the branch commits are not Conventional Commits).
Dry run 2: `--release-as` is ignored in manifest mode, so push a temporary branch `tmp/release-please-probe` with one empty `fix: Probe release-please dry run` commit on top, dry-run against it, then cancel its CI run and delete it. Expected: proposes `release 0.2.1` with compare link `v0.2.0...v0.2.1`, and the updates include `CHANGELOG.md`, `pyproject.toml`, `despesas/__init__.py` and `tests/test_smoke.py` (`Generic`). Also apply release-please's updaters locally (`npm install release-please@17` in `/tmp`) to the four files: each version string becomes `0.2.1`, and the new entry lands between the header and `## [0.2.0]`.

- [ ] **Step 9: Open the pull request**

Run: `gh pr create --base main --title "ci: Automate releases with release-please" --body-file /tmp/pr-release-please.md`. Body: the template, with the Step 7 and Step 8 commands and results under `How it was tested`.

- [ ] **Step 10: Wait for checks and merge**

Run: `gh pr checks <N> --watch --required` then `gh pr merge <N> --squash --delete-branch`.

- [ ] **Step 11: Verify the first run**

Run: `git switch main && git pull --ff-only`, then `gh run list --repo GRP99/Despesas --workflow release-please.yml --branch main --limit 1` and `gh pr list --repo GRP99/Despesas --state open`.
Expected: the run concludes `success`, its log has no `Expected 1 releases` line, and no release PR is open (the only commit since `v0.2.0` is a hidden `ci:` commit).
