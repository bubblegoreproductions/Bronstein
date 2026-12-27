#!/usr/bin/env python3
"""Install an existing clean Bronstein clone into a local BRONSTEIN workspace.

Run this from a freshly cloned repository, passing the existing BRONSTEIN root.
No downloads, package installs, media reads, or credentials are handled here.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

REMOTE = "https://github.com/bubblegoreproductions/Bronstein.git"


def git(path, *args, check=True):
    result = subprocess.run(["git", "-C", str(path), *args],
                            text=True, capture_output=True)
    if result.returncode and check:
        raise RuntimeError(result.stderr.strip() or "Git command failed")
    return result


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def is_bronstein_remote(url):
    return url.strip().rstrip("/") in {
        REMOTE, REMOTE.removesuffix(".git"),
        "git@github.com:bubblegoreproductions/Bronstein.git",
        "git@github.com:bubblegoreproductions/Bronstein",
    }


def install(root, source):
    if not root.is_dir() or not all((root / name).is_dir() for name in ("00_SYSTEM", "01_PROJECTS")):
        raise RuntimeError("Target must be the existing BRONSTEIN root (with 00_SYSTEM and 01_PROJECTS).")
    application = root / "00_SYSTEM" / "Application"
    if any(p.is_symlink() for p in (root / "00_SYSTEM", application, root / "00_SYSTEM" / "Documentation")):
        raise RuntimeError("Refusing to install through symlinked application or documentation directories.")
    if application.exists() and not application.is_dir():
        raise RuntimeError("Application is not a directory.")
    parent = git(root, "rev-parse", "--show-toplevel", check=False)
    if parent.returncode == 0:
        raise RuntimeError("BRONSTEIN is inside an existing Git worktree. Review repository boundaries before nesting another repo.")
    if (application / ".git").exists():
        remote = git(application, "remote", "get-url", "origin", check=False)
        if remote.returncode or not is_bronstein_remote(remote.stdout):
            raise RuntimeError("Application already has a different or unspecified Git origin; no changes made.")
        print("Bronstein checkout already installed. No change made.")
        print("HEAD:", git(application, "rev-parse", "HEAD").stdout.strip())
        print("Tracked changes:", git(application, "status", "--short", "--untracked-files=no").stdout.strip() or "none")
        print("Review changes before pulling updates.")
        return
    if source == application.resolve():
        raise RuntimeError("Run from a separate fresh clone, not the application folder itself.")
    if not (source / ".git").is_dir() or (source / ".git").is_symlink():
        raise RuntimeError("Run from a regular Git clone.")
    if not is_bronstein_remote(git(source, "remote", "get-url", "origin").stdout):
        raise RuntimeError("Source clone origin is not the official Bronstein repository.")
    if git(source, "status", "--porcelain", "--untracked-files=no").stdout.strip():
        raise RuntimeError("Source clone has tracked modifications. Use a clean checkout.")
    files = [Path(p) for p in git(source, "ls-files", "-z").stdout.split("\0") if p]
    if not files or Path("run.py") not in files or Path("bronstein/engine.py") not in files:
        raise RuntimeError("Incomplete application checkout.")
    known = json.loads((source / "docs" / "legacy-v1-sha256.json").read_text(encoding="utf-8"))
    changed = []
    new = []
    conflict = []
    for rel in files:
        src = source / rel
        dst = application / rel
        if rel.is_absolute() or ".." in rel.parts or src.is_symlink() or not src.is_file():
            raise RuntimeError(f"Unsafe or unsupported tracked item: {rel}")
        if any(p.is_symlink() for p in [dst,*[q for q in dst.parents if q.is_relative_to(application)]]):
            conflict.append(str(rel) + " (symlink)")
            continue
        if any(p.exists() and not p.is_dir() for p in dst.parents if p.is_relative_to(application)):
            conflict.append(str(rel) + " (parent is a file)")
            continue
        if not dst.exists():
            new.append(rel)
        elif not dst.is_file():
            conflict.append(str(rel))
        elif digest(dst) == digest(src):
            continue
        elif known.get(rel.as_posix()) == digest(dst):
            changed.append(rel)
        else:
            conflict.append(str(rel))
    if conflict:
        raise RuntimeError("Existing files differ from known V1 code; no changes made:\n  " + "\n  ".join(conflict))
    # The existing media/project tree is untouched; only the application and a possible code backup change.
    application.mkdir(parents=True, exist_ok=True)
    backups = None
    if changed:
        docs = root / "00_SYSTEM" / "Documentation"
        docs.mkdir(parents=True, exist_ok=True)
        backups = Path(tempfile.mkdtemp(prefix="legacy-code-backup-", dir=docs))
        for rel in changed:
            target = backups / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(application / rel, target)
    with tempfile.TemporaryDirectory(prefix="bronstein-local-install-") as folder:
        staging = Path(folder) / "checkout"
        subprocess.run(["git", "clone", "--quiet", "--no-hardlinks", str(source), str(staging)], check=True)
        git(staging, "remote", "set-url", "origin", REMOTE)
        # Clone the Git repository locally without credentials or network.
        for rel in new + changed:
            dst = application / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            if rel in new:
                with (staging / rel).open("rb") as infile, dst.open("xb") as outfile:
                    shutil.copyfileobj(infile, outfile)
                shutil.copymode(staging / rel, dst)
            else:
                # Verify the legacy file has not been modified since preflight.
                if digest(dst) != known[rel.as_posix()]:
                    raise RuntimeError(f"File changed during install: {rel}; retained backup in {backups}.")
                fd, path = tempfile.mkstemp(prefix=".bronstein-upgrade-", dir=dst.parent)
                os.close(fd)
                temp = Path(path)
                try:
                    shutil.copy2(staging / rel, temp)
                    os.replace(temp, dst)
                finally:
                    temp.unlink(missing_ok=True)
        # Preserve correct executable modes for installed launcher files, including identical-content legacy files.
        for rel in files:
            if digest(application / rel) == digest(staging / rel):
                shutil.copymode(staging / rel, application / rel)
        shutil.copytree(staging / ".git", application / ".git")
    print("Application:", application)
    print("Installed at commit:", git(application, "rev-parse", "HEAD").stdout.strip())
    if backups:
        print("Previous unmodified V1 files saved at:", backups)
    print("Tracked changes:", git(application, "status", "--short", "--untracked-files=no").stdout.strip() or "none")
    print("No media copied, no third-party dependency installed.")
    print("Next: ./00_SYSTEM/Application/bronstein.sh doctor")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    if sys.version_info < (3,10):
        parser.error("Python 3.10+ is required")
    try:
        install(args.root.expanduser().resolve(), Path(__file__).resolve().parent)
    except (RuntimeError, OSError, subprocess.CalledProcessError) as exc:
        print("Bronstein install:", exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
