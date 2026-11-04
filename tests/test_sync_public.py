"""End-to-end tests of scripts/dev/sync-public.py using throwaway git repos."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "dev" / "sync-public.py"
LEAK_CONFIG = """\
[extend]
useDefault = true

[[rules]]
id = "lab-public-ipv4"
description = "lab public IP"
regex = '''78\.46\.20\.\d{1,3}'''
"""

needs_gitleaks = pytest.mark.skipif(shutil.which("gitleaks") is None, reason="gitleaks is not installed")


@pytest.fixture
def env(tmp_path):
    e = dict(os.environ)
    e.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@example.com",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@example.com",
    )
    return e


def git(repo, env, *args):
    r = subprocess.run(["git", "-C", str(repo), *args], env=env, capture_output=True, text=True, check=True)
    return r.stdout.strip()


def write(repo, rel, text):
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def commit_all(repo, env, message):
    git(repo, env, "add", "-A")
    git(repo, env, "commit", "-m", message)


@pytest.fixture
def repos(tmp_path, env):
    priv, pub = tmp_path / "priv", tmp_path / "pub"
    for r in (priv, pub):
        r.mkdir()
        git(r, env, "init", "-b", "main")
    write(priv, ".gitleaks.toml", LEAK_CONFIG)
    write(priv, "app/main.py", "print('v1')\n")
    write(priv, "CLAUDE.md", "private\n")
    commit_all(priv, env, "chore: start")
    # the public repo starts from the same snapshot, minus private paths, with its own gitleaks config
    write(pub, "app/main.py", "print('v1')\n")
    write(pub, ".gitleaks.toml", "[extend]\nuseDefault = true\n")
    commit_all(pub, env, "chore: import the v1 snapshot")
    return priv, pub


def run(priv, pub, env, *extra):
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--public", str(pub), *extra],
        cwd=priv,
        env=env,
        capture_output=True,
        text=True,
    )


@needs_gitleaks
def test_copies_only_public_paths_with_same_message(repos, env):
    priv, pub = repos
    write(priv, "app/main.py", "print('v2')\n")
    write(priv, "dev-notes/card.md", "note\n")
    write(priv, "scripts/dev/helper.py", "x = 1\n")
    write(priv, "local/secret.sh", "x\n")
    commit_all(priv, env, "feat: show something")

    r = run(priv, pub, env)

    assert r.returncode == 0, r.stdout + r.stderr
    assert git(pub, env, "log", "-1", "--format=%s") == "feat: show something"
    assert git(pub, env, "show", "--name-only", "--format=", "HEAD").splitlines() == ["app/main.py"]
    assert (pub / "app" / "main.py").read_text() == "print('v2')\n"


@needs_gitleaks
def test_lab_ip_stops_the_sync(repos, env):
    priv, pub = repos
    lab_ip = ".".join(["78", "46", "20", "5"])  # built from parts so this file is not a finding itself
    write(priv, "app/main.py", f"HOST = '{lab_ip}'\n")
    commit_all(priv, env, "feat: leak")
    before = git(pub, env, "rev-parse", "HEAD")

    r = run(priv, pub, env)

    assert r.returncode != 0
    assert git(pub, env, "rev-parse", "HEAD") == before
    assert git(pub, env, "status", "--porcelain") == ""
    assert (pub / "app" / "main.py").read_text() == "print('v1')\n"


def test_private_only_commit_is_skipped(repos, env):
    priv, pub = repos
    write(priv, "dev-notes/card.md", "note\n")
    commit_all(priv, env, "docs: card")
    before = git(pub, env, "rev-parse", "HEAD")

    r = run(priv, pub, env)

    assert r.returncode == 0
    assert git(pub, env, "rev-parse", "HEAD") == before


def test_dirty_public_repo_is_refused(repos, env):
    priv, pub = repos
    write(priv, "app/main.py", "print('v2')\n")
    commit_all(priv, env, "feat: x")
    write(pub, "stray.txt", "x\n")

    r = run(priv, pub, env)

    assert r.returncode != 0
