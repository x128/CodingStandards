"""Assemble ready local task snapshots for one ordinary delivery. Never transfer verdicts."""
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

LIB = Path(__file__).resolve().parent
TASK = Path(".review/current-task.json")


def require(ok, reason):
    if not ok:
        raise SystemExit(f"{reason}. Keep the source tasks separate or retry in a fresh copy.")


def git(folder, *args, data=None):
    return sp.run(["git", *args], cwd=folder, input=data, stdout=sp.PIPE,
                  check=True).stdout


def ref(folder, *args):
    return os.fsdecode(git(folder, *args)).strip()


def repository(folder):
    return (folder / ref(folder, "rev-parse", "--git-common-dir")).resolve()


def patch(folder, base, tree):
    return git(folder, "diff", "--binary", "--full-index", "--no-renames",
               "--no-ext-diff", "--no-textconv", base, tree, "--")


def check_history(folder, task_id):
    # A new group has no QA history. Existing failures need the original task's proof.
    history = sp.run(["bash", "-eo", "pipefail", "-c", """
        source "$1/common.sh"
        qa_records_of "$2" | jq -se 'length == 1 and (.[0] | type == "array"
            and all(.[]; .failures == []))' >/dev/null
    """, "history", str(LIB), task_id], cwd=folder)
    require(history.returncode == 0, f"Check QA history on task/{task_id}")
    runs = folder / ".review/runs"
    for pattern in ("*/e2e.json", "*/e2e-again/*/e2e.json", "*/e2e-before.json"):
        for path in runs.glob(pattern):
            record = json.loads(path.read_bytes())
            require(isinstance(record, dict) and (record.get("task") != task_id
                    or record.get("qa_failures", []) in (None, [])), f"Check QA history in {path}")


def member(folder, base, common):
    require(repository(folder) == common, "Different repository")
    task = json.loads((folder / TASK).read_text())
    branch = ref(folder, "branch", "--show-current")
    require(branch == "task/" + task["id"] and task.get("regression") == "after-merge",
            "Expected a ready task on its own branch")
    for key in ("exit_criteria", "scope", "affects"):
        require(isinstance(task.get(key), list) and (task[key] or key == "affects"), f"Check {key}")
    require(task.get("category") and not task.get("members"), "Incomplete or nested task")
    check_history(folder, task["id"])
    head = ref(folder, "rev-parse", "HEAD")
    require(ref(folder, "merge-base", base, head) == base, "Update the source branch first")
    require(not git(folder, "diff", "--name-only") and
            not git(folder, "ls-files", "--others", "--exclude-standard"), "Stage the finished work")
    tree = ref(folder, "write-tree")
    names = git(folder, "diff", "--no-renames", "--name-only", "-z", base, tree).split(b"\0")[:-1]
    require(names and not any(b"\n" in n or n.startswith(b".review/") for n in names),
            "Empty or incompatible change")
    result = dict(task=task, branch=branch, head=head, tree=tree, paths=list(map(os.fsdecode, names)))
    if "predecessor" in task:
        saved = folder / ".review/runs/.dependencies" / (task["id"] + ".json")
        if saved.is_file():
            import predecessor
            evidence = predecessor.read_evidence(saved.read_text())
            if evidence.get("parent") == task["predecessor"] and evidence.get("squash"):
                result["parent_squash"] = evidence["squash"]
    return result


def check_scope(folder, member):
    names = [os.fsencode(name) for name in member["paths"]]
    branch = member["branch"]
    # Use exactly the scope rules of land.sh, before combining the scopes.
    scoped = sp.run(["bash", "-c", 'source "$1/common.sh"; only_task_work',
                     "scope", str(LIB)], input=b"\n".join(names)+b"\n", stdout=sp.PIPE, check=True).stdout
    outside = sp.run(["bash", "-c", 'source "$1/common.sh"; outside_scope "$2"',
                      "scope", str(LIB), str(folder / TASK)], input=scoped, stdout=sp.PIPE, check=True).stdout
    require(scoped and not outside, f"Check scope of {branch}")



