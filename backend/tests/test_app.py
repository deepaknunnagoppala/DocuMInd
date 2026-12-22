import unittest
from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient

from app.auth import AuthenticatedUser, get_current_user
from app.main import app
from app.services.pdf_processor import _split_text, extract_pdf_chunks


class TestPdfProcessor(unittest.TestCase):
    def test_split_text_empty_and_short(self):
        self.assertEqual(_split_text("   \n\t "), [])
        self.assertEqual(_split_text("Hello world."), ["Hello world."])

    def test_split_text_long_with_overlap(self):
        text = " ".join([f"Sentence {i} has some words." for i in range(80)])
        chunks = _split_text(text, chunk_size=300, overlap=50)
        self.assertGreater(len(chunks), 3)
        for chunk in chunks:
            self.assertLessEqual(len(chunk), 300)

    @patch("app.services.pdf_processor.PdfReader")
    def test_extract_pdf_chunks_preserves_page_numbers(self, mock_reader_cls):
        page1 = MagicMock()
        page1.extract_text.return_value = "First page content."
        page2 = MagicMock()
        page2.extract_text.return_value = ""
        page3 = MagicMock()
        page3.extract_text.return_value = "Third page content."

        mock_reader = MagicMock()
        mock_reader.pages = [page1, page2, page3]
        mock_reader_cls.return_value = mock_reader

        page_count, chunks = extract_pdf_chunks(b"%PDF-1.4 fake")
        self.assertEqual(page_count, 3)
        self.assertEqual(len(chunks), 2)
        self.assertEqual(chunks[0].page_number, 1)
        self.assertEqual(chunks[0].chunk_index, 0)
        self.assertEqual(chunks[1].page_number, 3)
        self.assertEqual(chunks[1].chunk_index, 1)


class TestApiEndpoints(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        app.dependency_overrides.clear()

    def tearDown(self):
        app.dependency_overrides.clear()

    def _override_auth(self):
        app.dependency_overrides[get_current_user] = lambda: AuthenticatedUser(
            id="user-123",
            email="user@example.com",
            access_token="fake-jwt-token",
        )

    def test_root_endpoint_is_public(self):
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["status"], "running")

    def test_health_endpoint_is_public(self):
        res = self.client.get("/api/health")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["status"], "ok")
        self.assertIn("ready", data)

    @patch("app.auth.get_settings")
    def test_protected_routes_require_auth(self, mock_settings):
        mock_settings.return_value.supabase_configured = True
        for method, path in [
            ("GET", "/api/me"),
            ("GET", "/api/documents"),
            ("GET", "/api/documents/doc-1/url"),
            ("GET", "/api/chat/threads"),
            ("POST", "/api/chat/threads"),
            ("GET", "/api/chat/history"),
            ("DELETE", "/api/chat/history"),
            ("POST", "/api/chat"),
            ("POST", "/api/chat/stream"),
        ]:
            res = self.client.request(method, path, json={"question": "hi"} if method == "POST" else None)
            self.assertEqual(res.status_code, 401, f"Expected 401 for {method} {path}")

    def test_me_endpoint_when_authenticated(self):
        self._override_auth()
        res = self.client.get("/api/me")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"id": "user-123", "email": "user@example.com"})

    def test_upload_rejects_non_pdf(self):
        self._override_auth()
        res = self.client.post(
            "/api/documents/upload",
            files={"file": ("notes.txt", b"hello", "text/plain")},
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn("Only PDF", res.json()["detail"])

    def test_upload_rejects_empty_pdf(self):
        self._override_auth()
        res = self.client.post(
            "/api/documents/upload",
            files={"file": ("empty.pdf", b"", "application/pdf")},
        )
        self.assertEqual(res.status_code, 400)

    @patch("app.main.RagService")
    def test_chat_endpoint_returns_answer_and_sources(self, mock_service_cls):
        self._override_auth()
        mock_service = mock_service_cls.return_value
        mock_service.answer_question.return_value = {
            "answer": "The revenue grew by 20% [Source 1].",
            "sources": [
                {
                    "id": "chunk-1",
                    "document_id": "doc-1",
                    "filename": "report.pdf",
                    "page_number": 2,
                    "similarity": 0.91,
                    "excerpt": "Revenue grew by 20% year-over-year.",
                }
            ],
        }

        res = self.client.post(
            "/api/chat",
            json={"question": "How much did revenue grow?", "document_id": "doc-1", "history": []},
        )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertIn("20%", body["answer"])
        self.assertEqual(len(body["sources"]), 1)
        self.assertEqual(body["sources"][0]["page_number"], 2)
        mock_service_cls.assert_called_once_with(user_id="user-123", access_token="fake-jwt-token")

    @patch("app.main.RagService")
    def test_chat_stream_and_history_endpoints(self, mock_service_cls):
        self._override_auth()
        mock_service = mock_service_cls.return_value
        mock_service.get_chat_history.return_value = [
            {"id": "m1", "role": "user", "content": "Hi", "sources": []}
        ]
        mock_service.stream_answer.return_value = iter(
            [
                'data: {"type": "sources", "sources": []}\n\n',
                'data: {"type": "token", "text": "Hello"}\n\n',
                'data: {"type": "done"}\n\n',
            ]
        )

        hist_res = self.client.get("/api/chat/history")
        self.assertEqual(hist_res.status_code, 200)
        self.assertEqual(len(hist_res.json()["messages"]), 1)

        stream_res = self.client.post(
            "/api/chat/stream",
            json={"question": "Summarize", "document_id": None, "history": []},
        )
        self.assertEqual(stream_res.status_code, 200)
        self.assertIn('"type": "token"', stream_res.text)
        self.assertIn('"type": "done"', stream_res.text)

    @patch("app.main.RagService")
    def test_threads_and_pdf_url_endpoints(self, mock_service_cls):
        self._override_auth()
        mock_service = mock_service_cls.return_value
        mock_service.list_threads.return_value = [
            {"id": "t1", "document_id": None, "title": "New Chat"}
        ]
        mock_service.create_thread.return_value = {
            "id": "t2", "document_id": "doc-1", "title": "Q2 Summary"
        }
        mock_service.get_document_signed_url.return_value = "https://example.supabase.co/signed.pdf"

        t_list = self.client.get("/api/chat/threads")
        self.assertEqual(t_list.status_code, 200)
        self.assertEqual(len(t_list.json()["threads"]), 1)

        t_create = self.client.post("/api/chat/threads", json={"document_id": "doc-1", "title": "Q2 Summary"})
        self.assertEqual(t_create.status_code, 200)
        self.assertEqual(t_create.json()["thread"]["id"], "t2")

        url_res = self.client.get("/api/documents/doc-1/url")
        self.assertEqual(url_res.status_code, 200)
        self.assertIn("signed.pdf", url_res.json()["url"])


if __name__ == "__main__":
    unittest.main()
