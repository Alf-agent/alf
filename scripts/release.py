#!/usr/bin/env python3
"""Release helper.

  python3 scripts/release.py patch|minor|major [--push] [--dry-run] [--skip-tests] [--skip-build]
  python3 scripts/release.py --version 0.2.0rc1 [...]
  python3 scripts/release.py notes [0.1.0]        print that version's changelog section (default: the current version)
  python3 scripts/release.py current              print the current version
  python3 scripts/release.py bump patch|minor|major   only raise the version + CHANGELOG (the prepare-release workflow)
  python3 scripts/release.py tag [--push]         tag the current version (after the release pull request is merged)

Steps: clean-tree check, tests, version bump in alf/__init__.py, CHANGELOG [Unreleased] -> [X.Y.Z],
build + twine check, release commit, annotated tag vX.Y.Z, optional push (the tag push starts the release workflow)."""
import argparse, datetime, re, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INIT, LOG = ROOT / "alf" / "__init__.py", ROOT / "CHANGELOG.md"
VER = re.compile(r'__version__\s*=\s*"(\d+)\.(\d+)\.(\d+)([^"]*)"')
VALID = re.compile(r"^\d+\.\d+\.\d+(?:(?:a|b|rc)\d+|\.post\d+|\.dev\d+)?$")

def fail(msg): sys.exit("release: " + msg)
def run(cmd, **kw):
    print("  $ " + " ".join(cmd)); r = subprocess.run(cmd, cwd=ROOT, **kw)
    if r.returncode != 0: fail("command failed: " + " ".join(cmd))
    return r
def out(cmd): return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True).stdout.strip()

def current():
    m = VER.search(INIT.read_text(encoding="utf-8"))
    if not m: fail("no __version__ found in alf/__init__.py")
    return m.group(1) + "." + m.group(2) + "." + m.group(3) + m.group(4)
def bumped(cur, kind):
    major, minor, patch = (int(x) for x in re.match(r"(\d+)\.(\d+)\.(\d+)", cur).groups())
    return {"major": f"{major + 1}.0.0", "minor": f"{major}.{minor + 1}.0", "patch": f"{major}.{minor}.{patch + 1}"}[kind]
def section(version):
    text = LOG.read_text(encoding="utf-8")
    m = re.search(r"^## \[" + re.escape(version) + r"\][^\n]*\n(.*?)(?=^## \[|\Z)", text, re.S | re.M)
    return m.group(1).strip() if m else None
def unreleased():
    m = re.search(r"^## \[Unreleased\][^\n]*\n(.*?)(?=^## \[|\Z)", LOG.read_text(encoding="utf-8"), re.S | re.M)
    return m.group(1).strip() if m else None

def write_version(new):
    INIT.write_text(VER.sub(lambda m: f'__version__ = "{new}"', INIT.read_text(encoding="utf-8"), count=1), encoding="utf-8")
    LOG.write_text(LOG.read_text(encoding="utf-8").replace("## [Unreleased]", f"## [Unreleased]\n\n## [{new}] - {datetime.date.today().isoformat()}", 1), encoding="utf-8")


def main():
    cmd = sys.argv[1:2]
    if cmd == ["notes"]:
        ver = (sys.argv[2:3] or [current()])[0]; body = section(ver)
        print(body if body else "Release " + ver); return
    if cmd == ["current"]:
        print(current()); return
    if cmd == ["bump"]:
        kind = (sys.argv[2:3] or [""])[0]
        if kind not in ("patch", "minor", "major"): fail("usage: release.py bump patch|minor|major")
        new = bumped(current(), kind)
        if section(new) is not None: fail(f"CHANGELOG already has a section for {new}")
        if not unreleased(): fail("CHANGELOG.md has nothing under [Unreleased]; describe the changes first")
        write_version(new); print(new); return
    if cmd == ["tag"]:
        ver = current()
        if section(ver) is None: fail(f"CHANGELOG has no section for {ver}; merge the release pull request first")
        if out(["git", "status", "--porcelain"]): fail("the working tree is not clean")
        run(["git", "tag", "-a", f"v{ver}", "-m", f"Alf {ver}"])
        if "--push" in sys.argv: run(["git", "push", "origin", f"v{ver}"])
        else: print(f"tagged v{ver}. publish with:  git push origin v{ver}")
        return
    ap = argparse.ArgumentParser(description="Alf release helper")
    ap.add_argument("kind", nargs="?", choices=["patch", "minor", "major"])
    ap.add_argument("--version"); ap.add_argument("--push", action="store_true"); ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--skip-tests", action="store_true"); ap.add_argument("--skip-build", action="store_true")
    a = ap.parse_args()
    if not a.kind and not a.version: ap.error("give patch|minor|major or --version X.Y.Z")
    cur = current(); new = a.version or bumped(cur, a.kind)
    if not VALID.match(new): fail(f"{new!r} is not a valid version (examples: 0.2.0, 1.0.0rc1)")
    if new == cur: fail("the new version equals the current one")
    if section(new) is not None: fail(f"CHANGELOG already has a section for {new}")
    notes_body = unreleased()
    if not notes_body: fail("CHANGELOG.md has nothing under [Unreleased]; describe the changes first")
    print(f"release {cur} -> {new}\n\nchangelog:\n{notes_body}\n")
    if out(["git", "status", "--porcelain"]): fail("the working tree is not clean; commit or stash your changes first")
    if not a.skip_tests: run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", ".", "-v"])
    run([sys.executable, "scripts/fix_missing_names.py", "--check"])          # checks first: a failure leaves nothing changed
    if a.dry_run: print("dry run: nothing was changed"); return
    saved = INIT.read_text(encoding="utf-8"), LOG.read_text(encoding="utf-8")
    write_version(new)
    try:
        if not a.skip_build:
            run(["rm", "-rf", "dist", "build"]); run([sys.executable, "-m", "build"]); run([sys.executable, "-m", "twine", "check", *[str(p.relative_to(ROOT)) for p in sorted((ROOT / "dist").glob("*"))]])
    except SystemExit:
        INIT.write_text(saved[0], encoding="utf-8"); LOG.write_text(saved[1], encoding="utf-8")   # the build failed: undo the version change
        raise
    run(["git", "add", "alf/__init__.py", "CHANGELOG.md"]); run(["git", "commit", "-m", f"Release v{new}"])
    run(["git", "tag", "-a", f"v{new}", "-m", f"Alf {new}"])
    if a.push: run(["git", "push"]); run(["git", "push", "origin", f"v{new}"])
    else: print(f"\ntagged v{new} locally. publish with:  git push && git push origin v{new}")
    

if __name__ == "__main__": main()