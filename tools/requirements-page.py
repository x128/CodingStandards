#!/usr/bin/env python3
"""requirements-page.py — one page of a project's requirements, for a person to look at.

Every level in order: each requirement with its picture or recording at its side, its status,
what it serves and what serves it, as links. With --since, only what changed since that commit:
words taken out and put in, and the pictures before and after.

Run from the project's root:
  CodingStandards/tools/requirements-page.py OUT_DIR [--since COMMIT] [--title TITLE]

Writes OUT_DIR/index.html and the pictures it shows. Nothing in the project is changed.
Exit: 0 — written; 1 — a requirement has no reason above it, a link leads to no requirement, or a
picture is missing or has no alt:
the page is written all the same, and each is printed.
"""
import argparse, difflib, html, os, posixpath, re, subprocess, sys

ROOT = "requirements"
IDENTIFIER = r"(?:goal|policy|feature|design|requirement)\.[a-z0-9-]+"
STATUS = {"agreed": "ok", "waiting for an answer": "wait", "wanted, not planned": "later", "dropped": "gone"}


def git(*args):
    return subprocess.run(["git", *args], capture_output=True)


def files_now():
    for folder, _, names in os.walk(ROOT):
        for name in names:
            path = os.path.join(folder, name)
            with open(path, "rb") as file:
                yield path, file.read()


def files_at(commit):
    if git("rev-parse", "--verify", commit + "^{commit}").returncode:
        sys.exit(f"no such commit: {commit}")
    for path in git("ls-tree", "-r", "-z", "--name-only", commit, ROOT).stdout.decode().split("\0"):
        if path:
            yield path, git("show", f"{commit}:{path}").stdout


class Requirement:
    def __init__(self, path, section, title, lines, shared):
        self.path, self.section, self.title, self.shared = path, section, title, shared
        body = "\n".join(lines).strip()
        found = re.match(rf"`({IDENTIFIER})`\s*\n?", body)
        self.id = found[1] if found else None
        body = body[found.end():] if found else body
        body = re.sub(r"^(- \*\*[^*]+\*\*: .*(?:\n  .*)+)$", lambda m: " ".join(m[1].split()), body, flags=re.M)
        self.fields = dict(re.findall(r"^- \*\*([^*]+)\*\*: (.*)$", body, re.M))
        self.media = [
            (self.place(tag_value(tag, "src")), tag_value(tag, "alt"), tag_value(tag, "width"))
            for tag in re.findall(r"<img[^>]*>", body)
        ]
        body = re.sub(r"^- \*\*(Status|Serves|Decided by)\*\*: .*\n?", "", body, flags=re.M)
        self.in_table = {self.place(tag_value(tag, "src")) for row in re.findall(r"^\|.*$", body, re.M)
                         for tag in re.findall(r"<img[^>]*>", row)}
        self.text = re.sub(r"^(\|.*)$|<(?:img|br)[^>]*>\n?", lambda m: m[1] or "", body, flags=re.M).strip()

    def place(self, source):
        return posixpath.normpath(posixpath.join(posixpath.dirname(self.path), source))

    def serves(self):
        return list(dict.fromkeys(self.shared + re.findall(IDENTIFIER, self.fields.get("Serves", ""))))

    def has_reason(self):
        own = self.fields.get("Serves", "").strip("` ")
        return own not in ("not known", "nothing above") and bool(own or self.shared)

    def compared(self):
        return "\n".join([self.title, *(f"{k}: {v}" for k, v in sorted(self.fields.items())),
                          *(["Section serves: " + ", ".join(self.shared)] if self.shared else []), self.text,
                          *(f"Picture: {alt}" for _, alt, _ in self.media)])


def tag_value(tag, name):
    found = re.search(rf'{name}="([^"]*)"', tag, re.S)
    return " ".join(found[1].split()) if found else ""


