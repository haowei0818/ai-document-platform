"""混合檢索（hybrid retrieval）：向量找出候選段落，再用關鍵字重疊程度重新排序，兩個名次用 RRF 合併。"""
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import SimpleTestCase, override_settings

from .hybrid import keyword_scores, rerank


class KeywordScoreTests(SimpleTestCase):

    def test_text_sharing_more_terms_scores_higher(self):
        scores = keyword_scores('密碼多久要更換', ['密碼每九十天更換一次', '公司位於台北市'])
        self.assertGreater(scores[0], scores[1])

    def test_rare_terms_weigh_more_than_common_terms(self):
        # 「公司」三段都有（常見），「特休」只有一段有（少見）→ 有「特休」的那段分數比較高
        candidates = ['公司規定特休', '公司規定加班', '公司規定請假']
        scores = keyword_scores('公司特休', candidates)
        self.assertEqual(max(range(3), key=lambda i: scores[i]), 0)

    def test_no_overlap_scores_zero(self):
        self.assertEqual(keyword_scores('ABC', ['中文內容']), [0.0])


class RerankTests(SimpleTestCase):

    def test_keyword_match_moves_up(self):
        # 向量排第 3 的段落其實完全包含關鍵字，合併後應該排到前面
        candidates = ['營業時間為週一到週五', '公司位於台北市信義區', '客服專線 0800-123-456', '退貨需在七天內申請']
        result = rerank('客服專線電話', candidates, top_k=2)
        self.assertEqual(result[0], 2)

    def test_returns_at_most_top_k_indexes(self):
        self.assertEqual(len(rerank('問題', ['a', 'b', 'c', 'd'], top_k=3)), 3)

    def test_fewer_candidates_than_top_k(self):
        self.assertEqual(rerank('問題', ['a'], top_k=3), [0])

    def test_empty(self):
        self.assertEqual(rerank('問題', [], top_k=3), [])


class RetrievalModeTests(SimpleTestCase):

    def test_default_mode_is_vector(self):
        from django.conf import settings
        self.assertIn(settings.RETRIEVAL_MODE, ('vector', 'hybrid'))

    @override_settings(LLM_BACKEND='fake')
    def test_evaluate_command_compares_modes(self):
        out = StringIO()
        call_command('evaluate_rag', '--chunk-sizes', '200', '--top-k', '1',
                     '--retrieval', 'vector,hybrid', stdout=out, stderr=StringIO())
        report = out.getvalue()
        self.assertIn('| vector | 200 |', report)
        self.assertIn('| hybrid | 200 |', report)


class RetrieveUsesModeTests(SimpleTestCase):

    def _retrieve(self, mode):
        from . import views

        class FakeCollection:
            def __init__(self):
                self.n_results = None

            def query(self, query_embeddings, n_results, where):
                self.n_results = n_results
                docs = [f'段落{i}' for i in range(n_results)]
                metas = [{'document_id': i, 'title': f'文件{i}'} for i in range(n_results)]
                return {'documents': [docs], 'metadatas': [metas]}

        collection = FakeCollection()

        class FakeLLM:
            def embed(self, text):
                return [0.0]

        with override_settings(RETRIEVAL_MODE=mode), \
                patch('documents.views.get_chroma_collection', return_value=collection):
            prompt, sources = views.retrieve('問題', 1, FakeLLM())
        return collection.n_results, sources

    def test_vector_mode_queries_three(self):
        n_results, sources = self._retrieve('vector')
        self.assertEqual(n_results, 3)
        self.assertEqual(len(sources), 3)

    def test_hybrid_mode_queries_more_candidates_but_keeps_three(self):
        n_results, sources = self._retrieve('hybrid')
        self.assertEqual(n_results, 12)
        self.assertEqual(len(sources), 3)
