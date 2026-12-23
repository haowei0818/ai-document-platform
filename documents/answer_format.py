"""整理 AI 的回答，讓固定的部分由程式保證，不靠 AI 每次都照抄。

- 「AI 補充」標題後面的說明（不是文件內容）由程式補上
- 來源只列出回答裡真的寫了「（來源：標題）」的文件
"""
import re

from .prompts import EXTRA_HEADING

NOTE_START = '（以下是'       # AI 有寫說明時的開頭；寫法可能有出入，一律換成固定的那一句
HEADING = re.compile(rf'【\s*AI\s*補充\s*】(?:[ \t]*{NOTE_START}[^（）\n]*）)?')
MAX_NOTE_CHARS = 60          # 說明超過這個長度還沒結束，就當成一般內容，不再等下去

CITATION = re.compile(r'來源\s*[：:]')
TITLE_SEPARATORS = ' \t《》「」［］、，,；;和與及'


def label_extra(text):
    """把第一個「AI 補充」標題換成固定的完整標題；已經有說明時不會重複。"""
    return HEADING.sub(EXTRA_HEADING, text, count=1)


def _may_be_unfinished_heading(tail):
    """tail 從「【」開始；後面還沒收到的文字，有沒有可能讓它變成（更完整的）標題？"""
    name, closed, rest = tail[1:].partition('】')
    name = re.sub(r'\s', '', name)
    if not closed:
        return 'AI補充'.startswith(name) and len(tail) <= MAX_NOTE_CHARS
    if name != 'AI補充':
        return False
    rest = rest.lstrip(' \t')
    if len(rest) <= len(NOTE_START):
        return NOTE_START.startswith(rest)
    return rest.startswith(NOTE_START) and len(rest) <= MAX_NOTE_CHARS and not re.search(r'[（）\n]', rest[1:])


def label_extra_stream(pieces):
    """label_extra 的串流版：標題可能被切成好幾段，看起來像標題的部分先留著，確定了才送出。"""
    pending, labelled = '', False
    for piece in pieces:
        if labelled:
            yield piece
            continue
        pending += piece
        start = pending.rfind('【')
        if start != -1 and _may_be_unfinished_heading(pending[start:]):
            ready, pending = pending[:start], pending[start:]
        else:
            ready, pending = pending, ''
        text = label_extra(ready)
        labelled = HEADING.search(ready) is not None
        if labelled and pending:
            text, pending = text + pending, ''
        if text:
            yield text
    if pending:
        yield label_extra(pending)


def cited_sources(answer, sources):
    """從檢索到的文件（sources）裡，只留下回答有引用的；一個都比對不到時全部列出，不讓來源變成空的。"""
    titles = sorted({s['title'] for s in sources}, key=len, reverse=True)     # 長的先比，「員工手冊」不會被當成「員工」
    cited = set()
    for citation in CITATION.finditer(answer):
        rest = answer[citation.end():]
        while rest:                                                           # 一個括號裡可能有好幾份文件
            title = next((t for t in titles if t and rest.startswith(t)), None)
            if title:
                cited.add(title)
                rest = rest[len(title):]
            elif rest[0] in TITLE_SEPARATORS:
                rest = rest[1:]
            else:
                break
    return [s for s in sources if s['title'] in cited] or sources
