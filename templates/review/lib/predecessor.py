"""Resolve a declared PR dependency separately from the protected project destination."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


def require(test, reason):
    if not test:
        raise ValueError(reason)


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def ancestor(old, new):
    return subprocess.run(["git", "merge-base", "--is-ancestor", old, new]).returncode == 0


def integration(parent, head, destination, tip):
    """Exclude exactly the pinned side of a proven squash, never a matching task name."""
    if ancestor(head, tip):
        # The exact commits reached the destination, possibly through another PR.
        return ""
    require(parent["merged"] is True and parent["base"]["ref"] == destination,
            "Predecessor closed without merging into this destination")
    merged = parent["merge_commit_sha"]
    require(re.fullmatch("[0-9a-f]{40}", merged) and ancestor(merged, tip),
            "Predecessor integration missing from destination")
    previous = run("git", "show", "-s", "--format=%P", merged).split()
    require(len(previous) == 1, "Expected a squash commit")
    assembled = run("git", "merge-tree", "--write-tree", previous[0], head)
    require(assembled == run("git", "rev-parse", merged + "^{tree}"),
            "Squash tree differs from the verified integration")
    require(ancestor(merged, "HEAD"),
            "Integrate the destination into the child without rewriting history, then retest")
    return head


def identity(pr):
    return pr["number"], pr["base"]["ref"], pr["head"]["ref"], pr["head"]["sha"]


def register(api, chain):
    expected = list(map(identity, chain))

    def membership():
        found = {item["number"] for number, *_ in expected
                 for item in api(f"stacks?pull_request={number}") if item["open"]}
        if not found:
            return None, 0
        require(len(found) == 1, "Different native stacks")
        stack = found.pop()
        current = api(f"stacks/{stack}")
        members = [identity(p) for p in current["pull_requests"] if p["state"] == "open"]
        require(current["open"] and members and members[:len(expected)] == expected[:len(members)],
                "Unexpected stack order or changed heads")
        return stack, len(members)

    stack, count = membership()
    if count < len(expected):
        path = f"stacks/{stack}/add" if stack else "stacks"
        fields = [arg for number, *_ in expected[count:] for arg in ("-F", f"pull_requests[]={number}")]
        created = api(path, "--method", "POST", *fields)
        stack, count = membership()
        require(stack == created["number"] and count >= len(expected), "Stack not confirmed")
    print(f"Confirmed stack {stack}", file=sys.stderr)


def resolve(repo, remote, destination, branch, task, file, mode, url=""):
    require(re.fullmatch(r"[a-zA-Z0-9._-]+", task) and branch == "task/" + task,
            "Expected the child's own task branch")
    record = Path(".review/runs/.dependencies") / (task + ".json")
    saved = json.loads(record.read_text()) if record.exists() else {}
    parent = json.loads(Path(file).read_text()).get("predecessor") if file else saved["parent"]
    host, name = (repo.split("/", 1) if repo.count("/") == 2 else ("", repo))
    owner = name.split("/")[0]

    def api(path, *args):
        extra = ["--hostname", host] if host else []
        return json.loads(run("gh", "api", f"repos/{name}/{path}", *extra, *args))

    def lookup(ref, status):
        items = api(f"pulls?head={owner}:{ref}&state={status}&per_page=100")
        require(len(items) < 100 and sum(p["state"] == "open" for p in items) <= 1,
                "Ambiguous task PR history")
        return next((p for p in items if p["state"] == "open"), items[0] if items else None)

    def check(pr, ref):
        require(pr["head"]["repo"]["full_name"].lower() == name.lower()
                and pr["base"]["repo"]["full_name"].lower() == name.lower()
                and pr["head"]["ref"] == ref, "Unexpected PR repository or branch")

    def fetch(ref):
        tracking = f"refs/remotes/{remote}/{ref}"
        run("git", "fetch", "-q", remote, f"+refs/heads/{ref}:{tracking}")
        return run("git", "rev-parse", tracking)

    if saved:
        require((saved["repo"], saved["destination"], saved["branch"]) == (repo, destination, branch),
                "Dependency record belongs to another checkout")
    if mode == "offline":
        require(saved and parent == saved["parent"] and saved["target"] in
                (destination, "task/" + parent["task"]) and ancestor(parent["head"], "HEAD")
                and run("git", "rev-parse", f"refs/remotes/{remote}/{saved['target']}") == saved["tip"],
                "No verified local target for this dependency")
        print(json.dumps(saved))
        return

    child = lookup(branch, "all")
    if child:
        check(child, branch)
        if child["state"] != "open":
            previous = child["number"]
            child = api(f"pulls/{previous}")
            check(child, branch)
            require(child["number"] == previous, "Unexpected child PR")
            if child["state"] == "closed" and not child["merged"]:
                print(json.dumps(dict(closed=child["html_url"])))
                return
    retired = saved
    if "number" in saved and (not child or child["number"] != saved["number"]):
        previous = api(f"pulls/{saved['number']}")
        check(previous, branch)
        require(previous["number"] == saved["number"] and previous["merged"]
                and previous["base"]["ref"] == destination, "Child PR changed")
        saved = {}
    if child and child["state"] == "closed":
        require(child["merged"] and child["base"]["ref"] == destination, "Unexpected prior merge")
        if mode == "land" or child["head"]["sha"] != run("git", "rev-parse", "HEAD"):
            saved = {}
            child = None
    if retired and not saved and "number" in retired:
        os.replace(record, record.with_suffix(f".{retired['number']}.merged"))
        if not file:
            parent = None
    if not saved and parent is None:
        print(json.dumps(dict(independent=True)))
        return
    require(isinstance(parent, dict) and type(parent["number"]) is int and parent["number"] > 0
            and re.fullmatch("[0-9a-f]{40}", parent["head"])
            and re.fullmatch("[a-zA-Z0-9._-]+", parent["task"]) and parent["task"] != task,
            "Declare the predecessor task, PR number and full head")
    state = dict(repo=repo, destination=destination, branch=branch, parent=parent)
    if saved:
        old = saved["parent"]
        require(all(saved[k] == state[k] for k in ("repo", "destination", "branch"))
                and old["task"] == parent["task"] and old["number"] == parent["number"]
                and (old["head"] == parent["head"] or
                     (re.fullmatch("[0-9a-f]{40}", old["head"]) and ancestor(old["head"], parent["head"]))),
                "Dependency changed. Recheck the task and predecessor.")
    target = "task/" + parent["task"]
    require(destination not in (target, branch), "The destination cannot be a task in this chain")
    first = api(f"pulls/{parent['number']}")
    check(first, target)
    head = parent["head"]
    require(first["number"] == parent["number"] and first["head"]["sha"] == head
            and ancestor(head, "HEAD") and run("git", "log", "-1", "--no-merges", "--first-parent",
            "--format=%(trailers:key=Task-Id,valueonly)", head) == parent["task"],
            "Expected the exact predecessor head in this branch")
    exempt = ""
    if first["state"] == "open":
        tip = fetch(target)
        require(not first["draft"] and tip == head, "Parent draft or head changed")
    else:
        tip = fetch(destination)
        exempt = integration(first, head, destination, tip)
        target = destination
    state.update(target=target, tip=tip, exempt=exempt)
    if child:
        require(saved.get("number", child["number"]) == child["number"]
                and (mode == "pushed" or not url or url == child["html_url"]), "Child PR changed")
        state["number"] = child["number"]
        require(child["state"] == "open" or (child["merged"] and target == destination
                and child["head"]["sha"] == run("git", "rev-parse", "HEAD")
                and mode in ("publish", "check", "merge")),
                "Child PR closed. Never reopen or replace it.")
        if child["base"]["ref"] != target:
            require(mode in ("publish", "pushed") and target == destination and child["state"] == "open"
                    and child["base"]["ref"] == first["head"]["ref"]
                    and ancestor(child["head"]["sha"], "HEAD"),
                    "Unexpected target. Reconcile the original child with publish.sh.")
            state["retarget"] = child["base"]["ref"]
            if mode == "pushed":
                require(saved.get("number") == child["number"] and saved.get("tip") == tip
                        and saved.get("retarget") == child["base"]["ref"]
                        and child["head"]["sha"] == run("git", "rev-parse", "HEAD") == url,
                        "Recheck the pushed head and destination before retargeting")
                changed = api(f"pulls/{child['number']}", "--method", "PATCH", "-f", "base=" + target)
                check(changed, branch)
                require(identity(changed) == (child["number"], target, branch, url),
                        "Retarget not confirmed")
                del state["retarget"]
        if mode in ("confirm", "final"):
            require(child["state"] == "open" and child["head"]["sha"] == run("git", "rev-parse", "HEAD"),
                    "Unconfirmed child head")
    else:
        require("number" not in saved and mode in ("land", "publish", "body"),
                "No matching child PR. Refresh GitHub state before continuing.")
    def persist():
        record.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=record.parent, mode="w", delete=False) as out:
            json.dump(state, out)
        os.replace(out.name, record)

    if target != destination and (mode == "confirm" or saved.get("pending")):
        state["pending"] = True
    persist()
    if mode == "confirm" and target != destination:
        try:
            chain = [first, child]
            seen = {branch, target}
            while chain[0]["base"]["ref"] != destination:
                ref = chain[0]["base"]["ref"]
                require(re.fullmatch(r"task/[a-zA-Z0-9._-]+", ref) and ref not in seen, "Invalid chain")
                seen.add(ref)
                previous = lookup(ref, "open")
                require(previous, "Missing ancestor PR")
                check(previous, ref)
                require(ancestor(previous["head"]["sha"], chain[0]["head"]["sha"]), "Unrelated branches")
                chain.insert(0, previous)
            register(api, chain)
        except (ValueError, KeyError, TypeError, OSError, subprocess.CalledProcessError) as error:
            print(f"Native stack registration pending: {error}", file=sys.stderr)
        else:
            del state["pending"]
            persist()
    print(json.dumps(state))


if __name__ == "__main__":
    try:
        resolve(*sys.argv[1:])
    except subprocess.CalledProcessError as error:
        print(f"Dependency check failed: {error}", file=sys.stderr)
        sys.exit(75 if error.cmd[0] == "gh" or error.cmd[:2] == ["git", "fetch"] else 1)
    except (ValueError, KeyError, TypeError, AttributeError, OSError) as error:
        sys.exit(f"Dependency check failed: {error}")
