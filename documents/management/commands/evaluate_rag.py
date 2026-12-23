"""python manage.py evaluate_rag：用固定題庫比較不同切段大小的檢索品質。

用法：
    LLM_BACKEND=fake python manage.py evaluate_rag                 # 展示模式，不花錢（向量不懂語意，只看流程）
    python manage.py evaluate_rag --chunk-sizes 200,500,800        # 真的 Gemini（會用到免費額度）
    python manage.py evaluate_rag --retrieval vector,hybrid        # 比較只用向量 / 混合檢索

題庫在 evaluation/：corpus/ 放文件，questions.json 放「問題、答案在哪份文件、答案原文」。
評估用的是記憶體裡的 Chroma，不會動到正式的向量資料庫。
"""
import json
from pathlib import Path

import chromadb
from django.conf import settings
from django.core.management.base import BaseCommand

from documents.llm_service import LLMService
from documents.hybrid import rerank
from documents.rag_eval import Retrieved, first_hit_rank, summarize
from documents.views import HYBRID_CANDIDATES, TOP_K
from documents.rag_utils import chunk_text


class Command(BaseCommand):
    help = '用題庫比較不同切段大小的檢索命中率與 MRR'

    def add_arguments(self, parser):
        parser.add_argument('--data', default=str(settings.BASE_DIR / 'evaluation'),
                            help='題庫資料夾（裡面要有 corpus/ 和 questions.json）')
        parser.add_argument('--chunk-sizes', default='200,500,800', help='要比較的切段大小，以逗號分隔')
        parser.add_argument('--top-k', type=int, default=TOP_K, help=f'每題取前幾個段落（預設和問答 API 一樣：{TOP_K}）')
        parser.add_argument('--retrieval', default='vector',
                            help='檢索方式，以逗號分隔：vector（只用向量）、hybrid（向量 + 關鍵字重新排序）')

    def handle(self, *args, **options):
        data = Path(options['data'])
        corpus = {path.stem: path.read_text(encoding='utf-8') for path in sorted((data / 'corpus').glob('*.txt'))}
        questions = json.loads((data / 'questions.json').read_text(encoding='utf-8'))
        chunk_sizes = [int(size) for size in options['chunk_sizes'].split(',')]
        top_k = options['top_k']
        modes = [mode.strip() for mode in options['retrieval'].split(',')]
        for mode in modes:
            if mode not in ('vector', 'hybrid'):
                raise ValueError(f'--retrieval 只能是 vector 或 hybrid，目前是 {mode!r}')
        llm = LLMService()

        # 問題的向量只算一次，所有切段大小共用（省 API 額度）
        question_vectors = [llm.embed(q['question']) for q in questions]

        rows = []
        for size in chunk_sizes:
            overlap = size // 10                      # 重疊 10%，和正式流程的 500 / 50 同比例
            collection = chromadb.EphemeralClient().get_or_create_collection(f'eval_{size}')
            collection.delete(where={'size': size})  # EphemeralClient 在同一個 process 裡共用，先清掉
            chunk_count = 0
            for name, text in corpus.items():
                for i, chunk in enumerate(chunk_text(text, chunk_size=size, overlap=overlap)):
                    collection.add(ids=[f'{name}-{i}'], embeddings=[llm.embed(chunk)],
                                   documents=[chunk], metadatas=[{'document': name, 'size': size}])
                    chunk_count += 1

            for mode in modes:
                ranks = []
                for question, vector in zip(questions, question_vectors):
                    wanted = HYBRID_CANDIDATES if mode == 'hybrid' else top_k
                    result = collection.query(query_embeddings=[vector], n_results=min(wanted, chunk_count))
                    texts, metas = result['documents'][0], result['metadatas'][0]
                    if mode == 'hybrid':
                        order = rerank(question['question'], texts, top_k)
                        texts, metas = [texts[i] for i in order], [metas[i] for i in order]
                    retrieved = [Retrieved(document=meta['document'], text=text) for meta, text in zip(metas, texts)]
                    ranks.append(first_hit_rank(retrieved, question['document'], question['expected']))
                rows.append((mode, size, overlap, chunk_count, summarize(ranks)))

        self.stdout.write(f'LLM 後端：{settings.LLM_BACKEND}｜題數：{len(questions)}｜每題取前 {top_k} 個段落\n')
        self.stdout.write('| 檢索方式 | 切段大小 | 重疊 | 段落數 | 命中率 | MRR |')
        self.stdout.write('|---|---|---|---|---|---|')
        for mode, size, overlap, count, result in rows:
            self.stdout.write(f"| {mode} | {size} | {overlap} | {count} | {result['hit_rate']:.1%} | {result['mrr']:.3f} |")
        for size, count in sorted({(size, count) for _, size, _, count, _ in rows}):
            if count <= top_k:
                self.stdout.write(f'注意：切段大小 {size} 只有 {count} 個段落，不超過 top-k（{top_k}），'
                                  '等於每題都拿到全部段落，命中率沒有參考價值。')
