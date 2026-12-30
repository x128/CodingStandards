"""Read the documented Markdown tracker. No assignment, ranking or writes."""
from collections import defaultdict
import json
from pathlib import Path
import re
import sys


# Follow task_id_names_branch for existing IDs. Only newly allocated IDs use T-numbers.
ID = r"[A-Za-z0-9._-]+"
HEADING = re.compile(rf"^ {{0,3}}###\s+({ID})\s*:\s*(.*)")
FIELD = re.compile(r"^\s*-\s+\*\*(Status|Blocks|Blocked by|Shares context with)\*\*:\s*(.*)$")
INCOMPLETE = re.compile(rf"^ {{0,3}}###\s+({ID})(?:\s|$)")


def lines(text):
    fence = None
    comment = False
    columns = None
    for number, line in enumerate(text.splitlines(), 1):
        if fence:
            if re.fullmatch(r" {0,3}" + fence[0] + "{" + str(len(fence)) + r",}\s*", line):
                fence = None
            continue
        if not comment and (match := re.match(r" {0,3}(`{3,}|~{3,})", line)):
            fence = match[1]
            continue
        if comment:
            if "-->" not in line:
                continue
            line = line.partition("-->")[2]
            comment = False
        line = re.sub(r"<!--.*?-->", "", line)
        if "<!--" in line:
            line = line.partition("<!--")[0]
            comment = True
        if not line.strip().startswith("|"):
            columns = None
            yield line
            continue
        cells = [part.strip() for part in re.split(r"(?<!\\)\|", line.strip()[1:].removesuffix("|"))]
        if columns is None:
            header = [item.lower() for item in cells]
            if "id" in header and "status" in header:
                columns = header
            continue
        if all(re.fullmatch(r":?-+:?", item) for item in cells):
            continue
        # Keep every named endpoint even when the row cannot establish
        # readiness. Repeated headers must not overwrite an earlier edge.
        fields = defaultdict(list)
        for column, value in zip(columns, cells):
            fields[column].append(value)
        if len(set(columns)) != len(columns):
            status = "ambiguous task table"
        elif len(cells) != len(columns):
            status = "incomplete table row"
        else:
            status = fields["status"][0]
        for key in fields["id"] or [""]:
            if not re.fullmatch(ID, key):
                key = f"<invalid ID at line {number}>"
            # Tables may omit the title column.
            yield (key, (fields["title"] or fields["task"] or [None])[0])
            yield f"- **Status**: {status}"
            for field in ("Blocks", "Blocked by"):
                for value in fields[field.lower()]:
                    if value and value not in ("-", "—"):
                        yield f"- **{field}**:"
                        yield "    " + re.sub(r"<br\s*/?>", ",", value, flags=re.I)
    if fence or comment:
        raise ValueError("unclosed code fence or comment")


def state(value):
    value = value.strip()
    for name, icon, words in (("done", "✅", "done"), ("cancelled", "❌", "cancelled|canceled"),
                              ("active", "⏳", "in progress"), ("todo", "💡", "to-do|todo|to do")):
        if value == icon or re.fullmatch(rf"(?:{icon}\s*)?(?:{words})[.]?", value, re.I):
            return name
    return "unknown"


