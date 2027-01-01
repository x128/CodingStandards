"""Coordinate the comparison from the base checkout. Scenario workers never load this module."""
from pathlib import Path
from types import SimpleNamespace
import ast
import hashlib
import json
import os
import re
import sys
import subprocess
import shutil
import tempfile


def label_change(before, after, name):
    """Only the displayed label may differ. Never excuse changed control flow."""
    found = False
    for section, rows in before.items():
        if isinstance(section, str) or not any(label == name for label, _ in rows):
            continue
        revised = after.get(section, [])
        if len(revised) != len(rows):
            return False
        for (old, call), (new, replacement) in zip(rows, revised):
            if (old, call) == (new, replacement):
                continue
            if old != name or not new or new in before or not new.replace(" ", "").isalnum():
                return False
            if len(call) < 2 or call[1] != f'"{old}"' or call[0] not in {"check", "holds", "says", "never_says"}:
                return False
            expected = [call[0], f'"{new}"', *call[2:]]
            # The inventory keeps both shell spelling and parsed arguments.
            # Only replace the display label in each representation.
            if "argv:" in call:
                label = call.index("argv:") + 2
                if label >= len(call) or call[label] != old:
                    return False
                expected[label] = new
            if replacement != tuple(expected):
                return False
            found = True
    return found


ASSIGNMENT = re.compile(r'([a-z][a-z0-9_]*)=([a-zA-Z0-9_.-]+)')
VALUE_CHECK = re.compile(r'holds "([^"$`\\]+)" test "\$([a-z][a-z0-9_]*)" = ([a-zA-Z0-9_.-]+)')


def added_assertions(left, right):
    """Inserted setup must not be able to change any existing observation."""
    # Matching traces cannot prove which operands ran inside a command.
    # Only literal variable comparisons are independent of new directories,
    # command status and line numbers. Unknown programs require review.
    for raw in left:
        line = raw.strip(" \t")
        if line and not ASSIGNMENT.fullmatch(line) and not VALUE_CHECK.fullmatch(line):
            return []
    pending = iter(left)
    expected = next(pending, None)
    names = []
    for line in right:
        if line == expected:
            expected = next(pending, None)
            continue
        if re.fullmatch(r' *mkdir -p [a-zA-Z0-9_-]+', line):
            continue
        match = re.fullmatch(r' *holds "([^"$`\\]+)" test (-[defsr] )?"?([a-zA-Z0-9_./$-]+)"?( = [a-zA-Z0-9_.-]+)?', line)
        if not match or line.count('"') not in (2, 4):
            return []
        names.append(match[1])
    return names if expected is None else []


def expectation(line):
    """Only literal expectations may vary. Preserve the observed exit code and log."""
    quoted = r'"([^"$`\\]+)"'
    match = re.fullmatch(r' *(check|says|never_says) +' + quoted +
                         r' +(?:(\d+) +)?' + quoted + r'( +.*)?', line)
    if not match:
        return None
    helper, name, status, message, source = match.groups()
    if (helper == "check") != bool(status) or not message.strip():
        return None
    if status and (int(status) > 255 or not source or not source.strip().startswith(("$? ", '"$?" '))):
        return None
    return helper, name, source, message


def terminal_fixture(before, after):
    """Only literal data written immediately before a final, unchanged check.

    No shell operators, expressions called by a later command or changes to the
    assertion itself. The worker must still observe the exact same check.
    """
    left, right = before.split("\n"), after.split("\n")
    if len(left) != len(right):
        return None
    diff = [i for i, pair in enumerate(zip(left, right)) if pair[0] != pair[1]]
    if len(diff) != 1:
        return None
    i = diff[0]
    write = re.compile(r"""printf '[A-Za-z0-9_ .=/-]+\\n' >("\$[a-z][a-z0-9_]*/[.a-zA-Z0-9_/-]+")""")
    old, new = write.fullmatch(left[i]), write.fullmatch(right[i])
    if not old or not new or old[1] != new[1]:
        return None
    tail = "\n".join(left[i+1:]).rstrip("\n").replace("\\\n", " ")
    call = re.fullmatch(r'([a-z][a-z0-9_]*_check) "([^"$`\\]+)" [0-9]+ +"[^"$`\\]+" "\$([a-z][a-z0-9_]*)"', tail)
    if not call or not old[1].startswith('"$' + call[3] + "/"):
        return None
    return call[2]


def revised_groups(old, new):
    """Recognize literal fixture changes without permitting a different command."""
    if old.keys() != new.keys():
        return {}
    result = {}
    for group, body in old.items():
        if body == new[group]:
            continue
        last = terminal_fixture(body, new[group])
        if last:
            result[group] = [last]
            continue
        left, right = body.split("\n"), new[group].split("\n")
        if len(left) < len(right):
            names = added_assertions(left, right)
            if not names:
                return {}
            result[group] = names
            continue
        if len(left) != len(right):
            return {}
        names = []
        changed = set()
        revised_setup = False
        outputs = {}
        for one, two in zip(left, right):
            # A later compound test can take a different short-circuit
            # path even if the command and its exit status are identical.
            if revised_setup and one.strip() and not VALUE_CHECK.fullmatch(one.strip()):
                return {}
            # A change in setup can justify only the immediate observations
            # of its output. Any other operation may replace the file.
            if one == two and re.fullmatch(r' *grep -q [a-zA-Z0-9._-]+ "\$WORK/[a-zA-Z0-9._-]+"', one):
                continue
            if one != two:
                before = expectation(one)
                after = expectation(two)
                if before and after and before[:3] == after[:3]:
                    # Only a matching change to the fixture can justify
                    # a new expected output. Absence has no such witness.
                    source = (before[2] or "").split()
                    if before[0] == "check":
                        if not source or source.pop(0) not in ("$?", '"$?"'):
                            return {}
                    if (before[0] == "never_says" or len(source) != 1 or
                            outputs.get(source[0]) != (before[3], after[3])):
                        return {}
                    names.append(before[1])
                    continue
                write = r' *echo "([^"$`\\]+)" >("\$WORK/[a-zA-Z0-9._-]+")'
                fixture, replacement = re.fullmatch(write, one), re.fullmatch(write, two)
                if fixture and replacement and fixture[2] == replacement[2]:
                    outputs = {fixture[2]: (fixture[1], replacement[1])}
                    continue
            # Once the log changes, a later command may skip a check
            # without changing its trace. Only the literal reads above
            # are known to exercise the same operations on both files.
            if outputs and (one.strip() or two.strip()):
                return {}
            first, last = ASSIGNMENT.fullmatch(one.strip()), ASSIGNMENT.fullmatch(two.strip())
            if first and last and first[1] == last[1]:
                if one != two:
                    revised_setup = True
                    changed.add(first[1])
                continue
            first, last = VALUE_CHECK.fullmatch(one.strip()), VALUE_CHECK.fullmatch(two.strip())
            if first and last and first.groups()[:2] == last.groups()[:2]:
                if one != two or first[2] in changed:
                    names.append(first[1])
                    changed.discard(first[2])
            elif one != two:
                return {}
        if changed or not names:
            return {}
        result[group] = names
    return result


def completed_assertions(names, output):
    rows = [re.sub(r" \(exit [0-9]+\)$", "", row) for row in output.splitlines()]
    return all(rows.count("ok    " + name) == names.count(name) for name in set(names))


def record_assertions(program):
    """Observe the original helper arguments, including duplicate labels on different paths."""
    # Compare control flow as well as helper calls. This includes direct
    # shell tests and short-circuit conditions that never print a label.
    # Trace functions and subshells too. The six assertion helpers have
    # their own argument trace. A line number alone cannot distinguish
    # the branches of a one-line conditional.
    # Bash reports the resolved file at its first command. For definitions only,
    # the next DEBUG event carries the last argument of the completed load in $_.
    # Only use that fallback for a single operand. Never evaluate command text.
    snapshot = r"""
        _record_dispatch() {
            local _dispatch_word="$1" _dispatch_name _dispatch_default="";
            shift;
            while :; do
                case "${_dispatch_word%% *}" in
                    command|builtin|-p|--|[a-zA-Z_]*=*)
                        [[ "$_dispatch_word" == *" "* ]] || return 0;
                        _dispatch_word="${_dispatch_word#* }" ;;
                    *) break ;;
                esac;
            done;
            _dispatch_word="${_dispatch_word%% *}";
            case "$_dispatch_word" in
                \"*/*\")
                    case "$_dispatch_word" in
                        \"\$\{*\}/*\")
                            _dispatch_name="${_dispatch_word%%\}/*}";
                            _dispatch_name="${_dispatch_name:3}";
                            case "$_dispatch_name" in ""|[0-9]*|*[!a-zA-Z0-9_]*) return 1 ;; esac;
                            return 0 ;;
                        *\{*|*\(* ) return 1 ;;
                        *) return 0 ;;
                    esac ;;
                "\"\$@\""|"\$@"|"\"\${@}\""|"\${@}")
                    case "${1-}" in .|source|command|builtin) return 1 ;; *) return 0 ;; esac ;;
                "\"\$"*\"|"\$"*)
                    _dispatch_name="${_dispatch_word#\"}";
                    _dispatch_name="${_dispatch_name%\"}";
                    _dispatch_name="${_dispatch_name#?}";
                    _dispatch_name="${_dispatch_name#\{}";
                    _dispatch_name="${_dispatch_name%\}}";
                    case "$_dispatch_name" in
                        *\[@\]|*\[0\])
                            _dispatch_name="${_dispatch_name%\[?\]}";
                            case "$_dispatch_name" in
                                ""|[0-9]*|*[!a-zA-Z0-9_]*) return 1 ;;
                            esac;
                            case "$(builtin declare -p "$_dispatch_name" 2>/dev/null)" in
                                "declare -a "*) ;; *) return 1 ;;
                            esac ;;
                    esac;
                    case "$_dispatch_name" in
                        *:-*) _dispatch_default="${_dispatch_name#*:-}";
                              _dispatch_name="${_dispatch_name%%:-*}" ;;
                    esac;
                    case "$_dispatch_name" in
                        ""|*[!a-zA-Z0-9_]*) return 1 ;;
                    esac;
                    set -- "${!_dispatch_name:-$_dispatch_default}";
                    case "$_dispatch_word" in
                        \"*\") case "$1" in /*) return 0 ;; esac ;;
                    esac ;;
                *) set -- "$_dispatch_word" ;;
            esac;
            case "${1-}" in
                ""|.|source|command|builtin|*[!a-zA-Z0-9_./+-]*) return 1 ;;
            esac;
        };
        _assigned_path() {
            local _ap_rest="$1" _ap_word _ap_name _ap_value;
            while [[ "$_ap_rest" == *" "* ]]; do
                _ap_word="${_ap_rest%% *}";
                [[ "$_ap_word" == *=* ]] || break;
                _ap_name="${_ap_word%%=*}";
                case "$_ap_name" in ""|[0-9]*|*[!a-zA-Z0-9_]*) return 1 ;; esac;
                _ap_value="${_ap_word#*=}";
                case "$_ap_value" in
                    \"*\") _ap_value="${_ap_value#\"}"; _ap_value="${_ap_value%\"}" ;;
                esac;
                case "$_ap_value" in *[!a-zA-Z0-9_./+=\$\{\}-]*) return 1 ;; esac;
                _ap_rest="${_ap_rest#* }";
            done;
            _ap_word="${_ap_rest%% *}";
            case "$_ap_word" in "\"\$"*\" ) ;; *) return 1 ;; esac;
            _ap_name="${_ap_word:2:${#_ap_word}-3}";
            case "$_ap_name" in ""|[0-9]*|_ap_*|*[!a-zA-Z0-9_]*) return 1 ;; esac;
            [[ "${!_ap_name-}" == */* ]];
        };
        _record_shell_source() {
            local _src_word="${1#builtin }" _src_path="" _src_name _src_dir=. _src_tail;
            _src_word="${_src_word#* }";
            case "$_src_word" in
                \"*\")
                    _src_tail="${_src_word:1:${#_src_word}-2}";
                    case "$_src_tail" in
                        *\"*|*@*|*\\*|*\`*|*\(* ) ;;
                        *) if [[ "$3" == 1 ]]; then _pending_load="$BASH_SUBSHELL"; return 0; fi ;;
                    esac ;;
            esac;
            local _src_relative="\"\$(dirname \"\${BASH_SOURCE[0]}\")/";
            case "$_src_word" in
                "$_src_relative"*)
                    _src_path="${2%/*}/";
                    _src_word="\"${_src_word#"$_src_relative"}" ;;
            esac;
            case "$_src_word" in
                \"*) _src_tail="${_src_word#?}";
                     _src_word="${_src_tail%%\"*}";
                     case "${_src_tail#"$_src_word"}" in \"|\"\ *) ;; *) return 1 ;; esac ;;
                *) _src_word="${_src_word%% *}";
                   case "$_src_word" in *[!a-zA-Z0-9_./-]*) return 1 ;; esac ;;
            esac;
            case "$_src_word" in *[\\\`]*) return 1 ;; esac;
            while [[ "$_src_word" == *\$* ]]; do
                _src_path+="${_src_word%%\$*}"; _src_word="${_src_word#*\$}";
                case "$_src_word" in
                    \{*) _src_name="${_src_word#?}"; _src_name="${_src_name%%\}*}";
                         _src_word="${_src_word#*\}}";;
                    *) _src_tail="${_src_word#"${_src_word%%[!a-zA-Z0-9_]*}"}";
                       _src_name="${_src_word%"$_src_tail"}"; _src_word="$_src_tail" ;;
                esac;
                case "$_src_name" in ""|[0-9]*|_src_*|*[!a-zA-Z0-9_]*) return 1 ;; esac;
                _src_path+="${!_src_name-}";
            done;
            _src_path+="$_src_word";
            _snapshot_file "$_src_path";
        };
        _snapshot_file() {
            local _src_path="$1" _src_dir=.;
            [[ -f "$_src_path" && ! -L "$_src_path" ]] || return 1;
            case "$_src_path" in */*) _src_dir="${_src_path%/*}" ;; esac;
            _src_dir="$(cd -P -- "$_src_dir" && pwd -P)" || return 1;
            case "$_src_dir/" in "${SITE_LOG%/*}"/copy/*|"${SITE_LOG%/*}"/work/*) ;; *) return 1 ;; esac;
            builtin printf "%s\0" "$_src_path" "$PWD" "$(<"$_src_path")" >>"$SITE_LOG.sources";
        };
    """
    observer = r"""
        unset _pending_load;
        set -T; trap '_loaded_arg="${_-}";
        if [[ "${_pending_load-}" == "$BASH_SUBSHELL" ]]; then
            unset _pending_load;
            if (( ${#BASH_SOURCE[@]} > 1 )); then _loaded_arg="$BASH_SOURCE"; fi;
            _snapshot_file "$_loaded_arg" || builtin printf "\0\0\0" >>"$SITE_LOG.sources";
        fi;
        case "$BASH_COMMAND" in
            ". "*|"source "*|"builtin . "*|"builtin source "*|"command . "*|"command source "*)
                _record_shell_source "${BASH_COMMAND#command }" "$BASH_SOURCE" "${#BASH_SOURCE[@]}" || builtin printf "\0\0\0" >>"$SITE_LOG.sources" ;;
            *) case "${BASH_COMMAND%% *}" in
                [a-zA-Z_]*=*)
                    case "$BASH_COMMAND" in *" "*)
                        _assigned_path "$BASH_COMMAND" ||
                            builtin printf "%s\0" "$BASH_COMMAND" >>"$SITE_LOG.assignments" || exit 1 ;; esac ;;
                ":"|"["|"[["|"(("*|"!") ;;
                command|builtin|*[!a-zA-Z0-9_./+-]*)
                    _record_dispatch "$BASH_COMMAND" "$@" || builtin printf "\0\0\0" >>"$SITE_LOG.sources" ;;
            esac ;;
        esac;
        case "${FUNCNAME[0]:-}" in
            holds|check|says|never_says|record_holds|run_records) ;;
            *)
               builtin printf "%s\0" "$BASH_SOURCE" "${FUNCNAME[0]:-}" "$LINENO" "$BASH_COMMAND" >>"$SITE_LOG" || exit 1 ;;
        esac' DEBUG;
    """
    source = " ".join(line.strip() for line in (snapshot + observer).splitlines()) + " " + program.read_text()
    helper = r'^(holds|check|says|never_says|record_holds|run_records)\(\) \{$'
    def record(match):
        return match[0] + r""" builtin printf '%s\0' "${FUNCNAME[0]}" "${BASH_SOURCE[1]}" "${FUNCNAME[1]:-}" "${BASH_LINENO[0]}" "${BASH_LINENO[${#BASH_LINENO[@]}-2]}" "$#" "$@" >>"$ASSERTION_LOG" || exit 1"""
    program.write_text(re.sub(helper, record, source, flags=re.M))
    return source.split("\n")


