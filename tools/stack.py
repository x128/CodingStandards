"""One ordered check of trusted local changes. Only merge.sh lands a PR."""
import contextlib
import hashlib
import json
import os
import platform
import time
from pathlib import Path
import subprocess
import sys
import tempfile
from preflight import early

ROOT = Path(__file__).resolve().parents[1]


def output(*args):
    return subprocess.check_output(args, cwd=ROOT, text=True).strip()


def require(ok, why):
    if not ok:
        raise SystemExit(why)


def rev(name):
    return output("git", "rev-parse", "--verify", "--end-of-options", name)


def tree(name):
    return rev(name + "^{tree}")


@contextlib.contextmanager
def checkout(parent, name, commit):
    root = parent / name / "CodingStandards"
    root.parent.mkdir()
    subprocess.run(["git", "worktree", "add", "-q", "--detach", root, commit], cwd=ROOT, check=True)
    try:
        yield root
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", root], cwd=ROOT, check=True)


def receipt(common, previous, head):
    folder = common / "unseen"
    name = tree(head)
    lines = (folder / name).read_text().splitlines()
    require(len(lines) == 2 and lines[0].strip() and lines[1] in ("provider=claude", "provider=codex")
            and (folder / lines[1].split("=")[1] / name).read_text().splitlines() == lines,
            f"{head}: missing or incomplete independent comparison")
    task = hashlib.sha256(Path(lines[0]).read_text().encode()).hexdigest()
    require(json.loads((folder / "steps" / name).read_text()) ==
            dict(base=tree(previous), tree=name, receipt=(folder / name).read_text(), task=task),
            f"{head}: comparison inputs changed")
    return task


def verify(base, heads, land):
    common = (ROOT / output("git", "rev-parse", "--git-common-dir")).resolve()
    steps = [base, *heads]
    for previous, head in zip(steps, heads):
        require(tree(previous) != tree(head) and rev(head) == head, f"Empty or unpinned step {head}")
        subprocess.run(["git", "merge-base", "--is-ancestor", previous, head], cwd=ROOT, check=True)
    if land:
        require(receipt(common, base, heads[0]) != receipt(common, heads[0], heads[1]), "Compare both tasks independently")
    with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
        copies = [stack.enter_context(checkout(Path(tmp), str(i+1), h)) for i, h in enumerate(heads)]
        require(all([early(root) for root in copies]), "Repair the named step before integration")
        # Each runner checks the actual group contents and environment, even on a warm run.
        pending = common / "stack-pending"
        failed = pending.read_text() if pending.is_file() else ""
        for index in sorted(range(len(heads)), key=lambda i: str(i) != failed):
            head, root = heads[index], copies[index]
            pending.write_text(str(index))
            print("Checking", head, flush=True)
            subprocess.run([root / "templates/review/lib/selftest.sh"], cwd=root, check=True)
            require(rev(head + "^{tree}") == output("git", "-C", root, "write-tree")
                    and not output("git", "-C", root, "status", "--porcelain"), "Test changed its checkout")
            pending.unlink(missing_ok=True)


def gate(head, result):
    """Reuse only a complete base-owned full gate for these two trees and this result."""
    inputs = [tree("HEAD"), tree(head), Path(result).read_text(), platform.platform(), sys.version,
              [output(tool, "--version").splitlines()[0] for tool in ("git", "bash", "jq")],
              [os.getenv(key) for key in ("PATH", "HOME", "LANG", "LC_ALL", "EVAL_PROVIDER",
                                           "EVAL_FALLBACK", "CLAUDE_CONFIG_DIR")]]
    digest = hashlib.sha256(json.dumps(inputs).encode()).hexdigest()
    folder = ROOT / output("git", "rev-parse", "--git-common-dir") / "stack-gates"
    folder.mkdir(exist_ok=True)
    record = folder / digest
    require(not output("git", "status", "--porcelain"), "Check from a clean base")
    if record.is_file() and record.read_bytes() == digest.encode():
        print(f"{head}: identical integration passed earlier")
        return
    with tempfile.TemporaryDirectory() as tmp:
        archive = subprocess.check_output(["git", "archive", head], cwd=ROOT)
        subprocess.run(["tar", "xf", "-", "-C", tmp], input=archive, check=True)
        subprocess.run([sys.executable, "tools/whole-way.py", "--gate", tmp, "--result", result],
                       cwd=ROOT, check=True)
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as out:
        out.write(digest.encode())
    os.replace(out.name, record)


