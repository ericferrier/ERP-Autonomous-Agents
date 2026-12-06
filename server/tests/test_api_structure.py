import tempfile
import unittest
from pathlib import Path

from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

from app.config import Settings
from app.main import create_app
from service.errors import BusinessRuleError, ConflictError, NotFoundError


class Payload(BaseModel):
    quantity: int = Field(gt=0)


def build_test_router() -> APIRouter:
    router = APIRouter(prefix="/test")

    @router.get("/missing")
    async def missing() -> None:
        raise NotFoundError("Purchase order not found.", details={"id": 7})

    @router.get("/conflict")
    async def conflict() -> None:
        raise ConflictError("Already submitted.", code="invalid_status")

    @router.get("/rule")
    async def rule() -> None:
        raise BusinessRuleError("Over receipt.")

    @router.post("/payload")
    async def payload(body: Payload) -> Payload:
        return body

    return router


class ApiStructureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        data_dir = Path(self.temp_dir.name)
        settings = Settings(
            data_dir=data_dir,
            sqlite_path=data_dir / "test.db",
            chroma_path=data_dir / "chroma",
            redis_url="redis://unused:6379/0",
        )
        self.app = create_app(settings)
        self.app.include_router(build_test_router())
        self.app.state.redis = object()
        # Instantiated without a context manager so the lifespan does not run.
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_routes_are_registered(self) -> None:
        paths = self.app.openapi()["paths"]
        self.assertIn("/api/health", paths)
        self.assertIn("/api/cache/{key}", paths)

    def test_service_errors_use_envelope(self) -> None:
        cases = [
            ("/test/missing", 404, "not_found", {"id": 7}),
            ("/test/conflict", 409, "invalid_status", {}),
            ("/test/rule", 422, "business_rule_violation", {}),
        ]
        for path, status, code, details in cases:
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, status)
                error = response.json()["error"]
                self.assertEqual(error["code"], code)
                self.assertEqual(error["details"], details)
                self.assertTrue(error["message"])

    def test_validation_errors_use_envelope(self) -> None:
        response = self.client.post("/test/payload", json={"quantity": 0})
        self.assertEqual(response.status_code, 422)
        error = response.json()["error"]
        self.assertEqual(error["code"], "validation_error")
        self.assertEqual(error["details"]["issues"][0]["location"], ["body", "quantity"])

    def test_cache_key_pattern_is_enforced(self) -> None:
        response = self.client.get("/api/cache/bad key!")
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "validation_error")


if __name__ == "__main__":
    unittest.main()