def after_assignments(record):
    """Read past complete assignment words, not just the first token of a value."""
    text = record.decode()
    while prefix := re.match(r"[A-Za-z_][A-Za-z0-9_]*\+?=", text):
        i = prefix.end()
        closing = []
        while i < len(text):
            char = text[i]
            last = closing[-1] if closing else None
            if char.isspace() and not closing:
                break
            if char == last:
                closing.pop()
            elif last == "'":
                pass
            elif char == "\\":
                i += 1
            elif char == "`":
                raise ValueError("ambiguous command substitution")
            elif text.startswith("$(", i):
                closing.append(")")
                i += 1
            elif last != '"':
                if char in ("'", '"'):
                    closing.append(char)
                elif char == "(":
                    closing.append(")")
                elif char == ")":
                    raise ValueError("unbalanced assignment")
            i += 1
        if closing or i > len(text):
            raise ValueError("incomplete assignment")
        text = text[i:].lstrip()
    return text


def assignment_command(record):
    return first_command_word(after_assignments(record))


def first_command_word(text):
    if not text:
        return None
    words = command_words(text, traced=True)
    if not words:
        raise ValueError("unresolved command after assignment")
    return words[0]


def source_locations(target, program):
    """Only run-group positions can witness edits or receive line-specific exemptions."""
    worker = target / "copy"
    sources = {"run-group": program}

    # A quoted assignment can itself contain shell-looking text (e.g. jq filters).
    assignments = target / "sites.assignments"
    if assignments.exists():
        records = assignments.read_bytes().split(b"\0")
        if records[-1]:
            raise ValueError("incomplete assignment trace")
        for record in records[:-1]:
            # One quoted word containing a literal slash cannot expand to a
            # shell loader. Check before shlex discards the quotation marks.
            text = after_assignments(record)
            if re.match(r'"\$[A-Za-z_][A-Za-z0-9_]*/\$[A-Za-z_][A-Za-z0-9_]*"(?=\s|$)', text):
                continue
            word = first_command_word(text)
            if word is None:
                continue
            if re.fullmatch(r"\$[a-zA-Z_][a-zA-Z0-9_]*/[a-zA-Z0-9_./+-]+", word):
                continue
            if word in (".", "source", "builtin", "command") or not re.fullmatch(
                    r"[a-zA-Z0-9_./+-]+", word):
                raise ValueError("unverified load after an assignment")
    snapshotted = {}
    snapshots = target / "sites.sources"
    if snapshots.exists():
        fields = snapshots.read_bytes().split(b"\0")
        if fields[-1] or len(fields) % 3 != 1:
            raise ValueError("incomplete source snapshot")
        for raw, cwd, body in zip(fields[::3], fields[1::3], fields[2::3]):
            if not raw:
                raise ValueError("unresolved shell source")
            path = Path(os.fsdecode(raw))
            origin = (Path(os.fsdecode(cwd)) / path).resolve().relative_to(target)
            if len(origin.parts) < 2 or origin.parts[0] not in ("copy", "work"):
                raise ValueError("unverified source root")
            name = (str(origin.relative_to("copy")) if origin.parts[0] == "copy"
                    else ("work", str(origin.relative_to("work"))))
            if name == "run-group":
                raise ValueError("cannot source the instrumented driver")
            lines = body.decode().splitlines()
            snapshotted.setdefault(path, set()).add(name)
            if sources.setdefault(name, lines) != lines:
                raise ValueError("ambiguous shell source")

    def locate(source, function, raw):
        number = int(raw)
        path = Path(os.fsdecode(source))
        if path in snapshotted:
            choices = snapshotted[path]
            if len(choices) > 1:
                # A line number or the current working directory alone cannot
                # distinguish two sourced files. Require a unique declaration.
                # Any mention elsewhere is inconclusive, including alternate
                # function syntax, comments or dynamically constructed code.
                symbol = function.decode()
                choices = {key for key in choices if symbol and
                           any(symbol in line for line in sources[key])}
                if len(choices) == 1:
                    declaration = re.compile(r"^\s*(?:function\s+)?" + re.escape(symbol)
                                             + r"\s*\(\s*\)\s*\{")
                    if not any(declaration.match(line) for line in sources[next(iter(choices))][:number]):
                        raise ValueError("unverified function declaration")
            if len(choices) != 1:
                raise ValueError("ambiguous shell source")
            name, = choices
        elif path == worker / "run-group":
            name = "run-group"
        else:
            raise ValueError("unrecorded shell source")
        lines = sources[name]
        if not 1 <= number <= len(lines):
            raise ValueError("invalid shell position")
        line = lines[number - 1].strip()
        if name == "run-group":
            return number, line
        # A harmless insertion can shift the library too. Retain the source
        # and its exact invocation; repeated calls stay ordered in the trace.
        site = (name, line)
        return site, site

    return locate


def executed_sites(log, program, original, added):
    entries = log.read_bytes().split(b"\0")
    if len(entries) < 5 or len(entries) % 4 != 1 or entries[-1]:
        raise ValueError("incomplete command trace")
    locate = source_locations(log.parent, program)
    events = [(locate(source, function, n)[0], command)
              for source, function, n, command in zip(*(entries[i::4] for i in range(4)))]
    if not added:
        active = {n for n, _ in events}
        if len(program) != len(original) or any(
                n not in active for n, (old, new) in enumerate(zip(original, program), 1)
                if old != new):
            raise ValueError("inactive revision")
        return events
    # Align retained commands across insertions before comparing paths.
    mapping = {}
    for n, line in enumerate(program, 1):
        if len(mapping) < len(original) and line == original[len(mapping)]:
            mapping[n] = len(mapping) + 1
    if len(mapping) != len(original):
        raise ValueError("old command lost")
    return [(mapping.get(n, n), cmd) for n, cmd in events if n in mapping or isinstance(n, tuple)]


def operations(trace, program, target, added, names, *, exits=None, callers=None):
    # Compare only within this ephemeral pair. Never store arguments in a receipt.
    locate = source_locations(target, program)
    entries = trace.read_bytes().split(b"\0")
    if entries[-1]:
        raise ValueError("incomplete assertion trace")
    fields = iter(entries)

    def take():
        try:
            return next(fields)
        except StopIteration:
            raise ValueError("incomplete assertion record") from None

    calls, exercised = [], []
    while helper := take():
        number, line = locate(take(), take(), take())
        driver = int(take())
        if not 1 <= driver <= len(program):
            raise ValueError("invalid driver caller")
        count = int(take())
        if count < 0:
            raise ValueError("invalid argument count")
        args = [take().replace(os.fsencode(target), b"<worker>") for _ in range(count)]
        if isinstance(number, tuple):
            if callers is not None:
                callers.add(driver)
            calls.append((helper, number, line, args))
            continue
        if helper in {b"check", b"says", b"never_says"} and args and args[0].decode() in names:
            spec = expectation(line)
            if not spec or spec[:2] != (helper.decode(), args[0].decode()):
                raise ValueError("unverified assertion source")
            exercised.append(spec[1])
            if helper == b"check":
                expected = (exits or {}).get(spec[1])
                if len(args) != 5 or (expected is None and args[1] != args[3]) or (
                        expected is not None and (args[1], args[3]) != expected):
                    raise ValueError("exit status not observed")
                args = [args[0], args[-1]]
            else:
                args = args[:1] + args[2:]
            line = spec[:3]
        elif helper == b"holds" and args and args[0].decode() in names:
            exercised.append(args[0].decode())
            if added:
                continue
            if (len(args) != 5 or args[1] != b"test" or args[3] != b"=" or args[2] != args[4]
                    or not line.startswith('holds "' + args[0].decode() + '" test "$')):
                raise ValueError("unverified fixture revision")
            # Only the verified literal and its matching expectation may change.
            args[2] = args[4] = b"<fixture>"
            line = line.rsplit(" = ", 1)[0]
        # A revised expectation is interchangeable only at the same
        # invocation site. Insertions shift line numbers but may never
        # revise an existing expectation.
        site = None if added else number
        calls.append((helper, site, line, args))
    if any(True for _ in fields):
        raise ValueError("trailing assertion data")
    if sorted(exercised) != sorted(names):
        raise ValueError("missing or duplicate assertion")
    return calls