def integrated_parent(member, base):
    """The first live task may still name a predecessor already in the base."""
    import predecessor
    task = member["task"]
    parent = task["predecessor"]
    head = predecessor.verified_head(parent, task["id"], member["head"])
    if predecessor.ancestor(head, base):
        return
    merged = member.get("parent_squash")
    require(merged, "Include the first task in the stack or verify its integration")
    predecessor.verified_squash(merged, head, base, member["head"])


def declared_stack(members, base, prs=None):
    """Match the landing pin to the previous task, commit and live pull request."""
    pinned = any("predecessor" in m["task"] for m in members)
    if not pinned:
        if not any("stack_after" in m["task"] for m in members):
            return False
        for i, member in enumerate(members):
            prior = members[i-1]["task"]["id"] if i else None
            require(member["task"].get("stack_after") == prior, "Check the declared PR order")
        return True
    for i, member in enumerate(members):
        task = member["task"]
        require("stack_after" not in task, "Use a single predecessor declaration")
        if not i:
            if "predecessor" in task:
                integrated_parent(member, base)
                previous = task["predecessor"]
                require(all(m["task"]["id"] != previous["task"] for m in members),
                        "An active task cannot be its own integrated predecessor")
                if prs is not None:
                    require(all(type(row.get("number")) is int and row["number"] != previous["number"]
                                for row in prs), "An integrated predecessor cannot still be open")
            continue
        parent = task.get("predecessor")
        previous = members[i-1]
        require(isinstance(parent, dict) and parent.get("task") == previous["task"]["id"]
                and parent.get("head") == previous["head"]
                and type(parent.get("number")) is int and parent["number"] > 0,
                "Check the predecessor task, PR and head")
        if prs is not None:
            number = prs[i-1].get("number")
            require(type(number) is int and number == parent["number"],
                    "The predecessor PR changed")
    return True


def combined_patch(folder, base, members):
    names = [name for member in members for name in member["paths"]]
    paths = set(names)
    require(len(paths) == len({p.casefold() for p in paths}), "Case-colliding paths")
    # Published heads already contain their predecessors. Reapplying each
    # cumulative diff would turn an intentional later edit into a conflict.
    if declared_stack(members, base):
        prior = None
        for item in members:
            head = item["head"]
            require(head != base and ref(folder, "rev-parse", head + "^{tree}") == item["tree"],
                    "Publish the staged work before combining a declared stack")
            if prior is not None:
                require(previous != head and ref(folder, "merge-base", previous, head) == previous,
                        "A published head does not contain its predecessor")
            previous, prior = head, item["task"]["id"]
        return patch(folder, base, members[-1]["tree"])
    if len(paths) == len(names):
        return b"".join(patch(folder, base, m["tree"]) for m in members)

    # A custom or union driver can silently accept incompatible changes.
    require(not any(Path(p).name == ".gitattributes" for p in paths), "Changed attributes")
    default = sp.run(["git", "config", "--get", "merge.default"], cwd=folder, stdout=sp.PIPE)
    require(default.returncode == 1, "Custom merge defaults")
    inputs = b"".join(os.fsencode(p) + b"\0" for p in paths)
    attrs = git(folder, "check-attr", "-z", "--stdin", "merge", data=inputs).split(b"\0")[:-1]
    require(len(attrs) == 3 * len(paths) and all(v in (b"unspecified", b"text", b"set")
            for v in attrs[2::3]), "Nonstandard merge attributes")

    # Each staged snapshot has the same parent. No source ref or index is advanced.
    tree = members[0]["tree"]
    for member in members[1:]:
        left, right = (ref(folder, "commit-tree", t, "-p", base, "-m", "Shared build snapshot")
                       for t in (tree, member["tree"]))
        merged = sp.run(["git", "merge-tree", "--write-tree", "--no-messages",
                         "--merge-base=" + base, "-Xno-renames", left, right],
                        cwd=folder, stdout=sp.PIPE)
        require(merged.returncode == 0, "Overlapping files conflict or cannot be merged")
        tree = merged.stdout.decode("ascii").strip()
    changed = git(folder, "diff", "--no-renames", "--name-only", "-z", base, tree)
    require(set(map(os.fsdecode, changed.split(b"\0")[:-1])) == paths, "Unexpected merged paths")
    return patch(folder, base, tree)