def pull(number, head, branch, previous=None, expected_checks=False):
    fields = "headRefName,headRefOid,baseRefName,isCrossRepository,isDraft,state"
    fields += ",statusCheckRollup"
    for attempt in range(61):
        info = json.loads(output("gh", "pr", "view", number, "--json", fields))
        if previous and info["headRefOid"] == previous:
            time.sleep(2)
            continue
        require(info["headRefOid"] == head, f"PR {number} moved")
        checks = info["statusCheckRollup"]
        states = [item.get("conclusion") or item.get("state") or item.get("status") for item in checks]
        pending = set(states) - {"SUCCESS", "NEUTRAL", "SKIPPED"}
        require(pending <= {"EXPECTED", "QUEUED", "IN_PROGRESS", "PENDING", "WAITING", "REQUESTED"},
                f"PR {number}: failed checks {pending}")
        if not pending and (checks or not expected_checks):
            break
        time.sleep(5)
    else:
        raise SystemExit(f"PR {number}: waiting for the checked head and its checks")
    require(info["state"] == "OPEN" and not info["isDraft"] and not info["isCrossRepository"]
            and info["headRefOid"] == head and info["baseRefName"] == branch
            and info["headRefName"] != branch, f"PR {number} changed or not ready")
    return info["headRefName"], bool(checks)


def tip(url, branch):
    return output("git", "ls-remote", "--exit-code", url, "refs/heads/" + branch).split()[0]


def land(root, base, head, branch, name, step):
    subprocess.run([root / "tools/merge.sh", *step], cwd=root, check=True,
                   env=dict(os.environ, STACK_BASE=base, STACK_HEAD=head,
                            STACK_BRANCH=branch, STACK_NAME=name))


def native_stack(repo, number):
    found = json.loads(output("gh", "api", f"repos/{repo}/stacks?pull_request={number}"))
    current = [item["number"] for item in found if item["open"]]
    require(len(current) <= 1, "Ambiguous stack membership")
    return current[0] if current else None


def merge_pr(number, head, base, repo, target=None):
    """Submit only the verified bottom step. GitHub would include every open predecessor."""
    def api(path, *args):
        return json.loads(output("gh", "api", f"repos/{repo}/{path}", *args))

    path = f"pulls/{number}"
    pr = api(path)
    require(str(pr["number"]) == number and pr["head"]["sha"] == head
            and (target is None or pr["base"]["ref"] == target), "PR changed")
    if pr["merged"]:
        return  # merge.sh still checks the exact parent and tree before closing the issue.
    require(pr["state"] == "open" and not pr["draft"] and pr["base"]["sha"] == base,
            "PR is not ready or its base moved")
    key = hashlib.sha256(f"{repo}/{number}".encode()).hexdigest()
    folder = ROOT / output("git", "rev-parse", "--git-common-dir") / "stack-merges"
    folder.mkdir(exist_ok=True)
    record = folder / key
    endpoint = path + "/merge-async"
    if record.exists():
        # A previous PUT can still be active even when the stack has disappeared.
        fields = record.read_text().splitlines()
        require(len(fields) == 3 and fields[:2] == [head, base],
                f"Unknown merge outcome. Reconcile PR {number} and {record} before retrying.")
        request = fields[2]
        reply = {"status": "pending"}
    else:
        stack = native_stack(repo, number)
        if stack is None:
            subprocess.run(["gh", "pr", "merge", number, "--repo", repo, "--squash",
                            "--match-head-commit", head], cwd=ROOT, check=True)
            return
        require(pr["head"]["repo"]["full_name"] == repo, "Unexpected stack fork")
        chain = api(f"stacks/{stack}")
        opened = [p for p in chain["pull_requests"] if p["state"] == "open"]
        require(chain["open"] and opened and str(opened[0]["number"]) == number
                and sum(str(p["number"]) == number for p in opened) == 1
                and opened[0]["head"]["sha"] == head and opened[0]["base"]["sha"] == base
                and chain["base"]["ref"] == pr["base"]["ref"], "Check the bottom of the stack first")
        record.touch(exist_ok=False)
        try:
            result = subprocess.run(["gh", "api", f"repos/{repo}/{endpoint}", "--method", "PUT",
                                     "-f", "sha=" + head, "-f", "merge_method=squash", "-F",
                                     "bypass_rules=false"], cwd=ROOT, text=True, capture_output=True)
            if result.returncode:
                if any(f"(HTTP {code})" in result.stderr for code in (400, 403, 404, 422)):
                    record.unlink()
                    raise SystemExit(result.stderr.strip())
                result.check_returncode()
            reply = json.loads(result.stdout)
        except (OSError, ValueError, subprocess.CalledProcessError):
            reply = None
        if reply is not None and reply["status"] == "pending":
            details = reply["details"]
            require(details["expected_head_sha"] == head, "Unexpected merge target")
            request = details["uuid"]
            record.write_text(f"{head}\n{base}\n{request}\n")
    if reply is not None:
        if reply["status"] == "pending":
            for attempt in range(60):
                time.sleep(2)
                reply = api(endpoint + "/" + request)
                if reply["status"] != "pending":
                    break
        if reply["status"] == "failed":
            record.unlink(missing_ok=True)
        require(reply["status"] == "merged", f"Check merge status before retrying: {reply}")
    final = api(path)
    require(final["merged"] and final["head"]["sha"] == head,
            f"Merge unconfirmed. Reconcile PR {number} and {record} before retrying.")