def verify_runner(base, candidate):
    """Compare both launchers on the same candidate shell source."""
    path = Path("templates/review/lib/selftest_groups.py")
    old, new = Path(base) / path, Path(candidate) / path
    if not old.exists() and not new.exists():
        return
    if not old.is_file() or not new.is_file() or new.is_symlink():
        raise ValueError("unverified group launcher")
    if old.read_bytes() == new.read_bytes():
        return
    # Keep module globals and imports separate. Include the bodies and
    # common setup so preserving just the group names is insufficient.
    probe = """
import hashlib, json, runpy, sys
from pathlib import Path
runner = runpy.run_path(sys.argv[1])
runner["pieces"].__globals__["ROOT"] = Path(sys.argv[2])
prefix, parts = runner["pieces"]()
jobs = runner["sections"](parts)
if not jobs:
    raise ValueError("empty group inventory")
import os, tempfile
from unittest.mock import patch
programs = {}
scope = runner["main"].__globals__
with tempfile.TemporaryDirectory() as folder:
    root = Path(folder)
    for name, body in jobs.items():
        program = root / "run-group"
        program.unlink(missing_ok=True)
        runner["write_program"](root, parts, body)
        programs[name] = hashlib.sha256(program.read_bytes()).hexdigest()
    from contextlib import nullcontext, redirect_stdout
    import io
    # Exercise the actual preparation, receipts and dispatch with tiny
    # shell bodies in a disposable library. No real project is loaded.
    (root / scope["LIB"]).mkdir(parents=True)
    scope.update(ROOT=root, inputs=lambda suite: ([], ["selftest.sh"]))
    wait = scope["STOP"].wait
    scope["STOP"].wait = lambda seconds: wait(min(seconds, 0.005))
    scope["selftest_context"].contexts = lambda: ("", "")
    scope["context"] = lambda: ""
    def exercise(folder, publish, failure):
        target = folder / ("a" * 64)
        target.unlink(missing_ok=True)
        os.environ["SELFTEST_PASS"] = str(target) if publish else ""
        result = runner["main"]()
        if bool(result) != bool(failure):
            sys.exit(0)
        if publish and not failure:
            expected = hashlib.sha256((target.name + ":").encode()).hexdigest().encode()
            if not target.is_file() or target.is_symlink() or target.read_bytes() != expected + bytes([10]):
                sys.exit(0)
        elif os.path.lexists(target):
            sys.exit(0)
    workers = dict(capacity=lambda: 4, worker=lambda stop: nullcontext(True))
    with patch.object(runpy, "run_path", return_value=workers), redirect_stdout(io.StringIO()):
        import shutil
        names = tuple(jobs)
        # Complementary partial runs must cover every job, regardless of scheduling order.
        # Also invalidate a previously passing command alongside other missing results.
        even, odd = set(names[::2]), set(names[1::2])
        trials = [("0", None, None), ("1", None, None), ("1", None, {names[0]}),
                  ("1", None, even), ("1", None, odd),
                  ("1", names[-1], even - {names[-1]}),
                  ("1", names[0], odd), ("1", names[0], None)]
        # Every command must also propagate its own failure through the
        # actual worker and publication path when all siblings have passed.
        trials.extend(("1", name, set()) for name in names)
        for mode, failing, missing in trials:
            parent = Path(tempfile.mkdtemp(dir=folder))
            required = set(names) if missing is None else set(missing)
            if missing is not None:
                shutil.copytree(success, parent / "groups")
                for record in (parent / "groups").iterdir():
                    if record.name.rpartition("-")[0] in missing and not record.suffix:
                        record.unlink()
            if failing:
                required.add(failing)
            sys.argv = ["probe", str(parent)]
            os.environ.update(SELFTEST_COPY=folder, SELFTEST_STACK=mode)
            lines = ["# suite: fixtures", ":"]
            for suite in scope["GROUPS"]:
                lines.append("# suite: " + suite)
                for name in jobs:
                    if name.split("-")[0] != suite:
                        continue
                    if "-" in name:
                        lines.append("# part: " + name.split("-", 1)[1])
                    lines.append('echo ran > "$WORK/ran"')
                    if name == failing:
                        lines.append('echo passed > "$WORK/finished"; exit 7')
            lines.extend(["# suite: finish", ":", ""])
            (root / scope["SCRIPT"]).write_text(chr(10).join(lines))
            exercise(parent, missing is not None, failing)
            ran = {name for name in jobs if (parent / (name+"-work") / "ran").is_file()}
            if missing is None and not failing:
                success = parent / "groups"
            if ran != required:
                sys.exit(0)
        # Cover every remaining count independently of shell execution.
        # Keep the actual scheduler and worker queue; only replace the body
        # and the expensive input scan. Every missing command must run once.
        os.environ["SELFTEST_STACK"] = "1"
        parent = Path(tempfile.mkdtemp(dir=folder))
        sys.argv = ["probe", str(parent)]
        cache = parent / "groups"
        cache.mkdir()
        keys = {name: hashlib.sha256(name.encode()).hexdigest() for name in names}
        def attempt(name, *args):
            calls.append(name)
            return name != failure
        scope.update(inventory=lambda env: keys, attempt=attempt)
        # Check the pool verdict separately. The final coverage check
        # can mask a worker reporting success after a failed attempt.
        import inspect
        pool = runner["run_groups"]
        extra = {"acquire": workers["worker"]} if "acquire" in inspect.signature(pool).parameters else {}
        calls, failure = [], names[0]
        if pool(names[:1], 1, parent, cache, "", **extra) or calls != [failure]:
            sys.exit(0)
        for count in range(len(names), -1, -1):
            required = names[:count]
            for failure in ([None, required[-1]] if count else [None]):
                for publish in (False, True):
                    calls = []
                    exercise(parent, publish, failure)
                    if sorted(calls) != sorted(required):
                        sys.exit(0)
            if count:
                name = required[-1]
                (cache / (name + "-" + keys[name])).write_text(keys[name])
print(hashlib.sha256(json.dumps([prefix, parts, jobs, programs], sort_keys=True).encode()).hexdigest())
"""
    def inventory(runner):
        return subprocess.check_output(
            [sys.executable, "-IB", "-c", probe, str(runner.resolve()), str(Path(candidate).resolve())],
            cwd=runner.parent, timeout=30, text=True).strip()

    expected = inventory(old)
    if not re.fullmatch("[0-9a-f]{64}", expected) or inventory(new) != expected:
        raise ValueError("group launcher changed the declared self-test program")


def preserved(before, after):
    """Match actual invocations in order, preserving duplicate checks."""
    remaining = iter(after)
    return bool(before) and all(any(item == prior for item in remaining) for prior in before)


def revision_trace(program, trace, target, rows):
    calls = operations(trace, program, target, False, [])
    # Line numbers can move with fixture setup. Preserve the helper, the
    # actual source of each assertion and its expanded arguments instead.
    if not calls or not rows:
        raise ValueError("no observed assertions")
    return rows, [(helper, line, args) for helper, _, line, args in calls]


DATA_WRITE = re.compile(
    r" *(?:printf '[A-Za-z0-9 ./_=-]+\\n' *|cat *)>"
    r'("\$WORK/[A-Za-z0-9_][A-Za-z0-9_./-]*")(?: +<<\x27(\w+)\x27)?')


def replay_shape(body):
    """Keep shell conditions and embedded programs intact, including silent ones."""
    lines = iter(body.rstrip("\n").split("\n"))
    result = []
    for line in lines:
        write = DATA_WRITE.fullmatch(line)
        if write and bool(write[2]) == line.lstrip().startswith("cat"):
            content = [line]
            if write[2]:
                for data in lines:
                    content.append(data)
                    if data == write[2]:
                        break
                    if not re.fullmatch(r"[A-Za-z0-9 ./_=-]*", data):
                        return None
                else:
                    return None
            result.append((write[1], content))
        elif "<<" in line or line.endswith("\\"):
            # Never reinterpret code inside an opaque embedded program as data.
            result.extend([line, *lines])
            break
        else:
            result.append(line)
    return result


def additions(old, new):
    """Match original lines in order. Preserve duplicates across disjoint edits."""
    matched = 0
    extra = []
    for index, line in enumerate(new):
        if matched < len(old) and old[matched] == line:
            matched += 1
        else:
            extra.append(index)
    return extra if matched == len(old) else []


def inserted_observations(old, new):
    original = old.splitlines(keepends=True)
    lines = new.splitlines(keepends=True)
    added = additions(original, lines)
    if not added:
        return None
    # A physical line is not an execution site for a continued command.
    # Compare actual calls and expanded arguments on the full replay instead.
    if any(lines[i].rstrip("\n").endswith("\\") for i in added):
        return None
    # Setup inserted anywhere may disable a silent operand in the retained suffix.
    if not direct_observations(replay_shape("".join(original[added[0]:]))):
        return None
    names = []
    for index in added:
        line = lines[index]
        case = re.match(r'^\s*(check|says|never_says|holds|record_holds|run_records)\s+"([^"$\x60\\]+)"', line)
        if case:
            names.append((case[1], case[2]))
    return tuple(names)


def command_words(command, *, traced=False):
    """Allow shell formatting changes in the DEBUG trace, including redirects."""
    import shlex
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    if traced:
        # Bash already removed comments. A # in ${#array[@]} is part of the expansion.
        lexer.commenters = ""
    return tuple(lexer)


def verify_insertion(program, trace, target, original, expected, output, sites):
    """Verify every added command, including calls to previously unknown wrappers."""
    extra = {index + 1 for index in additions(original, program)}
    if not extra:
        raise ValueError("the worker did not preserve the old program")
    executed = {(n, command_words(cmd.decode())) for n, cmd in executed_sites(sites, program, program, False)
                if n in extra}
    for number in extra:
        words = command_words(program[number - 1])
        if words and (number, words) not in executed:
            raise ValueError("an appended command did not run in full")
    calls = operations(trace, program, target, False, [])
    actual = []
    for helper, number, _, args in calls:
        if number not in extra:
            continue
        if not args or (helper == b"check" and (len(args) != 5 or args[1] != args[3])):
            raise ValueError("appended check has no matching result")
        actual.append((helper.decode(), args[0].decode()))
    if (tuple(actual) != expected or not completed_assertions([name for _, name in expected], output)
            or any(line.startswith("FAIL  ") for line in output.splitlines())):
        raise ValueError("missing or failed appended observation")



def retained_program(old, new):
    """The first changed input can affect every subsequent decision."""
    before, after = replay_shape(old), replay_shape(new)
    if not before or not after or len(after) < len(before):
        return False
    # DEBUG sees the compound command, not the operands it actually tested.
    # After an edited write allow only direct observations. Never infer the
    # execution of conditions inside other commands from their exit status.
    start = len(before)
    for i, (a, b) in enumerate(zip(before, after)):
        if a != b:
            if not (isinstance(a, tuple) and isinstance(b, tuple) and a[0] == b[0]):
                return False
            start = min(start, i)
    return direct_observations(after[start:])


def direct_observations(items):
    if items is None:
        return False
    for item in items:
        if isinstance(item, tuple):
            continue
        if not item.strip():
            continue
        if re.fullmatch(r' *holds "[^"$\x60\\]+" test -[sfedr] "\$(?:WORK|LIB_DIR)(?:/[A-Za-z0-9_./-]+)?"', item):
            continue
        spec = expectation(item)
        if not (spec and spec[0] in ("says", "never_says") and
                re.fullmatch(r' +"\$WORK/[A-Za-z0-9_./-]+"', spec[2] or "")):
            return False
    return True



def revised_command(before, after):
    """One direct invocation feeds the same exit and output assertion in both programs."""
    left, right = before.splitlines(), after.splitlines()
    if len(left) != len(right):
        return None
    changed = [i for i, pair in enumerate(zip(left, right)) if pair[0] != pair[1]]
    if len(changed) != 1 or changed[0] + 1 >= len(left):
        return None
    i = changed[0]
    spec = expectation(left[i+1])
    if not spec or spec[0] != "check" or not direct_observations(replay_shape("\n".join(left[i+2:]))):
        return None
    # Keep redirection and the check linked. No shell lists, expansions of
    # arbitrary expressions, interpreter snippets or substituted exit codes.
    source = re.fullmatch(r' +(?:"\$\?"|\$\?) +("\$WORK/[A-Za-z0-9_./-]+")', spec[2])
    if not source:
        return None
    commands = []
    for line in (left[i], right[i]):
        if not line.endswith(">" + source[1]):
            return None
        call = line[:-(1 + len(source[1]))].strip()
        if not re.fullmatch(r'(?:[A-Za-z0-9_./=:+-]+|"\$(?:LIB_DIR|WORK)/[A-Za-z0-9_./-]+")'
                            r'(?: +(?:[A-Za-z0-9_./=:+-]+|"\$(?:LIB_DIR|WORK)/[A-Za-z0-9_./-]+"))*', call):
            return None
        words = command_words(call)
        if not words or not (words[0].startswith("$LIB_DIR/") or
                len(words) >= 2 and words[0] in ("bash", "sh", "python3") and words[1].startswith("$LIB_DIR/")):
            return None
        commands.append(line.strip())
    return commands, spec[1]


def verify_command(program, sites, trace, target, revision, candidate):
    """Use a stable location only after the actual command and assertion both ran."""
    commands, label = revision
    calls = operations(trace, program, target, False, [])
    checks = [(n, args) for helper, n, _, args in calls
              if helper == b"check" and args and args[0].decode() == label]
    if len(checks) != 1:
        raise ValueError("the revised command needs a unique observation")
    number, args = checks[0]
    command = commands[int(candidate)]
    if (not isinstance(number, int) or number < 2 or len(args) != 5 or args[1] != args[3]
            or program[number - 2].strip() != command):
        raise ValueError("the observed status does not belong to the revised command")
    actual = [cmd for n, cmd in executed_sites(sites, program, program, False) if n == number - 1]
    if len(actual) != 1 or command_words(actual[0].decode()) != command_words(command):
        raise ValueError("the revised command was not run directly")
    return number - 1