def attribute_paths(folder, base, members):
    """Keep the full snapshots for merging. Credit only changes beyond a participating parent."""
    committed = {m["head"]: ref(folder, "rev-parse", m["head"] + "^{tree}") for m in members}
    for m in members:
        parents = [p for p in members if p is not m and p["head"] != base and
                   (p["head"] != m["head"] or p["tree"] == committed[p["head"]]) and
                   ref(folder, "merge-base", p["head"], m["head"]) == p["head"]]
        if not parents:
            continue
        for parent in parents:
            require(committed[parent["head"]] == parent["tree"],
                    "Ancestor has staged work outside the stack")
        nearest = [p for p in parents if all(
            ref(folder, "merge-base", p["head"], q["head"]) == q["head"] for q in parents)]
        require(len(nearest) == 1, "Ambiguous parent for " + m["branch"])
        changes = git(folder, "diff", "--no-renames", "--name-only", "-z",
                      nearest[0]["tree"], m["tree"])
        own = set(map(os.fsdecode, changes.split(b"\0")[:-1]))
        # A reverted path disappears from the base diff. Combining the parent would restore it.
        require(own and own.issubset(m["paths"]), "Empty or reverted change on " + m["branch"])
        m["paths"] = sorted(own)


def group_category(tasks):
    categories = {task["category"] for task in tasks}
    if len(categories) == 1:
        return tasks[0]["category"]
    # Preserve the same reviewer, test obligation and advance decision for every member.
    settings = sp.check_output(["bash", "-c", """
        source "$1/common.sh" || exit 1
        config=.review/land.conf
        echo "answers $(read_conf "$config" ANSWER_CATEGORIES 'research document')"
        echo "advance $(read_conf "$config" ADVANCE ask)"
        echo "automatic $(read_conf "$config" ADVANCE_CATEGORIES '')"
    """, "settings", str(LIB)], text=True)
    answers, advance, automatic = [line.split()[1:] for line in settings.splitlines()]

    def policy(task):
        name = task["category"]
        return (name in answers, name == "feature" or bool(task["affects"]),
                advance == ["auto"] and ("all" in automatic or name in automatic))

    require(len({policy(task) for task in tasks}) == 1, "Different delivery policies")
    return "feature" if "feature" in categories else min(categories)


def without(previous, omitted):
    """Rebuild the remaining tasks from their source worktrees, never from a failed index."""
    folder = Path(previous).resolve()
    here = Path.cwd()
    require(repository(folder) == repository(here), "Different repository")
    group = json.loads((folder / TASK).read_text())
    base = group["base"]
    require(base == ref(here, "rev-parse", "HEAD"), "The group base changed")
    excluded = [m for m in group["members"] if m["task"]["id"] in omitted]
    kept = [m for m in group["members"] if m not in excluded]
    require(kept and omitted and len(excluded) == len(set(omitted)), "Check excluded task IDs")
    worktrees = {}
    for entry in git(here, "worktree", "list", "--porcelain", "-z").split(b"\0\0"):
        fields = dict(field.split(b" ", 1) for field in entry.split(b"\0") if b" " in field)
        if b"branch" in fields:
            worktrees[os.fsdecode(fields[b"branch"])] = Path(os.fsdecode(fields[b"worktree"]))
    folders = []
    for m in kept:
        source = worktrees.get("refs/heads/" + m["branch"])
        require(source, "Missing source for " + m["branch"])
        for dropped in excluded:
            shared = set(m["paths"]).intersection(dropped["paths"])
            if shared:
                changed = git(here, "diff", "--no-renames", "--name-only", "-z",
                              dropped["tree"], m["tree"])
                require(shared.issubset(map(os.fsdecode, changed.split(b"\0")[:-1])),
                        "Excluded changes also present on " + m["branch"])
            head = dropped["head"]
            if head != base and ref(here, "merge-base", head, m["head"]) == head:
                require(head == m["head"] and dropped["tree"] != ref(here, "rev-parse", head + "^{tree}"),
                        "Separate dependent work first on " + m["branch"])
        folders.append(source)
    if len(kept) == 1:
        current = member(folders[0], base, repository(here))
        require(current == kept[0], "Source changed. Check the remaining task afresh")
        print("Run the single remaining task through its own gates in", folders[0])
        return
    combine(folders, kept)


