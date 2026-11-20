(() => {
  // V2.3: capture the complete currently-rendered transcript after EACH completed
  // assistant turn. Do not wait for the next user message to trigger persistence.
  const KEY = "__chatgptLocalSyncV23";
  if (window[KEY]?.running) {
    console.log("[V2.3] Already initialized");
    return;
  }

  const S = window[KEY] = {
    running: true,
    busy: false,
    conversationId: "",
    lastAssistantSignature: "",
    lastSavedSignature: "",
    assistantChangedAt: 0,
    retryAt: 0,
    retryDelay: 1500,
    lastLog: "",
    hydrationUntil: Date.now() + 2500,
    initializedOnConversation: Boolean(location.pathname.match(/\/c\/([^/?#]+)/)),
    hadNoConversation: !location.pathname.match(/\/c\/([^/?#]+)/),
    lastSnapshotSignature: ""
  };

  const ROLE_SELECTOR =
    'main h4[data-conversation-role="user"], main h4[data-conversation-role="assistant"]';
  const QUIET_MS = 4500;
  const POLL_MS = 700;
  const MAX_TEXT_CHARS = 2_000_000;

  function log(event, data = {}) {
    S.lastLog = event;
    console.log(`[V2.3] ${event}`, data);
  }

  function getConversationId() {
    const match = location.pathname.match(/\/c\/([^/?#]+)/);
    return match ? decodeURIComponent(match[1]) : "";
  }

  function getTitle() {
    return (document.title || "Untitled")
      .replace(/\s*[-|]\s*ChatGPT\s*$/i, "")
      .trim() || "Untitled";
  }

  function isVisible(el) {
    if (!el) return false;
    const style = getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.display !== "none" &&
      style.visibility !== "hidden" &&
      rect.width > 0 && rect.height > 0;
  }

  function isGenerating() {
    const selectors = [
      'button[data-testid*="stop"]',
      'button[aria-label*="Stop"]',
      'button[aria-label*="停止"]',
      'button[title*="Stop"]',
      'button[title*="停止"]'
    ];
    return selectors.some(selector =>
      [...document.querySelectorAll(selector)].some(isVisible)
    );
  }

  function extractMessageId(heading) {
    let node = heading;
    for (let depth = 0; node && depth < 10; depth++, node = node.parentElement) {
      const value = node.getAttribute?.("data-chatgpt-search-message-ids");
      if (!value) continue;
      const uuid = value.match(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i);
      if (uuid) return uuid[0];
      return value.split(/[,\s]+/).filter(Boolean)[0] || "";
    }
    return "";
  }

  function markdownFrom(root) {
    function inline(node) {
      if (node.nodeType === Node.TEXT_NODE) return node.nodeValue || "";
      if (node.nodeType !== Node.ELEMENT_NODE) return "";
      const tag = node.tagName.toLowerCase();
      if (["button", "svg", "style", "script"].includes(tag) ||
          node.getAttribute("aria-hidden") === "true") return "";
      if (tag === "br") return "\n";
      if (tag === "code") return "`" + (node.textContent || "").replace(/`/g, "\\`") + "`";
      if (tag === "strong" || tag === "b") return "**" + [...node.childNodes].map(inline).join("") + "**";
      if (tag === "em" || tag === "i") return "*" + [...node.childNodes].map(inline).join("") + "*";
      if (tag === "a") {
        const label = [...node.childNodes].map(inline).join("");
        const href = node.getAttribute("href") || "";
        return href ? `[${label}](${href})` : label;
      }
      return [...node.childNodes].map(inline).join("");
    }

    function block(node) {
      if (node.nodeType === Node.TEXT_NODE) return node.nodeValue || "";
      if (node.nodeType !== Node.ELEMENT_NODE) return "";
      const tag = node.tagName.toLowerCase();
      if (["button", "svg", "style", "script"].includes(tag) ||
          node.getAttribute("aria-hidden") === "true") return "";
      if (tag === "pre") {
        const code = node.querySelector("code") || node;
        const cls = String(code.className || "");
        const lang = cls.match(/language-([\w+-]+)/)?.[1] || "";
        // textContent preserves code newlines and indentation.
        return `\n\n\`\`\`${lang}\n${(code.textContent || "").replace(/\n+$/, "")}\n\`\`\`\n\n`;
      }
      if (/^h[1-6]$/.test(tag)) {
        return `\n\n${"#".repeat(Number(tag[1]))} ${[...node.childNodes].map(inline).join("").trim()}\n\n`;
      }
      if (tag === "p") return `\n\n${[...node.childNodes].map(inline).join("").trim()}\n\n`;
      if (tag === "br") return "\n";
      if (tag === "ul" || tag === "ol") {
        const items = [...node.children].filter(child => child.tagName === "LI");
        return "\n" + items.map((li, i) => {
          const prefix = tag === "ol" ? `${i + 1}. ` : "- ";
          const content = [...li.childNodes].map(child =>
            child.nodeType === Node.ELEMENT_NODE && ["UL", "OL"].includes(child.tagName)
              ? block(child) : inline(child)
          ).join("").trim();
          return prefix + content;
        }).join("\n") + "\n";
      }
      if (tag === "blockquote") {
        const inner = [...node.childNodes].map(block).join("").trim();
        return "\n\n" + inner.split("\n").map(line => "> " + line).join("\n") + "\n\n";
      }
      if (tag === "table") {
        const rows = [...node.querySelectorAll("tr")].map(tr =>
          [...tr.children]
            .filter(cell => ["TH", "TD"].includes(cell.tagName))
            .map(cell => [...cell.childNodes].map(inline).join("").replace(/\|/g, "\\|").replace(/\s*\n\s*/g, " ").trim())
        ).filter(row => row.length);
        if (!rows.length) return "";
        const width = Math.max(...rows.map(row => row.length));
        const fmt = row => "| " + Array.from({length: width}, (_, i) => row[i] || "").join(" | ") + " |";
        return "\n\n" + fmt(rows[0]) + "\n" + fmt(Array(width).fill("---")) +
          (rows.length > 1 ? "\n" + rows.slice(1).map(fmt).join("\n") : "") + "\n\n";
      }
      if (tag === "hr") return "\n\n---\n\n";
      if (["strong", "b", "em", "i", "a", "span", "code"].includes(tag)) return inline(node);
      return [...node.childNodes].map(block).join("");
    }

    return [...root.childNodes].map(block).join("")
      .replace(/[ \t]+\n/g, "\n")
      .replace(/\n{3,}/g, "\n\n")
      .trim();
  }

  function findMessageRoot(heading) {
    // Walk outward only while the candidate contains this one role marker.
    let node = heading.parentElement;
    for (let depth = 0; node && depth < 10; depth++, node = node.parentElement) {
      const roleMarkers = node.querySelectorAll(ROLE_SELECTOR);
      if (roleMarkers.length > 1) break;

      if (heading.getAttribute("data-conversation-role") === "user") {
        if (node.querySelector('[data-user-message-bubble="true"]')) return node;
      } else {
        if (node.querySelector(".markdown, [class*='prose'], [data-message-content]")) return node;
      }
    }
    return heading.parentElement;
  }

  function getBody(root, role) {
    if (!root) return null;
    if (role === "user") {
      return root.querySelector('[data-user-message-bubble="true"]') ||
        root.querySelector(".whitespace-pre-wrap") ||
        root.querySelector("[data-message-content]");
    }
    return root.querySelector(".markdown") ||
      root.querySelector("[data-message-content]") ||
      root.querySelector("[class*='prose']");
  }

  function extractTranscript() {
    const headings = [...document.querySelectorAll(ROLE_SELECTOR)];
    const messages = [];
    const seen = new Set();

    for (const heading of headings) {
      const role = heading.getAttribute("data-conversation-role");
      const root = findMessageRoot(heading);
      const body = getBody(root, role);
      if (!body) {
        log("MESSAGE_BODY_NOT_FOUND", {
          role,
          headingText: (heading.textContent || "").trim().slice(0, 60)
        });
        continue;
      }

      const text = markdownFrom(body).slice(0, MAX_TEXT_CHARS);
      if (!text) continue;

      const messageId = extractMessageId(heading);
      const key = messageId ? `${role}:${messageId}` : `${role}:${text}`;
      if (seen.has(key)) continue;
      seen.add(key);

      messages.push({
        role,
        text,
        message_id: messageId,
        ordinal: messages.length
      });
    }
    return messages;
  }

  function signature(message) {
    return `${message.role}|${message.message_id}|${message.text}`;
  }

  function latestAssistant(messages) {
    if (!messages.length || messages[messages.length - 1].role !== "assistant") return null;
    return messages[messages.length - 1];
  }

  function isNewChatFlow() {
    return S.hadNoConversation || !S.initializedOnConversation;
  }

  async function sendSnapshot(conversationId, messages, assistantSig) {
    if (!chrome?.runtime?.id) {
      log("EXTENSION_CONTEXT_INVALID", {hint: "Reload the ChatGPT tab after refreshing the extension."});
      return false;
    }

    const payload = {
      source: "chatgpt_web",
      conversation_id: conversationId,
      title: getTitle(),
      url: location.href,
      capture_mode: "completed_assistant_turn_snapshot",
      messages
    };

    log("SEND_STARTED", {
      conversationId,
      messages: messages.length,
      roles: messages.map(m => m.role),
      chars: messages.map(m => m.text.length)
    });

    const response = await chrome.runtime.sendMessage({
      type: "CHATGPT_CAPTURE_ROUND",
      payload
    });

    if (!response?.ok) {
      log("SEND_FAILED", {error: response?.error || "No response"});
      S.retryAt = Date.now() + S.retryDelay;
      S.retryDelay = Math.min(S.retryDelay * 2, 30000);
      return false;
    }

    S.lastSavedSignature = assistantSig;
    S.retryAt = 0;
    S.retryDelay = 1500;
    log("SEND_SUCCESS", response);
    return true;
  }

  async function tick() {
    if (S.busy) return;

    const conversationId = getConversationId();
    if (!conversationId) {
      if (location.pathname === "/" || location.pathname.startsWith("/?")) {
        S.hadNoConversation = true;
      }
      return;
    }

    if (conversationId !== S.conversationId) {
      const previous = S.conversationId;
      S.conversationId = conversationId;
      S.lastAssistantSignature = "";
      S.lastSavedSignature = "";
      S.assistantChangedAt = 0;
      S.retryAt = 0;
      log("CONVERSATION_CHANGED", {id: conversationId, previous});
    }

    // Let the page hydrate before treating an already-open historical answer as a new turn.
    if (Date.now() < S.hydrationUntil && S.initializedOnConversation && !isNewChatFlow()) {
      return;
    }

    const messages = extractTranscript();
    const assistant = latestAssistant(messages);
    if (!assistant) {
      if (S.lastLog !== "WAIT_ASSISTANT") {
        log("WAIT_ASSISTANT", {visibleMessages: messages.length, lastRole: messages.at(-1)?.role || null});
      }
      return;
    }

    const assistantSig = signature(assistant);
    if (assistantSig !== S.lastAssistantSignature) {
      S.lastAssistantSignature = assistantSig;
      S.assistantChangedAt = Date.now();
      log("ASSISTANT_CONTENT_CHANGED", {
        chars: assistant.text.length,
        messageId: assistant.message_id || null,
        transcriptMessages: messages.length
      });
      return;
    }

    if (assistantSig === S.lastSavedSignature) return;
    if (isGenerating()) {
      if (S.lastLog !== "WAIT_GENERATION") log("WAIT_GENERATION");
      return;
    }
    if (Date.now() - S.assistantChangedAt < QUIET_MS) return;
    if (S.retryAt && Date.now() < S.retryAt) return;

    // Persist the entire currently-rendered transcript on every completed turn.
    // This makes the first turn independently durable and repairs earlier partial snapshots.
    S.busy = true;
    try {
      log("ASSISTANT_TURN_COMPLETE", {
        assistantChars: assistant.text.length,
        transcriptMessages: messages.length
      });
      await sendSnapshot(conversationId, messages, assistantSig);
    } catch (error) {
      log("SEND_EXCEPTION", {message: error?.message || String(error)});
      S.retryAt = Date.now() + S.retryDelay;
      S.retryDelay = Math.min(S.retryDelay * 2, 30000);
    } finally {
      S.busy = false;
    }
  }

  const observer = new MutationObserver(() => { void tick(); });
  observer.observe(document.documentElement, {
    childList: true,
    subtree: true,
    characterData: true
  });
  const timer = setInterval(() => { void tick(); }, POLL_MS);

  log("INITIALIZED", {
    conversation: getConversationId(),
    initializedOnConversation: S.initializedOnConversation,
    note: "Each stable completed assistant turn sends a full visible transcript snapshot."
  });
  void timer;
})();
