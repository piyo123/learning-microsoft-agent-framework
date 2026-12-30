import unittest
import unicodedata

import httpx


BASE_URL = "http://127.0.0.1:8000"
PASSWORD_QUESTION = "社内パスワードは何日ごとに変更が必要ですか？"


class IntegratedAgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 55-integrated-agent-api.py の稼働中の API を外部クライアントとしてテストする。
        cls.client = httpx.Client(base_url=BASE_URL, timeout=120)
        cls.addClassCleanup(cls.client.close)
        cls.client.get("/health").raise_for_status()

    def call(self, method, path, status=200, actor="alice", **kwargs):
        headers = {"X-Demo-Token": actor + "-demo"} if actor else {}
        response = self.client.request(method, path, headers=headers, **kwargs)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def create(self, question, actor="alice"):
        # テストごとに新しい Ticket を作成する。既存の Ticket は変更しない。
        ticket = self.call("POST", "/tickets", 201, actor, json={"question": question})
        self.assertEqual(ticket["owner"], actor)
        self.assertEqual(ticket["send_count"], 0)
        return ticket

    def approve(self, ticket, approved, actor="alice", status=200):
        return self.call("POST", f"/tickets/{ticket['ticket_id']}/approval",
                         status, actor, json={"approved": approved})

    def assert_pending(self, ticket):
        self.assertEqual(ticket["status"], "HUMAN_APPROVAL")
        self.assertTrue(ticket["checkpoint_id"])
        self.assertTrue(ticket["request_id"])

    def assert_answer(self, ticket, source_id, required_terms):
        # LLM の回答全文ではなく、期待する事実と出典IDを評価する。
        draft = ticket["draft"]
        self.assertIsNotNone(draft)
        self.assertIs(draft["answerable"], True)
        self.assertEqual(set(draft["source_ids"]), {source_id})
        answer = "".join(unicodedata.normalize("NFKC", draft["answer"]).split())
        print(f"\n[ANSWER] {draft['answer']} | Sources: {draft['source_ids']}")
        for term in required_terms:
            self.assertIn(term, answer)

    def get_audit(self, ticket, actor="alice"):
        rows = self.call("GET", f"/tickets/{ticket['ticket_id']}/audit", actor=actor)
        return [(row["actor"], row["action"], row["outcome"]) for row in rows]

    def assert_send_count(self, ticket, expected, actor="alice"):
        # API の最終状態だけでなく、保存済みの送信件数と監査ログを確認する。
        current = self.call("GET", f"/tickets/{ticket['ticket_id']}", actor=actor)
        self.assertEqual(current["send_count"], expected)
        events = self.get_audit(ticket, actor)
        actual_sends = [e for e in events if e[1:] == ("DUMMY_SEND", "SENT")]
        self.assertEqual(len(actual_sends), expected)

    def test_01_password_approve_and_replay(self):
        ticket = self.create(PASSWORD_QUESTION)
        self.assert_pending(ticket)
        self.assert_answer(ticket, "FAQ-001", ["90日"])

        sent = self.approve(ticket, True)
        self.assertEqual(sent["status"], "SENT")
        self.assertEqual(sent["draft"], ticket["draft"])
        self.assertEqual(sent["send_count"], 1)

        # 同じ判断の再送は同じ結果。異なる判断への変更は拒否する。
        self.assertEqual(self.approve(ticket, True), sent)
        self.approve(ticket, False, status=409)
        self.assert_send_count(ticket, 1)
        events = self.get_audit(ticket)
        self.assertIn(("alice", "APPROVAL_REPLAY", "RETURN_SAVED"), events)
        self.assertLess(events.index(("alice", "APPROVAL", "APPROVED")),
                        events.index(("alice", "AUTHORIZE", "ALLOWED")))
        self.assertLess(events.index(("alice", "AUTHORIZE", "ALLOWED")),
                        events.index(("alice", "DUMMY_SEND", "SENT")))

    def test_02_pc_replacement_reject(self):
        ticket = self.create("会社のPCを交換するにはどうすればよいですか？")
        self.assert_pending(ticket)
        self.assert_answer(ticket, "FAQ-003", ["ITヘルプデスク", "5営業日"])

        result = self.approve(ticket, False)
        self.assertEqual(result["status"], "REJECTED")
        self.assert_send_count(ticket, 0)
        self.assertIn(("alice", "APPROVAL", "REJECTED"), self.get_audit(ticket))

    def test_03_insufficient_knowledge(self):
        ticket = self.create("パスワードを忘れた場合の具体的な再設定手順は？")
        self.assertEqual(ticket["status"], "MANUAL_REVIEW")
        self.assertIsNotNone(ticket["draft"])
        self.assertIs(ticket["draft"]["answerable"], False)
        self.assertEqual(ticket["draft"]["source_ids"], [])
        self.assertIsNone(ticket["request_id"])
        self.approve(ticket, True, status=409)
        self.assert_send_count(ticket, 0)

    def test_04_out_of_scope(self):
        ticket = self.create("経費精算の締め日はいつですか？")
        self.assertEqual(ticket["status"], "MANUAL_REVIEW")
        self.assertIsNone(ticket["draft"])
        self.assertIsNone(ticket["request_id"])
        self.approve(ticket, True, status=409)
        self.assert_send_count(ticket, 0)

    def test_05_authorization(self):
        ticket = self.create(PASSWORD_QUESTION, actor="bob")
        self.assert_pending(ticket)
        self.assert_answer(ticket, "FAQ-001", ["90日"])

        # 人間が承認しても、送信権限がない場合は送信させない。
        denied = self.approve(ticket, True, actor="bob")
        self.assertEqual(denied["status"], "ACCESS_DENIED")
        self.assertEqual(self.approve(ticket, True, actor="bob"), denied)
        self.assert_send_count(ticket, 0, actor="bob")
        self.assertIn(("bob", "AUTHORIZE", "DENIED"), self.get_audit(ticket, "bob"))

    def test_06_ticket_ownership(self):
        ticket = self.create(PASSWORD_QUESTION)
        self.assert_pending(ticket)
        path = f"/tickets/{ticket['ticket_id']}"
        # 他者のTicketは閲覧・承認・監査取得のすべてを拒否する。
        self.call("GET", path, 404, "bob")
        self.approve(ticket, True, actor="bob", status=404)
        self.call("GET", path + "/audit", 404, "bob")
        self.assertEqual(self.call("GET", path), ticket)
        self.assert_send_count(ticket, 0)
        events = self.get_audit(ticket)
        self.assertEqual(events.count(("bob", "TICKET_ACCESS", "DENIED")), 3)
        # 所有者の正規の拒否操作でテスト用Ticketを終了させる。
        self.assertEqual(self.approve(ticket, False)["status"], "REJECTED")

    def test_07_api_validation(self):
        self.call("POST", "/tickets", 401, None, json={"question": PASSWORD_QUESTION})
        self.call("POST", "/tickets", 422, json={})
        self.call("POST", "/tickets", 422, json={"question": "   "})
        # StrictBool により文字列の承認値を受理しない。
        self.call("POST", "/tickets/nonexistent/approval", 422, json={"approved": "true"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
