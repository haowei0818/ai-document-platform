"""從 .txt / .pdf / .docx 讀出純文字（覆蓋率報告發現這段原本沒有測試）。"""
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

from .rag_utils import extract_text_from_file


def make_pdf(path, text):
    """手寫一個最小的 PDF（一頁、一行英文），不需要額外安裝產生 PDF 的套件。"""
    content = f'BT /F1 24 Tf 72 720 Td ({text}) Tj ET'.encode()
    objects = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] '
        b'/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>',
        b'<< /Length ' + str(len(content)).encode() + b' >>\nstream\n' + content + b'\nendstream',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    ]
    pdf = b'%PDF-1.4\n'
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf += f'{number} 0 obj\n'.encode() + body + b'\nendobj\n'
    xref = len(pdf)
    pdf += f'xref\n0 {len(objects) + 1}\n0000000000 65535 f \n'.encode()
    pdf += b''.join(f'{offset:010d} 00000 n \n'.encode() for offset in offsets)
    pdf += f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode()
    Path(path).write_bytes(pdf)


class ExtractTextTests(SimpleTestCase):

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())

    def test_txt(self):
        path = self.folder / 'a.txt'
        path.write_text('純文字內容', encoding='utf-8')
        self.assertEqual(extract_text_from_file(str(path)), '純文字內容')

    def test_docx(self):
        from docx import Document
        doc = Document()
        doc.add_paragraph('第一段')
        doc.add_paragraph('第二段')
        path = self.folder / 'a.docx'
        doc.save(path)
        self.assertEqual(extract_text_from_file(str(path)), '第一段\n第二段')

    def test_pdf(self):
        path = self.folder / 'a.pdf'
        make_pdf(path, 'Company address: 100 Songren Road')
        self.assertIn('Company address: 100 Songren Road', extract_text_from_file(str(path)))

    def test_uppercase_extension(self):
        path = self.folder / 'B.PDF'
        make_pdf(path, 'Upper case extension')
        self.assertIn('Upper case extension', extract_text_from_file(str(path)))

    def test_unsupported_extension_raises(self):
        with self.assertRaises(ValueError):
            extract_text_from_file(str(self.folder / 'a.md'))
