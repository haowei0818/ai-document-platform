/* 文件問答室：操作介面的前端程式（原生 JavaScript，不需要打包工具）
 *
 * 整體分成 4 塊：
 *   1. api      — 呼叫後端 REST API；自動帶 JWT，access token 過期時用 refresh token 換新的再重送一次
 *   2. 登入/註冊 — 成功後把 token 存在 localStorage
 *   3. 文件      — 上傳、列表、重新處理、刪除
 *   4. 問答      — 送出問題，顯示回答與來源
 *
 * 安全：所有來自使用者或後端的文字都用 textContent 放進畫面，不用 innerHTML，避免 XSS（跨站腳本攻擊）。
 */
(function () {
  'use strict';

  const root = document.getElementById('app');
  const API = root.dataset.apiBase;            // "/api/"
  const STORAGE_KEY = 'docqa.auth';
  const $ = (id) => document.getElementById(id);

  // ---------- 1. api ----------

  class ApiError extends Error {
    constructor(status, data) {
      super(apiErrorMessage(status, data));
      this.status = status;
      this.data = data || {};
    }
  }

  function apiErrorMessage(status, data) {
    if (data && typeof data.detail === 'string') return data.detail;
    if (status === 0) return '連不上伺服器，請確認伺服器有在執行。';
    if (status >= 500) return '伺服器發生錯誤，請稍後再試。';
    return '操作失敗，請檢查輸入內容。';
  }

  const auth = {
    load() {
      try { return JSON.parse(localStorage.getItem(STORAGE_KEY)) || null; } catch (e) { return null; }
    },
    save(value) { localStorage.setItem(STORAGE_KEY, JSON.stringify(value)); },
    clear() { localStorage.removeItem(STORAGE_KEY); },
  };

  async function rawRequest(path, { method = 'GET', body, token } = {}) {
    const headers = {};
    if (token) headers.Authorization = `Bearer ${token}`;
    if (body && !(body instanceof FormData)) {
      headers['Content-Type'] = 'application/json';
      body = JSON.stringify(body);
    }
    let response;
    try {
      response = await fetch(API + path, { method, headers, body });
    } catch (e) {
      throw new ApiError(0, null);
    }
    const text = await response.text();
    let data = null;
    if (text) { try { data = JSON.parse(text); } catch (e) { data = null; } }
    if (!response.ok) throw new ApiError(response.status, data);
    return data;
  }

  // access token 過期時，用 refresh token 換一張新的；換不到就登出
  async function refreshAccess() {
    const current = auth.load();
    try {
      const refreshed = await rawRequest('accounts/token/refresh/', { method: 'POST', body: { refresh: current.refresh } });
      auth.save({ ...current, access: refreshed.access });
    } catch (refreshErr) {
      auth.clear();
      showAuth();
      throw new ApiError(401, { detail: '登入已過期，請重新登入。' });
    }
  }

  // 需要登入的 API：401 時試著續期一次，續期也失敗就登出
  async function request(path, options = {}) {
    const current = auth.load();
    if (!current) { showAuth(); throw new ApiError(401, { detail: '請先登入。' }); }
    try {
      return await rawRequest(path, { ...options, token: current.access });
    } catch (err) {
      if (err.status !== 401) throw err;
      await refreshAccess();
      return rawRequest(path, { ...options, token: auth.load().access });
    }
  }

  // 串流 API（SSE）：收到每個事件就呼叫 onEvent(名稱, 資料)
  // EventSource 不能帶 Authorization 標頭，所以用 fetch 自己讀串流
  async function requestStream(path, body, onEvent) {
    if (!auth.load()) { showAuth(); throw new ApiError(401, { detail: '請先登入。' }); }
    const open = () => fetch(API + path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${auth.load().access}` },
      body: JSON.stringify(body),
    });
    let response;
    try {
      response = await open();
      if (response.status === 401) { await refreshAccess(); response = await open(); }
    } catch (e) {
      if (e instanceof ApiError) throw e;
      throw new ApiError(0, null);
    }
    if (!response.ok) {
      let data = null;
      try { data = await response.json(); } catch (e) { data = null; }
      throw new ApiError(response.status, data);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let boundary;
      while ((boundary = buffer.indexOf('\n\n')) >= 0) {      // 事件之間用空行分隔
        const block = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        const fields = {};
        block.split('\n').forEach((line) => {
          const i = line.indexOf(': ');
          if (i > 0) fields[line.slice(0, i)] = line.slice(i + 2);
        });
        if (fields.event) onEvent(fields.event, JSON.parse(fields.data || '{}'));
      }
    }
  }

  // ---------- 共用小工具 ----------

  function toast(message, kind = 'info') {
    const el = document.createElement('div');
    el.className = `toast ${kind === 'error' ? 'toast-error' : ''}`;
    el.textContent = message;
    $('toasts').appendChild(el);
    setTimeout(() => el.remove(), 4000);
  }

  function setBusy(button, busy, busyText) {
    if (busy) {
      button.dataset.label = button.textContent;
      button.textContent = busyText;
      button.disabled = true;
    } else {
      button.textContent = button.dataset.label || button.textContent;
      button.disabled = false;
    }
  }

  // DRF 的欄位錯誤長這樣：{"password": ["密碼太短…", "…"]}
  function showFormErrors(form, err) {
    form.querySelectorAll('[data-field-error]').forEach((el) => { el.textContent = ''; });
    const general = form.querySelector('[data-error]');
    general.textContent = '';
    let shownOnField = false;
    Object.entries(err.data || {}).forEach(([field, messages]) => {
      const target = form.querySelector(`[data-field-error="${field}"]`);
      const text = Array.isArray(messages) ? messages.join(' ') : String(messages);
      if (target) { target.textContent = text; shownOnField = true; }
      else if (field !== 'detail' && field !== 'code') { general.textContent += text + ' '; }
    });
    if (!shownOnField && !general.textContent) general.textContent = err.message;
  }

  function clearFormErrors(form) {
    form.querySelectorAll('[data-field-error], [data-error]').forEach((el) => { el.textContent = ''; });
  }

  // ---------- 2. 登入 / 註冊 ----------

  function showAuth() {
    $('auth-view').hidden = false;
    $('workspace-view').hidden = true;
    $('session').hidden = true;
  }

  function showWorkspace() {
    const current = auth.load();
    $('auth-view').hidden = true;
    $('workspace-view').hidden = false;
    $('session').hidden = false;
    $('session-name').textContent = current.username;
    loadDocuments();
  }

  document.querySelectorAll('.tab').forEach((tab) => {
    tab.addEventListener('click', () => {
      const name = tab.dataset.tab;
      document.querySelectorAll('.tab').forEach((t) => {
        t.classList.toggle('is-active', t === tab);
        t.setAttribute('aria-selected', String(t === tab));
      });
      $('login-form').hidden = name !== 'login';
      $('register-form').hidden = name !== 'register';
    });
  });

  async function login(username, password) {
    const tokens = await rawRequest('accounts/login/', { method: 'POST', body: { username, password } });
    auth.save({ username, access: tokens.access, refresh: tokens.refresh });
  }

  $('login-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = form.querySelector('button[type="submit"]');
    clearFormErrors(form);
    const { username, password } = Object.fromEntries(new FormData(form));
    if (!username || !password) { form.querySelector('[data-error]').textContent = '請輸入帳號和密碼。'; return; }
    setBusy(button, true, '登入中…');
    try {
      await login(username.trim(), password);
      form.reset();
      showWorkspace();
    } catch (err) {
      form.querySelector('[data-error]').textContent =
        err.status === 401 ? '帳號或密碼錯誤。' : err.message;
    } finally {
      setBusy(button, false);
    }
  });

  $('register-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = form.querySelector('button[type="submit"]');
    clearFormErrors(form);
    const { username, email, password } = Object.fromEntries(new FormData(form));
    setBusy(button, true, '建立中…');
    try {
      await rawRequest('accounts/register/', { method: 'POST', body: { username: username.trim(), email: email.trim(), password } });
      await login(username.trim(), password);
      form.reset();
      toast('帳號建立完成，歡迎！');
      showWorkspace();
    } catch (err) {
      showFormErrors(form, err);
    } finally {
      setBusy(button, false);
    }
  });

  $('logout-btn').addEventListener('click', () => {
    stopWatching();
    auth.clear();
    documents = [];
    totalCount = 0;
    nextPage = null;
    $('doc-list').replaceChildren();
    resetThread();
    showAuth();
  });

  // ---------- 3. 文件 ----------

  const STATUS_LABEL = { ready: '可問答', pending: '處理中', failed: '處理失敗' };
  let documents = [];        // 目前畫面上的文件（可能只是前幾頁）
  let totalCount = 0;        // 伺服器上的文件總數
  let nextPage = null;       // 下一頁的頁碼；null 代表沒有下一頁
  let pollTimer = null;      // 追蹤「處理中」文件的計時器
  const POLL_MS = 2000;

  function fileExtension(url) {
    const name = decodeURIComponent(String(url).split('?')[0].split('/').pop() || '');
    const dot = name.lastIndexOf('.');
    return dot >= 0 ? name.slice(dot + 1, dot + 6) : '?';
  }

  function formatTime(iso) {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '';
    return d.toLocaleString('zh-TW', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' });
  }

  function renderDocuments() {
    const list = $('doc-list');
    const template = $('doc-item-template');
    list.replaceChildren(...documents.map((doc) => {
      const item = template.content.firstElementChild.cloneNode(true);
      item.dataset.id = doc.id;
      item.querySelector('.doc-ext').textContent = fileExtension(doc.file);
      item.querySelector('.doc-title').textContent = doc.title;
      item.querySelector('.doc-title').title = doc.title;
      item.querySelector('.doc-meta').textContent = formatTime(doc.uploaded_at);
      const status = item.querySelector('.status');
      status.textContent = STATUS_LABEL[doc.status] || doc.status;
      status.className = `status status-${doc.status}`;
      return item;
    }));
    const ready = documents.filter((d) => d.status === 'ready').length;
    $('doc-count').textContent = `${totalCount} 份`;
    $('ready-count').textContent = `${ready} 份可問答`;
    $('doc-empty').hidden = documents.length > 0;
    $('load-more').hidden = nextPage === null;
  }

  // 列表 API 有分頁：{count, next, previous, results}
  function pageNumber(nextUrl) {
    if (!nextUrl) return null;
    return new URL(nextUrl, window.location.origin).searchParams.get('page');
  }

  async function loadDocuments() {
    try {
      const data = await request('documents/');
      documents = data.results;
      totalCount = data.count;
      nextPage = pageNumber(data.next);
      renderDocuments();
      watchPending();
    } catch (err) {
      if (err.status !== 401) toast(err.message, 'error');
    }
  }

  $('load-more').addEventListener('click', async () => {
    const button = $('load-more');
    setBusy(button, true, '載入中…');
    try {
      const data = await request(`documents/?page=${encodeURIComponent(nextPage)}`);
      const known = new Set(documents.map((d) => d.id));
      documents = documents.concat(data.results.filter((d) => !known.has(d.id)));
      totalCount = data.count;
      nextPage = pageNumber(data.next);
      renderDocuments();
      watchPending();
    } catch (err) {
      if (err.status !== 401) toast(err.message, 'error');
    } finally {
      setBusy(button, false);
    }
  });

  function upsertDocument(doc) {
    const index = documents.findIndex((d) => d.id === doc.id);
    if (index >= 0) documents[index] = doc;
    else { documents.unshift(doc); totalCount += 1; }
    renderDocuments();
  }

  // 依文件狀態顯示提示
  function announce(doc, action) {
    if (doc.status === 'ready') toast(`「${doc.title}」${action === 'reprocess' ? '重新處理完成' : '已可問答'}`);
    else if (doc.status === 'pending') toast(`「${doc.title}」已收下，正在背景處理…`);
    else toast(`「${doc.title}」處理失敗，可以稍後按 ↻ 重新處理`, 'error');
  }

  // 背景處理：每 2 秒查一次「處理中」的文件，直到全部處理完
  function watchPending() {
    if (pollTimer || !documents.some((d) => d.status === 'pending')) return;
    pollTimer = setInterval(async () => {
      const pending = documents.filter((d) => d.status === 'pending');
      if (!pending.length || !auth.load()) { stopWatching(); return; }
      for (const doc of pending) {
        try {
          const latest = await request(`documents/${doc.id}/`);
          if (latest.status !== 'pending') { upsertDocument(latest); announce(latest); }
        } catch (err) {
          if (err.status === 404) {   // 已經被刪掉
            documents = documents.filter((d) => d.id !== doc.id);
            totalCount = Math.max(0, totalCount - 1);
            renderDocuments();
          } else if (err.status === 401) { stopWatching(); return; }
        }
      }
    }, POLL_MS);
  }

  function stopWatching() {
    clearInterval(pollTimer);
    pollTimer = null;
  }

  // 拖曳上傳
  const dropzone = $('dropzone');
  const fileInput = $('file-input');
  function updateDropzone() {
    const file = fileInput.files[0];
    dropzone.classList.toggle('has-file', Boolean(file));
    $('dropzone-text').textContent = file ? `已選擇：${file.name}` : '拖曳檔案到這裡，或點一下選擇';
  }
  fileInput.addEventListener('change', updateDropzone);
  ['dragenter', 'dragover'].forEach((type) => dropzone.addEventListener(type, (e) => {
    e.preventDefault(); dropzone.classList.add('is-over');
  }));
  ['dragleave', 'drop'].forEach((type) => dropzone.addEventListener(type, () => dropzone.classList.remove('is-over')));
  dropzone.addEventListener('drop', (e) => {
    e.preventDefault();
    if (e.dataTransfer.files.length) { fileInput.files = e.dataTransfer.files; updateDropzone(); }
  });

  $('upload-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = $('upload-btn');
    const errorEl = form.querySelector('[data-error]');
    errorEl.textContent = '';
    const file = fileInput.files[0];
    if (!file) { errorEl.textContent = '請先選擇一個檔案。'; return; }
    const title = $('title-input').value.trim() || file.name.replace(/\.[^.]+$/, '');
    const body = new FormData();
    body.append('title', title);
    body.append('file', file);
    setBusy(button, true, '處理中…');
    try {
      const doc = await request('documents/upload/', { method: 'POST', body });
      upsertDocument(doc);
      form.reset();
      updateDropzone();
      announce(doc);
      watchPending();
    } catch (err) {
      const fieldMessages = err.data && (err.data.file || err.data.title);
      errorEl.textContent = fieldMessages ? [].concat(fieldMessages).join(' ') : err.message;
    } finally {
      setBusy(button, false);
    }
  });

  // 文件列表的按鈕：用事件委派（event delegation），一個監聽器處理所有列
  $('doc-list').addEventListener('click', async (event) => {
    const button = event.target.closest('button[data-action]');
    if (!button) return;
    const item = button.closest('.doc');
    const id = Number(item.dataset.id);

    if (button.dataset.action === 'delete' && !button.classList.contains('is-confirming')) {
      // 刪除不能復原：第一下先變成「確定？」，再按一次才真的刪
      button.classList.add('is-confirming');
      button.textContent = '確定？';
      setTimeout(() => { button.classList.remove('is-confirming'); button.textContent = '✕'; }, 3000);
      return;
    }

    item.classList.add('is-busy');
    try {
      if (button.dataset.action === 'delete') {
        await request(`documents/${id}/`, { method: 'DELETE' });
        documents = documents.filter((d) => d.id !== id);
        totalCount = Math.max(0, totalCount - 1);
        renderDocuments();
        toast('文件已刪除，相關段落也一併清除');
      } else {
        const status = item.querySelector('.status');
        status.textContent = STATUS_LABEL.pending;
        status.className = 'status status-pending';
        const doc = await request(`documents/${id}/reprocess/`, { method: 'POST' });
        upsertDocument(doc);
        announce(doc, 'reprocess');
        watchPending();
      }
    } catch (err) {
      item.classList.remove('is-busy');
      if (err.status === 404) { toast('找不到這份文件，可能已被刪除', 'error'); loadDocuments(); }
      else if (err.status !== 401) { toast(err.message, 'error'); renderDocuments(); }
    }
  });

  // ---------- 4. 問答 ----------

  function resetThread() {
    $('thread').replaceChildren($('thread-empty'));
    $('thread-empty').hidden = false;
  }

  function addExchange(question) {
    $('thread-empty').hidden = true;
    const wrap = document.createElement('div');
    wrap.className = 'qa';
    const q = document.createElement('div');
    q.className = 'q';
    q.textContent = question;
    const a = document.createElement('div');
    a.className = 'a is-loading';
    a.textContent = '搜尋文件中';
    wrap.append(q, a);
    $('thread').appendChild(wrap);
    wrap.scrollIntoView({ behavior: 'smooth', block: 'end' });
    return a;
  }

  function renderSources(el, sourceList) {
    if (sourceList && sourceList.length) {
      const sources = document.createElement('div');
      sources.className = 'sources';
      const label = document.createElement('span');
      label.className = 'sources-label';
      label.textContent = '來源';
      sources.appendChild(label);
      sourceList.forEach((s) => {
        const chip = document.createElement('span');
        chip.className = 'source-chip';
        chip.textContent = s.title;
        sources.appendChild(chip);
      });
      el.appendChild(sources);
    }
    el.parentElement.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }

  async function ask() {
    const input = $('question-input');
    const button = $('ask-btn');
    const question = input.value.trim();
    if (!question || button.disabled) return;
    input.value = '';
    const answerEl = addExchange(question);
    setBusy(button, true, '回答中…');
    // 回答一段一段出現：先放一個空的文字節點，收到 delta 就接在後面
    const textNode = document.createTextNode('');
    let sources = [];
    let started = false;
    try {
      await requestStream('documents/ask/stream/', { question }, (name, data) => {
        if (name === 'sources') sources = data.sources;
        else if (name === 'delta') {
          if (!started) { started = true; answerEl.classList.remove('is-loading'); answerEl.replaceChildren(textNode); }
          textNode.appendData(data.text);
          answerEl.parentElement.scrollIntoView({ block: 'end' });
        } else if (name === 'done') {
          answerEl.classList.remove('is-loading');
          renderSources(answerEl, sources);
        } else if (name === 'error') {
          answerEl.classList.remove('is-loading');
          const note = document.createElement('p');
          note.className = 'stream-error';
          note.textContent = `（回答中斷：${data.detail}）`;
          answerEl.appendChild(note);
        }
      });
    } catch (err) {
      answerEl.classList.remove('is-loading');
      answerEl.classList.add('is-error');
      answerEl.textContent = err.message;   // 例如 503：「AI 服務暫時無法使用，請稍後再試。」、429：提問太頻繁
    } finally {
      setBusy(button, false);
      input.focus();
    }
  }

  $('ask-form').addEventListener('submit', (event) => { event.preventDefault(); ask(); });
  $('question-input').addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {   // isComposing：注音選字時按 Enter 不送出
      event.preventDefault();
      ask();
    }
  });

  // ---------- 啟動 ----------
  if (auth.load()) showWorkspace(); else showAuth();
})();