def replay_commands(sites, program, verified=None, replacements=()):
    """Match observed shell commands even when line numbers moved."""
    events = executed_sites(sites, program, program, False)
    def normalized(command):
        for marked, original_body in replacements:
            command = command.replace(marked, original_body)
        return command
    commands = []
    for number, command in events:
        if isinstance(number, tuple):
            commands.append((number[0], command))
        elif not DATA_WRITE.fullmatch(program[number - 1]):
            commands.append(None if number == verified else normalized(command))
    return commands



def changed_expectations(before, after):
    """Allow literal messages and exit codes to change only at the same observation site."""
    left, right = before.splitlines(), after.splitlines()
    if len(left) != len(right):
        return {}
    edits = {}
    for a, b in zip(left, right):
        if a == b:
            continue
        old, new = expectation(a), expectation(b)
        if not old or not new or old[:3] != new[:3] or old[0] not in ("says", "check"):
            return {}
        name = old[1]
        if name in edits or (old[3] != new[3] and (old[3] in new[3] or new[3] in old[3])):
            return {}
        statuses = (None, None)
        if old[0] == "check":
            statuses = tuple(line.split('"')[2].strip() for line in (a, b))
        if old[3] == new[3] and statuses[0] == statuses[1]:
            return {}
        edits[name] = ((old[3], statuses[0]), (new[3], statuses[1]))
    return edits


def contrast_result(run, work, edits, crossed, candidate_program):
    """A crossed run must fail precisely the changed assertions and nothing else."""
    rows = run.stdout.splitlines()
    failed = [row for row in rows if row.startswith("FAIL  ")]
    if not crossed:
        return not failed and run.returncode == 0 and (work / "finished").read_bytes() == b"passed\n"
    expected = []
    for name, pair in edits.items():
        message, status = pair[candidate_program]
        actual = pair[not candidate_program][1]
        if status is None:
            expected.append(f"FAIL  {name}: no «{message}» — log follows")
        else:
            expected.append(f"FAIL  {name}: expected exit {status} and «{message}», "
                            f"got exit {actual} — log follows")
    return (run.returncode == 1 and not (work / "finished").exists()
            and failed == expected and rows[-1:] == [f"{len(edits)} case(s) failed"])


PYTHON_BLOCK = re.compile(
    r"^(python3 [^\n]*<<'(\w+)'[^\n]*\n)(.*?)(^\2$)", re.M | re.S)
COPY_LIST = re.compile(r'(?m)^([ \t]*(?:&& )?cp "[^"\n]+/")(\{[\w.,-]+\})( [\w./-]+/ *\\?)$')


def same_setup_value(expr, original, literals):
    """Prove the same primitive input without evaluating candidate code."""
    try:
        if isinstance(expr, ast.Name):
            value = literals[expr.id]
        elif (isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name)
              and expr.func.id == "sum" and len(expr.args) == 1 and not expr.keywords):
            source = expr.args[0]
            items = literals[source.id] if isinstance(source, ast.Name) else ast.literal_eval(source)
            if not isinstance(items, (list, tuple)) or not all(type(v) is int for v in items):
                return False
            value = sum(items)
        else:
            value = ast.literal_eval(expr)
    except (ValueError, KeyError, TypeError):
        return False
    return type(value) is type(original) and value == original


def retains_statements(old, new):
    """Preserve all executable statements and nesting, including non-assert checks."""
    names = {node.id for node in ast.walk(old) if isinstance(node, ast.Name)}
    names.update(node.name for node in ast.walk(old) if isinstance(node, (ast.ClassDef, ast.FunctionDef)))
    callbacks = set()
    literals = {}
    remaining = iter(old.body)
    expected = next(remaining, None)
    for statement in new.body:
        if isinstance(statement, ast.FunctionDef) and statement.name not in names and not statement.decorator_list:
            if (statement.args.defaults or any(statement.args.kw_defaults)
                    or statement.returns or any(isinstance(n, ast.arg) and n.annotation
                                                for n in ast.walk(statement))):
                return False
            callbacks.add(statement.name)
            names.add(statement.name)
            continue
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
            target = statement.targets[0]
            if isinstance(target, ast.Name) and target.id not in names:
                try:
                    literals[target.id] = ast.literal_eval(statement.value)
                except (ValueError, TypeError):
                    return False
                names.add(target.id)
                continue
        # A newly supplied fixture callback may follow the original arguments.
        for node in ast.walk(statement):
            if (isinstance(node, ast.Call) and node.args and isinstance(node.args[-1], ast.Name)
                    and node.args[-1].id in callbacks):
                node.args.pop()
        if expected is not None and ast.dump(statement) == ast.dump(expected):
            expected = next(remaining, None)
            continue
        if expected is None and isinstance(statement, ast.Assert):
            # Added observations cannot alter the execution of earlier checks.
            if any(isinstance(n, (ast.NamedExpr, ast.Call)) for n in ast.walk(statement)):
                return False
            continue
        # A literal setup value can instead be computed from literal inputs.
        if (isinstance(statement, ast.Assign) and isinstance(expected, ast.Assign)
                and len(statement.targets) == len(expected.targets) == 1
                and isinstance(expected.targets[0], ast.Name)
                and ast.dump(statement.targets[0]) == ast.dump(expected.targets[0])
                and isinstance(expected.value, ast.Constant)
                and same_setup_value(statement.value, expected.value.value, literals)):
            expected = next(remaining, None)
            continue
        return False
    return expected is None


def embedded_revision(before, after):
    """Match the unchanged shell and verify each changed Python check at runtime."""
    left, right = (list(PYTHON_BLOCK.finditer(body)) for body in (before, after))
    if not left or len(left) != len(right):
        return None
    shell, candidate = [PYTHON_BLOCK.sub(r"\1\4", body) for body in (before, after)]
    copies = []
    for a, b in zip(COPY_LIST.finditer(shell), COPY_LIST.finditer(candidate)):
        if a[2] == b[2]:
            continue
        if not preserved(a[2][1:-1].split(","), b[2][1:-1].split(",")):
            return None
        candidate = candidate.replace(b[0], b[1] + a[2] + b[3], 1)
        copies.append((b[2], a[2]))
    if candidate != shell:
        return None
    changes = []
    for a, b in zip(left, right):
        if a[3] == b[3]:
            continue
        try:
            trees = [ast.parse(block[3]) for block in (a, b)]
        except SyntaxError:
            return None
        checks = [sorted((n for n in ast.walk(tree) if isinstance(n, ast.Assert)),
                         key=lambda n: n.lineno) for tree in trees]
        if not checks[0] or not retains_statements(*trees):
            return None
        changes.append(((a[3], b[3]), checks))
    return (changes, copies) if changes else None


def affected_programs(before, after):
    """Observe unchanged Python assertions that may receive different shell input."""
    left, right = (list(PYTHON_BLOCK.finditer(body)) for body in (before, after))
    if len(left) != len(right):
        return None
    changes = []
    for a, b in zip(left, right):
        if a[3] != b[3]:
            return None
        if before[:a.start(3)] == after[:b.start(3)]:
            continue
        try:
            tree = ast.parse(a[3])
        except SyntaxError:
            return None
        checks = sorted((n for n in ast.walk(tree) if isinstance(n, ast.Assert)), key=lambda n: n.lineno)
        if not checks:
            return None
        changes.append(((a[3], b[3]), [checks, checks]))
    return changes


def mark_embedded(worker, plan, candidate):
    """Require a positive observation after every assert in each changed block."""
    source = worker.read_text()
    marks, replacements = [], []
    for index, (bodies, checks) in enumerate(plan[0]):
        body = bodies[candidate]
        if source.count(body) != 1:
            raise ValueError("ambiguous embedded program")
        lines = body.splitlines(keepends=True)
        for node in checks[candidate]:
            key = f"{index}-{node.lineno}"
            marks.append(key)
            line = lines[node.end_lineno - 1]
            if len(line.rstrip().encode()) != node.end_col_offset:
                raise ValueError("ambiguous assertion ending")
            lines[node.end_lineno - 1] = line.rstrip() + (
                f"; __import__('os').write(2, b'\\nasserted {key}\\n')\n")
        # Exit zero inside a callback can skip checks after the last assert.
        marks.append(f"{index}-0")
        lines.append(f"\n__import__('os').write(2, b'\\nasserted {index}-0\\n')\n")
        marked = "".join(lines)
        source = source.replace(body, marked)
        replacements.append((marked.encode(), bodies[0].encode()))
    worker.write_text(source)
    if candidate:
        replacements.extend((new.encode(), old.encode()) for new, old in plan[1])
    return marks, replacements


def ambiguous_tail(line):
    # These count bytes or matching lines. Keep nested operands and any
    # subsequent shell commands visible to the command-string check.
    remaining = line.replace("$(wc -c <", "$(wc <").replace("$(grep -c . ", "$(grep . ")
    return "[[" in line or " -c " in remaining


def check_full_replay(original, program, trace, target, output):
    """Check individual observation sites after replay, never by label alone."""
    from difflib import SequenceMatcher
    # A library call can mark the last observation, but cannot prove a
    # changed assertion at the same line in the driver.
    callers = set()
    calls = operations(trace, program, target, False, [], callers=callers)
    active = {number for _, number, _, _ in calls if isinstance(number, int)}
    if not calls or any(line.startswith("FAIL  ") for line in output.splitlines()):
        raise ValueError("no complete record of checks")
    last = max(active | callers)
    while last < len(program) and program[last - 1].endswith("\\"):
        last += 1
    # Require evidence for each changed shell assertion, including new ones
    # behind a guard. Retained calls are compared separately, with arguments.
    helper = re.compile(r"(?:^|[;&|() \t])(holds|says|never_says|check|record_holds|run_records)\s+")
    for mode, start, end, left, right in SequenceMatcher(None, original, program, autojunk=False).get_opcodes():
        if mode == "equal":
            continue
        # A command after the last observation can fail without affecting
        # the suite's failure counter. Its exit status alone is not evidence.
        if any(line.strip() and not line.lstrip().startswith("#")
               for line in program[max(left, last):right]):
            raise ValueError("unobserved work after the final check")
        for index in range(left, right):
            if helper.search(program[index]) and index + 1 not in active:
                raise ValueError("unobserved changed assertion")
        # A shell command event cannot prove which inner operands ran.
        # Reject ambiguous tail effects even if the group happened to pass.
        if any(ambiguous_tail(line) for line in original[end:]
               if not line.startswith("echo passed ")):
            raise ValueError("unverified conditional after setup")


def shared_setup(old, new, key):
    """A new part inherits the existing suite's setup, never a sibling's test body."""
    suite, separator, _ = key.partition("-")
    if not separator or old["fixtures"] != new["fixtures"]:
        return ""
    marker = re.compile(r"^# part: \w+\n", re.M)
    before = marker.split(old.get(suite, ""), maxsplit=1)
    after = marker.split(new.get(suite, ""), maxsplit=1)
    if len(before) == len(after) == 2 and before[0] == after[0]:
        return before[0]
    return ""


