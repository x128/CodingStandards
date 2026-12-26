"""Route joint test results to task worktrees. Never authorize publication."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import sys


def named(value):
    return isinstance(value, str) and bool(value.strip())


def dependencies(task):
    keys = task.get("depends", [])
    return keys if isinstance(keys, list) and all(named(key) for key in keys) else None


def listed(value, entries):
    return isinstance(entries, list) and value in entries


def affected(tasks, failure):
    owner = failure.get("task")
    if owner in tasks:
        return {owner}
    candidates = failure.get("candidates")
    if isinstance(candidates, list) and all(named(key) for key in candidates):
        overlap = tasks.keys() & set(candidates)
        if overlap:
            return overlap
    return tasks.keys()


def decisions(tasks, failures, followups):
    ready = set()
    repair = set()
    reasons = {key: [] for key in tasks}
    for key, task in tasks.items():
        if dependencies(task) is None:
            reasons[key].append("invalid dependencies")
        elif (task.get("checked") is True and named(task.get("head"))
                and task["head"] == task.get("tested")):
            ready.add(key)
        else:
            reasons[key].append("missing or stale checks")

    for failure in failures:
        owner = failure.get("task")
        test = failure.get("test")
        if owner not in tasks:
            for key in affected(tasks, failure):
                reasons[key].append(f"unattributed: {test}")
            continue
        task = tasks[owner]
        target = failure.get("followup")
        if (owner not in ready or failure.get("head") != task["head"]
                or not named(test)):
            reasons[owner].append(f"unverified: {test}")
        elif failure.get("critical") is True and named(failure.get("reason")):
            repair.add(owner)
            reasons[owner].append(f"critical: {test}")
        elif not (failure.get("critical") is False and named(failure.get("reason"))
                  and named(failure.get("fix"))
                  and named(target) and target not in tasks
                  and listed(target, task.get("links", []))
                  and followups.get(target, {}).get("open") is True
                  and listed(test, followups[target].get("acceptance", []))):
            reasons[owner].append(f"unresolved: {test}")

    pending = {key for key in ready if not reasons[key]}
    ready = set()
    while pending:
        available = {key for key in pending if set(dependencies(tasks[key])) <= ready}
        if not available:
            for key in pending:
                reasons[key].append("dependency not ready")
            break
        ready.update(available)
        pending -= available
    return {key: dict(action="repair" if key in repair else "review" if key in ready else "hold",
                      reasons=reasons[key]) for key in tasks}


def receipt(root, task):
    return root / hashlib.sha256(task.encode()).hexdigest()


def current(root, task):
    path = receipt(root, task)
    if not path.exists():
        return None
    result = json.loads(path.read_text())
    if result["action"] != "review":
        return result
    pending = list(result.get("depends", {}).items())
    seen = set()
    while pending:
        key, expected = pending.pop()
        if (key, expected) in seen:
            continue
        seen.add((key, expected))
        path = receipt(root, key)
        parent = json.loads(path.read_text()) if path.exists() else None
        if not parent or parent["action"] != "review" or parent["head"] != expected:
            return dict(result, action="hold", reasons=["dependency changed: " + key])
        pending.extend(parent.get("depends", {}).items())
    return result


def attributed(row, previous, tasks, failures):
    """Only resolve a pending shared observation on the same tested revisions."""
    if not named(row.get("test")):
        return False
    observed = previous.get("unassigned", {}).get(row["test"], {})
    matches = [item for item in failures if item.get("test") == row["test"]]
    if len(matches) != 1:
        return False
    owner = matches[0].get("task")
    head = matches[0].get("head")
    return (owner in tasks and (row.get("candidates", []) == [] or listed(owner, row["candidates"]))
            and named(head) and observed.get(owner) == head
            and tasks[owner].get("head") == head == tasks[owner].get("tested")
            and tasks[owner].get("checked") is True)


def record(root, report):
    tasks = report["tasks"]
    failures = report["failures"]
    root.mkdir(exist_ok=True)
    by_task = {}
    pending = {}
    heads = {key: value["head"] for key, value in tasks.items()}
    for task, details in tasks.items():
        rows = [row for row in failures if task in affected(tasks, row)]
        by_task[task] = rows
        pending[task] = {row["test"]: heads for row in rows
                         if row.get("task") not in tasks and named(row.get("test"))}
        path = receipt(root, task)
        if path.exists():
            previous = json.loads(path.read_text())
            prior = previous.get("depends", {})
            details.setdefault("depends", list(prior) if prior is not None else None)
            for row in previous["failures"]:
                test = row.get("test")
                if named(test) and (listed(test, details.get("rechecked", []))
                                    or any(item.get("test") == test for item in rows)):
                    continue
                if attributed(row, previous, tasks, failures) and (
                        previous["unassigned"][test].get(task) == details["head"]):
                    continue
                if row not in rows:
                    if test in previous.get("unassigned", {}):
                        pending[task][test] = previous["unassigned"][test]
                    rows.append(row)
                    details["checked"] = False
    result = decisions(tasks, failures, report["followups"])
    for task, decision in result.items():
        rows = by_task[task]
        keys = dependencies(tasks[task])
        parents = None if keys is None else {key: tasks.get(key, {}).get("head") for key in keys}
        data = dict(task=task, head=tasks[task]["head"], depends=parents,
                    unassigned=pending[task],
                    failures=rows, **decision)
        with tempfile.NamedTemporaryFile(mode="w", dir=root, delete=False) as out:
            json.dump(data, out)
        os.replace(out.name, receipt(root, task))
    print(json.dumps(dict(decisions=result, failures=report["failures"]), indent=2))


if __name__ == "__main__":
    command, folder, key = sys.argv[1:]
    root = Path(folder)
    if command == "decide":
        with open(key) as source:
            record(root, json.load(source))
    elif command == "read":
        print(json.dumps(current(root, key)))
    else:
        sys.exit("unknown batch command")
