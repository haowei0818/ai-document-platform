"""登入次數限制：同一個 IP 一分鐘內登入太多次就擋下來，防止暴力破解密碼。"""
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase


class LoginThrottleTests(APITestCase):

    def setUp(self):
        cache.clear()
        User.objects.create_user(username='testuser', password='testpass123')

    def _login(self, password='wrong-password', ip='10.0.0.1'):
        return self.client.post(reverse('login'), {'username': 'testuser', 'password': password},
                                format='json', REMOTE_ADDR=ip)

    def test_too_many_attempts_from_same_ip_rejected(self):
        with patch('accounts.views.LoginRateThrottle.THROTTLE_RATES', {'login': '3/min'}):
            for _ in range(3):
                self.assertEqual(self._login().status_code, status.HTTP_401_UNAUTHORIZED)
            response = self._login(password='testpass123')     # 就算密碼對了也先擋下
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertIn('Retry-After', response)

    def test_other_ip_is_not_affected(self):
        with patch('accounts.views.LoginRateThrottle.THROTTLE_RATES', {'login': '1/min'}):
            self._login(ip='10.0.0.1')
            response = self._login(password='testpass123', ip='10.0.0.2')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_default_rate(self):
        from .views import LoginRateThrottle
        self.assertEqual(LoginRateThrottle().get_rate(), '10/min')
