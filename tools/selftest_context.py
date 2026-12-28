"""Identify a verification environment without keeping its settings in the receipt."""
import hashlib
import os
import platform
import subprocess
import sys


def context():
    versions = [subprocess.check_output([tool, "--version"], text=True).splitlines()[0]
                for tool in ("git", "bash", "jq")]
    # common.sh selects skills by session only without an explicit provider.
    implicit_codex = not os.getenv("EVAL_PROVIDER") and bool(os.getenv("CODEX_THREAD_ID"))
    return repr((platform.platform(), sys.version, versions, implicit_codex, [
        (key, os.getenv(key)) for key in ("PATH", "HOME", "LANG", "LC_ALL", "EVAL_PROVIDER",
                                          "EVAL_FALLBACK", "CLAUDE_CONFIG_DIR")]))


def receipt(key, environment):
    return hashlib.sha256((key + ":" + environment).encode()).hexdigest()


if __name__ == "__main__":
    print(receipt(sys.argv[1], context()))
