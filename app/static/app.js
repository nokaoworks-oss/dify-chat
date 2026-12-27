const $ = (id) => document.getElementById(id);
const log = $("log"), messages = $("messages"), welcome = $("welcome");
const form = $("form"), query = $("query"), send = $("send"), status = $("status");

let conversationId = null;
let running = null; // 回答中の { controller, taskId, stopping }
let view = 0; // 会話を切り替えるたびに増やし、前の会話の読み込み結果が遅れて届いても表示しない

DOMPurify.addHook("afterSanitizeAttributes", (node) => {
  if (node.tagName === "A") {
    node.target = "_blank";
    node.rel = "noopener noreferrer";
  }
});

function renderMarkdown(element, text) {
  renderHtml(element, marked.parse(text, { gfm: true, breaks: true }));
}

function renderHtml(element, html) {
  // style と form は、回答や文書が画面の見た目や操作を装うのを防ぐために除く
  element.innerHTML = DOMPurify.sanitize(html, {
    USE_PROFILES: { html: true },
    FORBID_TAGS: ["style", "form", "input", "button", "textarea", "select"],
    FORBID_ATTR: ["style", "class", "id"],
  });
}

async function api(path, options = {}) {
  const response = await fetch(path, options);
  if (response.status === 401) {
    location.href = "/auth/login";
    throw new Error("ログインが切れました。");
  }
  return response;
}

async function* readEvents(response) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += value;
    const parts = buffer.split("\n\n");
    buffer = parts.pop();
    for (const part of parts) yield JSON.parse(part.slice("data: ".length));
  }
}

function add(parent, tag, className, text = "") {
  const element = document.createElement(tag);
  element.className = className;
  element.textContent = text;
  parent.append(element);
  return element;
}

function addAnswer(parent) {
  const row = add(parent, "div", "answer");
  const icon = add(row, "img", "");
  icon.src = "/icon";
  icon.alt = "";
  const column = add(row, "div", "");
  return { column, body: add(column, "div", "body waiting", "回答を作成しています…") };
}

const nearBottom = () => log.scrollHeight - log.scrollTop - log.clientHeight < 80;
const scrollToBottom = () => { log.scrollTop = log.scrollHeight; };

function updateSend() {
  send.textContent = running ? "停止" : "送信";
  send.disabled = running ? running.stopping : !query.value.trim();
}

function resizeQuery() {
  query.style.height = "auto";
  query.style.height = `${query.scrollHeight}px`;
}

async function ask(text) {
  const run = { controller: new AbortController(), taskId: null, stopping: false };
  running = run;
  updateSend();
  welcome.hidden = true;
  add(messages, "div", "question", text);
  const { column, body } = addAnswer(messages);
  const isNew = !conversationId;
  scrollToBottom();
  status.textContent = "回答を作成しています";

  let answer = "";
  const show = () => {
    const follow = nearBottom();
    body.classList.remove("waiting");
    renderMarkdown(body, answer);
    if (follow) scrollToBottom();
  };
  const fail = (message) => {
    if (!answer) body.remove();
    add(column, "p", "error", message);
    scrollToBottom();
    status.textContent = message;
  };

  try {
    const response = await api("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query: text, conversation_id: conversationId }),
      signal: run.controller.signal,
    });
    if (!response.ok) throw new Error("質問を送れませんでした。");
    let finished = false;
    for await (const event of readEvents(response)) {
      if (event.type === "start") {
        run.taskId = event.task_id;
        conversationId = event.conversation_id;
        markCurrent();
        if (run.stopping) requestStop(run);
      } else if (event.type === "delta") {
        answer += event.text;
        show();
      } else if (event.type === "replace") {
        answer = event.text;
        show();
      } else if (event.type === "end") {
        finished = true;
        if (!answer) body.textContent = run.stopping ? "（停止しました）" : "（回答は空でした）";
        status.textContent = run.stopping ? "停止しました" : "回答が終わりました";
        const follow = nearBottom();
        addCitations(column, conversationId, event.message_id, event.citations);
        if (follow) scrollToBottom();
      } else if (event.type === "error") {
        finished = true;
        fail(event.message);
      }
    }
    if (!finished) fail("回答が途中で終わりました。もう一度試してください。");
  } catch (error) {
    if (error.name !== "AbortError") fail("通信に失敗しました。もう一度試してください。");
  } finally {
    if (running === run) running = null;
    updateSend();
    loadConversations();
    // 新しい会話の題名は、Dify が回答の後に付けることがある
    if (isNew) setTimeout(loadConversations, 4000);
  }
}

