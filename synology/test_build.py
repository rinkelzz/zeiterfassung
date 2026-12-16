"""Nummer pro Version ab dem Versionscommit. Wiederholungen desselben Stands bleiben gleich."""
import subprocess
import sys


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def build_number(head):
    # Bei PRs den Branch zählen, nicht GitHubs temporären Merge-Commit.
    version = git("log", "-1", "--first-parent", "--format=%H", "-G^__version__ *=", head, "--", "app/__init__.py")
    if not version:
        raise ValueError("Versionscommit fehlt. Vollständige Git-Historie laden.")
    count = 1 + int(git("rev-list", "--count", "--first-parent", version + ".." + head))
    if count >= 100:
        raise ValueError("99 Teststände erreicht. Bitte App-Version erhöhen.")
    return f"{count:04d}"


if __name__ == "__main__":
    print(build_number(sys.argv[1]))
