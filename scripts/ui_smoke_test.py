"""操作介面的瀏覽器驗收腳本（選用，不在預設測試裡）。

需要：pip install playwright，以及一個 Chrome / Chromium（用 CHROME_PATH 指定，或 playwright install chromium）。
先開兩個伺服器：
    LLM_BACKEND=fake python manage.py runserver 127.0.0.1:8000                       # 展示模式
    env -u GEMINI_API_KEY LLM_BACKEND=gemini python manage.py runserver 127.0.0.1:8001  # 沒有 API key
再執行：
    python scripts/ui_smoke_test.py
"""
import json
import os
import sys
import tempfile
import time

from docx import Document
from playwright.sync_api import expect, sync_playwright

BASE = os.environ.get('DEMO_URL', 'http://127.0.0.1:8000')
NOKEY = os.environ.get('NOKEY_URL', 'http://127.0.0.1:8001')
CHROME = os.environ.get('CHROME_PATH')          # 沒設定就用 playwright 自己下載的 chromium
SHOTS = os.environ.get('SHOTS_DIR', tempfile.mkdtemp()) + '/'
FIX = tempfile.mkdtemp()
with open(f'{FIX}/company.txt', 'w', encoding='utf-8') as f:
    f.write('公司位於台北市信義區松仁路100號。\n營業時間為週一到週五早上九點到下午六點。')
with open(f'{FIX}/notes.md', 'w', encoding='utf-8') as f:
    f.write('# markdown')
_docx = Document()
_docx.add_paragraph('員工手冊：每年特休假為十四天，需於三天前提出申請。')
_docx.save(f'{FIX}/handbook.docx')

results = []


def check(name, cond):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name)


