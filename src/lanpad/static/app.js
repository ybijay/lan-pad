/* LAN Pad browser client. Plain JavaScript, no build step. */
(() => {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const PAD = "main";

  // ---------- Device identity ----------
  function defaultDeviceName() {
    const ua = navigator.userAgent;
    const os = /Windows/i.test(ua) ? "Windows PC"
      : /iPhone/i.test(ua) ? "iPhone"
      : /iPad/i.test(ua) ? "iPad"
      : /Mac/i.test(ua) ? "Mac"
      : /Android/i.test(ua) ? "Android"
      : /Linux/i.test(ua) ? "Linux PC" : "Device";
    return `${os} ${Math.random().toString(36).slice(2, 4).toUpperCase()}`;
  }
  function loadDevice() {
    try {
      const d = JSON.parse(localStorage.getItem("lanpad.device") || "null");
      if (d && /^[A-Za-z0-9_-]{1,64}$/.test(d.id) && d.name) return d;
    } catch { /* ignore */ }
    const rand = crypto.getRandomValues(new Uint8Array(12));
    const d = { id: Array.from(rand, (b) => b.toString(16).padStart(2, "0")).join(""), name: defaultDeviceName() };
    localStorage.setItem("lanpad.device", JSON.stringify(d));
    return d;
  }
  const device = loadDevice();

  // ---------- Helpers ----------
  function hue(str) {
    let h = 0;
    for (const ch of str) h = (h * 31 + ch.codePointAt(0)) % 360;
    return h;
  }
  function paintAvatar(el, id, name) {
    el.textContent = (name.trim()[0] || "?").toUpperCase();
    el.style.setProperty("--av", `hsl(${hue(id)} 62% 55%)`);
  }
  function relTime(ts) {
    const s = Math.max(0, Date.now() / 1000 - ts);
    if (s < 45) return "just now";
    if (s < 3600) return `${Math.round(s / 60)} min ago`;
    if (s < 86400) return `${Math.round(s / 3600)} h ago`;
    return new Date(ts * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  }
  function absTime(ts) {
    return new Date(ts * 1000).toLocaleString();
  }

  // Must match lanpad/detect.py
  const MD_SIGNALS = [
    [/^#{1,6}\s+\S/m, 1],
    [/^\s*[-*+]\s+\S/m, 1],
    [/^\s*\d+[.)]\s+\S/m, 1],
    [/^>\s?\S/m, 1],
    [/\[[^\]\n]+\]\([^)\s]+\)/, 1],
    [/(\*\*|__)[^\s*_][^\n]*?\1/, 1],
    [/`[^`\n]+`/, 1],
    [/^- \[[ xX]\] /m, 1],
    [/^(```|~~~)/m, 2],
    [/^\s*\|.+\|\s*\n\s*\|[\s:|-]+\|\s*$/m, 2],
  ];
  function looksLikeMarkdown(text) {
    let score = 0;
    for (const [re, w] of MD_SIGNALS) if (re.test(text)) score += w;
    return score >= 2;
  }

  // Links in rendered Markdown open in a new tab.
  DOMPurify.addHook("afterSanitizeAttributes", (node) => {
    if (node.tagName === "A" && node.getAttribute("href")) {
      node.setAttribute("target", "_blank");
      node.setAttribute("rel", "noopener noreferrer");
    }
  });
  function renderMarkdown(text) {
    return DOMPurify.sanitize(marked.parse(text, { gfm: true, breaks: true }));
  }
  const URL_RE = /\bhttps?:\/\/[^\s<>"')\]]+/g;
  function renderPlain(el, text) {
    el.textContent = "";
    let last = 0;
    for (const m of text.matchAll(URL_RE)) {
      el.append(text.slice(last, m.index));
      const a = document.createElement("a");
      a.href = a.textContent = m[0];
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      el.append(a);
      last = m.index + m[0].length;
    }
    el.append(text.slice(last));
  }

  async function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return;
    }
    // Plain HTTP on a LAN address is not a secure context; use the old way.
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.cssText = "position:fixed;top:-1000px;opacity:0";
    document.body.append(ta);
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    if (!ok) throw new Error("copy failed");
  }

  function fmtSize(n) {
    if (n < 1024) return `${n} B`;
    const units = ["KB", "MB", "GB"];
    let i = -1;
    do { n /= 1024; i++; } while (n >= 1024 && i < units.length - 1);
    return `${n < 10 ? n.toFixed(1) : Math.round(n)} ${units[i]}`;
  }
  function fileExt(name) {
    const m = /\.([A-Za-z0-9]{1,5})$/.exec(name || "");
    return m ? m[1] : "file";
  }
  const contentUrl = (card, download) =>
    `/api/cards/${encodeURIComponent(card.id)}/content${download ? "?download=1" : ""}`;

  function toast(msg) {
    const el = document.createElement("div");
    el.className = "toast";
    el.textContent = msg;
    $("#toasts").append(el);
    setTimeout(() => { el.classList.add("out"); setTimeout(() => el.remove(), 260); }, 2600);
  }

  // ---------- Feed ----------
  const feed = $("#feed");
  const tpl = $("#card-tpl");
  const cards = new Map(); // id -> element

  function updateEmpty() {
    $("#empty").hidden = cards.size > 0;
  }

  function buildCard(card, { fresh = false } = {}) {
    const el = tpl.content.firstElementChild.cloneNode(true);
    el.dataset.id = card.id;
    if (fresh) el.classList.add("fresh");
    paintAvatar(el.querySelector(".avatar"), card.sender_id, card.sender_name);
    el.querySelector(".who").textContent = card.sender_id === device.id ? `${card.sender_name} (you)` : card.sender_name;
    const when = el.querySelector(".when");
    when.dataset.ts = card.created_at;
    when.textContent = relTime(card.created_at);
    when.title = absTime(card.created_at);
    when.dateTime = new Date(card.created_at * 1000).toISOString();
    el.querySelector(".badge").textContent =
      { markdown: "MD", text: "Text", image: "Image", file: "File" }[card.kind] || card.kind;

    const body = el.querySelector(".card-body");
    const rawBtn = el.querySelector(".raw-toggle");
    const isFile = card.kind === "image" || card.kind === "file";
    if (isFile) {
      el.querySelector(".copy").hidden = true;
      const dl = el.querySelector(".download");
      dl.hidden = false;
      dl.href = contentUrl(card, true);
      dl.download = card.file_name || "";
    }
    if (card.kind === "image") {
      body.classList.add("image");
      const link = document.createElement("a");
      link.href = contentUrl(card, false);
      link.target = "_blank";
      link.rel = "noopener";
      const img = document.createElement("img");
      img.src = contentUrl(card, false);
      img.alt = card.file_name || "Shared image";
      img.loading = "lazy";
      link.append(img);
      const cap = document.createElement("div");
      cap.className = "image-caption";
      cap.textContent = `${card.file_name} · ${fmtSize(card.size)}`;
      body.append(link, cap);
    } else if (card.kind === "file") {
      body.classList.add("file");
      const row = document.createElement("a");
      row.className = "file-row";
      row.href = contentUrl(card, true);
      row.download = card.file_name || "";
      const icon = document.createElement("span");
      icon.className = "file-icon";
      icon.textContent = fileExt(card.file_name);
      const meta = document.createElement("span");
      meta.className = "file-meta";
      const nm = document.createElement("span");
      nm.className = "file-name";
      nm.textContent = card.file_name;
      const sz = document.createElement("span");
      sz.className = "file-size";
      sz.textContent = `${fmtSize(card.size)}${card.mime ? " · " + card.mime : ""}`;
      meta.append(nm, sz);
      row.append(icon, meta);
      body.append(row);
    } else if (card.kind === "markdown") {
      body.classList.add("md");
      body.innerHTML = renderMarkdown(card.text);
      rawBtn.hidden = false;
      rawBtn.setAttribute("aria-pressed", "false");
      rawBtn.addEventListener("click", () => {
        const raw = rawBtn.getAttribute("aria-pressed") !== "true";
        rawBtn.setAttribute("aria-pressed", String(raw));
        rawBtn.title = raw ? "Show formatted" : "Show raw Markdown";
        body.classList.toggle("md", !raw);
        body.classList.toggle("raw", raw);
        if (raw) body.textContent = card.text; else body.innerHTML = renderMarkdown(card.text);
      });
    } else {
      body.classList.add("text");
      renderPlain(body, card.text);
    }

    const copyBtn = el.querySelector(".copy");
    copyBtn.addEventListener("click", async () => {
      try {
        await copyText(card.text);
        copyBtn.classList.add("done");
        copyBtn.innerHTML = '<svg viewBox="0 0 24 24"><path d="M5 12l5 5 9-10"/></svg>';
        setTimeout(() => {
          copyBtn.classList.remove("done");
          copyBtn.innerHTML = '<svg viewBox="0 0 24 24"><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/></svg>';
        }, 1400);
      } catch {
        toast("Couldn't copy. Select the text and copy it instead.");
      }
    });

    // Two-step delete: first click arms, second click deletes.
    const delBtn = el.querySelector(".delete");
    const delIcon = delBtn.innerHTML;
    let armTimer = null;
    delBtn.addEventListener("click", async () => {
      if (!delBtn.classList.contains("armed")) {
        delBtn.classList.add("armed");
        delBtn.textContent = "Delete?";
        armTimer = setTimeout(() => { delBtn.classList.remove("armed"); delBtn.innerHTML = delIcon; }, 3000);
        return;
      }
      clearTimeout(armTimer);
      const res = await fetch(`/api/cards/${encodeURIComponent(card.id)}`, { method: "DELETE" });
      if (!res.ok && res.status !== 404) toast("Couldn't delete that card.");
      else removeCard(card.id);
    });

    // Collapse very long cards.
    requestAnimationFrame(() => {
      if (!isFile && body.scrollHeight > 420) {
        body.classList.add("clamped");
        const more = document.createElement("button");
        more.type = "button";
        more.className = "more";
        more.textContent = "Show more";
        more.addEventListener("click", () => {
          const clamped = body.classList.toggle("clamped");
          more.textContent = clamped ? "Show more" : "Show less";
        });
        el.append(more);
      }
    });
    return el;
  }

  function addCard(card, opts = {}) {
    if (cards.has(card.id)) return;
    const el = buildCard(card, opts);
    // Keep newest first, by id (ids sort by time).
    let before = null;
    for (const [id, other] of cards) {
      if (id < card.id && (!before || id > before.dataset.id)) before = other;
    }
    if (before) feed.insertBefore(el, before); else feed.append(el);
    cards.set(card.id, el);
    if (opts.fresh) setTimeout(() => el.classList.remove("fresh"), 4000);
    updateEmpty();
  }

  function removeCard(id) {
    const el = cards.get(id);
    if (!el) return;
    cards.delete(id);
    el.classList.add("leaving");
    setTimeout(() => el.remove(), 200);
    updateEmpty();
  }

  async function loadCards() {
    const res = await fetch(`/api/cards?pad=${PAD}`);
    if (!res.ok) return;
    const { cards: list } = await res.json();
    const keep = new Set(list.map((c) => c.id));
    for (const id of [...cards.keys()]) if (!keep.has(id)) removeCard(id);
    for (const c of list) addCard(c);
    updateEmpty();
  }

  setInterval(() => {
    for (const t of document.querySelectorAll(".when[data-ts]")) t.textContent = relTime(Number(t.dataset.ts));
  }, 30000);

  // ---------- Sending ----------
  const input = $("#input");
  const sendBtn = $("#send");
  const kindBtns = [...document.querySelectorAll(".kind-toggle button")];
  let kindChosenByUser = false;

  function setKind(kind) {
    for (const b of kindBtns) b.setAttribute("aria-checked", String(b.dataset.kind === kind));
  }
  function currentKind() {
    return kindBtns.find((b) => b.getAttribute("aria-checked") === "true").dataset.kind;
  }
  for (const b of kindBtns) {
    b.addEventListener("click", () => { kindChosenByUser = true; setKind(b.dataset.kind); input.focus(); });
  }

  function autosize() {
    input.style.height = "auto";
    input.style.height = `${input.scrollHeight}px`;
  }
  input.addEventListener("input", () => {
    autosize();
    sendBtn.disabled = !input.value.trim();
    if (!kindChosenByUser) setKind(looksLikeMarkdown(input.value) ? "markdown" : "text");
  });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      $("#composer").requestSubmit();
    }
  });

  async function share(text, kind) {
    const form = new FormData();
    form.append("text", text);
    form.append("sender_id", device.id);
    form.append("sender_name", device.name);
    form.append("pad", PAD);
    if (kind) form.append("kind", kind);
    const res = await fetch("/api/cards", { method: "POST", body: form });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || `HTTP ${res.status}`);
    }
    const card = await res.json();
    addCard(card, { fresh: true });
    return card;
  }

  $("#composer").addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = input.value;
    if (!text.trim()) return;
    sendBtn.disabled = true;
    try {
      await share(text, currentKind());
      input.value = "";
      kindChosenByUser = false;
      setKind("text");
      autosize();
    } catch (err) {
      toast(`Couldn't share: ${err.message}`);
      sendBtn.disabled = false;
    }
  });

  // ---------- Files ----------
  let maxFileBytes = 1024 ** 3;
  fetch("/api/info").then((r) => r.json()).then((i) => { if (i.max_file_bytes) maxFileBytes = i.max_file_bytes; }).catch(() => {});

  function uploadPlaceholder(file) {
    const el = document.createElement("article");
    el.className = "card uploading";
    el.innerHTML = '<header class="card-head"><span class="avatar"></span><span class="who"></span><span class="when">uploading</span></header>' +
      '<div class="file-row"><span class="file-icon"></span><span class="file-meta"><span class="file-name"></span><span class="file-size"></span></span></div>' +
      '<div class="progress"><span></span></div><div class="upload-status"></div>';
    paintAvatar(el.querySelector(".avatar"), device.id, device.name);
    el.querySelector(".who").textContent = `${device.name} (you)`;
    el.querySelector(".file-icon").textContent = fileExt(file.name);
    el.querySelector(".file-name").textContent = file.name || "Pasted image";
    el.querySelector(".file-size").textContent = fmtSize(file.size);
    feed.prepend(el);
    $("#empty").hidden = true;
    return el;
  }

  function uploadFile(file) {
    if (file.size > maxFileBytes) {
      toast(`${file.name} is over the ${fmtSize(maxFileBytes)} limit`);
      return;
    }
    const ph = uploadPlaceholder(file);
    const bar = ph.querySelector(".progress > span");
    const status = ph.querySelector(".upload-status");
    const form = new FormData();
    form.append("sender_id", device.id);
    form.append("sender_name", device.name);
    form.append("pad", PAD);
    form.append("file", file, file.name || "pasted-image.png");
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/cards");
    xhr.responseType = "json";
    xhr.upload.addEventListener("progress", (e) => {
      if (!e.lengthComputable) return;
      const pct = Math.round((e.loaded / e.total) * 100);
      bar.style.width = `${pct}%`;
      status.textContent = `${pct}% · ${fmtSize(e.loaded)} of ${fmtSize(e.total)}`;
    });
    xhr.addEventListener("load", () => {
      if (xhr.status === 201) {
        ph.remove();
        addCard(xhr.response, { fresh: true });
      } else {
        fail((xhr.response && xhr.response.detail) || `HTTP ${xhr.status}`);
      }
    });
    xhr.addEventListener("error", () => fail("connection lost"));
    function fail(why) {
      ph.classList.add("failed");
      status.textContent = `Upload failed: ${why}. Click to dismiss.`;
      ph.addEventListener("click", () => { ph.remove(); updateEmpty(); }, { once: true });
    }
    xhr.send(form);
  }
  function uploadFiles(files) {
    for (const f of files) uploadFile(f);
  }

  $("#attach").addEventListener("click", () => $("#file-input").click());
  $("#file-input").addEventListener("change", (e) => {
    uploadFiles([...e.target.files]);
    e.target.value = "";
  });

  // Drop anywhere on the page.
  const overlay = $("#drop-overlay");
  let dragDepth = 0;
  const hasFiles = (e) => e.dataTransfer && [...e.dataTransfer.types].includes("Files");
  window.addEventListener("dragenter", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    dragDepth++;
    overlay.hidden = false;
  });
  window.addEventListener("dragover", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
  });
  window.addEventListener("dragleave", (e) => {
    if (!hasFiles(e)) return;
    if (--dragDepth <= 0) { dragDepth = 0; overlay.hidden = true; }
  });
  window.addEventListener("drop", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    dragDepth = 0;
    overlay.hidden = true;
    uploadFiles([...e.dataTransfer.files]);
  });

  // Paste anywhere outside a text field shares straight away.
  // Pasted files and screenshots are shared even from inside the text box.
  document.addEventListener("paste", (e) => {
    const cd = e.clipboardData;
    const files = cd ? [...cd.files] : [];
    // Rich text copied from Office or a web page can carry a picture of
    // itself as well; in that case the text is what the user meant.
    const richText = cd && cd.getData("text/plain").trim() && cd.types.includes("text/html");
    if (files.length && !richText) {
      e.preventDefault();
      uploadFiles(files);
    }
  }, true);
  document.addEventListener("paste", async (e) => {
    if (e.defaultPrevented) return;
    const t = e.target;
    if (t instanceof HTMLElement && (t.closest("textarea, input, [contenteditable]"))) return;
    const text = e.clipboardData && e.clipboardData.getData("text/plain");
    if (!text || !text.trim()) return;
    e.preventDefault();
    try {
      await share(text, null);
      toast("Shared from clipboard");
    } catch (err) {
      toast(`Couldn't share: ${err.message}`);
    }
  });

  // ---------- Device name ----------
  function paintDevice() {
    $("#device-name").textContent = device.name;
    paintAvatar($("#device-avatar"), device.id, device.name);
  }
  paintDevice();
  const dialog = $("#rename-dialog");
  $("#device-btn").addEventListener("click", () => {
    $("#rename-input").value = device.name;
    dialog.showModal();
    $("#rename-input").select();
  });
  $("#rename-cancel").addEventListener("click", () => dialog.close());
  $("#rename-form").addEventListener("submit", () => {
    const name = $("#rename-input").value.trim().replace(/\s+/g, " ").slice(0, 40);
    if (!name) return;
    device.name = name;
    localStorage.setItem("lanpad.device", JSON.stringify(device));
    paintDevice();
    send({ type: "rename", name });
  });

  // ---------- Presence ----------
  let devices = [];
  function paintPresence() {
    $("#presence-count").textContent = devices.length;
    const list = $("#presence-list");
    list.textContent = "";
    for (const d of devices) {
      const row = document.createElement("div");
      row.className = "row";
      const av = document.createElement("span");
      av.className = "avatar sm";
      paintAvatar(av, d.id, d.name);
      const name = document.createElement("span");
      name.textContent = d.name;
      row.append(av, name);
      if (d.id === device.id) {
        const you = document.createElement("span");
        you.className = "you";
        you.textContent = "this device";
        row.append(you);
      }
      list.append(row);
    }
  }
  $("#presence").addEventListener("click", (e) => {
    e.stopPropagation();
    const list = $("#presence-list");
    list.hidden = !list.hidden;
    $("#presence").setAttribute("aria-expanded", String(!list.hidden));
  });
  document.addEventListener("click", () => { $("#presence-list").hidden = true; });

  // ---------- Unread count in the tab title ----------
  let unread = 0;
  function paintTitle() { document.title = unread ? `(${unread}) LAN Pad` : "LAN Pad"; }
  document.addEventListener("visibilitychange", () => { if (!document.hidden) { unread = 0; paintTitle(); } });

  // ---------- Auto-save incoming files ----------
  const autosaveBtn = $("#autosave");
  let autosave = localStorage.getItem("lanpad.autosave") !== "off";
  function paintAutosave() { autosaveBtn.setAttribute("aria-checked", String(autosave)); }
  paintAutosave();
  autosaveBtn.addEventListener("click", () => {
    autosave = !autosave;
    localStorage.setItem("lanpad.autosave", autosave ? "on" : "off");
    paintAutosave();
    toast(autosave ? "Incoming files will save to Downloads" : "Auto-save is off");
  });
  function autoDownload(card) {
    const a = document.createElement("a");
    a.href = contentUrl(card, true);
    a.download = card.file_name || "";
    document.body.append(a);
    a.click();
    a.remove();
  }

  // ---------- Live connection ----------
  let ws = null;
  let retry = 0;
  function send(msg) {
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg));
  }
  function connect() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const qs = new URLSearchParams({ device_id: device.id, name: device.name });
    ws = new WebSocket(`${proto}://${location.host}/ws?${qs}`);
    ws.addEventListener("open", () => {
      retry = 0;
      $("#status-dot").classList.add("live");
      loadCards(); // catch up on anything missed while offline
    });
    ws.addEventListener("message", (e) => {
      const msg = JSON.parse(e.data);
      if (msg.type === "card.created") {
        const mine = msg.card.sender_id === device.id;
        addCard(msg.card, { fresh: !mine });
        if (!mine) {
          const isFile = msg.card.kind === "image" || msg.card.kind === "file";
          if (isFile && autosave) autoDownload(msg.card);
          toast(isFile && autosave ? `Saved ${msg.card.file_name} from ${msg.card.sender_name}` : `New from ${msg.card.sender_name}`);
          if (document.hidden) { unread += 1; paintTitle(); }
        }
      } else if (msg.type === "card.deleted") {
        removeCard(msg.id);
      } else if (msg.type === "presence") {
        devices = msg.devices;
        paintPresence();
      }
    });
    ws.addEventListener("close", () => {
      $("#status-dot").classList.remove("live");
      const delay = Math.min(10000, 500 * 2 ** retry++);
      setTimeout(connect, delay);
    });
  }

  // Keep idle connections alive through home routers.
  setInterval(() => send({ type: "ping" }), 25000);

  loadCards();
  connect();
  input.focus();
})();