def inventory(text):
    statuses = {}
    needs = defaultdict(set)
    problems = defaultdict(set)
    task = relation = None
    empty_fields = {}
    inspect = defaultdict(list)
    table = {}
    records = []
    for record in lines(text):
        if isinstance(record, tuple):
            table[len(records)] = record
            record = "###"
        records.append(record)
    known = defaultdict(set)
    titles = defaultdict(set)
    # Identify records before interpreting their titles. A missing title
    # cannot suppress an outgoing edge. Keep prose sections out of the graph.
    headings = {}
    pending = None
    declared = {heading[1] for line in records if (heading := HEADING.match(line))}
    declared.update(key for key, _ in table.values())
    for index, line in enumerate(records):
        if re.match(r"^ {0,3}#", line):
            pending = None
            heading = HEADING.match(line)
            if heading or index in table:
                key, title = table[index] if index in table else (heading[1], heading[2].strip())
                headings[index] = key
                if not re.fullmatch(ID, key):
                    problems[key].add("missing or invalid table ID")
                if title == "":
                    problems[key].add("missing title")
                known[key].add(title)
                if title:
                    titles[title].add(key)
            elif partial := INCOMPLETE.match(line):
                key = partial[1]
                if key in declared:
                    headings[index] = key
                    problems[key].add("incomplete heading")
                else:
                    pending = index, key
            elif re.match(r"^ {0,3}###(?:\s|$)", line):
                # Retain outgoing edges even without an ID. The synthetic
                # key cannot collide with table line numbers or valid IDs.
                pending = index, f"<invalid heading at record {index + 1}>"
        elif pending and FIELD.match(line):
            position, key = pending
            headings[position] = key
            known[key].add("")
            problems[key].add("incomplete heading")
            pending = None

    def endpoint_id(token):
        # A period is legal inside an ID. Prefer exact names, then remove
        # sentence punctuation only if the resulting task actually exists.
        if token not in known and token.rstrip(".") in known:
            return token.rstrip(".")
        return token

    def title_matches(label):
        for end in re.finditer(r"[,;]|$", label):
            candidate = label[:end.start()].strip()
            if candidate and candidate in titles:
                yield candidate

    def possible_titles(value):
        # A conflicting title can belong to any item of the list and may
        # itself contain separators. Consider every candidate boundary.
        for match in re.finditer(rf"(?:^|[,;])\s*{ID}\s+", value):
            for title in title_matches(value[match.end():]):
                yield from titles[title]

    def references(value):
        # Resolve the full label before interpreting punctuation as a
        # separator. Never split a title known to belong to a different ID.
        result = []
        while value:
            item = re.match(ID, value)
            if not item:
                return None
            key = item[0]
            rest = value[item.end():]
            if rest and rest[0].isspace():
                label = rest.strip()
                options = list(title_matches(label))
                if options or (label and label[0] not in ",;"):
                    if not options or known.get(key) != {options[-1]}:
                        return None
                    rest = label[len(options[-1]):]
            result.append(key)
            rest = rest.strip()
            if not rest:
                return result
            if rest[0] not in ",;":
                return None
            value = rest[1:].strip()
        return None

    for index, line in enumerate(records):
        if re.match(r"^ {0,3}#", line):
            relation = task = None
            if index in headings:
                task = headings[index]
                if task == "T-000":
                    task = None
                elif task in statuses:
                    problems[task].add("duplicate ID")
                else:
                    statuses[task] = []
            continue
        if not task:
            continue
        if match := FIELD.match(line):
            field, value = match.groups()
            relation = None
            if field == "Status":
                statuses[task].append(state(value))
            elif field != "Shares context with":
                relation = field
                detached = False
                declaration = index
                empty_fields[declaration] = (task, field)
                if value:
                    line = "    " + value
                else:
                    continue
            else:
                continue
        elif re.match(r"^\s*-\s+\*\*[^*]+\*\*:", line):
            relation = None
            continue
        if not line.strip():
            continue
        if relation:
            value = re.sub(r"^[-*+]\s+", "", line.strip())
            if value == "Measurable exit criteria:" and not line.startswith((" ", "\t")):
                relation = None
                continue
            if index > declaration and not records[index - 1].strip():
                detached = True
            if detached:
                # A detached paragraph with an unknown leading word may
                # be prose or a stale reference. Do not decide by language,
                # capitalisation, or terminal punctuation. Ask the selector.
                labelled = re.fullmatch(rf"({ID})\s+(.+)", value)
                exact = labelled and known.get(labelled[1]) == {labelled[2]}
                missing = labelled and labelled[1] not in known and re.fullmatch(r"T-\d+", labelled[1])
                bare = endpoint_id(value) in known or re.fullmatch(r"T-\d+", value)
                if not (exact or missing or bare):
                    entry = dict(line=index + 1, field=relation, text=line)
                    if relation == "Blocks":
                        candidates = {endpoint_id(word) for word in re.findall(ID, value)}
                        candidates.update(possible_titles(value))
                        entry["targets"] = sorted(candidates & known.keys())
                    inspect[task].append(entry)
                    continue
            # Accept a list of IDs or a single ID with its title. Retain all
            # named edges in ambiguous prose, even for later declarations.
            first = re.fullmatch(rf"({ID})\s+(.+)", value)
            refs = references(value)
            if refs is None:
                # A nonmatching label is not evidence that the whole line
                # is a title. Keep all plausible endpoints regardless of markup.
                tokens = [endpoint_id(token) for token in re.findall(ID, value)]
                refs = {token for token in tokens if token in known or not token.isalpha()}
                if first:
                    refs.add(first[1])
                for alternative in re.split(r"\b(?:and|or)\b|[^\w.\s-]+", value, flags=re.I)[1:]:
                    if endpoint := re.search(ID, alternative):
                        refs.add(endpoint[0])
                if relation == "Blocks":
                    refs.update(possible_titles(value))
                if relation == "Blocks" and first and known.keys().isdisjoint(refs):
                    # An absent downstream task cannot block its own predecessor.
                    refs = [first[1]]
                else:
                    problems[task].add("invalid " + relation)
            if refs:
                empty_fields.pop(declaration, None)
            for other in (map(endpoint_id, refs) if relation == "Blocks" else refs):
                target, source = (task, other) if relation == "Blocked by" else (other, task)
                needs[target].add(source)
        else:
            relation = None
    for owner, field in empty_fields.values():
        problems[owner].add("empty " + field)
    if not statuses:
        raise ValueError("no task headings")
    for key, entries in statuses.items():
        if len(entries) != 1 or "unknown" in entries:
            problems[key].add("ambiguous status")
    # Report only actual cycle members. A third task waiting on the cycle
    # retains its direct reason and independent work remains selectable.
    for key in statuses:
        seen = set()
        pending = list(needs.get(key, ()))
        while pending:
            source = pending.pop()
            if source == key:
                problems[key].add("cycle")
                break
            if source not in seen:
                seen.add(source)
                pending.extend(needs.get(source, ()))
    return statuses, needs, problems, inspect


