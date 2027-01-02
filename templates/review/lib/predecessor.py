"""Resolve a declared PR dependency separately from the protected project destination."""
from datetime import datetime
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


def read_evidence(text):
    """Reject ambiguous objects before resolving a task or recording a PR."""
    def unique(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), "Duplicate key in dependency evidence")
        return result

    return json.loads(text, object_pairs_hook=unique)


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def ancestor(old, new):
    return subprocess.run(["git", "merge-base", "--is-ancestor", old, new]).returncode == 0


def verified_head(parent, task, child="HEAD"):
    require(isinstance(parent, dict) and type(parent["number"]) is int and parent["number"] > 0
            and re.fullmatch("[0-9a-f]{40}", parent["head"])
            and re.fullmatch("[a-zA-Z0-9._-]+", parent["task"]) and parent["task"] != task,
            "Declare the predecessor task, PR number and full head")
    head = parent["head"]
    commit = run("git", "rev-list", "-1", "--no-merges", "--first-parent", head)
    trailer = "--format=%(trailers:key=Task-Id,valueonly)"
    require(commit and ancestor(head, child) and
            run("git", "log", "-1", trailer, commit) == parent["task"],
            "Expected the exact predecessor head in this branch")
    if commit != head:
        # Only the first-parent merges above the task commit. Their side
        # branches can legitimately include other tasks from the destination.
        ids = run("git", "log", "--first-parent", trailer, commit + ".." + head)
        require(all(item == parent["task"] for item in ids.splitlines() if item),
                "Conflicting task on predecessor merge")
    return head


def check_merge_state(pr):
    # List responses can omit merged. A test merge SHA is normal on open PRs.
    require(pr.get("state") in ("open", "closed"), "Unknown PR state")
    if "merged" in pr:
        require(type(pr["merged"]) is bool, "Invalid merged flag")
        if "merged_at" in pr:
            require(pr["merged"] == (pr["merged_at"] is not None), "Conflicting merge evidence")
    if pr["state"] == "open":
        require(not pr.get("merged") and pr.get("merged_at") is None,
                "Open PR with merge evidence. Refresh GitHub state.")


def integration(parent, head, destination, tip, child="HEAD"):
    """Exclude exactly the pinned side of a proven squash, never a matching task name."""
    if ancestor(head, tip):
        # The exact commits reached the destination, possibly through another PR.
        return ""
    require(parent["merged"] is True and parent["base"]["ref"] == destination,
            "Predecessor closed without merging into this destination")
    return verified_squash(parent["merge_commit_sha"], head, tip, child)


def verified_squash(merged, head, tip, child="HEAD"):
    require(re.fullmatch("[0-9a-f]{40}", merged) and ancestor(merged, tip),
            "Predecessor integration missing from destination")
    previous = run("git", "show", "-s", "--format=%P", merged).split()
    require(len(previous) == 1, "Expected a squash commit")
    assembled = run("git", "merge-tree", "--write-tree", previous[0], head)
    require(assembled == run("git", "rev-parse", merged + "^{tree}"),
            "Squash tree differs from the verified integration")
    require(ancestor(merged, child),
            "Integrate the destination into the child without rewriting history, then retest")
    return head


def identity(pr):
    return pr["number"], pr["base"]["ref"], pr["head"]["ref"], pr["head"]["sha"], pr["state"]


def membership_pages(endpoint, *extra):
    pages = read_evidence(run("gh", "api", endpoint, *extra, "--paginate", "--slurp"))
    require(isinstance(pages, list) and pages and all(isinstance(p, list) for p in pages),
            "Missing or malformed GitHub list page")
    return [member for page in pages for member in page]


def task_pr(items):
    require(all(isinstance(p, dict) and p.get("state") in ("open", "closed")
                and type(p.get("number")) is int and p["number"] > 0 for p in items)
            and len({p["number"] for p in items}) == len(items)
            and sum(p["state"] == "open" for p in items) <= 1,
            "Ambiguous task PR history")
    return next((p for p in items if p["state"] == "open"), items[0] if items else None)


