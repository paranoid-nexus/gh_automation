#!/usr/bin/env python3
"""
Bootstrap fork branches from a CAF tag.
For each project in the manifest (fetched from android_manifest.git/nexus.xml
unless --manifest points at a local file), resolve the CAF revision at the
given tag, fetch that commit, and push it as a new branch on your fork.
If the fork repo doesn't exist, it is created first (needs a PAT in CAF_PUSH_TOKEN).
No clone of your fork's existing history, no merge - just a fresh branch
pointing at the CAF commit. If the branch already exists on the fork, skip
(pass --force to overwrite).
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
    # Mask tokens in logs
    shown = " ".join(cmd)
    tok = os.environ.get("CAF_PUSH_TOKEN", "")
    if tok:
        shown = shown.replace(tok, "***")
    print(f"+ {shown}", flush=True)
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    out = r.stdout.replace(tok, "***") if tok else r.stdout
    err = r.stderr.replace(tok, "***") if tok else r.stderr
    if out:
        print(out, end="" if out.endswith("\n") else "\n", flush=True)
    if err:
        print(err, end="" if err.endswith("\n") else "\n", flush=True)
    if check and r.returncode != 0:
        raise subprocess.CalledProcessError(r.returncode, cmd, out, err)
    return r


def auth_url(url, token):
    if token and url.startswith("https://github.com/"):
        return url.replace(
            "https://github.com/", f"https://x-access-token:{token}@github.com/"
        )
    return url


# ---------- GitHub repo creation ----------

def _gh_headers(token):
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _gh_request(url, token, data=None, method="GET"):
    body = json.dumps(data).encode() if data is not None else None
    headers = _gh_headers(token)
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read().decode() or "{}")


def owner_type(owner, token):
    """Return 'Organization' or 'User'."""
    try:
        return _gh_request(f"https://api.github.com/users/{owner}", token).get("type", "User")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"cannot look up owner {owner}: {e.code} {e.read().decode()}")


_owner_type_cache = {}


def ensure_repo(owner, name, token, private=False):
    """Create owner/name if it doesn't exist. Returns 'exists' or 'created'."""
    try:
        _gh_request(f"https://api.github.com/repos/{owner}/{name}", token)
        return "exists"
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise RuntimeError(f"check {owner}/{name} failed: {e.code} {e.read().decode()}")

    if owner not in _owner_type_cache:
        _owner_type_cache[owner] = owner_type(owner, token)
    if _owner_type_cache[owner] == "Organization":
        url = f"https://api.github.com/orgs/{owner}/repos"
    else:
        url = "https://api.github.com/user/repos"

    try:
        _gh_request(url, token, {"name": name, "private": private}, method="POST")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"create {owner}/{name} failed: {e.code} {e.read().decode()}")
    print(f"  created repo {owner}/{name}", flush=True)
    return "created"


# ---------- manifest handling ----------

def load_excluded_paths(exclude_path):
    if not os.path.exists(exclude_path):
        return set()
    tree = ET.parse(exclude_path)
    root = tree.getroot()
    return {p.get("path") for p in root.findall("project") if p.get("path")}


def get_manifest_path(args, workdir):
    if args.manifest:
        return args.manifest
    dest = os.path.join(workdir, "manifest_src")
    if os.path.exists(dest):
        shutil.rmtree(dest)
    clone_url = auth_url(args.manifest_repo, args.push_token)
    run(["git", "clone", "--depth", "1", "--branch", args.manifest_branch, clone_url, dest])
    path = os.path.join(dest, args.manifest_file)
    if not os.path.exists(path):
        print(f"! {args.manifest_file} not found in {args.manifest_repo} (branch {args.manifest_branch})")
        sys.exit(1)
    return path


def fetch_caf_manifest(repo_url, tag, workdir):
    dest = os.path.join(workdir, f"caf_manifest_{tag.replace('/', '_')}")
    if os.path.exists(dest):
        shutil.rmtree(dest)
    run(["git", "clone", "--depth", "1", "--branch", tag, repo_url, dest])
    return dest


def parse_caf_manifest(manifest_dir, xml_file, _seen=None):
    if _seen is None:
        _seen = set()
    if xml_file in _seen:
        return {}, {}
    _seen.add(xml_file)

    path = os.path.join(manifest_dir, xml_file)
    if not os.path.exists(path):
        print(f"  ! manifest include not found: {xml_file}")
        return {}, {}

    tree = ET.parse(path)
    root = tree.getroot()
    remotes = {r.get("name"): r.get("fetch") for r in root.findall("remote")}
    default_el = root.find("default")
    default_remote = default_el.get("remote") if default_el is not None else None

    proj_els = root.findall("project")
    inc_els = root.findall("include")
    print(f"  parsed {xml_file}: {len(proj_els)} projects, includes={[i.get('name') for i in inc_els]}")

    projects = {}
    for p in proj_els:
        name = p.get("name")
        path_ = p.get("path", name)
        rev = p.get("revision")
        remote = p.get("remote", default_remote)
        projects[path_] = {"name": name, "revision": rev, "remote": remote}

    for inc in inc_els:
        inc_projects, inc_remotes = parse_caf_manifest(manifest_dir, inc.get("name"), _seen)
        projects.update(inc_projects)
        remotes.update(inc_remotes)

    return projects, remotes


