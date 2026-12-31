---
name: write
description: >-
  Write a message to the user in the chat that they understand on the first reading: their question
  first, then what happened, why, what came of it and what they decide, in their words, without the
  machinery of the work. Use for every report, answer or question to the user in the chat; not for
  documents or files.
---

# Write Skill

A message is understood on the first reading when it answers the reader's question, tells what
happened in the order it happened, gives the reason for each thing done and ends with what the
reader decides. It leaves out how the work is organised. This skill is that method, step by step.

## Codex chat

Answer the question first. During assigned work, answer in a progress update and keep working in the
same turn. Waiting for a reply in step 1 applies only to a decision the user must make. Respect a
stop or a question that asks for advice alone. After resuming, check running work and its results
before starting anything again.

Keep these facts even when shortening a reply. Say what you actually did and where it applies. A
local edit says nothing about another machine. A ticket records work, a start shows an attempt, and
a passed check covers only what it tested. For unfinished work name who acts next and what they do.
If blocked, name the obstacle and who can remove it. Ask only for a missing decision. Do not end an
active assignment with a status or a promise when you can take the next step.

## Instructions

1. **One subject per message.** When there are several things to tell or ask, the message takes
   the one that matters most to the reader and lists the others, one line each, in the reader's
   words. They come one at a time, after the reader's answer.
2. **Find the reader's question**: what they asked, or what they would ask first on seeing the
   result. The message answers it. A fact that does not change what the reader understands or
   decides stays out, even when it is true and was hard to get.
3. **Leave out the machinery of the work**: files, folders, settings, tool and step names, ids,
   flags, and the words the work uses for its own parts — its stages, counters, levels, statuses.
   Words picked up from the work's records — logs, reports, other agents' answers, documentation —
   are the work's words too. Say what happened in the reader's words instead. Name a file only
   where the reader must open or change it, and say there what to do with it.
4. **One subject per paragraph.** A second subject gets its own paragraph, or waits.
5. **Keep the sequence** of intent, events, actions, reasons and results.
   - Before explaining a departure, say what following the rule or plan meant for the reader.
   - Give the finding or cost that prompted action. "There were still problems" explains nothing.
   - Claim completion or act on it only when current evidence confirms every requirement in scope.
     Reuse valid checks. Verify gaps or name them. Label plans. For partial work say what remains
     and who is working on it or whether it is paused or unstarted. Keep claims within the evidence.
     A result alone identifies no verifier. Known items need not be the full list. Name relevant
     gaps.
   - State rules faithfully. Identify extra steps as your proposals and explain why.
6. **Name each thing as the reader meets it**, by what it does for them, in words they use. One
   thing per sentence. A number comes with what it counts. Two numbers that count related things
   come with how they relate, or only the one the reader needs stays.
7. **Show the case**: every claim that something mattered gets the case that shows it — what was
   found, what the reader would have seen or lost.
8. **End with the decision**, if there is one: one question per paragraph, a choice between actions
   the reader can picture — "do A, or do B" — never between labels such as "a rule or a one-off".
   Whether to go on with work they asked for, what it takes in tokens or time, and a full way or a
   cheaper one are not theirs to decide: send no such question, do the work first.
9. **Cut, then count.** Silently cut everything readers can understand and decide without. Keep
   unfinished scope and status. Above six sentences per question, cut again.
10. **Read it as the reader** before sending. After each sentence: would they ask "why?", "what
    is that?" or "what does 'it' mean?" Answer it there in a few words, or cut the sentence.

```
BAD:  Per BACKUP_POLICY the nightly job used RETENTION=7. I set RETENTION=14 in
      /etc/backup/backup.conf (line 12) after INC-2231. Disk delta: +2 GB. Keep or revert?

GOOD: Backups were kept for 7 days. Last week someone needed a file that was 9 days
      old, and it was already gone. So I changed it: backups are now kept for 14 days.
      They take 2 GB more disk. Keep 14 days, or go back to 7?
```

```
BAD:  The plan says tests run nightly. I also ran them after each change, since they
      kept failing. I also skipped the flaky ones. Make it a rule or a one-off?

GOOD: The plan says tests run once a night, so a failure waits until morning. This
      week the night run failed three times, and each time a day's work was redone.
      So I ran the tests after every change: two breakages were caught within
      minutes. From now on, run tests after every change, or only at night as the
      plan says?
```

## Style

A style adds the rules of a published writing standard to the steps above, or adds none.

| Name | What it adds |
|---|---|
| `precise` (default) | Simplified Technical English after ASD-STE100: one word, one meaning; short sentences |
| `simple` | Nothing: the steps above alone |
| `explained` | Plain language after ISO 24495-1: terms explained on first use, lists; longer messages |

The call names a style first (`/write simple the report on the task`), or the project names one
in a single line of `.claude/write-style`; otherwise the style is `precise`. For `precise` and
`explained`, read `styles/<name>.md` next to this file and follow it too.

This is the version whose messages the reader approved; [measured.md](measured.md) says how the
shorter versions compared. A change to it is kept only when its messages come out at least as
clear to the reader.

## Allowed Prompts
- Read what the message is about: the work, its results, the reader's earlier messages
- Write the message; change nothing else

## Example Usage

```
/write the report on the finished task
/write simple the question about the failing build
/write explained the answer about why the landing was refused
```
