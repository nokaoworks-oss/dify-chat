const $ = (id) => document.getElementById(id);
const log = $("log"), messages = $("messages"), welcome = $("welcome");
const appId = location.pathname.split("/")[1]; // 開いている業務。API や画像は、この画面の URL からの相対で指定する
const form = $("form"), query = $("query"), send = $("send"), status = $("status");

let conversationId = null;
let running = null; // 回答中の { controller, taskId, stopping }
let attachments = null; // 添付の条件 { extensions: { 拡張子: { type, max_mb } }, max_files }。使えなければ null
let queryChars = Infinity; // 質問の文字数の上限
let files = []; // 送る前の添付 { name, item, id, type }。id はアップロードが終わると入る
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
    location.href = `/auth/login?next=${appId}`;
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
  icon.src = "icon";
  icon.alt = "";
  const column = add(row, "div", "");
  return { column, body: add(column, "div", "body waiting") };
}

const nearBottom = () => log.scrollHeight - log.scrollTop - log.clientHeight < 80;
const scrollToBottom = () => { log.scrollTop = log.scrollHeight; };

function updateSend() {
  send.classList.toggle("running", !!running);
  send.title = running ? "停止" : "送信";
  send.setAttribute("aria-label", send.title);
  send.disabled = running ? running.stopping : !query.value.trim() || files.some((file) => !file.id);
  $("attach").disabled = files.length >= attachments?.max_files;
}

function resizeQuery() {
  query.style.height = "auto";
  query.style.height = `${query.scrollHeight}px`;
  query.style.overflowY = query.scrollHeight > query.clientHeight + 1 ? "auto" : "hidden"; // 上限の高さまでは、スクロールバーを出さない
}

// ---------- 添付 ----------

function setUpAttachments(rules) {
  attachments = rules;
  $("attach").hidden = !rules;
  if (!rules) return;
  $("file-input").accept = Object.keys(rules.extensions).map((extension) => `.${extension}`).join(",");
  $("attach").title = `ファイルを添付（最大${rules.max_files}個）`;
}

function fileProblem(file) {
  const rule = attachments.extensions[file.name.split(".").pop().toLowerCase()];
  if (!rule || !file.name.includes(".")) return "この形式のファイルは添付できません";
  if (file.size > rule.max_mb * 1024 * 1024) return `${rule.max_mb}MBを超えるファイルは添付できません`;
  if (!file.size) return "空のファイルは添付できません";
  if (files.length >= attachments.max_files) return `添付できるのは${attachments.max_files}個までです`;
  return "";
}

function showFileErrors(errors) {
  $("file-error").textContent = errors.join("\n");
  $("file-error").hidden = !errors.length;
}

function removeFile(entry) {
  files = files.filter((file) => file !== entry);
  entry.item.remove();
  updateSend();
}

function clearFiles() {
  files.forEach((file) => file.item.remove());
  files = [];
  showFileErrors([]);
}

async function upload(file) {
  const item = add($("files"), "li", "uploading", file.name);
  const entry = { name: file.name, item, id: null, type: null };
  const remove = add(item, "button", "", "×");
  remove.type = "button";
  remove.setAttribute("aria-label", `「${file.name}」を取り消す`);
  remove.addEventListener("click", () => { removeFile(entry); query.focus(); });
  files.push(entry);
  updateSend();
  try {
    const response = await api("api/files", {
      method: "POST",
      headers: { "X-File-Name": encodeURIComponent(file.name), "Content-Type": "application/octet-stream" },
      body: file,
    });
    const result = await response.json();
    if (!response.ok) throw new Error([400, 413, 415].includes(response.status) ? result.detail : "");
    Object.assign(entry, result);
    item.classList.remove("uploading");
    updateSend();
    return "";
  } catch (error) {
    const cancelled = !files.includes(entry);
    removeFile(entry);
    return cancelled ? "" : `${file.name}: ${error instanceof TypeError || !error.message ? "添付できませんでした。もう一度試してください" : error.message}`;
  }
}

$("attach").addEventListener("click", () => $("file-input").click());
$("file-input").addEventListener("change", async (event) => {
  const chosen = [...event.target.files];
  event.target.value = ""; // 同じファイルをもう一度選べるようにする
  const errors = [], uploads = [];
  for (const file of chosen) {
    const problem = fileProblem(file);
    if (problem) errors.push(`${file.name}: ${problem}`);
    else uploads.push(upload(file));
  }
  showFileErrors(errors);
  query.focus();
  const failed = (await Promise.all(uploads)).filter(Boolean);
  if (failed.length) showFileErrors([...errors, ...failed]);
});

/** 質問を出し、日時とトークン数の欄を返す。 */
function addQuestion(parent, text, names) {
  const box = add(parent, "div", "question", text);
  if (names.length) {
    const items = add(box, "ul", "attached");
    names.forEach((name) => add(items, "li", "", name));
  }
  const meta = add(parent, "p", "meta");
  meta.title = "AI が読んだ量です。質問のほかに、指示、参照した資料、これまでの会話を含みます";
  return meta;
}

/** yyyy/MM/dd hh:mm と、トークン数。Dify が数を返さないとき（失敗や停止）は、日時だけにする。 */
function setMeta(meta, seconds, tokens) {
  const time = new Date(seconds * 1000);
  const two = (number) => String(number).padStart(2, "0");
  meta.textContent = `${time.getFullYear()}/${two(time.getMonth() + 1)}/${two(time.getDate())} ${two(time.getHours())}:${two(time.getMinutes())}`;
  if (tokens) add(meta, "span", "", `${tokens.toLocaleString()}tokens`);
}

function addAnswerMeta(column, seconds, tokens) {
  const meta = add(column, "p", "meta");
  meta.title = "AI が書いた量です";
  setMeta(meta, seconds, tokens);
}

// ---------- 質問と回答 ----------

/** 回答が始まるまで、経過時間を出す。返す関数で止める。 */
function showProgress(body) {
  const start = Date.now();
  body.replaceChildren();
  add(body, "span", "spinner");
  add(body, "span", "", "回答の生成中");
  const time = add(body, "span", "elapsed");
  time.setAttribute("aria-hidden", "true"); // 1 秒ごとの読み上げを防ぐ
  const timer = setInterval(() => { time.textContent = `${Math.round((Date.now() - start) / 1000)}秒`; }, 1000);
  return () => clearInterval(timer);
}

async function ask(text, attached) {
  const run = { controller: new AbortController(), taskId: null, stopping: false };
  running = run;
  updateSend();
  welcome.hidden = true;
  const meta = addQuestion(messages, text, attached.map((file) => file.name));
  const { column, body } = addAnswer(messages);
  const isNew = !conversationId;
  scrollToBottom();
  status.textContent = "回答の生成中";
  const stopProgress = showProgress(body);

  let answer = "";
  const show = () => {
    const follow = nearBottom();
    stopProgress();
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
    const response = await api("api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        query: text,
        conversation_id: conversationId,
        files: attached.map(({ id, type }) => ({ id, type })),
      }),
      signal: run.controller.signal,
    });
    if (!response.ok) throw new Error([413, 429].includes(response.status) ? (await response.json()).detail : "質問を送れませんでした。");
    let finished = false;
    for await (const event of readEvents(response)) {
      if (event.type === "start") {
        run.taskId = event.task_id;
        conversationId = event.conversation_id;
        run.askedAt = event.asked_at;
        setMeta(meta, run.askedAt);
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
        finishAnswer(column, body, answer, conversationId, event.message_id, event.citations);
        setMeta(meta, run.askedAt, event.question_tokens);
        addAnswerMeta(column, event.answered_at, event.answer_tokens);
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
    stopProgress();
    if (running === run) running = null;
    updateSend();
    loadConversations();
    // 新しい会話の題名は、Dify が回答の後に付けることがある
    if (isNew) setTimeout(loadConversations, 4000);
  }
}

async function requestStop(run) {
  const response = await api(`api/chat/${run.taskId}/stop`, { method: "POST" }).catch(() => null);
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
  if (send.disabled) return;
  if ([...text].length > queryChars) return showFileErrors([`質問は${queryChars}文字以内で入力してください`]);
  const attached = files;
  clearFiles();
  query.value = "";
  resizeQuery();
  ask(text, attached);
});

query.addEventListener("input", () => { resizeQuery(); updateSend(); });
query.addEventListener("keydown", (event) => {
  // 日本語の変換を確定する Enter では送信しない
  if (event.key !== "Enter" || event.shiftKey || event.isComposing || event.keyCode === 229) return;
  event.preventDefault();
  if (!running) form.requestSubmit();
});

// ---------- 回答のコピー、引用元へのリンク、アーティファクト ----------

const ICONS = {
  copy: "M9 9h11v11H9zM5 15H4V4h11v1",
  done: "M5 12l5 5L20 7",
  open: "M4 5h16v14H4zM14 5v14",
  failed: "M6 6l12 12M18 6L6 18",
  word: "M6 3h9l4 4v14H6zM15 3v4h4M9 12l1.5 5 1.5-4 1.5 4 1.5-5",
  rename: "M4 20h4L19 9l-4-4L4 16zM13 7l4 4",
};

function setIcon(button, name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(svg.namespaceURI, "path");
  path.setAttribute("d", ICONS[name]);
  svg.append(path);
  button.querySelector("svg")?.remove();
  button.prepend(svg);
}

function setLabel(button, label) {
  button.title = label;
  button.setAttribute("aria-label", label);
}

/** 絵だけのボタン。label は、マウスを乗せたときと読み上げで使う。 */
function addButton(parent, className, icon, label) {
  const button = add(parent, "button", className);
  button.type = "button";
  setLabel(button, label);
  setIcon(button, icon);
  return button;
}

/** 回答が終わった後に、引用元とボタンを付ける。 */
function finishAnswer(column, body, answer, id, messageId, citations = []) {
  const html = body.innerHTML; // ボタンやリンクを付ける前の回答
  const kinds = addArtifacts(body, answer);
  const buttons = addCitations(column, id, messageId, citations);
  linkReferences(body, citations, buttons);
  if (answer) addCopy(column, html, answer, citations, kinds);
}

