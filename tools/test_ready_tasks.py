"""Ready work is a property of the current tracker, independent of display order."""
from pathlib import Path
import runpy
import unittest

ROOT = Path(__file__).resolve().parents[1]
choose = runpy.run_path(str(ROOT / "templates/review/lib/ready_tasks.py"))["select"]


def task(number, state="💡 to-do", depends=""):
    return f"### T-{number:03}: Example\n- **Status**: {state}\n{depends}\n"


class Ready(unittest.TestCase):
    def test_both_directions_and_context(self):
        edges = task(2, depends="- **Blocked by**:\n    T-001 Example")
        edges += task(3, depends="- **Shares context with**:\n    T-001 Example")
        parent = task(1, depends="- **Blocks**:\n    T-002 Example")
        self.assertEqual(choose(edges+parent)["ready"], ["T-003", "T-001"])
        self.assertEqual(choose(edges+task(1, "done"))["ready"], ["T-002", "T-003"])

    def test_spacing_and_inactive_markup(self):
        parent = task(1, depends="- **Blocks**:\n    T-002 Example\n\n    T-003 Example")
        self.assertEqual(choose(parent+task(2)+task(3))["ready"], ["T-001"])
        for start, end in (("<!--", "-->"), ("```md", "```"), ("~~~", "~~~")):
            with self.subTest(start=start):
                hidden = f"{start}\n- **Blocked by**:\n    T-002 Other\n{end}"
                self.assertEqual(choose(task(1, depends=hidden))["ready"], ["T-001"])

    def test_table_in_the_training_project(self):
        sample = (ROOT / "tools/evals/place.sh").read_text()
        text = sample.split("cat >TASK_TRACKER.md <<'MD'\n", 1)[1].split("\nMD\n", 1)[0]
        self.assertEqual(choose(text)["ready"], ["T-003", "T-004"])
        self.assertEqual(choose(text)["waiting"]["T-005"]["requires"], {"T-003": "todo"})

    def test_status_must_agree(self):
        child = task(2, depends="- **Blocked by**: T-001 Example")
        for value in ("✅ in progress", "done to-do", "✅ pending", "💡 done", "done, cancelled"):
            with self.subTest(value=value):
                self.assertEqual(choose(task(1, value)+child+task(3))["ready"], ["T-003"])
        for value in ("✅", "Done", "✅ done"):
            self.assertEqual(choose(task(1, value)+child)["ready"], ["T-002"])

    def test_outgoing_links_must_not_release_named_tasks_by_accident(self):
        for text in ("T-002, T-003", "T-002 Other T-003", "see T-002 and T-003"):
            with self.subTest(text=text):
                tracker = task(1, depends="- **Blocks**: " + text)+task(2)+task(3)+task(4)
                result = choose(tracker)
                self.assertIn("T-004", result["ready"])
                for key in ("T-002", "T-003"):
                    self.assertIn(key, result["waiting"])
                if text == "T-002, T-003":
                    self.assertIn("T-001", result["ready"])
                else:
                    self.assertIn("T-001", result["waiting"])

    def test_each_field_must_have_its_own_evidence(self):
        for field in ("Blocks", "Blocked by"):
            empty = f"- **{field}**:"
            valid = empty + (" T-002" if field == "Blocks" else " T-001")
            for rows in ([empty, valid], [valid, empty], [empty, valid, valid]):
                with self.subTest(field=field, rows=rows):
                    links = "\n".join(rows)
                    tracker = (task(1, "done", links) + task(2) if field == "Blocks"
                               else task(1, "done") + task(2, depends=links))
                    self.assertEqual(choose(tracker + task(3))["ready"], ["T-003"])
        links = "- **Blocked by**: T-001\n- **Blocked by**: T-002"
        tracker = task(1, "done") + task(2, "done") + task(3, depends=links)
        self.assertEqual(choose(tracker)["ready"], ["T-003"])

    def test_existing_identifiers_in_either_direction(self):
        for key in ("BUG-7", "feature.one", "legacy_task", "42", "old"):
            parent = task(1).replace("T-001", key)
            child = task(2, depends=f"- **Blocked by**: {key} Example")
            outgoing = parent + "- **Blocks**: T-002 Example\n"
            with self.subTest(key=key):
                self.assertEqual(choose(child+parent)["ready"], [key])
                self.assertEqual(choose(child+parent.replace("💡 to-do", "done"))["ready"], ["T-002"])
                self.assertEqual(choose(outgoing+task(2))["ready"], [key])
                cycle = choose(outgoing + task(2, depends=f"- **Blocks**: {key}"))
                for item in (key, "T-002"):
                    self.assertIn("cycle", cycle["waiting"][item]["problems"])
                self.assertEqual(choose(child)["waiting"]["T-002"]["requires"], {key:"missing"})
                table = (f"| id | status | Blocks |\n|--|--|--|\n| {key} | todo | T-002 |\n"
                         "| T-002 | todo | |\n")
                self.assertEqual(choose(table)["ready"], [key])

    def test_incomplete_and_duplicate_records(self):
        dependent = task(2, depends="- **Blocked by**: T-001 Example")
        for prior in ("", task(1, "cancelled"), task(1, "done")*2, task(1, "uncertain")):
            with self.subTest(prior=prior):
                self.assertEqual(choose(prior+dependent+task(3))["ready"], ["T-003"])

    def test_cycle_does_not_stop_other_tasks(self):
        pair = task(1, depends="- **Blocks**: T-002") + task(2, depends="- **Blocks**: T-001")
        result = choose(pair + task(3) + task(4, "in progress"))
        self.assertEqual(result["ready"], ["T-003"])
        self.assertEqual(result["active"], ["T-004"])
        self.assertEqual(set(result["waiting"]), {"T-001", "T-002"})
        self.assertIn("cycle", result["waiting"]["T-001"]["problems"])

    def test_unreadable_input_is_not_an_empty_queue(self):
        for text in ("", "~~~\n"+task(1)):
            with self.assertRaises(ValueError):
                choose(text)

    def test_exact_titles_do_not_create_extra_dependencies(self):
        for title in ("Replace T-003", "or BUG-7", "Compare T-003 and T-004"):
            parent = task(1, depends=f"- **Blocks**:\n    T-002 {title}")
            child = task(2).replace("Example", title)
            for tracker in (parent+child, child+parent):
                result = choose(tracker+task(3)+task(4))
                self.assertEqual(result["ready"], ["T-001", "T-003", "T-004"])
                self.assertEqual(list(result["waiting"]), ["T-002"])

    def test_unresolved_alternatives_do_not_release_work(self):
        for missing in ("BUG-7", "external", "QA_8", "legacy.9"):
            for join in ("or", "and", "/", "Example or", "Parent and", "Parent /", "Parent,"):
                child = task(2, depends=f"- **Blocked by**: T-001 {join} {missing}")
                result = choose(task(1,"done")+child+task(3))
                self.assertEqual(result["ready"], ["T-003"])
                self.assertEqual(result["waiting"]["T-002"]["requires"][missing], "missing")

    def test_punctuation_cannot_disguise_a_second_prerequisite(self):
        for wrapper in ("({})", "`{}`", "[{}]", "**{}**", "«{}»", "{}"):
            for join in ("or", "Start or", "Start /", "Start +", "Start →"):
                text = "T-001 " + join + " " + wrapper.format("BUG-7")
                child = task(2, depends="- **Blocked by**: " + text)
                with self.subTest(text=text):
                    result = choose(task(1,"done")+child+task(3))
                    self.assertEqual(result["ready"], ["T-003"])
                    self.assertIn("BUG-7", result["waiting"]["T-002"]["requires"])

    def test_incomplete_or_punctuated_references(self):
        for suffix in ("or", "and", "OR"):
            child = task(2, depends=f"- **Blocked by**: T-001 {suffix}")
            self.assertEqual(choose(task(1,"done")+child+task(3))["ready"], ["T-003"])
        for suffix in (".", "...", "!", "?"):
            parent = task(1, depends=f"- **Blocks**: T-002 or T-003{suffix}")
            self.assertEqual(choose(parent+task(2)+task(3)+task(4))["ready"], ["T-004"])
        edge = task(1, depends="- **Blocks**: T-003.")
        self.assertEqual(choose(edge+task(3))["ready"], ["T-001"])
        target = task(3).replace("003:", "003.:")
        self.assertEqual(choose(edge+target+task(3))["ready"], ["T-001", "T-003"])

    def test_title_conflicts_with_another_record_even_if_the_id_is_complete(self):
        for label in ("Three", "Third task", "Задача"):
            tracker = task(1, "done").replace("Example", "One")
            tracker += task(2, depends=f"- **Blocked by**: T-001 {label}")
            tracker += task(3).replace("Example", label)
            self.assertEqual(choose(tracker)["ready"], ["T-003"])

    def test_dangling_outgoing_edge_does_not_create_an_incoming_dependency(self):
        for label in ("Missing task", "Export and import", "Ещё не добавлена"):
            result = choose(task(1, depends=f"- **Blocks**: T-099 {label}")+task(3))
            self.assertEqual(result["ready"], ["T-001", "T-003"])
            self.assertIn("T-099", result["unresolved"]["T-001"])

    def test_conflicting_titles_have_no_order_dependent_meaning(self):
        parent = task(1, depends="- **Blocks**: T-002 Replace T-003")
        a, b = task(2), task(2).replace("Example", "Replace T-003")
        for pair in (a+b, b+a):
            result = choose(parent+pair+task(3)+task(4))
            self.assertEqual(result["ready"], ["T-004"])

    def test_unmatched_label_is_not_confirmation_of_a_completed_parent(self):
        for label in ("Gone", "Missing title", "Старое"):
            child = task(2, depends="- **Blocked by**: T-001 " + label)
            self.assertEqual(choose(task(1,"done")+child+task(3))["ready"], ["T-003"])

    def test_markdown_hard_breaks_on_status(self):
        for suffix in ("  ", "\t", " \t "):
            tracker = task(1,"✅ done"+suffix)+task(2,"💡 to-do"+suffix,"- **Blocked by**: T-001")
            self.assertEqual(choose(tracker)["ready"], ["T-002"])

    def test_incomplete_records_cannot_hide_a_duplicate(self):
        for heading in ("### T-001:", "### T-001:  ", "### T-001", "### T-001 Missing colon",
                        "  ###  T-001: Another", "### T-001:Another"):
            duplicate = heading + "\n- **Status**: to-do\n"
            complete = task(1, "done")
            for pair in (complete+duplicate, duplicate+complete):
                child = task(2, depends="- **Blocked by**: T-001")
                with self.subTest(heading=heading):
                    self.assertEqual(choose(pair+child+task(3))["ready"], ["T-003"])

    def test_incomplete_source_retains_outgoing_edges(self):
        for heading in ("### T-001", "### REMOTE", "### key.a without colon"):
            parent = heading+"\n- **Status**: todo\n- **Blocks**: T-002\n"
            for pair in (parent+task(2), task(2)+parent):
                result = choose(pair+"### Plain heading\nSome instructions.\n"+task(3))
                self.assertEqual(result["ready"], ["T-003"])
                self.assertIn("T-002", result["waiting"])
                self.assertNotIn("Plain", result["waiting"])

    def test_reference_lines_are_recognized_by_content(self):
        for indent in ("", " ", "    ", "\t"):
            for prefix in ("", "- ", "* "):
                relation = f"- **Blocks**:\n{indent}{prefix}T-002 Example\n{prefix}T-003 Example"
                tracker = task(1, depends=relation) + "Work to do.\n"+task(2)+task(3)+task(4)
                self.assertEqual(choose(tracker)["ready"], ["T-001", "T-004"])
                child = task(2, depends=f"- **Blocked by**:\n{indent}{prefix}T-001 Example")
                self.assertEqual(choose(child+task(1))["ready"], ["T-001"])
                self.assertEqual(choose(child+task(1, "done"))["ready"], ["T-002"])

    def check_prose(self, tracker, body):
        result = choose(tracker+task(3))
        self.assertEqual(result["ready"], ["T-003"])
        row, = result["inspect"]["T-002"]
        self.assertEqual(row["text"], body)
        decision = {("T-002", "Blocked by", row["line"], body)}
        self.assertEqual(choose(tracker+task(3), prose=decision)["ready"], ["T-002", "T-003"])
        changed = tracker.replace(body, "external Another dependency")
        self.assertNotIn("T-002", choose(changed, prose=decision)["ready"])

    def test_reference_paragraph_ends_at_body(self):
        for body in ("2026 is the first supported year.", "More information follows.", "5 screens"):
            child = task(2, depends="- **Blocked by**:\nT-001 Example\n\n"+body)
            self.check_prose(task(1,"done")+child, body)
        child = task(2, depends="- **Blocked by**:\nT-001 Example\nexternal Missing prerequisite")
        result = choose(task(1,"done")+child)
        self.assertIn("external", result["waiting"]["T-002"]["requires"])

    def test_tracker_metadata_cannot_be_an_edge(self):
        for field in ("Epic", "Owner", "Milestone"):
            body = f"- **Blocked by**: T-001 Example\n- **{field}**: T-003"
            self.assertEqual(choose(task(1,"done")+task(2, depends=body)+task(3))["ready"],
                             ["T-002", "T-003"])
        body = "- **Blocked by**: T-001 Example\n\nT-099 Missing reference"
        result = choose(task(1,"done")+task(2, depends=body))
        self.assertIn("T-099",result["waiting"]["T-002"]["requires"])

    def test_ambiguous_paragraph_must_not_release_a_task_silently(self):
        for text in ("external Missing prerequisite", "legacy Зависимость"):
            child = task(2, depends="- **Blocked by**: T-001 Example\n\n"+text)
            result = choose(task(1,"done")+child)
            self.assertIn("T-002", result["waiting"])
            self.assertEqual(result["inspect"]["T-002"][0]["text"], text)
        for text in ("User-facing changes apply here.", "Сценарий требует сети.", "2026 is the first year."):
            child = task(2, depends="- **Blocked by**: T-001 Example\n\n"+text)
            self.check_prose(task(1,"done")+child, text)

    def test_sections_and_unknown_ids_after_paragraph_break(self):
        for text in ("42", "external Missing prerequisite.", "external Missing prerequisite"):
            child = task(2, depends="- **Blocked by**: T-001 Example\n\n"+text)
            self.assertIn("T-002", choose(task(1,"done")+child)["waiting"])
        for gap in ("\n", "\n\n"):
            body = "- **Blocked by**: T-001 Example"+gap+"Measurable exit criteria:\n- ✅ Opens example"
            self.assertEqual(choose(task(1,"done")+task(2, depends=body))["ready"], ["T-002"])

    def test_cli_prose_decision_applies_only_to_the_observed_text(self):
        import json
        import subprocess
        import sys
        import tempfile
        command = [sys.executable, "-B", ROOT / "templates/review/lib/ready_tasks.py"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "TASK_TRACKER.md")
            text = task(1, "done")+task(2, depends="- **Blocked by**: T-001\n\nSome paragraph")
            path.write_text(text)
            def run(args):
                return json.loads(subprocess.check_output(command+args, cwd=tmp, timeout=5))
            row, = run([])["inspect"]["T-002"]
            args = ["--prose", "T-002", row["field"], str(row["line"]), row["text"]]
            self.assertEqual(run(args)["ready"], ["T-002"])
            self.assertEqual(run([])["ready"], [])
            self.assertEqual(path.read_text(), text)
            path.write_text(text.replace("Some paragraph", "Other title"))
            self.assertEqual(run(args)["ready"], [])

    def test_detached_prose_can_mention_an_existing_task(self):
        text = "T-003 is unrelated to this work."
        child = task(2, depends="- **Blocked by**: T-001 Example\n\n"+text)
        self.check_prose(task(1,"done")+child, text)

    def test_colon_in_a_reference_does_not_close_the_field(self):
        for gap in ("\n", "\n\n"):
            child = task(2, depends="- **Blocked by**: T-001 Example"+gap+"T-099 Missing:")
            self.assertIn("T-002", choose(task(1,"done")+child)["waiting"])

    def test_detached_word_can_be_prose(self):
        for text in ("Retry.", "Repeat", "Повторить."):
            child = task(2, depends="- **Blocked by**: T-001 Example\n\n"+text)
            self.check_prose(task(1,"done")+child, text)

    def test_outgoing_ambiguity_preserves_all_endpoints(self):
        line = "T-003 Previous title"
        body = "- **Blocks**: T-002 Example\n\n"+line+"\nT-004 Example"
        tracker = task(1, depends=body)+task(2)+task(3)+task(4)
        result = choose(tracker)
        self.assertEqual(result["ready"], ["T-001"])
        row, = result["inspect"]["T-001"]
        decision = {("T-001", "Blocks", row["line"], line)}
        self.assertEqual(choose(tracker, prose=decision)["ready"], ["T-001","T-003"])

    def test_detached_lines_can_be_reviewed_independently(self):
        description = "Two lines.\nMore detail."
        child = task(2, depends="- **Blocked by**: T-001 Example\n\n"+description)
        tracker = task(1, "done")+child
        rows = choose(tracker)["inspect"]["T-002"]
        self.assertEqual([r["text"] for r in rows], description.splitlines())
        decisions = {("T-002", r["field"], r["line"], r["text"]) for r in rows}
        self.assertEqual(choose(tracker, prose=decisions)["ready"], ["T-002"])
        self.assertEqual(choose(tracker.replace("More detail.", "T-003 Example")+task(3),
                                prose=decisions)["ready"], ["T-003"])

    def test_detached_conflicting_title_holds_both_possible_targets(self):
        parent = task(1, depends="- **Blocks**: T-004 Example\n\nT-002 Another")
        for rest in (task(2)+task(3).replace("Example","Another"),
                     task(3).replace("Example","Another")+task(2)):
            result = choose(parent+rest+task(4))
            self.assertEqual(result["ready"], ["T-001"])
            self.assertEqual(result["inspect"]["T-001"][0]["targets"], ["T-002","T-003"])

    def test_incomplete_duplicate_without_fields_cannot_release_children(self):
        for key in ("T-001", "BUG-7", "external"):
            complete = task(1, "done").replace("T-001", key)
            duplicate = f"### {key} Missing colon\n"
            child = task(2, depends="- **Blocked by**: "+key)
            for tracker in (complete+duplicate+child, duplicate+complete+child, child+complete+duplicate):
                self.assertEqual(choose(tracker+task(3))["ready"], ["T-003"])

    def test_detached_formatting_does_not_decide_meaning(self):
        for prefix in ("", "    ", "- ", "  + ", "* ", "1. "):
            with self.subTest(prefix=prefix):
                text = prefix+"Compare with T-003 for context."
                for field in ("Blocks", "Blocked by"):
                    record = task(1, depends=f"- **{field}**: T-002 Example\n\n"+text)
                    tracker = record+task(2, "done")+task(3)
                    result = choose(tracker)
                    row, = result["inspect"]["T-001"]
                    self.assertEqual(row["text"], text)
                    decisions = {("T-001", field, row["line"], text)}
                    self.assertEqual(choose(tracker, prose=decisions)["ready"], ["T-001", "T-003"])
                    changed = tracker.replace(text, prefix+"T-003 Example")
                    target = "T-003" if field == "Blocks" else "T-001"
                    self.assertNotIn(target, choose(changed, prose=decisions)["ready"])

    def test_table_titles_and_heading_titles_identify_the_same_edges(self):
        for label in ("Title", "Task"):
            for name in ("Parent", "task"):
                table = (f"| id | {label} | status | Blocked by |\n|--|--|--|--|\n"
                         f"| A | Parent | done | |\n| B | Child | todo | A {name} |\n"
                         "| C | task | todo | |\n")
                result = choose(table)
                self.assertEqual(result["ready"], ["B","C"] if name=="Parent" else ["C"])

    def test_absent_title_column_does_not_invent_a_matching_title(self):
        table = ("| id | status | Blocked by |\n|--|--|--|\n| A | done | |\n"
                 "| B | todo | A task |\n| C | todo | A |\n")
        self.assertEqual(choose(table)["ready"], ["C"])

    def test_table_does_not_split_punctuation_before_resolving_titles(self):
        def tracker(title, reference, field="Blocked by", state="done"):
            return (f"| id | Title | Status | {field} |\n|--|--|--|--|\n"
                    f"| A | {title} | {state} | |\n| B | Child | todo | {reference} |\n"
                    f"| C | Third | {state} | |\n| D | Parent, C | todo | |\n")
        for mark in (",", ";"):
            title = "Parent"+mark+" revised"
            self.assertIn("B", choose(tracker(title, "A "+title))["ready"])
            self.assertIn("B", choose(tracker(title, "A "+title+mark+" C Third"))["ready"])
            self.assertIn("C", choose(tracker("Export"+mark+" C", "A Export"+mark+" C",
                                              "Blocks", "todo"))["ready"])
        for bad in ("A,,C", "A;;C", "A<br><br>C", "A Parent, C", ",A", "A,"):
            with self.subTest(bad=bad):
                self.assertNotIn("B", choose(tracker("Parent", bad))["ready"])

    def test_conflicting_title_at_either_end_of_a_reference_list(self):
        for refs in ("B Second, D Third", "D Third, B Second"):
            tracker = (f"| id | Title | Status | Blocks |\n|--|--|--|--|\n"
                       f"| A | First | todo | {refs} |\n| B | Second | todo | |\n"
                       "| C | Third | todo | |\n| D | Fourth | todo | |\n| E | Fifth | todo | |\n")
            self.assertEqual(choose(tracker)["ready"], ["E"])

    def test_conflicting_title_spanning_a_sublist_is_order_independent(self):
        for sequence in ("B Second, C Third", "B Second, C Third, E Fifth",
                         "E Fifth, B Second, C Third", "E Fifth, B Second, C Third, F Sixth"):
            for field in ("Blocks", "Blocked by"):
                tracker = (f"| id | Title | Status | {field} |\n|--|--|--|--|\n"
                           f"| A | First | todo | {sequence} |\n| B | Second | done | |\n"
                           "| C | Third | done | |\n| D | Second, C Third | todo | |\n"
                           "| E | Fifth | done | |\n| F | Sixth | done | |\n")
                with self.subTest(sequence=sequence, field=field):
                    result = choose(tracker)
                    self.assertIn("A", result["waiting"])
                    if field == "Blocks":
                        self.assertIn("D", result["waiting"])

    def test_exact_titles_survive_punctuation_in_both_formats(self):
        for punctuation in ",;:.!?/()[]+*-#":
            for title in (punctuation+" first", "in"+punctuation+"side", "last"+punctuation):
                for field in ("Blocks", "Blocked by"):
                    source, target = ("A", "B") if field == "Blocks" else ("B", "A")
                    table = (f"| id | Title | Status | {field} |\n|--|--|--|--|\n"
                             f"| {source} | Source | todo | {target} {title} |\n"
                             f"| {target} | {title} | done | |\n")
                    headings = (f"### {source}: Source\n- **Status**: todo\n- **{field}**: {target} {title}\n"
                                f"### {target}: {title}\n- **Status**: done\n")
                    for text in (table, headings):
                        with self.subTest(title=title, field=field, tracker=text):
                            result = choose(text)
                            self.assertEqual(result["ready"], [source])
                            self.assertFalse(result["unresolved"])

    def test_completed_tasks_do_not_hide_missing_ancestors(self):
        for state in ("done", "✅"):
            root = task(1, state, "- **Blocked by**: T-099")
            middle = task(2, state, "- **Blocked by**: T-001")
            child = task(3, depends="- **Blocked by**: T-002")
            for order in (root+middle+child, child+middle+root):
                result = choose(order+task(4))
                self.assertEqual(result["ready"], ["T-004"])
                self.assertEqual(result["waiting"]["T-001"]["requires"], {"T-099":"missing"})
                self.assertEqual(choose(order+task(99,"done"))["ready"], ["T-003"])

    def test_partial_table_record_is_local(self):
        for row in ("| C | done |", "| C |", "| C | done | | extra |"):
            text = "| id | status | Blocked by |\n|--|--|--|\n| A | todo | |\n| B | todo | C |\n"+row
            result = choose(text)
            self.assertEqual(result["ready"], ["A"])
            self.assertIn("C", result["waiting"])
            self.assertIn("C", result["waiting"]["B"]["requires"])

    def test_title_prefix_and_dotted_id_are_not_equivalent(self):
        for ref, ready in (("A Export, import", True), ("A. Export, import", False), ("A.", False)):
            table = ("| id | Title | Status | Blocked by |\n|--|--|--|--|\n"
                     f"| A | Export, import | done | |\n| B | Child | todo | {ref} |\n"
                     "| D | Export | todo | |\n")
            self.assertEqual("B" in choose(table)["ready"], ready)

    def test_unnamed_table_source_holds_its_target_only(self):
        table = ("| id | Title | Status | Blocks |\n|--|--|--|--|\n"
                 "| A | First | todo | |\n| | Unknown | todo | B |\n| B | Second | todo | |\n")
        result = choose(table)
        self.assertEqual(result["ready"], ["A"])
        self.assertIn("B", result["waiting"])

    def test_bad_heading_preserves_outgoing_edges(self):
        for heading in ("### : Unknown", "###    : Unknown", "### 🐛: Unknown", "###"):
            with self.subTest(heading=heading):
                source = heading + "\n- **Status**: todo\n- **Blocks**: T-002\n"
                result = choose(source + task(2) + task(3))
                self.assertEqual(result["ready"], ["T-003"])
                self.assertIn("T-002", result["waiting"])

    def test_duplicate_columns_hold_affected_rows_and_all_outgoing_targets(self):
        for columns, row in (("id|status|Blocks|Blocks", "A|done|T-002|T-003"),
                             ("id|id|status|Blocks", "A|B|done|T-002, T-003"),
                             ("id|status|status|Blocks", "A|done|todo|T-002, T-003")):
            table = f"|{columns}|\n|--|--|--|--|\n|{row}|\n"
            tracker = table + task(2) + task(3) + task(4)
            self.assertEqual(choose(tracker)["ready"], ["T-004"])