def verified_revision(here, change, load, workers, *, requested=None, require_replay=False, paired=None):
    """Use the original group launcher on both checkouts. Never publish a suite pass."""
    runner = Path(here, "templates/review/lib/selftest_groups.py")
    if runner.is_symlink() or not runner.is_file():
        return False
    path = sys.path[:]
    try:
        groups = load(runner, "original_groups")
    finally:
        sys.path[:] = path
    try:
        prefix, old = groups.pieces()
        groups.ROOT = Path(change).resolve()
        launcher, new = groups.pieces()
    except ValueError:
        # A partial or malformed suite cannot prove a revision.
        return False
    if prefix != launcher or old["finish"] != new["finish"]:
        return False
    # A DEBUG event describes a compound command, not the operands
    # actually reached. Only the standard failure counter is independent
    # of the revised inputs. Never excuse a line-sensitive revision.
    counter = '[ "$FAILURES" -eq 0 ] || { echo "$FAILURES case(s) failed"; exit 1; }'
    if old["finish"].strip() != counter:
        return False
    if any("LINENO" in section for parts in (old, new) for section in parts.values()):
        return False
    previous, current = groups.sections(old), groups.sections(new)
    extended = set()
    embedded = {}
    contrasts = {}
    insertions = {}
    commands = {}
    setup = old["fixtures"] != new["fixtures"]
    fresh = current.keys() - previous.keys()
    inherited = {key: shared_setup(old, new, key) for key in fresh}
    revised = {} if require_replay or setup or fresh else revised_groups(previous, current)
    replay = not revised
    if replay:
        if requested is None or previous.keys() - current.keys():
            return False
        revised = {key: [] for key in current if setup or previous.get(key) != current[key]}
        if not revised or not all(requested(key) for key in revised):
            return False
        # A skipped assertion must not disappear just because neither run reached it.
        for key in revised:
            additions = inserted_observations(old["fixtures"] + previous.get(key, inherited.get(key, "")),
                                              new["fixtures"] + current[key])
            if additions is not None and (additions or setup and previous.get(key) == current[key]):
                insertions[key] = additions
                if paired is not None:
                    paired.add(key)
                continue
            if key in fresh:
                return False
            if setup:
                extended.add(key)
                continue
            command = revised_command(previous[key], current[key])
            if command:
                commands[key] = command
                continue
            edits = changed_expectations(previous[key], current[key])
            if edits:
                contrasts[key] = edits
                continue
            if not retained_program(previous[key], current[key]):
                plan = embedded_revision(previous[key], current[key])
                if not plan:
                    extended.add(key)
                    continue
                embedded[key] = plan
                if paired is not None:
                    paired.add(key)
    if paired is not None:
        paired.update(extended)
    plans = embedded.copy()
    for key in extended:
        plan = affected_programs(old["fixtures"] + previous[key], new["fixtures"] + current[key])
        if plan is None:
            return False
        if plan:
            plans[key] = (plan, [])
    observed = {}
    original_inputs = {}
    originals = {}
    failures = []
    trials = [(here, "original"), (change, "candidate")]
    if replay:
        trials.insert(1, (change, "original on candidate"))
    if contrasts:
        trials.append((here, "candidate on original"))
    candidates_run = set()
    for root, trial in trials:
        groups.ROOT = Path(root).resolve()
        for group, names in revised.items():
            version = trial
            if version == "candidate" and group in candidates_run:
                continue
            if group in embedded and version == "original on candidate":
                continue
            if group in fresh and version != "candidate":
                continue
            edits = contrasts.get(group)
            if version == "candidate on original" and not edits:
                continue
            try:
                with tempfile.TemporaryDirectory() as folder, workers()["worker"]() as acquired:
                    if not acquired:
                        return False
                    target = Path(folder).resolve()
                    worker, work = target / "copy", target / "work"
                    groups.prepare(group, worker)
                    if version == "original on candidate":
                        groups.write_program(worker, old, previous[group])
                    elif version == "candidate on original":
                        groups.write_program(worker, new, current[group])
                    work.mkdir()
                    home = target / "home"
                    (home / ".claude").mkdir(parents=True)
                    env = dict(groups.selftest_context.worker_environment(), TMPDIR=str(target),
                               HOME=str(home), CLAUDE_CONFIG_DIR=str(home / ".claude"), GIT_CONFIG_NOSYSTEM="1")
                    # A replay can install the old program twice. Compare the
                    # actual disposable copies, including the script, before
                    # tracing. A changed expectation still needs both contrasts.
                    if replay and not edits and version in ("original", "original on candidate"):
                        try:
                            # The normal suite fingerprint changes permissions.
                            # Here both original programs must see untouched files.
                            modes = [(str(p.relative_to(worker)), p.lstat().st_mode)
                                     for p in sorted(worker.rglob("*"))]
                            key = groups.tree_key(worker, sorted(worker.iterdir()), prefix,
                                                  json.dumps(modes), json.dumps(
                                                      groups.selftest_context.worker_environment(),
                                                      sort_keys=True))
                        except (OSError, ValueError):
                            key = None
                        if version == "original":
                            original_inputs[group] = key
                        elif key and not failures and group in observed and original_inputs.get(group) == key:
                            # No command has run in this candidate copy. Restore its
                            # own program and use this grant for its required run.
                            groups.write_program(worker, new, current[group])
                            version = "candidate"
                            candidates_run.add(group)
                    program = record_assertions(worker / "run-group")
                    sites = target / "sites"
                    sites.touch(mode=0o600)
                    env["SITE_LOG"] = str(sites)
                    if group in fresh:
                        # Compare a new part against the unmodified shared fixture and finish.
                        groups.write_program(worker, old, inherited[group])
                        originals[group] = record_assertions(worker / "run-group")
                        groups.write_program(worker, new, current[group])
                        program = record_assertions(worker / "run-group")
                    trace = target / "assertions"
                    trace.touch(mode=0o600)
                    env["ASSERTION_LOG"] = str(trace)
                    replacements = ()
                    if group in plans:
                        marks, replacements = mark_embedded(worker / "run-group", plans[group],
                                                            version == "candidate")
                        # Shell trace positions refer to the instrumented worker.
                        program = (worker / "run-group").read_text().split("\n")
                    originals.setdefault(group, program)
                    run = subprocess.run(["bash", worker / "run-group", work],
                                         stderr=subprocess.PIPE if group in plans else None, cwd=work, env=env,
                                         stdout=subprocess.PIPE, text=True, timeout=600, umask=0o022)
                    if group in plans:
                        reached = re.findall(r"^asserted ([0-9]+-[0-9]+)$", run.stderr, re.M)
                        if reached != marks:
                            return False
                    # Changing one fixture can disable other checks behind a
                    # conditional. Preserve their order and multiplicity as well.
                    rows = [row.replace(str(target), "<worker>") for row in run.stdout.splitlines()
                            if row.startswith("ok    ")]
                    if edits:
                        crossed = " on " in version
                        candidate = version.startswith("candidate")
                        if not contrast_result(run, work, edits, crossed, candidate):
                            raise ValueError("unexpected failures in changed expectations")
                        # The program supplies the expected status. The checkout
                        # supplies the actual one, even when running the opposite test.
                        exits = {name: (pair[candidate][1].encode(), pair[root == change][1].encode())
                                 for name, pair in edits.items() if pair[candidate][1] is not None}
                        calls = operations(trace, program, target, False, list(edits), exits=exits)
                        labels = [f"{name} (exit {exits[name][0].decode()})" if name in exits else name
                                  for name in edits]
                        unchanged = [r for r in rows if r[6:] not in labels]
                        if not crossed and any(rows.count("ok    " + name) != 1 for name in labels):
                            raise ValueError("missing changed assertion")
                        if observed.setdefault(group, (unchanged, calls)) != (unchanged, calls):
                            raise ValueError("unrelated observation changed")
                        continue
                    added = len(previous.get(group, "").split("\n")) < len(current[group].split("\n"))
                    expected = [] if added and root == here else names
                    if (run.returncode or not (work / "finished").is_file()
                            or (work / "finished").read_bytes() != b"passed\n"
                            or not completed_assertions(expected, run.stdout)):
                        failures.append(f"{version} {group}: group failed or assertions missing")
                        continue
                    try:
                        if replay:
                            if group in insertions and version == "candidate":
                                verify_insertion(program, trace, target, originals[group], insertions[group], run.stdout, sites)
                            if group in extended and version == "candidate":
                                check_full_replay(originals[group], program, trace, target, run.stdout)
                            verified = None
                            if group in commands:
                                verified = verify_command(program, sites, trace, target, commands[group],
                                                          version == "candidate")
                            seen = (*revision_trace(program, trace, target, rows),
                                    replay_commands(sites, program, verified, replacements))
                            original = observed.setdefault(group, seen)
                            if not all(preserved(a, b) for a, b in zip(original, seen)):
                                raise ValueError("a prior observation was lost or changed")
                            continue
                        path = executed_sites(sites, program, originals[group], added)
                        terminal = terminal_fixture(previous[group], current[group])
                        calls = operations(trace, program, target, added, [] if terminal else expected)
                        if terminal:
                            checks = [args for helper, _, _, args in calls if helper == b"check"
                                      and args and args[0] == terminal.encode()]
                            if len(checks) != 1 or len(checks[0]) != 5 or checks[0][1] != checks[0][3]:
                                raise ValueError("unverified terminal check")
                    except (ValueError, StopIteration, IndexError):
                        failures.append(f"{version} {group}: cannot verify assertion arguments")
                        continue
                    rows = [row for row in rows if row not in {"ok    " + name for name in expected}
                            and not any(row.startswith("ok    " + name + " (exit ") for name in expected)]
                    before_rows, before_calls, before_path = observed.setdefault(group, (rows, calls, path))
                    # revised_groups accepted only single literal edits.
                    # Every unchanged line must execute the same commands.
                    changed_path = len(path) != len(before_path) or any(
                        n != old or (cmd != prior and (added or isinstance(n, tuple) or
                                                      program[n-1] == originals[group][n-1]))
                        for (n, cmd), (old, prior) in zip(path, before_path))
                    if changed_path or rows != before_rows or calls != before_calls:
                        failures.append(f"{version} {group}: executed checks differ")
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                failures.append(f"{version} {group}: {type(error).__name__}")
    for failure in failures:
        print(failure, file=sys.stderr)
    return not failures


def has_link(root):
    """External targets can change while the Git tree remains identical."""
    def failed(error):
        raise error
    root = Path(root)
    for folder, dirs, names in os.walk(root, onerror=failed):
        dirs[:] = [name for name in dirs if name not in {".git", "__pycache__"}]
        for name in dirs + names:
            path = Path(folder, name)
            if path.is_symlink():
                # Standard Claude skill links point at the same tracked skill.
                if (path.parent == root / ".claude/skills" and
                        os.readlink(path) == "../../.agents/skills/" + name):
                    continue
                return True
    return False


def same_worker_program(before, after):
    """The trusted slot manager runs code, never its source or traceback text."""
    import marshal
    before, after = Path(before), Path(after)
    if (before.is_symlink() or after.is_symlink() or not before.is_file()
            or not after.is_file() or before.stat().st_mode != after.stat().st_mode):
        return False
    source = before.read_bytes()
    if source != Path(__file__).with_name("check_workers.py").read_bytes():
        return False
    # Compare compiled programs including constants, exception tables and
    # line positions. Never execute the candidate to decide equivalence.
    def program(data):
        return marshal.dumps(compile(data, "check_workers.py", "exec", dont_inherit=True, optimize=0))
    return program(source) == program(after.read_bytes())


def imported_names(source, *, audited=False):
    """Include aliases, relative imports and literal dynamic imports."""
    names = set()
    # A loader may be aliased, passed to a callback or given a name
    # computed at run time. A literal inventory cannot bound its reads.
    loaders = {"import_module", "__import__", "run_module"}
    tree = ast.parse(source)
    if not audited:
        # A script can read test modules as files instead of importing
        # them. Only a literal filename bounds an unaudited loader.
        fixed = {call.func for call in ast.walk(tree) if isinstance(call, ast.Call)
                 and call.args and isinstance(call.args[0], ast.Constant)
                 and isinstance(call.args[0].value, str)}
        for node in ast.walk(tree):
            if (isinstance(node, ast.alias) and node.name == "run_path" or
                    node not in fixed and (isinstance(node, ast.Name) and node.id == "run_path" or
                                           isinstance(node, ast.Attribute) and node.attr == "run_path")):
                return None
    for node in ast.walk(tree):
        if ((isinstance(node, ast.Name) and node.id in loaders)
                or (isinstance(node, ast.Attribute) and node.attr in loaders)
                or (isinstance(node, ast.alias) and node.name in loaders)):
            return None
        if isinstance(node, ast.ImportFrom) and node.module:
            names.update(node.module.split("."))
        if isinstance(node, (ast.ImportFrom, ast.Import)):
            for alias in node.names:
                names.update(alias.name.split("."))
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            # A reviewed JSON filename is data, not a dotted module path.
            # Full command filenames are still matched in the source.
            if not (audited and node.value.endswith(".json")):
                names.update(Path(node.value).name.split("."))
    return names


def executable_lines(source):
    """Only for reviewed scripts. A diagnostic may mention another command."""
    return "\n".join(line for line in source.split("\n")
                     if not line.lstrip().startswith("#") and not re.fullmatch(
                         r'\s*(?:\|\|\s*)?echo "(?!.*\$\()[^"\\`]*" >&2', line))


