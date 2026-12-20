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
    have = {int(m.group(1)) for a in FDROID.glob("*/*.apk") if (m := re.search(r"_(\d+)\.apk$", a.name))}
    missing = sorted(live - have)
    dirty = run(["git", "status", "--porcelain"], ROOT, capture=True).stdout.strip()
    problems = []
    if dirty:
        problems.append("working tree is dirty: commit first so the APK traces back to a commit")
    if code <= highest:
        problems.append(f"versionCode {code} is not greater than {highest} already in the repo: bump the version")
    if missing:
        problems.append(f"live repo has versionCodes {missing} with no APK in {FDROID}: restore them or rsync would delete them")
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
    shutil.copy2(ICON_SRC, FDROID / "repo" / "icons" / "icon.png")
    for apk in [*FDROID.glob("repo/*.apk"), *FDROID.glob("archive/*.apk")]:
        require_release_cert(apk)  # everything rsynced must carry the release key
    must([FDROID_BIN, "update"], FDROID, "fdroid update")
    # Trailing slashes matter: --delete must stay inside myglpshot/, beside relay/ and repo/.
    must(["ssh", "vps1", f"mkdir -p {REMOTE_DIR}/repo {REMOTE_DIR}/archive"], ROOT, "remote mkdir")
    for name in ("repo", "archive"):
        must(["rsync", "-a", "--delete", f"{FDROID / name}/", f"vps1:{REMOTE_DIR}/{name}/"], ROOT, f"rsync {name}")
    must(["ssh", "vps1", f"chown -R www-data:www-data {REMOTE_DIR}"], ROOT, "remote chown")

    live = highest_version_code(live_index())
    if live < code:
        die(f"Live index serves versionCode {live}, not {code}.")
    print(f"published versionCode {code}: {REPO_URL}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
