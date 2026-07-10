# Automation

Scripts and GitHub Actions for NexusOS repo maintenance — CAF tag tracking,
branch bootstrapping, and default branch management.

Repo list lives in **`manifest.xml`** (path + fork name per project) — both
scripts below read from it, so it's the single source of truth. No separate
config file needed.

## 1. CAF Tag Sync — `caf-sync.yml`

Keeps an existing branch up to date as CAF ships new tags.

**What it does:**
- Diffs project revisions between an old CAF tag and a new CAF tag (from CAF's
  own manifest, `manifest_repo_url` in the script — not your `manifest.xml`).
- For each repo in `manifest.xml`:
  - Revision unchanged → skip, log `up_to_date`. No clone happens.
  - Revision changed → clone your fork's target branch, fetch the CAF
    revision, `git merge`, push.
  - Merge conflict → abort merge, log `conflict`, move to next repo. Nothing
    partial gets pushed.

**Run it:** Actions → CAF Tag Sync → Run workflow
- `old_tag` — CAF tag you last synced from
- `new_tag` — CAF tag to sync to
- `branch` — branch on your forks to merge into (e.g. `17`)

**Requires:** the target branch must already exist on every fork (use Branch
Init below first if it doesn't).

## 2. CAF Branch Init — `caf-branch-init.yml`

Bootstraps a brand new branch on your forks directly from a CAF tag. No
merge, no existing history required — just pushes the CAF commit (with full
history) as a new branch.

**What it does:**
- For each repo in `manifest.xml`, resolves the CAF revision at the given
  tag.
- Fetches that commit (full history, not shallow — needed so future
  `caf-sync` merges have a common ancestor to diff against).
- Pushes it to `https://github.com/<github-org>/<fork-name>.git` as
  `refs/heads/<branch>`.
- If the branch already exists on a fork, skips it (`branch_exists_skip`)
  unless `force` is checked, in which case it force-pushes.

**Run it:** Actions → CAF Branch Init → Run workflow
- `tag` — CAF tag to bootstrap from
- `branch` — branch name to create on your forks (e.g. `17`)
- `force` — overwrite if branch already exists (default off)

## 3. Set Default Branch — `set-default-branch.yml`

Sets the default branch on every fork listed in `manifest.xml` via the
GitHub API. Useful after Branch Init creates a new branch and you want it to
become the repo's default (e.g. `17`).

**What it does:**
- For each repo in `manifest.xml`, checks the target branch actually exists
  on that fork.
  - Doesn't exist → skip, log `branch_missing_skip`.
  - Exists → `PATCH` the repo's `default_branch` via GitHub API.

**Run it:** Actions → Set Default Branch → Run workflow
- `branch` — branch to set as default (e.g. `17`)

**Requires:** PAT needs **Administration: Read and write** permission on
every target repo — Contents write (used for pushes) is not enough for
changing the default branch. Uses the same `CAF_PUSH_TOKEN` secret; add the
Administration scope to it if it's missing.

## 4. CAF Tag Watch — `caf-tag-watch.yml`

Watches CAF's manifest repo for new tags matching a prefix (default
`LA.QSSI.17.0.r1`) and opens a GitHub issue when one shows up.

**What it does:**
- Runs on a schedule (every 6 hours) or manually.
- Lists tags on CAF's manifest repo, filters by prefix, finds the latest by
  build number.
- Compares against the last known tag in `caf_tag_state.json`.
  - Same → nothing happens.
  - Newer → opens a GitHub issue listing the new tag(s) and the
    old_tag/new_tag values to plug into Tag Sync, then updates the state
    file and commits it back.

**Setup:** create `caf_tag_state.json` in repo root with your current known
tag so it doesn't immediately fire on first run:
```json
{
  "last_tag": "LA.QSSI.17.0.r1-07200-qssi.0"
}
