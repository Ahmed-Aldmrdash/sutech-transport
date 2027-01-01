"""Local regression tests for follow-up retrieval context."""
import search


def test_short_follow_up_includes_assistant_topic():
    history = [
        {"role": "user", "text": "هل في خط المعادي؟"},
        {"role": "assistant", "text": "أيوه خط المعادي موجود"},
    ]
    assert search.search_text("وبكام؟", history) == "هل في خط المعادي؟\nأيوه خط المعادي موجود\nوبكام؟"


def test_retrieval_uses_only_last_five_bounded_turns():
    history = [{"role": "user", "text": str(i) * 250} for i in range(7)]
    expected = [turn["text"][:200] for turn in history[-5:]] + ["and then?"]
    assert search.search_text("and then?", history) == "\n".join(expected)


def test_standalone_question_does_not_need_history():
    question = "Where is the nearest stop? " * 4
    assert search.search_text(question, [{"role": "user", "text": "old topic"}]) == question
    assert search.search_text("وبكام؟", []) == "وبكام؟"


def test_answer_cache_hits_standalone_and_skips_personal_or_history(monkeypatch=None):
    search.clear_caches()
    calls = {"retrieve": 0, "generate": 0}
    orig_retrieve, orig_generate = search.retrieve, search.generate_answer
    rows = {"reg-fees.ar": {"chunk_id": "reg-fees", "doc": "registration-letter", "clauses": [1]}}

    def fake_retrieve(q, r, v, i, h=None):
        calls["retrieve"] += 1
        return [(0.9, rows["reg-fees.ar"])]

    def fake_generate(q, picked, history=None, student_context=None):
        calls["generate"] += 1
        return ("15,000 جنيه للترم.", ["reg-fees"], False)

    search.retrieve, search.generate_answer = fake_retrieve, fake_generate
    try:
        r1 = search.ask("سعر الاشتراك كام؟", rows, None, None)
        r2 = search.ask("سعر الاشتراك كام", rows, None, None)  # normalized cache hit
        assert r1 == r2
        assert calls == {"retrieve": 1, "generate": 1}

        # With history -> must bypass cache
        search.ask("سعر الاشتراك كام؟", rows, None, None, history=[{"role": "user", "text": "hi"}])
        assert calls == {"retrieve": 2, "generate": 2}

        # With student_context -> must bypass cache (never leak personal replies)
        search.ask("سعر الاشتراك كام؟", rows, None, None, student_context={"name": "عمر"})
        assert calls == {"retrieve": 3, "generate": 3}
    finally:
        search.retrieve, search.generate_answer = orig_retrieve, orig_generate
        search.clear_caches()
