"""展示模式用的假 Gemini client（LLM_BACKEND=fake）。

只有 LLM Service 會用到它：LLM Service 照常走重試、錯誤分類、寫 log，
只是把「真的打電話給 Gemini」換成「在本機用固定規則算出結果」。
所以不需要 API key、不打網路、不花錢，而且同樣的輸入永遠得到同樣的結果。

比喻：真的 Gemini 是請翻譯社翻譯；假 client 是查一本固定的字典，
翻得不漂亮，但隨時查得到、而且不用錢，拿來展示整個流程剛剛好。
"""
import hashlib
import math
from types import SimpleNamespace

from .prompts import EXTRA_HEADING, FACTS_HEADING

DIMENSIONS = 256          # 向量長度；真的 gemini-embedding-001 是 3072
ANSWER_MAX_CHARS = 300    # 展示模式回答最多引用多少字
DEMO_LABEL = '【展示模式】'
STREAM_PIECE_CHARS = 6    # 串流時每一段幾個字


def _features(text):
    """把文字拆成「特徵」：每個字（unigram）和相鄰兩個字（bigram，雙字詞）。

    中文沒有空格，用單字＋雙字就能抓到「公司」「台北」這類詞，
    兩段文字共用的特徵越多，算出來的向量就越像。
    """
    chars = [c for c in text.lower() if not c.isspace() and c not in '，。、？！?!,.:：;；「」()（）']
    features = list(chars)
    features += [a + b for a, b in zip(chars, chars[1:])]
    return features


def embed_text(text):
    """文字 → 長度 256、長度為 1（已正規化）的向量。

    做法叫 feature hashing（特徵雜湊）：每個特徵用 md5 算出一個位置，在那個位置 +1。
    md5 在這裡只是「穩定的分配規則」，不是拿來加密。
    """
    vector = [0.0] * DIMENSIONS
    for feature in _features(text):
        digest = hashlib.md5(feature.encode('utf-8')).digest()
        vector[int.from_bytes(digest[:4], 'big') % DIMENSIONS] += 1.0
    norm = math.sqrt(sum(v * v for v in vector))
    if norm == 0:
        return vector
    return [v / norm for v in vector]


def answer_from_prompt(prompt):
    """從 prompt 裡把「文件內容」那一段抓出來，直接引用當作「文件依據」。

    問答 API 組 prompt 的格式是「…文件內容：<段落>…問題：<問題>」。
    假 client 不會真的理解問題，所以誠實地標示是展示模式，並引用最相關的段落；「AI 補充」也不假裝會推論。
    """
    context = prompt
    if '文件內容：' in prompt:
        context = prompt.split('文件內容：', 1)[1]
    if '問題：' in context:
        context = context.rsplit('問題：', 1)[0]
    context = context.strip()
    if not context:
        return DEMO_LABEL + '文件中沒有提到相關資訊。'
    first_chunk, source = context.split('\n\n', 1)[0].strip(), ''
    label, _, body = first_chunk.partition('\n')
    if label.startswith('［文件：') and label.endswith('］'):      # build_prompt 在每段前面標的文件標題
        first_chunk, source = body, f'（來源：{label[4:-1]}）'
    if len(first_chunk) > ANSWER_MAX_CHARS:
        first_chunk = first_chunk[:ANSWER_MAX_CHARS] + '…'
    return (f'{FACTS_HEADING}\n{DEMO_LABEL}以下是文件中最相關的段落：\n{first_chunk}{source}\n\n'
            f'{EXTRA_HEADING}\n{DEMO_LABEL}這裡不會推論；接上 Gemini 後會由 AI 補充說明與建議。')


class _FakeModels:
    """模仿 google-genai 的 client.models：只實作 LLM Service 用到的兩個方法。"""

    def embed_content(self, model, contents, config=None):
        embedding = SimpleNamespace(values=embed_text(contents))
        return SimpleNamespace(embeddings=[embedding])

    def generate_content(self, model, contents, config=None):
        text = answer_from_prompt(contents)
        usage = SimpleNamespace(total_token_count=len(contents) + len(text))
        return SimpleNamespace(text=text, usage_metadata=usage)

    def generate_content_stream(self, model, contents, config=None):
        """把回答切成每 6 個字一段，模擬真的 Gemini 一段一段回傳。"""
        text = answer_from_prompt(contents)
        for start in range(0, len(text), STREAM_PIECE_CHARS):
            yield SimpleNamespace(text=text[start:start + STREAM_PIECE_CHARS], usage_metadata=None)


class FakeGeminiClient:
    """長得跟 google.genai.Client 一樣（有 .models），但完全在本機運作。"""

    def __init__(self):
        self.models = _FakeModels()
