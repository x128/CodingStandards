---
name: refactor
description: >-
  Bring code to the standards without changing its behaviour: one target, or the whole project in
  rounds. Use when asked to refactor or clean up code.
---

# Refactor Skill

Refactor code to the standards: a named file, function or smell, or the whole project in rounds.

## Instructions

Refactor the named target or, without one, the project in rounds. Respect project and user
restrictions, including offline builds. Fetch declared build dependencies from official repositories
without asking. Record resolved packages with version and source. For any other download, identify
the file and source, flag unverified sources and ask first unless already authorized. Report missing
packages and what blocks them. Keep restricted or unanswered downloads, dependent work and
verification pending in the plan. Continue independent work. Silence grants no permission or scope
change.

1. **Identify scope**: Determine what code needs refactoring:
   - Specific file/function if provided
   - Code smells found during review
   - User-identified problem areas

2. **Analyze current state**:
   - Read the code thoroughly
   - Identify specific issues
   - Understand the context and dependencies
   - Check for existing tests

3. **Plan refactoring**: Apply these patterns as needed:

### Extract Method
When: Code block does multiple things or is repeated
```
// Before
processOrder() {
    // validate (10 lines)
    // calculate (15 lines)
    // save (10 lines)
}

// After
processOrder() {
    validate()
    calculate()
    save()
}
```

### Extract Class
When: Class has multiple responsibilities
```
// Before: UserManager handles user logic + email + persistence

// After: UserService has the core user logic, UserNotifier the email handling,
//        UserRepository the persistence
UserService
UserNotifier
UserRepository
```

### Replace Conditionals with Polymorphism
When: Repeated switch/if on type
```
// Before
if (type == "video") processVideo()
else if (type == "audio") processAudio()

// After
interface MediaProcessor { process() }
class VideoProcessor implements MediaProcessor
class AudioProcessor implements MediaProcessor
```

### Introduce Parameter Object
When: Multiple parameters travel together
```
// Before
createUser(name, email, age, address, city, country)

// After
createUser(personalInfo: PersonalInfo, address: Address)
```

### Replace Magic Numbers
When: Unexplained literal values
```
// Before
if (size > 52428800) { }

// After
MEGABYTE = 1024 * 1024
MAX_FILE_SIZE_BYTES = 50 * MEGABYTE
if (size > MAX_FILE_SIZE_BYTES) { }
```

### Remove Dead Code
When: Unreachable or unused code exists
- Delete it entirely
- Trust version control for history; the commit message says what was removed and why
- Commented-out code is dead code too; what it shows goes into that commit message

### Flatten Nested Conditionals
When: Deep nesting (>3 levels)
```
// Before
if (a) {
    if (b) {
        if (c) {
            doThing()
        }
    }
}

// After (guard clauses)
if (!a) return
if (!b) return
if (!c) return
doThing()
```

4. **Execute refactoring**:
   - Make one change at a time
   - Run tests after each change
   - Name the files and the message of each commit, or at the full cycle make it (`AGENTS.md`, "Who
     writes to git")

5. **Verify**:
   - Ensure tests still pass
   - Check no behavior changed (unless intentional)
   - Review the improvement
   - When comments were removed, a fresh agent runs `/loss-check` on the code before and after
   - Say what the rules did (see "How the Rules Worked")

## A Whole Project, in Rounds

Each round covers one list of departures from standards, with fresh agents. In `.claude/agents.conf`
use `REVIEWER` for listing and checking and `EXECUTOR` for changes. For `EVAL_PROVIDER=codex` use
`CODEX_REVIEWER` and `CODEX_EXECUTOR` (CLI defaults if absent). Record each step’s client. Only on
confirmed quota exhaustion retry unfinished work in a fresh authorized `EVAL_FALLBACK` session.
Without one keep progress and name the client for `EVAL_PROVIDER`.

1. **Before starting**, if not already specified, ask what must stay unchanged besides behaviour
   ("only behaviour", "also the public types platform code calls", "I will name it"). Wait for that
   answer.
2. **Save the project as it is**, outside the repository, to compare against in step 5.
3. **The list.** A fresh agent that will not do the work reads `AGENTS.md`, the standards, the
   requirements, the plan and the code, runs the build and the tests, and lists where the code
   departs from a rule of the standards: the place, the rule (quoted in a few words), and what to
   change. Not taste. It decides nothing for the human: a decision the standards ask the project to
   make that it has not made yet, or use case texts the requirements lack, are proposed to the
   human.
4. **The work.** Fresh engineers do the items one at a time; the build and the tests pass after
   each. Where an item's suggestion would break the rule it cites, the rule wins. An item that would
   change anything the user asked to preserve, behaviour, visible results, scope or a decision of
   the plan waits for the human. How the code is written — copies, names, tests, where code lives,
   what a decision of the plan already settles, a stale name or reason in the plan that leaves its
   choice as it is — never waits: find out, and decide.
5. **Check.** The build and the tests pass. A fresh agent reads the diff for code made harder to
   read and for tests that check less; another runs `/loss-check` against the saved project.
   What they find is repaired.
6. **Report.** First what is needed from the human: answers to what waits, whether to go on ("finish
   what waited", "one more pass over the whole project", "stop"), and the commit, where they said
   that they commit themselves. Then what was done, what waits, and what could not be run. The
   repository gets only the project.

## How the Rules Worked

After a refactoring, a fresh agent runs `/reflect` on it, with the human's request and every
correction in their words, and answers, each with the quoted line of the standard and the file
and line of code:
- Which change followed a rule and made the code harder to read or to change?
- Which rule was read two ways, or which two files of the standards say different things?
- Which problem of the code does no rule name?

The answers go into the report, or "nothing". A correction of the human on how the code is made goes
into `AGENTS.md`. The refactoring changes only the project. The answers about the standards or a
skill become an issue, which [/reflect](../reflect/SKILL.md) files.

## Output Format

```
## Refactoring: [target]

### What is needed from you
[Decisions, the commits to make unless the agent made them, or "nothing"]

### Issues Identified
1. [Issue] at [location]

### Refactoring Plan
1. [Step 1] - [Rationale]
2. [Step 2] - [Rationale]

### Changes Made
- [File]: [Description of change]

### Verification
- [ ] Tests pass
- [ ] Behavior unchanged
- [ ] Code follows standards

### How the Rules Worked
- [Quoted line of the standard] at [file:line]: [what following it did], or "nothing"
```

## Allowed Prompts
- Read and edit files
- Run tests
- Search codebase for patterns
- Start fresh agents for the list, the work and the checks

## Example Usage

```
/refactor
/refactor src/services/OrderService.kt
/refactor --extract-method processPayment
/refactor --smell duplicate-code
```
