"""Run a candidate's own entry point, recording callbacks that actually returned."""
from pathlib import Path
import json
import runpy
import sys


def observe(script, arguments, receipt):
    sys.argv = [script, *arguments]
    sys.path[0] = str(Path(script).resolve().parent)
    completed = []

    def observed(name, fn):
        def run(*args, **kwargs):
            result = fn(*args, **kwargs)
            if name != "files" or result == []:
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
    sys.setprofile(entry)
    try:
        runpy.run_path(script, run_name="__main__")
    except SystemExit as error:
        if error.code not in (0, None):
            raise
    finally:
        sys.setprofile(None)
    Path(receipt).write_text(json.dumps(sorted(completed)))


if __name__ == "__main__":
    observe(sys.argv[2], sys.argv[3:], sys.argv[1])
