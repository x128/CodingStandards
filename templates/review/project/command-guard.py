"""Protect delivery settings, secrets and published history in Claude tool calls."""
from pathlib import Path
import json
import re
import shlex
import subprocess
import sys

SECRET = re.compile(r"(^|/)(\.env(?!\.example$)(?:\.[\w.-]+)?|\.ssh|\.aws|\.netrc|\.npmrc|"
                    r"credentials\.json|secrets?\.(?:json|ya?ml|env|toml)|[^/]+\.(?:pem|p12|key))(/|$)", re.I)
POLICY = re.compile(r"\.(review/(land\.conf|command-guard\.py)|git/(hooks|config)|"
                    r"claude/settings(\.local)?\.json)")
READ = {"status", "diff", "show", "log", "rev-parse", "ls-files", "ls-remote", "merge-base",
        "describe", "blame", "rev-list", "ls-tree", "show-ref"}


def stop(reason):
    print(reason, file=sys.stderr)
    sys.exit(2)


def git(*args):
    return subprocess.check_output(["git", *args], text=True)


def check(event):
    args = event["tool_input"]
    target = args.get("file_path") or args.get("notebook_path") or args.get("path", "")
    if SECRET.search(target):
        stop("Secret access requires the owner")
    if event["tool_name"] != "Read" and POLICY.search(target):
        stop("Only the owner changes delivery policy")
    command = args.get("command", "")
    if not command:
        return
    # A quoted commit message or PR body is data. Never evaluate its contents.
    if command.startswith(("git commit ", "gh pr ")):
        command = re.sub(r"""(--body|--title|-m|--message) +'[^']*'""", r"\1 text", command)
        command = re.sub(r"""(--body|-m|--message) +"\$\(cat <<\s*'([A-Za-z_]+)'\n(?:(?!\2\n)[^\n]*\n)*\2\n\)["]""",
                         r"\1 text", command)
    for part in re.split(r"[;&|\n]", command):
        if POLICY.search(part) and not re.fullmatch(
                r"(?:cat|head|tail|git (?:diff|status|add)) [\w./ -]+", part.strip()):
            stop("Use Read for delivery settings")
    # A field selected inside jq is not a file.
    paths = re.sub(r"""\bjq +(?:-[a-zA-Z]+ +)*(['"]?)\.[a-zA-Z0-9_.]+\1(?=\s|$)""", "jq", command)
    if any(SECRET.search(word) for word in re.split(r"""[\s'";&|()<>=:]+""", paths)):
        stop("Secret access requires the owner")
    if not re.search(r"(^|[;&|/\s])(git|gh)(\s|$)", command):
        return
    # Block unsafe operations. Leave everything else to Claude's own permission mode.
    lexer = shlex.shlex(command, posix=True, punctuation_chars="();<>|&\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    words = []
    for token in [*lexer, ";"]:
        if re.fullmatch(r"[;&|()<>\n]+", token):
            if words:
                check_command(words)
            words = []
        else:
            words.append(token)


def check_command(words):
    client = Path(words[0]).name
    if client not in ("git", "gh"):
        return
    if any(w.startswith(("--force", "--no-verify", "--mirror", "--admin", "--exec",
                         "--upload-pack", "--receive-pack", "--config-env", "--show-token"))
           for w in words[1:]):
        stop("Privileged flags require the owner")
    if client == "gh":
        if "auth" in words and ("token" in words or "-t" in words):
            stop("Secret access requires the owner")
        return
    while len(words) > 1 and words[1].startswith("-"):
        if words[1] in ("--no-pager", "--literal-pathspecs"):
            del words[1]
        elif words[1] == "-C" and len(words) >= 4 and (
                Path(words[2]).resolve() == Path.cwd().resolve()
                or words[3] in READ):
            del words[1:3]
        else:
            stop("Use the configured repository and Git options")
    if len(words) < 2 or words[2:] in (["-h"], ["--help"]):
        return
    action = words[1]
    if action in READ:
        return
    if action == "config" and not (len(words) == 4 and words[2] == "--get" and words[3] in
            ("standards.issues", "user.name", "user.email")):
        stop("Changing Git configuration or reading credentials requires the owner")
    if action in ("reset", "rebase", "update-ref", "filter-branch", "replace"):
        stop("History changes require the owner")
    if action in ("commit", "merge"):
        config = Path(".review/land.conf").read_text()
        bases = re.findall(r"^BASE_BRANCH=[\"']?([\w./-]+)", config, re.M)
        on_base = git("branch", "--show-current").strip() in ["main", "master", *bases]
        if on_base and (action == "commit" or "--ff-only" not in words):
            stop("Only fast-forward the base branch")
        if any(SECRET.search(path) for path in git("diff", "--cached", "--name-only", "-z").split("\0")):
            stop("Remove staged secrets before committing")
    if action in ("branch", "push", "checkout", "switch", "worktree", "fetch") and any(
            re.fullmatch(r"-[a-zA-Z]*f[a-zA-Z]*", w) for w in words[2:]):
        stop("Force requires the owner")
    if action == "push":
        if any(w.startswith("+") or w in ("--delete", "-d", "--all", "--tags") for w in words[2:]):
            stop("Publish one task branch without rewriting history")
        hook = Path(git("rev-parse", "--git-path", "hooks/pre-push").strip())
        if not hook.is_file() or "Use a pull request for" not in hook.read_text():
            stop("Install the project's pre-push protection first")
        return
    if any(w in ("--amend", "-B", "-C", "-D", "-M", "--detach", "--discard-changes",
                 "--rebase", "-n", "--orphan") or w.startswith("--rebase=") for w in words[2:]):
        stop("History changes require the owner")
    if action == "pull" and "--ff-only" not in words:
        stop("Use --ff-only")


if __name__ == "__main__":
    check(json.load(sys.stdin))
