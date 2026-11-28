"""API: health check and job-status endpoint (DB dependency overridden)."""
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.main import app
from app.database import get_db


class FakeResult:
    def __init__(self, v):
        self.v = v

    def scalar_one_or_none(self):
        return self.v


class FakeSession:
    def __init__(self, job):
        self.job = job

    async def execute(self, stmt):
        return FakeResult(self.job)


def client_with(job):
    async def override():
        yield FakeSession(job)
    app.dependency_overrides[get_db] = override
    return TestClient(app)


def teardown_function():
    app.dependency_overrides.clear()


def test_health():
    assert TestClient(app).get("/health").json() == {"status": "ok"}


def test_job_status_returns_fields():
    job = SimpleNamespace(id=uuid.uuid4(), status="running", reviews_processed=7,
                          error_message=None, created_at=datetime.now(timezone.utc),
                          completed_at=None)
    r = client_with(job).get(f"/jobs/{job.id}")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "running"
    assert body["reviews_processed"] == 7
    assert body["completed_at"] is None


def test_unknown_job_returns_404():
    r = client_with(None).get(f"/jobs/{uuid.uuid4()}")
    assert r.status_code == 404
