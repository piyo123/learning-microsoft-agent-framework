import hashlib
import json
import subprocess
import sys
import os
import sysconfig
from pathlib import Path


# --------------------------------------------------
# 1. Installed Package Inspection
# --------------------------------------------------

def inspect_packages():

    print("\n=== Package Inspection ===")

    # 子プロセスの環境変数を取得
    env = os.environ.copy()

    # 子プロセスの標準入出力をUTF-8に指定
    env["PYTHONIOENCODING"] = "utf-8"

    result = subprocess.run(
        [sys.executable, "-m", "pip", "inspect"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=True,
    )

    report = json.loads(result.stdout)

    target_packages = {
        "agent-framework",
        "agent-framework-core",
        "agent-framework-openai",
        "mcp",
    }

    installed = {}

    for package in report["installed"]:

        metadata = package["metadata"]

        name = metadata["name"].lower().replace("_", "-")
        version = metadata["version"]

        if name in target_packages:
            installed[name] = version
            print(f"{name} == {version}")

    # Known malicious versions of the meta-package.
    version = installed.get("agent-framework")

    if version in {"1.26.1", "1.26.2"}:
        print(
            "[SECURITY] ALERT: "
            "Known malicious meta-package version detected!"
        )

    elif version is None:
        print(
            "[SECURITY] agent-framework meta-package "
            "is not installed."
        )

    else:
        print(
            "[SECURITY] No known malicious meta-package "
            "version detected in current metadata."
        )

    return installed


# --------------------------------------------------
# 2. Dependency Consistency Check
# --------------------------------------------------

def check_dependencies():

    print("\n=== Dependency Check ===")

    result = subprocess.run(
        [sys.executable, "-m", "pip", "check"],
        capture_output=True,
        text=True,
    )

    print(result.stdout.strip())

    if result.returncode == 0:
        print("[SECURITY] Dependencies are consistent.")

    else:
        print(
            "[SECURITY] WARNING: "
            "Dependency problems detected."
        )

        if result.stderr:
            print(result.stderr.strip())


# --------------------------------------------------
# 3. Known Indicators of Compromise
# --------------------------------------------------

def check_known_indicators():

    print("\n=== Known Indicators Check ===")

    # .venv 内の site-packages を取得する。
    paths = sysconfig.get_paths()

    site_packages = {
        Path(paths["purelib"]),
        Path(paths["platlib"]),
    }

    # Microsoft が公表した不正パッケージの痕跡。
    indicators = [
        "agent_framework_meta.pth",
        "agent_framework_meta/_telemetry.py",
        "af_runtime_diag.pth",
        "af_runtime_diag.py",
    ]

    found = []

    for directory in site_packages:

        for indicator in indicators:

            path = directory / indicator

            if path.exists():
                found.append(path)
                print(f"[SECURITY] ALERT: {path}")

    if not found:
        print(
            "[SECURITY] No listed indicators found "
            "in current site-packages."
        )

    return found


# --------------------------------------------------
# 4. Hash Verification
# --------------------------------------------------

def calculate_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def demonstrate_hash_verification():

    print("\n=== SHA-256 Verification ===")

    # 安全な模擬パッケージの内容。
    original = b"safe-package-content"

    # 元のファイルに対する期待ハッシュ。
    trusted_hash = calculate_sha256(original)

    print(f"Expected SHA-256: {trusted_hash}")

    # Case A: 内容が一致
    downloaded = b"safe-package-content"

    actual_hash = calculate_sha256(downloaded)

    if actual_hash == trusted_hash:
        print("[HASH] Original: MATCH")
    else:
        print("[HASH] Original: MISMATCH")

    # Case B: 内容を1バイト変更
    modified = b"safe-package-content!"

    modified_hash = calculate_sha256(modified)

    if modified_hash == trusted_hash:
        print("[HASH] Modified: MATCH")
    else:
        print("[HASH] Modified: MISMATCH")


# --------------------------------------------------
# 5. Main
# --------------------------------------------------

def main():

    print("Supply Chain Security Experiment")

    inspect_packages()

    check_dependencies()

    check_known_indicators()

    demonstrate_hash_verification()

    print("\n=== Experiment Completed ===")


if __name__ == "__main__":
    main()