def combine(folders, expected=None):
    here = Path.cwd()
    branch = ref(here, "branch", "--show-current")
    require(len(folders) >= 2 and branch.startswith("task/") and not TASK.exists()
            and not TASK.is_symlink() and not git(here, "status", "--porcelain"),
            "Use a clean new task branch with two or more ready worktrees")
    base = ref(here, "rev-parse", "HEAD")
    common = repository(here)
    members = [member(Path(f).resolve(), base, common) for f in folders]
    tasks = [m["task"] for m in members]
    require(len({branch, *(m["branch"] for m in members)}) == len(tasks)+1,
            "Duplicate task branch")
    category = group_category(tasks)
    criteria = []
    for t in tasks:
        for item in t["exit_criteria"]:
            # Evidence for a source task does not verify its interaction with the group.
            criterion = item if isinstance(item, dict) else {"text": item}
            text = criterion["text"]
            require(isinstance(text, str) and text.strip(), "Missing acceptance criterion")
            criteria.append(dict(criterion, text=t["id"] + ": " + text, verified_by=""))
    group = dict(id=branch[5:], title=" + ".join(t["id"]+" "+t["title"] for t in tasks),
                 category=category, regression="after-merge", exit_criteria=criteria,
                 scope=sorted({s for t in tasks for s in t["scope"]}),
                 affects=sorted({c for t in tasks for c in t["affects"]}),
                 base=base, members=members)
    delta = combined_patch(here, base, members)
    attribute_paths(here, base, members)
    if expected is not None:
        require(members == expected, "Source changed. Reassess the remaining tasks")
    for folder, source in zip(folders, members):
        check_scope(Path(folder).resolve(), source)
    git(here, "apply", "--check", "--index", data=delta)
    require(delta and base == ref(here, "rev-parse", "HEAD")
            and branch == ref(here, "branch", "--show-current")
            and not git(here, "status", "--porcelain"), "Empty or changed candidate")
    require(not TASK.parent.is_symlink(), "Linked review directory")
    with TASK.open("x") as out:
        json.dump(group, out, indent=2)
    try:
        git(here, "apply", "--index", data=delta)
    except sp.CalledProcessError:
        TASK.unlink()
        raise
    print("Run autotests.sh on the combined tree. Review each PR separately."
          " Verify the entire stack before delivery. Never use a group pass for a subset.")


