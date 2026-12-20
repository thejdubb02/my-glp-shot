#!/usr/bin/env python3
"""Build a signed My GLP Shot Android release and publish it to WSG Apps.

    python3 scripts/publish-fdroid.py            # build, sign-check, hand to WSG Apps
    python3 scripts/publish-fdroid.py --dry-run  # build and sign-check only

Run by hand only. Bump the version everywhere (package.json, data.js, sw.js,
android/app/build.gradle) before each publish: Android will not offer an update
for an equal or lower versionCode. WSG Apps is the one hidden F-Droid repo for
every test app (devbox#153); its publisher on the devbox checks the version,
the pinned signing key, indexes and syncs. The release keystore lives in
/root/.myglpshot-android on the devbox, never in the repo or on vps1.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANDROID = ROOT / "android"
GRADLE = ANDROID / "app" / "build.gradle"
APK_BUILT = ANDROID / "app" / "build" / "outputs" / "apk" / "release" / "app-release.apk"

BUILD_TOOLS = "/opt/android-sdk/build-tools/35.0.0"
PUBLISHER = Path("/root/platform/devbox/tools/wsg_apps_publish.py")

PACKAGE = "com.myglpshot.app"
RELEASE_CERT_SHA256 = "f95697c3721b6442cec5928d9408f9ca90c72221c599ba7b33a70f4904803675"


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


def require_release_cert(apk: Path) -> None:
    out = run(["apksigner", "verify", "--print-certs", str(apk)], ROOT, capture=True)
    cert = re.search(r"Signer #1 certificate SHA-256 digest:\s*([0-9a-f]{64})", out.stdout or "")
    if out.returncode != 0 or not cert or cert.group(1) != RELEASE_CERT_SHA256:
        die(f"{apk} is not signed with the release key. A wrongly signed APK in the repo "
            "forces every phone to uninstall. Check /root/.myglpshot-android/signing.properties.")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("--dry-run", action="store_true", help="build and check the signature only")
    args = ap.parse_args()

    if not PUBLISHER.exists():
        die(f"WSG Apps publisher not found at {PUBLISHER} (devbox#153).")
    dirty = run(["git", "status", "--porcelain"], ROOT, capture=True).stdout.strip()
    if dirty and not args.dry_run:
        die("Refusing to publish: working tree is dirty: commit first so the APK traces back to a commit")

    must(["npm", "run", "-s", "sync:android"], ROOT, "npm run sync:android")
    must(["./gradlew", "-q", "assembleRelease"], ANDROID, "gradle assembleRelease")
    require_release_cert(APK_BUILT)
    print(f"signed with release key ({RELEASE_CERT_SHA256[:12]})")
    # The publisher refuses a versionCode not above what WSG Apps already serves.
    must([sys.executable, str(PUBLISHER), str(APK_BUILT), *(["--dry-run"] if args.dry_run else [])], ROOT, "WSG Apps publish")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
