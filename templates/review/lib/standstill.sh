#!/usr/bin/env bash
#
# standstill.sh — a hook that a skill carries with it in its front matter, so a project sets up
# nothing. It reads the end of the session's record and tells the agent what it does not see in
# its own work:
#
#   Stop               it repeats: it asks the same the third time with no word of the user
#                      between. It is told once, and goes on working
#   UserPromptSubmit   it stood still: nothing ran for STILL_HOURS or more before this message,
#                      no call, no agent, no review
#
# These were most of the cases where the owner had to step in; the scripts of the loop see
# neither, since they look only when they are called. Whether the user had stopped the work is the
# agent's to judge.
#
# Reads the hook's input as JSON on stdin. Always exits 0: what it says goes to the agent, and a
# fault of its own stops nobody.

STILL_HOURS=2
command -v jq >/dev/null 2>&1 || exit 0
call="$(cat)"
record="$(jq -r '.transcript_path // ""' <<<"$call" 2>/dev/null)"
[ -f "$record" ] || exit 0
now="${STANDSTILL_NOW:-$(date +%s)}"
# What ran while the session was silent: its agents, its commands in the background, the review.
session="$(basename "$record" .jsonl)"
ran="$(find "${record%.jsonl}/subagents" "/private/tmp/claude-$(id -u)"/*/"$session"/tasks \
  "/tmp/claude-$(id -u)"/*/"$session"/tasks .review/runs \
  -newermt "$STILL_HOURS hours ago" -print 2>/dev/null | head -n 1)"

tail -c 4000000 "$record" | jq -cRn --argjson call "$call" --argjson now "$now" \
  --arg ran "$ran" --argjson still "$STILL_HOURS" '
  def words: ascii_downcase | [scan("[^\\s.,:;!?*`#|()«»\"—–-]+")] | unique;
  def same($a; $b): ($a | words) as $x | ($b | words) as $y
    | ($x + $y | unique | length) as $all
    | if $all == 0 then $a == $b else ($x - ($x - $y) | length) / $all >= 0.7 end;
  def question: [scan("[^.!?:\\n]+\\?")] | last // "" | select(words | length >= 3);
  def said: .message.content | if type == "string" then . else
    [.[]? | select(.type == "text").text] | join("\n") end;
  # What the user wrote, and not what the program puts in their place.
  def of_user: .type == "user" and .isMeta != true and (.origin.kind // "human") == "human"
    and (said | length > 0
      and (test("^\\s*(<|\\[|This session is being|Stop hook|API Error)") | not));
  "This question is asked for the third time" as $told
  | reduce (inputs | fromjson? | select(.timestamp != null and .isSidechain != true)
      | select(.type == "user" or .type == "assistant")) as $line
    ({last: null, open: "", ends: [], told: false};
      ($line | said) as $text
      | if $line | of_user then . else .last = $line.timestamp end
      | if $line | of_user then .ends = [] | .open = "" | .told = false
        elif $line.type == "assistant" then if $text == "" then . else .open = $text end
        elif $text != "" then
          .told = (.told or ($text | contains($told)))
          | if .open == "" then . else .ends += [.open] | .open = "" end
        else . end)
  | if $call.hook_event_name == "Stop" then
      (($call.last_assistant_message // .open) | question) as $asked
      | select((.told | not)
          and ([.ends[] | question | select(same(.; $asked))] | length) >= 2)
      | {decision: "block", reason: ($told + ", and the user has not answered. Do now all that"
          + " does not need the answer, and the thing itself where it has one reasonable answer;"
          + " start an agent that runs /reflect on why the work stands, and say no more of it"
          + " until something changes.")}
    else
      (if .last == null or $ran != "" then 0
       else ($now - (.last | sub("\\.[0-9]+"; "") | fromdate)) / 3600 end) as $hours
      | select($hours >= $still)
      | "Nothing ran for \($hours * 10 | floor / 10) hours before this message. Unless the user"
        + " had stopped the work or there was none left, the standards let it stand still: go on"
        + " with it, and start an agent that runs /reflect on why it stood."
    end' 2>/dev/null | jq -r 'if type == "string" then . else tojson end' 2>/dev/null
exit 0
