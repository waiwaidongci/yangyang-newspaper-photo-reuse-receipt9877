"""Follow saved inquiries with current permissions and revocable evidence copies."""
from service.domain import desk
from tests.test_cycle import EvidenceCase


class DeskTests(EvidenceCase):
    def test_only_actor_can_open_existing_file(self):
        self.seed()
        self.open_file()
        data = self.sample["file"] | {"actor": "unknown-actor", "turn": 1}
        self.expect_error("read-current-evidence", data, 404, "question_file_unknown")
        with self.app.storage.connection() as conn:
            own = desk.own_file(conn, self.sample["file"]["file"], self.sample["file"]["actor"])
        self.assertEqual(own["last_turn"], 1)

    def test_follow_up_advances_with_expected_turn(self):
        self.seed()
        self.open_file()
        turn = self.sample["file"] | {"expected_turn": 1, "change": self.sample["changes"]}
        self.assertEqual(self.call("refine-evidence-question", turn)["turn"], 2)
        self.expect_error("refine-evidence-question", turn, 409, "question_moved")

    def test_query_context_cannot_inject_reader(self):
        self.seed()
        self.open_file()
        turn = self.sample["file"] | {"expected_turn": 1, "change": {"actor": "other-actor"}}
        self.expect_error("refine-evidence-question", turn, 422, "invalid_action_input")

    def test_withdraw_after_issue_blocks_further_access(self):
        self.seed()
        self.open_file()
        copy = self.sample["handoff"]
        self.assertEqual(self.call("prepare-evidence-copy", copy | {"turn": 1})["status"], "pending")
        first = self.call("issue-evidence-copy", copy)
        self.assertEqual(first["status"], "issued")
        self.assertEqual(first["receipt"], self.call("issue-evidence-copy", copy)["receipt"])
        self.assertTrue(self.call("withdraw-evidence-copy", copy)["changed"])
        self.expect_error("issue-evidence-copy", copy, 410, "copy_withdrawn")

    def test_draft_intake_does_not_change_copy_until_publish(self):
        self.seed()
        self.open_file()
        copy = self.sample["handoff"]
        self.call("prepare-evidence-copy", copy | {"turn": 1})
        self.action("stage", self.sample["revised"])
        self.assertEqual(self.call("issue-evidence-copy", copy)["status"], "issued")
        self.publish(self.sample["revised"])
        self.expect_error("issue-evidence-copy", copy, 410, "copy_stale")

    def test_turn_listing_stores_only_version_metadata(self):
        self.seed()
        self.open_file()
        digest = self.call("list-evidence-turns", self.sample["file"])
        self.assertEqual(digest["turns"], [{"turn": 1, "edition": "morning-edition", "epoch": 1}])
        self.assertNotIn("quotation", digest)

    def test_reread_keeps_original_quotations_after_edition_change(self):
        self.seed()
        opened = self.open_file()
        self.action("stage", self.sample["revised"])
        self.publish(self.sample["revised"])
        result = self.call("read-current-evidence", self.sample["file"] | {"turn": 1})
        self.assertTrue(result["changed"])
        self.assertEqual(result["decision"]["state"], "placement_withdrawn")
        self.assertEqual(result["original_edition"], "morning-edition")
        self.assertEqual(result["original_citations"], opened["citations"])
        quotes = {item["document"]: item["quotation"] for item in result["original_citations"]}
        self.assertEqual(quotes["bulletin-1"], "周年特刊第 4 至 7 版可再刊旧码头底片，署名为《河埠报》旧照库 / 郑禾。")
        self.assertEqual(quotes["bulletin-2"], "N48-12 的印刷署名保留旧照库和摄影人姓名。")
        self.expect_error("prepare-evidence-copy", self.sample["handoff"] | {"turn": 1}, 409, "review_required")

    def test_each_follow_up_turn_keeps_its_own_quotations(self):
        self.seed()
        self.open_file()
        self.action("stage", self.sample["revised"])
        self.publish(self.sample["revised"])
        turn = self.sample["file"] | {"expected_turn": 1, "change": {"page": 7}}
        self.assertEqual(self.call("refine-evidence-question", turn)["turn"], 2)
        first = self.call("read-current-evidence", self.sample["file"] | {"turn": 1})
        second = self.call("read-current-evidence", self.sample["file"] | {"turn": 2})
        self.assertEqual(first["original_edition"], "morning-edition")
        self.assertEqual(second["original_edition"], "afternoon-edition")
        self.assertIn("可再刊旧码头底片", first["original_citations"][0]["quotation"])
        self.assertIn("撤下", second["original_citations"][0]["quotation"])

    def test_shifted_print_day_recovers_original_source_only_by_date_change(self):
        self.seed()
        self.open_file()
        self.amend("bulletin-1", {"print_days": [31, 41]})
        kept = self.call("read-current-evidence", self.sample["file"] | {"turn": 1})
        self.assertTrue(kept["changed"])
        self.assertEqual(kept["decision"]["state"], "requested_layout_uncovered")
        self.assertEqual([item["document"] for item in kept["original_citations"]],
                         ["bulletin-1", "bulletin-2"])
        follow = self.sample["file"] | {"expected_turn": 1, "change": {"print_day": 31}}
        moved = self.call("refine-evidence-question", follow)
        self.assertEqual(moved["decision"]["state"], "placement_reusable")
        self.assertEqual(moved["decision"]["print_day"], 31)
        self.assertEqual([item["document"] for item in moved["citations"]], ["bulletin-1", "bulletin-2"])

    def test_original_citations_never_exceed_current_permissions(self):
        self.seed()
        self.open_file()
        grant = self.sample["grant"]
        self.call("register-audience", grant | {"expected_epoch": 1, "scopes": ["closed"]})
        result = self.call("read-current-evidence", self.sample["file"] | {"turn": 1})
        self.assertEqual((result["original_epoch"], result["profile_epoch"]), (1, 2))
        self.assertEqual(result["original_citations"], [])
        self.assertEqual(result["citations"], [])
        self.assertEqual(result["decision"]["state"], "evidence_unavailable")
        self.expect_error("prepare-evidence-copy", self.sample["handoff"] | {"turn": 1}, 409, "review_required")
