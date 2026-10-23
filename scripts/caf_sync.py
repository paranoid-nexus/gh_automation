#!/usr/bin/env python3
"""
CAF tag sync: diffs project revisions between two CAF manifest tags for the
repos listed in the manifest (fetched from android_manifest.git/nexus.xml
unless --manifest points at a local file: path + fork name + remote).
Unchanged -> skip (no clone). Changed -> clone fork, fetch CAF rev, merge,
push. Conflict -> abort merge, log, continue.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET


def run(cmd, cwd=None, check=True):
    token = os.environ.get("CAF_PUSH_TOKEN", "")
    safe_cmd = [arg.replace(token, "***") if token else arg for arg in cmd]
    print(f"+ {' '.join(safe_cmd)}", flush=True)
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if r.stdout:
        print(r.stdout, end="" if r.stdout.endswith("\n") else "\n", flush=True)
    if r.stderr:
        print(r.stderr, end="" if r.stderr.endswith("\n") else "\n", flush=True)
    if check and r.returncode != 0:
        raise subprocess.CalledProcessError(r.returncode, cmd, r.stdout, r.stderr)
    return r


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


def fetch_manifest(repo_url, tag, workdir):
    dest = os.path.join(workdir, f"manifest_{tag.replace('/', '_')}")
    if os.path.exists(dest):
        shutil.rmtree(dest)
    run(["git", "clone", "--depth", "1", "--branch", tag, repo_url, dest])
    return dest


def parse_manifest(manifest_dir, xml_file, _seen=None):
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
        inc_projects, inc_remotes = parse_manifest(manifest_dir, inc.get("name"), _seen)
        projects.update(inc_projects)
        remotes.update(inc_remotes)

    return projects, remotes


def project_git_url(remotes, remote_name, project_name):
    base = remotes.get(remote_name, "").rstrip("/")
    return f"{base}/{project_name}.git"


def load_my_repos(manifest_path, github_org, branch):
    tree = ET.parse(manifest_path)
    root = tree.getroot()
    repos = []
    for p in root.findall("project"):
        path = p.get("path")
        fork_name = p.get("name")
        repos.append({
            "name": path,
            "fork_url": f"https://github.com/{github_org}/{fork_name}.git",
            "branch": branch,
            "local_path": path,
        })
    return repos


def append_change_id(local_path):
    msg = run(["git", "log", "-1", "--format=%B"], cwd=local_path).stdout.strip()
    if "\nChange-Id: I" in msg or msg.startswith("Change-Id: I"):
        return

    head_sha = run(["git", "rev-parse", "HEAD"], cwd=local_path).stdout.strip()
    raw = f"{head_sha}-{time.time_ns()}".encode("utf-8")
    change_id = f"I{hashlib.sha1(raw).hexdigest()}"

    run(["git", "commit", "--amend", "-m", msg, "-m", f"Change-Id: {change_id}"], cwd=local_path)


def extract_conflict_files(output):
    """Extracts specific conflicting file lines from git merge output."""
    lines = [line.strip() for line in output.splitlines() if "CONFLICT" in line]
    if lines:
        return "\n".join(lines)
    return output.strip()


def sync_repo(repo_cfg, caf_url, new_rev, workdir, push_token, new_tag):
    name = repo_cfg["name"]
    fork_url = repo_cfg["fork_url"]
    branch = repo_cfg["branch"]
    local_path = os.path.join(workdir, "repos", repo_cfg["local_path"])

    if os.path.exists(local_path):
        shutil.rmtree(local_path, ignore_errors=True)
    os.makedirs(os.path.dirname(local_path), exist_ok=True)

    push_url = fork_url
    if push_token and fork_url.startswith("https://github.com/"):
        push_url = fork_url.replace(
            "https://github.com/", f"https://x-access-token:{push_token}@github.com/"
        )

    try:
        run(["git", "clone", "-b", branch, push_url, local_path])
        run(["git", "remote", "add", "caf", caf_url], cwd=local_path)
        run(["git", "fetch", "caf", new_rev], cwd=local_path)
        run(["git", "config", "user.email", "NexusOS-OSS@users.noreply.github.com"], cwd=local_path)
        run(["git", "config", "user.name", "NexusOS-OSS"], cwd=local_path)

        before_sha = run(["git", "rev-parse", "HEAD"], cwd=local_path).stdout.strip()

        merge_msg = f"Merge tag '{new_tag}' of {caf_url} into {branch}"
        merge = run(["git", "merge", "--no-ff", "-m", merge_msg, "FETCH_HEAD"], cwd=local_path, check=False)
        if merge.returncode != 0:
            run(["git", "merge", "--abort"], cwd=local_path, check=False)
            conflict_info = extract_conflict_files(merge.stdout + merge.stderr)
            return {
                "repo": name,
                "status": "conflict",
                "caf_url": caf_url,
                "new_revision": new_rev,
                "detail": conflict_info,
            }

        after_sha = run(["git", "rev-parse", "HEAD"], cwd=local_path).stdout.strip()
        if before_sha == after_sha:
            return {"repo": name, "status": "up_to_date", "revision": new_rev}

        append_change_id(local_path)
        run(["git", "push", "origin", f"HEAD:{branch}"], cwd=local_path)
        return {"repo": name, "status": "merged", "new_revision": new_rev}

    except subprocess.CalledProcessError as e:
        return {
            "repo": name,
            "status": "error",
            "detail": ((e.stdout or "") + (e.stderr or "")).strip(),
        }
    finally:
        # Clean up cloned repo immediately so large repos (frameworks/base, Settings, etc.)
        # do not fill up the runner's disk space.
        if os.path.exists(local_path):
            shutil.rmtree(local_path, ignore_errors=True)


def sanitize_md(text, max_len=400):
    if not text:
        return ""
    cleaned = text.strip()[:max_len]
    cleaned = cleaned.replace("|", "\\|").replace("\r\n", "\n").replace("\n", "<br>")
    return cleaned


def write_summary(results, old_tag, new_tag):
    grouped = {
        "conflict": [r for r in results if r["status"] == "conflict"],
        "error": [r for r in results if r["status"] == "error"],
        "missing": [r for r in results if r["status"] == "missing_in_new_tag"],
        "merged": [r for r in results if r["status"] == "merged"],
        "up_to_date": [r for r in results if r["status"] == "up_to_date"],
        "excluded": [r for r in results if r["status"] == "excluded"],
    }

    lines = [
        f"## CAF Sync: `{old_tag}` -> `{new_tag}`\n",
        f"**Total:** {len(results)} | "
        f"**Merged:** {len(grouped['merged'])} | "
        f"**Conflicts (Aborted):** {len(grouped['conflict'])} | "
        f"**Errors:** {len(grouped['error'])} | "
        f"**Missing:** {len(grouped['missing'])} | "
        f"**Up to date:** {len(grouped['up_to_date'])} | "
        f"**Excluded:** {len(grouped['excluded'])}\n",
    ]

    if grouped["conflict"]:
        lines.append("### Aborted Merges (Conflicts)\n")
        lines.append("| Repo | CAF Revision | Conflict Details |")
        lines.append("|---|---|---|")
        for r in grouped["conflict"]:
            rev = f"`{r.get('new_revision', '')[:12]}`"
            lines.append(f"| `{r['repo']}` | {rev} | {sanitize_md(r.get('detail', ''))} |")
        lines.append("")

    if grouped["error"]:
        lines.append("### Errors\n")
        lines.append("| Repo | Error Details |")
        lines.append("|---|---|")
        for r in grouped["error"]:
            lines.append(f"| `{r['repo']}` | {sanitize_md(r.get('detail', ''))} |")
        lines.append("")

    if grouped["missing"]:
        lines.append("### Missing in New Tag\n")
        lines.append("| Repo |")
        lines.append("|---|")
        for r in grouped["missing"]:
            lines.append(f"| `{r['repo']}` |")
        lines.append("")

    if grouped["merged"]:
        lines.append("### Merged Successfully\n")
        lines.append("| Repo | Old Revision | New Revision |")
        lines.append("|---|---|---|")
        for r in grouped["merged"]:
            old_rev = f"`{(r.get('old_revision') or 'N/A')[:12]}`"
            new_rev = f"`{(r.get('new_revision') or '')[:12]}`"
            lines.append(f"| `{r['repo']}` | {old_rev} | {new_rev} |")
        lines.append("")

    if grouped["up_to_date"]:
        lines.append(f"<details><summary><b>Up to Date ({len(grouped['up_to_date'])})</b></summary>\n")
        lines.append("| Repo | Revision |")
        lines.append("|---|---|")
        for r in grouped["up_to_date"]:
            rev = f"`{(r.get('revision') or '')[:12]}`"
            lines.append(f"| `{r['repo']}` | {rev} |")
        lines.append("\n</details>\n")

    if grouped["excluded"]:
        lines.append(f"<details><summary><b>Excluded ({len(grouped['excluded'])})</b></summary>\n")
        lines.append("| Repo |")
        lines.append("|---|")
        for r in grouped["excluded"]:
            lines.append(f"| `{r['repo']}` |")
        lines.append("\n</details>\n")

    summary_md = "\n".join(lines)

    # Print categorized summary to console logs as well
    print("\n" + summary_md, flush=True)

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write(summary_md + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--old-tag", required=True)
    ap.add_argument("--new-tag", required=True)
    ap.add_argument("--branch", required=True, help="Branch on your forks to merge into, e.g. 17")
    ap.add_argument("--manifest", default=None, help="Local manifest file to use instead of fetching from --manifest-repo")
    ap.add_argument("--manifest-repo", default="https://github.com/NexusOS-Plus/android_manifest.git")
    ap.add_argument("--manifest-file", default="nexus.xml")
    ap.add_argument("--manifest-branch", default="17", help="Branch of the manifest repo to clone")
    ap.add_argument("--exclude-manifest", default="exclude_manifest.xml", help="Local file listing project paths to skip")
    ap.add_argument("--caf-manifest-url", default="https://git.codelinaro.org/clo/la/la/system/manifest.git")
    ap.add_argument("--github-org", default="NexusOS-Plus")
    ap.add_argument("--workdir", default="_caf_work")
    ap.add_argument("--push-token", default=os.environ.get("CAF_PUSH_TOKEN", ""))
    args = ap.parse_args()

    os.makedirs(args.workdir, exist_ok=True)

    old_dir = fetch_manifest(args.caf_manifest_url, args.old_tag, args.workdir)
    new_dir = fetch_manifest(args.caf_manifest_url, args.new_tag, args.workdir)
    old_projects, _ = parse_manifest(old_dir, f"{args.old_tag}.xml")
    new_projects, new_remotes = parse_manifest(new_dir, f"{args.new_tag}.xml")

    manifest_path = get_manifest_path(args, args.workdir)
    my_repos = load_my_repos(manifest_path, args.github_org, args.branch)

    excluded = load_excluded_paths(args.exclude_manifest)
    if excluded:
        print(f"  excluded {len(excluded)} path(s) from {args.exclude_manifest}")

    results = []
    for repo_cfg in my_repos:
        name = repo_cfg["name"]

        if name in excluded:
            results.append({"repo": name, "status": "excluded"})
            continue

        if name not in new_projects:
            hints = [p for p in new_projects if "build" in p.lower() or "soong" in p.lower()]
            print(f"  ! '{name}' not found. Similar paths in manifest: {hints[:20]}")
            results.append({"repo": name, "status": "missing_in_new_tag"})
            continue

        new_rev = new_projects[name]["revision"]
        old_rev = old_projects.get(name, {}).get("revision")

        if old_rev == new_rev:
            results.append({"repo": name, "status": "up_to_date", "revision": new_rev})
            continue

        remote_name = new_projects[name]["remote"]
        caf_project_name = new_projects[name]["name"]
        caf_url = project_git_url(new_remotes, remote_name, caf_project_name)
        res = sync_repo(repo_cfg, caf_url, new_rev, args.workdir, args.push_token, args.new_tag)
        res["old_revision"] = old_rev
        results.append(res)

    print("\n=== RAW JSON RESULTS ===")
    for r in results:
        print(json.dumps(r))

    write_summary(results, args.old_tag, args.new_tag)

    if any(r["status"] in ("conflict", "error") for r in results):
        sys.exit(1)


if __name__ == "__main__":
    main()
