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
        for line in stream:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and not row.get("isSidechain"):
                yield row


def available():
    file = Path("TASK_TRACKER.md")
    if not file.is_file():
        return False
    text = file.read_text()
    closed = set()
    waiting = []
    for section in re.split(r"(?m)^### +", text)[1:]:
        task = re.match(r"([A-Z]+-\d+):", section)
        if not task or task[1].endswith("-000"):
            continue
        if re.search(r"(?im)^- \*\*Status\*\*:.*\b(done|cancelled)\b", section):
            closed.add(task[1])
        elif re.search(r"(?im)^- \*\*Status\*\*:.*\bto[- ]do\b", section):
            block = re.search(r"(?im)^- \*\*Blocked by\*\*:(.*)", section)
            waiting.append(set(re.findall(r"[A-Z]+-\d+", block[1])) if block else set())
    return any(deps <= closed for deps in waiting)


REMINDER = "Check unfinished assignments before ending this turn."


def check(call):
    if call.get("stop_hook_active"):
        return
    pending = work = running = ongoing = False
    last = prompt = previous = ""
    limited = told = False
    background = set()
    assignments = set()
    for row in records(call["transcript_path"]):
        kind = row.get("type")
        payload = row.get("payload", {})
        msg = row.get("message", {})
        content = msg.get("content", [])
        if kind == "event_msg" and payload.get("type") == "user_message":
            prompt = payload.get("message", "")
        if kind == "user":
            result = row.get("toolUseResult")
            if isinstance(result, dict):
                job = result.get("backgroundTaskId") or result.get("backgroundJobId")
                if job:
                    told = False
                    background.add(job)
            if isinstance(content, str) and content.startswith("<task-notification>"):
                told = False
                background.difference_update(re.findall(r"<task-id>([^<]+)", content))
        if kind == "user" and REMINDER in str(content):
            told = True
            continue
        if kind == "user" and isinstance(content, str) and not row.get("isMeta"):
            if not content.startswith(("<", "[", "This session is being")):
                prompt = content
        if kind == "response_item" and payload.get("type") == "message":
            text = " ".join(block.get("text", "") for block in payload.get("content", []))
            if payload.get("role") == "assistant":
                last = text
            if payload.get("role") == "developer" and "<command_sessions>" in text:
                running = "<command_sessions>running " in text
            if payload.get("role") == "user":
                if REMINDER in text:
                    told = True
                    continue
                prompt = text
        if prompt != previous:
            previous = prompt
            # Keep the assignment across incidental questions. Retire a finished
            # batch on the next prompt, not while its final report is still due.
            if re.search(r"(?i)\b(delivered|completed|all done|всё готово|завершены|выполнены)\b", last):
                assignments.clear()
                ongoing = False
            work = False
            tickets = set(re.findall(r"(?<!\w)(?:[A-Z]+-|#)\d+\b", prompt))
            if len(tickets) > 1 and not prompt.rstrip().endswith("?"):
                assignments = tickets
                limited = False
                told = False
            if re.search(r"(?i)^(please |сделай |do )?(only|a single|just this|только|лишь)\b", prompt):
                limited, ongoing = True, False
                assignments.clear()
            elif re.search(r"(?i)\b(keep (working|improving|iterating)|until done|"
                           r"не останавлива\w*|продолжай улучш\w*|"
                           r"(many|more|много|ещ[её]) (iterations|итераци\w*))\b", prompt):
                limited, ongoing, told = False, True, False
        if kind == "response_item" and payload.get("type") == "custom_tool_call":
            work = True
            if payload.get("name") == "apply_patch":
                told = False
        if kind == "response_item" and payload.get("type") == "function_call":
            work = True
            if payload.get("name") in ("spawn_agent", "apply_patch"):
                told = False
            if payload.get("name") == "update_plan":
                plan = json.loads(payload["arguments"])["plan"]
                pending = any(step["status"] in ("pending", "in_progress") for step in plan)
        if kind != "assistant" or not isinstance(content, list):
            continue
        for part in content:
            if part.get("type") == "text":
                last = part.get("text", "")
            if part.get("type") == "tool_use":
                work = True
                if part["name"] in ("Edit", "Write", "Agent", "Task", "TaskCreate"):
                    told = False
                if part["name"] == "mcp__ccd_turn__update_plan":
                    steps = part["input"].get("plan", [])
                    pending = any(t.get("status") in ("pending", "in_progress") for t in steps)
                if part["name"] == "TodoWrite":
                    pending = any(t["status"] in ("pending", "in_progress") for t in part["input"]["todos"])
    if told or REMINDER in prompt or re.search(
            r"(?i)^\s*(please |давай )?(pause|stop|hold off|пауза|остановись|стоп|подожди)\b", prompt):
        return
    answer = call.get("last_assistant_message") or last
    waiting = re.search(r"(?i)\b(wait\w*|pending|blocked|running|after|жд\w*|ожида\w*|"
                        r"после|когда|пока|ид[её]т|подключ\w*|остал\w*)\b|\?", answer)
    in_review = re.search(r"(?i)\b(review|ревью|проверке)\b", answer)
    queued = ongoing or len(assignments) > 1 or (work and (waiting or in_review) and available())
    if pending or running or background or (not limited and queued):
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
