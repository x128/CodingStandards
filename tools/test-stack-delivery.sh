#!/usr/bin/env bash
# Run the shipping dispatcher unchanged. Stand in for its child checks and GitHub only.
set -eu
lib=$(cd "$(dirname "$0")/../templates/review/lib" && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
cp "$lib/batch.sh" deliver.sh
cp "$lib/common.sh" .
mkdir bin
cat >batch.sh <<'CHECK'
#!/bin/bash
set -eu
test "$*" = "check-stack 1 A B" || exit 99
[ "${reject:-no}" != yes ] || exit 3
jq -cn --arg a "$A" --arg b "$B" '{repository:"example/example",heads:[$a,$b],numbers:[1,2]}'
CHECK
cat >bin/gh <<'GITHUB'
#!/bin/bash
set -eu
test "$1" = api
echo "$*" >>"$WORK/calls"
case "$2" in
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
chmod +x batch.sh bin/*
export WORK=$PWD PATH="$PWD/bin:$PATH"
test "$(command -v gh)" = "$PWD/bin/gh"
export A=$(printf 'a%.0s' {1..40}) B=$(printf 'b%.0s' {1..40})
check(){
  : >calls
  code=0
  env outcome="$1" "${@:3}" ./deliver.sh merge-stack 1 A B >result 2>why || code=$?
  echo "$1 $code";test "$code" = "$2" || { cat why;exit 1; }
  if [ "$code" = 3 ]; then test ! -s calls;else test "$(grep -c PUT calls)" = 1;fi
  if [ "$code" = 0 ]; then grep -q 'Stack 1 merged' result;else ! grep -q 'Stack 1 merged' result;fi
}
check merged 0
check merged 75 changed=yes
check merged 3 reject=yes
check pending 75
check enqueued 75
check failed 1
check unknown 75
