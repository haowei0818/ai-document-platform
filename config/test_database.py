"""資料庫設定：用環境變數 DATABASE_URL 切換 SQLite / PostgreSQL。"""
from pathlib import Path

from django.test import SimpleTestCase

from .database import database_config

BASE_DIR = Path('/project')


class DatabaseConfigTests(SimpleTestCase):

    def test_default_is_sqlite_in_project_folder(self):
        config = database_config(None, BASE_DIR)
        self.assertEqual(config['ENGINE'], 'django.db.backends.sqlite3')
        self.assertEqual(config['NAME'], BASE_DIR / 'db.sqlite3')

    def test_empty_string_is_same_as_not_set(self):
        self.assertEqual(database_config('', BASE_DIR)['ENGINE'], 'django.db.backends.sqlite3')

    def test_postgres_url(self):
        config = database_config('postgres://app:s3cret@db:5432/docqa', BASE_DIR)
        self.assertEqual(config, {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': 'docqa',
            'USER': 'app',
            'PASSWORD': 's3cret',
            'HOST': 'db',
            'PORT': '5432',
        })

    def test_postgresql_scheme_and_default_port(self):
        config = database_config('postgresql://app:pw@localhost/docqa', BASE_DIR)
        self.assertEqual(config['ENGINE'], 'django.db.backends.postgresql')
        self.assertEqual(config['PORT'], '')     # 空字串 = 用 PostgreSQL 預設的 5432

    def test_password_with_special_characters_is_decoded(self):
        config = database_config('postgres://app:p%40ss%2Fword@db/docqa', BASE_DIR)
        self.assertEqual(config['PASSWORD'], 'p@ss/word')

    def test_sqlite_url_with_path(self):
        config = database_config('sqlite:////data/app.sqlite3', BASE_DIR)
        self.assertEqual(config['ENGINE'], 'django.db.backends.sqlite3')
        self.assertEqual(config['NAME'], '/data/app.sqlite3')

    def test_sqlite_url_with_relative_path(self):
        self.assertEqual(database_config('sqlite:///local.sqlite3', BASE_DIR)['NAME'], 'local.sqlite3')

    def test_unknown_scheme_raises_clear_error(self):
        with self.assertRaises(ValueError):
            database_config('mysql://u:p@db/docqa', BASE_DIR)
