import io
import asyncio
import threading
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image
import httpx
from fastapi import FastAPI
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import document_intelligence_routes as routes
from app.main import app
from app.api.user_portal_routes import router as account_router
from app.db.base import Base
from app.db.models import User
from app.db.session import get_db


class OCRRouteTests(unittest.TestCase):
    def test_image_upload_preprocesses_document_before_paddle(self):
        class FakeOCREngine:
            @staticmethod
            def extract_text(image):
                if image.shape != (48, 64):
                    raise AssertionError("Expected the prepared document image")
                return "detected text", 91.5

        content = io.BytesIO()
        Image.new("RGB", (32, 24), "white").save(content, format="PNG")

        with patch.object(routes, "_get_or_raise_ocr_engine", return_value=FakeOCREngine()):
            with patch.object(
                routes._image_processor,
                "preprocess",
                return_value=__import__("numpy").zeros((48, 64), dtype="uint8"),
            ) as preprocess:
                response = TestClient(app).post(
                    "/ocr",
                    files={"file": ("sample.png", content.getvalue(), "image/png")},
                )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["text"], "detected text")
        self.assertEqual(response.json()["quality"]["model_confidence"], 91.5)
        self.assertFalse(response.json()["quality"]["confidence_is_text_accuracy"])
        preprocess.assert_called_once()


class OCRAvailabilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_signup_and_health_respond_while_ocr_is_still_running(self):
        engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        factory = sessionmaker(engine)
        isolated = FastAPI()
        isolated.include_router(routes.router)
        isolated.include_router(account_router)
        def database():
            with factory() as session:
                yield session
        isolated.dependency_overrides[get_db] = database
        started, release = threading.Event(), threading.Event()
        def slow_ocr(_validated):
            started.set()
            if not release.wait(5):
                raise AssertionError('OCR must not block the event loop')
            return 'synthetic test text', 90.0
        image = io.BytesIO()
        Image.new('RGB', (32, 24), 'white').save(image, format='PNG')
        try:
            with patch.object(routes, '_digitize_upload', side_effect=slow_ocr):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=isolated), base_url='http://test') as client:
                    task = asyncio.create_task(client.post('/ocr', files={'file': ('test.png', image.getvalue(), 'image/png')}))
                    try:
                        self.assertTrue(await asyncio.to_thread(started.wait, 2))
                        self.assertFalse(task.done())
                        health = await asyncio.wait_for(client.get('/health'), timeout=1)
                        signup = await asyncio.wait_for(client.post('/api/auth/register', json={
                            'email': 'concurrent-signup@example.test', 'phone': '+919876543210', 'display_name': 'Synthetic User',
                            'password': 'synthetic test passphrase',
                        }), timeout=2)
                        self.assertEqual(health.status_code, 200)
                        self.assertEqual(signup.status_code, 201, signup.text)
                        self.assertFalse(task.done())
                        with factory() as session:
                            self.assertIsNotNone(session.scalar(select(User).where(User.display_name == 'Synthetic User')))
                    finally:
                        release.set()
                        result = await task
                    self.assertEqual(result.status_code, 200, result.text)
        finally:
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
