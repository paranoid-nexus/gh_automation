# Automation

Scripts and GitHub Actions for OctaviOS repo maintenance — CAF tag tracking,
Upstream branch bootstrapping, and default branch management.

Manifest source: **`https://github.com/OctaviOS-Plus/android_manifest.git`**,
two files, both just `<project path="..." name="..." remote="..." />` lists:
- **`octavi.xml`** — CAF-tracked repos (build/soong, frameworks/base, etc)
- **`lineage.xml`** — LineageOS-tracked repos (only `remote="octavi"`
  entries get touched by automation; `los`/`octavi-gitlab` entries are skipped)

All four scripts (`caf_branch_init.py`, `caf_sync.py`, `lineage_branch_init.py`,
`lineage_sync.py`) fetch these files from `android_manifest.git` by default —
there are no local `caf_manifest.xml`/`lineage_manifest.xml` files in this repo
anymore. Override with:
- `--manifest-repo` — defaults to `https://github.com/OctaviOS-Plus/android_manifest.git`
- `--manifest-file` — defaults to `octavi.xml` (CAF scripts) or `lineage.xml` (lineage scripts)
- `--manifest <path>` — bypass the fetch entirely and use a local file instead

## 1. CAF Tag Sync — `caf-sync.yml`

Keeps an existing branch up to date as CAF ships new tags.

- Diffs project revisions between an old CAF tag and a new CAF tag.
- Unchanged → skip (`up_to_date`), no clone.
- Changed → clone fork's target branch, fetch CAF revision, merge, push.
- Conflict → abort merge, log it, move on. Nothing partial gets pushed.

**Run:** old_tag, new_tag, branch. Target branch must already exist on every
fork (run Branch Init first if not).

## 2. CAF Branch Init — `caf-branch-init.yml`

Bootstraps a new branch on your forks directly from a CAF tag. No merge — 
resolves each repo's revision at that tag, fetches full history, pushes as
a new branch.

**Run:** tag, branch, force (overwrite if branch exists).

## 3. Lineage Branch Init — `lineage-branch-init.yml`

Bootstraps a new branch on your forks directly from LineageOS upstream, for
`lineage.xml` repos with `remote="octavi"`. Pulls
`github.com/LineageOS/<name>` at a given branch (default `lineage-24.0`,
full history), pushes as a new branch on your fork. No merge, same pattern
as CAF Branch Init.

**Run it:** Actions → Lineage Branch Init → Run workflow
- `los_branch` — LineageOS branch to pull from (e.g. `lineage-24.0`)
- `target_branch` — branch name to create on your forks (e.g. `17`)
- `force` — overwrite if branch already exists (default off)

## 4. Lineage Sync — `lineage-sync.yml`

Keeps your target branch up to date with LineageOS's rolling
`lineage-24.0` branch, for `lineage.xml` repos with
`remote="octavi"`. No tag to diff (LOS branches move continuously) — checks
if upstream's tip is already merged (`git merge-base --is-ancestor`), skips
if so, otherwise merges and pushes. Conflict → abort merge, log, continue.

**Run it:** Actions → Lineage Sync → Run workflow
- `los_branch` — LineageOS branch to sync from (e.g. `lineage-24.0`)
- `target_branch` — branch on your forks to merge into (e.g. `17`)

## 5. Set Default Branch — `set-default-branch.yml`

Sets the default branch on every fork across **both** manifests via the
GitHub API. Skips repos where the target branch doesn't exist yet.

**Run:** branch.

**Requires:** PAT needs **Administration: Read and write**, not just
Contents — add this scope to `CAF_PUSH_TOKEN` if missing.

## 6. CAF Tag Watch — `caf-tag-watch.yml`

Runs every 6 hours, checks CAF for new `LA.QSSI.17.0.r1` tags, opens a
GitHub issue (+ Telegram ping if `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID`
secrets are set) when one shows up.

## Setup

1. Nothing to add for the manifests — `octavi.xml`/`lineage.xml` are pulled
   live from `OctaviOS-Plus/android_manifest.git` on every run. Only need a
   local override if you're testing against an unpushed manifest change
   (`--manifest path/to/file.xml`).
2. `CAF_PUSH_TOKEN` secret — write access to every fork repo, plus
   Administration scope for Set Default Branch.
3. For Tag Watch: `caf_tag_state.json` with your current known tag, e.g.
   `{"last_tag": "LA.QSSI.17.0.r1-07200-qssi.0"}`.

## Typical flow

1. New branch → **Branch Init** (CAF) and/or **Lineage Branch Init**.
2. **Set Default Branch** once it exists everywhere.
3. Leave **Tag Watch** running — it'll tell you when to sync.
4. New CAF tag → **Tag Sync** with old_tag/new_tag/branch.
5. Conflicts get logged, not auto-resolved — check job summary, fix locally.