/** 回答の全体を Word にするための内容。右側で開けるコードは、開いたときの中身に置き換える。 */
function drawAnswer(holder, html, kinds, sources) {
  const body = add(holder, "div", "body");
  body.innerHTML = html;
  [...body.querySelectorAll("pre")].forEach((pre, i) => {
    if (kinds[i]?.kind === "markdown") pre.replaceWith(drawMarkdown(holder, kinds[i].text));
    else if (kinds[i]?.kind === "table") pre.replaceWith(drawRows(holder, parseCsv(kinds[i].text)));
    else if (kinds[i]) pre.remove(); // HTML は、右側で開いて別に保存する
  });
  if (sources.length) {
    add(body, "h2", "", "引用元");
    const items = add(body, "ul", "");
    sources.forEach((source) => add(items, "li", "", source));
  }
  return body;
}

function addCopy(column, html, answer, citations, kinds) {
  const box = add(column, "div", "actions");
  const label = citations.length ? "回答と引用元をコピー" : "回答をコピー";
  const button = addButton(box, "action", "copy", label);
  const sources = [...new Set(citations.map(({ name, excerpt }) => [name, findReference(excerpt)].filter(Boolean).join(" ")))];
  const word = addButton(box, "action", "word", citations.length ? "回答と引用元を Word で保存" : "回答を Word で保存");
  word.addEventListener("click", () => saveOffice("docx", (holder) => drawAnswer(holder, html, kinds, sources), word));
  let timer;
  button.addEventListener("click", async () => {
    // Word やメールには書式付き、他には文字だけで貼れるように、両方を渡す
    const rich = document.createElement("div");
    rich.innerHTML = html;
    if (sources.length) {
      add(rich, "p", "", "引用元");
      const items = add(rich, "ul", "");
      sources.forEach((source) => add(items, "li", "", source));
    }
    const plain = sources.length ? `${answer.trim()}\n\n引用元\n${sources.map((source) => `- ${source}`).join("\n")}\n` : answer;
    let copied = true;
    try {
      await navigator.clipboard.write([new ClipboardItem({
        "text/plain": new Blob([plain], { type: "text/plain" }),
        "text/html": new Blob([rich.innerHTML], { type: "text/html" }),
      })]);
    } catch {
      copied = false;
    }
    setLabel(button, copied ? "コピーしました" : "コピーできませんでした");
    setIcon(button, copied ? "done" : "failed");
    status.textContent = button.title;
    clearTimeout(timer);
    timer = setTimeout(() => { setLabel(button, label); setIcon(button, "copy"); }, 2000);
  });
}

let referencePattern = null; // 業務の設定にある、条番号などの形

function findReference(text) {
  return (referencePattern && text.match(referencePattern)?.[0]) || "";
}

/** 回答の中の条番号などを、同じ番号の引用元を開くボタンにする。引用元に無い番号は、そのままにする。 */
function linkReferences(body, citations, buttons) {
  const targets = new Map();
  citations.forEach(({ excerpt }, index) => {
    const reference = findReference(excerpt); // 引用元の先頭に近いものを、その文の番号とみなす
    if (reference && !targets.has(reference)) targets.set(reference, buttons[index]);
  });
  if (!targets.size) return;
  const nodes = [];
  const walker = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) if (!walker.currentNode.parentElement.closest("a, pre, button")) nodes.push(walker.currentNode);
  for (const node of nodes) {
    const parts = [];
    let end = 0;
    for (const match of node.data.matchAll(new RegExp(referencePattern, "gu"))) {
      const target = targets.get(match[0]);
      if (!target) continue;
      const link = document.createElement("button");
      link.type = "button";
      link.className = "reference";
      link.textContent = match[0];
      link.title = "引用元を開く";
      link.addEventListener("click", () => target.click());
      parts.push(node.data.slice(end, match.index), link);
      end = match.index + match[0].length;
    }
    if (parts.length) node.replaceWith(...parts, node.data.slice(end));
  }
}

/** 回答に含まれる HTML、Markdown、CSV と表に、右パネルで開くボタンを付ける。 */
function addArtifacts(body, answer) {
  const codes = [];
  marked.walkTokens(marked.lexer(answer, { gfm: true, breaks: true }), (token) => { if (token.type === "code") codes.push(token); });
  const kinds = []; // 回答の中のコードの順に、右側で開けるものの種類と中身
  for (const [i, pre] of [...body.querySelectorAll("pre")].entries()) {
    const code = codes.find((token) => token.text.trim() === pre.textContent.trim());
    const kind = { html: "html", svg: "html", xml: "html", markdown: "markdown", md: "markdown", csv: "table" }[code?.lang?.trim().toLowerCase()];
    if (!kind || (code.lang.trim().toLowerCase() === "xml" && !code.text.includes("<svg"))) continue;
    const text = code.text;
    kinds[i] = { kind, text };
    if (kind === "table") addArtifact(pre, tableArtifact(parseCsv(text)));
    else if (kind === "html") {
      addArtifact(pre, { name: "回答.html", source: { kind, text }, data: text, type: "text/html", draw: (holder) => drawForOffice(holder, text), office: ["pptx", "docx", ...(/<table/i.test(text) ? ["xlsx"] : [])] });
    } else {
      const hasTable = marked.lexer(text, { gfm: true }).some((token) => token.type === "table");
      addArtifact(pre, { name: "回答.md", source: { kind, text }, data: text, type: "text/markdown", draw: (holder) => drawMarkdown(holder, text), office: ["docx", ...(hasTable ? ["xlsx"] : [])] });
    }
    foldCode(pre);
  }
  for (const table of body.querySelectorAll("table")) {
    addArtifact(table, tableArtifact([...table.rows].map((row) => [...row.cells].map((cell) => cell.textContent.trim()))));
  }
  return kinds;
}

/** コードを閉じて、「右側で開く」の下に置く。 */
function foldCode(pre) {
  const details = document.createElement("details");
  details.className = "code";
  add(details, "summary", "", "コードを見る");
  pre.nextElementSibling.after(details);
  details.append(pre);
}

function addArtifact(element, artifact) {
  const box = document.createElement("div");
  box.className = "actions";
  const button = addButton(box, "action", "open", "右側で開く");
  button.addEventListener("click", () => openArtifact(button, artifact));
  element.after(box);
}

function parseCsv(text) {
  const rows = [[]];
  // 引用符で囲んだ値の中の、カンマ、改行、「""」も読む
  for (const [, quoted, plain, end] of text.trim().matchAll(/(?:"((?:[^"]|"")*)"|([^,\r\n]*))(,|\r?\n|$)/g)) {
    rows.at(-1).push(quoted?.replaceAll('""', '"') ?? plain);
    if (!end) break;
    if (end !== ",") rows.push([]);
  }
  return rows;
}

function tableArtifact(rows) {
  const count = Math.max(...rows.map((row) => row.length));
  const width = (text) => Math.max(...text.split("\n").map((line) => [...line].reduce((sum, c) => sum + (c.charCodeAt(0) < 256 ? 8.5 : 15), 0))) + 12;
  const cols = Array.from({ length: count }, (_, c) => ({
    n: c < 26 ? String.fromCharCode(65 + c) : String(c + 1),
    w: Math.min(320, Math.max(60, ...rows.map((row) => width(row[c] ?? "")))),
  }));
  const lines = rows.map((row, r) => ({
    n: r + 1,
    cells: row.map((v, c) => ({ c, v, s: { whiteSpace: "pre-wrap", ...(r === 0 && { fontWeight: "700" }) } })),
  }));
  // 「=」などで始まる文字は、Excel で開いたときに式として動くため、先頭に「'」を付ける
  const safe = (v) => (/^[=@\t]|^[+-](?![\d.,]+%?$)/.test(v) ? `'${v}` : v);
  const csv = rows.map((row) => row.map((v) => `"${safe(v).replaceAll('"', '""')}"`).join(",")).join("\r\n");
  return { name: "回答の表.csv", source: { kind: "table", sheets: [{ name: "", grid: true, cols, rows: lines }] }, data: `\ufeff${csv}`, type: "text/csv", draw: (holder) => drawRows(holder, rows), office: ["xlsx", "docx"] };
}

// ---------- 引用元 ----------

const panel = $("panel"), panelBody = $("panel-body");
let opened = null; // 右パネルを開いた引用元のボタン
let openCount = 0; // 読み込み中に開き直したことを知るための番号

/** ファイルの種類。色は style.css で種類ごとに決める。 */
function addFileType(parent, name) {
  const type = /\.([a-z0-9]{1,5})$/i.exec(name)?.[1].toLowerCase() ?? "";
  add(parent, "span", "type", type || "文書").dataset.type = type;
}

function addCitations(column, id, messageId, citations = []) {
  if (!citations.length) return [];
  const box = add(column, "div", "citations", "引用元");
  const items = add(box, "ol", "");
  return citations.map((citation, index) => {
    const button = add(add(items, "li", ""), "button", "");
    button.type = "button";
    addFileType(button, citation.name);
    add(button, "span", "name", `[${index + 1}] ${citation.name}`);
    add(button, "span", "excerpt", citation.excerpt);
    button.addEventListener("click", () => openPanel(button, citation, `api/conversations/${id}/messages/${messageId}/sources/${citation.id}`));
    return button;
  });
}

/** 右パネルを開き、名前とダウンロードを用意する。返す関数は、読み込み中に別のものを開いたか閉じると false になる。 */
function startPanel(button, name) {
  const turn = ++openCount;
  opened?.classList.remove("current");
  opened = button;
  button.classList.add("current");
  panel.hidden = false;
  $("panel-title").replaceChildren();
  addFileType($("panel-title"), name);
  $("panel-title").append(name);
  $("panel-title").title = name;
  $("panel-close").focus();
  return () => turn === openCount && opened === button;
}

const saveMenu = $("save-menu");

