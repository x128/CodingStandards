#!/usr/bin/env python3
"""Check or install the Claude permissions for a project that chose full delivery."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import shutil
import runpy
import sys
import tempfile

LIB = Path(__file__).resolve().parent
PROJECT = LIB.parent / "project"
SETTINGS = Path(".claude/settings.json")
GUARD = Path(".review/command-guard.py")


def hook_rule(command, matcher="Bash|Edit|Write|Read|NotebookEdit|Grep|Glob"):
    return {"matcher": matcher,
            "hooks": [{"type": "command", "command": command}]}


# The session may retain these settings while switching to a branch without the guard.
OLD_HOOK = hook_rule('python3 "$CLAUDE_PROJECT_DIR/.review/command-guard.py" || exit 2',
                     "Bash|Edit|Write|Read|NotebookEdit")
HOOK = hook_rule('cd "$CLAUDE_PROJECT_DIR" && guard=.review/command-guard.py && '
                 '{ test -f "$guard" || guard=$(git rev-parse --git-path hooks/delivery-guard.py); } '
                 '&& python3 "$guard" || exit 2')
SIMULATOR = hook_rule('cd "$CLAUDE_PROJECT_DIR" && '
                      'CodingStandards/templates/review/lib/device.sh check-attach || exit 2',
                      "^mcp__Claude_Code_iOS_Simulator__control$")
COMMANDS = ("git status", "git diff", "git log", "git show", "git rev-parse", "git ls-files",
            "git switch", "git checkout", "git mv", "git rm", "git add", "git commit", "git fetch", "git push",
            "git merge", "git pull --ff-only", "git branch", "git remote -v", "git remote get-url",
            "git ls-remote", "git merge-base", "git describe", "git blame",
            "gh pr view", "gh pr list", "gh pr checks", "gh pr create", "gh pr merge",
            "gh pr diff", "gh pr ready", "gh pr edit", "gh pr comment", "gh auth status", "gh repo view",
            "git restore --staged", "git stash list", "git stash show", "git worktree list",
            "git worktree add", "git rev-list", "git ls-tree", "git show-ref", "gh run watch", "gh run rerun --failed",
            "git config --get standards.issues",
            "git config --get user.name", "git config --get user.email", "gh issue view", "gh issue list", "gh run view", "gh run list")

SCRIPTS = ("setup-check", "autotests", "review", "land", "publish", "pr-post", "device", "stop", "number", "standards-issue")
PATHS = (".review/gates.sh", "CodingStandards/update.sh",
         *(f"CodingStandards/templates/review/lib/{name}.sh" for name in SCRIPTS))
READS = tuple(f"git {option} {action}" for option in ("--no-pager", "-C .", "-C CodingStandards")
              for action in ("status", "diff", "log", "show", "rev-parse"))
ROUTINE = READS + COMMANDS + tuple(
    prefix + path for prefix in ("", "./") for path in PATHS)
GRANTS = [f"Bash({name}:*)" for name in ROUTINE]
TEMPLATE = json.loads((PROJECT/"settings.example.json").read_text())["permissions"]
PROTECT = TEMPLATE["ask"]
BROAD = {"Bash(git:*)", "Bash(gh:*)", "Bash(git *)", "Bash(gh *)", "Bash(git)", "Bash(gh)"}
BROAD.update({"Bash(git -C:*)", "Bash(git --no-pager:*)", "Bash(git --literal-pathspecs:*)"})
PRIVILEGED = ("git push --force-with-lease", "git push --force", "git push -f", "git push --mirror", "git push --no-verify",
              "git commit --amend", "git commit --no-verify", "gh pr merge --admin",
              "gh auth status -t", "gh auth status --show-token")
DENIED = ["Bash(adb emu kill:*)", "Bash(adb * emu kill*)", "Bash(xcrun simctl shutdown:*)",
          "Read(**/.env)", "Read(**/.env.local)", "Read(**/*.pem)", "Read(**/*.key)",
          "Read(~/.ssh/**)", "Read(~/.aws/**)", "Read(**/credentials.json)"]


def conflicts(rule):
    if rule in ("Bash", "Bash(*)"):
        return True
    if not rule.startswith("Bash("):
        return False
    pattern = " ".join(rule[5:-1].removesuffix(":*").split())
    if any(pattern == cmd or pattern.startswith(cmd + " ") for cmd in PRIVILEGED):
        return False
    if re.fullmatch(r"git (?:branch -D|push (?:origin )?(?:HEAD:)?(?:refs/heads/)?(?:main|master))", pattern):
        return False
    if pattern.startswith("*"):
        return any(re.fullmatch(re.escape(pattern).replace(r"\*", ".*"), cmd)
                   for cmd in ROUTINE)
    prefix = pattern.split("*")[0].strip()
    return any(cmd == prefix or cmd.startswith(prefix + " ") or prefix.startswith(cmd + " ")
               or ("*" in pattern and cmd.startswith(prefix)) for cmd in ROUTINE)


def load(path, restore=False):
    if path.exists():
        data = json.loads(path.read_text())
    elif restore and subprocess.check_output(["git", "ls-files", "--", str(path)]):
        data = json.loads(subprocess.check_output(["git", "show", f":{path}"]))
    elif restore and not subprocess.run(["git", "cat-file", "-e", f"HEAD:{path}"],
                                        stderr=subprocess.DEVNULL).returncode:
        raise ValueError(f"{path}: preserve staged deletion and resolve it before installation")
    else:
        data = {}
    p = data.get("permissions", {})
    for key in ("ask", "deny", "allow"):
        rules = p.get(key, [])
        if not isinstance(rules, list) or not all(isinstance(r, str) for r in rules):
            raise ValueError(f"{path}: invalid permissions.{key}")
    return data


def write(path, content, mode):
    if path.is_symlink():
        raise ValueError(f"refusing to replace symlink {path}")
    if path.exists() and path.read_bytes() == content:
        if mode & 0o111 and not os.access(path, os.X_OK):
            path.chmod(mode)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        out.write(content)
    tmp = Path(out.name)
    tmp.chmod(mode)
    tmp.replace(path)


def ios_app():
    return "ios" in subprocess.check_output(
        ["bash", "-c", 'LIB_DIR="$1"; . "$1/common.sh" && platforms', "check", str(LIB)],
        text=True).splitlines()


def problems(data, hook, revoked=()):
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home()/".claude")
    for path in (SETTINGS, Path(".claude/settings.local.json"), home/"settings.json"):
        cfg = data if path == SETTINGS else load(path)
        excess = set(cfg.get("permissions", {}).get("allow", [])) & (BROAD | {"Bash", "Bash(*)"})
        if excess:
            yield f"{path}: replace unrestricted allow {sorted(excess)} with delivery grants"
        if cfg.get("permissions", {}).get("defaultMode") == "plan":
            yield f"{path}: permissions.defaultMode=plan prevents delivery"
        if cfg.get("disableAllHooks"):
            yield f"{path}: hooks disabled"
        for key in ("ask", "deny"):
            blocked = [r for r in cfg.get("permissions", {}).get(key, []) if conflicts(r)]
            if blocked:
                more = f" (+{len(blocked) - 4} more)" if len(blocked) > 4 else ""
                yield f"{path}: {key} blocks " + ", ".join(blocked[:4]) + more
    p = data.get("permissions", {})
    for name, rules in (("allow", GRANTS), ("ask", PROTECT), ("deny", DENIED)):
        missing = [r for r in rules if r not in p.get(name, []) and r not in revoked]
        if missing:
            yield f"{SETTINGS}: missing {name} " + ", ".join(missing[:4])
    if SIMULATOR not in data.get("hooks", {}).get("PreToolUse", []) and ios_app():
        yield f"{SETTINGS}: missing simulator lease check"
    if HOOK not in data.get("hooks", {}).get("PreToolUse", []):
        yield f"{SETTINGS}: missing PreToolUse delivery guard"
    if not GUARD.exists() or GUARD.read_bytes() != (PROJECT/GUARD.name).read_bytes():
        yield f"check {GUARD}"
    else:
        check = runpy.run_path(str(PROJECT/GUARD.name))["check"]
        # Commit and merge depend on the active branch and index. Exercise those in selftest.
        for command in READS + COMMANDS + PATHS:
            if command in ("git commit", "git merge"):
                continue
            try:
                check({"tool_name": "Bash", "tool_input": {"command": command}})
            except SystemExit:
                yield f"{GUARD} blocks {command}"
    backup = hook.with_name("delivery-guard.py")
    if not backup.is_file() or backup.read_bytes() != (PROJECT/GUARD.name).read_bytes():
        yield f"missing branch-independent guard at {backup}"
    if not os.access(hook, os.X_OK) or hook.read_bytes() != (LIB/"pre-push").read_bytes():
        yield f"check Git protection at {hook}"


def revoked_grants(data, *prior, updating=False):
    """The first installation sets up delivery. Later repairs restore only device grants."""
    allowed = data.get("permissions", {}).get("allow", [])
    installed = updating or any(rule in (HOOK, OLD_HOOK) for profile in (data, *prior)
                    for rule in profile.get("hooks", {}).get("PreToolUse", []))
    previous = {rule for profile in prior
                for rule in profile.get("permissions", {}).get("allow", [])}
    # A committed removal can leave both HEAD and the index without
    # the delivery hook. Other delivery scripts still identify an upgrade.
    installed |= any("CodingStandards/templates/review/lib/" in rule for rule in previous)
    return {r for r in GRANTS if (installed or r in previous) and r not in allowed
            and not r.endswith("/device.sh:*)")}


def refresh(data, hook, revision):
    """Repair only device rules in a locally changed profile. Never undo staged edits."""
    if subprocess.run(["git", "diff", "--cached", "--quiet", "--", str(SETTINGS)]).returncode:
        raise ValueError(f"{SETTINGS}: preserve staged changes")
    if not SETTINGS.exists():
        raise ValueError(f"{SETTINGS}: missing file, run the ordinary standards update")
    if not any(problems(data, hook)):
        return []
    if revision != "HEAD" and not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", revision):
        raise ValueError("expected a full merged commit ID")
    committed = json.loads(subprocess.check_output(["git", "show", f"{revision}:{SETTINGS}"]))
    if any(problems(committed, hook, revoked_grants(committed))):
        raise ValueError("the committed delivery profile needs an ordinary standards update")
    revoked = revoked_grants(data, committed)
    p = data.setdefault("permissions", {})
    before = json.dumps(data)
    for key, rules in (("allow", GRANTS), ("deny", DENIED)):
        items = p.setdefault(key, [])
        for rule in rules:
            device = rule.endswith("/device.sh:*)") or rule.startswith(("Bash(adb ", "Bash(xcrun "))
            if device and rule not in items:
                items.append(rule)
    if SIMULATOR in committed["hooks"]["PreToolUse"]:
        hooks = data.setdefault("hooks", {}).setdefault("PreToolUse", [])
        if SIMULATOR not in hooks:
            hooks.append(SIMULATOR)
    issues = list(problems(data, hook))
    if json.dumps(data) != before and not list(problems(data, hook, revoked)):
        write(SETTINGS, (json.dumps(data, ensure_ascii=False, indent=2)+"\n").encode(), 0o600)
    return issues


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--install", action="store_true")
    mode.add_argument("--update", action="store_true",
                      help="update the profile without requiring revoked delivery grants")
    mode.add_argument("--refresh", nargs="?", const="HEAD", metavar="MERGED_COMMIT")
    args = parser.parse_args()
    levels = re.findall(r"^[ \t]*LANDING=([^#\n]*)", Path(".review/land.conf").read_text(), re.M)
    if not levels or levels[-1].strip().strip("\"'") != "merge":
        raise ValueError("only for LANDING=merge")
    hook = Path(subprocess.check_output(["git", "rev-parse", "--git-path", "hooks/pre-push"],
                                        text=True).strip())
    data = load(SETTINGS, restore=args.install or args.update)
    if args.install or args.update:
        profiles = []
        for revision in ("HEAD", ""):
            saved = subprocess.run(["git", "show", f"{revision}:{SETTINGS}"], capture_output=True)
            if not saved.returncode:
                profiles.append(json.loads(saved.stdout))
        revoked = revoked_grants(data, *profiles, updating=args.update)
        backup = hook.with_name("delivery-guard.py")
        if backup.exists() and not backup.read_bytes().startswith(b'"""Protect delivery settings,'):
            raise ValueError(f"preserve existing {backup} and review the difference")
        custom = subprocess.run(["git", "config", "--get", "core.hooksPath"], capture_output=True)
        if custom.returncode == 0 and Path.cwd() not in hook.resolve().parents:
            raise ValueError(f"{hook} is shared outside this project. Configure a project-local "
                             "core.hooksPath with your existing hooks before installing.")
        hooks = data.setdefault("hooks", {}).setdefault("PreToolUse", [])
        if GUARD.exists() and GUARD.read_bytes() != (PROJECT/GUARD.name).read_bytes():
            managed = backup.is_file() and backup.read_bytes() == GUARD.read_bytes()
            if OLD_HOOK in hooks and not backup.exists():
                old = subprocess.run(["git", "show", f"HEAD:{GUARD}"], capture_output=True)
                managed = old.returncode == 0 and old.stdout == GUARD.read_bytes()
            if not managed:
                raise ValueError(f"preserve existing {GUARD} and review the difference")
        if hook.exists() and hook.read_bytes() != (LIB/"pre-push").read_bytes():
            prior = hook.with_name("pre-push.before-delivery")
            if hook.is_symlink() or prior.exists() or prior.is_symlink() or not os.access(hook, os.X_OK):
                raise ValueError(f"preserve existing {hook} and review the difference")
            shutil.copy2(hook, prior)
        p = data.setdefault("permissions", {})
        # Only migrate a complete stock list, not an individual restriction set by the owner.
        stock = {r for r in TEMPLATE["deny"] if r.startswith(("Bash(git ", "Bash(gh "))}
        for key in ("ask", "deny"):
            rules = p.get(key, [])
            retained = {r for r in stock if not conflicts(r)}
            if stock.issubset(rules) or (OLD_HOOK in hooks and retained.issubset(rules)):
                p[key] = [r for r in rules if r not in stock]
        if BROAD.intersection(p.get("allow", [])):
            print("Replacing blanket Git and GitHub grants with the commands for delivery.")
        p["allow"] = [r for r in p.get("allow", []) if r not in BROAD]
        for key, rules in (("allow", GRANTS), ("ask", PROTECT), ("deny", DENIED)):
            items = p.setdefault(key, [])
            items.extend(r for r in rules if r not in items and r not in revoked)
        if OLD_HOOK in hooks:
            hooks.remove(OLD_HOOK)
        if HOOK not in hooks:
            hooks.append(HOOK)
        if SIMULATOR not in hooks and ios_app():
            hooks.append(SIMULATOR)
        write(hook, (LIB/"pre-push").read_bytes(), 0o755)
        write(backup, (PROJECT/GUARD.name).read_bytes(), 0o600)
        write(GUARD, (PROJECT/GUARD.name).read_bytes(), 0o644)
        write(SETTINGS, (json.dumps(data, ensure_ascii=False, indent=2)+"\n").encode(), 0o600)
    if args.update and revoked:
        # Only the standards update may finish with deliberate omissions.
        # Ordinary setup and delivery continue to require the complete profile.
        print("Delivery remains restricted. Kept revoked grants out of the profile: "
              + ", ".join(sorted(revoked)))
    issues = (refresh(data, hook, args.refresh) if args.refresh
              else list(problems(data, hook, revoked if args.update else ())))
    if issues:
        print("\n".join(issues))
        if args.install or args.update or args.refresh:
            print("Delivery incomplete. Preserve local restrictions. Repeating installation "
                  "will not restore a locally revoked grant.")
        else:
            print("Run python3 CodingStandards/templates/review/lib/permissions.py --install "
                  "to repair the stock profile. Preserve local restrictions and protected rules.")
        return 3
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, AttributeError, subprocess.CalledProcessError) as error:
        sys.exit(f"Cannot verify delivery permissions: {error}")
