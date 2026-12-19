"""Codex CLI transport for isolated evaluation sessions. Never resume a previous reader."""
import json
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


def run(prompt, folder, model=None, schema=None, tools=True):
    with tempfile.TemporaryDirectory() as name:
        work = pathlib.Path(name)
        command = [os.environ.get("CODEX", "codex"), "exec", "--ephemeral", "--ignore-user-config",
                   "--skip-git-repo-check", "--sandbox", "read-only", "--json"]
        if model:
            command.extend(["--model", model])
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
    if done.returncode or not events or events[-1].get("type") != "turn.completed" or any(
            event.get("type") in ("error", "turn.failed") for event in events):
        raise Incomplete("Codex did not complete its turn")
    items = [event["item"] for event in events if event["type"] == "item.completed"]
    if not tools and any(i["type"] not in ("reasoning", "agent_message") for i in items):
        raise Incomplete("A blind reader called a tool")
    if not any(i["type"] == "agent_message" and i.get("text") for i in items):
        raise Incomplete("Codex gave no answer")
    return items, events[-1].get("usage", {})


def answer(prompt, schema, tools, folder):
    items, _ = run(prompt, folder or os.getcwd(), schema=schema, tools=bool(tools))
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


def commands(command):
    """Split simple AND chains in execution order. Other shell constructs stay opaque."""
    # Keep quoted and escaped punctuation intact until after finding boundaries.
    if "\n" in command:
        return [(command, [])]
    start, steps = 0, []
    try:
        for token in re.finditer(r"""'[^']*'|"(?:\\.|[^"\\])*"|\\.|&&|[;&|()#`]|$""", command):
            marker = token.group()
            if marker.startswith(("'", '"', "\\")):
                continue
            if marker not in ("&&", ""):
                return [(command, [])]
            body = command[start:token.start()].strip()
            steps.append((body, shlex.split(body)))
            start = token.end()
    except ValueError:
        return [(command, [])]
    return steps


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


def require_observable(items, expect, place):
    """A shell reports one exit status. Never infer absence from an ambiguous skill read."""
    wanted = expect.get("skill", expect.get("no_skill", []))
    if isinstance(wanted, str):
        wanted = [wanted]
    if not wanted:
        return
    for item in items:
        if item["type"] != "command_execution":
            continue
        command = shell_body(item["command"])
        if "SKILL.md" not in command:
            continue
        steps = commands(command)
        observed = {name for _, words in steps for name in opened_skills(words)}
        referenced = set(re.findall(r"skills/([^/\s]+)/SKILL\.md", command))
        if referenced and not referenced.intersection(wanted):
            continue
        if not referenced or not referenced.issubset(observed) or item.get("exit_code") != 0:
            raise Incomplete("cannot establish which skill reads succeeded")
        # A command may succeed with its output redirected. Check the actual evidence,
        # independent of the command spelling and of unrelated output in the same item.
        output = item.get("aggregated_output", "")
        for name in referenced.intersection(wanted):
            skill = pathlib.Path(place) / ".agents" / "skills" / name / "SKILL.md"
            try:
                source = skill.read_text().strip()
            except OSError as error:
                raise Incomplete("cannot verify the installed skill") from error
            unnumbered = re.sub(r"(?m)^[ \t]*\d+\t", "", output)
            if not source or (source not in output and source not in unnumbered):
                raise Incomplete("the command did not show the complete skill")


def parts(items, expect=None, place=None, *, transcript=False):
    for item in items:
        kind = item["type"]
        if kind == "agent_message":
            yield {"type": "text", "text": item["text"]}
        elif kind == "command_execution":
            body = shell_body(item["command"])
            steps = [(body, [])] if transcript else commands(body)
            if item.get("exit_code") != 0:
                if expect and (len(steps) != 1 or not steps[0][1]):
                    raise Incomplete("the command failed without reporting which steps ran")
                steps = [(body, [])]
            elif expect and "call" in expect:
                # A call pattern refers to the native invocation, including its arguments.
                steps = [(body, [])]
            for command, words in steps:
                yield {"type": "tool_use", "name": "Bash", "input": {"command": command}}
                if expect:
                    require_observable([{**item, "command": command}], expect, place)
                for skill in opened_skills(words if item.get("exit_code") == 0 else []):
                    yield {"type": "tool_use", "name": "Skill", "input": {"skill": skill}}
            yield {"type": "tool_result", "content": item.get("aggregated_output", "")}
        elif kind == "file_change":
            yield {"type": "tool_use", "name": "Edit", "input": {"changes": item["changes"]}}
        elif kind != "reasoning":
            yield {"type": "tool_use", "name": kind, "input": item}