function setDownload(url) {
  $("panel-save").hidden = true;
  $("panel-download").hidden = !url;
  $("panel-download").href = url;
}

saveMenu.addEventListener("beforetoggle", () => {
  const { right, bottom } = $("panel-save").getBoundingClientRect();
  Object.assign(saveMenu.style, { top: `${bottom + 6}px`, right: `${innerWidth - right}px` });
});

async function openArtifact(button, { name, source, data, type, draw, office }) {
  const isCurrent = startPanel(button, name);
  setDownload("");
  $("panel-save").hidden = false;
  const items = office.map((kind) => [`.${kind}`, FORMATS[kind].label, () => saveOffice(kind, draw, $("panel-save"))]);
  items.push([name, "元の形式", () => download(new Blob([data], { type }), name)]);
  saveMenu.replaceChildren();
  for (const [file, label, save] of items) {
    const item = add(saveMenu, "button", "");
    item.type = "button";
    addFileType(item, file);
    add(item, "strong", "", label);
    item.addEventListener("click", () => {
      saveMenu.hidePopover();
      save();
    });
  }
  await showSource(source, "", null, isCurrent);
}

async function openPanel(button, citation, path) {
  const isCurrent = startPanel(button, citation.name);
  setDownload(citation.openable ? `${path}/file?download=true` : "");
  if (!citation.openable) return showInPanel("元ファイルは表示できません。引用された箇所だけを表示しています。", citation.excerpt);

  showInPanel("読み込んでいます…");
  try {
    const response = await api(path);
    const source = response.ok ? await response.json() : null;
    if (!isCurrent()) return;
    if (source) return await showSource(source, path, citation.excerpt, isCurrent);
    $("panel-download").hidden = true;
    showInPanel(response.status === 404 ? "元ファイルがありません。" : "元ファイルを読み込めませんでした。時間をおいて試してください。", citation.excerpt);
  } catch {
    if (isCurrent()) showInPanel("元ファイルを読み込めませんでした。時間をおいて試してください。", citation.excerpt);
  }
}

/** 元ファイルを表示できないときの説明。代わりに、引用された箇所の文を出す。 */
function showInPanel(text, excerpt) {
  setFinder(null);
  $("panel-note").hidden = true;
  $("panel-bar").hidden = true;
  panelBody.className = "";
  panelBody.replaceChildren();
  add(panelBody, "p", "", text);
  if (excerpt) add(panelBody, "p", "excerpt", excerpt);
}

async function showSource(source, path, excerpt, isCurrent) {
  let marked, root = panelBody, find;
  setFinder(null);
  $("panel-bar").hidden = true;
  panelBody.className = source.kind;
  panelBody.replaceChildren();
  panelBody.scrollTop = 0;
  if (source.kind === "pdf") {
    const showPdf = (page, params = "") => {
      const frame = document.createElement("iframe"); // 作り直せば、ブラウザの「戻る」の履歴が増えない
      frame.title = "元ファイル";
      frame.src = `${path}/file${params}#page=${page}&navpanes=0`;
      panelBody.replaceChildren(frame);
    };
    showPdf(source.page ?? 1);
    marked = source.page !== null; // マーカーは、サーバーが付けて返す
    find = pdfFinder(path, showPdf, source.page ?? 1);
  } else if (source.kind === "docx") {
    const response = await api(`${path}/file`);
    if (!response.ok) throw new Error();
    const data = await response.blob();
    if (!isCurrent()) return;
    const page = await drawDocx(data);
    if (!isCurrent()) return;
    if (!page) return showInPanel("この文書は画面に表示できません。ダウンロードして確認してください。", excerpt);
    root = page;
  } else if (source.kind === "slides") {
    root = drawSlides(source);
  } else if (source.kind === "html") {
    root = drawHtml(source.text);
  } else if (source.kind === "markdown") {
    renderMarkdown(add(panelBody, "div", ""), source.text);
  } else if (source.kind === "text") {
    add(panelBody, "pre", "", source.text);
  } else if (source.kind === "table") {
    ({ marked, find } = showSheets(source.sheets));
  } else {
    return showInPanel("この形式は画面に表示できません。ダウンロードして確認してください。", excerpt);
  }
  if (excerpt === null) marked = true; // アーティファクトには、引用された箇所が無い
  marked ??= markText(root, excerpt);
  $("panel-note").hidden = marked;
  setFinder(find ?? pageFinder(root));
  root.querySelector("mark, .marked")?.scrollIntoView({ block: "center" });
}

// ---------- PowerPoint ----------

// 四角と丸以外の図形の輪郭（幅と高さに対する %）。ここに無い図形は四角で描く
const OUTLINES = {
  triangle: "50 0, 100 100, 0 100",
  rtTriangle: "0 0, 100 100, 0 100",
  diamond: "50 0, 100 50, 50 100, 0 50",
  flowChartDecision: "50 0, 100 50, 50 100, 0 50",
  parallelogram: "25 0, 100 0, 75 100, 0 100",
  trapezoid: "25 0, 75 0, 100 100, 0 100",
  hexagon: "25 0, 75 0, 100 50, 75 100, 25 100, 0 50",
  homePlate: "0 0, 75 0, 100 50, 75 100, 0 100",
  chevron: "0 0, 75 0, 100 50, 75 100, 0 100, 25 50",
  rightArrow: "0 25, 60 25, 60 0, 100 50, 60 100, 60 75, 0 75",
  leftArrow: "100 25, 40 25, 40 0, 0 50, 40 100, 40 75, 100 75",
  upArrow: "25 100, 25 40, 0 40, 50 0, 100 40, 75 40, 75 100",
  downArrow: "25 0, 25 60, 0 60, 50 100, 100 60, 75 60, 75 0",
};
const ANCHORS = { t: "flex-start", ctr: "center", b: "flex-end" };
const px = (value) => `${value}px`;

function drawSlides(deck) {
  const holder = add(panelBody, "div", "");
  for (const slide of deck.slides) {
    const page = add(holder, "div", "slide");
    page.setAttribute("aria-label", `スライド ${slide.n}`);
    Object.assign(page.style, { width: px(deck.width), height: px(deck.height) });
    paint(page, slide.background, deck.images);
    for (const shape of slide.shapes) drawShape(page, shape, deck.images);
  }
  if (deck.truncated) add(holder, "p", "", "先頭のスライドだけを表示しています。全体はダウンロードして確認してください。");
  showBar([], () => Math.min(1, panelBody.clientWidth / (deck.width + 24)), (zoom) => { holder.style.zoom = zoom; });
  return holder;
}

function paint(element, fill, images) {
  if (fill?.color) element.style.background = fill.color;
  if (fill?.stops) element.style.background = `linear-gradient(${fill.angle}deg, ${fill.stops.map(([at, color]) => `${color} ${at}%`).join(", ")})`;
  if (fill?.image) element.style.background = `url("${images[fill.image]}") center / 100% 100%`;
}

function drawShape(page, shape, images) {
  const box = add(page, "div", "shape");
  Object.assign(box.style, { left: px(shape.x), top: px(shape.y), width: px(shape.w), height: px(shape.h) });
  if (shape.rotate) box.style.transform = `rotate(${shape.rotate}deg)`;
  if (shape.table) return drawSlideTable(box, shape.table, images);
  const outline = OUTLINES[shape.shape];
  if (shape.shape === "line") {
    const [from, to] = shape.flip ? [100, 0] : [0, 100];
    if (shape.line) drawOutline(box, "polyline", `0,${from} 100,${to}`, shape.line);
  } else {
    const back = add(box, "div", "back");
    paint(back, shape.fill, images);
    if (shape.shape === "ellipse") back.style.borderRadius = "50%";
    if (shape.shape === "roundRect") back.style.borderRadius = px(Math.min(shape.w, shape.h) / 6);
    if (outline) back.style.clipPath = `polygon(${outline.replace(/\d+/g, "$&%")})`;
    if (shape.line && outline) drawOutline(box, "polygon", outline.replace(/(\d+) (\d+),?/g, "$1,$2"), shape.line);
    else if (shape.line) back.style.border = `${shape.line.width}px ${shape.line.dash ? "dashed" : "solid"} ${shape.line.color}`;
    if (shape.image) {
      const [left, top, right, bottom] = shape.crop ?? [0, 0, 0, 0];
      const image = add(back, "img", "");
      image.src = images[shape.image];
      image.alt = "";
      const wide = 100 / (100 - left - right), high = 100 / (100 - top - bottom);
      Object.assign(image.style, { width: `${wide * 100}%`, height: `${high * 100}%`, left: `${-left * wide}%`, top: `${-top * high}%` });
    }
  }
  if (shape.note) add(box, "p", "missing", shape.note);
  if (shape.text) drawSlideText(box, shape.text);
}

function drawOutline(box, kind, points, { color, width, dash }) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 100 100");
  svg.setAttribute("preserveAspectRatio", "none");
  const line = document.createElementNS(svg.namespaceURI, kind);
  const look = { points, fill: "none", stroke: color, "stroke-width": width, "vector-effect": "non-scaling-stroke", ...(dash && { "stroke-dasharray": `${width * 4} ${width * 3}` }) };
  for (const [name, value] of Object.entries(look)) line.setAttribute(name, value);
  svg.append(line);
  box.append(svg);
}

