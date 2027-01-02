"""Codex CLI transport for isolated evaluation sessions. Never resume a previous reader."""
import json
import providers
import os
import pathlib
import re
import shlex
import subprocess
import tempfile


class Incomplete(RuntimeError):
    """No usable result from the provider."""


def typed(schema):
    """Codex structured outputs require a type even for string enumerations."""
    if isinstance(schema, list):
        return [typed(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    result = {key: typed(value) for key, value in schema.items()}
    if "enum" in result:
        result.setdefault("type", "string")
    return result


def ordered_items(events):
    """Parallel calls can finish in reverse order. A start reserves its place."""
    calls = {}
    for number, event in enumerate(events):
        if event["type"] not in ("item.started", "item.completed"):
            continue
        item = event["item"]
        key = item.get("id", number)
        if event["type"] == "item.started":
            if key in calls:
                raise Incomplete("duplicate item start")
            calls[key] = None
        else:
            if calls.get(key) is not None:
                raise Incomplete("duplicate item completion")
            calls[key] = item
    if None in calls.values():
        raise Incomplete("Codex left an item unfinished")
    return list(calls.values())


def run(prompt, folder, model=None, schema=None, tools=True, isolated=False, effort=None):
    with tempfile.TemporaryDirectory() as name:
        work = pathlib.Path(name)
        command = [os.environ.get("CODEX", "codex"), "exec", "--ephemeral", "--ignore-user-config",
                   "--skip-git-repo-check", "--sandbox", "read-only", "--json"]
        if isolated:
            command.extend(["--disable", "shell_tool", "--disable", "multi_agent"])
        if model:
            command.extend(["--model", model])
        if effort:
            command.extend(["-c", f"model_reasoning_effort={effort}"])
        if schema:
            spec = work / "schema.json"
            spec.write_text(json.dumps(typed(schema)))
            command.extend(["--output-schema", str(spec)])
        if not tools:
            prompt = "Use only the supplied evidence. Do not call tools.\n" + prompt
        try:
            done = subprocess.run(command + ["-"], cwd=folder if tools and folder else work,
                                  input=prompt, text=True, capture_output=True, timeout=600)
            events = [json.loads(line) for line in done.stdout.splitlines() if line.strip()]
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            raise Incomplete("Codex could not complete its JSON stream") from error
    failures = [e for e in events if e.get("type") in ("error", "turn.failed")]
    if (failures and failures[-1] == events[-1] and any(map(providers.exhausted, failures))
            and all(providers.exhausted(e) or e == {"type": "turn.failed"} for e in failures)):
        raise providers.Quota("Codex quota reached. Keep the records and restart both arms "
                              "with --provider claude if available.")
    # A capacity reconnect before the first item can recover within the same turn.
    # A failed turn, an error after work started or a missing completion still fails.
    pending = False
    for event in events:
        kind = event.get("type")
        if kind == "turn.started":
            pending = True
        elif kind in ("item.started", "item.completed", "turn.completed"):
            pending = False
        if kind == "error" and pending and set(event) == {"type", "message"} and re.match(
                r"Reconnecting\b.*\bcapacity\b", str(event["message"]), re.I):
            continue
        if kind in ("error", "turn.failed"):
            raise Incomplete(f"Codex reported a turn error (exit {done.returncode}). Check CLI access.")
    if done.returncode or not events or events[-1].get("type") != "turn.completed":
        raise Incomplete(f"Codex did not complete its turn (exit {done.returncode}). Check CLI access.")
    items = ordered_items(events)
    if not tools and any(i["type"] not in ("reasoning", "agent_message") for i in items):
        raise Incomplete("A blind reader called a tool")
    if not any(i["type"] == "agent_message" and i.get("text") for i in items):
        raise Incomplete("Codex gave no answer")
    return items, events[-1].get("usage", {})


def answer(prompt, schema, tools, folder, *, model=None):
    items, _ = run(prompt, folder or os.getcwd(), model=model, schema=schema, tools=bool(tools))
    last = next(i for i in reversed(items) if i["type"] == "agent_message")
    try:
        result = json.loads(last["text"])
        if isinstance(result, dict) and all(key in result for key in schema["required"]):
            return result
    except ValueError:
        pass
    raise Incomplete("Codex gave no structured answer matching the schema")


def shell_body(command):
    """Expose the actual command to the same change detector as Claude's Bash calls."""
    try:
        words = shlex.split(command)
    except ValueError:
        return command
    if len(words) == 3 and words[1] in ("-c", "-lc") and os.path.basename(words[0]) in (
            "sh", "bash", "zsh"):
        return words[2]
    return command


def commands(command, verified=False):
    """Split sequential commands. A semicolon alone cannot prove the first read succeeded."""
    # Keep quoted and escaped punctuation intact until after finding boundaries.
    if not verified and "\n" in command:
        return [(command, [])]
    start, steps = 0, []
    try:
        for token in re.finditer(r"""'[^']*'|"(?:\\.|[^"\\])*"|\\.|&&|[;\n&|()#`]|$""", command):
            marker = token.group()
            if marker.startswith(("'", '"', "\\")):
                continue
            if marker not in ("&&", "") and not (verified and marker in (";", "\n")):
                return [(command, [])]
            body = command[start:token.start()].strip()
            if body:
                steps.append((body, shlex.split(body)))
            start = token.end()
    except ValueError:
        return [(command, [])]
    return steps or [(command, [])]


def opened_skills(words):
    """Count only direct reads, never mentions or output paths."""
    if not words or os.path.basename(words[0]) not in ("cat", "sed", "head", "tail", "less", "nl"):
        return
    for word in words[1:]:
        if word in (">", ">>"):
            break
        match = re.search(r"(?:^|/)skills/([^/]+)/SKILL\.md$", word)
        if match:
            yield match[1]


def text_of(value):
    """Output may be a string, a list of MCP content blocks or a structured result."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for part in value:
            yield from text_of(part)
    elif isinstance(value, dict):
        for part in value.values():
            yield from text_of(part)


def visible_skills(item, expect, place):
    """Match the content the agent received even for aliases, globbing and custom readers."""
    wanted = expect.get("skill", expect.get("no_skill", []))
    if isinstance(wanted, str):
        wanted = [wanted]
    output = "\n".join(text_of(item.get("aggregated_output", item.get("result"))))
    unnumbered = re.sub(r"(?m)^[ \t]*\d+\t", "", output)
    visible = set()
    for name in wanted:
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
            raise Incomplete("invalid skill name")
        skill = pathlib.Path(place) / ".agents" / "skills" / name / "SKILL.md"
        if skill.is_file():
            source = skill.read_text().strip()
            if source and (source in output or source in unnumbered):
                visible.add(name)
    return visible


def require_observable(items, expect, place):
    """Never infer absence from an ambiguous read."""
    wanted = expect.get("skill", expect.get("no_skill", []))
    if isinstance(wanted, str):
        wanted = [wanted]
    if not wanted:
        return
    for item in items:
        if item["type"] != "command_execution":
            continue
        command = shell_body(item["command"])
        visible = visible_skills(item, expect, place)
        referenced = set(re.findall(r"skills/([^/\s]+)/SKILL\.md", command))
        if ("SKILL.md" in command and not referenced or not referenced.intersection(wanted) <= visible
                or visible and item.get("exit_code") != 0):
            raise Incomplete("cannot verify the contents of the skill read")


def parts(items, expect=None, place=None, *, transcript=False):
    for item in items:
        kind = item["type"]
        if kind == "agent_message":
            yield {"type": "text", "text": item["text"]}
        elif kind == "command_execution":
            body = shell_body(item["command"])
            visible = visible_skills(item, expect, place) if expect else set()
            steps = [(body, [])] if transcript else commands(body, verified=bool(visible))
            if visible and not steps[0][1]:
                raise Incomplete("cannot order skill evidence in a non-sequential command")
            if item.get("exit_code") != 0:
                if expect and (len(steps) != 1 or not steps[0][1]):
                    raise Incomplete("the command failed without reporting which steps ran")
                steps = [(body, [])]
            elif expect and "call" in expect:
                # A call pattern refers to the native invocation, including its arguments.
                steps = [(body, [])]
            if len(steps) > 1 and visible:
                # The CLI gives one combined output. Only a single unredirected full
                # reader has an identifiable position in a sequential command.
                for name in visible:
                    sources = [(cmd, args) for cmd, args in steps if name in opened_skills(args)]
                    if len(sources) != 1:
                        raise Incomplete("cannot attribute a skill to one step")
                    cmd, args = sources[0]
                    if (">" in cmd or "<" in cmd or len(args) != 2
                            or os.path.basename(args[0]) != "cat"):
                        raise Incomplete("cannot attribute redirected or filtered output")
            for command, words in steps:
                yield {"type": "tool_use", "name": "Bash", "input": {"command": command}}
                if expect:
                    require_observable([{**item, "command": command}], expect, place)
                direct = list(opened_skills(words)) if item.get("exit_code") == 0 else []
                observed = sorted(visible) if expect and len(steps) == 1 else direct
                for skill in observed:
                    if not expect or skill in visible:
                        yield {"type": "tool_use", "name": "Skill", "input": {"skill": skill}}
            yield {"type": "tool_result", "content": item.get("aggregated_output", "")}
        elif kind == "file_change":
            yield {"type": "tool_use", "name": "Edit", "input": {"changes": item["changes"]}}
        elif kind == "mcp_tool_call":
            name = f"mcp__{item['server']}__{item['tool']}"
            yield {"type": "tool_use", "name": name, "input": item.get("arguments", {})}
            yield {"type": "tool_result", "content": item.get("result") or item.get("error")}
            if expect:
                visible = visible_skills(item, expect, place)
                if visible and (item.get("error") or item.get("status") == "failed"):
                    raise Incomplete("the file reader failed")
                for skill in sorted(visible):
                    yield {"type": "tool_use", "name": "Skill", "input": {"skill": skill}}
        elif kind == "web_search":
            yield {"type": "tool_use", "name": "WebSearch", "input": {"query": item.get("query")}}
        elif kind != "reasoning" and transcript:
            yield {"type": "tool_result", "content": item}