def retargeted(url, number, branch, name, old, merged, checks):
    """Accept a host rewrite only after rechecking the new commit and all its checks."""
    for attempt in range(30):
        info = json.loads(output("gh", "pr", "view", number, "--json", "headRefOid,baseRefName"))
        new = info["headRefOid"]
        if new != old and info["baseRefName"] == branch:
            subprocess.run(["git", "fetch", "-q", url, new], cwd=ROOT, check=True)
            require(output("git", "merge-base", merged, new) == merged and tree(new) == tree(old),
                    "The retargeted PR does not match the reviewed change")
            require(pull(number, new, branch, expected_checks=checks)[0] == name, "Branch changed")
            return new
        time.sleep(2)
    return None


def link(numbers):
    require(len(numbers) >= 2 and len(set(numbers)) == len(numbers)
            and all(n.isascii() and n.isdecimal() and not n.startswith("0") for n in numbers),
            "Give distinct PR numbers from bottom to top")
    repo = output("gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner")

    def get(path, *args):
        return json.loads(output("gh", "api", f"repos/{repo}/{path}", *args))

    def identity(pr):
        return pr["number"], pr["base"]["ref"], pr["head"]["ref"], pr["head"]["sha"]

    pulls = [get("pulls/" + n) for n in numbers]
    expected = [identity(pr) for pr in pulls]
    require(all(pr["state"] == "open" and pr["head"]["repo"]["full_name"] == repo
                and str(pr["number"]) == n for n, pr in zip(numbers, pulls)), "Expected local open PRs")
    branches = [expected[0][1], *(p[2] for p in expected)]
    require(len(set(branches)) == len(branches) and branches[:-1] == [p[1] for p in expected],
            "Each PR must target its predecessor's branch")

    def membership():
        found = [s for n in numbers for s in get("stacks?pull_request=" + n) if s["open"]]
        if not found:
            return None, 0
        stack = found[0]["number"]
        require(all(s["number"] == stack for s in found), "PRs belong to different stacks")
        current = get(f"stacks/{stack}")
        members = [identity(p) for p in current["pull_requests"] if p["state"] == "open"]
        require(current["open"] and members and members == expected[:len(members)],
                "Stack order or commits changed. Inspect the complete chain.")
        return stack, len(members)

    stack, count = membership()
    if count < len(numbers):
        path = f"stacks/{stack}/add" if stack else "stacks"
        fields = [arg for n in numbers[count:] for arg in ("-F", "pull_requests[]=" + n)]
        created = get(path, "--method", "POST", *fields)
        stack, count = membership()
        require(stack == created["number"] and count == len(numbers), "Stack not confirmed")
    print(f"https://github.com/{repo}/stack/{stack}")


