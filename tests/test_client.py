from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from unittest import TestCase
from unittest.mock import Mock, call

from kachex_chat_sdk import (
    DirectIdentifierError,
    KachexAuthenticationError,
    KachexChat,
    KachexChatClient,
    KachexSDKError,
    KachexWorkspace,
)
from kachex_chat_sdk.direct_identifiers import find_direct_identifier


WORKSPACE_ID = "00000000-0000-4000-8000-000000000007"
CHAT_ID = "00000000-0000-4000-8000-000000000009"
SNIPPET_ID = "00000000-0000-4000-8000-000000000012"


class KachexChatClientTests(TestCase):
    def test_direct_identifier_regexes_require_context_for_german_ids_and_diagnoses(self) -> None:
        cases = {
            "KVNR: A123456789": "health_insurance_id",
            "Krankenversichertennummer ist A123456789": "health_insurance_id",
            "Steuer-ID: 12 345 678 901": "tax_id_number",
            "Steueridentifikationsnummer 12345678901": "tax_id_number",
            "My diagnosis is F32.1.": "health_data",
            "I was diagnosed with F32.1.": "health_data",
            "Ich wurde mit M54.5 diagnostiziert.": "health_data",
            "Patient: Anna Müller\nICD-10 code: M54.5": "health_data",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(find_direct_identifier(text), expected)

        benign_examples = (
            "Build reference A123456789",
            "KVNR: A12345678",
            "Order number 12 345 678 901",
            "Steuer-ID: 12 345 678 90",
            "ICD-10 code F32.1 is used in a textbook example.",
            "Patient education discusses ICD-10 code F32.1.",
            "My order number is F32.1",
            "My article discusses ICD-10 code F32.1.",
            "My diagnosis is U12.3",
            "87bf26c1-cd03-4a84-b68e-40657400f633",
            "Snippet ID: 87bf26c1-cd03-4a84-b68e-40657400f633",
        )
        for text in benign_examples:
            with self.subTest(text=text):
                self.assertIsNone(find_direct_identifier(text))

    def test_chat_blocks_identifier_before_http_without_echoing_value(self) -> None:
        client = KachexChatClient(
            "https://kachex.example", email="user@example.com", api_key="secret"
        )
        client._request = Mock()
        chat = client.create_chat(KachexWorkspace(WORKSPACE_ID, "product"))

        with self.assertRaises(DirectIdentifierError) as raised:
            chat.message("KVNR: A123456789")

        self.assertEqual(raised.exception.category, "health_insurance_id")
        self.assertNotIn("A123456789", str(raised.exception))
        client._request.assert_not_called()

    def test_base_url_defaults_to_kachex(self) -> None:
        client = KachexChatClient(email="user@example.com", api_key="secret")

        self.assertEqual(client.base_url, "https://kachex.com")

    def test_chat_session_uses_website_rest_routes(self) -> None:
        client = KachexChatClient(
            "https://kachex.example", email="user@example.com", api_key="secret"
        )
        workspace = KachexWorkspace(WORKSPACE_ID, "product")
        snippets = [{"id": SNIPPET_ID, "name": "Product notes", "workspaceId": WORKSPACE_ID}]
        created = {
            "id": CHAT_ID,
            "workspaceId": WORKSPACE_ID,
            "messages": [{"role": "assistant", "content": "First answer", "snippets": snippets}],
        }
        continued = {
            "id": CHAT_ID,
            "workspaceId": WORKSPACE_ID,
            "messages": [{"role": "assistant", "content": "Answer", "snippets": snippets}],
        }
        client._request = Mock(side_effect=[created, continued, {"content": "# Summary"}, None])
        chat_client = client.create_chat(workspace)

        self.assertIsInstance(chat_client, KachexChat)
        self.assertEqual(chat_client.message("Question"), ("First answer", snippets))
        self.assertEqual(chat_client.message("Follow-up"), ("Answer", snippets))
        self.assertEqual(chat_client.summarize(), "# Summary")
        chat_client.delete()
        client._request.assert_has_calls([
            call("POST", "/api/v1/chat", {"workspaceId": WORKSPACE_ID, "message": "Question"}),
            call("POST", f"/api/v1/chat/{CHAT_ID}/messages", {"message": "Follow-up"}),
            call("POST", f"/api/v1/chat/{CHAT_ID}/summary", {}),
            call("DELETE", f"/api/v1/chat/{CHAT_ID}"),
        ])

    def test_list_methods_validate_rest_response_shapes(self) -> None:
        client = KachexChatClient(
            "https://kachex.example", email="user@example.com", api_key="secret"
        )
        client._request = Mock(
            side_effect=[
                [{"id": CHAT_ID, "name": "product"}],
                [{"id": WORKSPACE_ID, "name": "team"}],
                [{"id": 9}],
            ]
        )

        self.assertEqual(client.list_chats(), [{"id": CHAT_ID, "name": "product"}])
        self.assertEqual(client.available_workspaces(), [KachexWorkspace(WORKSPACE_ID, "team")])
        with self.assertRaisesRegex(KachexSDKError, "invalid workspace"):
            client.available_workspaces()

    def test_workspace_lookup_resolves_names_and_aggregate_selections(self) -> None:
        client = KachexChatClient(
            "https://kachex.example", email="user@example.com", api_key="secret"
        )
        client._request = Mock(return_value=[{"id": WORKSPACE_ID, "name": "product"}])

        self.assertEqual(client.available_workspaces(), [KachexWorkspace(WORKSPACE_ID, "product")])
        self.assertEqual(client.get_workspace("product"), KachexWorkspace(WORKSPACE_ID, "product"))
        self.assertEqual(client.get_workspace("ALL"), KachexWorkspace("ALL", "ALL"))
        self.assertEqual(client.get_workspace("all_shared"), KachexWorkspace("ALL_SHARED", "ALL_SHARED"))
        self.assertEqual(client._request.call_count, 2)

    def test_create_chat_requires_workspace_object(self) -> None:
        client = KachexChatClient(
            "https://kachex.example", email="user@example.com", api_key="secret"
        )
        client._request = Mock()

        with self.assertRaisesRegex(KachexSDKError, "KachexWorkspace"):
            client.create_chat({"id": WORKSPACE_ID, "name": "product"})
        with self.assertRaisesRegex(KachexSDKError, "UUID"):
            client.get_chat("0")
        client._request.assert_not_called()

    def test_resume_chat_returns_session_with_history_and_private_id(self) -> None:
        client = KachexChatClient(
            "https://kachex.example", email="user@example.com", api_key="secret"
        )
        history = [{"id": SNIPPET_ID, "role": "assistant", "content": "Saved answer", "snippets": []}]
        continuation = {
            "id": CHAT_ID,
            "messages": [{"role": "assistant", "content": "Follow-up answer", "snippets": []}],
        }
        client._request = Mock(side_effect=[{"id": CHAT_ID, "messages": history}, continuation])

        chat_client = client.resume_chat(CHAT_ID)
        self.assertEqual(chat_client.history, history)
        self.assertFalse(hasattr(chat_client, "id"))
        self.assertEqual(chat_client.message("Follow up"), ("Follow-up answer", []))
        client._request.assert_has_calls([
            call("GET", f"/api/v1/chat/{CHAT_ID}"),
            call("POST", f"/api/v1/chat/{CHAT_ID}/messages", {"message": "Follow up"}),
        ])

    def test_api_key_headers_are_sent_and_redirects_are_rejected(self) -> None:
        received: list[dict[str, str]] = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                received.append(dict(self.headers))
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "/forwarded")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b"[]")

            def log_message(self, *_args) -> None:
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = KachexChatClient(
                f"http://127.0.0.1:{server.server_port}",
                email="user@example.com",
                api_key="secret",
            )
            self.assertEqual(client.list_chats(), [])
            self.assertEqual(received[0]["X-Api-Email"], "user@example.com")
            self.assertEqual(received[0]["X-Api-Key"], "secret")
            with self.assertRaisesRegex(KachexSDKError, "do not follow redirects"):
                client._request("GET", "/redirect")
            self.assertEqual(len(received), 2)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_api_permission_failures_have_authentication_error_type(self) -> None:
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(403)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"error":"Chat permission required"}')

            def log_message(self, *_args) -> None:
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = KachexChatClient(
                f"http://127.0.0.1:{server.server_port}",
                email="user@example.com",
                api_key="secret",
            )
            with self.assertRaisesRegex(KachexAuthenticationError, "Chat permission required"):
                client.list_chats()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    import unittest

    unittest.main()
