#!/usr/bin/env bash
#
# common.sh — helpers shared by autotests.sh, review.sh, land.sh, publish.sh, pr-post.sh and
# e2e-gate.sh.
#
# Runs from the submodule; not overridable. Sourced, never executed.

# Keep the original invoking shell across review, autotests and the device gate.
export REVIEW_DEVICE_CALLER="${REVIEW_DEVICE_CALLER:-$PPID}"

# The files the loop itself keeps as it goes: the tracker at the root
# and the test cases of /qa. They are in no task's scope and are written after the
# review, so neither the reviewer, nor the scope check, nor the fingerprint looks at
# them. They land with the task: otherwise a line in the tracker would refuse the next
# task, and they would reach main only by hand.
LOOP_FILES=(TASK_TRACKER.md qa/test-cases.md)

# The owner's files change only with the product owner's answer: the plan, apart from
# the `[x]` of a finished task; AGENTS.md, which holds the answers on how the code is
# made; and REQUIREMENTS.md, the one file of requirements of a project made before the
# standards kept them in levels, which the standards no longer describe. They are not
# task work: a landing commits them only with WITH_RECORDS=yes (land.sh), and otherwise,
# like the policy under .review/, the user reads and commits them.
OWNER_FILES=(REQUIREMENTS.md PLAN.md AGENTS.md)

NOT_TASK_WORK=(':(exclude).review')

# The end-to-end harness: `.review/e2e.sh` and any `.review/e2e-*` it calls. It lives
# under `.review/` but is reviewed and lands like task work: a change to it is in the
# reviewed diff and the fingerprint, and lands in the task's commit — so a harness
# changed to pass without a test running does not go unseen.
HARNESS=(.review/e2e.sh ':(glob).review/e2e-*' ':(glob).review/e2e-*/**')
for loop_file in "${LOOP_FILES[@]}" "${OWNER_FILES[@]}"; do
  NOT_TASK_WORK+=(":(exclude)$loop_file")
done
unset loop_file

# The loop's records: the owner's files, the review policy and the decision logs. They land
# with a task only with WITH_RECORDS=yes (land.sh).
RECORDS=("${OWNER_FILES[@]}" .review/review-policy.md .review/REVIEW_POLICY.md
  ':(glob).review/decisions/*.jsonl')

is_record() {
  case "$1" in
    .review/decisions/*.jsonl | .review/review-policy.md | .review/REVIEW_POLICY.md) return 0 ;;
  esac
  is_owner_file "$1"
}

is_harness() {
  case "$1" in .review/e2e.sh | .review/e2e-*) return 0 ;; *) return 1 ;; esac
}

# What an earlier revision of the loop kept under `.review/` and no script reads now: the
# removal of one lands with any task (land.sh), and update.sh names one that is still there.
RETIRED=(.review/agents.conf)

is_loop_file() {
  local file
  for file in "${LOOP_FILES[@]}"; do
    [ "$1" != "$file" ] || return 0
  done
  return 1
}

is_owner_file() {
  local file
  for file in "${OWNER_FILES[@]}"; do
    [ "$1" != "$file" ] || return 0
  done
  return 1
}

# The paths on stdin that are the task's own work.
only_task_work() {
  local path
  while IFS= read -r path; do
    case "$path" in .review/*) continue ;; esac
    is_loop_file "$path" || is_owner_file "$path" || printf '%s\n' "$path"
  done
}

# The standards as a repository inside the project: standards_here prints their folder,
# from the project's root; fails where they are elsewhere.
standards_here() {
  local standards root
  standards="$(git -C "$LIB_DIR" rev-parse --show-toplevel 2>/dev/null)" || return 1
  root="$(git rev-parse --show-toplevel 2>/dev/null)" || return 1
  case "$standards" in "$root"/*) printf '%s\n' "${standards#"$root"/}" ;; *) return 1 ;; esac
}

# Claude and Codex share the role files but discover skills in different folders.
skill_folder() {
  local client="${EVAL_PROVIDER:-${CODEX_THREAD_ID:+codex}}"
  if [ "$client" = codex ] || { [ -z "$client" ] && [ -d .agents/skills ] &&
      [ ! -d .claude/skills ]; }; then
    echo .agents/skills
  else
    echo .claude/skills
  fi
}

# Link only missing skills. Never write through a directory link or replace local content.
link_skills() {
  local here="$1" folder source name
  folder="$(skill_folder)"
  if [ ! -f "$here/.agents/skills/next/SKILL.md" ]; then
    echo "   $here has no next skill; its workflow cannot be linked"
    return 0
  fi
  if [ -L "${folder%/*}" ]; then
    echo "   check $folder manually: its parent is a symlink"
    return 0
  fi
  if [ -L "$folder" ]; then
    if [ ! "$folder" -ef "$here/.agents/skills" ]; then
      echo "   check $folder (local link kept); expected ../$here/.agents/skills"
    fi
    return 0
  fi
  mkdir -p "$folder" || return 1
  for source in "$here"/.agents/skills/*/SKILL.md; do
    [ -f "$source" ] || continue
    name="${source%/*}"; name="${name##*/}"
    [ ! -e "$folder/$name" ] && [ ! -L "$folder/$name" ] || {
      [ -f "$folder/$name/SKILL.md" ] || echo "   $folder/$name needs repair; local entry kept"
      continue
    }
    ln -s "../../$here/.agents/skills/$name" "$folder/$name" || return 1
    echo "   linked $folder/$name"
  done
}

# The version of the standards the scripts run from, as `1.4.2 (d937c97)`: the number in
# the file VERSION at their root — major.minor.patch, raised with every merged change
# (AGENTS.md) — and the revision. Nothing where the scripts are not in a repository of
# the standards; the revision alone where it has no VERSION yet.
standards_version() {
  local standards version
  [ "$(git -C "$LIB_DIR" rev-parse --show-prefix 2>/dev/null)" = templates/review/lib/ ] \
    || return 0
  standards="$(git -C "$LIB_DIR" rev-parse --show-toplevel 2>/dev/null)" || return 0
  version="$(head -n 1 "$standards/VERSION" 2>/dev/null | tr -d '[:space:]')"
  printf '%s(%s)' "${version:+$version }" \
    "$(git -C "$standards" rev-parse --short=7 HEAD 2>/dev/null)"
}

# The files a project copies out of the standards and keeps as its own, by the templates
# of <commit>: copied_out <standards> <commit> prints "<template><TAB><the project's file>".
copied_out() {
  local template
  git -C "$1" ls-tree -r --name-only "$2" -- templates/review/project templates/agents \
    | while IFS= read -r template; do
        case "$template" in
          templates/agents/agents.conf) printf '%s\t.claude/agents.conf\n' "$template" ;;
          templates/agents/*) printf '%s\t.claude/agents/%s\n' "$template" "${template##*/}" ;;
          *) printf '%s\t.review/%s\n' "$template" "${template#templates/review/project/}" ;;
        esac
      done
}

# What the project's copy of a template becomes when the standards move from <old> to <new>:
# carried_over <standards> <old> <new> <template> <mine> prints it. The template's changes
# come in, and where the project and the template changed the same lines, or lines next to
# each other, the project's stay and the template's there are left out: CARRY_KEPT is then
# true. A file of settings, *.conf, is carried by its settings instead (conf_carried_over),
# so that no setting of the template is left out; CARRY_DROPPED then names the settings the
# project had set and the template no longer has. <mine> is the project's file, or empty
# where it has none: a template new in <new> is copied, and one the project had and dropped
# stays dropped (exit 2, nothing printed). Exit 1: the template is not in <new>, or the merge
# did not run.
#
# conf_carried_over <old> <mine> <new>: the new template, with each setting the project
# gave a value of its own — a line KEY=... that differs from the old template's — kept as
# the project has it, a setting the project took out left out, and the settings only the
# project has added at the end. Comments are the template's. A line is read as read_conf
# reads it, blanks before the key and a CR at its end apart. A setting the template dropped
# is dropped; where the project had given it a value of its own, its name goes to stderr.
conf_carried_over() {
  awk -v old="$1" -v mine="$2" '
    function plain(line) { sub(/\r$/, "", line); sub(/^[ \t]+/, "", line); return line }
    function key(line) {
      line = plain(line)
      return match(line, /^[A-Za-z_][A-Za-z0-9_]*=/) ? substr(line, 1, RLENGTH - 1) : ""
    }
    FILENAME == old { name = key($0); if (name != "") was[name] = plain($0); next }
    FILENAME == mine {
      name = key($0)
      if (name != "") { if (!(name in own)) order[++count] = name; own[name] = $0 }
      next
    }
    {
      name = key($0)
      if (name != "") {
        seen[name] = 1
        if ((name in was) && !(name in own)) next
        if ((name in own) && plain(own[name]) != ((name in was) ? was[name] : "")) {
          print own[name]
          next
        }
      }
      print
    }
    END {
      for (at = 1; at <= count; at++) {
        name = order[at]
        if (name in seen) continue
        if (!(name in was)) print own[name]
        else if (plain(own[name]) != was[name]) print name >"/dev/stderr"
      }
    }' "$1" "$2" "$3"
}
# template_before <standards> <old> <template>: the name the template has at <old> — its
# own, or the one of before for the two that were renamed: the policy was REVIEW_POLICY.md,
# the roles' settings were among the templates of `.review/`. Fails where <old> has no
# such template.
template_before() {
  local standards="$1" old="$2" template="$3" before
  case "$template" in
    */review-policy.md) before="${template%review-policy.md}REVIEW_POLICY.md" ;;
    templates/agents/agents.conf) before=templates/review/project/agents.conf ;;
    *) before="$template" ;;
  esac
  for before in "$template" "$before"; do
    git -C "$standards" cat-file -e "$old:$before" 2>/dev/null || continue
    printf '%s\n' "$before"
    return 0
  done
  return 1
}

CARRY_KEPT=false
CARRY_DROPPED=""
carried_over() {
  local standards="$1" old="$2" new="$3" template="$4" mine="$5" scratch before status=0
  CARRY_KEPT=false
  CARRY_DROPPED=""
  scratch="$(mktemp -d)" || return 1
  git -C "$standards" show "$new:$template" >"$scratch/new" 2>/dev/null \
    || { rm -rf "$scratch"; return 1; }
  before="$(template_before "$standards" "$old" "$template")" || before=""
  if [ -z "$mine" ]; then
    if [ -n "$before" ]; then status=2; else cat "$scratch/new"; fi
  else
    [ -n "$before" ] && git -C "$standards" show "$old:$before" >"$scratch/old" 2>/dev/null \
      || : >"$scratch/old"
    cp "$mine" "$scratch/mine" || { rm -rf "$scratch"; return 1; }
    case "$template" in
      *.conf)
        conf_carried_over "$scratch/old" "$scratch/mine" "$scratch/new" >"$scratch/out" \
          2>"$scratch/dropped"
        status=$?
        CARRY_DROPPED="$(tr '\n' ' ' <"$scratch/dropped")" ;;
      *)
        git merge-file -p -q "$scratch/mine" "$scratch/old" "$scratch/new" >"$scratch/out" \
          2>/dev/null
        status=$? ;;
    esac
    if [ "$status" -gt 0 ] && [ "$status" -lt 128 ]; then
      CARRY_KEPT=true
      git merge-file -p -q --ours "$scratch/mine" "$scratch/old" "$scratch/new" \
        >"$scratch/out" 2>/dev/null
      status=$?
    fi
    if [ "$status" -eq 0 ]; then cat "$scratch/out"; else status=1; fi
  fi
  rm -rf "$scratch"
  return "$status"
}

# The loop's settings under .review/ that an update of the standards carried (update.sh),
# one a line: carried_settings [<commit>], in the working tree against HEAD, or in a commit
# against the one before it. A setting is the user's to commit, and it lands with a task
# in one case: the task moves the standards forward along their origin, and the file is
# exactly what that move makes of the committed one — no line more, and a plain file, no
# link. The harness and the records land by their own rules. The origin is read as the
# standards' repository has it: this keeps a setting from changing by oversight, and is
# no lock against an agent that may write to git.
carried_settings() {
  local commit="${1:-}" before=HEAD here old new template file mine scratch
  here="$(standards_here)" || return 0
  [ -z "$commit" ] || before="$commit^"
  old="$(git rev-parse -q --verify "$before:$here" 2>/dev/null)" || return 0
  if [ -n "$commit" ]; then
    new="$(git rev-parse -q --verify "$commit:$here" 2>/dev/null)" || return 0
  else
    new="$(git -C "$here" rev-parse -q --verify HEAD 2>/dev/null)" || return 0
  fi
  [ "$old" != "$new" ] && git -C "$here" merge-base --is-ancestor "$old" "$new" 2>/dev/null \
    && git -C "$here" merge-base --is-ancestor "$new" origin/HEAD 2>/dev/null || return 0
  scratch="$(mktemp -d)" || return 0
  while IFS=$'\t' read -r template file; do
    case "$file" in .review/*) ;; *) continue ;; esac
    ! is_harness "$file" && ! is_record "$file" || continue
    if [ -n "$commit" ]; then
      case "$(git ls-tree "$commit" -- "$file")" in 100*) ;; *) continue ;; esac
      git show "$commit:$file" >"$scratch/now" 2>/dev/null || continue
    else
      [ -f "$file" ] && [ ! -L "$file" ] && cat "$file" >"$scratch/now" || continue
    fi
    mine=""
    ! git show "$before:$file" >"$scratch/mine" 2>/dev/null || mine="$scratch/mine"
    carried_over "$here" "$old" "$new" "$template" "$mine" >"$scratch/carried" 2>/dev/null \
      || continue
    cmp -s "$scratch/carried" "$scratch/now" || continue
    [ -n "$mine" ] && cmp -s "$scratch/now" "$mine" || printf '%s\n' "$file"
  done < <(copied_out "$here" "$new")
  rm -rf "$scratch"
}

# Fingerprint of everything the reviewer saw: the content of the task's work — the tree outside
# `.review/`, the loop's own files and the owner's, and the end-to-end harness. autotests.sh and
# review.sh record it; review.sh, land.sh and publish.sh recompute it and refuse when it differs — a
# review of a tree that has since changed is not a review of what is about to be committed or
# merged. It is the content alone, never a commit or a branch: committing reviewed work, or the
# tracker, the plan or the records, leaves it as it was, and so does the task branch land.sh creates
# from HEAD; changing a line of the work changes it.
#
# The tree goes through a throwaway copy of the index, so every change reads the
# same, tracked or new, staged or not: a landing whose commit failed leaves its new
# files staged, and that must not read as a tree that changed.
#
# With --whole, the loop's and the owner's files count too: the whole tree outside
# `.review/`. e2e-gate.sh checks with it that the end-to-end tests left the tree as
# they found it, qa/test-cases.md included, whose marks name the tests a run must pass.
# --with-tree returns both answers from the same private index. Each invocation
# still takes a fresh snapshot so a later check sees edits made during the run.
tree_fingerprint() (
  local scratch harness tree outside=("${NOT_TASK_WORK[@]}")
  [ "${1:-}" != --whole ] || outside=(':(exclude).review')
  scratch="$(mktemp -d)" || return 1
  trap 'rm -rf "$scratch"' EXIT
  # Preserve mtimes so an edit made during the last git add is still noticed.
  cp -p "$(git rev-parse --git-path index)" "$scratch/index" 2>/dev/null || :
  export GIT_INDEX_FILE="$scratch/index"
  git add -A -- . "${outside[@]}" || return 1
  if [ "${1:-}" != --whole ]; then
    # Stage separately: a missing pathspec would cancel the others.
    for harness in "${HARNESS[@]}"; do
      git add -A -- "$harness" 2>/dev/null || :
    done
  fi
  case "${1:-}" in
    --tree) git write-tree; return ;;
    --with-tree)
      tree=$(git write-tree) || return 1
      printf '%s ' "$tree" ;;
  esac
  {
    git ls-files -s -- . "${outside[@]}" || return 1
    if [ "${1:-}" != --whole ]; then
      git ls-files -s -- "${HARNESS[@]}"
    fi
  } | sha256_stdin
)

work_tree_id() { tree_fingerprint --tree; }

# task_files_between <from> <to>: the task's files that differ between two commits or
# trees, NUL after each. lines_between <from> <to> <file>...: how many lines of those
# files were added or removed between the two. A renamed file is one removed and one
# added, so that both its names are among the files.
task_files_between() {
  changed_names_z "$1" "$2" -- . "${NOT_TASK_WORK[@]}"
  changed_names_z "$1" "$2" -- "${HARNESS[@]}"
}
lines_between() {
  local from="$1" to="$2"
  shift 2
  git --literal-pathspecs diff --no-renames --numstat "$from" "$to" -- "$@" \
    | awk '{ lines += $1 + $2 } END { print lines + 0 }'
}

# The fingerprint tree_fingerprint gives a working tree that is exactly <commit>, with
# nothing uncommitted: commit_fingerprint <commit>. e2e-gate.sh before compares it with
# the work /qa checked.
commit_fingerprint() {
  local scratch
  scratch="$(mktemp -d)" || return 1
  GIT_INDEX_FILE="$scratch/index" git read-tree "$1" 2>/dev/null || { rm -rf "$scratch"; return 1; }
  {
    GIT_INDEX_FILE="$scratch/index" git ls-files -s -- . "${NOT_TASK_WORK[@]}"
    GIT_INDEX_FILE="$scratch/index" git ls-files -s -- "${HARNESS[@]}"
  } | sha256_stdin
  rm -rf "$scratch"
}

# The names of the files a `git diff` with these arguments finds changed, and of the new ones under
# these pathspecs, one per line. Every script takes its names here, so that one file has one name
# in all of them: as it is, never quoted, and a file that was renamed under both its names.
# changed_names_z ends each with NUL. changed_lines has before each name the
# lines added and removed. names_of_commit <commit>: the files one commit changed.
changed_names_z() { git diff --name-only --no-renames -z "$@"; }
changed_names() { changed_names_z "$@" | tr '\0' '\n'; }
changed_lines() { git diff --numstat --no-renames -z "$@" | tr '\0' '\n'; }
names_of_commit() {
  git diff-tree --root --no-commit-id --name-only --no-renames -r -z "$1" | tr '\0' '\n'
}
new_names() { git ls-files --others --exclude-standard -z -- "$@" | tr '\0' '\n'; }

# The paths under the pathspecs that differ from HEAD, tracked or new, one per line. Only read:
# the index is never written.
uncommitted() { { changed_names HEAD -- "$@"; new_names "$@"; } | sort -u; }

# The task's work that is not committed: at the pull request levels the loop tests and reviews, and
# publish.sh merges, only what is committed and pushed.
uncommitted_task_work() {
  { uncommitted . "${NOT_TASK_WORK[@]}"; uncommitted "${HARNESS[@]}"; } | sort -u
}

sha256_stdin() {
  if command -v shasum >/dev/null 2>&1; then
    shasum -a 256 | cut -d' ' -f1
  else
    sha256sum | cut -d' ' -f1
  fi
}

# Reads one key from a project's land.conf as DATA. The config is never sourced:
# sourcing it would let a project redefine `git`, `jq`, or any guard in the
# scripts that read it, which contradicts the whole point of landing authority
# living in a file the project cannot edit.
read_conf() {
  local config_file="$1" key="$2" fallback="$3" value
  [ -f "$config_file" ] || { printf '%s' "$fallback"; return; }
  value="$(grep -E "^[[:space:]]*${key}=" "$config_file" 2>/dev/null \
           | tail -1 | cut -d= -f2- \
           | sed -e 's/[[:space:]]*#.*$//' -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' \
           | sed -e 's/^"//' -e "s/^'//" -e 's/"$//' -e "s/'$//")"
  printf '%s' "${value:-$fallback}"
}

role_setting() {
  local role="$1" value model effort
  value="$(read_conf "$AGENTS_CONF" "$role" "${2:-opus}" | tr '\t' ' ' | tr -s ' ')"
  model="${value%% *}"
  effort=""
  [ "$model" = "$value" ] || effort="${value#* }"
  case "$role" in
    CODEX_*) ;;
    *) case "$model" in
      opus|sonnet|claude-opus-5-5|claude-sonnet-5-5)
        model="${model#claude-}"
        model="$(jq -er --arg family "${model%%-*}" '.[$family] | strings' \
          "$LIB_DIR/claude-models.json")" || return 1 ;;
    esac ;;
  esac
  case "$model" in
    ''|*[!A-Za-z0-9._-]*) \
      echo "$role in $AGENTS_CONF names no model: '$value'" >&2; return 1 ;;
  esac
  [ "$model" != inherit ] || { echo "$role in $AGENTS_CONF is inherit, but review.sh "\
"starts it in a process of its own, with no session to inherit from: name a model" >&2; return 1; }
  case "$effort" in
    ''|low|medium|high|xhigh|max) ;;
    *) echo "$role in $AGENTS_CONF has effort '$effort' "\
"— use low, medium, high, xhigh or max" >&2; return 1 ;;
  esac
  printf '%s' "$model${effort:+ $effort}"
}

# Detect an active or configured Claude project even after a local settings rollback.
uses_claude_delivery() {
  [ -n "${CLAUDE_PROJECT_DIR:-}${CLAUDECODE:-}" ] || [ -d .claude/skills ] ||
    [ -f .claude/settings.json ] || git cat-file -e HEAD:.claude/settings.json 2>/dev/null
}

# The level of LANDING in a project's land.conf; with no such line, off. Prints it,
# or why there is none and fails: both scripts refuse then. A typo must never read
# as off, and still less as on, and read_conf skips a line it cannot match — so a
# line that means LANDING is looked for here in every spelling.
landing_level() {
  local config_file="$1" line value
  line="$(grep -iE '^[[:space:]]*(export[[:space:]]+)?LANDING[[:space:]]*=' \
"$config_file" 2>/dev/null | tail -1)"
  if [ -z "$line" ]; then
    printf 'off'
    return 0
  fi
  if ! printf '%s' "$line" | grep -qE '^[[:space:]]*LANDING='; then
    printf 'the line "%s" in %s is not LANDING=<level>, with one of off, on, push, pr, merge' \
      "$line" "$config_file"
    return 1
  fi
  value="$(read_conf "$config_file" LANDING "")"
  case "$value" in
    off|on|push|pr|merge) printf '%s' "$value" ;;
    *) printf 'LANDING=%s in %s is not one of off, on, push, pr, merge' "$value" "$config_file"
       return 1 ;;
  esac
}

landing_publishes() {
  case "$1" in push|pr|merge) return 0 ;; *) return 1 ;; esac
}

landing_opens_pull_request() {
  case "$1" in pr|merge) return 0 ;; *) return 1 ;; esac
}

# A task id that can name task/<id>. Both scripts use it before they trust the id:
# it also goes into a trailer and a comparison, where a line break would be two ids.
task_id_names_branch() {
  [[ "$1" =~ ^[A-Za-z0-9._-]+$ ]] && git check-ref-format "refs/heads/task/$1"
}

# The branch HEAD is on, by its plain name, and nothing on a detached HEAD. Not
# `git rev-parse --abbrev-ref HEAD`: with a tag of the same name that prints
# heads/main, which is in no list of protected branches.
current_branch() {
  git branch --show-current
}

# Projects may add protected branches; they cannot remove the built-in ones.
protected_branches() {
  printf 'main master %s' "$(read_conf "$1" PROTECTED_BRANCHES "")"
}

lowercase() {
  printf '%s' "$1" | tr '[:upper:]' '[:lower:]'
}

# Case is ignored: where the filesystem ignores it, `git checkout Main` puts HEAD on
# a branch named Main whose commits land on main.
branch_in_list() {
  local branch listed
  branch="$(lowercase "$1")"
  for listed in $(lowercase "$2"); do
    [ "$branch" != "$listed" ] || return 0
  done
  return 1
}

# The remote to publish to. Never assumes `origin`: a project's remote can have
# any name. Prints it, or prints why there is none and fails.
resolve_remote() {
  local config_file="$1" configured remotes
  configured="$(read_conf "$config_file" REMOTE "")"
  remotes="$(git remote)"
  if [ -n "$configured" ]; then
    if printf '%s\n' "$remotes" | grep -xF -- "$configured" >/dev/null; then
      printf '%s' "$configured"
      return 0
    fi
    printf 'REMOTE=%s in %s is not a remote of this repository' "$configured" "$config_file"
    return 1
  fi
  if printf '%s\n' "$remotes" | grep -xF origin >/dev/null; then
    printf 'origin'
    return 0
  fi
  case "$(printf '%s' "$remotes" | grep -c '')" in
    0) printf 'this repository has no remote' ;;
    1) printf '%s' "$remotes"; return 0 ;;
    *) printf 'there are several remotes and none is named origin — set REMOTE in %s' \
         "$config_file" ;;
  esac
  return 1
}

# ---------------------------------------------------------------------------
# A host that gives no answer. git exits 128 both when the remote refuses and when its
# host cannot be reached, and gh exits 1 for both; their words decide nothing. So after
# a call of either failed, one curl to the host tells the two apart by its exit code.
# ---------------------------------------------------------------------------

# The URL to ask for a remote, as its URL is written (`git remote get-url` gives it after
# insteadOf): for http(s)://[user@]host[:port]/... the scheme, the host and the port; for
# an ssh URL or [user@]host:path, https://<host>/; for a path, nothing.
remote_host_url() {
  local url host
  url="$(git config --get "remote.$1.url" 2>/dev/null)" || return 0
  case "$url" in
    http://* | https://*)
      host="${url#*://}"; host="${host%%/*}"; host="${host##*@}"
      printf '%s://%s/' "${url%%://*}" "$host" ;;
    ssh://* | git+ssh://* | ssh+git://*)
      host="${url#*://}"; host="${host%%/*}"; host="${host##*@}"; host="${host%%:*}"
      printf 'https://%s/' "$host" ;;
    *://* | /* | ./* | ../*) ;;
    *:*)
      host="${url%%:*}"
      case "$host" in
        */*) ;;
        *) printf 'https://%s/' "${host##*@}" ;;
      esac ;;
  esac
}

# The URL to ask for the GitHub of a repository as remote_repository names it: the API of
# github.com, or the host in front of the name.
github_api_url() {
  case "$1" in
    */*/*) printf 'https://%s/' "${1%%/*}" ;;
    *) printf 'https://api.github.com/' ;;
  esac
}

# Whether a host answers: 0 for an answer of any status, 75 when it gives none (no
# proxy, no name, no connection, a timeout, an empty reply, a connection that broke), 1
# when that cannot be told: an empty URL, no curl, no TLS where the connection was taken
# (an ssh server on port 443), any other failure.
host_answers() {
  local url="$1" status
  [ -n "$url" ] || return 1
  command -v curl >/dev/null 2>&1 || return 1
  curl -s -o /dev/null --connect-timeout 10 --max-time 15 "$url" >/dev/null 2>&1
  status=$?
  case "$status" in
    0) return 0 ;;
    5 | 6 | 7 | 28 | 52 | 56) return 75 ;;
    *) return 1 ;;
  esac
}

# Whether the host of a remote, or the GitHub of a repository, gives no answer at all.
# Asked only after a call of git or gh failed: a host that answers, or of which nothing
# can be told, leaves the refusal as it is.
connection_lost() {
  host_answers "$(remote_host_url "$1")"
  [ $? -eq 75 ]
}
github_lost() {
  host_answers "$(github_api_url "$1")"
  [ $? -eq 75 ]
}

remote_gives_no_answer() {
  printf 'the remote %s gives no answer' "$1"
}

# What this copy last heard from its remote, kept in .review/runs/.loop/last-heard.json:
# {"base": <branch>, "pulls": {<branch>: <url of its open pull request>}, "time": <seconds>}.
# The folder starts with a dot, so no `*` takes it for a run. heard base <branch>, heard
# pull <branch> <url>; an empty url forgets the branch's pull request. A copy that cannot
# write it has heard nothing, and nothing stops for that.
LAST_HEARD=.review/runs/.loop/last-heard.json
heard() {
  local kept updated
  mkdir -p "${LAST_HEARD%/*}" 2>/dev/null || return 0
  kept="$(jq -c 'if type == "object" then . else {} end' "$LAST_HEARD" 2>/dev/null)"
  [ -n "$kept" ] || kept='{}'
  case "$1" in
    base) updated="$(printf '%s' "$kept" | jq -c --arg base "$2" '.base = $base')" ;;
    pull)
      updated="$(printf '%s' "$kept" | jq -c --arg branch "$2" --arg url "$3" '
        .pulls = (if (.pulls | type) == "object" then .pulls else {} end)
        | if $url == "" then del(.pulls[$branch]) else .pulls[$branch] = $url end')" ;;
    *) return 0 ;;
  esac || return 0
  printf '%s' "$updated" | jq -c '.time = (now | floor)' >"$LAST_HEARD.new" 2>/dev/null &&
    mv "$LAST_HEARD.new" "$LAST_HEARD" 2>/dev/null
  rm -f "$LAST_HEARD.new"
  return 0
}

# The base branch this copy last heard of the remote: from last-heard.json, else the one
# that the HEAD a clone recorded names; nothing when it heard none.
last_heard_base() {
  local base
  base="$(jq -r '.base // empty | strings' "$LAST_HEARD" 2>/dev/null)"
  if [ -z "$base" ]; then
    base="$(git symbolic-ref -q "refs/remotes/$1/HEAD" 2>/dev/null)"
    base="${base#refs/remotes/$1/}"
  fi
  printf '%s' "$base"
}

# last_heard_pull <task-id> <branch>: the open pull request of the branch this copy last
# heard; where it has heard of no pull request at all (a copy from before it kept them), the
# one the newest review run of the task names; else nothing. A pull request found merged is
# forgotten (heard pull <branch> ""), and nothing stands in for it then.
last_heard_pull() {
  local url run
  if [ "$(jq -r '.pulls | type' "$LAST_HEARD" 2>/dev/null)" = object ]; then
    jq -r --arg branch "$2" '.pulls[$branch] // empty | strings' "$LAST_HEARD" 2>/dev/null
    return 0
  fi
  run="$(review_runs_of "$1" | tail -1)"
  [ -n "$run" ] || return 0
  url="$(jq -r '.pr_url // empty | strings' "$run/meta.json" 2>/dev/null)"
  printf '%s' "$url"
}

# A reply to what a person wrote, made while GitHub gave no answer, is kept in
# .review/runs/.loop/replies-owed/<comment id>.json, to be sent by publish.sh alone: {id,
# answer, seen, file, written, time} — the comment, by the digest of its text as
# pr-post.sh comments showed it (comments-seen.json beside it: comment id → digest), the
# answer, and the text file the reply names, by its path and the digest of what it held.
# Neither keeps any words.
REPLIES_OWED=.review/runs/.loop/replies-owed
COMMENTS_SEEN=.review/runs/.loop/comments-seen.json

# owed_replies: the records of the replies kept, oldest first.
owed_replies() {
  local record
  for record in "$REPLIES_OWED"/*.json; do
    [ -f "$record" ] || continue
    jq -c --arg record "$record" '{time: (.time // 0), record: $record}' "$record" 2>/dev/null
  done | jq -sr 'sort_by(.time) | .[].record'
}

# What is owed to GitHub is read from the records, never queued: what a record says is not
# there yet. publish.sh alone sends it, in the order owed_to_github lists it (pr-post.sh
# owed), and lists it when it cannot.
#
# A quota stop has no verdict to post. It remains a failed run for the latest-review gate.
quota_interrupted() {
  [ -f "$1/quota" ] && [ ! -f "$1/approved.json" ] && [ ! -f "$1/escalated.json" ] \
    && json_holds '.end == "error" and .exit == 1 and
        (.stage == "reviewer" or .stage == "maintainer")' "$1/meta.json"
}

# owed_runs <task-id> <pr-url>: the review runs of the task that are not posted, oldest
# first: no pr-review.json, and meta.json names the pull request, or says the run was made
# offline and names none — then it was made after the task last landed with its review
# (task_landed_at). Either way its head is HEAD or a commit HEAD holds: a run whose commit
# is no commit of the branch any more (run_commit_gone, the branch was put together anew)
# reviewed work that is gone, and nothing is posted for it.
owed_runs() {
  local task_id="$1" pr_url="$2" run landed_at
  landed_at="$(task_landed_at "$task_id")"
  review_runs_of "$task_id" | while IFS= read -r run; do
    quota_interrupted "$run" && continue
    [ ! -f "$run/pr-review.json" ] || continue
    if [ -n "$pr_url" ] && json_holds --arg url "$pr_url" '.pr_url == $url' "$run/meta.json"
    then
      run_commit_gone "$run" || printf '%s\n' "$run"
      continue
    fi
    json_holds --argjson after "${landed_at:-0}" "$JQ_LANDED_SINCE"'
      .offline == true and .pr_url == null and landed_since($after)' "$run/meta.json" || continue
    run_commit_gone "$run" || printf '%s\n' "$run"
  done
}

# run_commit_gone <run>: the commit the run reviewed, its head, is not HEAD and no commit
# HEAD holds, or the run names none.
run_commit_gone() {
  local head
  head="$(jq -r '.head // ""' "$1/meta.json" 2>/dev/null)"
  ! { [ -n "$head" ] && git merge-base --is-ancestor "$head" HEAD 2>/dev/null; }
}

# run_passed_over <run>: the run is not posted and its commit is gone, so nothing is posted
# for it: not its review, not its answers, and the merge does not wait for it.
run_passed_over() {
  [ ! -f "$1/pr-review.json" ] && run_commit_gone "$1"
}

# owed_answers <run>: how many answers of the run — answers.json, and the answers to its
# escalations — answers-posted.json lacks; what cannot be read counts none.
owed_answers() {
  { cat "$1/answers.json" 2>/dev/null || echo '[]'
    cat "$1/escalations-answered.json" 2>/dev/null || echo '[]'
    cat "$1/answers-posted.json" 2>/dev/null || echo '[]'; } \
    | jq -s '([.[0][]? | {finding_id, kind: "answer"}]
              + [.[1][]? | select((.resolution // "") != "") | {finding_id, kind: "escalation"}])
             - [.[2][]? | {finding_id, kind}] | unique | length' 2>/dev/null || echo 0
}

# owed_reports <task-id>: the folders of /qa of the task, made after it last landed with
# its review, whose report.md is on no pull request (pr-comment.json); then the folders of
# the checks after a merge whose report is not on the pull request their list names.
owed_reports() {
  local task_id="$1" record folder landed_at
  landed_at="$(task_landed_at "$task_id")"
  for record in .review/runs/*/qa.json; do
    [ -f "$record" ] || continue
    folder="${record%/qa.json}"
    [ -f "$folder/report.md" ] || continue
    json_holds --arg id "$task_id" --argjson after "${landed_at:-0}" "$JQ_LANDED_SINCE"'
      .task == $id and landed_since($after)' "$record" || continue
    json_holds '.pr_url | type == "string"' "$folder/pr-comment.json" && continue
    jq -c --arg run "$folder" '{time: (.time // 0), run: $run}' "$record" 2>/dev/null
  done | jq -sr 'sort_by(.time) | .[].run'
}
owed_after_merge_reports() {
  local list folder url
  for list in .review/runs/after-merge-*/owed.json; do
    [ -f "$list" ] || continue
    folder="${list%/owed.json}"
    [ -s "$folder/report.md" ] || continue
    url="$(jq -r '.pr_url // empty | strings' "$list" 2>/dev/null)"
    [ -n "$url" ] || continue
    json_holds --arg url "$url" '.pr_url == $url' "$folder/pr-comment.json" || \
      printf '%s\n' "$folder"
  done
}

