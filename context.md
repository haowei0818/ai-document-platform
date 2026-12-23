# context.md — 術語表與已確定事項

## 術語表（Ubiquitous Language）

| 術語 | 定義 | 程式碼中的對應名稱 |
|---|---|---|
| 文件（Document） | 使用者上傳的一份 `.txt` / `.pdf` / `.docx` 檔案與它的中繼資料 | `documents.models.Document` |
| 處理狀態（status） | 文件目前能不能拿來問答：`pending` 處理中、`ready` 可問答、`failed` 處理失敗 | `Document.Status` |
| 段落（chunk） | 文件切出來、存進 Chroma 的一小段文字與它的向量 | `rag_utils.chunk_text`、Chroma `documents` collection |
| 重新處理（reprocess） | 把一份文件重新走一次「清舊段落 → 切段 → 向量化」流程 | `POST /api/documents/<id>/reprocess/`、`rag_utils.process_document` |
| 問答（ask） | 針對自己所有 `ready` 文件的自然語言提問，回傳答案與來源 | `POST /api/documents/ask/`、`DocumentAskView` |
| 來源（sources） | 回答裡有引用的文件清單（`document_id`、`title`）；辨認不出引用時，列出全部檢索到的文件 | `documents.answer_format.cited_sources` |
| LLM Service | 所有 AI 呼叫（embed / generate）的唯一入口 | `documents.llm_service.LLMService` |
| LLM 後端（LLM backend） | LLM Service 背後實際接的服務：`gemini`（預設，真的呼叫 Gemini）或 `fake`（展示模式） | `settings.LLM_BACKEND` |
| 展示模式（demo mode） | `LLM_BACKEND=fake`：不需要 API key、不打網路，用固定規則產生向量與回答，讓人不花錢就能操作整個介面 | `documents.fake_gemini.FakeGeminiClient` |
| DATABASE_URL | 一個字串描述要連哪個資料庫；沒設定時用 SQLite | `config.database.database_config` |
| 背景工作（task） | 把「處理文件」排進佇列，由 worker 執行；API 只負責收件 | `documents.tasks.process_document_task`、`enqueue_processing` |
| worker | 執行背景工作的 process | `python manage.py db_worker`（docker compose 的 `worker`） |
| 提問頻率限制（throttle） | 每位使用者每分鐘可以提問的次數 | `documents.views.AskRateThrottle`、`ASK_RATE_LIMIT` |
| 命中率 / MRR | RAG 評估指標：前 k 個段落有沒有正確段落 / 正確段落排多前面 | `documents.rag_eval`、`manage.py evaluate_rag` |
| 操作介面（web UI） | Django 直接提供的單頁網頁，呼叫既有 REST API 完成所有操作 | `frontend` app，網址 `/` |
| 共用快取（shared cache） | 多個 gunicorn process 共用的計數存放處，讓頻率限制算得準 | `DJANGO_CACHE=database`、`config.cache.cache_config` |
| 登入次數限制 | 同一個 IP 每分鐘可以登入的次數，防止暴力猜密碼 | `accounts.views.LoginRateThrottle`、`LOGIN_RATE_LIMIT` |
| 健康檢查（healthz） | 給 Docker 確認服務活著、資料庫連得上的網址 | `GET /healthz`、`config.health.healthz` |
| 自動重試（retry） | AI 服務暫時不能用時，背景工作隔 30、120 秒再試，最多 3 次 | `documents.tasks.MAX_ATTEMPTS`、`RETRY_DELAYS_SECONDS` |
| 串流回答（streaming） | 回答產生一段就送一段（SSE），介面邊收邊顯示 | `POST /api/documents/ask/stream/`、`DocumentAskStreamView`、`LLMService.generate_stream` |
| 文件依據 | 回答的第一部分：只寫文件裡有的事實，並附來源 | `documents.prompts.FACTS_HEADING` |
| AI 補充 | 回答的第二部分：AI 的推論、比較、建議，標題寫明不是文件內容 | `documents.prompts.EXTRA_HEADING` |
| 時間上限（timeout） | 一次 AI 呼叫最多等幾秒（含重試），超過就中斷 | `LLM_TIMEOUT_SECONDS`、`LLMTimeoutError` |
| 檢索方式（retrieval mode） | `vector` 只看向量相似度；`hybrid` 再加關鍵字排名，用 RRF 合併 | `settings.RETRIEVAL_MODE`、`documents.hybrid.rerank` |

## 已確定事項（2026-12-19 對焦）

