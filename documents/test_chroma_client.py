"""Chroma 連線方式：本機資料夾（預設）或 Chroma server（Docker 裡 web 和 worker 共用同一個）。"""
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from . import rag_utils


class ChromaClientTests(SimpleTestCase):

    def setUp(self):
        rag_utils.set_chroma_client(None)
        self.addCleanup(rag_utils.set_chroma_client, None)

    @override_settings(CHROMA_HOST='', CHROMA_PATH='/tmp/chroma-test-path')
    def test_without_host_uses_local_folder(self):
        with patch('chromadb.PersistentClient') as persistent, patch('chromadb.HttpClient') as http:
            rag_utils.get_chroma_client()
        persistent.assert_called_once_with(path='/tmp/chroma-test-path')
        http.assert_not_called()

    @override_settings(CHROMA_HOST='chroma', CHROMA_PORT=8000)
    def test_with_host_connects_to_chroma_server(self):
        with patch('chromadb.PersistentClient') as persistent, patch('chromadb.HttpClient') as http:
            rag_utils.get_chroma_client()
        http.assert_called_once_with(host='chroma', port=8000)
        persistent.assert_not_called()
