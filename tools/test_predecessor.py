"""Receipt checks for a pending dependency, without a network or a repo."""
import runpy
import unittest
from pathlib import Path


LIB = Path(__file__).resolve().parents[1] / "templates/review/lib"
reviewed = runpy.run_path(str(LIB / "predecessor.py"))["reviewed"]


class ParentReview(unittest.TestCase):
    def test_conflicting_merge_state_is_never_an_open_dependency(self):
        check = runpy.run_path(str(LIB / "predecessor.py"))["check_merge_state"]
        check(dict(state="open", merged_at=None, merge_commit_sha="test-merge"))
        check(dict(state="closed", merged=True, merged_at="2026-01-01"))
        for pr in (dict(state="open", merged=True), dict(state="open", merged_at="today"),
                   dict(state="closed", merged=False, merged_at="today"),
                   dict(state="closed", merged=True, merged_at=None),
                   dict(state="open", merged="false"), dict(state="unknown")):
            with self.subTest(pr=pr), self.assertRaises(ValueError):
                check(pr)

    def test_only_strictly_disjoint_pr_lifetimes_can_establish_late_creation(self):
        later = runpy.run_path(str(LIB / "predecessor.py"))["opened_after_close"]
        parent = dict(merged=True, state="closed", base=dict(ref="main"), merged_at="2026-01-02T00:00:00Z")
        child = dict(base=dict(ref="main"), created_at="2026-01-02T00:00:01Z")
        self.assertTrue(later(parent, child, "main", {}, "tip"))
        for value in (None, "", "2026-01-02", "2026-01-01T23:59:59Z", parent["merged_at"]):
            self.assertFalse(later(parent, dict(child, created_at=value), "main", {}, "tip"))
        for change in (dict(merged=False), dict(state="open"), dict(base=dict(ref="other")),
                       dict(merged_at=None)):
            self.assertFalse(later(dict(parent, **change), child, "main", {}, "tip"))
        for key in ("pending", "stack", "missed_registration", "recovered_stack"):
            self.assertFalse(later(parent, child, "main", {key: 1}, "tip"))

        from unittest.mock import patch
        retired = dict(parent, merged=False, merged_at=None, closed_at=parent["merged_at"],
                       head=dict(sha="exact"))
        for integrated in (True, False):
            with patch.dict(later.__globals__, ancestor=lambda head, tip: integrated):
                self.assertEqual(later(retired, child, "main", {}, "tip"), integrated)

    def test_only_one_current_success_counts(self):
        for revision, states, expected in (
                ("old", ["success"], False), ("current", [], False),
                ("current", ["pending"], False), ("current", ["failure"], False),
                ("current", ["success", "failure"], False), ("current", ["success"], True)):
            with self.subTest(revision=revision, states=states):
                def api(path):
                    self.assertEqual(path, "commits/current/status?per_page=100")
                    rows = [dict(context="loop/build", state="success")]
                    rows.extend(dict(context="loop/review", state=state) for state in states)
                    return dict(sha=revision, statuses=rows)
                self.assertIs(reviewed(api, "current"), expected)


