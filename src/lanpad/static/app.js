/* LAN Pad browser client. Plain JavaScript, no build step. */
(() => {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const MAIN = "main";

  // ---------- Saved access tokens ----------
  function jsonStore(storage, key) {
    let data = {};
    try { data = JSON.parse(storage.getItem(key) || "{}") || {}; } catch { /* ignore */ }
    return {
      get: (id) => data[id],
      set(id, value) { data[id] = value; storage.setItem(key, JSON.stringify(data)); },
      drop(id) { delete data[id]; storage.setItem(key, JSON.stringify(data)); },
    };
  }
  const padTokens = jsonStore(localStorage, "lanpad.padTokens");
  const padOwners = jsonStore(localStorage, "lanpad.padOwners");
  const cardTokens = jsonStore(sessionStorage, "lanpad.cardTokens"); // until the tab closes
  const cardOwners = jsonStore(localStorage, "lanpad.cardOwners");

  let PAD = (/[#&]pad=([A-Za-z0-9_-]+)/.exec(location.hash) || [])[1] || localStorage.getItem("lanpad.pad") || MAIN;
  let pads = [{ id: MAIN, name: "Main", locked: false }];
  // A pad token carries the key of an encrypted pad; the owner token only lets
  // this device rename, re-PIN or delete a pad it created (and opens older pads).
  const padAccess = (id = PAD) => padTokens.get(id) || padOwners.get(id);
  const cardAccess = (id) => cardTokens.get(id) || cardOwners.get(id);

  class ApiError extends Error {
    constructor(status, detail) { super(detail || `HTTP ${status}`); this.status = status; }
  }
  async function api(path, { method = "GET", form = null, headers = {}, pad = PAD } = {}) {
    const h = { ...headers };
    const t = padAccess(pad);
    if (t) h["X-Pad-Token"] = t;
    const res = await fetch(path, { method, body: form, headers: h });
    if (res.status === 401) { showJoin(); throw new ApiError(401, "Join PIN required"); }
    const data = res.status === 204 ? null : await res.json().catch(() => null);
    if (!res.ok) throw new ApiError(res.status, data && data.detail);
    return data;
  }
  function formOf(fields) {
    const f = new FormData();
    for (const [k, v] of Object.entries(fields)) if (v !== undefined && v !== null) f.append(k, v);
    return f;
  }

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
  function contentUrl(card, download) {
    const q = new URLSearchParams();
    if (download) q.set("download", "1");
    const pt = padAccess(card.pad_id);
    if (pt) q.set("pt", pt);
    const ct = cardAccess(card.id);
    if (card.locked && ct) q.set("ct", ct);
    const qs = q.toString();
    return `/api/cards/${encodeURIComponent(card.id)}/content${qs ? "?" + qs : ""}`;
  }
  const LOCK_SVG = '<svg viewBox="0 0 24 24"><rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg>';
  const isRedacted = (card) => card.locked && card.text == null && card.file_name == null;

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
    const redacted = isRedacted(card);
    if (card.locked) {
      const badge = el.querySelector(".badge");
      badge.classList.add("lock");
      badge.innerHTML = LOCK_SVG;
      badge.append(redacted ? "Locked" : "Unlocked");
      badge.title = redacted ? "Locked with a PIN" : "Locked with a PIN; visible to you";
    }
    if (redacted) {
      el.dataset.redacted = "1";
      el.querySelector(".copy").hidden = true;
      body.innerHTML = `<div class="locked-body"><span class="lock-art">${LOCK_SVG}</span>` +
        '<span class="lock-msg"></span><form><input type="password" inputmode="numeric" maxlength="8" placeholder="PIN" aria-label="PIN" required><button>Unlock</button></form></div>';
      body.querySelector(".lock-msg").textContent = `${card.sender_name} locked this ${card.kind === "image" ? "image" : card.kind === "file" ? "file" : "note"} with a PIN.`;
      const form = body.querySelector("form");
      const pinInput = form.querySelector("input");
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          await unlockCard(card, { pin: pinInput.value });
        } catch (err) {
          pinInput.value = "";
          form.classList.remove("shake"); void form.offsetWidth; form.classList.add("shake");
          toast(err.message);
        }
      });
      if (cardAccess(card.id)) {
        // We unlocked or created it before: open it without asking again.
        queueMicrotask(() => unlockCard(card, {}).catch(() => {}));
      }
    } else if (isFile) {
      el.querySelector(".copy").hidden = true;
      const dl = el.querySelector(".download");
      dl.hidden = false;
      dl.href = contentUrl(card, true);
      dl.download = card.file_name || "";
    }
    if (redacted) {
      // The locked placeholder is already in place.
    } else if (card.kind === "image") {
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
      const headers = {};
      if (cardTokens.get(card.id)) headers["X-Card-Token"] = cardTokens.get(card.id);
      if (cardOwners.get(card.id)) headers["X-Owner-Token"] = cardOwners.get(card.id);
      try {
        await api(`/api/cards/${encodeURIComponent(card.id)}`, { method: "DELETE", headers, pad: card.pad_id });
        removeCard(card.id);
      } catch (err) {
        if (err.status === 404) removeCard(card.id);
        else toast(err.status === 403 ? "Unlock this card with its PIN first." : "Couldn't delete that card.");
        delBtn.classList.remove("armed");
        delBtn.innerHTML = delIcon;
      }
    });

    // Collapse very long cards.
    requestAnimationFrame(() => {
      if (!isFile && !redacted && body.scrollHeight > 420) {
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

  async function unlockCard(card, { pin }) {
    const owner = cardOwners.get(card.id);
    const form = formOf({ owner: owner || "", pin: pin || "" });
    let res;
    try {
      res = await api(`/api/cards/${encodeURIComponent(card.id)}/unlock`, { method: "POST", form, pad: card.pad_id });
    } catch (err) {
      if (!pin && err.status === 403) cardTokens.drop(card.id); // a saved token no longer works
      throw err.status === 403 ? new Error("Wrong PIN") : err;
    }
    if (res.token) cardTokens.set(card.id, res.token);
    if (res.owner_token) cardOwners.set(card.id, res.owner_token); // now with the card's key
    addCard(res.card);
    return res.card;
  }

  function addCard(card, opts = {}) {
    if (card.pad_id && card.pad_id !== PAD) return;
    const existing = cards.get(card.id);
    if (existing) {
      // Swap a locked placeholder for the unlocked card.
      if (existing.dataset.redacted && !isRedacted(card)) {
        const el = buildCard(card, opts);
        existing.replaceWith(el);
        cards.set(card.id, el);
      }
      return;
    }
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
    const pad = PAD;
    let list;
    try {
      ({ cards: list } = await api(`/api/cards?pad=${encodeURIComponent(pad)}`));
    } catch (err) {
      if (err.status === 403 || err.status === 404) lostPad(pad, err.status);
      return;
    }
    if (pad !== PAD) return;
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

  function rememberCard(card) {
    if (card.token) cardTokens.set(card.id, card.token);
    if (card.owner_token) cardOwners.set(card.id, card.owner_token);
  }

  async function share(text, kind) {
    const pin = lockPin();
    if (pin === false) throw new Error("PIN must be 4 to 8 digits");
    const form = formOf({ text, sender_id: device.id, sender_name: device.name, pad: PAD, kind: kind || null, pin: pin || null });
    const card = await api("/api/cards", { method: "POST", form });
    rememberCard(card);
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
      setLock(false);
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

  function uploadFile(file, pin) {
    if (file.size > maxFileBytes) {
      toast(`${file.name} is over the ${fmtSize(maxFileBytes)} limit`);
      return;
    }
    const pad = PAD;
    const ph = uploadPlaceholder(file);
    const bar = ph.querySelector(".progress > span");
    const status = ph.querySelector(".upload-status");
    const form = new FormData();
    form.append("sender_id", device.id);
    form.append("sender_name", device.name);
    form.append("pad", pad);
    if (pin) form.append("pin", pin);
    form.append("file", file, file.name || "pasted-image.png");
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/cards");
    if (padAccess(pad)) xhr.setRequestHeader("X-Pad-Token", padAccess(pad));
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
        rememberCard(xhr.response);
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
    const pin = lockPin();
    if (pin === false) { toast("PIN must be 4 to 8 digits"); return; }
    for (const f of files) uploadFile(f, pin);
    if (files.length) setLock(false);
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
      name.className = "who-col";
      const nm = document.createElement("span");
      nm.textContent = d.name;
      name.append(nm);
      if (d.address) {
        // Tells apart devices with the same name, e.g. one browser via localhost and one via the LAN address.
        const addr = document.createElement("small");
        addr.textContent = d.address;
        name.append(addr);
      }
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
      subscribe();
      loadCards(); // catch up on anything missed while offline
      loadPads();
    });
    ws.addEventListener("message", (e) => {
      const msg = JSON.parse(e.data);
      if (msg.type === "card.created") {
        const mine = msg.card.sender_id === device.id;
        addCard(msg.card, { fresh: !mine });
        if (!mine) {
          const isFile = (msg.card.kind === "image" || msg.card.kind === "file") && !isRedacted(msg.card);
          if (isFile && autosave) autoDownload(msg.card);
          toast(isFile && autosave ? `Saved ${msg.card.file_name} from ${msg.card.sender_name}` : `New from ${msg.card.sender_name}`);
          if (document.hidden) { unread += 1; paintTitle(); }
        }
      } else if (msg.type === "card.deleted") {
        removeCard(msg.id);
      } else if (msg.type === "pads.changed") {
        loadPads();
      } else if (msg.type === "pad.locked" && msg.pad === PAD && changingPin !== PAD) {
        lostPad(PAD, 403);
      } else if (msg.type === "pad.deleted" && msg.pad === PAD) {
        lostPad(PAD, 404);
      } else if (msg.type === "presence") {
        devices = msg.devices;
        paintPresence();
      }
    });
    ws.addEventListener("close", (e) => {
      if (e.code === 1008) { checkJoin(); return; } // the join PIN changed or is missing
      $("#status-dot").classList.remove("live");
      const delay = Math.min(10000, 500 * 2 ** retry++);
      setTimeout(connect, delay);
    });
  }

  // Keep idle connections alive through home routers.
  setInterval(() => send({ type: "ping" }), 25000);

  function subscribe() {
    send({ type: "subscribe", pad: PAD, token: padAccess() || null });
  }

  // ---------- Composer lock ----------
  const lockBtn = $("#lock-btn");
  const lockInput = $("#lock-pin");
  function setLock(on) {
    lockBtn.setAttribute("aria-pressed", String(on));
    lockBtn.title = on ? "This will be locked with the PIN you type" : "Lock with a PIN";
    lockInput.hidden = !on;
    if (!on) lockInput.value = "";
  }
  /** null = not locked, false = invalid PIN, string = PIN */
  function lockPin() {
    if (lockBtn.getAttribute("aria-pressed") !== "true") return null;
    const pin = lockInput.value.trim();
    return /^\d{4,8}$/.test(pin) ? pin : false;
  }
  lockBtn.addEventListener("click", () => {
    const on = lockBtn.getAttribute("aria-pressed") !== "true";
    setLock(on);
    if (on) lockInput.focus(); else input.focus();
  });
  lockInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); $("#composer").requestSubmit(); }
  });

  // ---------- PIN prompt ----------
  const pinDialog = $("#pin-dialog");
  let pinResolve = null;
  /** Ask for a PIN; `attempt(pin)` throws on a wrong PIN. Resolves true when it worked. */
  function askPin(title, text, attempt) {
    $("#pin-title").textContent = title;
    $("#pin-text").textContent = text;
    $("#pin-input").value = "";
    $("#pin-error").textContent = "";
    pinDialog.showModal();
    $("#pin-input").focus();
    return new Promise((resolve) => {
      pinResolve = { resolve, attempt };
    });
  }
  $("#pin-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const { resolve, attempt } = pinResolve || {};
    if (!attempt) return;
    try {
      await attempt($("#pin-input").value.trim());
      pinResolve = null;
      pinDialog.close();
      resolve(true);
    } catch (err) {
      $("#pin-error").textContent = err.status === 403 ? "Wrong PIN" : err.message;
      $("#pin-input").select();
    }
  });
  function cancelPin() {
    if (pinResolve) { pinResolve.resolve(false); pinResolve = null; }
    pinDialog.close();
  }
  $("#pin-cancel").addEventListener("click", cancelPin);
  pinDialog.addEventListener("cancel", (e) => { e.preventDefault(); cancelPin(); });

  // ---------- Pads ----------
  const padMenu = $("#pad-menu");
  const currentPad = () => pads.find((p) => p.id === PAD) || { id: PAD, name: "…", locked: false };

  function paintPad() {
    const p = currentPad();
    $("#pad-name").textContent = p.name;
    $("#pad-lock").hidden = !p.locked;
  }
  async function loadPads() {
    try {
      ({ pads } = await api("/api/pads"));
    } catch { return; }
    if (!pads.some((p) => p.id === PAD)) lostPad(PAD, 404);
    paintPad();
    if (!padMenu.hidden) paintPadMenu();
  }

  function menuItem(label, icon, onClick, cls) {
    const b = document.createElement("button");
    b.type = "button";
    b.setAttribute("role", "menuitem");
    if (cls) b.className = cls;
    b.innerHTML = icon;
    const span = document.createElement("span");
    span.className = "label";
    span.textContent = label;
    b.append(span);
    b.addEventListener("click", () => { closePadMenu(); onClick(); });
    return b;
  }
  const PAD_ICON = '<svg viewBox="0 0 24 24"><rect x="4" y="4" width="16" height="16" rx="3"/><path d="M8 9h8M8 13h8M8 17h5"/></svg>';
  function paintPadMenu() {
    padMenu.textContent = "";
    for (const p of pads) {
      padMenu.append(menuItem(p.name, p.locked ? LOCK_SVG : PAD_ICON, () => switchPad(p.id), p.id === PAD ? "current" : ""));
    }
    padMenu.append(document.createElement("hr"));
    padMenu.append(menuItem("New pad…", '<svg viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>', () => openPadDialog(null)));
    if (PAD !== MAIN && padOwners.get(PAD)) {
      padMenu.append(menuItem("Pad settings…", '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3"/><path d="M19 12a7 7 0 0 0-.1-1.2l2-1.6-2-3.4-2.4 1a7 7 0 0 0-2-1.2L14 3h-4l-.5 2.6a7 7 0 0 0-2 1.2l-2.4-1-2 3.4 2 1.6a7 7 0 0 0 0 2.4l-2 1.6 2 3.4 2.4-1a7 7 0 0 0 2 1.2L10 21h4l.5-2.6a7 7 0 0 0 2-1.2l2.4 1 2-3.4-2-1.6c.1-.4.1-.8.1-1.2z"/></svg>', () => openPadDialog(currentPad())));
    }
  }
  function closePadMenu() {
    padMenu.hidden = true;
    $("#pad-btn").setAttribute("aria-expanded", "false");
  }
  $("#pad-btn").addEventListener("click", (e) => {
    e.stopPropagation();
    if (!padMenu.hidden) { closePadMenu(); return; }
    paintPadMenu();
    padMenu.hidden = false;
    $("#pad-btn").setAttribute("aria-expanded", "true");
    loadPads();
  });
  document.addEventListener("click", (e) => { if (!padMenu.contains(e.target)) closePadMenu(); });

  async function switchPad(id) {
    const pad = pads.find((p) => p.id === id);
    if (!pad) return;
    if (pad.locked && !padAccess(id)) {
      const ok = await askPin(`Open “${pad.name}”`, "This pad is private. Enter its PIN to open it.", async (pin) => {
        const res = await api(`/api/pads/${encodeURIComponent(id)}/join`, { method: "POST", form: formOf({ pin }), pad: id });
        padTokens.set(id, res.token);
      });
      if (!ok) return;
    }
    PAD = id;
    localStorage.setItem("lanpad.pad", id);
    history.replaceState(null, "", id === MAIN ? location.pathname : `#pad=${id}`);
    for (const el of cards.values()) el.remove();
    cards.clear();
    feed.querySelectorAll(".card").forEach((el) => el.remove());
    updateEmpty();
    paintPad();
    subscribe();
    await loadCards();
    input.focus();
  }

  /** The current pad was locked again (403) or deleted (404). */
  let losing = false;
  async function lostPad(id, status) {
    if (id !== PAD || losing) return;
    losing = true;
    try {
      padTokens.drop(id);
      const pad = pads.find((p) => p.id === id);
      if (status === 403 && pad) {
        const ok = await askPin(`Open “${pad.name}”`, "This pad's PIN has changed or is needed. Enter it to keep using the pad.", async (pin) => {
          const res = await api(`/api/pads/${encodeURIComponent(id)}/join`, { method: "POST", form: formOf({ pin }), pad: id });
          padTokens.set(id, res.token);
        });
        if (ok) { subscribe(); loadCards(); return; }
      } else {
        toast("That pad was deleted.");
      }
      if (id !== MAIN) await switchPad(MAIN);
    } finally {
      losing = false;
    }
  }

  // New pad / pad settings
  const padDialog = $("#pad-dialog");
  let editingPad = null;
  let changingPin = null; // our own PIN change signs our old token out; don't ask for the PIN then
  function openPadDialog(pad) {
    editingPad = pad;
    const settings = Boolean(pad);
    $("#pad-dialog-title").textContent = settings ? "Pad settings" : "New pad";
    $("#pad-dialog-text").textContent = settings
      ? "Only this device can change this pad, because it created it."
      : "A pad is a separate space. Add a PIN to keep it private, then share the PIN only with the people you choose.";
    $("#pad-name-input").value = settings ? pad.name : "";
    $("#pad-pin-input").value = "";
    $("#pad-pin-label").textContent = settings
      ? (pad.locked ? "New PIN (leave empty to keep the current one)" : "Add a PIN (4 to 8 digits)")
      : "PIN (optional, 4 to 8 digits)";
    $("#pad-remove-pin-row").hidden = !(settings && pad.locked);
    $("#pad-remove-pin").checked = false;
    $("#pad-delete").hidden = !settings;
    $("#pad-submit").textContent = settings ? "Save" : "Create";
    $("#pad-error").textContent = "";
    padDialog.showModal();
    $("#pad-name-input").focus();
  }
  $("#pad-cancel").addEventListener("click", () => padDialog.close());
  $("#pad-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = $("#pad-name-input").value.trim();
    const pin = $("#pad-pin-input").value.trim();
    if (pin && !/^\d{4,8}$/.test(pin)) { $("#pad-error").textContent = "PIN must be 4 to 8 digits"; return; }
    try {
      if (editingPad) {
        const id = editingPad.id;
        changingPin = id;
        let res;
        try {
          res = await api(`/api/pads/${encodeURIComponent(id)}`, {
            method: "PATCH",
            form: formOf({ name, pin: pin || null, remove_pin: $("#pad-remove-pin").checked ? "true" : null }),
            headers: { "X-Owner-Token": padOwners.get(id) },
            pad: id,
          });
        } finally {
          changingPin = null;
        }
        padTokens.set(id, res.token);
        if (id === PAD) subscribe();
        toast(pin ? "PIN changed. Share the new PIN with your people." : "Pad saved");
      } else {
        const res = await api("/api/pads", { method: "POST", form: formOf({ name, pin, creator_id: device.id }) });
        padTokens.set(res.pad.id, res.token);
        padOwners.set(res.pad.id, res.owner_token);
        pads.push(res.pad);
        padDialog.close();
        await switchPad(res.pad.id);
        toast(res.pad.locked ? `Created “${res.pad.name}”. Share its PIN to let others in.` : `Created “${res.pad.name}”`);
        return;
      }
      padDialog.close();
      loadPads();
    } catch (err) {
      $("#pad-error").textContent = err.message;
    }
  });
  $("#pad-delete").addEventListener("click", async () => {
    const pad = editingPad;
    if (!pad || !confirm(`Delete “${pad.name}” and everything shared in it? This can't be undone.`)) return;
    try {
      await api(`/api/pads/${encodeURIComponent(pad.id)}`, { method: "DELETE", headers: { "X-Owner-Token": padOwners.get(pad.id) }, pad: pad.id });
      padOwners.drop(pad.id);
      padTokens.drop(pad.id);
      padDialog.close();
      await loadPads();
      await switchPad(MAIN);
    } catch (err) {
      $("#pad-error").textContent = err.message;
    }
  });

  // ---------- Connect another device (QR) ----------
  let info = {};
  function shareBase() {
    const local = ["localhost", "127.0.0.1", "[::1]", "::1"].includes(location.hostname);
    return local && info.share_urls && info.share_urls.length ? info.share_urls[0] : location.origin;
  }
  function shareLink() {
    return `${shareBase()}/${PAD === MAIN ? "" : "#pad=" + PAD}`;
  }
  const qrDialog = $("#qr-dialog");
  $("#qr-btn").addEventListener("click", () => {
    const link = shareLink();
    $("#qr-img").src = `/api/qr.svg?text=${encodeURIComponent(link)}`;
    $("#qr-url").textContent = link;
    const pad = currentPad();
    $("#qr-text").textContent = pad.locked
      ? `Scan with a phone camera to open “${pad.name}”. They still need the pad's PIN, which you share separately.`
      : "Scan with a phone camera, or type the address into any browser on the same network.";
    const more = $("#qr-more");
    const others = [...(info.share_urls || []).slice(1)];
    if (info.name_url) others.unshift(info.name_url);
    more.hidden = others.length === 0;
    more.textContent = "";
    if (others.length) {
      more.append("Also works: ");
      others.forEach((u, i) => {
        const c = document.createElement("code");
        c.textContent = u;
        more.append(c, i < others.length - 1 ? ", " : "");
      });
    }
    $("#qr-ca").hidden = !info.ca_url;
    qrDialog.showModal();
  });
  $("#qr-close").addEventListener("click", () => qrDialog.close());
  $("#qr-copy").addEventListener("click", async () => {
    try { await copyText($("#qr-url").textContent); toast("Address copied"); } catch { toast("Couldn't copy"); }
  });

  // ---------- Join screen (master PIN) ----------
  function showJoin() {
    $("#join-screen").hidden = false;
    $("#join-pin").focus();
  }
  $("#join-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const res = await fetch("/api/join", { method: "POST", body: formOf({ pin: $("#join-pin").value.trim() }) });
    if (res.ok) {
      $("#join-screen").hidden = true;
      start();
    } else {
      const data = await res.json().catch(() => ({}));
      $("#join-error").textContent = data.detail || "Couldn't join";
      $("#join-pin").select();
      $(".join-card").classList.remove("shake"); void $(".join-card").offsetWidth; $(".join-card").classList.add("shake");
    }
  });
  async function checkJoin() {
    const got = await fetch("/api/info").then((r) => r.json()).catch(() => null);
    if (got) info = got;
    if (got && got.join_required && !got.joined) { showJoin(); return false; }
    return true;
  }

  let started = false;
  async function start() {
    if (started) { connect(); return; }
    started = true;
    await loadPads();
    if (!pads.some((p) => p.id === PAD) || (currentPad().locked && !padAccess())) {
      const wanted = PAD;
      PAD = MAIN;
      paintPad();
      if (pads.some((p) => p.id === wanted)) switchPad(wanted); // asks for the PIN
    }
    paintPad();
    loadCards();
    connect();
    input.focus();
  }

  checkJoin().then((ok) => { if (ok) start(); });
})();