def open_stacks(api, number, states=None):
    # Compare every report about the same stack, retaining closed entries
    # until all members of this snapshot have been read.
    if states is None:
        states = {}
    listed = set()
    items = api(f"stacks?pull_request={number}")
    require(isinstance(items, list), "Expected stack membership list")
    for item in items:
        require(isinstance(item, dict), "Expected stack membership object")
        stack, active = item.get("number"), item.get("open")
        require(type(stack) is int and stack > 0 and type(active) is bool
                and states.setdefault(stack, active) is active, "Inconsistent stack membership")
        if active:
            listed.add(stack)
    return listed


def stack_details(api, number):
    stack = api(f"stacks/{number}")
    require(isinstance(stack, dict) and type(stack.get("number")) is int
            and type(stack.get("open")) is bool and isinstance(stack.get("pull_requests"), list)
            and all(isinstance(row, dict) and type(row.get("number")) is int
                    and row["number"] > 0 and row.get("state") in ("open", "closed")
                    for row in stack["pull_requests"]), "Malformed native stack")
    return stack


def register(api, chain):
    expected = list(map(identity, chain))
    requested = {row[0] for row in expected}
    require(len(requested) == len(expected) and all(type(n) is int and n > 0 for n in requested)
            and all(row[-1] == "open" for row in expected), "Expected distinct open PRs")

    def membership():
        states = {}
        listed = [open_stacks(api, number, states)
                  for number, *_ in expected]
        found = set().union(*listed)
        if not found:
            return None, 0
        require(len(found) == 1, "Different native stacks")
        stack = found.pop()
        current = stack_details(api, stack)
        rows = current["pull_requests"]
        active = [i for i, row in enumerate(rows) if row["state"] == "open"]
        members = [identity(rows[i]) for i in active]
        # A retired prefix is valid. Never bridge a closed entry between
        # two linked PRs, including when appending to an existing stack.
        size = min(len(members), len(expected))
        require(current["number"] == stack and current["open"] and members
                and len({row["number"] for row in rows}) == len(rows)
                and all(row["state"] == "open" or row["number"] not in requested for row in rows)
                and members[:size] == expected[:size]
                and active[size-1] == active[0] + size - 1
                and (size == len(expected) or active[-1] == len(rows) - 1),
                "Unexpected stack order or changed heads")
        require(all(bool(ids) == (index < len(members)) for index, ids in enumerate(listed)),
                "Stack membership disagrees with the individual pull requests")
        return stack, len(members)

    stack, count = membership()
    if count < len(expected):
        path = f"stacks/{stack}/add" if stack else "stacks"
        fields = [arg for number, *_ in expected[count:] for arg in ("-F", f"pull_requests[]={number}")]
        created = api(path, "--method", "POST", *fields)
        stack, count = membership()
        require(isinstance(created, dict) and type(created.get("number")) is int
                and stack == created["number"] and count >= len(expected), "Stack not confirmed")
    print(f"Confirmed stack {stack}", file=sys.stderr)
    return stack


def opened_after_close(parent, child, destination, saved, tip):
    """Only live, non-overlapping PRs can prove no stack was possible."""
    if (parent["state"] != "closed"
            or parent["base"]["ref"] != destination or child["base"]["ref"] != destination
            or any(key in saved for key in ("pending", "stack", "missed_registration", "recovered_stack"))):
        return False
    try:
        if parent.get("merged") is True:
            end = parent["merged_at"]
        elif parent.get("merged") is False and not parent.get("merged_at") and ancestor(parent["head"]["sha"], tip):
            end = parent["closed_at"]
        else:
            return False
        times = (end, child["created_at"])
        closed, opened = (datetime.strptime(t, "%Y-%m-%dT%H:%M:%SZ") for t in times)
    except (KeyError, TypeError, ValueError):
        return False
    return closed < opened


def registered_pair(api, parent, child):
    """Read back a missed confirmation without re-creating a closed parent."""
    states = {}
    found = open_stacks(api, child["number"], states)
    previous = open_stacks(api, parent["number"], states)
    if len(found) != 1 or previous != found:
        return None
    number, = found
    stack = stack_details(api, number)
    if not stack["open"] or stack["number"] != number:
        return None
    members = stack["pull_requests"]
    if len({pr["number"] for pr in members}) != len(members):
        return None
    for previous, following in zip(members, members[1:]):
        if identity(previous) == identity(parent) and identity(following) == identity(child):
            return number
    return None


