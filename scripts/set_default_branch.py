#!/usr/bin/env python3
"""
Set the default branch on every fork listed across one or more manifest
files. Uses GitHub REST API (PATCH /repos/{owner}/{repo}) — requires a token
with Administration: write permission on each target repo, not just
Contents.
"""
import argparse
import json
import os
import sys
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET

def api_patch_default_branch(token, org, repo_name, branch):
    url = f"https://api.github.com/repos/{org}/{repo_name}"
    body = json.dumps({"default_branch": branch}).encode()
    req = urllib.request.Request(url, data=body, method="PATCH")
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()

def branch_exists_on_github(token, org, repo_name, branch):
    url = f"https://api.github.com/repos/{org}/{repo_name}/branches/{branch}"
    req = urllib.request.Request(url, method="GET")
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status == 200
    except urllib.error.HTTPError:
        return False

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--branch", required=True, help="Branch to set as default, e.g. 15")
    ap.add_argument("--manifest", nargs="+", default=["caf_manifest.xml", "lineage_manifest.xml"])
    ap.add_argument("--github-org", default="paranoid-nexus")
    ap.add_argument("--token", default=os.environ.get("CAF_PUSH_TOKEN", ""))
    args = ap.parse_args()

    if not args.token:
        print("! no token provided (set CAF_PUSH_TOKEN)")
        sys.exit(1)

    seen = set()
    projects = []
    for manifest_path in args.manifest:
        tree = ET.parse(manifest_path)
        root = tree.getroot()
        for p in root.findall("project"):
            repo_name = p.get("name")
            if repo_name in seen:
                continue
            seen.add(repo_name)
            projects.append(p)

    results = []
    for p in projects:
        repo_name = p.get("name")
        path = p.get("path")

        if not branch_exists_on_github(args.token, args.github_org, repo_name, args.branch):
            results.append({"repo": path, "fork": repo_name, "status": "branch_missing_skip"})
            continue

        status, body = api_patch_default_branch(args.token, args.github_org, repo_name, args.branch)
        if status == 200:
            results.append({"repo": path, "fork": repo_name, "status": "default_set"})
        else:
            results.append({"repo": path, "fork": repo_name, "status": "error", "detail": f"{status}: {body[:200]}"})

    print("\n=== DEFAULT BRANCH SUMMARY ===")
    for r in results:
        print(json.dumps(r))

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a") as f:
            f.write(f"## Default Branch -> {args.branch}\n\n")
            f.write("| Repo | Fork | Status | Detail |\n|---|---|---|---|\n")
            for r in results:
                f.write(f"| {r['repo']} | {r['fork']} | {r['status']} | {r.get('detail','')} |\n")

    if any(r["status"] == "error" for r in results):
        sys.exit(1)

if __name__ == "__main__":
    main()
