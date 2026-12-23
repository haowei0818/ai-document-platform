# AI 文件管理平台

[![CI](https://github.com/haowei0818/ai-document-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/haowei0818/ai-document-platform/actions/workflows/ci.yml)

一個結合 Django REST API 與 AI 檢索增強生成（RAG）的文件管理系統，讓使用者上傳文件後，能用自然語言直接向 AI 提問，取得根據自己文件內容生成的答案，而不只是關鍵字搜尋。

附一個網頁操作介面，**不需要 API key 也能用展示模式直接操作**：`docker compose up --build` 一個指令就能啟動（見[用 Docker 啟動](#用-docker-啟動一個指令)）。

![操作動畫：註冊、上傳兩份文件、等狀態變成可問答、提問並看到串流回答與來源](docs/screenshots/demo.gif)

<details><summary>靜態截圖</summary>

![操作介面：左邊管理文件，右邊提問並顯示來源](docs/screenshots/workspace.png)

</details>

## 功能

- 網頁操作介面：註冊登入、拖曳上傳、狀態標籤、重新處理、刪除、提問並列出來源，手機也能用
- 展示模式（`LLM_BACKEND=fake`）：不需要 API key、不打網路，clone 下來就能操作整個流程
- 使用者註冊 / 登入（JWT 認證，套用密碼強度檢查，access token 過期時自動續期）
- 文件上傳、列表（新到舊、分頁）、刪除（支援 `.txt`、`.pdf`、`.docx`，副檔名不分大小寫，單檔上限 10 MB；其他格式或太大的檔案上傳當下就回 `400`）
- **背景處理**：上傳只負責收件（`status=pending`），由背景 worker 切段、向量化，網頁每 2 秒自動更新狀態
- **提問頻率限制**：每位使用者每分鐘 20 次（可調），超過回 `429`，保護 Gemini 免費額度；登入每個 IP 每分鐘 10 次，防止暴力猜密碼
- **串流回答**：回答產生一段就送一段（SSE），網頁邊收邊顯示，不用等整段寫完
- **背景工作自動重試**：AI 服務暫時不能用時，隔 30、120 秒自動再試，最多 3 次，不用使用者手動按重新處理
- **混合檢索（選用）**：`RETRIEVAL_MODE=hybrid` 時，向量搜尋再加關鍵字排名，用 RRF 合併；用題庫量過不比純向量差
- **健康檢查**：`/healthz` 確認服務與資料庫正常，Docker 用它判斷容器是否健康
- **API 文件**：`/api/docs/` 的 Swagger 頁面可以直接試打每支 API
- **RAG 品質評估**：用 20 題的題庫量測檢索命中率與 MRR，比較不同切段大小（見 [docs/rag-evaluation.md](docs/rag-evaluation.md)）
- 文件處理狀態（`pending` / `ready` / `failed`），處理失敗的文件可以一鍵重新處理
- 刪除文件時同步清除向量資料庫裡的段落，不會殘留在問答結果中
- 針對使用者自己上傳過的所有文件進行自然語言問答（RAG），回答分成兩部分：「文件依據」（附來源）和「AI 補充」（推論、比較、建議，標明不是文件內容），見[修改前後比較](docs/answer-quality-before-after.md)
- AI 呼叫有時間上限（預設 60 秒，含重試），等太久會自動中斷並顯示提示
- AI 服務暫時性錯誤自動重試；服務無法使用時回傳清楚的 503，不洩漏內部細節
- 每次 AI 呼叫都留下結構化 log（耗時、重試次數、token 用量），log 不含 prompt 或文件內容
- 每位使用者的文件與問答結果彼此隔離，互不可見

## 技術棧

- **後端框架**：Django 6 + Django REST Framework
- **認證**：JWT（`djangorestframework-simplejwt`）
- **AI 生成模型**：Google Gemini API（`gemini-3.6-flash`）
- **向量化模型**：Gemini Embedding（`gemini-embedding-001`）
- **向量資料庫**：Chroma（本機開發用資料夾模式；Docker 用 Chroma server，讓 web 和 worker 共用）
- **背景工作**：Django 6 內建 Tasks 框架 + `django-tasks-db`（工作佇列存在資料庫，不需要 Redis）
- **API 文件**：`drf-spectacular`（OpenAPI 3 + Swagger UI，靜態檔放本機，不依賴 CDN）
- **關聯式資料庫**：PostgreSQL（Docker）／ SQLite（本機開發，預設），用 `DATABASE_URL` 切換
- **部署形式**：Docker + docker compose、gunicorn、whitenoise（提供靜態檔）
- **文件解析**：`pypdf`（PDF）、`python-docx`（Word）
- **操作介面**：Django template + 原生 JavaScript / CSS（不需要 Node 或打包工具）
- **測試**：Django `SimpleTestCase` / DRF `APITestCase`，以假的 LLM 與記憶體模式的 Chroma 執行，不打網路、不需要 API key；介面另有 Playwright 瀏覽器驗收腳本
- **程式碼檢查**：`ruff`
- **CI**：GitHub Actions，每次 push / PR 自動跑 ruff、API 規格檢查和全部測試（SQLite、PostgreSQL 各一次），並檢查測試覆蓋率不低於 90%

## 系統架構：RAG 如何運作

1. **上傳**：使用者上傳文件，系統依副檔名讀取純文字內容
2. **切段（Chunking）**：長文件切成多個重疊段落，避免語意在切點斷裂
3. **向量化（Embedding）**：每個段落轉換成向量，連同 `user_id`／`document_id` 等中繼資料存入 Chroma
4. **問答（Retrieval + Generation）**：使用者提問時，問題同樣向量化後，在 Chroma 中依 `user_id` 篩選並檢索最相關的段落（`hybrid` 模式會先拿 24 個候選再用關鍵字重新排名），將檢索結果連同問題組成 prompt 交給 Gemini 生成答案；串流版本一邊生成一邊送回

### 整體架構圖

```mermaid
flowchart LR
    Browser["瀏覽器<br/>frontend/（原生 JS）"] -->|JWT + REST / SSE| Web
    subgraph Docker["docker compose"]
        Web["web<br/>Django + gunicorn"]
        Worker["worker<br/>db_worker"]
        DB[("PostgreSQL<br/>使用者、文件、工作佇列、快取")]
        Chroma[("Chroma server<br/>段落向量")]
    end
    Web -->|排進佇列| DB
    Worker -->|取出工作| DB
    Web -->|檢索| Chroma
    Worker -->|寫入段落| Chroma
    Web -->|LLM Service| Gemini["Gemini API<br/>（或展示模式 fake）"]
    Worker -->|LLM Service| Gemini
```

### 一次提問的流程

```mermaid
sequenceDiagram
    participant U as 瀏覽器
    participant V as ask/stream/
    participant L as LLM Service
    participant C as Chroma
    U->>V: POST 問題（JWT）
    V->>L: embed(問題)
    V->>C: 只查自己的段落（user_id）
    C-->>V: 前 8 個段落（hybrid：24 個候選 → 重新排名）
    V->>L: generate_stream(prompt)
    loop 每一段文字
        V-->>U: event: delta
    end
    V-->>U: event: sources（回答引用到的文件）
    V-->>U: event: done
```

### 分層設計

```
frontend/（網頁）── 只呼叫下面的公開 API，不另開私有 API
views.py（API：收件、查詢、提問）
  ├─ tasks.py       背景工作：把「處理文件」排進佇列，由 worker 執行
  ├─ rag_utils.py   文件處理流程、所有向量的寫入與刪除（以 document_id 為單位）
  └─ llm_service.py LLM Service：所有 AI 呼叫的唯一入口
                      ├─ embed()     文字 → 向量
                      ├─ generate()  prompt → 回答
                      └─ client      依 LLM_BACKEND 決定：gemini（真的 Gemini）或 fake（fake_gemini.py，展示模式）
```

- 只有 `llm_service.py` 會 import Gemini SDK，其他模組都透過它呼叫 AI，方便替換模型、集中處理錯誤，也讓測試可以整個換成假的 LLM
- Gemini client 與 sleep 函式都可以注入（dependency injection），測試不需要真的連線或等待
- 展示模式只換掉最底層的 client，重試、錯誤分類、呼叫 log 都照常運作；它的向量（256 維）和 Gemini（3072 維）不同，所以存在獨立的 `chroma_db_demo/`，兩種模式不會互相污染

### 文件處理狀態

```
上傳 / 重新處理（API）→ pending、先清除舊段落 → 排進佇列 → 立刻回應
背景 worker                              → 切段、向量化
                                             ├─ 成功 → ready
                                             ├─ 失敗 → 清除寫到一半的段落 → failed
                                             └─ 處理途中文件被刪 → 清除剛寫入的段落，不留殘餘
```

- 背景工作由 `TASKS_BACKEND` 決定：`immediate`（預設，在同一個請求裡處理完，回應就是 `ready` / `failed`，本機開發和測試用）或 `database`（存進資料庫，由 `python manage.py db_worker` 處理，Docker 用）
- `database` 模式下，處理時遇到「AI 服務暫時不能用」，文件會維持 `pending`，工作隔 30 秒、120 秒自動再排一次；第 3 次還是失敗才變 `failed`。其他錯誤（例如檔案讀不出來）直接 `failed`，不浪費重試

- 向量資料庫裡只會有 `ready` 文件的段落，所以問答不需要另外判斷狀態
- 「先清除舊段落再重建」讓重新處理具有冪等性：同一份文件處理幾次，段落數量都一樣
- `status` 是唯讀欄位，使用者上傳時夾帶也不會被寫入

### 錯誤處理策略

LLM Service 會先把錯誤分類，再決定要不要重試（最多 3 次，指數退避 1、2、4 秒）：

| 錯誤 | 處理 |
|---|---|
| Gemini 5xx、429 每分鐘流量限制、逾時、連線錯誤 | 暫時性，重試 |
| 429 每日額度用完（`quotaId` 含 `PerDay`）、其他 4xx、其他網路錯誤 | 持續性，不重試 |

沒有設定 `GEMINI_API_KEY` 也視為服務無法使用（不重試，log 會提示要設定 key 或改用展示模式）。

每次 AI 呼叫有總時間上限 `LLM_TIMEOUT_SECONDS`（含重試與等待）。Gemini SDK 預設沒有逾時，對方卡住時會一直等下去；現在每次都會把剩餘時間交給 SDK，剩不到 10 秒就不再重試，串流回答的總時間也會檢查。

重試用完、時間用完或遇到持續性錯誤時，一律丟出自訂的 `LLMUnavailableError`（等太久是它的子類別 `LLMTimeoutError`），呼叫端看不到 SDK 的原生例外。各 API 的處理方式：

| 情境 | 回應 |
|---|---|
| 上傳 / 重新處理時 LLM 失敗 | `200` / `201`，文件 `status` 為 `failed`（文件已收件，只是處理失敗，可以之後重新處理） |
| 問答時 LLM 失敗 | `503`：`{"code": "llm_unavailable", "detail": "AI 服務暫時無法使用，請稍後再試。"}` |
| 問答時等太久 | `503`：`{"code": "llm_timeout", "detail": "AI 回答等太久，已自動中斷，請稍後再試一次。"}` |

錯誤細節只寫進 log，log 與 API 回應都不包含 prompt、文件內容或內部錯誤訊息。

### LLM 呼叫 log

每次 `embed` / `generate` 都會寫一筆結構化 log（一次呼叫一筆，重試次數記在 `retries`）：

```
INFO:documents.llm_service:llm_call operation=generate model=gemini-3.6-flash duration_ms=850 success=True retries=0 tokens=1234
```

| 欄位 | 說明 |
|---|---|
| `operation` | `embed` 或 `generate` |
| `model` | 模型名稱 |
| `duration_ms` | 耗時（毫秒，包含重試等待時間） |
| `success` | 成功或失敗；成功為 `INFO`，失敗為 `WARNING` |
| `retries` | 重試次數 |
| `tokens` | token 用量；Gemini 沒有回傳時為 `None`（embed 的回應沒有這個欄位） |

同一包欄位也放在 log 紀錄的 `extra={'llm': ...}`，方便程式讀取或之後轉成 JSON。

## API 清單

| 方法 | 路徑 | 說明 | 需要登入 |
|---|---|---|---|
| POST | `/api/accounts/register/` | 註冊 | 否 |
| POST | `/api/accounts/login/` | 登入，取得 JWT token | 否 |
| POST | `/api/accounts/token/refresh/` | 用 refresh token 換新的 access token | 否 |
| GET | `/api/accounts/me/` | 取得目前使用者資訊 | 是 |
| POST | `/api/documents/upload/` | 上傳文件 | 是 |
| GET | `/api/documents/` | 列出自己的文件（分頁：`?page=`、`?page_size=`，最多 100） | 是 |
| GET | `/api/documents/<id>/` | 查詢自己的一份文件（介面用來追蹤處理狀態） | 是 |
| DELETE | `/api/documents/<id>/` | 刪除自己的文件（同步清除向量） | 是 |
| POST | `/api/documents/<id>/reprocess/` | 重新處理自己的文件 | 是 |
| POST | `/api/documents/ask/` | 針對自己的文件提問（每分鐘 20 次，超過回 `429`） | 是 |
| POST | `/api/documents/ask/stream/` | 同上，但用 SSE 串流回傳（和 `ask/` 共用次數限制） | 是 |
| GET | `/healthz` | 健康檢查：資料庫連得上回 `200`，連不上回 `503` | 否 |

上傳、列表、重新處理的回應都會包含文件的 `status`。操作別人的文件一律回 `404`，不透露文件是否存在。
網頁操作介面在 `/`，可互動的 API 文件在 `/api/docs/`（OpenAPI 規格檔在 `/api/schema/`）。

列表的回應格式：`{"count": 25, "next": "...?page=2", "previous": null, "results": [...]}`。

串流提問的回應是 `text/event-stream`，依序送出這些事件：

```
event: delta
data: {"text": "公司位於台北市"}

event: sources
data: {"sources": [{"document_id": 9, "title": "公司資訊"}]}

event: done
data: {}
```

串流開始前 AI 服務就失敗，直接回 `503`（和 `ask/` 一樣）；串流途中失敗，送出 `event: error`（不會再有 `sources` 和 `done`），介面會顯示「回答中斷」。

`sources` 只列出回答裡寫了「（來源：標題）」的文件，要等回答寫完才知道，所以排在文字後面；回答沒有寫出能辨認的來源時，列出全部檢索到的文件。`ask/` 的 `sources` 規則相同。

## 用 Docker 啟動（一個指令）

```bash
docker compose up --build
```

打開 <http://localhost:8000/>（API 文件在 <http://localhost:8000/api/docs/>）。會啟動這些容器：

| 容器 | 內容 |
|---|---|
| `db` | PostgreSQL 16：使用者、文件資料、背景工作佇列（`postgres_data` volume） |
| `chroma` | Chroma 向量資料庫 server，web 和 worker 共用（`chroma_data` volume） |
| `migrate` | 先套用資料庫遷移，做完就結束，避免 web 和 worker 同時遷移 |
| `web` | Django + gunicorn（2 個 process × 4 個執行緒）：網頁與 API |
| `worker` | 背景工作：切段、向量化；上傳的檔案和 web 共用 `media_data` volume |

預設是展示模式。要接真的 Gemini，在專案根目錄的 `.env` 加上 `LLM_BACKEND=gemini` 和 `GEMINI_API_KEY=你的Key`，再重新 `docker compose up`。`docker compose down` 不會刪資料；加上 `-v` 才會連 volume 一起刪掉。

## 三步驟試用（不需要 API key、不需要 Docker）

```bash
pip install -r requirements.txt
python manage.py migrate
LLM_BACKEND=fake python manage.py runserver
```

打開 <http://127.0.0.1:8000/>，註冊一個帳號就能上傳、提問。展示模式的回答會直接引用最相關的段落，並在畫面右上角標示「展示模式」；換成真的 Gemini 只要拿掉 `LLM_BACKEND=fake` 並設定 API key。

| 登入 | 手機版 | AI 服務無法使用時 |
|---|---|---|
| ![登入畫面](docs/screenshots/login.png) | ![手機版](docs/screenshots/mobile.png) | ![顯示 503 訊息](docs/screenshots/llm-unavailable.png) |

## 本機執行方式

```bash
git clone https://github.com/haowei0818/ai-document-platform.git
cd ai-document-platform
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### 只跑測試（不需要 API key）

```bash
python manage.py test
```

### 啟動伺服器（需要 Gemini API key）

```bash
# 在專案根目錄建立 .env（.env.example 是範本），填入自己的 Gemini API Key
cp .env.example .env
# 打開 .env，把 LLM_BACKEND 改成 gemini，GEMINI_API_KEY= 後面填入你的 Key

python manage.py migrate
python manage.py runserver
```

### 環境變數（都寫在 `.env`，範本是 `.env.example`）

| 變數 | 預設 | 說明 |
|---|---|---|
| `GEMINI_API_KEY` | 無 | Gemini API key；`LLM_BACKEND=gemini` 時需要 |
| `DATABASE_URL` | 空（用 `db.sqlite3`） | 例如 `postgres://app:密碼@localhost:5432/docqa` |
| `MEDIA_ROOT` | `media/` | 上傳檔案的存放位置 |
| `LLM_BACKEND` | `gemini` | `fake` 為展示模式 |
| `LLM_TIMEOUT_SECONDS` | `60` | 一次 AI 呼叫最多等幾秒（含重試），超過就中斷；最少 10 |
| `CHROMA_PATH` | `chroma_db/`（展示模式為 `chroma_db_demo/`） | 向量資料庫位置（本機資料夾模式） |
| `CHROMA_HOST` / `CHROMA_PORT` | 空 / `8000` | 有設定 `CHROMA_HOST` 就連到 Chroma server（Docker 用） |
| `TASKS_BACKEND` | `immediate` | `database` 時由 `python manage.py db_worker` 背景處理 |
| `ASK_RATE_LIMIT` | `20/min` | 每位使用者的提問頻率上限 |
| `LOGIN_RATE_LIMIT` | `10/min` | 每個 IP 的登入次數上限 |
| `DJANGO_CACHE` | 空（記憶體快取） | `database` 時改用資料庫快取，多個 process 共用頻率限制的計數（需要先 `python manage.py createcachetable`，Docker 會自動做） |
| `RETRIEVAL_MODE` | `vector` | `hybrid` 時加上關鍵字排名（見 [docs/rag-evaluation.md](docs/rag-evaluation.md)） |
| `MAX_UPLOAD_SIZE_MB` | `10` | 上傳檔案大小上限 |
| `DJANGO_SECRET_KEY` | 開發用的 key（只在 `DJANGO_DEBUG=true` 時） | `DJANGO_DEBUG=false` 時沒設定就**啟動失敗**，不會默默用公開的開發用 key |
| `DJANGO_DEBUG` | `true` | 設成 `false` 時靜態檔由 whitenoise 提供，需要先 `collectstatic`（Docker 會自動做） |
| `DJANGO_ALLOWED_HOSTS` | 空（DEBUG 時允許 localhost） | 以逗號分隔，例如 `localhost,127.0.0.1` |

## 實際操作範例

以下是在本機實際執行的結果（`<token>` 為登入取得的 JWT）。流程中刻意用錯誤的 API key 啟動伺服器，展示 AI 服務失敗時的行為，再換回正確的 key 重新處理。

**1. 註冊、登入**

```bash
curl -X POST http://127.0.0.1:8000/api/accounts/register/ \
  -H 'Content-Type: application/json' \
  -d '{"username":"demo_user","email":"demo@example.com","password":"DemoPass123!"}'
# {"username":"demo_user","email":"demo@example.com"}

curl -X POST http://127.0.0.1:8000/api/accounts/login/ \
  -H 'Content-Type: application/json' \
  -d '{"username":"demo_user","password":"DemoPass123!"}'
# {"refresh":"...","access":"<token>"}
```

**2. AI 服務失敗時上傳：文件仍然收下，狀態為 `failed`**

```bash
curl -X POST http://127.0.0.1:8000/api/documents/upload/ \
  -H 'Authorization: Bearer <token>' \
  -F 'title=公司資訊' -F 'file=@company.txt'
# HTTP 201
# {"id":9,"title":"公司資訊","file":"http://127.0.0.1:8000/media/uploads/company.txt","uploaded_at":"2026-11-13T15:18:03.873393Z","status":"failed"}
```

**3. AI 服務失敗時問答：回 `503`，不洩漏內部錯誤**

```bash
curl -X POST http://127.0.0.1:8000/api/documents/ask/ \
  -H 'Authorization: Bearer <token>' \
  -H 'Content-Type: application/json' \
  -d '{"question":"公司在哪裡？"}'
# HTTP 503
# {"code":"llm_unavailable","detail":"AI 服務暫時無法使用，請稍後再試。"}
```

此時伺服器 log（只記錄欄位，不含問題、文件內容或 API key）：

```
llm_call operation=embed model=gemini-embedding-001 duration_ms=62 success=False retries=0 tokens=None
ask failed: llm unavailable, user_id=5
```

Gemini 對錯誤的 API key 回 `400 INVALID_ARGUMENT`，被判斷為持續性錯誤，所以沒有重試（`retries=0`）。

**4. 換回正確的 key，重新處理：變成 `ready`**

```bash
curl -X POST http://127.0.0.1:8000/api/documents/9/reprocess/ \
  -H 'Authorization: Bearer <token>'
# HTTP 200
# {"id":9,"title":"公司資訊","file":"http://127.0.0.1:8000/media/uploads/company.txt","uploaded_at":"2026-11-13T15:18:03.873393Z","status":"ready"}
```

**5. 問答**

```bash
curl -X POST http://127.0.0.1:8000/api/documents/ask/ \
  -H 'Authorization: Bearer <token>' \
  -H 'Content-Type: application/json' \
  -d '{"question":"公司在哪裡？"}'
# HTTP 200
# {"answer":"公司位於台北市信義區松仁路100號。","sources":[{"document_id":9,"title":"公司資訊"}]}
```

**6. 刪除文件後再問：向量同步清除，問不到了**

```bash
curl -X DELETE http://127.0.0.1:8000/api/documents/9/ \
  -H 'Authorization: Bearer <token>'
# HTTP 204

curl -X POST http://127.0.0.1:8000/api/documents/ask/ \
  -H 'Authorization: Bearer <token>' \
  -H 'Content-Type: application/json' \
  -d '{"question":"公司在哪裡？"}'
# HTTP 200
# {"answer":"目前找不到相關的文件內容，請確認是否已上傳相關文件。","sources":[]}
```

## 測試

測試分成兩種：

| 種類 | 指令 | 需要 API key | 打網路 |
|---|---|---|---|
| 一般測試（預設） | `python manage.py test` | 否 | 否 |
| 真實 Gemini 整合測試 | `RUN_LLM_INTEGRATION=1 python manage.py test documents.test_integration` | 是 | 是（單次 2 個請求） |

### 一般測試

**不需要 API key、不打網路**：測試會把 LLM 換成假的實作，Chroma 改用記憶體模式，上傳檔案存到暫存資料夾，跑完不留任何檔案。

目前共 190 個自動化測試，預設執行 188 個，2 個整合測試會顯示為已跳過（`OK (skipped=2)`），測試覆蓋率 99%。CI 會在 SQLite 和 PostgreSQL 各跑一次：

| 模組 | 數量 | 涵蓋內容 |
|---|---|---|
| 帳號（`accounts/tests.py`） | 12 | 註冊、登入、取得使用者資訊、密碼強度檢查、token 續期 |
| 登入次數限制（`accounts/test_login_throttle.py`） | 3 | 超過回 429、每個 IP 分開算、預設值 |
| 文件（`documents/tests.py`） | 33 | 上傳、列表（新到舊）、刪除、問答、處理狀態、重新處理、503 錯誤處理、不支援的格式回 400、副檔名不分大小寫，以及未登入、跨使用者隔離、不殘留向量、不洩漏內部細節 |
| LLM Service（`documents/test_llm_service.py`） | 14 | 錯誤分類與重試（暫時性錯誤重試後成功、重試用完、持續性錯誤不重試、429 每日額度、逾時與連線錯誤、沒有 API key），以及呼叫 log（欄位完整、失敗記重試次數、沒有 token 用量、不含 prompt），以及在測試環境以外 INFO log 真的會印出來 |
| AI 時間上限（`documents/test_llm_timeout.py`） | 10 | 每種呼叫都帶逾時、重試只用剩餘時間、剩太少就不重試、拖太久的串流會中斷、用真的 SDK 連到不回應的本機伺服器確認有效、API 回 503 `llm_timeout` 且不洩漏細節 |
| 提示詞（`documents/test_prompts.py`） | 5 | 分成「文件依據」和「AI 補充」、依據要附來源、補充可以推論與建議、每段標上文件標題、展示模式也是兩部分 |
| 展示模式（`documents/test_demo_backend.py`） | 7 | 向量固定長度且可重現、相關文字比無關文字更接近、回答引用文件並標示展示模式、照常寫 log、設定錯誤會報錯，以及不 patch 任何東西的上傳 → 問答完整流程 |
| 自動重試（`documents/test_task_retry.py`） | 5 | AI 暫時不能用時維持 pending 並延後再排、間隔越來越長、最後一次才變 failed、其他錯誤不重試、不能延後執行時直接 failed |
| 背景處理（`documents/test_background.py`） | 7 | 上傳 / 重新處理只排進佇列並回 `pending`、worker 執行後變 `ready`、排隊期間文件被刪、處理途中文件被刪不留段落、查詢單一文件與跨使用者 404 |
| API 保護（`documents/test_api_limits.py`） | 8 | 提問頻率限制（超過回 429、每位使用者分開計算、預設值）、檔案大小上限、列表分頁與每頁上限 |
| 回答整理（`documents/test_answer_format.py`） | 16 | 「AI 補充」的說明由程式補上且不重複、串流怎麼切結果都一樣、來源只列有引用的文件、比對不到時全部列出、兩個提問 API 都套用 |
| 串流回答（`documents/test_streaming.py`） | 14 | 事件順序（delta → sources → done）、沒有文件時的回答、開始前失敗回 503、途中失敗送 error 事件且不洩漏細節、需要登入、空白問題、和 `ask/` 共用次數限制、不會串出別人的文件、`generate_stream` 的重試與錯誤轉換、展示模式也能串流 |
| 混合檢索（`documents/test_hybrid.py`） | 11 | 關鍵字越多分數越高、少見詞權重較高、關鍵字命中的段落往前排、最多回 top-k 個、預設是 vector、vector 拿 8 個、hybrid 會多拿候選但只回 8 個、評估指令同時比較兩種方式 |
| 檔案解析（`documents/test_extract_text.py`） | 5 | `.txt`、`.pdf`、`.docx` 讀出文字、副檔名大寫、不支援的格式報錯 |
| Chroma 連線（`documents/test_chroma_client.py`） | 2 | 沒有 `CHROMA_HOST` 用本機資料夾、有就連 Chroma server |
| RAG 評估（`documents/test_rag_eval.py`） | 7 | 命中排名、必須來自正確文件、答案被切成兩半算沒找到、命中率與 MRR 計算、`evaluate_rag` 指令、預設 top-k 和問答 API 一致 |
| API 文件（`config/test_api_docs.py`） | 4 | 所有公開 API 都在規格裡、提問的請求與 200 / 503 回應、JWT 認證方式、Swagger 頁面不依賴 CDN |
| 快取與健康檢查（`config/test_cache.py`、`config/test_health.py`） | 6 | 預設記憶體快取、`DJANGO_CACHE=database`、不支援的值報錯；`/healthz` 正常回 200、資料庫壞掉回 503 且不洩漏細節、不需要登入 |
| SECRET_KEY（`config/test_secret_key.py`） | 5 | 有設定就用、開發模式用開發用 key、正式環境沒設定或空白或用公開的開發用 key 就啟動失敗 |
| 資料庫設定（`config/test_database.py`） | 8 | `DATABASE_URL` 沒設定時用 SQLite、解析 PostgreSQL 網址（含預設埠號、密碼特殊字元）、SQLite 絕對與相對路徑、不支援的資料庫會報錯 |
| 操作介面（`frontend/tests.py`） | 6 | 首頁不需登入、載入 JS/CSS、API 位置、靜態檔存在、展示模式標籤顯示與隱藏 |
| 整合測試（`documents/test_integration.py`） | 2 | 預設跳過；真的呼叫 Gemini，確認 `embed` 回傳 3072 維向量、`generate` 回傳文字且有 token 用量 |

程式碼檢查與 API 規格檢查：

```bash
ruff check .
python manage.py spectacular --validate --fail-on-warn --file /tmp/schema.yml
coverage run manage.py test && coverage report   # 低於 90% 會失敗
```

在本機用 PostgreSQL 跑測試（需要一個可以建立資料庫的帳號）：

```bash
DATABASE_URL=postgres://app:app@localhost:5432/docqa python manage.py test
```

### 瀏覽器驗收（選用）

`scripts/ui_smoke_test.py` 用 Playwright 開真的瀏覽器，把介面從註冊到刪除完整操作一遍（26 項檢查，包含 Swagger 頁面與串流提問），包含弱密碼提示、擋掉不支援的格式、提問與來源、兩段式刪除確認、token 自動續期、手機版，以及沒有 API key 時上傳變「處理失敗」、提問顯示 503 訊息。使用方式寫在腳本開頭。

開發時採用 TDD（先寫測試、確認紅燈、再實作），一跑就通過的測試會用「暫時改壞程式、確認測試變紅」的方式驗證它真的有效。

README 的操作動畫用 `scripts/record_demo.py` 產生（展示模式，用截圖拼成 GIF，需要 ffmpeg）。

### 真實 Gemini 整合測試

用來偶爾確認 mock 和現實沒有脫節（例如 Gemini 改了回傳格式或模型下架）。預設跳過，需要 `.env` 裡有 `GEMINI_API_KEY`：

```bash
RUN_LLM_INTEGRATION=1 python manage.py test documents.test_integration
```

整合測試內關閉重試，單次執行固定只會用到 2 個請求（embed 1 次、generate 1 次），不會大量消耗免費額度。

## 已知限制

- AI 回答偶爾會出現「幻覺」：「文件依據」與「AI 補充」是用 prompt 要求 AI 分開寫，程式只固定標題的說明、整理來源清單，不會逐句核對，重要資訊請對照原文
- Gemini 免費額度很小（2026-12-23 實測 `gemini-3.6-flash` 每分鐘 5 次、每天 20 次，自動重試也算在內），超過會收到 503
- `.pdf`/`.docx` 的解析仰賴第三方套件（`pypdf`、`python-docx`），排版複雜的檔案抽取效果可能受影響
- 自動重試只在 `TASKS_BACKEND=database` 生效；`immediate` 模式失敗就是 `failed`，需要使用者按「重新處理」
- 沒設定 `DJANGO_CACHE=database` 時，頻率限制的計數存在各個 process 自己的記憶體，多個 process 會各算各的（Docker 已預設共用）
- 混合檢索的效果只在展示模式量過，預設仍是純向量
- RAG 評估目前只有展示模式的基準線，題庫也偏小；正式的切段大小要用 Gemini 跑過再決定
- 展示模式的向量只是字詞重疊的統計，不懂語意；回答是直接引用段落，不是 AI 生成，只適合展示流程
- 網頁把 JWT 存在 `localStorage`，適合作品集與內部工具；若要公開上線，建議改用 HttpOnly cookie
- 429 錯誤的 `quotaId` 格式是參考 Google AI 開發者論壇的社群回報，並非官方文件

## 關於作者

許豪椲｜非本科系轉職 Python 後端工程師，這個專案是自學過程中，從零開始設計並實作的完整後端系統。
