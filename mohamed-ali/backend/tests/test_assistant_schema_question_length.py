import unittest

from pydantic import ValidationError

from app.modules.assistant.schemas import ChatRequest


class ChatRequestQuestionLengthTests(unittest.TestCase):
    def test_question_with_500_characters_is_accepted(self):
        request = ChatRequest(question="ا" * 500)
        self.assertEqual(len(request.question), 500)

    def test_question_with_501_characters_is_rejected(self):
        with self.assertRaises(ValidationError):
            ChatRequest(question="ا" * 501)

    def test_empty_question_is_rejected(self):
        with self.assertRaises(ValidationError):
            ChatRequest(question="")

    def test_whitespace_only_question_is_rejected(self):
        with self.assertRaises(ValidationError):
            ChatRequest(question="   ")


if __name__ == "__main__":
    unittest.main()