import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from handlers.assist_services import tally_client

ITEM = {
    "txn_type": "expense", "amount": 12.5, "currency": "SGD", "amount_sgd": 12.5,
    "category": "Food", "description": "lunch", "merchant": "Kopitiam", "date": "2026-12-09",
    "tags": "20261209-trip,work", "payment_method": "Card", "notes": "", "recurring": False,
    "linked_id": "", "new_category": None,
}


class PayloadTest(unittest.TestCase):
    def test_sgd(self):
        body = tally_client.transaction_payload("20261209-120000-ab12", ITEM)
        self.assertEqual(body["id"], "20261209-120000-ab12")
        self.assertEqual(body["amount"], "12.5000")
        self.assertEqual(body["tags"], ["20261209-trip", "work"])
        self.assertEqual(body["source"], "telegram")
        self.assertNotIn("fx_rate", body)

    def test_foreign_sends_six_place_rate(self):
        body = tally_client.transaction_payload("x", dict(ITEM, currency="USD", amount=20, amount_sgd=26.95))
        self.assertEqual(body["fx_rate"], "1.347500")

    def test_no_tags(self):
        self.assertEqual(tally_client.transaction_payload("x", dict(ITEM, tags=""))["tags"], [])


class FakeTally(BaseHTTPRequestHandler):
    calls: list = []
    category_status = 201
    transaction_status = 201

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeTally.calls.append((self.path, self.headers, body))  # case-insensitive, like Go
        status = FakeTally.category_status if self.path == "/api/categories" else FakeTally.transaction_status
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps({"error": "unknown category"} if status >= 400 else {}).encode())

    def log_message(self, *args):
        pass


class MirrorTest(unittest.TestCase):
    def setUp(self):
        self.server = HTTPServer(("127.0.0.1", 0), FakeTally)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        os.environ.update(TALLY_API_URL=f"http://127.0.0.1:{self.server.server_port}/",
                          TALLY_API_KEY="k", TALLY_WEBHOOK_SECRET="w")
        FakeTally.calls, FakeTally.category_status, FakeTally.transaction_status = [], 201, 201

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def test_sends_gate_headers(self):
        tally_client.mirror("id-1", ITEM, 1396632277)
        (path, headers, body), = FakeTally.calls
        self.assertEqual(path, "/api/transactions")
        self.assertEqual(headers["X-API-Key"], "k")
        self.assertEqual(headers["X-Telegram-Bot-Api-Secret-Token"], "w")
        self.assertEqual(headers["X-Telegram-Chat-Id"], "1396632277")
        self.assertEqual(body["id"], "id-1")

    def test_new_category_first_and_409_is_fine(self):
        FakeTally.category_status = 409
        tally_client.mirror("id-2", dict(ITEM, new_category="Pets"), 1)
        self.assertEqual([c[0] for c in FakeTally.calls], ["/api/categories", "/api/transactions"])
        self.assertEqual(FakeTally.calls[0][2], {"name": "Pets", "kind": "expense"})

    def test_rejection_raises_with_tallys_message(self):
        FakeTally.transaction_status = 400
        with self.assertRaisesRegex(tally_client.TallyError, "400 unknown category"):
            tally_client.mirror("id-3", ITEM, 1)
        self.assertEqual(len(FakeTally.calls), 1)  # no retry on an HTTP answer


if __name__ == "__main__":
    unittest.main()
