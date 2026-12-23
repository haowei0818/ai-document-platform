"""RAG 品質評估：命中率（hit rate）與 MRR 的計算，以及 evaluate_rag 指令。"""
import json
import tempfile
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.test import SimpleTestCase, override_settings

from .rag_eval import Retrieved, first_hit_rank, summarize


class MetricTests(SimpleTestCase):

    def _retrieved(self, *items):
        return [Retrieved(document=d, text=t) for d, t in items]

    def test_first_hit_rank_counts_from_one(self):
        retrieved = self._retrieved(('A', '無關'), ('B', '答案在這裡'), ('B', '答案在這裡也有'))
        self.assertEqual(first_hit_rank(retrieved, document='B', expected='答案在這裡'), 2)

    def test_must_be_from_expected_document(self):
        retrieved = self._retrieved(('A', '答案在這裡'))
        self.assertIsNone(first_hit_rank(retrieved, document='B', expected='答案在這裡'))

    def test_expected_text_split_across_chunks_is_a_miss(self):
        retrieved = self._retrieved(('B', '答案在'), ('B', '這裡'))
        self.assertIsNone(first_hit_rank(retrieved, document='B', expected='答案在這裡'))

    def test_summarize_hit_rate_and_mrr(self):
        result = summarize([1, 2, None, 1])
        self.assertEqual(result['questions'], 4)
        self.assertAlmostEqual(result['hit_rate'], 0.75)
        self.assertAlmostEqual(result['mrr'], (1 + 0.5 + 0 + 1) / 4)

    def test_summarize_empty(self):
        self.assertEqual(summarize([]), {'questions': 0, 'hit_rate': 0.0, 'mrr': 0.0})


@override_settings(LLM_BACKEND='fake')
class EvaluateCommandTests(SimpleTestCase):

    def test_command_reports_each_chunk_size(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / 'corpus').mkdir()
            (folder / 'corpus' / '公司.txt').write_text('公司位於台北市信義區松仁路100號。營業時間為週一到週五。', encoding='utf-8')
            (folder / 'questions.json').write_text(json.dumps(
                [{'question': '公司在哪裡？', 'document': '公司', 'expected': '松仁路100號'}], ensure_ascii=False,
            ), encoding='utf-8')
            out = StringIO()
            call_command('evaluate_rag', '--data', str(folder), '--chunk-sizes', '20,200', '--top-k', '3', stdout=out)

        report = out.getvalue()
        self.assertIn('| vector | 20 |', report)
        self.assertIn('| vector | 200 |', report)
        self.assertIn('100.0%', report)          # chunk 200 一定整段都在，問題一定找得到

    def test_default_top_k_matches_the_ask_api(self):
        from .views import TOP_K
        out = StringIO()
        call_command('evaluate_rag', '--chunk-sizes', '200', stdout=out, stderr=StringIO())
        self.assertIn(f'每題取前 {TOP_K} 個段落', out.getvalue())
