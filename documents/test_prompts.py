"""提示詞（prompt）：回答分成「文件依據」和「AI 補充」，兩邊的規則不同。"""
from django.test import SimpleTestCase, override_settings

from .llm_service import LLMService
from .prompts import EXTRA_HEADING, FACTS_HEADING, build_prompt


class BuildPromptTests(SimpleTestCase):

    def setUp(self):
        self.prompt = build_prompt('密碼多久換一次？', [('資安政策', '密碼每九十天更換一次。'), ('員工手冊', '特休三天。')])

    def test_asks_for_two_labelled_parts_in_order(self):
        self.assertLess(self.prompt.index(FACTS_HEADING), self.prompt.index(EXTRA_HEADING))
        self.assertIn('不是文件內容', EXTRA_HEADING)          # 標題本身就說清楚，使用者一看就知道

    def test_facts_need_a_source_and_must_be_in_the_documents(self):
        facts_rules = self.prompt.split(FACTS_HEADING, 1)[1].split(EXTRA_HEADING, 1)[0]
        self.assertIn('（來源：', facts_rules)
        self.assertIn('文件中沒有提到', facts_rules)

    def test_extra_part_allows_reasoning_and_advice(self):
        extra_rules = self.prompt.split(EXTRA_HEADING, 1)[1].split('文件內容：', 1)[0]
        for word in ('推論', '比較', '建議'):
            self.assertIn(word, extra_rules)
        self.assertNotIn('絕對不要加入文件內容沒有提到的資訊', self.prompt)   # 舊規則會擋掉所有補充

    def test_every_chunk_is_labelled_with_its_document(self):
        context = self.prompt.split('文件內容：', 1)[1]
        self.assertIn('［文件：資安政策］\n密碼每九十天更換一次。', context)
        self.assertIn('［文件：員工手冊］\n特休三天。', context)
        self.assertTrue(self.prompt.endswith('問題：密碼多久換一次？'))


@override_settings(LLM_BACKEND='fake')
class DemoAnswerTests(SimpleTestCase):

    def test_demo_answer_has_both_parts(self):
        answer = LLMService().generate(build_prompt('密碼多久換一次？', [('資安政策', '密碼每九十天更換一次。')]))
        facts, extra = answer.split(EXTRA_HEADING)
        self.assertIn(FACTS_HEADING, facts)
        self.assertIn('密碼每九十天更換一次。（來源：資安政策）', facts)
        self.assertIn('展示模式', extra)                       # 沒有真的 AI，誠實說明不會推論
