"""健康檢查：/healthz 讓 Docker 或監控工具知道服務是不是活著、資料庫連不連得上。"""
from unittest.mock import patch

from django.db.utils import OperationalError
from django.test import TestCase


class HealthCheckTests(TestCase):

    def test_healthy(self):
        response = self.client.get('/healthz')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'status': 'ok', 'database': 'ok'})

    def test_database_down_returns_503_without_details(self):
        with patch('config.health.connection.cursor', side_effect=OperationalError('password=secret')):
            with self.assertLogs('config.health', level='ERROR'):
                response = self.client.get('/healthz')
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {'status': 'error', 'database': 'error'})
        self.assertNotIn('secret', response.content.decode())

    def test_no_login_required(self):
        self.assertEqual(self.client.get('/healthz').status_code, 200)