def review_state(api, head):
    """Report one live loop decision on this exact revision."""
    try:
        result = api(f"commits/{head}/status?per_page=100")
        states = [s["state"] for s in result["statuses"] if s["context"] == "loop/review"]
        if result["sha"] == head and len(states) == 1 and states[0] in (
                "pending", "failure", "error", "success"):
            return states[0]
    except (ValueError, KeyError, TypeError, OSError, subprocess.CalledProcessError):
        pass
    return "unknown"


def reviewed(api, head):
    return review_state(api, head) == "success"


def declared_parent(task, revision_tip):
    history = run("git", "log", "--reverse", "--first-parent",
                  "--regexp-ignore-case", "--grep=Task-Predecessor",
                  "--format=%(trailers:key=Task-Id,valueonly,separator=%x2C)%x09"
                  "%(trailers:key=Task-Predecessor,key_value_separator=%x3A,separator=%x2C)",
                  revision_tip)
    declared = None
    for line in history.splitlines():
        owner, _, pin = line.partition("\t")
        if not pin or task not in owner.split(","):
            continue
        name, number, revision = pin.partition(":")[2].strip().split(" ")
        require(owner == task and re.fullmatch("[1-9][0-9]*", number)
                and re.fullmatch("[0-9a-f]{40}", revision)
                and (not declared or (declared["task"] == name and declared["number"] == int(number)
                                      and ancestor(declared["head"], revision))),
                "Conflicting intermediate task history")
        declared = dict(task=name, number=int(number), head=revision)
    return declared


def verify_history(task, parent, revision_tip):
    declared = declared_parent(task, revision_tip)
    require(declared and declared["task"] == parent["task"] and declared["number"] == parent["number"]
            and (declared["head"] == parent["head"] or ancestor(declared["head"], parent["head"])),
            "Record the predecessor in the task landing before publication")


def verify_root(root, destination_tip, destination, api, check, repo=None):
    """Retargeting a PR alone cannot retire its published prerequisite."""
    task = root["head"]["ref"].removeprefix("task/")
    parent = declared_parent(task, root["head"]["sha"])
    record = Path(".review/runs/.dependencies") / (task + ".json")
    if not parent:
        require(not record.exists(), "Root history is missing its recorded predecessor")
        return ""
    pr = api(f"pulls/{parent['number']}")
    check(pr, "task/" + parent["task"])
    head = pr["head"]["sha"]
    require(pr["number"] == parent["number"] and ancestor(parent["head"], head)
            and ancestor(head, root["head"]["sha"]), "Root dependency changed")
    verified_head(dict(parent, head=head), task)
    exempt = integration(pr, head, destination, destination_tip, root["head"]["sha"])
    if record.exists():
        saved = read_evidence(record.read_text())
        verify_exemption(saved, exempt)
        require(saved["repo"] == repo and saved["destination"] == saved["target"] == destination
                and saved["branch"] == root["head"]["ref"] and type(saved["number"]) is int
                and saved["number"] == root["number"] and type(saved["parent"]["number"]) is int
                and saved["parent"] == dict(parent, head=head)
                and re.fullmatch("[0-9a-f]{40}", saved["tip"])
                and ancestor(saved["tip"], destination_tip)
                and (not exempt or saved["squash"] == pr["merge_commit_sha"])
                and ancestor(saved["squash"] if exempt else head, saved["tip"]),
                "Refresh the stack root's dependency before extending it")

    return exempt


def verify_segments(chain, destination_tip, retired):
    """Check all commits introduced by each open PR, including side merges."""
    previous = retired
    for member in chain:
        head = member["head"]["sha"]
        task = member["head"]["ref"].removeprefix("task/")
        exclude = ["^" + destination_tip]
        if previous:
            exclude.append("^" + previous)
        ids = run("git", "log", "--format=%(trailers:key=Task-Id,valueonly)", head, *exclude)
        require(all(item == task for item in ids.splitlines() if item),
                f"Unrelated task inside predecessor {task}. Separate its changes before publishing.")
        previous = head


