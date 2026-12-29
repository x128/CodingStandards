"""Identify a verification environment without keeping its settings in the receipt."""
from functools import lru_cache
import hashlib
import itertools
import re
import shlex
import os
from pathlib import Path
import platform
import shutil
import stat
import subprocess
import sys
import tempfile


INPUT_ROOTS = ("templates", "tools", ".claude", "update.sh", ".githooks", "VERSION")


SETTINGS = ("PATH", "HOME", "LANG", "LC_ALL", "EVAL_PROVIDER", "EVAL_FALLBACK", "CLAUDE_CONFIG_DIR")


def worker_environment():
    """Only inherit inputs represented in the receipt. Never pass a real session ID."""
    env = {key: os.environ[key] for key in SETTINGS if key in os.environ}
    if not env.get("EVAL_PROVIDER") and os.getenv("CODEX_THREAD_ID"):
        env["CODEX_THREAD_ID"] = "selftest"
    return env


def contexts():
    env = dict(worker_environment(), TMPDIR=tempfile.gettempdir())
    versions = [subprocess.check_output([tool, "--version"], text=True, env=env).splitlines()[0]
                for tool in ("git", "bash", "jq")]
    common = platform.platform(), sys.version, versions, "CODEX_THREAD_ID" in env
    settings = [(key, env.get(key)) for key in SETTINGS]
    # Keep the base checkout's receipt format. Only group workers replace both paths.
    inherited = [pair for pair in settings if pair[0] not in ("HOME", "CLAUDE_CONFIG_DIR")]
    return repr((*common, settings)), repr((*common, inherited))


def context():
    return contexts()[0]


def receipt(key, environment):
    return hashlib.sha256((key + ":" + environment).encode()).hexdigest()


def checked_link(root, path):
    """Check each hop, including paths that leave the copy and lead back inside."""
    def follow(directory, target, active):
        if target.is_absolute():
            raise ValueError(f"absolute self-test link: {path}")
        for part in target.parts:
            if part == "..":
                if directory == root:
                    raise ValueError(f"self-test link leaves the copy: {path}")
                directory = directory.parent
            else:
                child = directory / part
                if child in active:
                    raise ValueError(f"cyclic self-test link: {path}")
                if child.is_symlink():
                    directory = follow(directory, child.readlink(), active | {child})
                else:
                    directory = child
        return directory

    raw = os.readlink(path)
    follow(path.parent, Path(raw), {path})
    path.stat()  # Let the OS enforce trailing slashes and directory components.
    return os.fsencode(raw)


