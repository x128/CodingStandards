#!/usr/bin/env bash
# Run the shipping dispatcher unchanged. Stand in for its child checks and GitHub only.
set -eu
lib=$(cd "$(dirname "$0")/../templates/review/lib" && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cd -P "$tmp"
cp "$lib/batch.sh" deliver.sh
cp "$lib/common.sh" .
mkdir bin A B
cat >batch.sh <<'CHECK'
#!/bin/bash
set -eu
if [[ $1 == check-stack || $1 == check-prefix ]]; then exec "$WORK/deliver.sh" "$@"; fi
test "$*" = "verify-stack 1 --member A" || exit 99
jq -cn --arg a "$A" --arg b "${replacement:-$B}" --arg g "$WORK" \
  '{shared_build:{repository:"example/example",stack:"1",group:$g,run:($g+"/full"),heads:[$a,$b],numbers:[1,2]}}'
CHECK
cat >publish.sh <<'CHECK'
#!/bin/bash
set -eu
test "$*" = "--check --stack-proof --task-file .review/current-task.json" || exit 99
member=${PWD##*/}
echo "$member" >>"$WORK/reviewed"
[ "${reject:-no}" != yes ] && [ "${reject:-no}" != "$member" ] || exit 3
case "$member" in A) index=0 ;; B) index=1 ;; *) exit 99 ;; esac
jq -cn --arg a "$A" --arg b "$B" --arg g "$WORK" --argjson i "$index" \
  '{repository:"example/example",stack:"1",group:$g,run:($g+"/full"),index:$i,heads:[$a,$b],numbers:[1,2],
    delivery:{wanted:["loop/review"],task:("T"+($i|tostring)),url:("pr/"+($i|tostring)),base:"main",items:[{id:"flow"}]}}' >&3
CHECK
cat >bin/gh <<'GITHUB'
#!/bin/bash
set -eu
if [ "$1" = pr ]; then
  test "$4" = --repo && test "$5" = example/example || exit 99
  if [ "$2" = view ]; then
    sha=$A; if [ "$3" = 2 ]; then sha=$B; fi
    jq -cn --arg sha "$sha" '{headRefOid:$sha,isDraft:false,state:"OPEN"}'
  else
    jq -cn --arg state "${later_status:-pass}" '[{name:"loop/review",bucket:$state}]'
  fi
  exit 0
fi
case "$2" in
  repos/example/example/pulls/[12]/reviews)
    jq -cn --arg state "${later_review:-APPROVED}" '[{user:{login:"owner"},state:$state}]'
    exit 0 ;;
esac
test "$1" = api
echo "$*" >>"$WORK/calls"
case "$2" in
  repos/example/example/pulls/1/merge-async)
    test "$*" = "api $2 --method PUT -f sha=$A -f merge_action=default"
    echo '{"status":"merged"}' ;;
  repos/example/example/pulls/2/merge-async)
    test "$*" = "api $2 --method PUT -f sha=$B -f merge_action=default"
    echo '{"status":"pending","details":{"uuid":"a-2"}}' ;;
  repos/example/example/pulls/2/merge-async/a-2)
    jq -cn --arg status "$outcome" '{status:$status,details:{uuid:"a-2"}}' ;;
  repos/example/example/pulls/[12])
    n=${2##*/}; sha=$A; if [ "$n" = 2 ];then sha=$B;fi
    jq -cn --argjson n "$n" --arg s "$sha" --arg changed "${changed:-no}" \
      '{number:$n,merged:true,head:{sha: (if $changed=="yes" then "changed" else $s end)}}' ;;
  *) exit 99 ;;
esac
GITHUB
printf '#!/bin/sh\nexit 0\n' >bin/sleep
chmod +x batch.sh publish.sh bin/*
export WORK=$PWD PATH="$PWD/bin:$PATH"
test "$(command -v gh)" = "$PWD/bin/gh"
git init -q
git config user.name Test
git config user.email tests@example.invalid
echo first >file
git add file
git commit -qm first
export A=$(git rev-parse HEAD)
git worktree add -q --detach tested "$A"
mkdir -p .review tested/.review
echo '.review/' >tested/.gitignore
mv tested/.gitignore .git/info/exclude
echo '{"base":"start","members":[{"task":{"id":"a"}},{"task":{"id":"b"}}]}' >.review/current-task.json
echo '{"id":"a"}' >tested/.review/current-task.json
echo '{"status":"pass","harness":"current","platforms":["ios","android"]}' >full
cp full tested/.review/result
cat >>common.sh <<'STUB'
autotests_run_of(){ test "$1" = a && echo .review; }
run_e2e_record(){ echo "$1/result"; }
autotests_lack(){
  test "$3" = start && test "$2" = "$WORK/tested/.review/current-task.json" || exit 99
  echo "${failure:-}"
}
STUB
export B=$(printf 'b%.0s' {1..40})
check(){
  : >calls
  code=0
  env outcome="$1" "${@:3}" ./deliver.sh merge-stack 1 A B >result 2>why || code=$?
  echo "$1 $code";test "$code" = "$2" || { cat why;exit 1; }
  if [ "$code" = 3 ]; then test ! -s calls;else test "$(grep -c PUT calls)" = 1;fi
  if [ "$code" = 0 ]; then grep -q 'Stack 1 merged' result;else ! grep -q 'Stack 1 merged' result;fi
}
check merged 0
for pair in A:0 B:1; do
  jq -e --argjson i "${pair#*:}" '.items == [{id:"flow"}] and .pr_number == ($i+1)' "${pair%:*}/.review/runs/after-merge-T${pair#*:}/owed.json" >/dev/null
done
check merged 75 changed=yes
check merged 3 reject=yes
check pending 75
check enqueued 75
check failed 1
check unknown 75
# A ready bottom member may land without the blocked top. The entire stack must still match.
: >reviewed
: >calls
reject=B ./deliver.sh merge-stack 1 --through 1 tested A >result
test "$(cat reviewed)" = A
grep -q 'merged through PR #1' result
grep -q '/pulls/1/merge-async' calls
! grep -q '/pulls/2' calls || exit 1
refuse() {
  : >calls
  if ./deliver.sh merge-stack 1 "$@" >result 2>why; then exit 1; fi
  test ! -s calls
}
refuse A
refuse --through 1 A
failure=failed refuse --through 1 tested A
for change in '.status="unreached"' '.platforms=["ios"]' '.harness="stale"'; do
  jq "$change" full >tested/.review/result
  refuse --through 1 tested A
done
echo '{"status":"shared"}' >tested/.review/result
refuse --through 1 tested A
cp full tested/.review/result
echo changed >>tested/file
refuse --through 1 tested A
git -C tested commit -qam changed
refuse --through 1 tested A
git -C tested checkout -q --detach "$A"
echo '{"id":"b"}' >tested/.review/current-task.json
refuse --through 1 tested A
echo '{"id":"a"}' >tested/.review/current-task.json
refuse --through 1 tested B
refuse --through 2 tested A
refuse --through 1 tested A B
refuse --through 2 tested A A
replacement=stale refuse --through 1 tested A
later_review=CHANGES_REQUESTED refuse A B
later_status=pending refuse A B
later_status=fail refuse A B
reject=A refuse --through 1 tested A
echo "Ready prefix accepted. Skips, mismatches, stale evidence and failed reviews rejected."
