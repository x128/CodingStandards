"""Check source references and fault targets before any long integration work."""
from pathlib import Path
import re
import runpy
import sys
import tempfile
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]


def early(root):
    lib = root / "templates/review/lib"
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "CodingStandards").symlink_to(root, target_is_directory=True)
        return check(root, lib, SimpleNamespace(lib=str(lib), project=tmp))


def qa_gate(root):
    # A skill-only edit can reuse the script receipt. Check the candidate on every preflight.
    source = (root / ".agents/skills/qa/SKILL.md").read_text()
    header = source.split("\n---\n", 1)
    if len(header) != 2 or not source.startswith("---\n"):
        raise ValueError("missing QA skill header")
    # Accept only the block form we ship. Never silently skip an extra matcher.
    lines = [line.rstrip() for line in header[0].splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    roots = [i for i, line in enumerate(lines) if re.fullmatch(r"hooks:\s*(?:#.*)?", line)]
    if len(roots) != 1:
        raise ValueError("missing or duplicate QA hooks")
    block = []
    for line in lines[roots[0] + 1:]:
        if not line.startswith(" "):
            break
        block.append(line)
    if not block or not re.fullmatch(r" +PreToolUse:\s*(?:#.*)?", block[0]):
        raise ValueError("missing QA PreToolUse")
    depth = len(block[0]) - len(block[0].lstrip())
    patterns = []
    row = re.compile(
        r"""(?P<indent> +)- matcher: +(["'])(?P<matcher>.*?)\2 *(?:#.*)?\n"""
        r"(?P=indent)  hooks: *(?:#.*)?\n"
        r"(?P=indent)  (?P<extra> +)- type: +command *(?:#.*)?\n"
        r"(?P=indent)  (?P=extra)  command: +(?P<command>.+)"
    )
    for index in range(1, len(block), 4):
        match = row.fullmatch("\n".join(block[index:index + 4]))
        if not match or len(match["indent"]) <= depth or match["indent"] != block[1].split("-")[0]:
            raise ValueError("unsupported QA PreToolUse entry")
        command = re.split(r" +#", match["command"], 1)[0].rstrip()
        if command == """'"$CLAUDE_PROJECT_DIR"/CodingStandards/templates/review/lib/e2e-gate.sh check'""":
            patterns.append(re.compile(match["matcher"]))
        elif "e2e-gate" in command:
            raise ValueError("unsupported QA gate command")
    for name in ("Workflow", "Agent", "Task", "mcp__Claude_Code_iOS_Simulator__control"):
        if not any(pattern.search(name) for pattern in patterns):
            raise ValueError(f"QA gate missed {name}")
    for name in ("TaskList", "TaskGet", "TaskStop", "TaskUpdate", "ListAgents"):
        if any(pattern.search(name) for pattern in patterns):
            raise ValueError(f"QA gate blocks {name}")


def check(root, lib, world):
    ways = runpy.run_path(str(ROOT / "tools/whole-way.py"))
    faults = runpy.run_path(str(root / "tools/faults.py"))["FAULTS"]
    errors = []
    try:
        qa_gate(root)
    except (OSError, ValueError, re.error) as error:
        errors.append(f"qa/SKILL.md: {error}")
    for name in ("every_stop", "one_source_of_names", "texts_name_what_is_there"):
        try:
            ways[name](world)
        except ways["Broken"] as error:
            errors.append(str(error))
    for name, (_, script, target, replacement) in faults.items():
        path = lib / script
        if not path.is_file() or not target or target == replacement or path.read_text().count(target) != 1:
            errors.append(f"{script}: cannot inject {name}")
    for error in errors:
        print("FAIL", root.parent.name, error)
    print(f"{root.parent.name}: {len(errors)} errors across 4 source checks and {len(faults)} fault targets")
    return not errors


if __name__ == "__main__":
    sys.exit(0 if early(Path(sys.argv[1]).resolve()) else 1)
