"""Run one review role without publishing its intermediate responses."""
import json
import os
import pathlib
import shlex
import sys
import subprocess

import providers
from providers import claude, invoke


def sources(files):
    """Supply numbered source for verification without giving the reviewer shell access."""
    root = pathlib.Path.cwd()
    for name in files:
        path = root / name
        if not name or not path.is_file() or path.is_symlink():
            continue
        if not path.resolve().is_relative_to(root) or ".git" in path.parts:
            raise ValueError("review path outside the project")
        data = path.read_bytes()
        if b"\0" in data:
            continue
        yield f"\n## {name}\n"
        for number, line in enumerate(data.decode().splitlines(), 1):
            yield f"{number}: {line}\n"


def matches(tree, terms):
    """Only literal lookups in the work under review. No access to previous verdicts."""
    if not isinstance(terms, list) or not terms:
        raise ValueError("expected search terms")
    command = ["git", "grep", "-n", "-I", "-F"]
    for term in terms:
        if not isinstance(term, str) or not term.strip() or "\n" in term:
            raise ValueError("expected one literal per search term")
        command.extend(["-e", term])
    result = subprocess.run(command + [tree, "--", ".", ":(exclude).review"],
                            text=True, capture_output=True)
    if result.returncode not in (0, 1):
        raise ValueError("cannot read the symbols under review")
    return result.stdout or "No matches."


def review(role, prompt_file, claude_args, setting, tree, files):
    import codex_eval
    path = pathlib.Path(prompt_file)
    prompt = path.read_text()
    model, _, effort = setting.partition(" ")

    def attempt(client):
        if client == "claude":
            command = shlex.split(claude_args)
            command[0] = os.environ.get("CLAUDE", "claude")
            return claude(command, prompt)
        text = prompt
        if role == "reviewer":
            text += "\nThe reviewed files are opened below with line numbers. Verify quotes there."
            text += "".join(sources(files))
            text += ('\nTo trace symbols in other files you may first return only '
                     '{"search":["literal", ...]} for one batch of searches in this tree.')
        usage = {}
        for turn in range(2):
            items, cost = codex_eval.run(text, None, model=None if model == "default" else model,
                                         tools=False, isolated=True, effort=effort)
            for key, value in cost.items():
                if isinstance(value, int):
                    usage[key] = usage.get(key, 0) + value
            last = next(i["text"] for i in reversed(items) if i["type"] == "agent_message")
            answer = json.loads(last)
            if role == "reviewer" and turn == 0 and isinstance(answer, dict) and set(answer) == {"search"}:
                text += "\nSearch results:\n" + matches(tree, answer["search"])
                text += "\nNow return the final findings only."
                continue
            field = "findings" if role == "reviewer" else "verdicts"
            if not isinstance(answer, dict) or not isinstance(answer.get(field), list):
                raise ValueError(f"missing {field}")
            return {"result": last, "usage": usage}

    try:
        return invoke(attempt, role, record=path.parent / "providers.jsonl")
    except providers.Interrupted:
        (path.parent / "quota").touch()
        raise


if __name__ == "__main__":
    try:
        files = sys.stdin.buffer.read().decode().rstrip("\0").split("\0")
        print(json.dumps(review(*sys.argv[1:], files)))
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(f"Review incomplete: {error}")
