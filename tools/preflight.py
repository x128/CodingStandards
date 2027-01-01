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
    # Only the PreToolUse list in the header controls tool calls.
    patterns = []
    indent = current = None
    for line in header[0].splitlines():
        item = line.lstrip()
        if not item or item.startswith("#"):
            continue
        depth = len(line) - len(item)
        if indent is not None and depth <= indent:
            indent = current = None
        if re.match(r"PreToolUse:\s*(#.*)?$", item):
            indent = depth
        elif indent is not None and re.match(r"-\s+matcher:", item):
            value = re.fullmatch(r"""-\s+matcher:\s*(["'])(.*?)\1\s*(?:#.*)?""", item)
            if not value:
                raise ValueError("unreadable QA PreToolUse matcher")
            current = re.compile(value[2])
        elif current is not None and re.match(r"(?:-\s+)?command:", item):
            if re.search(r"""(?:^|/)e2e-gate\.sh["']?\s+check(?:["']?\s*(?:#.*)?)$""", item):
                patterns.append(current)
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
