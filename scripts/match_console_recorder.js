/**
 * ChadAI Match.com Recorder v2
 * Paste this ENTIRE file into Chrome DevTools Console on https://www.match.com/home
 *
 * START:
 *   __chadRecord.start("match-like-flow")
 *
 * Do your flow (dismiss popups → regular Like → message → Send → Skip …)
 *
 * STOP + EXPORT:
 *   __chadRecord.stop()
 *   __chadRecord.export()          // JSON → clipboard (save as scripts/recordings/match-flow.json)
 *
 * WHAT GETS LOGGED (for AI + RL automation):
 *   - Every click / typing / Enter / navigation
 *   - Profile name, age, location, bio TEXT (from visible page)
 *   - Card HTML snapshot (the recommendation profile block)
 *   - All visible image URLs + alt text (not binary pixels — URLs so we know photos)
 *   - Full page text snapshot at start, before like, after like modal, on stop
 *   - Resilient selectors to replay clicks later
 *
 * MANUAL:
 *   __chadRecord.capture("before-like")   // force snapshot now
 *   __chadRecord.mark("closed cookie banner")
 *   __chadRecord.clickRegularLike()       // safe like — never Super Like
 *   __chadRecord.help()
 */

(function () {
  if (window.__chadRecord) {
    console.log("[ChadAI] Already loaded. __chadRecord.help()");
    return;
  }

  const STORAGE_KEY = "chadai_match_recording_v2";

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const norm = (s) => (s || "").replace(/\s+/g, " ").trim();

  function getXPath(el) {
    if (!el || el.nodeType !== 1) return "";
    if (el.id && !/\d{5,}/.test(el.id)) return `//*[@id="${el.id}"]`;
    const parts = [];
    let node = el;
    while (node && node.nodeType === 1 && node !== document.body) {
      let ix = 1;
      let sib = node.previousElementSibling;
      while (sib) {
        if (sib.tagName === node.tagName) ix++;
        sib = sib.previousElementSibling;
      }
      parts.unshift(`${node.tagName.toLowerCase()}[${ix}]`);
      node = node.parentElement;
    }
    return "//" + parts.join("/");
  }

  function describeElement(el) {
    if (!el || el.nodeType !== 1) return null;
    const tag = el.tagName.toLowerCase();
    const text = norm(el.innerText).slice(0, 160);
    const aria = el.getAttribute("aria-label") || "";
    const role = el.getAttribute("role") || "";
    const id = el.id || "";
    const name = el.getAttribute("name") || "";
    const ph = el.placeholder || "";
    const testId = el.getAttribute("data-testid") || el.getAttribute("data-test-id") || "";
    const href = el.href || "";
    const selectors = [];

    if (testId) selectors.push({ type: "css", value: `[data-testid="${testId}"], [data-test-id="${testId}"]` });
    if (id && !/\d{5,}/.test(id)) selectors.push({ type: "css", value: `#${CSS.escape(id)}` });
    if (aria) selectors.push({ type: "aria", value: aria });
    if (name && ["input", "textarea", "select"].includes(tag))
      selectors.push({ type: "css", value: `${tag}[name="${name}"]` });
    if (ph) selectors.push({ type: "placeholder", value: ph });
    if (text && text.length < 100 && ["button", "a"].includes(tag))
      selectors.push({ type: "text", value: text, tag });
    if (role && text) selectors.push({ type: "roleText", role, text: text.slice(0, 80) });
    selectors.push({ type: "xpath", value: getXPath(el) });

    return { tag, text, aria, role, href: href.slice(0, 200), selectors };
  }

  function findProfileCardRoot() {
    const sendLike = [...document.querySelectorAll("button, [role=button], div, span")].find((el) =>
      /send a like to/i.test(norm(el.innerText))
    );
    if (sendLike) {
      let node = sendLike;
      for (let i = 0; i < 12 && node; i++) {
        const t = norm(node.innerText || "");
        if (/send a like to/i.test(t) && t.length < 500) return node;
        node = node.parentElement;
      }
      return sendLike.closest("main, section, article, div") || sendLike.parentElement;
    }
    const userEl = [...document.querySelectorAll("[aria-label]")].find((e) =>
      /^User:\s*/i.test(e.getAttribute("aria-label") || "")
    );
    if (userEl) return userEl.closest("main, section, article, div") || userEl.parentElement;
    return document.querySelector("main") || document.body;
  }

  function extractProfileFields(bodyText, cardEl) {
    const body = bodyText || document.body.innerText || "";
    let name = "";
    const userEl = [...document.querySelectorAll("[aria-label]")].find((e) =>
      /^User:\s*/i.test(e.getAttribute("aria-label") || "")
    );
    if (userEl) name = userEl.getAttribute("aria-label").replace(/^User:\s*/i, "").trim().split(",")[0].trim();
    if (!name) {
      const m = body.match(/Send a like to ([^!\n]+)!/i);
      if (m) name = m[1].trim();
    }
    let age = "",
      location = "";
    const ageLoc = body.match(/(\d{1,2})\s*•\s*([^\n]+)/);
    if (ageLoc) {
      age = ageLoc[1];
      location = ageLoc[2].trim();
    }

    const lines = body.split("\n").map((l) => l.trim()).filter(Boolean);
    const sendIdx = lines.findIndex((l) => /Send a like to/i.test(l));
    const nameIdx = lines.findIndex((l) => l === name);
    const start = nameIdx >= 0 ? nameIdx + 1 : 0;
    const end = sendIdx > 0 ? sendIdx : start + 15;
    const skip = new Set([
      "Like",
      "Super Like",
      "Skip",
      "Browse Recommended Profiles",
      "Recently Active",
      "Go to my preferences",
    ]);
    const bioLines = lines
      .slice(start, end)
      .filter((l) => !skip.has(l) && l.length > 2 && l.length < 250 && l !== name);

    const cardText = cardEl ? norm(cardEl.innerText).slice(0, 4000) : "";

    return {
      name,
      age,
      location,
      bio: bioLines.join(" | "),
      bioLines,
      cardText,
      sendLikePrompt: (body.match(/Send a like to [^!\n]+!/i) || [])[0] || "",
    };
  }

  function captureImages(scope) {
    const root = scope || document;
    return [...root.querySelectorAll("img")]
      .slice(0, 40)
      .map((img) => ({
        src: (img.currentSrc || img.src || "").slice(0, 500),
        alt: img.alt || "",
        aria: img.getAttribute("aria-label") || "",
        w: img.naturalWidth || img.width,
        h: img.naturalHeight || img.height,
      }))
      .filter((i) => i.src && !i.src.startsWith("data:"));
  }

  function capturePageContext(label) {
    const cardEl = findProfileCardRoot();
    const bodyText = document.body.innerText || "";
    const profile = extractProfileFields(bodyText, cardEl);
    const ctx = {
      type: "snapshot",
      label: label || "snapshot",
      ts: Date.now(),
      url: location.href,
      title: document.title,
      profile,
      bodyText: bodyText.slice(0, 12000),
      cardHtml: cardEl ? cardEl.innerHTML.slice(0, 80000) : null,
      cardOuterHtml: cardEl ? cardEl.outerHTML.slice(0, 100000) : null,
      images: captureImages(cardEl || document),
      visibleButtons: [...document.querySelectorAll("button, [role=button]")]
        .slice(0, 50)
        .map((b) => ({
          text: norm(b.innerText).slice(0, 80),
          aria: (b.getAttribute("aria-label") || "").slice(0, 80),
        }))
        .filter((b) => b.text || b.aria),
      inputs: [...document.querySelectorAll("textarea, input, [contenteditable=true]")]
        .slice(0, 15)
        .map((el) => ({
          tag: el.tagName,
          placeholder: el.placeholder || "",
          aria: el.getAttribute("aria-label") || "",
          value: ("value" in el ? el.value : el.innerText || "").slice(0, 500),
        })),
    };
    return ctx;
  }

  function findByDescriptor(desc) {
    if (!desc?.selectors) return null;
    for (const s of desc.selectors) {
      try {
        if (s.type === "css") {
          const el = document.querySelector(s.value);
          if (el) return el;
        }
        if (s.type === "aria") {
          const el = [...document.querySelectorAll("[aria-label]")].find(
            (e) => norm(e.getAttribute("aria-label")) === norm(s.value)
          );
          if (el) return el;
        }
        if (s.type === "placeholder") {
          const el = document.querySelector(`[placeholder="${s.value}"]`);
          if (el) return el;
        }
        if (s.type === "text") {
          const el = [...document.querySelectorAll(s.tag || "button, a, [role=button]")].find(
            (e) => norm(e.innerText) === norm(s.value)
          );
          if (el) return el;
        }
        if (s.type === "roleText") {
          const el = [...document.querySelectorAll(`[role="${s.role}"], ${s.role}`)].find((e) =>
            norm(e.innerText).includes(norm(s.text))
          );
          if (el) return el;
        }
        if (s.type === "xpath") {
          const r = document.evaluate(s.value, document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null);
          if (r.singleNodeValue) return r.singleNodeValue;
        }
      } catch (_) {}
    }
    return null;
  }

  function isSuperLike(el) {
    const blob = ((el?.innerText || "") + " " + (el?.getAttribute("aria-label") || "")).toLowerCase();
    return blob.includes("super like");
  }

  function findRegularLikeButton() {
    const buttons = [...document.querySelectorAll("button, [role=button]")];
    const skipIdx = buttons.findIndex((b) => /^skip$/i.test(norm(b.innerText)));
    if (skipIdx > 0) {
      for (let i = skipIdx - 1; i >= Math.max(0, skipIdx - 4); i--) {
        const b = buttons[i];
        if (isSuperLike(b)) continue;
        const t = norm(b.innerText);
        if (/send a like/i.test(t) || t === "Like") return b;
      }
    }
    return buttons.find((b) => {
      if (isSuperLike(b)) return false;
      const t = norm(b.innerText).replace(/\n/g, " ");
      return /^send a like to .+!?\s*like$/i.test(t) || t === "Like";
    });
  }

  const state = {
    recording: false,
    name: "match-flow",
    steps: [],
    snapshots: [],
    startedAt: null,
  };

  function logStep(step) {
    step.ts = step.ts || Date.now();
    step.url = step.url || location.href;
    state.steps.push(step);
    console.log(`[ChadAI +${state.steps.length}]`, step.type, step.label || step.value || "");
  }

  function logSnapshot(label) {
    const snap = capturePageContext(label);
    state.snapshots.push(snap);
    logStep({ type: "snapshot", label, profileName: snap.profile?.name, bioPreview: (snap.profile?.bio || "").slice(0, 80) });
    return snap;
  }

  function onClick(ev) {
    if (!state.recording) return;
    const el = ev.target.closest("button, a, [role=button], input, textarea, [contenteditable=true]");
    if (!el) return;
    const desc = describeElement(el);
    const label = desc?.text || desc?.aria || desc?.tag;
    const blob = (label || "").toLowerCase();
    if (/send a like|^like$/i.test(blob.replace(/\n/g, " ")) && !isSuperLike(el)) {
      logSnapshot("before-regular-like");
    }
    if (isSuperLike(el)) {
      logStep({ type: "click", label, target: desc, warning: "SUPER_LIKE_CLICKED" });
      console.warn("[ChadAI] ⚠️ You clicked Super Like — use regular Like for training data");
      return;
    }
    logStep({ type: "click", label, target: desc, x: ev.clientX, y: ev.clientY });
  }

  function onInput(ev) {
    if (!state.recording) return;
    const el = ev.target;
    if (!el || !("value" in el || el.isContentEditable)) return;
    const desc = describeElement(el);
    const value = el.isContentEditable ? el.innerText : el.value;
    logStep({ type: "input", label: desc?.aria || desc?.placeholder || "message-field", value, target: desc });
  }

  function onKeydown(ev) {
    if (!state.recording) return;
    if (ev.key === "Enter" && !ev.shiftKey) {
      const el = ev.target;
      if (el && (el.tagName === "TEXTAREA" || el.tagName === "INPUT")) {
        logSnapshot("before-send-enter");
        logStep({ type: "keydown", key: "Enter", label: "send-message" });
      }
    }
  }

  function patchHistory() {
    const push = history.pushState.bind(history);
    history.pushState = function (...args) {
      push(...args);
      if (state.recording) logStep({ type: "navigate", label: "pushState", url: location.href });
    };
    const replace = history.replaceState.bind(history);
    history.replaceState = function (...args) {
      replace(...args);
      if (state.recording) logStep({ type: "navigate", label: "replaceState", url: location.href });
    };
    window.addEventListener("popstate", () => {
      if (state.recording) logStep({ type: "navigate", label: "popstate", url: location.href });
    });
  }

  document.addEventListener("click", onClick, true);
  document.addEventListener("input", onInput, true);
  document.addEventListener("keydown", onKeydown, true);
  patchHistory();

  async function replayStep(step, opts) {
    const delay = opts.delayMs ?? 900;
    await sleep(delay);

    if (step.type === "snapshot" || step.type === "mark") return;

    if (step.type === "click") {
      let el = findByDescriptor(step.target);
      if (!el && /like/i.test(step.label || "")) el = findRegularLikeButton();
      if (!el) throw new Error(`Replay: not found — ${step.label}`);
      if (isSuperLike(el)) throw new Error("Replay blocked: Super Like");
      el.scrollIntoView({ block: "center" });
      el.click();
      return;
    }

    if (step.type === "input") {
      let el = findByDescriptor(step.target);
      if (!el) el = document.querySelector("textarea, input[type=text], [contenteditable=true]");
      if (!el) throw new Error(`Replay: input not found — ${step.label}`);
      el.focus();
      if (el.isContentEditable) el.innerText = step.value;
      else {
        const setter =
          Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, "value")?.set ||
          Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")?.set;
        if (setter) setter.call(el, step.value);
        else el.value = step.value;
        el.dispatchEvent(new Event("input", { bubbles: true }));
        el.dispatchEvent(new Event("change", { bubbles: true }));
      }
      return;
    }

    if (step.type === "wait") await sleep(step.ms || 1000);
  }

  function copy(text) {
    if (typeof copy === "function" && copy.toString().includes("[native code]")) {
      try {
        copy(text);
        return;
      } catch (_) {}
    }
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    document.body.removeChild(ta);
  }

  function getPayload() {
    return {
      version: 2,
      app: "match.com",
      purpose: "chadai-rl-pickup-lines",
      name: state.name,
      startedAt: state.startedAt,
      endedAt: new Date().toISOString(),
      startUrl: state.steps[0]?.url || location.href,
      steps: state.steps,
      snapshots: state.snapshots,
      notes: {
        howToUse:
          "Save as scripts/recordings/match-flow.json and send to ChadAI to build automation + HUD RL traces",
        captures: "actions, bio text, card HTML, image URLs, selectors — not binary image files",
      },
    };
  }

  window.__chadRecord = {
    start(name = "match-like-flow") {
      if (state.recording) return console.warn("Already recording");
      state.recording = true;
      state.name = name;
      state.steps = [];
      state.snapshots = [];
      state.startedAt = new Date().toISOString();
      logSnapshot("session-start");
      logStep({ type: "meta", label: "recording_started", name });
      console.log("[ChadAI] Recording with HTML/bio snapshots. __chadRecord.stop() when done.");
    },

    stop() {
      if (!state.recording) return console.warn("Not recording");
      state.recording = false;
      logSnapshot("session-end");
      logStep({ type: "meta", label: "recording_stopped" });
      const payload = this.getPayload();
      localStorage.setItem(STORAGE_KEY, JSON.stringify(payload));
      console.log(`[ChadAI] Done — ${payload.steps.length} steps, ${payload.snapshots.length} snapshots`);
      return payload;
    },

    capture(label = "manual") {
      return logSnapshot(label);
    },

    mark(label) {
      logStep({ type: "mark", label });
    },

    wait(ms) {
      logStep({ type: "wait", ms, label: `wait ${ms}ms` });
    },

    getPayload,

    export() {
      const payload = this.getPayload();
      const json = JSON.stringify(payload, null, 2);
      localStorage.setItem(STORAGE_KEY, json);
      copy(json);
      console.log(
        `[ChadAI] Exported ${json.length} chars → clipboard. Save to scripts/recordings/match-flow.json`
      );
      return payload;
    },

    download(filename = "match-flow.json") {
      const payload = this.getPayload();
      const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = filename;
      a.click();
      URL.revokeObjectURL(a.href);
      console.log("[ChadAI] Downloaded", filename);
    },

    async replay(stepsOrPayload, opts = { delayMs: 900 }) {
      const steps = Array.isArray(stepsOrPayload) ? stepsOrPayload : stepsOrPayload.steps;
      for (let i = 0; i < steps.length; i++) {
        const step = steps[i];
        console.log(`  [${i + 1}/${steps.length}] ${step.type}: ${step.label || step.value || ""}`);
        await replayStep(step, opts);
      }
      console.log("[ChadAI] Replay complete");
    },

    replayLast(opts) {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return console.error("No recording saved");
      return this.replay(JSON.parse(raw), opts);
    },

    load() {
      const raw = localStorage.getItem(STORAGE_KEY);
      return raw ? JSON.parse(raw) : null;
    },

    clickRegularLike() {
      logSnapshot("before-regular-like");
      const el = findRegularLikeButton();
      if (!el) return console.error("Regular Like not found");
      el.click();
      console.log("[ChadAI] Clicked regular Like (not Super Like)");
      setTimeout(() => logSnapshot("after-regular-like"), 1200);
    },

    showProfile() {
      const s = capturePageContext("preview");
      console.log("[ChadAI] Profile:", s.profile);
      console.log("[ChadAI] Images:", s.images.length, "Bio:", s.profile.bio?.slice(0, 200));
      return s;
    },

    clear() {
      state.steps = [];
      state.snapshots = [];
      localStorage.removeItem(STORAGE_KEY);
      console.log("[ChadAI] Cleared");
    },

    help() {
      console.log(`
ChadAI Match Recorder v2
  __chadRecord.start("match-like-flow")
  __chadRecord.capture("optional-label")   // snapshot bio + HTML + images now
  __chadRecord.showProfile()             // preview what AI will see
  __chadRecord.stop()
  __chadRecord.export()                  // copy JSON for ChadAI
  __chadRecord.download("match-flow.json")
  __chadRecord.replayLast()
  __chadRecord.clickRegularLike()        // never Super Like
  __chadRecord.mark("closed popup")
      `);
    },
  };

  console.log("[ChadAI] Recorder v2 ready → __chadRecord.help()");
})();
