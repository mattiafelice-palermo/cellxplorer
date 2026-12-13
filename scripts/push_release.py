#!/usr/bin/env python3
"""Launch Windows preflight and release builds together from reviewed local main."""

import argparse
from pathlib import Path
import subprocess
import sys

if __package__:
    from .check_versions import check_versions
    from .release_tag import ReleaseTagError, require_publishable_release_tag
else:
    from check_versions import check_versions
    from release_tag import ReleaseTagError, require_publishable_release_tag


ROOT = Path(__file__).resolve().parents[1]
MAIN = "refs/heads/main"


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def push_release(tag: str) -> None:
    tag = require_publishable_release_tag(tag)
    if git("symbolic-ref", "HEAD") != MAIN:
        raise ValueError("Launch the release from reviewed local main.")
    commit = git("rev-parse", "--verify", MAIN)
    if git("status", "--porcelain", "--untracked-files=no"):
        raise ValueError("Commit or resolve tracked changes before launching a release.")
    _, errors, _ = check_versions(ROOT, expected_version=tag[1:])
    if errors:
        raise ValueError("\n".join(errors))

    # An atomic push can be retried with the original local annotated tag.
    ref = f"refs/tags/{tag}"
    if not git("tag", "--list", tag):
        git("tag", "-a", tag, "-m", f"CellXplorer {tag[1:]}", commit)
    tag_id = git("rev-parse", "--verify", ref)
    if git("cat-file", "-t", tag_id) != "tag" or git("rev-parse", f"{tag_id}^{{commit}}") != commit:
        raise ValueError(f"{tag} must be an annotated tag on local main. No tag was moved.")
    if git("rev-parse", "--verify", MAIN) != commit:
        raise ValueError("Local main changed during release preparation.")

    # Pin both objects and exclude unrelated tags even when push.followTags is set.
    git("push", "--atomic", "--no-follow-tags", "origin", f"{commit}:{MAIN}", f"{tag_id}:{ref}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True, help="Authorized release tag, e.g. v1.2.3-alpha.1")
    try:
        push_release(parser.parse_args().tag)
    except (OSError, subprocess.CalledProcessError, ReleaseTagError, ValueError) as error:
        print(f"Release launch failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
