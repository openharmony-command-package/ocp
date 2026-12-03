#!/usr/bin/env python3
"""Compile the example community/hello fixture before assembling its bottle."""
import argparse
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from ocp import sdk_path

TARGETS = {
    "arm64-v8a": "aarch64-linux-ohos",
    "x86_64": "x86_64-linux-ohos",
    "armeabi-v7a": "arm-linux-ohos",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--abi", choices=sorted(TARGETS), default="arm64-v8a")
    args = parser.parse_args()
    sdk = sdk_path() / "native"
    out_dir = ROOT / "build/example-tap/hello" / args.abi
    out_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            sdk / "llvm/bin/clang",
            f"--target={TARGETS[args.abi]}",
            f"--sysroot={sdk / 'sysroot'}",
            ROOT / "example/src/hello_tap.c",
            "-O2",
            "-o",
            out_dir / "ocp-hello",
        ],
        check=True,
    )
    print(f"Built {out_dir / 'ocp-hello'}")


if __name__ == "__main__":
    main()
