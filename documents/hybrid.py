"""混合檢索（hybrid retrieval）：向量 + 關鍵字。

為什麼需要？向量擅長「意思相近」（在家工作 ≈ 遠端工作），但對專有名詞、數字、代號
（例如「分機 5566」「iOS 16」）不一定敏感；關鍵字比對剛好相反。兩個一起用，互相補位。

做法（不需要額外的搜尋引擎，也不花錢）：
1. 向量先找出比較多的候選段落（例如 12 段）
2. 用關鍵字重疊程度替候選段落另外排一次名
3. 用 RRF（Reciprocal Rank Fusion，倒數排名融合）把兩個名次合併：分數 = 1/(60+向量名次) + 1/(60+關鍵字名次)
   比喻：兩位評審各自排名，名次越前面加越多分，最後看總分
"""
import math

RRF_K = 60                      # RRF 的常數；論文與業界常用 60，讓名次差距不會被放得太大
PUNCTUATION = set('，。、？！?!,.:：;；「」()（）\n\t ')


def _terms(text):
    """把文字拆成「詞」：英數字連在一起當一個詞，中文用相鄰兩個字（雙字詞）。"""
    text = text.lower()
    terms, word = [], ''
    chinese = []
    for char in text:
        if char.isascii() and char.isalnum():
            word += char
            continue
        if word:
            terms.append(word)
            word = ''
        if char in PUNCTUATION or char.isspace():
            chinese.append(None)          # 斷開：標點兩邊不組成雙字詞
        else:
            chinese.append(char)
    if word:
        terms.append(word)
    terms += [a + b for a, b in zip(chinese, chinese[1:]) if a and b]
    return set(terms)


def keyword_scores(query, texts):
    """每段文字和問題的關鍵字分數：共有的詞越多、越少見（IDF，逆文件頻率）分數越高。"""
    query_terms = _terms(query)
    text_terms = [_terms(t) for t in texts]
    count = len(texts)
    scores = []
    for terms in text_terms:
        score = 0.0
        for term in query_terms & terms:
            containing = sum(1 for other in text_terms if term in other)
            score += math.log(1 + count / containing)    # 越少段落有這個詞，這個詞越有鑑別力
        scores.append(score)
    return scores


def rerank(query, texts, top_k):
    """texts 是向量檢索的結果（已依向量相似度排好）；回傳合併後前 top_k 名的索引。"""
    if not texts:
        return []
    scores = keyword_scores(query, texts)
    # 只有真的有關鍵字重疊的段落才參加關鍵字排名；完全沒重疊的不加分
    keyword_order = sorted((i for i in range(len(texts)) if scores[i] > 0), key=lambda i: (-scores[i], i))
    keyword_rank = {index: rank for rank, index in enumerate(keyword_order, start=1)}
    fused = {
        i: 1 / (RRF_K + i + 1) + (1 / (RRF_K + keyword_rank[i]) if i in keyword_rank else 0)
        for i in range(len(texts))
    }
    return sorted(fused, key=lambda i: (-fused[i], i))[:top_k]