# owed_to_github <task-id> <remote> <base> <branch> <pr-url> <level>: one line for each
# thing the records show is not on GitHub, in the order publish.sh sends it. The commits are
# those the remote branch as last heard does not have, or, where the remote never had the
# branch, all of it since the base. At pr and merge: the pull request, when none was heard;
# each review run that is owed; the answers; the reports of /qa and of the checks after a
# merge; the replies kept; and the statuses and the description, which are made again when
# they are sent.
owed_to_github() {
  local task_id="$1" remote="$2" base="$3" branch="$4" pr_url="$5" level="$6" since count run
  local record
  since="refs/remotes/$remote/$branch"
  git show-ref --verify --quiet "$since" || since="refs/remotes/$remote/$base"
  if git show-ref --verify --quiet "$since"; then
    count="$(git rev-list --count "$since..HEAD" 2>/dev/null)"
    [ "${count:-0}" -eq 0 ] || \
      printf 'the push of %s: %s commit(s) the remote does not have\n' "$branch" "$count"
  else
    printf 'the push of %s\n' "$branch"
  fi
  landing_opens_pull_request "$level" || return 0
  [ -n "$pr_url" ] || printf 'the pull request of %s into %s\n' "$branch" "$base"
  owed_runs "$task_id" "$pr_url" | sed 's/^/the review of /'
  { [ -z "$pr_url" ] || review_runs_on "$task_id" "$pr_url"
    owed_runs "$task_id" "$pr_url"; } | awk '!seen[$0]++' | while IFS= read -r run; do
    ! run_passed_over "$run" || continue
    count="$(owed_answers "$run")"
    [ "${count:-0}" -eq 0 ] || printf '%s answer(s) of %s\n' "$count" "$run"
  done
  owed_reports "$task_id" | sed 's/^/the report of /'
  owed_after_merge_reports | sed 's/^/the report of the checks after the merge in /'
  owed_replies | while IFS= read -r record; do
    jq -r '"the reply to \(.id) (\(.answer))"' "$record" 2>/dev/null
  done
  printf 'the statuses and the description, made again when they are sent\n'
}

# The branch pull requests go to, which is also protected at the levels that
# publish. Asked of the remote every time: the HEAD a clone recorded stays as it
# was when the remote's default branch changes, and the real one would then be left
# unprotected. A remote that answers and refuses is no answer, and neither is one of
# which nothing can be told, so nothing is guessed here: the guesses are for a remote
# that answers and has no HEAD. Prints the branch, or why it cannot be known and
# fails. When the host of the remote gives no answer at all, prints the base branch
# this copy last heard and returns 75; having heard none, says what to set and fails.
resolve_base_branch() {
  local config_file="$1" remote="$2" base answer
  base="$(read_conf "$config_file" BASE_BRANCH "")"
  if [ -n "$base" ]; then
    heard base "$base"
    printf '%s' "$base"
    return 0
  fi
  answer="$(git ls-remote --symref "$remote" HEAD 2>/dev/null)" || {
    if connection_lost "$remote"; then
      base="$(last_heard_base "$remote")"
      if [ -n "$base" ]; then
        printf '%s' "$base"
        return 75
      fi
      printf '%s, and this copy never heard which branch is its base — set BASE_BRANCH in %s' \
        "$(remote_gives_no_answer "$remote")" "$config_file"
      return 1
    fi
    printf 'the remote %s cannot be reached' "$remote"
    return 1
  }
  base="$(printf '%s\n' "$answer" | \
sed -n 's|^ref:[[:space:]]*refs/heads/\([^[:space:]]*\)[[:space:]]*HEAD$|\1|p')"
  if [ -z "$base" ]; then
    if git show-ref --verify --quiet refs/heads/main \
       || git show-ref --verify --quiet "refs/remotes/$remote/main"; then
      base=main
    else
      base=master
    fi
  fi
  heard base "$base"
  printf '%s' "$base"
}

# OWNER/REPO of a remote, with the host in front when it is not github.com, for gh's
# --repo. gh otherwise picks a repository of its own among the remotes, in an order
# that has nothing to do with REMOTE, and would act on another one than the push
# went to. Works on the last two segments of the URL's path, whatever its form.
remote_repository() {
  local url host="" repository
  url="$(git remote get-url "$1")" || return 1
  url="${url%/}"
  url="${url%.git}"
  case "$url" in
    *://*) url="${url#*://}"; url="${url#*@}"; host="${url%%/*}"; url="${url#*/}" ;;
    /*|./*|../*) ;;
    *:*) url="${url#*@}"; host="${url%%:*}"; url="${url#*:}" ;;
  esac
  repository="${url##*/}"
  url="${url%/*}"
  repository="${url##*/}/$repository"
  host="${host%%:*}"
  case "$host" in
    ""|github.com|ssh.github.com) printf '%s' "$repository" ;;
    *) printf '%s/%s' "$host" "$repository" ;;
  esac
}

# gh api on a path of the repository remote_repository names: the owner and the repository go
# into the path, and a host that is not github.com to --hostname, since gh api has no --repo.
gh_repo_api() {
  local repository="$1" path="$2" host=""
  shift 2
  case "$repository" in */*/*) host="${repository%%/*}"; repository="${repository#*/}" ;; esac
  gh api "repos/$repository/$path" ${host:+--hostname "$host"} "$@"
}

# A list gh api reads page by page, as one JSON array: each page is an array of its own.
gh_repo_api_list() {
  gh_repo_api "$1" "$2" --paginate | jq -sc 'add // []'
}

# What stops this level from publishing, known before anything is done: land.sh
# refuses on it before the commit, so that a landing never ends half done for a
# reason it could have named, and publish.sh refuses on it when run alone.
# Prints the reason and fails, or prints nothing. Returns 75 when the host of the remote,
# or GitHub, gives no answer at all.
publishing_problem() {
  local config_file="$1" level="$2" remote="$3" base="$4" base_on_remote repository checks_wait
  base_on_remote="$(git ls-remote --heads "$remote" "refs/heads/$base" 2>/dev/null)" || {
    if connection_lost "$remote"; then
      remote_gives_no_answer "$remote"
      return 75
    fi
    printf 'the remote %s cannot be reached' "$remote"
    return 1
  }
  landing_opens_pull_request "$level" || return 0
  [ -n "$base_on_remote" ] || {
    printf 'the base branch %s is not on the remote %s — set BASE_BRANCH in %s, or push it' \
      "$base" "$remote" "$config_file"
    return 1
  }
  command -v gh >/dev/null 2>&1 || {
    printf 'LANDING=%s needs gh, and gh is not installed' "$level"
    return 1
  }
  repository="$(remote_repository "$remote")"
  gh auth status >/dev/null 2>&1 || {
    if github_lost "$repository"; then
      printf 'LANDING=%s needs gh, and GitHub gives no answer' "$level"
      return 75
    fi
    printf 'LANDING=%s needs gh, and gh is not logged in — run gh auth login' "$level"
    return 1
  }
  gh repo view "$repository" --json name >/dev/null 2>&1 || {
    if github_lost "$repository"; then
      printf 'LANDING=%s needs gh, and GitHub gives no answer' "$level"
      return 75
    fi
    printf 'gh cannot see %s, the repository of the remote %s' "$repository" "$remote"
    return 1
  }
  checks_wait="$(read_conf "$config_file" CHECKS_WAIT 30)"
  case "$checks_wait" in
    *[!0-9]*)
      printf 'CHECKS_WAIT=%s in %s is not a whole number of seconds' "$checks_wait" "$config_file"
      return 1 ;;
  esac
}

# The Task-Id of a commit: what land.sh wrote into it, or nothing.
task_id_of() {
  git log -1 --format='%(trailers:key=Task-Id,valueonly)' "$1"
}

# When a landing of the task last committed with its review, as the tree records it: the
# time, in seconds since 1970, of the newest commit in the history of HEAD that carries the
# trailer Task-Id: <id> and names the review it landed with — Review-Run, which land.sh
# writes below the pull request levels, or Review-Runs, which the squash of a pull request
# carries (squash_trailers); 0 when there is none: task_landed_at <id>. A commit of land.sh
# on the branch of a pull request names no review: the task goes on after it. What ran
# before that time was another task under the same id, so what repeats is read from what
# came after it (landed_since): the runs of the task and its /qa records by review.sh, the
# /qa records by the print after /qa, the landings by land.sh.
task_landed_at() {
  local one='valueonly,separator=%x2C'
  git log --fixed-strings --grep="Task-Id: $1" \
    --format="%ct%x09%(trailers:key=Task-Id,$one)%x09%(trailers:key=Review-Run,$one)"\
"%(trailers:key=Review-Runs,$one)" HEAD 2>/dev/null \
    | awk -F'\t' -v id="$1" '
        ("id:" $2) == ("id:" id) && $3 != "" && $1 + 0 > newest { newest = $1 + 0 }
        END { printf "%d\n", newest }'
}

# As jq: landed_since($after) holds for a record made after the landing that committed at
# $after — its `time`, in whole seconds, is later, since a commit records no part of a
# second — and for every record when no landing committed (0). A record that does not say
# its time is not known to be later.
JQ_LANDED_SINCE='def landed_since($after):
  $after == 0 or (((.time | numbers) // 0) | floor) > $after;
'

# How long the stages of a task took. stage_took <run-dir> <task-id> <stage> <since>
# <outcome> [<waited>] adds one line to stages.jsonl of the run, as the stage ends: `since`
# and `until` in seconds since 1970, `outcome` pass, red or none — it gave no result —, and
# `waited`, the seconds of it that a device was waited for. A time that could not be written
# stops nothing. The stages: gates, landing-gates, chosen-tests, e2e, review, triage.
stage_took() {
  jq -nc --arg task "$2" --arg stage "$3" --argjson since "$4" --arg outcome "$5" \
    --argjson waited "${6:-0}" '{task: $task, stage: $stage, since: $since,
      until: (now | floor), outcome: $outcome, waited: $waited}' \
    >>"$1/stages.jsonl" 2>/dev/null \
    || echo "   how long the $3 took could not be written into $1" >&2
}

# The outcome of the checks by the exit code of gates.sh and what it wrote: none where it
# could not run or left no usable file. gates_outcome <exit> <gates.json>.
gates_outcome() {
  if [ "$1" -ge 126 ] || ! jq -e 'type == "object"' "$2" >/dev/null 2>&1; then echo none
  elif [ "$1" -eq 0 ]; then echo pass
  else echo red; fi
}

# When a folder was made, in seconds since 1970; nothing where the file system does not say.
folder_made_at() {
  local made
  made="$(stat -c %W "$1" 2>/dev/null)" || made="$(stat -f %B "$1" 2>/dev/null)" || made=""
  case "$made" in ''|0|*[!0-9]*) ;; *) printf '%s\n' "$made" ;; esac
}

# stage_times <task-id> [<landed-at>]: {stages, from, until, untimed}, the stages in the order
# of the loop, each {stage, runs, red, none, seconds, waited, unknown}; every task with no id.
# With <landed-at>, only what came after that landing (task_landed_at). `unknown` counts the
# /qa runs whose start is not known: a record with no `started` began when its folder was
# made, unless that is less than a minute before its `time`, for a folder may be made only
# once the check is over. `untimed` counts the runs
# with no time of their checks, which came first in the runs made before the autotests were apart
# from the review (no `kind`): those made before the stages were timed, and those that ended
# before them. A line or a file that cannot be read is passed over.
stage_times() {
  local id="$1" after="${2:-0}" qa made meta timed
  local -a untimed=()
  timed="$(grep -l '"stage":"gates"' .review/runs/*/stages.jsonl 2>/dev/null)"
  for meta in .review/runs/*/meta.json; do
    case "$meta" in .review/runs/land-*|.review/runs/qa-*) continue ;; esac
    case $'\n'"$timed"$'\n' in *$'\n'"${meta%/meta.json}/stages.jsonl"$'\n'*) continue ;; esac
    [ ! -f "$meta" ] || untimed+=("$meta")
  done
  { awk 1 .review/runs/*/stages.jsonl 2>/dev/null | jq -cR 'fromjson? | objects'
    for qa in .review/runs/qa-*/qa.json; do
      [ -f "$qa" ] || continue
      made="$(folder_made_at "${qa%/qa.json}")"
      jq -c --argjson made "${made:-null}" 'objects | select((.time | type) == "number")
        | {task, stage: "qa",
           since: (if (.started | type) == "number" and .started <= .time then .started | floor
                   elif $made != null and $made + 60 <= .time then $made else null end),
           until: (.time | floor), waited: 0,
           outcome: (if ((.failures // []) | length) > 0 then "red" else "pass" end)}' \
        "$qa" 2>/dev/null
    done
    [ "${#untimed[@]}" -eq 0 ] || printf '%s\0' "${untimed[@]}" | xargs -0 -n 500 \
      awk 'FNR == 1 && NR > 1 { print "" } { printf "%s ", $0 } END { print "" }' 2>/dev/null \
      | jq -cR 'fromjson? | objects | select(.kind == null)
          | {task, untimed: true, until: ((.time // 0) | floor)}'
  } | jq -sc --arg id "$id" --argjson after "$after" '
    [.[] | select(($id == "" or .task == $id) and ($after == 0 or .until > $after))] as $all
    | [$all[] | select(.untimed != true)] as $ended
    | {stages: [("gates", "chosen-tests", "e2e", "review", "triage", "landing-gates", "qa")
         as $stage | [$ended[] | select(.stage == $stage)] | select(length > 0)
         | {stage: $stage, runs: length,
            red: (map(select(.outcome == "red")) | length),
            none: (map(select(.outcome == "none")) | length),
            seconds: (map(select(.since != null) | .until - .since) | add // 0),
            waited: (map(.waited) | add),
            unknown: (map(select(.since == null)) | length)}],
       from: ([$ended[].since | numbers] | min), until: ([$ended[].until] | max),
       untimed: ([$all[] | select(.untimed == true)] | length)}'
}

# times_table <stage_times>: the same as a table in Markdown, and under it the time from the
# first stage to the end of the last, which holds the work between the stages too.
times_table() {
  jq -r '
    def took: (. / 60 | round) as $minutes
      | if . == 0 then "—" elif $minutes == 0 then "under 1 min"
        elif $minutes < 60 then "\($minutes) min"
        else "\($minutes / 60 | floor) h \($minutes % 60) min" end;
    def number: if . == 0 then "—" else tostring end;
    {"gates": "Checks before a review", "chosen-tests": "Chosen end-to-end tests",
     "review": "Review", "triage": "Triage of the findings", "e2e": "End-to-end tests",
     "landing-gates": "Checks at a landing", "qa": "/qa"} as $names
    | if .stages == [] then "None timed yet."
      else "| Stage | Runs | Red | No result | Took | Of it waiting for a device |",
           "|---|---|---|---|---|---|",
           (.stages[] | "| \($names[.stage]) | \(.runs) | \(.red | number) | \(.none | number) "
             + "| \(.seconds | took)"
             + (if .unknown > 0 then " and \(.unknown) not timed" else "" end)
             + " | \(.waited | took) |"),
           "",
           "All stages: \([.stages[].seconds] | add | took). "
             + "From the first to the end of the last: "
             + (if .from == null then "—" else .until - .from | took end) + "." end,
      (if .untimed > 0 then "Review runs with no time recorded: \(.untimed)." else empty end)' \
    <<<"$1"
}

# Commits of this branch that no landing made, one per line. At push these are the
# ones the push would add to the remote: what the remote has is what it says now, as far
# as those commits are known here, and what this repository last heard from it. At pr and
# merge it is everything not yet on the base branch, pushed or not — and what the push
# would add where the base branch was never fetched. A merge commit
# counts as neither: it is how the base is brought into a branch that conflicts with
# it, by a person, or by the agent at the full cycle (below it agents cannot make one),
# and the commits it brings in from anywhere else are listed themselves. At pr and merge a
# commit that a landing stands on is none either: the review and the conditions of the
# merge are of the whole pull request, from its merge base, so that landing took it in.
commits_no_landing_made() {
  local level="$1" remote="$2" base="$3" published commit commits landings="" landing
  if landing_opens_pull_request "$level" \
     && git show-ref --verify --quiet "refs/remotes/$remote/$base"; then
    published="^refs/remotes/$remote/$base"
    [ -z "${4:-}" ] || published+=$'\n'"^$4"
  else
    published="$(git ls-remote --heads "$remote" 2>/dev/null | cut -f1 \
                 | git cat-file --batch-check='%(objectname) %(objecttype)' \
                 | awk '$2 == "commit" { print "^" $1 }'
                 git for-each-ref --format='^%(objectname)' "refs/remotes/$remote/")"
  fi
  commits="$(printf 'HEAD\n%s\n' "$published" | git rev-list --no-merges --stdin)"
  [ -n "$commits" ] || return 0
  ! landing_opens_pull_request "$level" || \
    landings="$(printf '%s\n' "$commits" | while IFS= read -r commit; do
        [ -z "$(task_id_of "$commit")" ] || printf '%s\n' "$commit"
      done)"
  printf '%s\n' "$commits" | while IFS= read -r commit; do
    [ -z "$(task_id_of "$commit")" ] || continue
    for landing in $landings; do
      ! git merge-base --is-ancestor "$commit" "$landing" || continue 2
    done
    git log -1 --format='%h %s' "$commit"
  done
}

# Guards a flag that takes a value: `--threshold` as the last argument would
# otherwise read $2 under `set -u` and die with "unbound variable".
require_value() { [ "$2" -ge 2 ] || { echo "$1 needs a value" >&2; exit 1; }; }

# Absolute path of an existing file. Both scripts cd to the project root early,
# so every path taken from the command line must be resolved BEFORE that cd —
# otherwise a relative path given from a subdirectory silently means a different
# file afterwards, and the mismatch surfaces as a confusing landing refusal
# rather than as the usage error it is. Symbolic links are resolved (`pwd -P`),
# as `git rev-parse --show-toplevel` resolves them: a project reached through a
# link — any temporary folder on macOS — would otherwise fail every comparison
# of a path with the project root.
abspath() {
  local target="$1" directory
  directory="$(cd "$(dirname "$target")" 2>/dev/null && pwd -P)" || return 1
  if [ -d "$target" ]; then
    printf '%s' "$(cd "$target" && pwd -P)"
  else
    printf '%s/%s' "$directory" "$(basename "$target")"
  fi
}

# Prints the length of a JSON array, or fails. Never prints a non-number:
# an unparseable file must stop the pipeline, not read as "nothing found".
require_array_length() {
  local file="$1" length
  if [ ! -f "$file" ]; then
    echo "missing $file" >&2
    return 1
  fi
  length="$(jq -e 'if type == "array" then length else empty end' "$file" 2>/dev/null)" || {
    echo "$file is not a JSON array — refusing to treat it as empty" >&2
    return 1
  }
  printf '%s' "$length"
}

# Whether a file of JSON says what a filter asks: json_holds [<options of jq>] <filter>
# <file>. What the filter gives is printed and compared with `true`. The exit code of
# jq -e is not asked: jq 1.6 ends -e with 0 on a file that is there and empty, which would
# read as yes — as an acceptance, a report that is posted, the list of this pull request.
# A file that is missing, empty or no JSON says nothing.
json_holds() {
  [ "$(jq -r "$@" 2>/dev/null)" = "true" ]
}

# Whose turn it is after a stop. A script that stops for the user says so through
# `turn user:<kind>`; <kind> is one of USER_DECIDES: what only the user decides, or only the
# user can do. Every other stop is the loop's, and `turn loop` names its next step. No script
# names the user anywhere else (selftest.sh, "the scripts send the user only what is
# theirs"): a stop that can name none of the kinds goes on. The line goes to stderr, after
# the script's own.
USER_DECIDES="what-should-be beyond-agreed only-theirs a-person-said"

# Shared by review, QA, landing and retries of the same tests.
stuck_words() {
  printf '%s' "Give the records of those runs to an agent that made none of the fixes. "\
"Compare causes, fixes and outcomes. Test a useful change now, narrow check first. At a limit use "\
"--past-limit --because \"<evidence, changed approach and budget>\". With the result proved, "\
"record any permitted residual risk and finish through all gates. Never wait on a count"
}

turn_words() {
  case "$1" in
    loop)                printf 'The loop goes on' ;;
    user:what-should-be) printf 'For the user, what should be' ;;
    user:beyond-agreed)  printf 'For the user, beyond what was agreed' ;;
    user:only-theirs)    printf 'For the user, only they can' ;;
    user:a-person-said)  printf 'For the user, what a person wrote' ;;
    *) return 1 ;;
  esac
}

# What follows a stop that names no step of its own (halt).
WAY_ON="mend what it names and run this again. Where the loop cannot — a rule of the standards or "\
"a guard of the machine stands in the way — use /reflect and CodingStandards/create-issue. "\
"Keep the draft until delivery is verified. Continue independent work. Never ask the owner to submit"
turn() {
  local words
  words="$(turn_words "$1")" || {
    echo "turn: '$1' is neither loop nor user:<one of: $USER_DECIDES>" >&2
    exit 1
  }
  shift
  printf '   %s: %s\n' "$words" "$*" >&2
  [ -z "${NEXT_STEP_SAID:-}" ] || echo said >"$NEXT_STEP_SAID"
}
# No script of the loop ends with an error and no next step, wherever in it that is: each calls
# names_next_step once it has read this file, and one that sets a trap of its own on EXIT calls
# say_next_step <exit> in it (tools/whole-way.py looks for both). Of scripts that call each other
# the outermost says it, and only where none did.
names_next_step() {
  [ -z "${NEXT_STEP_SAID:-}" ] || return 0
  NEXT_STEP_SAID="$(mktemp)" || return 0
  export NEXT_STEP_SAID
  NEXT_STEP_OWNER=$$
  trap 'say_next_step $?' EXIT
}
say_next_step() {
  [ "${NEXT_STEP_OWNER:-}" = "$$" ] || return 0
  [ "$1" -eq 0 ] || [ -s "$NEXT_STEP_SAID" ] || turn loop "$WAY_ON"
  rm -f "$NEXT_STEP_SAID"
}
# The way out of a script that stops: halt <exit> <what stopped> [<whose> <what>].
halt() {
  echo "$2" >&2
  turn "${3:-loop}" "${4:-$WAY_ON}"
  exit "$1"
}

# The platforms the tree ships, one per line: `android` for an Android app with a
# launcher activity (a phone's or a TV's), `ios` for an iOS application target
# (built for iphoneos alone or among other platforms), `app` for anything else.
# Read from the files under review, never from a setting: a platform a project
# could drop by editing `.review/` would be a platform nothing tests. Vendored
# code is passed over: the sample app of a library is not an app the project
# ships.
platforms() {
  local file android=0 ios=0
  while IFS= read -r -d '' file; do
    case "/$file" in
      /.review/*|*/third_party/*|*/third-party/*|*/vendor/*|*/Pods/*|*/Carthage/*) ;;
      */node_modules/*) ;;
      */AndroidManifest.xml)
        grep -qE 'android\.intent\.category\.(LEANBACK_)?LAUNCHER' "$file" 2>/dev/null \
          && android=1 ;;
      *.pbxproj)
        grep -qE 'SDKROOT = iphoneos|SUPPORTED_PLATFORMS = "[^"]*iphoneos' "$file" 2>/dev/null \
          && grep -q 'com.apple.product-type.application' "$file" 2>/dev/null && ios=1 ;;
    esac
  done < <(git ls-files -z -co --exclude-standard)
  [ "$android" -eq 0 ] || echo android
  [ "$ios" -eq 0 ] || echo ios
  [ "$android$ios" != 00 ] || echo app
}

# One row per test case of the JUnit reports: `<classname>.<name>` TAB passed,
# failed or skipped; and `#timestamp` TAB the time each testsuite gives. The
# reports are read tag by tag (each record starts after a `<`), so a testcase
# may span lines or share one, be self-closing or not, and take its attributes
# in any order and with spaces around `=`. Comments and CDATA — a test's own
# output — are passed over, entities in a name are decoded, and a trailing `()`
# of the name (XCTest, JUnit 5) is dropped. Each record is looked at once, so a
# report with megabytes of output reads in about the time it takes to scan.
junit_rows() {
  awk '
    BEGIN { RS = "<" }
    function attribute(head, key,   value, quoted) {
      quoted = "(\"[^\"]*\"|'\''[^'\'']*'\'')"
      if (!match(head, "[ \t\r\n]" key "[ \t\r\n]*=[ \t\r\n]*" quoted)) return ""
      value = substr(head, RSTART, RLENGTH)
      sub(/^[^=]*=[ \t\r\n]*./, "", value)
      value = substr(value, 1, length(value) - 1)
      gsub(/&lt;/, "<", value); gsub(/&gt;/, ">", value); gsub(/&quot;/, "\"", value)
      gsub(/&apos;/, "'\''", value); gsub(/&amp;/, "\\&", value)
      return value
    }
    # The tag up to its closing ">", which may also stand inside a quoted value.
    function tag(record,   i, n, c, quote) {
      n = length(record)
      for (i = 1; i <= n; i++) {
        c = substr(record, i, 1)
        if (quote != "") { if (c == quote) quote = "" }
        else if (c == "\"" || c == "'\''") quote = c
        else if (c == ">") return substr(record, 1, i - 1)
      }
      return record
    }
    function close_case() { if (open) print id "\t" status; open = 0 }
    FNR == 1 { close_case(); skip = "" }
    skip == "comment" { if (index($0, "-->")) skip = ""; next }
    skip == "cdata"   { if (index($0, "]]>")) skip = ""; next }
    /^!--/            { if (!index($0, "-->")) skip = "comment"; next }
    /^!\[CDATA\[/     { if (!index($0, "]]>")) skip = "cdata"; next }
    /^testsuite[ \t\r\n\/>]/ {
      stamp = attribute(tag($0), "timestamp")
      if (stamp != "") print "#timestamp\t" stamp
      next
    }
    /^testcase[ \t\r\n\/>]/ {
      close_case()
      head = tag($0)
      name = attribute(head, "name")
      sub(/\(\)$/, "", name)
      classname = attribute(head, "classname")
      id = (classname == "" ? name : classname "." name)
      status = "passed"
      open = 1
      if (head ~ /\/[ \t\r\n]*$/) close_case()
      next
    }
    open && /^\/testcase[ \t\r\n>]/        { close_case(); next }
    open && /^(failure|error)[ \t\r\n\/>]/ { status = "failed"; next }
    open && /^skipped[ \t\r\n\/>]/         { if (status != "failed") status = "skipped"; next }
    END { close_case() }' "$@"
}

# The cases of qa/test-cases.md and the end-to-end tests their marks name, one
# `TC-id` TAB `<test>` per line, and `TC-id` TAB nothing for a case with no
# mark. A case is a list item that starts with its id (`- **TC-001`, `1. **TC-001`,
# `* TC-001`) and runs to the next case or heading, its lines joined as Markdown
# joins them. The mark is `e2e:` and the ids after it, all in backticks or all
# bare (a bare id has a dot: `Class.method`), separated by commas, semicolons or
# "and". A trailing `()` is dropped, and so is the space a line wrapped inside
# an id leaves next to a dot.
#
CASE_ID_RE='TC-([0-9]+|u[0-9a-f]{32})'
# Older awk versions lack interval quantifiers. Check the UUID length at the heading.
AWK_ID_RE='TC-([0-9]+|u[0-9a-f]+)'
AWK_CASE='
    function case_id(   line) {
      line = $0
      if (sub(/^[ \t]*([-*+]|[0-9]+[.)])[ \t]+(\*\*)?/, "", line) &&
          match(line, /^'"$AWK_ID_RE"'/) && (line !~ /^TC-u/ || RLENGTH == 36))
        return substr(line, 1, RLENGTH)
      return ""
    }
'

# AWK_MARK reads the ids, for case_marks and for case_words, which takes the mark out of
# the words: take_id() takes the next id off the start of `rest`, the text after `e2e:`,
# into `id`, and says whether there was one; more_ids() takes the separator that announces
# another. `quoted` is empty before the first id of a mark.
AWK_MARK='
    function take_id(   stop) {
      sub(/^[ \t]+/, "", rest)
      if (substr(rest, 1, 1) == "`" && quoted != "no") {
        stop = index(substr(rest, 2), "`")
        if (stop == 0) return 0
        id = substr(rest, 2, stop - 1)
        rest = substr(rest, stop + 2)
        quoted = "yes"
      } else if (quoted != "yes" &&
                 match(rest, /^[A-Za-z_][A-Za-z0-9_$]*(\.[A-Za-z0-9_$]+)+(\(\))?/)) {
        id = substr(rest, 1, RLENGTH)
        rest = substr(rest, RLENGTH + 1)
        quoted = "no"
      } else return 0
      return 1
    }
    function more_ids() {
      return sub(/^[ \t]*(,[ \t]*(and[ \t]+)?|;[ \t]*|and[ \t]+)/, "", rest)
    }
'
case_marks() {
  [ -f qa/test-cases.md ] || return 0
  awk -v current_only="${1:-}" "$AWK_CASE$AWK_MARK"'
    function flush(   text, at, marked) {
      if (current == "") return
      text = block
      while ((at = index(text, "e2e:")) > 0) {
        rest = substr(text, at + 4)
        quoted = ""
        while (take_id()) {
          gsub(/[ \t]+/, " ", id); gsub(/ ?\. ?/, ".", id)
          sub(/^ /, "", id); sub(/ $/, "", id); sub(/\(\)$/, "", id)
          if (id != "") { print current "\t" id; marked = 1 }
          if (!more_ids()) break
        }
        text = rest
      }
      if (!marked) print current "\t"
      current = ""
    }
    /^#/ { flush(); next }
    (heading = case_id()) != "" {
      flush()
      current = heading
      notes = 0
      block = ""
    }
    current_only == "current" && !heading && /^[ \t]*([-*+]|[0-9]+[.)])[ \t]/ { notes = 1 }
    current != "" && !notes { block = block " " $0 }
    END { flush() }' qa/test-cases.md
}

# The words of the cases of qa/test-cases.md, one `TC-id` TAB `<words>` per line: the
# lines of the case up to the first list item after it — a note, a line of its history —
# without its list marker and without its mark, runs of blanks as one blank. The mark is
# `e2e:` with the ids after it, as case_marks reads them, and the dash before it, or, after
# a blank and a dash, `manual` with its reason: what else stands after an end-to-end mark
# is words of the case, and so is a word that ends in `-manual:`; a dash and `task: T-nnn`
# (case_tasks) are no words either. The words stay as they are when a mark is added or
# grows, when the case is wrapped another way, when a note is added under it and when
# `manual` gets its reason; they change when what the user does and sees is written anew.
case_words() {
  local file="${1:-qa/test-cases.md}"
  [ -f "$file" ] || return 0
  awk "$AWK_CASE$AWK_MARK"'
    function flush(   text, at, words, after) {
      if (current == "") return
      text = block
      gsub(/[ \t]+/, " ", text); sub(/ $/, "", text)
      sub(/^ ?([-*+]|[0-9]+[.)]) /, "", text)
      words = ""
      while ((at = index(text, "e2e:")) > 0) {
        words = words substr(text, 1, at - 1)
        sub(/ ?(—|--|-)? ?$/, "", words)
        rest = substr(text, at + 4)
        quoted = ""
        after = rest
        # A separator with no id after it is no part of the mark.
        while (take_id()) { after = rest; if (!more_ids()) break }
        text = after
      }
      text = words text
      gsub(/ (—|--|-) ?task: ?T-[0-9]+/, "", text)
      sub(/ (—|--|-) ?manual( ?:.*)?$/, "", text)
      while (sub(/( |-|—)+$/, "", text)) ;
      print current "\t" text
      current = ""
    }
    /^#/ { flush(); next }
    (heading = case_id()) != "" {
      flush()
      current = heading
      block = ""
      open = 1
    }
    current != "" && open && block != "" && /^[ \t]*([-*+]|[0-9]+[.)])[ \t]/ { open = 0 }
    current != "" && open { block = block " " $0 }
    END { flush() }' "$file"
}

# The numbers of the cases and of the tasks. A branch takes a number on its own, and another
# branch may take the same one meanwhile: then two cases stand under it once both are merged,
# and what /qa recorded of one is read as of the other. number.sh gives a number nobody has;
# numbers_clash finds one that two have. <kind> is case, of qa/test-cases.md, or task, of
# TASK_TRACKER.md.
numbers_file() { case "$1" in case) echo qa/test-cases.md ;; task) echo TASK_TRACKER.md ;; esac; }
# numbers_in <kind> <file>: a line for each case or task the file defines — its number, its
# name and its words, apart by tabs. The name of a case is what stands in bold with its
# number; a task has its title for both.
numbers_in() {
  [ -f "$2" ] || return 0
  case "$1" in
    case) case_words "$2" | awk -F'\t' '
      { name = ""
        if (match($2, /^\*\*[^*]+\*\*/)) name = substr($2, 3, RLENGTH - 4)
        sub(/^'"$AWK_ID_RE"'[ .:]*/, "", name); sub(/[ .:]+$/, "", name)
        words = $2; sub(/'"$AWK_ID_RE"'/, "", words)
        print $1 "\t" name "\t" words }' ;;
    task) awk '
      match($0, /^### T-[0-9]+: /) {
        name = substr($0, RLENGTH + 1)
        print substr($0, 5, RLENGTH - 6) "\t" name "\t" name }' "$2" ;;
  esac
}
# numbers_at <kind> <commit>: the same of the file as a commit has it.
numbers_at() {
  local scratch status
  scratch="$(mktemp)" || return 1
  git show "$2:$(numbers_file "$1")" >"$scratch" 2>/dev/null || : >"$scratch"
  numbers_in "$1" "$scratch"
  status=$?
  rm -f "$scratch"
  return "$status"
}

