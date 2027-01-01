"""Local regression tests for follow-up retrieval, end-to-end timeout budgets,
contact hallucination detection, caching, sliding window, and KB sync."""
from pathlib import Path
import shutil
import tempfile
import time

import check_kb_sync
import common
import search
import test_bot


def test_short_follow_up_includes_assistant_topic():
    history = [
        {"role": "user", "text": "هل في خط المعادي؟"},
        {"role": "assistant", "text": "نعم، خط المعادي موجود."},
    ]
    assert search.search_text("وبكام؟", history) == "هل في خط المعادي؟\nنعم، خط المعادي موجود.\nوبكام؟"
    assert search.search_text("المواعيد إيه؟", history) == "هل في خط المعادي؟\nنعم، خط المعادي موجود.\nالمواعيد إيه؟"


def test_followup_detector_handles_waw_words_and_elliptical_questions():
    # Standalone questions starting with root letter 'و' MUST NOT be treated as follow-ups
    standalone_cases = [
        "واي فاي موجود؟",
        "وقت التحرك إمتى؟",
        "وصال الساعة كام؟",
        "وادي حوف الساعة كام؟",
        "ولي الأمر يقدم الطلب فين؟",
        "وصول الباصات للجامعة الساعة كام؟",
        "ينفع أجيب قطة في الباص؟",
        "هل التدخين مسموح؟",
        "السعر كام؟",
        "ادفع ازاي؟",
        "خط الشروق كام محطة؟",
        "ما هي الأوراق المطلوبة للاشتراك؟",
        "What is the Wi-Fi password?",
        "When do buses leave the university?",
    ]
    for q in standalone_cases:
        assert not search.is_followup_question(q), f"Standalone question wrongly marked as follow-up: {q!r}"

    # Every single one of the 100 standalone evaluation questions in test_bot.py must be standalone
    for qid, q, *_ in test_bot.QUESTIONS:
        assert not search.is_followup_question(q), f"test_bot Q{qid} wrongly marked as follow-up: {q!r}"

    # Genuine follow-up questions (Arabic & English) MUST be recognized
    followup_cases = [
        "المواعيد إيه؟",
        "إيه المواعيد؟",
        "ما هي المواعيد؟",
        "مواعيدهم إيه؟",
        "مواعيده إيه؟",
        "المحطات إيه؟",
        "إيه المحطات؟",
        "كام محطة؟",
        "كام محطه اصلا",
        "كم محطة؟",
        "قولهم",
        "قولهم بالمواعيد",
        "قول مواعيد الوصول ليهم",
        "تقدر تقولهم والمواعيد إيه؟",
        "وبكام؟",
        "بكام؟",
        "طب مدينه نصر",
        "طيب لو لغيت النهارده هسترد كام؟",
        "وفين المكتب ده؟",
        "فين المكتب ده؟",
        "رقمه كام؟",
        "رقم الخط كام؟",
        "how many stops?",
        "list them",
        "list them with their times",
        "what are the times?",
        "what are the stops?",
        "what about Nasr City?",
        "and where is that office?",
        "when does it leave?",
        "where does it stop?",
        "how much is it?",
    ]
    for q in followup_cases:
        assert search.is_followup_question(q), f"Genuine follow-up missed: {q!r}"