def verify_exemption(saved, exempt):
    require(saved["exempt"] == exempt and bool(exempt) == ("squash" in saved)
            and not ({"closed", "independent"} & saved.keys()),
            "Conflicting local dependency evidence")


def verify_link(previous, current, repo, destination):
    """Match an intermediate task's published declaration to both live PRs."""
    branch = current["head"]["ref"]
    task = branch.removeprefix("task/")
    record = Path(".review/runs/.dependencies") / (task + ".json")
    target = previous["head"]["ref"]
    parent = dict(task=target.removeprefix("task/"), number=previous["number"],
                  head=previous["head"]["sha"])
    head = verified_head(parent, task)
    # The published task commits travel across worktrees. A local receipt,
    # when present, must agree with the publication, never replace it.
    verify_history(task, parent, current["head"]["sha"])
    if record.exists():
        saved = read_evidence(record.read_text())
        verify_exemption(saved, "")
        require(saved["repo"] == repo and saved["destination"] == destination
                and saved["branch"] == branch and type(saved["number"]) is int
                and saved["number"] == current["number"] and saved["target"] == target
                and saved["tip"] == head
                and all(saved["parent"][k] == v for k, v in parent.items())
                and type(saved["parent"]["number"]) is int,
                "Refresh the intermediate task's predecessor before extending this stack")


