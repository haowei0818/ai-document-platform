"""錄製 README 用的操作動畫（選用，不在預設測試裡）。

需要：pip install playwright、一個 Chromium，以及系統上的 ffmpeg（用截圖拼成 GIF，不需要 playwright 的錄影元件）。
先開展示模式伺服器：
    LLM_BACKEND=fake python manage.py runserver 127.0.0.1:8000
再執行：
    python scripts/record_demo.py            # 產生 docs/screenshots/demo.gif

流程：註冊 → 上傳兩份文件 → 等狀態變「可問答」→ 提問（串流回答）→ 看來源。
"""
import os
import subprocess
import sys
import tempfile
import time

from docx import Document
from playwright.sync_api import expect, sync_playwright

BASE = os.environ.get('DEMO_URL', 'http://127.0.0.1:8000')
CHROME = os.environ.get('CHROME_PATH')
OUT = os.environ.get('GIF_PATH', 'docs/screenshots/demo.gif')

FIX = tempfile.mkdtemp()
with open(f'{FIX}/company.txt', 'w', encoding='utf-8') as f:
    f.write('公司位於台北市信義區松仁路100號。\n營業時間為週一到週五早上九點到下午六點。')
_docx = Document()
_docx.add_paragraph('員工手冊：每年特休假為十四天，需於三天前提出申請。')
_docx.save(f'{FIX}/handbook.docx')

FRAMES = tempfile.mkdtemp()
SIZE = {'width': 1280, 'height': 760}
frames = []  # (檔名, 拍下的時間)


def snap(page):
    path = os.path.join(FRAMES, f'{len(frames):04d}.png')
    page.screenshot(path=path)
    frames.append((path, time.monotonic()))


def pause(page, ms):
    """停一下，期間持續拍照，讓動畫保留真實的節奏。"""
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        snap(page)


def type_slowly(page, locator, text):
    for ch in text:
        locator.press_sequentially(ch)
        snap(page)


def wait_until(page, check, timeout=20):
    end = time.monotonic() + timeout
    while not check():
        if time.monotonic() > end:
            raise TimeoutError('等太久了')
        snap(page)
    snap(page)


with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=CHROME, args=['--no-proxy-server'])
    page = browser.new_page(viewport=SIZE)
    page.goto(BASE + '/')
    expect(page.locator('#auth-view')).to_be_visible()
    page.wait_for_timeout(500)
    pause(page, 1200)

    # 註冊
    page.click('.tab[data-tab=register]')
    form = page.locator('#register-form')
    type_slowly(page, form.locator('[name=username]'), f'demo{int(time.time()) % 10000}')
    type_slowly(page, form.locator('[name=password]'), 'Sunny-Harbor-42')
    pause(page, 400)
    form.locator('button[type=submit]').click()
    expect(page.locator('#workspace-view')).to_be_visible()
    pause(page, 1000)

    # 上傳
    page.set_input_files('#file-input', f'{FIX}/company.txt')
    type_slowly(page, page.locator('#title-input'), '公司資訊')
    page.click('#upload-btn')
    wait_until(page, lambda: page.locator('.doc .status').first.inner_text() == '可問答')
    pause(page, 600)
    page.set_input_files('#file-input', f'{FIX}/handbook.docx')
    pause(page, 400)
    page.click('#upload-btn')
    wait_until(page, lambda: page.locator('#ready-count').inner_text() == '2 份可問答')
    pause(page, 1000)

    # 提問（串流）
    for i, question in enumerate(['公司在哪裡？', '特休假有幾天？']):
        type_slowly(page, page.locator('#question-input'), question)
        pause(page, 300)
        page.keyboard.press('Enter')
        wait_until(page, lambda i=i: page.locator('.a').nth(i).locator('.source-chip').count() > 0)
        pause(page, 2000)
    browser.close()

# 每張照片顯示到下一張拍下為止；最後一張停 2 秒
concat = os.path.join(FRAMES, 'list.txt')
with open(concat, 'w') as f:
    for (path, t), nxt in zip(frames, frames[1:] + [(None, frames[-1][1] + 2)]):
        f.write(f"file '{path}'\nduration {max(nxt[1] - t, 0.05):.3f}\n")
    f.write(f"file '{frames[-1][0]}'\n")

# 照片 → GIF：每秒 8 張、寬 960，先產生調色盤讓顏色比較乾淨
palette = os.path.join(FRAMES, 'palette.png')
filters = 'fps=8,scale=960:-1:flags=lanczos'
src = ['-f', 'concat', '-safe', '0', '-i', concat]
subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', *src, '-vf', f'{filters},palettegen', palette], check=True)
subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', *src, '-i', palette,
                '-lavfi', f'{filters}[x];[x][1:v]paletteuse', OUT], check=True)
print(f'已產生 {OUT}（{len(frames)} 張照片，{os.path.getsize(OUT) // 1024} KB）')
sys.exit(0)