async function requestStop(run) {
  const response = await api(`/api/chat/${run.taskId}/stop`, { method: "POST" }).catch(() => null);
  if (!response?.ok) {
    run.stopping = false; // もう一度押せるようにする
    updateSend();
  }
}

function stop() {
  running.stopping = true;
  updateSend();
  // Dify の task_id がまだ届いていなければ、届いた時点で停止する
  if (running.taskId) requestStop(running);
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  if (running) return stop();
  const text = query.value.trim();
  if (!text) return;
  query.value = "";
  resizeQuery();
  ask(text);
});

query.addEventListener("input", () => { resizeQuery(); updateSend(); });
query.addEventListener("keydown", (event) => {
  // 日本語の変換を確定する Enter では送信しない
  if (event.key !== "Enter" || event.shiftKey || event.isComposing || event.keyCode === 229) return;
  event.preventDefault();
  if (!running) form.requestSubmit();
});

// ---------- 引用元 ----------

const panel = $("panel"), panelBody = $("panel-body");
let opened = null; // 右パネルを開いた引用元のボタン

function addCitations(column, id, messageId, citations = []) {
  if (!citations.length) return;
  const box = add(column, "div", "citations", "引用元");
  const items = add(box, "ol", "");
  citations.forEach((citation, index) => {
    const button = add(add(items, "li", ""), "button", "");
    button.type = "button";
    add(button, "span", "name", `[${index + 1}] ${citation.name}`);
    add(button, "span", "excerpt", citation.excerpt);
    button.addEventListener("click", () => openPanel(button, citation, `/api/conversations/${id}/messages/${messageId}/sources/${citation.id}`));
  });
}

async function openPanel(button, citation, path) {
  opened?.classList.remove("current");
  opened = button;
  button.classList.add("current");
  panel.hidden = false;
  $("panel-title").textContent = citation.name;
  $("panel-excerpt").textContent = citation.excerpt;
  $("panel-download").hidden = !citation.openable;
  $("panel-download").href = `${path}/file?download=true`;
  $("panel-close").focus();
  if (!citation.openable) return showInPanel("元ファイルは表示できません。引用された箇所だけを表示しています。");

  showInPanel("読み込んでいます…");
  try {
    const response = await api(path);
    const source = response.ok ? await response.json() : null;
    if (opened !== button) return; // 読み込み中に別の引用元を開いたか、閉じた
    if (source) return showSource(source, path);
    $("panel-download").hidden = true;
    showInPanel(response.status === 404 ? "元ファイルがありません。" : "元ファイルを読み込めませんでした。時間をおいて試してください。");
  } catch {
    if (opened === button) showInPanel("元ファイルを読み込めませんでした。時間をおいて試してください。");
  }
}

function showInPanel(text) {
  panelBody.className = "";
  panelBody.replaceChildren();
  add(panelBody, "p", "", text);
}

function showSource(source, path) {
  panelBody.className = source.kind;
  panelBody.replaceChildren();
  panelBody.scrollTop = 0;
  if (source.kind === "pdf") {
    const frame = document.createElement("iframe");
    frame.title = "元ファイル";
    frame.src = `${path}/file#page=${source.page ?? 1}&navpanes=0`;
    panelBody.append(frame);
  } else if (source.kind === "html") {
    renderHtml(add(panelBody, "div", ""), source.html);
  } else if (source.kind === "markdown") {
    renderMarkdown(add(panelBody, "div", ""), source.text);
  } else if (source.kind === "text") {
    add(panelBody, "pre", "", source.text);
  } else if (source.kind === "table") {
    source.sheets.forEach(addSheet);
  } else {
    showInPanel("この形式は画面に表示できません。ダウンロードして確認してください。");
  }
}

function addSheet(sheet) {
  if (sheet.name) add(panelBody, "h3", "", sheet.name);
  const table = add(panelBody, "table", "sheet");
  for (const row of sheet.rows) {
    const line = table.insertRow();
    for (const cell of row) line.insertCell().textContent = cell;
  }
  if (sheet.truncated) add(panelBody, "p", "", `先頭の${sheet.rows.length}行だけを表示しています。全体はダウンロードして確認してください。`);
}

function closePanel() {
  if (!opened) return;
  const button = opened;
  opened = null;
  button.classList.remove("current");
  panel.hidden = true;
  panelBody.replaceChildren();
  button.focus();
}

$("panel-close").addEventListener("click", closePanel);
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !event.isComposing) closePanel();
});

// ---------- 会話一覧 ----------

const list = $("conversations"), more = $("more-conversations"), older = $("older");

function showConversation(id) {
  if (running) {
    if (running.taskId) requestStop(running);
    running.controller.abort();
    running = null;
  }
  view += 1;
  conversationId = id;
  messages.replaceChildren();
  closePanel();
  older.hidden = true;
  welcome.hidden = id !== null;
  markCurrent();
  closeHistory();
  updateSend();
}