def select(text, *, prose=()):
    statuses, needs, problems, inspect = inventory(text)
    for key in list(inspect):
        inspect[key] = [row for row in inspect[key] if (key, row["field"], row["line"], row["text"]) not in prose]
        if not inspect[key]:
            del inspect[key]
        elif any(row["field"] == "Blocked by" for row in inspect[key]):
            problems[key].add("inspect possible prerequisite")
        # A possible outgoing reference holds the named target until
        # inspection. Resolve after filtering so a prose decision is local.
        for row in inspect.get(key, ()):
            for target in row.get("targets", ()):
                problems[target].add("inspect possible predecessor " + key)
    # Propagate inconsistent completion through the whole chain before
    # selecting work, independent of the order of records.
    completed = {key for key, entries in statuses.items() if entries == ["done"] and not problems[key]}
    while incomplete := {key for key in completed if not needs[key] <= completed}:
        for key in incomplete:
            problems[key].add("unresolved prerequisite of completed task")
        completed -= incomplete
    ready, waiting, active = [], {}, []
    for task, entries in statuses.items():
        if not problems[task] and entries in (["done"], ["cancelled"]):
            continue
        if entries == ["active"]:
            active.append(task)
        blockers = {}
        for source in sorted(needs[task]):
            if source not in statuses:
                blockers[source] = "missing"
            elif problems[source]:
                blockers[source] = "ambiguous"
            elif statuses[source] != ["done"]:
                blockers[source] = statuses[source][0]
        if blockers or problems[task]:
            waiting[task] = dict(requires=blockers, problems=sorted(problems[task]))
        elif entries == ["todo"]:
            ready.append(task)
    unresolved = defaultdict(list)
    for target, sources in needs.items():
        if target not in statuses:
            for source in sources:
                unresolved[source].append(target)
    return dict(ready=ready, active=active, waiting=waiting, inspect=dict(inspect),
                unresolved={key: sorted(items) for key, items in unresolved.items()})


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="List work available in the current tracker.")
    parser.add_argument("--prose", action="append", nargs=4, default=[],
                        metavar=("TASK", "FIELD", "LINE", "TEXT"),
                        help="one inspected line, for this read only")
    args = parser.parse_args()
    try:
        prose = {(key, field, int(number), text) for key, field, number, text in args.prose}
        print(json.dumps(select(Path("TASK_TRACKER.md").read_text(encoding="utf-8"), prose=prose)))
    except (OSError, ValueError) as error:
        sys.exit(f"Cannot select work from TASK_TRACKER.md. Inspect the tracker. {error}")
