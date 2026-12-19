"""API 文件：OpenAPI schema 與 Swagger 頁面。"""
import yaml
from django.test import SimpleTestCase


class ApiDocsTests(SimpleTestCase):

    def _schema(self):
        response = self.client.get('/api/schema/')
        self.assertEqual(response.status_code, 200)
        return yaml.safe_load(response.content)

    def test_schema_lists_every_public_api(self):
        paths = self._schema()['paths']
        for path in [
            '/api/accounts/register/',
            '/api/accounts/login/',
            '/api/accounts/token/refresh/',
            '/api/accounts/me/',
            '/api/documents/',
            '/api/documents/upload/',
            '/api/documents/{id}/',
            '/api/documents/{id}/reprocess/',
            '/api/documents/ask/',
        ]:
            self.assertIn(path, paths)

    def test_ask_documents_request_and_responses(self):
        ask = self._schema()['paths']['/api/documents/ask/']['post']
        self.assertIn('requestBody', ask)
        for code in ('200', '503'):
            self.assertIn(code, ask['responses'])

    def test_jwt_security_scheme_documented(self):
        schemes = self._schema()['components']['securitySchemes']
        self.assertEqual(schemes['jwtAuth']['scheme'], 'bearer')

    def test_swagger_page_is_served(self):
        response = self.client.get('/api/docs/')
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('swagger', content.lower())
        self.assertNotIn('cdn.jsdelivr.net', content)          # 不依賴外部 CDN，離線也能開
