"""Inspect signing requirements and argv templates. Never execute signing commands."""

import argparse
import json
import os
import re

TARGETS = ("windows-x64", "macos-arm64", "macos-x64")


def signing_plan(target, env):
    if target not in TARGETS:
        raise ValueError("unsupported target")
    missing = []
    if target == "windows-x64":
        if not re.fullmatch("[0-9a-fA-F]{40}", env.get("WINDOWS_CERT_SHA1", "")):
            missing.append("WINDOWS_CERT_SHA1")
        if not re.fullmatch(r"https?://[^\s]+", env.get("WINDOWS_TIMESTAMP_URL", "")):
            missing.append("WINDOWS_TIMESTAMP_URL")
        commands = [
            [
                "signtool",
                "sign",
                "/sha1",
                "<WINDOWS_CERT_SHA1>",
                "/fd",
                "SHA256",
                "/tr",
                "<WINDOWS_TIMESTAMP_URL>",
                "/td",
                "SHA256",
                "<owned-exe-or-dll>",
            ],
            ["signtool", "verify", "/pa", "/all", "/tw", "<owned-exe-or-dll>"],
        ]
    else:
        if not re.fullmatch(
            r"Developer ID Application: .+ \([A-Z0-9]{10}\)", env.get("APPLE_IDENTITY", "")
        ):
            missing.append("APPLE_IDENTITY")
        if not env.get("APPLE_NOTARY_PROFILE", "").strip():
            missing.append("APPLE_NOTARY_PROFILE")
        sign = ["codesign", "--sign", "<APPLE_IDENTITY>", "--timestamp"]
        commands = [
            [*sign, "--options", "runtime", item]
            for item in ("<nested-code-inside-out>", "<sidecar>", "<app>")
        ] + [
            [*sign, "<dmg>"],
            [
                "xcrun",
                "notarytool",
                "submit",
                "<dmg>",
                "--keychain-profile",
                "<APPLE_NOTARY_PROFILE>",
                "--wait",
                "--output-format",
                "json",
            ],
            ["xcrun", "stapler", "staple", "<dmg>"],
            ["xcrun", "stapler", "validate", "<dmg>"],
            ["codesign", "--verify", "--strict", "<dmg>"],
            ["codesign", "--verify", "--deep", "--strict", "<mounted-app>"],
            ["spctl", "--assess", "--type", "execute", "<mounted-app>"],
        ]
    return {"target": target, "missing": missing, "commands": commands, "verified": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=TARGETS, required=True)
    args = parser.parse_args()
    plan = signing_plan(args.target, os.environ)
    print(json.dumps(plan, indent=2))
    # Presence checks cannot establish certificate trust or notarization.
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
