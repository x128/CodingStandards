#!/usr/bin/env bash
#
# standards-issue.sh — files an issue against these standards in the private repository where
# their owner keeps them: the standards are public, and an issue tells of the owner's projects.
# Which repository it is, is a setting of the machine, written in no file of a repository:
#
#   git config --global standards.issues <owner>/<repository>
#
# Usage, from a project or from the standards themselves:
#   standards-issue.sh                           the repository, and its open issues by title
#   standards-issue.sh <title> <body.md>         files a new issue
#   standards-issue.sh --changes <file> [wait|<token>]
#     Keep private state outside Git. Only a full read lets the queue finish. Full means
#     two matching scans, not simultaneous reads. Changes after a stream's final fetch
#     belong to the next refresh. Check the affected issue again before acting on it.
#     During waits use "wait" for hints. With blocked IDs retry those issues and continue
#     verified independent work. Check .changes against .rows and .removed.
#     Pass the token after processing. Omit it after interruption to replay pending IDs.
#   standards-issue.sh <number>                  the text of one
#   standards-issue.sh --to <number> <body.md>   the same cause again: its whole text anew, with
#                                                this case in it; no comment is added
#   standards-issue.sh --close <number> <result.md>
#                                                after the merge: closes it with the result and the
#                                                version; it is not opened again, what is left is
#                                                a new issue
# What is filed passes overfit.py first: an issue that fits only its own case is not filed.
# The version of the standards is written under what is sent.
# Exit: 0 — done, the link is the last line; 1 — nothing was sent, and why

set -uo pipefail
LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=common.sh
. "$LIB_DIR/common.sh"
names_next_step
standards="$(cd "$LIB_DIR/../../.." && pwd)"
stop() {
  halt 1 "NOT FILED — $1" "${2:-loop}" "${3:-mend what it names and file it again; where that "\
"cannot be now, the report gives the text of the issue, and the work goes on}"
}

if ! repository="$(git config --get standards.issues)" || [ -z "$repository" ]; then
  if [ "${1:-}" = --close ]; then
    stop "no repository is set for the issues about the standards" loop \
      "keep the result and retry --close after verifying the original standards.issues setting"
  fi
  stop "no repository is set for the issues about the standards" loop \
    "keep the draft private. Agent: inspect git config --global standards.issues and the local "\
"setting. Report the missing setting. Never guess a target. "\
"Use create-issue --resume here when access returns and continue other work"
fi
if [ -n "${STACK_ISSUES:-}" ] && [ "$repository" != "$STACK_ISSUES" ]; then
  stop "the issue repository changed during the stack merge"
fi
seen="$(gh repo view "$repository" --json visibility -q .visibility 2>/dev/null)" \
  || stop "GitHub does not show $repository: is the name right, is gh signed in?"
[ "$seen" != PUBLIC ] || stop "$repository is public, and an issue tells of the owner's projects"

if [ "${1:-}" = --changes ]; then
  [ "$#" -ge 2 ] && [ "$#" -le 3 ] && [ "$seen" = PRIVATE ] || halt 1 "Expected --changes <private-state-file>"
  python3 - "$repository" "$2" "${3:-}" <<'PY' || halt 1 "Queue unknown. Retry the same read before selection."
import fcntl, json, os, re, secrets, subprocess, sys, tempfile, time
from datetime import datetime, timedelta
from pathlib import Path

repo, path, mode = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
folder = path.parent.resolve()
path = folder / path.name


def pages(endpoint, since):
    url = f"repos/{repo}/{endpoint}{since}&per_page=100"
    result = json.loads(subprocess.check_output(
        ["gh", "api", url, "--method", "GET", "--paginate", "--slurp"], stderr=subprocess.DEVNULL))
    if (not isinstance(result, list) or not result
            or not all(isinstance(p, list) and len(p) <= 100 for p in result)
            or any(len(p) != 100 for p in result[:-1])):
        raise ValueError
    # A full last page cannot prove that pagination reached the end. Reject additional
    # records instead of extending a possibly inconsistent scan in a retry loop.
    if len(result[-1]) == 100:
        tail = subprocess.check_output(["gh", "api", f"{url}&page={len(result) + 1}",
                                        "--method", "GET"], stderr=subprocess.DEVNULL)
        if json.loads(tail) != []:
            raise ValueError
    return (row for page in result for row in page)