def resolve(repo, remote, destination, branch, task, file, mode, url="", pinned=""):
    require(re.fullmatch(r"[a-zA-Z0-9._-]+", task) and branch == "task/" + task,
            "Expected the child's own task branch")
    record = Path(".review/runs/.dependencies") / (task + ".json")
    saved = {}
    if record.exists():
        saved = read_evidence(record.read_text())
        require(isinstance(saved, dict) and
                {"repo", "destination", "branch", "parent", "target", "tip", "exempt"} <= saved.keys()
                and isinstance(saved["parent"], dict)
                and {"head", "task", "number"} <= saved["parent"].keys(),
                "Incomplete dependency record. Restore it before proceeding.")
    declaration = read_evidence(Path(file).read_text()) if file else {}
    require(isinstance(declaration, dict), "Expected a child task record")
    parent = declaration.get("predecessor") if file else saved["parent"]
    require("predecessor" not in declaration or isinstance(parent, dict),
            "Expected a predecessor record, not a null or scalar value")
    if file:
        require(declaration.get("id") == task,
                "Child task identity changed. Reload the task before continuing.")
    if pinned:
        # Validate before any API operation. The caller also checks the
        # returned evidence in case the source changed during publication.
        name_pin, number_pin, revision = pinned.split(" ")
        require(parent and parent["task"] == name_pin and str(parent["number"]) == number_pin
                and re.fullmatch("[0-9a-f]{40}", revision)
                and re.fullmatch("[0-9a-f]{40}", parent["head"])
                and (revision == parent["head"] or ancestor(revision, parent["head"])),
                "Predecessor identity or ancestry changed since landing")
    elif parent is not None and mode not in ("land", "offline"):
        verify_history(task, parent, "HEAD")
    host, name = (repo.split("/", 1) if repo.count("/") == 2 else ("", repo))
    owner = name.split("/")[0]

    def api(path, *args):
        extra = ["--hostname", host] if host else []
        if path.startswith(("stacks?", "pulls?")) and not args:
            return membership_pages(f"repos/{name}/{path}", *extra)
        return read_evidence(run("gh", "api", f"repos/{name}/{path}", *extra, *args))

    def lookup(ref, status):
        return task_pr(api(f"pulls?head={owner}:{ref}&state={status}&per_page=100"))

    def check(pr, ref):
        check_merge_state(pr)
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
        prior = saved["parent"]
        head = prior["head"]
        pending = "task/" + prior["task"]
        require(destination not in (pending, branch) and pending != branch
                and type(prior["number"]) is int and prior["number"] > 0
                and re.fullmatch("[0-9a-f]{40}", head)
                and (saved["target"] == destination or
                     (saved["target"] == pending and saved["tip"] == head))
                and re.fullmatch("[0-9a-f]{40}", saved["tip"]),
                "No verified local target for this dependency")
        exempt = ""
        if saved["target"] == destination and not ancestor(head, saved["tip"]):
            require(bool(saved.get("squash")), "No local evidence of predecessor integration")
            exempt = verified_squash(saved["squash"], head, saved["tip"])
        verify_exemption(saved, exempt)
    if mode in ("offline", "offline-published"):
        verified_head(parent, task)
        require(saved and parent == saved["parent"]
                and run("git", "rev-parse", f"refs/remotes/{remote}/{saved['target']}") == saved["tip"],
                "No verified local target for this dependency")
        saved.pop("reviewed_parent", None)
        saved.pop("parent_review", None)
        print(json.dumps(dict(saved, exempt=exempt)))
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
    head = verified_head(parent, task)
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
    require(first["number"] == parent["number"] and first["head"]["sha"] == head,
            "Expected the exact predecessor head in this branch")
    exempt = ""
    tip = destination_tip = fetch(destination)
    if first["state"] == "open" and not ancestor(head, tip):
        tip = fetch(target)
        require(not first["draft"] and tip == head, "Parent draft or head changed")
    else:
        exempt = integration(first, head, destination, tip)
        if exempt:
            state["squash"] = first["merge_commit_sha"]
        target = destination
    # No operation can rely on the immediate parent alone while the chain is open.
    if target != destination:
        chain = [first]
        seen = {branch, target}
        while chain[0]["base"]["ref"] != destination:
            ref = chain[0]["base"]["ref"]
            require(re.fullmatch(r"task/[a-zA-Z0-9._-]+", ref) and ref not in seen, "Invalid chain")
            seen.add(ref)
            previous = lookup(ref, "open")
            require(previous and previous["state"] == "open", "Missing ancestor PR")
            check(previous, ref)
            require(ancestor(previous["head"]["sha"], chain[0]["head"]["sha"]), "Unrelated branches")
            verify_link(previous, chain[0], repo, destination)
            chain.insert(0, previous)
        retired_head = verify_root(chain[0], destination_tip, destination, api, check, repo)
        verify_segments(chain, destination_tip, retired_head)
    state.update(target=target, tip=tip, exempt=exempt)
    if child:
        require(re.fullmatch(r"[0-9a-f]{40}", child["head"].get("sha") or ""),
                "Missing child head. Refresh the original PR.")
        state["child_head"] = child["head"]["sha"]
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
                require(identity(changed) == (child["number"], target, branch, url, "open"),
                        "Retarget not confirmed")
                del state["retarget"]
        if mode in ("confirm", "final", "stack-proof"):
            require(child["state"] == "open" and child["head"]["sha"] == run("git", "rev-parse", "HEAD"),
                    "Unconfirmed child head")
    else:
        require("number" not in saved and mode in ("land", "publish", "body"),
                "No matching child PR. Refresh GitHub state before continuing.")
    if mode == "stack-proof":
        require(target != destination and reviewed(api, head),
                "Verify the open predecessor review on the pinned head")
        stack = registered_pair(api, first, child)
        require(stack, "Confirm live stack adjacency before shared delivery")
        state.update(stack=stack, reviewed_parent=head)
    if mode == "final":
        # A child may be opened and checked while the parent is under review.
        # Its final decision never relies on a stale status saved at publication.
        require(target == destination and reviewed(api, head),
                "Recheck the predecessor review on its exact integrated head before merging")
        state["reviewed_parent"] = head
        # Records can disappear with a checkout. A prior receipt alone also
        # says nothing about a subsequent removal or reorder on GitHub.
        if opened_after_close(first, child, destination, saved, tip):
            state["opened_after_close"] = dict(closed=first.get("merged_at") or first["closed_at"],
                                                opened=child["created_at"])
        else:
            stack = registered_pair(api, first, child)
            require(stack, "Cannot confirm the original stack order after parent integration. "
                    "Inspect the parent and child in GitHub before merging.")
            state["stack"] = stack
            if saved.get("pending") or saved.get("missed_registration"):
                state["recovered_stack"] = stack

    def persist():
        record.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=record.parent, mode="w", delete=False) as out:
            json.dump(state, out)
        os.replace(out.name, record)

    # A merged parent can no longer join a stack. Keep the missed registration
    # visible without creating a replacement PR or reviving the closed one.
    if saved.get("stack") and saved["parent"] == parent and saved.get("number") == state.get("number"):
        state.setdefault("stack", saved["stack"])
    if saved.get("recovered_stack") and saved["parent"] == parent:
        state.setdefault("recovered_stack", saved["recovered_stack"])
    if "missed_registration" in saved and "recovered_stack" not in state:
        state["missed_registration"] = saved["missed_registration"]
    if target == destination and saved.get("pending") and "recovered_stack" not in state:
        state["missed_registration"] = dict(parent=saved["parent"], child=saved["number"])
        print("Parent already integrated. Native stack registration was never confirmed.",
              file=sys.stderr)
    if target != destination and (mode == "confirm" or saved.get("pending")):
        state["pending"] = True
    persist()
    if mode == "confirm" and target != destination:
        try:
            chain.append(child)
            state["stack"] = register(api, chain)
        except (ValueError, KeyError, TypeError, OSError, subprocess.CalledProcessError) as error:
            print(f"Native stack registration pending: {error}", file=sys.stderr)
        else:
            del state["pending"]
            persist()
    # Publishing the child and checking its diff do not approve its base.
    # Only a live review can make a child result count toward a later merge.
    if mode in ("confirm", "review", "run", "qa", "answers", "statuses", "owed", "reply"):
        status = review_state(api, head)
        state["parent_review"] = status
        if status == "success":
            state["reviewed_parent"] = head
        else:
            print(f"Predecessor review unconfirmed at {head} ({status}). "
                  "Child results stand separately. Parent approval is required before merge.", file=sys.stderr)
        persist()
    # Only the live destination read here can exempt additional integrated work.
    print(json.dumps(dict(state, destination_tip=destination_tip)))