class Registration(unittest.TestCase):
    def test_find_the_same_branch_against_any_base(self):
        import json
        import subprocess
        source = (LIB / "common.sh").read_text().split("pull_request_of() {", 1)[1].split("\n}", 1)[0]
        script = """gh() {
  case " $* " in
    *" --base "*) echo '[]' ;;
    *) printf '%s' "$rows" ;;
  esac
}
pull_request_of() {""" + source + """
}
rows=$1
pull_request_of a/b task/B main all
"""
        old = dict(number=7, baseRefName="task/A", state="OPEN", isCrossRepository=False)
        same = dict(old, number=8, baseRefName="main")
        for rows, expected in (([], {}), ([old], None), ([old, same], None),
                               ([dict(old, state="CLOSED")], None),
                               ([dict(old, isCrossRepository=True)], {}),
                               ([same], dict(number=8, state="OPEN")),
                               ([dict(old, baseRefName="hotfix")], {}),
                               ([dict(old, state="MERGED")], {})):
            result = subprocess.run(["bash", "-c", script, "_", json.dumps(rows)],
                                    capture_output=True, text=True, timeout=10)
            with self.subTest(rows=rows):
                if expected is None:
                    self.assertNotEqual(result.returncode, 0)
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(json.loads(result.stdout), expected)

    def test_review_and_status_check_the_entire_chain(self):
        import json
        from unittest.mock import patch
        resolve = runpy.run_path(str(LIB / "predecessor.py"))["resolve"]
        from contextlib import chdir
        from tempfile import TemporaryDirectory
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(chdir(folder.name))
        repo = dict(full_name="a/b")
        parent = dict(task="B", head="b"*40, number=2)
        pr = dict(number=2, head=dict(ref="task/B", sha=parent["head"], repo=repo),
                  base=dict(ref="task/A", repo=repo), state="open", draft=False)

        def run(*cmd):
            if cmd[:2] == ("git", "fetch"):
                return ""
            if cmd[:2] == ("git", "rev-parse"):
                return parent["head"] if cmd[-1].endswith("task/B") else "d"*40
            if cmd[:2] == ("gh", "api"):
                if cmd[2].endswith("pulls/2"):
                    return json.dumps(pr)
                if "pulls?head=" in cmd[2]:
                    self.assertEqual(cmd[-2:], ("--paginate", "--slurp"))
                    return "[[]]"
            self.fail(cmd)

        with patch.object(Path, "exists", return_value=False), patch.object(
                Path, "read_text", return_value=json.dumps(dict(id="C", predecessor=parent))), patch.dict(
                resolve.__globals__, run=run, verified_head=lambda p, t: p["head"],
                ancestor=lambda *_: False):
            for mode in ("review", "run", "qa", "answers", "statuses", "owed", "reply",
                         "land", "publish", "confirm", "pushed", "check", "merge", "stack-proof"):
                with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, "Missing ancestor"):
                    resolve("a/b", "origin", "main", "task/C", "C", "task.json",
                            mode, "", "B 2 " + parent["head"])


    def test_stack_proof_needs_live_approval_and_adjacent_open_child(self):
        import io
        import json
        from contextlib import chdir, redirect_stdout
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        resolve = runpy.run_path(str(LIB / "predecessor.py"))["resolve"]
        repo = {"full_name": "a/b"}
        pin = dict(task="A", head="a"*40, number=11)
        parent = dict(number=11, state="open", draft=False, base=dict(ref="main", repo=repo),
                      head=dict(ref="task/A", sha=pin["head"], repo=repo))
        child = dict(number=12, state="open", html_url="url", base=dict(ref="task/A", repo=repo),
                     head=dict(ref="task/B", sha="b"*40, repo=repo))
        def run(*cmd):
            if cmd[:2] == ("git", "fetch"):
                return ""
            if cmd[:2] == ("git", "rev-parse"):
                if cmd[-1] == "HEAD":
                    return "c"*40 if case == "moved" else "b"*40
                return pin["head"] if cmd[-1].endswith("task/A") else "d"*40
            if cmd[2].endswith("pulls/11"):
                return json.dumps(parent)
            if "/status?" in cmd[2]:
                state = "pending" if case == "pending" else "success"
                revision = "f"*40 if case == "stale" else pin["head"]
                return json.dumps(dict(sha=revision, statuses=[dict(context="loop/review", state=state)]))
            self.fail(cmd)
        with TemporaryDirectory() as folder, chdir(folder), patch.dict(
                resolve.__globals__, run=run, verified_head=lambda *_: pin["head"],
                ancestor=lambda *_: False, membership_pages=lambda *_: [child],
                verify_root=lambda *_: None, verify_segments=lambda *_: None,
                registered_pair=lambda *_: None if case == "separated" else 7):
            Path("task.json").write_text(json.dumps(dict(id="B", predecessor=pin)))
            for case in ("ready", "pending", "stale", "moved", "separated"):
                args = ("a/b", "origin", "main", "task/B", "B", "task.json",
                        "stack-proof", "url", "A 11 " + pin["head"])
                with self.subTest(case=case), redirect_stdout(io.StringIO()) as out:
                    if case == "ready":
                        resolve(*args)
                        self.assertEqual(json.loads(out.getvalue())["stack"], 7)
                    else:
                        with self.assertRaises(ValueError):
                            resolve(*args)

    def test_shared_delivery_rechecks_live_parent_and_stack(self):
        import subprocess
        source = (LIB / "publish.sh").read_text()
        start = source.index('if [ "$DEPENDENT" = yes ] && [ "$STACK_PROOF" = yes ] && [ "$BASE" != "$DESTINATION" ]; then')
        block = source[start:source.index('elif [ "$DEPENDENT"', start)] + "fi"
        proof = """
set -eu
DEPENDENT=yes STACK_PROOF=yes DESTINATION=main BRANCH=task/B PR_URL=url
BASE=task/A MERGE_BASE=abc HEAD_COMMIT=def PR_NUMBER=12 RUN=test
dependency_target() {
  test "$3" = stack-proof || return 1
  PR_TARGET=$BASE TARGET_TIP=abc CHILD_HEAD=def CHILD_NUMBER=12
  PREDECESSOR_PIN="A 11 abc" PROOF_STACK=7
  case "$1" in
    stale) TARGET_TIP=old ;;
    other) CHILD_HEAD=other ;;
    pr) PREDECESSOR_PIN="A 13 abc" ;;
    stack) PROOF_STACK=8 ;;
    closed) return 1 ;;
  esac
}
waiting() { exit 75; }
run_e2e_record() { echo /dev/stdin; }
DESTINATION=$1
"""
        data = '{"shared_build":{"stack":"7","index":1,"target":"task/A","numbers":[11,12],"heads":["abc","def"]}}'
        for case in ("main", "stale", "other", "pr", "stack", "closed"):
            result = subprocess.run(["bash", "-c", proof + block, "_", case], input=data,
                                    text=True, timeout=15)
            self.assertEqual(result.returncode, 0 if case == "main" else 75, case)

    def test_root_cannot_drop_local_dependency(self):
        import json
        from unittest.mock import patch
        verify = runpy.run_path(str(LIB / "predecessor.py"))["verify_root"]
        root = dict(number=2, head=dict(ref="task/B", sha="b"*40))
        saved = dict(repo="a/b", destination="main", branch="task/B", number=2,
                     parent=dict(task="A", head="a"*40, number=1), target="task/A",
                     tip="a"*40, exempt="")
        with patch.object(Path, "exists", return_value=True), patch.object(
                Path, "read_text", return_value=json.dumps(saved)), patch.dict(
                verify.__globals__, declared_parent=lambda *_: None):
            with self.assertRaises(ValueError):
                verify(root, "d"*40, "main", None, None)


    def test_closed_entries_cannot_be_added_again(self):
        from itertools import permutations
        register = runpy.run_path(str(LIB / "predecessor.py"))["register"]
        chain = [dict(number=n, state="open", head=dict(ref=str(n), sha=str(n)*40),
                      base=dict(ref=str(n-1))) for n in (1, 2, 3)]
        for retired in chain:
            for rows in permutations([dict(retired, state="closed"),
                                      *(row for row in chain if row != retired)]):
                def api(path, *args):
                    self.assertFalse(args, "Do not append an existing closed entry")
                    if path.startswith("stacks?"):
                        return [] if path.endswith(str(retired["number"])) else [dict(number=4, open=True)]
                    return dict(number=4, open=True, pull_requests=list(rows))
                with self.assertRaises(ValueError):
                    register(api, chain)


    def test_invalid_membership_never_authorizes_creation(self):
        code = runpy.run_path(str(LIB / "predecessor.py"))
        chain = [dict(number=n, state="open", head=dict(ref=str(n), sha=str(n)*40),
                      base=dict(ref="main")) for n in (1, 2)]
        for response in ({}, "", None, False, [None], [{}], [dict(number=True, open=True)],
                         [dict(number=4, open=0)]):
            def api(path, *args):
                self.assertFalse(args, "A malformed response cannot authorize a write")
                return response
            with self.subTest(response=response):
                with self.assertRaises(ValueError):
                    code["register"](api, chain)
                with self.assertRaises(ValueError):
                    code["registered_pair"](api, *chain)


    def test_squash_in_descendant_does_not_count_for_root(self):
        from unittest.mock import patch
        verify = runpy.run_path(str(LIB / "predecessor.py"))["verified_squash"]
        with patch.dict(verify.__globals__, dict(run=lambda *_: "tree",
                                               ancestor=lambda a, b: b != "root")):
            with self.assertRaises(ValueError):
                verify("a"*40, "parent", "main", "root")
            self.assertEqual(verify("a"*40, "parent", "main", "child"), "parent")

    def test_retargeted_root_needs_integrated_parent(self):
        from unittest.mock import patch
        verify = runpy.run_path(str(LIB / "predecessor.py"))["verify_root"]
        parent = dict(task="A", head="a"*40, number=1)
        root = dict(head=dict(ref="task/B", sha="b"*40))
        def api(path):
            self.assertEqual(path, "pulls/1")
            return dict(number=1, head=dict(sha=parent["head"]), merged=False)
        def check(pr, ref):
            self.assertEqual(ref, "task/A")
        with patch.dict(verify.__globals__, dict(declared_parent=lambda *_: parent,
                                               verified_head=lambda *_: None,
                                               ancestor=lambda a, b: b != "old")):
            with self.assertRaises(ValueError):
                verify(root, "old", "main", api, check)
            verify(root, "new", "main", api, check)


    def test_inconsistent_membership_stops_both_readers(self):
        code = runpy.run_path(str(LIB / "predecessor.py"))
        chain = [dict(number=n, state="open", head=dict(ref=str(n), sha=str(n)*40),
                      base=dict(ref="main")) for n in (1, 2)]
        for conflict in (1, 2):
            def api(path):
                if path.startswith("stacks?"):
                    return [dict(number=4, open=True), dict(number=4, open=not path.endswith(str(conflict)))]
                return dict(number=4, open=True, pull_requests=chain)
            with self.assertRaises(ValueError):
                code["register"](api, chain)
            with self.assertRaises(ValueError):
                code["registered_pair"](api, *chain)


    def test_retired_parent_needs_matching_order_and_heads(self):
        pair = runpy.run_path(str(LIB / "predecessor.py"))["registered_pair"]
        def member(number):
            return dict(number=number, state="closed" if number == 1 else "open",
                        head=dict(ref=str(number), sha=str(number)*40),
                        base=dict(ref="main"))
        parent, child, other = map(member, (1, 2, 3))
        moved = dict(parent, head=dict(ref="1", sha="0"*40))
        for rows, expected in (([], None), ([child, parent], None), ([moved, child], None),
                               ([parent, dict(child, state="closed")], None),
                               ([dict(parent, state="open"), child], None),
                               ([parent, other, child], None), ([parent, child, other], 4)):
            def api(path):
                if path in ("stacks?pull_request=1", "stacks?pull_request=2"):
                    return [dict(number=4, open=True)]
                self.assertEqual(path, "stacks/4")
                return dict(number=4, open=True, pull_requests=rows)
            self.assertEqual(pair(api, parent, child), expected)

        for a, b in (([4], [4, 5]), ([5], [4]), ([], [4]), ([4, 5], [5, 4])):
            def competing(path):
                if path.startswith("stacks?"):
                    return [dict(number=n, open=True) for n in (a if path.endswith("1") else b)]
                rows = [parent, child] if path.endswith("4") else [child, parent]
                return dict(number=int(path[-1]), open=True, pull_requests=rows)
            self.assertIsNone(pair(competing, parent, child))

    def test_registration_and_final_check_agree_on_intervening_history(self):
        module = runpy.run_path(str(LIB / "predecessor.py"))
        def member(number, state):
            return dict(number=number, state=state, head=dict(ref=str(number), sha=str(number)*40),
                        base=dict(ref=str(number-1)))
        parent, child, old = member(1, "open"), member(2, "open"), member(3, "closed")
        chain = [parent, child]
        for rows, valid in (([old, *chain], True), ([*chain, old], True),
                            ([parent, old, child], False), ([dict(parent, state="closed"), *chain], False)):
            def api(path, *args):
                self.assertFalse(args, "Do not modify a conflicting stack")
                if path.startswith("stacks?"):
                    return [dict(number=4, open=True)]
                return dict(number=4, open=True, pull_requests=rows)
            with self.subTest(rows=rows):
                self.assertEqual(module["registered_pair"](api, parent, child), 4 if valid else None)
                if valid:
                    self.assertEqual(module["register"](api, chain), 4)
                else:
                    with self.assertRaises(ValueError):
                        module["register"](api, chain)

    def test_registration_requires_consistent_membership_before_and_after_add(self):
        register = runpy.run_path(str(LIB / "predecessor.py"))["register"]
        chain = [dict(number=n, state="open", head=dict(ref=str(n), sha=str(n)*40),
                      base=dict(ref=str(n-1))) for n in (1, 2, 3)]
        for listed, detail, adds in [({1, 3}, 3, 0), ({2, 3}, 3, 0), ({1, 2, 3}, 2, 0),
                                     ({1, 2}, 2, 1)]:
            writes = []

            def api(path, *args):
                if path.startswith("stacks?"):
                    return [dict(number=4, open=True)] if int(path[-1]) in listed else []
                if path == "stacks/4":
                    return dict(number=4, open=True, pull_requests=chain if writes else chain[:detail])
                self.assertEqual(path, "stacks/4/add")
                writes.append(args)
                return dict(number=4)

            with self.subTest(listed=listed, detail=detail):
                with self.assertRaises(ValueError):
                    register(api, chain)
                self.assertEqual(len(writes), adds)