def details(item, issue=False):
    try:
        row = dict(body=item["body"], updated=item["updated_at"])
        if not isinstance(row["body"], (str, type(None))) or not isinstance(row["updated"], str):
            raise ValueError
        if issue:
            if (item["state"] not in ("open", "closed") or not isinstance(item["title"], str)
                    or not isinstance(item["labels"], list)):
                raise ValueError
            row.update(state=item["state"], title=item["title"],
                       labels=sorted(label["name"] for label in item["labels"]))
            if not all(isinstance(label, str) for label in row["labels"]):
                raise ValueError
        row["author"] = (item.get("user") or {}).get("login")
        row["created"] = item.get("created_at")
        if not all(isinstance(row[field], (str, type(None))) for field in ("author", "created")):
            raise ValueError
        return row
    except (AttributeError, KeyError, TypeError, ValueError):
        return dict(error="Unreadable issue or comment", raw=item)


def read(since="", confirm=False, initial=None):
    # Confirm in reverse order so a closure during either comment fetch is visible.
    endpoint = "issues/comments?sort=created&direction=asc"
    comments = pages(endpoint, since) if confirm else None
    rows, pulls, counts, found = {}, set(), {}, {}
    for issue in pages("issues?state=all&sort=created&direction=asc", since):
        number = issue["number"]
        if type(number) != int or number < 1 or str(number) in rows or number in pulls:
            raise ValueError
        if "pull_request" in issue:
            pulls.add(number)
            continue
        rows[str(number)] = details(issue, issue=True)
        if not since:
            counts[number] = issue.get("comments")
    if initial is not None:
        # A failed comment fetch must not move the start of the queue on retry.
        # Only unchanged closed issues can supply historical comments.
        pending = {k for k, row in rows.items() if row.get("state") == "open"}
        first = "closed" not in initial and "issues" not in initial
        if "closed" not in initial:
            snapshot = {k: [row, counts[int(k)]] for k, row in rows.items()}
            if first:
                initial["issues"] = snapshot
            else:
                previous = initial["issues"]
                pending.update(k for k in previous.keys() | snapshot.keys()
                               if previous.get(k) != snapshot.get(k))
        if first or pending.difference(initial["ids"]):
            initial["ids"] = sorted(pending.union(initial["ids"]))
            save(started, initial)
    for comment in comments if confirm else pages(endpoint, since):
        number = int(comment["issue_url"].rsplit("/", 1)[1])
        if number in pulls:
            continue
        key = f'{number}/{comment["id"]}'
        if ((not since and str(number) not in rows) or key in rows
                or type(comment["id"]) != int or comment["id"] < 1):
            raise ValueError
        rows[key] = details(comment)
        found[number] = found.get(number, 0) + 1
    for number, total in counts.items():
        seen = found.get(number, 0)
        if type(total) != int or total != seen:
            row = rows[str(number)]
            row.update(error="Check comment count", expected=total, received=seen)
    return rows


started = path.with_name("." + path.name + ".initial")


def save(destination, data):
    with tempfile.NamedTemporaryFile(dir=folder, mode="w", delete=False) as out:
        json.dump(data, out)
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, destination)


