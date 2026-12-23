# Skills

Skills that work by the standards of this repository, in the open Agent Skills format: for Claude
Code, Codex, Gemini CLI and any other agent that reads it. Each skill's own file says how to call
it.

## Available Skills

| Skill | Command | Purpose |
|-------|---------|---------|
| [code-review](./code-review/SKILL.md) | `/code-review` | Find what is wrong in code; each finding comes with options, and the user chooses |
| [refactor](./refactor/SKILL.md) | `/refactor` | Bring code to the standards — one target, or the whole project in rounds — and say how the rules worked |
| [test](./test/SKILL.md) | `/test` | Write or improve tests by testing.md |
| [qa](./qa/SKILL.md) | `/qa` | Accept a finished change as its user meets it, by testers who decide themselves what to look at, and replay on every defect that got past |
| [write](./write/SKILL.md) | `/write` | Write a message to the user in the chat that they understand on the first reading: their question, what happened and why, what they decide — without the machinery of the work; styles `precise` (default), `simple`, `explained` |
| [document](./document/SKILL.md) | `/document` | Write a document of a module or of the system in `docs/` |
| [self-document](./self-document/SKILL.md) | `/self-document` | Move explanations from comments into names, types, checks and tests |
| [theory](./theory/SKILL.md) | `/theory` | Write THEORY.md: where the project's concepts come from |
| [next](./next/SKILL.md) | `/next`, `/next T-014`, `/next <words>` | Take the next task, that one, or what the words say, through the task loop; or set the loop up |
| [new-project](./new-project/SKILL.md) | `/new-project` | Plan a new project before any code: questions, requirements, plan, tracker, AGENTS.md |
| [system-analyst](./system-analyst/SKILL.md) | `/system-analyst` | Write, restore and sort out the requirements of a project on any level |
| [ui-design](./ui-design/SKILL.md) | `/ui-design` | Write the requirements for how the screens look, before they are built: the direction the user chooses, the components, the screens with a sample of every state |
| [groom](./groom/SKILL.md) | `/groom` | Groom an epic before its work starts, or after a change the plan rests on: its tasks and their exit criteria, with the user |
| [policy](./policy/SKILL.md) | `/policy` | Turn a disagreement with the task loop into a rule or setting of the project |
| [self-improve](./self-improve/SKILL.md) | `/self-improve` | Change these standards by evidence, in their own repository: an issue, its cause asked anew, the change measured before and after |
| [reflect](./reflect/SKILL.md) | `/reflect` | Look back at work that went wrong: its cause up to the requirement, and an issue about the standards |
| [loss-check](./loss-check/SKILL.md) | `/loss-check` | Check that a change lost no information |
| [research](./research/SKILL.md) | `/research` | Research a question and keep its journal, to come back to it later |

## Setup

Agents of the open Agent Skills format (Codex, Gemini CLI and others) find skills in
`.agents/skills/`; Claude Code finds them only in `.claude/skills/`. Run this in the project root
before you start the agent: it links each skill of the standards into both, with relative links that
work in every clone where the submodule is initialised, and adds to `AGENTS.md` the line that
has every reply in the chat written with `/write`:

```bash
mkdir -p .agents/skills .claude/skills && for s in CodingStandards/.agents/skills/*/; do \
  n=$(basename "$s"); ln -sfn "../../${s%/}" ".agents/skills/$n"; ln -sfn "../../${s%/}" ".claude/skills/$n"; done
grep -qs '/write' AGENTS.md || echo '- Every reply to the user in the chat is written with `/write`.' >> AGENTS.md
```

Commit `.agents/skills/`, `.claude/skills/` and `AGENTS.md` with the project. A skill added to the
standards later needs the same command again.

## Creating Custom Skills

1. Create `<name>/SKILL.md` in this directory; `<name>` is the command.
2. Follow the structure:
   ```markdown
   ---
   name: <name>
   description: What it does. Use when ...
   ---

   # Skill Name

   What it does, what it needs, what it gives back.

   ## Instructions
   [What the agent should do when the skill is invoked]

   ## Allowed Prompts
   [What tools and actions are permitted]

   ## Example Usage
   [How to invoke the skill]
   ```
3. Until an agent loads a skill, its `description` is all the agent sees of it, and the agent
   decides by it whether to use the skill.
4. Say in the body every rule the skill needs; name a file by its path in the step that reads it.
   What is only linked to is not read.
5. Name another skill only by its name and purpose, never by its steps, sections or files.
