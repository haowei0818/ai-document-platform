"""SECRET_KEY 設定：關掉 DEBUG（正式環境）卻沒設定 key 時，要直接啟動失敗，不能默默用公開的開發用 key。"""
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from .secret_key import DEV_SECRET_KEY, secret_key


class SecretKeyTests(SimpleTestCase):

    def test_uses_env_value_when_set(self):
        self.assertEqual(secret_key('my-real-secret', debug=False), 'my-real-secret')

    def test_debug_without_key_falls_back_to_dev_key(self):
        self.assertEqual(secret_key(None, debug=True), DEV_SECRET_KEY)

    def test_production_without_key_refuses_to_start(self):
        with self.assertRaises(ImproperlyConfigured) as ctx:
            secret_key(None, debug=False)
        self.assertIn('DJANGO_SECRET_KEY', str(ctx.exception))

    def test_production_with_blank_key_refuses_to_start(self):
        with self.assertRaises(ImproperlyConfigured):
            secret_key('   ', debug=False)

    def test_production_with_dev_key_refuses_to_start(self):
        with self.assertRaises(ImproperlyConfigured):
            secret_key(DEV_SECRET_KEY, debug=False)