class DependencyInput(unittest.TestCase):
    def test_conflicting_keys_cannot_select_a_dependency(self):
        from unittest.mock import patch

        resolve = runpy.run_path(str(LIB / "predecessor.py"))["resolve"]
        for source in ("task", "record", "response"):
            for raw in ('{"predecessor":null,"predecessor":{}}',
                        '{"parent":{"head":"old","head":"new"}}',
                        '{"predecessor":{"number":1,"number":2}}',
                        '{"predecessor":{"task":"A","t\\u0061sk":"B"}}'):
                with self.subTest(source=source, raw=raw), \
                        patch.object(Path, "exists", return_value=source == "record"), \
                        patch.object(Path, "read_text", return_value='{"id":"B"}' if source == "response" else raw), \
                        patch.dict(resolve.__globals__, run=lambda *_: raw):
                    with self.assertRaisesRegex(ValueError, "Duplicate"):
                        resolve("owner/repo", "origin", "main", "task/B", "B",
                                "task.json" if source != "record" else "", "land")

    def test_offline_cannot_accept_only_the_last_parent(self):
        import json
        from unittest.mock import patch

        resolve = runpy.run_path(str(LIB / "predecessor.py"))["resolve"]
        parent = dict(task="A", head="a"*40, number=1)
        record = dict(repo="owner/repo", destination="main", branch="task/B",
                      target="task/A", parent=parent, tip=parent["head"], exempt="")
        valid = json.dumps(dict(id="B", predecessor=parent))
        conflict = '{"predecessor":null,' + valid[1:]
        args = ("owner/repo", "origin", "main", "task/B", "B", "task.json", "offline")
        with patch.object(Path, "exists", return_value=True), patch("builtins.print") as emitted, \
                patch.dict(resolve.__globals__, ancestor=lambda *_: True, run=lambda *cmd: "A" if cmd[1] == "log" else record["tip"]):
            with patch.object(Path, "read_text", side_effect=[json.dumps(record), valid]):
                resolve(*args)
            self.assertEqual(json.loads(emitted.call_args.args[0]), record)
            emitted.reset_mock()
            with patch.object(Path, "read_text", side_effect=[json.dumps(record), conflict]):
                with self.assertRaisesRegex(ValueError, "Duplicate"):
                    resolve(*args)
            emitted.assert_not_called()

    def test_tracking_ref_alone_does_not_prove_a_pending_parent(self):
        import json
        from unittest.mock import patch

        resolve = runpy.run_path(str(LIB / "predecessor.py"))["resolve"]
        parent = dict(task="A", head="a"*40, number=1)
        args = ("owner/repo", "origin", "main", "task/B", "B", "task.json", "offline")
        for target, tip, tracking, valid in (
                ("task/A", "b", "b", False), ("task/A", "a", "b", False),
                ("task/A", "a", "a", True), ("main", "b", "b", True),
                ("main", "b", "c", False)):
            record = dict(repo=args[0], destination=args[2], branch=args[3],
                          target=target, parent=parent, tip=tip*40, exempt="")
            with self.subTest(target=target, tip=tip, tracking=tracking), \
                    patch.object(Path, "exists", return_value=True), \
                    patch.object(Path, "read_text", side_effect=[
                        json.dumps(record), json.dumps(dict(id="B", predecessor=parent))]), \
                    patch("builtins.print") as emitted, \
                    patch.dict(resolve.__globals__, ancestor=lambda *_: True, run=lambda *cmd: "A" if cmd[1] == "log" else tracking*40):
                if valid:
                    resolve(*args)
                    self.assertEqual(json.loads(emitted.call_args.args[0]), record)
                else:
                    with self.assertRaisesRegex(ValueError, "No verified local target"):
                        resolve(*args)
                    emitted.assert_not_called()

    def test_online_refuses_conflicting_saved_route_before_network(self):
        import json
        from unittest.mock import patch
        resolve = runpy.run_path(str(LIB / "predecessor.py"))["resolve"]
        parent = dict(task="A", head="a"*40, number=1)
        original = dict(repo="a/b", destination="main", branch="task/B", parent=parent,
                        target="task/A", tip=parent["head"], exempt="")
        for changes in (dict(target="other"), dict(tip="b"*40), dict(exempt="b"*40),
                        dict(independent=True), dict(squash="f"*40)):
            with self.subTest(changes=changes), patch.object(Path, "exists", return_value=True), \
                    patch.object(Path, "read_text", side_effect=[
                        json.dumps(dict(original, **changes)), json.dumps(dict(id="B", predecessor=parent))]), \
                    patch.dict(resolve.__globals__, run=lambda *_: self.fail("unexpected command")):
                with self.assertRaises(ValueError):
                    resolve("a/b", "origin", "main", "task/B", "B", "task.json", "land")

    def test_offline_never_excludes_unproved_history(self):
        import json
        from unittest.mock import patch

        resolve = runpy.run_path(str(LIB / "predecessor.py"))["resolve"]
        head, tip, merged, other = (c*40 for c in "abcd")
        parent = dict(task="A", head=head, number=1)
        args = ("owner/repo", "origin", "main", "task/B", "B", "task.json", "offline")
        for target, exempt, proof, direct, valid in (
                ("task/A", other, None, False, False), ("task/A", head, None, False, False),
                ("main", other, None, True, False), ("main", "", None, False, False),
                ("main", head, None, False, False), ("main", head, other, False, False),
                ("main", head, merged, False, True), ("main", "", None, True, True)):
            record = dict(repo=args[0], destination=args[2], branch=args[3],
                          target=target, parent=parent, tip=head if target != "main" else tip,
                          exempt=exempt)
            if proof:
                record["squash"] = proof

            def git(*cmd):
                if cmd[1] == "rev-list":
                    return head
                if cmd[1] == "log":
                    return "A"
                if cmd[1] == "show":
                    return "e"*40
                if cmd[1] == "merge-tree" or cmd[-1].endswith("^{tree}"):
                    return "f"*40
                self.assertEqual(cmd[1], "rev-parse")
                return record["tip"]

            def ancestor(old, new):
                return old in (head, merged) and (new == "HEAD" or old == merged or direct)

            with self.subTest(record=record, direct=direct), patch.object(Path, "exists", return_value=True), \
                    patch.object(Path, "read_text", side_effect=[
                        json.dumps(record), json.dumps(dict(id="B", predecessor=parent))]), \
                    patch("builtins.print") as emitted, patch.dict(resolve.__globals__, ancestor=ancestor, run=git):
                if valid:
                    resolve(*args)
                    self.assertEqual(json.loads(emitted.call_args.args[0])["exempt"], exempt)
                else:
                    with self.assertRaises((ValueError, KeyError)):
                        resolve(*args)
                    emitted.assert_not_called()

    def test_merge_trailers_cannot_override_the_predecessor_identity(self):
        from unittest.mock import patch

        verify = runpy.run_path(str(LIB / "predecessor.py"))["verified_head"]
        parent = dict(task="A", head="a"*40, number=1)
        for trailers, ok in (("", True), ("A", True), ("C", False), ("A\nC", False)):
            def git(*args):
                if args[1] == "rev-list":
                    return "b"*40
                if "-1" in args:
                    return "A"
                return trailers
            with self.subTest(trailers=trailers), patch.dict(verify.__globals__, run=git, ancestor=lambda *_: True):
                if ok:
                    self.assertEqual(verify(parent, "B"), parent["head"])
                else:
                    with self.assertRaises(ValueError):
                        verify(parent, "B")

    def test_existing_receipt_cannot_be_treated_as_absent(self):
        from unittest.mock import patch

        resolve = runpy.run_path(str(LIB / "predecessor.py"))["resolve"]
        for raw in ("{}", "null", "false", "0", "[]", '""', '{"parent":{}}'):
            with self.subTest(raw=raw), patch.object(Path, "exists", return_value=True), \
                    patch.object(Path, "read_text", side_effect=[raw, "{}"]), \
                    patch.dict(resolve.__globals__, run=lambda *_: "[]"), patch("builtins.print") as emitted:
                with self.assertRaisesRegex(ValueError, "Incomplete dependency record"):
                    resolve("owner/repo", "origin", "main", "task/B", "B", "task.json", "land")
                emitted.assert_not_called()

    def test_provisional_review_never_inherits_a_cached_success(self):
        module = runpy.run_path(str(LIB / "predecessor.py"))
        for revision, statuses, expected in (("current", ["pending"], "pending"),
                                             ("current", ["failure"], "failure"),
                                             ("old", ["success"], "unknown"),
                                             ("current", ["success", "failure"], "unknown"),
                                             ("current", ["success"], "success")):
            def api(path):
                return dict(sha=revision, statuses=[dict(context="loop/review", state=s) for s in statuses])
            with self.subTest(revision=revision, statuses=statuses):
                self.assertEqual(module["review_state"](api, "current"), expected)

    def test_child_result_is_independent_of_parent_approval(self):
        import subprocess

        script = (LIB / "pr-post.sh").read_text()
        start = script.index("post_review_result() {")
        function = script[start:script.index("\n}", start)+2]
        trial = r"""
set -eu
HEAD_COMMIT=child
post_status() { echo "$1 $2 $3"; }
for context in loop/review loop/repair; do
  for DEPENDENT in yes no; do
    for PARENT_REVIEW in unknown success failure pending error; do
      for state in pending success failure; do
        echo "$DEPENDENT $PARENT_REVIEW $context $state"
        post_review_result "$context" "$state" message
      done
    done
  done
done
"""
        lines = subprocess.check_output(["bash", "-p", "-c", function + trial],
                                        timeout=10, text=True).splitlines()
        self.assertEqual(len(lines), 120)
        for before, after in zip(lines[::2], lines[1::2]):
            dependent, parent, context, child = before.split()
            self.assertEqual(after, f"child {context} {child}", before)


