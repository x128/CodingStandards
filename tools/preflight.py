"""Check source references and fault targets before any long integration work."""
from pathlib import Path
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


def check(root, lib, world):
    ways = runpy.run_path(str(ROOT / "tools/whole-way.py"))
    faults = runpy.run_path(str(root / "tools/faults.py"))["FAULTS"]
    errors = []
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
    print(f"{root.parent.name}: {len(errors)} errors across 3 source checks and {len(faults)} fault targets")
    return not errors


if __name__ == "__main__":
    sys.exit(0 if early(Path(sys.argv[1]).resolve()) else 1)
