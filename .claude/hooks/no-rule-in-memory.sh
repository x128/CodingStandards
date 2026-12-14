#!/usr/bin/env bash
#
# no-rule-in-memory.sh — a PreToolUse hook of this repository (.claude/settings.json), for the
# sessions that work on the standards themselves.
#
# Claude Code keeps a memory folder outside the repository, ~/.claude/projects/<project>/memory,
# and tells its session to write the user's corrections there. Such a note is local: no other
# session, machine or agent reads it, and the session that wrote it is not held to it. A rule of
# work on the standards therefore never goes there — a script holds it, or AGENTS.md by its
# rules. A note that only says where something is (type: reference) or who the user is (type:
# user) may be written, and so may the index, MEMORY.md.
#
# A note written by a shell command passes this hook: it reads the calls of Write, Edit and
# MultiEdit alone.
#
# Reads the tool call as JSON on stdin. Exit 2 refuses the call, with the reason on stderr;
# anything else lets it through.

command -v jq >/dev/null 2>&1 || exit 0
call="$(cat)"
path="$(printf '%s' "$call" | jq -r '.tool_input.file_path // ""' 2>/dev/null)"
case "$path" in
  */.claude/projects/*/memory/MEMORY.md) exit 0 ;;
  */.claude/projects/*/memory/*) ;;
  *) exit 0 ;;
esac

# What the note is, by what the file will hold once the call is made: what Write writes, or
# the file with each replacement of Edit or MultiEdit made. Its kind is the `type:` of its
# front matter, the lines between the first two `---`.
[ -f "$path" ] && now="$path" || now=/dev/null
note="$(printf '%s' "$call" | jq -r --rawfile now "$now" '
  .tool_input as $input
  | if $input | has("content") then $input.content // ""
    else reduce ($input.edits // [$input])[] as $edit ($now;
      if ($edit.old_string // "") == "" then . + ($edit.new_string // "")
      else split($edit.old_string) | join($edit.new_string // "") end)
    end' 2>/dev/null)"
kind="$(printf '%s\n' "$note" | awk '
  NR == 1 && $0 != "---" { exit }
  NR > 1 && $0 == "---" { exit }
  NR > 1 && /^[ \t]*type:[ \t]*[a-z]+[ \t]*$/ {
    sub(/^[ \t]*type:[ \t]*/, ""); sub(/[ \t]*$/, ""); print; exit
  }')"
case "$kind" in
  reference | user) exit 0 ;;
esac

{
  echo "Not written: $path"
  echo "A rule of work on the standards, or the state of that work, is not kept in the memory"
  echo "folder of Claude Code: the note is local, and nothing holds a session to it."
  echo "  - what a script can keep goes into a script of the standards;"
  echo "  - what only a text can say goes into AGENTS.md, by its rules for a change;"
  echo "  - the state of the work goes where the user said to keep it."
  echo "A note that only says where something is may be written with \`type: reference\`."
} >&2
exit 2