def refresh():
    if (folder.stat().st_uid != os.getuid() or folder.stat().st_mode & 0o077 or path.is_symlink()
            or any((p / ".git").exists() or (p / "HEAD").exists() and (p / "objects").is_dir()
                   for p in (folder, *folder.parents))
            or not re.fullmatch(r"[\w.-]+/[\w.-]+", repo)):
        raise ValueError
    lock = os.open(folder, os.O_RDONLY)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    old = json.loads(path.read_text()) if path.exists() else dict(repo=repo, rows={}, changes=[])
    before, changes = old["rows"], old["changes"]
    if (old["repo"] != repo or not isinstance(before, dict) or not isinstance(changes, list)
            or not all(re.fullmatch(r"[1-9][0-9]*(/[1-9][0-9]*)?", k) for k in [*before, *changes])):
        raise ValueError
    token = old.get("token")
    if token is not None and not re.fullmatch("[0-9a-f]{32}", token):
        raise ValueError
    if mode and mode != "wait":
        if mode != token:
            raise ValueError
        changes = []
    # Only an advisory poll can skip a full scan. Overlap the last server timestamp.
    if mode == "wait" and before and token and not old.get("blocked") and 0 <= time.time() - old["checked"] < 300:
        latest = max(row["updated"] for row in before.values())
        start = datetime.strptime(latest, "%Y-%m-%dT%H:%M:%SZ") - timedelta(seconds=1)
        hints = read(start.strftime("&since=%Y-%m-%dT%H:%M:%SZ"))
        if all(before.get(key) == row for key, row in hints.items()):
            return dict(full=False, token=token, changes=changes, removed=old.get("removed", []))

    initial = None
    if not token:
        if started.is_symlink():
            raise ValueError
        initial = dict(queue_start=repo, ids=[])
        if started.exists():
            initial = json.loads(started.read_text())
            if (initial["queue_start"] != repo or not isinstance(initial["ids"], list)
                    or not all(re.fullmatch("[1-9][0-9]*", k) for k in initial["ids"])):
                raise ValueError
        initial.setdefault("start", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    rows = read(initial=initial)
    if initial is not None:
        # Keep the first closed history across retries. A new comment arriving
        # during confirmation must not become part of the ignored history.
        if "closed" not in initial:
            closed = {k for k, row in rows.items() if row.get("state") == "closed" and "error" not in row}
            del initial["issues"]
            # A comment can change without changing its parent or the count.
            # Keep edits since the first scan began, even if neither read failed.
            initial["closed"] = {
                k: row for k, row in rows.items() if k.partition("/")[0] in closed
                and not ("/" in k and row.get("updated", "") >= initial["start"])
            }
            save(started, initial)
        before = initial["closed"]
    if rows != read(confirm=True, initial=initial):
        raise ValueError
    # Do not infer removals from a known gap. A later complete read will settle them.
    for key in before.keys() - rows.keys():
        if rows.get(key.partition("/")[0], {}).get("error") == "Check comment count":
            rows[key] = before[key]
    # Keep closed history locally. Later changes on closed issues still count.
    blocked = [k for k, row in rows.items() if "error" in row]
    pending = set(changes) | set(blocked)
    observed = set(initial["ids"]) if initial else set()
    for k in rows.keys() | before.keys() | observed:
        issue = k.partition("/")[0]
        if (issue in observed or k not in rows or rows.get(k) != before.get(k) or
                before.get(issue, {}).get("state") == "closed" and
                rows.get(issue, {}).get("state") == "open"):
            pending.add(k)

    def order(k):
        number, _, comment = k.partition("/")
        row = rows.get(k, before.get(k, {}))
        return int(number), bool(comment), row.get("created") or "", int(comment or 0)

    status = dict(full=not blocked, token=secrets.token_hex(16), changes=sorted(pending, key=order))
    if blocked:
        status["blocked"] = sorted(blocked, key=order)
    removed = [k for k in status["changes"] if k not in rows]
    if removed:
        status["removed"] = removed
    save(path, dict(status, repo=repo, rows=rows, checked=time.time()))
    if initial:
        started.unlink(missing_ok=True)
    return status


try:
    print(json.dumps(refresh()), flush=True)
except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, subprocess.CalledProcessError):
    sys.exit(1)
PY
  exit 0
fi

usage="usage: standards-issue.sh [<number> | [--to <number> | --close <number> | <title>] <file.md>]"
case "$#" in
  0) echo "$repository"
    gh issue list -R "$repository" --limit 200 --json number,title \
      -q '.[] | "#\(.number) \(.title)"'
    exit ;;
  1) gh issue view "$1" -R "$repository" --json title,body -q '"# " + .title + "\n\n" + .body'
    exit ;;
  2) set -- new "$@" ;;
  3) [ "$1" = --to ] || [ "$1" = --close ] || stop "$usage" ;;
  *) stop "$usage" ;;
esac
[ -s "$3" ] || stop "$3 is empty or not there"
body="$(cat "$3"; printf '\nThe standards: %s (%s)' "$(cat "$standards/VERSION")" \
  "$(git -C "$standards" rev-parse --short HEAD 2>/dev/null)")"
check_private() {
  [ "$(gh repo view "$repository" --json visibility -q .visibility 2>/dev/null)" = PRIVATE ] ||
    stop "could not confirm a private destination before sending"
}
if [ "$1" = --close ]; then
  check_private
  gh issue close "$2" -R "$repository" --comment "$body" || stop "GitHub did not take it"
  exit
fi
"$standards/templates/review/lib/overfit.py" "$3"
case $? in
  0) ;;
  3) stop "it answers one case: look for the cause again, from what the gate says above" ;;
  *) stop "the gate against a change that fits one case gave no verdict" ;;
esac
check_private
if [ -n "${STANDARDS_REPORT_TARGET:-}" ]; then
  [ "$repository" = "$STANDARDS_REPORT_TARGET" ] && [ "$seen" = PRIVATE ] ||
    stop "private destination changed"
  echo "SUBMITTING REPORT" >&2
fi
if [ "$1" = --to ]; then
  gh issue edit "$2" -R "$repository" --body "$body" || stop "GitHub did not take it"
else
  gh issue create -R "$repository" --title "$2" --body "$body" || stop "GitHub did not take it"
fi
