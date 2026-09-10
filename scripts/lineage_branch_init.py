#!/usr/bin/env python3
"""
Bootstrap fork branches from LineageOS upstream.
For every project with remote="nexus" in the manifest (fetched from
android_manifest.git/lineage.xml unless --manifest points at a local file),
fetches the LineageOS branch (default lineage-22.0) from
github.com/LineageOS/<name> and pushes it as a new branch (default 15) on
your fork. Full history, no merge — same pattern as caf_branch_init.py but
sourced directly from LOS's GitHub instead of resolving through a CAF
manifest. If the fork repo doesn't exist yet on GitHub, it is created
automatically before pushing.
Repos with remote != "nexus" (los, nexus-gitlab, etc) are skipped — those
already track upstream directly or live elsewhere.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

def run(cmd, cwd=None, check=True):
    print(f"+ {' '.join(cmd)}", flush=True)
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if r.stdout:
        print(r.stdout, end="" if r.stdout.endswith("\n") else "\n", flush=True)
    if r.stderr:
        print(r.stderr, end="" if r.stderr.endswith("\n") else "\n", flush=True)
    if check and r.returncode != 0:
        raise subprocess.CalledProcessError(r.returncode, cmd, r.stdout, r.stderr)
    return r

def get_manifest_path(args, workdir):
    if args.manifest:
        return args.manifest
    dest = os.path.join(workdir, "manifest_src")
    if os.path.exists(dest):
        shutil.rmtree(dest)
    clone_url = args.manifest_repo
    push_token = os.environ.get("CAF_PUSH_TOKEN", "")
    if push_token and clone_url.startswith("https://github.com/"):
        clone_url = clone_url.replace(
            "https://github.com/", f"https://x-access-token:{push_token}@github.com/"
        )
    run(["git", "clone", "--depth", "1", "--branch", args.manifest_branch, clone_url, dest])
    path = os.path.join(dest, args.manifest_file)
    if not os.path.exists(path):
        print(f"! {args.manifest_file} not found in {args.manifest_repo} (branch {args.manifest_branch})")
        sys.exit(1)
    return path

def branch_exists(url, branch):
    r = run(["git", "ls-remote", "--heads", url, branch], check=False)
    return bool(r.stdout.strip())

def repo_exists_on_github(token, org, repo_name):
    url = f"https://api.github.com/repos/{org}/{repo_name}"
    req = urllib.request.Request(url, method="GET")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status == 200
    except urllib.error.HTTPError:
        return False

def create_repo_on_github(token, org, repo_name):
    """Create repo_name under org. Returns (status_code, body_str)."""
    url = f"https://api.github.com/orgs/{org}/repos"
    body = json.dumps({"name": repo_name, "private": False}).encode()
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()

def ensure_repo_exists(token, org, repo_name):
    """Create the fork repo on GitHub if it doesn't already exist.
    Returns (ok, detail) where ok is False only on a real failure."""
    if repo_exists_on_github(token, org, repo_name):
        return True, "already_exists"
    if not token:
        return False, "repo missing and no push token available to create it"
    print(f"  repo {org}/{repo_name} not found, creating...")
    status, body = create_repo_on_github(token, org, repo_name)
    if status == 201:
        return True, "created"
    if status == 422:
        return True, "already_exists_race"
    return False, f"repo create failed {status}: {body[:200]}"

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
    ap.add_argument("--los-branch", default="lineage-22.0", help="LineageOS upstream branch to pull from")
    ap.add_argument("--target-branch", default="15", help="Branch to create on your fork")
    ap.add_argument("--manifest", default=None, help="Local manifest file to use instead of fetching from --manifest-repo")
    ap.add_argument("--manifest-repo", default="https://github.com/paranoid-nexus/android_manifest.git")
    ap.add_argument("--manifest-file", default="lineage.xml")
    ap.add_argument("--manifest-branch", default="15", help="Branch of the manifest repo to clone")
    ap.add_argument("--los-org", default="LineageOS")
    ap.add_argument("--github-org", default="paranoid-nexus")
    ap.add_argument("--only-remote", default="nexus", help="Only process projects with this remote attr")
    ap.add_argument("--workdir", default="_lineage_bootstrap")
    ap.add_argument("--push-token", default=os.environ.get("CAF_PUSH_TOKEN", ""))
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--no-create-repo", action="store_true", help="Don't auto-create missing fork repos on GitHub")
    args = ap.parse_args()

    os.makedirs(args.workdir, exist_ok=True)

    manifest_path = get_manifest_path(args, args.workdir)
    tree = ET.parse(manifest_path)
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

        if not args.no_create_repo:
            ok, detail = ensure_repo_exists(args.push_token, args.github_org, fork_name)
            if not ok:
                results.append({"repo": path, "status": "error", "detail": detail})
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