with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=CHROME, args=['--no-proxy-server'])
    page = browser.new_page(viewport={'width': 1366, 'height': 860})
    errors = []
    page.on('console', lambda m: errors.append(m.text) if m.type == 'error' and 'fonts.g' not in m.text else None)
    page.on('pageerror', lambda e: errors.append(str(e)))
    requested = []
    page.on('request', lambda r: requested.append(r.url))
    page.goto(BASE + '/')
    expect(page.locator('#auth-view')).to_be_visible()
    check('首頁顯示登入畫面', page.locator('#auth-view').is_visible())
    check('展示模式標籤', page.locator('.demo-badge').is_visible())
    page.wait_for_timeout(700)
    page.screenshot(path=SHOTS + '01-login.png')

    # 註冊：弱密碼
    page.click('.tab[data-tab=register]')
    f = page.locator('#register-form')
    user = f'demo{int(time.time())}'
    f.locator('[name=username]').fill(user)
    f.locator('[name=password]').fill('12345')
    f.locator('button[type=submit]').click()
    expect(f.locator('[data-field-error=password]')).not_to_be_empty()
    check('弱密碼顯示錯誤：' + f.locator('[data-field-error=password]').inner_text()[:40], True)
    page.screenshot(path=SHOTS + '02-weak-password.png')
    f.locator('[name=password]').fill('Sunny-Harbor-42')
    f.locator('button[type=submit]').click()
    expect(page.locator('#workspace-view')).to_be_visible()
    check('註冊後自動登入進主畫面', page.locator('#session-name').inner_text() == user)

    # 不支援的格式
    page.set_input_files('#file-input', f'{FIX}/notes.md')
    page.click('#upload-btn')
    err = page.locator('#upload-form [data-error]')
    expect(err).not_to_be_empty()
    check('上傳 .md 被擋：' + err.inner_text(), '不支援' in err.inner_text())
    check('被擋後列表仍是空的', page.locator('.doc').count() == 0)

    # 上傳 txt + docx
    page.set_input_files('#file-input', f'{FIX}/company.txt')
    page.fill('#title-input', '公司資訊')
    page.click('#upload-btn')
    expect(page.locator('.doc')).to_have_count(1)
    # 背景處理（Docker）時會先顯示「處理中」，介面每 2 秒查一次，最後變成「可問答」
    expect(page.locator('.doc .status').first).to_have_text('可問答', timeout=20000)
    check('txt 上傳後狀態變成可問答', True)
    page.set_input_files('#file-input', f'{FIX}/handbook.docx')
    page.click('#upload-btn')
    expect(page.locator('.doc')).to_have_count(2)
    check('docx 標題預設用檔名、排在最上面', page.locator('.doc .doc-title').first.inner_text() == 'handbook')
    expect(page.locator('#ready-count')).to_have_text('2 份可問答', timeout=20000)
    check('可問答計數 = 2', True)

    # 提問
    page.fill('#question-input', '公司在哪裡？')
    page.keyboard.press('Enter')
    ans = page.locator('.a').last
    expect(ans).not_to_have_class('a is-loading', timeout=10000)
    page.wait_for_timeout(300)
    check('回答引用松仁路', '松仁路' in ans.inner_text())
    check('來源顯示「公司資訊」', '公司資訊' in [c.inner_text() for c in ans.locator('.source-chip').all()])
    check('回答用串流 API（一段一段出現）', any('/api/documents/ask/stream/' in u for u in requested))
    page.fill('#question-input', '特休假有幾天？')
    page.click('#ask-btn')
    ans2 = page.locator('.a').nth(1)
    expect(ans2.locator('.source-chip').first).to_be_visible(timeout=10000)
    check('第二題回答引用特休', '十四天' in ans2.inner_text())
    page.wait_for_timeout(700)
    page.screenshot(path=SHOTS + '03-workspace-qa.png')

    # 重新處理
    page.locator('.doc').first.locator('[data-action=reprocess]').click()
    expect(page.locator('.doc .status').first).to_have_text('可問答', timeout=20000)
    check('重新處理後仍為可問答', True)

    # 刪除（按兩下）
    target = page.locator('.doc', has_text='公司資訊')
    target.locator('[data-action=delete]').click()
    check('第一下只變成「確定？」', target.locator('[data-action=delete]').inner_text() == '確定？' and page.locator('.doc').count() == 2)
    target.locator('[data-action=delete]').click()
    expect(page.locator('.doc')).to_have_count(1)
    check('第二下才真的刪除', True)
    page.fill('#question-input', '公司在哪裡？')
    page.keyboard.press('Enter')
    ans3 = page.locator('.a').nth(2)
    expect(ans3).not_to_have_class('a is-loading', timeout=10000)
    page.wait_for_timeout(300)
    check('刪除後的來源不再出現公司資訊', '公司資訊' not in [c.inner_text() for c in ans3.locator('.source-chip').all()])

    # token 續期：把 access 弄壞後重新整理
    page.evaluate("""() => { const a = JSON.parse(localStorage.getItem('docqa.auth')); a.access = 'broken'; localStorage.setItem('docqa.auth', JSON.stringify(a)); }""")
    page.reload()
    expect(page.locator('.doc')).to_have_count(1)
    stored = page.evaluate("() => JSON.parse(localStorage.getItem('docqa.auth')).access")
    check('access 失效時自動用 refresh 續期', stored != 'broken')

    # API 文件頁
    docs = browser.new_page()
    docs.goto(BASE + '/api/docs/')
    expect(docs.locator('.swagger-ui .info .title')).to_contain_text('AI 文件管理平台 API', timeout=20000)
    check('Swagger API 文件頁可以打開', True)
    docs.close()

    # 手機版
    page.set_viewport_size({'width': 390, 'height': 844})
    page.wait_for_timeout(700)
    page.screenshot(path=SHOTS + '04-mobile.png', full_page=True)
    page.set_viewport_size({'width': 1366, 'height': 860})

    # 登出
    page.click('#logout-btn')
    check('登出回到登入畫面', page.locator('#auth-view').is_visible())
    page.fill('#login-form [name=username]', user)
    page.fill('#login-form [name=password]', 'wrong-password')
    page.click('#login-form button[type=submit]')
    expect(page.locator('#login-form [data-error]')).to_have_text('帳號或密碼錯誤。')
    check('密碼錯誤顯示提示', True)
    page.fill('#login-form [name=password]', 'Sunny-Harbor-42')
    page.click('#login-form button[type=submit]')
    expect(page.locator('#workspace-view')).to_be_visible()
    expect(page.locator('.doc')).to_have_count(1)
    check('重新登入看得到原本的文件', True)

    # 沒有 API key 的伺服器：上傳變 failed、提問回 503 訊息
    p2 = browser.new_page(viewport={'width': 1366, 'height': 860})
    p2.on('pageerror', lambda e: errors.append(str(e)))
    p2.goto(NOKEY + '/')
    check('非展示模式不顯示標籤', p2.locator('.demo-badge').count() == 0)
    p2.click('.tab[data-tab=register]')
    p2.fill('#register-form [name=username]', user + 'x')
    p2.fill('#register-form [name=password]', 'Sunny-Harbor-42')
    p2.click('#register-form button[type=submit]')
    expect(p2.locator('#workspace-view')).to_be_visible()
    p2.set_input_files('#file-input', f'{FIX}/company.txt')
    p2.click('#upload-btn')
    expect(p2.locator('.doc')).to_have_count(1)
    check('沒有 key：上傳狀態為處理失敗', p2.locator('.doc .status').first.inner_text() == '處理失敗')
    p2.fill('#question-input', '公司在哪裡？')
    p2.keyboard.press('Enter')
    a = p2.locator('.a.is-error')
    expect(a).to_be_visible(timeout=10000)
    check('沒有 key：提問顯示 503 訊息「' + a.inner_text() + '」', 'AI 服務暫時無法使用' in a.inner_text())
    p2.screenshot(path=SHOTS + '05-no-key-503.png')

    unexpected = [e for e in errors if not any(c in e for c in ('400', '401', '503'))]
    check('瀏覽器沒有非預期的錯誤 ' + json.dumps(unexpected, ensure_ascii=False)[:200], not unexpected)
    browser.close()

failed = [n for n, ok in results if not ok]
print(f'\n{len(results) - len(failed)}/{len(results)} passed（截圖在 {SHOTS}）')
sys.exit(1 if failed else 0)