def command_inputs(root, *, dependencies=None, reviewed=None):
    """Trace commands from the integration driver and the installed project.

    This is a conservative inventory for the reader audit, not permission to
    skip a test. Indirect reads are guarded by the audited driver fingerprint.
    """
    import re
    sources = {}
    for folder in ("tools", "templates/review/lib"):
        for path in (root / folder).iterdir():
            if path.suffix in (".py", ".sh"):
                sources[path.relative_to(root).as_posix()] = path
    tests = {key for key, path in sources.items() if path.name.startswith(("test_", "test-"))}
    names = {path.name: key for key, path in sources.items()}
    if len(names) != len(sources) or any(p.is_symlink() for p in sources.values()):
        return set()
    active = {key for key, path in sources.items() if path.name in {
        "whole-way.py", "integration_gate.py", "faults.py", "check_workers.py",
        "observe_checks.py", "check_reach.py", "stack.py", "selftest_context.py",
        "selftest_groups.py", "preflight.py", "merge.sh", "scripts-key.sh"}}
    # Publication helpers are checked independently by merge.sh at each
    # step. They are not dependencies of the common project scenarios.
    # The driver parses the self-test inventory. Only the separate
    # self-test runner executes the commands appearing inside its cases.
    active.add("templates/review/lib/selftest.sh")
    todo = [key for key in active if key not in {"templates/review/lib/selftest.sh", "tools/merge.sh"}]
    for folder in ("templates/review/project", "templates/agents", ".githooks"):
        todo.extend(p.relative_to(root).as_posix() for p in (root / folder).rglob("*")
                    if p.is_file() and p.suffix != ".md")
    todo.append("update.sh")
    # Only the executing checker can classify a mention as non-executable.
    # A changed reader cannot carry over the old classification.
    try:
        audit = json.loads(Path(__file__).with_name("project-inputs.json").read_text())
    except (OSError, ValueError):
        audit = {}
    if reviewed is None:
        reviewed = audit.get("fixed_paths", {})
    while todo:
        key = todo.pop()
        data = (root / key).read_bytes()
        source = data.decode()
        audited = reviewed.get(key) == hashlib.sha256(data).hexdigest()
        excluded = (audit.get("non_inputs", {}).get(key, {}) if audited and
                    audit.get("fixed_paths", {}).get(key) == reviewed.get(key) else {})
        # A command run only after landing is still an input to local
        # tests and recovery. Exclude only this reviewed edge from the
        # project graph. Every other caller is scanned independently.
        # A routine inventory refresh cannot renew this separate review.
        late = audit.get("after_merge", {}).get(key, {})
        if audited and late.get("sha256") == reviewed.get(key):
            excluded = set(excluded) | set(late.get("commands", {}))
        # An appended note cannot change which modules the audited driver
        # loads. Keep scanning the full source for explicit file references.
        if key == "tools/whole-way.py" and not audited:
            driver = Path(__file__).with_name("whole-way.py").read_bytes()
            audited = (reviewed.get(key) == hashlib.sha256(driver).hexdigest()
                       and data.startswith(driver + b"\n")
                       and all(not line.strip(b" \t") or line.lstrip(b" \t").startswith(b"#")
                               for line in data[len(driver):].replace(b"\r", b"\n").split(b"\n")))
        imports = imported_names(source, audited=audited) if key.endswith(".py") else set()
        # A permission entry describes a command the user may run. It does
        # not execute it. A changed generator loses this reviewed distinction.
        # A Python key like "batch" does not import a shell script. These
        # exact readers use full filenames for shell commands.
        literal_shell = audited and key in {
            "templates/review/lib/permissions.py", "tools/integration_gate.py"}
        if key == "templates/review/project/settings.example.json":
            settings = json.loads(source)
            # Hooks can execute commands. Only the permission patterns are inert.
            if isinstance(settings, dict):
                settings.pop("permissions", None)
                source = json.dumps(settings)
        # Settings comments and the reviewed shell library's explanatory
        # lines are not command reads. Keep every line in the fingerprint.
        if key == "templates/review/project/land.conf":
            source = "\n".join(line for line in source.split("\n") if not line.lstrip().startswith("#"))
        if audited and key in {"templates/review/lib/common.sh", "templates/review/lib/autotests.sh"}:
            source = executable_lines(source)
        for name, child in names.items():
            if child in active or child in excluded:
                continue
            imported = imports is None or (Path(name).stem in imports and not (
                literal_shell and name.endswith(".sh")))
            if imported or name in source or (name.endswith(".py") and
                                  re.search(r"\b(?:from|import)\s+" + re.escape(name[:-3]) + r"\b", source)):
                active.add(child)
                todo.append(child)
    if dependencies is not None:
        dependencies.update(active & tests)
    return set(sources) - active - tests


def project_test_inputs(root, *, reviewed=None):
    root = Path(root)
    if not (root / "update.sh").is_file() or not (root / "templates/review/lib").is_dir():
        return set()
    linked = set()
    command_inputs(root, dependencies=linked, reviewed=reviewed)
    return linked


def local_test(path):
    if path.is_symlink() or not path.is_file():
        return False
    if re.fullmatch(r"test-[a-zA-Z0-9_-]+[.]sh", path.name):
        return True
    return (re.fullmatch(r"test_[a-zA-Z0-9_]+[.]py", path.name)
            and not path.stat().st_mode & 0o111)


def shell_reads_inputs(data, changed=None, root=None):
    """Literal file tests read one named path. Unknown shell commands may read any."""
    for line in data.split(b"\n"):
        line = line.strip(b" \t")
        if not line or line.startswith(b"#"):
            continue
        probe = re.fullmatch(rb"test -[defsr] ([a-zA-Z0-9_./-]+)", line)
        if probe and changed is not None and root is not None and b"/" not in probe[1]:
            target = root / os.fsdecode(probe[1])
            if target.name != changed.name and not target.is_symlink() and target.is_file():
                continue
        if not re.fullmatch(rb"(?:true|false|:|exit [0-9]+|set -[eux]+|set -[eux]*o pipefail|echo [a-zA-Z0-9_. -]+)", line):
            return True
    return False


def literal_library(root, name):
    """Only plain library scripts with no file reads can be omitted from the reader list."""
    if not re.fullmatch(r"templates/review/lib/[a-zA-Z0-9_-]+[.]sh", name):
        return False
    script = root / name
    if script.is_symlink() or not script.is_file():
        return False
    data = script.read_bytes()
    if data.startswith(b"#!") and data.split(b"\n", 1)[0] not in (
            b"#!/bin/bash", b"#!/bin/sh", b"#!/usr/bin/env bash"):
        return False
    return not shell_reads_inputs(data)


def scenario_signature(root, commands, *, reviewed=None):
    """Fingerprint the audited readers, including dynamic loaders and the project scripts."""
    digest = hashlib.sha256()
    linked = project_test_inputs(root, reviewed=reviewed)
    # A top-level helper may be passed to an interpreter without an
    # executable bit. Only passive release data can vary independently.
    extra = sorted(path.name for path in root.iterdir()
                   if not path.name.startswith(".") and path.is_file()
                   and path.name not in {"VERSION", "update.sh"}
                   and path.suffix not in {".md", ".txt", ".csv"})
    for folder in ("tools", "templates", ".githooks", "update.sh", *extra):
        top = root / folder
        for path in sorted(top.rglob("*") if top.is_dir() else [top]):
            key = path.relative_to(root)
            if "__pycache__" in key.parts or key.as_posix() in commands:
                continue
            if key.as_posix() == "tools/project-inputs.json":
                continue
            if path.is_symlink():
                return None
            if not path.is_file() or path.suffix == ".md":
                continue
            # Only unreferenced test modules are local. Each
            # revision is scanned for consumers and executed separately.
            # A change in the driver that discovers them still invalidates
            # the audit, as does a symlink or an executable replacement.
            if path.parent == root / "tools" and local_test(path) and key.as_posix() not in linked:
                continue
            suite = key.as_posix() == "templates/review/lib/selftest.sh"
            if not suite and literal_library(root, key.as_posix()):
                continue
            digest.update(os.fsencode(key) + b"\0")
            data = path.read_bytes()
            if suite:
                # The project driver reads the case inventory but never runs
                # the suite bodies. Keep the launcher in the reader audit.
                # Suite selection, replay and snapshot_key use the full file.
                prefix, marker, _ = data.partition(b"\nexit 0\n\n# suite: fixtures\n")
                if marker:
                    data = prefix + marker
            # Match same_checker for subsequent steps. The edited checker
            # itself still runs in isolation with both raw versions.
            if key.as_posix() == "tools/whole-way.py":
                try:
                    data = ast.dump(ast.parse(data)).encode()
                except SyntaxError:
                    return None
            digest.update(hashlib.sha256(data).digest())
    return digest.hexdigest()


def audited_commands(root, *, reviewed=None):
    """An old audit cannot authorize a different workflow, even for an indirect read."""
    try:
        manifest = root / "tools/project-inputs.json"
        if not manifest.is_file() or manifest.is_symlink():
            return None
        spec = json.loads(manifest.read_text())
        commands = (set(spec["standalone"]) if "standalone" in spec else command_inputs(root, reviewed=reviewed))
        signature = scenario_signature(root, commands, reviewed=reviewed)
        if signature and signature == spec["readers"]:
            return commands
        print("Integration readers changed. Recheck command dependencies before sharing.", file=sys.stderr)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def standalone_commands(root):
    return audited_commands(root) or set()


def matching_snapshot(snapshot, base, candidate, ignored, added):
    """Compare every entry except individually verified additions, using the base reader."""
    expected = snapshot([base], ignore_content=ignored)
    if not added:
        return expected == snapshot([candidate], ignore_content=ignored)

    def omit(parent, names):
        return {name for name in names if name in {".git", "__pycache__"}
                or (Path(parent, name).relative_to(candidate) in added
                    and not Path(parent, name).is_symlink() and Path(parent, name).is_file())}

    with tempfile.TemporaryDirectory() as tmp:
        view = Path(tmp, "candidate")
        shutil.copytree(candidate, view, symlinks=True, ignore=omit)
        # A new directory may also contain an unrelated file. Never hide that subtree.
        for path in sorted(added, key=lambda p: len(p.parts), reverse=True):
            entry = view / path
            if entry.is_symlink():
                return False
            if entry.is_dir():
                if any(entry.iterdir()):
                    return False
                entry.rmdir()
        return expected == snapshot([view], ignore_content=ignored)


def same_project_readers(base, candidate, snapshot_key):
    """Share only audited commands and independent additions. Shell and text probes
    compare their own inputs independently of this decision."""
    base, candidate = Path(base), Path(candidate)
    commands = standalone_commands(base)
    if not commands:
        return False
    # The audited project runner never discovers unit modules. A newly
    # added test still runs locally. Require every other file (including
    # the checker, scripts and audit itself) to match the base exactly.
    added, existing = set(), set()
    for path in (candidate / "tools").iterdir():
        if not local_test(path):
            continue
        key = path.relative_to(candidate)
        if os.path.lexists(base / key):
            if local_test(base / key):
                existing.add(key)
        else:
            added.add(key)
    inventory = standalone_commands(candidate)
    if inventory != commands:
        from stack import standalone_addition
        additions = inventory - commands
        if not standalone_addition(additions, base, candidate, standalone_commands):
            return False
        added.update(map(Path, additions))
    if added or existing:
        # Top-level README is not installed. Keep its file type, mode,
        # presence and all other data in the comparison.
        notes = {Path("README.md")} if all((r / "README.md").is_file() and
                not (r / "README.md").is_symlink() for r in (base, candidate)) else set()
        notes.update(existing | {Path(name) for name in commands})
        return matching_snapshot(snapshot_key, base, candidate, notes, added)
    ignored = {Path(key) for key in commands}
    return snapshot_key([base], ignore_content=ignored) == snapshot_key(
        [candidate], ignore_content=ignored)


def integration_batches(changes, checked_locally=()):
    """Attach an already checked test-only prefix to the next project run.

    The base runner compared the assembled programs, checked each report
    and selected local tests on every checkout. Those tests can read both
    steps without the project itself ever executing the suite body.
    """
    suite = "templates/review/lib/selftest.sh"
    pending = None
    programs, readers = set(), set()
    def replayed(index):
        files, effects = changes[index]
        if (files == {suite} and checked_locally and suite in checked_locally[index]
                and effects and not effects.intersection({"project", "integration data", "unaudited reader"})):
            return {key for key in effects if key.startswith("worker:")}
        return set()

    def candidates():
        for group in project_batches(changes, checked_locally):
            # Disjoint readers may already have grouped several workers.
            # Apply the same collision checks at every worker boundary,
            # without splitting a group that also contains project edits.
            if len(group) > 1 and all(replayed(i) for i in group):
                for i in group:
                    yield range(i, i + 1)
            else:
                yield group

    for batch in candidates():
        files, effects = changes[batch.start]
        jobs = replayed(batch.start) if len(batch) == 1 else set()
        prefix = bool(jobs)
        if pending is not None:
            # Never cross a checker edit, a missing proof, a replacement
            # of an earlier reader or a second edit to the same worker.
            attach = (len(batch) == 1 and effects and files and not readers.intersection(files)
                      and not any(p.startswith("tools/") and not Path(p).name.startswith(
                          ("test_", "test-")) for p in files)
                      and "templates/review/lib/selftest_groups.py" not in files
                      and "unaudited reader" not in effects
                      and (suite not in files or (prefix and programs.isdisjoint(jobs))))
            if attach:
                batch = range(pending.start, batch.stop)
            else:
                yield pending
            if not attach or not prefix:
                programs.clear()
                readers.clear()
                pending = None
        if prefix:
            pending = batch
            programs.update(jobs)
            readers.update(effects - jobs)
        else:
            yield batch
    if pending is not None:
        yield pending


