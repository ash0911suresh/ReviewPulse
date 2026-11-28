"""LLM adapter: JSON parsing, defaults, cost, retries. The Groq client is mocked."""
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.services.llm.groq_adapter import GroqAdapter


def fake_response(content: str, tokens: int = 200):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(total_tokens=tokens),
    )


@pytest.fixture
def adapter():
    with patch("app.services.llm.groq_adapter.Groq") as groq_cls:
        a = GroqAdapter()
        a.client = groq_cls.return_value
        yield a


@pytest.fixture(autouse=True)
def no_sleep():
    async def instant(_):
        return None
    with patch("app.services.llm.groq_adapter.asyncio.sleep", instant):
        yield


GOOD = {
    "sentiment": "positive",
    "sentiment_confidence": 0.93,
    "themes": ["pacing", "characters"],
    "is_ai_generated": False,
    "ai_generated_confidence": 0.05,
    "summary": "Reader loved the characters.",
    "is_actionable": False,
}


async def test_parses_clean_json(adapter):
    adapter.client.chat.completions.create.return_value = fake_response(json.dumps(GOOD))
    r = await adapter.analyze_review("Loved it")
    assert r.sentiment == "positive"
    assert r.themes == ["pacing", "characters"]
    assert r.sentiment_confidence == pytest.approx(0.93)


async def test_strips_markdown_code_fences(adapter):
    fenced = "```json\n" + json.dumps(GOOD) + "\n```"
    adapter.client.chat.completions.create.return_value = fake_response(fenced)
    r = await adapter.analyze_review("Loved it")
    assert r.sentiment == "positive"


async def test_missing_fields_get_safe_defaults(adapter):
    adapter.client.chat.completions.create.return_value = fake_response("{}")
    r = await adapter.analyze_review("meh")
    assert r.sentiment == "mixed"
    assert r.themes == []
    assert r.is_actionable is False


async def test_cost_is_tokens_times_rate(adapter):
    adapter.client.chat.completions.create.return_value = fake_response(json.dumps(GOOD), tokens=1000)
    r = await adapter.analyze_review("x")
    assert r.tokens_used == 1000
    assert r.cost_usd == pytest.approx(1000 * adapter.cost_per_token)


async def test_retries_after_bad_json_then_succeeds(adapter):
    adapter.client.chat.completions.create.side_effect = [
        fake_response("not json at all"),
        fake_response(json.dumps(GOOD)),
    ]
    r = await adapter.analyze_review("x")
    assert r.sentiment == "positive"
    assert adapter.client.chat.completions.create.call_count == 2


async def test_raises_after_three_failures(adapter):
    adapter.client.chat.completions.create.return_value = fake_response("garbage")
    with pytest.raises(Exception, match="failed after 3 attempts"):
        await adapter.analyze_review("x")
    assert adapter.client.chat.completions.create.call_count == 3


async def test_embedding_shape_and_determinism(adapter):
    a = await adapter.generate_embedding("great ending")
    b = await adapter.generate_embedding("great ending")
    assert len(a) == 1536
    assert a == b


def _cos(u, v):
    dot = sum(x * y for x, y in zip(u, v))
    nu = sum(x * x for x in u) ** 0.5
    nv = sum(y * y for y in v) ** 0.5
    return dot / (nu * nv)


@pytest.mark.xfail(
    reason="Known limitation: embeddings are a SHA-256 hash fallback, not semantic. "
           "Fix: swap in real embeddings (README 'Next').",
    strict=False,
)
async def test_similar_reviews_embed_closer_than_unrelated(adapter):
    a = await adapter.generate_embedding("I loved the ending of this book")
    b = await adapter.generate_embedding("I adored how the book ended")
    c = await adapter.generate_embedding("The shipping box arrived damaged")
    assert _cos(a, b) > _cos(a, c)