# numbers_clash <kind> <merge-base> <base-ref> <remote> <branch>: the numbers this work gives
# that are another's, one line for each: the number, where it is taken — the base branch,
# another branch of a task, or `here`, where the file has it twice —, and the name it has
# there, apart by tabs; or the number, `moved` and the number this work gave a case or a task
# that has the first one on the base branch. Two are one case when their words or their names
# are the same. Against the base branch this work gives way, whenever it took the number.
# Between two branches of tasks the one that was published first keeps it: only a number
# that <branch> does not have on the remote yet is looked for on the others, which are
# fetched then, once for a run. With an empty <remote>, or one that gives no answer, the
# others are not looked at, or as they were last fetched.
NUMBERS_FETCHED=""
numbers_clash() {
  local kind="$1" merge_base="$2" base_ref="$3" remote="$4" branch="$5"
  local here theirs new taken unseen ref
  here="$(numbers_in "$kind" "$(numbers_file "$kind")")" || return 1
  [ -n "$here" ] || return 0
  theirs="$(numbers_at "$kind" "$base_ref")"
  { printf '%s\n' "$theirs" | sed 's/^/- /'; printf '%s\n' "$here" | sed 's/^/+ /'; } \
    | awk '{ side = $1; sub(/^[-+] /, ""); split($0, part, "\t"); id = part[1]
             if (id == "") next
             if (side == "-") { base[id]++; name[id] = part[2]; words[id] = part[3] }
             else { count[id]++; has[id, part[3]] = 1; given[part[3]] = id } }
           END { for (id in count) if (count[id] > 1 && count[id] > base[id]) print id "\there\t"
                 for (id in base) if (!((id, words[id]) in has) && words[id] in given)
                   print id "\tmoved\t" given[words[id]] }'
  new="$(numbers_unlike "$here" "$(numbers_at "$kind" "$merge_base" | cut -f1)")"
  [ -n "$new" ] || return 0
  taken="$(numbers_shared "$new" "$theirs" "${base_ref#refs/remotes/*/}")"
  [ -z "$taken" ] || printf '%s\n' "$taken"
  # New case UUIDs need only the local and base checks. Old branches may still allocate numbers.
  if [ "$kind" = case ]; then new="$(printf '%s\n' "$new" | sed '/^TC-u/d')"; fi
  [ -n "$new" ] || return 0
  unseen="$(numbers_unlike "$(numbers_unlike "$new" "$(printf '%s' "$taken" | cut -f1)")" \
    "$(numbers_at "$kind" "refs/remotes/$remote/$branch" | cut -f1)")"
  [ -n "$unseen" ] && [ -n "$remote" ] || return 0
  [ -n "$NUMBERS_FETCHED" ] || \
    git fetch -q --prune "$remote" "+refs/heads/task/*:refs/remotes/$remote/task/*" 2>/dev/null
  NUMBERS_FETCHED=yes
  git for-each-ref --format='%(refname)' --no-merged "$base_ref" "refs/remotes/$remote/task" \
    | while IFS= read -r ref; do
        [ "$ref" != "refs/remotes/$remote/$branch" ] || continue
        numbers_shared "$unseen" "$(numbers_at "$kind" "$ref")" "${ref#refs/remotes/"$remote"/}"
      done
}
# numbers_unlike <numbers> <ids>: the lines of <numbers> whose number is none of <ids>.
numbers_unlike() {
  { printf '%s\n' "$2" | sed 's/^/- /'; printf '%s\n' "$1" | sed 's/^/+ /'; } \
    | awk '{ side = $1; sub(/^[-+] /, ""); split($0, part, "\t")
             if (side == "-") seen[part[1]] = 1
             else if (part[1] != "" && !(part[1] in seen)) print }'
}
# numbers_shared <ours> <theirs> <where>: the numbers both give, to another case or task each.
numbers_shared() {
  { printf '%s\n' "$2" | sed 's/^/- /'; printf '%s\n' "$1" | sed 's/^/+ /'; } \
    | awk -v where="$3" '
        { side = $1; sub(/^[-+] /, ""); split($0, part, "\t"); id = part[1]
          if (id == "") next
          if (side == "-") { name[id] = part[2]; words[id] = part[3]; there[id] = 1 }
          else if (id in there && words[id] != part[3] \
                   && (name[id] == "" || name[id] != part[2]))
            print id "\t" where "\t" name[id] }'
}
# What is said of the numbers that clash, of the cases and the tasks together, as one line;
# nothing when none does: numbers_clash_words <merge-base> <base-ref> <remote> <branch>.
numbers_clash_words() {
  { numbers_clash case "$@"; numbers_clash task "$@"; } | awk -F'\t' '
      { said = $2 == "here" ? $1 " stands twice in this work" \
             : $2 == "moved" ? $1 " of the base branch is " $3 " in this work" \
             : $1 " is taken on " $2 ($3 == "" ? "" : " («" $3 "»)")
        line = line (line == "" ? "" : "; ") said }
      END { if (line != "") print line }'
}
NUMBERS_NEXT="what the base branch has keeps its number, and what is new in this work gets "\
"another one — CodingStandards/templates/review/lib/number.sh case, or task, prints one that is free; "\
"a number that is not on the base branch yet may change — wherever the work names it. The "\
"words of a case stay as they are: what /qa recorded of it finds it by them"

# A digest of the words of each case, as one JSON object {"TC-id": <sha256>}. A run of the
# end-to-end tests records it before it runs; land.sh compares the words of a case /qa
# failed, as they are now, with the words its test was seen failing against. The words go
# into one file for each case and are hashed in one pass: a project has hundreds of cases.
# The number of a case stands among its words; with <number>, each digest is of the words as
# they would read under that one: case_digests [<number>].
case_digests() {
  local scratch status
  scratch="$(mktemp -d)" || return 1
  case_words | awk -F'\t' -v dir="$scratch" -v number="${1:-}" '
    $1 != "" { if (number != "") sub(/'"$AWK_ID_RE"'/, number, $2)
               file = dir "/" $1; printf "%s", $2 >file; close(file) }'
  ( cd "$scratch" || exit 1
    set -- TC-*
    [ -f "$1" ] || exit 0
    if command -v shasum >/dev/null 2>&1; then shasum -a 256 "$@"; else sha256sum "$@"; fi
  ) | jq -Rnc '[inputs | capture("^(?<digest>[0-9a-f]{64})[ *]+(?<case>'"$CASE_ID_RE"')$")
                | {(.case): .digest}] | add // {}'
  status=$?
  rm -rf "$scratch"
  return "$status"
}

# The words of the cases a /qa failed, as they are when it failed them: a digest of each,
# {"TC-id": <sha256>}, beside its record as cases.json. pr-post.sh qa writes it right after
# /qa and never again; land.sh compares the words at landing with it, so a case reworded
# after /qa failed it — before its test was ever seen failing, too — proves nothing. A /qa
# that failed no case of the file keeps nothing.
qa_keeps_words() {
  local qa_dir="$1" digests kept
  [ ! -e "$qa_dir/cases.json" ] || return 0
  digests="$(case_digests)" || return 1
  kept="$(jq -c --argjson digests "$digests" \
    '[.failures[].case | select($digests[.] != null) | {(.): $digests[.]}] | add // {}' \
    "$qa_dir/qa.json")" || return 1
  [ "$kept" != "{}" ] || return 0
  # The report can be withdrawn independently of the original case wording.
  jq -ce '{task: (.task | strings)}' "$qa_dir/qa.json" >"$qa_dir/cases-task.json" || return 1
  printf '%s\n' "$kept" >"$qa_dir/cases.json"
}

# The cases that say why no end-to-end test can see them, one `TC-id` TAB `<why>` per
# line: a case whose text, up to the first list item after it, ends with a blank, a dash,
# `manual:` and words after it. A bare `manual` gives no line, and neither does a word
# that ends in `-manual:`.
case_manual() {
  [ -f qa/test-cases.md ] || return 0
  awk "$AWK_CASE"'
    function flush(   text) {
      if (current == "") return
      text = block
      gsub(/[ \t]+/, " ", text); sub(/ $/, "", text)
      sub(/ ?(—|--|-)? ?e2e:.*$/, "", text)
      gsub(/ (—|--|-) ?task: ?T-[0-9]+/, "", text)
      if (match(text, / (—|--|-) ?manual ?:.*$/)) {
        text = substr(text, RSTART)
        sub(/^ (—|--|-) ?manual ?: ?/, "", text)
        while (sub(/( |-|—)+$/, "", text)) ;
        if (text != "") print current "\t" text
      }
      current = ""
    }
    /^#/ { flush(); next }
    (heading = case_id()) != "" {
      flush()
      current = heading
      block = ""
      open = 1
    }
    current != "" && open && block != "" && /^[ \t]*([-*+]|[0-9]+[.)])[ \t]/ { open = 0 }
    current != "" && open { block = block " " $0 }
    END { flush() }' qa/test-cases.md
}

# The task of the tracker that takes a defect /qa found in a case, one `TC-id` TAB `T-nnn`
# per line: a case whose text, up to the first list item after it, holds a dash and
# `task: T-nnn`. The loop writes it when the defect is not this task's to fix now: the task
# it belongs to, or a new one, writes its test and its fix.
case_tasks() {
  [ -f qa/test-cases.md ] || return 0
  awk "$AWK_CASE"'
    function flush(   text) {
      if (current == "") return
      text = block
      gsub(/[ \t]+/, " ", text)
      if (match(text, / (—|--|-) ?task: ?T-[0-9]+/)) {
        text = substr(text, RSTART, RLENGTH)
        match(text, /T-[0-9]+/)
        print current "\t" substr(text, RSTART, RLENGTH)
      }
      current = ""
    }
    /^#/ { flush(); next }
    (heading = case_id()) != "" {
      flush()
      current = heading
      block = ""
      open = 1
    }
    current != "" && open && block != "" && /^[ \t]*([-*+]|[0-9]+[.)])[ \t]/ { open = 0 }
    current != "" && open { block = block " " $0 }
    END { flush() }' qa/test-cases.md
}

# The tasks of TASK_TRACKER.md, as a JSON array of ids: each heading `### T-nnn: `; with
# `open`, only those whose status line under it says neither done nor cancelled, and never
# the tracker's example, T-000.
tracker_tasks() {
  awk -v open="${1:-}" '
    function keep() {
      if (id == "" || (open != "" && (closed || id == "T-000"))) return
      if (open == "receipts") printf "%s", refs; else print id
    }
    open == "receipts" && /^- (QA|Review|Acceptance:) / { refs = refs id " " $0 "\n" }
    /^### / { keep(); id = ""; refs = ""; closed = 0
              line = substr($0, 5); at = index(line, ": ")
              if (at > 1) id = substr(line, 1, at - 1); next }
    id != "" && /\*\*Status\*\*/ && /(✅|❌|[Dd]one|[Cc]ancel)/ { closed = 1 }
    END { keep() }' TASK_TRACKER.md 2>/dev/null \
    | jq -R . | jq -sc .
}

# The line of qa/test-cases.md on which a case starts, or nothing when it has no such case.
case_line() {
  [ -f qa/test-cases.md ] || return 0
  awk -v wanted="$1" "$AWK_CASE"'case_id() == wanted { print NR; exit }' qa/test-cases.md
}

# How a row of a JUnit report answers to a test a case names, as jq: the same
# id, or its end after a dot (the package left out) — also with the parameters
# of a parameterized row (shows42(int)[1], shows42[0]) left out.
JQ_HIT='def base: sub("(\\([^()]*\\))?(\\[[^\\[\\]]*\\])*$"; "");
def hit($id): . == $id or endswith("." + $id) or (base | . == $id or endswith("." + $id));
'

# The id of a test without what a report adds to the name of a parameterized one: plain, of
# shows42(int)[1], is shows42. Brackets after a space are of the name itself.
# shellcheck disable=SC2016
JQ_PLAIN='def plain:
  sub("(?<last>[^ ])(\\([^()]*\\))?(\\[[^\\[\\]]*\\])*$"; .last);
'

# The end-to-end tests named in qa/test-cases.md, one per line; with a case id,
# only that case's.
case_tests() {
  case_marks \
    | awk -F'\t' -v wanted="${1:-}" '$2 != "" && (wanted == "" || $1 == wanted) { print $2 }'
}

# The lines of case_marks on stdin as a JSON array of {case, test}, each mark once and
# in order. A run of the end-to-end tests records the marks it was checked against
# this way; land.sh reads the file now the same way and compares.
marks_json() {
  awk -F'\t' '$2 != ""' | jq -R 'split("\t") | {case: .[0], test: .[1]}' | jq -sc 'unique'
}

# Where these standards are. A plain copy of them inside a project, rather than
# a submodule, is searched like any other folder, and its examples are no skips.
STANDARDS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd -P)"

# The end-to-end tests skipped for a task, one `T-nnn: TC-id` TAB file per line:
# the reason of the skip names the task the defect belongs to and the case it
# breaks, quoted or not, with more words after it or none, and a task of several
# ids as T-016+T-004 — @Ignore("T-017: TC-009"), XCTSkip("T-017: TC-009"),
# skip(reason='T-017: TC-009 Android shows filesDir'). Markdown, `.review/` and
# the standards are left out: a plan, a report or an example that names a skip
# is not one. Exits 1 when there is none, and above 1 when the search failed.
skip_tags() {
  local root outside=()
  root="$(pwd -P)"
  case "$STANDARDS_DIR" in "$root"/*) outside=(":(exclude)${STANDARDS_DIR#"$root"/}") ;; esac
  git grep -z -I -o --untracked -E 'T-[0-9]+(\+T-[0-9]+)*:[[:space:]]*'"$CASE_ID_RE" \
      -- . ':(exclude)*.md' ':(exclude).review' ${outside[@]+"${outside[@]}"} \
    | tr '\0' '\t' \
    | awk -F'\t' '{ tag = $2; sub(/:[ \t]*/, ": ", tag); print tag "\t" $1 }' | sort -u
}

# Whether a test is skipped for a case with a tag that sits on it: a tag of the
# case in a file that also names the test. A tag anywhere else — a note, a
# comment on another test — skips nothing.
skip_tag_on() {
  local tags="$1" case_id="$2" test_id="$3" file
  while IFS= read -r file; do
    [ -n "$file" ] && grep -qF -- "${test_id##*.}" "$file" 2>/dev/null && return 0
  done < <(printf '%s\n' "$tags" \
             | awk -F'\t' -v wanted="$case_id" '$1 ~ (": " wanted "$") { print $2 }')
  return 1
}

# The files of the end-to-end harness — `.review/e2e.sh` and any
# `.review/e2e-*` it calls — one `<blob> <path>` per line, each as git stores
# it: a symbolic link as its target's name. e2e-gate.sh records them before the
# run; land.sh compares them with the harness at landing.
harness_blobs() {
  local file
  for file in .review/e2e.sh .review/e2e-*; do
    if [ -L "$file" ]; then
      printf '%s %s\n' "$(printf '%s' "$(readlink "$file")" | git hash-object --stdin)" "$file"
    elif [ -f "$file" ]; then
      printf '%s %s\n' "$(git hash-object -- "$file")" "$file"
    fi
  done | sort
}

# Whether the harness can run chosen tests: it names E2E_TESTS outside of its comments.
harness_takes_tests() {
  # -a: a binary file beside the scripts hides none of their lines.
  { cat .review/e2e.sh .review/e2e-* 2>/dev/null || true; } | LC_ALL=C grep -av '^[[:space:]]*#' \
    | LC_ALL=C grep -a E2E_TESTS >/dev/null
}

# What the project lacks for a change to be tested on its area alone, one task a line; nothing
# where it lacks nothing. A harness that can never run chosen tests says so and why in a line
# `# E2E_TESTS cannot: <why>`: every change then runs the whole set.
area_lacks() {
  [ -f .review/e2e.sh ] && ! grep -q '^# E2E_TESTS cannot: ' .review/e2e.sh || return 0
  harness_takes_tests || echo "let .review/e2e.sh run the tests that E2E_TESTS names, on every"\
" platform of the project, as its template in templates/review/project/ says"
  [ -n "$(case_words)" ] || echo "write into qa/test-cases.md, in the form of templates/qa/, the"\
" cases that the end-to-end tests check"
}

# The paths on stdin that one of <globs>, apart by blanks, matches.
inside_globs() {
  local file pattern
  local -a patterns=()
  read -r -a patterns <<<"$1"
  while IFS= read -r file; do
    for pattern in ${patterns[@]+"${patterns[@]}"}; do
      # shellcheck disable=SC2053
      if [[ "$file" == $pattern ]]; then printf '%s\n' "$file"; break; fi
    done
  done
}

# The folder that every copy of the repository shares: one made for a task is removed after it.
shared_records() { printf '%s/coding-standards' "$(git rev-parse --git-common-dir)"; }

# A pass of the whole set of end-to-end tests is remembered in the repository, for every copy
# of it: the tree it ran on as refs/e2e/whole/<time>, the newest 20, and its record as
# whole-set.json of shared_records, which says what tests there are. whole_set_passed <run>.
whole_set_passed() {
  local tree runs
  tree="$(work_tree_id)" && runs="$(shared_records)" && mkdir -p "$runs" \
    && cp "$1/e2e.json" "$runs/whole-set.json" \
    && git update-ref "refs/e2e/whole/$(date +%s)-$$" "$tree" || {
      echo "   the pass of the whole set could not be remembered: the next task runs it again" >&2
      return 0
    }
  git for-each-ref --sort=-refname --format='%(refname)' refs/e2e/whole | tail -n +21 \
    | while IFS= read -r tree; do git update-ref -d "$tree"; done
}

# Git separates records with NUL. Only the first two tabs delimit fields.
app_lines() {
  local row file pattern weight add del lines=0
  local LC_ALL="${LC_ALL:-}" locale="${LC_ALL:-}"
  local -a paths=() risks=()
  read -r -a paths <<<"$1"
  read -r -a risks <<<"$2"
  while IFS= read -r -d '' row; do
    [ "$LC_ALL" = "$locale" ] || LC_ALL="$locale"
    [[ "$row" == $'-\t-\t'* ]] && continue
    if ! [[ "$row" =~ ^([0-9]+)$'\t'([0-9]+)$'\t'(.+)$ ]]; then
      # Git permits paths outside the active locale. Only retry this record as bytes.
      LC_ALL=C
      [[ "$row" =~ ^([0-9]+)$'\t'([0-9]+)$'\t'(.+)$ ]] || return 1
    fi
    add="${BASH_REMATCH[1]}"; del="${BASH_REMATCH[2]}"; file="${BASH_REMATCH[3]}"
    # Only the separator before the path can mark its root.
    [[ $'\t'"${file//$'\t'/ }" =~ $NO_APP_CODE ]] && continue
    for pattern in ${paths[@]+"${paths[@]}"}; do
      # shellcheck disable=SC2053
      [[ "$file" == $pattern ]] || continue
      weight=1
      for pattern in ${risks[@]+"${risks[@]}"}; do
        # shellcheck disable=SC2053
        if [[ "$file" == $pattern ]]; then weight=10; break; fi
      done
      lines=$((lines + (add + del) * weight))
      break
    done
  done
  [ -z "$row" ] || return 1
  printf '%s\n' "$lines"
}


# The end-to-end tests a task runs before its merge: those of its area, or the whole set
# where much has changed since a whole set passed — in the tasks merged since and in this one
# together, so that no small changes add up unseen. e2e_extent <land.conf> <tree of the work>
# prints {extent: area | whole, why, lines, after, estimate, second}: `lines`, the changed lines
# of the app since the nearest such tree, tests, texts and data left out, one of RISK_PATHS
# counted as ten; the rest, the settings it was decided by, for times.sh to compare.
e2e_extent() {
  local config="$1" tree="$2" after paths risk refs ref lines best="" harness="" why=""
  after="$(read_conf "$config" WHOLE_SET_AFTER 2000)"
  case "$after" in ""|*[!0-9]*)
    echo "WHOLE_SET_AFTER in $config must be a whole number of lines, not '$after'" >&2
    return 1 ;;
  esac
  paths="$(read_conf "$config" E2E_PATHS "")"
  risk="$(read_conf "$config" RISK_PATHS "")"
  if ! refs="$(git for-each-ref --format='%(objectname)' refs/e2e/whole)"; then
    why="cannot read the saved snapshots"
  fi
  while IFS= read -r ref && [ -n "$ref" ]; do
    if ! lines="$(set -o pipefail
        git diff --numstat --no-renames -z "$ref" "$tree" -- | app_lines "${paths:-*}" "$risk")"; then
      why="cannot compare the saved snapshots"
      best=""
      break
    fi
    [ -z "$best" ] || [ "$lines" -le "$best" ] || continue
    best="$lines"
    harness=""
    git diff --quiet "$ref" "$tree" -- "${HARNESS[@]}" || {
      if [ "$?" -eq 1 ]; then
        harness=changed
      else
        why="cannot compare the test harness"
        best=""
        break
      fi
    }
  done <<<"$refs"
  if [ -n "$why" ]; then : # Preserve snapshot errors even without a usable harness.
  elif ! harness_takes_tests; then why="the harness cannot run chosen tests"
  elif [ -z "$(case_words)" ]; then why="qa/test-cases.md has no case to name an area by"
  elif [ -z "$best" ]; then why="no whole set has passed yet"
  elif [ -n "$harness" ]; then why=".review/e2e.sh changed since the last one"
  elif [ "$best" -ge "$after" ]; then why="$best lines of the app changed since the last one"
  fi
  jq -nc --arg why "$why" --argjson lines "${best:-null}" --argjson after "$after" \
    --arg estimate "$(read_conf "$config" AREA_ESTIMATE plain)" \
    --arg second "$(read_conf "$config" AREA_SECOND no)" \
    '{extent: (if $why == "" then "area" else "whole" end), why: $why, lines: $lines,
      after: $after, estimate: $estimate, second: $second}'
}
# Binary files, and the paths whose lines are no code of the app.
NO_APP_CODE=$'^-\t|\t(CodingStandards|\\.review/|\\.claude/|\\.agents/|qa/|docs/)'
NO_APP_CODE="$NO_APP_CODE"$'|[\t/]([a-z]+Test|[A-Za-z]*Tests|test|tests|e2e)/'
NO_APP_CODE="$NO_APP_CODE"$'|(Test|Tests|E2E|[._-]test|[._-]spec)\\.[a-z]+$|[\t/]test_[^/]*$|\\.(md|txt|json|jsonl|lock|pbxproj)$'

# What the task file must name before the work is checked: `affects`, the cases of
# qa/test-cases.md the change reaches. The tests of those cases are its area, and the whole
# set shows afterwards what the estimate missed. affects_named <land.conf> <task-file> fails
# and says what to do where it is not there or names no case of the file.
affects_named() {
  local cases unknown
  cases="$(case_words | cut -f1 | jq -R . | jq -sc .)" || return 1
  [ "$cases" != '[]' ] || return 0
  unknown="$(jq -r --argjson cases "$cases" '
    if (.affects | type) != "array" then "-" else .affects - $cases | join(" ") end' "$2")" \
    || return 1
  [ -n "$unknown" ] || return 0
  if [ "$unknown" = - ]; then echo "NO AREA — $2 does not say which cases the change reaches."
  else echo "NO AREA — affects of $2 names no case of qa/test-cases.md: $unknown"; fi
  if [ "$(read_conf "$1" AREA_ESTIMATE plain)" = careful ]; then
    turn loop "write into its \`affects\` the ids of the cases of qa/test-cases.md the change "\
"may affect anywhere, in doubt too; then run this again"
  else
    turn loop "write into its \`affects\` the ids of the cases of qa/test-cases.md whose steps "\
"run through what changed, not those that could break only in theory; then run this again"
  fi
  return 1
}

# One line for each run of the end-to-end tests of a task, in area.jsonl of shared_records, for
# times.sh: the extent and its settings, how long the tests ran, and of a red whole set the
# tests outside the area (`missed`). area_noted <run> <task> <seconds> <affects> <added>.
area_noted() {
  local record="$1/e2e.json" asked
  asked=null
  [ ! -d "$1/area" ] || asked="$(cat "$1"/area/tests.* 2>/dev/null | jq -R . | jq -sc unique)"
  jq -c --arg task "$2" --argjson seconds "$3" --argjson affects "$4" --argjson added "$5" \
    --argjson asked "$asked" "$JQ_HIT$JQ_PLAIN"'
    select(.kept == null and .extent != null and (.status == "pass" or .status == "red"))
    | (if .extent.extent == "area" or $asked == null then [] else
         [.results // {} | to_entries[] | .key as $platform | .value.failed[]?
          | select(plain as $id | any($asked[]; . as $test | $id | hit($test)) | not)
          | {platform: $platform, test: .}] | unique end) as $misses
    | .extent + {time: (.time | floor), task: $task, status, seconds: ($seconds - (.waited // 0)),
        tests: ([.results[]? | .passed, .failed | length] | add // 0),
        cases: ($affects | length), added: ($added | length),
        missed: ($misses | map(.test) | unique), missedByPlatform: $misses}' "$record" \
    2>/dev/null >>"$(mkdir -p "$(shared_records)" && shared_records)/area.jsonl" \
    || echo "   the area of $2 could not be noted for times.sh" >&2
}

# Whether a change reaches the app: change_reaches_app <land.conf> <diff-from> is 0 when it
# does. E2E_PATHS of land.conf names, once for the project, the paths the end-to-end tests
# depend on — globs as a task's scope has them, apart by blanks. A change reaches the app
# when a file it changes since <diff-from>, or a new file, matches one of them, or is the
# harness. A file that moved counts under both of its names, and a submodule under the
# glob of what is inside it. With no E2E_PATHS every change reaches it, and so it does
# while one of the globs matches no file of the project: a path written wrong would
# otherwise be a change the tests never see, with nothing said. autotests.sh runs no
# end-to-end test for a change that does not reach the app (e2e-gate.sh unreached).
change_reaches_app() {
  local paths files tracked file pattern
  local -a patterns=()
  paths="$(read_conf "$1" E2E_PATHS "")"
  [ -n "$paths" ] || return 0
  # read -a splits at the blanks and expands no glob against the files here.
  read -r -a patterns <<<"$paths"
  # What git cannot list reaches the app: the tests run rather than be skipped.
  tracked="$(git ls-files -z | tr '\0' '\n')" || return 0
  for pattern in "${patterns[@]}"; do
    while IFS= read -r file; do
      # shellcheck disable=SC2053
      [[ "$file" != $pattern ]] && [[ "$file/" != $pattern ]] || continue 2
    done <<<"$tracked"
    echo "   E2E_PATHS of $1: $pattern matches no file of the project — every change runs the"\
" end-to-end tests until it does" >&2
    return 0
  done
  files="$(changed_names "$2")" || return 0
  files="$files"$'\n'"$(new_names)" || return 0
  while IFS= read -r file; do
    [ -n "$file" ] || continue
    ! is_harness "$file" || return 0
    for pattern in "${patterns[@]}"; do
      # shellcheck disable=SC2053
      [[ "$file" != $pattern ]] && [[ "$file/" != $pattern ]] || return 0
    done
  done <<<"$files"
  return 1
}

# All that the end-to-end tests may depend on, as a digest: tested_fingerprint <land.conf>.
# It is the content of every file outside .review/ but the documents: a file *.md that no
# glob of E2E_PATHS matches. So a test, a build file or a script that E2E_PATHS forgets
# counts, and while the digest stays, a run of the tests would run what ran. Without
# E2E_PATHS, or while one of its globs matches no file, no *.md is known to be a document, and
# all of them count. A file git ignores counts where it stands alone, as a local setting
# does, and so does a file git was told not to look at (--assume-unchanged, --skip-worktree);
# a folder of ignored files is build output and does not. Ends with 1, and prints nothing,
# where that cannot be said: a submodule with work not committed, or files git cannot read.
tested_fingerprint() {
  local paths scratch file pattern documents=true
  local -a patterns=()
  paths="$(read_conf "$1" E2E_PATHS "")"
  read -r -a patterns <<<"$paths"
  scratch="$(mktemp -d)" || return 1
  cp -p "$(git rev-parse --git-path index)" "$scratch/index" 2>/dev/null
  GIT_INDEX_FILE="$scratch/index" git add -A -- . ':(exclude).review' 2>/dev/null \
    && GIT_INDEX_FILE="$scratch/index" git ls-files -z -- . ':(exclude).review' \
      >"$scratch/files" \
    && GIT_INDEX_FILE="$scratch/index" git ls-files -s -z -- . ':(exclude).review' \
      >"$scratch/entries" || { rm -rf "$scratch"; return 1; }
  while IFS= read -r -d '' file; do
    case "$file" in
      160000\ *)
        file="${file#*$'\t'}"
        [ ! -e "$file/.git" ] || [ -z "$(git -C "$file" status --porcelain 2>&1)" ] \
          || { rm -rf "$scratch"; return 1; } ;;
    esac
  done <"$scratch/entries"
  [ "${#patterns[@]}" -gt 0 ] || documents=false
  for pattern in ${patterns[@]+"${patterns[@]}"}; do
    while IFS= read -r -d '' file; do
      # shellcheck disable=SC2053
      [[ "$file" != $pattern ]] && [[ "$file/" != $pattern ]] || continue 2
    done <"$scratch/files"
    documents=false
  done
  if [ "$documents" = true ]; then
    while IFS= read -r -d '' file; do
      case "$file" in *.md) ;; *) continue ;; esac
      for pattern in "${patterns[@]}"; do
        # shellcheck disable=SC2053
        [[ "$file" != $pattern ]] || continue 2
      done
      printf '%s\0' "$file"
    done <"$scratch/files" >"$scratch/documents"
    GIT_INDEX_FILE="$scratch/index" git update-index -z --force-remove --stdin \
      <"$scratch/documents" 2>/dev/null || { rm -rf "$scratch"; return 1; }
  fi
  {
    printf '%s\n' "$paths"
    GIT_INDEX_FILE="$scratch/index" git ls-files -s -z -- . ':(exclude).review'
    {
      git ls-files -v -z -- . ':(exclude).review' | while IFS= read -r -d '' file; do
        case "$file" in [[:lower:]S]\ *) printf '%s\0' "${file#??}" ;; esac
      done
      git ls-files -o -i --exclude-standard --directory -z -- . ':(exclude).review'
    } | while IFS= read -r -d '' file; do
          case "$file" in */ | .DS_Store | */.DS_Store) continue ;; esac
          printf '%s %s\0' "$(git hash-object --no-filters -- "$file" 2>/dev/null)" "$file"
        done
  } | sha256_stdin
  rm -rf "$scratch"
}

# The paths on stdin that no glob of the task's scope matches. In bash pattern matching `*`
# also matches `/`, so `src/*` covers nested paths — write scopes accordingly.
outside_scope() {
  local task_file="$1" patterns=() pattern file matched
  # Built with a read loop rather than mapfile: macOS still ships bash 3.2.
  while IFS= read -r pattern; do
    [ -z "$pattern" ] || patterns+=("$pattern")
  done < <(jq -r '.scope[]?' "$task_file")
  while IFS= read -r file; do
    [ -n "$file" ] || continue
    matched=0
    for pattern in ${patterns[@]+"${patterns[@]}"}; do
      # shellcheck disable=SC2053
      if [[ "$file" == $pattern ]]; then matched=1; break; fi
    done
    [ "$matched" -eq 1 ] || printf '%s\n' "$file"
  done
}

# The files that land with a task and that its scope need not name: the loop's own, its records,
# the end-to-end harness, and the removal of a file the standards retired. The landing picks them by
# this list and the merge lets them in by it: a kind added here is added to both.
lands_beside_scope() {
  local retired
  ! is_loop_file "$1" && ! is_harness "$1" && ! is_record "$1" || return 0
  for retired in "${RETIRED[@]}"; do
    [ "$1" != "$retired" ] || [ -e "$1" ] || [ -L "$1" ] || return 0
  done
  return 1
}

# What the commits since <merge-base> change that neither the task's scope nor a landing let in,
# one a line: pull_request_outside_scope <merge-base> <task-file>. What land.sh commits beside the
# scope passes here too, or a landed task could never be merged: the loop's own files, the harness,
# the records, the removal of what no script reads, and a setting that every commit which changed
# it left as an update of the standards carried it.
pull_request_outside_scope() {
  local merge_base="$1" task_file="$2" file commit
  changed_names "$merge_base" HEAD | while IFS= read -r file; do
        lands_beside_scope "$file" || printf '%s\n' "$file"
      done | outside_scope "$task_file" | while IFS= read -r file; do
        while IFS= read -r commit; do
          [ -n "$commit" ] && grep -qxF -- "$file" <<<"$(carried_settings "$commit")" \
            || { printf '%s\n' "$file"; break; }
        done <<<"$(git rev-list --no-merges "$merge_base..HEAD" -- "$file")"
      done
}

