"""Quick check that follow-up questions work (needs your Gemini key and the index).

  python test_history.py

Each case is a short chat. The LAST question is only understandable with the earlier messages.
Read the printed answers yourself: the follow-up should be answered about the SAME topic.
"""
import search

CASES = [
    # (earlier messages, follow-up question, what a good answer mentions)
    ([("user", "هل في خط المعادي؟"), ("assistant", "أيوه، خط المعادي موجود.")], "وبكام؟", "15,000 جنيه للترم"),
    ([("user", "How do I subscribe to the bus?"), ("assistant", "Pay by bank deposit and hand the receipt to office A045.")], "and where is that office?", "A045"),
    ([("user", "ينفع ألغي الاشتراك؟"), ("assistant", "أيوه، حسب جدول الاسترداد.")], "طيب لو لغيت النهارده هسترد كام؟", "نسبة الخصم حسب تاريخ النهارده"),
    ([], "وبكام؟", "should NOT guess: no earlier topic"),
]


def main():
    rows, vectors, ids = search.load_data()
    for earlier, question, good in CASES:
        history = [{"role": r, "text": t} for r, t in earlier]
        res = search.ask(question, rows, vectors, ids, history)
        print("=" * 60)
        for r, t in earlier:
            print(f"  ({r}) {t}")
        print(f"Q> {question}")
        print(f"A> {res['answer']}")
        print(f"   sources={res['sources']}  needs_office={res['needs_office']}")
        print(f"   good answer: {good}")


if __name__ == "__main__":
    main()