class IntermediateLink(unittest.TestCase):
    def test_require_the_recorded_edge_before_registering_an_ancestor(self):
        from unittest.mock import patch
        import json
        module = runpy.run_path(str(LIB / "predecessor.py"))
        check = module["verify_link"]
        previous = dict(number=1, head=dict(ref="task/A", sha="a"*40))
        current = dict(number=2, head=dict(ref="task/B", sha="b"*40))
        parent = dict(task="A", head="a"*40, number=1)
        good = dict(repo="a/b", branch="task/B", number=2, destination="main",
                    target="task/A", tip="a"*40, parent=parent, exempt="")
        marker = "B\tTask-Predecessor:A 1 " + parent["head"]
        current["head"]["sha"] = "b"*40
        with patch.dict(check.__globals__, verified_head=lambda p, t: p["head"],
                        run=lambda *args: marker), patch.object(Path, "exists", return_value=True):
            with patch.object(Path, "read_text", return_value=json.dumps(good)):
                check(previous, current, "a/b", "main")
            for bad in [dict(parent=dict(parent, number=8)), dict(parent=dict(parent, head="f"*40)),
                        dict(parent=dict(parent, task="C")), dict(number=3), dict(repo="x/y"),
                        dict(tip="e"*40), dict(target="main"), dict(destination="dev"),
                        dict(squash="f"*40), dict(closed=True), dict(independent=True),
                        dict(exempt=None)]:
                with self.subTest(bad=bad), patch.object(Path, "read_text",
                                                         return_value=json.dumps({**good, **bad})):
                    with self.assertRaises(ValueError):
                        check(previous, current, "a/b", "main")

        with patch.object(Path, "exists", return_value=False), patch.dict(
                check.__globals__, verified_head=lambda p, t: p["head"], ancestor=lambda *_: False):
            for entry in ("", "B", "B\tTask-Predecessor:", "B\tTask-Predecessor:A 2 " + "a"*40, "B\tTask-Predecessor:A 1 " + "f"*40,
                          "B\tTask-Predecessor:A 1 " + "f"*40 + "\n" + marker):
                with patch.dict(check.__globals__, run=lambda *args: entry):
                    with self.assertRaises(ValueError):
                        check(previous, current, "a/b", "main")
            with patch.dict(check.__globals__, run=lambda *args: marker):
                check(previous, current, "a/b", "main")

            def forward(*args):
                self.assertNotIn("--no-merges", args)
                return "B\tTask-Predecessor:A 1 " + "f"*40
            with patch.dict(check.__globals__, run=forward,
                            ancestor=lambda old, new: (old, new) == ("f"*40, "a"*40)):
                check(previous, current, "a/b", "main")

    def test_conflict_precedes_any_github_access(self):
        from unittest.mock import patch, Mock
        import json
        resolve = runpy.run_path(str(LIB / "predecessor.py"))["resolve"]
        declaration = dict(id="B", predecessor=dict(task="A", head="a"*40, number=1))
        for mode in ("confirm", "pushed", "publish"):
            run = Mock(side_effect=AssertionError("unexpected external action"))
            with patch.object(Path, "exists", return_value=False), patch.dict(
                    resolve.__globals__, run=run), patch.object(
                    Path, "read_text", return_value=json.dumps(declaration)):
                with self.assertRaisesRegex(ValueError, "identity"):
                    resolve("a/b", "origin", "main", "task/B", "B", "task.json",
                            mode, "", "A 9 " + "a"*40)
                run.assert_not_called()

    def test_uncommitted_declaration_cannot_publish(self):
        import json
        from unittest.mock import patch
        resolve = runpy.run_path(str(LIB / "predecessor.py"))["resolve"]
        declaration = dict(id="B", predecessor=dict(task="A", head="a"*40, number=1))
        def history(*cmd):
            self.assertEqual(cmd[:2], ("git", "log"))
            return "B"
        with patch.object(Path, "exists", return_value=False), patch.dict(
                resolve.__globals__, run=history), patch.object(
                Path, "read_text", return_value=json.dumps(declaration)):
            for mode in ("publish", "confirm", "pushed", "check", "final", "merge", "review",
                         "statuses", "qa", "answers", "run", "reply", "owed", "work", "comments", "body",
                         "offline-published"):
                with self.assertRaisesRegex(ValueError, "task landing"):
                    resolve("a/b", "origin", "main", "task/B", "B", "task.json", mode)

    def test_history_uses_git_trailer_values_for_the_exact_task(self):
        from unittest.mock import patch
        verify = runpy.run_path(str(LIB / "predecessor.py"))["verify_history"]
        parent = dict(task="A", head="a"*40, number=1)

        def log(*cmd):
            self.assertIn("--regexp-ignore-case", cmd)
            self.assertIn("--grep=Task-Predecessor", cmd)
            return "b\tTask-Predecessor:A 8 " + "b"*40 + "\nB\tTask-Predecessor:A 1 " + parent["head"]

        with patch.dict(verify.__globals__, run=log):
            verify("B", parent, "HEAD")
        with patch.dict(verify.__globals__, run=lambda *_: "B,C\tTask-Predecessor:A 1 " + parent["head"]):
            with self.assertRaises(ValueError):
                verify("B", parent, "HEAD")