def tree_key(root, paths, *settings, worker_copy=False):
    """Use framed fields and lstat. Directory read errors must reach the caller."""
    digest = hashlib.sha256()

    def add(data):
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)

    def visit(path):
        mode = path.lstat().st_mode
        add(os.fsencode(path.relative_to(root)))
        # git archive can change writable bits. Git records executable files.
        recorded = stat.S_IFMT(mode) | (mode & stat.S_IXUSR)
        # Only the disposable worker executes these files. Match Git modes without
        # walking the copy a second time or changing the source checkout.
        if worker_copy and (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
            wanted = 0o755 if stat.S_ISDIR(mode) or mode & stat.S_IXUSR else 0o644
            if stat.S_IMODE(mode) != wanted:
                path.chmod(wanted)
        add(str(recorded).encode())
        if stat.S_ISLNK(mode):
            add(checked_link(root, path))
        elif stat.S_ISREG(mode):
            add(path.read_bytes())
        elif stat.S_ISDIR(mode):
            for child in sorted(path.iterdir()):
                visit(child)
        else:
            raise ValueError(f"unsupported self-test input: {path}")

    for setting in settings:
        add(setting.encode())
    for path in paths:
        visit(path)
    return digest.hexdigest()


def copy_inputs(destination):
    """Copy the exact list emitted by Git or find, including uncommitted edits."""
    names = sys.stdin.buffer.read()
    if not names.endswith(b"\0"):
        raise ValueError("missing or incomplete input list")
    for raw in names[:-1].split(b"\0"):
        path = Path(os.fsdecode(raw))
        if path.is_absolute() or ".." in path.parts or not path.parts:
            raise ValueError(f"invalid self-test path: {path}")
        target = destination / path
        parent = destination
        for part in path.parts[:-1]:
            parent /= part
            if parent.is_symlink():
                raise ValueError(f"linked self-test directory: {parent}")
            parent.mkdir(exist_ok=True)
        if target.is_symlink() or target.exists():
            raise ValueError(f"duplicate self-test path: {path}")
        shutil.copyfile(path, target, follow_symlinks=False)
        if not path.is_symlink():
            shutil.copymode(path, target)


if __name__ == "__main__":
    if sys.argv[1] == "--copy":
        copy_inputs(Path(sys.argv[2]))
    elif sys.argv[1] == "--inputs":
        root = Path(sys.argv[2])
        print(tree_key(root, (root / name for name in INPUT_ROOTS)))
    else:
        print(receipt(sys.argv[1], context()))


def pipeline_command(line):
    """Separate Bash pipeline modifiers from the command and its assignments."""
    rest = line.lstrip()
    while prefix := re.match(r"(?:!|time(?:\s+-p)?(?:\s+--)?)\s+", rest):
        rest = rest[prefix.end():]
    return rest


OPERAND = r"[\w \t+*/%<>=!&|^~?:.$\{\}-]"
ARITHMETIC = rf"\$?\(\((?:{OPERAND}|\({OPERAND}*\))*\)\)"

def shell_words(command):
    """Keep hashes in words. shlex would discard the remainder of MODE=a#b."""
    # An arithmetic expansion is one field. Its value may depend on the
    # previous command, so never substitute a literal success status.
    if "$((" in command:
        command = re.sub(ARITHMETIC, lambda m: "__arithmetic__" if m[0].startswith("$((")
                         and "$(" not in m[0][2:] else m[0], command)
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    return lexer


def shell_invocation(line):
    """Read simple commands, including quoted names and environment assignments."""
    rest = pipeline_command(line)
    try:
        return command_word(iter(shell_words(rest)))[0]
    except ValueError:
        pass
    return None


def command_word(tokens):
    """Leave the iterator on the operands after assignments and redirects."""
    redirected = False
    for token in tokens:
        if re.match(r"[A-Za-z_]\w*\+?=", token):
            continue
        if token.isdecimal() or re.fullmatch(r"\{\w+\}", token):
            token = next(tokens, "")
        if re.fullmatch(r"[<>]+&?|&>>?|<>|>\|", token):
            redirected = True
            next(tokens, None)
            continue
        return token, redirected
    return None, redirected


def redirected_invocation(command):
    """Read the command word after leading assignments and redirection pairs."""
    try:
        token, redirected = command_word(iter(shell_words(command)))
        return token if redirected else None
    except ValueError:
        # A partial physical line is checked again after joining continuations.
        return None


def continues(line):
    """Only an unescaped backslash outside a comment or single quote joins lines."""
    if not line.endswith(chr(92)):
        return False
    quote = None
    escaped = False
    start = True
    for char in line:
        if escaped:
            escaped = False
        elif char == chr(92) and quote != "'":
            escaped = True
        elif quote:
            if char == quote:
                quote = None
        elif char in ("'", '"'):
            quote = char
        elif char == "#" and start:
            return False
        else:
            start = char.isspace() or char in ";&|()<>"
            continue
        start = False
    return escaped


class ShellContext:
    def __init__(self):
        self.quote = None
        self.scopes = []
        self.arrays = set()
        self.brackets = 0
        self.continued = False
        self.previous = ""
        self.heredocs = []
        self.arm_end = False


def bash_quoting(source):
    """Distinguish Bash quote operators from quoted dollars in data."""
    quote = None
    escaped = False
    for i, char in enumerate(source):
        if escaped:
            escaped = False
        elif char == chr(92) and quote != "'":
            escaped = True
        elif quote:
            if char == quote:
                quote = None
        elif char in ("'", '"'):
            quote = char
        elif char == "$" and source[i + 1:i + 2] in ("'", '"'):
            return True
    return False


def executable_text(text):
    """Reuse the command scanner's quote and comment boundaries."""
    if "#" not in text:
        return text
    state = ShellContext()
    result = []
    for line in text.split("\n"):
        list(command_sites(line, state))
        result.append(line[:state.comment])
    return "\n".join(result)


def shell_operands(text):
    """Separate control operators from paths while keeping quoted punctuation."""
    command = True
    redirect = False
    for word in shell_words(text):
        if redirect:
            redirect = False
        elif re.fullmatch(r"[<>|&]+", word) and ("<" in word or ">" in word):
            redirect = True
        elif re.fullmatch(r"[;&|()]+", word):
            command = True
        elif command:
            command = word in ("while", "until", "if", "elif", "!", "then", "do", "else")
        else:
            yield word


def command_sites(line, state):
    """Expose nested commands while carrying quote context across newlines."""
    quote, scopes = state.quote, state.scopes
    previous, state.previous = state.previous, ""
    state.arm_end = False
    state.comment = len(line)
    state.pending_operator = False
    state.continued = False
    if not quote and line.lstrip().startswith("#"):
        state.comment = 0
        return
    # Keep offsets in the original line. A quote inside the other kind of
    # quote is data. Command substitutions open a fresh quoting context.
    operators = list(line)
    data_offsets = set()
    nested_shifts = set()
    closing_ticks = []
    escaped = False
    boundary = not quote
    dollar = -2
    for i, char in enumerate(line):
        # Square brackets can also contain multiline arithmetic, notably
        # array subscripts and the older arithmetic expansion syntax.
        if not quote and not escaped:
            if char == "[":
                state.brackets += 1
            elif char == "]" and state.brackets:
                state.brackets -= 1
        if char == "<" and (scopes or state.brackets) and line.startswith("<<", i):
            nested_shifts.add(i)
        word_start = boundary
        boundary = not (quote or escaped) and char in " \t;|&()<>"
        if escaped:
            escaped = False
        elif char == chr(92) and quote != "'":
            escaped = True
        elif not quote and char == "#" and word_start:
            state.comment = i
            operators[i:] = " " * (len(line) - i)
            break
        elif char == quote:
            quote = None
        elif quote != "'" and char == chr(96):
            if scopes and scopes[-1][0] == char:
                closing_ticks.append(i)
                _, quote = scopes.pop()
            else:
                scopes.append((char, quote))
                quote = None
            continue
        elif char == "$" and quote == '"':
            dollar = i
        elif char == "(" and (not quote or dollar == i - 1):
            # Extended globs are words, not subshells. Reject ambiguous
            # grammar before tokenizing it as separate commands.
            before = line[i-1] if i else previous
            if not quote and before and before in "@+?!*":
                raise ValueError("unresolved extended shell pattern")
            # A compound assignment contains words. Substitutions within
            # those words introduce their own executable scope.
            if not quote and i and line[i-1] == "=":
                state.arrays.add(len(scopes) + 1)
                data_offsets.add(i + 1)
            scopes.append((")", quote))
            quote = None
            continue
        elif not quote and char == ")" and scopes and scopes[-1][0] == char:
            state.arrays.discard(len(scopes))
            _, quote = scopes.pop()
            if len(scopes) in state.arrays:
                data_offsets.add(i + 1)
            if quote:
                operators[i] = " "
            continue
        elif not quote and char in ("'", '"'):
            quote = char
        elif not quote:
            continue
        operators[i] = " "
    state.quote = quote
    state.continued = escaped
    # Backslash-newline is removed before tokenization. Carry the last
    # character even through multiple empty continuations without moving
    # the physical line numbers used by the execution trace.
    if escaped:
        state.previous = line[-2] if len(line) > 1 else previous
    # In a clobber redirect the pipe belongs to the redirect itself.
    # Mask it only after removing quoted and escaped operators.
    operators = "".join(operators).replace(">|", "> ")
    end = len(line[:state.comment].rstrip(" \t"))
    state.pending_operator = operators[:end].endswith(("&&", "|", "|&"))
    state.arm_end = bool(re.search(r"(?:;;|;&|;;&)\s*$", operators))
    # Only an unquoted operator can start a here-document. Retain the
    # delimiter, its quoting and the tab-stripping mode until it closes.
    # In literal arithmetic a shift is not redirection and parentheses
    # are not command boundaries. Leave executable substitutions visible.
    if "((" in operators:
        operators = re.sub(ARITHMETIC, lambda m: " " * len(m[0]) if "$(" not in m[0][2:] else m[0], operators)
    for marker in re.finditer(r"(?<!<)<<(?!<)-?", operators):
        # A pending nested expression may be arithmetic across
        # several lines. Never consume following statements as document
        # data unless we can distinguish the redirection from a shift.
        if marker.start() in nested_shifts:
            raise ValueError("ambiguous nested redirection or shift")
        raw = line[marker.end():].lstrip()
        # Bash removes quotes from the entire delimiter, including partially
        # quoted words. Any quoting suppresses expansion in the document.
        delimiter = next(iter(shell_words(raw)), None)
        if not delimiter or not re.fullmatch(r"[\w.-]+", delimiter):
            raise ValueError("unresolved here-document delimiter")
        plain = raw.startswith(delimiter) and (
            len(raw) == len(delimiter) or raw[len(delimiter)] in " \t;&|<>")
        state.heredocs.append((delimiter, not plain, marker[0].endswith("-")))
    boundaries = re.finditer(r"[;&|()]|\{(?=\s)|`", operators)
    for offset in itertools.chain([0], (m.end() for m in boundaries)):
        # Array elements are data, including the next word after a nested
        # substitution. Still visit executable scopes inside the elements.
        if offset in data_offsets:
            continue
        # The first operand of arithmetic expansion is data. Nested
        # substitutions still open their own executable scope.
        if offset >= 3 and line[offset-3:offset] == "$((":
            continue
        # A closing backtick ends the nested executable word. Keep the
        # complete outer command for redirections and computed command names.
        if offset in closing_ticks or offset - 1 in closing_ticks:
            continue
        stop = next((i for i in closing_ticks if i >= offset), None)
        if stop is not None and chr(96) in operators[offset:stop]:
            stop = None
        # Downstream offsets use the length of the suffix.
        command = pipeline_command(line[offset:stop].ljust(len(line) - offset))
        yield bool(offset), command
        while keyword := re.match(r"(?:if|elif|then|else|do|while|until)\s+", command):
            command = pipeline_command(command[keyword.end():])
            yield True, command


def success_conditions(lines, commands, alternatives, data_rows, standalone, blocks_by_line):
    """Match shell branches at command boundaries, independently of indentation."""
    # Whitespace on either side of a newline inside quoted text or a
    # here-document is input. Normalize only standalone command lines.
    evidence = [text if i in data_rows or i + 1 in data_rows else text.strip()
                for i, text in enumerate(lines, 1)]
    stack = []
    conditions = {}
    blocks = {}
    for number, (line, sites) in enumerate(zip(lines, commands), 1):
        for inline, command in sites:
            if not inline and number in data_rows:
                continue
            keyword = re.match(r"(if|elif|then|else|fi)(?=$|[ \t;&|)])", command)
            if not keyword:
                continue
            word = keyword[1]
            if word == "if":
                stack.append((number, [], []))
            if not stack:
                raise ValueError(f"unmatched {word} at line {number}")
            start, terms, successes = stack[-1]
            if word in ("if", "elif"):
                terms.append([number, None])
            elif word == "then":
                terms[-1][1] = number
            elif word == "else":
                terms.append([number, number])
            else:
                stack.pop()
                blocks_by_line.append((start, number))
                if len(terms) == 2 and lines[terms[1][0]-1].strip() == "else":
                    alternatives.append((start, terms[1][0], number))
                    split = terms[1][0]
                    if any(row < split for row in successes):
                        standalone.difference_update(range(split + 1, number))
                    if any(row > split for row in successes):
                        standalone.difference_update(range(start + 1, split))
                if successes and re.fullmatch(r"fi\s*;?\s*(?:#.*)?", line.strip()):
                    # Each direct success carries the complete branch.
                    # Counting its closing keyword again would make the
                    # display label part of a second, unrelated check.
                    standalone.discard(number)
                if successes:
                    block = tuple(evidence[start-1:number])
                    for success in successes:
                        blocks[success] = block
        if stack:
            conditions[number] = tuple(
                tuple(item for a, b in terms for item in evidence[a-1:b or number])
                for _, terms, _ in stack)
            if line.lstrip().startswith("assertion_passed "):
                stack[-1][2].append(number)
    if stack:
        raise ValueError(f"unresolved conditional at line {stack[-1][0]}")
    for number, block in blocks.items():
        conditions[number] += (block,)
    return conditions


@lru_cache(maxsize=256)
def complete_fragment(fragment):
    """Ask Bash to parse the proposed boundary without executing the body."""
    try:
        result = subprocess.run(["bash", "-np"], input=fragment, text=True, timeout=5,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (subprocess.SubprocessError, OSError) as error:
        raise ValueError(f"cannot determine shell boundary: {error}") from error
    return result.returncode == 0


def function_end(lines, number, header):
    """The first complete definition ends the helper, even mid-statement."""
    # A brace group cannot end with a right parenthesis. For a body
    # starting on another line keep both possibilities and ask Bash.
    opener = header.string[header.start(3)-1] if header[3] is not None else None
    body = []
    for index in range(number - 1, len(lines)):
        line = lines[index]
        for brace in re.finditer(r"(?:[)]|(?<![^\s;&])})(?=$|[\s;&|<>()])", line):
            if opener and (brace[0] != ("}" if opener == "{" else ")")
                           or (index == number - 1 and brace.start() < header.start(3))):
                continue
            if complete_fragment("\n".join([*body, line[:brace.end()]])):
                return index + 1, line[brace.end():]
        body.append(line)
    raise ValueError(f"unresolved helper starting at line {number}")


def effective_command(tokens):
    word, _ = command_word(tokens)
    while word in ("builtin", "command", "--"):
        wrapper = word
        word, _ = command_word(tokens)
        if wrapper == "command" and word == "-p":
            word, _ = command_word(tokens)
    return word


def required_parameter(command, nounset=False, *, document=False, display=False):
    """Expansions can abort Bash before the command or its error handler runs."""
    if nounset and not document:
        # Arithmetic uses identifiers without a dollar sign. Even a simple
        # assignment can evaluate its value if the target has integer type.
        if re.search(r"^\s*\(\(|\(\([^)]*[a-zA-Z_]|^\s*\w+(?:\[.*?\])?\+?=", command):
            return True
        try:
            word = effective_command(iter(shell_words(command)))
        except ValueError:
            return True
        # Builtins taking variable names can re-evaluate even quoted array subscripts.
        variable_target = word in ("unset", "read", "mapfile", "readarray", "getopts")
        if "[" in command and (variable_target or (word == "printf" and "-v" in command)):
            return True
        if word in ("let", "declare", "typeset", "local", "export", "readonly"):
            return True
        if word == "[[" and re.search(r"-(?:eq|ne|gt|lt|ge|le)\b", command):
            return True
    if not display and ("$" not in command or (not nounset and "?" not in command)):
        return False
    quote = None
    escaped = False
    for i, char in enumerate(command if document else executable_text(command)):
        if escaped:
            escaped = False
        elif char == chr(92) and quote != "'":
            escaped = True
        elif char == quote:
            quote = None
        elif not document and not quote and char in ("'", '"'):
            quote = char
        elif display and not quote and char in "*?[$`":
            # failglob can abort expansion even for true or colon. An
            # unquoted substitution can supply the pattern at runtime.
            return True
        elif char == "$" and quote != "'":
            tail = command[i:]
            # Bash resolves bare names at any nesting depth in either arithmetic form.
            # Substring offsets and lengths are arithmetic even for special parameters.
            if nounset and (tail.startswith(("$((", "$[")) or
                            re.match(r"\$\{!?(?:\w+|[@*#$?!-])(?:\[[^]]+\])?:(?![-+=?])", tail)):
                return True
            # Even quoted arguments must expand before the builtin runs.
            # Only a plain braced name is known to need no further evaluation.
            if display and (tail.startswith(("$(", "$[")) or
                            tail.startswith("${") and not re.match(r"\$\{[a-zA-Z_]\w*\}", tail)):
                return True
            # Subscripts can contain arbitrary nested expressions. The first
            # closing bracket is not necessarily the end of the parameter.
            if re.match(r"\$\{!?\w+\[", tail) and (nounset or "?" in tail):
                return True
            if re.match(r"\$\{!?(?:\w+|[@*#$?!-]):?\?", tail):
                return True
            if nounset and re.match(
                    r"\$(?:[a-zA-Z_1-9!]|\{[!#]?(?:\w+|!)(?:\[[^]]+\])?(?!\w|:?[-+=]))", tail):
                return True
    return False


def changes_option(command, preceding="", short="e", long="errexit"):
    """Resolve a single literal option only on an adjacent, direct assignment."""
    binding = re.fullmatch(r"\s*([a-zA-Z_]\w*)=([-+][a-zA-Z]+)\s*", preceding)
    if binding and re.fullmatch(r'set\s+"\$' + binding[1] + r'"\s*', command):
        command = "set " + binding[2]
    return option_effect(command, short, long)


def option_effect(command, short, long):
    """Recognize shell option changes, including compound and computed flags."""
    plain = command.translate(str.maketrans("", "", "'\"\\"))
    if "set" not in plain and "shopt" not in plain:
        return False
    # Brace expansion and pathname expansion can produce several flags.
    # Only a single literal option word is safe to rule out statically.
    def literal_option(arg):
        return re.fullmatch(r"[a-zA-Z0-9_+-]*", arg)

    tokens = iter(shell_words(pipeline_command(command)))
    try:
        word = effective_command(tokens)
        if word == "shopt":
            # Flags combine and the same call may change several options.
            # A computed flag or option name can select errexit at runtime.
            flags = set()
            for arg in tokens:
                if arg.startswith("#") or arg in {";", "&&", "||", "|", "&", ")"}:
                    break
                if not literal_option(arg):
                    return True
                if arg.startswith("-"):
                    flags.update(arg[1:])
                elif arg == long and "o" in flags and flags.intersection("su"):
                    return True
            return False
        if word != "set":
            return False
        for arg in tokens:
            if arg in {"--", "-"} or arg.startswith("#"):
                break
            if not literal_option(arg):
                return True
            if not arg.startswith(("-", "+")):
                break
            if short and short in arg[1:]:
                return True
            if arg.endswith("o"):
                option = next(tokens, "")
                if option == long or not literal_option(option):
                    return True
    except ValueError:
        return True
    return False


def literal_success(command):
    """Only no-ops without a redirect or fallible expansion are always green."""
    # Even plain output can fail when an earlier command closed stdout.
    return (re.match(r"^(?:true|:)(?:[ \t]|$)", command) is not None
            and not re.search(r"[<>|&;]", command)
            and not required_parameter(command, display=True))


def failure_exit(command):
    """Include process replacement, deferred code and shell termination."""
    if required_parameter(command):
        return True
    plain = command.translate(str.maketrans("", "", "'\"\\"))
    if not re.search(r"exit|return|exec|eval|trap|source|kill|(?:^|\s)\.(?:\s|$)", plain):
        return False
    tokens = iter(shell_words(pipeline_command(command)))
    try:
        word = effective_command(tokens)
        # Signals can end the shell even when a final command would pass.
        # The target may be a PID computed outside the current function.
        if word and word.rsplit("/", 1)[-1] in {"kill", "pkill", "killall"}:
            return True
        if word in {"eval", "trap", "source", "."}:
            return True
        if word == "exec":
            # Redirecting file descriptors alone leaves Bash running.
            target, _ = command_word(tokens)
            return bool(target and not target.startswith("#") and target not in {
                ";", "&&", "||", "|", "&", ")"})
        if word not in ("exit", "return"):
            return False
        # Termination can expose an earlier status even without a new counter write.
        # Only a single literal zero is unconditionally successful.
        # Extra arguments can make even "exit 0" fail.
        return list(tokens) != ["0"]
    except ValueError:
        return True


def counter_operand(command):
    """Treat the counter as a potential destination even when passed by name.

    Shell builtins and user functions can write through arguments. Recognize
    ordinary output, reads and initialization instead of enumerating writers.
    command_sites also visits executable tails after command separators.
    """
    if not command or command.startswith("#"):
        return False
    plain = re.sub(r"""['"\\]""", "", command)
    if "FAILURES" not in plain:
        return False
    if re.fullmatch(r"FAILURES=0\s*(?:#.*)?", command):
        return False
    try:
        # Keep arithmetic intact. shell_words folds it into a number.
        words = shlex.shlex(command, posix=True)
        words.whitespace_split = True
        words.commenters = ""
        output = False
        for index, word in enumerate(words):
            if word.startswith("#") or word in (";", "&&", "||", "|", "&"):
                break
            if index == 0:
                output = word in ("printf", "echo")
                formatted = word == "printf"
            elif word.startswith("-v"):
                # Bash accepts both a separate and an attached destination.
                output = False
                word = word[2:]
            if output and "$((" not in plain.split(" #", 1)[0]:
                # A format can come from a variable. Even a bare argument
                # is a destination for %n, including an array element.
                if formatted and re.fullmatch(r"FAILURES(?:\[.*\])?", word):
                    return True
                continue
            if re.search(r"(?<![\w$])FAILURES\b", word.replace("${FAILURES}", "")):
                return True
    except ValueError:
        return True
    return False


def shell_lines(program):
    """Only LF ends a Bash source line. Keep all other bytes in the command."""
    import io
    return list(io.StringIO(program, newline="\n"))


def assertion_sites(program, proofs=None, *, paths=False, iterations=None, preparations=None, conditions=None, inactive=None,
                    documents=None, loop_headers=None, arm_commands=None, loop_body=None, scoped=None,
                    bindings=None, final_checks=None):
    """Calls in the group body must run, even when two have identical labels.
    Shared shell helpers may be unused in a particular group.
    """
    definitions = {}
    calls = []
    loops = []
    loop_starts = []
    loop_origins = []
    pending_headers = []
    loop_conditions = {}
    dynamic_headers = {}
    body_start = None
    known_openers = set()
    owner = None
    owner_end = 0
    last_definition = 0
    mixed_scope = set()
    owners = {}
    lines = [line.removesuffix("\n") for line in shell_lines(program)]
    commands = []
    data_rows = set()
    state = ShellContext()
    command_prefix = re.compile(r"(?:[A-Za-z_]\w*(?:\[.*?\])?\+?=|(?:\d+|\{\w+\})?[<>]|&>)")
    logical = []
    multiline = {}
    quoted_words = {}
    expanding = {}
    arm_ends = set()
    continuations = set()
    code = {}
    pending_operators = set()
    continued = []
    groups = []
    nested = []
    boundaries = []
    blocks_by_line = []
    for line in lines:
        if state.heredocs:
            delimiter, literal, strip_tabs = state.heredocs[0]
            if documents is not None:
                documents.setdefault(opener, []).append((literal, line))
            data_rows.add(len(commands) + 1)
            # Bash joins escaped newlines before testing an expanding
            # delimiter. Keep physical offsets for the execution trace.
            if not literal and (len(line) - len(line.rstrip(chr(92)))) % 2:
                continued.append(line[:-1])
                commands.append([])
                continue
            if continued:
                line = "".join(continued) + line
                continued.clear()
                if line.lstrip("\t") == delimiter or "$(" in line or "`" in line:
                    raise ValueError("continued here-document input")
            if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                state.heredocs.pop(0)
                commands.append([])
            elif literal:
                commands.append([])
            else:
                # The document is data even inside quotes and comments, but its
                # substitutions are executable. Only accept simple literal calls.
                simple = re.compile(r"\$\(([\w.-]+(?:[ \t]+[\w.-]+)*)\)")
                rest = simple.sub("", line)
                if "$(" in rest or "`" in rest:
                    raise ValueError("unresolved here-document expansion")
                expanding.setdefault(opener, []).append(line)
                commands.append([(True, call) for call in simple.findall(line)])
            continue
        # A word at the start of a continued string cannot open or end a
        # shell scope. Still inspect commands after a closing quote or inside
        # a substitution, where the shell is executable again.
        opener = len(commands) + 1
        if scoped is not None and (groups or state.scopes or state.quote):
            scoped.add(opener)
        quoted = bool(state.quote)
        word = quoted or len(state.scopes) in state.arrays
        if word:
            data_rows.add(len(commands) + 1)
        previous_scopes = tuple(state.scopes)
        commands.append([(inline, text) for inline, text in command_sites(line, state)
                         if inline or not word])
        # A trailing pipe or background marker can put a whole group in a
        # separate shell. Its assignments need not outlive the group.
        for _, piece in commands[-1]:
            if re.match(r"^\{(?:\s|$)", piece):
                groups.append(opener)
            elif re.match(r"^\}(?:[\s;&|]|$)", piece):
                if groups:
                    boundaries.append((groups.pop(), opener))
        # A closing redirect can prevent execution of every command inside.
        shared = 0
        for old, new in zip(previous_scopes, state.scopes):
            if old is not new:
                break
            shared += 1
        while len(nested) > shared:
            boundaries.append((nested.pop(), opener))
        nested.extend([opener] * (len(state.scopes) - shared))
        # A comment can follow a control operator or contain one as text.
        # Only the command scanner knows which hash starts a comment.
        code[opener] = line[:state.comment].rstrip(" \t")
        if state.pending_operator:
            pending_operators.add(opener)
        if state.continued:
            continuations.add(len(commands))
        if state.arm_end:
            arm_ends.add(len(commands))
        # A quoted assignment can span several rows before the first
        # executable word. Recover the whole command for dispatch validation
        # only. Its physical line cannot prove a single-line assertion.
        if quoted or state.quote:
            logical.append(line)
            if not state.quote:
                # Preserve continuation data for the originating command.
                # Physical rows inside a quote are not new commands.
                if documents is not None and len(logical) > 1:
                    first = len(commands) - len(logical) + 1
                    documents.setdefault(first, []).extend((False, row) for row in logical[1:])
                joined = "\n".join(logical)
                quoted_words[len(commands) - len(logical) + 1] = joined
                for _, part in command_sites(joined, ShellContext()):
                    if "\n" in part and command_prefix.match(part):
                        multiline.setdefault(len(commands), []).append((True, part))
                logical.clear()
    if state.heredocs:
        raise ValueError("unclosed here-document")
    # Reserved words have syntax only at the beginning of a command.
    # An escaped newline inside an argument cannot create that boundary.
    for number in range(2, len(lines) + 1):
        previous = lines[number - 2]
        if number - 1 not in continuations:
            continue
        # Counting and dispatch use physical locations. A token assembled
        # across lines can introduce a different command boundary in Bash.
        if commands[number - 2] and re.search(r"\w$", previous[:-1]):
            following = number - 1
            while following < len(lines) and lines[following] == chr(92):
                following += 1
            if following < len(lines) and re.match(r"\w", lines[following]):
                raise ValueError(f"split shell token at line {number - 1}")
        prefix = previous[:-1].rstrip()
        if prefix and prefix[-1] not in ";&|({" and re.match(
                r"^\s*(?:if|then|elif|done|else|fi|esac|})(?=$|[\s;&|])", lines[number - 1]):
            data_rows.add(number)
    # At the start of a case arm even reserved words are patterns.
    # Preserve the command after the closing parenthesis for validation.
    pattern_due = False
    selectors = []
    for number, line in enumerate(lines, 1):
        if number in data_rows or not line.strip() or line.lstrip().startswith("#"):
            continue
        if pattern_due and (arm := re.match(
                r"""^\s*\(?(?:[\w*?{}.-]+|''|"")(?:\s*\|\s*(?:[\w*?{}.-]+|''|""))*\s*\)""", line)):
            data_rows.add(number)
            if arm_commands is not None and line[arm.end():].strip():
                arm_commands[number] = line[arm.end():].strip()
            commands[number - 1] = [(inline, text) for inline, text in commands[number - 1]
                                    if inline and len(text) <= len(line) - arm.end()]
        elif pattern_due and re.match(r"^\s*(?:done|do|})(?=\s|[|)])", line):
            raise ValueError(f"unresolved case arm at line {number}")
        if conditions is not None:
            for _, command in commands[number - 1]:
                if re.match(r"case\s", command):
                    selectors.append(number)
                elif selectors and re.match(r"esac(?:$|[\s;])", command):
                    origin = selectors.pop()
                    blocks_by_line.append((origin, number))
                    # Earlier patterns determine whether a later arm can run.
                    block = tuple(lines[origin - 1:number])
                    for row in range(origin + 1, number):
                        conditions[row] = conditions.get(row, ()) + (block,)
        pattern_due = bool(number in arm_ends or any(
            re.fullmatch(r"case\s+.+?\s+in\s*(?:#.*)?", cmd)
            for _, cmd in commands[number - 1]))
    for number, line in enumerate(lines, 1):
        if number > owner_end:
            owner = None
        if number in data_rows:
            # Only the leading text belongs to the previous argument. Resume
            # structural parsing at the first command boundary, if present.
            rest = [text for inline, text in commands[number - 1] if inline and text]
            if not rest:
                owners[number] = owner
                if owner:
                    definitions[owner][-1].append(lines[number - 1])
                continue
            line = rest[0]
        headers = [cmd for _, cmd in commands[number - 1]
                   if re.match(r"(?:for|while|until|select)\s", cmd)]
        if paths and len(headers) > 1:
            raise ValueError(f"put each loop on its own line at line {number}")
        header = re.match(r"^\s*(?:function\s+([\w.:+-]+)(?:\s*\(\s*\))?|([\w.:+-]+)\s*\(\s*\))"
                          r"\s*(?:[({](.*)|(?:#.*)?)$", line)
        if not header and re.match(r"^\s*(?:function\s+\S+|[^\s();]+\s*\(\s*\)\s*(?:[({]|$))", line):
            raise ValueError(f"unsupported function declaration at line {number}")
        if header:
            if owner:
                raise ValueError(f"unresolved scope of {owner} before line {number}")
            first, second, body = header.groups()
            body = body or ""
            end = number
            while continues(body) and end < len(lines):
                body = body[:-1] + lines[end]
                end += 1
            function = first or second
            last_definition = number
            owners[number] = function
            if bindings is not None:
                bindings.setdefault(function, []).append(number)
            definitions.setdefault(function, []).append([])
            if body.strip() and not body.lstrip().startswith("#"):
                definitions[function][-1].append(body)
            owner_end, suffix = function_end(lines, number, header)
            # A line shared by a definition and its caller cannot be
            # attributed to the helper alone. Bind the entire program as
            # for opaque loops, including inputs to the trailing command.
            if not re.fullmatch(r"\s*;?\s*(?:#.*)?", suffix):
                # Literal redirects on a definition apply to the function.
                # A trailing null command cannot execute another assertion.
                # Keep the entire suffix in the static comparison either way.
                if paths:
                    literal = r"(?:\s*\d*(?:>>?|<)(?:&\d+|\s*[\w./-]+))*"
                    if (not re.fullmatch(literal + r"\s*(?:(?:;|&&)\s*:\s*)?;?\s*", suffix)
                            or (":" in suffix and re.search(r"(?m)^\s*(?:function\s+)?:\s*\(", program))):
                        raise ValueError(f"put commands after a helper on a new line at line {owner_end}")
                elif preparations is not None:
                    mixed_scope.add(owner_end)
                    preparations[owner_end] = ("mixed scope", hashlib.sha256(program.encode()).hexdigest())
                else:
                    raise ValueError(f"ambiguous helper ending at line {owner_end}")
            if owner_end > number:
                owner = function
            if not headers:
                continue
        owners.setdefault(number, owner)
        if paths and owner != "assertion_passed" and re.match(r"""^\s*echo\s+["']ok    """, line):
            raise ValueError(f"unrecorded assertion at line {number}")
        declaration = headers[0] if headers else line
        end = number
        if headers:
            while continues(declaration) and end < len(lines):
                declaration = declaration[:-1] + lines[end]
                end += 1
            # Bash allows line breaks between the name and the input list.
            variable = re.fullmatch(r"\s*(for\s+\w+)\s*(?:\s+#.*)?", declaration)
            if variable:
                while end < len(lines) and re.fullmatch(r"\s*(?:#.*)?", lines[end]):
                    end += 1
                if end < len(lines) and re.match(r"\s*in\s+", lines[end]):
                    declaration = variable[1] + " " + lines[end].lstrip()
                    end += 1
                    while continues(declaration) and end < len(lines):
                        declaration = declaration[:-1] + lines[end]
                        end += 1
        loop = re.match(r"^\s*for\s+(\w+)\s+in\s+(.+?);\s*do(?:\s+#.*)?\s*$", declaration)
        # An enumeration must establish its opener before any check can
        # inherit a count. Bash also accepts brace bodies without do/done.
        if headers and not loop and re.match(r"(?:for|select)\s", declaration):
            opener = end
            while opener < len(lines) and re.fullmatch(r"\s*(?:#.*)?", lines[opener]):
                opener += 1
            same_line = any(re.match(r"do(?:\s|$)", text)
                            for sites in commands[number-1:end] for _, text in sites)
            next_line = opener < len(lines) and re.match(r"\s*do(?:\s|$)", lines[opener])
            if not same_line and not next_line:
                raise ValueError(f"unresolved loop body at line {number}")
        if not header and owner and line.strip() and not line.lstrip().startswith("#"):
            definitions[owner][-1].append(lines[number - 1])
        if loop_body is not None and loops:
            # Even an enumerated body can skip writes via break or continue.
            loop_body[number] = tuple(start or dynamic_headers[depth]
                                      for depth, start in enumerate(loop_starts))
        factors = tuple(loops)
        if loop:
            known_openers.add(end)
            if not loops:
                body_start = end
            # Quoted patterns are data. A quoted scalar expands to one word,
            # unlike "$@" or an array expansion.
            words = re.sub(r"'[^']*'", "", loop[2])
            unknown = re.search(r"\$@|\[[@*]\]|\$\{[@*]\}", words)
            bare = re.sub(r'"[^"]*"', "", words)
            dynamic = unknown or re.search(r"[$`*?\[]|\{[^{}]*(?:\.\.|,)[^{}]*\}", bare)
            loop_origins.append(number)
            loop_starts.append(end)
            loops.append(None if dynamic else (loop[1], shlex.split(loop[2])))
        elif number not in known_openers:
            if headers:
                pending_headers.append(number)
            # Use the same command boundaries as branch recognition. Removing
            # quotes before deciding whether a word is reserved changes Bash.
            for inline, command in commands[number - 1]:
                if not inline and number in data_rows:
                    continue
                # Command discovery also descends into patterns, tests and
                # grouping expressions. Those offsets alone are not evidence
                # of a control boundary. Accept only simple statement starts.
                if inline and re.match(r"do(?:ne)?(?=$|[\s;&|<>)])", command):
                    prefix = lines[number - 1][:-len(command)].rstrip()
                    if not prefix.endswith((";", "&")) or prefix.endswith((";;", "&&", ";&")):
                        raise ValueError(f"ambiguous loop keyword at line {number}")
                if re.match(r"do(?:\s|$)", command):
                    origin = pending_headers.pop() if pending_headers else number
                    loop_conditions[len(loops)] = tuple(lines[origin-1:number])
                    dynamic_headers[len(loops)] = origin
                    loop_origins.append(origin)
                    loop_starts.append(None)
                    loops.append(None)
                elif re.match(r"done(?=$|[\s;&|<>)])", command):
                    # An extra terminator means a previous word may have
                    # closed the loop early. Never trust its smaller count.
                    if not loops:
                        raise ValueError(f"unmatched loop end at line {number}")
                    blocks_by_line.append((loop_origins.pop(), number))
                    start = loop_starts.pop()
                    if start is not None:
                        # If the word is data (for example inside a multiline
                        # expression), cutting here leaves an incomplete loop.
                        closing = lines[number - 1][:-len(command)] + "done"
                        fragment = "\n".join(["for item in x; do", *lines[start:number - 1], closing])
                        if not complete_fragment(fragment):
                            raise ValueError(f"unproven loop end at line {number}")
                    loops.pop()
                    loop_conditions.pop(len(loops), None)
                    dynamic_headers.pop(len(loops), None)
        if conditions is not None and loop_conditions:
            conditions[number] = conditions.get(number, ()) + tuple(loop_conditions.values())
        if not header and (call := shell_invocation(line)):
            values = None if None in factors else list(itertools.product(*(
                [(var, value) for value in words] for var, words in factors)))
            count = len(values) if values is not None else None
            if iterations is not None and factors and values:
                if loop_headers is not None:
                    loop_headers[number] = tuple(start for start in loop_starts if start and
                        re.fullmatch(r"\s*for\s+\w+\s+in\s+[\w. /-]+;\s*do\s*", lines[start-1]))
                iterations[number] = values
                if preparations is not None and body_start is not None:
                    preparations[number] = tuple(lines[body_start:number - 1])
            calls.append((owner, call, number, count))

    if loops:
        raise ValueError("unresolved loop end")
    checks = {"assertion_passed", "check", "holds", "says", "never_says", "run_records",
              "record_holds", "reviewer_ran", "runs_made", "calls_are", "flaky_list", "unmade_last",
              "landing_records", "heard_holds", "owed_listed", "asked_for", "timed_stages", "harness_ran"}
    # Setup helpers can enforce a failure without calling a named assertion.
    # Require their execution, even when the suite records no success yet.
    writes = {number for number, row in enumerate(commands, 1)
              if any(counter_operand(command) for _, command in row)}
    counters = {owners[number] for number in writes if owners[number]}
    standalone = mixed_scope | {number for number in writes if not owners[number]}
    checks.update(counters)
    # In a static comparison the complete helper definition is part of
    # every calling assertion. Include indirect wrappers in that graph.
    # Runtime path validation still requires individual executable sites.
    nested_calls = []
    forwarded = set()
    if not paths and proofs is not None:
        for number, row in enumerate(commands, 1):
            owner = owners.get(number)
            if owner and owner in definitions:
                for inline, command in row + multiline.get(number, []):
                    target = shell_invocation(command)
                    if target == "$@":
                        # Legacy adapters forward the caller's command. Keep
                        # each call and its complete definition as a static
                        # obligation, never as evidence of runtime success.
                        forwarded.add(owner)
                        checks.add(owner)
                    if inline:
                        nested_calls.append((owner, target, number, 1))
    while wrappers := {owner for owner, name, _, _ in calls + nested_calls if owner and name in checks} - checks:
        checks.update(wrappers)
    if paths:
        direct = {owner for owner, name, _, _ in calls if name == "assertion_passed"}
        nested = {owner for owner, name, _, _ in calls if name in checks}
        if missing := (counters & nested) - direct:
            raise ValueError(f"missing direct success in {sorted(missing)}")
    for _, name, number, count in calls:
        if name in checks and not count:
            if paths or preparations is None:
                raise ValueError(f"unresolved assertion loop at line {number}")
            # A static inventory of a legacy dynamic loop records an opaque
            # obligation. It never grants runtime credit or survives edits.
            preparations[number] = ("opaque loop", hashlib.sha256(program.encode()).hexdigest())
    if not paths:
        for number, row in enumerate(commands, 1):
            for inline, command in row + multiline.get(number, []):
                joined = command
                following = number
                while continues(joined) and following < len(lines):
                    joined = joined[:-1] + lines[following]
                    following += 1
                name = shell_invocation(joined)
                if (inline and name in checks and proofs is not None
                        and owners.get(number) in definitions and owners.get(number) in checks):
                    continue
                if (inline and name in checks and name in definitions and not owners.get(number)
                        and proofs is not None and preparations is not None
                        and re.search(r"(?:&&|\|\|)\s*$", lines[number - 1][:-len(command)])):
                    # Preserve a legacy conditional call as an obligation, with
                    # the helper, original condition and continued lines bound
                    # to it. This never grants a runtime assertion receipt.
                    first = number - 1
                    while first and continues(lines[first - 1]):
                        first -= 1
                    preparations[number] = (*preparations.get(number, ()), name,
                                            *lines[first:number])
                    if not any(n == number and fn in checks for _, fn, n, _ in calls):
                        count = len((iterations or {}).get(number, ())) or 1
                        calls.append((None, name, number, count))
                    continue
                if inline and name in checks:
                    raise ValueError(f"put each assertion on its own line at line {number}")
                # The inventory records only direct calls. A prefix redirect
                # changes command position, even between two assignments.
                if (command_prefix.match(joined) and ("<" in joined or ">" in joined)
                        and redirected_invocation(joined) in checks):
                    raise ValueError(f"redirect before assertion at line {number}")
                if name in checks and shell_invocation(command) not in checks and not any(
                        shell_invocation(part) == name for part in lines[number:following]):
                    raise ValueError(f"split assertion at line {number}")
    # An indirect command is equally uncertain before and during a run.
    # Neither a static comparison nor a runtime receipt may omit its checks.
    indirect_helpers = set()
    if paths or proofs is not None:
        def simple_executable(command):
            # An argument such as "check" after a known executable is data.
            if re.search(r"[<>`]|\$\(", command):
                return False
            executable = shell_invocation(command)
            return executable and "/" in executable

        def uncertain_glob(word):
            # With nullglob even a pattern matching no check name can
            # disappear and promote the next argument to command position.
            return word and ("*" in word or "?" in word or re.search(r"\[.+\]", word))

        positional_parameter = re.compile(r"\$[0-9@*]").search

        def dynamic_name(word):
            if not word or "$" not in word:
                return False
            # Special parameters can vanish (no last background process)
            # or undergo field splitting. They cannot prove dispatch.
            if re.search(r"\$[!?#$-]", word):
                return True
            # A slash inside a substitution can disappear with the expansion.
            if "${" in word or "$(" in word:
                return True
            if "/" in word:
                # A literal slash protects only the first field. Multiple
                # expansions before it can form a function name and split
                # the path into a later argument, regardless of quoting.
                return word.partition("/")[0].count("$") > 1
            literal = re.sub(r"\$[a-zA-Z_]\w*", "", word)
            return bool(re.fullmatch(r"[\w-]*", literal))

        def uncertain_executable(word, source):
            # shlex splits at the opening parenthesis of an unquoted
            # substitution, including one embedded within a command name.
            if word and word.endswith("$") and "$(" in source:
                return True
            if dynamic_name(word):
                return True
            variable = re.match(r"[\w-]*\$[a-zA-Z_]\w*", word or "")
            if not variable:
                return False
            # A nonempty word prefix survives quote removal. An expansion
            # after it can complete a function name before field splitting
            # moves the path separator into the next argument.
            if not variable[0].startswith("$"):
                return True
            # A path or punctuation suffix can become a separate argument
            # when the preceding variable expands to multiple words.
            for match in re.finditer(r"""(?:^|\s)(?:""|'')*""" + re.escape(variable[0]) + r"\b", source):
                offset = match.end() - len(variable[0])
                # Keep the original quoting through tokenization. A closing
                # quote followed by a shell operator ends an argument.
                suffix = source[match.end():]
                if (re.match(r"""["'][);|&]""", suffix)
                        and source[:offset].count("$(") > source[:offset].count(")")):
                    continue
                if shell_invocation(source[offset:]) == word:
                    return True
            return False

        # Reparsed input and callbacks have no provable one-to-one call site.
        indirect = {"eval", "alias", "trap", "mapfile", "readarray", "bind", "source", "."}

        # Number of data fields before each helper invokes its predicate.
        predicates = {"holds": 1, "not": 0, "step": 2}

        def boolean_argument(owner, seen=frozenset()):
            """Follow a quoted first argument through direct calls to literal shell predicates."""
            if not owner or owner in seen or len(definitions.get(owner, ())) != 1:
                return False
            if any(re.search(r"\b(?:set|shift|eval|source)\b", line)
                   for line in definitions[owner][0]):
                return False
            found = False
            for caller, name, row, _ in calls:
                if name != owner:
                    continue
                found = True
                match = re.fullmatch(re.escape(name) + r'\s+(true|false|:|"\$1")', lines[row - 1].strip())
                if not match or match[1] in definitions:
                    return False
                if match[1] == '"$1"' and not boolean_argument(caller, seen | {owner}):
                    return False
            return found

        def forwarded_check(command, adapter):
            if re.fullmatch(re.escape(adapter) + r"\s*\(\s*\)\s*\{", command.strip()):
                return False
            # The predicate is the first argument of not and the third
            # argument of step. Follow chains without treating labels or
            # grep patterns as commands.
            words = iter(shell_words(command))
            try:
                for word in words:
                    if word == adapter:
                        break
                while adapter in predicates:
                    skip = predicates[adapter]
                    for index in range(skip + 1):
                        start = words.instream.tell()
                        adapter = next(words)
                        if index < skip:
                            # Only skip arguments whose width is provably
                            # one shell field, even when a variable is empty.
                            raw = command[start:words.instream.tell()].strip()
                            if not re.fullmatch(
                                    r'''[\w./:+-]+|'[^']*'|"(?:[^"$`\\]|\$[A-Za-z_]\w*|\$\{[A-Za-z_]\w*[#%]{1,2}[\w=./*-]+\})*"''',
                                    raw):
                                return True
                        # A descriptor and its redirection are not arguments.
                        # If the offset is uncertain, never certify the call.
                        if (adapter.isdecimal() or re.fullmatch(r"[<>&|]+", adapter)
                                or re.fullmatch(r"\{\w+\}", adapter)):
                            return True
                return (adapter in checks or adapter in indirect or adapter in {"builtin", "command"} or
                        uncertain_executable(adapter, command) or uncertain_glob(adapter) or
                        positional_parameter(adapter) or chr(96) in adapter or
                        re.search(r"\{[^{}]*(?:\.\.|,)[^{}]*\}", adapter))
            except (StopIteration, ValueError):
                return False

        def may_hide_check(command, *, forwarding=False):
            lexer = shell_words(command.removesuffix(chr(92)))
            try:
                # A lone dot is also a common grep or jq argument. Treat it as
                # source only in command position or behind a forwarding builtin.
                return any((word in indirect and (forwarding or word != ".")) or word in checks or
                           (dynamic_name(word) and not (word in command and re.fullmatch(r"\$\w+", word))
                            and ("<" in command or ">" in command or "[" in command)
                            and not re.match(r"[A-Za-z_]\w*=", word))
                           for word in lexer)
            except ValueError:
                # A continued command might not be lexable in isolation.
                return any(word in checks for word in command.split())

        # A redirect can occur before or between assignments, and shlex
        # cannot reliably find its operand in the presence of substitutions.
        # Apply the same proof boundary to every command in a compound line.
        # Indirect calls cannot be mapped to a static assertion path.
        # jq filters are single-quoted data. Only ignore variable references
        # inside those literals and simple quoted messages without commands.
        literal = re.compile(
            r"""(?m)(?:^\s*|\|\s*)jq(?:_true)?\s+[^'\n]*'([^']*)'"""
            r"""|"?\$\(awk '([^']*)'"""
            r"""|^[ \t]*'([\[{][^']*)'"""
            r'|"((?:[^"\\\n]|\\.)*)"')
        data = set()
        tails = {}
        for match in literal.finditer(program):
            group = match.lastindex
            if group == 4 and ("$(" in match[group] or chr(96) in match[group]):
                continue
            data.update(range(match.start(group), match.end(group)))
            if group != 4 and "\n" in match[group]:
                row = program.count("\n", 0, match.end(group))
                tails[row] = program[match.end(group) + 1:].partition("\n")[0]
        start = 0
        for number, line in enumerate(lines, 1):
            end = start + len(line)
            start = end + 1
            for inline, command in commands[number - 1] + multiline.get(number, []):
                name = shell_invocation(command)
                if name == "coproc" and end - len(command) not in data:
                    raise ValueError(f"unresolved coprocess at line {number}")
                # Do not try to evaluate dynamic command names. A word
                # with expansions may become a helper after quote removal.
                previous = number - 2
                previous_text = tails.get(previous, lines[previous])
                continued = number > 1 and continues(previous_text)
                if continued and re.search(r"[;&|({]\s*$", lines[number - 2][:-1]):
                    continued = False
                # Positional calls can dispatch any shell function. Only
                # established predicate and process adapters forward "$@".
                positional = positional_parameter(name or "")
                if positional and not continued and end - len(command) not in data:
                    before = line[:len(line) - len(command)]
                    array = re.search(r"\w+\+?=\(\s*$", before)
                    adapter = name == "$@" and owners.get(number) in {
                        "holds", "not", "step", "polling_publish"}
                    # Static comparisons retain the full wrapper definition.
                    # At runtime a positional condition can invoke another
                    # assertion without a statically visible call site.
                    predicate = (owners.get(number) in checks and before.strip() == "if"
                                 and command.strip() == f'"{name}"; then'
                                 and (not paths or name == "$1" and boolean_argument(owners[number])))
                    if name == "$@" and owners.get(number) in forwarded:
                        adapter = True
                    if not array and not adapter and not predicate:
                        raise ValueError(f"unresolved positional command at line {number}")
                if ((inline or not continued)
                        and name and "`" in name and "`" in command.replace(chr(92) + "`", "")):
                    raise ValueError(f"unresolved command substitution at line {number}")
                if (uncertain_executable(name, command) and (inline or not continued)
                        and end - len(command) not in data):
                    raise ValueError(f"unresolved command expansion at line {number}")
                joined = command
                following = number
                while continues(joined) and following < len(lines):
                    joined = joined[:-1] + lines[following]
                    following += 1
                executable = shell_invocation(joined) if following > number else name
                if command_prefix.match(joined) and ("<" in joined or ">" in joined):
                    redirected = redirected_invocation(joined)
                    if redirected and ("`" in redirected or uncertain_executable(redirected, joined)
                                       or uncertain_glob(redirected)
                                       or positional_parameter(redirected)):
                        raise ValueError(f"unresolved redirected command at line {number}")
                if following > number and (inline or not continued) and end - len(command) not in data:
                    bound = name == executable == "$@" and owners.get(number) in forwarded
                    if executable and not bound and (
                            uncertain_executable(executable, joined) or positional_parameter(executable)):
                        if paths or not owners.get(number):
                            raise ValueError(f"unresolved continued command at line {number}")
                        # The complete helper and its variable inputs can
                        # still be compared at each static invocation.
                        indirect_helpers.add(owners[number])
                if not paths:
                    continue
                if ("<" in joined or ">" in joined) and redirected_invocation(pipeline_command(joined)) in checks:
                    raise ValueError(f"redirect before assertion at line {number}")
                dispatch = {name, executable}
                if command_prefix.match(joined) and ("<" in joined or ">" in joined):
                    dispatch.add(redirected_invocation(joined))
                # Validate each possible command after joining continuations
                # and skipping assignments and redirection operands.
                if (inline or not continued) and any(
                        re.search(r"\{[^{}]*(?:\.\.|,)[^{}]*\}", word or "")
                        for word in dispatch):
                    raise ValueError(f"unresolved brace expansion at line {number}")
                if any(forwarded_check(joined, adapter)
                       for adapter in dispatch & predicates.keys()):
                    raise ValueError(f"unverified forwarded assertion at line {number}")
                # Only the harness's versioned common library is a known import.
                # Other shell inputs can contribute checks with unrelated line numbers.
                library = executable == "." and re.match(
                    r'^\.\s+(?:"\$LIB_DIR/common\.sh"|CodingStandards/templates/review/lib/common\.sh)'
                    r'(?=\s*(?:$|[;&|)]))', joined)
                if (dispatch & indirect and not library) or (
                        dispatch & {"builtin", "command"} and may_hide_check(joined, forwarding=True)):
                    raise ValueError(f"unverifiable command dispatch at line {number}")
                if inline or not continued:
                    pattern = (executable and joined.startswith(executable + ")")
                               and (not inline or line.lstrip().startswith("case ")))
                    if not pattern and uncertain_glob(executable):
                        raise ValueError(f"unresolved wildcard command at line {number}")
                # Quoting can appear inside a command word. The POSIX
                # lexer loses the token boundary around ANSI and locale
                # expansions, so inspect the joined source for every
                # command candidate, including redirected commands.
                if (bash_quoting(joined) and
                        any(w and "$" in w and w != "$$" for w in dispatch)):
                    raise ValueError(f"unresolved Bash quoting at line {number}")
                if (joined != command and shell_invocation(joined) in checks
                        and shell_invocation(command) not in checks
                        and not any(shell_invocation(part) == shell_invocation(joined)
                                    for part in lines[number:following])):
                    raise ValueError(f"split assertion at line {number}")
                if shell_invocation(command) in checks:
                    if inline:
                        raise ValueError(f"put each assertion on its own line at line {number}")
                elif "\n" in command:
                    # Arguments of nested substitutions can contain shell-like
                    # text. Only their executable position matters here.
                    if executable == "$" or executable in checks or uncertain_executable(executable, joined):
                        raise ValueError(f"unresolved multiline dispatch at line {number}")
                elif ((command_prefix.match(command) or name == "$") and may_hide_check(
                        command if command.endswith(" " + chr(92)) else joined)
                      and not simple_executable(joined)
                      and not any(shell_invocation(part) in checks for part in lines[number:following])):
                    raise ValueError(f"ambiguous prefix before an assertion at line {number}")
    if inactive is not None:
        inactive.update(number for number, owner in owners.items() if owner)
        inactive.update(data_rows.difference(arm_commands or {}))
    if proofs is not None:
        # Even the function that writes receipts can affect the outcome.
        # It ends a runtime path, but its body belongs to the static proof.
        helpers = set(definitions)
        children = {name: set() for name in helpers}
        # Follow possible command references even inside a pipeline, a compact
        # definition, or an argument to a shell predicate. Extra edges only
        # request a review of more assertions when a helper changes.
        for owner in helpers:
            for body in definitions[owner]:
                for statement in body:
                    children[owner].update(helpers.intersection(re.findall(r"[\w.:+-]+", statement)))
                    # Bash joins adjacent quoted fragments before lookup.
                    # Retain lexical edges as well for multiline statements.
                    if any(c in statement for c in ("'", '"', chr(92))):
                        try:
                            children[owner].update(helpers.intersection(shell_words(statement)))
                        except ValueError:
                            joined = re.sub(r"""['"\\]""", "", statement)
                            children[owner].update(helpers.intersection(re.findall(r"[\w.:+-]+", joined)))
        for root in helpers:
            used = set()
            pending = {root}
            while pending:
                current = pending.pop()
                used.add(current)
                pending.update(children[current] - used)
            proofs[root] = tuple((name, tuple(map(tuple, definitions[name]))) for name in sorted(used))
        if not paths:
            # A helper that returns a status is often a predicate inside
            # another command. Retain the complete calling line and helper
            # graph without demanding an assertion receipt from a predicate.
            # Evaluate expansion failures on whole words. Keep the
            # original physical rows for assertion counts and dispatch.
            expansion_rows = list(commands)
            for first, word in quoted_words.items():
                expansion_rows[first - 1] = [*commands[first - 1], (True, word)]
            # A backslash-newline joins the next argument to the
            # original command. Keep its effects at that command only.
            joined_lines = {}
            for first in continuations:
                if first - 1 in continuations or first in data_rows:
                    continue
                last = first
                while last in continuations and last < len(lines):
                    last += 1
                if last == first:
                    continue
                joined = "".join(line[:-1] for line in lines[first-1:last-1])
                joined += quoted_words.get(last, lines[last - 1])
                joined_lines[first] = joined
                expansion_rows[first - 1] = list(command_sites(joined, ShellContext()))
                for index in range(first, last):
                    expansion_rows[index] = []
            # Bash expands an unquoted document as part of its redirection.
            # Quotes and comment markers in the payload are literal data.
            def reads_document(n, strict):
                return any(required_parameter(line, strict, document=True)
                           for line in expanding.get(n, ()))

            exits = {n for n, row in enumerate(expansion_rows, 1)
                     if reads_document(n, False) or any(failure_exit(command) for _, command in row)}
            # Absence of a direct counter write is not a proof: read and
            # printf can assign through a computed name. Only skip an
            # unchanged zero status after literal output or no-ops.
            if not writes and lines and lines[0].strip() == "FAILURES=0":
                for n, line in enumerate(lines[1:], 2):
                    if n in data_rows or not line.strip() or line.lstrip().startswith("#"):
                        continue
                    if re.fullmatch(r'\s*exit\s+"?\$(?:FAILURES|\{FAILURES\})"?\s*', line):
                        exits.discard(n)
                        continue
                    if not re.fullmatch(r"(?:true|echo|printf|cat)(?:\s.*)?", line.strip()):
                        break
                    try:
                        words = shlex.split(line, comments=True)
                    except ValueError:
                        break
                    if len(expansion_rows[n-1]) != 1 or any(
                            w.startswith("-v") or "%n" in w or "$" in w or "`" in w for w in words):
                        break
            # POSIX mode can also terminate Bash on special builtin errors
            # even if a later command would succeed and errexit is off.
            def fatal_errors(cmd, preceding=""):
                return (changes_option(cmd, preceding) or changes_option(cmd, preceding, None, "posix")
                        or "POSIXLY_CORRECT" in cmd)

            # With errexit an arbitrary command can enforce a check.
            # Bind every subsequent invocation to the entire sequence of
            # option changes, even when a branch might restore the mode.
            modes, nounset = [], []
            if lines and lines[0].startswith("#!"):
                options = "set " + lines[0].partition(" ")[2]
                if fatal_errors(options) or "--posix" in options:
                    modes.append(lines[0])
                if changes_option(options, "", "u", "nounset"):
                    nounset.append(lines[0])
            # Functions can be declared before the option is set. Bind the
            # mode at the call site, where their expansions actually run.
            readers = {owners[n] for n, row in enumerate(expansion_rows, 1)
                       if owners.get(n) and (reads_document(n, True) or
                                             any(required_parameter(cmd, True) for _, cmd in row))}
            last_command = None
            reader_calls = {name for name, graph in proofs.items()
                            if any(child in readers for child, _ in graph)}
            for n, row in enumerate(expansion_rows, 1):
                # Empty scanner entries and comments do not run, even
                # when every command's exit status matters to Bash.
                if not any(cmd.strip() and not cmd.lstrip().startswith("#") for _, cmd in row):
                    continue
                adjacent = (n > 1 and len(row) == 1 and not row[0][0]
                            and not owners.get(n) and not owners.get(n - 1)
                            and n - 1 not in data_rows and n - 1 not in continuations)
                preceding = lines[n - 2] if adjacent else ""
                if any(fatal_errors(cmd, preceding) for _, cmd in row):
                    modes.append(lines[n - 1])
                if any(changes_option(cmd, preceding, "u", "nounset") for _, cmd in row):
                    nounset.append(lines[n - 1])
                if owners.get(n):
                    continue
                targets = set()
                if nounset:
                    targets = {shell_invocation(cmd) for _, cmd in row} & (readers | reader_calls)
                if n not in data_rows:
                    last_command = n
                document_check = reads_document(n, bool(nounset))
                if document_check and preparations is not None:
                    preparations[n] = (*preparations.get(n, ()), *expanding[n])
                reads = nounset and (document_check or targets or
                                     any(required_parameter(cmd, True) for _, cmd in row))
                if modes or reads:
                    exits.add(n)
                    if preparations is not None:
                        preparations[n] = (*preparations.get(n, ()), *modes,
                                           *(nounset if reads else ()), *sorted(targets))
            # Bash returns the last foreground command's status even
            # without errexit. Its loss can mask a still-present assertion.
            # A trailing function definition succeeds without running its
            # body. Its status replaces the preceding command's status.
            if last_command and last_command > last_definition:
                row = expansion_rows[last_command - 1]
                plain = joined_lines.get(last_command, lines[last_command - 1]).strip()
                word = shell_invocation(plain)
                always_passes = len(row) == 1 and word not in helpers and literal_success(plain)
                # A check at the start of a list or pipeline says nothing
                # about the status of the last command in that list.
                single_check = word in checks and len(row) == 1
                if single_check and final_checks is not None:
                    final_checks.add(last_command)
                if not single_check and word not in {"exit", "return"} and not always_passes:
                    # The enclosing shell observes one result after the loop,
                    # independent of the number of times its body executed.
                    if plain == "done" and iterations is not None:
                        iterations.pop(last_command, None)
                    exits.add(last_command)
                    if preparations is not None:
                        preparations[last_command] = (*preparations.get(last_command, ()),
                                                      "final shell status")
            potential = indirect_helpers | {owners[n] for n in exits if owners[n]}
            wrappers = {name for name, graph in proofs.items()
                        if any(child in potential for child, _ in graph)}
            for n, row in enumerate(commands, 1):
                if owners.get(n):
                    continue
                targets = {shell_invocation(cmd) for _, cmd in row} & wrappers
                if n in exits or targets:
                    standalone.add(n)
                    if targets and preparations is not None:
                        preparations[n] = (*preparations.get(n, ()), *sorted(targets))
    alternatives = []
    if conditions is not None or paths or standalone:
        guards = success_conditions(lines, commands, alternatives, data_rows, standalone, blocks_by_line)
        if conditions is not None:
            for line_number, branch in guards.items():
                conditions[line_number] = conditions.get(line_number, ()) + branch
    # A direct success already carries its whole conditional, including
    # the failure arm. Otherwise retain the counter as a separate static
    # obligation. A runtime receipt cannot be inferred from silence.
    if standalone:
        if paths:
            raise ValueError(f"missing direct success for failure counter at line {min(standalone)}")
        for number in standalone:
            if not any(row == number and name in checks for _, name, row, _ in calls):
                count = len((iterations or {}).get(number, ())) or 1
                calls.append((None, "assertion_passed", number, count))
    if preparations is not None:
        def control_prefix(number):
            # A condition can skip a whole group as well as a single command.
            prefix = []
            for row in range(number - 1, 0, -1):
                previous = code.get(row, lines[row - 1])
                if not previous and row not in data_rows:
                    continue
                if row not in continuations and row not in pending_operators:
                    break
                prefix.append(previous)
            return tuple(reversed(prefix))

        for number in {row for owner, name, row, _ in calls if not owner and name in checks}:
            enclosing = []
            for first, last in boundaries:
                if first < number < last:
                    enclosing.extend((*control_prefix(first), code[first], code[last]))
            # Branches and loop iterations already carry their own inputs.
            # Repeating the raw header would make enumeration order part of
            # every check, even where only the final status depends on it.
            for first, last in blocks_by_line:
                if first < number < last:
                    enclosing.extend(control_prefix(first))
                    if code[last].strip() not in ("done", "fi", "esac"):
                        enclosing.append(code[last])
            prefix = control_prefix(number)
            if enclosing or prefix:
                preparations[number] = (*preparations.get(number, ()), *enclosing, *prefix)
    if paths:
        yield from assertion_paths(calls, checks, iterations or {}, alternatives)
        return
    for owner, name, number, count in sorted(calls, key=lambda row: row[2]):
        if not owner and name in checks:
            for _ in range(count or 1):
                yield number


def assertion_paths(calls, checks, iterations, alternatives):
    """Require each nested check at its own call site, once per invocation."""
    children = {}
    for owner, name, line, count in calls:
        if name in checks:
            for inputs in iterations.get(line, [()] * count):
                children.setdefault(owner, []).append((name, line, inputs))

    def expand(name, seen):
        if name == "assertion_passed" or name not in children:
            return [frozenset({()})]
        if name in seen:
            raise ValueError(f"recursive self-test helper: {name}")
        branches = {}
        for child, line, inputs in children[name]:
            paths = [frozenset(((line, inputs),) + path for path in group)
                     for group in expand(child, seen | {name})]
            branches.setdefault(line, []).extend(paths)
        # One check in each arm of a simple if/else is one obligation.
        # An if without a matching alternative must still execute.
        for opening, split, closing in alternatives:
            inside = [line for line in branches if opening < line < closing]
            if len(inside) == 2:
                left, right = inside
                if left < split < right and len(branches[left]) == len(branches[right]) == 1:
                    branches[left][0] |= branches.pop(right)[0]
        return [group for groups in branches.values() for group in groups]

    def key(frames):
        lines = tuple(line for line, _ in frames)
        values = tuple(value for _, inputs in frames for _, value in inputs)
        return lines + values

    for name, line, inputs in children.get(None, []):
        for group in expand(name, set()):
            yield frozenset(key(((line, inputs),) + path) for path in group)


class LinkedPaths:
    """Equate observed path prefixes without expanding cyclic links into more paths."""

    def __init__(self):
        self.by_path = {}
        self.parents = {}
        self.children = {}
        self.names = {}
        self.up = {}
        self.traversals = {}
        self.reverse = {}
        self.parts = set()
        self.indexed = False

    def root(self, node):
        while node in self.parents:
            node = self.parents[node]
        return node

    def observe(self, path):
        if path in self.by_path:
            return self.root(self.by_path[path])
        node = self.root(0)
        parts = Path(path).parts
        if ".." in parts and path not in self.traversals:
            self.traversals[path] = parts
            self.parts.update(parts)
            self.indexed = False
        for part in parts:
            children = self.children.setdefault(node, {})
            if part not in children:
                child = children[part] = object()
                if part in self.parts:
                    self.indexed = False
                if part != "..":
                    self.up[child] = {child if part == "/" else node}
            node = self.root(children[part])
        self.by_path[path] = node
        self.names.setdefault(node, set()).add(path)
        return node

    def join(self, first, second):
        # Each successful merge reduces the number of nodes. Matching
        # children must merge even if the files appeared before the link.
        pending = [(self.observe(first), self.observe(second))]
        while pending:
            a, b = pending.pop()
            a, b = self.root(a), self.root(b)
            if a == b:
                continue
            self.indexed = False
            self.parents[b] = a
            self.up.setdefault(a, set()).update(self.up.pop(b, ()))
            self.names.setdefault(a, set()).update(self.names.pop(b, ()))
            children = self.children.setdefault(a, {})
            for name, child in self.children.pop(b, {}).items():
                if name in children:
                    pending.append((children[name], child))
                else:
                    children[name] = child

    def destinations(self, parts):
        # A link can have several parents. Walk upward only when asked,
        # without equating the parents of two linked files. Always keep
        # the lexical path for leading .. outside the known tree.
        nodes = {self.root(0)}
        for part in parts:
            following = set()
            for node in nodes:
                if part == "..":
                    following.update(self.root(p) for p in self.up.get(node, ()))
                child = self.children.get(node, {}).get(part)
                if child is not None:
                    following.add(self.root(child))
            nodes = following
        return nodes

    def aliases(self, path):
        node = self.observe(path)
        if not self.traversals:
            return self.names[node]
        # Rebuild only when a join, a new traversal or a previously
        # absent component can change the set of possible destinations.
        if not self.indexed:
            self.reverse.clear()
            for spelling, parts in self.traversals.items():
                for destination in self.destinations(parts):
                    self.reverse.setdefault(destination, set()).add(spelling)
            self.indexed = True
        nodes = self.destinations(self.traversals[path]) if path in self.traversals else {node}
        result = set()
        for candidate in nodes:
            result.update(self.names.get(candidate, ()))
            result.update(self.reverse.get(candidate, ()))
        return result