function newConversation() {
  showConversation(null);
  query.focus();
}

function markCurrent() {
  for (const item of list.children) {
    const current = item.dataset.id === conversationId;
    item.classList.toggle("current", current);
    item.querySelector(".open").setAttribute("aria-current", String(current));
  }
}

function addConversation({ id, name }) {
  const item = add(list, "li", "");
  item.dataset.id = id;
  const open = add(item, "button", "open", name);
  open.type = "button";
  open.title = name;
  open.addEventListener("click", () => openConversation(id));
  const remove = add(item, "button", "delete", "×");
  remove.type = "button";
  remove.title = "削除";
  remove.setAttribute("aria-label", `「${name}」を削除`);
  remove.addEventListener("click", () => deleteConversation(id, name));
}

async function getJson(path) {
  const response = await api(path);
  if (!response.ok) throw new Error(response.status === 404 ? "この会話は見つかりません。" : "読み込めませんでした。時間をおいて試してください。");
  return response.json();
}

async function loadConversations(lastId = "") {
  try {
    const page = await getJson(`/api/conversations${lastId && `?last_id=${lastId}`}`);
    // 先頭を取り直すときも、「もっと見る」で読み込んだ分は残す
    const ids = new Set(page.conversations.map((c) => c.id));
    const others = [...list.children].filter((item) => !ids.has(item.dataset.id));
    const rest = !lastId && page.has_more ? others : [];
    list.replaceChildren(...(lastId ? others : []));
    page.conversations.forEach(addConversation);
    list.append(...rest);
    if (!rest.length) more.hidden = !page.has_more;
    $("history-message").textContent = list.childElementCount ? "" : "まだ会話はありません";
    markCurrent();
  } catch {
    $("history-message").textContent = "会話一覧を読み込めませんでした。";
  }
}

function addMessage(parent, id, message) {
  add(parent, "div", "question", message.query);
  const { column, body } = addAnswer(parent);
  body.classList.remove("waiting");
  renderMarkdown(body, message.answer);
  addCitations(column, id, message.id, message.citations);
  if (message.failed) add(column, "p", "error", "この回答は途中で失敗しました。");
}

async function loadMessages(id, firstId = "") {
  const current = view;
  try {
    const page = await getJson(`/api/conversations/${id}/messages${firstId && `?first_id=${firstId}`}`);
    if (current !== view) return;
    const fragment = document.createDocumentFragment();
    page.messages.forEach((message) => addMessage(fragment, id, message));
    const fromBottom = log.scrollHeight - log.scrollTop;
    messages.prepend(fragment);
    older.hidden = !page.has_more;
    older.onclick = () => { older.hidden = true; loadMessages(id, page.messages[0].id); };
    // 前のやり取りを足したときは、読んでいた位置を保つ
    log.scrollTop = firstId ? log.scrollHeight - fromBottom : log.scrollHeight;
  } catch (error) {
    if (current !== view) return;
    older.hidden = !firstId;
    add(messages, "p", "error", error.message);
  }
}

async function openConversation(id) {
  showConversation(id);
  await loadMessages(id);
  query.focus();
}

async function deleteConversation(id, name) {
  if (!confirm(`「${name}」を削除しますか？\n元には戻せません。`)) return;
  const response = await api(`/api/conversations/${id}`, { method: "DELETE" }).catch(() => null);
  // 別の画面で削除済みなら 404 になる。どちらも一覧からは消えていてよい
  if (!response?.ok && response?.status !== 404) {
    alert("削除できませんでした。時間をおいて試してください。");
    return;
  }
  [...list.children].find((item) => item.dataset.id === id)?.remove();
  if (id === conversationId) newConversation();
  loadConversations();
}

function closeHistory() {
  $("history").classList.remove("open");
  $("toggle-history").setAttribute("aria-expanded", "false");
}

$("toggle-history").addEventListener("click", () => {
  const open = $("history").classList.toggle("open");
  $("toggle-history").setAttribute("aria-expanded", String(open));
});
more.addEventListener("click", () => loadConversations(list.lastElementChild.dataset.id));
$("new-chat").addEventListener("click", newConversation);

$("logout").addEventListener("click", async () => {
  await fetch("/auth/logout", { method: "POST" });
  location.href = "/auth/logged-out";
});

updateSend();
loadConversations();
api("/api/config").then((r) => r.json()).then((config) => {
  welcome.querySelector("p").textContent = config.welcome;
  query.placeholder = config.placeholder;
  $("notice").textContent = config.notice;
  $("user-name").textContent = config.user_name;
  query.focus();
});
