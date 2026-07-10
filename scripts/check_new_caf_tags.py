#!/usr/bin/env python3
"""
Checks CAF's manifest repo for tags matching a prefix (default
LA.QSSI.17.0.r1). Compares against the last known tag stored in
caf_tag_state.json. If a newer tag is found, opens a GitHub issue and
updates the state file.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import urllib.request
import urllib.error

def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True, check=True)

def list_remote_tags(repo_url):
    r = run(["git", "ls-remote", "--tags", repo_url])
    tags = []
    for line in r.stdout.splitlines():
        m = re.search(r"refs/tags/(\S+)$", line)
        if m:
            tag = m.group(1)
            if tag.endswith("^{}"):
                continue
            tags.append(tag)
    return tags

def tag_sort_key(tag):
    m = re.search(r"-(\d+)-", tag)
    return int(m.group(1)) if m else -1

def load_state(path):
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return {"last_tag": None}

def save_state(path, state):
    with open(path, "w") as f:
        json.dump(state, f, indent=2)

def create_issue(token, org, repo, title, body):
    url = f"https://api.github.com/repos/{org}/{repo}/issues"
    payload = json.dumps({"title": title, "body": body}).encode()
    req = urllib.request.Request(url, data=payload, method="POST")
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--prefix", default="LA.QSSI.17.0.r1")
    ap.add_argument("--manifest-repo-url", default="https://git.codelinaro.org/clo/la/la/system/manifest.git")
    ap.add_argument("--state-file", default="caf_tag_state.json")
    ap.add_argument("--github-org", required=True)
    ap.add_argument("--github-repo", required=True)
    ap.add_argument("--token", default=os.environ.get("GITHUB_TOKEN", ""))
    args = ap.parse_args()

    all_tags = list_remote_tags(args.manifest_repo_url)
    matching = [t for t in all_tags if t.startswith(args.prefix)]

    if not matching:
        print(f"No tags found matching prefix '{args.prefix}'")
        return

    matching.sort(key=tag_sort_key)
    latest = matching[-1]

    state = load_state(args.state_file)
    last_known = state.get("last_tag")

    print(f"Latest matching tag: {latest}")
    print(f"Last known tag: {last_known}")

    if latest == last_known:
        print("No new tag. Nothing to do.")
        return

    if last_known and last_known in matching:
        new_tags = matching[matching.index(last_known) + 1:]
    else:
        new_tags = [latest]

    title = f"New CAF tag available: {latest}"
    body = (
        f"New tag(s) matching `{args.prefix}` found on CAF manifest:\n\n"
        + "\n".join(f"- `{t}`" for t in new_tags)
        + f"\n\nPrevious known tag: `{last_known or 'none'}`\n\n"
        "Run **CAF Tag Sync** with:\n"
        f"- old_tag: `{last_known or new_tags[0]}`\n"
        f"- new_tag: `{latest}`\n"
    )

    status, resp = create_issue(args.token, args.github_org, args.github_repo, title, body)
    if status == 201:
        print(f"Issue created: {json.loads(resp).get('html_url')}")
    else:
        print(f"! failed to create issue: {status} {resp[:300]}")
        sys.exit(1)

    state["last_tag"] = latest
    save_state(args.state_file, state)

if __name__ == "__main__":
    main()
