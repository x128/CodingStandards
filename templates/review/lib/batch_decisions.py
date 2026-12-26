"""Route joint test results to task worktrees. Never authorize publication."""
import json
import sys


def named(value):
    return isinstance(value, str) and bool(value.strip())


def decisions(tasks, failures, followups):
    ready = set()
    repair = set()
    reasons = {key: [] for key in tasks}
    for key, task in tasks.items():
        if (task.get("checked") is True and named(task.get("head"))
                and task["head"] == task.get("tested")):
            ready.add(key)
        else:
            reasons[key].append("missing or stale checks")

    for failure in failures:
        owner = failure.get("task")
        test = failure.get("test")
        if owner not in tasks:
            candidates = failure.get("candidates")
            if not candidates or not set(candidates) <= tasks.keys():
                candidates = tasks
            for key in candidates:
                reasons[key].append(f"unattributed: {test}")
            continue
        task = tasks[owner]
        target = failure.get("followup")
        if (owner not in ready or failure.get("head") != task["head"]
                or not named(test) or not named(failure.get("reason"))):
            reasons[owner].append(f"unverified: {test}")
        elif failure.get("critical") is True:
            repair.add(owner)
            reasons[owner].append(f"critical: {test}")
        elif not (failure.get("critical") is False and named(failure.get("fix"))
                  and named(target) and target not in tasks
                  and target in task.get("links", [])
                  and followups.get(target, {}).get("open") is True
                  and test in followups[target].get("acceptance", [])):
            reasons[owner].append(f"unresolved: {test}")

    ready = {key for key in ready if not reasons[key]}
    while True:
        held = {key for key in ready if not set(tasks[key].get("depends", [])) <= ready}
        if not held:
            break
        for key in held:
            reasons[key].append("dependency not ready")
        ready -= held
    return {key: dict(action="repair" if key in repair else "review" if key in ready else "hold",
                      reasons=reasons[key]) for key in tasks}


if __name__ == "__main__":
    with open(sys.argv[1]) as source:
        report = json.load(source)
    result = decisions(report["tasks"], report["failures"], report["followups"])
    print(json.dumps(dict(decisions=result, failures=report["failures"]), indent=2))
