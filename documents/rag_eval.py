"""RAG 品質評估：量測「問題有沒有找到正確的段落」。

為什麼只量檢索（retrieval）？RAG 的回答品質，前提是先把對的段落找出來交給 AI。
找錯段落，AI 再厲害也只能亂答或說「文件沒提到」。所以先把這一步量化，才能用數字比較不同的切段大小。

兩個指標：
- 命中率（hit rate）：前 k 個段落裡，有沒有包含正確答案的段落
- MRR（Mean Reciprocal Rank，平均倒數排名）：正確段落排第 1 名得 1 分、第 2 名得 1/2 分、沒找到 0 分，再取平均
  命中率只看「有沒有」，MRR 還看「排得夠不夠前面」
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Retrieved:
    document: str    # 段落來自哪一份文件（檔名，不含副檔名）
    text: str        # 段落內容


def first_hit_rank(retrieved, document, expected):
    """回傳第一個「來自正確文件、而且完整包含預期答案」的段落排名（從 1 開始）；沒找到回傳 None。

    答案被切段切成兩半（一半在 A 段、一半在 B 段）算沒找到：這正是切段大小要解決的問題。
    """
    for rank, item in enumerate(retrieved, start=1):
        if item.document == document and expected in item.text:
            return rank
    return None


def summarize(ranks):
    """把每一題的排名（None 代表沒找到）整理成命中率和 MRR。"""
    if not ranks:
        return {'questions': 0, 'hit_rate': 0.0, 'mrr': 0.0}
    hits = [r for r in ranks if r is not None]
    return {
        'questions': len(ranks),
        'hit_rate': len(hits) / len(ranks),
        'mrr': sum(1 / r for r in hits) / len(ranks),
    }