def parse(path, text):
    """The file's title, its introduction, and its sections with their requirements."""
    title, sections, current = "", [["", [], []]], None
    for line in text.split("\n"):
        if line.startswith("# "):
            title = line[2:]
        elif line.startswith("## "):
            sections.append([line[3:], [], []])
            current = None
        elif line.startswith("### "):
            current = (line[4:], [])
            sections[-1][2].append(current)
        else:
            (current[1] if current else sections[-1][1]).append(line)
    out = []
    for name, intro, items in sections:
        intro = "\n".join(intro).strip()
        group = re.search(r"^- \*\*Serves\*\*: (.*(?:\n  .*)*)$", intro, re.M)
        shared = re.findall(IDENTIFIER, group[1]) if group else []
        out.append((name, intro, [Requirement(path, name, head, body, shared) for head, body in items]))
    return title, out


def load(files):
    blobs = dict(files)
    pages = {p: parse(p, b.decode()) for p, b in sorted(blobs.items()) if p.endswith(".md")}
    return blobs, pages, {r.id: r for _, s in pages.values() for _, _, items in s for r in items if r.id}


def inline(text, known):
    text = html.escape(text, quote=False)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)

    def code(found):
        name = found[1]
        if name in known:
            return f'<a href="#{name.replace(".", "-")}">{html.escape(known[name].title)}</a>'
        return f"<code>{name}</code>"

    return re.sub(r"`([^`]+)`", code, text)


def blocks(text, known):
    out = []
    for block in re.split(r"\n\s*\n", text):
        lines = block.strip("\n").split("\n")
        if not block.strip():
            continue
        if lines[0].startswith("|"):
            rows = [[inline(c.strip(), known) for c in l.strip().strip("|").split("|")] for l in lines]
            head = "".join(f"<th>{c}</th>" for c in rows[0])
            body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows[2:])
            out.append(f'<div class="wide"><table><tr>{head}</tr>{body}</table></div>')
        elif re.match(r"(\d+\.|-) ", lines[0]):
            items = re.split(r"\n(?=(?:\d+\.|-) )", "\n".join(lines))
            kind = "ol" if lines[0][0].isdigit() else "ul"
            texts = (re.sub(r"^(\d+\.|-) ", "", i) for i in items)
            out.append(f"<{kind}>" + "".join(f"<li>{inline(' '.join(t.split()), known)}</li>" for t in texts) + f"</{kind}>")
        else:
            out.append(f"<p>{inline(' '.join(' '.join(lines).split()), known)}</p>")
    return "".join(out)


def changed_words(before, after):
    def words(text):
        return re.findall(r"\n|[^\S\n]+|[^\s]+", text)

    a, b, out = words(before), words(after), []
    for kind, i, j, k, l in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        gone, come = html.escape("".join(a[i:j])), html.escape("".join(b[k:l]))
        if kind == "equal":
            out.append(come)
        else:
            out.append((f"<del>{gone}</del>" if gone.strip() else "") + (f"<ins>{come}</ins>" if come.strip() else come))
    return f'<div class="words">{"".join(out)}</div>'


class Page:
    def __init__(self, out):
        self.out, self.faults = out, []
        os.makedirs(os.path.join(out, "media"), exist_ok=True)

    def picture(self, path, alt, width, blobs, side=""):
        if path not in blobs:
            self.faults.append(f"no picture: {path}")
            return ""
        if not alt:
            self.faults.append(f"no alt: {path}")
        name = side + os.path.relpath(path, ROOT).replace("media/", "").replace("/", "-")
        with open(os.path.join(self.out, "media", name), "wb") as file:
            file.write(blobs[path])
        size = f' width="{width}"' if width else ""
        return f'<img src="media/{name}"{size} alt="{html.escape(alt)}" loading="lazy">'

    def head(self, r, label=""):
        status = r.fields.get("Status", "")
        badge = f'<span class="{STATUS.get(status, "later")}">{html.escape(status)}</span>' if status else ""
        by = r.fields.get("Decided by", "")
        by = f"<span>decided by {html.escape(by)}</span>" if by.startswith("agent") else ""
        return f'<h3>{html.escape(r.title)}</h3><p class="marks">{label}{badge}{by}<code>{r.id or ""}</code></p>'

    def item(self, r, blobs, known, served):
        up = [inline(f"`{i}`", known) for i in r.serves()]
        down = [inline(f"`{i}`", known) for i in served.get(r.id, [])]
        links = (f"<p class=links>Serves: {', '.join(up)}</p>" if up else "") + (
            f"<p class=links>Served by: {', '.join(down)}</p>" if down else "")
        shown = {p: self.picture(p, a, w, blobs) for p, a, w in r.media}
        media = "".join(picture for p, picture in shown.items() if p not in r.in_table)
        text = blocks(re.sub(r"<img[^>]*>", lambda m: f"\0{r.place(tag_value(m[0], 'src'))}\0", r.text), known)
        text = re.sub("\0(.*?)\0", lambda m: shown.get(html.unescape(m[1]), ""), text)
        return (f'<article id="{(r.id or "").replace(".", "-")}" class="{"with" if media else ""}"><div>{self.head(r)}'
                f'{text}{links}</div>{f"<figure>{media}</figure>" if media else ""}</article>')


