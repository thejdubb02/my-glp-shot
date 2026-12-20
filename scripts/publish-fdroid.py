#!/usr/bin/env python3
"""Publish a signed My GLP Shot Android release to our F-Droid repo.

    python3 scripts/publish-fdroid.py            # build, sign-check, index, rsync to vps1
    python3 scripts/publish-fdroid.py --dry-run  # build and sign-check only

Run by hand only. Bump the version everywhere (package.json, data.js, sw.js,
android/app/build.gradle) before each publish: Android will not offer an update
for an equal or lower versionCode. The keystore, its password and the F-Droid
tree live in /root/.myglpshot-android on the devbox, never in the repo or on
vps1. Never prints a password. Modeled on relay/android/tools/publish.py.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANDROID = ROOT / "android"
GRADLE = ANDROID / "app" / "build.gradle"
APK_BUILT = ANDROID / "app" / "build" / "outputs" / "apk" / "release" / "app-release.apk"
ICON_SRC = ANDROID / "app" / "src" / "main" / "res" / "mipmap-xxxhdpi" / "ic_launcher.png"

FDROID = Path("/root/.myglpshot-android/fdroid")
FDROID_BIN = "/root/.cache/clique-fdroid/bin/fdroid"  # /usr/bin/fdroid 2.2.1 cannot parse modern APKs
BUILD_TOOLS = "/opt/android-sdk/build-tools/35.0.0"

PACKAGE = "com.myglpshot.app"
RELEASE_CERT_SHA256 = "f95697c3721b6442cec5928d9408f9ca90c72221c599ba7b33a70f4904803675"
REPO_URL = "https://fdroid.useclique.dev/myglpshot/repo"
REMOTE_DIR = "/var/www/fdroid/myglpshot"


def die(message: str) -> None:
    sys.exit(message)


def run(argv: list[str], cwd: Path, capture: bool = False) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, ANDROID_HOME="/opt/android-sdk",
               PATH=BUILD_TOOLS + os.pathsep + os.environ.get("PATH", ""))
    env.setdefault("JAVA_HOME", "/usr/lib/jvm/java-21-openjdk-amd64")
    return subprocess.run(argv, cwd=cwd, env=env, text=True, capture_output=capture, check=False)


def must(argv: list[str], cwd: Path, what: str) -> None:
    if run(argv, cwd).returncode != 0:
        die(f"{what} failed.")


def version_codes(index: dict) -> set[int]:
    versions = index.get("packages", {}).get(PACKAGE, {}).get("versions", {})
    return {int(v["manifest"]["versionCode"]) for v in versions.values()}


def highest_version_code(index: dict) -> int:
    return max(version_codes(index), default=0)


def live_index() -> dict:
    req = urllib.request.Request(f"{REPO_URL}/index-v2.json", headers={"User-Agent": "myglpshot-publish"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=30))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {}  # first publish: nothing live yet
        raise


def require_release_cert(apk: Path) -> None:
    out = run(["apksigner", "verify", "--print-certs", str(apk)], ROOT, capture=True)
    cert = re.search(r"Signer #1 certificate SHA-256 digest:\s*([0-9a-f]{64})", out.stdout or "")
    if out.returncode != 0 or not cert or cert.group(1) != RELEASE_CERT_SHA256:
        die(f"{apk} is not signed with the release key. A wrongly signed APK in the repo "
            "forces every phone to uninstall. Check /root/.myglpshot-android/signing.properties.")


def sync_to_vps1() -> None:
    # Trailing slashes matter: --delete must stay inside myglpshot/, beside relay/ and repo/.
    must(["ssh", "vps1", f"mkdir -p {REMOTE_DIR}/repo {REMOTE_DIR}/archive"], ROOT, "remote mkdir")
    syncs = [["rsync", "-a", "--delete", f"{FDROID / n}/", f"vps1:{REMOTE_DIR}/{n}/"] for n in ("repo", "archive")]
    # Dry-run both first: never let --delete remove a live APK the local tree lacks.
    for sync in syncs:
        trial = run(sync[:1] + ["--dry-run", "--itemize-changes"] + sync[1:], ROOT, capture=True)
        doomed = [ln for ln in (trial.stdout or "").splitlines() if ln.startswith("*deleting") and ln.endswith(".apk")]
        if trial.returncode != 0 or doomed:
            die(f"Refusing {sync[-1]}: rsync would delete live APKs {doomed} (or the dry run failed). Restore them locally first.")
    for sync in syncs:
        must(sync, ROOT, f"rsync to {sync[-1]}")
    must(["ssh", "vps1", f"chown -R www-data:www-data {REMOTE_DIR}"], ROOT, "remote chown")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="build and check the signature only")
    args = ap.parse_args()

    code = int(re.search(r"^\s*versionCode\s+(\d+)\s*$", GRADLE.read_text(), re.M).group(1))
    index_file = FDROID / "repo" / "index-v2.json"
    local = highest_version_code(json.loads(index_file.read_text())) if index_file.exists() else 0
    # The live repo counts too: rsync --delete would remove any release that is only there.
    live = version_codes(live_index())
    highest = max(local, *live, 0)
    dirty = run(["git", "status", "--porcelain"], ROOT, capture=True).stdout.strip()
    problems = []
    if dirty:
        problems.append("working tree is dirty: commit first so the APK traces back to a commit")
    if code <= highest:
        problems.append(f"versionCode {code} is not greater than {highest} already in the repo: bump the version")
    if problems and not args.dry_run:
        die("Refusing to publish: " + "; ".join(problems))
    for p in problems:
        print("dry-run: " + p)

    must(["npm", "run", "-s", "sync:android"], ROOT, "npm run sync:android")
    must(["./gradlew", "-q", "assembleRelease"], ANDROID, "gradle assembleRelease")
    require_release_cert(APK_BUILT)
    print(f"signed with release key ({RELEASE_CERT_SHA256[:12]}), versionCode {code}")
    if args.dry_run:
        return 0

    shutil.copy2(APK_BUILT, FDROID / "repo" / f"{PACKAGE}_{code}.apk")
    for apk in [*FDROID.glob("repo/*.apk"), *FDROID.glob("archive/*.apk")]:
        require_release_cert(apk)  # everything rsynced must carry the release key
    # config.yml repo_icon is read from the F-Droid tree's top folder; fdroid copies it into repo/icons/.
    shutil.copy2(ICON_SRC, FDROID / "icon.png")
    must([FDROID_BIN, "update"], FDROID, "fdroid update")
    sync_to_vps1()

    live = highest_version_code(live_index())
    if live < code:
        die(f"Live index serves versionCode {live}, not {code}.")
    print(f"published versionCode {code}: {REPO_URL}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