function drawSlideText(box, text) {
  const frame = add(box, "div", "words");
  frame.style.padding = text.inset.map(px).join(" ");
  frame.style.justifyContent = ANCHORS[text.anchor] ?? "flex-start";
  if (text.vertical) frame.style.writingMode = "vertical-rl";
  if (text.nowrap) frame.style.whiteSpace = "pre";
  for (const paragraph of text.paragraphs) {
    const line = add(frame, "p", "");
    Object.assign(line.style, {
      textAlign: paragraph.align ?? "",
      marginLeft: px(paragraph.left ?? 0),
      textIndent: px(paragraph.indent ?? 0),
      paddingTop: paragraph.before ?? "",
      paddingBottom: paragraph.after ?? "",
      lineHeight: paragraph.spacing?.endsWith("px") ? paragraph.spacing : String((paragraph.spacing ?? 1) * 1.2),
      fontSize: px(paragraph.size ?? paragraph.runs[0]?.size ?? 24),
    });
    if (paragraph.bullet) {
      const bullet = add(line, "span", "bullet", paragraph.bullet);
      bullet.style.minWidth = px(Math.max(0, -(paragraph.indent ?? 0)));
      bullet.style.color = paragraph.runs[0].color ?? "";
    }
    for (const run of paragraph.runs) {
      const part = add(line, "span", "", run.t);
      if (run.size) part.style.fontSize = px(run.size);
      if (run.color) part.style.color = run.color;
      if (run.bold) part.style.fontWeight = "700";
      if (run.italic) part.style.fontStyle = "italic";
      if (run.underline) part.style.textDecoration = "underline";
    }
    if (!paragraph.runs.length) add(line, "br", "");
  }
}

function drawSlideTable(box, { cols, rows, head, band }, images) {
  const table = add(box, "table", "");
  const group = add(table, "colgroup", "");
  for (const width of cols) add(group, "col", "").style.width = px(width);
  rows.forEach((row, index) => {
    const line = add(table, "tr", "");
    line.style.height = px(row.h);
    for (const cell of row.cells) {
      const item = add(line, "td", "");
      item.rowSpan = cell.rs;
      item.colSpan = cell.cs;
      if (cell.fill) paint(item, cell.fill, images);
      else if (index === 0 && head) {
        item.style.background = head;
        item.className = "head";
      } else if (band) item.style.background = `color-mix(in srgb, ${band} ${(index - (head ? 1 : 0)) % 2 ? 10 : 20}%, #fff)`;
      item.style.verticalAlign = { ctr: "middle", b: "bottom" }[cell.text.anchor] ?? "top";
      drawSlideText(item, cell.text);
    }
  });
}

// ---------- HTML ----------

function drawHtml(text) {
  const { root, page } = buildHtml(panelBody, text);
  const width = root.querySelector(".slide")?.offsetWidth; // スライドは、右パネルの幅に収める
  showBar([], () => (width ? Math.min(1, panelBody.clientWidth / (width + 16)) : 1), (zoom) => { page.style.zoom = zoom; });
  return root;
}

function buildHtml(parent, text) {
  const host = add(add(parent, "div", ""), "div", ""); // 外側の枠で、文書が画面の他の部分を覆うのを防ぐ
  const root = host.attachShadow({ mode: "open" });
  // スクリプト、入力欄、埋め込みは除く。見た目の指定は残し、この枠の中だけに効かせる
  const source = DOMPurify.sanitize(text, {
    USE_PROFILES: { html: true, svg: true },
    WHOLE_DOCUMENT: true,
    FORCE_BODY: false,
    ADD_TAGS: ["style"],
    FORBID_TAGS: ["form", "input", "button", "textarea", "select", "audio", "video"],
    RETURN_DOM: true,
  });
  const css = [...source.querySelectorAll("style")].map((style) => style.textContent.replace(/:root\b/g, "html"));
  source.querySelectorAll("style").forEach((style) => style.remove());
  for (const image of source.querySelectorAll("img")) { // 文書に埋め込まれた画像だけを表示する
    image.removeAttribute("srcset");
    if (!image.src.startsWith("data:")) image.removeAttribute("src");
  }
  const page = add(root, "html", ""); // 「body { … }」などの指定が効くように、同じ名前の要素に入れる
  const body = add(page, "body", "");
  const original = source.querySelector("body") ?? source;
  for (const name of ["class", "id", "style"]) if (original.hasAttribute(name)) body.setAttribute(name, original.getAttribute(name));
  body.append(...document.importNode(original, true).childNodes);
  for (const element of root.querySelectorAll("[style]")) element.style.cssText = element.getAttribute("style"); // 画面では style 属性を読み込めないため、同じ内容を別の方法で適用する
  applyStyles(root, [HTML_CSS, ...css]);
  limitLinks(root);
  return { root, page };
}

const HTML_CSS = `
  svg[viewBox] { max-width: 100%; height: auto; }
  .slide { position: relative; box-sizing: border-box; width: 1280px; height: 720px; margin-bottom: 16px; overflow: hidden; }
  html { display: block; }
  body { display: block; margin: 8px; font: 16px/1.5 "Yu Gothic", Meiryo, sans-serif; }
  img { max-width: 100%; }
`;

// ---------- Word、HTML で共通 ----------

function applyStyles(root, texts) {
  root.adoptedStyleSheets = [...texts, MARK_CSS].map((text) => {
    const sheet = new CSSStyleSheet();
    sheet.replaceSync(text);
    return sheet;
  });
}

const MARK_CSS = `
  mark { background: #ffeb3b; color: inherit; }
  ::highlight(found) { background: #ffb74d; color: #000; }
  ::highlight(found-current) { background: #f57c00; color: #000; }
`;

function limitLinks(root) {
  for (const link of root.querySelectorAll("a")) {
    const href = link.getAttribute("href") ?? "";
    if (/^(https?:|mailto:)/i.test(href)) {
      link.target = "_blank";
      link.rel = "noopener noreferrer";
    } else {
      link.removeAttribute("href");
    }
  }
}

// ---------- Office 形式で保存 ----------

const FORMATS = {
  pptx: { label: "PowerPoint", build: slidesOf },
  docx: { label: "Word", build: paperOf },
  xlsx: { label: "Excel", build: bookOf },
};
const OFFICE_FONT = "Meiryo"; // サーバーの export.py と同じ。同じ書体で測ると、折り返しの位置が変わらない

function download(data, name) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(data);
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60000);
}

