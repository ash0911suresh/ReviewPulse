"""Ingestion job: status transitions, idempotency, cost totals.
Uses a fake DB session and a fake LLM adapter, so no database or network."""
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.services.llm.base import AnalysisResult
from app.services.ingestion import run_ingestion_job


class Result:
    def __init__(self, value):
        self.value = value

    def scalar_one(self):
        return self.value

    def scalar_one_or_none(self):
        return self.value


class FakeDB:
    """Answers db.execute() from a queue: job, book, then one lookup per raw review."""

    def __init__(self, job, book, existing_ids=()):
        self.job, self.book = job, book
        self.existing_ids = set(existing_ids)
        self.calls = 0
        self.added = []
        self.commits = 0

    async def execute(self, stmt):
        self.calls += 1
        if self.calls == 1:
            return Result(self.job)
        if self.calls == 2:
            return Result(self.book)
        # duplicate check: compare the external_id in the compiled WHERE clause
        text = str(stmt.compile(compile_kwargs={"literal_binds": True}))
        hit = any(ext in text for ext in self.existing_ids)
        return Result(object() if hit else None)

    def add(self, obj):
        self.added.append(obj)

    async def commit(self):
        self.commits += 1


class FakeAdapter:
    def __init__(self, raw_reviews, fail_on_generate=False):
        self.raw = raw_reviews
        self.fail = fail_on_generate

    async def generate_synthetic_reviews(self, title, count):
        if self.fail:
            raise RuntimeError("LLM down")
        return self.raw

    async def analyze_review(self, text):
        return AnalysisResult("positive", 0.9, ["plot"], False, 0.1, "sum", False, 100, 0.01)

    async def generate_embedding(self, text):
        return [0.0] * 1536


def make(raw, existing=(), fail=False):
    book_id, author_id = str(uuid.uuid4()), str(uuid.uuid4())
    job = SimpleNamespace(id=uuid.uuid4(), status="queued", reviews_processed=0,
                          error_message=None, completed_at=None)
    book = SimpleNamespace(title="Test Book", review_count=0, total_llm_cost_usd=0.0)
    ext_ids = [f"{book_id}-{r['reviewer_name']}-{r['review_date']}" for r in existing]
    db = FakeDB(job, book, ext_ids)
    adapter = FakeAdapter(raw, fail)
    return job, book, db, adapter, book_id, author_id


RAW = [
    {"reviewer_name": "Ann", "rating": 5, "review_text": "Great", "review_date": "2024-01-01"},
    {"reviewer_name": "Bob", "rating": 2, "review_text": "Slow", "review_date": "2024-01-02"},
]


async def run(job, db, adapter, book_id, author_id):
    with patch("app.services.ingestion.get_llm_adapter", return_value=adapter):
        await run_ingestion_job(str(job.id), book_id, author_id, db)


async def test_happy_path_completes_job_and_saves_reviews():
    job, book, db, adapter, bid, aid = make(RAW)
    await run(job, db, adapter, bid, aid)
    assert job.status == "completed"
    assert job.reviews_processed == 2
    assert len(db.added) == 2
    assert book.review_count == 2


async def test_cost_total_is_sum_of_review_costs():
    job, book, db, adapter, bid, aid = make(RAW)
    await run(job, db, adapter, bid, aid)
    assert book.total_llm_cost_usd == pytest.approx(0.02)


async def test_duplicate_reviews_are_skipped():
    job, book, db, adapter, bid, aid = make(RAW, existing=[RAW[0]])
    await run(job, db, adapter, bid, aid)
    assert len(db.added) == 1
    assert db.added[0].reviewer_name == "Bob"
    assert job.status == "completed"


async def test_failure_marks_job_failed_and_records_error():
    job, book, db, adapter, bid, aid = make(RAW, fail=True)
    with pytest.raises(RuntimeError):
        await run(job, db, adapter, bid, aid)
    assert job.status == "failed"
    assert "LLM down" in job.error_message
    assert db.added == []


@pytest.mark.xfail(
    reason="Known bug: review_date is set to now() instead of the review's own date, "
           "so sentiment-over-time trends are not meaningful yet.",
    strict=False,
)
async def test_review_date_comes_from_source_review():
    job, book, db, adapter, bid, aid = make(RAW)
    await run(job, db, adapter, bid, aid)
    assert db.added[0].review_date.year == 2024
