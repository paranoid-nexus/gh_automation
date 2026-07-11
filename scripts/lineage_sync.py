#!/usr/bin/env python3
"""
Lineage sync: for every project in lineage_manifest.xml with remote="octavi",
fetches the current LineageOS upstream branch (default lineage-24.0) and
merges it into your fork's target branch (default 17), then pushes.
Unlike CAF sync there's no tag to diff — LOS branches move continuously —
so this checks whether upstream's tip is already merged into your branch
(git merge-base --is-ancestor) and skips if so. Otherwise merges and pushes.
Conflict -> abort merge, log, continue to next repo.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

def run(cmd, cwd=None, check=True):
    print(f"+ {' '.join(cmd)}", flush=True)
    return subprocess.run(cmd, cwd=cwd, check=check, capture_output=True, text=True)

def sync_repo(fork_name, los_org, los_branch, github_org, target_branch, workdir, push_token):
    los_url = f"https://github.com/{los_org}/{fork_name}.git"
    fork_url = f"https://github.com/{github_org}/{fork_name}.git"

    push_url = fork_url
    if push_token and fork_url.startswith("https://github.com/"):
        push_url = fork_url.replace(
            "https://github.com/", f"https://x-access-token:{push_token}@github.com/"
        )

    local_path = os.path.join(workdir, "repos", fork_name)
    if os.path.exists(local_path):
        shutil.rmtree(local_path)
    os.makedirs(os.path.dirname(local_path), exist_ok=True)

    try:
        run(["git", "clone", "-b", target_branch, push_url, local_path])
        run(["git", "remote", "add", "los", los_url], cwd=local_path)
        run(["git", "fetch", "los", los_branch], cwd=local_path)
        run(["git", "config", "user.email", "ci@octavios.local"], cwd=local_path)
        run(["git", "config", "user.name", "OctaviOS Lineage Sync"], cwd=local_path)

        # skip if upstream tip is already an ancestor of our branch (nothing new)
        check = run(["git", "merge-base", "--is-ancestor", "FETCH_HEAD", "HEAD"], cwd=local_path, check=False)
        if check.returncode == 0:
            return {"status": "up_to_date"}

        merge = run(["git", "merge", "--no-edit", "FETCH_HEAD"], cwd=local_path, check=False)
        if merge.returncode != 0:
            run(["git", "merge", "--abort"], cwd=local_path, check=False)
            return {"status": "conflict", "detail": merge.stdout + merge.stderr}

        run(["git", "push", "origin", f"HEAD:{target_branch}"], cwd=local_path)
        return {"status": "merged"}

    except subprocess.CalledProcessError as e:
        return {"status": "error", "detail": (e.stdout or "") + (e.stderr or "")}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--los-branch", default="lineage-24.0")
    ap.add_argument("--target-branch", default="17")
    ap.add_argument("--manifest", default="lineage_manifest.xml")
    ap.add_argument("--los-org", default="LineageOS")
    ap.add_argument("--github-org", default="OctaviOS-Plus")
    ap.add_argument("--only-remote", default="octavi")
    ap.add_argument("--workdir", default="_lineage_sync")
    ap.add_argument("--push-token", default=os.environ.get("CAF_PUSH_TOKEN", ""))
    args = ap.parse_args()

    os.makedirs(args.workdir, exist_ok=True)

    tree = ET.parse(args.manifest)
    root = tree.getroot()

    results = []
    for p in root.findall("project"):
        if p.get("remote") != args.only_remote:
            continue

        path = p.get("path")
        fork_name = p.get("name")

        res = sync_repo(fork_name, args.los_org, args.los_branch, args.github_org, args.target_branch, args.workdir, args.push_token)
        res["repo"] = path
        results.append(res)

    print("\n=== LINEAGE SYNC SUMMARY ===")
    for r in results:
        print(json.dumps(r))

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a") as f:
            f.write(f"## Lineage Sync: {args.los_branch} -> {args.target_branch}\n\n")
            f.write("| Repo | Status | Detail |\n|---|---|---|\n")
            for r in results:
                detail = r.get("detail", "")[:200]
                f.write(f"| {r['repo']} | {r['status']} | {detail} |\n")

    if any(r["status"] in ("conflict", "error") for r in results):
        sys.exit(1)

if __name__ == "__main__":
    main()
