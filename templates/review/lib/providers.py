"""One independent call. Only a confirmed quota event permits a second client."""
import hashlib
import json
from pathlib import Path
import os
import sys
import subprocess


CLAUDE_MODELS = json.loads(Path(__file__).with_name("claude-models.json").read_text())


def claude_model(name="opus"):
    """Resolve the project's family names and previous default, preserving custom choices."""
    for family, model in CLAUDE_MODELS.items():
        if name in (family, f"claude-{family}-5-5"):
            return model
    return name


class Interrupted(RuntimeError):
    """The primary hit quota. Save completed steps even if the backup failed differently."""


class Quota(Interrupted):
    """No result from this client. Never use a partial answer."""


def checkpoint(step, *inputs):
    """Keep only complete work on quota failure, outside the project files."""
    root = subprocess.run(["git", "rev-parse", "--git-path", "standards-pending"],
                          capture_output=True, text=True)
    folder = (Path.home() / ".cache" / "coding-standards" if root.returncode
              else Path(root.stdout.strip()))
    key = hashlib.sha256(json.dumps([str(Path.cwd()), inputs], sort_keys=True).encode()).hexdigest()
    return folder / f"{step}-{key}"


def save(path, value):
    if path:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_text(json.dumps(value))


def exhausted(event):
    if not isinstance(event, dict):
        return False
    kind = event.get("type")
    if kind == "rate_limit_event":
        info = event.get("rate_limit_info") or {}
        return (isinstance(info, dict) and info.get("status") == "rejected"
                and info.get("rateLimitType") in ("seven_day", "five_hour"))
    if kind == "result" and event.get("is_error") is True:
        return (event.get("api_error_status") == 429
                and str(event.get("result", "")).startswith("You've hit your limit"))
    if kind not in ("turn.failed", "error"):
        return False
    error = event.get("error", event)
    if not isinstance(error, dict):
        return False
    code = error.get("code")
    if code:
        return code in ("usage_limit_reached", "quota_exceeded")
    return str(error.get("message", "")).startswith("You've hit your usage limit.")


def invoke(call, role, *, record=None, report=False):
    """Explicit commands never enter here. Paired evaluations pin all calls to one client."""
    primary = os.environ.get("EVAL_PROVIDER", "claude")
    backup = os.environ.get("EVAL_FALLBACK")
    if primary not in ("claude", "codex") or backup not in (None, "", "claude", "codex"):
        raise ValueError("choose claude or codex for EVAL_PROVIDER and optional EVAL_FALLBACK")
    for client in dict.fromkeys([primary, backup] if backup else [primary]):
        def note(status):
            if record:
                with open(record, "a", encoding="utf-8") as log:
                    print(json.dumps(dict(role=role, provider=client, status=status)), file=log)
            print(f"{role}: {client} {status}", file=sys.stdout if report else sys.stderr)
        try:
            value = call(client)
        except Quota:
            note("quota reached")
            continue
        except Exception as error:
            note("failed")
            if client != primary:
                raise Interrupted(f"{role}: {primary} quota reached, {client} failed: {error}. "
                            f"Keep completed work. Restore authorized access to {client} and "
                            f"retry this step with EVAL_PROVIDER={client}.") from error
            raise
        note("completed")
        return value
    if backup and backup != primary:
        raise Quota(f"{role} incomplete. Both clients reached quota. Keep the records and "
                    "retry this step with an authorized account that has capacity.")
    other = "codex" if primary == "claude" else "claude"
    raise Quota(f"{role} incomplete. Keep the records. Select an available client with "
                f"EVAL_PROVIDER={other} before retrying this step. Restart paired comparisons "
                "on both revisions under the same provider.")


def claude(command, prompt, folder=None):
    """Check the envelope before accepting any text, including a partial verdict."""
    done = subprocess.run(command, input=prompt, text=True, capture_output=True, cwd=folder)
    if done.stderr:
        print(done.stderr.rstrip(), file=sys.stderr)
    try:
        reply = json.loads(done.stdout)
    except ValueError as error:
        raise ValueError(f"Claude exited {done.returncode} without JSON. Check CLI access "
                         "and authentication.") from error
    if exhausted(reply):
        raise Quota()
    if (done.returncode or not isinstance(reply, dict) or reply.get("is_error")
            or reply.get("subtype", "success") != "success"):
        status = reply.get("api_error_status") if isinstance(reply, dict) else None
        raise ValueError(f"Claude did not complete its turn (exit {done.returncode}, "
                         f"API status {status})")
    if "--model" in command and reply.get("modelUsage"):
        requested = command[command.index("--model") + 1]
        if requested in CLAUDE_MODELS.values() and requested not in reply["modelUsage"]:
            raise ValueError(f"Claude did not report the requested model {requested}")
    return reply