def test_retrieval_focuses_on_latest_topic_and_sanitizes_contacts():
    history = [
        {"role": "user", "text": "الباص بيوصل الجامعة الساعة كام؟"},
        {"role": "assistant", "text": "الباص بيوصل الجامعة الساعة 08:30."},
        {"role": "user", "text": "السعر كام"},
        {"role": "assistant", "text": "رسوم الاشتراك 15,000 جنيه."},
        {"role": "user", "text": "كام عدد محطات الشروق"},
        {"role": "assistant", "text": "خط الشروق فيه 11 محطة ركوب صباحًا."},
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
    maadi_history = [
        {"role": "user", "text": "هل في خط المعادي؟"},
        {"role": "assistant", "text": "نعم، يوجد خطان في المعادي وهما خط المعادي 1 وخط المعادي دائري."},
    ]
    for q in ("ينفع أجيب قطة في الباص؟", "واي فاي موجود؟", "وقت التحرك إمتى؟", "هل التدخين مسموح؟"):
        assert search.search_text(q, maadi_history) == q


def test_end_to_end_retry_budget_stays_under_backend_timeout():
    # Static worst-case sleep across BOTH query embed() and generate_answer() combined must be < 20s
    assert sum(common.QUERY_EMBED_RETRY_WAITS) + sum(search.RETRY_WAITS_429) < 20
    assert sum(common.QUERY_EMBED_RETRY_WAITS) + sum(search.RETRY_WAITS_OTHER) < 20
    assert search.REQUEST_BUDGET_SECONDS < 20
    assert common.HTTP_TIMEOUT_MS <= 15_000

    # Runtime deadline enforcement: if deadline is nearly expired, embed() stops retrying immediately
    sleeps = []
    orig_get_client, orig_sleep = common.get_client, common.time.sleep

    class FailingModels:
        def embed_content(self, **kwargs):
            raise RuntimeError("429 RESOURCE_EXHAUSTED")

    class FailingClient:
        models = FailingModels()

    common.get_client = lambda: FailingClient()
    common.time.sleep = lambda s: sleeps.append(s)
    try:
        # Expired deadline -> 0 sleeps even on 429
        expired_deadline = time.monotonic() + 0.5
        failed = False
        try:
            common.embed(["سؤال"], "RETRIEVAL_QUERY", deadline=expired_deadline)
        except RuntimeError:
            failed = True
        assert failed and sleeps == []

        # Full query budget -> sleeps match QUERY_EMBED_RETRY_WAITS (2 + 4 = 6s < 20s), never 75s
        sleeps.clear()
        failed = False
        try:
            common.embed(["سؤال"], "RETRIEVAL_QUERY")
        except RuntimeError:
            failed = True
        assert failed and sum(sleeps) == sum(common.QUERY_EMBED_RETRY_WAITS) < 10
    finally:
        common.get_client, common.time.sleep = orig_get_client, orig_sleep


def test_parse_reply_reports_raw_hallucinations_before_sanitizing():
    raw = "تواصل على fake@example.com أو 01000000000\nUSED: none\nOFFICE: yes"
    ans, used, needs_office, raw_bad = search.parse_reply(raw, set())
    assert "fake@example.com" in raw_bad and "01000000000" in raw_bad
    assert "transportation@sut.edu.eg" in ans and "01040772030" in ans
    assert needs_office is True and used == []
    # And test_bot.check MUST fail when raw_bad is passed even though ans was sanitized
    verdict, reason = test_bot.check("unknown", [], [], ans, raw_bad=raw_bad)
    assert verdict == "FAIL" and "invented contact" in reason


def test_kb_sync_catches_single_stop_time_drift_and_syncs():
    # Current repo files must be 100% in sync
    assert check_kb_sync.validate_kb() == []

    md_orig = check_kb_sync.KNOWLEDGE_FILE.read_text(encoding="utf-8")
    assert "- 07:10 وادي حوف" in md_orig
    # Reviewer's exact mutation: change Wadi Hof on Helwan (route-21) from 07:10 to 07:20
    mutated = md_orig.replace("- 07:10 وادي حوف", "- 07:20 وادي حوف", 1)
    errs = check_kb_sync.validate_kb(md_text=mutated)
    assert any("route-21.ar" in e and "وادي حوف" in e and "07:20" in e for e in errs), errs
    assert any("route-21.en" in e and "Wadi Hof" in e and "07:20" in e for e in errs), errs

    # And --sync in a temp directory propagates 07:20 to BOTH route-21.ar and route-21.en cleanly
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        tmp_md = tmp_dir / "knowledge.md"
        tmp_chunks = tmp_dir / "chunks.jsonl"
        tmp_md.write_text(mutated, encoding="utf-8")
        shutil.copyfile(check_kb_sync.CHUNKS_FILE, tmp_chunks)
        updated_count = check_kb_sync.sync_routes_from_knowledge(tmp_md, tmp_chunks)
        assert updated_count == 2  # route-21.ar and route-21.en
        import json
        synced_chunks = [json.loads(line) for line in tmp_chunks.read_text(encoding="utf-8").splitlines() if line.strip()]
        assert check_kb_sync.validate_kb(mutated, synced_chunks) == []


def test_answer_cache_hits_standalone_and_skips_personal_or_history():
    search.clear_caches()
    calls = {"retrieve": 0, "generate": 0}
    orig_retrieve, orig_generate = search.retrieve, search.generate_answer
    rows = {"reg-fees.ar": {"chunk_id": "reg-fees", "doc": "registration-letter", "clauses": [1]}}

    def fake_retrieve(q, r, v, i, h=None, deadline=None):
        calls["retrieve"] += 1
        return [(0.9, rows["reg-fees.ar"])]

    def fake_generate(q, picked, history=None, student_context=None, deadline=None):
        calls["generate"] += 1
        return ("15,000 جنيه للترم.", ["reg-fees"], False, [])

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
    test_followup_detector_handles_waw_words_and_elliptical_questions()
    test_retrieval_focuses_on_latest_topic_and_sanitizes_contacts()
    test_standalone_question_does_not_need_history()
    test_end_to_end_retry_budget_stays_under_backend_timeout()
    test_parse_reply_reports_raw_hallucinations_before_sanitizing()
    test_kb_sync_catches_single_stop_time_drift_and_syncs()
    test_answer_cache_hits_standalone_and_skips_personal_or_history()
    test_history_sliding_window_keeps_last_five_qa_pairs()
    test_student_context_filters_unknown_keys()
    print("ALL 10 UNIT TESTS PASSED")