STYLE = """:root{color-scheme:light dark;--bg:light-dark(#fff,#1c1d1f);--ink:light-dark(#17191c,#eceded);--soft:light-dark(#585e66,#aab0b8);--line:light-dark(#d9dce0,#3a3d42);--link:light-dark(#1a5bc4,#8ab6ff)}
:root[data-theme=light]{color-scheme:light}:root[data-theme=dark]{color-scheme:dark}
*{box-sizing:border-box;min-width:0}html{scroll-padding-top:64px}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 -apple-system,system-ui,sans-serif;overflow-x:clip}
nav{position:sticky;top:0;z-index:1;display:flex;gap:4px;overflow-x:auto;background:var(--bg);border-bottom:1px solid var(--line);padding:0 max(16px,calc(50vw - 604px))}
nav a{flex:none;padding:12px 10px;color:var(--ink);text-decoration:none;font-size:15px}
main{max-width:1240px;margin:auto;padding:24px 16px 80px}h1{font-size:34px;line-height:1.1;margin:0 0 8px}
h2{font-size:28px;line-height:1.15;margin:64px 0 8px}h2 small{color:var(--soft);font-size:16px;font-weight:400;display:block}
.section{font-size:21px;font-weight:600;margin:40px 0 4px}h3{font-size:18px;line-height:1.3;margin:0}
article{padding:20px 0;border-top:1px solid var(--line);display:grid;gap:12px 32px}article p,article li{max-width:72ch}article p{margin:8px 0}
article.with{grid-template-columns:minmax(0,1fr) minmax(0,1.1fr);align-items:start}figure{margin:0;display:grid;gap:12px}
img{display:block;max-width:100%;height:auto;border-radius:6px}.marks{display:flex;flex-wrap:wrap;gap:4px 12px;font-size:13px;color:var(--soft);margin:4px 0 8px!important}
.wait{color:light-dark(#8a5300,#f0c25a);font-weight:600}.gone{color:light-dark(#b3261e,#ff9a92);font-weight:600}
a{color:var(--link)}.links{font-size:14px;color:var(--soft)}code{font-size:.88em;overflow-wrap:anywhere}
.wide{overflow-x:auto;margin:12px 0}table{border-collapse:collapse;font-size:14px}th,td{text-align:left;vertical-align:top;padding:6px 14px 6px 0;border-bottom:1px solid var(--line);min-width:90px}td img{max-width:calc(100vw - 32px)}td img:not([width]){width:260px}
.words{white-space:pre-wrap;max-width:80ch;margin-top:8px}ins{background:light-dark(#d2f0dc,#164a2c);text-decoration:none}del{background:light-dark(#fbd9d6,#5c2320)}
@media(max-width:760px){article.with{grid-template-columns:minmax(0,1fr)}h2{margin-top:48px}}"""


