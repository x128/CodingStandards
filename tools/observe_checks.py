"""Run a candidate's own entry point, recording callbacks that actually returned."""
from pathlib import Path
import json
import runpy
import sys


def observe(script, arguments, receipt):
    sys.argv = [script, *arguments]
    sys.path[0] = str(Path(script).resolve().parent)
    completed, failures = [], []

    def observed(name, fn):
        def run(*args, **kwargs):
            try:
                result = fn(*args, **kwargs)
            except Exception:
                failures.append(name)
                raise
            if name == "files" and result:
                failures.append(name)
            else:
                completed.append(name)
            return result
        return run

    def entry(frame, event, arg):
        if event != "call" or frame.f_code.co_name != "main" or frame.f_code.co_filename != script:
            return
        sys.setprofile(None)
        module = frame.f_globals
        module["WAYS"] = {name: observed(name, fn) for name, fn in module["WAYS"].items()}
        module["halved"] = observed("files", module["halved"])

    # Observe startup only. The candidate runs its normal CLI, including its entry point.
    code = 0
    sys.setprofile(entry)
    try:
        runpy.run_path(script, run_name="__main__")
    except SystemExit as error:
        code = error.code
    finally:
        sys.setprofile(None)
    Path(receipt).write_text(json.dumps([sorted(completed), sorted(failures)]))
    sys.exit(code)


if __name__ == "__main__":
    observe(sys.argv[2], sys.argv[3:], sys.argv[1])