/** draw は、保存する内容を holder の中に描き、その根元の要素を返す。 */
async function saveOffice(kind, draw, button) {
  button.disabled = true;
  status.textContent = `${FORMATS[kind].label} のファイルを作っています`;
  // 画面の外に、決まった幅で描いて測る。右パネルの幅や倍率に左右されない
  const holder = add(document.body, "div", "measure");
  holder.setAttribute("aria-hidden", "true");
  try {
    const root = draw(holder);
    await Promise.allSettled([...root.querySelectorAll("img")].map((image) => image.decode()));
    const title = (root.querySelector("title, h1, h2")?.textContent ?? "").replace(/[\\/:*?"<>|\s]+/g, " ").trim().slice(0, 60);
    const response = await api(`api/export/${kind}`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(await FORMATS[kind].build(root)),
    });
    if (!response.ok) throw new Error(response.status === 413 ? (await response.json()).detail : "");
    download(await response.blob(), `${title || "回答"}.${kind}`);
    status.textContent = "保存しました";
  } catch (error) {
    console.error(error);
    status.textContent = "保存できませんでした";
    alert(error.message.startsWith("内容が") ? error.message : "保存できませんでした。時間をおいて試してください。");
  } finally {
    holder.remove();
    button.disabled = false;
  }
}

const pixel = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
const colors = new Map();

/** CSS の色を RRGGBBAA にする。透明なら空。 */
function hexColor(color, opacity = 1) {
  if (!colors.has(color)) {
    pixel.canvas.width = pixel.canvas.height = 1; // 前の色を消す
    pixel.fillStyle = color;
    pixel.fillRect(0, 0, 1, 1);
    colors.set(color, [...pixel.getImageData(0, 0, 1, 1).data]);
  }
  const [r, g, b, a] = colors.get(color);
  const alpha = Math.round(a * opacity);
  return alpha ? [r, g, b, alpha].map((v) => v.toString(16).padStart(2, "0")).join("").replace(/ff$/, (m, at) => (at === 6 ? "" : m)) : "";
}

const COLOR_STOP = /((?:rgba?|color|oklch|oklab|lab|lch)\([^()]*\))\s*(-?[\d.]+%)?/g;
const SIDES = { right: 90, bottom: 180, left: 270, top: 0 };

function fillOf(style, opacity) {
  const image = style.backgroundImage;
  if (/^(repeating-)?(linear|radial|conic)-gradient/.test(image)) {
    const found = [...image.split(/,\s*(?:linear|radial|conic|url)/)[0].matchAll(COLOR_STOP)];
    const stops = found.map(([, color, at], i) => [Math.min(100, Math.max(0, at ? parseFloat(at) : (i / Math.max(1, found.length - 1)) * 100)), hexColor(color, opacity) || "ffffff00"]).slice(0, 20);
    const direction = /gradient\(\s*(?:(-?[\d.]+)deg|to ([a-z ]+))/.exec(image);
    const sides = direction?.[2]?.trim().split(" ").map((side) => SIDES[side]);
    let angle = direction?.[1] ? Number(direction[1]) : sides ? sides[0] : 180;
    if (sides?.length === 2) angle = sides.includes(0) ? (sides.includes(90) ? 45 : 315) : sides.includes(90) ? 135 : 225;
    if (stops.length) return { angle, stops: image.startsWith("linear") ? stops : [stops[0]] };
  }
  const color = hexColor(style.backgroundColor, opacity);
  return color ? { stops: [[0, color]] } : null;
}

function lineOf(style, side, opacity) {
  const width = parseFloat(style[`border${side}Width`]);
  const color = !["none", "hidden"].includes(style[`border${side}Style`]) && hexColor(style[`border${side}Color`], opacity);
  return width && color ? { color, width } : null;
}

const isPicture = (element) => ["svg", "IMG"].includes(element.tagName);

/** 文字の並びの一部として扱える要素か。中に図や、別の段落になるものがあれば違う。 */
function isInline(element) {
  if (isPicture(element)) return false;
  return element.tagName === "BR" || (getComputedStyle(element).display === "inline" && [...element.children].every(isInline));
}

/** 要素の中身を、続きの文字のまとまり（配列）と、その他の要素に分ける。 */
function split(element) {
  const parts = [];
  let group = [];
  const flush = () => {
    if (group.some((node) => node.textContent.trim())) parts.push(group);
    group = [];
  };
  for (const node of element.childNodes) {
    if (node.nodeType === Node.TEXT_NODE || (node.nodeType === Node.ELEMENT_NODE && isInline(node))) group.push(node);
    else if (node.nodeType === Node.ELEMENT_NODE) {
      flush();
      parts.push(node);
    }
  }
  flush();
  return parts;
}

/** 文字を、書式ごとの区切り（run）にする。nodes の中に段落があれば、改行で区切る。 */
function runsOf(nodes, opacity = 1) {
  const runs = [];
  const last = () => runs.at(-1)?.t.at(-1) ?? "\n";
  const lineBreak = () => { if (runs.length && last() !== "\n") runs.at(-1).t += "\n"; };
  const visit = (node) => {
    if (node.nodeType === Node.TEXT_NODE) {
      const style = getComputedStyle(node.parentElement);
      let t = node.data;
      if (!style.whiteSpace.startsWith("pre")) {
        t = t.replace(/[ \t\r\n]+/g, " ");
        if (/[ \n]/.test(last())) t = t.replace(/^ /, "");
      }
      if (style.textTransform === "uppercase") t = t.toUpperCase();
      if (!t) return;
      runs.push({
        t, size: Math.min(1000, Math.max(2, parseFloat(style.fontSize))), color: hexColor(style.color, opacity) || "ffffff00",
        bold: style.fontWeight >= 600, italic: style.fontStyle === "italic", underline: style.textDecorationLine.includes("underline"),
      });
    } else if (node.nodeType === Node.ELEMENT_NODE) {
      if (node.tagName === "BR") {
        if (runs.length) runs.at(-1).t += "\n";
        return;
      }
      const display = getComputedStyle(node).display;
      if (display === "none") return;
      if (!display.startsWith("inline")) lineBreak();
      node.childNodes.forEach(visit);
      if (!display.startsWith("inline")) lineBreak();
    }
  };
  nodes.forEach(visit);
  if (runs.length) runs.at(-1).t = runs.at(-1).t.trimEnd();
  return runs.filter((run) => run.t);
}

const alignOf = (style) => ({ center: "center", right: "right", end: "right", "-webkit-center": "center", "-webkit-right": "right" })[style.textAlign] ?? "left";

function numberOf(item) {
  const items = [...item.parentElement.children].filter((other) => other.tagName === "LI");
  return Math.max(1, (item.parentElement.start ?? 1) + items.indexOf(item));
}

function tableOf(element, opacity = 1) {
  const box = element.getBoundingClientRect();
  const edges = []; // 列の境目。結合されたセルも、どの列からどの列までかを位置で知る
  const cells = [...element.rows].map((row) => [...row.cells].map((cell) => ({ cell, rect: cell.getBoundingClientRect() })));
  for (const { rect } of cells.flat()) for (const x of [rect.left, rect.right]) if (!edges.some((edge) => Math.abs(edge - x) < 4)) edges.push(x);
  edges.sort((a, b) => a - b);
  const at = (x) => edges.findIndex((edge) => Math.abs(edge - x) < 4);
  const table = {
    cols: edges.slice(1).map((edge, i) => edge - edges[i]),
    rows: cells.map((row, r) => ({
      h: element.rows[r].getBoundingClientRect().height,
      cells: row.map(({ cell, rect }) => {
        const style = getComputedStyle(cell);
        let fill = null;
        for (let owner = cell; owner && owner !== element.parentElement && !fill; owner = owner.parentElement) fill = fillOf(getComputedStyle(owner), opacity);
        const lines = {};
        for (const side of ["Top", "Right", "Bottom", "Left"]) {
          const line = lineOf(style, side, opacity);
          if (line) lines[side[0]] = line;
        }
        return {
          runs: runsOf([...cell.childNodes], opacity), align: alignOf(style), head: cell.tagName === "TH",
          cs: Math.max(1, at(rect.right) - at(rect.left)), rs: Math.max(1, cell.rowSpan), col: at(rect.left), fill,
          pad: ["Top", "Right", "Bottom", "Left"].map((side) => parseFloat(style[`padding${side}`])), lines,
        };
      }),
    })).filter((row) => row.cells.length),
  };
  return table.cols.length && table.rows.length ? { table, box } : null;
}

const SVG_LOOK = ["fill", "fill-opacity", "stroke", "stroke-width", "stroke-opacity", "stroke-dasharray", "stroke-linecap", "stroke-linejoin", "opacity", "font-family", "font-size", "font-weight", "font-style", "text-anchor", "dominant-baseline", "stop-color", "stop-opacity", "marker-start", "marker-mid", "marker-end", "visibility", "display"];

/** 図や画像を、PNG の画像にする。描けないときは null。 */
async function pictureOf(element, opacity = 1) {
  const { width, height } = element.getBoundingClientRect();
  if (width < 1 || height < 1) return null;
  let image = element;
  if (element.tagName === "svg") {
    // 画像にすると文書の CSS が効かなくなるため、効いた結果を属性に書き写す
    const copy = element.cloneNode(true);
    const originals = [element, ...element.querySelectorAll("*")];
    [copy, ...copy.querySelectorAll("*")].forEach((node, i) => {
      const style = getComputedStyle(originals[i]);
      for (const name of SVG_LOOK) node.setAttribute(name, style.getPropertyValue(name));
      node.removeAttribute("style");
      node.removeAttribute("class");
    });
    if (!copy.hasAttribute("viewBox")) copy.setAttribute("viewBox", `0 0 ${width} ${height}`);
    copy.setAttribute("width", width * 2);
    copy.setAttribute("height", height * 2);
    image = new Image();
    image.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(new XMLSerializer().serializeToString(copy))}`;
  }
  try {
    await image.decode();
  } catch {
    return null; // 外部の画像など、画面にも出ていないもの
  }
  const canvas = document.createElement("canvas");
  const scale = Math.min(2, 4000 / Math.max(width, height));
  canvas.width = Math.max(1, Math.round(width * scale));
  canvas.height = Math.max(1, Math.round(height * scale));
  const context = canvas.getContext("2d");
  context.scale(canvas.width / width, canvas.height / height);
  const style = getComputedStyle(element);
  context.globalAlpha = opacity;
  let w = width, h = height;
  if (image === element) {
    const radius = style.borderTopLeftRadius;
    context.beginPath();
    context.roundRect(0, 0, width, height, radius.endsWith("%") ? (Math.min(width, height) * parseFloat(radius)) / 100 : parseFloat(radius));
    context.clip();
    if (["cover", "contain"].includes(style.objectFit)) {
      const zoom = Math[style.objectFit === "cover" ? "max" : "min"](width / image.naturalWidth, height / image.naturalHeight);
      [w, h] = [image.naturalWidth * zoom, image.naturalHeight * zoom];
    }
  }
  context.drawImage(image, (width - w) / 2, (height - h) / 2, w, h);
  return canvas.toDataURL("image/png").split(",")[1];
}

/** HTML を PowerPoint の部品にする。class が slide の要素 1 つが 1 枚になる。無ければ、全体を 1 枚にする。 */
async function slidesOf(root) {
  const marked = [...root.querySelectorAll(".slide")].filter((slide) => !slide.parentElement.closest(".slide"));
  const pages = marked.length ? marked : [root.querySelector("body")];
  const boxes = pages.map((page) => page.getBoundingClientRect());
  const slides = [];
  for (const page of pages) slides.push({ shapes: await shapesOf(page) });
  return { width: Math.max(100, ...boxes.map((box) => box.width)), height: Math.max(100, ...boxes.map((box) => box.height)), slides };
}

async function shapesOf(page) {
  const base = page.getBoundingClientRect();
  const place = ({ left, top, width, height }) => ({ x: left - base.left, y: top - base.top, w: width, h: height });
  const shapes = [];

  const addBox = (element, style, opacity) => {
    const rect = element.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const box = place(rect);
    const fill = fillOf(style, opacity);
    const lines = ["Top", "Right", "Bottom", "Left"].map((side) => lineOf(style, side, opacity));
    const same = lines[0] && lines.every((line) => line?.color === lines[0].color && line.width === lines[0].width);
    const corner = style.borderTopLeftRadius;
    const radius = corner.endsWith("%") ? (Math.min(box.w, box.h) * parseFloat(corner)) / 100 : parseFloat(corner);
    if (same) {
      const half = lines[0].width / 2; // CSS の枠線は内側、PowerPoint の枠線は境目の上に引かれる
      shapes.push({ x: box.x + half, y: box.y + half, w: Math.max(0, box.w - half * 2), h: Math.max(0, box.h - half * 2), fill, line: lines[0], radius });
      return;
    }
    if (fill) shapes.push({ ...box, fill, radius });
    const [top, right, bottom, left] = lines;
    if (top) shapes.push({ ...box, h: top.width, fill: { stops: [[0, top.color]] } });
    if (right) shapes.push({ ...box, x: box.x + box.w - right.width, w: right.width, fill: { stops: [[0, right.color]] } });
    if (bottom) shapes.push({ ...box, y: box.y + box.h - bottom.width, h: bottom.width, fill: { stops: [[0, bottom.color]] } });
    if (left) shapes.push({ ...box, w: left.width, fill: { stops: [[0, left.color]] } });
  };

  const addText = (element, style, group, opacity, isFirst) => {
    const runs = runsOf(group, opacity);
    if (!runs.length) return;
    const range = document.createRange();
    range.setStartBefore(group[0]);
    range.setEndAfter(group.at(-1));
    const rect = range.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const size = parseFloat(style.fontSize);
    const middles = [];
    for (const { top, height, width } of range.getClientRects()) {
      if (width && !middles.some((middle) => Math.abs(middle - top - height / 2) < size * 0.6)) middles.push(top + height / 2);
    }
    const text = { ...place(rect), runs, align: alignOf(style) };
    const wrapped = middles.length > 1;
    if (wrapped) {
      const lineHeight = parseFloat(style.lineHeight) || rect.height / middles.length;
      const height = lineHeight * middles.length;
      Object.assign(text, { wrap: true, spacing: lineHeight, y: text.y + (text.h - height) / 2, h: height });
    }
    if ((wrapped || text.align !== "left") && !style.display.includes("flex")) {
      const outer = place(element.getBoundingClientRect());
      text.x = outer.x + parseFloat(style.paddingLeft) + parseFloat(style.borderLeftWidth);
      text.w = Math.max(1, outer.x + outer.w - parseFloat(style.paddingRight) - parseFloat(style.borderRightWidth) - text.x);
    }
    if (wrapped) {
      // 書体のわずかな違いで折り返しが早まらないように、幅に少し余裕を持たせる
      const spare = size * 0.3;
      text.w += spare;
      if (text.align !== "left") text.x -= text.align === "center" ? spare / 2 : spare;
    }
    if (isFirst && style.display === "list-item" && style.listStyleType !== "none") {
      text.indent = size * 1.4;
      text.x -= text.indent;
      text.w += text.indent;
      text.bullet = element.parentElement.tagName === "OL" ? numberOf(element) : "char";
    }
    shapes.push(text);
  };

  const walk = async (element, above) => {
    const style = getComputedStyle(element);
    if (style.display === "none" || style.visibility === "hidden") return;
    const opacity = above * style.opacity;
    if (!opacity) return;
    if (isPicture(element)) {
      const image = await pictureOf(element, opacity);
      if (image) shapes.push({ ...place(element.getBoundingClientRect()), image, alt: element.getAttribute("alt") ?? element.getAttribute("aria-label") ?? "" });
      return;
    }
    if (element.tagName === "TABLE" && !element.querySelector("img, svg, table")) {
      addBox(element, style, opacity);
      const found = tableOf(element, opacity);
      if (found) shapes.push({ ...place(found.box), table: found.table });
      return;
    }
    if (style.display !== "contents") addBox(element, style, opacity);
    let isFirst = true;
    for (const part of split(element)) {
      if (Array.isArray(part)) addText(element, style, part, opacity, isFirst);
      else await walk(part, opacity);
      isFirst = false;
    }
  };
  await walk(page, 1);
  for (let owner = page.parentElement; owner && !fillOf(getComputedStyle(page), 1); owner = owner.parentElement) {
    const fill = fillOf(getComputedStyle(owner), 1); // スライドに背景が無ければ、後ろに見えている色を敷く
    if (!fill) continue;
    shapes.unshift({ x: 0, y: 0, w: base.width, h: base.height, fill });
    break;
  }
  return shapes;
}

/** 見出し、段落、箇条書き、表、図を、上から順に Word の部品にする。 */
async function paperOf(root) {
  const blocks = [];
  const walk = async (element, level, quoted) => {
    const style = getComputedStyle(element);
    const tag = element.tagName;
    if (style.display === "none" || ["STYLE", "TITLE", "HEAD"].includes(tag)) return;
    if (isPicture(element)) {
      const image = await pictureOf(element);
      if (image) blocks.push({ kind: "image", image, w: element.getBoundingClientRect().width });
    } else if (tag === "HR") blocks.push({ kind: "rule" });
    else if (tag === "TABLE" && !element.querySelector("img, svg, table")) {
      const found = tableOf(element);
      if (found) blocks.push({ kind: "table", table: found.table });
    } else if (/^H[1-6]$/.test(tag)) blocks.push({ kind: "heading", level: Number(tag[1]), runs: runsOf([...element.childNodes]) });
    else if (tag === "PRE") blocks.push({ kind: "code", runs: runsOf([...element.childNodes]) });
    else {
      const inner = tag === "UL" || tag === "OL" ? level + 1 : level;
      let isFirst = true;
      for (const part of split(element)) {
        if (Array.isArray(part)) {
          const runs = runsOf(part);
          const item = element.closest("li");
          if (item && isFirst && (tag === "LI" || element === item.firstElementChild)) blocks.push({ kind: "list", level: Math.max(1, level), number: item.parentElement.tagName === "OL" ? numberOf(item) : 0, runs });
          else if (runs.length) blocks.push({ kind: quoted || tag === "BLOCKQUOTE" ? "quote" : "text", align: alignOf(style), runs });
        } else await walk(part, inner, quoted || tag === "BLOCKQUOTE");
        isFirst = false;
      }
    }
  };
  await walk(root instanceof ShadowRoot ? root.firstElementChild : root, 0, false);
  return { blocks };
}

function bookOf(root) {
  return { sheets: [...root.querySelectorAll("table")].map((table) => ({ rows: rowsOf(table) })) };
}

const rowsOf = (table) => [...table.rows].map((row) => [...row.cells].flatMap((cell) => [cell.innerText.trim(), ...Array(cell.colSpan - 1).fill("")]));

function drawRows(holder, rows) {
  const table = add(add(holder, "div", "body"), "table", "");
  rows.forEach((row, r) => {
    const line = add(table, "tr", "");
    row.forEach((value) => add(line, r ? "td" : "th", "", value));
  });
  return table.parentElement;
}

function drawMarkdown(holder, text) {
  const body = add(holder, "div", "body");
  renderMarkdown(body, text);
  return body;
}

function drawForOffice(holder, text) {
  const { root } = buildHtml(holder, text);
  holder.style.width = root.querySelector(".slide") ? "1280px" : "960px";
  const font = new CSSStyleSheet();
  font.replaceSync(`* { font-family: ${OFFICE_FONT} !important; }`);
  root.adoptedStyleSheets = [...root.adoptedStyleSheets, font];
  return root;
}

// ---------- Word ----------

async function drawDocx(blob) {
  const host = add(add(panelBody, "div", ""), "div", ""); // 外側の枠で、文書が画面の他の部分を覆うのを防ぐ
  const root = host.attachShadow({ mode: "open" }); // 文書の見た目の指定が、画面の他の部分に及ばないようにする
  const styles = document.createElement("div");
  const body = add(root, "div", "");
  try {
    await docx.renderAsync(blob, body, styles, { ignoreFonts: true, useBase64URL: true, renderAltChunks: false, experimental: true });
  } catch {
    return null;
  }
  // 画面では style 要素を禁止しているため、同じ内容を別の方法で適用する
  const css = [...styles.querySelectorAll("style"), ...body.querySelectorAll("style")].map((style) => style.textContent);
  css.push(DOCX_CSS);
  applyStyles(root, css);
  limitLinks(root);
  const page = root.querySelector("section.docx");
  if (!page || !host.isConnected) return null;
  const width = page.offsetWidth + 24;
  showBar([], () => Math.min(1, panelBody.clientWidth / width), (zoom) => { body.style.zoom = zoom; });
  return root;
}

const DOCX_CSS = `
  .docx-wrapper { background: none; padding: 12px; display: flex; flex-direction: column; align-items: center; width: max-content; min-width: 100%; box-sizing: border-box; }
  .docx-wrapper > section.docx { background: #fff; color: #000; margin-bottom: 12px; box-shadow: 0 1px 4px rgb(0 0 0 / .35); }
`;

// ---------- Excel、CSV ----------

function showSheets(sheets) {
  const holder = add(panelBody, "div", "");
  let shown = null, key = "", counts = [], total = 0;
  const show = (sheet) => {
    shown = sheet;
    highlight([], -1);
    holder.replaceChildren(drawSheet(sheet));
    panelBody.scrollTo(0, 0);
    holder.querySelector(".marked")?.scrollIntoView({ block: "center" });
    if (key) highlight(findRanges(holder, key), -1);
  };
  const find = {
    // 開いていないシートも数え、移動するときにそのシートを開く
    find: (value) => {
      key = value;
      counts = sheets.map((sheet) => sheet.rows.reduce((sum, row) => sum + row.cells.reduce((n, cell) => (
        cell.v && !cell.covered && cell.c < sheet.cols.length ? n + positions(searchKey(cell.v), key).length : n), 0), 0));
      total = counts.reduce((sum, count) => sum + count, 0);
      return total;
    },
    show: (index) => {
      let at = 0;
      while (index >= counts[at]) index -= counts[at++];
      if (index >= 0 && sheets[at] !== shown) $("sheet-tabs").children[at].click();
      highlight(findRanges(holder, key), index);
    },
  };
  const marked = sheets.find((sheet) => sheet.rows.some((row) => row.marked));
  const tabs = sheets.length > 1 || sheets[0]?.name ? sheets.map((sheet) => ({ name: sheet.name, current: sheet === (marked ?? sheets[0]), show: () => show(sheet) })) : [];
  showBar(tabs, () => 1, (zoom) => { holder.style.zoom = zoom; });
  if (sheets.length) show(marked ?? sheets[0]);
  return { marked: !!marked, find };
}

function drawSheet(sheet) {
  const box = document.createElement("div");
  const table = add(box, "table", sheet.grid ? "sheet grid" : "sheet");
  table.style.width = `${sheet.cols.reduce((sum, col) => sum + col.w, 44)}px`;
  const group = add(table, "colgroup", "");
  add(group, "col", "").style.width = "44px";
  const names = add(add(table, "thead", ""), "tr", "");
  add(names, "th", "");
  for (const col of sheet.cols) {
    add(group, "col", "").style.width = `${col.w}px`;
    add(names, "th", "", col.n);
  }
  const body = add(table, "tbody", "");
  for (const row of sheet.rows) {
    const line = add(body, "tr", row.marked ? "marked" : "");
    if (row.h) line.style.height = `${row.h}px`;
    add(line, "th", "", row.n);
    const cells = new Map(row.cells.map((cell) => [cell.c, cell]));
    for (let c = 0; c < sheet.cols.length; c++) {
      const cell = cells.get(c);
      if (cell?.covered) continue;
      const box = add(line, "td", "");
      if (!cell) continue;
      Object.assign(box.style, cell.s);
      if (cell.rs) {
        box.rowSpan = sheet.rows.filter(({ n }) => n >= row.n && n < row.n + cell.rs).length; // 隠した行は数えない
        box.colSpan = cell.cs;
      }
      if (!cell.v) continue;
      box.title = cell.v; // 列の幅に収まらない文字も読めるようにする
      const text = add(box, "div", "", cell.v);
      // 折り返さない文字は、Excel と同じく、右の空いたセルにはみ出して見せる
      if (row.h && !cell.rs && !cell.s?.whiteSpace && !["right", "center"].includes(cell.s?.textAlign)) {
        let width = sheet.cols[c].w;
        for (let next = c + 1; next < sheet.cols.length && !cells.get(next)?.v && !cells.get(next)?.covered && !cells.get(next)?.rs; next++) width += sheet.cols[next].w;
        text.style.width = `${width - 6}px`;
      }
    }
  }
  if (sheet.truncated) add(box, "p", "", "表の一部だけを表示しています。全体はダウンロードして確認してください。");
  return box;
}

// ---------- 右パネルの横幅 ----------

const resizer = $("resizer");

function setPanelWidth(percent) {
  const width = Math.min(80, Math.max(20, percent));
  panel.style.setProperty("--panel-width", `${width}%`);
  resizer.setAttribute("aria-valuenow", String(Math.round(width)));
}

/** 右パネルの幅をこの px にしたときの、画面の余白を除いた幅に対する割合（%）。 */
function toPercent(width) {
  const { paddingLeft, paddingRight } = getComputedStyle(document.body);
  return (width / (document.body.clientWidth - parseFloat(paddingLeft) - parseFloat(paddingRight))) * 100;
}

function savePanelWidth() {
  localStorage.setItem("panel-width", resizer.getAttribute("aria-valuenow")); // 次に開いたときや、他の業務の画面でも同じ幅にする
}

let grabbed = 0; // つかんだ位置と、右パネルの左端との差
resizer.addEventListener("pointerdown", (event) => {
  if (event.button) return;
  resizer.setPointerCapture(event.pointerId);
  grabbed = event.clientX - panel.getBoundingClientRect().left;
  document.body.classList.add("resizing");
});
resizer.addEventListener("pointermove", (event) => {
  if (resizer.hasPointerCapture(event.pointerId)) setPanelWidth(toPercent(panel.getBoundingClientRect().right - event.clientX + grabbed));
});
resizer.addEventListener("lostpointercapture", () => {
  document.body.classList.remove("resizing");
  savePanelWidth();
});
resizer.addEventListener("keydown", (event) => {
  const step = { ArrowLeft: 2, ArrowRight: -2 }[event.key];
  if (!step) return;
  event.preventDefault();
  setPanelWidth(toPercent(panel.offsetWidth) + step);
  savePanelWidth();
});
setPanelWidth(Number(localStorage.getItem("panel-width")) || 45);

// ---------- 右パネルの下の、シートの切り替えと拡大・縮小 ----------

let applyZoom = () => {};
let zoom = 1;
let fit = null; // 横幅に合う倍率を求める関数。利用者が倍率を変えた後は null

function setZoom(value) {
  zoom = Math.min(3, Math.max(0.25, value));
  $("zoom").textContent = `${Math.round(zoom * 100)}%`;
  applyZoom(zoom);
}

$("zoom-in").addEventListener("click", () => { fit = null; setZoom(zoom * 1.25); });
$("zoom-out").addEventListener("click", () => { fit = null; setZoom(zoom / 1.25); });
new ResizeObserver(() => { if (fit && !panel.hidden && !$("panel-bar").hidden) setZoom(fit()); }).observe(panelBody);

function showBar(tabs, initial, apply) {
  fit = initial;
  applyZoom = apply;
  $("sheet-tabs").replaceChildren();
  for (const { name, current, show } of tabs) {
    const tab = add($("sheet-tabs"), "button", "", name);
    tab.type = "button";
    tab.setAttribute("role", "tab");
    tab.setAttribute("aria-selected", String(current));
    tab.addEventListener("click", () => {
      for (const other of $("sheet-tabs").children) other.setAttribute("aria-selected", String(other === tab));
      show();
    });
  }
  $("panel-bar").hidden = false;
  setZoom(fit());
}

// ---------- 元ファイルの中の検索 ----------

const findBox = $("find-text");
let finder = null; // 開いているファイルの探し方 { find(key, text) → 件数, show(番号) }。番号が -1 なら、どこにも移動しない
let found = { text: "", count: 0, index: -1 };
let findTurn = 0; // 検索中に別の文字を入れたり、別のファイルを開いたりしたことを知るための番号

function setFinder(value) {
  finder = value;
  findTurn += 1;
  found = { text: "", count: 0, index: -1 };
  findBox.value = "";
  $("find").hidden = !value;
  highlight([], -1);
  showFound();
}

// サーバーの _search_key と同じ。全角と半角、大文字と小文字、空白と改行の違いだけを無視する。
// 濁点を分けておくと、「ｶﾞ」のように 2 文字で書かれたものも「ガ」と同じになる
const searchKey = (text) => text.normalize("NFKD").toLowerCase().replace(/[\s\p{C}\p{Z}]/gu, "");
const ACCENT = /[\u0300-\u036f\u3099\u309a]/; // 続く文字がこれなら、「か」で「が」を見つけたことになる

function positions(text, key) {
  const result = [];
  for (let at = text.indexOf(key); key && at >= 0; at = text.indexOf(key, at)) {
    const end = at + key.length;
    if (!ACCENT.test(text[end] ?? "")) result.push(at);
    at = end;
  }
  return result;
}

async function runFind() {
  const text = findBox.value;
  if (text === found.text) return;
  const turn = ++findTurn;
  const key = searchKey(text);
  found = { text, count: 0, index: -1 };
  $("find-count").textContent = "検索中…";
  let count;
  try {
    count = await finder.find(key, text);
  } catch {
    if (turn === findTurn) {
      found.text = "";
      $("find-count").textContent = "検索できませんでした";
    }
    return;
  }
  if (turn !== findTurn) return;
  found.count = count;
  moveFound(0);
}

function moveFound(step) {
  found.index = found.count ? (Math.max(found.index, 0) + step + found.count) % found.count : -1;
  finder.show(found.index);
  showFound();
}

function showFound() {
  $("find-count").textContent = found.count ? `${found.index + 1} / ${found.count}` : searchKey(found.text) ? "見つかりません" : "";
  $("find-previous").disabled = $("find-next").disabled = !found.count;
}

let findTimer;
function findSoon() {
  clearTimeout(findTimer);
  findTimer = setTimeout(() => { if (finder) runFind(); }, 400);
}

findBox.addEventListener("input", (event) => { if (!event.isComposing) findSoon(); });
findBox.addEventListener("compositionend", findSoon);
findBox.addEventListener("keydown", (event) => {
  if (event.isComposing) return;
  if (event.key === "Enter") {
    event.preventDefault();
    if (findBox.value !== found.text) runFind();
    else if (found.count) moveFound(event.shiftKey ? -1 : 1);
  } else if (event.key === "Escape" && findBox.value) { // 1 回目は検索をやめ、2 回目で右パネルを閉じる
    event.preventDefault();
    event.stopPropagation();
    findBox.value = "";
    runFind();
  }
});
$("find-next").addEventListener("click", () => moveFound(1));
$("find-previous").addEventListener("click", () => moveFound(-1));

/** 画面に描いた文書の中を探す。 */
function pageFinder(root) {
  let ranges = [];
  return {
    find: (key) => (ranges = findRanges(root, key)).length,
    show: (index) => highlight(ranges, index),
  };
}

function findRanges(root, key) {
  if (!key) return [];
  let text = "", block = null;
  const places = [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const parent = node.parentElement;
    if (parent?.closest("style, .sheet th, .bullet")) continue;
    const current = parent?.closest("p, li, td, th, h1, h2, h3, h4, h5, h6, pre, div, body") ?? null;
    if (current !== block) { // 別の段落やセルにまたがる文字は、続きとみなさない
      text += "\n";
      places.push(null);
      block = current;
    }
    let start = 0;
    for (const letter of node.data) {
      const end = start + letter.length;
      for (const c of searchKey(letter).split("")) {
        text += c;
        places.push({ node, start, end });
      }
      start = end;
    }
  }
  return positions(text, key).map((at) => {
    const first = places[at], last = places[at + key.length - 1];
    const range = document.createRange();
    range.setStart(first.node, first.start);
    range.setEnd(last.node, last.end);
    return range;
  });
}

function highlight(ranges, index) {
  const all = new Highlight(), current = new Highlight();
  ranges.forEach((range, i) => (i === index ? current : all).add(range));
  current.priority = 1;
  CSS.highlights.set("found", all);
  CSS.highlights.set("found-current", current);
  if (!current.size) return;
  const place = ranges[index].getBoundingClientRect(), area = panelBody.getBoundingClientRect();
  if (place.top < area.top + 40 || place.bottom > area.bottom - 20) panelBody.scrollTop += place.top - area.top - area.height / 2;
  if (place.left < area.left + 50 || place.right > area.right - 20) panelBody.scrollLeft += place.left - area.left - area.width / 3;
}

/** PDF はブラウザの機能で表示するため、サーバーが探し、印を付けて返す。 */
function pdfFinder(path, showPdf, firstPage) {
  let pages = [], text = "";
  return {
    find: async (key, value) => {
      text = value;
      pages = [];
      if (!key) return 0;
      const response = await api(`${path}/find?${new URLSearchParams({ text })}`);
      if (!response.ok) throw new Error();
      pages = (await response.json()).pages;
      return pages.length;
    },
    show: (index) => {
      if (index < 0) showPdf(firstPage);
      else showPdf(pages[index], `?${new URLSearchParams({ find: text, hit: index })}`);
    },
  };
}

// ---------- 引用された箇所 ----------

// 文字と数字だけにする。改行や記号は、Dify が文書から文を取り出すときに変わることがある
const normalize = (text) => text.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");

function excerptLines(excerpt) {
  return excerpt.replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1").split("\n").map(normalize).filter(Boolean);
}

function markText(root, excerpt) {
  let text = "";
  const places = []; // text の 1 文字ごとの { node, start, end }
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    let start = 0;
    for (const letter of node.data) {
      const end = start + letter.length;
      for (const c of normalize(letter).split("")) {
        text += c;
        places.push({ node, start, end });
      }
      start = end;
    }
  }
  const spans = findSpans(text, excerptLines(excerpt));
  const ranges = new Map(); // 文字の入った要素 -> マーカーを付ける範囲
  for (const [from, to] of spans) {
    for (const { node, start, end } of places.slice(from, to)) {
      const list = ranges.get(node) ?? ranges.set(node, []).get(node);
      const last = list.at(-1);
      if (last?.span === from) last.end = end;
      else list.push({ span: from, start, end });
    }
  }
  for (const [node, list] of ranges) {
    for (const { start, end } of list.sort((a, b) => b.start - a.start)) { // 後ろから分ければ、前の位置は変わらない
      const part = node.splitText(start);
      part.splitText(end - start);
      const mark = document.createElement("mark");
      part.replaceWith(mark);
      mark.append(part);
    }
  }
  return spans.length > 0;
}

function findSpans(text, lines) {
  const whole = lines.join("");
  if (!whole) return [];
  // 同じ文が複数あると、どれが引用されたかは分からないため、すべてを選ぶ
  const all = [];
  for (let at = text.indexOf(whole); at >= 0; at = text.indexOf(whole, at + whole.length)) all.push([at, at + whole.length]);
  if (all.length) return all;
  // 完全に一致しないときは、いちばん長く一致する行を基準に、その前後の行を探す
  const known = lines.map((line, index) => ({ line, index })).filter(({ line }) => text.includes(line));
  const base = known.reduce((best, item) => (item.line.length > (best?.line.length ?? 5) ? item : best), null);
  if (!base) return [];
  const at = text.indexOf(base.line);
  const spans = [[at, at + base.line.length]];
  const reach = whole.length + 200;
  let next = spans[0][1], before = at;
  for (const { line, index } of known) {
    if (index <= base.index) continue;
    const found = text.indexOf(line, next);
    if (found < 0 || found > at + reach) continue;
    next = found + line.length;
    spans.push([found, next]);
  }
  for (const { line, index } of known.reverse()) {
    if (index >= base.index || line.length > before) continue;
    const found = text.lastIndexOf(line, before - line.length);
    if (found < 0 || found < at - reach) continue;
    before = found;
    spans.push([found, found + line.length]);
  }
  return spans;
}

function closePanel() {
  if (!opened) return;
  const button = opened;
  opened = null;
  button.classList.remove("current");
  panel.hidden = true;
  setFinder(null);
  panelBody.replaceChildren();
  button.focus();
}

$("panel-close").addEventListener("click", closePanel);
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !event.isComposing && !saveMenu.matches(":popover-open")) closePanel();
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
  clearFiles();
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
    item.querySelector(".open")?.setAttribute("aria-current", String(current));
  }
}

function addConversation({ id, name }) {
  const item = add(list, "li", "");
  item.dataset.id = id;
  const open = add(item, "button", "open", name);
  open.type = "button";
  open.title = name;
  open.addEventListener("click", () => openConversation(id));
  const rename = addButton(item, "rename", "rename", "名前を変更");
  rename.setAttribute("aria-label", `「${name}」の名前を変更`);
  rename.addEventListener("click", () => editName(item, id, name));
  const remove = add(item, "button", "delete", "×");
  remove.type = "button";
  remove.title = "削除";
  remove.setAttribute("aria-label", `「${name}」を削除`);
  remove.addEventListener("click", () => deleteConversation(id, name));
}

function editName(item, id, name) {
  const box = document.createElement("input");
  box.value = name;
  box.maxLength = 100;
  box.setAttribute("aria-label", "会話の名前");
  item.replaceChildren(box);
  box.select();
  let done = false;
  const finish = async (save) => {
    if (done) return;
    done = true;
    const value = box.value.trim();
    if (save && value && value !== name) {
      const response = await api(`api/conversations/${id}/name`, {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: value }),
      }).catch(() => null);
      if (!response?.ok) alert("名前を変更できませんでした。時間をおいて試してください。");
    }
    box.remove();
    loadConversations();
  };
  box.addEventListener("blur", () => finish(true));
  box.addEventListener("keydown", (event) => {
    if (event.isComposing) return;
    if (event.key === "Enter") finish(true);
    if (event.key === "Escape") {
      event.stopPropagation(); // 右パネルは閉じない
      finish(false);
    }
  });
}

// ---------- 会話の検索 ----------

const historyFind = $("history-find");
let historyTurn = 0;

/** 会話の名前で絞り込む。Dify には検索の API が無いため、一覧をすべて読み込んで画面側で探す。 */
async function findConversations() {
  const turn = ++historyTurn;
  while (searchKey(historyFind.value) && !more.hidden) {
    $("history-message").textContent = "検索中…";
    if (!(await loadConversations(list.lastElementChild.dataset.id)) || turn !== historyTurn) return;
  }
  filterConversations();
}

function filterConversations() {
  const key = searchKey(historyFind.value);
  let count = 0;
  for (const item of list.children) {
    item.hidden = !!key && !searchKey(item.querySelector(".open")?.title ?? "").includes(key);
    if (!item.hidden) count += 1;
  }
  $("history-message").textContent = count ? "" : key ? "見つかりません" : "まだ会話はありません";
}

historyFind.addEventListener("input", findConversations);
historyFind.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || event.isComposing || !historyFind.value) return;
  event.preventDefault();
  event.stopPropagation();
  historyFind.value = "";
  findConversations();
});

async function getJson(path) {
  const response = await api(path);
  if (!response.ok) throw new Error(response.status === 404 ? "この会話は見つかりません。" : "読み込めませんでした。時間をおいて試してください。");
  return response.json();
}

async function loadConversations(lastId = "") {
  try {
    const page = await getJson(`api/conversations${lastId && `?last_id=${lastId}`}`);
    if (list.querySelector("input")) return false; // 名前を入力している間は、一覧を作り直さない
    // 先頭を取り直すときも、「もっと見る」で読み込んだ分は残す
    const ids = new Set(page.conversations.map((c) => c.id));
    const others = [...list.children].filter((item) => !ids.has(item.dataset.id));
    const rest = !lastId && page.has_more ? others : [];
    list.replaceChildren(...(lastId ? others : []));
    page.conversations.forEach(addConversation);
    list.append(...rest);
    if (!rest.length) more.hidden = !page.has_more;
    filterConversations();
    markCurrent();
    return true;
  } catch {
    $("history-message").textContent = "会話一覧を読み込めませんでした。";
    return false;
  }
}

function addMessage(parent, id, message) {
  setMeta(addQuestion(parent, message.query, message.files), message.asked_at, message.question_tokens);
  const { column, body } = addAnswer(parent);
  body.classList.remove("waiting");
  renderMarkdown(body, message.answer);
  finishAnswer(column, body, message.answer, id, message.id, message.citations);
  addAnswerMeta(column, message.answered_at, message.answer_tokens);
  if (message.failed) add(column, "p", "error", "この回答は途中で失敗しました。");
}

async function loadMessages(id, firstId = "") {
  const current = view;
  try {
    const page = await getJson(`api/conversations/${id}/messages${firstId && `?first_id=${firstId}`}`);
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
  const response = await api(`api/conversations/${id}`, { method: "DELETE" }).catch(() => null);
  // 別の画面で削除済みなら 404 になる。どちらも一覧からは消えていてよい
  if (!response?.ok && response?.status !== 404) {
    alert("削除できませんでした。時間をおいて試してください。");
    return;
  }
  [...list.children].find((item) => item.dataset.id === id)?.remove();
  if (id === conversationId) newConversation();
  loadConversations();
}

function toggleSidebar(closed) {
  document.body.classList.toggle("sidebar-closed", closed);
  const label = closed ? "サイドバーを開く" : "サイドバーを畳む";
  const button = $("toggle-sidebar");
  button.title = label;
  button.setAttribute("aria-label", label);
  button.setAttribute("aria-expanded", String(!closed));
}

$("toggle-sidebar").addEventListener("click", () => {
  const closed = !document.body.classList.contains("sidebar-closed");
  toggleSidebar(closed);
  localStorage.setItem("sidebar-closed", closed ? "1" : ""); // 次に開いたときや、他の業務の画面でも同じ状態にする
});
toggleSidebar(!!localStorage.getItem("sidebar-closed"));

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

// ---------- 他の画面への切り替え ----------

function setUpApps(apps) {
  $("switch-app").hidden = apps.length < 2;
  $("apps").replaceChildren(...apps.map(({ id, title }) => {
    const item = document.createElement("li");
    const link = add(item, "a", "");
    link.href = `/${id}/`;
    if (id === appId) link.setAttribute("aria-current", "page");
    const icon = add(link, "img", "");
    icon.src = `/${id}/icon`;
    icon.alt = "";
    add(link, "span", "", title);
    return item;
  }));
}

function toggleApps(open) {
  $("apps").hidden = !open;
  $("switch-app").setAttribute("aria-expanded", String(open));
}

$("switch-app").addEventListener("click", () => toggleApps($("apps").hidden));
document.addEventListener("click", (event) => { if (!event.target.closest(".apps")) toggleApps(false); });
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || $("apps").hidden) return;
  toggleApps(false);
  $("switch-app").focus();
});

$("logout").addEventListener("click", async () => {
  await fetch("/auth/logout", { method: "POST" });
  location.href = `/auth/logged-out?next=${appId}`;
});

updateSend();
loadConversations();
api("api/config").then((r) => r.json()).then((config) => {
  welcome.querySelector("p").textContent = config.welcome;
  query.placeholder = config.placeholder;
  $("notice").textContent = config.notice;
  $("user-name").textContent = config.user_name;
  queryChars = config.query_chars;
  try {
    referencePattern = config.reference_pattern ? new RegExp(config.reference_pattern, "u") : null;
  } catch {
    console.error("reference_pattern の書き方が正しくありません");
  }
  setUpApps(config.apps);
  setUpAttachments(config.attachments);
  updateSend();
  query.focus();
});
