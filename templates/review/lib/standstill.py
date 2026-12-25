"""Install project hooks and check for work left at the end of a turn, without network calls."""
import json
import os
from pathlib import Path
import re
import sys
import tempfile


def configure(install, own=False):
    for client, file in (("claude", "settings.json"), ("codex", "hooks.json")):
        folder = Path("." + client)
        if not own and not Path(".claude/skills" if client == "claude" else ".agents/skills").is_dir():
            continue
        path = folder / file
        if folder.is_symlink() or path.is_symlink():
            sys.exit(f"Review linked {path} before installing session hooks")
        data = json.loads(path.read_text()) if path.exists() else {}
        root = '$CLAUDE_PROJECT_DIR' if client == "claude" else '$(git rev-parse --show-toplevel)'
        lib = "templates/review/lib" if own else "CodingStandards/templates/review/lib"
        cmd = f'f="{root}/{lib}/standstill.sh"; [ ! -x "$f" ] || "$f"'
        changed = False
        for event in (("Stop", "UserPromptSubmit") if client == "claude" else ("Stop",)):
            entries = data.setdefault("hooks", {}).setdefault(event, [])
            hook = {"hooks": [{"type": "command", "command": cmd}]}
            if hook not in entries:
                entries.append(hook)
                changed = True
        if data.get("disableAllHooks"):
            sys.exit(f"Hooks disabled in {path}. Review session checks in setup step 6.")
        if not changed:
            continue
        if not install:
            sys.exit(f"{path} lacks the end-of-turn check. Run setup step 6.")
        folder.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=folder, delete=False) as out:
            json.dump(data, out, indent=2, ensure_ascii=False)
            out.write("\n")
        os.replace(out.name, path)
        print(f"Include {path} in the setup. Review the hook on opening the project.")


def records(path):
    # Bound the cost even in sessions with months of build output.
    with open(path, "rb") as stream:
        start = max(0, os.fstat(stream.fileno()).st_size - 4000000)
        stream.seek(start)
        if start:
            stream.readline()
            yield {"type": "compacted"}
        for line in stream:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and not row.get("isSidechain"):
                yield row


def available(assigned):
    file = Path("TASK_TRACKER.md")
    if not file.is_file():
        return True
    text = file.read_text()
    closed = set()
    for section in re.split(r"(?m)^### +", text)[1:]:
        task = re.match(r"([A-Z]+-\d+):", section)
        if not task or task[1].endswith("-000"):
            continue
        if re.search(r"(?im)^- \*\*Status\*\*:.*\b(done|cancelled)\b", section):
            closed.add(task[1])
    return bool(assigned - closed)


REMINDER = "Check unfinished assignments before ending this turn."


