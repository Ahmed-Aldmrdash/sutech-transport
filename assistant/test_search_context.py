"""Local regression tests for follow-up retrieval context."""
import search


def test_short_follow_up_includes_assistant_topic():
    history = [
        {"role": "user", "text": "هل في خط المعادي؟"},
        {"role": "assistant", "text": "أيوه خط المعادي موجود"},
    ]
    assert search.search_text("وبكام؟", history) == "هل في خط المعادي؟\nأيوه خط المعادي موجود\nوبكام؟"


def test_retrieval_focuses_on_latest_topic_and_sanitizes_contacts():
    history = [
        {"role": "user", "text": "الباص بيوصل الجامعة الساعة كام؟"},
        {"role": "assistant", "text": "الباص بيوصل الجامعة الساعة 08:30."},
        {"role": "user", "text": "السعر كام"},
        {"role": "assistant", "text": "رسوم الاشتراك 15,000 جنيه."},
        {"role": "user", "text": "كام عدد محطات الشروق"},
        {"role": "assistant", "text": "خط الشروق فيه 11 محطة ركوب الصبح."},
    ]
    q = search.search_text("قولهم", history)
    assert "خط الشروق" in q
    assert "15,000" not in q
    cleaned = search.sanitize_contacts("تواصل على transport@sutek.edu.eg أو 01000000000")
    assert "transportation@sut.edu.eg" in cleaned
    assert "01040772030" in cleaned
    assert "sutek" not in cleaned and "01000000000" not in cleaned


def test_standalone_question_does_not_need_history():
    question = "Where is the nearest stop? " * 4
    assert search.search_text(question, [{"role": "user", "text": "old topic"}]) == question
    assert search.search_text("وبكام؟", []) == "وبكام؟"
    # Standalone short question on a new topic MUST NOT inherit Maadi route history
    maadi_history = [
        {"role": "user", "text": "هل في خط المعادي؟"},
        {"role": "assistant", "text": "نعم، يوجد خطان في المعادي وهما خط المعادي 1 وخط المعادي دائري."},
    ]
    assert search.search_text("ينفع أجيب قطة في الباص؟", maadi_history) == "ينفع أجيب قطة في الباص؟"
    assert search.search_text("هل التدخين مسموح؟", maadi_history) == "هل التدخين مسموح؟"
    assert search.search_text("السعر كام؟", maadi_history) == "السعر كام؟"


def test_retry_budget_stays_under_backend_timeout():
    assert sum(search.RETRY_WAITS_429) < 20
    assert sum(search.RETRY_WAITS_OTHER) < 20


def test_parse_reply_reports_raw_hallucinations_before_sanitizing():
    raw = "تواصل على fake@example.com أو 01000000000\nUSED: none\nOFFICE: yes"
    ans, used, needs_office, raw_bad = search.parse_reply(raw, set())
    assert "fake@example.com" in raw_bad and "01000000000" in raw_bad
    assert "transportation@sut.edu.eg" in ans and "01040772030" in ans
    assert needs_office is True and used == []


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


def test_history_sliding_window_keeps_last_five_qa_pairs():
    history = []
    for n in range(1, 7):  # 6 Q&A pairs (12 messages)
        history.append({"role": "user", "text": f"سؤال {n}"})
        history.append({"role": "assistant", "text": f"إجابة {n}"})
    block = search.format_history(history)
    # Q1 must be evicted on Q6; Q2..Q6 (5 Q&A pairs = 10 messages) must remain
    assert "سؤال 1" not in block
    assert "إجابة 1" not in block
    for n in range(2, 7):
        assert f"سؤال {n}" in block
        assert f"إجابة {n}" in block


def test_student_context_filters_unknown_keys():
    ctx = {
        "name": "عمر",
        "subscription": {"status": "active", "line": "الشروق"},
        "secret_internal_token": "should-never-appear",
    }
    block = search.format_student_data(ctx)
    assert "عمر" in block
    assert "الشروق" in block
    assert "secret_internal_token" not in block
    assert search.format_student_data(None) == ""


if __name__ == "__main__":
    test_short_follow_up_includes_assistant_topic()
    test_retrieval_focuses_on_latest_topic_and_sanitizes_contacts()
    test_standalone_question_does_not_need_history()
    test_retry_budget_stays_under_backend_timeout()
    test_parse_reply_reports_raw_hallucinations_before_sanitizing()
    test_answer_cache_hits_standalone_and_skips_personal_or_history()
    test_history_sliding_window_keeps_last_five_qa_pairs()
    test_student_context_filters_unknown_keys()
    print("ALL 8 UNIT TESTS PASSED")