def local_member(folder):
    """Match staged push-level work against a tested local group before any push."""
    here = Path.cwd()
    folder = Path(folder).resolve()
    group = json.loads(TASK.read_text())
    base, members = group["base"], group["members"]
    require(ref(here, "rev-list", "--parents", "-1", "HEAD").split()[1:] == [base]
            and not git(here, "status", "--porcelain"), "Refresh the clean local group")
    require(len(members) >= 2 and not declared_stack(members, base)
            and len({m["branch"] for m in members}) == len(members), "Use independent tasks")
    copies = {}
    for entry in git(here, "worktree", "list", "--porcelain", "-z").split(b"\0\0"):
        fields = dict(field.partition(b" ")[::2] for field in entry.split(b"\0"))
        if b"branch" in fields:
            branch = os.fsdecode(fields[b"branch"]).removeprefix("refs/heads/")
            require(branch not in copies, "Ambiguous task worktree")
            copies[branch] = Path(os.fsdecode(fields[b"worktree"])).resolve()
    common = repository(here)
    current = None
    for item in members:
        require(item["head"] == base, "Use the same starting commit for all staged tasks")
        names = git(here, "diff", "--no-renames", "--name-only", "-z", base, item["tree"])
        item["paths"] = list(map(os.fsdecode, names.split(b"\0")[:-1]))
        source = copies[item["branch"]]
        live = member(source, base, common)
        if live["head"] != base:
            require(ref(source, "rev-list", "--parents", "-1", "HEAD").split()[1:] == [base]
                    and ref(source, "rev-parse", "HEAD^{tree}") == item["tree"],
                    "Task commit differs from the shared run")
        require(dict(live, head=base) == item, "Task or staged files changed")
        check_scope(source, live)
        if source == folder:
            current = item
    require(current is not None, "Not a member of this group")
    delta = combined_patch(here, base, members)
    with tempfile.TemporaryDirectory() as scratch:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(scratch) / "index"))
        sp.run(["git", "read-tree", base], env=env, check=True)
        sp.run(["git", "apply", "--cached"], input=delta, env=env, check=True)
        tree = sp.check_output(["git", "write-tree"], env=env, text=True).strip()
    require(tree == ref(here, "rev-parse", "HEAD^{tree}"), "Local group changed")
    print(json.dumps(dict(group=str(here), group_head=ref(here, "rev-parse", "HEAD"),
                          stack="local", base=base, tree=tree, task=current["task"]["id"],
                          member_tree=current["tree"], start=base)))



