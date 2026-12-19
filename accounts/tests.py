# accounts/tests.py

from django.contrib.auth.models import User
from django.core.cache import cache
from rest_framework.test import APITestCase
from rest_framework import status
from django.urls import reverse


class RegisterTests(APITestCase):
    """測試 register API 的各種情境"""

    def setUp(self):
        # setUp 會在「每一個」測試方法執行前自動先跑一次
        # 這裡先用 reverse() 把 urls.py 裡的 name='register' 轉成真正的路徑
        # 好處：以後路徑改了，測試不用跟著改
        self.register_url = reverse('register')

    def test_register_success(self):
        """測試項目 1：正常註冊應該成功，並回傳 201"""
        data = {
            "username": "newuser01",
            "email": "newuser01@example.com",
            "password": "StrongPass123!"
        }
        response = self.client.post(self.register_url, data, format='json')

        # assertEqual：斷言，如果左右兩邊不相等，測試就會標記為失敗
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        # 順便驗證：資料庫裡真的多了這個使用者
        self.assertTrue(User.objects.filter(username="newuser01").exists())

    def test_register_duplicate_username(self):
        """測試項目 2：username 重複註冊，應該回傳 400"""
        # 先手動建立一筆已存在的使用者，模擬「已經有人註冊過」
        User.objects.create_user(username="existuser", password="Pass123!")

        # 再用同一個 username 嘗試註冊
        data = {
            "username": "existuser",
            "email": "another@example.com",
            "password": "AnotherPass123!"
        }
        response = self.client.post(self.register_url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    def test_register_password_blank(self):
        """測試項目 3：密碼欄位空白，應該回傳 400"""
        data = {
            "username": "newuser02",
            "email": "newuser02@example.com",
            "password": ""
        }
        response = self.client.post(self.register_url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

class LoginTests(APITestCase):
    def setUp(self):
        cache.clear()   # 登入次數限制的計數存在 cache，每個測試從 0 開始
        self.user = User.objects.create_user(
            username='testuser',
            password='testpass123'
        )
        self.login_url = reverse('login')

    def test_login_success(self):
        """測試項目 1：帳號密碼都正確，應該成功拿到 token"""
        data = {
            "username": "testuser",
            "password": "testpass123"
        }
        response = self.client.post(self.login_url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("access", response.data)
        self.assertIn("refresh", response.data)

    def test_login_wrong_password(self):
        data = {
            "username": "testuser",
            "password": "wrongpass111"
        }
        response = self.client.post(self.login_url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_login_nonexistent_user(self):
        data = {
            "username": "nonexistentuser",
            "password": "somepass123"
        }
        response = self.client.post(self.login_url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

class MeViewTests(APITestCase):
    def setUp(self):
        cache.clear()   # 登入次數限制的計數存在 cache，每個測試從 0 開始
        self.user = User.objects.create_user(
            username='testuser',
            password='testpass123'
        )
        self.login_url = reverse('login')
    def test_me_success(self):
        """測試項目 4：登入後，使用 token 取得自己的資訊"""
        # 先登入拿到 token
        data = {
            "username": "testuser",
            "password": "testpass123"
        }
        response = self.client.post(self.login_url, data, format='json')
        access_token = response.data['access']

        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {access_token}')
        me_url = reverse('me')
        response = self.client.get(me_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['username'], 'testuser')


class RegisterPasswordStrengthTests(APITestCase):
    """註冊時套用 Django 內建的密碼強度檢查（settings.AUTH_PASSWORD_VALIDATORS）"""

    def setUp(self):
        self.register_url = reverse('register')

    def _register(self, password):
        data = {"username": "weakuser", "email": "weak@example.com", "password": password}
        return self.client.post(self.register_url, data, format='json')

    def test_register_common_password_rejected(self):
        response = self._register('password')      # 常見密碼
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('password', response.data)
        self.assertFalse(User.objects.filter(username='weakuser').exists())

    def test_register_numeric_short_password_rejected(self):
        response = self._register('1234')          # 太短又全是數字
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('password', response.data)

    def test_register_password_similar_to_username_rejected(self):
        response = self._register('weakuser1')     # 跟帳號太像
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class TokenRefreshTests(APITestCase):
    """access token 過期後，前端可以用 refresh token 換一張新的"""

    def setUp(self):
        cache.clear()   # 登入次數限制的計數存在 cache，每個測試從 0 開始
        User.objects.create_user(username='testuser', password='testpass123')

    def test_refresh_returns_new_access_token(self):
        login = self.client.post(reverse('login'),
                                 {"username": "testuser", "password": "testpass123"}, format='json')
        response = self.client.post(reverse('token-refresh'),
                                    {"refresh": login.data['refresh']}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('access', response.data)

    def test_refresh_with_invalid_token_rejected(self):
        response = self.client.post(reverse('token-refresh'), {"refresh": "not-a-token"}, format='json')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