# Keep each file a separate JSON stream. One unfinished record must never absorb
# the next. Split a failed batch before emitting anything from it.
run_batch() {
  local id="$1" kind="$2" after="$3" rows half file filter
  local -a inputs=()
  shift 3
  for file in "$@"; do inputs+=(--slurpfile "$file" "$file"); done
  filter="$JQ_LANDED_SINCE"'
    $ARGS.named | del(.id,.kind,.after) | to_entries[] | .key as $file |
    if $kind != "review" and (.value | length) > 1 and
       all(.value[]; type == "object" and (.kind == null or .kind == "review") and
           has("task") and (.task == null or (.task | type) == "string") and
           ($kind == "autotests" or (.task // "") != $id))
    then empty
    elif $kind == "autotests" and ((.value | length) != 1 or (.value[0] | type) != "object")
    then error("invalid record")
    elif $kind == "history" then
      if (.value | length) != 1 or (.value[0] | type) != "object" then error("invalid record")
      else .value[0] | select(.task == $id and landed_since($after)) | $file end
    else
      .value[] | select(if $kind == "review" then .task == $id and .kind != "autotests"
                        else .kind == "autotests" and (.task // "") == $id end)
      | if $kind == "autotests" and (.time | type) != "number"
        then error("missing autotest time") else . end
      | {time: (.time // 0), run: ($file | rtrimstr("/meta.json"))}
    end'
  if rows="$(jq -cnr --arg id "$id" --arg kind "$kind" --argjson after "$after"       "${inputs[@]}" "$filter" 2>/dev/null)"; then
    [ -z "$rows" ] || printf '%s\n' "$rows"
  elif [ "$#" -gt 1 ]; then
    half=$(($# / 2))
    if [ "$kind" = review ]; then
      run_batch "$id" "$kind" "$after" "${@:1:half}"
    else
      run_batch "$id" "$kind" "$after" "${@:1:half}" || return 1
    fi
    run_batch "$id" "$kind" "$after" "${@:half+1}"
  elif [ "$kind" != review ]; then
    unreadable_meta "$1"
    return 1
  else
    # Preserve complete documents preceding a damaged one in a legacy stream.
    jq -c --arg id "$id" --arg kind "$kind" --arg file "$1" '
      select(if $kind == "review" then .task == $id and .kind != "autotests"
             else .kind == "autotests" and (.task // "") == $id end)
      | {time: (.time // 0), run: ($file | rtrimstr("/meta.json"))}' "$1" 2>/dev/null
  fi
}

# The review runs of a task, oldest first by the time each records, one folder per line. A
# folder of a landing (land-*), of /qa (qa-*) or of the autotests is no review run. One made before
# the autotests were apart from the review (no `kind`) is, whatever ended it.
selected_runs() {
  local meta last=no status=0
  local -a batch=()
  {
    for meta in .review/runs/*/meta.json; do
      last=no
      [ -f "$meta" ] || continue
      case "$meta" in .review/runs/land-*|.review/runs/qa-*) continue ;; esac
      if [ "${#batch[@]}" -eq 128 ]; then
        if [ "$2" = review ]; then
          run_batch "$1" "$2" 0 "${batch[@]}"
        else
          run_batch "$1" "$2" 0 "${batch[@]}" || return 1
        fi
        batch=()
      fi
      last=yes
      batch+=("$meta")
    done
    if [ "${#batch[@]}" -gt 0 ]; then
      run_batch "$1" "$2" 0 "${batch[@]}"
      status=$?
    fi
    if [ "$2" = autotests ] || [ "$last" = yes ]; then return "$status"; fi
  }
}

review_runs_of() {
  selected_runs "$1" review | jq -sr 'sort_by(.time) | .[].run'
}

autotests_run_of() {
  local rows
  rows="$(selected_runs "$1" autotests)" || return 1
  printf '%s\n' "$rows" | jq -sr 'sort_by(.time) | last | .run // empty'
}

# Only a single readable gate object can support a green result. An advisory
# failure is allowed. A project with no configured gates writes an empty object.
green_gate_report() {
  [ -f "$1" ] && [ -r "$1" ] && jq -se '
    length == 1 and (.[0] | type == "object" and all(.[];
      type == "object" and (.status == "pass" or
        (.status == "fail" and .blocking == false))))' "$1" >/dev/null 2>&1
}

# Why the autotests do not stand for the work as it is, in words; nothing where they do:
# autotests_lack <run> <task-file> <from>, <from> the commit the change starts at. They stand for
# the same work, task, start of the change, gates.sh and E2E_PATHS, where they ended green, on
# every platform the tree ships, through the harness as it is, with every mark of
# qa/test-cases.md there is (run_e2e_passed).
autotests_lack() {
  local run="$1" lack
  [ -n "$run" ] || { echo "they have not run yet"; return 0; }
  lack="$(jq -r --arg fingerprint "$(tree_fingerprint)" --arg task "$2" --arg from "$3" \
    --arg script "$(git hash-object .review/gates.sh 2>/dev/null)" \
    --arg paths "$(read_conf .review/land.conf E2E_PATHS "")" --arg ending "$(run_result "$run")" '
    if .tree_fingerprint != $fingerprint then "the work has changed since they ran"
    elif (.task_file // "") != $task then "they ran for another task file, \(.task_file)"
    elif (.diff_from // "") != $from then "they ran on a change that starts at another commit"
    elif .end != "passed" and .end != "e2e-red" then $ending
    elif .gates.script != $script then ".review/gates.sh has changed since they ran"
    elif .paths != $paths then "E2E_PATHS of .review/land.conf has changed since they ran"
    else "" end' "$run/meta.json" 2>/dev/null)" || lack="their record cannot be read"
  if [ -z "$lack" ] && ! green_gate_report "$run/gates.json"; then
    lack="$run/gates.json is missing, damaged or not green"
  fi
  if [ -z "$lack" ] && json_holds '.end=="e2e-red"' "$run/meta.json"; then
    e2e_transfers "$run" >/dev/null || lack="$(run_result "$run")"
  fi
  [ -n "$lack" ] || lack="$(why_not run_e2e_passed "$run" "$(tree_fingerprint)")"
  [ -z "$lack" ] || printf '%s (%s)\n' "$lack" "$(basename "$run")"
}

# What a check that refuses says, as words: why_not <check> <arguments>. Nothing where it holds.
why_not() {
  local reason status
  reason="$( ( refuse() { printf '%s' "$2"; exit 3; }; "$@" ) 2>/dev/null )"
  status=$?
  case "$status" in
    0) ;;
    3) printf '%s' "$reason" ;;
    *) printf 'could not be checked (exit %s)' "$status" ;;
  esac
}

# The report of the project's checks where they are green on this very work, nothing otherwise:
# Buffer a complete batch. A partial result cannot authorize reuse, even if a
# caller captures stdout without checking the status of the pipeline.
gate_reports() {
  local work="$1" from="$2" script="$3" record
  local -a inputs=()
  shift 3
  for record in "$@"; do inputs+=(--slurpfile "$record" "$record"); done
  jq -cn --arg work "$work" --arg from "$from" --arg script "$script" "${inputs[@]}" '
    $ARGS.named | del(.work,.from,.script) | to_entries[] | .key as $file |
    if (.value | length) > 1 and ($file | endswith("/meta.json")) and
       all(.value[]; type == "object" and (.kind == null or .kind == "review") and
           has("task") and (.task == null or (.task | type) == "string") and
           (.kind == "review" or (.tree_fingerprint // .work) != $work or .diff_from != $from))
    then empty
    elif (.value | length) != 1 or (.value[0] | type) != "object" then error($file)
    else .value[0] end |
    select(($file | endswith("/landing.json")) or .kind == null or .kind == "autotests") |
    select((.tree_fingerprint // .work) == $work and .diff_from == $from
           and .gates != null) |
    if (.gates | type) != "object" or (.gates.script | type) != "string"
       or .gates.script == "" then error($file)
    elif .gates.script != $script then empty
    elif (.time | type) != "number" or (.gates.passed | type) != "boolean"
    then error($file) else
      {time, passed: .gates.passed, report: ($file | sub("[^/]+$"; "gates.json"))}
    end'
}

gate_history() {
  local record script="$3"
  local -a batch=()
  for record in .review/runs/*/meta.json .review/runs/land-*/landing.json; do
    case "$record" in .review/runs/qa-*/meta.json|.review/runs/land-*/meta.json) continue ;; esac
    [ -f "$record" ] || continue
    batch+=("$record")
    if [ "${#batch[@]}" -eq 128 ]; then
      gate_reports "$1" "$2" "$script" "${batch[@]}" || exit 1
      batch=()
    fi
  done
  if [ "${#batch[@]}" -gt 0 ]; then
    gate_reports "$1" "$2" "$script" "${batch[@]}" || exit 1
  fi
}

# gates_passed_on <fingerprint> <from>. An uncertain history requires fresh gates.
gates_passed_on() {
  local script rows latest report
  script="$(git hash-object .review/gates.sh 2>/dev/null)" || return 0
  [ -n "$script" ] || return 0
  rows="$(gate_history "$1" "$2" "$script")" || return 0
  # Choose by metadata first. A lost report must never expose an older pass.
  latest="$(printf '%s\n' "$rows" | jq -sr 'sort_by(.time) | last | objects |
    (if .passed then "+" else "-" end) + .report')" || return 0
  [ -n "$latest" ] || return 0
  report="${latest#?}"
  if ! green_gate_report "$report"; then
    printf '%s is missing, damaged or not green; running fresh gates\n' "$report" >&2
  elif [ "${latest:0:1}" = + ]; then
    printf '%s\n' "$report"
  fi
}

# The review runs of a task made on a pull request, oldest first: those whose meta.json names
# it. A run of --dry-run, or of another level, names none, and never stands for a review on
# the pull request.
review_runs_on() {
  local run
  review_runs_of "$1" | while IFS= read -r run; do
    if jq -e --arg url "$2" '.pr_url == $url' "$run/meta.json" >/dev/null 2>&1; then
      printf '%s\n' "$run"
    fi
  done
}

# The tries of a run's end-to-end tests, oldest first, one e2e.json a line: the run's own,
# then each repeat. A run on work whose checks are green and whose tests have not passed
# repeats only the tests (autotests.sh), each time into a folder of its own beside the run's
# files, <run>/e2e-again/<n>, numbered from 1, and never rewrites the run's own e2e.json:
# the landing's condition on a /qa failure reads each try as a record of its own
# (qa_failures_proven).
# run_e2e_record <run> is the newest try, what the tests came to; with none it names the
# run's own e2e.json, which is then not there.
run_e2e_tries() {
  local number
  [ ! -f "$1/e2e.json" ] || printf '%s\n' "$1/e2e.json"
  [ -d "$1/e2e-again" ] || return 0
  for number in $(ls "$1/e2e-again" | grep -E '^[0-9]+$' | sort -n); do
    [ ! -f "$1/e2e-again/$number/e2e.json" ] || printf '%s\n' "$1/e2e-again/$number/e2e.json"
  done
}
run_e2e_record() {
  local newest
  newest="$(run_e2e_tries "$1" | tail -1)"
  printf '%s' "${newest:-$1/e2e.json}"
}

try_of_work() {
  local record="$1" filter="$2" passed=false; shift 2
  case "$record" in
    */chosen/e2e.json) json_holds '.chosen == true' "${record%/chosen/*}/e2e.json" || passed=true ;;
  esac
  jq -c --argjson passed "$passed" "$@" \
    "$filter"' | if $passed then .status = "chosen" else . end' "$record" 2>/dev/null
}

# Every try of a run's end-to-end tests, and before them those that earlier runs of the task
# made on the same work, as a JSON array in the order they ran, each {own, time, status,
# reasons, results}: `own` is a try of this run, its tests chosen to run first among them.
# The records say the order, by their own time: a copied folder keeps it. Tests chosen to run first
# that let the rest run were not red, whatever else the report of their run held.
tries_on_work() {
  local own first task work record
  own="$([ ! -f "$1/chosen/e2e.json" ] || echo "$1/chosen/e2e.json"; run_e2e_tries "$1")"
  first="$(printf '%s\n' "$own" | tail -1)"
  [ -n "$first" ] || { echo '[]'; return 0; }
  task="$(jq -r '.task | strings' "$first" 2>/dev/null)"
  work="$(jq -r '.fingerprint | strings' "$first" 2>/dev/null)"
  { printf '%s\n' "$own" | while IFS= read -r record; do
      try_of_work "$record" '. + {own: true}' || echo '{"own": true}'
    done
    [ -z "$task" ] || [ -z "$work" ] || grep -lF -- "$work" "${1%/*}"/*/e2e.json \
        "${1%/*}"/*/chosen/e2e.json "${1%/*}"/*/e2e-again/*/e2e.json 2>/dev/null \
      | while IFS= read -r record; do
          case "$record" in "$1"/*) continue ;; esac
          try_of_work "$record" 'select(.task == $task and .fingerprint == $work) | .own = false' \
            --arg task "$task" --arg work "$work"
        done
    :
  } | jq -sc '([.[] | select(.own) | .time | numbers] | min) as $began
    | (map(select((.own | not) and $began != null and ((.time | numbers) // $began) < $began))
       | sort_by(.time)) + map(select(.own))
    | map({own, time, status, reasons, results: ((.results | objects) // {})})'
}
# A flaky end-to-end test, by these records alone: it passed in a try of this run, and in the
# last try before that one that ran it, on the same platform and the same work, it failed.
# run_flaky_tests <run> prints them, one {platform, test} a line. flaky_noted <run> <task-id>
# <list> writes those the list has not for this run into the project's list of such tests,
# one line a test — {time, task, run, platform, test} — and prints each line it wrote with
# the count on that platform and the currently verified repair tasks. A missing
# case or unavailable tracker leaves owners empty. Never persist that lookup.
# The list is a record of
# the loop (RECORDS): no test passes or fails by it, only the words beside a red one are read
# from it (red_beside_list). A line of it that is no record is passed over. What it writes
# first goes beside the list under this script's own number, so that two runs at once write
# each its own.
run_flaky_tests() {
  local tries
  tries="$(tries_on_work "$1")" || return 1
  printf '%s' "$tries" | jq -c '
    def ran($platform; $how): (.results[$platform] | objects | .[$how] | arrays) // [];
    . as $tries
    | [range(0; length) as $later | select($tries[$later].own)
       | $tries[$later].results | keys_unsorted[] as $platform
       | ($tries[$later] | ran($platform; "passed"))[] as $test
       | ([$tries[:$later][]
           | if ran($platform; "failed") | any(. == $test) then "failed"
             elif ran($platform; "passed") | any(. == $test) then "passed" else empty end] | last)
       | select(. == "failed") | {platform: $platform, test: $test}]
    | unique[]'
}
flaky_noted() {
  local run="$1" task="$2" list="$3" found named
  found="$(run_flaky_tests "$run" | jq -sc .)" || return 1
  [ "$found" != '[]' ] || return 0
  mkdir -p "$(dirname "$list")" || return 1
  [ -f "$list" ] || : >"$list" || return 1
  [ -z "$(tail -c 1 "$list")" ] || echo >>"$list" || return 1
  jq -cn --argjson found "$found" --arg task "$task" --arg run "$(basename "$run")" \
    --slurpfile noted <(jq -Rc 'fromjson? | objects' "$list" 2>/dev/null) '
    $found[] | . as $flaky
    | select(all($noted[];
                 .run != $run or .platform != $flaky.platform or .test != $flaky.test))
    | {time: (now | todate), task: (if $task == "" then null else $task end), run: $run}
      + $flaky' >"$list.$$" || { rm -f "$list.$$"; return 1; }
  cat "$list.$$" >>"$list" || { rm -f "$list.$$"; return 1; }
  ( set -o pipefail
    jq -c --slurpfile noted <(jq -Rc 'fromjson? | objects' "$list" 2>/dev/null) '
    . as $flaky
    | . + {times: ([$noted[] | select(.platform == $flaky.platform and .test == $flaky.test)]
                   | length)}' "$list.$$" | flaky_owners )
  named=$?
  rm -f "$list.$$"
  return "$named"
}

# The task in a historical record ran the test. Only a current case link can
# say who takes its defect. Resolve again on each read, including old records.
flaky_owners() {
  local open tasks marks
  open="$(tracker_tasks open)" || open='[]'
  tasks="$(case_tasks | jq -Rsc 'split("\n") | map(select(length>0) | split("\t"))')" ||
    tasks='[]'
  marks="$(case_marks current | marks_json)" || marks='[]'
  jq -c --argjson open "$open" --argjson tasks "$tasks" --argjson marks "$marks" "$JQ_HIT"'
    . as $row
    | [$marks[] | select(.test as $id | $row.test | hit($id))] as $matches
    | ($matches | map(.test | length) | max) as $specific
    | .owners = ([$matches[] as $mark | select(($mark.test | length) == $specific)
                   | $tasks[] | select(.[0] == $mark.case) | .[1]
                   | select(. as $id | $open | index($id) != null)] | unique)'
}

flaky_history() {
  jq -Rc 'fromjson? | objects
      | select([.test,.platform,.time,.run] | all(type == "string" and length > 0))' "$1" 2>/dev/null \
    | flaky_owners
}

JQ_FLAKY_TASK='def ownership:
  if (.owners | length) == 0 then
    "no verified open task; link the test case to its open tracker task (— task: T-nnn)"
  else "open: " + (.owners | join(", ")) end;
'

# What the list says of the tests that are red in the newest try of <run>: red_beside_list
# <run> <list> prints a line for each that is on it. It fails unless running the same work
# again is the next step: nothing but failed tests is red, each is on the list, and the work
# was red for the first time.
red_beside_list() {
  local known said tries
  tries="$(tries_on_work "$1")" || return 1
  known="$(flaky_history "$2" | jq -sc 'group_by([.platform, .test])
        | map({owners: .[0].owners, platform: .[0].platform, test: .[0].test, times: length, last: last.time})')"
  said="$(printf '%s' "$tries" | jq -c --argjson known "${known:-[]}" "$JQ_HIT$JQ_FLAKY_TASK"'
    . as $tries | last // {} | select(.status == "red") | . as $newest
    | [.results | to_entries[] | .key as $platform
       | (.value | objects | (.failed // []) | arrays)[] | {platform: $platform, test: .}] as $red
    | [$red[] | . as $one
       | [$known[] | select(.platform == $one.platform and .test == $one.test)][0] | values]
      as $listed
    | [$listed[] | "\(.platform): failed: \(.test)"] as $words
    | {again: (($listed | length) > 0 and ($listed | length) == ($red | length)
         and all($listed[]; (.owners | length) > 0)
         and all(($newest.reasons // [])[]; . as $reason
                 | any($words[]; . == $reason)
                   or any($listed[]; .platform as $p
                         | "\($p): .review/e2e.sh exited " as $prefix
                         | $reason | startswith($prefix) and (ltrimstr($prefix) | test("^[1-9][0-9]*$")))
                   or ($reason | startswith("named but did not pass: ")
                       and (ltrimstr("named but did not pass: ") as $mark
                            | any($listed[].test; hit($mark)))))
         and ([$tries[] | select(.status == "red") | .time] | unique | length) == 1),
       lines: [$listed[] | "   flaky: \(.platform): \(.test) failed and then passed on the same "
         + "work \(.times) time(s), last \(.last) — \(ownership)"]}')" || return 1
  [ -n "$said" ] || return 1
  printf '%s' "$said" | jq -r '.lines[]'
  [ "$(printf '%s' "$said" | jq '.again')" = true ]
}

# What a run came to, in a few words: the review's words, and after them, when the run made a
# review and its end-to-end tests are not green, what they came to — only a run made before the
# autotests were apart has such ones. A run that made no review, of the autotests too, says what
# ended it.
run_result() {
  local run="$1" status
  status="$(jq -r '.status // ""' "$(run_e2e_record "$run")" 2>/dev/null)"
  if [ ! -f "$run/gates.json" ]; then
    echo "did not finish"
  elif jq -e 'any(.[]; .status == "fail" and .blocking != false)' "$run/gates.json" \
       >/dev/null 2>&1; then
    echo "gates red"
  elif [ ! -f "$run/approved.json" ] || [ ! -f "$run/escalated.json" ]; then
    if [ -f "$run/findings.json" ] && [ "$(jq '.findings | length' "$run/findings.json")" -eq 0 ]
    then echo "unusable: no finding located"
    else
      case "$status" in
        red) echo "end-to-end tests red" ;;
        no-harness) echo "no end-to-end harness" ;;
        no-test) echo "no end-to-end test ran" ;;
        environment) echo "the end-to-end tests could not run" ;;
        *) if json_holds '.end == "passed"' "$run/meta.json"; then echo "autotests green"
           else echo "did not finish"; fi ;;
      esac
    fi
  else
    jq -rn --slurpfile approved "$run/approved.json" --slurpfile escalated "$run/escalated.json" '
      ($approved[0] | length) as $a | ($escalated[0] | length) as $e
      | if $a + $e == 0 then "clean"
        else [if $a > 0 then "\($a) accepted" else empty end,
              if $e > 0 then "\($e) escalated" else empty end] | join(", ") end' \
      | tr -d '\n'
    case "$status" in
      pass) ;;
      red) printf '; end-to-end tests red' ;;
      no-test) printf '; no end-to-end test ran' ;;
      environment) printf '; the end-to-end tests could not run' ;;
      no-harness) printf '; no end-to-end harness' ;;
      unreached) printf '; no end-to-end test: the change does not reach the app' ;;
      *) printf '; the end-to-end tests have not run' ;;
    esac
    echo
  fi
}

# The gates of a report that failed and block, as jq: red_gates, on the report, gives them
# as entries {key, value}; gates_same, on those entries, is what two reports share when the
# same gates failed with the same output but for its digits — a time, a count. A review
# run (JQ_RUN) and a landing (red_gates_same) are compared by it.
JQ_GATES='def no_digits: tostring | [explode[] | select(. < 48 or . > 57)] | implode;
def red_gates:
  [objects | to_entries[]
   | select((.value | type) == "object" and .value.status == "fail" and .value.blocking != false)];
def gates_same: ["gates", [.[] | [.key, (.value.output // "" | no_digits)]]];
'

# The digest of what failed in a gate report, or nothing when no blocking gate failed or the
# report cannot be read: red_gates_same <gates.json>. It is the `same` of a review run with
# those gates red (task_runs_json).
red_gates_same() {
  local text
  text="$(jq -r "$JQ_GATES"'red_gates | select(length > 0) | gates_same | tojson' "$1" \
    2>/dev/null)" || return 0
  [ -z "$text" ] || printf '%s\n' "$text" | sha256_stdin
}

# What was red in a gate report, in words: `<gate>, <gate> red`, `the gates did not run` when
# there is no report to read, or `no gate red`: red_gates_words <gates.json>.
red_gates_words() {
  local names
  names="$(jq -rs "$JQ_GATES"'if length == 1 and (.[0] | type) == "object"
                              then .[0] | red_gates | map(.key) | join(", ")
                              else error("no report") end' "$1" 2>/dev/null)" || {
    printf 'the gates did not run'
    return 0
  }
  if [ -n "$names" ]; then printf '%s red' "$names"; else printf 'no gate red'; fi
}

# Both the task history and landing use the same verified transfers. Keep the verdicts intact.
JQ_DESTINATION='def destination($task; $open):
  select(type == "string" and test("^T-[0-9]+$"))
  | . as $id | select(($task | split("+") | index($id)) == null and ($open | index($id)) != null);
'
# A reviewer can omit a finding in reliance on a transfer from an earlier review.
transfers_still_open() {
  local records row prior
  records="$(jq -ce 'if has("transfers") then .transfers | arrays else [] end' "$1/meta.json")" \
    || return 1
  [ "$records" != '[]' ] || return 0
  while IFS= read -r row; do
    prior="$(jq -er '.run | strings' <<<"$row")" || return 1
    json_holds --argjson now "$(review_moves "$prior")" '.moves == $now' <<<"$row" || return 1
  done < <(jq -c '.[]' <<<"$records")
}
review_moves() {
  local run="$1"
  [ -s "$run/answers.json" ] && [ -s "$run/approved.json" ] || { echo '[]'; return; }
  jq -ce --argjson open "$(tracker_tasks open)" --slurpfile meta "$run/meta.json" \
    --arg name "${run##*/}" --argjson taken "$(tracker_tasks receipts)" \
    --slurpfile answers "$run/answers.json" "$JQ_DESTINATION"'
    select(($answers | length) == 1 and ($answers[0] | type) == "array")
    | ($meta[0].task | strings | select(length > 0)) as $task
    | . as $all
    | [.[] | .finding_id as $id
       | select(.severity == "major" or .severity == "minor" or .severity == "nit")
       | select(($id | type) == "string" and ($id | length) > 0)
       | select(([$all[] | select(.finding_id == $id)] | length) == 1)
       | ([$answers[0][] | select(.finding_id == $id)] | select(length == 1) | .[0]) as $a
       | select($a.answer == "other-task")
       | ([$a.text | strings | scan("\\bT-[0-9]+\\b")] | unique | select(length == 1)
          | .[0] | destination($task; $open)) as $to
       | select(($taken | index($to + " - Review " + $name + ": " + $id)) != null)
       | {id: $id, task: $to, answer: $a.text, file: .finding.file, evidence: .finding.evidence}]' "$run/approved.json" 2>/dev/null || echo '[]'
}

# One run of a task as task_runs_json gives it, read from its meta.json and the files beside
# it; $run, $approved, $escalated, $gates, $e2e, $findings and $quote_lines are the folder
# and the text of each file, empty when it is not there. `same` is here the text that says
# what failed; its digest takes its place.
JQ_RUN='
def parsed: if . == "" then null else (try fromjson catch null) end;
($approved | parsed) as $approved | ($escalated | parsed) as $escalated
| ($gates | parsed) as $gates
| ($e2e | parsed | if type == "object" then . else {} end) as $e2e
| ($findings | parsed) as $findings
| ($quote_lines | parsed | if type == "object" then . else {} end) as $quote_lines
| (($approved | type) == "array") as $reviewed
| ($gates | red_gates) as $red_gates
| (.end
   // (if $reviewed then
         (if (($escalated | arrays | length) // 0) > 0 then "escalations"
          elif ($approved | length) > 0 then "findings"
          elif $e2e.status == "red" then "e2e-red"
          elif $e2e.status == "environment" or $e2e.status == "no-test"
               or $e2e.status == "no-harness" then $e2e.status
          else "clean" end)
       elif ($red_gates | length) > 0 then "gates-red"
       elif $e2e.status == "red" then "e2e-red"
       elif $e2e.status == "no-harness" then "no-harness"
       elif (($findings | objects | .findings | arrays | length) // -1) == 0 then "unusable"
       else "error" end)) as $ending
| (if ($red_gates | length) > 0 then "gates"
   elif $e2e.status == "red" then "e2e"
   elif $e2e.status == "no-harness" or $e2e.status == "no-test" then "harness"
   elif $ending == "unusable" then "unusable"
   else null end) as $failed
| {run: $run, time: (.time // 0), epoch: (.epoch // 0), past_limit: (.past_limit == true),
   user_decided: (.user_decided == true), stop: (.stop // null),
   because: (.because // null), cases: (.cases // null), work: .tree_fingerprint,
   reviewed: $reviewed, green: ($ending == "passed"),
   moves: $moves, accepted: [$approved | arrays | .[] | objects
              | .finding_id as $id
              | select(all($moves[]; .id != $id))
              | {id: $id}
                + (.finding | objects
                   | {file, line, category,
                      quote: ([(.code_quote // "" | tostring | split("\n")[]
                                | gsub("^\\s+|\\s+$"; "") | select(. != ""))] | first // ""),
                      quote_lines: ($quote_lines[$id | tostring] // null)})],
   end: $ending, failed: $failed,
   same: (if $failed == "gates" then ($red_gates | gates_same)
          elif $failed == "e2e" or $failed == "harness"
            then [$failed, ([$e2e.reasons[]? | no_digits] | sort)]
          elif $failed == "unusable" then [$failed]
          else null end
          | if . == null then null else tojson end)}'

# The runs of a task as one JSON array, oldest first by the time each records: for each
# folder under .review/runs whose meta.json names the task — a folder of a landing (land-*)
# or of /qa (qa-*) is no review run —
#   {run, time, epoch, past_limit, stop, because, work, reviewed, green,
#    accepted, end, failed, same}
# `stop` names the stop a run with --past-limit passed, and `because` is the reason
# it was given. `work` is the fingerprint of
# the tree the run looked at.
# `reviewed`: the run made a review — its approved.json is there and is a list, which
# review.sh writes only when the triage ended. `green`: a run of the autotests that passed.
# `accepted`: what the review accepted, each
# {id, file, line, category, quote, quote_lines}, the quote being the first line of the
# finding's quote that is not blank, trimmed, and quote_lines on how many lines the file
# held it when the review was made (quote-lines.json; null for a run that does not say).
# `end`: how
# the run ended, as its script records it (record_end); for a run that does not say — one
# made before that was recorded, or one that was killed — it is read from what the run
# left: escalations or findings when it is reviewed and its review says so, else by the
# status of its e2e.json — e2e-red, environment, no-test or no-harness, clean on a pass;
# gates-red when a blocking gate failed, e2e-red or no-harness by the status of its
# e2e.json when there is no review, unusable when its findings.json holds no finding, and
# error otherwise. `failed`: which check of the run was not green, whether or not it made a
# review — gates, e2e, harness (no harness, or no test that ran), unusable — or null: an
# end-to-end run that the environment kept from running failed nothing of the work.
# `same`: a digest of `failed` and of what failed, null when `failed` is: the name and the
# output of each failing blocking gate, or the reasons of e2e.json, sorted, each with its
# digits taken out, so that two runs that end the same way but for a time or a count have
# one digest. A run that ended in an error has none: two errors at one stage may be two
# errors. The e2e.json read is the newest try of the run's tests (run_e2e_record): a repeat
# on reviewed work is no run of its own. A meta.json that cannot be read fails the whole
# call and says which: it must never read as "no run". task_run_json <run-dir> gives one
# run. task_runs_json <id> [<landed-at>] gives the runs made after a landing of the id
# committed (task_landed_at), every run of the id without it.
task_run_json() {
  local run="$1" entry same e2e
  local approved="$1/approved.json" escalated="$1/escalated.json" gates="$1/gates.json"
  local findings="$1/findings.json" quote_lines="$1/quote-lines.json"
  e2e="$(run_e2e_record "$1")"
  [ -f "$approved" ] || approved=/dev/null
  [ -f "$escalated" ] || escalated=/dev/null
  [ -f "$gates" ] || gates=/dev/null
  [ -f "$e2e" ] || e2e=/dev/null
  [ -f "$findings" ] || findings=/dev/null
  [ -f "$quote_lines" ] || quote_lines=/dev/null
  entry="$(jq -c --arg run "$run" --argjson moves "$(review_moves "$run")" --rawfile approved "$approved" \
    --rawfile escalated "$escalated" --rawfile gates "$gates" --rawfile e2e "$e2e" \
    --rawfile findings "$findings" --rawfile quote_lines "$quote_lines" \
    "$JQ_GATES$JQ_RUN" "$run/meta.json")" \
    && [ -n "$entry" ] || return 1
  # `same` is the last key of the entry, so a run that failed nothing ends with its null.
  case "$entry" in
    *'"same":null}') ;;
    *) same="$(printf '%s' "$entry" | jq -r '.same' | sha256_stdin)" || return 1
       entry="$(printf '%s' "$entry" | jq -c --arg same "$same" '.same = $same')" || return 1 ;;
  esac
  printf '%s\n' "$entry"
}

unreadable_meta() {
  echo "$1 is not readable — the runs of a task are read from these files: repair it or "\
"remove that run folder" >&2
}

# The run folders are read 128 at a time, one jq for each group: a project keeps hundreds of
# them, and every run of autotests.sh and review.sh reads them all.
task_runs_json() {
  local meta from=0 entries
  local -a metas=()
  for meta in .review/runs/*/meta.json; do
    [ -f "$meta" ] || continue
    case "$meta" in .review/runs/land-*|.review/runs/qa-*) continue ;; esac
    [ -s "$meta" ] || { unreadable_meta "$meta"; return 1; }
    metas+=("$meta")
  done
  entries="$(set -o pipefail
    while [ "$from" -lt "${#metas[@]}" ]; do
      run_batch "$1" history "${2:-0}" "${metas[@]:from:128}" || exit 1
      from=$((from + 128))
    done | while IFS= read -r meta; do
      task_run_json "${meta%/meta.json}" || exit 1
    done)" || return 1
  printf '%s' "$entries" | jq -sc 'sort_by(.time)'
}

# The works on which /qa failed a case, oldest first, each once, as {work, run}: jq's
# works_failed(<records>; <case>), the records oldest first, each {run, work, failures:
# [case]} (qa_cases_of). A /qa of work that did not change is the same /qa again, and no
# fix lies between the two. A record that does not say its `work` is not known to be of
# other work: beside records that say theirs it counts nothing, and with none of those the
# newest such record counts once. A run that passed the stop of the case starts its count
# again: works_failed_since(<records>; <case>; <passes>) keeps the works first failed
# after the newest of <passes>, each {time, cases}, that names the case, or names none as
# the passes of before did (case_passed). The print after /qa (qa_times) and the stop of
# review.sh (JQ_READING) count with it; the stop leaves out the cases another task takes
# (cases_moved).
JQ_WORKS_FAILED='def works_failed($records; $case):
  [$records[] | select(any(.failures[]; . == $case))] as $failed
  | reduce ($failed[] | select((.work // "") != "")) as $record ([];
      if any(.[]; .work == $record.work) then .
      else . + [{work: $record.work, run: $record.run, time: ($record.time // 0)}] end)
  | if length == 0
    then [$failed | last | select(. != null) | {work: null, run, time: (.time // 0)}]
    else . end;
def case_passed($passes; $case):
  [$passes[] | select(.cases == null or (.cases | index($case)) != null)]
  | sort_by(.time // 0) | last;
def works_failed_since($records; $case; $passes):
  case_passed($passes; $case) as $pass
  | works_failed($records; $case)
  | map(select($pass == null or .time > ($pass.time // 0)));
'

# What repeats in the runs of a task, the stop in force and whose it is. Input: {runs, qa,
# moved (cases_moved),
# limit}. runs: task_runs_json. qa: the /qa records of the task, oldest first, each {run,
# time, work, failures: [case]} (qa_cases_of). limit: ASK_AFTER_RUNS.
#
# The stops, the first that holds: `finding` — a finding of the newest review was accepted
# near the same place in three consecutive changed reviews of the current series,
# unless a later run already passed this stop before review;
# `case` — a case the newest /qa failed has failed on three works since a run last passed
# this stop for it (works_failed_since): a pass starts the count of its cases again, and
# one taken at another stop is none on the case;
# `same-end-after-changes` — three runs in a row ended the same way (`same`) with the same
# gates or end-to-end tests red, each of other work than the one before; `same-end` — three
# runs in a row ended the same way otherwise: on the same work, or with no check of the
# code red; `reviews` — `limit` reviews since the count started;
# `runs` — `limit` runs in a row with neither a review nor green autotests. `whose`: `stuck` for a
# circle of the work — the finding, or the case and the same end after changes once the loop's
# reason did not hold — where another way is needed (stuck_words); `loop` where
# progress is unclear; `converging` at
# the limit of reviews when no finding came back and the reviews accept fewer.
#
# A case is the loop's the first time: one case names several things the user sees, and the
# script cannot tell three defects, each fixed, from one that came back; the loop can, from
# what /qa saw each time. Three more works on which it fails after a run passed the stop
# for it show that the work is stuck, and `case_passed` names that run and its reason.
#
# The same end after changes is the loop's the first time: the script cannot tell fixes
# that do not close a failure from a machine that failed each time, and the loop can. The
# run that passes that stop with the loop's reason starts the row again: `same_end_row`
# then counts the runs after it, and three more that end the same way, each of other work
# than the one before, show that the reason did not hold: the work is stuck, and
# `passed` names the run and the reason. The one before the oldest run of that row is the
# run that passed: a run on the work of that run is a retry, and none of the three. With
# no such run the oldest of the row is compared with nothing. Such a run starts the row
# again only while the run before it is of the row: after a different end the same end is
# the first time once more. A run that passed
# `same-end` starts nothing again: that stop stays in force while the runs end the same way.
#
# Green autotests between two unusable reviews say nothing of the review, and are passed over in
# their row; any other row ends at them.
#
# The same place of two findings: the same file and category, and the same quote or lines
# no more than five apart. A quote names a place only where the file held it on one line
# when each review was made: `return null` on three lines of a file is three places. A
# review of the same work as the review after it is passed over: nothing was fixed between.
# The count reads the reviews of the newest epoch; the rows read every run of the task, so
# older matches remain evidence but cannot trigger a new stop.
JQ_READING='
def on_one_line: (.quote_lines // 1) <= 1;
def same_place($a; $b):
  $a.file == $b.file and $a.category == $b.category
  and (($a.quote != "" and $a.quote == $b.quote and ($a | on_one_line) and ($b | on_one_line))
       or (($a.line | type) == "number" and ($b.line | type) == "number"
           and (($a.line - $b.line) | fabs) <= 5));
.runs as $runs | .qa as $qa | .limit as $limit | (.moved // []) as $moved
| ($runs | map(.epoch // 0) | max // 0) as $epoch
| [$runs[] | select(.reviewed)] as $reviews
| [range(0; $reviews | length) as $i
   | select($i == ($reviews | length) - 1 or $reviews[$i].work != $reviews[$i + 1].work)
   | $reviews[$i]] as $steps
# Keep the longest chain ending at each candidate. Taking the first nearby
# predecessor would make a stop depend on the order of findings in one review.
| (reduce $steps[] as $review ([];
    . as $previous
    | [$review.accepted[] as $hit
       | ([$previous[] | select(same_place(.; $hit))]
          | max_by([(.history | length), .id]) | .history // []) as $prior
       | $hit + {history: ($prior + [$hit + {run: $review.run, epoch: ($review.epoch // 0)}])}]))
    as $chains
| [$chains[] | select(.history | length >= 2)
   | . + {row: (.history | length), runs: (.history | map(.run)),
          current: (.history | map(select(.epoch == $epoch)) | length)}] as $came_back
# A regression can skip reviews. Surface earlier evidence separately from
# consecutive matches. Steps already collapse adjacent equal work. Returning
# to an earlier version after a change can bring the old defect back.
| [$chains[] as $latest
   | $steps[] as $earlier
   | select(($earlier.epoch // 0) < $latest.history[-1].epoch)
   | $earlier.accepted[] | select(same_place(.; $latest))
   | {before: (. + {run:$earlier.run}), now: $latest.history[-1]}] as $prior_series
| ([$runs | reverse | .[] | .reviewed or .green] | (index(true) // length)) as $no_review_row
| ($runs | reverse) as $newest_first
| (reduce $runs[] as $entry ([];
     if $entry.green and .[-1].failed == "unusable" then . else . + [$entry] end)
   | reverse) as $told
| (if ($told | length) == 0 or $told[0].same == null then 0
   else ([$told[] | .same == $told[0].same] | (index(false) // length)) end)
    as $whole_row
| ([$told[0:$whole_row][]
    | .past_limit == true and .stop == "same-end-after-changes" and .user_decided != true]
   | index(true) | if . != null and . < $whole_row - 1 then . else null end) as $passed_at
| ($passed_at // $whole_row) as $same_end_row
| (if $passed_at == null then 0 else 1 end) as $with_pass
| ($told[0:$same_end_row + $with_pass]
   | [range(0; length - 1) as $i | .[$i].work != .[$i + 1].work]
   | (index(false) // length) + 1 - $with_pass) as $changed_row
| (($told[0].failed // "") as $failed
   | $changed_row >= 3 and ($failed == "gates" or $failed == "e2e")) as $same_end_after_changes
| (($reviews[-1].time // 0) as $newest
   | any($runs[]; .past_limit == true and .stop == "finding" and (.time // 0) > $newest))
    as $finding_answered
| [$runs[] | select(.past_limit == true and .stop == "case")
   | {time, cases, run, because, user_decided}] as $case_passes
| ([$qa[-1].failures[]?] | unique | map(select(. as $case | ($moved | index($case)) == null))
   | map(. as $case
     | works_failed_since($qa; $case; $case_passes)
     | {case: $case, times: length, runs: map(.run),
        passed: (case_passed($case_passes; $case)
                 | if . == null then null else {run, because, user_decided} end)})
   | map(select(.times >= 2))) as $qa_back
| ([$reviews[] | select((.epoch // 0) == $epoch and .past_limit != true)] | length) as $counted
| [$reviews[] | .accepted | length] as $series
| (($series | length) >= 2 and $series[-1] > 0 and $series[-1] >= $series[-2]) as $not_fewer
| (if ($finding_answered | not) and any($came_back[]; .current >= 3)
     then {stop: "finding", whose: "stuck"}
   elif any($qa_back[]; .times >= 3)
     then {stop: "case",
           whose: (if any($qa_back[]; .times >= 3 and .passed != null) then "stuck"
                   else "loop" end)}
   elif $same_end_row >= 3 and $same_end_after_changes
     then {stop: "same-end-after-changes",
           whose: (if $passed_at != null then "stuck" else "loop" end)}
   elif $same_end_row >= 3 then {stop: "same-end", whose: "loop"}
   elif $counted >= $limit
     then {stop: "reviews",
           whose: (if ($came_back | length) > 0 or $not_fewer then "loop" else "converging" end)}
   elif $no_review_row >= $limit then {stop: "runs", whose: "loop"}
   else {stop: null, whose: null} end) as $stop
| {epoch: $epoch, reviews: $counted, runs_in_all: ($runs | length), accepted: $series,
   not_fewer: $not_fewer, came_back: $came_back, prior_series: $prior_series,
   no_review_row: $no_review_row,
   ends: [$newest_first[0:$no_review_row] | reverse | .[].end],
   same_end_row: $same_end_row, same_end_changed: $changed_row,
   same_end_runs: [$told[0:$same_end_row] | reverse | .[].run],
   passed: (if $passed_at == null then null
            else $told[$passed_at] | {run, because} end),
   newest: ($told[0] // {} | {run, failed}), qa_back: $qa_back,
   case_passed: ([$qa_back[] | select(.times >= 3 and .passed != null) | .passed] | first)}
  + $stop'

# The cases whose defect another task takes, as a JSON list: cases_moved <task-id>. The
# case names a task of the tracker (— task: T-nnn) that is open and none of this task's
# ids. Its failure is that task's: it is no failure to prove here and counts in no circle.
cases_moved() {
  case_tasks | jq -Rnc --argjson tracker "$(tracker_tasks open)" --arg task "$1" '
    ($task | split("+")) as $own
    | [inputs | split("\t") | select(.[1] as $to | ($tracker | index($to)) != null
                                     and ($own | index($to)) == null) | .[0]]'
}

# The reading of a task's runs: task_reading <runs> <qa-records> <limit> [<moved>], each as
# JSON; <moved> is cases_moved. They
# go to jq on its input, never as an argument: a task with many runs is longer than one
# argument may be.
task_reading() {
  printf '{"runs": %s, "qa": %s, "limit": %s, "moved": %s}' "$1" "$2" "$3" "${4:-[]}" \
    | jq -c "$JQ_WORKS_FAILED$JQ_READING"
}

# Earlier updates of a squashed parent remain reachable from its verified head.
integration_source() {
  local revision="$1" destination="$2" predecessor="$3"
  git merge-base --is-ancestor "$revision" "$destination" ||
    { [ -n "$predecessor" ] && git merge-base --is-ancestor "$revision" "$predecessor"; }
}

# A declared dependency changes only the PR target. Keep the final destination protected.
dependency_target() {
  local data repo code closed mode="$3" pinned=""
  PR_TARGET="$1"
  VERIFIED_PARENT=""
  DESTINATION_TIP=""
  CHILD_NUMBER=""
  CHILD_HEAD=""
  DEPENDENT=no
  PARENT_REVIEW=unknown
  TARGET_TIP=""
  RETARGET_FROM=""
  STACK_PENDING=false
  task_id_names_branch "$TASK_ID" || return 0
  # A fresh checkout has no local receipt. The landing records its dependency,
  # but only a fresh GitHub check can confirm the actual review and stack.
  local markers owner pin pattern='^[A-Za-z0-9._-]+ [1-9][0-9]* [0-9a-f]{40}$'
  markers="$(git log --reverse --first-parent --regexp-ignore-case --grep=Task-Predecessor \
    --format='%(trailers:key=Task-Id,valueonly,separator=%x2C)%x09%(trailers:key=Task-Predecessor,key_value_separator=%x3A,separator=%x2C)' HEAD)" ||
    return 1
  # An update without a trailer cannot cancel an earlier landing. Validate each transition in order.
  while IFS=$'\t' read -r owner pin; do
    [ -n "$pin" ] || continue
    [[ ",$owner," == *",$TASK_ID,"* ]] || continue
    pin="${pin#*:}"
    [ "$owner" = "$TASK_ID" ] &&
      [[ "$pin" =~ $pattern ]] ||
      { echo "Invalid predecessor record for $TASK_ID" >&2; return 1; }
    if [ -n "$pinned" ] && [ "$pin" != "$pinned" ]; then
      [ "${pin% *}" = "${pinned% *}" ] &&
        git merge-base --is-ancestor "${pinned##* }" "${pin##* }" ||
        { echo "Conflicting predecessor records for $TASK_ID" >&2; return 1; }
    fi
    pinned="$pin"
  done <<<"$markers"
  PREDECESSOR_PIN=""
  if [ ! -f ".review/runs/.dependencies/$TASK_ID.json" ] &&
      ! { [ -n "$TASK_FILE" ] && jq -e 'has("predecessor")' "$TASK_FILE" >/dev/null; }; then
    [ -z "$pinned" ] && return 0
    echo "Restore the predecessor declaration from the task landing and verify it before publishing" >&2
    return 1
  fi
  repo="$(remote_repository "$REMOTE")" || return 1
  local offline_mode=offline-published
  if [ "$mode" = land ]; then offline_mode=offline; fi
  local resolver=(python3 "$LIB_DIR/predecessor.py" "$repo" "$REMOTE" "$1" "$2" "$TASK_ID" "$TASK_FILE")
  case "$mode" in
    land|review|work|reply|run|answers|qa|statuses|body|comments|owed) [ -z "${OFFLINE:-}" ] || mode="$offline_mode" ;;
  esac
  if data="$("${resolver[@]}" "$mode" "${4:-}" "$pinned")"; then :
  else
    [ "$?" = 75 ] || return 1
    case "$mode" in
      land|review|work|reply|run|answers|qa|statuses|body|comments|owed)
        github_lost "$repo" || connection_lost "$REMOTE" || return 1
        data="$("${resolver[@]}" "$offline_mode" "" "$pinned")" || return 1
        OFFLINE=GitHub ;;
      *) return 1 ;;
    esac
  fi
  closed="$(jq -r '.closed // empty' <<<"$data")"
  if [ -n "$closed" ]; then
    code=3
    case "$mode" in publish|check|merge) code=5 ;; review) code=1 ;; esac
    halt "$code" "$closed was closed without a merge. Nothing was reopened." \
      user:only-theirs "reopen it, or say that the task ends here"
  fi
  if jq -e '.independent' <<<"$data" >/dev/null; then
    [ -z "$pinned" ] || { echo "Missing dependency for this landing" >&2; return 1; }
    return 0
  fi
  PREDECESSOR_PIN="$(jq -er '.parent | [.task, .number, .head] | @tsv' <<<"$data")" || return 1
  PREDECESSOR_PIN="${PREDECESSOR_PIN//$'\t'/ }"
  if [ -n "$pinned" ] && [ "$pinned" != "$PREDECESSOR_PIN" ]; then
    # A clean parent advance can be reviewed without an empty child commit.
    [ "${pinned% *}" = "${PREDECESSOR_PIN% *}" ] &&
      [[ "${pinned##* }" =~ ^[0-9a-f]{40}$ ]] &&
      git merge-base --is-ancestor "${pinned##* }" "${PREDECESSOR_PIN##* }" ||
      { echo "Predecessor identity or ancestry changed since landing" >&2; return 1; }
  fi
  DEPENDENT=yes
  PARENT_REVIEW="$(jq -r '.parent_review // "unknown"' <<<"$data")" || return 1
  PR_TARGET="$(jq -er .target <<<"$data")" || return 1
  TARGET_TIP="$(jq -er .tip <<<"$data")" || return 1
  if [ "$PR_TARGET" != "$1" ] && [ -z "${OFFLINE:-}" ]; then
    DESTINATION_TIP="$(jq -er .destination_tip <<<"$data")" || return 1
    [[ "$DESTINATION_TIP" =~ ^[0-9a-f]{40}$ ]] || return 1
  fi
  VERIFIED_PARENT="$(jq -r .exempt <<<"$data")" || return 1
  RETARGET_FROM="$(jq -r '.retarget // empty' <<<"$data")"
  STACK_PENDING="$(jq -r '.pending // false' <<<"$data")"
  CHILD_HEAD="$(jq -r '.child_head // empty' <<<"$data")" || return 1
  CHILD_NUMBER="$(jq -r '.number // empty' <<<"$data")"
}

# The tasks other than <task-id> whose commits are between <base-ref> and HEAD, one line,
# each followed by a space. A commit with no Task-Id trailer is none: commits_no_landing_made
# judges those.
other_tasks_on() {
  # Merge commits can carry a different task even when neither parent
  # has its trailer. Read the full range in a single Git command.
  local tasks
  local excluded=("^$1")
  [ -z "${4:-}" ] || excluded+=("^$4")
  tasks="$(git log --format='%(trailers:key=Task-Id,valueonly)' "${3:-$1}..HEAD" "${excluded[@]}")" || return 1
  printf '%s\n' "$tasks" | awk -v own="$2" 'NF && ("id:" $0) != ("id:" own)' | sort -u | tr '\n' ' '
}

# The open pull request of <branch> into <base> in <repository>, from this repository and not
# a fork, as {url, number, state, headRefOid}; {} when there is none. With "all" as the fourth
# argument, prefer the open PR, otherwise the newest one for that destination.
pull_request_of() {
  local found
  # A task branch may already have a child PR after a checkout lost its
  # receipt. Unrelated destinations such as a hotfix remain separate.
  found="$(gh pr list --repo "$1" --head "$2" --state "${4:-open}" --limit 100 \
    --json url,number,state,headRefOid,isCrossRepository,baseRefName)" || return 1
  printf '%s' "$found" | jq -c --arg pinned "${CHILD_NUMBER:-}" --arg target "$3" '
    if type != "array" or length >= 100 then error("Incomplete PR history") else . end
    | if any(.[]; (.isCrossRepository | type) != "boolean" or
             (.state != "OPEN" and .state != "CLOSED" and .state != "MERGED"))
        then error("Unknown PR origin or state") else . end
    | map(select(.isCrossRepository == false))
    | if any(.[]; (.baseRefName | type) != "string" or .baseRefName == "")
        then error("Missing PR target") else . end
    | if any(.[]; .baseRefName != $target and (.baseRefName | startswith("task/"))
                   and .state != "MERGED")
        then error("Restore the predecessor declaration for the existing task PR") else . end
    | map(select(.baseRefName == $target))
    | if (map(select(.state == "OPEN")) | length) > 1 then error("Ambiguous PR history")
      else (map(select(.state == "OPEN"))[0] // .[0] // {}) end
    | if $pinned != "" and (.number | tostring) != $pinned then error("Child PR changed")
      else del(.isCrossRepository,.baseRefName) end'
}

# What people wrote on pull request <number> of <repository> that the loop has not settled, as
# a JSON array, oldest first: each comment, review and comment on a line that is not the loop's
# own nor a bot's, with its id, author, where it is and its whole text. A post is the loop's
# own only when it starts with the loop's marker, and a reply of the loop is read only from
# such a post: the marker inside what a person wrote hides nothing and settles nothing. A
# person outranks the loop: what they wrote is settled by a reply of the loop that names it
# with the answer `fixed`, or with `user` — the user's own decision, from the chat or from what
# they wrote. A reply of the loop that disagrees, or defers, leaves it to the user; one that
# says `unsettled` leaves it to the loop, to find out and answer again (publish.sh, M8).
# Each of the three requests fails the call by its own exit code (gh_repo_api_list, under the
# caller's pipefail); the text read is never searched for a failure: a comment may quote the
# log of a build.
people_comments_open() {
  local repository="$1" number="$2" issue_comments reviews line_comments
  issue_comments="$(gh_repo_api_list "$repository" "issues/$number/comments")" || return 1
  reviews="$(gh_repo_api_list "$repository" "pulls/$number/reviews")" || return 1
  line_comments="$(gh_repo_api_list "$repository" "pulls/$number/comments")" || return 1
  printf '%s\n' "$issue_comments" "$reviews" "$line_comments" | jq -sc '
    def own: (.body // "") | startswith("<!-- loop:");
    add as $all
    | [$all[] | select(own) | .body
       | capture("^<!-- loop:reply (?<id>[^ ]+) (?<answer>[a-z-]+) -->")?] as $replies
    | [$all[] | select((.body // "") != "" and (own | not)
                       and (.state // "") != "PENDING" and (.user.type // "") != "Bot")
       | (.id | tostring) as $id | (.node_id // "") as $node
       | [$replies[] | select(.id == $id or ($node != "" and .id == $node)) | .answer] as $answers
       | select(any($answers[]; . == "fixed" or . == "user") | not)
       | {id: $id, author: (.user.login // ""), at: (.created_at // .submitted_at // ""),
          where: (if .path != null then "\(.path):\(.line // .original_line // "?")"
                  elif .pull_request_review_id == null and has("state") then "review \(.state)"
                  else "the pull request" end),
          answered: ($answers | last // null), text: .body}]
    | sort_by(.at)'
}

# The first fault of a /qa record, or nothing when it holds. Beside what a record always
# had — its task and failures: [{case: TC-id}] — it may list its items, one {id, verdict,
# reason, check} for each: the verdict as counts names it, a reason for every verdict but
# pass, for after_merge and regression the check that will be made then, and for fail an
# id that is of a case of failures (of_case): no failure is recorded under no case. A count
# of regression with no items names no check, and is a fault. And, apart from the items,
# behaviour_without_requirement: [{what, where}], what the app does that no requirement,
# exit criterion or case describes — a question, so it may name no case: what fails in a
# case is a failure. A record with neither field reads as it always did.
#
# An item is of a case when its id is the case id, or starts with the case id and a
# character that is no letter, digit or dash: `TC-002 on iOS`, `TC-002: the start`,
# `TC-002 (tablet)`. `TC-0021` and `TC-002-b` are of other cases. The record's fault and
# condition 7 read it the same way: `<id> | of_case(<case id>)`.
JQ_OF_CASE='def of_case($case):
  . == $case or (startswith($case) and (.[($case | length):] | test("^[^A-Za-z0-9-]")));
'
qa_record_fault() {
  local fault unreadable="it is not one JSON object with a task and failures: [{case: TC-id}]"
  fault="$(jq -rs --arg unreadable "$unreadable" "$JQ_OF_CASE"'
    def text: type == "string" and . != "";
    def fault:
      . as $record
      | ["pass", "fail", "unproven", "not_checked", "after_merge", "regression"] as $verdicts
      | first(
          (select(type != "object" or (.task | text | not) or (.failures | type) != "array"
                  or (all(.failures[]; (.case? // "") | text and test("^'"$CASE_ID_RE"'$")) | not))
           | $unreadable),
          (select(has("items"))
           | select((.items | type) != "array"
                    or (all(.items[]; type == "object" and (.id | text) and (.verdict | text)
                                      and (.verdict as $verdict | $verdicts | index($verdict)))
                        | not))
           | "items is not a list of {id, verdict}, each verdict one of "
             + ($verdicts | join(", "))),
          (.items[]? | select(.verdict != "pass" and (.reason | text | not))
           | "item \(.id) says \(.verdict) and gives no reason"),
          (.items[]? | select(.verdict == "after_merge" and (.check | text | not))
           | "item \(.id) is put off until after the merge and does not say how it is "
             + "checked then (check)"),
          (.items[]? | select(.verdict == "regression" and (.check | text | not))
           | "item \(.id) is left to regression testing and does not say what is checked "
             + "then (check)"),
          (select((((.counts | objects | .regression) // 0) | . != 0)
                  and ((.items | type) != "array"))
           | "counts.regression is set and no item says what is checked then: items lists "
             + "each, with its reason and its check"),
          (.items[]? | select(.verdict == "after_merge" and (.id | test("'"$CASE_ID_RE"'")))
           | "item \(.id) is put off until after the merge and names a case: a case is what "
             + "is seen in the app, and is checked on the pull request"),
          (select(has("items")) | $verdicts[] as $verdict
           | ([$record.items[] | select(.verdict == $verdict)] | length) as $listed
           | (($record.counts | objects | .[$verdict]) // 0) as $counted
           | select($listed != $counted)
           | "\($listed) item(s) say \($verdict) and counts.\($verdict) is "
             + ($counted | if type == "number" then tostring
                           else "\(tojson), which is no number" end)),
          (.items[]? | select(.verdict == "fail") | .id as $id
           | select(any($record.failures[].case; . as $case | $id | of_case($case)) | not)
           | "item \($id) says fail and failures does not list its case: /qa writes the case "
             + "of every failure and lists it in failures"),
          (select(has("behaviour_without_requirement"))
           | select((.behaviour_without_requirement | type) != "array"
                    or (all(.behaviour_without_requirement[];
                            type == "object" and (.what | text) and (.where | text)) | not))
           | "behaviour_without_requirement is not a list of {what, where}"),
          (.behaviour_without_requirement[]? | (.what, .where) | select(test("'"$CASE_ID_RE"'"))
           | "a behaviour nothing written describes names a case (\(.)): a case is written, "
             + "so what fails in it is a failure: list the case in failures, or leave its id "
             + "out of what and where"),
          null);
    if length == 1 then .[0] | fault // empty else $unreadable end' "$1" 2>/dev/null)" \
    || fault="$unreadable"
  [ -z "$fault" ] || printf '%s\n' "$fault"
}

# The qa.json records of a task as one JSON array, oldest first by the time each records,
# each with its folder as `run`. A record that cannot be read, or one of the task that has a
# fault (qa_record_fault), fails the whole call, with the record and its fault on stderr: it
# must never read as "no failures". A record that is no JSON object names no task, so it
# fails the call for every task: the line names the file, which may be another task's.
qa_records_of() {
  local record records fault
  records="$(for record in .review/runs/*/qa.json; do
      [ -f "$record" ] || continue
      jq -c --arg run "${record%/qa.json}" '. + {run: $run}' "$record" || {
        echo "   $record is not readable — the /qa records of a task are read from these "\
"files: repair it or remove that folder" >&2
        exit 1
      }
    done | jq -sc --arg id "$1" 'map(select(.task == $id)) | sort_by(.time // 0)')" || return 1
  while IFS= read -r record; do
    [ -n "$record" ] || continue
    fault="$(qa_record_fault "$record/qa.json")"
    [ -z "$fault" ] || { echo "   $record/qa.json: $fault" >&2; return 1; }
  done < <(printf '%s' "$records" | jq -r '.[].run')
  qa_records_renumbered "$records"
}

# The records of qa_records_of with each failed case under the number it has now. A case
# whose words, as kept when /qa failed it (cases.json beside the record), are not the words
# under its number now and are, but for the number, those of exactly one other was given another
# since — two branches took the same one, and a merge of the base branch gave it to another
# case: the failure, and the items that record failed of the case, are that case's, and the
# record says so in `renumbered`, {"<then>": "<now>"}. Never onto a number a record of the
# task fails with other words kept, or with none: two failures do not become one, and a case
# failed again under its new number is one case. A case reworded
# and renumbered at once is not found, and stays under its number; so does every case of a
# cases.json that cannot be read, which qa_failures_proven refuses.
qa_records_renumbered() {
  local records="$1" digests='{}' as_then='{}' failing record folder was
  # UUIDs keep their identity. Only legacy numeric failures can follow a renumbering.
  if ! printf '%s' "$records" | jq -e 'any(.[].failures[]; .case | test("^TC-[0-9]+$"))' >/dev/null
  then printf '%s\n' "$records"; return 0; fi
  failing="$(printf '%s' "$records" | jq -c '.[]' | while IFS= read -r record; do
      folder="$(printf '%s' "$record" | jq -r '.run')"
      { [ -f "$folder/cases.json" ] && jq -c 'objects' "$folder/cases.json" 2>/dev/null \
          || echo '{}'; } | jq -sc --argjson record "$record" '(.[0] // {}) as $said
          | [$record.failures[].case as $case
             | {case: $case, words: ($said[$case] | if type == "string" then . else null end)}]' \
        || exit 1
    done | jq -sc 'add // []')" || return 1
  # For each failed case whose words changed, every case as it reads under that number.
  if printf '%s' "$failing" | jq -e 'any(.[]; .words != null)' >/dev/null; then
    digests="$(case_digests)" || return 1
    as_then="$(printf '%s' "$failing" | jq -r --argjson digests "$digests" \
        '[.[] | select(.words != null and .words != $digests[.case])
          | .case | select(startswith("TC-u") | not)] | unique[]' \
      | while IFS= read -r was; do
          case_digests "$was" | jq -c --arg was "$was" '{($was): .}' || exit 1
        done | jq -sc 'add // {}')" || return 1
  fi
  printf '%s' "$records" | jq -c '.[]' | while IFS= read -r record; do
      folder="$(printf '%s' "$record" | jq -r '.run')"
      [ -f "$folder/cases.json" ] || { printf '%s\n' "$record"; continue; }
      printf '%s' "$record" | jq -c --slurpfile kept "$folder/cases.json" \
        --argjson digests "$digests" --argjson as_then "$as_then" \
        --argjson failing "$failing" "$JQ_OF_CASE"'
        (($kept[0] | objects) // {}) as $said
        | ([.failures[].case as $was | ($said[$was] | strings) as $words
            | select($digests[$was] != $words)
            | [$as_then[$was] // {} | to_entries[] | select(.value == $words) | .key]
            | select(length == 1) | .[0]
            | select(. as $now
                     | all($failing[] | select(.case == $now); .words == $digests[$now])
                     and (($said | has($now) | not) or $said[$now] == $digests[$now]))
            | {($was): .}] | add // {}) as $now
        | if $now == {} then . else
            .renumbered = $now
            | .original_words = ($said | with_entries(select(.key as $id | $now | has($id))))
            | .failures |= (map(.case as $was
                | if $now[$was] != null then .case = $now[$was] else . end) | unique_by(.case))
            | if has("items") then
                .items |= map(.id as $id
                  | ([$now | to_entries[] | select(. as $entry | $id | of_case($entry.key))]
                     | first) as $hit
                  | if $hit != null and .verdict == "fail"
                    then .id = $hit.value + $id[($hit.key | length):] else . end)
              else . end
          end' 2>/dev/null || printf '%s\n' "$record"
    done | jq -sc .
}

# The /qa records of a task as the reading of its runs takes them (JQ_READING): the output
# of qa_records_of on stdin, each record cut to {run, time, work, failures: [case]}. With
# the time a landing of the task committed (task_landed_at), the records made after it.
qa_cases_of() {
  jq -c --argjson after "${1:-0}" "$JQ_LANDED_SINCE"'
    map(select(landed_since($after))
        | {run, time: (.time // 0), work: (.work // null), failures: [.failures[].case]})'
}

# On how many works /qa of a task failed each case that a record lists in failures — the
# newest record of the task, or the one given — and in which records: a JSON array of
# {case, times, runs}, runs being the folders, oldest first, one for each work
# (works_failed). The records counted are those made after a landing of the task
# committed, as review.sh reads them.
qa_times() {
  local records cases landed_at passes
  landed_at="$(task_landed_at "$1")" || return 1
  passes="$(task_runs_json "$1" "$landed_at" | jq -c '
    [.[] | select(.past_limit == true and .stop == "case") | {time, cases}]')" || return 1
  records="$(qa_records_of "$1")" || return 1
  if [ $# -ge 2 ]; then
    cases="$(jq -c '[.failures[].case]' "$2")" || return 1
  else
    cases="$(printf '%s' "$records" | jq -c '[(last // {}).failures[]?.case]')" || return 1
  fi
  records="$(printf '%s' "$records" | qa_cases_of "$landed_at")" || return 1
  printf '%s' "$records" | jq -c --argjson cases "$cases" --argjson passes "$passes" \
    "$JQ_WORKS_FAILED"'
    . as $records
    | reduce $cases[] as $case ([]; if index($case) != null then . else . + [$case] end)
    | map(. as $case | works_failed_since($records; $case; $passes)
          | {case: $case, times: length, runs: map(.run | split("/") | last)})'
}

# What a /qa record did not check, wherever a count decides or is shown — the merge (M5,
# qa_left_nothing_open) and the status of /qa. An item /qa put off until after the merge
# (after_merge, with its reason and its check) is none of them: the merge does not wait on
# it, and the script that merges owes its check (owe_after_merge). Nor is an item left to
# regression testing (regression, with its reason and its check): only the product's user
# can check it — on a device, with an account or with eyes of their own —, and it holds
# nothing, before a merge or after one. A count of items put
# off that no item of the record backs names no check to owe (put_off_unlisted), so it
# stays among those not checked; one that is no number counts as one: it never reads as
# none.
JQ_NOT_CHECKED='def put_off_unlisted:
  (((.counts | objects | .after_merge) // 0) | if type == "number" then . else 1 end) as $counted
  | ([.items | arrays | .[] | objects | select(.verdict == "after_merge")] | length) as $listed
  | if $counted > $listed then $counted - $listed else 0 end;
def not_checked: (.counts.not_checked // 0) + put_off_unlisted;
'

# What /qa put off until after the merge of a task: the items with the verdict after_merge
# of its records, as a JSON array of {id, reason, check, from}, `from` being the folder of
# the record. Of an id that several records list, the newest decides: its reason and its
# check hold, and an item that it lists with another verdict was checked and is put off no
# more. The records are those made after a landing of the task committed (landed_since).
qa_after_merge_items() { qa_items_with after_merge "$1"; }
# The same of the items left to regression testing: the checks that wait for the user.
qa_regression_items() { qa_items_with regression "$1"; }
qa_items_with() {
  local records landed_at
  landed_at="$(task_landed_at "$2")" || return 1
  records="$(qa_records_of "$2")" || return 1
  printf '%s' "$records" | jq -c --argjson after "$landed_at" --arg verdict "$1" \
    "$JQ_LANDED_SINCE"'
    reduce (.[] | select(landed_since($after)) | .run as $from | .items[]?
            | {id, verdict, reason, check, from: $from}) as $item
      ([]; map(select(.id != $item.id)) + [$item])
    | map(select(.verdict == $verdict) | del(.verdict))'
}

# One line of what /qa left: the items of a record with one verdict, as `   <n> <words>:
# <id> (<reason>); …`, the ids and reasons when the record lists its items. Nothing, and
# exit 1, when there is no such item.
qa_left_items() {
  local line
  line="$(jq -r --arg verdict "$2" --arg words "$3" '
    ((.counts | objects | .[$verdict]) // 0) as $count
    | select($count > 0)
    | ([.items[]? | select(.verdict == $verdict) | "\(.id) (\(.reason))"] | join("; ")) as $list
    | "   \($count) \($words)" + (if $list == "" then "" else ": \($list)" end)' "$1")" \
    || return 1
  [ -n "$line" ] || return 1
  printf '%s\n' "$line"
}

# What a /qa left and whose turn each thing is: `pr-post.sh qa <qa-dir>` prints it after
# every /qa, at every level. Each thing is on stdout and ends with its line of `turn`, on
# stderr. A failing case says what is to be seen, so it is the loop's to fix, however
# often /qa was red; where the same case failed on three works — after each of two fixes —
# autotests.sh stops the task and says whose the stop is. An unproven item and one not checked
# are the loop's. An item
# put off until after the merge holds nothing: it says its check, which the loop makes
# right after the merge at the pull request levels — <level> is the LANDING of the
# project — and below them, where nothing merges, it stands in the report. A count of such
# items with no item behind it counts as not checked (JQ_NOT_CHECKED). What the app does
# that nothing written describes is the one question that holds nothing.
qa_left() {
  local task_id="$1" qa_dir="$2" level="$3" record="$2/qa.json" times entry case_id count runs
  local line
  local words tests why next decided moved said=false
  times="$(qa_times "$task_id" "$record")" || return 1
  moved="$(cases_moved "$task_id" 2>/dev/null)" || moved="[]"
  echo "── what /qa left in $(basename "$qa_dir"), and whose it is:"
  while IFS=$'\t' read -r case_id count runs; do
    [ -n "$case_id" ] || continue
    said=true
    if printf '%s' "$moved" | jq -e --arg case "$case_id" 'index($case) != null' >/dev/null
    then
      echo "   $case_id failed: the task its case names takes the defect"
      turn loop "go on: it is that task's to fix"
      continue
    fi
    line="$(case_line "$case_id")"
    tests=""
    if [ -z "$line" ]; then
      echo "   $case_id failed, and qa/test-cases.md has no $case_id"
      next="have /qa write the case of $case_id, then fix it"
    else
      words="$(case_words | awk -F'\t' -v wanted="$case_id" '$1 == wanted { print $2; exit }')"
      tests="$(case_tests "$case_id" | awk 'NR > 1 { printf ", " } { printf "%s", $0 }')"
      echo "   $case_id failed. What should be is written (qa/test-cases.md:$line):"
      echo "      \"$words\""
      if [ -n "$tests" ]; then
        echo "      its end-to-end test: $tests"
        next="fix $case_id — it is no question: see its test fail in a run of autotests.sh made "\
"now, then fix, then see it pass (condition 7); where it cannot be seen red, the next /qa that "\
"passes it on the fixed work proves the fix"
      elif why="$(case_manual | awk -F'\t' -v wanted="$case_id" '$1 == wanted { print $2; exit }')"
           [ -n "$why" ]; then
        echo "      /qa marks it manual: $why"
        next="fix $case_id — it is no question: no end-to-end test can see it, so the next /qa "\
"that passes it on the changed work proves it (condition 7)"
        [ -n "$(jq -r '.work // ""' "$record")" ] || \
          next="$next; this record does not say which work /qa checked (work): have /qa add "\
"it — pr-post.sh work prints it — or no later /qa proves the fix"
      else
        echo "      no end-to-end test is marked for it"
        next="fix $case_id — it is no question: write its end-to-end test and mark the case "\
"(e2e: \`<test>\`), see it fail in a run of autotests.sh made now, then fix, then see it pass; "\
"where no end-to-end test can see it, /qa says so in the case (— manual: <why>), and the next "\
"/qa after the fix proves it"
      fi
    fi
    [ "$count" -lt 2 ] || \
      echo "      it failed in $count /qa of this task, each on other work: $runs"
    [ -z "$next" ] || next="$next; or, for a defect this task did not bring and does not fix "\
"now, name in the case the task of the tracker that takes it (— task: T-nnn), and write the "\
"defect into that task"
    if [ "$count" -ge 3 ]; then
      turn loop "$next; it failed again after each of $((count - 1)) fixes: before another "\
"fix, read what /qa saw each time and what each fix changed — autotests.sh stops the task "\
"there and says whose the stop is"
    elif [ "$count" -eq 2 ]; then
      turn loop "$next; it failed after a fix before: find why that fix did not hold first"
    else
      turn loop "$next"
    fi
  done < <(printf '%s' "$times" | jq -r '.[] | [.case, .times, (.runs | join(", "))] | @tsv')

  # Failures counted under no case: /qa writes the case of every failure. A record that
  # lists its items cannot hold one (qa_record_fault); one with counts alone says so when
  # it lists no case at all.
  line="$(jq -r '
    select((has("items") | not) and .failures == [])
    | ((.counts | objects | .fail) // 0) as $count
    | select($count > 0)
    | "   \($count) failed with no case among the failures"' "$record")" || return 1
  if [ -n "$line" ]; then
    said=true
    printf '%s\n' "$line"
    turn loop "have /qa write the case of each, then fix it"
  fi
  if jq -e 'any(.items[]?; .cause and .task)' "$record" >/dev/null; then
    echo "   For transferred gaps, check the merge conditions before repeating /qa."
  fi
  if qa_left_items "$record" unproven "unproven"; then
    said=true
    turn loop "an unproven item goes back to the work, which makes it provable unless transferred"
  fi
  if qa_left_items "$record" not_checked "not checked"; then
    said=true
    turn loop "restore what failed — a tool, a device — and run /qa again unless transferred"
  fi
  line="$(jq -r '
    [.items[]? | select(.verdict == "after_merge")]
    | select(length > 0)
    | "   \(length) to check after the merge — they do not hold it:",
      (.[] | "      \(.id) — \(.reason | sub("[.]$"; "")). Then: \(.check)")' "$record")" \
    || return 1
  if [ -n "$line" ]; then
    said=true
    printf '%s\n' "$line"
    if landing_opens_pull_request "$level"; then
      turn loop "they are checked right after the merge (/qa --after-merge $task_id)"
    else
      turn loop "nothing merges at LANDING=$level: what is put off stands in the report of "\
"the task"
    fi
  fi
  line="$(jq -r '
    [.items[]? | select(.verdict == "regression")]
    | select(length > 0)
    | "   \(length) left to regression testing — they hold nothing:",
      (.[] | "      \(.id) — \(.reason | sub("[.]$"; "")). Then: \(.check)")' "$record")" \
    || return 1
  if [ -n "$line" ]; then
    said=true
    printf '%s\n' "$line"
    turn loop "name them in the report of the task, as the checks that wait"
  fi
  line="$(jq -r "$JQ_NOT_CHECKED"'
    put_off_unlisted | select(. > 0)
    | "   \(.) put off until after the merge by a count alone: no item says its check, so "
      + "they count as not checked"' "$record")" || return 1
  if [ -n "$line" ]; then
    said=true
    printf '%s\n' "$line"
    turn loop "have /qa list each as an item, with its reason and the check that will be "\
"made then (items), or check it now"
  fi
  # What the loop decided, in decided.json beside the record, is no question.
  decided="$(jq -c '[.[]? | .what? | strings]' "$(dirname "$record")/decided.json" 2>/dev/null)"
  while IFS= read -r entry; do
    [ -n "$entry" ] || continue
    said=true
    qa_question "$entry"
  done < <(jq -c --argjson decided "${decided:-[]}" '.behaviour_without_requirement[]?
             | select(.what as $what | $decided | index($what) | not)' "$record")
  [ "$said" = true ] || echo "   nothing: every item passed"
}

# What the /qa of a task saw that no requirement, exit criterion or case describes, each
# once, the oldest first: a JSON array of {what, where}.
qa_questions() {
  local records decided
  records="$(qa_records_of "$1" 2>/dev/null)" || return 1
  decided="$(printf '%s' "$records" | jq -r '.[].run' | while IFS= read -r run; do
      [ ! -f "$run/decided.json" ] || jq -c '[.[]? | .what? | strings]' "$run/decided.json"
    done | jq -sc 'add // []')" || return 1
  printf '%s' "$records" | jq -c --argjson decided "$decided" '
    reduce .[].behaviour_without_requirement[]? as $seen ([];
      if any(.[]; .what == $seen.what) or ($decided | index($seen.what)) != null then .
      else . + [$seen] end)'
}

# One of them, as a line of `turn`: the one question a /qa leaves the user. `pr-post.sh qa`,
# right after /qa, is where it is said and where it is asked. With `named`, for the ends
# that come later and come again: the line names the question and says that it is not
# asked again there.
qa_question() {
  local seen
  seen="$(printf '%s' "$1" | jq -r '"\(.what) (\(.where))" | gsub("\\s+"; " ")')"
  seen="$seen — /qa saw it, and"
  if [ "${2:-}" = named ]; then
    turn user:what-should-be "$seen pr-post.sh qa, right after that /qa, is where it is "\
"asked, once: it is not asked again here"
  else
    turn user:what-should-be "$seen no requirement, exit criterion or case says what should "\
"happen: ask it once, in their words; the task does not wait for the answer unless one of its "\
"own criteria does. Where one answer is reasonable it is no question: the loop takes it, writes "\
"it into the case or the requirement, and lists it in decided.json beside the /qa record, "\
"[{\"what\": <as /qa wrote it>, \"written\": <where>}]"
  fi
}

# Those questions of a task, named at the end of a landing, of --check and of a merge. It
# prints nothing when there is none, and never stops what calls it: the conditions read the
# records. No record says that a question was asked or answered, so every such end names
# it, and none asks it.
qa_asks() {
  local questions entry
  questions="$(qa_questions "$1")" || return 0
  while IFS= read -r entry; do
    [ -z "$entry" ] || qa_question "$entry" named
  done < <(printf '%s' "$questions" | jq -c '.[]')
}

# ---------------------------------------------------------------------------
# The conditions of a review run. land.sh checks them before a commit; publish.sh before a merge at the pull request levels, as items of the merge
# contract; pr-post.sh shows them in the statuses it posts. Each reports through the caller's
# `refuse <condition> <reason> [<whose> <what>]`, which does not return, and names the
# condition by its number in land.sh; with the last two the caller ends with the line of
# `turn`.
# ---------------------------------------------------------------------------

# 1. The run directory is a completed review run. Missing files must never read as "nothing
#    was found" — that would let any empty directory authorise a commit.
#    Its gates.json and e2e.json are those of the autotests it stands on. The review's own files
#    are run_review_is_complete: the review's status on the pull request asks for those alone.
run_review_is_complete() {
  local run="$1" artifact
  for artifact in meta.json verdicts.json approved.json escalated.json; do
    [ -f "$run/$artifact" ] || \
      refuse 1 "$run has no $artifact — this is not a completed review run"
  done
}
run_is_complete() {
  run_review_is_complete "$1"
  [ -f "$(run_e2e_record "$1")" ] || \
    refuse 1 "$1 has no e2e.json — this is not a completed review run"
}

# 2. The run reviewed THIS tree, for THIS task. Any edit since the review — including the fix
#    that was supposed to be the last one — invalidates it. The run must belong to this task:
#    the maintainer triaged against one task's scope, and landing checks another's.
#    `.review/` (the harness apart) is outside the fingerprint, so nothing else would catch a
#    swapped task file. Both paths are absolute: review.sh resolves the path before recording
#    it, and the callers resolve their own argument the same way.
run_reviewed_this_tree() {
  local run="$1" task_file="$2" fingerprint="$3" recorded
  recorded="$(jq -r '.task_file // ""' "$run/meta.json")"
  [ -n "$recorded" ] || \
    refuse 2 "this run was made without a task file — its triage never saw a scope"
  [ "$recorded" = "$task_file" ] || refuse 2 "this run reviewed $recorded, not $task_file"
  recorded="$(jq -r '.tree_fingerprint // ""' "$run/meta.json")"
  [ -n "$recorded" ] || refuse 2 "$run/meta.json has no tree fingerprint"
  [ "$recorded" = "$fingerprint" ] || \
    refuse 2 "the tree changed after this review ran — run the autotests and the review again "\
"before landing"
}

# 3, end-to-end half, of a review or of the autotests. The run's end-to-end tests passed on this
#    tree, on every platform the tree ships, through the harness as it is now. Only files are read:
#    the devices ran in autotests.sh, and condition 2 binds that run to this tree, the harness
#    included: a change to the harness is in the reviewed diff and lands with the task. What is read
#    is the newest try of the run's tests, a repeat of them on the same work included
#    (run_e2e_record).
#    A change that reached none of E2E_PATHS ran no test (e2e-gate.sh unreached): its record
#    holds while the tree and E2E_PATHS are as the review found them. So does the record of a
#    pass that was kept, since only documents had changed after it (`kept`, e2e-gate.sh).
# Shared across the worktrees of this repository, scoped to one task and tested head.
pending_loop_status() {
  jq -nr --argjson wanted "$1" --argjson seen "$2" '
  [$wanted[] as $name | ([$seen[] | select(.name == $name)] | last) as $status
   | ([$seen[] | select(.name == ($name | sub("^loop/transfer-";"loop/e2e-")))] | last) as $raw
   | if ($name | startswith("loop/transfer-")) and $raw != null and
        (($raw.completedAt // $raw.startedAt // "") == "" or
         ($raw.completedAt // $raw.startedAt) >= ($status.completedAt // $status.startedAt // ""))
     then "verify the latest test result before applying a transfer"
     elif $status == null then "\($name) is not posted"
     elif $status.bucket != "pass" then "\($name): \($status.description // $status.bucket)"
     else empty end] | first // empty'
}

latest_checked_run() {
  local TASK_ID="$1" fingerprint="$2" merge_base="$3"
  grep -lF -- "$fingerprint" .review/runs/*/meta.json 2>/dev/null \
    | while IFS= read -r meta; do
        jq -c --arg id "$TASK_ID" --arg work "$fingerprint" --arg base "$merge_base" \
          --arg run "${meta%/meta.json}" 'select(.task == $id and .tree_fingerprint == $work
            and .merge_base == $base) | {time: (.time // 0), run: $run}' "$meta" 2>/dev/null
      done | jq -sr 'sort_by(.time) | last | .run // empty'
}

joint_result() {
  local root
  root="$(git rev-parse --git-common-dir)" || return 1
  if [ ! -d "$root/joint-results" ]; then echo null; return; fi
  python3 "$LIB_DIR/batch_decisions.py" read "$root/joint-results" "$1"
}

joint_links() {
  jq -r '.failures[]? | select(.critical==false and .followup!=null)
    | "- Follow-up: \(.followup) \(.test)"' <<<"$1"
}

# Read each linked GitHub issue once per publication check. A local task id
# still requires its tracker receipt, even if an issue has the same number.
joint_followups() {
  local repository="$1" report="$2" body="$3" receipts number issue numbers
  receipts='[]'
  if [ -f TASK_TRACKER.md ]; then
    receipts="$(tracker_tasks receipts | jq -ce 'map(select(startswith("#")|not))')" || return 1
  fi
  numbers="$(jq -er '[.failures[].followup | select(test("^#[1-9][0-9]*$"))
    | ltrimstr("#")] | unique | join(" ")' <<<"$report")" || return 1
  for number in $numbers; do
    issue="$(gh_repo_api "$repository" "issues/$number")" || return 1
    receipts="$(jq -ce --argjson old "$receipts" --arg n "$number" '
      select(.state=="open" and (.number|tostring)==$n and (has("pull_request")|not))
      | $old + [(.body | split("\n")[] | rtrimstr("\r"))
        | select(startswith("- Acceptance: ")) | "#"+$n+" "+.]' <<<"$issue")" || return 1
  done
  jq -e --arg body "$body" --argjson receipts "$receipts" '
    all(.failures[]; . as $row |
      $row.critical==false and
      ($receipts|index($row.followup+" - Acceptance: "+$row.test))!=null and
      ($body|split("\n")|index("- Follow-up: "+$row.followup+" "+$row.test))!=null)
    ' <<<"$report" >/dev/null
}

# Verify each failed test separately. This does not change the recorded result.
# A caller checking publication supplies the actual PR body as the second argument.
e2e_transfers() {
  local run="$1" record
  record="$(run_e2e_record "$run")"
  landing_opens_pull_request "$(landing_level .review/land.conf)" || return 1
  [ -s "$run/e2e-transfers.json" ] || return 1
  jq -ce --argjson open "$(tracker_tasks open)" --argjson receipts "$(tracker_tasks receipts)" \
    --arg body "${2:-}" --argjson publish "$([ "$#" -gt 1 ] && echo true || echo false)" \
    --slurpfile meta "$run/meta.json" --slurpfile moves "$run/e2e-transfers.json" '
    def present: type == "string" and test("\\S");
    select(.status=="red" and (.fingerprint|present) and .chosen==false
        and .task==$meta[0].task and $meta[0].gates.passed==true
        and (.environment|length)==0 and (.unmade|length)==0)
    | select((.reasons|length)>0 and (.platforms|length)>0)
    | . as $record
    | $meta[0].task as $task
    | select($task|present)
    | select(($moves|length)==1 and ($moves[0]|type)=="array")
    | select((.platforms|sort)==(.results|keys))
    | [.results|to_entries[] | .key as $p | .value.failed[] | [$p,.]] as $failed
    | select(($failed|length)>0 and ($failed|length)==($moves[0]|length))
    | select(all(.results[]; .skipped==[] and (.failed|type)=="array"
        and (.passed|type)=="array" and all(.failed[]; present) and
        (if .outcome=="pass" then .exit==0 and (.passed|length)>0 and .failed==[]
         else .outcome=="red" and (.failed|length)>0 and
              (.exit==0 or .exit==1 or .exit==65) end)))
    | select(all(.reasons[]; . as $why | any($failed[]; . as [$p,$t] |
        $why=="named but did not pass: \($t)" or
        $why=="\($p): failed: \($t)" or
        $why=="\($p): .review/e2e.sh exited \($record.results[$p].exit)")))
    | select(($failed|unique|length)==($failed|length))
    | [$failed[] as [$p,$t]
       | ([$moves[0][] | select(.task==$task and .fingerprint==$record.fingerprint
          and .platform==$p and .test==$t)] | select(length==1) | .[0]) as $m
       | select($m.critical==false and ($m.reason|present) and ($m.fix|present))
       | $m.followup as $id
       | select(($id|test("^T-[0-9]+$")) and ($open|index($id))!=null
                and ($task|split("+")|index($id))==null)
       | select(($receipts|index($id+" - Acceptance: "+$p+" "+$t))!=null)
       | select(($publish|not) or ($body|split("\n")|index("- Follow-up: "+$id+" "+$p+" "+$t))!=null)
       | $id] | select(length==($failed|length)) | unique' "$record"
}

run_e2e_passed() {
  local run="$1" fingerprint="$2" platforms_now record
  record="$(run_e2e_record "$run")"
  if jq -e '.status == "unreached"' "$record" >/dev/null 2>&1; then
    jq -e --arg fingerprint "$fingerprint" \
      --arg paths "$(read_conf .review/land.conf E2E_PATHS "")" \
      '.fingerprint == $fingerprint and .paths == $paths' "$record" >/dev/null 2>&1 || \
      refuse 3 "this run ran no end-to-end test, since the change reached none of E2E_PATHS, "\
"and E2E_PATHS of .review/land.conf has changed since — run the autotests and the review again"
    marks_checked_by_run "$run"
    return 0
  fi
  if jq -e --arg paths "$(read_conf .review/land.conf E2E_PATHS "")" \
      '.kept != null and (.paths // "") != $paths' "$record" >/dev/null 2>&1; then
    refuse 3 "this run kept the end-to-end tests of an earlier one, since only documents had "\
"changed, and E2E_PATHS of .review/land.conf has changed since — run the autotests and the "\
"review again"
  fi
  platforms_now="$(platforms | jq -R . | jq -sc .)"
  if [ -f "$run/e2e-transfers.json" ] && e2e_transfers "$run" >/dev/null &&
     jq -e --arg fingerprint "$fingerprint" --argjson need "$platforms_now" \
       '.fingerprint==$fingerprint and (.platforms|sort)==($need|sort)' "$record" >/dev/null; then
    run_e2e_checked_now "$run"
    return 0
  fi
  jq -e --arg fingerprint "$fingerprint" --argjson need "$platforms_now" \
    '.status == "pass" and .fingerprint == $fingerprint and (($need - .platforms) | length) == 0' \
    "$record" >/dev/null 2>&1 || \
    refuse 3 "the end-to-end tests of this run did not pass on every platform the tree ships: "\
"$(printf '%s' "$platforms_now" | jq -r 'join(" ")')"
  run_e2e_checked_now "$run"
}

# The half of condition 3 that a platform's own tests answer to as well, whatever the other
# platforms came to: the harness is `.review/e2e.sh` and any `.review/e2e-*` it calls, each
# now as it ran (recorded before the run), `.review/e2e.sh` there; and every mark of
# qa/test-cases.md was one the run was checked against.
run_e2e_checked_now() {
  local run="$1" harness_now
  harness_now="$(harness_blobs)"
  case "$harness_now" in *" .review/e2e.sh"*) ;; *) harness_now="" ;; esac
  [ -n "$harness_now" ] && \
    [ "$(jq -r '.harness // ""' "$(run_e2e_record "$run")")" = "$harness_now" ] || \
    refuse 3 ".review/e2e.sh, or a .review/e2e-* beside it, is not as it ran — run the autotests "\
"and the review again"
  marks_checked_by_run "$run"
}

# Every test a case of qa/test-cases.md names now, under that case, was one the run was
# checked against. The cases are one of the loop's own files, outside condition 2: a mark
# written since the run names a test no run has seen pass. land.sh checks it again after the
# gates, which run between here and the commit.
marks_checked_by_run() {
  local run="$1" now unchecked record
  record="$(run_e2e_record "$run")"
  now="$(case_marks | marks_json)" || refuse 3 "could not read the marks of qa/test-cases.md"
  unchecked="$(jq -r --argjson now "$now" \
    '$now - (.marks // []) | map("\(.case) \(.test)") | join(", ")' "$record")" || \
    refuse 3 "$record is unreadable"
  [ -z "$unchecked" ] || \
    refuse 3 "qa/test-cases.md names end-to-end tests this run was not checked against: "\
"$unchecked — run the autotests and the review again before landing"
}

# 4. No accepted finding at or above the threshold of the run that produced the verdicts, so
#    no later check applies a different bar than the review did.
run_has_no_findings() {
  local run="$1" threshold count
  threshold="$(jq -r '.threshold // "major"' "$run/meta.json")"
  count="$(require_array_length "$run/approved.json")" || \
    refuse 4 "approved.json is unreadable — refusing to assume it is empty"
  transfers_still_open "$run" || refuse 4 "an earlier transfer changed — review again"
  count=$((count - $(review_moves "$run" | jq length)))
  [ "$count" -eq 0 ] || refuse 4 "$count accepted finding(s) at or above $threshold are unresolved"
}

# 5. No pending escalation. An escalation is answered, not waited out. The answer is recorded
#    in escalations-answered.json — one entry per escalated finding — and only then does
#    landing proceed. Without this an escalated finding (every replication finding, for one)
#    could never land at all: re-running the review reproduces it.
run_escalations_answered() {
  local run="$1" count answers="$1/escalations-answered.json" unanswered
  count="$(require_array_length "$run/escalated.json")" || \
    refuse 5 "escalated.json is unreadable — refusing to assume it is empty"
  [ "$count" -gt 0 ] || return 0
  [ -f "$answers" ] || \
    refuse 5 "$count escalation(s) are waiting for an answer — record the answers in $answers"
  # The same discipline conditions 4 and 5 apply above, and for the same reason: a jq that
  # dies on a malformed answers file prints nothing, and nothing is indistinguishable from "no
  # unanswered escalations". That is the exact fail-open this whole section exists to
  # prevent, so the file is proved to be a JSON array first, and the query's own exit status
  # is checked after.
  require_array_length "$answers" >/dev/null || \
    refuse 5 "$answers is unreadable — refusing to assume the escalations were answered"
  unanswered="$(jq -r --slurpfile answers "$answers" '
    [ .[] | select(.finding_id as $id
        | ([$answers[0][] | select((.resolution // "") != "") | .finding_id] | index($id)) == null)
      | .finding_id ] | join(", ")' "$run/escalated.json")" || \
    refuse 5 "could not read the escalation answers in $answers — "\
"refusing to assume they are answered"
  [ -z "$unanswered" ] || refuse 5 "escalation(s) with no recorded answer: $unanswered"
}

# 7. Every exit criterion carries an explicit verification claim. Machine-checkable criteria
#    belong in gates; the rest must at least be stated, so the claim lands in the commit and
#    can be audited later. A task may have none: criteria are gathered before a task starts,
#    never written at its start. A claim that starts with
#    `after the merge:` is not made yet: what follows the colon is the id of an item /qa
#    put off until then (qa_after_merge_items), whose result after the merge is the evidence.
#    One that starts with `regression:` names an item /qa left to regression testing
#    (qa_regression_items) the same way.
criteria_verified() {
  local unverified later put_off waiting unnamed
  unverified="$(jq -r '[.exit_criteria[] | select((.verified_by // "") == "")] | length' "$1")"
  [ "$unverified" -eq 0 ] || \
    refuse 7 "$unverified exit criterion/criteria have no verified_by claim"
  later="$(jq -c '[.exit_criteria[] | select(.verified_by | strings
                    | startswith("after the merge:") or startswith("regression:"))]' "$1")"
  [ "$later" != "[]" ] || return 0
  put_off="$(qa_after_merge_items "$(jq -r '.id' "$1")")" \
    && waiting="$(qa_regression_items "$(jq -r '.id' "$1")")" || \
    refuse 7 "a qa.json is unreadable or not {task, failures: [{case: TC-id}]}, or its items "\
"do not hold — refusing to read what /qa put off; the line before this one says what"
  unnamed="$(jq -rn --argjson later "$later" --argjson put_off "$put_off" \
    --argjson waiting "$waiting" '
    [$later[]
     | (.verified_by | startswith("regression:")) as $waits
     | (.verified_by | sub("^(after the merge|regression):\\s*"; "") | sub("\\s+$"; "")) as $id
     | select(any((if $waits then $waiting else $put_off end)[]; .id == $id) | not)
     | "\(.text // "with no text")\t\($waits)"]
    | first // empty')"
  [ -n "$unnamed" ] || return 0
  [ "${unnamed##*$'\t'}" = false ] || \
    refuse 7 "the criterion '${unnamed%$'\t'*}' is left to regression testing and names no item "\
"/qa left to it (regression: <the item's id>)" loop \
"have /qa record the item with its check, or claim what was checked"
  refuse 7 "the criterion '${unnamed%$'\t'*}' is put off until after the merge and names no "\
"item /qa put off until then (after the merge: <the item's id>)" loop \
"have /qa record the item with its check, or claim what was checked"
}

# 7, /qa. /qa checked the task, and each failure it recorded — in a qa.json, or in the
#    qa_failures an e2e.json of this task took from one, which outlasts a qa.json rewritten or
#    removed — is proven. For each failing case the first of these that holds decides:
#    A disposition or skipped test does not show the failure was fixed.
#    - its case names a task of the tracker that takes the defect (case_tasks), open and
#      none of this task's ids, and the case's mark was not taken off (below): proven. Its
#      test and its fix are that task's, and so is taking the task off the case.
#    - it has no marked test now and a run of the task recorded one for it: the mark was
#      taken off a failing case, and nothing proves it.
#    - it has a marked test: that test failed in a try of another run of this task made
#      after /qa recorded the failure — the run's own or a repeat's (run_e2e_tries) —, and
#      passes on the same platform with the same parameters in the newest try of this run.
#      The red side may also be the tests of now
#      run on the version /qa failed (e2e-before.json of e2e-gate.sh before). The
#      words of the case are those the newest /qa that failed it failed it with (cases.json
#      beside its record, kept by pr-post.sh qa), or, where none was kept, those the oldest
#      such red try recorded (cases in its e2e.json; a run made before they were recorded is
#      not compared): a case reworded since /qa failed it proves nothing. A test red and
#      then green in tries of this run, or of the autotests it stands on, proves no fix. Where
#      no try was red — the test was wrong itself, runs on no platform of the review, or sees
#      nothing of the defect — the next item decides, once the words of the case are those it
#      failed with.
#    - it has no red side, or no test and says why none can see it (case_manual): a later
#      /qa passed it. The newest /qa record of
#      the task with items of the case passed them all — and among them each item of the
#      case that failed in the failing record (`TC-id on <platform>`): a pass on another
#      platform proves nothing, and an item that passed then is not asked again —, is
#      newer than the newest record that lists the case in failures, and is of other work
#      than that one, both works known: pr-post.sh work prints the work at every level.
#      The refusal names each item that is not passed, or failed and is not there. A record
#      of before /qa listed its items counts beside a failing record of that kind, where no
#      later record lists items of the case: it does not fail the case.
#    - anything else is not proven.
#    No test stays skipped for the task. Every record is read: an unreadable one refuses,
#    never reads as "no failures".
qa_failures_proven() {
  local run="$1" task_id="$2" records record tags task still runs failures now
  local case_id tests manual moved digests kept verdict reason folder
  local unproven="" unpassed="" lost="" reworded=""
  records="$(qa_records_of "$task_id")" || \
    refuse 7 "a qa.json is unreadable or not {task, failures: [{case: TC-id}]}, or its items "\
"do not hold — refusing to read it as no failures; the line before this one says what"
  if [ "$records" = '[]' ] && ! batch_review "$run" "${TASK_FILE:-}"; then
    refuse 7 "no /qa record (qa.json) for $task_id — /qa has not checked this task"
  fi

  tags="$(skip_tags)"
  [ $? -le 1 ] || refuse 7 "could not search the tree for skipped end-to-end tests"
  for task in $(printf '%s' "$task_id" | tr '+' ' '); do
    still="$(printf '%s\n' "$tags" | awk -F'\t' -v task="$task" '
      { split($1, tag, ": "); n = split(tag[1], ids, "+")
        for (i = 1; i <= n; i++)
          if (("id:" ids[i]) == ("id:" task)) { cases = cases " " tag[2]; files = files " " $2 } }
      END { if (cases != "")
              print substr(cases, 2) " is still skipped for " task " — make it pass:" files }')"
    [ -z "$still" ] || refuse 7 "the end-to-end test of $still"
  done

  [ "$records" != '[]' ] || return 0
  # Every try of every run, each a record of its own: the run's e2e.json and each repeat's.
  # A try of the run that is landed, or of the autotests it stands on, is never the red side
  # (`landed`).
  runs="$(for folder in .review/runs/*/; do
      folder="${folder%/}"
      { run_e2e_tries "$folder"
        [ ! -f "$folder/e2e-before.json" ] || printf '%s\n' "$folder/e2e-before.json"
      } | while IFS= read -r record; do
        jq -c --arg run "${record#.review/runs/}" --arg folder "$(basename "$folder")" \
          --arg landed "$(basename "$run")" --arg under "$(jq -r '.autotests // ""' \
            "$run/meta.json" 2>/dev/null)" \
          '. + {run: ($run | sub("/e2e.json$"; "")),
                landed: (($folder == $landed or $folder == $under) and .before == null)}' \
          "$record" || exit 1
      done || exit 1
    done | jq -sc --arg id "$task_id" '[.[] | select(.task == $id)
      | {run, landed, time: .time, passed: (.status == "pass"), qa: (.qa_failures // []),
         failed: [(.results // {} | to_entries[]) as $p | $p.value.failed[]?
                  | {platform: $p.key, test: .}], marks, cases: (.cases // {})}]')" || \
    refuse 7 "an e2e.json is unreadable — refusing to read it as no failures"
  # Map each automated attempt by the wording it recorded. A later
  # occupant of the same number has its own evidence, even without QA.
  runs="$(jq -nc --argjson records "$records" --argjson runs "$runs" \
    --argjson current_marks "$(case_marks | marks_json)" "$JQ_HIT"'
     def owners($marks; $test):
       [$marks[]? | select(.test as $id | $test | hit($id)) | .case] | unique;
     def assign:
       .marks as $marks
       | .failed |= map(.test as $test | .owners = owners($marks; $test)
           | if .owners == [] then .owners = owners($current_marks; $test) else . end);
     [$records[] as $r | ($r.renumbered // {}) | to_entries[]
       | {old:.key, new:.value, words:$r.original_words[.key]}] as $moves
     | [$records[].failures[].case] as $failing
     | def current($cases; $passed): . as $was
       | [$moves[] | select(.old == $was)
          | select(($cases[$was] != null and .words == $cases[$was]) or
                   (($cases[$was] == null or $passed) and ($failing | index($was)) == null)) | .new] | unique
       | if length == 1 then .[0] else $was end;
     # A retry carries outstanding numbers. Only a failure of this
     # scenario can make the new wording evidence against the old number.
     [$runs[] | assign | .failed as $failed
       | def remap($cases): . as $id
         | current($cases; all($failed[]; .owners != [] and (.owners | index($id)) == null));
       .cases as $cases | .qa as $original | .qa |= (map(remap($cases)) | unique)
       | .failed |= map(.owners |= (map(remap($cases)) | unique))
       # A renumbering already proved the old wording against the QA snapshot.
       # A digest under the destination number belongs to its previous occupant.
       | .qa as $mapped | .cases |= with_entries(select(.key as $id |
           ($original | index($id)) != null or ($mapped | index($id)) == null))
       | if .marks == null then . else .marks |= map(
           if (.case as $id | $original | index($id)) != null then .case |= remap($cases) else . end) end]')" || refuse 7 "could not gather the /qa failures of $task_id"
  failures="$(jq -nc --argjson records "$records" --argjson runs "$runs" \
    '[$records[].failures[].case] + [$runs[].qa[]] | unique')" || \
    refuse 7 "could not gather the /qa failures of $task_id"
  # A run that never got as far as its end-to-end tests saw nothing pass. What passed is
  # the newest try of the run's tests, a repeat of them included (run_e2e_record).
  now='{}'
  if [ -f "$(run_e2e_record "$run")" ]; then
    now="$(jq -c '{results: (.results // {}), time: (if .kept == null then .time else .kept.time end)}' \
      "$(run_e2e_record "$run")")" || refuse 7 "$(run_e2e_record "$run") is unreadable"
  fi
  if [ -f "$run/escalations-answered.json" ]; then
    require_array_length "$run/escalations-answered.json" >/dev/null &&
    jq -e 'all(.[]; type == "object")' "$run/escalations-answered.json" >/dev/null ||
      refuse 7 "$run/escalations-answered.json is unreadable"
  fi
  manual="$(case_manual | cut -f1 | jq -R . | jq -sc .)" || \
    refuse 7 "could not read the cases of qa/test-cases.md"
  moved="$(cases_moved "$task_id")" || \
    refuse 7 "could not read the cases of qa/test-cases.md or the tasks of TASK_TRACKER.md"
  digests="$(case_digests)" || refuse 7 "could not read the cases of qa/test-cases.md"
  # The words each failing case had when /qa failed it, the newest such /qa last. Those of a
  # renumbered case are its words of now, but for the number: that is how it was found.
  # A later run may be the only remaining record of the failure ID.
  # Never attribute another task's snapshot by case number alone.
  local recovered
  recovered='[]'
  if [ "$moved" != '[]' ]; then
    recovered="$(for folder in .review/runs/*/cases.json; do
        [ -f "$folder" ] || continue
        folder="${folder%/cases.json}"
        [ ! -f "$folder/qa.json" ] || continue
        local owner="$folder/cases-task.json"
        [ -f "$owner" ] || owner="$folder/meta.json"
        [ -f "$owner" ] || continue
        jq -c --arg task "$task_id" --arg run "$folder" \
          'select(.task == $task) | $run' "$owner" || exit 1
      done | jq -sc .)" || refuse 7 "cannot identify the task of a saved QA snapshot"
  fi
  # A repeat can still name a failed case after the QA report was amended
  # or removed. Read its parent snapshot once, alongside surviving reports.
  kept="$(jq -nc --argjson records "$records" --argjson runs "$runs" --argjson moved "$moved" \
      --argjson recovered "$recovered" '
      # A failure can survive in either source independently. Search only
      # snapshots owned by this task, with the full set of transferred IDs.
      (([$records[].failures[].case] + [$runs[].qa[]]) | unique
        | map(select(. as $id | $moved | index($id)))) as $wanted
      | ([$runs[] | select(any(.qa[]; . as $id | $wanted | index($id)))
           | ".review/runs/" + (.run | split("/") | first)] + $recovered | unique) as $folders
      | ($records + [($folders - [$records[].run])[] | {run:., failures:[]}])[]
      # A renumbered snapshot belongs to its destination alone. The old
      # number may now have a separate failure in a later report.
      | .extra = ($wanted - ((.renumbered // {}) | keys))' |
    while IFS= read -r record; do
      folder="$(printf '%s' "$record" | jq -r '.run')"
      [ -f "$folder/cases.json" ] || continue
      printf '%s' "$record" | jq -c --slurpfile kept "$folder/cases.json" \
        --argjson digests "$digests" '(.run | split("/") | last) as $run
         | ((.renumbered // {}) | to_entries | map({(.value): .key}) | add // {}) as $was
         | ((.failures | map(.case)) + .extra)
         | unique | [.[] as $case | $kept[0][$was[$case] // $case] | strings
            | {($case): {digest: (if $was[$case] then $digests[$case] else . end), run: $run}}]
         | add // {}' || exit 1
    done | jq -sc '.')" || \
    refuse 7 "a cases.json beside a qa.json of $task_id is unreadable — pr-post.sh qa writes it"

  for case_id in $(printf '%s' "$failures" | jq -r '.[]'); do
    tests="$(case_tests "$case_id" | jq -R . | jq -sc .)" ||
      refuse 7 "could not read the tests of $case_id"
    # proven, lost, unpassed or `unpassed <the items>`, `words <run>`, or anything else:
    # not proven. A query that dies proves nothing.
    verdict="$(jq -rn --argjson tests "$tests" --argjson runs "$runs" --argjson now "$now" \
          --argjson records "$records" \
          --argjson manual "$manual" --argjson digests "$digests" --argjson snapshots "$kept" \
          --argjson moved "$moved" --arg case "$case_id" \
          "$JQ_HIT$JQ_OF_CASE"'
      def matches($ids): .test as $test | any($ids[]; . as $id | $test | hit($id));
      def marked: matches($tests);
      # Unknown historical ownership cannot clear a conflicting snapshot.
      def case_failures:
        .failed |= map(select(.owners == [] or (.owners | index($case)) != null));
      def passed:
        .test as $test | $now.results[.platform]
        | any(.passed[]?; . == $test) and all(.skipped[]?, .failed[]?; . != $test);
      def newer_than($reds):
        ($now.time | type) == "number"
        and all($reds[]; (.time | type) == "number" and .time < $now.time)
        and all($records[] | select(any(.failures[]; .case == $case));
                (.time | type) == "number" and .time < $now.time);
      def passed_later:
        ([$records[] | select(any(.failures[]; .case == $case))] | last) as $failed
        | ([$records[] | select(any(.items[]?; .id | of_case($case)))] | last) as $checked
        | ([$records[] | select($failed != null and (has("items") | not)
                                and ($failed | has("items") | not)
                                and ($checked == null
                                     or ($checked.time // 0) <= ($failed.time // 0))
                                and (.time | type) == "number" and .time > $failed.time
                                and ($failed.work // "") != "" and (.work // "") != ""
                                and .work != $failed.work)] | last) as $plain
        | if any($records[]; any(.failures[]; .case == $case) and (.time | type) != "number")
          then "unpassed"
          elif $failed != null and $checked != null
             and ($checked.time | type) == "number" and $checked.time > $failed.time
             and ($failed.work // "") != "" and ($checked.work // "") != ""
             and $checked.work != $failed.work
          then
            ($checked.run | split("/") | last) as $later
            | [($checked.items[] | select(.id | of_case($case)) | select(.verdict != "pass")
                | "item \(.id) says \(.verdict) in \($later)"),
               ($failed.items[]? | select(.verdict == "fail") | .id
                | select(of_case($case) and . != $case)
                | select(. as $id | any($checked.items[]; .id == $id) | not)
                | "item \(.) failed in \($failed.run | split("/") | last) and is not among "
                  + "the items of \($later)")] as $missing
            | if $missing == [] then "proven" else "unpassed \($missing | join(", "))" end
          elif $plain != null then "proven"
          else "unpassed" end;
      def first_snapshot:
        map(select(.cases[$case] != null)) | first
        | if . != null then {digest: .cases[$case], run} else null end;
      # Keep ordinary red-to-green proof on the current test list.
      # Historical ownership applies only when moving a failure.
      ([$runs[] | select((.qa | index($case)) != null)
         | if ($moved | index($case)) != null then
             # Keep the snapshot even if only another scenario failed.
             case_failures
           else . end]
        | sort_by(.time)) as $history
      | ($history | map(select((.landed | not) and any(.failed[]; marked)))) as $reds
      | ($snapshots | add // {}) as $kept
      | ($kept[$case] // ($reds | first_snapshot)) as $said
      | if ($tests | length) == 0 and any($runs[]; any(.marks[]?; .case == $case)) then "lost"
      elif ($moved | index($case)) != null then
        # A passing run repeats outstanding IDs with the wording at run time.
        # Use the first known wording and every direct failure, not later passes.
        ([$snapshots[][$case] | objects]) as $direct
        | ($records | map(select(any(.failures[]; .case == $case)))) as $reports
        # A run with its own QA snapshot has a direct source for the words.
        # When that pairing was lost, the earliest outstanding record can be
        # the only evidence left before a later report reused the number.
        | [($history | map(select(. as $attempt | any($direct[];
               .run == ($attempt.run | split("/") | first)))) | length == 0) as $orphan
           | (if $orphan then
                $history | map(select($reports == [] or .time <= $reports[0].time)) | first_snapshot
              else empty end),
            ($reports | to_entries[] | .key as $i | .value as $report
             | select(all($direct[]; .run != ($report.run | split("/") | last)))
             | $history | map(select(.time >= ($report.time // 0)
                 and ($reports[$i+1] == null or .time < $reports[$i+1].time)))
             | first_snapshot
           )] as $fallback
        | ([($direct[], $fallback[],
           ($history[] | select(.failed | length > 0) | {digest: .cases[$case], run}))
          | select(.digest != null and .digest != $digests[$case])] | first) as $changed
        | if $changed != null then "words \($changed.run)" else "proven" end
      elif ($tests | length) > 0 then
        if ($reds | length) == 0 then
            if $kept[$case] != null and $digests[$case] != null
               and $kept[$case].digest != $digests[$case]
            then "words \($kept[$case].run)"
            else passed_later
              | if . == "proven" then .
                elif startswith("unpassed ") then "unproven " + ltrimstr("unpassed ")
                else "unproven" end
            end
          elif (newer_than($reds) | not) or any($reds[].failed[]; marked and (passed | not))
            then "unproven"
          elif $said != null and $digests[$case] != null and $said.digest != $digests[$case]
            then "words \($said.run)"
          else "proven" end
      elif ($manual | index($case)) != null then passed_later
      else "unproven" end' 2>/dev/null)"
    case "$verdict" in
      proven) ;;
      lost) lost="$lost $case_id" ;;
      unpassed) unpassed="$unpassed${unpassed:+,} $case_id" ;;
      "unpassed "*) unpassed="$unpassed${unpassed:+,} $case_id (${verdict#unpassed })" ;;
      "words "*) reworded="$reworded${reworded:+,} $case_id (as recorded in ${verdict#words })" ;;
      "unproven "*) unproven="$unproven $case_id (${verdict#unproven })" ;;
      *) unproven="$unproven $case_id" ;;
    esac
  done
  reason=""
  [ -z "$unproven" ] || reason="without an end-to-end test seen red, then green:$unproven"
  [ -z "$unpassed" ] || reason="${reason:+$reason; }of a case /qa marks manual, not passed by "\
"a later /qa on other work:$unpassed"
  [ -z "$lost" ] || \
    reason="${reason:+$reason; }lost its end-to-end test after /qa failed it:$lost"
  [ -z "$reworded" ] || \
    reason="${reason:+$reason; }whose words changed since /qa failed it:$reworded"
  [ -z "$reason" ] || \
    refuse 7 "a /qa failure $reason" loop \
"fix it — the case says what is to be seen, so this is no question: mark the case with its "\
"test (e2e: \`<test>\`), see it fail in a run of $task_id made after /qa recorded it, or on the "\
"version /qa failed (e2e-gate.sh before .review/runs/before-$task_id $task_id <test-file>...), "\
"then pass; "\
"a defect this task did not bring and does not fix now goes to the task of the tracker that "\
"takes it, named in its case (— task: T-nnn), and that task writes its test; "\
"a case whose test cannot be seen red — the test was wrong, or sees nothing of the defect — "\
"and a case no end-to-end test can see, which /qa marks — manual: <why>, is proven by the next "\
"/qa "\
"that passes it after the fix, each /qa recording the work it checked (pr-post.sh work prints "\
"it); a mark stays on a failing case, and so do its words"
}

# The /qa records of a task (qa_records_of), each with `whole`: whether it checked the whole
# pull request. A record whose `head` HEAD stands on did when its `since` is the merge base
# of that head and the base branch, or a commit before it, and the head is not on the base
# branch: a merge of the base branch into the task's branch moves the merge base of HEAD,
# and the record stays of the whole pull request as it was then. A record whose head HEAD
# does not stand on — the branch was rewritten by hand — did when its `since` is the merge
# base as it is now. qa_records_marked <task-id> <base-ref>.
qa_records_marked() {
  local records whole="" run since head base now
  records="$(qa_records_of "$1")" || return 1
  now="$(git merge-base "$2" HEAD 2>/dev/null)" || now=""
  while IFS=$'\t' read -r run since head; do
    [ -n "$run" ] || continue
    case "$since" in *[!0-9a-f]*) continue ;; esac
    case "$head" in *[!0-9a-f]*) head="" ;; esac
    head="$(git rev-parse -q --verify "$head^{commit}" 2>/dev/null)" || head=""
    if [ -n "$head" ] && git merge-base --is-ancestor "$head" HEAD 2>/dev/null; then
      base="$(git merge-base "$2" "$head" 2>/dev/null)" || continue
      [ "$base" != "$head" ] || continue
      git merge-base --is-ancestor "$since" "$base" 2>/dev/null || continue
    else
      [ "$since" = "$now" ] || continue
    fi
    whole="$whole$run"$'\n'
  done < <(printf '%s' "$records" | jq -r '
    .[] | [.run, (.since, .head | if type == "string" and . != "" then . else "-" end)] | @tsv')
  printf '%s' "$records" | jq -c --arg whole "$whole" '
    ($whole | split("\n")) as $whole | map(.run as $run | . + {whole: any($whole[]; . == $run)})'
}

# What changed in the work, as it is in the tree, since the newest /qa of the records
# given: the `since` of the /qa that checks it, a tab, and words that go on the refusal.
# Nothing when that record names no commit HEAD stands on, or no file differs from it. A
# file is of the pull request's change when the pull request changes it now or changed it
# at that /qa; any other that differs is as the base branch has it, then and now.
# qa_came_since <records> <merge-base> <base-ref>.
qa_came_since() {
  local run head base tree changed own
  IFS=$'\t' read -r run head < <(printf '%s' "$1" | jq -r '
    last // empty | [.run, (.head | if type == "string" and . != "" then . else "-" end)] | @tsv')
  case "$head" in "" | *[!0-9a-f]*) return 0 ;; esac
  git merge-base --is-ancestor "$head" HEAD 2>/dev/null || return 0
  base="$(git merge-base "$3" "$head" 2>/dev/null)" || return 0
  tree="$(work_tree_id)" || return 0
  changed="$(task_files_between "$head" "$tree" | tr '\0' '\n' | sort -u)"
  [ -n "$changed" ] || return 0
  own="$(printf '%s\n' "$changed" \
    | comm -12 - <({ task_files_between "$2" "$tree"; task_files_between "$base" "$head"; } \
                    | tr '\0' '\n' | sort -u) | tr '\n' ' ')"
  if [ -n "$own" ]; then
    printf '%s\tsince %s these files of the pull request'"'"'s change have changed: %s\n' \
      "$head" "$(basename "$run")" "${own% }"
  else
    printf '%s\tsince %s the work changed only in files the pull request never changed: '\
'they are as %s has them\n' "$head" "$(basename "$run")" "${3#refs/remotes/*/}"
  fi
}

# 7, /qa at the pull request levels. The newest qa.json of the task, by the time inside it,
#    checked the work as it is now, and one of them checked the whole pull request: its
#    change since the merge base (qa_records_marked). A /qa after a fix, or after a merge of
#    the base branch, checks only what that can reach.
qa_checked_this_work() {
  local task_id="$1" fingerprint="$2" merge_base="$3" base_ref="$4" records came="" since=""
  records="$(qa_records_marked "$task_id" "$base_ref")" || \
    refuse 7 "a qa.json is unreadable or not {task, failures: [{case: TC-id}]}, or its items "\
"do not hold — refusing to read it as no failures; the line before this one says what"
  if ! printf '%s' "$records" | jq -e --arg work "$fingerprint" 'last.work == $work' >/dev/null
  then
    # The /qa that checks it is one after a fix only where one checked the whole pull request.
    printf '%s' "$records" | jq -e 'any(.[]; .whole)' >/dev/null || \
      refuse 7 "/qa has not checked this work of $task_id: its newest qa.json is of other "\
"work, or there is none" loop "run /qa of the whole pull request: none checked it"
    IFS=$'\t' read -r since came <<<"$(qa_came_since "$records" "$merge_base" "$base_ref")"
    [ -n "$since" ] || \
      refuse 7 "/qa has not checked this work of $task_id: its newest qa.json is of other "\
"work, or there is none"
    refuse 7 "/qa has not checked this work of $task_id: $came" \
      loop "run /qa on what came since, as after a fix: its since is $since"
  fi
  printf '%s' "$records" | jq -e 'any(.[]; .whole)' >/dev/null || \
    refuse 7 "no /qa of $task_id checked the whole pull request: of no qa.json is since the "\
"merge base of its head and ${base_ref#refs/remotes/*/}"
  # How far /qa went, and why, and what came of each item, are part of the record: a /qa
  # that never chose between the cases the change can reach and a full regression has not
  # done its first step.
  printf '%s' "$records" | jq -e '
    def told: (.extent == "reachable" or .extent == "full") and ((.reason // "") != "")
      and all(["pass", "fail", "unproven", "not_checked"][] as $key
              | .counts[$key]; type == "number");
    (last | told) and any(.[] | select(.whole); told)' >/dev/null || \
    refuse 7 "$(printf '%s' "$records" | jq -r '
      [last, (map(select(.whole)) | last)] | map(.run | split("/") | last)
      | unique | join(" or ")') does not say how far /qa went and what came of it: "\
"extent (reachable or full), reason, and counts of pass, fail, unproven and not_checked"
}

# 7, /qa at the pull request levels, continued. No /qa since the newest complete one of the
# whole pull request left anything unproven or not checked, or the user accepted what it
# left, in <its folder>/open-answered.json: {"by": "human", "answer": "accepted-as-is"}. It
# keeps no words; a record made before, which holds some, is read as it is
# (qa_open_accepted). A /qa after a fix checks only what the fix can reach, so what an
# earlier one left open goes away only with a later /qa of the whole pull request or with
# the user's acceptance. A repeated gap caused by the environment or unchanged behaviour
# can instead go to a different open task after two whole checks. An item put off until after the merge is in neither count:
# the merge does not wait on it, and owes its check (owe_after_merge). A count of items put
# off that no item backs is among those not checked (JQ_NOT_CHECKED), and the refusal says
# how many of them are such.
#
# The refusal names the open items when the record lists them, and says whose turn it is.
# It is the loop's first, and its line says what applies to what the record left: an
# unproven item goes back to the work; what a tool or a device kept from being checked is
# restored, and an item that can be checked only after the merge is one /qa records as put
# off until then; a count of items put off that no item backs gets its items. Then /qa
# checks the whole pull request again. It is the user's once the loop has tried again,
# which is read of each item by its id: every item that the newest /qa of the whole pull
# request left open was left open by a record of the task before it too, and the user
# accepted nothing beside that record. An item that is open for the first time keeps the
# stop the loop's. A record of counts alone names no item, so it is read by its counts:
# such a record tried again when any record before it left something open, and an older
# one of that form left open whatever a newer one lists.
qa_open_accepted() {
  json_holds '.by == "human" and .answer == "accepted-as-is"' "$1/open-answered.json"
}
qa_left_nothing_open() {
  local task_id="$1" records landed_at accepted open run counts tried detail
  local unproven unchecked unlisted next
  records="$(qa_records_marked "$task_id" "$2")" || \
    refuse 7 "a qa.json is unreadable or not {task, failures: [{case: TC-id}]}, or its items "\
"do not hold; the line before this one says what"
  landed_at="$(task_landed_at "$task_id")"
  accepted="$(printf '%s' "$records" | jq -r '.[].run' | while IFS= read -r run; do
      ! qa_open_accepted "$run" || printf '%s\n' "$run"
    done | jq -R . | jq -sc .)"
  open="$(printf '%s' "$records" | jq -r \
    --argjson after "${landed_at:-0}" --argjson accepted "${accepted:-[]}" \
    --arg task "$task_id" --argjson tracker "$(tracker_tasks open)" \
    --argjson taken "$(tracker_tasks receipts)" \
    "$JQ_NOT_CHECKED$JQ_LANDED_SINCE$JQ_DESTINATION"'
    def left: (.counts.unproven // 0) + not_checked;
    def open_items: [.items[]? | select(.verdict == "unproven" or .verdict == "not_checked")];
    def by_counts: (.items | type) != "array" or (open_items | length) == 0;
    def distinct_ids: (.items | unique_by(.id) | length) == (.items | length);
    def transferred($previous):
      . as $item
      | (.cause == "environment" or .cause == "unchanged")
        and (.reason | type == "string" and test("\\S"))
        and any(.task | destination($task; $tracker); true)
        and .required == false
        and ($taken | index($item.task + " - QA " + $task + ": " + $item.id)) != null
        and any($previous | open_items[]; .id == $item.id and .required == false);
    def left_before($id):
      by_counts or ((.run as $run | all($accepted[]; . != $run))
                    and any(open_items[]; .id == $id));
    ([to_entries[] | select(.value.whole and (.value.counts | type) == "object")
      | .key] | last // 0) as $from
    | ([.[:$from][] | select(.whole and landed_since($after))] | last) as $previous
    | [.[:$from][] | select(landed_since($after) and left > 0)] as $older
    | .[$from:] | to_entries[] | .key as $at | .value | select(left > 0)
    | if $at == 0 and .whole and ($previous != null)
         and ($previous.run as $run | all($accepted[]; . != $run))
         and (open_items | length) == left and distinct_ids
         and ($previous | (.items | type) == "array" and distinct_ids)
      then reduce (open_items[] | select(transferred($previous))) as $m (.;
             .counts[$m.verdict] -= 1 | .items |= map(select(.id != $m.id)))
      else . end
    | select(left > 0)
    | (if $at > 0 or ($older | length) == 0 then "first"
       elif by_counts then "again"
       elif all(open_items[]; .id as $id | any($older[]; left_before($id))) then "again"
       else "first" end) as $tried
    | "\(.run)\t\(.counts.unproven // 0) unproven and \(not_checked) not checked\t\($tried)\t"
      + "\(.counts.unproven // 0) \(.counts.not_checked // 0) \(put_off_unlisted)\t"
      + ((if put_off_unlisted > 0
          then " (\(put_off_unlisted) of them put off until after the merge by a count alone: "
               + "no item says its check)"
          else "" end)
         + (open_items | map("\(.id) (\(.reason))")
            | if length > 0 then ": " + join("; ") else "" end)
         | gsub("[\\t\\n\\r]+"; " "))')" || refuse 7 "cannot read open QA items"
  while IFS=$'\t' read -r run counts tried next detail; do
    [ -n "$run" ] || continue
    ! qa_open_accepted "$run" || continue
    [ "$tried" != again ] || \
      refuse 7 "/qa of the whole pull request ran again and still left $counts in "\
"$(basename "$run")$detail" user:beyond-agreed \
"merge without that checked, or not; their acceptance goes into $run/open-answered.json, "\
"{\"by\": \"human\", \"answer\": \"accepted-as-is\"}"
    read -r unproven unchecked unlisted <<<"$next"
    next=""
    [ "$unproven" = 0 ] || next="an unproven item goes back to the work; "
    [ "$unlisted" = 0 ] || \
      next="${next}have /qa list each item it put off by a count alone, with its reason and "\
"the check that will be made then (items), or check it now; "
    if [ "$unchecked" = 0 ]; then
      next="${next}then run /qa of the whole pull request again"
    else
      next="${next}restore what failed — boot or erase the simulator — and run /qa of the "\
"whole pull request again; an item that can be checked only once the pull request is merged "\
"is recorded by /qa as after_merge, with the check it will make, and does not hold the merge"
    fi
    refuse 7 "/qa left $counts in $(basename "$run")$detail" loop "$next"
  done <<<"$open"
}

# 7, /qa at the pull request levels, continued. The reports of the newest /qa and of the newest
# one of the whole pull request are on it: what /qa found stays where people look.
qa_reports_posted() {
  local task_id="$1" pr_url="$3" records run
  records="$(qa_records_marked "$task_id" "$2")" || \
    refuse 7 "a qa.json is unreadable or not {task, failures: [{case: TC-id}]}, or its items "\
"do not hold; the line before this one says what"
  for run in $(printf '%s' "$records" | jq -r \
                 '[last, (map(select(.whole)) | last)] | map(.run) | unique | .[]'); do
    jq -e --arg url "$pr_url" '.pr_url == $url' "$run/pr-comment.json" >/dev/null 2>&1 || \
      refuse 7 "the report of $(basename "$run") is not on $pr_url — pr-post.sh qa $run posts it"
  done
}

# The trailers of a task's squash commit at the pull request levels, which the description of
# its pull request ends with too. Self-contained: the run folders are local and gitignored,
# so the commit carries the audit facts themselves rather than a path to them.
squash_trailers() {
  local task_file="$1" pr_url="${2:-}" task_id runs newest run qa later waiting
  task_id="$(jq -r '.id' "$task_file")"
  if [ -n "$pr_url" ]; then
    runs="$(review_runs_on "$task_id" "$pr_url")"
  else
    runs="$(review_runs_of "$task_id")"
  fi
  newest="$(printf '%s\n' "$runs" | tail -1)"
  printf 'Task-Id: %s\n' "$task_id"
  if batch_task "$task_file"; then
    echo "Regression: after-merge"
  fi
  if [ -n "$newest" ] && [ -d "$newest/repairs" ] && batch_repair "$newest" "$task_file" "$(tree_fingerprint)" \
       "$(jq -r .merge_base "$newest/meta.json")"; then
    printf 'Reviewed-Head: %s\nRepair-tests: %s focused passes\n' \
      "$(jq -r .head "$newest/meta.json")" "$(jq -s 'map(select(.status == 0)) | length' "$newest"/repairs/*.json)"
  elif [ -n "$newest" ]; then
    [ ! -f "$newest/gates.json" ] || printf 'Gates: %s\n' \
      "$(jq -r '[to_entries[] | "\(.key)=\(.value.status)"] | join(",")' "$newest/gates.json")"
    printf 'Findings: %s reviewed, %s rejected, %s outstanding at %s+\n' \
      "$(printf '%s\n' "$runs" | while IFS= read -r run; do
           cat "$run/verdicts.json" 2>/dev/null; done | jq -s '[.[].verdicts[]?] | length')" \
      "$(printf '%s\n' "$runs" | while IFS= read -r run; do
           cat "$run/verdicts.json" 2>/dev/null; done \
         | jq -s '[.[].verdicts[]? | select(.verdict == "reject")] | length')" \
      "$(jq 'length' "$newest/approved.json" 2>/dev/null || echo "?")" \
      "$(jq -r '.threshold // "major"' "$newest/meta.json")"
  fi
  printf 'Exit-Criteria: %s\n' "$(jq -r '
    [.exit_criteria[]? | .verified_by // "" | select(. != "")]
    | ([.[] | strings | select(startswith("after the merge:"))] | length) as $later
    | ([.[] | strings | select(startswith("regression:"))] | length) as $waiting
    | "\(length - $later - $waiting) verified"
      + (if $later > 0 then ", \($later) to check after the merge" else "" end)
      + (if $waiting > 0 then ", \($waiting) left to regression testing" else "" end)' \
    "$task_file")"
  if [ -n "$newest" ]; then
    printf 'Review-Runs: %s, last %s\n' "$(printf '%s\n' "$runs" | grep -c .)" \
      "$(basename "$newest")"
  else
    printf 'Review-Runs: 0\n'
  fi
  [ -z "$(standards_version)" ] || printf 'Standards: %s\n' "$(standards_version)"
  later="$(qa_after_merge_items "$task_id" 2>/dev/null | jq 'length' 2>/dev/null)"
  waiting="$(qa_regression_items "$task_id" 2>/dev/null)"
  qa="$(qa_records_of "$task_id" 2>/dev/null | jq -r --argjson later "${later:-0}" \
    --argjson waiting "${waiting:-[]}" '
    last // empty
    | "QA: \(.run | split("/") | last) (\(.extent // "extent not recorded")"
      + (if $later > 0 then "; \($later) to check after the merge" else "" end)
      + (if $waiting == [] then ""
         else "; \($waiting | length) left to regression testing" end) + ")"' \
    2>/dev/null)"
  [ -z "$qa" ] || printf '%s\n' "$qa"
  # One trailer for each check that waits for the user: the history lists them across tasks.
  printf '%s' "${waiting:-[]}" | jq -r '
    .[] | "Regression-Testing: \(.id) — \(.check)" | gsub("\\s+"; " ")' 2>/dev/null
}

# What a merged task owes: the checks /qa put off until after its merge, written down by
# the script that merged, once for a pull request, as
# .review/runs/after-merge-<task>/owed.json — {task, pr_url, pr_number, base, time, items:
# [{id, reason, check, from}]}. owe_after_merge <task-id> <pr-url> <pr-number> <base>
# [<items>] writes it when there are such items, and prints nothing. <items> is what
# qa_after_merge_items gave before the merge: a merge may leave this checkout on the base
# branch, where the records of the task read as those of a task that landed. A folder that
# holds the list of another pull request of the task keeps it, and this one's goes beside
# it, with the number of its pull request in its name.
owe_after_merge() {
  local task_id="$1" pr_url="$2" pr_number="$3" base="$4" items="${5:-}" folder list count
  for list in .review/runs/after-merge-*/owed.json; do
    [ -f "$list" ] || continue
    ! json_holds --arg url "$pr_url" '.pr_url == $url' "$list" || return 0
  done
  [ -n "$items" ] || items="$(qa_after_merge_items "$task_id")" || return 1
  count="$(printf '%s' "$items" | jq 'length')" || return 1
  [ "$count" -gt 0 ] || return 0
  folder=".review/runs/after-merge-$task_id"
  [ ! -e "$folder/owed.json" ] || folder="$folder-pr$pr_number"
  mkdir -p "$folder" || return 1
  jq -n --arg task "$task_id" --arg url "$pr_url" --arg number "$pr_number" --arg base "$base" \
    --argjson items "$items" '
    {task: $task, pr_url: $url, pr_number: ($number | tonumber? // $number), base: $base,
     time: (now | floor), items: $items}' >"$folder/owed.json.new" \
    && mv "$folder/owed.json.new" "$folder/owed.json"
}

# What is still owed after the merges of earlier tasks: one line of JSON for each item of
# an owed.json that is not settled, {task, id, why, kind, folder, check, reason, pr_url}.
# An item is settled when results.json beside the list, a JSON array, holds an entry of its
# id — the last one — that says
#  - pass, with what was seen (evidence);
#  - fail, with its reason and the task that takes the defect: a heading `### <task>: ` of
#    TASK_TRACKER.md, and not the merged task;
#  - regression, with its reason: only the product's user can check it, and it holds
#    nothing;
#  - or not_checked, with its reason, and open-answered.json beside it records the
#    acceptance: {"by": "human", "answer": "accepted-as-is"}.
# `kind` says what is missing: result — the check, or what it saw; task — the task of a
# failure; accepted — the acceptance of a check that could not be made; list — an owed.json
# that cannot be read, which names no task. A file that cannot be read settles nothing.
after_merge_unsettled() {
  local list folder tasks="" results accepted
  for list in .review/runs/after-merge-*/owed.json; do
    [ -f "$list" ] || continue
    folder="${list%/owed.json}"
    [ -n "$tasks" ] || tasks="$(tracker_tasks)"
    results="$(jq -sc 'if length == 1 and (.[0] | type) == "array" then .[0] else empty end' \
      "$folder/results.json" 2>/dev/null)"
    accepted=false
    ! json_holds '.by == "human" and .answer == "accepted-as-is"' \
        "$folder/open-answered.json" || accepted=true
    jq -c --arg folder "$folder" --argjson results "${results:-[]}" \
      --argjson tasks "${tasks:-[]}" --argjson accepted "$accepted" '
      def text: type == "string" and . != "";
      . as $owed
      | .items[] | .id as $id
      | ([$results[] | objects | select(.id == $id)] | last) as $result
      | (if $result == null then ["result", "no result"]
         elif $result.verdict == "pass" then
           (if $result.evidence | text then null
            else ["result", "passed without what was seen (evidence)"] end)
         elif $result.verdict == "fail" then
           (if $result.reason | text | not
              then ["result", "failed without what was seen (reason)"]
            elif ($result.task | text) and $result.task != $owed.task
                 and any($tasks[]; . == $result.task) then null
            else ["task", "failed and names no task of the tracker"] end)
         elif $result.verdict == "regression" then
           (if $result.reason | text then null
            else ["result", "left to regression testing without the reason (reason)"] end)
         elif $result.verdict == "not_checked" then
           (if $result.reason | text | not
              then ["result", "not checked without the reason (reason)"]
            elif $accepted then null
            else ["accepted", "could not be checked and is not accepted"] end)
         else ["result", "no result"] end) as $open
      | select($open != null)
      | {task: $owed.task, id: $id, why: $open[1], kind: $open[0], folder: $folder,
         check: (.check // ""), reason: ($result.reason? // ""),
         pr_url: ($owed.pr_url // "")}' "$list" 2>/dev/null \
      || jq -nc --arg folder "$folder" '
           {task: "", id: "owed.json", why: "the list is not readable", kind: "list",
            folder: $folder, check: "", reason: "", pr_url: ""}'
  done
}

# The lists that no run of publish.sh wrote. At pr the user merges, and publish.sh learns
# of it only when it is run on the task's branch afterwards; on the base branch it refuses.
# So a merge is also read from what this copy holds: the /qa records of a task whose
# reports are on one pull request (pr-comment.json beside each) put items off, the newest
# of them was made before a landing of the task committed with its review — the squash of
# that pull request, in the history of HEAD (task_landed_at) — and no list names the pull
# request. Its list is written then, as owe_after_merge writes it, with the base branch
# land.conf names, or none: no remote is asked here. While a list is there that cannot be
# read, or names no pull request, none is written: it may be the one that is missing, and
# it is said and holds a later merge until it is repaired. owe_merged_unlisted <land.conf>
# prints nothing; what it could not read or write it leaves to the next run.
owe_merged_unlisted() {
  local config="$1" record records listed="" list merged task url landed_at
  records="$(for record in .review/runs/*/qa.json; do
      [ -f "$record" ] || continue
      jq -c --arg run "${record%/qa.json}" \
        --arg url "$(jq -r '.pr_url // ""' "${record%/qa.json}/pr-comment.json" 2>/dev/null)" '
        select(type == "object" and (.task | type) == "string" and $url != "")
        | {task, time: ((.time | numbers) // 0), run: $run, url: $url,
           items: [.items | arrays | .[] | objects]}' "$record" 2>/dev/null
    done | jq -sc 'sort_by(.time)')" || return 0
  for list in .review/runs/after-merge-*/owed.json; do
    [ -f "$list" ] || continue
    url="$(jq -r '.pr_url | strings' "$list" 2>/dev/null)"
    [ -n "$url" ] || return 0
    listed="$listed$url"$'\n'
  done
  listed="$(printf '%s' "$listed" | jq -R . | jq -sc .)" || return 0
  while IFS= read -r merged; do
    [ -n "$merged" ] || continue
    task="$(printf '%s' "$merged" | jq -r '.task')"
    url="$(printf '%s' "$merged" | jq -r '.url')"
    landed_at="$(task_landed_at "$task")"
    [ "${landed_at:-0}" -gt 0 ] || continue
    json_holds --argjson after "$landed_at" "$JQ_LANDED_SINCE"'landed_since($after) | not' \
      <<<"$merged" || continue
    owe_after_merge "$task" "$url" "${url##*/}" "$(read_conf "$config" BASE_BRANCH "")" \
      "$(printf '%s' "$merged" | jq -c '.items')" 2>/dev/null
  done < <(printf '%s' "$records" | jq -c --argjson listed "${listed:-[]}" '
    group_by([.task, .url])[]
    | select(.[0].url as $url | all($listed[]; . != $url))
    | {task: .[0].task, url: .[0].url, time: last.time,
       items: (reduce (.[] | .run as $from | .items[]
                       | {id, verdict, reason, check, from: $from}) as $item
                 ([]; map(select(.id != $item.id)) + [$item])
               | map(select(.verdict == "after_merge") | del(.verdict)))}
    | select(.items | length > 0)' 2>/dev/null)
}

# The same, as review.sh and land.sh say it in every run: one line on stderr for each item,
# or for a list that cannot be read, and nothing when nothing is owed. It stops no run: only
# a later merge waits (publish.sh, M10). A merge that no run of publish.sh saw gets its
# list first (owe_merged_unlisted): say_after_merge_unsettled <land.conf>.
say_after_merge_unsettled() {
  local unsettled
  owe_merged_unlisted "$1"
  unsettled="$(after_merge_unsettled)"
  [ -n "$unsettled" ] || return 0
  printf '%s\n' "$unsettled" | jq -r '
    if .kind == "list"
    then "OWED — \(.folder)/owed.json, the list of the checks a merged task owes, is not readable"
    else "OWED — \(.task): \(.id), put off until after its merge: \(.why) (\(.folder))" end' >&2
}

# ---------------------------------------------------------------------------
# The hold on a platform
# ---------------------------------------------------------------------------

# One run of the end-to-end tests uses a platform — android, ios — at a time, in every copy
# of every project of the user on this machine (e2e-gate.sh). A hold is a folder
# <place>/<platform>.lock, and the one whose mkdir makes it holds the platform. Its file
# `holder` is one JSON object: `pid` and `pid_started`, the process that holds and when it
# started; `root`, the project; `who`, what holds — a run folder, or a check by hand
# (device.sh); `kind`, run or agent; `since` and `until`, in seconds since 1970. Its file
# `group`, {group, group_started}, is the process group of the harness and when its leader
# started: a file of its own, since the holder's renewal writes `holder` meanwhile. The hold is a lease: it holds until `until`, and only
# a holder that lives renews it, so a run that was killed frees the platform by itself, and
# whoever takes it over stops the process group it left running. A run that still lives
# keeps its hold when it renewed late, as after a machine that slept. A check's hold (kind
# agent) runs out by its lease alone: the check takes the platform again to keep it, and a
# run of the same copy of the project takes it over at once. HOLD_PLACE is the place
# (device_lock_dir); HOLD_SAID says why a hold was not taken.

# The place where the runs meet: DEVICE_LOCK_DIR of the environment (selftest.sh alone sets
# it), else of land.conf, else one folder of the user under /tmp, the same for every copy of
# every project: /tmp is shared by every process on macOS and Linux, TMPDIR is not.
device_lock_dir() {
  local place="${DEVICE_LOCK_DIR:-}"
  [ -n "$place" ] || place="$(read_conf "$1" DEVICE_LOCK_DIR "")"
  printf '%s' "${place:-/tmp/review-devices-$(id -u)}"
}

# The settings of the hold in <config>, each with its default, or 1 with what is wrong on
# stderr: hold_lock_setting prints E2E_LOCK, platform or off; hold_seconds <config> <key>
# <default>, a setting of whole seconds.
hold_lock_setting() {
  local value
  value="$(read_conf "$1" E2E_LOCK platform)"
  case "$value" in
    platform|off) printf '%s' "$value" ;;
    *) echo "E2E_LOCK in $1 must be platform or off, not '$value'" >&2; return 1 ;;
  esac
}
ios_targeted() {
  local mode model runtime harness
  mode="$(read_conf "$1" E2E_IOS_TARGETED auto)"
  model="$(read_conf "$1" E2E_IOS_MODEL "")"
  runtime="$(read_conf "$1" E2E_IOS_RUNTIME "")"
  case "$mode" in
    yes) [ -n "$model" ] && [ -n "$runtime" ] ;;
    auto)
      harness="$(dirname "$1")/e2e.sh"
      [ -z "$model$runtime" ] && [ -f "$harness" ] &&
        grep -Fxq '# E2E_IOS_UDID: any-iphone' "$harness" ;;
    *) return 1 ;;
  esac
}

ios_setup_hint() {
  [ "$(hold_lock_setting "$1")" = platform ] || return 0
  ios_targeted "$1" && return 0
  platforms | grep -Fxq ios || return 0
  echo "── iOS holds the whole platform. During this update, verify that .review/e2e.sh"
  echo "   uses only E2E_IOS_UDID and exits 75 if absent (setup.md step 4, simulated IDs)."
  echo "   If any iPhone works, declare # E2E_IOS_UDID: any-iphone in the verified harness (auto)."
  echo "   For a specific target set E2E_IOS_TARGETED=yes in $1 with compatible E2E_IOS_MODEL"
  echo "   and E2E_IOS_RUNTIME identifiers from xcrun simctl list -j. Otherwise keep exclusive use."
}

hold_seconds() {
  local value
  value="$(read_conf "$1" "$2" "$3")"
  case "$value" in
    ''|*[!0-9]*|??????????*)
      echo "$2 in $1 must be a whole number of seconds, not '$value'" >&2
      return 1 ;;
  esac
  printf '%s' "$value"
}

# Missing output can mean that the client cannot run ps. Only ESRCH proves absence.
process_gone() {
  python3 -c 'import os, sys
pid = int(sys.argv[1])
if not 1 < pid <= 2147483647:
    sys.exit(1)
try:
    os.kill(pid, 0)
except ProcessLookupError:
    sys.exit(0)
except OSError:
    pass
sys.exit(1)' "$1"
}

# When process <pid> started, or nothing if the process is absent or unreadable.
process_started() {
  LC_ALL=C ps -o lstart= -p "$1" 2>/dev/null | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//'
}

# The record of the hold <lock>, as one line of JSON, or nothing when it has none that reads.
hold_holder() {
  python3 -S - "$1/holder" <<'PYTHON'
import json
import os
import stat
import sys

try:
    fd = os.open(sys.argv[1], os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        sys.exit(1)
    with os.fdopen(fd) as source:
        record = json.load(source)
    if isinstance(record, dict):
        print(json.dumps(record, separators=(",", ":"), allow_nan=False))
except (OSError, ValueError):
    sys.exit(1)
PYTHON
}

# The registering shell keeps its own verified start time through renewal and release.
# Never reuse this value when inspecting a different process or sending a signal.
HOLD_PROCESS_START=""
# Whether this process holds <lock>: its record names this process and when it started.
hold_is_mine() {
  local holder
  holder="$(hold_holder "$1")" || return 1
  holder_is_mine "$holder"
}
holder_is_mine() {
  local started="${2-${HOLD_PROCESS_START:-$(process_started "$$")}}"
  [ -n "$started" ] && [ -n "$1" ] && json_holds --arg pid "$$" --arg started "$started" \
    '(.pid | tostring) == $pid and (.pid_started // "") == $started' <<<"$1"
}

# A check belongs to its session and checkout. A new copy at the same path cannot inherit it.
manual_owner() {
  python3 "$LIB_DIR/simulators.py" "${HOLD_PLACE:-.}" manual-owner
}

hold_is_this_copys_check() {
  local owner
  [ -n "$1" ] && json_holds --arg root "$(pwd)" '.kind == "agent" and .root == $root' <<<"$1" &&
    owner="$(manual_owner)" &&
    json_holds --argjson owner "$owner" '.checkout == $owner.checkout and .session == $owner.session' <<<"$1"
}

# Who holds, in words: `<who> of <root> since <time>`.
hold_named() {
  if [ -z "$1" ]; then
    printf 'a holder that has not written who it is yet'
  else
    printf '%s' "$1" | jq -r '"\(.who // "?") of \(.root // "?") since "
      + (if (.since | type) == "number" then (.since | floor | todate) else "?" end)'
  fi
}

# Whether the hold <lock> with the record <holder> ran out: its lease ended and the run that
# holds it is gone, or it has no record and was made over a minute ago.
hold_ran_out() {
  local lock="$1" holder="$2" until
  if [ -z "$holder" ]; then
    [ -n "$(find "$lock" -maxdepth 0 -mmin +1 2>/dev/null)" ]
    return
  fi
  until="$(printf '%s' "$holder" | jq -r 'if (.until | type) == "number" then .until | floor
    else 0 end')"
  [ "${until:-0}" -lt "$(date +%s)" ] || return 1
  hold_runner_gone "$holder"
}

# A departed test process may leave an inherited launch before the lease ends.
hold_runner_gone() {
  local holder="$1" pid started
  pid="$(printf '%s' "$holder" | jq -r 'if .kind == "run" then .pid // "" else "" end')"
  case "$pid" in ''|*[!0-9]*) return 0 ;; esac
  started="$(process_started "$pid")"
  if [ -z "$started" ]; then
    process_gone "$pid"
    return
  fi
  local recorded
  recorded="$(jq -r '.pid_started // ""' <<<"$holder")"
  [ -n "$recorded" ] && [ "$started" != "$recorded" ]
}

held_group_done() {
  [ ! -e "$1" ] || python3 "$LIB_DIR/simulators.py" "$HOLD_PLACE" group-done "$1"
}

# Stop only the recorded group while the hold still excludes a new owner. An
# unreadable live leader keeps the slot; a reused PID belongs to another group.
stop_held_group() {
  local record="$1" group leader expected
  [ -f "$record" ] || return 0
  group="$(jq -r '.group // "" | tostring' "$record")" || return 1
  case "$group" in ''|*[!0-9]*|0|1) return 1 ;; esac
  held_group_done "$record" && return 0
  expected="$(jq -r '.group_started // ""' "$record")" || return 1
  leader="$(process_started "$group")"
  # Without the original leader the number alone cannot authorize a signal.
  [ -n "$leader" ] && [ -n "$expected" ] || return 1
  [ "$leader" = "$expected" ] || return 0
  kill -TERM -- "-$group" 2>/dev/null || return 1
  held_group_done "$record" || return 1
  stopped="its tests, process group $group"
}

# Takes over the hold <lock> of <platform> that ran out, or that a check of this copy held
# (<why>: is this copy's own): moves it aside, so that one taker alone does it, and stops
# the process group it recorded — unless another process has the group's number now — then
# says so on stderr. One taker at a time, while it makes the folder <lock>.taking, and only
# while the hold is still the one <holder> read; after a minute, retire abandoned attempts
# unless a cleanup process still holds its lock. 1, no takeover; 2, broken guard storage.
hold_take_over() {
  local platform="$1" lock="$2" holder="$3" why="${4:-ran out}" aside="$2.taken.$$"
  local stopped="" whose late="" record="" pending=""
  # A waiting taker may reach an expired agent before its watchdog wakes.
  if [ "$why" = "ran out" ] && [ -n "$holder" ] &&
     jq -e '(.kind=="agent" or .inherited) and (.root | type=="string")' <<<"$holder" >/dev/null; then
    local copy
    copy="$(jq -r '.root' <<<"$holder")"
    record="$HOLD_PLACE/$platform.booted.$(printf '%s' "$copy" | cksum | cut -d ' ' -f 1)"
    # The inherited holder records what the runner owes. Its device file
    # may be temporarily unavailable when a successor takes the slot.
    if jq -e '.inherited and (.launches | length > 0) and .shutdowns != {}' <<<"$holder" >/dev/null; then
      late=yes
    elif [ -s "$record" ] && jq -e '.lease.pid' "$record" >/dev/null; then
      # Legacy holders may lack launch proofs. Preserve their existing retry path.
      if jq -e '.inherited' <<<"$holder" >/dev/null; then
        late=yes
      else
        jq -e '(.until // 0) + 3 > now' <<<"$holder" >/dev/null && return 1
      fi
    fi
  fi
  hold_guard "$lock.taking" || {
    [ "$?" = 75 ] || return 2
    return 1
  }
  # A manual boot can publish its record without changing the holder.
  if [ -n "${5:-}" ] && { [ -e "$5" ] || [ -L "$5" ] ||
       jq -e '.watched | length > 0' <<<"$holder" >/dev/null; }; then
    rmdir "$lock.taking"
    return 1
  fi
  # Without a holder we cannot attribute the group or ask it to stop.
  if [ "$(hold_holder "$lock")" != "$holder" ] ||
     { [ -z "$holder" ] && { ! hold_ran_out "$lock" "" || ! held_group_done "$lock/group"; }; } ||
     { [ -n "$holder" ] && ! stop_held_group "$lock/group"; }; then
    rmdir "$lock.taking"
    return 1
  fi
  # A run can outlive its lease. Give the watcher a wake-up after the
  # last test exits, without sleeping or restarting the grace.
  if [ "$late" = yes ]; then
    if [ ! -f "$lock/expired" ]; then
      (set -C; date +%s >"$lock/expired") || :
    fi
    if [ -f "$lock/expired" ] && [ ! -L "$lock/expired" ] &&
       jq -e 'type == "number" and . <= now and . + 3 > now' "$lock/expired" >/dev/null; then
      rmdir "$lock.taking"
      return 1
    fi
    # Free the slot without discarding the launch proofs. Only the original
    # checkout can retry, and only while its manual authority is still valid.
  fi
  # Only publish a new receipt. A prior pending launch still needs its watcher.
  if [ "$late" = yes ] || {
     [ -n "$record" ] && [ -f "$record" ] && [ ! -L "$record" ] &&
     jq -e --argjson h "$holder" '.root == $h.root and .checkout == $h.checkout and
       .lease.pid and .lease == ($h.inherited // ($h | {pid,pid_started,since,session}))' \
       "$record" >/dev/null; }; then
    pending="$HOLD_PLACE/$platform.pending.${record##*.}"
    if [ ! -f "$lock/holder" ] || [ -L "$lock/holder" ] ||
       [ -e "$pending" ] || [ -L "$pending" ] || ! ln "$lock/holder" "$pending"; then
      rmdir "$lock.taking"
      return 1
    fi
  fi
  if [ "$(hold_holder "$lock")" != "$holder" ]
  then
    if [ -n "$pending" ] && [ "$lock/holder" -ef "$pending" ]; then rm -f "$pending"; fi
    rmdir "$lock.taking"
    return 1
  fi
  if ! mv "$lock" "$aside" 2>/dev/null; then
    rmdir "$lock.taking"
    [ -d "$lock" ] && [ "$(hold_holder "$lock")" = "$holder" ] || return 1
    HOLD_SAID="$platform: cannot move the reservation at $lock"
    return 2
  fi
  rmdir "$lock.taking"
  if [ -n "$holder" ]; then
    whose="the hold of $(printf '%s' "$holder" | jq -r '"\(.who // "?") of \(.root // "?")"')"
    echo "── $platform: $whose $why — taking over${stopped:+; stopped what it left running: $stopped}" >&2
  else
    echo "── $platform: the hold at $lock names no holder and is over a minute old — taking over" >&2
  fi
  rm -rf "$aside"
} 8</dev/null

# Publish complete tickets only. A gate uses a separate name so release cannot cancel it.
ios_ticket() {
  local started tmp="$HOLD_PLACE/.ticket.$$" caller=null
  if [ "${4:-null}" != null ]; then
    local stamp
    stamp="$(process_started "$REVIEW_DEVICE_CALLER")"
    if [ -z "$stamp" ] || [ "$REVIEW_DEVICE_CALLER" -le 1 ]; then
      HOLD_SAID="cannot verify the caller of the waiting request"
      return 75
    fi
    caller="$(jq -cn --argjson pid "$REVIEW_DEVICE_CALLER" --arg stamp "$stamp" '[$pid,$stamp]')" || return 75
  fi
  started="${HOLD_PROCESS_START:-$(process_started "$$")}"
  if [ -z "$started" ]; then
    HOLD_SAID="cannot verify the requesting process start time with ps"
    return 75
  fi
  mkdir -p "$HOLD_PLACE" &&
    jq -n --argjson pid "$$" --arg started "$started" --arg root "$PWD" --argjson sim "$2" --argjson checkout "${3:-null}" \
      --argjson caller "$caller" --argjson session "${4:-null}" \
      '{caller:$caller,pid:$pid,pid_started:$started,root:$root,simulator:$sim,checkout:$checkout,session:$session}' >"$tmp" &&
    mv "$tmp" "$1" && { HOLD_PROCESS_START="$started"; return 0; }
  rm -f "$tmp" 2>/dev/null
  return 1
}

# A writable parent does not imply that another directory fits on the volume.
hold_create() {
  [ ! -d "$1" ] || return 75
  python3 - "$1" <<'PYTHON'
import os
import sys
try:
    os.mkdir(sys.argv[1])
except FileExistsError:
    sys.exit(75)
except OSError:
    sys.exit(1)
PYTHON
}

# On a suspicious path distinguish a damaged entry from a concurrent release.
hold_path_invalid() {
  python3 - "$1" "$2" <<'PYTHON'
import os
import stat
import sys

path, kind = sys.argv[1:]
try:
    mode = os.lstat(path).st_mode
except FileNotFoundError:
    sys.exit(1)
except OSError:
    sys.exit(0)
if kind == "lock":
    sys.exit(int(stat.S_ISDIR(mode) and os.access(path, os.X_OK)))
sys.exit(int(stat.S_ISREG(mode) and os.access(path, os.R_OK)))
PYTHON
}

hold_retire() {
  local platform="${1##*/}"
  platform="${platform%.lock.taking}"
  python3 "$LIB_DIR/simulators.py" "$HOLD_PLACE" retire "$platform" || {
    HOLD_SAID="$platform: cannot retire $1"
    return 1
  }
  return 0
}

# Distinguish a live taker from an unusable guard, including a full volume.
hold_guard() {
  # The caller scopes descriptor 8 to its own invocation. The lock survives
  # the helper until the shell finishes the transfer, even on an early return.
  if hold_create "$1"; then
    if ! exec 8<"$1"; then
      [ -d "$1" ] || return 75
      HOLD_SAID="$platform: cannot open $1"
      return 1
    fi
    python3 - "$1" <<'PYTHON'
import fcntl
import os
import sys
try:
    fcntl.flock(8, fcntl.LOCK_EX | fcntl.LOCK_NB)
    if not os.path.samestat(os.fstat(8), os.lstat(sys.argv[1])):
        sys.exit(75)
except (FileNotFoundError, BlockingIOError):
    sys.exit(75)
except OSError:
    sys.exit(1)
PYTHON
    return $?
  elif [ "$?" = 75 ] && ! hold_path_invalid "$1" lock; then
    hold_retire "$1" || return 1
    return 75
  fi
  HOLD_SAID="$platform: cannot reserve $1"
  return 1
}

# Validate stable records both on arrival and after a concurrent transfer.
hold_check_record() {
  local lock="$1" holder="$2"
  if { [ -L "$lock/holder" ] || [ ! -f "$lock/holder" ] || [ ! -r "$lock/holder" ]; } &&
     hold_path_invalid "$lock/holder" holder; then
    HOLD_SAID="$platform: invalid reservation at $lock"
    return 1
  fi
  if [ -f "$lock/holder" ] &&
     { [ -s "$lock/holder" ] || [ -n "$(find "$lock/holder" -mmin +1 2>/dev/null)" ]; } &&
     ! json_holds '(.until | type) == "number" and
       (if .kind == "simulators" then (.token | type == "string" and length > 0)
        else (.kind == "run" or .kind == "agent") and
          (.root | type == "string" and length > 0) and
          (.pid | type == "number" and . > 0 and . == floor) and
          (.kind != "agent" or .until <= now or
            (.session != null and
             (.checkout | type == "array" and length == 3 and
               (.[0] | type == "string" and length > 0) and
               (.[1:] | all(.[]; type == "number" and . >= 0 and . == floor))))) and
          (.session | . == null or (type == "string" and length > 0) or
            (type == "array" and length == 2 and
             (.[0] | type == "number" and . > 1 and . == floor) and
             (.[1] | type == "string" and length > 0)))
        end)' <<<"$holder" &&
     [ -f "$lock/holder" ] && [ "$(hold_holder "$lock")" = "$holder" ]; then
    HOLD_SAID="$platform: invalid reservation at $lock"
    return 1
  fi
  return 0
}

# Charge probes as well as sleeps. Leave one immediate lookup at the deadline.
hold_wait_tick() {
  if [ $((SECONDS - $1)) -lt "$2" ]; then sleep 1 || return 1; fi
  HOLD_WAITED=$((SECONDS - $1))
  if [ "$HOLD_WAITED" -gt "$2" ]; then
    HOLD_WAITED=$2
    HOLD_SAID="$3: wait expired during acquisition"
    return 75
  fi
  return 0
}

# hold_take <platform> <who> <kind> <lease> <wait> <ticket>: holds the platform for <lease> seconds,
# waiting while another holds it, up to <wait> seconds, and naming the holder on change and every
# minute. 0, held; 75, still held by another after the wait; 1, the hold cannot be made at all.
# On 75 and 1, HOLD_SAID says why, as a reason of e2e.json: `<platform>: …`. A check's hold
# of this copy is taken over by a run (<kind> run), and made longer by a check (agent).
# HOLD_WAITED is how many seconds it waited.
hold_take() {
  local platform="$1" who="$2" kind="$3" lease="$4" wait="$5"
  local lock="$HOLD_PLACE/$1.lock" started=$SECONDS holder held_by now announced=""
  HOLD_SAID=""
  HOLD_WAITED=0
  HOLD_ACQUIRED=no
  HOLD_DEFERRED=no
  mkdir -p "$HOLD_PLACE" 2>/dev/null ||
    { HOLD_SAID="$platform: the hold cannot be made at $lock"; return 1; }
  local queued transfer="" owner=null
  if [ "$kind" = agent ]; then
    owner="$(manual_owner)" ||
      { HOLD_SAID="cannot identify the current checkout"; return 1; }
  fi
  while :; do
    queued=""
    if [ "$platform" = ios ] && [ -z "$transfer" ]; then
      if [ -d "$lock" ]; then
        queued=held
      else
        python3 "$LIB_DIR/simulators.py" "$HOLD_PLACE" turn "$$"
        case $? in
          0) ;;
          75) queued=yes ;;
          *) HOLD_SAID="ios: cannot read the queue"; return 1 ;;
        esac
      fi
    fi
    if [ -n "${6:-}" ] && ! python3 "$LIB_DIR/simulators.py" "$HOLD_PLACE" current-request "$6"; then
      HOLD_SAID="$platform: the waiting request ended"
      return 143
    fi
    if [ "$queued" = yes ]; then
      HOLD_SAID="ios: waiting for an earlier request"
      [ "$HOLD_WAITED" -lt "$wait" ] || return 75
      [ "$HOLD_WAITED" -ne 0 ] || echo "$HOLD_SAID" >&2
    elif [ -z "$queued" ] && hold_create "$lock"; then
      if [ -n "${6:-}" ] && ! python3 "$LIB_DIR/simulators.py" "$HOLD_PLACE" current-request "$6"; then
        rmdir "$lock" 2>/dev/null
        HOLD_SAID="$platform: the waiting checkout changed"
        return 143
      fi
      now="$(date +%s)"
      jq -n --argjson pid "$$" --arg started "$HOLD_PROCESS_START" --arg root "$(pwd)" \
        --argjson owner "$owner" --arg who "$who" --arg kind "$kind" --argjson since "$now" \
        --argjson until "$((now + lease))" \
        '{pid: $pid, pid_started: $started, root: $root, checkout: $owner.checkout, session: $owner.session, who: $who, kind: $kind,
          since: $since, until: $until}' \
        >"$lock/holder.$$" 2>/dev/null && mv "$lock/holder.$$" "$lock/holder" && {
          HOLD_ACQUIRED=yes
          return 0
        }
      rm -f "$lock/holder.$$"
      rmdir "$lock" 2>/dev/null
      HOLD_SAID="$platform: the hold cannot be made at $lock"
      return 1
    elif [ "$?" -ne 75 ] && [ -z "$queued" ]; then
      HOLD_SAID="$platform: the hold cannot be made at $lock"
      return 1
    fi
    if { [ -L "$lock" ] || [ ! -d "$lock" ] || [ ! -x "$lock" ]; } &&
       hold_path_invalid "$lock" lock; then
      HOLD_SAID="$platform: invalid reservation at $lock"
      return 1
    fi
    if [ ! -d "$lock" ] && { [ ! -d "$HOLD_PLACE" ] || [ ! -w "$HOLD_PLACE" ]; }; then
      HOLD_SAID="$platform: the hold cannot be made at $lock"
      return 1
    fi
    if [ "$queued" = held ] && [ ! -d "$lock" ]; then continue; fi
    if [ -d "$lock" ]; then
      holder="$(hold_holder "$lock")"
      hold_check_record "$lock" "$holder" || return 1
      transfer=""
      if hold_is_this_copys_check "$holder" && json_holds '(.until // 0) > now' <<<"$holder"; then
        if [ -n "${6:-}" ] && ! python3 "$LIB_DIR/simulators.py" "$HOLD_PLACE" current-request "$6"; then
          HOLD_SAID="$platform: the waiting checkout changed"
          return 143
        fi
        if [ "$kind" = agent ]; then
          # A combined request must not renew this reservation while
          # the other platform is unavailable. Recheck it on the last leg.
          if [ "${7:-}" = defer ]; then HOLD_DEFERRED=yes; return 0; fi
          local renewal
          hold_extend "$lock" "$lease" "$holder" && return 0
          renewal=$?
          # A release or handoff won the race. Keep the ticket and the original wait budget.
          if [ "$renewal" = 75 ]; then
            if [ "$HOLD_WAITED" -ge "$wait" ]; then
              hold_check_record "$lock" "$(hold_holder "$lock")" || return 1
              HOLD_SAID="$platform: ownership changed or is being transferred"
              return 75
            fi
            hold_wait_tick "$started" "$wait" "$platform" || return $?
            continue
          fi
          HOLD_SAID="$platform: the hold cannot be made at $lock"
          return 1
        fi
        # Keep a recorded boot under continuous ownership when tests take over.
        local record="$HOLD_PLACE/$platform.booted.$(printf '%s' "$(pwd)" | cksum | cut -d ' ' -f 1)"
        if [ -e "$record" ] || [ -L "$record" ] || jq -e '.watched | length > 0' <<<"$holder" >/dev/null; then
          if hold_guard "$lock.taking"; then
            if [ -f "$record" ] && [ ! -L "$record" ] && [ "$(hold_holder "$lock")" = "$holder" ] &&
               jq -e --argjson pid "$$" --arg started "$HOLD_PROCESS_START" --arg who "$who" \
                 --slurpfile launch "$record" --argjson lease "$lease" 'now as $at | select(.until > $at) |
                 .inherited = {pid,pid_started,since,session} |
                 select(($launch | length) == 1 and $launch[0].lease == .inherited
                   and $launch[0].checkout == .checkout and $launch[0].root == .root
                   and ($launch[0].proof | type) == "object" and ($launch[0].proof | length) > 0
                   and ($launch[0].devices | sort) == ($launch[0].proof | keys)
                   and (.watched == null or .watched == $launch[0].proof)) |
                 .launches = $launch[0].proof | .shutdown_until = .until |
                 .pid=$pid | .pid_started=$started | .kind="run" | .who=$who |
                 .since=($at|floor) | .until=(.since+$lease)' "$lock/holder" >"$lock/holder.$$" &&
               mv "$lock/holder.$$" "$lock/holder"; then
              rmdir "$lock.taking"
              echo "── $platform: the hold is this copy's own — taking over" >&2
              return 0
            fi
            rm -f "$lock/holder.$$"
            rmdir "$lock.taking"
          elif [ "$?" != 75 ]; then
            return 1
          fi
          HOLD_SAID="$platform: the recorded device changed during transfer; retry the check"
          return 75
        fi
        hold_take_over "$platform" "$lock" "$holder" "is this copy's own" "$record" && { transfer=yes; continue; }
        [ "$?" != 2 ] || return 1
        holder="$(hold_holder "$lock")"
      fi
      if hold_ran_out "$lock" "$holder"; then
        hold_take_over "$platform" "$lock" "$holder" && continue
        [ "$?" != 2 ] || return 1
        holder="$(hold_holder "$lock")"
      fi
      held_by="$(hold_named "$holder")"
      if [ "$HOLD_WAITED" -ge "$wait" ]; then
        HOLD_SAID="$platform: busy — held by $held_by; waited $HOLD_WAITED s (E2E_WAIT)"
        return 75
      fi
      if [ "$held_by" != "$announced" ] || [ $((HOLD_WAITED % 60)) -eq 0 ]; then
        echo "── $platform: waiting — held by $held_by" >&2
        announced="$held_by"
      fi
    fi
    if [ "$HOLD_WAITED" -ge "$wait" ]; then
      HOLD_SAID="$platform: ownership changed during acquisition"
      return 75
    fi
    hold_wait_tick "$started" "$wait" "$platform" || return $?
  done
} 8</dev/null

# Whose turn it is where no hold could be made: the user's. e2e-gate.sh says it, and
# autotests.sh says it again as the last line of its run (turn_unmade <e2e.json>, which says
# nothing where every hold was made).
turn_unmade() {
  [ $# -eq 0 ] || json_holds '(.unmade // []) | length > 0' "$1" || return 0
  turn user:only-theirs "let the runs meet somewhere they can write: DEVICE_LOCK_DIR in "\
".review/land.conf, the same folder in every copy of the project, or E2E_LOCK=off where each "\
"copy has devices of its own — an edit of that file is theirs"
}

# hold_renew <platform> <lease>: holds it <lease> seconds more from now, only by its holder.
hold_renew() {
  local lock="$HOLD_PLACE/$1.lock" holder started
  # The background child must still see the original gate, even if its PID was reused.
  started="$(process_started "$$")"
  if [ -n "$HOLD_PROCESS_START" ] && [ "$started" != "$HOLD_PROCESS_START" ]; then return 1; fi
  holder="$(hold_holder "$lock")" && holder_is_mine "$holder" "$started" &&
    hold_extend "$lock" "$2" "$holder"
}
# hold_extend <lock> <lease> <observed holder>: 75 on contention or a lost lease, 1 on write failure.
# A repeated check holds <lease> seconds from now,
# or as long as it held already when that is longer.
hold_extend() {
  local status=0
  hold_write_renewal "$@" || status=$?
  # Only an existing guard needs inspection. Other races use the original wait budget.
  [ "$status" = 76 ] || return "$status"
  hold_retire "$1.taking" || return 1
  return 75
}

hold_write_renewal() {
  python3 - "$1.taking" "$1/holder" "$3" "$2" "$1/holder.$$" <<'PYTHON'
import fcntl
import json
import os
import sys
import time
import stat

guard, path, expected, lease, temporary = sys.argv[1:]
directory, name = os.path.split(path)
temporary = os.path.basename(temporary)
flags = os.O_DIRECTORY | os.O_NOFOLLOW
try:
    os.mkdir(guard)
except FileExistsError:
    try:
        mode = os.lstat(guard).st_mode
    except FileNotFoundError:
        sys.exit(75)
    except OSError:
        sys.exit(1)
    sys.exit(76 if stat.S_ISDIR(mode) and os.access(guard, os.X_OK) else 1)
except OSError:
    sys.exit(1)

def same(fd, entry):
    try:
        return os.path.samestat(os.fstat(fd), os.stat(entry, follow_symlinks=False))
    except FileNotFoundError:
        return False

try:
    ticket = os.open(guard, flags)
    fcntl.flock(ticket, fcntl.LOCK_EX | fcntl.LOCK_NB)
except (FileNotFoundError, BlockingIOError):
    sys.exit(75)
except OSError:
    sys.exit(1)
try:
    # Keep all writes inside the observed directory even if its path is reused.
    folder = os.open(directory, flags)
    with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                           dir_fd=folder)) as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            sys.exit(1)
        raw = source.read()
    if not raw:
        sys.exit(75)
    record = json.loads(raw)
    if not isinstance(record, dict) or type(record.get("until")) not in (int, float):
        sys.exit(1)
    now = time.time()
    if record != json.loads(expected) or record["until"] <= now:
        sys.exit(75)
    record["until"] = max(record["until"], int(now) + int(lease))
    fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=folder)
    try:
        with os.fdopen(fd, "w") as output:
            json.dump(record, output)
            output.write("\n")
        if not same(ticket, guard) or not same(folder, directory):
            sys.exit(75)
        # Transfers take the same guard. Recheck the holder after staging the write.
        with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                               dir_fd=folder)) as current:
            if current.read() != raw:
                sys.exit(75)
        if not same(ticket, guard) or not same(folder, directory):
            sys.exit(75)
        os.replace(temporary, name, src_dir_fd=folder, dst_dir_fd=folder)
        if not same(ticket, guard) or not same(folder, directory):
            sys.exit(75)
    finally:
        try:
            os.unlink(temporary, dir_fd=folder)
        except FileNotFoundError:
            pass
except FileNotFoundError:
    sys.exit(75)
except (OSError, KeyError, TypeError, ValueError):
    sys.exit(1)
finally:
    if same(ticket, guard):
        try:
            os.rmdir(guard)
        except FileNotFoundError:
            pass
PYTHON
}
# hold_group <platform> <pgid>: the process group of the harness, which a taker stops.
hold_group() {
  local lock="$HOLD_PLACE/$1.lock"
  hold_is_mine "$lock" || return 1
  held_group_done "$lock/group" || return 1
  jq -n --argjson group "$2" --arg started "$(process_started "$2")" \
    '{group: $group, group_started: $started}' >"$lock/group.$$" 2>/dev/null \
    && mv "$lock/group.$$" "$lock/group" || { rm -f "$lock/group.$$"; return 1; }
}
# hold_release <platform>: gives the platform back, only by its holder.
hold_release() {
  local platform="$1"
  local lock="$HOLD_PLACE/$1.lock" holder inherited result=1
  holder="$(hold_holder "$lock")" && holder_is_mine "$holder" || return 1
  held_group_done "$lock/group" || return 1
  inherited="$(jq -r 'has("inherited")' <<<"$holder")" || return 1
  if [ "$inherited" = true ]; then
    local record="$HOLD_PLACE/$1.booted.$(printf '%s' "$(pwd)" | cksum | cut -d ' ' -f 1)"
    python3 "$LIB_DIR/simulators.py" "$HOLD_PLACE" exclusive "$1" "$record" finish || return 1
    holder="$(jq -c 'del(.inherited, .shutdowns, .launches, .shutdown_until)' <<<"$holder")" || return 1
  elif [ "$inherited" != false ]; then
    return 1
  fi
  # The device operation can outlast this hold. Never remove its successor.
  hold_guard "$lock.taking" || return 1
  if [ "$(hold_holder "$lock")" = "$holder" ] && rm -rf "$lock"; then
    result=0
  fi
  rmdir "$lock.taking"
  return "$result"
} 8</dev/null

# A new task opts into post-merge regression before review. Editing the task later
# cannot turn a missing review or an existing QA failure into a pass.
batch_task() {
  [ -s "${1:-}" ] && jq -e '.regression == "after-merge"' "$1" >/dev/null
}
batch_review() {
  [ -s "$1/meta.json" ] && batch_task "$2" &&
    jq -e --slurpfile task "$2" '.batch and .task == $task[0].id
      and .task_scope == $task[0].scope' "$1/meta.json" >/dev/null
}
batch_qa_due() {
  batch_review "$1" "$2" && [ "$(qa_records_of "$3")" = '[]' ]
}

# Latest known checks on the repair still apply. A focused pass cannot turn a
# failed build or a red end-to-end run green.
repair_checks() {
  local record
  for record in .review/runs/*/meta.json .review/runs/land-*/landing.json; do
    [ -s "$record" ] || continue
    grep -qF "$1" "$record" || continue
    jq -ce --arg work "$1" --arg base "$2" '
      if (.tree_fingerprint // .work) == $work and .diff_from == $base
        and (.kind == "autotests" or (.gates != null and .gates.script != "focused-repair"))
      then {time,kind,pass:(if .kind == "autotests" then .end=="passed" else .gates.passed end)}
      else {} end' "$record" || return 1
  done | jq -se 'map(select(has("time"))) | group_by(.kind) | all(.[]; max_by(.time).pass == true)' >/dev/null
}

batch_findings() {
  local run="$1"
  if [ ! -f "$run/escalations-answered.json" ]; then
    jq -ce arrays "$run/approved.json"
    return
  fi
  jq -ce --slurpfile answers "$run/escalations-answered.json" --slurpfile findings "$run/findings.json" '
    . + [$answers[0][] | select(.resolution == "fixed") | .finding_id as $id |
      {finding_id:$id, finding:($findings[0].findings | map(select(.id == $id)) | first)}]' \
    "$run/approved.json"
}

# One failing and passing result for each repair on this base and final tree.
# The same comparison that checks delivery also sees the patch since review.
batch_repair() {
  local run="$1" task="$2" work="$3" base="$4" reviewed accepted
  [ -d "$run/repairs" ] && batch_review "$run" "$task" || return 1
  reviewed=$(jq -er .head "$run/meta.json") || return 1
  accepted=$(batch_findings "$run") || return 1
  git merge-base --is-ancestor "$reviewed" HEAD && repair_checks "$work" "$base" &&
    jq -es --arg work "$work" --arg base "$base" --arg head "$reviewed" \
      --slurpfile review "$run/meta.json" --slurpfile answers "$run/answers.json" \
      --argjson accepted "$accepted" --argjson moved "$(review_moves "$run")" '
      . as $records | ($review[0].merge_base // $review[0].diff_from) == $base and
      ($accepted | length) > 0 and
      all($accepted[]; .finding_id as $id |
        [$records[] | select(.id == $id)] as $pair |
        any($moved[]; .id == $id) or
        (($pair|length)==2 and
         ($pair | sort_by(.status) | .[0] as $green | .[1] as $red |
           $green.head == $head and $red.head == $head and
           ($red.status | type == "number" and . > 0 and . < 126) and
           $green.status == 0 and $green.fingerprint == $work and
           $red.tree == $green.before and
           ($red.args | length) > 0 and $red.args == $green.args) and
         ([$answers[0][] | select(.finding_id == $id)] |
          length == 1 and .[0].answer == "fixed" and (.[0].text | length) > 0))) and
      any($accepted[]; .finding_id as $id | any($records[]; .id == $id and .status == 0))' \
      "$run"/repairs/*.json >/dev/null
}
