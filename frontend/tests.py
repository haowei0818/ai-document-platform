"""操作介面（web UI）：Django 直接提供的單頁網頁，所有資料都透過既有的 REST API 取得。"""
from django.contrib.staticfiles import finders
from django.test import SimpleTestCase, override_settings
from django.urls import reverse


class IndexPageTests(SimpleTestCase):

    def test_index_page_is_served_without_login(self):
        response = self.client.get(reverse('index'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'frontend/index.html')

    def test_index_loads_app_script_and_styles(self):
        content = self.client.get(reverse('index')).content.decode()
        self.assertIn('frontend/app.js', content)
        self.assertIn('frontend/app.css', content)

    def test_index_tells_script_where_the_api_is(self):
        content = self.client.get(reverse('index')).content.decode()
        self.assertIn('data-api-base="/api/"', content)

    def test_static_files_exist(self):
        self.assertIsNotNone(finders.find('frontend/app.js'))
        self.assertIsNotNone(finders.find('frontend/app.css'))

    @override_settings(LLM_BACKEND='fake')
    def test_demo_mode_badge_shown(self):
        content = self.client.get(reverse('index')).content.decode()
        self.assertIn('data-demo-mode="true"', content)
        self.assertIn('展示模式', content)

    @override_settings(LLM_BACKEND='gemini')
    def test_demo_mode_badge_hidden_with_real_backend(self):
        content = self.client.get(reverse('index')).content.decode()
        self.assertIn('data-demo-mode="false"', content)
        self.assertNotIn('展示模式', content)