def main(mode, *args):
    if mode == "--link-stack":
        return link(args)
    base = rev("HEAD")
    if mode == "--gate" and len(args) == 2:
        return gate(*args)
    if mode == "--check-stack" and len(args) in (1, 2):
        verify(base, [rev(arg + "^{commit}") for arg in args], False)
        return
    require(mode == "--stack" and len(args) == 8,
            "usage: merge.sh --check-stack rev [rev] | --stack PR SHA ISSUE RESULT PR SHA ISSUE RESULT")
    p, a, i, f, q, b, j, g = args
    require(all(x.isdecimal() and x == str(int(x)) for x in (p, q, i, j))
            and p != q and i != j and not Path(f).samefile(g)
            and all(Path(x).read_text().strip() for x in (f, g)), "Expected two distinct steps")
    branch = output("git", "symbolic-ref", "--short", "HEAD")
    url = output("gh", "repo", "view", "--json", "url", "-q", ".url")
    require(not output("git", "status", "--porcelain") and tip(url, branch) == base, "Update the base")
    first, _ = pull(p, a, branch)
    target = output("gh", "pr", "view", q, "--json", "baseRefName", "-q", ".baseRefName")
    require(target in (branch, first), "Unexpected parent branch")
    second, checks = pull(q, b, target)
    require(first != second, "Expected distinct branches")
    verify(base, [a, b], True)
    gate(a, f)
    with tempfile.TemporaryDirectory() as tmp, checkout(Path(tmp), "first", a) as root:
        subprocess.run([sys.executable, "-B", root / "tools/stack.py", "--gate", b, Path(g).resolve()],
                       cwd=root, check=True)
    name, seen = pull(q, b, target, expected_checks=checks)
    require(pull(p, a, branch)[0] == first and name == second, "Branches changed")
    checks = checks or seen
    repo = output("gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner")
    native = native_stack(repo, q)
    land(ROOT, base, a, branch, first, (p, i, Path(f).resolve()))
    merged = output("gh", "pr", "view", p, "--json", "mergeCommit", "-q", ".mergeCommit.oid")
    require(tip(url, branch) == merged and rev(merged + "^") == base and tree(merged) == tree(a),
            "First PR merged. Recheck the second against the new base")
    if native is not None:
        joined = retargeted(url, q, branch, second, b, merged, checks)
        require(joined, "Wait for GitHub to finish updating the remaining stack")
        with tempfile.TemporaryDirectory() as tmp, checkout(Path(tmp), "base", merged) as root:
            land(root, merged, joined, branch, second, (q, j, Path(g).resolve()))
        return
    if target == first and output("gh", "pr", "view", q, "--json", "baseRefName",
                                  "-q", ".baseRefName") == first:
        name, seen = pull(q, b, first, expected_checks=checks)
        require(name == second, "Second PR changed")
        checks = checks or seen
        output("gh", "pr", "edit", q, "--base", branch)
    name, base_checks = pull(q, b, branch)
    require(name == second, "Second PR changed")
    checks = checks or base_checks
    # Integrate the squash without rewriting the reviewed branch or accepting a different tree.
    # The first tree is exactly the squash tree, even when both changes edit one line.
    joined = output("git", "commit-tree", tree(b), "-p", b, "-p", merged, "-m", "Integrate " + branch)
    require(tip(url, second) == b and tip(url, branch) == merged, "Branches moved")
    subprocess.run(["git", "push", url, joined + ":refs/heads/" + second], cwd=ROOT, check=True)
    require(pull(q, joined, branch, b, checks)[0] == second, "Second branch changed")
    with tempfile.TemporaryDirectory() as tmp, checkout(Path(tmp), "base", merged) as root:
        land(root, merged, joined, branch, second, (q, j, Path(g).resolve()))


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Stack stopped: {error}")
