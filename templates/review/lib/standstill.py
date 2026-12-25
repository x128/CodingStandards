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
    # Keep earlier user decisions across compaction, without decoding old build
    # output or treating long logs as evidence of an unfinished assignment.
    with open(path, "rb") as stream:
        start = max(0, os.fstat(stream.fileno()).st_size - 4000000)
        offset = 0
        for line in stream:
            offset += len(line)
            if offset <= start and (b'"user"' not in line or b'"tool_result"' in line):
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and not row.get("isSidechain"):
                yield row


def available(assigned):
    if not assigned:
        return False
    file = Path("TASK_TRACKER.md")
    if not file.is_file():
        return len(assigned) > 1
    text = file.read_text()
    closed, opened = set(), set()
    for section in re.split(r"(?m)^### +", text)[1:]:
        task = re.match(r"([A-Z]+-\d+):", section)
        if not task or task[1].endswith("-000"):
            continue
        if re.search(r"(?im)^- \*\*Status\*\*:.*\b(done|cancelled)\b", section):
            closed.add(task[1])
        elif re.search(r"(?im)^- \*\*Status\*\*:[^\n]*(to-do|in progress)", section):
            opened.add(task[1])
    return bool(assigned & opened or (len(assigned) > 1 and assigned - closed))


REMINDER = "Check unfinished assignments before ending this turn."


def check(call):
    if call.get("stop_hook_active"):
        return
    pending = None
    running = ongoing = reconcile = False
    new_request = False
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
                delegated, told = True, False
                background.difference_update(re.findall(r"<task-id>([^<]+)", content))
        if kind == "user" and isinstance(content, list):
            content = " ".join(block.get("text", "") for block in content
                               if block.get("type") == "text")
        if kind == "user" and isinstance(content, str) and REMINDER in content and row.get("isMeta"):
            told, delegated, reconcile = True, False, False
            continue
        if kind == "user" and isinstance(content, str) and not row.get("isMeta"):
            args = re.search(r"<command-args>(.*?)</command-args>", content, re.S)
            if args:
                prompt = args[1]
            elif content and not content.startswith(("<", "[")):
                prompt = content
        if kind == "response_item" and payload.get("type") == "message":
            text = " ".join(block.get("text", "") for block in payload.get("content", []))
            if payload.get("role") == "developer" and "<command_sessions>" in text:
                running = "<command_sessions>running " in text
            if payload.get("role") == "user":
                if REMINDER in text:
                    told, delegated, reconcile = True, False, False
                    continue
                if not text.lstrip().startswith(("# AGENTS.md instructions", "<environment_context>", "<permissions instructions>")):
                    prompt = text
        if prompt != previous:
            previous = prompt
            # A side question preserves scope and cannot resume a paused assignment.
            request = prompt.strip().lower()
            if re.match(r"(please |давай )?(pause|stop(?! (asking|waiting)\b)|hold off|"
                        r"пауза|остановись|стоп|подожди)\b", request):
                paused, new_request = True, False
                continue
            if re.match(r"(resume|continue|продолжай|возобнови)\b", request):
                paused, told = False, False
            directive = re.match(r"(can|could|would) you |можешь |сможешь ", request)
            if (request.endswith("?") and not directive) or re.match(
                    r"(status|progress|what|which|how|report|explain|статус|расскажи|объясни|сколько)\b", request):
                continue
            new_request = True
            if pending is False:
                pending = None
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
                if available(tickets):
                    paused = False
                limited, told = False, False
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
                if new_request and pending:
                    paused = False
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
                if part["name"] in ("mcp__ccd_turn__update_plan", "TodoWrite"):
                    key = "todos" if part["name"] == "TodoWrite" else "plan"
                    steps = part["input"].get(key, [])
                    pending = any(t.get("status") in ("pending", "in_progress") for t in steps)
                    if new_request and pending:
                        paused = False
                    # A closed plan can settle earlier handoffs, never a later one.
                    if not pending:
                        delegated = False
    if paused or told or REMINDER in prompt:
        return
    # Whether a slot is usable is the agent's decision. A report need not
    # contain a question or use any particular word for waiting.
    # Finishing one plan cannot end an ongoing mandate. A completed plan does
    # outweigh weak hints, such as a compound request or references to other tickets.
    queued = ongoing or (pending is None and (reconcile or available(assignments)))
    if (pending or running or background or tasks or creates or
            delegated or (not limited and queued)):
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
