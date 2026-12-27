#!/usr/bin/env bash
# Run the real selector with disposable reports and no device driver.
set -euo pipefail
LIB_DIR=$(cd "$(dirname "$0")/../templates/review/lib" && pwd -P)
. "$LIB_DIR/common.sh"
REVIEW_DIR=$(mktemp -d)
trap 'rm -rf "$REVIEW_DIR"' EXIT
sed -n '/^choose_tests() {$/,/^}$/p' "$LIB_DIR/e2e-gate.sh" >"$REVIEW_DIR/select.sh"
. "$REVIEW_DIR/select.sh"
sed -n "/^JQ_AREA_PASSED='/,/^'$/p" "$LIB_DIR/e2e-gate.sh" >"$REVIEW_DIR/area.sh"
. "$REVIEW_DIR/area.sh"
TASK_ID=group
EXTENT='{"required":[{"id":"one","files":["A"],"affects":["first"]},
                     {"id":"two","files":["opens"],"affects":["second"]}]}'
changed_names() { printf 'A.swift\nopens.swift\n'; }
new_names() { :; }
platforms() { echo ios; }
shared_records() { echo "$REVIEW_DIR"; }
as_json_array() { jq -Rsc 'split("\n") | map(select(length>0))'; }
case_marks() { echo "$links"; }
marks_json() { cat; }
check() {
  local links="$2" result=pass
  jq -n --argjson passed "$3" '{time:1,status:"pass",results:{ios:{passed:$passed,failed:[],skipped:[]}}}' \
    >"$REVIEW_DIR/whole-set.json"
  choose_tests "$REVIEW_DIR/chosen" base '[]' 2>"$REVIEW_DIR/error" || result=missing
  test "$result" = "$1" || { cat "$REVIEW_DIR/error"; echo "expected $1, got $result"; exit 1; }
  if [ "$result" = missing ]; then grep -q 'No end-to-end test selected' "$REVIEW_DIR/error"; fi
}
check missing '[]' '["A.opens"]'
check missing '[{"case":"first","test":"A.opens"}]' '["A.opens"]'
check pass '[{"case":"first","test":"A.opens"},{"case":"second","test":"A.opens"}]' '["A.opens"]'
check pass '[]' '["A.opens","A.saves","B.opens"]'
check pass '[{"case":"first","test":"A.opens"}]' '["A.opens","B.opens"]'
links='[{"case":"first","test":"A.opens"},{"case":"second","test":"pkg.A.opens"}]'
check missing "$links" '["pkg.A.opens"]'
check pass "$links" '["other.A.opens","pkg.A.opens"]'
echo "Member evidence passed"
area() {
  jq -en --argjson area "$1" --argjson passed "$2" --argjson owed "$3" \
    "$JQ_HIT$JQ_PLAIN$JQ_AREA_PASSED"'{results:{ios:{passed:$passed}}} | area_passed($area; $owed)' >/dev/null
}
both='["A.opens","pkg.A.opens"]'
if area "$both" '["pkg.A.opens"]' '[]'; then echo "one result satisfied two test IDs";exit 1;fi
area "$both" "$both" '[]'
area '["A.opens"]' '["pkg.A.opens"]' '[]'
area "$both" '["other.A.opens","pkg.A.opens"]' '[{"platform":"ios","test":"A.opens"}]'
echo "Distinct test results passed"
