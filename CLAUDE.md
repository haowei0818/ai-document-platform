# CLAUDE.md — AI 文件管理平台

## 專案是什麼
Django REST API + RAG（Gemini + Chroma）文件問答平台，是轉職 Python 後端工程師的作品集。
方向：程式碼品質、測試完整度、README。**不做雲端部署。全程零成本**（只用 Gemini 免費額度，不引入付費服務）。
本機可以用 `docker compose up --build` 啟動整套服務（Django + gunicorn + PostgreSQL）；CI 用 GitHub Actions（免費），設定在 `.github/workflows/ci.yml`。
前端只有 `frontend/` 這個 Django 直接提供的單頁操作介面（template + 原生 JS/CSS），不引入 Node 或打包工具；介面只呼叫既有的公開 API。
術語表與已確定事項在 `context.md`。

## 目前進度
- LLM 整合層工程化 T0 → T9（`docs/tickets-llm-hardening.md`）：✅ 已完成
- 網頁介面、展示模式、CI、Docker / PostgreSQL、API 文件、背景處理、API 保護、RAG 評估：✅ 已完成（PR #12～#14）
- 還沒做：用真的 Gemini 跑 `evaluate_rag` 並更新 `docs/rag-evaluation.md`；是否部署到雲端尚未決定

## 開發原則
- 每項改動都照 TDD：先寫測試 → 實際執行確認紅燈 → 寫程式 → 執行確認綠燈 → 必要時重構再跑一次
- 只做該項範圍，不順手擴張
- 不能編造一定會通過的假測試；回報實際執行結果
- `docs/tickets-llm-hardening.md` 開頭的「跨卡共用的不變條件」每次改動後都必須成立
- 對已經存在、一跑就綠的程式補測試時，要暫時改壞程式確認測試會變紅

## 開發環境
- 家裡電腦：Windows + WSL2（Ubuntu）+ VS Code Remote-WSL，專案在 `~/projects/ai_document_platform`
- 開始前：`cd ~/projects/ai_document_platform && source venv/bin/activate`，確認提示字元有 `(venv)`
- 驗證指令（每次改完都要全過）：`ruff check . && python manage.py check && python manage.py makemigrations --check --dry-run && python manage.py spectacular --validate --fail-on-warn --file /tmp/schema.yml && coverage run manage.py test && coverage report`（覆蓋率低於 90% 會失敗）
- 改到資料庫相關程式時，另外用 PostgreSQL 跑一次：`DATABASE_URL=postgres://app:app@localhost:5432/docqa python manage.py test`
- 改到 RAG 切段或檢索時：`LLM_BACKEND=fake python manage.py evaluate_rag`，結果記到 `docs/rag-evaluation.md`
- 改到 Dockerfile / docker-compose.yml 時：`docker compose up --build` 後打開 http://localhost:8000/ 實際操作
- 介面有改動時，另外跑瀏覽器驗收：見 `scripts/ui_smoke_test.py` 開頭說明
- 不需要 API key 的展示模式：`LLM_BACKEND=fake python manage.py runserver`
- 注意：專案內的 `learning-notes/` 子資料夾，跟獨立的 `~/projects/learning-notes/`（learning-journal repo）同名但不是同一個，用 `git remote -v` 確認

## 帶領方式（我是自學轉職、非本科系，英文不太好）
1. 先講設計思考和概念，再給程式碼
2. 程式碼拆成小塊，每一塊先解釋在做什麼，等我確認後再繼續；不要一次改完整個檔案
3. 英文專有名詞第一次出現時附中文解釋，多用比喻
4. 遇到錯誤：先教我讀懂錯誤訊息、問我覺得代表什麼，引導我推理，不要直接給答案
5. 我自己寫的程式碼不要直接否定，用提問幫我找出問題
6. 一次只問一個問題
7. 每一步做完，告訴我接下來做什麼、目前在整體進度的哪裡

## Git 規則
- push 前一律先跑 `git status`，確認沒有 `db.sqlite3`、`venv/`、`chroma_db*/`（含 `chroma_db_demo/`）、`.env`、`media/`、`staticfiles/`
- 每張任務卡完成、測試全綠後再 commit，commit 訊息說明這次改了什麼
- 完成一張卡並 push 後，幫我整理一份學習筆記（今天完成的事 + 程式碼、核心概念、待釐清問題、下一步）