1. 操作介面由 Django 直接提供（template + 原生 JS/CSS），不引入 Node、打包工具或雲端部署，維持零成本。
2. 介面只呼叫既有的公開 API，不為介面另開私有 API；唯一新增的 API 是 token 續期 `POST /api/accounts/token/refresh/`。
3. 展示模式只換掉「Gemini client」這一層，重試、log、錯誤分類全部照常運作，不變條件 2（所有 LLM 呼叫都經過 LLM Service）仍然成立。
4. 展示模式的向量維度和 Gemini 不同，所以使用獨立的 Chroma 資料夾（`chroma_db_demo/`），兩種模式不會互相污染。
5. 上傳不支援的副檔名改成直接回 `400`（原本是收下後變 `failed`）；副檔名判斷不分大小寫。
6. 註冊套用 Django 的密碼強度檢查（`AUTH_PASSWORD_VALIDATORS`）。
7. 文件列表依上傳時間新到舊排序。
8. `SECRET_KEY`、`DEBUG`、`ALLOWED_HOSTS`、`LLM_BACKEND` 改讀環境變數（`.env`），沒設定時沿用原本的開發預設值。

## 已確定事項（2026-12-20 升級：CI + Docker）

9. CI 用 GitHub Actions，測試在 SQLite 和 PostgreSQL 各跑一次；預設測試不需要任何 secret。
10. 資料庫用 `DATABASE_URL` 切換，不加 `dj-database-url` 套件，自己寫一個小函式並寫測試。
11. Docker 只開 1 個 gunicorn worker（多執行緒），因為 Chroma 本機資料庫不適合多個 process 同時寫入。
12. docker compose 預設是展示模式，clone 下來不需要任何設定就能啟動。

## 已確定事項（2026-12-20 升級：API 文件、背景處理、API 保護、RAG 評估）

13. 背景處理用 Django 6 內建 Tasks + `django-tasks-db`（佇列存在資料庫），不引入 Redis；預設 `immediate`，行為和以前一樣。
14. 上傳與重新處理改為「標記 pending、清舊段落、排進佇列」；處理結果用 `update` 寫回，文件在處理途中被刪時不會被救回，並清掉剛寫入的段落（維持不變條件 1）。
15. Docker 裡的 Chroma 改成獨立 server（web 和 worker 共用）；同一個 server 上，展示模式和 Gemini 用不同的 collection。
16. **API 行為變更**：文件列表改成分頁格式 `{count, next, previous, results}`；新增 `GET /api/documents/<id>/`；提問超過頻率回 `429`；超過大小上限回 `400`。
17. RAG 評估只量檢索（命中率、MRR），評估用記憶體 Chroma，不動正式向量資料庫。

## 已確定事項（2026-12-20 第三輪：小修正、重試、串流、混合檢索）

18. Docker 用資料庫快取（`DJANGO_CACHE=database`）讓頻率限制跨 process 共用，不引入 Redis；沒設定時維持記憶體快取。
19. 自動重試只在 `database` 背景模式生效（`immediate` 不能延後執行），只重試「AI 服務暫時不能用」，其他錯誤直接 `failed`。
20. 串流是新增的 `ask/stream/`，原本的 `ask/` 不變；串流開始前出錯回 `503`，開始後出錯送 `error` 事件。
21. 混合檢索預設關閉（`RETRIEVAL_MODE=vector`），等用真的 Gemini 評估後再決定預設值。

## 已確定事項（2026-12-23：正式環境的 SECRET_KEY）

22. `DJANGO_DEBUG=false` 時沒設定 `DJANGO_SECRET_KEY`（或設成 repo 裡公開的開發用 key）就啟動失敗（`ImproperlyConfigured`）；`DEBUG` 開著時照舊用開發用 key。docker compose 的預設值維持不變，clone 下來仍可直接啟動。
23. `.env.example` 是 `.env` 的範本，列出所有環境變數。

## 已確定事項（2026-12-23：更聰明的回答）

24. 回答分成「文件依據」和「AI 補充」兩部分：文件依據只能寫文件裡有的事實並附來源；AI 補充可以推論、比較、給建議，但要標明不是文件內容。取代原本「只根據文件、不准補充」的規則。
25. 每次交給 AI 的段落從 3 段增加到 8 段，混合檢索的候選從 12 段增加到 24 段。
26. 一次 AI 呼叫的總時間上限預設 60 秒（`LLM_TIMEOUT_SECONDS`，含重試）；等太久回 `503`、代碼 `llm_timeout`，串流途中則送 `error` 事件。
27. 不記得上一題（每次提問獨立）維持不變，多輪對話留到下一步再決定。

## 已確定事項（2026-12-23：標題說明與來源清單）

28. 「AI 補充」標題後面的說明由程式固定補上（`documents.answer_format`），不靠 AI 照抄；AI 已經寫了也不會重複。
29. `sources` 只列回答裡寫了「（來源：標題）」的文件；一個都比對不到時，列出全部檢索到的文件，不讓來源變成空的。
30. **API 行為變更**：`ask/stream/` 的 `sources` 事件從最前面改到文字之後、`done` 之前；欄位格式不變。