def verify_stack(number, target, remote, folder=None):
    """Match each pinned PR head with the exact prefix of the shared candidate."""
    here = Path.cwd()
    group = json.loads(TASK.read_text())
    base, members = group["base"], group["members"]
    stack = json.load(sys.stdin)
    require(stack["open"] and str(stack["number"]) == number, "Expected the open GitHub stack")
    heads = []
    branches = {target: base}
    repo_id = None
    for pr in stack["pull_requests"]:
        if pr["state"] != "open":
            continue
        start, end = pr["base"], pr["head"]
        require(start["ref"] == target,
                "A PR no longer targets its expected predecessor")
        if repo_id is None:
            repo_id = start["repo"]["id"]
        require(repo_id and repo_id == start["repo"]["id"] == end["repo"]["id"]
                and end["ref"] not in branches, "Unexpected PR source")
        target = end["ref"]
        branches[target] = end["sha"]
        heads.append(end["sha"])
    require(len(heads) == len(members) >= 2 and len(set(heads)) == len(heads),
            "Supply one distinct PR head per task in build order")
    # GitHub can retain a PR's original base SHA after its target advances.
    # Check all current refs in one exchange, including the bottom branch.
    expected = {"refs/heads/" + branch: sha for branch, sha in branches.items()}
    refs = git(here, "ls-remote", "--heads", "--", remote, *expected)
    live = {os.fsdecode(name): sha.decode("ascii") for sha, name in
            (line.split(b"\t", 1) for line in refs.splitlines())}
    require(live == expected, "The base or a PR head changed. Refresh the stack")
    require(not git(here, "status", "--porcelain") and ref(here, "merge-base", base, "HEAD") == base,
            "Commit the shared candidate and keep its worktree clean")
    prs = [pr for pr in stack["pull_requests"] if pr["state"] == "open"]
    if declared_stack(members, base, prs):
        # The group was taken directly from published cumulative commits. Each
        # exact commit already names its tree. Do not replay all earlier patches.
        require(heads == [item["head"] for item in members], "Published heads changed")
        revisions = [base, *heads]
        require(all(len(h) == len(base) and all(c in "0123456789abcdef" for c in h)
                    for h in revisions), "Use full commit IDs from the PRs")
        trees = ref(here, "rev-parse", *[h + "^{tree}" for h in revisions]).splitlines()
        require(trees[1:] == [item["tree"] for item in members], "Published trees changed")
        for i, item in enumerate(members):
            require(trees[i] != trees[i+1],
                    "Empty or reordered PR")
            require(ref(here, "merge-base", revisions[i], heads[i]) == revisions[i],
                    "PR heads do not form a stack")
        previous, tree = heads[-1], trees[-1]
    else:
        previous = base
        prefix = []
        with tempfile.TemporaryDirectory() as scratch:
            env = dict(os.environ, GIT_INDEX_FILE=str(Path(scratch) / "index"))
            for item, head in zip(members, heads):
                require(len(head) == len(base) and all(c in "0123456789abcdef" for c in head),
                        "Use full commit IDs from the PRs")
                require(ref(here, "merge-base", previous, head) == previous and previous != head,
                        "PR heads do not form a stack")
                # Routing stores only owned paths. Rebuild from the complete source snapshots.
                names = git(here, "diff", "--no-renames", "--name-only", "-z", base, item["tree"])
                prefix.append(dict(item, paths=list(map(os.fsdecode, names.split(b"\0")[:-1]))))
                delta = combined_patch(here, base, prefix)
                sp.run(["git", "read-tree", base], env=env, check=True)
                sp.run(["git", "apply", "--cached"], input=delta, env=env, check=True)
                tree = sp.check_output(["git", "write-tree"], env=env, text=True).strip()
                require(tree == ref(here, "rev-parse", head + "^{tree}"),
                        "Unexpected changes at " + item["branch"])
                require(tree != ref(here, "rev-parse", previous + "^{tree}"), "Empty PR in stack")
                previous = head
    require(tree == ref(here, "rev-parse", "HEAD^{tree}"), "Stack differs from the shared candidate")
    if folder is None:
        print("GitHub stack", number, "matches tree", tree, "at", previous, "from", base)
        return
    folder = Path(folder).resolve()
    require(repository(folder) == repository(here) and not git(folder, "status", "--porcelain"),
            "Use a clean member of this repository")
    branch = ref(folder, "branch", "--show-current")
    numbers = [pr["number"] for pr in prs]
    require(len(set(numbers)) == len(prs) and all(type(n) is int and n > 0 for n in numbers),
            "Expected distinct pull requests")
    for item, pr in zip(members, prs):
        require(item["branch"] == "task/" + item["task"]["id"] == pr["head"]["ref"],
                "PR branch does not match its task")
    require(branch in [m["branch"] for m in members], "Branch is outside the group")
    index = [m["branch"] for m in members].index(branch)
    task = json.loads((folder / TASK).read_text())
    require(task == members[index]["task"] and ref(folder, "rev-parse", "HEAD") == heads[index],
            "Task or local revision changed since the group was assembled")
    check_history(folder, task["id"])
    print(json.dumps(dict(group=str(here), group_head=ref(here, "rev-parse", "HEAD"),
                          stack=number, base=base, heads=heads, numbers=numbers, index=index,
                          task=task["id"], target=prs[index]["base"]["ref"],
                          start=heads[index-1] if index else base)))


def route(key):
    members = json.loads(TASK.read_text())["members"]
    suspects = [m for m in members if key in m["paths"] or key in m["task"]["affects"]]
    if not suspects:
        print("Unassigned. Compare with the base and check interactions before assigning this failure.")
        return
    print("Candidates only. Reproduce the failure on subsets, including interactions.")
    for m in suspects:
        print(m["branch"], m["tree"])


if __name__ == "__main__":
    try:
        if sys.argv[1] == "combine":
            combine(sys.argv[2:])
        elif sys.argv[1] == "local-member" and len(sys.argv) == 3:
            local_member(sys.argv[2])
        elif sys.argv[1] == "verify-stack":
            verify_stack(*sys.argv[2:])
        elif sys.argv[1] == "without":
            require(len(sys.argv) >= 4, "Use batch.sh without <group-worktree> <task-id> ...")
            without(sys.argv[2], sys.argv[3:])
        elif len(sys.argv) == 3:
            route(sys.argv[2])
        else:
            sys.exit("batch.sh route <case-id-or-path>")
    except (OSError, ValueError, TypeError, KeyError, sp.CalledProcessError) as error:
        sys.exit(f"Cannot prepare or map the shared build: {error}. Keep source tasks separate.")