def check(page, blobs, pages, known):
    levels = {name.split(".")[0] for name in known}
    above = {"policy": {"goal"}, "feature": {"goal", "policy"}, "design": {"goal", "policy", "feature"},
             "requirement": {"goal", "policy", "feature", "design"}}
    for _, sections in pages.values():
        for name, _, items in sections:
            for r in items:
                level = (r.id or "").split(".")[0]
                if (level in above and levels & above[level] and name != "Dropped"
                        and r.fields.get("Status") != "dropped" and not r.has_reason()):
                    page.faults.append(f"no reason above it: {r.id}")
    texts = "\n".join(b.decode() for p, b in blobs.items() if p.endswith(".md"))
    for name in sorted(set(re.findall(rf"`({IDENTIFIER})`", texts)) - set(known)):
        page.faults.append(f"no such requirement: {name}")


def whole(page, blobs, pages, known):
    served, out, nav = {}, [], []
    for title, sections in pages.values():
        for name, intro, items in sections:
            for r in items:
                for upper in r.serves():
                    served.setdefault(upper, []).append(r.id)
    for number, (path, (title, sections)) in enumerate(pages.items()):
        level = re.search(r"/(L\d)-", path)
        label = f"{level[1]} {title}" if level else title
        nav.append(f'<a href="#file-{number}">{html.escape(label)}</a>')
        out.append(f'<h2 id="file-{number}">{html.escape(label)}<small>{path}</small></h2>')
        for name, intro, items in sections:
            out.append(f'<p class="section">{html.escape(name)}</p>' if name else "")
            out.append(blocks(intro, known))
            out.extend(page.item(r, blobs, known, served) for r in items)
    return nav, out


def changes(page, old, new):
    (blobs0, pages0, known0), (blobs1, pages1, known1) = old, new
    out, count = [], {"Added": 0, "Changed": 0, "Removed": 0}
    for name in [*known1, *(n for n in known0 if n not in known1)]:
        a, b = known0.get(name), known1.get(name)
        media0, media1 = (list(r.media) if r else [] for r in (a, b))
        same_media = [blobs0.get(p) for p, *_ in media0] == [blobs1.get(p) for p, *_ in media1]
        if a and b and a.compared() == b.compared() and same_media:
            continue
        kind = "Changed" if a and b else "Added" if b else "Removed"
        count[kind] += 1
        words = changed_words(a.compared() if a else "", b.compared() if b else "") if a and b else blocks((b or a).text, known1 if b else known0)
        pictures = ""
        if not same_media:
            before = "".join(page.picture(*m, blobs0, "before-") for m in media0)
            after = "".join(page.picture(*m, blobs1) for m in media1)
            pictures = (f"<figure>{'<p class=links>Before</p>' + before if before else ''}"
                        f"{'<p class=links>After</p>' if before else ''}{after}</figure>")
        out.append(f'<article class="{"with" if pictures else ""}"><div>{page.head(b or a, f"<b>{kind}</b>")}{words}</div>{pictures}</article>')
    return [], ["<p>" + ", ".join(f"{k.lower()}: {v}" for k, v in count.items()) + "</p>", *out]


def main():
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("out")
    options.add_argument("--since")
    options.add_argument("--title")
    options = options.parse_args()
    if not os.path.isdir(ROOT):
        sys.exit("no requirements/ here: run it from the project's root")
    page, new = Page(options.out), load(files_now())
    check(page, *new)
    nav, body = changes(page, load(files_at(options.since)), new) if options.since else whole(page, *new)
    title = html.escape(options.title or ("Changes in the requirements" if options.since else "Requirements"))
    with open(os.path.join(options.out, "index.html"), "w") as file:
        file.write(f'<!DOCTYPE html><html><head><meta charset="utf-8"><title>{title}</title>'
                   f'<meta name="claude:search" content="The requirements of a product, level by level, with pictures and links between them.">'
                   f'<meta name="viewport" content="width=device-width,initial-scale=1"><style>{STYLE}</style></head><body>'
                   f'{"<nav>" + "".join(nav) + "</nav>" if nav else ""}<main><h1>{title}</h1>{"".join(body)}</main></body></html>')
    for fault in page.faults:
        print(fault)
    sys.exit(1 if page.faults else 0)


main()