def check(call):
    if call.get("stop_hook_active"):
        return
    pending = running = ongoing = reconcile = False
    prompt = previous = ""
    limited = told = paused = delegated = False
    background = set()
    tasks = set()
    creates = set()
    assignments = set()
    for row in records(call["transcript_path"]):
        kind = row.get("type")
        payload = row.get("payload", {})
        msg = row.get("message", {})
        content = msg.get("content", [])
        if (kind == "compacted" or row.get("isCompactSummary") or
                (kind == "user" and isinstance(content, str) and content.startswith("This session is being"))):
            # Missing history is a reason to reconcile once, never a new mandate.
            reconcile = True
            continue
        if kind == "event_msg" and payload.get("type") == "user_message":
            prompt = payload.get("message", "")
        if kind == "user":
            result = row.get("toolUseResult")
            if isinstance(result, dict):
                # A queued message still needs a handoff check. It assigns no new work.
                if result.get("queuedForAgent"):
                    delegated, told = True, False
                task = result.get("task")
                if isinstance(task, dict) and task.get("id"):
                    tasks.add(str(task["id"]))
                job = result.get("backgroundTaskId") or result.get("backgroundJobId")
                if job:
                    told = False
                    background.add(job)
            if isinstance(content, list):
                for block in content:
                    if block.get("tool_use_id") in creates:
                        creates.discard(block["tool_use_id"])
                        match = re.search(r"Task #(\d+)", str(block.get("content", "")))
                        if match and not block.get("is_error"):
                            tasks.add(match[1])
            if isinstance(content, str) and content.startswith("<task-notification>"):
                told = False
                background.difference_update(re.findall(r"<task-id>([^<]+)", content))
        if kind == "user" and REMINDER in str(content):
            told, delegated, reconcile = True, False, False
            continue
        if kind == "user" and isinstance(content, str) and not row.get("isMeta"):
            args = re.search(r"<command-args>(.*?)</command-args>", content, re.S)
            if args:
                prompt = args[1]
            elif not content.startswith(("<", "[")):
                prompt = content
        if kind == "response_item" and payload.get("type") == "message":
            text = " ".join(block.get("text", "") for block in payload.get("content", []))
            if payload.get("role") == "developer" and "<command_sessions>" in text:
                running = "<command_sessions>running " in text
            if payload.get("role") == "user":
                if REMINDER in text:
                    told, delegated, reconcile = True, False, False
                    continue
                prompt = text
        if prompt != previous:
            previous = prompt
            # A side question preserves scope and cannot resume a paused assignment.
            request = prompt.strip().lower()
            if re.match(r"(please |давай )?(pause|stop(?! waiting)|hold off|пауза|остановись|стоп|подожди)\b", request):
                paused = True
                continue
            if re.match(r"(resume|continue|продолжай|возобнови)\b", request):
                paused, told = False, False
            if request.endswith("?") or re.match(
                    r"(status|progress|what|which|how|report|explain|статус|расскажи|объясни|сколько)\b", request):
                continue
            tickets = set(re.findall(r"(?<!\w)(?:[A-Z]+-|#)\d+\b", prompt))
            if re.match(r"(please |сделай |do )?(only|a single|just this|только|лишь)\b", request):
                limited, ongoing = True, False
                assignments.clear()
                continue
            # Let the agent resolve compound requests. Do not assign the project backlog.
            if re.search(r"\b(and|then|also|и|затем|ещ[её])\b|[;\n]", request):
                reconcile, told = True, False
            if tickets:
                assignments.update(tickets)
                limited, told, paused = False, False, False
            if re.search(
                    r"\b(keep (working|improving|iterating)|until done|"
                    r"(handle|work through|process|clear) (the )?(backlog|queue)|"
                    r"(all|remaining) (open )?(tasks|issues|tickets)|все (открытые )?задачи|"
                    r"не останавлива\w*|продолжай улучш\w*|"
                    r"(many|more|много|ещ[её]) (iterations|итераци\w*))\b", request):
                limited, ongoing, told, paused = False, True, False, False
        if kind == "response_item" and payload.get("type") == "custom_tool_call":
            if payload.get("name") == "apply_patch":
                told = False
        if kind == "response_item" and payload.get("type") == "function_call":
            if payload.get("name") in ("spawn_agent", "apply_patch"):
                told = False
            if payload.get("name") == "update_plan":
                plan = json.loads(payload["arguments"])["plan"]
                pending = any(step["status"] in ("pending", "in_progress") for step in plan)
        if kind != "assistant" or not isinstance(content, list):
            continue
        for part in content:
            if part.get("type") == "tool_use":
                if part["name"] == "TaskStop":
                    background.discard(part["input"].get("task_id"))
                if part["name"] in ("Edit", "Write", "Agent", "Task", "TaskCreate"):
                    told = False
                if part["name"] == "TaskCreate":
                    creates.add(part.get("id", ""))
                if part["name"] == "TaskUpdate":
                    info = part["input"]
                    key = str(info.get("taskId"))
                    if info.get("status") in ("completed", "deleted"):
                        tasks.discard(key)
                    elif info.get("status") in ("pending", "in_progress"):
                        tasks.add(key)
                if part["name"] == "mcp__ccd_turn__update_plan":
                    steps = part["input"].get("plan", [])
                    pending = any(t.get("status") in ("pending", "in_progress") for t in steps)
                if part["name"] == "TodoWrite":
                    pending = any(t["status"] in ("pending", "in_progress") for t in part["input"]["todos"])
    if paused or told or REMINDER in prompt:
        return
    # Whether a slot is usable is the agent's decision. A report need not
    # contain a question or use any particular word for waiting.
    queued = ongoing or (len(assignments) > 1 and available(assignments))
    # A reported wait can outlive the transcript window and any native task list.
    waiting = re.search(r"(?i)\b(waiting for|waiting on|blocked by|жду|жд[её]м|ожидаю)\b",
                        call.get("last_assistant_message") or "")
    if delegated or pending or running or background or tasks or creates or (not limited and (queued or waiting or reconcile)):
        print(json.dumps({"decision": "block", "reason": REMINDER +
              " Check the user's actual scope, current plan, unfinished delivery and free capacity."
              " Resume the requested result first. If blocked, start a different authorized step"
              " now if available. A status reply, background wait or question does not finish it."
              " Never expand scope. If paused, complete, fully occupied or genuinely blocked,"
              " stop without repeating the report."}))


if __name__ == "__main__":
    if "--install" in sys.argv or "--check" in sys.argv:
        configure("--install" in sys.argv, "--own" in sys.argv)
    else:
        check(json.load(sys.stdin))