class PublicationInputs(unittest.TestCase):
    def test_only_actual_content_conflicts_can_differ_from_the_merge_tree(self):
        import subprocess
        import tempfile
        fixture = r"""
set -eu
LIB_DIR="$1"
. "$LIB_DIR/common.sh"
git init -q -b main
printf 'base\n' >'shared name'
echo stable >other
git add . && git commit -qm base
git switch -qc task/T-001
echo reviewed >'shared name'
git commit -qam reviewed -m "Task-Id: T-001"
TASK_COMMIT=$(git rev-parse HEAD)
git switch -q main
echo newer >'shared name'
git commit -qam upstream
git switch -q task/T-001
git merge -q --no-edit main && exit 1
echo resolved >'shared name'
git add . && git commit -qm resolution
REMOTE=origin BRANCH=task/T-001 TASK_ID=T-001 BASE_REF=main DESTINATION_TIP='' VERIFIED_PARENT=''
DEPENDENT=no
refuse(){ echo "$1";exit 3; }
check_merge(){
 HEAD_COMMIT=$(git rev-parse HEAD)
 eval "$(sed -n '/^  merges=.*git rev-list --first-parent/,/^  done$/p' "$LIB_DIR/publish.sh")"
 test -n "$merges"
}
check_merge
reject(){
 rc=0
 (check_merge) || rc=$?
 test "$rc" = 3
}
DEPENDENT=yes
reject
DEPENDENT=no
echo smuggled >other
git commit -qam patch --amend
reject
git restore --source=main -- other
git rm -q 'shared name'
ln -s other 'shared name'
git add . && git commit -qm link --amend
reject
"""
        with tempfile.TemporaryDirectory() as work:
            subprocess.run(["bash", "-c", fixture, "resolution", str(LIB)], cwd=work,
                           check=True, stdout=subprocess.PIPE, timeout=60)

    def test_merge_of_a_second_copy_preserves_only_the_reviewed_tree(self):
        import subprocess
        import tempfile
        fixture = r"""
set -eu
lib="$1"
. "$lib/common.sh"
git init -q -b main
git commit -qm base --allow-empty
git switch -qc task/T-001
echo reviewed >work;git add work;git commit -qm reviewed -m "Task-Id: T-001"
REMOTE=origin BRANCH=task/T-001 TASK_ID=T-001 BASE_REF=main DESTINATION_TIP='' VERIFIED_PARENT=''
TASK_COMMIT=$(git rev-parse HEAD)
landing_opens_pull_request(){ return 0; }
refuse(){ echo "$1";exit 3; }
check_merge(){
 HEAD_COMMIT=$(git rev-parse HEAD)
 eval "$(sed -n '/^  merges=.*git rev-list --first-parent/,/^  done$/p' "$lib/publish.sh")"
 test -n "$merges"
}
for kind in same changed wrong unknown amended;do
 git switch -q -c "peer-$kind" main
 if [ "$kind" = changed ];then echo extra >extra;git add extra;fi
 id=T-001
 if [ "$kind" = wrong ];then id=T-002;fi
 git commit -qm "peer-$kind" --allow-empty -m "Task-Id: $id"
 if [ "$kind" != unknown ];then git update-ref refs/remotes/origin/task/T-001 HEAD;fi
 git switch -q --detach "$TASK_COMMIT"
 git merge -q --no-ff "peer-$kind" -m merge -m "Task-Id: T-001"
 if [ "$kind" = amended ];then echo unreviewed >work;git commit -qam patch --amend;fi
 status=0
 (check_merge) || status=$?
 if [ "$kind" = same ]; then test "$status" = 0; else test "$status" = 3; fi
done
"""
        with tempfile.TemporaryDirectory() as work:
            subprocess.run(["bash", "-c", fixture, "publish-test", str(LIB)], cwd=work,
                           check=True, stdout=subprocess.PIPE, timeout=120)

    def test_change_during_description_prevents_creation(self):
        import subprocess
        import tempfile
        script = (LIB / "publish.sh").read_text()
        start = script.index('    if [ "$DEPENDENT" = yes ]; then\n      original_tip=')
        guard = script[start:script.index('    PR_URL="$(gh pr create', start)]
        fixture = r"""
set -eu
DEPENDENT=yes TARGET_TIP=t DESTINATION_TIP=d PREDECESSOR_PIN=p CHILD_NUMBER="" PR_TARGET=task/A
BASE=task/A BRANCH=task/B DESTINATION=main HEAD_COMMIT=h REMOTE=origin BODY_FILE=body
waiting() { exit 5; }
dependency_target() {
  test "$3" = publish || return 1
  case "$scenario" in
    parent) PR_TARGET=main ;;
    moved) TARGET_TIP=u ;;
    destination) DESTINATION_TIP=e ;;
    missing) DESTINATION_TIP= ;;
    declaration) PREDECESSOR_PIN=q ;;
    removed) DEPENDENT=no ;;
    duplicate) CHILD_NUMBER=4 ;;
    offline) return 1 ;;
  esac
}
git() {
  if [ "$1" = ls-remote ]; then
    [ "$scenario" != lost ] || return 2
    if [ "$scenario" = remote ]; then echo stale; else printf 'h\trefs/heads/task/B\n'; fi
  elif [ "$scenario" = local ]; then echo changed; else echo h; fi
}
"""
        with tempfile.TemporaryDirectory() as work:
            for case in "stable parent moved destination missing declaration removed duplicate offline lost remote local".split():
                body = Path(work, "body")
                body.touch()
                result = subprocess.run(["bash", "-p", "-c", "scenario="+case+"\n"+fixture+guard],
                                        cwd=work, timeout=5)
                self.assertEqual(result.returncode, 0 if case == "stable" else 5, case)
                self.assertEqual(body.exists(), case == "stable", case)

    def test_move_before_or_during_push_cannot_publish_new_work(self):
        import subprocess
        import tempfile
        script = (LIB / "publish.sh").read_text()
        start = script.index('  # Pin the source')
        push = script[start:script.index('  if ! landing_opens_pull_request', start)]
        fixture = r"""
set -eu
git init -q --bare remote
git init -q -b task/B work
cd work
git remote add origin ../remote
git config user.name Fixture
git config user.email fixture@example.invalid
git commit -qm checked --allow-empty
HEAD_COMMIT=$(git rev-parse HEAD)
BRANCH=task/B REMOTE=origin
refuse() { exit 3; }
fail() { exit 1; }
case "$1" in
  narrow) git config remote.origin.fetch '+refs/heads/main:refs/remotes/origin/main' ;;
  before) git commit -qm unrelated --allow-empty ;;
  during)
    printf '%s\n' '#!/bin/sh' 'git commit -qm unrelated --allow-empty' >.git/hooks/pre-push
    chmod +x .git/hooks/pre-push ;;
esac
"""
        for case in ("stable", "narrow", "before", "during"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as work:
                result = subprocess.run(["bash", "-p", "-c", fixture+push, "fixture", case],
                                        cwd=work, timeout=30, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0 if case in ("stable", "narrow") else 3, result.stderr)
                remote = subprocess.check_output(["git", "ls-remote", "origin", "refs/heads/task/B"],
                                                 cwd=Path(work)/"work", text=True)
                if case == "before":
                    self.assertFalse(remote)
                else:
                    if case == "narrow":
                        for key, value in (("remote", "origin"), ("merge", "refs/heads/task/B")):
                            self.assertEqual(subprocess.check_output(
                                ["git", "config", f"branch.task/B.{key}"], cwd=Path(work)/"work",
                                text=True).strip(), value)
                    ref = {"stable": "@{upstream}", "narrow": "HEAD"}.get(case, "HEAD^")
                    expected = subprocess.check_output(["git", "rev-parse", ref],
                                                       cwd=Path(work)/"work", text=True).strip()
                    self.assertEqual(remote.split()[0], expected)

    def test_open_child_beyond_first_page(self):
        import json
        from unittest.mock import patch
        module = runpy.run_path(str(LIB / "predecessor.py"))
        pages = module["membership_pages"]
        choose = module["task_pr"]
        closed = [dict(number=i+1, state="closed") for i in range(100)]
        current = dict(number=101, state="open")
        self.assertIsNone(choose([]))
        self.assertEqual(choose(closed), closed[0])
        with patch.dict(pages.__globals__, run=lambda *a: json.dumps([closed, [current]])):
            self.assertEqual(choose(pages("pulls?head=a:branch")), current)
        for extra in (closed[0], current, dict(number=102, state="open"), None):
            with self.assertRaises(ValueError):
                choose(closed + [current, extra])

    def test_stack_membership_includes_conflicts_on_later_pages(self):
        from unittest.mock import patch
        module = runpy.run_path(str(LIB / "predecessor.py"))
        pages = module["membership_pages"]
        def read(*args):
            self.assertEqual(args[-2:], ("--paginate", "--slurp"))
            return '[[{"number":1,"open":true}],[{"number":1,"open":false}]]'
        with patch.dict(pages.__globals__, run=read), self.assertRaisesRegex(ValueError, "Inconsistent"):
            module["open_stacks"](pages, 1)
        for response in ("[]", "[null]", "[[],{}]"):
            with patch.dict(pages.__globals__, run=lambda *args: response), self.assertRaises(ValueError):
                pages("stacks")

    def test_foreign_task_below_a_valid_landing_is_visible_at_any_depth(self):
        import subprocess
        import tempfile
        from unittest.mock import patch
        verify = runpy.run_path(str(LIB / "predecessor.py"))["verify_segments"]
        with tempfile.TemporaryDirectory() as work:
            def git(*args):
                return subprocess.check_output(args, cwd=work, text=True).strip()
            git("git", "init", "-q")
            def land(task):
                git("git", "-c", "user.name=Fixture", "-c", "user.email=t@example.invalid",
                    "commit", "-qm", "land", "-m", "Task-Id: "+task, "--allow-empty")
                return git("git", "rev-parse", "HEAD")
            def pr(task, head):
                return dict(head=dict(ref="task/"+task, sha=head))
            tip = land("old")
            hidden = land("foreign")
            first = pr("A", land("A"))
            second = pr("B", land("B"))
            with patch.dict(verify.__globals__, run=git):
                with self.assertRaisesRegex(ValueError, "inside predecessor A"):
                    verify([first, second], tip, "")
                verify([first, second], tip, hidden)
                verify([first, second], hidden, "")
                land("foreign")
                with self.assertRaisesRegex(ValueError, "inside predecessor B"):
                    verify([first, pr("B", land("B"))], hidden, "")

    def test_reloaded_task_must_still_name_the_child(self):
        from unittest.mock import patch, Mock
        import json
        resolve = runpy.run_path(str(LIB / "predecessor.py"))["resolve"]
        run = Mock(side_effect=AssertionError("unexpected external action"))
        for changed in ("C", "", None):
            declaration = dict(predecessor=dict(task="A", head="a"*40, number=1))
            if changed is not None:
                declaration["id"] = changed
            with patch.object(Path, "exists", return_value=False), patch.dict(
                    resolve.__globals__, run=run), patch.object(
                    Path, "read_text", return_value=json.dumps(declaration)):
                for mode in ("publish", "pushed", "final", "confirm", "body", "merge"):
                    with self.assertRaisesRegex(ValueError, "Child task identity"):
                        resolve("a/b", "origin", "main", "task/B", "B", "task.json", mode)
        run.assert_not_called()

    def test_verified_squash_covers_side_history_but_not_new_work(self):
        import subprocess
        import tempfile
        script = r"""
set -eu
. "$1/common.sh"
git init -q -b main
git config user.name Fixture
git config user.email fixture@example.invalid
git commit --allow-empty -qm root
git switch -qc task/A
git commit --allow-empty -qm A -m "Task-Id: A"
git switch -qc side
echo extra >extra
git add extra
git commit -qm extra
git switch -q task/A
git merge -q --no-ff -m integrate side
git switch -qc task/B task/A^1
git commit --allow-empty -qm B -m "Task-Id: B"
git merge -q -m advance task/A
git switch -q main
git merge --squash task/A >/dev/null
git commit -qm squash -m "Task-Id: A"
git update-ref refs/remotes/origin/main HEAD
git switch -q task/B
git merge -q -m integrate main
landing_opens_pull_request() { return 0; }
test -n "$(commits_no_landing_made pr origin main)"
test -z "$(commits_no_landing_made pr origin main "$(git rev-parse task/A)")"
git commit --allow-empty -qm unrelated
commits_no_landing_made pr origin main "$(git rev-parse task/A)" | grep -q ' unrelated$'
"""
        with tempfile.TemporaryDirectory() as work:
            subprocess.run(["bash", "-p", "-c", script, "test", str(LIB)],
                           cwd=work, check=True, timeout=90)

    def test_only_completed_destination_work_is_excluded_beside_pending_parent(self):
        import subprocess
        import tempfile
        script = r"""
set -eu
. "$1/common.sh"
git init -q -b main
git config user.name Fixture
git config user.email fixture@example.invalid
land() { git commit -qm "$1" --allow-empty -m "Task-Id: $1"; }
land old
git switch -qc task/A
land A
git switch -qc task/B
land B
git switch -q main
land D
git switch -q task/B
git merge -q --no-edit main
other_tasks_on task/A B
echo
other_tasks_on task/A B "" "$(git rev-parse main)"
echo
land foreign
other_tasks_on task/A B "" "$(git rev-parse main)"
echo
"""
        with tempfile.TemporaryDirectory() as work:
            result = subprocess.check_output(["bash", "-p", "-c", script, "test", str(LIB)],
                                             cwd=work, text=True, timeout=60)
            self.assertEqual(result.splitlines(), ["D ", "", "foreign "])

    def test_conflicting_membership_across_pr_reads_prevents_writes(self):
        module = runpy.run_path(str(LIB / "predecessor.py"))
        chain = [dict(number=n, state="open", head=dict(ref=str(n), sha=str(n)*40),
                      base=dict(ref=str(n-1))) for n in (1, 2, 3)]
        for conflict in (1, 2, 3):
            def api(path, *args):
                self.assertFalse(args, "must reject contradictory evidence before writes")
                if path.startswith("stacks?"):
                    return [dict(number=4, open=not path.endswith(str(conflict)))]
                return dict(number=4, open=True, pull_requests=chain[:2])
            with self.subTest(conflict=conflict), self.assertRaisesRegex(ValueError, "Inconsistent"):
                module["register"](api, chain)
            if conflict != 3:
                with self.assertRaisesRegex(ValueError, "Inconsistent"):
                    module["registered_pair"](api, *chain[:2])