def resolved_content(first, second, commit):
    """Only regular files with three conflicting stages can have a manual resolution."""
    result = subprocess.run(["git", "merge-tree", "--write-tree", "--no-messages", "-z",
                             first, second], stdout=subprocess.PIPE)
    require(result.returncode == 1, "Expected a genuine conflict")
    tree, *records = result.stdout.rstrip(b"\0").split(b"\0")
    stages = {}
    for record in records:
        meta, path = record.split(b"\t", 1)
        mode, _, stage = meta.split()
        require(mode in (b"100644", b"100755"), "Not a regular file")
        stages.setdefault(path, set()).add((stage, mode))
    require(stages, "No conflicted paths")
    for entries in stages.values():
        require({stage for stage, _ in entries} == {b"1", b"2", b"3"} and
                len({mode for _, mode in entries}) == 1, "Not a content conflict")
    changes = subprocess.check_output(["git", "diff-tree", "-r", "--raw", "--no-renames",
                                       "-z", tree, commit, "--"]).rstrip(b"\0").split(b"\0")
    require(len(changes) == 2 * len(stages), "Unexpected resolution paths")
    for meta, path in zip(changes[::2], changes[1::2]):
        before, after, _, _, status = meta.split()
        require(path in stages and before == b":" + after and status == b"M",
                "Resolution changed other content")


if __name__ == "__main__":
    try:
        if sys.argv[1:2] == ["--resolved-content"]:
            resolved_content(*sys.argv[2:])
        else:
            resolve(*sys.argv[1:])
    except subprocess.CalledProcessError as error:
        print(f"Dependency check failed: {error}", file=sys.stderr)
        sys.exit(75 if error.cmd[0] == "gh" or error.cmd[:2] == ["git", "fetch"] else 1)
    except (ValueError, KeyError, TypeError, AttributeError, OSError) as error:
        sys.exit(f"Dependency check failed: {error}")
