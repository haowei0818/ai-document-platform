"""整理 AI 的回答：補上「AI 補充」的說明、只列出回答真的引用到的來源。"""
from unittest.mock import patch

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from django.urls import reverse

from .answer_format import cited_sources, label_extra, label_extra_stream
from .prompts import EXTRA_HEADING
from .test_background import BackgroundTestBase
from .test_streaming import parse_sse
from .tests import FakeLLMService

HANDBOOK = {'document_id': 1, 'title': '員工手冊'}
POLICY = {'document_id': 2, 'title': '資安政策'}
FAQ = {'document_id': 3, 'title': '常見問題'}
ALL = [HANDBOOK, POLICY, FAQ]


class LabelExtraTests(SimpleTestCase):
    """真的 Gemini 常把標題後面的說明省略掉，所以由程式固定補上。"""

    def test_missing_note_is_added(self):
        self.assertEqual(label_extra('依據\n\n【AI 補充】\n建議'), f'依據\n\n{EXTRA_HEADING}\n建議')

    def test_complete_or_reworded_note_is_not_duplicated(self):
        for heading in (EXTRA_HEADING, '【AI補充】', '【AI 補充】 （以下是AI的建議）'):
            with self.subTest(heading):
                self.assertEqual(label_extra(f'依據\n{heading}\n建議'), f'依據\n{EXTRA_HEADING}\n建議')

    def test_other_text_is_untouched(self):
        for text in ('只有一句話', '【文件依據】\n有【AI】和【AI 工具】兩種', '【AI 補'):
            self.assertEqual(label_extra(text), text)

    def test_text_in_brackets_after_heading_is_kept(self):
        self.assertEqual(label_extra('【AI 補充】（1）先設定'), f'{EXTRA_HEADING}（1）先設定')

    def test_stream_gives_same_result_however_it_is_cut(self):
        for text in ('依據\n\n【AI 補充】\n建議', f'依據\n{EXTRA_HEADING}\n建議', '【AI 補充】（1）先設定',
                     '有【AI】和【文件】', '【AI 補充】\n可以用【AI 工具】', '結尾【AI 補', '結尾【AI 補充】', '【AI 補充】（以下是' + '很長' * 60):
            for size in range(1, len(text) + 1):
                with self.subTest(text=text, size=size):
                    pieces = [text[i:i + size] for i in range(0, len(text), size)]
                    self.assertEqual(''.join(label_extra_stream(pieces)), label_extra(text))

    def test_stream_does_not_hold_back_normal_text(self):
        self.assertEqual(list(label_extra_stream(['【文件依據】', '第一', '第二'])), ['【文件依據】', '第一', '第二'])


class CitedSourcesTests(SimpleTestCase):

    def test_only_cited_documents_in_original_order(self):
        answer = '甲（來源：資安政策）\n乙（來源：員工手冊）\n丙（來源：資安政策）'
        self.assertEqual(cited_sources(answer, ALL), [HANDBOOK, POLICY])

    def test_several_titles_in_one_citation(self):
        for text in ('（來源：員工手冊、資安政策）', '(來源: 員工手冊, 資安政策)', '（來源：《員工手冊》和《資安政策》）'):
            with self.subTest(text):
                self.assertEqual(cited_sources(text, ALL), [HANDBOOK, POLICY])

    def test_title_mentioned_without_citation_does_not_count(self):
        self.assertEqual(cited_sources('甲（來源：員工手冊）。資安政策沒有寫到。', ALL), [HANDBOOK])

    def test_title_that_contains_another_title(self):
        short = {'document_id': 4, 'title': '員工'}
        self.assertEqual(cited_sources('甲（來源：員工手冊）', [short, HANDBOOK]), [HANDBOOK])

    def test_title_that_starts_with_a_separator_character(self):
        doc = {'document_id': 7, 'title': '和平手冊'}
        self.assertEqual(cited_sources('甲（來源：員工手冊和和平手冊）', [HANDBOOK, doc, POLICY]), [HANDBOOK, doc])

    def test_title_with_brackets(self):
        doc = {'document_id': 5, 'title': '手冊（新版）'}
        self.assertEqual(cited_sources('甲（來源：手冊（新版））', [doc, POLICY]), [doc])

    def test_documents_with_same_title_are_all_listed(self):
        twin = {'document_id': 6, 'title': '員工手冊'}
        self.assertEqual(cited_sources('甲（來源：員工手冊）', [HANDBOOK, twin, POLICY]), [HANDBOOK, twin])

    def test_answer_without_readable_citation_falls_back_to_all(self):
        for text in ('假回答', '甲（來源：不存在的文件）', '【文件依據】\n文件中沒有提到。'):
            with self.subTest(text):
                self.assertEqual(cited_sources(text, ALL), ALL)


ANSWER = '【文件依據】\n內容（來源：文件甲）\n\n【AI 補充】\n建議'


class TwoPartLLM(FakeLLMService):
    def generate(self, prompt):
        return ANSWER

    def generate_stream(self, prompt):
        for start in range(0, len(ANSWER), 3):
            yield ANSWER[start:start + 3]


class AskAnswerFormatApiTests(BackgroundTestBase):

    def setUp(self):
        super().setUp()
        cache.clear()
        for target in ('documents.rag_utils.LLMService', 'documents.views.LLMService'):
            patcher = patch(target, TwoPartLLM)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.cited = {'document_id': self._upload_titled('文件甲'), 'title': '文件甲'}
        self._upload_titled('文件乙')

    def _upload_titled(self, title):
        file = SimpleUploadedFile('a.txt', f'{title}的內容'.encode())
        return self.client.post(reverse('document-upload'), {'title': title, 'file': file}).data['id']

    def test_ask_labels_answer_and_lists_only_cited_document(self):
        data = self.client.post(reverse('document-ask'), {'question': '問題'}, format='json').data
        self.assertIn(EXTRA_HEADING, data['answer'])
        self.assertEqual(data['sources'], [self.cited])

    def test_stream_labels_answer_and_sends_cited_sources_after_text(self):
        response = self.client.post(reverse('document-ask-stream'), {'question': '問題'}, format='json')
        events = parse_sse(b''.join(response.streaming_content).decode())
        self.assertIn(EXTRA_HEADING, ''.join(d['text'] for name, d in events if name == 'delta'))
        self.assertEqual(events[-2:], [('sources', {'sources': [self.cited]}), ('done', {})])
        self.assertEqual([name for name, _ in events].count('sources'), 1)