def project_batches(changes, checked_locally):
    """Use a shared tip only within a contiguous run of independent changes.

    Each entry holds touched paths and affected behaviours determined by the
    base. Unknown effects and checker changes must stand alone. Keep both
    sides of a collision observable even when a later change restores a file.
    """
    paths, effects = set(), set()
    has_workflow = has_document = has_module = has_workers = False
    start = 0
    for index, (files, behaviours) in enumerate(changes):
        local = checked_locally[index] if checked_locally else ()
        behaviours = behaviours or set()
        uncertain = {"unaudited reader", "integration data"}.intersection(behaviours)
        alone = (not files or not behaviours or uncertain or any(p.startswith("tools/") and p not in local
                 and not Path(p).name.startswith(("test_", "test-")) for p in files))
        # Repeated document edits get individual reference probes. Compiling a
        # helper alone cannot rule out a behaviour change hidden by a later edit.
        # A later edit to an installed prompt can hide broken behaviour
        # even if both versions contain valid command references.
        documents = {path for path in local if path.endswith(".md")
                     and not path.startswith(("templates/", ".agents/skills/", ".claude/skills/"))}
        # Local replay distinguishes disjoint programs in the same suite.
        # Preserve their individual effects and all other file collisions.
        suite = "templates/review/lib/selftest.sh"
        workers = suite in local and any(key.startswith("worker:") for key in behaviours)
        if workers:
            files = files - {suite}
        # A workflow can read an ordinary document at runtime. Reference
        # checks alone cannot prove that the earlier checkout worked.
        workflow = any(p not in local and p.startswith("templates/review/lib/") and not p.endswith(".md")
                       for p in files)
        document = any(p.endswith(".md") for p in files)
        module = any(p.startswith(("tools/test_", "tools/test-")) for p in files)
        if (alone or (workflow and has_workflow) or paths.intersection(files) or effects.intersection(behaviours)
                or (workflow and (has_document or has_module or has_workers))
                or ((document or module or workers) and has_workflow)):
            if start < index:
                yield range(start, index)
            paths.clear()
            effects.clear()
            has_workflow = has_document = has_module = has_workers = False
            start = index
        if alone:
            yield range(index, index + 1)
            start += 1
        else:
            has_workflow |= workflow
            has_workers |= workers
            has_document |= document
            has_module |= module
            paths.update(files.difference(documents))
            effects.update(behaviours.difference(documents))
    if start < len(changes):
        yield range(start, len(changes))


def check_transition(here, change, result, diagnostics, USER_ASKS, asks_of_user, cases_of,
                     lost_cases, says_why, load=None, check_workers=None, *, include_replay=False):
    """Distinguish a missing replay from a failed attempt to read the inventory."""
    inventory_unknown = False
    missing_replay = False
    try:
        verify_runner(here, change)
        before, after = cases_of(here), cases_of(change)
        silent = sorted({case for case in lost_cases(before, after)
                         if not (says_why(result, case) and label_change(before, after, case))})
        if silent and load and check_workers:
            def requested(group):
                return says_why(result, "revise " + group)
            multiline = "multiline shell source" in silent
            if (not multiline or "revise " in result) and verified_revision(
                    here, change, load, check_workers, requested=requested, require_replay=multiline):
                # Replay proves this revision only. Independent integration
                # probes still validate their own inputs before resuming.
                silent = []
        if "multiline shell source" in silent:
            inventory_unknown = True
            missing_replay = True
        if silent:
            diagnostics.append("restore missing self-test checks or explain a verified revision "
                               "(<case> — <why> for a rename, revise <group> — <why> for replay): "
                               + "; ".join(silent))
    except Exception as error:
        # Comparison only authorizes reuse. Its failure must not stop
        # independent checks. Interrupts still propagate to the caller.
        diagnostics.append(f"self-test coverage unverified: {type(error).__name__}: {error}")
        inventory_unknown = True
    asks = asks_of_user(change)
    if asks > USER_ASKS:
        diagnostics.append(f"the scripts turn to the user in {asks} places, and may in {USER_ASKS}: a "
                       "new stop is the loop's own, and says what the loop does next")
    return (inventory_unknown, missing_replay) if include_replay else inventory_unknown


def isolated_runner(root):
    """A local import can change a scenario without changing its source."""
    # The worker is loaded explicitly and compared separately. For any
    # additional local import we cannot certify its transitive inputs.
    folders = (Path(root), Path(root, "tools"))
    local = {item.name if item.is_dir() else item.name.split(".")[0]
             for folder in folders for item in folder.iterdir()}
    for name in ("whole-way.py", "check_workers.py"):
        script = folders[1] / name
        if not script.exists():
            continue
        for node in ast.walk(ast.parse(script.read_bytes())):
            if isinstance(node, ast.ImportFrom):
                if node.level or node.module.split(".")[0] in local:
                    return False
            if isinstance(node, ast.Import) and any(
                    alias.name.split(".")[0] in local for alias in node.names):
                return False
            if isinstance(node, ast.Name) and node.id == "__import__":
                return False
            if isinstance(node, ast.Attribute) and node.attr == "import_module":
                return False
    return True


# These scenarios use scripted review replies. They depend on the names
# and modes of installed instructions, but never on their wording. Update
# scenarios exercise template content; new scenarios also keep both copies.
SCRIPTED_REVIEW = {
    # every_file stages agents.conf, not the Markdown instructions.
    "files", "the level on", "other settings", "two tasks", "a second landing",
    "the base is taken in", "no network at the landing",
    "stops: another task's file", "stops: no review", "stops: a setting by hand",
    "stops: failed /qa", "stops: not what was asked", "stops: a red test",
    "findings, major, merge", "findings, major, push",
    "findings, blocker, push", "findings, nit, push",
}


def same_installation(roots, pattern, snapshot_key, *, scripted=False):
    omitted = set()
    if scripted:
        for path in roots[0].glob(pattern):
            if path.is_file() and not path.is_symlink() and not path.stat().st_mode & 0o111:
                omitted.add(path.relative_to(roots[0]))
    before, after = (snapshot_key([root], ignore_content=omitted) for root in roots)
    return before == after


def control_diagnostics(rejected, confirmed, description):
    if rejected & confirmed:
        yield description + " (confirmed failures): " + ", ".join(sorted(rejected & confirmed))
    if rejected - confirmed:
        yield description + " (unfinished checks): " + ", ".join(sorted(rejected - confirmed))


