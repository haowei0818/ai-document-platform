"""快取（cache）設定：提問頻率限制的計數存在這裡。多個 process 要共用計數，就要用資料庫快取。"""
from django.test import SimpleTestCase

from .cache import cache_config


class CacheConfigTests(SimpleTestCase):

    def test_default_is_local_memory(self):
        config = cache_config(None)
        self.assertEqual(config['default']['BACKEND'], 'django.core.cache.backends.locmem.LocMemCache')

    def test_database_cache_is_shared_between_processes(self):
        config = cache_config('database')
        self.assertEqual(config['default']['BACKEND'], 'django.core.cache.backends.db.DatabaseCache')
        self.assertEqual(config['default']['LOCATION'], 'django_cache')

    def test_unknown_value_raises_clear_error(self):
        with self.assertRaises(ValueError):
            cache_config('redis')
