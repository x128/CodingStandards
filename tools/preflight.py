"""Check source references and fault targets before any long integration work."""
from pathlib import Path
import hashlib
import json
import re
import runpy
import sys
import tempfile
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]


def review_inputs(root, reviewed=None):
    """Prepare a reader inventory. Only record a review of this exact proposal."""
    import integration_gate as gate
    path = root / "tools/project-inputs.json"
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("linked inventory")
    spec = json.loads(path.read_text())
    fixed = spec["fixed_paths"]
    shells = spec.get("shell_readers", {})
    for name in sorted(fixed.keys() | shells.keys()):
        source = root / name
        if not source.resolve().is_relative_to(root.resolve()) or source.is_symlink():
            raise ValueError("invalid reader path")
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        for records, label in ((fixed, "loader"), (shells, "shell access to unit tests and standalone commands")):
            if name in records and records[name] != digest:
                print("Review changed", label + ":", name)
                records[name] = digest
    # The normal refresh reviews input discovery. Only a separate inspection
    # can establish that a command still runs exclusively after landing.
    stale = []
    for name, review in sorted(spec.get("after_merge", {}).items()):
        if name not in fixed or review.get("sha256") != fixed[name]:
            stale.append(f"{name} ({', '.join(sorted(review.get('commands', {})))})")
    if stale:
        raise ValueError("Stale after_merge review for " + ", ".join(stale)
                         + ". Inspect each caller. Remove obsolete exclusions or renew the"
                         " separate sha256 in tools/project-inputs.json after review.")
    commands = gate.command_inputs(root, reviewed=fixed)
    signature = gate.scenario_signature(root, commands, reviewed=fixed)
    if not signature:
        raise ValueError("cannot identify all project readers")
    print("Check that project scenarios cannot read:", *sorted(commands))
    spec.update(readers=signature, independent_data=signature)
    data = json.dumps(spec, indent=2) + "\n"
    key = hashlib.sha256(data.encode()).hexdigest()
    if reviewed is not None:
        if key != reviewed:
            raise ValueError("reader inputs changed during review")
        with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as out:
            out.write(data)
        # A temporary file starts at 0600. Changing the mode would split
        # the first step from the rest of an otherwise identical stack.
        replacement = Path(out.name)
        try:
            replacement.chmod(path.stat().st_mode & 0o777)
            replacement.replace(path)
        finally:
            replacement.unlink(missing_ok=True)
    return key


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
    if (root / "tools/project-inputs.json").is_file():
        gate = runpy.run_path(str(ROOT / "tools/integration_gate.py"))
        if gate["audited_commands"](root) is None:
            print("Project checks will run separately. Review changed readers before landing "
                  "with python3 tools/preflight.py --review-inputs in the changed checkout.",
                  file=sys.stderr)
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
    try:
        if sys.argv[1:] == ["--review-inputs"]:
            key = review_inputs(ROOT)
            print("Review dynamic file access and document dependencies before recording with",
                  "python3 tools/preflight.py --record-inputs", key)
            sys.exit(0)
        if len(sys.argv) == 3 and sys.argv[1] == "--record-inputs":
            review_inputs(ROOT, sys.argv[2])
            sys.exit(0)
    except ValueError as error:
        sys.exit(str(error))
    sys.exit(0 if early(Path(sys.argv[1]).resolve()) else 1)