def caf_project_url(remotes, remote_name, project_name):
    base = remotes.get(remote_name, "").rstrip("/")
    return f"{base}/{project_name}.git"


# ---------- git operations ----------

def branch_exists(fork_url, branch, token=""):
    r = run(["git", "ls-remote", "--heads", auth_url(fork_url, token), branch], check=False)
    return bool(r.stdout.strip())


def push_branch(caf_url, caf_rev, fork_url, branch, workdir, push_token, force):
    push_url = auth_url(fork_url, push_token)

    tmp = os.path.join(workdir, "tmp_repo")
    if os.path.exists(tmp):
        shutil.rmtree(tmp)
    os.makedirs(tmp, exist_ok=True)

    run(["git", "init", tmp])
    run(["git", "remote", "add", "caf", caf_url], cwd=tmp)
    run(["git", "fetch", "caf", caf_rev], cwd=tmp)

    push_cmd = ["git", "push"]
    if force:
        push_cmd.append("--force")
    push_cmd += [push_url, f"FETCH_HEAD:refs/heads/{branch}"]
    run(push_cmd, cwd=tmp)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True, help="CAF tag e.g. LA.QSSI.17.0.r1-10900-qssi.0")
    ap.add_argument("--branch", required=True, help="Target branch on your fork, e.g. 17")
    ap.add_argument("--manifest", default=None, help="Local manifest file to use instead of fetching from --manifest-repo")
    ap.add_argument("--manifest-repo", default="https://github.com/NexusOS-Plus/android_manifest.git")
    ap.add_argument("--manifest-file", default="nexus.xml")
    ap.add_argument("--manifest-branch", default="17", help="Branch of the manifest repo to clone")
    ap.add_argument("--exclude-manifest", default="exclude_manifest.xml", help="Local file listing project paths to skip")
    ap.add_argument("--caf-manifest-url", default="https://git.codelinaro.org/clo/la/la/system/manifest.git")
    ap.add_argument("--github-org", default="NexusOS-Plus")
    ap.add_argument("--workdir", default="_caf_bootstrap")
    ap.add_argument("--push-token", default=os.environ.get("CAF_PUSH_TOKEN", ""))
    ap.add_argument("--private", action="store_true", help="Create new fork repos as private")
    ap.add_argument("--force", action="store_true", help="Overwrite branch if it already exists")
    args = ap.parse_args()

    if not args.push_token:
        print("! CAF_PUSH_TOKEN is empty - cannot create repos or push. "
              "Add it as a repo secret (PAT with repo scope).")
        sys.exit(1)

    os.makedirs(args.workdir, exist_ok=True)

    caf_dir = fetch_caf_manifest(args.caf_manifest_url, args.tag, args.workdir)
    caf_projects, caf_remotes = parse_caf_manifest(caf_dir, f"{args.tag}.xml")

    manifest_path = get_manifest_path(args, args.workdir)
    my_tree = ET.parse(manifest_path)
    my_root = my_tree.getroot()

    excluded = load_excluded_paths(args.exclude_manifest)
    if excluded:
        print(f"  excluded {len(excluded)} path(s) from {args.exclude_manifest}")

    results = []
    for p in my_root.findall("project"):
        path = p.get("path")
        fork_name = p.get("name")
        fork_url = f"https://github.com/{args.github_org}/{fork_name}.git"

        if path in excluded:
            results.append({"repo": path, "status": "excluded"})
            continue

        if path not in caf_projects:
            results.append({"repo": path, "status": "not_in_caf_tag"})
            continue

        caf_rev = caf_projects[path]["revision"]
        remote_name = caf_projects[path]["remote"]
        caf_project_name = caf_projects[path]["name"]
        caf_url = caf_project_url(caf_remotes, remote_name, caf_project_name)

        # Make sure the fork repo exists before touching it
        try:
            repo_state = ensure_repo(args.github_org, fork_name, args.push_token, args.private)
        except Exception as e:
            results.append({"repo": path, "status": "error", "detail": f"repo create: {e}"})
            continue

        exists = repo_state == "exists" and branch_exists(fork_url, args.branch, args.push_token)
        if exists and not args.force:
            results.append({"repo": path, "status": "branch_exists_skip"})
            continue

        try:
            push_branch(caf_url, caf_rev, fork_url, args.branch, args.workdir, args.push_token, args.force)
            results.append({
                "repo": path,
                "status": "pushed",
                "revision": caf_rev,
                "branch": args.branch,
                "repo_state": repo_state,
            })
        except subprocess.CalledProcessError as e:
            results.append({"repo": path, "status": "error", "detail": (e.stdout or "") + (e.stderr or "")})

    print("\n=== BRANCH BOOTSTRAP SUMMARY ===")
    for r in results:
        print(json.dumps(r))

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a") as f:
            f.write(f"## CAF Branch Bootstrap: {args.tag} -> {args.branch}\n\n")
            f.write("| Repo | Status | Detail |\n|---|---|---|\n")
            for r in results:
                detail = r.get("revision") or r.get("detail", "")
                detail = detail.replace("\n", " ").replace("|", "/")[:200]
                f.write(f"| {r['repo']} | {r['status']} | {detail} |\n")

    if any(r["status"] == "error" for r in results):
        sys.exit(1)


if __name__ == "__main__":
    main()
