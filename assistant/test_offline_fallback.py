"""When Gemini's free quota is spent the bot still answers from the closest official text."""
import sys, numpy as np
sys.path.insert(0, __import__("os").path.dirname(__file__))
import search

rows = {"a.ar": {"chunk_id": "a", "doc": "bus-routes", "kind": "route", "title": "خط الشروق", "text": "خط الشروق يتحرك 7:00 من محطة الحي التاني"},
        "a.en": {"chunk_id": "a", "doc": "bus-routes", "kind": "route", "title": "El Shorouk", "text": "El Shorouk line leaves 7:00"},
        "b.ar": {"chunk_id": "b", "doc": "refund-policy", "kind": "policy", "title": "الاسترداد", "text": "نسبة الاسترداد 75 في المية قبل اسبوعين"},
        "b.en": {"chunk_id": "b", "doc": "refund-policy", "kind": "policy", "title": "Refund", "text": "Refund 75 percent"}}
ids = ["a.ar", "b.ar"]
vectors = np.zeros((2, 3), dtype=np.float32)



def test_quota_spent_still_answers_from_the_official_text(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("429 RESOURCE_EXHAUSTED quota")
    monkeypatch.setattr(search, "_cached_query_embed", boom)
    monkeypatch.setattr(search, "generate_answer", boom)
    search.clear_caches()
    r = search.ask("نسبة الاسترداد كام؟", rows, vectors, ids)
    assert r.get("offline") and "75" in r["answer"]
    assert r["needs_office"] is True
