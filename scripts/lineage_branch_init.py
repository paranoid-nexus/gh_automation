#!/usr/bin/env python3
"""
Bootstrap fork branches from LineageOS upstream.
For every project in lineage_manifest.xml with remote="octavi", fetches the
LineageOS branch (default lineage-24.0) from github.com/LineageOS/<name>
and pushes it as a new branch (default 17) on your fork. Full history, no
merge — same pattern as caf_branch_init.py but sourced directly from LOS's
GitHub instead of resolving through a CAF manifest.
Repos with remote != "octavi" (los, octavi-gitlab, etc) are skipped — those
already track upstream directly or live elsewhere.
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

def branch_exists(url, branch):
    r = run(["git", "ls-remote", "--heads", url, branch], check=False)
    return bool(r.stdout.strip())

def push_branch(los_url, los_branch, fork_url, target_branch, workdir, push_token, force):
    push_url = fork_url
    if push_token and fork_url.startswith("https://github.com/"):
        push_url = fork_url.replace(
            "https://github.com/", f"https://x-access-token:{push_token}@github.com/"
        )

    tmp = os.path.join(workdir, "tmp_repo")
    if os.path.exists(tmp):
        shutil.rmtree(tmp)
    os.makedirs(tmp, exist_ok=True)

    run(["git", "init", tmp])
    run(["git", "remote", "add", "los", los_url], cwd=tmp)
    run(["git", "fetch", "los", los_branch], cwd=tmp)

    push_cmd = ["git", "push"]
    if force:
        push_cmd.append("--force")
    push_cmd += [push_url, f"FETCH_HEAD:refs/heads/{target_branch}"]
    run(push_cmd, cwd=tmp)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--los-branch", default="lineage-24.0", help="LineageOS upstream branch to pull from")
    ap.add_argument("--target-branch", default="17", help="Branch to create on your fork")
    ap.add_argument("--manifest", default="lineage_manifest.xml")
    ap.add_argument("--los-org", default="LineageOS")
    ap.add_argument("--github-org", default="OctaviOS-Plus")
    ap.add_argument("--only-remote", default="octavi", help="Only process projects with this remote attr")
    ap.add_argument("--workdir", default="_lineage_bootstrap")
    ap.add_argument("--push-token", default=os.environ.get("CAF_PUSH_TOKEN", ""))
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    os.makedirs(args.workdir, exist_ok=True)

    tree = ET.parse(args.manifest)
    root = tree.getroot()

    results = []
    for p in root.findall("project"):
        remote = p.get("remote")
        if remote != args.only_remote:
            continue

        path = p.get("path")
        fork_name = p.get("name")
        los_url = f"https://github.com/{args.los_org}/{fork_name}.git"
        fork_url = f"https://github.com/{args.github_org}/{fork_name}.git"

        if not branch_exists(los_url, args.los_branch):
            results.append({"repo": path, "status": "los_branch_missing"})
            continue

        exists = branch_exists(fork_url, args.target_branch)
        if exists and not args.force:
            results.append({"repo": path, "status": "branch_exists_skip"})
            continue

        try:
            push_branch(los_url, args.los_branch, fork_url, args.target_branch, args.workdir, args.push_token, args.force)
            results.append({"repo": path, "status": "pushed", "los_branch": args.los_branch, "target_branch": args.target_branch})
        except subprocess.CalledProcessError as e:
            results.append({"repo": path, "status": "error", "detail": (e.stdout or "") + (e.stderr or "")})

    print("\n=== LINEAGE BRANCH BOOTSTRAP SUMMARY ===")
    for r in results:
        print(json.dumps(r))

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a") as f:
            f.write(f"## Lineage Branch Bootstrap: {args.los_branch} -> {args.target_branch}\n\n")
            f.write("| Repo | Status | Detail |\n|---|---|---|\n")
            for r in results:
                detail = r.get("detail", "")[:200]
                f.write(f"| {r['repo']} | {r['status']} | {detail} |\n")

    if any(r["status"] == "error" for r in results):
        sys.exit(1)

if __name__ == "__main__":
    main()
