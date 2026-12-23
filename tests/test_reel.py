"""reel.py의 입력 검사와 게시 정보: python3 -m unittest discover tests (렌더는 하지 않는다)"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import reel  # noqa: E402

CARD = {
    "id": "abc",
    "link": "https://example.com/a",
    "source": "EE Times",
    "category": "메모리",
    "published_at": "2026-12-23T09:00+09:00",
    "headline": "삼성·하이닉스 HBM 격차 9%p로",
    "bullets": ["하나", "둘", "셋"],
    "caption": "캡션",
    "reel": {"number": "9%p", "hook": "HBM 점유율 격차", "ending": "저장해 두세요", "status": "전망"},
}



class ReelTest(unittest.TestCase):
    def test_fields_use_card_text_and_hide_confirmed_status(self):
        fields = reel.reel_fields(CARD, Path("/nonexistent/abc.json"), None)
        self.assertEqual(fields["headline"], CARD["headline"])
        self.assertEqual(fields["bullets"], CARD["bullets"])
        self.assertEqual(fields["date"], "2026.12.23")
        self.assertEqual(fields["status"], "전망")
        confirmed = {**CARD, "reel": {**CARD["reel"], "status": "확정"}}
        self.assertEqual(reel.reel_fields(confirmed, Path("/nonexistent/abc.json"), None)["status"], "")

    def test_missing_reel_fields_stop(self):
        with self.assertRaises(SystemExit):
            reel.reel_fields({**CARD, "reel": {"number": "9%p"}}, Path("/nonexistent/abc.json"), None)

    def test_publish_record_is_a_reel_with_card_caption(self):
        record = reel.publish_record(CARD, "abc-reel")
        self.assertEqual(record["type"], "reel")
        self.assertEqual(record["id"], "abc-reel")
        self.assertEqual(record["card"], "abc")
        self.assertEqual(record["caption"], "캡션")
        self.assertEqual(record["link"], CARD["link"])


if __name__ == "__main__":
    unittest.main()