def run_gate(change, result, progress, fault_cache, full, history, failures, diagnostics, against, errors, *,
        HERE, USER_ASKS, ACTS, NAMES, WAYS, SHELL_PROBES, SOURCE_PROBES, TEXT_PROBES, announce,
        asks_of_user, cases_of, changed_ways, check_workers, failed_controls, fault_key, load,
        lost_cases, only_unit_tests_changed, progress_for, prove, reference_inputs, same, says_why,
        shell_inputs, snapshot_key, trusted_probe_tools, try_all, verified_faults,
):
    here = os.path.dirname(HERE)
    inventory_unknown, missing_replay = check_transition(
        here, change, result, diagnostics, USER_ASKS, asks_of_user, cases_of,
        lost_cases, says_why, load, check_workers, include_replay=True)
    # A rejected test inventory cannot earn a receipt. Keep independent
    # scenario diagnostics available through the explicit full run.
    if missing_replay and diagnostics and not full:
        return diagnostics + against
    if inventory_unknown:
        progress = fault_cache = None
    # Only the explanation above depends on the report. The outer decision
    # still binds its exact bytes. Share work only for identical input trees
    # under the runtime-specific cache owned by the base.
    inputs = None
    linked = True
    try:
        linked = has_link(here) or has_link(change)
        if linked:
            progress = fault_cache = None
            inventory_unknown = True
        if progress and fault_cache:
            inputs = snapshot_key([here, change])
            record = Path(fault_cache) / ("inputs-" + inputs)
            if record.is_file() and record.read_bytes() == inputs.encode():
                announce("These trees passed earlier. Rechecked the report.", flush=True)
                return diagnostics
        # stack.py scopes its scratch folder to the runtime and both Git trees.
        # Reuse the snapshot already computed above. Standalone callers retain
        # their own report-specific namespace.
        if inputs:
            progress = Path(progress) / inputs
            progress.mkdir(parents=True, exist_ok=True)
        else:
            progress = progress_for(progress, (here, change), result)
    except Exception as error:
        diagnostics.append(f"fixture snapshot unavailable: {type(error).__name__}: {error}")
        inventory_unknown = True
        progress = fault_cache = None
    if history is not None or fault_cache:
        try:
            root = Path(history) if history is not None else Path(fault_cache) / "retries"
            history = root / (inputs or snapshot_key([here, change]))
        except Exception as error:
            history = None
            announce(f"Retry order unavailable: {type(error).__name__}: {error}", diagnostic=True)
    its_check = os.path.join(change, "tools/whole-way.py")
    announce("── the ways, by the check as it was", flush=True)
    mode = SimpleNamespace(quick=False, full=full, errors=errors)
    failures.extend(try_all(change, None, mode, progress, history))
    failures.extend((name, f"{type(error).__name__}: {error}", []) for name, error in errors.items())
    failed = {name for name, _, _ in failures}
    confirmed = set()
    against += [f"{what}: {why}" for what, why, _ in failures]
    def unchanged(name):
        return (os.path.isfile(os.path.join(here, name))
                and os.path.isfile(os.path.join(change, name)) and same(here, change, name))

    shared = None
    original = Path(HERE, "whole-way.py")
    repeat = None
    share_probes = False
    equivalent_worker = None
    try:
        helper = "tools/check_workers.py"
        absent = all(not os.path.exists(os.path.join(root, helper)) for root in (here, change))
        worker_same = absent or unchanged(helper)
        if not worker_same and unchanged("tools/whole-way.py"):
            # A scenario may observe the text of an otherwise identical
            # helper. Require the complete source-reader analysis as well.
            worker_same = (same_worker_program(Path(here, helper), Path(change, helper))
                           and changed_ways(original, its_check, WAYS, sharing=True) == [])
            if worker_same:
                equivalent_worker = Path(helper).relative_to("tools")
        runner_same = (unchanged("tools/stand-ins/gh") and worker_same
                       and isolated_runner(here) and isolated_runner(change))
        checker_changed = (inventory_unknown or not runner_same
                           or original.stat().st_mode != Path(its_check).stat().st_mode)
        different_source = not checker_changed and original.read_bytes() != Path(its_check).read_bytes()
    except Exception as error:
        diagnostics.append(f"runner comparison unavailable: {error}")
        runner_same = different_source = False
        checker_changed = True
        progress = fault_cache = None
    if different_source:
        try:
            repeat = changed_ways(original, its_check, WAYS, sharing=True)
            share_probes = repeat is not None
            if not share_probes:
                # A changed input reader can invalidate mutation sharing without
                # affecting which ordinary scenarios need another execution.
                repeat = changed_ways(original, its_check, WAYS) or None
        except Exception as error:
            # Planning is optional. Do not lose independent failure reports
            # or grant any cached credit when the planner itself failed.
            diagnostics.append(f"repeat analysis failed: {type(error).__name__}: {error}")
            progress = fault_cache = None
        checker_changed = repeat != []
    revised = set()
    if checker_changed:
        new = load(its_check, "new")
        revised = {name for name, old in getattr(new, "REVISED_WAYS", {}).items()
                   if old not in WAYS}
        gone_callbacks = [name for mine, its in ((WAYS, new.WAYS), (ACTS, new.ACTS), (NAMES, new.NAMES))
                for name in mine if name not in its]
        if gone_callbacks:
            against.append("the check tries less than before: " + ", ".join(gone_callbacks))
        announce("── the ways, by the changed check", flush=True)
        if gone_callbacks or failed - {"files", *WAYS}:
            repeat = None
        if repeat:
            announce(f"Repeat {len(repeat)} of {len(WAYS)+1} ways: {', '.join(repeat)}", flush=True)
        command = [sys.executable, its_check, "--standards", change]
        for name in repeat or ():
            command.extend(["--only", name])
        expected = repeat or ["files", *new.WAYS]
        # A selective pass supplies no new verdict on the omitted controls.
        inherited = failed - set(expected)
        confirmed.update(inherited)
        failed = failed_controls(progress, "candidate checker", command, expected, confirmed, history,
                                 bool(repeat))
        against.extend(control_diagnostics(failed, confirmed, "candidate project checks"))
        failed |= inherited
    def inventory(directory, label, phase):
        try:
            entries = load(os.path.join(directory, "faults.py"), label).FAULTS
            if not isinstance(entries, dict):
                raise ValueError("expected named fault probes")
            for name, spec in entries.items():
                if not (isinstance(name, str) and name and isinstance(spec, (list, tuple))
                        and len(spec) == 4 and all(isinstance(field, str) for field in spec)
                        and spec[0] and spec[1]):
                    raise ValueError(f"invalid fault probe {name!r}")
            return entries
        except Exception as error:
            diagnostics.append(f"{phase} inventory unavailable: {error}")
            return None

    faults = inventory(HERE, "mine", "base")
    its_faults = inventory(os.path.join(change, "tools"), "its", "candidate")
    incomplete = faults is None or its_faults is None
    if incomplete:
        progress = fault_cache = None
        repeat = None
        faults = faults or {}
        its_faults = its_faults or {}
    # A fault goes only with its script.
    if not incomplete and (gone := sorted(name for name in set(faults) - set(its_faults) if os.path.exists(
            os.path.join(change, "templates/review/lib", faults[name][1])))):
        diagnostics.append("faults are no longer looked for: " + ", ".join(gone))
    # An unattributed failure leaves the entire batch unverified.
    clean = {"files", *(new.WAYS if checker_changed else WAYS)}
    # A removed original scenario is still a known failure. Report it
    # without treating unrelated, retained controls as unverified.
    if failed - clean - set(WAYS):
        return diagnostics + against
    clean -= failed
    # Missing callbacks are already reported. Independent controls still count.
    absent_ways = set(WAYS) - set(new.WAYS) if checker_changed else set()
    # Even a fault-only edit must still catch the old mutation. An unchanged checker
    # already tries identical mutations on the candidate below.
    # A missing inventory affects every probe. An unreadable input of
    # one source check invalidates only that comparison. Report the error
    # and keep both executions for that check without publishing receipts.
    full_batches = checker_changed or incomplete
    same_project = False
    unreadable = set()

    def equal_inputs(way, read, argument):
        try:
            old = read(here, argument)
            return old is not None and old == read(change, argument)
        except Exception as error:
            unreadable.add(way)
            diagnostics.append(f"{way}: probe inventory unverified: {error}")
            return False

    try:
        if not full_batches:
            same_shell = {way for way in SHELL_PROBES if equal_inputs(way, shell_inputs, way)}
            same_text = all(equal_inputs(way, reference_inputs, faults) for way in TEXT_PROBES)
            if unreadable:
                progress = fault_cache = None
        same_fixture = not linked and snapshot_key([here]) == snapshot_key([change])
        same_tools = trusted_probe_tools(HERE, change)
        # A proven non-executable edit counts as the same checker only for
        # selecting jobs. Stored evidence still requires the exact source.
        # A project edit can accompany an unrelated unit test. Compare
        # only the actual readers here. Never use this for saved evidence.
        same_readers = (same_tools or only_unit_tests_changed(here, change)
                        or trusted_probe_tools(HERE, change, equivalent=equivalent_worker,
                                               ignore_units=True)
                        or (share_probes and repeat == [] and
                            trusted_probe_tools(HERE, change, equivalent=Path(original.name),
                                                ignore_units=True)))
        # Installed scripts source each other. An identical mutation target
        # does not prove that the rest of the library behaved identically.
        same_scripted = False
        if same_readers and not same_fixture:
            libraries = [Path(root, "templates") for root in (here, change)]
            skills = [Path(root, ".agents/skills") for root in (here, change)]
            hooks = [Path(root, ".githooks") for root in (here, change)]
            attributes = [Path(root, ".gitattributes") for root in (here, change)]
            same_readers = (not any(path.is_symlink() for path in hooks + attributes)
                            and (not any(path.exists() for path in hooks) or
                                 (all(path.is_dir() for path in hooks) and
                                  snapshot_key(hooks[:1]) == snapshot_key(hooks[1:])))
                            and (not any(path.exists() for path in attributes) or unchanged(".gitattributes"))
                            and all(path.is_dir() and not path.is_symlink() for path in libraries)
                            and all(unchanged(name) for name in ("update.sh", "VERSION"))
                            and not any(path.is_symlink() or path.parent.is_symlink() for path in skills)
                            and (not any(path.exists() for path in skills)
                                 or all(path.is_dir() for path in skills)))

            def installed(scripted):
                return (same_installation(libraries, "agents/*.md", snapshot_key, scripted=scripted)
                        and (not skills[0].exists() or
                             same_installation(skills, "*/SKILL.md", snapshot_key, scripted=scripted)))

            if same_readers and not installed(False):
                same_readers = False
                same_scripted = not linked and installed(True)
        if not same_readers and not full_batches:
            same_readers = same_project_readers(here, change, snapshot_key)
        # A failed local callback still needs separate controls below.
        # It does not change inputs for callbacks outside the repeat set.
        local_edit = (repeat and share_probes and failed.issubset(repeat) and not absent_ways
                      and not diagnostics and not inventory_unknown
                      and only_unit_tests_changed(here, change, scenario_file=original.relative_to(here)))
        # Equal installed files permit a shared clean control. Only a
        # proven local checker edit can also share the injected faults.
        if (checker_changed and (repeat is None or share_probes) and not inventory_unknown
                and runner_same and not failed and not diagnostics and not against
                and not absent_ways and original.is_file() and not original.is_symlink()
                and not Path(its_check).is_symlink() and original.read_bytes() != Path(its_check).read_bytes()
                and original.stat().st_mode == Path(its_check).stat().st_mode):
            # local_edit already compared the complete project inventory,
            # modes and executable inputs. Documentation and unit bodies are
            # read separately. Never use this equivalence for a saved result.
            omitted = {original.relative_to(here)}
            same_project = local_edit or (
                snapshot_key([here], ignore_content=omitted)
                == snapshot_key([change], ignore_content=omitted))
        helpers = project_test_inputs(here) | project_test_inputs(change)
        if linked or any(not unchanged(name) for name in helpers):
            same_readers = same_project = local_edit = False
            progress = fault_cache = None
        old_key = fault_key(here, its_check, faults) if fault_cache and same_tools else None
        new_key = fault_key(change, its_check, its_faults)
        # Classify each target once, before filtering either batch.
        # Changed fault definitions also participate in the pairing below.
        identical = set()
        if not full_batches or (repeat and share_probes):
            identical = {name for name in {fault[1] for fault in faults.values()}
                         if unchanged("templates/review/lib/" + name)}
        # A previous successful candidate often becomes the next base. Retain the
        # earlier result only for that same fixture and pair of checker versions.
        prior = faults if full_batches else {
            key: fault for key, fault in faults.items()
            if its_faults.get(key) != fault or fault[1] not in identical
            or (fault[0] in SHELL_PROBES and fault[0] not in same_shell)
            or (fault[0] in TEXT_PROBES and not same_text)
            # Test the candidate project in full. An unchanged checker does not
            # also owe a baseline project run solely because the project changed.
            # Changed fault definitions and targets are handled above.
            or (fault[0] not in SOURCE_PROBES and not same_readers and not same_fixture
                and not (same_scripted and fault[0] in SCRIPTED_REVIEW))}
    except Exception as error:
        diagnostics.append(f"probe inventory unverified: {type(error).__name__}: {error}")
        full_batches = True
        same_project = False
        local_edit = False
        same_fixture = False
        old_key = new_key = None
        progress = fault_cache = None
        repeat = None
        prior = faults
    # Both mutation batches use the candidate executable. For a proven
    # local scenario edit, unchanged project scenarios still run on the
    # candidate. Only drop their duplicate baseline when the project inputs
    # agree. Full receipts above always include the original source bytes.
    base_controls = set(clean) if same_fixture else set()
    if same_project:
        # The installed project excludes whole-way.py. Only a proven
        # local edit can use its successful candidate control here.
        # Unknown checker behaviour still needs the old checkout.
        common = {key for key, fault in prior.items()
                  if fault[0] not in SOURCE_PROBES and fault[0] not in revised and its_faults.get(key) == fault}
        controls = sorted({prior[key][0] for key in common
                           if not local_edit or prior[key][0] in repeat})
        if local_edit:
            matched = set(controls) & clean & set(expected)
            base_controls.update(matched)
            controls = sorted(set(controls) - matched)
        blocked = set()
        if controls:
            command = [sys.executable, its_check, "--standards", here]
            for name in controls:
                command.extend(["--only", name])
            base_confirmed = set()
            blocked = failed_controls(progress, "base faults clean", command, controls,
                                      base_confirmed, history)
            base_controls.update(set(controls) - set(blocked))
            against.extend(control_diagnostics(blocked, base_confirmed, "original project checks"))
        # The original failure is already reported. A mutation cannot
        # establish a verdict when that scenario fails without it.
        reusable = common if share_probes and repeat is not None else set()
        prior = {key: fault for key, fault in prior.items()
                 if key not in reusable and fault[0] not in blocked}
    if local_edit:
        prior = {key: fault for key, fault in prior.items()
                 if fault[0] in SOURCE_PROBES or fault[0] in revised or fault[0] in repeat
                 or its_faults.get(key) != fault}
    if absent_ways:
        prior = {key: fault for key, fault in prior.items() if fault[0] not in absent_ways}
        its_faults = {key: fault for key, fault in its_faults.items() if fault[0] not in absent_ways}
    if failed:
        # Source probes carry their own controls. An interrupted batch
        # supplies none for projects. Recover only the controls needed to
        # diagnose mutations, never the overall verdict or a known failure.
        unavailable = failed
        if checker_changed:
            targets = {fault[0] for fault in its_faults.values()}
            if same_fixture:
                targets.update(fault[0] for fault in prior.values())
            needed = (failed & targets) - confirmed - SHELL_PROBES - TEXT_PROBES
            unavailable = set(confirmed)
            for name in sorted(needed):
                isolated = [sys.executable, its_check, "--standards", change, "--only", name]
                if failed_controls(progress, "isolated control", isolated, [name], set(), history):
                    unavailable.add(name)
                else:
                    clean.add(name)
        if same_fixture:
            prior = {key: fault for key, fault in prior.items() if fault[0] not in unavailable}
        its_faults = {key: fault for key, fault in its_faults.items() if fault[0] not in unavailable}
    # The same base can serve many independent PRs. Bind its exact subset
    # to the entire fixture, fault definitions and both checker versions.
    # A subset must never become evidence for the full set.
    batch_key = None
    if prior and old_key and fault_cache:
        batch_key = hashlib.sha256(json.dumps(["base-faults", old_key, sorted(prior)]).encode()).hexdigest()
    def published():
        return batch_key and (verified_faults(fault_cache, old_key)
                              or verified_faults(fault_cache, batch_key))

    if published():
        announce("Previous fixture passed these fault probes with this checker", flush=True)
        prior = {}
    if (not full_batches and not unreadable) or (repeat and share_probes
                               and getattr(new, "SHELL_PROBES", None) == SHELL_PROBES
                               and new.TEXT_PROBES == TEXT_PROBES):
        shared = set()
    separate = set(repeat or ()) | revised
    # A partial plan touching source readers already verifies their
    # input contract. Both batches use the candidate reader. prove compares
    # pristine inputs and the mutated target before sharing a result.
    if shared is not None:
        separate.difference_update(SOURCE_PROBES)
        # Only paired probes can share a result. When the target is identical
        # but the trees differ, the mutation cannot remove that difference.
        paired = {(way, script) for way, script, *_ in prior.values()} & {
            (way, script) for way, script, *_ in its_faults.values()}
        reusable = {way for way, script in paired if way not in SHELL_PROBES | TEXT_PROBES
                    and (same_fixture or script not in identical)}
        separate.update(way for way, *_ in (*prior.values(), *its_faults.values())
                        if way not in SHELL_PROBES | TEXT_PROBES and way not in reusable)
    elif (repeat and not share_probes and not incomplete and not linked and not diagnostics
          and not failed and not absent_ways and not revised
          and getattr(new, "SHELL_PROBES", None) == SHELL_PROBES and new.TEXT_PROBES == TEXT_PROBES):
        # The ordinary planner proved that the omitted readers are unchanged.
        # Only those readers may compare exact source bytes across executions.
        # A changed parser and every project mutation still run independently.
        unaffected = SOURCE_PROBES - set(repeat)
        if unaffected:
            shared = set()
            separate.update(way for way, *_ in (*prior.values(), *its_faults.values())
                            if way not in unaffected)

    def probes(root, batch, phase, controls, reason):
        errors = {}
        try:
            missed = prove(root, batch, its_check, progress, phase, shared, separate, controls,
                           history, errors, faults if phase == "base faults" else {})
        except Exception as error:
            errors.setdefault("batch", error)
        else:
            against.extend(f"{reason}: {name}" for name in missed)
        for name, error in errors.items():
            mode.errors.setdefault(phase, error)
            against.append(f"{phase}: {name}: {type(error).__name__}: {error}")

    # Different candidates can share exactly the same base probes. Keep all
    # candidate work independent. A lock alone never supplies a passing result.
    def candidate():
        announce("── the faults put back into the changed standards")
        probes(change, its_faults, "candidate faults", clean, "a fault is not seen")
    deferred = (prior and batch_key and progress
                and check_workers()["run_during_base_check"](fault_cache, batch_key, progress,
                                                              candidate, published))
    # Publication may have raced acquisition of the base claim.
    if prior and published():
        prior = {}
    if prior:
        announce("── the faults of before, by the changed check")
        probes(here, prior, "base faults", base_controls, "the changed check does not see")
    if not deferred and its_faults:
        candidate()
    if not diagnostics and not against and fault_cache and progress:
        # Only stack.py publishes this staged receipt after the clean-tree check.
        if inputs != snapshot_key([here, change]) or new_key != fault_key(change, its_check, its_faults):
            against.append("candidate changed during fault checks")
        else:
            if prior and batch_key:
                (progress.parent / "base-faults").write_text(batch_key)
            (progress.parent / "candidate-faults").write_text(new_key)
            (progress.parent / "verified-inputs").write_text(inputs)
    return diagnostics + against
