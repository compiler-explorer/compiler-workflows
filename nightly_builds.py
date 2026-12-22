#!/usr/bin/env python
"""Start the daily builds whose sources have changed since their last build.

Each daily build stores the revision it last built in `.buildrevs/<name>`, and that revision embeds
the git commit ids it was built from. A build whose `repos:` all still have their head commit in
that revision would only report SKIPPED, so it isn't started. A build with no `repos:`, or any head
that can't be found in its revision, is started.

The nightly.yml workflow runs this; the infra admin node's crontab dispatches that every night.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.request
from dataclasses import dataclass
from typing import TextIO

import click
import yaml

BUILD_REVISION_URL = "https://compiler-explorer.s3.amazonaws.com/opt/.buildrevs/{name}"
DISPATCH_URL = "https://api.github.com/repos/{repo}/actions/workflows/{workflow}/dispatches"


@dataclass(frozen=True)
class DailyBuild:
    name: str
    repos: list[str]
    installs: bool


@dataclass(frozen=True)
class BuildPlan:
    build: DailyBuild
    needed: bool
    reason: str


def last_built_revision(name: str) -> str | None:
    """The revision of the last successful build, or None if there isn't one or it can't be read (so it builds)."""
    try:
        with urllib.request.urlopen(BUILD_REVISION_URL.format(name=name), timeout=30) as response:
            return response.read().decode().strip()
    except OSError:
        return None


def repo_head(repo_url: str) -> str | None:
    """The commit id at the head of a `repos:` entry: a repository URL, optionally ending /tree/<branch>."""
    repo, _, branch = repo_url.partition("/tree/")
    ref = f"refs/heads/{branch}" if branch else "HEAD"
    try:
        result = subprocess.run(
            ["git", "ls-remote", repo, ref],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except subprocess.TimeoutExpired:
        return None
    fields = result.stdout.split()
    return fields[0] if result.returncode == 0 and fields else None


def plan_build(build: DailyBuild, heads: dict[str, str | None], revision: str | None) -> BuildPlan:
    if not build.repos:
        return BuildPlan(build, True, "no repos listed")
    if revision is None:
        return BuildPlan(build, True, "no previous build")
    for repo in build.repos:
        head = heads[repo]
        if head is None:
            return BuildPlan(build, True, f"couldn't read the head of {repo}")
        if head not in revision:
            return BuildPlan(build, True, f"{repo} is at {head[:12]}, not in `{revision}`")
    return BuildPlan(build, False, f"unchanged since `{revision}`")


def dispatch(token: str, repo: str, build: DailyBuild) -> None:
    # A dispatched build installs itself by default; the nightly install job picks these up instead
    inputs = {"install": "false"} if build.installs else {}
    req = urllib.request.Request(
        DISPATCH_URL.format(repo=repo, workflow=f"build-daily-{build.name}.yml"),
        data=json.dumps({"ref": "main", "inputs": inputs}).encode(),
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "compiler-explorer nightly builds",
        },
    )
    with urllib.request.urlopen(req, timeout=30):
        pass


@click.command()
@click.option("--yaml-file", default="compilers.yaml", type=click.File())
@click.option("--dry-run", is_flag=True, help="List what would be built, and why, without starting anything")
def main(yaml_file: TextIO, dry_run: bool):
    builds = [
        DailyBuild(entry["name"], entry.get("repos", []), bool(entry.get("install")))
        for entry in yaml.safe_load(yaml_file)["compilers"]["daily"]
    ]
    plans = []
    for build in builds:
        heads = {repo: repo_head(repo) for repo in build.repos}
        revision = last_built_revision(build.name) if build.repos else None
        plans.append(plan_build(build, heads, revision))

    needed = [plan for plan in plans if plan.needed]
    lines = [
        f"## {len(needed)} of {len(plans)} daily builds need building{' (dry run)' if dry_run else ''}",
        "",
        "| Build | | Why |",
        "| --- | --- | --- |",
    ]
    lines += [
        f"| {p.build.name} | {'build' if p.needed else 'skip'} | {p.reason} |"
        for p in sorted(plans, key=lambda p: not p.needed)
    ]
    summary = "\n".join(lines) + "\n"
    print(summary)
    if "GITHUB_STEP_SUMMARY" in os.environ:
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(summary)
    if dry_run:
        return

    token = os.environ["GITHUB_TOKEN"]
    repo = os.environ.get("GITHUB_REPOSITORY", "compiler-explorer/compiler-workflows")
    failed = []
    for plan in needed:
        try:
            dispatch(token, repo, plan.build)
        except OSError as e:
            print(f"Failed to dispatch {plan.build.name}: {e}", file=sys.stderr)
            failed.append(plan.build.name)
    print(f"Dispatched {len(needed) - len(failed)} builds")
    if failed:
        raise click.ClickException(f"Failed to dispatch: {', '.join(failed)}")


if __name__ == "__main__":
    main()
