/* UniTable Production Client (Plain Language, Zero Native Alert/Prompt, Live WS) */
(() => {
  "use strict";

  const STATE = {
    view: "butler", // "butler" | "group" | "settings"
    prevMainView: { view: "butler", groupId: "", scrollTop: 0 },
    activeSettingsSection: "models", // "models" | "agents" | "skills" | "memory" | "system"
    hasNewModelAlert: false,
    apiPresets: [],
    modelProfiles: [],
    modelEvalDimensions: [],
    modelTaskCategories: [],
    serverDebugMode: false,
    debugMode: false,
    streamJumpCounts: { butler: 0, group: 0 },
    activeGroupId: "",
    pinnedWhileViewingId: "", // U-14: steady-while-viewing anti-jump lock
    rightCollapsed: false,
    rightGroupTab: "plan", // "plan" | "files" | "gsettings"
    sideExpandedSubIds: new Set(),
    fileSourceMode: "group", // "group" | "tree" | "wiki" | "copies"
    fileViewerMode: "read", // "read" | "diff"
    activeFilePath: "",
    activeFileData: null,
    dreamSettings: null,
    projectWikis: {}, // gid -> wiki overview
    activeWikiRelPath: "",
    wikiEditing: false,
    mdEditing: false,
    mdEditDraft: "",
    mdEditBaseContent: "",
    mdEditBaseNormalized: "",
    mdEditBaseSha: "",
    mdEditSurface: "visual", // "visual" (WYSIWYG rich) | "source" (raw markdown)
    mdExternalUpdated: false,
    mdLiveDirty: false,
    mdLiveSaving: false,
    mdLiveConflict: false,
    mdLiveSaveTimer: null,
    mdLiveBaseSha: "",
    mdLiveBaseNormalized: "",
    mdLiveRootEl: null,
    mdLastSelfSaveSha: "",
    mdLastSelfSaveAt: 0,
    mdSaveStatusText: "",
    mdSaveStatusTimer: null,
    fileLoadingPending: false,
    expandedDirsByGroup: {}, // gid -> Set<rel_path>
    initializedTreeGroups: new Set(),
    fileListScrollByGroup: {}, // gid -> scrollTop
    uploadingPlaceholders: { group: 0, butler: 0 },
    detectedLocalPathHints: { group: [], butler: [] },
    dirtyForms: { gsettings: false, prefs: false, swModels: false },
    archivedFoldOpen: false,
    swCollapsed: false,
    selectedSwMgrId: "",
    filterMode: "all", // "all" | "needs_me" | "member:<id>"
    expandedMsgIds: new Set(),
    expandedBriefIds: new Set(),
    expandedCardIds: new Set(),
    editingCardPromptKeys: new Set(),
    cardSubfoldOpenMap: {}, // cardUid -> boolean
    pendingCardDrafts: {}, // cardUid -> live draft fields while pending
    pendingDeleteGroupId: "",
    multiSelectMode: false,
    selectedForwardMsgNos: new Set(),
    selectedForwardTargets: new Set(),
    quoteDraft: null, // { msgNo, author, snippet }
    attachedFiles: [], // [{ rel_path, name, size_bytes, is_image }] or string
    butlerAttachedFiles: [],
    pendingAnnotationsByGroup: {}, // gid -> [{ id, kind, target_label, file_path, line_start, line_end, msg_no, author, snippet, note }]
    queueCollapsed: false,
    butlerQueueCollapsed: false,
    annotationsCollapsed: false,
    editingQueueId: "",
    editingButlerQueueId: "",
    mentionActiveIdx: 0,
    mentionCandidates: [],
    newGroupDraftMembers: [],
    undoTargetNoticeMsgId: "",
    settings: {},
    softwares: [],
    dismissedSoftwares: [],
    groups: [],
    groupMessages: {}, // gid -> [msg]
    groupFiles: {}, // gid -> { folder_path, tree, group_files, lock }
    butlerMessages: [],
    butlerQueue: [],
    butlerRunning: false,
    preferences: null,
    preferenceVersions: [],
    templates: [],
    localProjects: [],
    groupRulesText: "",
    cardsIndex: [],
    toolsCatalog: null,
    wechatOpenclaw: null,
    userComm: null,
    userCommNotifFilter: "all",
    assets: { checklists: [], member_templates: [], model_intelligence: [] },
    folderConflicts: [],
    ws: null,
  };

  function fmtTok(n) {
    const num = Number(n || 0);
    if (window.UniTableI18n && window.UniTableI18n.getLang() === "en") {
      if (num >= 1000000) return `${(num / 1000000).toFixed(2)}M`;
      if (num >= 1000) return `${(num / 1000).toFixed(1)}K`;
      return String(num);
    }
    if (num >= 10000) return `${(num / 10000).toFixed(1)}万`;
    return String(num);
  }

  function formatModelShortLabel(raw) {
    let s = String(raw ?? "").trim();
    if (!s) return "";
    // Handle composite "Software · model" strings
    if (s.includes(" · ")) {
      const parts = s.split(" · ");
      const cleaned = parts.map((p) => formatModelShortLabel(p)).filter(Boolean);
      return cleaned.filter((v, i) => i === 0 || v.toLowerCase() !== cleaned[i - 1].toLowerCase()).join(" · ");
    }
    if (s.startsWith("[") && s.endsWith("]")) {
      try {
        const arr = JSON.parse(s);
        if (Array.isArray(arr) && arr.length) s = String(arr[arr.length - 1]);
      } catch {}
    }
    if (s.includes("\t")) {
      const tp = s.split("\t").map((x) => x.trim()).filter(Boolean);
      s = tp[tp.length - 1] || s;
    }
    // Deduplicate "<slug-id> <Human Label>" like "gemini-2.5-pro-medium Gemini 2.5 Pro (Medium)"
    const dupMatch = s.match(/^[a-z0-9._-]+\s+([A-Z][\s\S]+)$/);
    if (dupMatch) s = dupMatch[1].trim();
    // Strip redundant "custom:" routing prefix in display labels (e.g. "custom:glm-official:glm-5.2" -> "glm-official:glm-5.2")
    s = s.replace(/^custom:([^:]+:)/i, "$1");
    return s;
  }

  function swBadgeClass(swId, isMine = false) {
    if (isMine) return "sw-badge-mine";
    const key = resolveBrandKey(swId);
    return `brand-tone-${key}`;
  }

  // -------------------- Brand Logos, Compact Model/Effort Pills & Member Display Helpers (`D-51`, `S07-v0.6`) --------------------
  const BRAND_LOGO_SVGS = {
    antigravity: `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5.2 18.6L11.15 4.8c.33-.76 1.37-.76 1.7 0l5.95 13.8c.26.6-.29 1.24-.91 1.04-2.17-.71-4.1-1.92-5.89-1.92s-3.72 1.21-5.89 1.92c-.62.2-1.17-.44-.91-1.04z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/><path d="M8.7 13.2c1.8-.95 4.8-.95 6.6 0" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>`,
    codex: `<svg viewBox="0 0 24 24" aria-hidden="true"><g fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4.2a3.3 3.3 0 0 1 3.2 2.45l2.15 1.25a3.3 3.3 0 0 1 1.2 4.5 3.3 3.3 0 0 1-.8 4.2 3.3 3.3 0 0 1-3.55.75L12 19.8a3.3 3.3 0 0 1-3.2-2.45l-2.15-1.25a3.3 3.3 0 0 1-1.2-4.5 3.3 3.3 0 0 1 .8-4.2 3.3 3.3 0 0 1 3.55-.75L12 4.2z"/><polygon points="12,8.7 14.9,10.35 14.9,13.65 12,15.3 9.1,13.65 9.1,10.35" stroke-width="1.45"/></g></svg>`,
    deepseek: `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4.2 13.5c0-4.1 3.3-7.1 7.6-7.1 3.6 0 6.3 2 7.5 4.8l1.7-.9c.3 1.8-.4 3.4-1.7 4.4-.9 2.3-3.5 3.9-7.1 3.9-4.5 0-8-2.1-8-5.1z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/><circle cx="9.6" cy="12.2" r="1.1" fill="currentColor"/><path d="M12.2 14.6c1.5.5 3.1.2 4.3-.7" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>`,
    claude: `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.5v17M3.5 12h17M5.9 5.9l12.2 12.2M18.1 5.9L5.9 18.1" stroke="currentColor" stroke-width="1.95" stroke-linecap="round"/><circle cx="12" cy="12" r="2.1" fill="currentColor"/></svg>`,
    gemini: `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.2c1.25 4.7 4.1 7.55 8.8 8.8-4.7 1.25-7.55 4.1-8.8 8.8-1.25-4.7-4.1-7.55-8.8-8.8 4.7-1.25 7.55-4.1 8.8-8.8z" fill="currentColor"/></svg>`,
    workbuddy: `<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4.5" y="5.5" width="9.5" height="9.5" rx="2.4" fill="none" stroke="currentColor" stroke-width="1.8"/><rect x="10" y="9" width="9.5" height="9.5" rx="2.4" fill="none" stroke="currentColor" stroke-width="1.8"/></svg>`,
    doubao: `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4.3c4.6 0 7.7 3.1 7.7 7.2 0 4.4-3.3 8.2-7.7 8.2s-7.7-3.8-7.7-8.2c0-4.1 3.1-7.2 7.7-7.2z" fill="none" stroke="currentColor" stroke-width="1.8"/><circle cx="9.4" cy="11.2" r="1.15" fill="currentColor"/><circle cx="14.6" cy="11.2" r="1.15" fill="currentColor"/><path d="M9.6 14.5c.8.8 1.6 1.1 2.4 1.1s1.6-.3 2.4-1.1" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>`,
    grok: `<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="7.4" fill="none" stroke="currentColor" stroke-width="1.9"/><path d="M5.8 18.2L18.6 5.4" stroke="currentColor" stroke-width="2.1" stroke-linecap="round"/></svg>`,
    hermes: `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5.5 6.5v11M18.5 6.5v11M5.5 12h13M4 8.5l2.5-2M20 8.5l-2.5-2" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
    openclaw: `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6.8 6.2c.8 4.1 1.6 8.2 1.2 11.6M12 4.8c.2 4.8.2 9.6 0 14.4M17.2 6.2c-.8 4.1-1.6 8.2-1.2 11.6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>`,
    opencode: `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8.8 7.5L4.5 12l4.3 4.5M15.2 7.5L19.5 12l-4.3 4.5M13.5 6.5l-3 11" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
    qwen: `<svg viewBox="0 0 24 24" aria-hidden="true"><polygon points="12,4 19,8 19,16 12,20 5,16 5,8" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/><path d="M12.5 12.5L18.5 18.5" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>`,
    kimi: `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7.2 5.5v13M16.2 6.2L8.5 12l8 6.5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/><circle cx="17.5" cy="7.2" r="1.4" fill="currentColor"/></svg>`,
    lmstudio: `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4.2l7 4v7.6l-7 4-7-4V8.2l7-4zM12 12l7-3.8M12 12v7.8M12 12L5 8.2" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linejoin="round"/></svg>`,
    ollama: `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8.2 5.2v4.3M15.8 5.2v4.3M7.2 10.2c0-1.6 2.1-2.5 4.8-2.5s4.8.9 4.8 2.5v3.6c0 2.9-2.1 5-4.8 5s-4.8-2.1-4.8-5v-3.6z" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"/><circle cx="10" cy="12.2" r="1" fill="currentColor"/><circle cx="14" cy="12.2" r="1" fill="currentColor"/></svg>`,
    "google-flow": `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4.5 9.5c2.2-2.8 5.2-2.8 7.5 0s5.3 2.8 7.5 0M4.5 14.5c2.2-2.8 5.2-2.8 7.5 0s5.3 2.8 7.5 0" fill="none" stroke="currentColor" stroke-width="1.95" stroke-linecap="round"/></svg>`,
    openrouter: `<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="6.2" cy="12" r="2" fill="none" stroke="currentColor" stroke-width="1.8"/><circle cx="17.8" cy="7" r="2" fill="none" stroke="currentColor" stroke-width="1.8"/><circle cx="17.8" cy="17" r="2" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M8.2 11.2l7.6-3.4M8.2 12.8l7.6 3.4" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>`,
    butler: `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.5l2.1 6.4 6.4 2.1-6.4 2.1L12 20.5l-2.1-6.4-6.4-2.1 6.4-2.1L12 3.5z" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linejoin="round"/></svg>`,
  };

  function resolveBrandKey(swId, swObj = null, modelHint = "") {
    const sid = String(swId || (swObj && swObj.id) || "").toLowerCase();
    const sname = String((swObj && swObj.name) || "").toLowerCase();
    const baseUrl = String((swObj && swObj.extra && swObj.extra.base_url) || "").toLowerCase();
    const presetId = String((swObj && swObj.extra && swObj.extra.preset_id) || "").toLowerCase();
    const mLow = String(modelHint || "").toLowerCase();

    if (sid === "butler") return "butler";
    if (sid.includes("antigravity")) return "antigravity";
    if (sid === "codex" || sid.includes("codex") || sid.includes("openai")) return "codex";
    if (sid.includes("deepseek") || presetId === "deepseek_api" || baseUrl.includes("deepseek.com")) return "deepseek";
    if (sid.includes("claude") || sid.includes("anthropic") || presetId === "anthropic" || baseUrl.includes("anthropic.com")) return "claude";
    if (sid === "google-flow" || sid.includes("flow")) return "google-flow";
    if (sid.includes("gemini")) return "gemini";
    if (sid.includes("workbuddy") || sid.includes("hunyuan") || presetId === "hunyuan" || baseUrl.includes("hunyuan")) return "workbuddy";
    if (sid.includes("doubao") || sid.includes("volc") || presetId === "volcengine" || baseUrl.includes("volces.com") || sname.includes("豆包")) return "doubao";
    if (sid.includes("grok") || presetId === "xai" || baseUrl.includes("api.x.ai")) return "grok";
    if (sid.includes("hermes")) return "hermes";
    if (sid.includes("openclaw")) return "openclaw";
    if (sid.includes("opencode")) return "opencode";
    if (sid.includes("qwen") || sname.includes("千问")) return "qwen";
    if (sid.includes("kimi") || baseUrl.includes("moonshot")) return "kimi";
    if (sid.includes("openrouter") || presetId === "openrouter" || baseUrl.includes("openrouter")) {
      if (mLow.includes("claude")) return "claude";
      if (mLow.includes("deepseek")) return "deepseek";
      if (mLow.includes("gemini")) return "gemini";
      if (mLow.includes("gpt") || mLow.includes("o3") || mLow.includes("o4")) return "codex";
      if (mLow.includes("grok")) return "grok";
      if (mLow.includes("qwen")) return "qwen";
      return "openrouter";
    }
    if (sid.includes("lmstudio") || presetId === "lmstudio") return "lmstudio";
    if (sid.includes("ollama") || presetId === "ollama") return "ollama";
    // Generic custom / API fallback: match by software name or model family
    const hay = `${sname} ${baseUrl} ${mLow}`;
    if (hay.includes("claude") || hay.includes("anthropic")) return "claude";
    if (hay.includes("deepseek")) return "deepseek";
    if (hay.includes("gemini")) return "gemini";
    if (hay.includes("gpt") || hay.includes("openai") || hay.includes("codex")) return "codex";
    if (hay.includes("grok")) return "grok";
    if (hay.includes("qwen")) return "qwen";
    if (hay.includes("kimi")) return "kimi";
    if (hay.includes("doubao") || hay.includes("豆包")) return "doubao";
    return "generic";
  }

  function getMemberStatusDotSpec(memberObj, isRemoved = false) {
    if (!memberObj || isRemoved) return null;
    const st = String(memberObj.state || "idle");
    if (st === "running") return { cls: "is-running", title: `运行中：${memberObj.action_text || "处理中"}` };
    if (st === "waiting_write" || st === "waiting_approval") {
      return { cls: "is-waiting", title: memberObj.action_text || "等待中" };
    }
    if (st === "error") return { cls: "is-error", title: "运行出错" };
    if (st === "disconnected") return { cls: "is-offline", title: "未连接" };
    if (st === "paused") return { cls: "is-paused", title: "已暂停" };
    return null;
  }

  function renderBrandAvatarHtml({
    swId = "",
    swObj = null,
    model = "",
    fallbackText = "AI",
    size = "md",
    memberObj = null,
    isRemoved = false,
    isMine = false,
    clickable = false,
    title = "",
    ariaLabel = "",
    extraClass = "",
  } = {}) {
    const tag = clickable ? "button" : "span";
    const typeAttr = clickable ? ' type="button"' : "";
    const sw = swObj || (swId && swId !== "butler" ? swById(swId) : null);
    const brandKey = isMine ? "mine" : resolveBrandKey(swId, sw, model);
    const svg = !isMine && BRAND_LOGO_SVGS[brandKey] ? BRAND_LOGO_SVGS[brandKey] : "";
    const mono = isMine ? "我" : ((sw && sw.icon_text) || String(fallbackText || "AI").slice(0, 2).toUpperCase());
    const dot = !isMine ? getMemberStatusDotSpec(memberObj, isRemoved) : null;
    const cls = [
      "msg-avatar",
      `avatar-sz-${size}`,
      isMine ? "sw-badge-mine" : `brand-tone-${brandKey}`,
      clickable ? "is-clickable" : "",
      isRemoved ? "is-removed" : "",
      extraClass,
    ]
      .filter(Boolean)
      .join(" ");
    const titleAttr = title ? ` title="${esc(title)}"` : "";
    const ariaAttr = ariaLabel ? ` aria-label="${esc(ariaLabel)}"` : "";
    return `<${tag}${typeAttr} class="${cls}"${titleAttr}${ariaAttr}>${
      svg ? `<span class="brand-svg-wrap">${svg}</span>` : `<span class="brand-mono-txt">${esc(mono)}</span>`
    }${dot ? `<span class="avatar-status-dot ${dot.cls}" title="${esc(dot.title)}"></span>` : ""}</${tag}>`;
  }

  function formatCompactModelAndEffort(rawModel, rawEffort = "", swObj = null) {
    let base = formatModelShortLabel(rawModel || "");
    if (!base) return { label: "", modelShort: "", effort: "", fullTitle: "" };
    // Strip leading software prefix if formatted as "Antigravity · model"
    if (base.includes(" · ")) {
      const segs = base.split(" · ").map((x) => x.trim()).filter(Boolean);
      base = segs[segs.length - 1] || base;
    }
    let clean = base
      .replace(/^custom:[^:]+:/i, "")
      .replace(/^[a-z0-9_-]+\//i, "")
      .replace(/-\d{8}$/, "")
      .trim();

    let suffixEffort = "";
    const parenEff = clean.match(/\s*\((off|low|medium|high|xhigh|max)\)\s*$/i);
    if (parenEff) {
      suffixEffort = parenEff[1].toLowerCase();
      clean = clean.slice(0, parenEff.index).trim();
    } else {
      const dashEff = clean.match(/-(off|low|medium|high|xhigh|max)$/i);
      if (dashEff) {
        suffixEffort = dashEff[1].toLowerCase();
        clean = clean.slice(0, dashEff.index).trim();
      }
    }

    const low = clean.toLowerCase();
    let shortName = clean;
    const mGemini4 = low.match(/^gemini[\s_-]*4[\s_-]+([a-z0-9.]+)$/);
    const mGeminiVer = low.match(/^gemini[\s_-]*(\d+(?:\.\d+)?)[\s_-]+(flash|pro|ultra)(?:[\s_-]+(.+))?$/);
    const mClaudeNew = low.match(/^claude[\s_-]*(opus|sonnet|haiku)[\s_-]*(\d+(?:[.\-_]\d+)?)$/);
    const mClaudeOld = low.match(/^claude[\s_-]*(\d+(?:[.\-_]\d+)?)[\s_-]*(opus|sonnet|haiku)$/);
    const mGpt = low.match(/^gpt[\s_-]*(\d+(?:\.\d+)?)(?:[\s_-]+([a-z0-9.-]+))?$/);
    if (mGemini4) {
      const elem = mGemini4[1];
      shortName = elem.charAt(0).toUpperCase() + elem.slice(1);
    } else if (mGeminiVer) {
      const ver = mGeminiVer[1];
      const tier = mGeminiVer[2].charAt(0).toUpperCase() + mGeminiVer[2].slice(1);
      shortName = Number(ver) >= 3 ? `${ver} ${tier}` : `Gemini ${ver} ${tier}`;
    } else if (mClaudeNew) {
      const fam = mClaudeNew[1].charAt(0).toUpperCase() + mClaudeNew[1].slice(1);
      const ver = mClaudeNew[2].replace(/[-_]/g, ".");
      shortName = `${fam} ${ver}`;
    } else if (mClaudeOld) {
      const fam = mClaudeOld[2].charAt(0).toUpperCase() + mClaudeOld[2].slice(1);
      const ver = mClaudeOld[1].replace(/[-_]/g, ".");
      shortName = `${fam} ${ver}`;
    } else if (mGpt) {
      const ver = mGpt[1];
      const sub = mGpt[2]
        ? " " +
          mGpt[2]
            .split(/[-_\s]+/)
            .filter(Boolean)
            .map((w) => (w.toLowerCase() === "oss" ? "OSS" : w.charAt(0).toUpperCase() + w.slice(1)))
            .join(" ")
        : "";
      shortName = `GPT-${ver}${sub}`;
    } else if (low === "deepseek-reasoner" || low.startsWith("deepseek-r1")) {
      shortName = "DeepSeek R1";
    } else if (low === "deepseek-chat") {
      shortName = "DS Chat";
    } else if (low === "deepseek-flash") {
      shortName = "DS Flash";
    } else if (low.startsWith("grok-")) {
      shortName = clean
        .split(/[-_]+/)
        .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
        .join(" ");
    } else if (low.startsWith("qwen")) {
      shortName = clean
        .replace(/-plus$/i, "")
        .split(/[-_]+/)
        .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
        .join(" ");
    } else if (low.startsWith("kimi")) {
      shortName = clean
        .split(/[-_]+/)
        .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
        .join(" ");
    } else if (low.startsWith("doubao-seed-")) {
      const dv = low.replace(/^doubao-seed-/, "").replace(/-(\d{6,8})$/, "").replace(/-/g, ".");
      shortName = `Doubao ${dv}`;
    } else if (low.startsWith("doubao-")) {
      shortName = clean.replace(/^doubao-/i, "Doubao ").replace(/-latest$/i, "").replace(/-\d{6,8}$/, "");
    } else if (low.startsWith("hunyuan-")) {
      shortName = clean.replace(/^hunyuan-/i, "Hunyuan ").replace(/-latest$/i, "");
    }

    // Decide whether to attach untranslated effort (`low` / `medium` / `high` / `xhigh` / `max` / `off`)
    const reqEff = String(rawEffort || "").trim().toLowerCase();
    const validEffs = new Set(["off", "low", "medium", "high", "xhigh", "max"]);
    let showEffort = "";
    const resolved = swObj ? resolveClientModelAndEffort(swObj, rawModel, reqEff || suffixEffort) : null;
    const isMultiTier = Boolean(
      (resolved && resolved.spec && Array.isArray(resolved.spec.efforts) && resolved.spec.efforts.length >= 2) ||
        (!swObj &&
          (low.startsWith("gpt-5") ||
            low.startsWith("o3") ||
            low.startsWith("o4") ||
            low.startsWith("gemini-2.5") ||
            low.startsWith("claude-sonnet-4") ||
            low.startsWith("claude-opus-4") ||
            low === "deepseek-reasoner" ||
            low.startsWith("grok-4")))
    );
    const fixedOnly = low === "deepseek-chat";
    if (isMultiTier && !fixedOnly) {
      const effCand = validEffs.has(reqEff)
        ? reqEff
        : resolved && validEffs.has(String(resolved.effort || "").toLowerCase())
        ? String(resolved.effort).toLowerCase()
        : validEffs.has(suffixEffort)
        ? suffixEffort
        : "";
      showEffort = effCand;
    }

    const label = showEffort ? `${shortName} · ${showEffort}` : shortName;
    const swName = swObj && swObj.name ? swObj.name : "";
    const fullParts = [
      swName ? `软件：${swName}` : "",
      `模型：${base}`,
      showEffort ? `推理档位：${showEffort}` : "",
    ].filter(Boolean);
    return { label, modelShort: shortName, effort: showEffort, fullTitle: fullParts.join(" · ") };
  }

  function formatDisplayDuty(rawRoleTitle, memberObj = null) {
    let s = String(rawRoleTitle || "").trim();
    if (s === "群主" || s === "项目经理" || s === "成员" || s === "新成员" || s === "协作员" || s === "协作帮手") {
      s = "";
    }
    if (s) {
      s = s.replace(/^(?:主要负责|专门负责|专责|负责|专门|协助完成|协助|承担)+/, "").replace(/^[、，,；;。：:\s]+/, "").trim();
    }
    if (!s && memberObj) {
      if (memberObj.is_owner) {
        const rp = String(memberObj.role_prompt || "").trim();
        if (rp && /[\u4e00-\u9fa5]/.test(rp.slice(0, 24))) {
          s = rp
            .split(/[。；;\n]/)[0]
            .replace(/^(?:主要负责|专门负责|专责|负责|专门)+/, "")
            .trim()
            .slice(0, 22);
        }
        if (!s) s = "统筹规划、分工与验收";
      } else if (memberObj.role_kind === "pm") {
        s = "跟进步骤进度与交付验收";
      }
    }
    return s;
  }

  function renderPermMicroIconHtml(perm) {
    if (perm === "write") {
      return `<span class="perm-micro-ico is-write" title="权限：能改文件" aria-label="权限：能改文件"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M11.3 2.7a1.5 1.5 0 0 1 2.1 2.1L6.1 12.1 3 13l.9-3.1 7.4-7.2z" fill="none" stroke="currentColor" stroke-width="1.55" stroke-linecap="round" stroke-linejoin="round"/></svg></span>`;
    }
    if (perm === "exec") {
      return `<span class="perm-micro-ico is-exec" title="权限：能执行命令（危险命令仍问我）" aria-label="权限：能执行命令"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.2 4.5L6.8 8l-3.6 3.5M8.2 11.5h4.6" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"/></svg></span>`;
    }
    return "";
  }

  const OWNER_CROWN_SVG = `<svg class="owner-crown-ico" viewBox="0 0 16 16" aria-hidden="true"><path d="M2.4 11.8L3.4 5.2l3 2.5L8 4.2l1.6 3.5 3-2.5 1 6.6H2.4z" fill="none" stroke="currentColor" stroke-width="1.45" stroke-linejoin="round"/></svg>`;

  function insertMentionIntoComposer(memberName) {
    const g = currentGroup();
    const inp = $("#chat-input");
    if (!g || g.archived || !inp || !memberName) return;
    const token = `@${memberName}`;
    const cur = inp.value || "";
    if (!cur.includes(token)) {
      const pos = typeof inp.selectionStart === "number" ? inp.selectionStart : cur.length;
      const before = cur.slice(0, pos);
      const after = cur.slice(pos);
      const padLeft = before && !/\s$/.test(before) ? " " : "";
      const next = `${before}${padLeft}${token} ${after.replace(/^\s+/, "")}`;
      inp.value = next;
      const nextPos = before.length + padLeft.length + token.length + 1;
      inp.focus();
      inp.setSelectionRange(nextPos, nextPos);
    } else {
      inp.focus();
    }
    updateInterruptButtonState();
  }

  function getStoredThemeOverride() {
    try {
      const v = localStorage.getItem("color-scheme");
      return v === "light" || v === "dark" ? v : "";
    } catch {
      return "";
    }
  }

  function applyColorSchemeMode(mode) {
    const meta = document.querySelector('meta[name="color-scheme"]');
    const valid = mode === "light" || mode === "dark" ? mode : "";
    try {
      if (valid) localStorage.setItem("color-scheme", valid);
      else localStorage.removeItem("color-scheme");
    } catch {}
    if (meta) meta.content = valid || "light dark";
  }

  function toggleComfortColorScheme() {
    const stored = getStoredThemeOverride();
    const sysPref = window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
    const currentRendered = stored || sysPref;
    const target = currentRendered === "dark" ? "light" : "dark";
    // Per dark-mode-toggle: if target matches current OS preference, clear override instead of pinning
    if (target === sysPref) applyColorSchemeMode("system");
    else applyColorSchemeMode(target);
  }

  function renderSyncManifestHtml(manifest) {
    if (!Array.isArray(manifest) || manifest.length === 0) return "";
    const pills = manifest
      .map((it) => {
        const st = it.status || it.state || "unchanged";
        const tag = st === "initial" ? "首次发送" : st === "updated" ? "有变动·已补发" : "未变·已省略";
        return `<span class="sync-pill ${esc(st)}"><strong>${esc(it.label)}</strong> · ${tag}</span>`;
      })
      .join("");
    return `<div class="sync-manifest-bar"><span class="agent-meta-muted" style="align-self:center">本轮按模块增量校验：</span>${pills}</div>`;
  }

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtInline(raw) {
    return esc(raw)
      .replace(/\[([^\]]+)\]\(file:\/\/[^)]+\)/g, "<code>$1</code>")
      .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>')
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/`([^`\n]+)`/g, "<code>$1</code>");
  }

  // -------------------- 3-Level Deterministic Outline Normalizer & Nested List Renderer (S08-v0.1) --------------------
  const OPEN_BRACKETS = new Set(["(", "（", "[", "【", "{"]);
  const CLOSE_BRACKETS = new Set([")", "）", "]", "】", "}"]);

  function splitTopLevelClient(text, sepRe) {
    if (!text) return [];
    let depth = 0;
    let inTick = false;
    let inQuote = "";
    const safeFlags = new Array(text.length).fill(false);
    for (let idx = 0; idx < text.length; idx++) {
      const ch = text[idx];
      if (ch === "`") {
        inTick = !inTick;
        continue;
      }
      if (inTick) continue;
      if (inQuote) {
        if (ch === inQuote && (idx === 0 || text[idx - 1] !== "\\")) inQuote = "";
        continue;
      }
      if (ch === '"' || ch === "'") {
        inQuote = ch;
        continue;
      }
      if (OPEN_BRACKETS.has(ch)) depth++;
      else if (CLOSE_BRACKETS.has(ch) && depth > 0) depth--;
      else if (depth === 0) safeFlags[idx] = true;
    }

    const flags = sepRe.flags.includes("g") ? sepRe.flags : `${sepRe.flags}g`;
    const re = new RegExp(sepRe.source, flags);
    const cuts = [];
    let m;
    while ((m = re.exec(text)) !== null) {
      if (m.index < safeFlags.length && safeFlags[m.index]) {
        cuts.push([m.index, m.index + m[0].length]);
      }
      if (m[0].length === 0) re.lastIndex++;
    }
    if (!cuts.length) return text.trim() ? [text.trim()] : [];
    const parts = [];
    let last = 0;
    for (const [cs, ce] of cuts) {
      const chunk = text.slice(last, cs).trim();
      if (chunk) parts.push(chunk);
      last = ce;
    }
    const tail = text.slice(last).trim();
    if (tail) parts.push(tail);
    return parts;
  }

  function parseSingleOutlineNodeClient(rawItem, depth = 1, maxDepth = 3) {
    const txt = String(rawItem || "").trim().replace(/[；;。]+$/, "");
    if (depth >= maxDepth || txt.length <= 44) {
      return { text: txt, children: [] };
    }
    const leadColon = splitTopLevelClient(txt, /\s*[：:]\s*/g);
    if (leadColon.length >= 2 && leadColon[0].length >= 2 && leadColon[0].length <= 46) {
      const head = leadColon[0].trim();
      const rest = leadColon.slice(1).join("：").trim();
      const subClauses = splitTopLevelClient(rest, /[；;]\s*/g);
      if (subClauses.length >= 2) {
        return {
          text: head,
          children: subClauses.filter((s) => s.trim()).map((s) => parseSingleOutlineNodeClient(s, depth + 1, maxDepth)),
        };
      }
      const dashParts = splitTopLevelClient(rest, /\s*——\s*/g);
      if (dashParts.length === 2 && rest.length > 52) {
        return {
          text: `${head}：${dashParts[0]}`,
          children: [parseSingleOutlineNodeClient(dashParts[1], depth + 1, maxDepth)],
        };
      }
      if (rest.length > 58) {
        return { text: head, children: [{ text: rest, children: [] }] };
      }
    }

    const subClauses = splitTopLevelClient(txt, /[；;]\s*/g);
    if (subClauses.length >= 2) {
      return {
        text: subClauses[0],
        children: subClauses.slice(1).filter((s) => s.trim()).map((s) => parseSingleOutlineNodeClient(s, depth + 1, maxDepth)),
      };
    }
    const dashClauses = splitTopLevelClient(txt, /\s*——\s*/g);
    if (dashClauses.length === 2 && txt.length > 52) {
      const subCommas = splitTopLevelClient(dashClauses[1], /，(?=(?:看到|被|全程|若|当|否则))/g);
      if (subCommas.length >= 2 && depth + 1 <= maxDepth) {
        return {
          text: dashClauses[0],
          children: subCommas.filter((s) => s.trim()).map((s) => ({ text: s.trim(), children: [] })),
        };
      }
      return { text: dashClauses[0], children: [{ text: dashClauses[1], children: [] }] };
    }
    return { text: txt, children: [] };
  }

  function normalizeOutlineClient(val, maxDepth = 3) {
    if (val == null) return { summary: "", items: [] };
    if (Array.isArray(val)) {
      const items = [];
      for (const x of val) {
        if (typeof x === "string" && x.trim()) {
          items.push(parseSingleOutlineNodeClient(x.trim(), 1, maxDepth));
        } else if (x && typeof x === "object") {
          const sub = normalizeOutlineClient(x, maxDepth);
          if (sub.summary && sub.items.length) items.push({ text: sub.summary, children: sub.items.slice(0, 8) });
          else if (sub.summary) items.push({ text: sub.summary, children: [] });
          else items.push(...sub.items);
        }
      }
      return { summary: "", items };
    }
    if (typeof val === "object") {
      const summary = String(val.summary || val.title || "").trim();
      const rawItems = val.items || val.children || [];
      const items = [];
      for (const it of rawItems) {
        if (typeof it === "string" && it.trim()) {
          items.push(parseSingleOutlineNodeClient(it.trim(), 1, maxDepth));
        } else if (it && typeof it === "object") {
          const t = String(it.title || it.text || it.label || "").trim();
          const rawCh = it.children || it.items || [];
          const chNodes = [];
          if (maxDepth > 1) {
            for (const ch of rawCh) {
              if (typeof ch === "string" && ch.trim()) {
                chNodes.push(parseSingleOutlineNodeClient(ch.trim(), 2, maxDepth));
              } else if (ch && typeof ch === "object") {
                const ct = String(ch.title || ch.text || "").trim();
                const gch =
                  maxDepth >= 3
                    ? (ch.children || [])
                        .map((g) => String(typeof g === "object" && g ? g.text || "" : g).trim())
                        .filter(Boolean)
                        .map((gt) => ({ text: gt, children: [] }))
                    : [];
                if (ct) chNodes.push({ text: ct, children: gch });
              }
            }
          }
          if (t) items.push({ text: t, children: chNodes });
        }
      }
      if (summary && !items.length) return normalizeOutlineClient(summary, maxDepth);
      return { summary, items };
    }

    const text = String(val).trim();
    if (!text) return { summary: "", items: [] };

    const lines = text.split("\n").map((l) => l.replace(/\s+$/, "")).filter((l) => l.trim());
    const mdRe = /^(\s*)(?:[-*•▪▸]|\d{1,2}[.)、]|[①-⑩])\s+(.+)$/;
    const matches = lines.map((l) => l.match(mdRe));
    if (matches.filter(Boolean).length >= 2) {
      const sumLines = [];
      const rootItems = [];
      let idx = 0;
      while (idx < lines.length && !matches[idx]) {
        sumLines.push(lines[idx].trim().replace(/[：:]+$/, ""));
        idx++;
      }
      for (let j = idx; j < lines.length; j++) {
        const m = matches[j];
        if (!m) {
          if (rootItems.length) rootItems[rootItems.length - 1].children.push({ text: lines[j].trim(), children: [] });
          else sumLines.push(lines[j].trim());
          continue;
        }
        const spaces = m[1].replace(/\t/g, "  ").length;
        const lvl = Math.min(maxDepth, 1 + Math.floor(spaces / 2));
        const node = parseSingleOutlineNodeClient(m[2].trim(), lvl, maxDepth);
        if (lvl === 1 || !rootItems.length) rootItems.push(node);
        else if (lvl === 2 || !rootItems[rootItems.length - 1].children.length) rootItems[rootItems.length - 1].children.push(node);
        else rootItems[rootItems.length - 1].children[rootItems[rootItems.length - 1].children.length - 1].children.push({ text: node.text, children: [] });
      }
      return { summary: sumLines.join(" ").trim(), items: rootItems };
    }

    const hasFirst = /(?:^|[：:；;。\s])(?:1[.)、]|①|\(1\)|（1）)\s*/.test(text);
    const hasSecond = /[；;。\s](?:2[.)、]|②|\(2\)|（2）)\s*/.test(text);
    if (hasFirst && hasSecond) {
      const firstRe = /(?:1[.)、]|①|\(1\)|（1）)\s*/g;
      let firstPos = -1;
      let firstEnd = -1;
      let fm;
      while ((fm = firstRe.exec(text)) !== null) {
        const pos = fm.index;
        let d = 0;
        let tick = false;
        for (let k = 0; k < pos; k++) {
          const ch = text[k];
          if (ch === "`") tick = !tick;
          else if (!tick) {
            if (OPEN_BRACKETS.has(ch)) d++;
            else if (CLOSE_BRACKETS.has(ch) && d > 0) d--;
          }
        }
        if (d === 0 && (pos === 0 || " ：:；;。\n\t".includes(text[pos - 1]))) {
          firstPos = pos;
          firstEnd = pos + fm[0].length;
          break;
        }
      }
      if (firstPos >= 0) {
        const summary = text.slice(0, firstPos).trim().replace(/[：:。；;]+$/, "");
        const bodyPart = text.slice(firstEnd).trim();
        const rawChunks = splitTopLevelClient(bodyPart, /(?:[；;。\n]|(?<=[:：]))\s*(?:\d{1,2}[.)、]|[①-⑩]|\(\d{1,2}\)|（\d{1,2}）)\s*/g);
        if (rawChunks.length >= 2) {
          return {
            summary,
            items: rawChunks.filter((c) => c.trim()).map((c) => parseSingleOutlineNodeClient(c, 1, maxDepth)),
          };
        }
      }
    }

    if (text.length > 75) {
      const semiParts = splitTopLevelClient(text, /[；;]\s*/g);
      if (semiParts.length >= 3) {
        return {
          summary: "",
          items: semiParts.filter((s) => s.trim()).map((s) => ({ text: s.replace(/。+$/, ""), children: [] })),
        };
      }
    }

    return { summary: text, items: [] };
  }

  function renderOutlineHtml(val) {
    const out = normalizeOutlineClient(val, 3);
    if (!out.items || out.items.length === 0) {
      return `<div class="outline-root"><div>${fmtInline(out.summary || "")}</div></div>`;
    }
    const itemsHtml = out.items
      .map((it, idx) => {
        const lv2Html =
          it.children && it.children.length
            ? `<ul class="outline-lv2">${it.children
                .map((ch) => {
                  const lv3Html =
                    ch.children && ch.children.length
                      ? `<ul class="outline-lv3">${ch.children.map((gch) => `<li>· ${fmtInline(gch.text)}</li>`).join("")}</ul>`
                      : "";
                  return `<li><div>• ${fmtInline(ch.text)}</div>${lv3Html}</li>`;
                })
                .join("")}</ul>`
            : "";
        return `<li class="outline-item-1"><div class="outline-row-1"><span class="outline-idx-pill">${idx + 1}</span><span>${fmtInline(it.text)}</span></div>${lv2Html}</li>`;
      })
      .join("");
    return `<div class="outline-root">${out.summary ? `<div class="outline-summary">${fmtInline(out.summary)}</div>` : ""}<ol class="outline-lv1">${itemsHtml}</ol></div>`;
  }

  function renderNestedMdListHtml(rawListLines) {
    const itemRe = /^(\s*)([-*•▪▸]|\d{1,2}[.)、]|[①-⑩])\s+(.+)$/;
    const rootNodes = [];
    let rootOrdered = false;
    rawListLines.forEach((ln, i) => {
      const m = ln.match(itemRe);
      if (!m) {
        if (rootNodes.length) {
          rootNodes[rootNodes.length - 1].children.push({ text: ln.trim(), ordered: false, children: [] });
        }
        return;
      }
      const spaces = m[1].replace(/\t/g, "  ").length;
      const lvl = Math.min(3, 1 + Math.floor(spaces / 2));
      const isOrd = /^\d|[①-⑩]/.test(m[2]);
      if (i === 0 && lvl === 1) rootOrdered = isOrd;
      const node = { text: m[3].trim(), ordered: isOrd, children: [] };
      if (lvl === 1 || !rootNodes.length) {
        rootNodes.push(node);
      } else if (lvl === 2 || !rootNodes[rootNodes.length - 1].children.length) {
        rootNodes[rootNodes.length - 1].children.push(node);
      } else {
        const lv2List = rootNodes[rootNodes.length - 1].children;
        lv2List[lv2List.length - 1].children.push(node);
      }
    });
    const renderLevel = (nodes, ordered) => {
      if (!nodes || !nodes.length) return "";
      const tag = ordered ? "ol" : "ul";
      const lis = nodes
        .map((n) => {
          const childOrdered = n.children && n.children.length ? Boolean(n.children[0].ordered) : false;
          return `<li>${fmtInline(n.text)}${renderLevel(n.children, childOrdered)}</li>`;
        })
        .join("");
      return `<${tag}>${lis}</${tag}>`;
    };
    return renderLevel(rootNodes, rootOrdered);
  }

  function fmtMd(str) {
    let src = String(str ?? "");
    if (!src) return "";
    const stripped = src.replace(/⚠\s*API error \(attempt \d+\):[^\n]*\n?/g, "").trim();
    src = stripped || (src.includes("⚠ API error") ? "网络连接短暂中断，请再发一次重试。" : src);
    const segments = [];
    const fenceRe = /```([a-zA-Z0-9_+-]*)\n?([\s\S]*?)```/g;
    let last = 0;
    let m;
    while ((m = fenceRe.exec(src)) !== null) {
      if (m.index > last) segments.push({ kind: "text", val: src.slice(last, m.index) });
      segments.push({ kind: "code", lang: m[1] || "代码", val: (m[2] || "").replace(/\n$/, "") });
      last = fenceRe.lastIndex;
    }
    if (last < src.length) segments.push({ kind: "text", val: src.slice(last) });

    const listLineRe = /^\s*(?:[-*•▪▸]|\d{1,2}[.)、]|[①-⑩])\s+/;
    const out = [];
    for (const seg of segments) {
      if (seg.kind === "code") {
        const langLow = String(seg.lang || "").trim().toLowerCase();
        if (langLow === "unitable-action" || langLow === "unitable_action") {
          out.push(
            `<details class="unitable-raw-action-fold"><summary>已执行的平台指令（点击展开详情）</summary><pre class="md-code-block" role="region" aria-label="平台指令" tabindex="0"><code>${esc(seg.val)}</code></pre></details>`
          );
          continue;
        }
        out.push(
          `<div class="md-code-wrap"><div class="md-code-head"><span>${esc(seg.lang)}</span><button type="button" class="ghost-xs-btn" data-copy-code="1">复制</button></div><pre class="md-code-block" role="region" aria-label="代码片段" tabindex="0"><code>${esc(seg.val)}</code></pre></div>`
        );
        continue;
      }
      const lines = seg.val.split("\n");
      let i = 0;
      while (i < lines.length) {
        const ln = lines[i];
        if (!ln.trim()) {
          i++;
          continue;
        }
        // Markdown Table
        if (ln.trim().startsWith("|") && i + 1 < lines.length && /^\s*\|[\s\-:|]+\|\s*$/.test(lines[i + 1])) {
          const parseRow = (r) =>
            r
              .trim()
              .replace(/^\|/, "")
              .replace(/\|$/, "")
              .split("|")
              .map((c) => fmtInline(c.trim()));
          const heads = parseRow(ln);
          i += 2;
          const bodyRows = [];
          while (i < lines.length && lines[i].trim().startsWith("|")) {
            bodyRows.push(parseRow(lines[i]));
            i++;
          }
          out.push(
            `<div class="md-table-wrap" tabindex="0" role="region" aria-label="数据表格"><table class="md-table"><thead><tr>${heads.map((h) => `<th>${h}</th>`).join("")}</tr></thead><tbody>${bodyRows
              .map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`)
              .join("")}</tbody></table></div>`
          );
          continue;
        }
        // Headings
        const hMatch = ln.match(/^(#{1,4})\s+(.+)$/);
        if (hMatch) {
          const lv = Math.min(4, hMatch[1].length);
          out.push(`<h${lv}>${fmtInline(hMatch[2])}</h${lv}>`);
          i++;
          continue;
        }
        // Horizontal rule
        if (/^\s*(-{3,}|\*{3,})\s*$/.test(ln)) {
          out.push(`<hr class="subtle-hr">`);
          i++;
          continue;
        }
        // Multi-level nested list (1~3 levels)
        if (listLineRe.test(ln)) {
          const rawListLines = [];
          while (i < lines.length && listLineRe.test(lines[i])) {
            rawListLines.push(lines[i]);
            i++;
          }
          out.push(renderNestedMdListHtml(rawListLines));
          continue;
        }
        // Blockquote
        if (/^\s*>\s?/.test(ln)) {
          const qLines = [];
          while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
            qLines.push(fmtInline(lines[i].replace(/^\s*>\s?/, "")));
            i++;
          }
          out.push(`<blockquote>${qLines.join("<br>")}</blockquote>`);
          continue;
        }
        // Paragraph (with automatic 3-level outline structuring for dense inline walls of text)
        const rawParaLines = [];
        while (
          i < lines.length &&
          lines[i].trim() &&
          !/^(#{1,4}\s+|\s*(?:[-*•▪▸]|\d{1,2}[.)、]|[①-⑩])\s+|\s*>\s?|\s*\|)/.test(lines[i])
        ) {
          rawParaLines.push(lines[i]);
          i++;
        }
        if (rawParaLines.length) {
          const joinedRaw = rawParaLines.join("\n").trim();
          if (joinedRaw.length > 85) {
            const parsed = normalizeOutlineClient(joinedRaw, 3);
            if (parsed.items && parsed.items.length >= 2) {
              out.push(renderOutlineHtml(parsed));
              continue;
            }
          }
          out.push(`<p>${rawParaLines.map((pl) => fmtInline(pl)).join("\n")}</p>`);
        } else {
          out.push(`<p>${fmtInline(lines[i])}</p>`);
          i++;
        }
      }
    }
    return `<div class="md-body">${out.join("")}</div>`;
  }

  const AUTH_TOKEN_SESSION_KEY = "unitable_auth_token";

  function captureAuthTokenFromUrl() {
    try {
      const url = new URL(window.location.href);
      const tok = url.searchParams.get("token");
      if (tok && tok.trim()) {
        sessionStorage.setItem(AUTH_TOKEN_SESSION_KEY, tok.trim());
        url.searchParams.delete("token");
        const cleanUrl = url.pathname + (url.search ? url.search : "") + (url.hash || "");
        window.history.replaceState(null, "", cleanUrl);
      }
    } catch (_err) {
      // ignore storage/history errors
    }
  }

  function getAuthToken() {
    try {
      return (sessionStorage.getItem(AUTH_TOKEN_SESSION_KEY) || "").trim();
    } catch (_err) {
      return "";
    }
  }

  function setAuthToken(tok) {
    try {
      const clean = String(tok || "").trim();
      if (clean) sessionStorage.setItem(AUTH_TOKEN_SESSION_KEY, clean);
      else sessionStorage.removeItem(AUTH_TOKEN_SESSION_KEY);
    } catch (_err) {}
  }

  function appendAuthTokenToUrl(rawUrl) {
    const tok = getAuthToken();
    if (!tok || !rawUrl) return rawUrl;
    const sep = rawUrl.includes("?") ? "&" : "?";
    return `${rawUrl}${sep}token=${encodeURIComponent(tok)}`;
  }

  function showAuthGateOverlay(errText = "") {
    const ov = $("#unitable-auth-overlay");
    if (!ov) return;
    STATE.authRequired = true;
    const isEn = window.UniTableI18n && window.UniTableI18n.getLang() === "en";
    const errEl = $("#auth-gate-error");
    if (errEl) {
      if (errText) {
        errEl.textContent = window.UniTableI18n && isEn ? window.UniTableI18n.translate(errText) : errText;
        errEl.hidden = false;
      } else {
        errEl.textContent = "";
        errEl.hidden = true;
      }
    }
    ov.hidden = false;
    window.UniTableI18n?.scheduleApplyDom?.();
    setTimeout(() => $("#inp-auth-token")?.focus(), 40);
  }

  function hideAuthGateOverlay() {
    const ov = $("#unitable-auth-overlay");
    if (ov) ov.hidden = true;
    STATE.authRequired = false;
    const errEl = $("#auth-gate-error");
    if (errEl) {
      errEl.textContent = "";
      errEl.hidden = true;
    }
  }

  async function copyTextToClipboard(text) {
    const val = String(text || "");
    if (!val) return false;
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      try {
        await navigator.clipboard.writeText(val);
        return true;
      } catch (_err) {
        // fall through to textarea fallback (e.g. non-HTTPS LAN origin)
      }
    }
    try {
      const ta = document.createElement("textarea");
      ta.value = val;
      ta.setAttribute("readonly", "readonly");
      ta.style.position = "fixed";
      ta.style.top = "-9999px";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      ta.setSelectionRange(0, val.length);
      const ok = document.execCommand("copy");
      ta.remove();
      return Boolean(ok);
    } catch (_err) {
      return false;
    }
  }

  function promoteToastStackToTopLayer() {
    const stack = $("#toast-stack");
    if (!stack || typeof stack.showPopover !== "function") return;
    if (stack.childElementCount === 0) {
      if (stack.matches && stack.matches(":popover-open")) {
        try {
          stack.hidePopover();
        } catch (_e) {}
      }
      return;
    }
    try {
      if (stack.matches && stack.matches(":popover-open")) {
        stack.hidePopover();
      }
      stack.showPopover();
    } catch (_e) {}
  }

  function toast(msg, ms = 3400, opts = null) {
    const displayMsg =
      window.UniTableI18n && window.UniTableI18n.getLang() === "en" ? window.UniTableI18n.translate(String(msg ?? "")) : String(msg ?? "");
    const stack = $("#toast-stack");
    const sr = $("#sr-announcer");
    if (sr) sr.textContent = displayMsg;
    if (!stack) return;
    const el = document.createElement("div");
    el.className = "toast-item";
    const span = document.createElement("span");
    span.textContent = displayMsg;
    el.appendChild(span);
    const removeToastEl = () => {
      el.remove();
      if (stack.childElementCount === 0 && typeof stack.hidePopover === "function") {
        try {
          if (stack.matches && stack.matches(":popover-open")) stack.hidePopover();
        } catch (_e) {}
      }
    };
    if (opts && opts.actionLabel && typeof opts.onAction === "function") {
      const actBtn = document.createElement("button");
      actBtn.type = "button";
      actBtn.className = "toast-action-btn";
      actBtn.textContent =
        window.UniTableI18n && window.UniTableI18n.getLang() === "en"
          ? window.UniTableI18n.translate(String(opts.actionLabel))
          : String(opts.actionLabel);
      actBtn.addEventListener("click", () => {
        try {
          opts.onAction();
        } finally {
          removeToastEl();
        }
      });
      el.appendChild(actBtn);
    }
    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "toast-close-btn";
    closeBtn.setAttribute("aria-label", window.UniTableI18n ? window.UniTableI18n.t("关闭通知", "Dismiss notification") : "关闭通知");
    closeBtn.textContent = "✕";
    closeBtn.addEventListener("click", removeToastEl);
    el.appendChild(closeBtn);
    stack.appendChild(el);
    promoteToastStackToTopLayer();

    let timer = null;
    let hovered = false;
    const scheduleDismiss = (delay) => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        if (hovered || el.contains(document.activeElement)) {
          scheduleDismiss(1600);
          return;
        }
        removeToastEl();
      }, delay);
    };
    el.addEventListener("mouseenter", () => (hovered = true));
    el.addEventListener("mouseleave", () => {
      hovered = false;
      scheduleDismiss(1400);
    });
    el.addEventListener("focusin", () => clearTimeout(timer));
    el.addEventListener("focusout", () => scheduleDismiss(1600));
    scheduleDismiss(ms);
  }

  async function api(path, opts = {}) {
    const method = opts.method || "GET";
    const fetchOpts = { method, headers: { ...(opts.headers || {}) } };
    const authTok = getAuthToken();
    if (authTok && !fetchOpts.headers["X-Unitable-Token"]) {
      fetchOpts.headers["X-Unitable-Token"] = authTok;
    }
    if (opts.body !== undefined) {
      fetchOpts.headers["Content-Type"] = "application/json";
      fetchOpts.body = JSON.stringify(opts.body);
    }
    const res = await fetch(path, fetchOpts);
    const data = await res.json().catch(() => ({ ok: false, error: `HTTP ${res.status}` }));
    if (res.status === 401 || data.code === "auth_required") {
      const errMsg = data.error || "需要提供有效访问口令";
      if (!opts.skipAuthOverlay) {
        showAuthGateOverlay(authTok ? "访问口令无效或已失效，请重新输入" : "");
      }
      const err = new Error(errMsg);
      err._authRequired = true;
      err._toasted = true;
      throw err;
    }
    if (!res.ok || data.ok === false) {
      const errMsg = data.error || `请求失败 (${res.status})`;
      if (!opts.silentError) toast(errMsg, 4200);
      const err = new Error(errMsg);
      err._toasted = true;
      throw err;
    }
    return data;
  }

  window.addEventListener("unhandledrejection", (ev) => {
    if (ev.reason && ev.reason._toasted) {
      ev.preventDefault();
      return;
    }
    if (ev.reason && ev.reason.message) {
      toast(ev.reason.message, 4200);
      ev.preventDefault();
    }
  });

  // -------------------- Modern Web Guidance: Dialog Light-Dismiss Fallback --------------------
  function initDialogs() {
    $$("dialog.modal-dialog").forEach((dlg) => {
      if (!("closedBy" in HTMLDialogElement.prototype)) {
        let downOutside = false;
        const isOutsideRect = (e) => {
          if (e.target !== dlg) return false;
          const rect = dlg.getBoundingClientRect();
          return e.clientY < rect.top || e.clientY > rect.bottom || e.clientX < rect.left || e.clientX > rect.right;
        };
        dlg.addEventListener("pointerdown", (e) => {
          downOutside = isOutsideRect(e);
        });
        dlg.addEventListener("pointerup", (e) => {
          if (downOutside && isOutsideRect(e)) dlg.close();
          downOutside = false;
        });
      }
    });
    document.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-close-dialog]");
      if (btn) {
        const id = btn.getAttribute("data-close-dialog");
        const dlg = document.getElementById(id);
        if (dlg && dlg.open) dlg.close();
        return;
      }
      const copyBtn = e.target.closest("[data-copy-code]");
      if (copyBtn) {
        const pre = copyBtn.closest(".md-code-wrap")?.querySelector("code");
        if (pre) {
          copyTextToClipboard(pre.textContent || "").then((ok) => {
            if (ok) flashInlineButtonSuccess(copyBtn, "✓ 已复制", 1500);
            else toast("复制失败，请手动选中复制");
          });
        }
      }
    });
  }

  function flashInlineButtonSuccess(btn, doneText = "✓ 已完成", holdMs = 1500) {
    if (!btn) return;
    if (!btn.dataset.origLabel) btn.dataset.origLabel = btn.textContent;
    clearTimeout(Number(btn.dataset.inlineTimer || 0));
    btn.classList.add("is-inline-done");
    btn.textContent = doneText;
    const tid = setTimeout(() => {
      if (!btn.isConnected) return;
      btn.classList.remove("is-inline-done");
      btn.textContent = btn.dataset.origLabel || "复制";
      delete btn.dataset.origLabel;
    }, holdMs);
    btn.dataset.inlineTimer = String(tid);
  }

  async function runInlineBtnFeedback(btn, opts, asyncFn) {
    if (!btn) return asyncFn();
    const { busyText = "保存中…", doneText = "✓ 已保存", holdMs = 1500 } = opts || {};
    if (btn.dataset.inlineBusy === "1") return;
    const orig = btn.dataset.origLabel || btn.textContent;
    btn.dataset.origLabel = orig;
    btn.dataset.inlineBusy = "1";
    btn.disabled = true;
    btn.classList.add("is-inline-busy");
    if (busyText) btn.textContent = busyText;
    try {
      const res = await asyncFn();
      btn.classList.remove("is-inline-busy");
      btn.classList.add("is-inline-done");
      if (doneText) btn.textContent = doneText;
      setTimeout(() => {
        if (!btn.isConnected) return;
        btn.classList.remove("is-inline-done");
        btn.disabled = false;
        btn.dataset.inlineBusy = "0";
        btn.textContent = btn.dataset.origLabel || orig;
      }, holdMs);
      return res;
    } catch (err) {
      btn.classList.remove("is-inline-busy", "is-inline-done");
      btn.disabled = false;
      btn.dataset.inlineBusy = "0";
      btn.textContent = orig;
      throw err;
    }
  }

  function setFormDirtyState(formKey, isDirty, saveBtn) {
    STATE.dirtyForms[formKey] = Boolean(isDirty);
    if (!saveBtn) return;
    saveBtn.classList.toggle("is-dirty-highlight", Boolean(isDirty));
    let hint = saveBtn.parentElement && saveBtn.parentElement.querySelector(`.dirty-form-hint[data-dirty-for="${formKey}"]`);
    if (isDirty) {
      if (!hint && saveBtn.parentElement) {
        hint = document.createElement("span");
        hint.className = "dirty-form-hint";
        hint.dataset.dirtyFor = formKey;
        hint.textContent = "有未保存的修改";
        saveBtn.insertAdjacentElement("afterend", hint);
      }
      if (hint) hint.hidden = false;
    } else if (hint) {
      hint.hidden = true;
    }
  }

  async function guardUnsavedFormBeforeLeave(formKey, onSaveFn) {
    if (!STATE.dirtyForms[formKey]) return true;
    const ans = await showInlineAction({
      title: "当前有未保存的修改，要保存后再离开吗？",
      description: "直接离开会丢弃刚才修改但尚未保存的设置内容。",
      buttons: [
        { id: "stay", label: "留在当前页", cls: "ghost-sm-btn" },
        { id: "discard", label: "放弃修改", cls: "warn-xs-btn" },
        { id: "save", label: "保存并离开", cls: "primary-xs-btn" },
      ],
    });
    if (ans.choice === "save") {
      if (onSaveFn) await onSaveFn();
      STATE.dirtyForms[formKey] = false;
      return true;
    }
    if (ans.choice === "discard") {
      STATE.dirtyForms[formKey] = false;
      return true;
    }
    return false;
  }

  async function runCardAction(actBox, clickedBtn, opts, asyncFn) {
    const siblings = actBox ? Array.from(actBox.querySelectorAll("button")) : [];
    const prevDisabled = new Map(siblings.map((b) => [b, b.disabled]));
    siblings.forEach((b) => {
      if (b !== clickedBtn) b.disabled = true;
    });
    try {
      return await runInlineBtnFeedback(
        clickedBtn,
        { busyText: "提交中…", doneText: "✓ 已处理", holdMs: 800, ...(opts || {}) },
        asyncFn
      );
    } catch (err) {
      siblings.forEach((b) => {
        if (b !== clickedBtn && b.isConnected) b.disabled = Boolean(prevDisabled.get(b));
      });
      throw err;
    } finally {
      siblings.forEach((b) => {
        if (b !== clickedBtn && b.isConnected && clickedBtn && clickedBtn.dataset.inlineBusy !== "1") {
          b.disabled = Boolean(prevDisabled.get(b));
        }
      });
    }
  }

  function renderCardResultBadgeHtml(card, fallbackOkText = "✓ 已处理", fallbackCancelText = "已跳过") {
    const isCancel = Boolean(card && card.status === "cancelled");
    const raw = String((card && card.user_summary) || "").trim();
    if (isCancel) {
      const txt = (raw || fallbackCancelText).replace(/^[✓✔]\s*/, "");
      return `<span class="verify-badge-muted">${esc(txt)}</span>`;
    }
    return `<span class="verify-badge-ok">${esc(raw || fallbackOkText)}</span>`;
  }

  const UNIVERSAL_WIDGET_KINDS = [
    "choice_card",
    "form_card",
    "checklist_card",
    "matrix_card",
    "rating_card",
    "plan_card",
    "sandbox_preview",
    "external_send_card",
    "external_job_card",
    "action_confirm_card",
    "diff_review_card",
    "resource_picker_card",
    "data_view_card",
    "snapshot_card",
  ];

  function openModal(id) {
    const dlg = document.getElementById(id);
    if (dlg && !dlg.open) {
      dlg.showModal();
      promoteToastStackToTopLayer();
    }
  }

  function closeModal(id) {
    const dlg = document.getElementById(id);
    if (dlg && dlg.open) dlg.close();
  }

  // -------------------- Sidebar Relative Time & Group Hovercard Helpers (`Y-15`) --------------------
  function getUiLang() {
    const lang =
      window.UniTableI18n && typeof window.UniTableI18n.getLang === "function"
        ? window.UniTableI18n.getLang()
        : document.documentElement.lang || STATE.settings?.ui_lang || "zh-CN";
    return String(lang).toLowerCase().startsWith("en") ? "en" : "zh-CN";
  }

  function getGroupLastUpdatedSec(g) {
    if (!g) return 0;
    const raw = Number(g.last_active_at);
    if (Number.isFinite(raw) && raw > 0) return raw;
    if (g.created_at) {
      const parsed = Date.parse(String(g.created_at).replace(" ", "T"));
      if (Number.isFinite(parsed) && parsed > 0) return parsed / 1000;
    }
    return 0;
  }

  function formatGroupRelTime(tsSec) {
    if (!Number.isFinite(tsSec) || tsSec <= 0) return "";
    const diffSec = Math.max(0, Math.floor(Date.now() / 1000 - tsSec));
    if (diffSec < 60) return "now";
    if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m`;
    if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h`;
    if (diffSec < 86400 * 30) return `${Math.floor(diffSec / 86400)}d`;
    if (diffSec < 86400 * 365) return `${Math.floor(diffSec / (86400 * 30))}mo`;
    return `${Math.floor(diffSec / (86400 * 365))}y`;
  }

  function formatGroupUpdatedLabel(tsSec, lang = getUiLang()) {
    const isEn = lang === "en";
    if (!Number.isFinite(tsSec) || tsSec <= 0) {
      return isEn ? "No updates yet" : "暂无更新记录";
    }
    const dt = new Date(tsSec * 1000);
    if (Number.isNaN(dt.getTime())) return isEn ? "No updates yet" : "暂无更新记录";
    const now = new Date();
    const pad2 = (n) => String(n).padStart(2, "0");
    const hm = `${pad2(dt.getHours())}:${pad2(dt.getMinutes())}`;
    const sameDay =
      dt.getFullYear() === now.getFullYear() &&
      dt.getMonth() === now.getMonth() &&
      dt.getDate() === now.getDate();
    if (sameDay) {
      return isEn ? `Updated ${hm}` : `更新于 ${hm}`;
    }
    const yest = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
    const isYest =
      dt.getFullYear() === yest.getFullYear() &&
      dt.getMonth() === yest.getMonth() &&
      dt.getDate() === yest.getDate();
    if (isYest) {
      return isEn ? `Updated Yesterday ${hm}` : `更新于 昨天 ${hm}`;
    }
    const enMonths = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    if (dt.getFullYear() === now.getFullYear()) {
      return isEn
        ? `Updated ${enMonths[dt.getMonth()]} ${dt.getDate()}, ${hm}`
        : `更新于 ${dt.getMonth() + 1}月${dt.getDate()}日 ${hm}`;
    }
    return isEn
      ? `Updated ${enMonths[dt.getMonth()]} ${dt.getDate()}, ${dt.getFullYear()}`
      : `更新于 ${dt.getFullYear()}年${dt.getMonth() + 1}月${dt.getDate()}日`;
  }

  function buildGroupHovercardHtml(g, lang = getUiLang()) {
    const isEn = lang === "en";
    const folderTail = String(g.folder_path || "").split("/").filter(Boolean).pop() || "";
    const members = Array.isArray(g.members) ? g.members : [];
    const totalAgents = members.length;
    const activeAgents = members.filter(
      (m) => m && (m.state === "running" || m.state === "waiting_write" || m.state === "waiting_approval")
    ).length;
    const agentLabel = isEn
      ? activeAgents > 0
        ? `${totalAgents} ${totalAgents === 1 ? "Agent" : "Agents"} · ${activeAgents} active`
        : `${totalAgents} ${totalAgents === 1 ? "Agent" : "Agents"}`
      : activeAgents > 0
        ? `${totalAgents} 个 Agent · ${activeAgents} 个运行中`
        : `${totalAgents} 个 Agent`;
    const updatedLabel = formatGroupUpdatedLabel(getGroupLastUpdatedSec(g), lang);
    const folderIcon = `<svg class="ghcard-ico" viewBox="0 0 16 16" aria-hidden="true"><path d="M2 4.25A1.25 1.25 0 0 1 3.25 3h3.1c.38 0 .74.18.97.48l.68.9h4.75A1.25 1.25 0 0 1 14 5.63v6.12A1.25 1.25 0 0 1 12.75 13h-9.5A1.25 1.25 0 0 1 2 11.75V4.25Z"/></svg>`;
    const agentsIcon = `<svg class="ghcard-ico" viewBox="0 0 16 16" aria-hidden="true"><circle cx="6" cy="5.5" r="2.2"/><path d="M2.2 12.6c.45-1.95 1.95-3.1 3.8-3.1s3.35 1.15 3.8 3.1"/><circle cx="11.2" cy="6.2" r="1.7"/><path d="M11 9.6c1.3.1 2.45.95 2.85 2.45"/></svg>`;
    const clockIcon = `<svg class="ghcard-ico" viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="5.75"/><path d="M8 4.8V8l2.2 1.4"/></svg>`;
    return `
      <div class="ghcard-title">${esc(g.name || "")}</div>
      <div class="ghcard-meta-list">
        ${folderTail ? `<div class="ghcard-meta-row">${folderIcon}<span class="ghcard-meta-text ghcard-folder-text">${esc(folderTail)}</span></div>` : ""}
        <div class="ghcard-meta-row">${agentsIcon}<span class="ghcard-meta-text">${esc(agentLabel)}</span></div>
        <div class="ghcard-meta-row">${clockIcon}<span class="ghcard-meta-text">${esc(updatedLabel)}</span></div>
      </div>
    `;
  }

  function refreshSidebarGroupTimes() {
    const lang = getUiLang();
    $$(".group-nav-time[data-ts]").forEach((el) => {
      const ts = Number(el.dataset.ts);
      if (!Number.isFinite(ts) || ts <= 0) return;
      el.textContent = formatGroupRelTime(ts, lang);
      el.setAttribute("aria-label", formatGroupUpdatedLabel(ts, lang));
    });
  }

  // -------------------- Accessible Hover Tooltip & Group Hovercard (WCAG 1.4.13: Dismissible, Hoverable, Persistent) --------------------
  function initHoverTooltips() {
    const tip = $("#unitable-hover-tooltip");
    if (!tip) return;
    let activeAnchor = null;
    let pendingAnchor = null;
    let showTimer = null;
    let hideTimer = null;
    let pointerInTip = false;
    const DEFAULT_DELAY_MS = 450;
    const WARM_SWITCH_DELAY_MS = 120;

    const clearDescribedBy = (anchor) => {
      if (anchor && anchor.dataset && anchor.dataset.tipDescribed === "1") {
        anchor.removeAttribute("aria-describedby");
        delete anchor.dataset.tipDescribed;
      }
    };

    const cancelShow = () => {
      clearTimeout(showTimer);
      showTimer = null;
      pendingAnchor = null;
    };

    const hideNow = () => {
      cancelShow();
      clearTimeout(hideTimer);
      hideTimer = null;
      clearDescribedBy(activeAnchor);
      activeAnchor = null;
      if (tip.matches && tip.matches(":popover-open")) {
        try {
          tip.hidePopover();
        } catch {}
      }
      tip.classList.remove("is-group-card");
      tip.removeAttribute("data-no-i18n");
      tip.hidden = true;
    };

    const showFor = (anchor) => {
      if (!anchor || !anchor.isConnected) {
        hideNow();
        return;
      }
      const gid = anchor.getAttribute("data-tip-group-id") || "";
      const grp = gid ? (STATE.groups || []).find((x) => x.id === gid) : null;
      const text = anchor.getAttribute("data-tip");
      if (!grp && !text) {
        hideNow();
        return;
      }
      cancelShow();
      clearTimeout(hideTimer);
      if (activeAnchor && activeAnchor !== anchor) clearDescribedBy(activeAnchor);
      activeAnchor = anchor;
      if (!anchor.hasAttribute("aria-describedby")) {
        anchor.setAttribute("aria-describedby", tip.id);
        anchor.dataset.tipDescribed = "1";
      }
      if (grp) {
        tip.classList.add("is-group-card");
        tip.setAttribute("data-no-i18n", "1");
        tip.innerHTML = buildGroupHovercardHtml(grp, getUiLang());
      } else {
        tip.classList.remove("is-group-card");
        tip.removeAttribute("data-no-i18n");
        tip.textContent = text;
      }
      tip.hidden = false;
      if (tip.showPopover && !(tip.matches && tip.matches(":popover-open"))) {
        try {
          tip.showPopover();
        } catch {}
      }
      const r = anchor.getBoundingClientRect();
      const tw = tip.offsetWidth || (grp ? 240 : 96);
      const th = tip.offsetHeight || (grp ? 88 : 26);
      const preferSide = anchor.getAttribute("data-tip-side") || "";
      const sideGap = grp ? 10 : 8;
      let left = 0;
      let top = 0;
      if (preferSide === "right" && r.right + sideGap + tw <= window.innerWidth - 8) {
        left = r.right + sideGap;
        top = Math.max(8, Math.min(window.innerHeight - th - 8, r.top + (r.height - th) / 2));
      } else {
        left = r.left + r.width / 2 - tw / 2;
        left = Math.max(8, Math.min(window.innerWidth - tw - 8, left));
        top = r.top - th - 7;
        if (top < 8) top = r.bottom + 7;
      }
      tip.style.left = `${Math.round(left)}px`;
      tip.style.top = `${Math.round(top)}px`;
    };

    const scheduleShow = (anchor) => {
      if (!anchor || (!anchor.getAttribute("data-tip") && !anchor.getAttribute("data-tip-group-id"))) {
        cancelShow();
        return;
      }
      if (anchor === activeAnchor && !tip.hidden) {
        clearTimeout(hideTimer);
        return;
      }
      if (anchor === pendingAnchor && showTimer) return;
      const isWarmGroupSwitch = Boolean(
        activeAnchor &&
          !tip.hidden &&
          tip.classList.contains("is-group-card") &&
          anchor.hasAttribute("data-tip-group-id")
      );
      cancelShow();
      clearTimeout(hideTimer);
      if (activeAnchor && activeAnchor !== anchor && !isWarmGroupSwitch) {
        clearDescribedBy(activeAnchor);
        if (tip.matches && tip.matches(":popover-open")) {
          try {
            tip.hidePopover();
          } catch {}
        }
        tip.classList.remove("is-group-card");
        tip.hidden = true;
        activeAnchor = null;
      }
      pendingAnchor = anchor;
      const rawDelayAttr = anchor.getAttribute("data-tip-delay");
      const rawDelay = rawDelayAttr !== null && rawDelayAttr !== "" ? Number(rawDelayAttr) : NaN;
      const baseDelayMs = Number.isFinite(rawDelay) && rawDelay >= 0 ? rawDelay : DEFAULT_DELAY_MS;
      const delayMs = isWarmGroupSwitch ? WARM_SWITCH_DELAY_MS : baseDelayMs;
      showTimer = setTimeout(() => {
        showTimer = null;
        const target = pendingAnchor;
        pendingAnchor = null;
        if (target && target.isConnected) showFor(target);
      }, delayMs);
    };

    const scheduleHide = () => {
      cancelShow();
      clearTimeout(hideTimer);
      hideTimer = setTimeout(() => {
        if (!pointerInTip) hideNow();
      }, 140);
    };

    document.addEventListener("pointerover", (e) => {
      const t = e.target && e.target.closest ? e.target.closest("[data-tip]") : null;
      if (t) {
        scheduleShow(t);
      } else if ((activeAnchor || pendingAnchor) && !tip.contains(e.target)) {
        scheduleHide();
      }
    });
    document.addEventListener("pointerout", (e) => {
      const tracked = activeAnchor || pendingAnchor;
      if (tracked && (e.target === tracked || tracked.contains(e.target))) {
        const rel = e.relatedTarget;
        if (rel && (tracked.contains(rel) || tip.contains(rel))) return;
        scheduleHide();
      }
    });
    document.addEventListener("pointerdown", () => {
      if (activeAnchor || pendingAnchor) hideNow();
    }, true);
    document.addEventListener("dragstart", () => {
      if (activeAnchor || pendingAnchor) hideNow();
    }, true);
    tip.addEventListener("pointerenter", () => {
      pointerInTip = true;
      clearTimeout(hideTimer);
    });
    tip.addEventListener("pointerleave", () => {
      pointerInTip = false;
      scheduleHide();
    });
    document.addEventListener("focusin", (e) => {
      const t = e.target && e.target.closest ? e.target.closest("[data-tip]") : null;
      if (t && t.matches && t.matches(":focus-visible")) showFor(t);
    });
    document.addEventListener("focusout", (e) => {
      if (activeAnchor && (e.target === activeAnchor || activeAnchor.contains(e.target))) {
        scheduleHide();
      }
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && (activeAnchor || pendingAnchor)) {
        hideNow();
      }
    });
    window.addEventListener("scroll", () => {
      if (activeAnchor || pendingAnchor) hideNow();
    }, true);
  }

  // -------------------- Rich Media Hover Preview Popover (Single Image & +N Grid, WCAG 1.4.13) --------------------
  function initMediaHovercards() {
    const card = $("#unitable-media-hovercard");
    if (!card) return;
    let activeAnchor = null;
    let hideTimer = null;
    let pointerInCard = false;

    const hideNow = () => {
      clearTimeout(hideTimer);
      activeAnchor = null;
      if (card.matches && card.matches(":popover-open")) {
        try {
          card.hidePopover();
        } catch {}
      }
      card.hidden = true;
    };

    const positionNear = (anchor) => {
      const r = anchor.getBoundingClientRect();
      const cw = card.offsetWidth || 240;
      const ch = card.offsetHeight || 140;
      let left = r.left + r.width / 2 - cw / 2;
      left = Math.max(10, Math.min(window.innerWidth - cw - 10, left));
      let top = r.top - ch - 10;
      if (top < 10) top = r.bottom + 10;
      if (top + ch > window.innerHeight - 10) top = Math.max(10, window.innerHeight - ch - 10);
      card.style.left = `${Math.round(left)}px`;
      card.style.top = `${Math.round(top)}px`;
    };

    const showFor = (anchor) => {
      if (!anchor) return;
      clearTimeout(hideTimer);
      activeAnchor = anchor;
      card.innerHTML = "";

      const multiRaw = anchor.getAttribute("data-hover-imgs");
      const singleSrc = anchor.getAttribute("data-hover-img");
      if (multiRaw) {
        let list = [];
        try {
          list = JSON.parse(multiRaw);
        } catch {}
        if (!Array.isArray(list) || list.length === 0) {
          hideNow();
          return;
        }
        const title = document.createElement("div");
        title.className = "mhc-grid-title";
        title.textContent = `全部 ${list.length} 张图片（点击放大）`;
        card.appendChild(title);
        const grid = document.createElement("div");
        grid.className = "mhc-grid";
        list.forEach((it, idx) => {
          if (!it || !it.src) return;
          const img = document.createElement("img");
          img.className = "mhc-grid-item";
          img.src = it.src;
          img.alt = it.name || "图片";
          img.addEventListener("click", () => {
            hideNow();
            openImageLightbox(list, idx);
          });
          grid.appendChild(img);
        });
        card.appendChild(grid);
      } else if (singleSrc) {
        const capText = anchor.getAttribute("data-hover-caption") || "";
        const img = document.createElement("img");
        img.className = "mhc-single-img";
        img.src = singleSrc;
        img.alt = capText || "图片预览";
        img.addEventListener("load", () => {
          if (activeAnchor === anchor) positionNear(anchor);
        });
        img.addEventListener("click", () => {
          hideNow();
          openImageLightbox(singleSrc, capText || "图片预览");
        });
        card.appendChild(img);
        if (capText) {
          const cap = document.createElement("div");
          cap.className = "mhc-caption";
          cap.textContent = capText;
          card.appendChild(cap);
        }
      } else {
        hideNow();
        return;
      }

      card.hidden = false;
      if (card.showPopover && !(card.matches && card.matches(":popover-open"))) {
        try {
          card.showPopover();
        } catch {}
      }
      positionNear(anchor);
    };

    let showTimer = null;
    const cancelShow = () => {
      clearTimeout(showTimer);
      showTimer = null;
    };
    const scheduleShow = (anchor) => {
      cancelShow();
      clearTimeout(hideTimer);
      if (anchor === activeAnchor && !card.hidden) return;
      showTimer = setTimeout(() => {
        showTimer = null;
        if (anchor && anchor.isConnected) showFor(anchor);
      }, 240);
    };

    const scheduleHide = () => {
      cancelShow();
      clearTimeout(hideTimer);
      hideTimer = setTimeout(() => {
        if (!pointerInCard) hideNow();
      }, 150);
    };

    document.addEventListener("pointerover", (e) => {
      const t = e.target && e.target.closest ? e.target.closest("[data-hover-img], [data-hover-imgs]") : null;
      if (t) {
        scheduleShow(t);
      } else if (activeAnchor && !card.contains(e.target)) {
        scheduleHide();
      }
    });
    document.addEventListener("pointerdown", () => {
      cancelShow();
      if (activeAnchor) hideNow();
    }, true);
    document.addEventListener("dragstart", () => {
      cancelShow();
      if (activeAnchor) hideNow();
    }, true);
    document.addEventListener("pointerout", (e) => {
      if (activeAnchor && (e.target === activeAnchor || activeAnchor.contains(e.target))) {
        const rel = e.relatedTarget;
        if (rel && (activeAnchor.contains(rel) || card.contains(rel))) return;
        scheduleHide();
      }
    });
    card.addEventListener("pointerenter", () => {
      pointerInCard = true;
      clearTimeout(hideTimer);
    });
    card.addEventListener("pointerleave", () => {
      pointerInCard = false;
      scheduleHide();
    });
    document.addEventListener("focusin", (e) => {
      const t = e.target && e.target.closest ? e.target.closest("[data-hover-img], [data-hover-imgs]") : null;
      if (t) showFor(t);
    });
    document.addEventListener("focusout", (e) => {
      if (activeAnchor && (e.target === activeAnchor || activeAnchor.contains(e.target))) {
        scheduleHide();
      }
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && activeAnchor) hideNow();
    });
    window.addEventListener("scroll", () => {
      if (activeAnchor) hideNow();
    }, true);
  }

  const LIGHTBOX_STATE = { items: [], index: 0, zoomed: false };

  function renderLightboxCurrent() {
    const img = $("#lightbox-img");
    const cap = $("#lightbox-caption");
    const dl = $("#btn-lightbox-download");
    const prevB = $("#btn-lightbox-prev");
    const nextB = $("#btn-lightbox-next");
    const body = $("#lightbox-body");
    const stEl = $("#lightbox-status");
    const cur = LIGHTBOX_STATE.items[LIGHTBOX_STATE.index];
    if (!img || !cur) return;
    LIGHTBOX_STATE.zoomed = false;
    if (body) body.classList.remove("is-zoomed");
    const total = LIGHTBOX_STATE.items.length;
    const prefix = total > 1 ? `(${LIGHTBOX_STATE.index + 1}/${total}) ` : "";
    if (cap) cap.textContent = `${prefix}${cur.name || "图片预览"}`;
    if (dl) {
      dl.href = cur.src;
      dl.download = (cur.name || "image").split("/").pop() || "image";
    }
    if (prevB) prevB.hidden = total <= 1;
    if (nextB) nextB.hidden = total <= 1;
    if (stEl) {
      stEl.hidden = false;
      stEl.textContent = "图片加载中…";
    }
    img.onload = () => {
      if (stEl) stEl.hidden = true;
    };
    img.onerror = () => {
      if (stEl) {
        stEl.hidden = false;
        stEl.textContent = "图片加载失败，可尝试点击右上角下载原图。";
      }
    };
    img.src = cur.src;
    img.alt = cur.name || "图片预览";
  }

  function openImageLightbox(srcOrList, captionOrIndex = "") {
    const dlg = $("#image-lightbox-dialog");
    const img = $("#lightbox-img");
    if (!dlg || !img) return;
    if (Array.isArray(srcOrList)) {
      const valid = srcOrList.filter((it) => it && it.src);
      if (!valid.length) return;
      LIGHTBOX_STATE.items = valid.map((it) => ({ src: it.src, name: it.name || "图片预览" }));
      LIGHTBOX_STATE.index = Math.max(0, Math.min(valid.length - 1, Number(captionOrIndex) || 0));
    } else if (srcOrList) {
      LIGHTBOX_STATE.items = [{ src: String(srcOrList), name: String(captionOrIndex || "图片预览") }];
      LIGHTBOX_STATE.index = 0;
    } else {
      return;
    }
    if (!dlg.dataset.lbBound) {
      dlg.dataset.lbBound = "1";
      $("#btn-lightbox-prev")?.addEventListener("click", () => {
        if (LIGHTBOX_STATE.items.length <= 1) return;
        LIGHTBOX_STATE.index = (LIGHTBOX_STATE.index - 1 + LIGHTBOX_STATE.items.length) % LIGHTBOX_STATE.items.length;
        renderLightboxCurrent();
      });
      $("#btn-lightbox-next")?.addEventListener("click", () => {
        if (LIGHTBOX_STATE.items.length <= 1) return;
        LIGHTBOX_STATE.index = (LIGHTBOX_STATE.index + 1) % LIGHTBOX_STATE.items.length;
        renderLightboxCurrent();
      });
      const toggleZoom = () => {
        LIGHTBOX_STATE.zoomed = !LIGHTBOX_STATE.zoomed;
        $("#lightbox-body")?.classList.toggle("is-zoomed", LIGHTBOX_STATE.zoomed);
      };
      $("#btn-lightbox-zoom")?.addEventListener("click", toggleZoom);
      img.addEventListener("click", toggleZoom);
      dlg.addEventListener("keydown", (ev) => {
        if (LIGHTBOX_STATE.items.length <= 1) return;
        if (ev.key === "ArrowLeft") {
          ev.preventDefault();
          LIGHTBOX_STATE.index = (LIGHTBOX_STATE.index - 1 + LIGHTBOX_STATE.items.length) % LIGHTBOX_STATE.items.length;
          renderLightboxCurrent();
        } else if (ev.key === "ArrowRight") {
          ev.preventDefault();
          LIGHTBOX_STATE.index = (LIGHTBOX_STATE.index + 1) % LIGHTBOX_STATE.items.length;
          renderLightboxCurrent();
        }
      });
    }
    renderLightboxCurrent();
    if (!dlg.open) {
      dlg.showModal();
      promoteToastStackToTopLayer();
    }
  }

  const IMAGE_EXT_RE = /\.(png|jpe?g|gif|webp|bmp|svg)$/i;
  const VIDEO_EXT_RE = /\.(mp4|webm|mov|m4v)$/i;
  const AUDIO_EXT_RE = /\.(mp3|wav|m4a|ogg)$/i;
  const SUPPORTS_NATIVE_LAZY_MEDIA =
    typeof HTMLMediaElement !== "undefined" && Object.hasOwn(HTMLMediaElement.prototype, "loading");
  let _lazyMediaObserver = null;

  function observeLazyMediaElement(mediaEl) {
    if (!mediaEl || SUPPORTS_NATIVE_LAZY_MEDIA || typeof IntersectionObserver === "undefined") return;
    if (!_lazyMediaObserver) {
      _lazyMediaObserver = new IntersectionObserver(
        (entries, obs) => {
          for (const entry of entries) {
            if (!entry.isIntersecting) continue;
            const el = entry.target;
            if (el.dataset.src) {
              el.src = el.dataset.src;
              delete el.dataset.src;
            }
            if (el.dataset.preload) {
              el.preload = el.dataset.preload;
              delete el.dataset.preload;
            }
            el.load();
            obs.unobserve(el);
          }
        },
        { rootMargin: "200px 0px" }
      );
    }
    if (mediaEl.getAttribute("src")) {
      mediaEl.dataset.src = mediaEl.getAttribute("src");
      mediaEl.removeAttribute("src");
    }
    if (mediaEl.getAttribute("preload") && mediaEl.getAttribute("preload") !== "none") {
      mediaEl.dataset.preload = mediaEl.getAttribute("preload");
    }
    mediaEl.preload = "none";
    _lazyMediaObserver.observe(mediaEl);
  }

  function isImageFilePath(fp) {
    return IMAGE_EXT_RE.test(String(fp || "").trim());
  }

  function isVideoFilePath(fp) {
    return VIDEO_EXT_RE.test(String(fp || "").trim());
  }

  function isAudioFilePath(fp) {
    return AUDIO_EXT_RE.test(String(fp || "").trim());
  }

  function isHtmlFilePath(fp) {
    return /\.html?$/i.test(String(fp || "").replace(/（[^）]*）$/g, "").trim());
  }

  async function openHtmlFileInBrowser(relPath, gid = "") {
    const groupId = gid || STATE.activeGroupId;
    const clean = String(relPath || "").replace(/（[^）]*）$/g, "").trim();
    if (!groupId || !clean) return;
    try {
      const res = await api(`/api/groups/${encodeURIComponent(groupId)}/open-browser`, {
        method: "POST",
        body: { path: clean },
      });
      if (res && res.ok) {
        toast(`已在浏览器中打开 ${res.rel_path || clean}`);
      }
    } catch (err) {
      toast((err && err.message) || `无法用浏览器打开 ${clean}`);
    }
  }

  function formatByteSize(bytes) {
    const n = Number(bytes || 0);
    if (!n || n <= 0) return "";
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
    return `${(n / (1024 * 1024)).toFixed(2)} MB`;
  }

  function rawFileUrlFor(relPath, target = "group", gid = "") {
    const clean = String(relPath || "").replace(/（[^）]*）$/g, "").trim();
    if (!clean) return "";
    if (target === "butler") {
      return appendAuthTokenToUrl(`/api/butler/raw-file?path=${encodeURIComponent(clean)}`);
    }
    const groupId = gid || STATE.activeGroupId;
    if (!groupId) return "";
    return appendAuthTokenToUrl(`/api/groups/${encodeURIComponent(groupId)}/raw-file?path=${encodeURIComponent(clean)}`);
  }

  function normalizeAttachmentEntry(entry, target = "group", gid = "") {
    if (entry && typeof entry === "object") {
      const rel = String(entry.rel_path || entry.path || entry.name || "").trim();
      const name = String(entry.name || rel.split("/").pop() || rel);
      const isImg = entry.is_image !== undefined ? Boolean(entry.is_image) : isImageFilePath(rel);
      return {
        rel_path: rel,
        name,
        size_bytes: Number(entry.size_bytes || 0),
        is_image: isImg,
        preview_url: entry.preview_url || (isImg ? rawFileUrlFor(rel, target, gid) : ""),
      };
    }
    const rel = String(entry || "").trim();
    const name = rel.split("/").pop() || rel;
    const isImg = isImageFilePath(rel);
    return {
      rel_path: rel,
      name,
      size_bytes: 0,
      is_image: isImg,
      preview_url: isImg ? rawFileUrlFor(rel, target, gid) : "",
    };
  }

  function attachmentRelPaths(list) {
    return (list || [])
      .map((it) => (typeof it === "string" ? it : (it && (it.rel_path || it.name)) || ""))
      .filter(Boolean);
  }

  async function encodeBrowserFiles(rawFiles) {
    const stamp = new Date().toTimeString().slice(0, 8).replace(/:/g, "");
    return Promise.all(
      rawFiles.map(
        (f, idx) =>
          new Promise((resolve) => {
            let fname = (f && f.name) ? String(f.name).trim() : "";
            if (!fname || fname === "image.png" || fname === "blob") {
              const ext = (f.type && f.type.split("/")[1]) ? f.type.split("/")[1].replace(/[^a-z0-9]/gi, "") : "png";
              fname = `粘贴截图-${stamp}-${idx + 1}.${ext || "png"}`;
            }
            const reader = new FileReader();
            reader.onload = () => {
              const res = String(reader.result || "");
              const b64 = res.includes(",") ? res.split(",", 2)[1] : res;
              resolve({
                name: fname,
                mime_type: f.type || "",
                size_bytes: f.size || 0,
                content_b64: b64,
                content_base64: b64,
              });
            };
            reader.onerror = () => resolve({ name: fname, content_b64: "", content_base64: "" });
            reader.readAsDataURL(f);
          })
      )
    );
  }

  async function uploadFilesToTarget(fileList, target = "group") {
    const rawFiles = Array.from(fileList || []).filter(Boolean);
    if (!rawFiles.length) return;
    const bucket = target === "butler" ? "butler" : "group";
    STATE.uploadingPlaceholders[bucket] = (STATE.uploadingPlaceholders[bucket] || 0) + rawFiles.length;
    if (bucket === "butler") renderButlerPreviewBar();
    else renderComposerPreviewBar();
    try {
      const encoded = await encodeBrowserFiles(rawFiles);
      if (target === "butler") {
        const up = await api("/api/butler/attachments", { method: "POST", body: { files: encoded } });
        const rawItems = up.saved_items || up.items;
        const items = (rawItems && rawItems.length)
          ? rawItems.map((it) => normalizeAttachmentEntry(it, "butler"))
          : (up.saved_paths || []).map((p) => normalizeAttachmentEntry(p, "butler"));
        STATE.butlerAttachedFiles.push(...items);
        return;
      }
      const g = currentGroup();
      if (!g) return;
      const up = await api(`/api/groups/${g.id}/attachments`, { method: "POST", body: { files: encoded } });
      const rawItems = up.saved_items || up.items;
      const items = (rawItems && rawItems.length)
        ? rawItems.map((it) => normalizeAttachmentEntry(it, "group", g.id))
        : (up.saved_paths || []).map((p) => normalizeAttachmentEntry(p, "group", g.id));
      STATE.attachedFiles.push(...items);
      updateInterruptButtonState();
    } finally {
      STATE.uploadingPlaceholders[bucket] = Math.max(0, (STATE.uploadingPlaceholders[bucket] || 0) - rawFiles.length);
      if (bucket === "butler") renderButlerPreviewBar();
      else renderComposerPreviewBar();
    }
  }

  function isSingleLocalFilePathToken(rawLine) {
    let s = String(rawLine || "").trim();
    if (!s) return false;
    if ((s.startsWith('"') && s.endsWith('"')) || (s.startsWith("'") && s.endsWith("'"))) {
      s = s.slice(1, -1).trim();
    }
    if (!s || /\r|\n/.test(s)) return false;
    if (/^file:\/\/(?:localhost)?\/.+/i.test(s)) {
      return !/\s/.test(s);
    }
    if (/^[a-zA-Z][a-zA-Z0-9+.-]*:\/\//.test(s)) {
      return false;
    }
    // Windows drive path (e.g. C:\Users\demo\doc.md or C:/Users/demo/doc.md)
    if (/^[A-Za-z]:[\\/][^<>:"|?*]+$/.test(s)) {
      return s.length >= 4 && !/[\\/]$/.test(s);
    }
    // Home-relative path (~/Desktop/report.md)
    if (/^~\/[^\0]+$/.test(s)) {
      return !s.endsWith("/") && s.length >= 3;
    }
    // POSIX absolute path: require at least 2 segments (e.g. /Users/demo/doc.md) so short slash commands aren't matched
    if (/^\/[^/\0]+\/[^\0]+$/.test(s)) {
      return !s.endsWith("/");
    }
    return false;
  }

  function extractLocalFilePathsFromText(rawText, { isUriList = false } = {}) {
    const text = String(rawText || "").replace(/\r\n/g, "\n").trim();
    if (!text) return { allPaths: false, paths: [] };
    const lines = text
      .split("\n")
      .map((l) => l.trim())
      .filter((l) => l && !(isUriList && l.startsWith("#")));
    if (lines.length > 0 && lines.every((l) => isSingleLocalFilePathToken(l))) {
      const dedup = Array.from(new Set(lines));
      return { allPaths: true, paths: dedup };
    }
    // Inline scan for mixed prose containing file:// URIs or common local OS absolute paths
    const found = [];
    const seen = new Set();
    const pushPath = (cand) => {
      const clean = String(cand || "").replace(/[.,;!?，。；！？、]+$/, "").trim();
      if (!clean || seen.has(clean)) return;
      if (isSingleLocalFilePathToken(clean)) {
        seen.add(clean);
        found.push(clean);
      }
    };
    const uriRe = /file:\/\/(?:localhost)?\/[^\s"'<>)\]}】）]+/gi;
    let m;
    while ((m = uriRe.exec(text)) !== null) {
      pushPath(m[0]);
    }
    const osPathRe =
      /(?:^|[\s"'(\[【（])((?:~\/|\/(?:Users|Volumes|home|tmp|opt|mnt)\/|[A-Za-z]:[\\/])[^\s"'<>)\]}】）]+)/g;
    while ((m = osPathRe.exec(text)) !== null) {
      pushPath(m[1]);
    }
    return { allPaths: false, paths: found };
  }

  function formatLocalPathShortName(rawPath) {
    let s = String(rawPath || "").trim();
    if ((s.startsWith('"') && s.endsWith('"')) || (s.startsWith("'") && s.endsWith("'"))) {
      s = s.slice(1, -1).trim();
    }
    if (/^file:\/\//i.test(s)) {
      try {
        s = decodeURIComponent(s.replace(/^file:\/\/(?:localhost)?/i, ""));
      } catch (_err) {
        s = s.replace(/^file:\/\/(?:localhost)?/i, "");
      }
    }
    const parts = s.split(/[\\/]/).filter(Boolean);
    return parts[parts.length - 1] || s;
  }

  function insertTextIntoTextarea(inputEl, text, selStart, selEnd) {
    if (!inputEl) return;
    const cur = String(inputEl.value || "");
    const start = typeof selStart === "number" ? Math.max(0, Math.min(cur.length, selStart)) : cur.length;
    const end = typeof selEnd === "number" ? Math.max(start, Math.min(cur.length, selEnd)) : start;
    inputEl.value = cur.slice(0, start) + text + cur.slice(end);
    const caret = start + text.length;
    try {
      inputEl.focus();
      inputEl.setSelectionRange(caret, caret);
    } catch (_err) {}
    inputEl.dispatchEvent(new Event("input", { bubbles: true }));
  }

  async function importLocalFilePathsToTarget(rawPaths, target = "group", opts = {}) {
    const paths = Array.from(new Set((rawPaths || []).map((x) => String(x || "").trim()).filter(Boolean)));
    if (!paths.length) return { saved: [], skipped: [] };
    const bucket = target === "butler" ? "butler" : "group";
    const g = bucket === "group" ? currentGroup() : null;
    if (bucket === "group" && !g) return { saved: [], skipped: [] };

    STATE.uploadingPlaceholders[bucket] = (STATE.uploadingPlaceholders[bucket] || 0) + paths.length;
    if (bucket === "butler") renderButlerPreviewBar();
    else renderComposerPreviewBar();

    let savedItems = [];
    let skipped = [];
    try {
      const endpoint = bucket === "butler" ? "/api/butler/attachments" : `/api/groups/${g.id}/attachments`;
      const up = await api(endpoint, { method: "POST", body: { local_paths: paths } });
      const rawItems = up.saved_items || up.items || [];
      skipped = Array.isArray(up.skipped) ? up.skipped : [];
      const targetArr = bucket === "butler" ? STATE.butlerAttachedFiles : STATE.attachedFiles;
      const addedEntries = [];
      rawItems.forEach((it) => {
        const norm = normalizeAttachmentEntry(it, bucket, g ? g.id : "");
        if (it && it.reused_in_workspace) norm.reused_in_workspace = true;
        if (!targetArr.some((ex) => ex.rel_path === norm.rel_path)) {
          targetArr.push(norm);
          addedEntries.push(norm);
        }
        savedItems.push(norm);
      });
      if (bucket === "group") updateInterruptButtonState();

      if (savedItems.length > 0) {
        const first = savedItems[0];
        const allReused = savedItems.every((x) => x.reused_in_workspace);
        let msg = "";
        if (savedItems.length === 1) {
          msg = allReused
            ? `已关联工作区文件「${first.name}」为附件`
            : bucket === "butler"
            ? `已将「${first.name}」导入为附件`
            : `已将「${first.name}」复制到当前工作区作为附件`;
        } else {
          msg =
            bucket === "butler"
              ? `已将 ${savedItems.length} 个本机文件导入为附件`
              : `已将 ${savedItems.length} 个本机文件复制到当前工作区作为附件`;
        }
        if (skipped.length > 0) {
          msg += `（另有 ${skipped.length} 项未导入：${skipped[0].reason || "已跳过"}）`;
        }
        if (opts.source === "paste" && opts.rawText && opts.inputEl) {
          const addedRelSet = new Set(addedEntries.map((x) => x.rel_path));
          toast(msg, 6500, {
            actionLabel: "改为只贴路径文字",
            onAction: () => {
              const arr = bucket === "butler" ? STATE.butlerAttachedFiles : STATE.attachedFiles;
              for (let i = arr.length - 1; i >= 0; i--) {
                if (addedRelSet.has(arr[i].rel_path)) arr.splice(i, 1);
              }
              if (bucket === "butler") renderButlerPreviewBar();
              else {
                renderComposerPreviewBar();
                updateInterruptButtonState();
              }
              insertTextIntoTextarea(opts.inputEl, opts.rawText, opts.selStart, opts.selEnd);
            },
          });
        } else {
          toast(msg, 3600);
        }
      } else if (skipped.length > 0) {
        const onlyMissing = skipped.every((x) => x.code === "not_found" || x.code === "invalid_path");
        if (onlyMissing && opts.source === "paste" && opts.rawText && opts.inputEl) {
          insertTextIntoTextarea(opts.inputEl, opts.rawText, opts.selStart, opts.selEnd);
        } else {
          const reason = skipped[0].reason || "未能导入该路径";
          if (opts.source === "paste" && opts.rawText && opts.inputEl) {
            toast(reason, 5500, {
              actionLabel: "改为只贴路径文字",
              onAction: () => insertTextIntoTextarea(opts.inputEl, opts.rawText, opts.selStart, opts.selEnd),
            });
          } else {
            toast(reason, 4800);
          }
        }
      }
      return { saved: savedItems, skipped };
    } catch (err) {
      if (opts.source === "paste" && opts.rawText && opts.inputEl) {
        insertTextIntoTextarea(opts.inputEl, opts.rawText, opts.selStart, opts.selEnd);
      } else {
        toast(`导入本机文件失败：${err && err.message ? err.message : "请重试"}`, 4200);
      }
      return { saved: [], skipped: [] };
    } finally {
      STATE.uploadingPlaceholders[bucket] = Math.max(0, (STATE.uploadingPlaceholders[bucket] || 0) - paths.length);
      if (bucket === "butler") renderButlerPreviewBar();
      else renderComposerPreviewBar();
    }
  }

  function renderLocalPathHintBar(target) {
    const bucket = target === "butler" ? "butler" : "group";
    const paths = STATE.detectedLocalPathHints[bucket] || [];
    if (!paths.length) return null;
    const names = paths.map((p) => formatLocalPathShortName(p));
    const label =
      names.length === 1
        ? `检测到本机文件「${names[0]}」`
        : `检测到 ${names.length} 个本机文件（${names[0]} 等）`;
    const row = document.createElement("div");
    row.className = "local-path-hint-row";
    row.innerHTML = `<span class="local-path-hint-txt">${esc(label)}，可复制到工作区让 AI 直接读取</span>`;
    const importBtn = document.createElement("button");
    importBtn.type = "button";
    importBtn.className = "ghost-xs-btn local-path-import-btn";
    importBtn.textContent = "一键导入为附件";
    importBtn.addEventListener("click", () => {
      const toImport = [...paths];
      STATE.detectedLocalPathHints[bucket] = [];
      if (bucket === "butler") renderButlerPreviewBar();
      else renderComposerPreviewBar();
      importLocalFilePathsToTarget(toImport, bucket, { source: "hint" });
    });
    const dismissBtn = document.createElement("button");
    dismissBtn.type = "button";
    dismissBtn.className = "ghost-xs-btn";
    dismissBtn.textContent = "忽略";
    dismissBtn.addEventListener("click", () => {
      STATE.detectedLocalPathHints[bucket] = [];
      if (bucket === "butler") renderButlerPreviewBar();
      else renderComposerPreviewBar();
    });
    row.append(importBtn, dismissBtn);
    return row;
  }

  function bindComposerPasteAndDrop(formEl, inputEl, target = "group") {
    if (!formEl || !inputEl) return;
    const bucket = target === "butler" ? "butler" : "group";

    inputEl.addEventListener("paste", (e) => {
      const cd = e.clipboardData;
      if (!cd) return;
      const files = [];
      if (cd.items && cd.items.length) {
        for (const item of Array.from(cd.items)) {
          if (item.kind === "file") {
            const f = item.getAsFile();
            if (f) files.push(f);
          }
        }
      } else if (cd.files && cd.files.length) {
        files.push(...Array.from(cd.files));
      }
      if (files.length > 0) {
        e.preventDefault();
        uploadFilesToTarget(files, target);
        return;
      }
      const rawText = cd.getData ? cd.getData("text/plain") : "";
      const parsed = extractLocalFilePathsFromText(rawText, { isUriList: false });
      if (parsed.allPaths && parsed.paths.length > 0) {
        e.preventDefault();
        const selStart = inputEl.selectionStart;
        const selEnd = inputEl.selectionEnd;
        importLocalFilePathsToTarget(parsed.paths, target, {
          source: "paste",
          rawText,
          inputEl,
          selStart,
          selEnd,
        });
      } else if (parsed.paths.length > 0) {
        STATE.detectedLocalPathHints[bucket] = parsed.paths;
        if (bucket === "butler") renderButlerPreviewBar();
        else renderComposerPreviewBar();
      }
    });

    let dragDepth = 0;
    let internalTextDrag = false;
    formEl.addEventListener("dragstart", () => {
      internalTextDrag = true;
    });
    formEl.addEventListener("dragend", () => {
      internalTextDrag = false;
    });

    const isFileOrUriDrag = (dt) => {
      if (!dt || internalTextDrag) return false;
      const types = Array.from(dt.types || []);
      return types.includes("Files") || types.includes("text/uri-list");
    };

    formEl.addEventListener("dragenter", (e) => {
      if (isFileOrUriDrag(e.dataTransfer)) {
        e.preventDefault();
        dragDepth++;
        formEl.classList.add("is-dragover");
      }
    });
    formEl.addEventListener("dragover", (e) => {
      if (isFileOrUriDrag(e.dataTransfer)) {
        e.preventDefault();
        e.dataTransfer.dropEffect = "copy";
        formEl.classList.add("is-dragover");
      }
    });
    formEl.addEventListener("dragleave", () => {
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0) formEl.classList.remove("is-dragover");
    });
    formEl.addEventListener("drop", (e) => {
      dragDepth = 0;
      formEl.classList.remove("is-dragover");
      const dt = e.dataTransfer;
      if (!dt) return;
      if (dt.files && dt.files.length > 0) {
        e.preventDefault();
        uploadFilesToTarget(dt.files, target);
        return;
      }
      if (internalTextDrag) return;
      const uriRaw = dt.getData ? dt.getData("text/uri-list") : "";
      const plainRaw = dt.getData ? dt.getData("text/plain") : "";
      const uriParsed = extractLocalFilePathsFromText(uriRaw, { isUriList: true });
      if (uriParsed.paths.length > 0) {
        e.preventDefault();
        importLocalFilePathsToTarget(uriParsed.paths, target, { source: "drop", rawText: uriRaw });
        return;
      }
      const plainParsed = extractLocalFilePathsFromText(plainRaw, { isUriList: false });
      if (plainParsed.allPaths && plainParsed.paths.length > 0) {
        e.preventDefault();
        importLocalFilePathsToTarget(plainParsed.paths, target, { source: "drop", rawText: plainRaw });
      }
    });
  }

  function renderAttachmentThumbStrip(entries, target, gid, onRemoveAt, onClearAll) {
    const wrap = document.createElement("div");
    wrap.className = "att-thumbs-strip";
    entries.forEach((raw, idx) => {
      const att = normalizeAttachmentEntry(raw, target, gid);
      const card = document.createElement("div");
      card.className = "att-thumb-card";
      const sizeStr = formatByteSize(att.size_bytes);
      if (att.is_image && att.preview_url) {
        const img = document.createElement("img");
        img.src = att.preview_url;
        img.alt = att.name;
        img.addEventListener("click", () => openImageLightbox(att.preview_url, `${att.name}${sizeStr ? ` (${sizeStr})` : ""}`));
        card.appendChild(img);
      }
      const meta = document.createElement("div");
      meta.className = "att-thumb-meta";
      meta.innerHTML = `<span class="att-thumb-name" title="${esc(att.rel_path)}">${esc(att.name)}</span>${
        sizeStr ? `<span class="att-thumb-size">${esc(sizeStr)}</span>` : ""
      }`;
      card.appendChild(meta);
      const rm = document.createElement("button");
      rm.type = "button";
      rm.className = "att-rm-btn";
      rm.setAttribute("aria-label", `移除附件 ${att.name}`);
      rm.setAttribute("data-tip", "移除此附件");
      rm.textContent = "×";
      rm.addEventListener("click", () => onRemoveAt(idx));
      card.appendChild(rm);
      wrap.appendChild(card);
    });
    const pendingCnt = Number(STATE.uploadingPlaceholders[target === "butler" ? "butler" : "group"] || 0);
    for (let p = 0; p < pendingCnt; p++) {
      const pCard = document.createElement("div");
      pCard.className = "att-thumb-card is-uploading";
      pCard.innerHTML = `<span class="att-upload-spinner" aria-hidden="true"></span><span class="att-thumb-name">正在添加附件…</span>`;
      wrap.appendChild(pCard);
    }
    if (entries.length > 1 && onClearAll) {
      const clr = document.createElement("button");
      clr.type = "button";
      clr.className = "ghost-xs-btn";
      clr.textContent = "全部移除";
      clr.addEventListener("click", onClearAll);
      wrap.appendChild(clr);
    }
    return wrap;
  }

  function renderButlerPreviewBar() {
    const bar = $("#butler-preview-bar");
    if (!bar) return;
    const pendingCnt = Number(STATE.uploadingPlaceholders.butler || 0);
    const hasPathHints = (STATE.detectedLocalPathHints.butler || []).length > 0;
    if (!STATE.butlerAttachedFiles.length && pendingCnt === 0 && !hasPathHints) {
      bar.hidden = true;
      bar.innerHTML = "";
      return;
    }
    bar.hidden = false;
    bar.innerHTML = "";
    const hintRow = renderLocalPathHintBar("butler");
    if (hintRow) bar.appendChild(hintRow);
    if (STATE.butlerAttachedFiles.length || pendingCnt > 0) {
      bar.appendChild(
        renderAttachmentThumbStrip(
          STATE.butlerAttachedFiles,
          "butler",
          "",
          (idx) => {
            STATE.butlerAttachedFiles.splice(idx, 1);
            renderButlerPreviewBar();
          },
          () => {
            STATE.butlerAttachedFiles = [];
            renderButlerPreviewBar();
          }
        )
      );
    }
  }

  // Custom inline confirmation / input dialog (replaces native alert/confirm/prompt U-19)
  function showInlineAction({ title, description, inputPlaceholder, inputValue, buttons }) {
    return new Promise((resolve) => {
      const dlg = $("#inline-action-dialog");
      $("#iact-title").textContent = title || "请确认";
      const body = $("#iact-body");
      body.innerHTML = "";
      if (description) {
        const p = document.createElement("p");
        p.className = "muted-note";
        p.style.whiteSpace = "pre-wrap";
        p.textContent = description;
        body.appendChild(p);
      }
      let inp = null;
      if (inputPlaceholder !== undefined) {
        inp = document.createElement("input");
        inp.type = "text";
        inp.placeholder = inputPlaceholder;
        inp.value = inputValue || "";
        inp.style.padding = "6px 8px";
        inp.style.borderRadius = "6px";
        inp.style.border = "1px solid var(--border)";
        body.appendChild(inp);
      }
      const foot = $("#iact-foot");
      foot.innerHTML = "";
      const btnDefs = buttons || [
        { id: "cancel", label: "取消", cls: "ghost-sm-btn" },
        { id: "ok", label: "确定", cls: "primary-send-btn" },
      ];
      let settled = false;
      const finish = (choiceId) => {
        if (settled) return;
        settled = true;
        if (dlg.open) dlg.close();
        resolve({ choice: choiceId, value: inp ? inp.value.trim() : "" });
      };
      btnDefs.forEach((b) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = b.cls || "ghost-sm-btn";
        btn.textContent = b.label;
        btn.addEventListener("click", () => finish(b.id));
        foot.appendChild(btn);
      });
      dlg.addEventListener("close", () => finish("cancel"), { once: true });
      dlg.showModal();
      if (inp) setTimeout(() => inp.focus(), 30);
    });
  }

  // -------------------- Accessible Tabs Helper (modern-web-guidance: tabs) --------------------
  function bindAccessibleTabs(tablistSelector, attrName, onSwitch) {
    const bar = $(tablistSelector);
    if (!bar) return;
    const tabs = $$('[role="tab"]', bar);
    tabs.forEach((tab, idx) => {
      tab.addEventListener("click", () => {
        const val = tab.getAttribute(attrName);
        tabs.forEach((t) => {
          const active = t === tab;
          t.classList.toggle("active", active);
          t.setAttribute("aria-selected", active ? "true" : "false");
        });
        try {
          tab.scrollIntoView({ block: "nearest", inline: "nearest" });
        } catch {}
        onSwitch(val);
      });
      tab.addEventListener("keydown", (e) => {
        if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
          e.preventDefault();
          const next = (idx + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length;
          tabs[next].focus();
          tabs[next].click();
        }
      });
    });
  }

  let LIVE_TICKER_TIMER = null;

  function formatDurationClock(totalSecs) {
    const s = Math.max(0, Math.floor(Number(totalSecs) || 0));
    const hrs = Math.floor(s / 3600);
    const mins = Math.floor((s % 3600) / 60);
    const rem = s % 60;
    const mm = String(mins).padStart(2, "0");
    const ss = String(rem).padStart(2, "0");
    return hrs > 0 ? `${hrs}:${mm}:${ss}` : `${mm}:${ss}`;
  }

  function computeLiveExecTiming(startedAt, lastSignalAt) {
    const nowSec = Date.now() / 1000;
    const st = startedAt > 0 ? startedAt : nowSec;
    const ls = lastSignalAt > 0 ? lastSignalAt : st;
    const elapsed = Math.max(0, Math.floor(nowSec - st));
    const idle = Math.max(0, Math.floor(nowSec - ls));
    const hb = idle <= 2 ? "刚刚有新动作" : `${idle} 秒前有新动作`;
    return {
      elapsed,
      idle,
      label: `已用时 ${formatDurationClock(elapsed)} · ${hb}`,
    };
  }

  function startLiveExecTicker() {
    if (LIVE_TICKER_TIMER) return;
    LIVE_TICKER_TIMER = setInterval(() => {
      $$("[data-live-exec-msg]").forEach((box) => {
        const st = parseFloat(box.dataset.startedAt || "0");
        const ls = parseFloat(box.dataset.lastSignalAt || "0");
        const t = computeLiveExecTiming(st, ls);
        const timerEl = $("[data-live-timer]", box);
        if (timerEl) timerEl.textContent = t.label;
        const alertEl = $("[data-stall-alert]", box);
        if (alertEl) {
          const healthStatus = box.dataset.healthStatus || "";
          if (healthStatus === "healthy") {
            alertEl.hidden = true;
          } else if (healthStatus === "unhealthy" || t.idle >= 60) {
            alertEl.hidden = false;
            const secEl = $("[data-stall-idle-sec]", alertEl);
            if (secEl) secEl.textContent = String(t.idle);
          } else {
            alertEl.hidden = true;
          }
        }
      });
      $$("[data-ticker-started]").forEach((el) => {
        const st = parseFloat(el.dataset.tickerStarted || "0");
        if (st > 0) {
          const elap = Math.max(0, Math.floor(Date.now() / 1000 - st));
          el.textContent = ` · ${formatDurationClock(elap)}`;
        }
      });
    }, 1000);
  }

  function buildLiveExecBoxNode(m, opts = {}) {
    const meta = m.exec_meta || null;
    const stAt = meta && meta.started_at ? Number(meta.started_at) : Date.now() / 1000;
    const lsAt = meta && meta.last_signal_at ? Number(meta.last_signal_at) : stAt;
    const timing = computeLiveExecTiming(stAt, lsAt);
    const curPhase = (meta && meta.phase) || opts.defaultPhase || "已送达本机软件，正在处理本轮任务…";
    const recentSteps = meta && Array.isArray(meta.steps) ? meta.steps.slice(-5) : [];
    const health = meta && meta.health ? meta.health : null;
    const isHealthyVerified = Boolean(health && health.healthy);
    const isUnhealthyVerified = Boolean(health && health.healthy === false);
    const showStall = isUnhealthyVerified || (!isHealthyVerified && timing.idle >= 60);
    const stallMsg =
      isUnhealthyVerified && health.summary
        ? health.summary
        : `已连续 ${timing.idle} 秒未收到新输出，正在检查连接状态…`;

    const liveBox = document.createElement("div");
    liveBox.className = "live-exec-box";
    liveBox.dataset.liveExecMsg = m.id;
    liveBox.dataset.startedAt = String(stAt);
    liveBox.dataset.lastSignalAt = String(lsAt);
    if (health) liveBox.dataset.healthStatus = health.healthy ? "healthy" : "unhealthy";
    liveBox.innerHTML = `
      <div class="live-exec-head">
        <div class="live-exec-status-main">
          <progress aria-label="正在执行任务" class="loading-spinner"></progress>
          <span class="live-exec-phase" data-live-phase>${esc(curPhase)}</span>
        </div>
        <div class="live-exec-meta-right">
          <span class="exec-health-pill is-ok" data-health-pill ${isHealthyVerified ? "" : "hidden"} ${
            health && health.detail ? `data-tip="${esc(health.detail)}"` : ""
          }>${esc((health && health.summary) || "运行中")}</span>
          <span class="live-exec-timer" data-live-timer>${esc(timing.label)}</span>
          <button type="button" class="warn-xs-btn btn-stop-live-turn">停止本轮</button>
        </div>
      </div>
      <ul class="live-steps-trail" data-live-steps ${recentSteps.length ? "" : "hidden"}>
        ${recentSteps
          .map(
            (st, idx) =>
              `<li class="live-step-item ${idx === recentSteps.length - 1 ? "is-latest" : ""}"><span class="live-step-time">${esc(st.time || "")}</span><span>${esc(st.label || "")}</span></li>`
          )
          .join("")}
      </ul>
      <div role="alert" class="live-stall-alert" data-stall-alert ${showStall ? "" : "hidden"}>
        <span data-stall-msg>${esc(stallMsg)}</span>
        <div class="live-stall-actions">
          <button type="button" class="warn-xs-btn btn-stall-stop">停止本轮</button>
          <button type="button" class="primary-xs-btn btn-stall-reset-retry">重置连接并重跑本步</button>
        </div>
      </div>
    `;
    const doStop = async (ev) => {
      if (ev && ev.currentTarget) ev.currentTarget.disabled = true;
      if (opts.onStop) await opts.onStop();
    };
    $(".btn-stop-live-turn", liveBox).addEventListener("click", doStop);
    $(".btn-stall-stop", liveBox).addEventListener("click", doStop);
    $(".btn-stall-reset-retry", liveBox).addEventListener("click", async (ev) => {
      ev.currentTarget.disabled = true;
      if (opts.onResetRetry) await opts.onResetRetry();
    });
    return liveBox;
  }

  function buildProcessStripNode(m, isActuallyRunning) {
    const meta = m.exec_meta || null;
    const processStrip = document.createElement("div");
    processStrip.className = "msg-process-strip";
    processStrip.dataset.processStrip = m.id;

    if (meta && Array.isArray(meta.loaded_skills) && meta.loaded_skills.length > 0) {
      const skBar = document.createElement("div");
      skBar.className = "skill-loaded-strip";
      const names = meta.loaded_skills
        .map((sk) => (sk && typeof sk === "object" ? sk.title || sk.name : String(sk || "")))
        .filter(Boolean);
      if (names.length > 0) {
        skBar.innerHTML = `<strong>已参考技能：</strong><span>${esc(names.join("、"))}</span>`;
        processStrip.appendChild(skBar);
      }
    }

    if (!isActuallyRunning && meta && Array.isArray(meta.steps) && meta.steps.length >= 2) {
      const doneSum = document.createElement("details");
      doneSum.className = "exec-done-summary";
      const elapTxt = meta.elapsed_secs ? `耗时 ${meta.elapsed_secs} 秒 · ` : "";
      doneSum.innerHTML = `
        <summary>${esc(elapTxt)}${meta.steps.length} 步操作</summary>
        <ul class="live-steps-trail" style="margin-top:6px">
          ${meta.steps
            .map(
              (st) =>
                `<li class="live-step-item"><span class="live-step-time">${esc(st.time || "")}</span><span>${esc(st.label || "")}</span></li>`
            )
            .join("")}
        </ul>
      `;
      processStrip.appendChild(doneSum);
    }

    if (m.thought_text) {
      const det = document.createElement("details");
      det.className = "thought-fold";
      det.dataset.msgThought = m.id;
      const sumTxt = isActuallyRunning
        ? `思考过程摘要（实时更新 · ${m.thought_text.length} 字）`
        : "思考过程摘要";
      det.innerHTML = `<summary data-thought-sum>${esc(sumTxt)}</summary><div data-thought-body style="margin-top:4px;white-space:pre-wrap">${esc(m.thought_text)}</div>`;
      processStrip.appendChild(det);
    }
    return processStrip;
  }

  function buildInterruptedRetryBarNode(m, opts = {}) {
    const retryBar = document.createElement("div");
    retryBar.className = "interrupted-retry-bar";
    retryBar.innerHTML = `
      <span>本轮未跑完，可直接继续或重置底层连接后重跑：</span>
      <div class="interrupted-retry-btns">
        <button type="button" class="primary-xs-btn btn-retry-turn">重新执行本轮</button>
        <button type="button" class="ghost-xs-btn btn-retry-reset">重置连接并重跑</button>
      </div>
    `;
    $(".btn-retry-turn", retryBar).addEventListener("click", async (ev) => {
      ev.currentTarget.disabled = true;
      if (opts.onRetry) await opts.onRetry();
    });
    $(".btn-retry-reset", retryBar).addEventListener("click", async (ev) => {
      ev.currentTarget.disabled = true;
      if (opts.onResetRetry) await opts.onResetRetry();
    });
    return retryBar;
  }

  function patchThoughtFoldInDom(m, textAttrName) {
    let det = $(`[data-msg-thought="${m.id}"]`);
    if (!det) {
      const strip = $(`[data-process-strip="${m.id}"]`);
      const txtNode = $(`[${textAttrName}="${m.id}"]`);
      const bubble = txtNode ? txtNode.parentElement : null;
      if (strip || bubble) {
        det = document.createElement("details");
        det.className = "thought-fold";
        det.dataset.msgThought = m.id;
        det.innerHTML = `<summary data-thought-sum></summary><div data-thought-body style="margin-top:4px;white-space:pre-wrap"></div>`;
        if (strip) strip.appendChild(det);
        else bubble.insertBefore(det, txtNode);
      }
    }
    if (det) {
      const sumEl = $("[data-thought-sum]", det);
      const bodyEl = $("[data-thought-body]", det);
      if (sumEl) sumEl.textContent = `思考过程摘要（实时更新 · ${(m.thought_text || "").length} 字）`;
      if (bodyEl) bodyEl.textContent = m.thought_text || "";
    }
  }

  function patchLiveExecBoxInDom(m, onFallbackRerender) {
    const rerender = typeof onFallbackRerender === "function" ? onFallbackRerender : () => renderGroupChat(false);
    const box = $(`[data-live-exec-msg="${m.id}"]`);
    if (!box) {
      rerender();
      return;
    }
    const meta = m.exec_meta || {};
    if (meta.active === false) {
      rerender();
      return;
    }
    if (meta.started_at) box.dataset.startedAt = String(meta.started_at);
    if (meta.last_signal_at) box.dataset.lastSignalAt = String(meta.last_signal_at);
    const phaseEl = $("[data-live-phase]", box);
    if (phaseEl && meta.phase) phaseEl.textContent = meta.phase;
    const t = computeLiveExecTiming(meta.started_at || 0, meta.last_signal_at || 0);
    const timerEl = $("[data-live-timer]", box);
    if (timerEl) timerEl.textContent = t.label;

    const health = meta.health || null;
    const healthPill = $("[data-health-pill]", box);
    const alertEl = $("[data-stall-alert]", box);
    const alertMsgEl = $("[data-stall-msg]", box);
    if (health) {
      box.dataset.healthStatus = health.healthy ? "healthy" : "unhealthy";
      if (healthPill) {
        healthPill.hidden = !health.healthy;
        healthPill.textContent = health.summary || "运行中";
        if (health.detail) healthPill.setAttribute("data-tip", health.detail);
        else healthPill.removeAttribute("data-tip");
      }
      if (alertEl) {
        if (health.healthy) {
          alertEl.hidden = true;
        } else {
          alertEl.hidden = false;
          if (alertMsgEl && health.summary) {
            alertMsgEl.textContent = health.summary;
          }
        }
      }
    } else if (alertEl && t.idle < 60) {
      alertEl.hidden = true;
    }

    const trailEl = $("[data-live-steps]", box);
    if (trailEl && Array.isArray(meta.steps)) {
      const recent = meta.steps.slice(-5);
      trailEl.hidden = recent.length === 0;
      trailEl.innerHTML = recent
        .map(
          (st, idx) =>
            `<li class="live-step-item ${idx === recent.length - 1 ? "is-latest" : ""}"><span class="live-step-time">${esc(st.time || "")}</span><span>${esc(st.label || "")}</span></li>`
        )
        .join("");
    }
  }

  // -------------------- Bootstrap & WebSocket Real-Time Stream --------------------
  function applySafeRightWidth(desiredWidth) {
    const raw = Number(desiredWidth || STATE.settings.right_panel_width || 360);
    // Keep left sidebar (256px) + resizer (1px) + middle chat pane (>=420px) and restore full 280~960px pullable range
    const maxAllowed = Math.max(280, Math.min(960, window.innerWidth - 256 - 420));
    const safe = Math.round(Math.max(280, Math.min(maxAllowed, raw)));
    document.documentElement.style.setProperty("--right-width", `${safe}px`);
    return safe;
  }

  function initHeaderPopoverGuard() {
    const guardedIds = new Set(["dispatch-popover", "filter-popover", "members-popover"]);
    document.addEventListener(
      "toggle",
      (ev) => {
        const pop = ev.target;
        if (!pop || !guardedIds.has(pop.id) || ev.newState !== "open") return;
        requestAnimationFrame(() => {
          const r = pop.getBoundingClientRect();
          const minLeft = 264; // Never overlap the 256px left navigation sidebar (P0-5)
          const maxRight = window.innerWidth - 10;
          if (r.left < minLeft || r.right > maxRight) {
            const clampedLeft = Math.max(minLeft, Math.min(maxRight - r.width, r.left));
            pop.style.left = `${Math.round(clampedLeft)}px`;
            pop.style.right = "auto";
          }
        });
      },
      true
    );
  }

  let staticBootInitialized = false;
  let wsReconnectTimer = null;
  let wsReconnectAttempts = 0;
  let wsEverConnected = false;
  let wsDisconnectedVisible = false;
  let presenceTimerId = null;

  function sendDesktopPresencePing() {
    if (document.visibilityState !== "visible") return;
    if (STATE.authRequired) return;
    api("/api/user-comm/presence", { method: "POST", body: {}, silentError: true, skipAuthOverlay: true }).catch(() => {});
  }

  function startDesktopPresenceHeartbeat() {
    if (presenceTimerId) return;
    sendDesktopPresencePing();
    presenceTimerId = setInterval(sendDesktopPresencePing, 25000);
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") sendDesktopPresencePing();
    });
  }

  function setWsDisconnectBanner(visible, textZh = "实时连接已断开，正在尝试自动重连…") {
    wsDisconnectedVisible = visible;
    const bar = $("#ws-disconnect-banner");
    const txt = $("#ws-disconnect-text");
    if (!bar) return;
    if (txt) {
      txt.textContent = window.UniTableI18n && window.UniTableI18n.getLang() === "en" ? window.UniTableI18n.translate(textZh) : textZh;
    }
    bar.hidden = !visible;
  }

  function setBootstrapErrorBanner(visible, errMsg = "") {
    const bar = $("#bootstrap-error-banner");
    const txt = $("#bootstrap-error-text");
    if (!bar) return;
    if (visible && txt) {
      const msg = errMsg ? `工作台初始化失败：${errMsg}` : "工作台初始化失败，请检查本地服务是否正在运行。";
      txt.textContent = window.UniTableI18n && window.UniTableI18n.getLang() === "en" ? window.UniTableI18n.translate(msg) : msg;
    }
    bar.hidden = !visible;
  }

  function applyBootstrapData(data) {
    STATE.settings = data.settings || {};
    STATE.softwares = data.softwares || [];
    STATE.dismissedSoftwares = Array.isArray(data.dismissed_softwares) ? data.dismissed_softwares : [];
    STATE.groups = data.groups || [];
    STATE.butlerMessages = data.butler_messages || [];
    STATE.butlerQueue = Array.isArray(data.butler_queue) ? data.butler_queue : [];
    STATE.butlerRunning = Boolean(data.butler_running);
    STATE.preferences = data.preferences || null;
    STATE.preferenceVersions = data.preference_versions || [];
    STATE.templates = data.templates || [];
    STATE.localProjects = data.local_projects || [];
    STATE.groupRulesText = data.group_rules_text || "";
    STATE.cardsIndex = data.cards_index || [];
    STATE.toolsCatalog = data.tools_catalog || null;
    STATE.wechatOpenclaw = data.wechat_openclaw || null;
    STATE.browserBridge = data.browser_bridge || null;
    STATE.webTools = Array.isArray(data.web_tools) ? data.web_tools : [];
    STATE.externalJobs = Array.isArray(data.external_jobs) ? data.external_jobs : [];
    STATE.userComm = data.user_comm || null;
    STATE.assets = data.assets || { checklists: [], member_templates: [], model_intelligence: [] };
    STATE.modelProfiles = data.model_profiles || [];
    STATE.modelEvalDimensions = data.model_eval_dimensions || [];
    STATE.modelTaskCategories = data.model_task_categories || [];
    STATE.apiPresets = data.api_presets || [];
    STATE.webToolPresets = data.web_tool_presets || [];
    STATE.folderConflicts = data.folder_conflicts || [];
    STATE.serverDebugMode = Boolean(data.debug_mode);
    if (data.settings && data.settings.ui_lang && window.UniTableI18n) {
      window.UniTableI18n.setLang(data.settings.ui_lang, { silent: true });
    }
    applyDebugModeUi();
    $("#chk-activity-top").checked = STATE.settings.sort_activity_top !== false;
  }

  let wsBannerGraceTimer = null;
  let wsHeartbeatTimer = null;

  async function refreshActiveGroupSilent(groupId) {
    if (!groupId) return;
    try {
      const [gRes, fRes] = await Promise.all([
        api(`/api/groups/${encodeURIComponent(groupId)}`, { silentError: true }),
        api(`/api/groups/${encodeURIComponent(groupId)}/files`, { silentError: true }),
      ]);
      if (gRes && gRes.group) {
        const idx = STATE.groups.findIndex((x) => x.id === groupId);
        if (idx >= 0) STATE.groups[idx] = gRes.group;
        else STATE.groups.unshift(gRes.group);
      }
      if (gRes && Array.isArray(gRes.messages)) {
        STATE.groupMessages[groupId] = gRes.messages;
      }
      if (fRes) STATE.groupFiles[groupId] = fRes;
      if (STATE.view === "group" && STATE.activeGroupId === groupId) {
        renderGroupHeader();
        renderGroupChat(false);
        renderGroupRightPane();
      }
    } catch (_err) {}
  }

  async function resyncAfterReconnect() {
    try {
      const data = await api("/api/bootstrap", { silentError: true });
      applyBootstrapData(data);
      renderAll();
      if (STATE.view === "group" && STATE.activeGroupId) {
        await refreshActiveGroupSilent(STATE.activeGroupId);
      }
      sendDesktopPresencePing();
    } catch (_err) {
      // ignore transient reconnect sync errors
    }
  }

  async function bootstrap() {
    captureAuthTokenFromUrl();
    if (!staticBootInitialized) {
      staticBootInitialized = true;
      initDialogs();
      initHoverTooltips();
      initMediaHovercards();
      bindStaticEvents();
      startLiveExecTicker();
      setInterval(refreshSidebarGroupTimes, 60000);
      window.addEventListener("resize", () =>
        applySafeRightWidth(
          STATE.settings.right_panel_width || parseInt(getComputedStyle(document.documentElement).getPropertyValue("--right-width"), 10) || 360
        )
      );
      initHeaderPopoverGuard();
    }
    setBootstrapErrorBanner(false);
    let data;
    try {
      data = await api("/api/bootstrap");
    } catch (err) {
      if (!err || !err._authRequired) {
        setBootstrapErrorBanner(true, err ? err.message : "");
      }
      throw err;
    }
    hideAuthGateOverlay();
    applyBootstrapData(data);
    applySafeRightWidth(STATE.settings.right_panel_width || 360);

    renderAll();
    connectWebSocket(true);
    startDesktopPresenceHeartbeat();

    if (!STATE.settings.welcome_completed) {
      renderWelcomeModal(false);
      openModal("welcome-dialog");
    }
  }

  function connectWebSocket(resetBackoff = false) {
    if (location.protocol === "file:") return;
    if (STATE.authRequired) return;
    if (wsReconnectTimer) {
      clearTimeout(wsReconnectTimer);
      wsReconnectTimer = null;
    }
    if (resetBackoff) wsReconnectAttempts = 0;
    if (STATE.ws && (STATE.ws.readyState === WebSocket.OPEN || STATE.ws.readyState === WebSocket.CONNECTING)) {
      if (!resetBackoff) return;
      try {
        STATE.ws.onclose = null;
        STATE.ws.close();
      } catch (_err) {}
    }
    const wsProto = location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = appendAuthTokenToUrl(`${wsProto}//${location.host}/ws`);
    const ws = new WebSocket(wsUrl);
    STATE.ws = ws;
    ws.onopen = () => {
      if (wsBannerGraceTimer) {
        clearTimeout(wsBannerGraceTimer);
        wsBannerGraceTimer = null;
      }
      const wasReconnect = wsEverConnected;
      wsEverConnected = true;
      wsReconnectAttempts = 0;
      setWsDisconnectBanner(false);
      if (wsHeartbeatTimer) clearInterval(wsHeartbeatTimer);
      wsHeartbeatTimer = setInterval(() => {
        if (STATE.ws && STATE.ws.readyState === WebSocket.OPEN) {
          try {
            STATE.ws.send(JSON.stringify({ type: "ping", ts: Date.now() }));
          } catch (_e) {}
        }
      }, 25000);
      if (wasReconnect) {
        resyncAfterReconnect();
      }
    };
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        handleWsEvent(msg);
      } catch (_err) {
        // ignore malformed frame
      }
    };
    ws.onerror = () => {
      // handled in onclose
    };
    ws.onclose = () => {
      if (wsHeartbeatTimer) {
        clearInterval(wsHeartbeatTimer);
        wsHeartbeatTimer = null;
      }
      if (STATE.authRequired) return;
      if (wsEverConnected && !wsBannerGraceTimer && !wsDisconnectedVisible) {
        wsBannerGraceTimer = setTimeout(() => {
          wsBannerGraceTimer = null;
          if (!STATE.ws || STATE.ws.readyState !== WebSocket.OPEN) {
            setWsDisconnectBanner(true, "实时连接已断开，正在尝试自动重连…");
          }
        }, 1800);
      }
      const delays = [1200, 2400, 5000, 10000];
      const delay = delays[Math.min(wsReconnectAttempts, delays.length - 1)];
      wsReconnectAttempts += 1;
      wsReconnectTimer = setTimeout(() => connectWebSocket(false), delay);
    };
  }

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && wsEverConnected) {
      if (!STATE.ws || STATE.ws.readyState === WebSocket.CLOSED || STATE.ws.readyState === WebSocket.CLOSING) {
        connectWebSocket(true);
      }
    }
  });
  window.addEventListener("online", () => {
    if (wsEverConnected && (!STATE.ws || STATE.ws.readyState !== WebSocket.OPEN)) {
      connectWebSocket(true);
    }
  });

  function getScrollElForScope(scope) {
    return scope === "butler" ? $("#butler-chat-scroll") : $("#group-chat-scroll");
  }

  function getJumpBtnForScope(scope) {
    return scope === "butler" ? $("#butler-jump-latest-btn") : $("#group-jump-latest-btn");
  }

  function getStageElForScope(scope) {
    return scope === "butler" ? $("#butler-stage") : $("#group-stage");
  }

  function getComposerElForScope(scope) {
    return scope === "butler" ? $("#butler-composer-form") : $("#group-composer-form");
  }

  function scrollDistFromBottom(sc) {
    if (!sc) return 0;
    return Math.max(0, sc.scrollHeight - sc.scrollTop - sc.clientHeight);
  }

  // Unified Chat Viewport & Auto-Follow Controller (global butler + all group chats)
  const CHAT_SCROLL = (() => {
    const DETACH_PX = 48;
    const REATTACH_PX = 28;
    const QUIET_PILL_PX = 140;

    const makeScopeState = () => ({
      following: true,
      unseenReplies: 0,
      hasUnseenStream: false,
      lastScrollTop: 0,
      programmaticUntil: 0,
      userIntentUntil: 0,
      rafId: 0,
      settleRafId: 0,
      settleTimerId: 0,
      touchStartY: null,
      bound: false,
    });

    const scopes = {
      butler: makeScopeState(),
      group: makeScopeState(),
    };

    const getState = (scope) => scopes[scope === "butler" ? "butler" : "group"];
    const isVisible = (sc) => Boolean(sc && sc.offsetParent !== null && sc.clientHeight > 0);
    const nowMs = () => (typeof performance !== "undefined" && performance.now ? performance.now() : Date.now());

    function cancelPending(st) {
      if (st.rafId) {
        cancelAnimationFrame(st.rafId);
        st.rafId = 0;
      }
      if (st.settleRafId) {
        cancelAnimationFrame(st.settleRafId);
        st.settleRafId = 0;
      }
      if (st.settleTimerId) {
        clearTimeout(st.settleTimerId);
        st.settleTimerId = 0;
      }
    }

    function markProgrammatic(st, ms = 180) {
      st.programmaticUntil = Math.max(st.programmaticUntil, nowMs() + ms);
    }

    function markUserUpwardIntent(scope, ms = 480) {
      const st = getState(scope);
      cancelPending(st);
      st.programmaticUntil = 0;
      st.userIntentUntil = Math.max(st.userIntentUntil, nowMs() + ms);
    }

    function syncPillOffset(scope) {
      const stage = getStageElForScope(scope);
      const composer = getComposerElForScope(scope);
      if (!stage || !composer) return;
      const h = composer.offsetHeight || 0;
      if (h > 0) {
        const bottomPx = Math.max(88, Math.round(h + 24));
        stage.style.setProperty("--jump-pill-bottom", `${bottomPx}px`);
      }
    }

    function hidePillNode(sc, btn) {
      if (!btn || btn.hidden) return;
      if (document.activeElement === btn && sc && typeof sc.focus === "function") {
        try {
          sc.focus({ preventScroll: true });
        } catch (_err) {}
      }
      btn.hidden = true;
      btn.classList.remove("is-quiet");
    }

    function syncPill(scope) {
      const st = getState(scope);
      const sc = getScrollElForScope(scope);
      const btn = getJumpBtnForScope(scope);
      if (!sc || !btn) return;
      if (!isVisible(sc)) {
        hidePillNode(sc, btn);
        return;
      }
      const dist = scrollDistFromBottom(sc);
      if (st.following || dist <= REATTACH_PX) {
        st.unseenReplies = 0;
        st.hasUnseenStream = false;
        STATE.streamJumpCounts[scope] = 0;
        hidePillNode(sc, btn);
        return;
      }
      const cnt = st.unseenReplies || 0;
      const shouldShow = cnt > 0 || st.hasUnseenStream || dist >= QUIET_PILL_PX;
      if (!shouldShow) {
        hidePillNode(sc, btn);
        return;
      }
      syncPillOffset(scope);
      const tr = window.UniTableI18n ? window.UniTableI18n.t : (zh) => zh;
      if (cnt > 0) {
        btn.textContent = tr(`↓ ${cnt} 条新回复 · 回到底部`, `↓ ${cnt} new replies · Jump to bottom`);
        btn.classList.remove("is-quiet");
      } else if (st.hasUnseenStream) {
        btn.textContent = tr("↓ 有新生成内容 · 回到底部", "↓ New streaming content · Jump to bottom");
        btn.classList.remove("is-quiet");
      } else {
        btn.textContent = tr("↓ 回到底部", "↓ Jump to bottom");
        btn.classList.add("is-quiet");
      }
      btn.hidden = false;
    }

    function pinBottomNow(scope, { smooth = false } = {}) {
      const st = getState(scope);
      const sc = getScrollElForScope(scope);
      if (!isVisible(sc)) return;
      markProgrammatic(st, smooth ? 520 : 180);
      if (smooth && typeof sc.scrollTo === "function") {
        sc.scrollTo({ top: sc.scrollHeight, behavior: "smooth" });
      } else {
        sc.scrollTop = sc.scrollHeight;
      }
      st.lastScrollTop = sc.scrollTop;
    }

    function schedulePinBottom(scope, { immediate = false, smooth = false } = {}) {
      const st = getState(scope);
      if (!st.following) return;
      cancelPending(st);
      if (smooth) {
        pinBottomNow(scope, { smooth: true });
        st.settleTimerId = setTimeout(() => {
          st.settleTimerId = 0;
          const sc = getScrollElForScope(scope);
          if (st.following && isVisible(sc) && scrollDistFromBottom(sc) > 4) {
            pinBottomNow(scope, { smooth: false });
          }
          syncPill(scope);
        }, 420);
        return;
      }
      if (immediate) {
        pinBottomNow(scope, { smooth: false });
      }
      st.rafId = requestAnimationFrame(() => {
        st.rafId = 0;
        if (!st.following) return;
        pinBottomNow(scope, { smooth: false });
        st.settleRafId = requestAnimationFrame(() => {
          st.settleRafId = 0;
          if (!st.following) return;
          pinBottomNow(scope, { smooth: false });
          syncPill(scope);
        });
      });
    }

    function engage(scope, { smooth = false } = {}) {
      const st = getState(scope);
      st.following = true;
      st.unseenReplies = 0;
      st.hasUnseenStream = false;
      STATE.streamJumpCounts[scope] = 0;
      const sc = getScrollElForScope(scope);
      hidePillNode(sc, getJumpBtnForScope(scope));
      schedulePinBottom(scope, { immediate: true, smooth });
    }

    function pause(scope) {
      const st = getState(scope);
      cancelPending(st);
      st.following = false;
      st.programmaticUntil = 0;
      const sc = getScrollElForScope(scope);
      if (isVisible(sc)) {
        st.lastScrollTop = sc.scrollTop;
      }
      syncPill(scope);
    }

    function clearPill(scope) {
      const st = getState(scope);
      st.unseenReplies = 0;
      st.hasUnseenStream = false;
      STATE.streamJumpCounts[scope] = 0;
      hidePillNode(getScrollElForScope(scope), getJumpBtnForScope(scope));
    }

    function beforeRebuild(scope) {
      const st = getState(scope);
      const sc = getScrollElForScope(scope);
      const visible = isVisible(sc);
      const snap = {
        scrollTop: sc ? sc.scrollTop : 0,
        wasFollowing: st.following,
        wasVisible: visible,
      };
      markProgrammatic(st, 220);
      return snap;
    }

    function afterRebuild(scope, snap, { forceBottom = false, isFullReply = false, isStream = false, preserveScroll = true } = {}) {
      const st = getState(scope);
      const sc = getScrollElForScope(scope);
      if (forceBottom || (snap && snap.wasFollowing)) {
        st.following = true;
        st.unseenReplies = 0;
        st.hasUnseenStream = false;
        STATE.streamJumpCounts[scope] = 0;
        hidePillNode(sc, getJumpBtnForScope(scope));
        schedulePinBottom(scope, { immediate: true, smooth: false });
        return;
      }
      if (sc && snap && preserveScroll) {
        markProgrammatic(st, 180);
        sc.scrollTop = snap.scrollTop;
        st.lastScrollTop = sc.scrollTop;
      }
      if (isFullReply) {
        st.unseenReplies = (st.unseenReplies || 0) + 1;
        STATE.streamJumpCounts[scope] = st.unseenReplies;
      } else if (isStream) {
        st.hasUnseenStream = true;
      }
      syncPill(scope);
    }

    function sync(scope, { forceBottom = false, isFullReply = false, isStream = false, smooth = false, immediate = false } = {}) {
      if (forceBottom) {
        engage(scope, { smooth });
        return;
      }
      const st = getState(scope);
      const sc = getScrollElForScope(scope);
      if (st.following) {
        schedulePinBottom(scope, { immediate, smooth: false });
        syncPill(scope);
        return;
      }
      if (isVisible(sc) && scrollDistFromBottom(sc) <= REATTACH_PX) {
        engage(scope, { smooth: false });
        return;
      }
      if (isFullReply) {
        st.unseenReplies = (st.unseenReplies || 0) + 1;
        STATE.streamJumpCounts[scope] = st.unseenReplies;
      } else if (isStream) {
        st.hasUnseenStream = true;
      }
      syncPill(scope);
    }

    function restorePosition(scope, { scrollTop = 0, wasFollowing = true } = {}) {
      if (wasFollowing) {
        engage(scope, { smooth: false });
        return;
      }
      const st = getState(scope);
      const sc = getScrollElForScope(scope);
      cancelPending(st);
      st.following = false;
      if (sc) {
        markProgrammatic(st, 180);
        sc.scrollTop = scrollTop || 0;
        st.lastScrollTop = sc.scrollTop;
      }
      syncPill(scope);
    }

    function bind() {
      ["butler", "group"].forEach((scope) => {
        const st = getState(scope);
        if (st.bound) return;
        const scEl = getScrollElForScope(scope);
        const jBtn = getJumpBtnForScope(scope);
        const composerEl = getComposerElForScope(scope);
        if (!scEl) return;
        st.bound = true;

        if (!scEl.hasAttribute("tabindex")) {
          scEl.setAttribute("tabindex", "-1");
        }

        scEl.addEventListener(
          "wheel",
          (e) => {
            if (e.deltaY < -3) {
              markUserUpwardIntent(scope, 480);
            }
          },
          { passive: true }
        );

        scEl.addEventListener(
          "touchstart",
          (e) => {
            if (e.touches && e.touches.length > 0) {
              st.touchStartY = e.touches[0].clientY;
            }
          },
          { passive: true }
        );

        scEl.addEventListener(
          "touchmove",
          (e) => {
            if (st.touchStartY !== null && e.touches && e.touches.length > 0) {
              const dy = e.touches[0].clientY - st.touchStartY;
              if (dy > 8) {
                markUserUpwardIntent(scope, 520);
              }
            }
          },
          { passive: true }
        );

        scEl.addEventListener(
          "touchend",
          () => {
            st.touchStartY = null;
          },
          { passive: true }
        );

        scEl.addEventListener(
          "pointerdown",
          (e) => {
            const rect = scEl.getBoundingClientRect();
            const nearScrollbar = e.clientX >= rect.right - 20;
            if (nearScrollbar) {
              markUserUpwardIntent(scope, 700);
            }
          },
          { passive: true }
        );

        scEl.addEventListener("keydown", (e) => {
          if (e.key === "PageUp" || e.key === "ArrowUp" || e.key === "Home") {
            markUserUpwardIntent(scope, 520);
          }
        });

        scEl.addEventListener(
          "scroll",
          () => {
            if (!isVisible(scEl)) return;
            const now = nowMs();
            const dist = scrollDistFromBottom(scEl);
            if (now < st.programmaticUntil) {
              st.lastScrollTop = scEl.scrollTop;
              return;
            }
            const movedUp = scEl.scrollTop < st.lastScrollTop - 4;
            if (dist <= REATTACH_PX) {
              st.following = true;
              st.unseenReplies = 0;
              st.hasUnseenStream = false;
              STATE.streamJumpCounts[scope] = 0;
              hidePillNode(scEl, jBtn);
            } else if ((movedUp || now < st.userIntentUntil) && dist > DETACH_PX) {
              st.following = false;
              syncPill(scope);
            } else if (!st.following) {
              syncPill(scope);
            }
            st.lastScrollTop = scEl.scrollTop;
          },
          { passive: true }
        );

        // Keep bottom pinned when async media (images) finishes loading inside the chat stream
        scEl.addEventListener(
          "load",
          (e) => {
            if (e.target && e.target.tagName === "IMG" && st.following && isVisible(scEl)) {
              schedulePinBottom(scope, { immediate: false });
            }
          },
          true
        );

        if (jBtn) {
          jBtn.addEventListener("click", () => {
            engage(scope, { smooth: true });
          });
        }

        if (typeof ResizeObserver !== "undefined") {
          const ro = new ResizeObserver(() => {
            syncPillOffset(scope);
            if (!isVisible(scEl)) return;
            if (st.following) {
              schedulePinBottom(scope, { immediate: true });
            } else {
              syncPill(scope);
            }
          });
          ro.observe(scEl);
          if (composerEl) ro.observe(composerEl);
        }

        syncPillOffset(scope);
      });
    }

    return {
      isFollowing: (scope) => getState(scope).following,
      engage,
      pause,
      clearPill,
      beforeRebuild,
      afterRebuild,
      sync,
      syncPill,
      syncPillOffset,
      restorePosition,
      bind,
    };
  })();

  function hideStreamJumpPill(scope) {
    CHAT_SCROLL.clearPill(scope);
  }

  function notifyNewContentBelow(scope, isFullReply = false) {
    CHAT_SCROLL.sync(scope, { isFullReply, isStream: !isFullReply });
  }

  function scheduleStreamBubbleRender(el, mdText, scope) {
    if (!el) return;
    el.__pendingStreamMd = mdText;
    if (el.__streamRafId) return;
    el.__streamRafId = requestAnimationFrame(() => {
      el.__streamRafId = 0;
      const prevH = el.offsetHeight;
      if (prevH > 0) el.style.minHeight = `${prevH}px`;
      el.innerHTML = fmtMd(el.__pendingStreamMd || "");
      el.style.minHeight = "";
      CHAT_SCROLL.sync(scope, { isStream: true, immediate: true });
    });
  }

  function handleWsEvent(ev) {
    switch (ev.type) {
      case "butler_message": {
        const list = STATE.butlerMessages;
        const idx = list.findIndex((m) => m.id === ev.message.id);
        const isUserSent = ev.message && ev.message.sender === "user";
        const isRunning = Boolean(
          !isUserSent &&
            ev.message &&
            ((ev.message.exec_meta && ev.message.exec_meta.active) || ev.message.text === "正在思考…")
        );
        if (idx >= 0) list[idx] = ev.message;
        else list.push(ev.message);
        renderButlerChat(isUserSent, {
          isFullReply: !isUserSent && !isRunning && STATE.view === "butler",
          isStream: !isUserSent && isRunning && STATE.view === "butler",
        });
        renderButlerRightPane();
        renderLeftSidebar();
        break;
      }
      case "butler_message_updated": {
        const idx = STATE.butlerMessages.findIndex((m) => m.id === ev.message.id);
        const prevMsg = idx >= 0 ? STATE.butlerMessages[idx] : null;
        if (idx >= 0) STATE.butlerMessages[idx] = ev.message;
        else STATE.butlerMessages.push(ev.message);
        const wasRunning = Boolean(
          prevMsg && ((prevMsg.exec_meta && prevMsg.exec_meta.active) || prevMsg.text === "正在思考…")
        );
        const nowDone = Boolean(
          ev.message && ev.message.sender !== "user" && !(ev.message.exec_meta && ev.message.exec_meta.active)
        );
        renderButlerChat(false, {
          isFullReply: STATE.view === "butler" && wasRunning && nowDone,
        });
        renderButlerRightPane();
        renderLeftSidebar();
        break;
      }
      case "butler_stream": {
        const m = STATE.butlerMessages.find((x) => x.id === ev.id);
        if (m) {
          if (m.text === "正在思考…") m.text = "";
          m.text = (m.text || "") + (ev.delta || "");
          const bubble = $(`[data-bmsg-text="${ev.id}"]`);
          if (bubble) scheduleStreamBubbleRender(bubble, m.text, "butler");
        }
        break;
      }
      case "butler_thought": {
        const m = STATE.butlerMessages.find((x) => x.id === ev.id);
        if (m) {
          m.thought_text = (m.thought_text || "") + (ev.delta || "");
          if (STATE.view === "butler") {
            patchThoughtFoldInDom(m, "data-bmsg-text");
            CHAT_SCROLL.sync("butler", { isStream: true });
          }
        }
        break;
      }
      case "butler_progress": {
        const m = STATE.butlerMessages.find((x) => x.id === ev.id);
        if (m) {
          m.exec_meta = ev.exec_meta || {};
          if (STATE.view === "butler") {
            patchLiveExecBoxInDom(m, () => renderButlerChat(false));
            CHAT_SCROLL.sync("butler", { isStream: true });
          }
        }
        break;
      }
      case "butler_queue_updated": {
        if (typeof ev.running === "boolean") STATE.butlerRunning = ev.running;
        if (Array.isArray(ev.queue)) STATE.butlerQueue = ev.queue;
        renderButlerQueueDock();
        updateButlerComposerButtons();
        break;
      }
      case "group_created": {
        const idx = STATE.groups.findIndex((g) => g.id === ev.group.id);
        if (idx >= 0) STATE.groups[idx] = ev.group;
        else STATE.groups.push(ev.group);
        renderLeftSidebar();
        renderButlerRightPane();
        break;
      }
      case "group_updated": {
        const idx = STATE.groups.findIndex((g) => g.id === ev.group.id);
        const prevGroup = idx >= 0 ? STATE.groups[idx] : null;
        if (idx >= 0) STATE.groups[idx] = ev.group;
        else STATE.groups.push(ev.group);
        renderLeftSidebar();
        if (STATE.view === "group" && STATE.activeGroupId === ev.group.id) {
          renderGroupHeader();
          renderGroupRightPane();
          updateInterruptButtonState();
          syncGroupChatMemberVisuals(prevGroup, ev.group);
          const wpDlg = $("#wide-plan-dialog");
          if (wpDlg && wpDlg.open) renderWidePlanModal();
        }
        break;
      }
      case "group_deleted": {
        const delId = ev.group_id;
        STATE.groups = STATE.groups.filter((g) => g.id !== delId);
        delete STATE.groupMessages[delId];
        delete STATE.groupFiles[delId];
        if (STATE.pinnedWhileViewingId === delId) STATE.pinnedWhileViewingId = "";
        if (Array.isArray(ev.butler_messages)) STATE.butlerMessages = ev.butler_messages;
        if (STATE.view === "group" && STATE.activeGroupId === delId) {
          const nextActive = STATE.groups.find((g) => !g.archived);
          if (nextActive) {
            switchToGroup(nextActive.id);
          } else {
            STATE.activeGroupId = "";
            switchToButler();
          }
        } else {
          renderLeftSidebar();
          if (STATE.view === "butler") {
            renderButlerChat(false);
            renderButlerRightPane();
          }
        }
        break;
      }
      case "message_added": {
        const gid = ev.group_id;
        if (!STATE.groupMessages[gid]) STATE.groupMessages[gid] = [];
        const arr = STATE.groupMessages[gid];
        const idx = arr.findIndex((m) => m.id === ev.message.id);
        const isExisted = idx >= 0;
        if (isExisted) arr[idx] = ev.message;
        else arr.push(ev.message);
        const gTouch = STATE.groups.find((x) => x.id === gid);
        if (gTouch) {
          gTouch.last_active_at = Number(ev.message?.created_at) || Date.now() / 1000;
          const tEl = $(`.group-nav-row[data-gid="${CSS.escape(gid)}"] .group-nav-time`);
          if (tEl) {
            tEl.dataset.ts = String(gTouch.last_active_at);
            const curLang = getUiLang();
            tEl.textContent = formatGroupRelTime(gTouch.last_active_at, curLang);
            tEl.setAttribute("aria-label", formatGroupUpdatedLabel(gTouch.last_active_at, curLang));
          }
        }
        if (STATE.view === "group" && STATE.activeGroupId === gid) {
          const isMine = ev.message && ev.message.sender_id === "user";
          const isRunning = Boolean(
            !isMine &&
              ev.message &&
              ((ev.message.exec_meta && ev.message.exec_meta.active) || ev.message.text === "正在思考…")
          );
          if (isMine) {
            renderGroupChat(true);
            hideStreamJumpPill("group");
          } else {
            const gCur = currentGroup();
            const box = $("#group-chat-scroll");
            if (!isExisted && gCur && box && STATE.filterMode === "all" && box.dataset.renderedGroupId === String(gid)) {
              box.appendChild(buildGroupMessageRow(gCur, ev.message));
              window.UniTableWorkbench?.renderPinnedNeedsMeBar();
              CHAT_SCROLL.sync("group", { isFullReply: !isRunning, isStream: isRunning, immediate: true });
            } else {
              renderGroupChat(false, { isFullReply: !isRunning, isStream: isRunning });
            }
          }
        } else {
          const g = STATE.groups.find((x) => x.id === gid);
          if (g) g.unread_count = (g.unread_count || 0) + 1;
          renderLeftSidebar();
        }
        break;
      }
      case "message_updated": {
        const gid = ev.group_id;
        if (!STATE.groupMessages[gid]) STATE.groupMessages[gid] = [];
        const arr = STATE.groupMessages[gid];
        const idx = arr.findIndex((m) => m.id === ev.message.id);
        const prevMsg = idx >= 0 ? arr[idx] : null;
        if (idx >= 0) arr[idx] = ev.message;
        else arr.push(ev.message);
        const wasRunning = Boolean(
          prevMsg && ((prevMsg.exec_meta && prevMsg.exec_meta.active) || prevMsg.text === "正在思考…")
        );
        const nowDone = Boolean(
          ev.message && ev.message.sender_id !== "user" && !(ev.message.exec_meta && ev.message.exec_meta.active)
        );
        if (STATE.view === "group" && STATE.activeGroupId === gid) {
          const gCur = currentGroup();
          const existingNode = gCur ? $(`#group-chat-scroll [data-msg-id="${ev.message.id}"]`) || $(`#msg-no-${ev.message.msg_no}`) : null;
          if (gCur && existingNode && STATE.filterMode === "all") {
            existingNode.replaceWith(buildGroupMessageRow(gCur, ev.message));
            window.UniTableWorkbench?.renderPinnedNeedsMeBar();
            CHAT_SCROLL.sync("group", { isFullReply: wasRunning && nowDone, immediate: true });
          } else {
            renderGroupChat(false, { isFullReply: wasRunning && nowDone });
          }
        }
        break;
      }
      case "message_stream": {
        const arr = STATE.groupMessages[ev.group_id] || [];
        const m = arr.find((x) => x.id === ev.msg_id);
        if (m) {
          m.text = (m.text || "") + (ev.delta || "");
          if (STATE.view === "group" && STATE.activeGroupId === ev.group_id) {
            const node = $(`[data-msg-text="${ev.msg_id}"]`);
            if (node) scheduleStreamBubbleRender(node, m.text, "group");
          }
        }
        break;
      }
      case "message_thought": {
        const arr = STATE.groupMessages[ev.group_id] || [];
        const m = arr.find((x) => x.id === ev.msg_id);
        if (m) {
          m.thought_text = (m.thought_text || "") + (ev.delta || "");
          if (STATE.view === "group" && STATE.activeGroupId === ev.group_id) {
            patchThoughtFoldInDom(m, "data-msg-text");
            CHAT_SCROLL.sync("group", { isStream: true });
          }
        }
        break;
      }
      case "message_progress": {
        const arr = STATE.groupMessages[ev.group_id] || [];
        const m = arr.find((x) => x.id === ev.msg_id);
        if (m) {
          m.exec_meta = ev.exec_meta || {};
          if (STATE.view === "group" && STATE.activeGroupId === ev.group_id) {
            patchLiveExecBoxInDom(m);
            CHAT_SCROLL.sync("group", { isStream: true });
          }
        }
        break;
      }
      case "files_updated": {
        STATE.groupFiles[ev.group_id] = ev.files;
        if (STATE.view === "group" && STATE.activeGroupId === ev.group_id) {
          renderGroupFilesTab();
          if (STATE.activeFilePath) {
            const isSelfEcho =
              Boolean(ev.saved_by_user) &&
              String(ev.rel_path || "") === String(STATE.activeFilePath || "") &&
              Boolean(ev.content_sha256) &&
              String(ev.content_sha256) === String(STATE.mdLastSelfSaveSha || "");
            if (isSelfEcho) {
              break;
            }
            if (STATE.mdEditing && !(STATE.activeFileData && STATE.activeFileData.is_wiki_page)) {
              STATE.mdExternalUpdated = true;
              updateMdEditorExternalWarnDom();
            } else if (STATE.mdLiveDirty && !(STATE.activeFileData && STATE.activeFileData.is_wiki_page)) {
              STATE.mdLiveConflict = true;
              updateLiveMdConflictBannerDom();
              setMdLiveSaveStatus("保存冲突", { sticky: true });
            } else {
              loadAndShowFile(STATE.activeFilePath, STATE.fileViewerMode, { preserveScroll: true, isAutoRefresh: true });
            }
          }
        }
        break;
      }
      case "preferences_updated": {
        STATE.preferences = ev.preferences;
        renderButlerRightPane();
        if (STATE.view === "settings" && STATE.activeSettingsSection === "memory") {
          renderPreferencesModal();
        }
        break;
      }
      case "project_wiki_updated": {
        if (ev.group_id && ev.overview) {
          STATE.projectWikis[ev.group_id] = ev.overview;
          if (STATE.view === "group" && STATE.activeGroupId === ev.group_id && STATE.fileSourceMode === "wiki") {
            renderGroupFilesTab();
            if (STATE.activeWikiRelPath && !STATE.mdEditing) {
              loadAndShowWikiPage(STATE.activeWikiRelPath, { preserveScroll: true, isAutoRefresh: true });
            } else if (STATE.activeWikiRelPath && STATE.mdEditing) {
              STATE.mdExternalUpdated = true;
              updateMdEditorExternalWarnDom();
            }
          }
        }
        break;
      }
      case "model_profiles_updated": {
        if (ev.profiles) STATE.modelProfiles = ev.profiles;
        if (STATE.view === "settings") window.UniTableWorkbench?.renderModelProfilesStudio?.(false);
        break;
      }
      case "tools_catalog_updated": {
        if (ev.tools_catalog) STATE.toolsCatalog = ev.tools_catalog;
        if (STATE.view === "settings") window.UniTableWorkbench?.renderToolsCenter();
        break;
      }
      case "external_tools_updated": {
        if (ev.wechat) STATE.wechatOpenclaw = ev.wechat;
        if (ev.browser_bridge) STATE.browserBridge = ev.browser_bridge;
        if (Array.isArray(ev.web_tools)) STATE.webTools = ev.web_tools;
        if (STATE.view === "settings") {
          window.UniTableWorkbench?.renderToolsCenter();
          if (STATE.activeSettingsSection === "notifications") renderUserCommSettings();
        }
        break;
      }
      case "external_job_updated": {
        if (ev.job && ev.job.id) {
          if (!Array.isArray(STATE.externalJobs)) STATE.externalJobs = [];
          const idx = STATE.externalJobs.findIndex((j) => j.id === ev.job.id);
          if (idx >= 0) STATE.externalJobs[idx] = ev.job;
          else STATE.externalJobs.unshift(ev.job);
          if (STATE.view === "group" && STATE.activeGroupId === ev.job.group_id) {
            renderGroupExternalJobs();
          }
          if (STATE.view === "settings") {
            window.UniTableWorkbench?.renderToolsCenter();
          }
        }
        break;
      }
      case "user_comm_updated": {
        if (ev.user_comm) STATE.userComm = ev.user_comm;
        if (STATE.view === "settings" && STATE.activeSettingsSection === "notifications") {
          renderUserCommSettings();
        }
        break;
      }
      case "software_updated": {
        if (Array.isArray(ev.softwares)) {
          STATE.softwares = ev.softwares;
        } else if (ev.software) {
          const idx = STATE.softwares.findIndex((s) => s.id === ev.software.id);
          if (idx >= 0) {
            if (!ev.software.members && STATE.softwares[idx].members) {
              ev.software.members = STATE.softwares[idx].members;
            }
            STATE.softwares[idx] = ev.software;
          }
        }
        if (Array.isArray(ev.dismissed_softwares)) {
          STATE.dismissedSoftwares = ev.dismissed_softwares;
        }
        renderLeftSidebar();
        renderButlerHeaderSelectors();
        if (STATE.view === "group" && STATE.activeGroupId) renderGroupHeader();
        if (STATE.view === "settings") renderSoftwareManager();
        break;
      }
      case "software_disconnected": {
        if (Array.isArray(ev.softwares)) {
          STATE.softwares = ev.softwares;
        }
        renderLeftSidebar();
        renderButlerHeaderSelectors();
        if (STATE.view === "group" && STATE.activeGroupId) renderGroupHeader();
        if (STATE.view === "settings") renderSoftwareManager();
        toast(ev.summary || "有已连接软件已掉线，请前往软件管理检查并重新连接", 6000);
        break;
      }
      case "models_discovered": {
        STATE.hasNewModelAlert = true;
        renderLeftSidebar();
        toast(`发现上游新增可用模型：${ev.summary || "已自动加入可选列表"}`, 4800);
        break;
      }
      case "system_notif": {
        toast(`${ev.title}：${ev.body}`);
        break;
      }
      case "queue_long_wait": {
        if (STATE.activeGroupId === ev.group_id) {
          toast("⏰ 有排队消息等待超过 10 分钟，可在消息下方改为立即打断或改发给别人");
          renderGroupChat(false);
        }
        break;
      }
    }
  }

  // -------------------- Master Render & Navigation --------------------
  function resetCrossGroupTransientUi() {
    STATE.activeFilePath = "";
    STATE.activeFileData = null;
    STATE.activeWikiRelPath = "";
    STATE.wikiEditing = false;
    STATE.mdEditing = false;
    STATE.mdEditDraft = "";
    STATE.mdEditBaseContent = "";
    STATE.mdEditBaseNormalized = "";
    STATE.mdEditBaseSha = "";
    STATE.mdEditSurface = "visual";
    STATE.mdExternalUpdated = false;
    STATE.fileViewerMode = "read";
    STATE.fileSourceMode = "group";
    STATE.rightGroupTab = "plan";
    STATE.planSideFilter = "active";
    if (STATE.sideExpandedSubIds && typeof STATE.sideExpandedSubIds.clear === "function") {
      STATE.sideExpandedSubIds.clear();
    }
    if (Array.isArray(STATE.attachedFiles)) STATE.attachedFiles = [];
    if (STATE.selectedForwardTargets && typeof STATE.selectedForwardTargets.clear === "function") {
      STATE.selectedForwardTargets.clear();
    }
    const fQuote = $("#floating-quote-btn");
    if (fQuote) fQuote.hidden = true;
    const wideDlg = $("#wide-doc-dialog");
    if (wideDlg && wideDlg.open) closeModal("wide-doc-dialog");
    const cPop = $("#inline-comment-popover");
    if (cPop && cPop.hidePopover) {
      try {
        cPop.hidePopover();
      } catch (_e) {}
    }
    $$('#right-group-pane [role="tab"]').forEach((t) => {
      const active = t.dataset.rtab === "plan";
      t.classList.toggle("active", active);
      t.setAttribute("aria-selected", active ? "true" : "false");
    });
    if ($("#rtab-plan")) $("#rtab-plan").hidden = false;
    if ($("#rtab-files")) $("#rtab-files").hidden = true;
    if ($("#rtab-gsettings")) $("#rtab-gsettings").hidden = true;
    renderComposerPreviewBar();
    renderFileViewerPane();
  }

  function switchSettingsSection(secName) {
    const validSecs = ["models", "agents", "skills", "tools", "memory", "notifications", "system"];
    const clean = validSecs.includes(secName) ? secName : "models";
    if (clean !== "tools") {
      window.UniTableWorkbench?.stopWechatQrPolling?.();
    }
    STATE.activeSettingsSection = clean;
    $$("#settings-stage .settings-nav-btn").forEach((b) => {
      const isCur = b.dataset.setsec === clean;
      b.classList.toggle("active", isCur);
      if (isCur) b.setAttribute("aria-current", "page");
      else b.removeAttribute("aria-current");
    });
    validSecs.forEach((k) => {
      const el = $(`#setsec-${k}`);
      if (el) el.hidden = k !== clean;
    });
    if (clean === "models") {
      renderSoftwareManager();
    } else if (clean === "agents") {
      renderTemplatesModal();
    } else if (clean === "skills") {
      window.UniTableWorkbench?.renderAssetsTabs?.();
    } else if (clean === "tools") {
      window.UniTableWorkbench?.renderToolsCenter();
    } else if (clean === "memory") {
      if (!STATE.preferences) {
        api("/api/preferences")
          .then((r) => {
            STATE.preferences = r.preferences;
            STATE.preferenceVersions = r.versions || [];
            if (r.dream_settings) STATE.dreamSettings = r.dream_settings;
            renderPreferencesModal();
          })
          .catch(() => {});
      } else {
        renderPreferencesModal();
      }
    } else if (clean === "notifications") {
      renderUserCommSettings();
    } else if (clean === "system") {
      renderGlobalSettingsModal().catch(() => {});
    }
    const sc = $("#settings-content-scroll");
    if (sc) sc.scrollTop = 0;
  }

  async function openSettingsCenter(section = "models", opts = {}) {
    if (STATE.view !== "settings") {
      const curScope = STATE.view === "butler" ? "butler" : "group";
      const curSc = getScrollElForScope(curScope);
      STATE.prevMainView = {
        view: STATE.view || "butler",
        groupId: STATE.activeGroupId || "",
        scrollTop: curSc ? curSc.scrollTop : 0,
        wasFollowing: CHAT_SCROLL.isFollowing(curScope),
      };
    }
    STATE.view = "settings";
    STATE.hasNewModelAlert = false;
    if (opts.swId) {
      STATE.selectedSwMgrId = opts.swId;
    } else if (!STATE.selectedSwMgrId) {
      const firstConn = STATE.softwares.find((s) => s.status === "connected") || STATE.softwares[0];
      STATE.selectedSwMgrId = firstConn ? firstConn.id : "";
    }
    if (opts.openManualAdd && $("#swmgr-manual-form")) {
      $("#swmgr-manual-form").hidden = false;
    }
    renderAll();
    switchSettingsSection(section);
    // Lazy-load ONLY the currently opened section's backend data instead of firing all 6 APIs upfront!
    if (section === "memory") {
      await api("/api/preferences")
        .then((r) => {
          STATE.preferences = r.preferences;
          STATE.preferenceVersions = r.versions || [];
          if (r.dream_settings) STATE.dreamSettings = r.dream_settings;
          renderPreferencesModal();
        })
        .catch(() => {});
    } else if (section === "tools") {
      await api("/api/tools/catalog")
        .then((r) => {
          if (r.tools_catalog) STATE.toolsCatalog = r.tools_catalog;
          if (r.wechat_openclaw) STATE.wechatOpenclaw = r.wechat_openclaw;
          window.UniTableWorkbench?.renderToolsCenter();
        })
        .catch(() => {});
    } else if (section === "notifications") {
      await api("/api/user-comm/settings")
        .then((r) => {
          if (r.user_comm) STATE.userComm = r.user_comm;
          if (STATE.activeSettingsSection === "notifications") renderUserCommSettings();
        })
        .catch(() => {});
    } else if (section === "system") {
      await renderGlobalSettingsModal().catch(() => {});
    }
    if (opts.subtab) {
      if (section === "tools") {
        $(`#tooltab-btn-${opts.subtab}`)?.click();
      } else if (section === "system") {
        $(`#setsec-system [data-settab="${opts.subtab}"]`)?.click();
      } else if (section === "models") {
        $(`#models-subtab-bar [data-models-subtab="${opts.subtab}"]`)?.click();
      }
    }
    if (opts.highlightSelector) {
      setTimeout(() => {
        const targetEl = $(opts.highlightSelector);
        if (targetEl) {
          targetEl.scrollIntoView({ behavior: "smooth", block: "center" });
          targetEl.classList.remove("settings-spotlight-pulse");
          void targetEl.offsetWidth;
          targetEl.classList.add("settings-spotlight-pulse");
          setTimeout(() => targetEl.classList.remove("settings-spotlight-pulse"), 2800);
        }
      }, 120);
    }
    window.UniTableI18n?.scheduleApplyDom();
  }

  function openButlerFromWorkflow() {
    STATE.view = "butler";
    renderAll();
    CHAT_SCROLL.engage("butler");
  }

  function syncRightSidebarButtons() {
    const isOpen = !STATE.rightCollapsed;
    ["#btn-toggle-right-group", "#btn-toggle-right-butler"].forEach((sel) => {
      const b = $(sel);
      if (!b) return;
      b.classList.toggle("is-active", isOpen);
      b.setAttribute("aria-pressed", isOpen ? "true" : "false");
      const tip = isOpen ? "收起右侧栏" : "展开右侧栏";
      b.title = tip;
      b.setAttribute("data-tip", tip);
    });
  }

  async function closeSettingsCenter() {
    if (STATE.view !== "settings") return;
    window.UniTableWorkbench?.stopWechatQrPolling?.();
    if (STATE.dirtyForms.swModels) {
      const ok = await guardUnsavedFormBeforeLeave("swModels", async () => {
        $("#swmgr-right-detail .sw-save-models")?.click();
      });
      if (!ok) return;
    }
    if (STATE.dirtyForms.prefs) {
      const ok = await guardUnsavedFormBeforeLeave("prefs", async () => {
        $("#prefs-body .pf-save")?.click();
      });
      if (!ok) return;
    }
    const prev = STATE.prevMainView || { view: "butler", groupId: "", scrollTop: 0, wasFollowing: true };
    if (prev.view === "group" && prev.groupId && STATE.groups.some((g) => g.id === prev.groupId)) {
      STATE.view = "group";
      STATE.activeGroupId = prev.groupId;
      renderAll();
      CHAT_SCROLL.restorePosition("group", {
        scrollTop: prev.scrollTop || 0,
        wasFollowing: prev.wasFollowing !== false,
      });
    } else {
      STATE.view = "butler";
      renderAll();
      CHAT_SCROLL.restorePosition("butler", {
        scrollTop: prev.scrollTop || 0,
        wasFollowing: prev.wasFollowing !== false,
      });
    }
  }

  function renderAll() {
    renderLeftSidebar();
    renderButlerHeaderSelectors();
    const isSettings = STATE.view === "settings";
    $("#app-shell").classList.toggle("in-settings", isSettings);
    const setStage = $("#settings-stage");
    if (setStage) setStage.hidden = !isSettings;

    if (isSettings) {
      $("#butler-stage").hidden = true;
      $("#group-stage").hidden = true;
      $("#right-butler-pane").hidden = true;
      $("#right-group-pane").hidden = true;
    } else if (STATE.view === "butler") {
      $("#butler-stage").hidden = false;
      $("#group-stage").hidden = true;
      $("#right-butler-pane").hidden = false;
      $("#right-group-pane").hidden = true;
      renderButlerChat(false);
      renderButlerRightPane();
    } else {
      $("#butler-stage").hidden = true;
      $("#group-stage").hidden = false;
      $("#right-butler-pane").hidden = true;
      $("#right-group-pane").hidden = false;
      applySafeRightWidth(STATE.settings.right_panel_width || 360);
      renderGroupHeader();
      renderGroupChat(false);
      renderGroupRightPane();
    }
    $("#app-shell").classList.toggle("right-collapsed", STATE.rightCollapsed);
    syncRightSidebarButtons();
    window.UniTableI18n?.scheduleApplyDom();
  }

  async function switchToButler() {
    if (STATE.view === "group") {
      if (!(await confirmLeaveMdEditorIfDirty())) return;
    }
    if (STATE.view === "group" && STATE.dirtyForms.gsettings) {
      const ok = await guardUnsavedFormBeforeLeave("gsettings", async () => {
        $("#btn-save-gsettings")?.click();
      });
      if (!ok) return;
    }
    resetCrossGroupTransientUi();
    hideStreamJumpPill("butler");
    STATE.view = "butler";
    STATE.pinnedWhileViewingId = "";
    renderAll();
    CHAT_SCROLL.engage("butler");
  }

  async function switchToGroup(gid) {
    if (STATE.view === "group" && STATE.activeGroupId !== gid) {
      if (!(await confirmLeaveMdEditorIfDirty())) return;
    }
    if (STATE.view === "group" && STATE.activeGroupId !== gid && STATE.dirtyForms.gsettings) {
      const ok = await guardUnsavedFormBeforeLeave("gsettings", async () => {
        $("#btn-save-gsettings")?.click();
      });
      if (!ok) return;
    }
    resetCrossGroupTransientUi();
    hideStreamJumpPill("group");
    STATE.view = "group";
    STATE.activeGroupId = gid;
    STATE.filterMode = "all";
    STATE.multiSelectMode = false;
    STATE.selectedForwardMsgNos.clear();
    STATE.quoteDraft = null;
    STATE.detectedLocalPathHints.group = [];
    STATE.editingQueueId = "";
    const g = STATE.groups.find((x) => x.id === gid);
    if (g && (g.dot_state === "need_me" || g.dot_state === "just_done")) {
      STATE.pinnedWhileViewingId = gid; // U-14: hold top position steady while viewing
    } else {
      STATE.pinnedWhileViewingId = "";
    }
    // Immediate <0.05s selection highlight before network round-trip (X-05)
    renderLeftSidebar();
    if (STATE.groupMessages[gid]) {
      renderAll();
    } else {
      renderAll();
      const chatBox = $("#group-chat-scroll");
      if (chatBox) {
        chatBox.innerHTML = `<div class="ui-state-box"><p>正在加载「${esc(g ? g.name : "协作组")}」的消息记录…</p></div>`;
      }
    }
    try {
      const data = await api(`/api/groups/${gid}`);
      const idx = STATE.groups.findIndex((x) => x.id === gid);
      if (idx >= 0) STATE.groups[idx] = data.group;
      STATE.groupMessages[gid] = data.messages || [];
      STATE.groupFiles[gid] = data.files || { folder_path: "", tree: [], group_files: [], lock: {} };
      renderAll();
      CHAT_SCROLL.engage("group");
    } catch (_err) {
      const chatBox = $("#group-chat-scroll");
      if (chatBox && STATE.activeGroupId === gid) {
        chatBox.innerHTML = `<div class="ui-state-box"><strong>加载协作组记录失败</strong><p>请检查本地服务状态后点击重试。</p><button type="button" class="primary-xs-btn js-grp-retry">重新加载</button></div>`;
        $(".js-grp-retry", chatBox)?.addEventListener("click", () => switchToGroup(gid));
      }
    }
  }

  function currentGroup() {
    return STATE.groups.find((g) => g.id === STATE.activeGroupId) || null;
  }

  function swById(swId) {
    return STATE.softwares.find((s) => s.id === swId) || null;
  }

  function isSoftwareDisconnectedAlert(s) {
    return Boolean(s && s.status !== "connected" && s.extra && s.extra.disconnected_alert);
  }

  function getDisconnectedSoftwares() {
    return (STATE.softwares || []).filter(isSoftwareDisconnectedAlert);
  }

  function softwareStatusRank(s) {
    const st = (s && s.status) || "";
    if (st === "connected") return 0;
    if (isSoftwareDisconnectedAlert(s)) return 0.5;
    if (st === "needs_login") return 1;
    if (st === "unavailable") return 2;
    if (st === "not_found") return 3;
    return 2;
  }

  function sortSoftwaresByConnection(list) {
    return (list || [])
      .map((item, idx) => ({ item, idx }))
      .sort((a, b) => softwareStatusRank(a.item) - softwareStatusRank(b.item) || a.idx - b.idx)
      .map((x) => x.item);
  }

  function getEffectiveButlerCardState(bmsg) {
    const card = bmsg && bmsg.card;
    if (!card || typeof card !== "object") {
      return { status: "", matchedGroupId: "", isPending: false };
    }
    const rawStatus = String(card.status || "");
    const rawMatchedGid = String(card.created_group_id || card.matched_group_id || "");
    if (rawStatus !== "pending") {
      return { status: rawStatus, matchedGroupId: rawMatchedGid, isPending: false };
    }
    const ck = String(card.card_kind || "");
    if (ck === "butler_group_card" || ck === "pref_confirm_card") {
      const list = STATE.butlerMessages || [];
      const curIdx = list.findIndex((x) => x && x.id === bmsg.id);
      let matchedByName = rawMatchedGid;
      if (ck === "butler_group_card" && !matchedByName) {
        const gname = String(card.group_name || "").trim();
        if (gname) {
          const matchedGrp = (STATE.groups || []).find((g) => String(g.name || "").trim() === gname);
          if (matchedGrp) matchedByName = matchedGrp.id;
        }
      }
      if (curIdx >= 0) {
        const hasNewerSameKind = list.slice(curIdx + 1).some((x) => x && x.card && x.card.card_kind === ck);
        if (hasNewerSameKind) {
          return { status: "superseded", matchedGroupId: matchedByName, isPending: false };
        }
        if (ck === "butler_group_card" && matchedByName && curIdx < list.length - 1) {
          return { status: "superseded", matchedGroupId: matchedByName, isPending: false };
        }
      }
    }
    return { status: "pending", matchedGroupId: rawMatchedGid, isPending: true };
  }

  // -------------------- Left 4-Zone Sidebar (U-14) --------------------
  function renderLeftSidebar() {
    // 1. Butler active state & pending red dot
    const butlerBtn = $("#btn-nav-butler");
    butlerBtn.classList.toggle("active", STATE.view === "butler");
    const pendingButler = STATE.butlerMessages.some((m) => getEffectiveButlerCardState(m).isPending);
    const pendingNotes = ((STATE.preferences && STATE.preferences.pending_notes) || []).length > 0;
    $("#butler-pending-dot").hidden = !(pendingButler || pendingNotes);

    // 2. Active & Archived groups
    const activeGroups = STATE.groups.filter((g) => !g.archived);
    const archivedGroups = STATE.groups.filter((g) => g.archived);
    $("#groups-count-label").textContent = `协作组 (${activeGroups.length})`;
    $("#archived-summary-label").textContent = `已归档 (${archivedGroups.length})`;
    $("#archived-groups-details").hidden = archivedGroups.length === 0;

    const sortChk = $("#chk-activity-top");
    const sortTop = STATE.settings.sort_activity_top !== false;
    if (sortChk && sortChk.checked !== sortTop) sortChk.checked = sortTop;
    const topTier = [];
    const normalTier = [];
    const baseSorted = [...activeGroups].sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0));

    for (const g of baseSorted) {
      const qualifies =
        sortTop &&
        (g.dot_state === "need_me" || g.dot_state === "just_done" || g.id === STATE.pinnedWhileViewingId);
      if (qualifies) topTier.push(g);
      else normalTier.push(g);
    }

    const listEl = $("#active-groups-list");
    listEl.innerHTML = "";
    if (topTier.length === 0 && normalTier.length === 0) {
      listEl.innerHTML = `<div class="ui-state-box" style="margin:6px 4px;padding:12px 10px"><strong>暂无协作组</strong><p>点上方「新建协作组」，或先在全局管家说说想法自动组队。</p></div>`;
    } else {
      topTier.forEach((g) => listEl.appendChild(buildGroupNavRow(g, true)));
      if (topTier.length > 0 && normalTier.length > 0) {
        const div = document.createElement("div");
        div.className = "top-pinned-divider";
        div.setAttribute("role", "presentation");
        div.title = "上方为新动态临时置顶协作组";
        listEl.appendChild(div);
      }
      normalTier.forEach((g) => listEl.appendChild(buildGroupNavRow(g, false)));
    }

    const archEl = $("#archived-groups-list");
    archEl.innerHTML = "";
    archivedGroups.forEach((g) => archEl.appendChild(buildGroupNavRow(g, false)));

    // 3. Bottom Settings entry active state & status dot (disconnected software, software warning or new model discovered)
    const disconnList = getDisconnectedSoftwares();
    const setBtn = $("#btn-open-settings");
    if (setBtn) {
      setBtn.classList.toggle("active", STATE.view === "settings");
      if (disconnList.length > 0) {
        const names = disconnList.map((s) => s.name).slice(0, 3).join("、");
        setBtn.setAttribute("data-tip", `有 ${disconnList.length} 款已连接软件已掉线（${names}），点击打开软件管理处理`);
      } else {
        setBtn.setAttribute("data-tip", "打开设置中心（模型与用量、Agents、Skills、偏好与语言 · Cmd/Ctrl + ,）");
      }
    }
    const setDot = $("#settings-nav-dot");
    if (setDot) {
      const hasConnSw = STATE.softwares.some((s) => s.status === "connected");
      setDot.hidden = !(disconnList.length > 0 || STATE.hasNewModelAlert || !hasConnSw);
      setDot.classList.toggle("is-alert", disconnList.length > 0);
    }
    const modelsDisconnBadge = $("#settings-models-disconnect-badge");
    if (modelsDisconnBadge) {
      if (disconnList.length > 0) {
        modelsDisconnBadge.textContent = `${disconnList.length} 掉线`;
        modelsDisconnBadge.hidden = false;
      } else {
        modelsDisconnBadge.textContent = "";
        modelsDisconnBadge.hidden = true;
      }
    }
  }

  function buildGroupNavRow(g, isPinnedTop) {
    const wrap = document.createElement("div");
    wrap.className = "group-nav-item-wrap";
    wrap.setAttribute("role", "listitem");

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `group-nav-row${STATE.view === "group" && STATE.activeGroupId === g.id ? " active" : ""}`;
    btn.draggable = !g.archived;
    btn.dataset.gid = g.id;
    const folderTail = String(g.folder_path || "").split("/").filter(Boolean).pop() || "";
    const lang = getUiLang();
    const updatedSec = getGroupLastUpdatedSec(g);
    const relTimeText = formatGroupRelTime(updatedSec, lang);
    const fullUpdatedLabel = formatGroupUpdatedLabel(updatedSec, lang);
    const updatedIso = updatedSec > 0 ? new Date(updatedSec * 1000).toISOString() : "";
    const agentCount = Array.isArray(g.members) ? g.members.length : 0;
    btn.setAttribute(
      "data-tip",
      folderTail
        ? `${g.name} · ${folderTail} · ${agentCount} Agent · ${fullUpdatedLabel}`
        : `${g.name} · ${agentCount} Agent · ${fullUpdatedLabel}`
    );
    btn.setAttribute("data-tip-group-id", g.id);
    btn.setAttribute("data-tip-delay", "550");
    btn.setAttribute("data-tip-side", "right");
    const dotState = g.dot_state || "idle";
    const unreadNum = Number(g.unread_count || 0);
    const unreadBadge =
      unreadNum > 0 && STATE.activeGroupId !== g.id
        ? `<span class="group-nav-unread">${unreadNum > 99 ? "99+" : unreadNum}</span>`
        : "";
    const timeHtml = relTimeText
      ? `<time class="group-nav-time" data-ts="${updatedSec}" data-no-i18n="1" datetime="${esc(updatedIso)}" aria-label="${esc(fullUpdatedLabel)}">${esc(relTimeText)}</time>`
      : "";
    const trailingHtml =
      timeHtml || unreadBadge
        ? `<span class="group-nav-trailing">${timeHtml}${unreadBadge}</span>`
        : "";
    btn.innerHTML = `
      ${!g.archived ? `<span class="group-drag-grip" aria-hidden="true"></span>` : ""}
      <span class="status-dot ${esc(dotState)}"></span>
      <span class="group-nav-info">
        <div class="group-nav-name">${isPinnedTop ? "⬆ " : ""}${esc(g.name)}</div>
        <div class="group-nav-sub">${esc(g.short_subtitle || g.status_text || "等待开工")}</div>
      </span>
      ${trailingHtml}
    `;
    btn.addEventListener("click", () => switchToGroup(g.id));
    btn.addEventListener("dragstart", (e) => {
      e.dataTransfer.setData("text/plain", g.id);
      e.dataTransfer.effectAllowed = "move";
      wrap.classList.add("is-dragging");
    });
    btn.addEventListener("dragend", () => {
      wrap.classList.remove("is-dragging");
      $$(".group-nav-item-wrap.is-drop-before, .group-nav-item-wrap.is-drop-after").forEach((el) => {
        el.classList.remove("is-drop-before", "is-drop-after");
      });
    });
    btn.addEventListener("dragover", (e) => {
      if (g.archived) return;
      e.preventDefault();
      const rect = wrap.getBoundingClientRect();
      const isAfter = e.clientY > rect.top + rect.height / 2;
      wrap.classList.toggle("is-drop-before", !isAfter);
      wrap.classList.toggle("is-drop-after", isAfter);
    });
    btn.addEventListener("dragleave", () => {
      wrap.classList.remove("is-drop-before", "is-drop-after");
    });
    btn.addEventListener("drop", async (e) => {
      e.preventDefault();
      const placeAfter = wrap.classList.contains("is-drop-after");
      wrap.classList.remove("is-drop-before", "is-drop-after");
      const fromId = e.dataTransfer.getData("text/plain");
      if (!fromId || fromId === g.id) return;
      const ids = STATE.groups.filter((x) => !x.archived).map((x) => x.id);
      const fromIdx = ids.indexOf(fromId);
      if (fromIdx < 0) return;
      ids.splice(fromIdx, 1);
      let toIdx = ids.indexOf(g.id);
      if (toIdx < 0) return;
      if (placeAfter) toIdx += 1;
      ids.splice(toIdx, 0, fromId);
      ids.forEach((id, i) => {
        const item = STATE.groups.find((x) => x.id === id);
        if (item) item.sort_order = i + 1;
      });
      renderLeftSidebar();
      await api("/api/groups/reorder", { method: "POST", body: { ordered_ids: ids } });
    });

    const safeId = String(g.id).replace(/[^a-zA-Z0-9_-]/g, "_");
    const popId = `grp-act-${safeId}`;
    const anchorName = `--grp-more-${safeId}`;

    const moreBtn = document.createElement("button");
    moreBtn.type = "button";
    moreBtn.className = "group-row-more-btn";
    moreBtn.setAttribute("popovertarget", popId);
    moreBtn.setAttribute("aria-label", `更多操作：${g.name}`);
    moreBtn.title = "归档或删除此协作组";
    moreBtn.style.setProperty("anchor-name", anchorName);
    moreBtn.textContent = "···";

    const pop = document.createElement("div");
    pop.id = popId;
    pop.setAttribute("popover", "auto");
    pop.className = "anchored-popover group-row-popover";
    pop.style.setProperty("position-anchor", anchorName);
    pop.innerHTML = `
      <button type="button" class="filter-opt grp-pop-arch">${g.archived ? "恢复到活动列表" : "归档协作组"}</button>
      <button type="button" class="filter-opt popover-danger-opt grp-pop-del">删除协作组…</button>
    `;

    // Viewport-aware fallback positioning when CSS Anchor Positioning is unavailable
    pop.addEventListener("beforetoggle", (ev) => {
      if (ev.newState !== "open") return;
      if (typeof CSS !== "undefined" && CSS.supports && CSS.supports("position-area: block-end")) return;
      const rect = moreBtn.getBoundingClientRect();
      pop.style.margin = "0";
      pop.style.left = `${Math.max(8, Math.min(window.innerWidth - 176, rect.right - 156))}px`;
      const preferTop = rect.bottom + 92 > window.innerHeight ? Math.max(8, rect.top - 86) : rect.bottom + 4;
      pop.style.top = `${preferTop}px`;
    });

    $(".grp-pop-arch", pop).addEventListener("click", async () => {
      if (pop.hidePopover) pop.hidePopover();
      const nextArch = !g.archived;
      await api(`/api/groups/${g.id}`, { method: "PATCH", body: { archived: nextArch, _notify_change: false } });
      toast(nextArch ? `已归档「${g.name}」（可在下方已归档区随时翻阅或恢复）` : `已将「${g.name}」恢复到活动协作组`);
    });

    $(".grp-pop-del", pop).addEventListener("click", () => {
      if (pop.hidePopover) pop.hidePopover();
      openDeleteGroupModal(g.id);
    });

    wrap.append(btn, moreBtn, pop);
    return wrap;
  }

  function openDeleteGroupModal(gid) {
    const g = STATE.groups.find((x) => x.id === gid);
    if (!g) return;
    STATE.pendingDeleteGroupId = g.id;
    $("#del-grp-title").textContent = `删除协作组「${g.name}」`;
    $("#del-grp-desc").textContent =
      "删除后，本协作组的所有聊天消息、成员配置、任务规划与独立工作副本将一并清除，无法撤回。";
    $("#del-grp-folder-txt").textContent = g.folder_path || "（未绑定文件夹）";
    const chk = $("#chk-del-grp-folder");
    chk.checked = true;
    const hint = $("#del-grp-folder-hint");
    if (g.is_default_folder !== false) {
      hint.textContent = "该目录为建群时自动创建的项目文件夹，保持勾选将把对应文件夹及内部全部文件一并删除。";
    } else {
      hint.textContent = "注意：该目录为你指定的本地项目目录，保持勾选将删除该文件夹及内部全部内容；若只想删群保留本地代码，请取消勾选。";
    }
    openModal("delete-group-dialog");
  }

  async function executeConfirmedDeleteGroup() {
    const gid = STATE.pendingDeleteGroupId;
    if (!gid) return;
    const g = STATE.groups.find((x) => x.id === gid);
    const gName = (g && g.name) || "协作组";
    const deleteFolder = Boolean($("#chk-del-grp-folder")?.checked);
    const btn = $("#btn-confirm-delete-group");
    if (btn && btn.disabled) return;
    if (btn) btn.disabled = true;
    try {
      const res = await api(`/api/groups/${gid}/delete`, {
        method: "POST",
        body: { delete_folder: deleteFolder },
      });
      STATE.pendingDeleteGroupId = "";
      closeModal("delete-group-dialog");
      if (Array.isArray(res.groups)) STATE.groups = res.groups;
      else STATE.groups = STATE.groups.filter((x) => x.id !== gid);
      if (Array.isArray(res.butler_messages)) STATE.butlerMessages = res.butler_messages;
      delete STATE.groupMessages[gid];
      delete STATE.groupFiles[gid];
      if (STATE.view === "group" && STATE.activeGroupId === gid) {
        const nextG = STATE.groups.find((x) => !x.archived);
        if (nextG) await switchToGroup(nextG.id);
        else {
          STATE.activeGroupId = "";
          await switchToButler();
        }
      } else {
        renderAll();
      }
      const wsClean = res.workspace_cleanup || {};
      if (deleteFolder && wsClean.protected_skipped) {
        toast(`已删除协作组「${gName}」（所绑目录属于系统受保护根目录，已自动保留本地文件夹）`, 4500);
      } else if (deleteFolder && wsClean.deleted_main_folder) {
        toast(`已彻底删除协作组「${gName}」及其项目文件夹内容`);
      } else {
        toast(`已删除协作组「${gName}」`);
      }
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  // -------------------- Global Butler View (S02 Ch 8, U-19) --------------------
  function renderButlerHeaderSelectors() {
    const swSel = $("#sel-butler-sw");
    const mSel = $("#sel-butler-model");
    const conn = STATE.softwares.filter((s) => s.status === "connected");
    swSel.innerHTML = "";
    if (conn.length === 0) {
      swSel.innerHTML = `<option value="">暂无已连接软件</option>`;
      mSel.innerHTML = `<option value="">请先连接软件</option>`;
      return;
    }
    const curSwId = conn.some((s) => s.id === STATE.settings.butler_sw_id)
      ? STATE.settings.butler_sw_id
      : conn[0].id;
    conn.forEach((s) => {
      const opt = document.createElement("option");
      opt.value = s.id;
      opt.textContent = s.name;
      if (s.id === curSwId) opt.selected = true;
      swSel.appendChild(opt);
    });
    const sw = conn.find((s) => s.id === curSwId) || conn[0];
    const models = (sw.enabled_models && sw.enabled_models.length ? sw.enabled_models : sw.models) || [];
    const curModel = models.includes(STATE.settings.butler_model) ? STATE.settings.butler_model : sw.default_model;
    mSel.innerHTML = "";
    models.forEach((m) => {
      const opt = document.createElement("option");
      opt.value = m;
      opt.textContent = formatModelShortLabel(m);
      if (m === curModel) opt.selected = true;
      mSel.appendChild(opt);
    });
  }

  function renderButlerChat(scrollBottom, scrollOpts = {}) {
    const box = $("#butler-chat-scroll");
    const scrollSnap = CHAT_SCROLL.beforeRebuild("butler");
    box.innerHTML = "";
    const lastButlerMsg = [...STATE.butlerMessages].reverse().find((x) => x.sender === "butler");
    STATE.butlerMessages.forEach((m) => {
      const isMine = m.sender === "user";
      const row = document.createElement("div");
      row.id = `butler-msg-${m.id}`;
      row.className = `msg-row ${isMine ? "mine" : "agent"}`;
      const avatarTxt = isMine ? "我" : "管";
      const cleanModel = formatModelShortLabel(m.model_label || "");
      const meta = m.exec_meta || null;
      const rawTxt = m.text || "";
      const isLatestButler = Boolean(lastButlerMsg && lastButlerMsg.id === m.id);
      const isActuallyRunning = Boolean(
        !isMine &&
          !m.interrupted &&
          !m.card &&
          ((meta && meta.active) ||
            (STATE.butlerRunning && isLatestButler && !rawTxt) ||
            rawTxt === "正在思考…")
      );
      const displayTxt = rawTxt === "正在思考…" && isActuallyRunning ? "" : rawTxt;

      row.innerHTML = `
        <div class="msg-avatar-slot">${renderBrandAvatarHtml({
          swId: isMine ? "" : "butler",
          isMine,
          fallbackText: avatarTxt,
          size: "md",
          title: isMine ? "" : "全局管家",
        })}</div>
        <div class="msg-col">
          ${
            isMine
              ? ""
              : `<div class="agent-head-line">
                  <span>
                    <strong class="agent-name-strong">全局管家</strong>
                    <span class="role-pill">组队与偏好顾问</span>
                    ${m.interrupted ? `<span class="verify-badge-warn" style="margin-left:4px">已停止</span>` : ""}
                  </span>
                  <span class="agent-meta-muted">${esc(cleanModel)}${cleanModel ? " · " : ""}${esc(m.time_str || "")}</span>
                </div>`
          }
          <div class="msg-bubble"></div>
          <div class="bmsg-atts-slot"></div>
          <div class="bcard-slot"></div>
        </div>
      `;

      const bubble = $(".msg-bubble", row);
      if (isActuallyRunning) {
        bubble.appendChild(
          buildLiveExecBoxNode(m, {
            defaultPhase: "已送达本机软件，等待全局管家回复…",
            onStop: async () => {
              const res = await api("/api/butler/interrupt", { method: "POST" });
              if (res) {
                STATE.butlerRunning = Boolean(res.running);
                if (Array.isArray(res.queue)) STATE.butlerQueue = res.queue;
              }
              updateButlerComposerButtons();
              toast("已停止全局管家当前回复");
            },
            onResetRetry: async () => {
              await api(`/api/butler/messages/${encodeURIComponent(m.id)}/retry`, {
                method: "POST",
                body: { reset_session: true },
              });
              toast("已重置全局管家底层连接并重新发起回复");
            },
          })
        );
      }

      if (!isMine) {
        bubble.appendChild(buildProcessStripNode(m, isActuallyRunning));
      }

      const txtNode = document.createElement("div");
      txtNode.dataset.bmsgText = m.id;
      if (displayTxt) {
        txtNode.innerHTML = fmtMd(displayTxt);
      } else if (!isMine && !isActuallyRunning && !m.card) {
        txtNode.innerHTML = `<span class="agent-meta-muted">（上次执行中断未完成，未生成回复正文）</span>`;
      }
      bubble.appendChild(txtNode);

      const alreadyRetried = Boolean(meta && meta.retried);
      if (!isMine && !isActuallyRunning && !alreadyRetried && (m.interrupted || (!displayTxt && !m.card))) {
        bubble.appendChild(
          buildInterruptedRetryBarNode(m, {
            onRetry: async () => {
              await api(`/api/butler/messages/${encodeURIComponent(m.id)}/retry`, {
                method: "POST",
                body: { reset_session: false },
              });
              toast("已让全局管家重新执行本轮回复");
            },
            onResetRetry: async () => {
              await api(`/api/butler/messages/${encodeURIComponent(m.id)}/retry`, {
                method: "POST",
                body: { reset_session: true },
              });
              toast("已重置全局管家连接并重新发起回复");
            },
          })
        );
      }

      if (Array.isArray(m.files) && m.files.length > 0) {
        const attSlot = $(".bmsg-atts-slot", row);
        const attRow = document.createElement("div");
        attRow.className = "msg-user-atts";
        m.files.forEach((fp) => {
          const clean = String(fp || "").trim();
          if (!clean) return;
          if (isImageFilePath(clean)) {
            const img = document.createElement("img");
            img.className = "msg-img-thumb";
            const src = rawFileUrlFor(clean, "butler");
            img.src = src;
            img.alt = clean.split("/").pop() || clean;
            img.addEventListener("click", () => openImageLightbox(src, clean.split("/").pop() || clean));
            attRow.appendChild(img);
          } else {
            const sp = document.createElement("span");
            sp.className = "file-chip-btn icon-start";
            sp.textContent = clean.split("/").pop() || clean;
            attRow.appendChild(sp);
          }
        });
        attSlot.appendChild(attRow);
      }
      if (m.card) {
        const slot = $(".bcard-slot", row);
        slot.appendChild(renderButlerCard(m));
      }
      box.appendChild(row);
    });
    renderButlerQueueDock();
    updateButlerComposerButtons();
    window.UniTableWorkbench?.renderButlerNeedsMeAndChoice?.();
    CHAT_SCROLL.afterRebuild("butler", scrollSnap, {
      forceBottom: Boolean(scrollBottom),
      isFullReply: Boolean(scrollOpts && scrollOpts.isFullReply),
      isStream: Boolean(scrollOpts && scrollOpts.isStream),
    });
  }

  function buildCollapsedCardBar(cardUid, summaryText, statusKind, extraBtnDef, onRerender) {
    const bar = document.createElement("div");
    bar.className = statusKind === "docked_pending" ? "card-collapsed-bar is-docked-pending" : "card-collapsed-bar";
    const badgeCls =
      statusKind === "docked_pending"
        ? "docked-choice-badge"
        : statusKind === "cancelled" || statusKind === "group_deleted" || statusKind === "superseded"
        ? "agent-meta-muted"
        : "verify-badge-ok";
    const badgeTxt =
      statusKind === "docked_pending"
        ? "底部面板待选择"
        : statusKind === "cancelled"
        ? "已取消"
        : statusKind === "superseded"
        ? "已替代"
        : statusKind === "group_deleted"
        ? "群组已删"
        : statusKind === "auto_confirmed" || statusKind === "auto_decided"
        ? "✓ 自动推进"
        : "✓ 已确认";
    bar.innerHTML = `
      <div class="card-collapsed-left">
        <span class="${badgeCls}">${badgeTxt}</span>
        <span title="${esc(summaryText)}">${esc(summaryText)}</span>
      </div>
      <div class="inline-btns"></div>
    `;
    const btns = $(".inline-btns", bar);
    if (extraBtnDef && extraBtnDef.label && extraBtnDef.onClick) {
      const eb = document.createElement("button");
      eb.type = "button";
      eb.className = extraBtnDef.cls || "ghost-xs-btn";
      eb.textContent = extraBtnDef.label;
      eb.addEventListener("click", extraBtnDef.onClick);
      btns.appendChild(eb);
    }
    const tog = document.createElement("button");
    tog.type = "button";
    tog.className = "ghost-xs-btn";
    tog.textContent = "查看详情 ▾";
    tog.addEventListener("click", () => {
      STATE.expandedCardIds.add(cardUid);
      onRerender();
    });
    btns.appendChild(tog);
    return bar;
  }

  function appendCollapseDetailTrigger(wrap, cardUid, onRerender) {
    const foldBack = document.createElement("button");
    foldBack.type = "button";
    foldBack.className = "ghost-xs-btn";
    foldBack.style.alignSelf = "flex-end";
    foldBack.textContent = "收起卡片详情 ▴";
    foldBack.addEventListener("click", () => {
      STATE.expandedCardIds.delete(cardUid);
      onRerender();
    });
    wrap.prepend(foldBack);
  }

  function renderUniversalWidgetCard(cardUid, c, isReadonly, onSubmit, onRerender, onOpenRelPath, ctxMeta = null) {
    const isPending = c.status === "pending" && !isReadonly;
    const keepAlwaysOpen =
      c.card_kind === "sandbox_preview" ||
      c.card_kind === "snapshot_card" ||
      (c.card_kind === "data_view_card" && !c.selectable);
    const activeDockedUid =
      isPending && ctxMeta && window.UniTableWorkbench?.getActiveDockedChoiceUid
        ? window.UniTableWorkbench.getActiveDockedChoiceUid(ctxMeta.scope || "group", ctxMeta.groupId || "")
        : "";
    if (isPending && activeDockedUid === cardUid && !STATE.expandedCardIds.has(cardUid)) {
      const dockSum = c.title || c.question || "方案待你在底部面板选择";
      return buildCollapsedCardBar(cardUid, dockSum, "docked_pending", null, onRerender);
    }
    if (!keepAlwaysOpen && c.status && c.status !== "pending" && !STATE.expandedCardIds.has(cardUid)) {
      const statusLabel = c.status === "cancelled" ? "已跳过" : c.status === "draft_saved" ? "已存草稿" : "已处理";
      const sum = c.user_summary || `${c.title || c.question || "交互组件"}（${statusLabel}）`;
      return buildCollapsedCardBar(cardUid, sum, c.status, null, onRerender);
    }

    const wrap = document.createElement("div");
    wrap.className = "uni-card";
    if ((!keepAlwaysOpen && c.status && c.status !== "pending") || (isPending && activeDockedUid === cardUid)) {
      appendCollapseDetailTrigger(wrap, cardUid, onRerender);
    }

    if (c.card_kind === "choice_card") {
      const rawOpts = c.options || [];
      const isMulti = Boolean(c.multi);
      const allowOther = c.allow_other !== false;
      let opts = rawOpts.slice();
      let otherLabel = String(c.other_label || "").trim();
      let otherSummary = String(c.other_summary || "").trim();
      if (allowOther && opts.length >= 2) {
        const tail = opts[opts.length - 1];
        const tailHay = `${tail.label || ""} ${tail.summary || ""}`;
        if (/(?:请在下方|在下方补充|自定义方向|自定义方案|其他想法|其他方向|按我自己的.*?(?:构思|想法|方向|补充)|custom|specify below|other direction)/i.test(tailHay)) {
          if (!otherLabel) otherLabel = String(tail.label || "").replace(/[（(]\s*(?:请)?在下方(?:补充|填写|输入).*?[）)]/g, "").trim();
          if (!otherSummary) otherSummary = String(tail.summary || "").trim();
          opts = opts.slice(0, -1);
        }
      }
      const prevSub = c.submission || {};
      const defaultSelected = prevSub.selected_ids
        ? new Set(prevSub.selected_ids.map((x) => (String(x) === "自定义方案" ? "__other__" : String(x))))
        : new Set([String((opts.find((o) => o.recommended) || opts[0] || {}).id || "")].filter(Boolean));
      let otherNoteVal = String(prevSub.note || "");
      wrap.innerHTML = `
        <span class="debug-card-tag">组件1：${isMulti ? "多选" : "单选"}确认卡</span>
        <strong class="card-head-title">${esc(c.title || "请选择方案")}</strong>
        ${c.prompt ? `<div class="mcard-meta">${esc(c.prompt)}</div>` : ""}
        <div class="choice-options-stack cw-opts"></div>
        <div class="inline-btns cw-actions"></div>
      `;
      const optBox = $(".cw-opts", wrap);
      const syncInlineSelection = () => {
        $$(".choice-opt-card", optBox).forEach((el) => {
          const oid = el.dataset.optId;
          const sel = defaultSelected.has(oid);
          el.classList.toggle("selected", sel);
          el.setAttribute("aria-pressed", sel ? "true" : "false");
          const inp = el.querySelector('input[type="radio"], input[type="checkbox"]');
          if (inp) inp.checked = sel;
        });
      };
      opts.forEach((o) => {
        const oid = String(o.id);
        const sel = defaultSelected.has(oid);
        const btn = document.createElement("button");
        btn.type = "button";
        btn.dataset.optId = oid;
        btn.className = `choice-opt-card${sel ? " selected" : ""}`;
        btn.disabled = !isPending;
        btn.setAttribute("aria-pressed", sel ? "true" : "false");
        btn.innerHTML = `
          <input type="${isMulti ? "checkbox" : "radio"}" ${sel ? "checked" : ""} tabindex="-1" aria-hidden="true" style="margin-top:3px;pointer-events:none">
          <div class="choice-opt-body">
            <div><strong>${esc(o.label || oid)}</strong>${o.recommended ? ` <span class="role-pill">推荐</span>` : ""}</div>
            ${o.summary ? `<div class="mcard-meta" style="color:var(--text-secondary)">${esc(o.summary)}</div>` : ""}
            ${
              o.pros || o.cons
                ? `<div class="choice-opt-meta">${o.pros ? `<span>优点：${esc(o.pros)}</span>` : ""}${o.cons ? `<span>注意：${esc(o.cons)}</span>` : ""}</div>`
                : ""
            }
          </div>
        `;
        btn.addEventListener("click", () => {
          if (!isPending) return;
          if (isMulti) {
            if (defaultSelected.has(oid)) defaultSelected.delete(oid);
            else defaultSelected.add(oid);
          } else {
            defaultSelected.clear();
            defaultSelected.add(oid);
          }
          syncInlineSelection();
        });
        optBox.appendChild(btn);
      });
      let cwNoteInput = null;
      if (allowOther && isPending) {
        const otherWrap = document.createElement("div");
        otherWrap.dataset.optId = "__other__";
        otherWrap.className = `choice-opt-card${defaultSelected.has("__other__") ? " selected" : ""}`;
        otherWrap.setAttribute("aria-pressed", defaultSelected.has("__other__") ? "true" : "false");
        otherWrap.innerHTML = `
          <input type="${isMulti ? "checkbox" : "radio"}" ${defaultSelected.has("__other__") ? "checked" : ""} tabindex="-1" aria-hidden="true" style="margin-top:3px;pointer-events:none">
          <div class="choice-opt-body" style="flex:1;min-width:0">
            <div><strong>${esc(otherLabel || "按我自己的方向")}</strong></div>
            ${otherSummary ? `<div class="mcard-meta" style="color:var(--text-secondary)">${esc(otherSummary)}</div>` : ""}
            <input type="text" class="cw-note pill-input-sm" placeholder="请输入你觉得需要做的方向或具体想法…" value="${esc(otherNoteVal)}" style="width:100%;margin-top:6px">
          </div>
        `;
        cwNoteInput = $(".cw-note", otherWrap);
        const activateInlineOther = () => {
          if (!isMulti) defaultSelected.clear();
          defaultSelected.add("__other__");
          syncInlineSelection();
        };
        otherWrap.addEventListener("click", (ev) => {
          activateInlineOther();
          if (ev.target !== cwNoteInput) cwNoteInput.focus();
        });
        cwNoteInput.addEventListener("mousedown", activateInlineOther);
        cwNoteInput.addEventListener("focus", activateInlineOther);
        cwNoteInput.addEventListener("compositionstart", activateInlineOther);
        cwNoteInput.addEventListener("input", (ev) => {
          otherNoteVal = ev.target.value;
          activateInlineOther();
        });
        optBox.appendChild(otherWrap);
      }
      const actBox = $(".cw-actions", wrap);
      if (isPending) {
        const okB = document.createElement("button");
        okB.type = "button";
        okB.className = "primary-send-btn";
        okB.textContent = "确认选定并继续";
        okB.addEventListener("click", async () => {
          const otherSelected = defaultSelected.has("__other__");
          const chosenIds = Array.from(defaultSelected).filter((x) => x !== "__other__");
          const noteTxt = otherSelected && cwNoteInput ? cwNoteInput.value.trim() : "";
          if (otherSelected && !noteTxt && chosenIds.length === 0) {
            toast("请先填写你的自定义方向，或改选上方方案");
            if (cwNoteInput) cwNoteInput.focus();
            return;
          }
          if (!chosenIds.length && !noteTxt) {
            toast("请至少选择一项");
            return;
          }
          const primaryId = chosenIds[0] || "自定义方案";
          const allIds = chosenIds.length ? chosenIds : [primaryId];
          await runCardAction(actBox, okB, { busyText: "提交中…", doneText: "✓ 已选定" }, () =>
            onSubmit({
              card_kind: "choice_card",
              action: "confirm",
              selected_id: primaryId,
              selected_ids: allIds,
              note: noteTxt,
            })
          );
        });
        const cancelB = document.createElement("button");
        cancelB.type = "button";
        cancelB.className = "ghost-sm-btn";
        cancelB.textContent = "暂不决定";
        cancelB.addEventListener("click", () =>
          runCardAction(actBox, cancelB, { busyText: "跳过中…", doneText: "已跳过" }, () =>
            onSubmit({ card_kind: "choice_card", action: "cancel" })
          )
        );
        actBox.append(okB, cancelB);
      } else {
        actBox.innerHTML = renderCardResultBadgeHtml(c, "✓ 已处理", "已跳过");
      }
      return wrap;
    }

    if (c.card_kind === "form_card") {
      const fields = c.fields || [];
      const curVals = { ...((c.submission && c.submission.values) || {}) };
      fields.forEach((f) => {
        if (!(f.key in curVals)) curVals[f.key] = f.value;
      });
      wrap.innerHTML = `
        <span class="debug-card-tag">组件2：参数确认卡</span>
        <strong class="card-head-title">${esc(c.title || "参数与配置确认")}</strong>
        ${c.summary ? `<div class="mcard-meta">${esc(c.summary)}</div>` : ""}
        <div class="form-stack fw-fields"></div>
        <div class="inline-btns fw-actions"></div>
      `;
      const fBox = $(".fw-fields", wrap);
      fields.forEach((f) => {
        if (f.kind === "checkbox") {
          const lbl = document.createElement("label");
          lbl.className = "check-field compact-step-row";
          lbl.innerHTML = `<input type="checkbox" ${curVals[f.key] ? "checked" : ""} ${isPending ? "" : "disabled"}><span>${esc(f.label)}</span>`;
          $("input", lbl).addEventListener("change", (e) => (curVals[f.key] = e.target.checked));
          fBox.appendChild(lbl);
        } else if (f.kind === "select") {
          const lbl = document.createElement("label");
          lbl.className = "form-field";
          const optsHtml = (f.options || [])
            .map((op) => `<option value="${esc(op)}" ${String(curVals[f.key]) === String(op) ? "selected" : ""}>${esc(op)}</option>`)
            .join("");
          lbl.innerHTML = `<span>${esc(f.label)}</span><select class="pill-select" style="max-inline-size:100%" ${isPending ? "" : "disabled"}>${optsHtml}</select>`;
          $("select", lbl).addEventListener("change", (e) => (curVals[f.key] = e.target.value));
          fBox.appendChild(lbl);
        } else if (f.kind === "range") {
          const minV = f.min != null ? Number(f.min) : 0;
          const maxV = f.max != null ? Number(f.max) : 50;
          const stepV = f.step != null ? Number(f.step) : 1;
          const unitS = f.unit != null ? String(f.unit) : "%";
          const initV = curVals[f.key] != null ? Number(curVals[f.key]) : 15;
          curVals[f.key] = initV;
          const box = document.createElement("div");
          box.className = "sw-reserve-floor-row";
          box.innerHTML = `<div class="sw-metric-top"><span>${esc(f.label)}</span><strong class="fw-range-val">${initV}${esc(unitS)}</strong></div><input type="range" class="sw-reserve-slider" min="${minV}" max="${maxV}" step="${stepV}" value="${initV}" ${isPending ? "" : "disabled"}>`;
          const sl = $("input", box);
          const vEl = $(".fw-range-val", box);
          sl.addEventListener("input", (e) => {
            const nv = Number(e.target.value);
            curVals[f.key] = nv;
            if (vEl) vEl.textContent = `${nv}${unitS}`;
          });
          fBox.appendChild(box);
        } else if (f.kind === "textarea") {
          const lbl = document.createElement("label");
          lbl.className = "form-field";
          lbl.innerHTML = `<span>${esc(f.label)}</span><textarea rows="2" class="cmr-prompt-textarea" placeholder="${esc(f.placeholder || "")}" ${isPending ? "" : "disabled"}>${esc(curVals[f.key] ?? "")}</textarea>`;
          $("textarea", lbl).addEventListener("input", (e) => (curVals[f.key] = e.target.value));
          fBox.appendChild(lbl);
        } else {
          const lbl = document.createElement("label");
          lbl.className = "form-field";
          lbl.innerHTML = `<span>${esc(f.label)}</span><input type="text" class="pill-input-sm" value="${esc(curVals[f.key] ?? "")}" placeholder="${esc(f.placeholder || "")}" ${isPending ? "" : "disabled"}>`;
          $("input", lbl).addEventListener("input", (e) => (curVals[f.key] = e.target.value));
          fBox.appendChild(lbl);
        }
      });
      const actBox = $(".fw-actions", wrap);
      if (isPending) {
        const okB = document.createElement("button");
        okB.type = "button";
        okB.className = "primary-send-btn";
        okB.textContent = c.confirm_label || "确认并继续";
        okB.addEventListener("click", () =>
          runCardAction(actBox, okB, { busyText: "提交中…", doneText: "✓ 已确认" }, () =>
            onSubmit({ card_kind: "form_card", action: "confirm", values: curVals })
          )
        );
        const cancelB = document.createElement("button");
        cancelB.type = "button";
        cancelB.className = "ghost-sm-btn";
        cancelB.textContent = "暂不执行";
        cancelB.addEventListener("click", () =>
          runCardAction(actBox, cancelB, { busyText: "取消中…", doneText: "已跳过" }, () =>
            onSubmit({ card_kind: "form_card", action: "cancel" })
          )
        );
        actBox.append(okB, cancelB);
      } else {
        actBox.innerHTML = renderCardResultBadgeHtml(c, "✓ 已确认参数", "已暂不执行");
      }
      return wrap;
    }

    if (c.card_kind === "checklist_card") {
      const items = c.items || [];
      const checkedSet = new Set(
        (c.submission && c.submission.checked_ids) || items.filter((it) => it.checked !== false).map((it) => String(it.id))
      );
      wrap.innerHTML = `
        <span class="debug-card-tag">组件3：可勾选核对清单</span>
        <strong class="card-head-title">${esc(c.title || "请勾选要执行的条目")}</strong>
        ${c.summary ? `<div class="mcard-meta">${esc(c.summary)}</div>` : ""}
        <div class="form-stack cl-items"></div>
        <div class="inline-btns cl-actions"></div>
      `;
      const iBox = $(".cl-items", wrap);
      items.forEach((it) => {
        const idStr = String(it.id);
        const row = document.createElement("label");
        row.className = "compact-step-row check-field";
        row.style.alignItems = "flex-start";
        row.innerHTML = `
          <input type="checkbox" ${checkedSet.has(idStr) ? "checked" : ""} ${isPending ? "" : "disabled"} style="margin-top:3px">
          <div>
            <div><strong>${esc(it.label)}</strong></div>
            ${it.detail ? `<div class="mcard-meta">${esc(it.detail)}</div>` : ""}
          </div>
        `;
        $("input", row).addEventListener("change", (e) => {
          if (e.target.checked) checkedSet.add(idStr);
          else checkedSet.delete(idStr);
        });
        iBox.appendChild(row);
      });
      const actBox = $(".cl-actions", wrap);
      if (isPending) {
        const okB = document.createElement("button");
        okB.type = "button";
        okB.className = "primary-send-btn";
        okB.textContent = c.confirm_label || "确认所选条目";
        okB.addEventListener("click", () =>
          runCardAction(actBox, okB, { busyText: "提交中…", doneText: "✓ 已确认" }, () =>
            onSubmit({ card_kind: "checklist_card", action: "confirm", checked_ids: Array.from(checkedSet) })
          )
        );
        const cancelB = document.createElement("button");
        cancelB.type = "button";
        cancelB.className = "ghost-sm-btn";
        cancelB.textContent = "暂不处理";
        cancelB.addEventListener("click", () =>
          runCardAction(actBox, cancelB, { busyText: "跳过中…", doneText: "已跳过" }, () =>
            onSubmit({ card_kind: "checklist_card", action: "cancel" })
          )
        );
        actBox.append(okB, cancelB);
      } else {
        actBox.innerHTML = renderCardResultBadgeHtml(c, "✓ 已处理清单", "已跳过");
      }
      return wrap;
    }

    if (c.card_kind === "matrix_card") {
      const cols = c.columns || [];
      const rows = c.rows || [];
      wrap.innerHTML = `
        <span class="debug-card-tag">组件4：多方案多维对比表</span>
        <strong class="card-head-title">${esc(c.title || "多方案对比")}</strong>
        <div class="md-table-wrap">
          <table class="compare-table">
            <thead>
              <tr>
                <th>对比维度</th>
                ${cols
                  .map(
                    (col) =>
                      `<th><strong>${esc(col.label)}</strong>${col.recommended ? ` <span class="role-pill">推荐</span>` : ""}${col.author ? `<br><span class="agent-meta-muted">${esc(col.author)}</span>` : ""}</th>`
                  )
                  .join("")}
              </tr>
            </thead>
            <tbody>
              ${rows
                .map(
                  (r) =>
                    `<tr><td><strong>${esc(r.dimension)}</strong></td>${cols
                      .map((col) => `<td>${esc((r.values && r.values[col.id]) || "—")}</td>`)
                      .join("")}</tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
        ${c.reason ? `<div class="mcard-meta">建议说明：${esc(c.reason)}</div>` : ""}
        ${isPending ? `<input type="text" class="mw-note pill-input-sm" placeholder="可选：补充附加要求…">` : ""}
        <div class="inline-btns mw-actions"></div>
      `;
      const actBox = $(".mw-actions", wrap);
      if (isPending) {
        cols.forEach((col) => {
          const b = document.createElement("button");
          b.type = "button";
          b.className = col.id === c.recommended_id || col.recommended ? "primary-xs-btn" : "ghost-sm-btn";
          b.textContent = `选用 ${col.label}`;
          b.addEventListener("click", () =>
            runCardAction(actBox, b, { busyText: "提交中…", doneText: "✓ 已选定" }, () =>
              onSubmit({
                card_kind: "matrix_card",
                action: "confirm",
                selected_id: col.id,
                note: ($(".mw-note", wrap) && $(".mw-note", wrap).value.trim()) || "",
              })
            )
          );
          actBox.appendChild(b);
        });
      } else {
        actBox.innerHTML = renderCardResultBadgeHtml(c, "✓ 已选定方案", "已跳过");
      }
      return wrap;
    }

    if (c.card_kind === "rating_card") {
      const maxS = Number(c.max_score || 5);
      let curScore = Number((c.submission && c.submission.score) || Math.ceil(maxS * 0.8));
      wrap.innerHTML = `
        <span class="debug-card-tag">组件5：刻度打分条</span>
        <strong class="card-head-title">${esc(c.question || "请为当前效果打分")}</strong>
        <div class="mcard-meta">${esc(c.low_label || "1 分")} — ${esc(c.high_label || `${maxS} 分`)}</div>
        <div class="score-scale-row"></div>
        ${isPending ? `<input type="text" class="rw-comment pill-input-sm" placeholder="可选：补充一句改进建议…">` : ""}
        <div class="inline-btns rw-actions"></div>
      `;
      const scaleRow = $(".score-scale-row", wrap);
      const drawNums = () => {
        scaleRow.innerHTML = "";
        for (let n = 1; n <= maxS; n++) {
          const b = document.createElement("button");
          b.type = "button";
          b.className = `score-num-btn${n === curScore ? " selected" : ""}`;
          b.textContent = String(n);
          b.disabled = !isPending;
          b.addEventListener("click", () => {
            curScore = n;
            drawNums();
          });
          scaleRow.appendChild(b);
        }
      };
      drawNums();
      const actBox = $(".rw-actions", wrap);
      if (isPending) {
        const subB = document.createElement("button");
        subB.type = "button";
        subB.className = "primary-xs-btn";
        subB.textContent = "提交评分";
        subB.addEventListener("click", () =>
          runCardAction(actBox, subB, { busyText: "提交中…", doneText: "✓ 已评分" }, () =>
            onSubmit({
              card_kind: "rating_card",
              action: "confirm",
              score: curScore,
              comment: ($(".rw-comment", wrap) && $(".rw-comment", wrap).value.trim()) || "",
            })
          )
        );
        actBox.appendChild(subB);
      } else {
        actBox.innerHTML = renderCardResultBadgeHtml(c, `✓ 已提交 ${curScore}/${maxS} 分`, "已跳过");
      }
      return wrap;
    }

    if (c.card_kind === "sandbox_preview") {
      const isDark =
        (getStoredThemeOverride() || (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")) === "dark";
      const bg = isDark ? "#15171a" : "#ffffff";
      const fg = isDark ? "#eceef2" : "#141518";
      const cspMeta = `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data: blob:;">`;
      const baseStyle = `<style>html,body{margin:0;padding:12px;font-family:-apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;background:${bg};color:${fg};font-size:13px;line-height:1.5;box-sizing:border-box}</style>`;
      const srcDoc = `<!DOCTYPE html><html><head><meta charset="UTF-8">${cspMeta}${baseStyle}</head><body>${c.html || `<div style="opacity:.7">预览文件：${esc(c.rel_path || "")}</div>`}</body></html>`;
      wrap.innerHTML = `
        <span class="debug-card-tag">组件7：内嵌交互预览小画布</span>
        <div class="side-card-head-flex">
          <strong class="card-head-title">${esc(c.title || "交互预览小画布")}</strong>
          ${c.rel_path && onOpenRelPath ? `<button type="button" class="ghost-xs-btn sp-open-file">在右侧栏查看源文件</button>` : ""}
        </div>
        ${c.summary ? `<div class="mcard-meta">${esc(c.summary)}</div>` : ""}
        <div class="sandbox-frame-wrap">
          <iframe class="sandbox-iframe" sandbox="allow-scripts" referrerpolicy="no-referrer" title="${esc(c.title || "内嵌预览")}"></iframe>
        </div>
      `;
      const iframe = $(".sandbox-iframe", wrap);
      if (iframe) iframe.srcdoc = srcDoc;
      const openFB = $(".sp-open-file", wrap);
      if (openFB && c.rel_path && onOpenRelPath) {
        openFB.addEventListener("click", () => onOpenRelPath(c.rel_path));
      }
      return wrap;
    }

    if (c.card_kind === "external_send_card") {
      const hasFile = Boolean(c.file_name || c.file_path);
      const fileRowHtml = hasFile
        ? `<div class="mcard-meta" style="margin-top:4px">附带文件：<strong>${esc(c.file_name || c.file_path || "")}</strong>${c.file_size_label ? `（${esc(c.file_size_label)}）` : ""}${c.source_group_label ? ` · 来源：${esc(c.source_group_label)}` : ""}</div>`
        : "";
      const textLabel = hasFile ? "附带说明（可选，确认前可直接修改）" : "发送正文（确认前可直接修改）";
      wrap.innerHTML = `
        <span class="debug-card-tag">外部软件发送确认卡</span>
        <div class="side-card-head-flex">
          <strong class="card-head-title">${esc(c.title || "待确认外部消息发送")}</strong>
          <span class="ext-risk-pill">${esc(c.connector_name || "外部软件")}</span>
        </div>
        <div class="mcard-meta">接收对象：<strong>${esc(c.target_label || c.target_id || "")}</strong>${c.reason ? ` · 原因：${esc(c.reason)}` : ""}</div>
        ${fileRowHtml}
        <label class="form-field" style="margin-top:6px">
          <span>${textLabel}</span>
          <textarea class="ext-send-text-inp" rows="${hasFile ? 2 : 4}" ${isPending ? "" : "disabled"}>${esc(c.text || "")}</textarea>
        </label>
        <div class="card-actions" style="margin-top:8px"></div>
      `;
      const actBox = $(".card-actions", wrap);
      if (isPending) {
        const sendB = document.createElement("button");
        sendB.type = "button";
        sendB.className = "primary-xs-btn";
        sendB.textContent = "确认发送";
        sendB.addEventListener("click", async () => {
          const edited = $(".ext-send-text-inp", wrap).value.trim();
          if (!edited && !hasFile) {
            toast("发送内容不能为空");
            return;
          }
          sendB.disabled = true;
          sendB.textContent = "发送中…";
          try {
            await onSubmit({ card_kind: "external_send_card", action: "confirm", text: edited });
          } finally {
            sendB.disabled = false;
            sendB.textContent = "确认发送";
          }
        });
        const cancelB = document.createElement("button");
        cancelB.type = "button";
        cancelB.className = "ghost-xs-btn";
        cancelB.textContent = "取消发送";
        cancelB.addEventListener("click", () => onSubmit({ card_kind: "external_send_card", action: "cancel" }));
        actBox.append(sendB, cancelB);
      } else {
        actBox.innerHTML = `<span class="verify-badge-ok">${esc(c.user_summary || (c.status === "cancelled" ? "已取消发送" : "✓ 已发送"))}</span>`;
      }
      return wrap;
    }

    if (c.card_kind === "external_job_card") {
      const st = String(c.status || "queued");
      const stLabelMap = {
        queued: "等待提交",
        submitting: "正在提交到网页",
        running: "网页处理中",
        needs_user_action: "需要你手动处理",
        completed: "已完成",
        failed: "未成功",
        cancelled: "已取消",
      };
      const stClsMap = {
        queued: "is-running",
        submitting: "is-running",
        running: "is-running",
        needs_user_action: "is-warn",
        completed: "is-done",
        failed: "is-error",
        cancelled: "is-muted",
      };
      const stLabel = c.status_label || stLabelMap[st] || st;
      const stCls = stClsMap[st] || "is-muted";
      const isLive = ["queued", "submitting", "running"].includes(st);
      const isPaused = st === "needs_user_action";
      const isFailed = st === "failed" || st === "cancelled";
      const outFiles = Array.isArray(c.output_files) ? c.output_files : [];
      const elapsedSec =
        c.started_ts && (isLive || isPaused)
          ? Math.max(1, Math.floor(Date.now() / 1000 - Number(c.started_ts)))
          : 0;
      const elapsedTxt =
        elapsedSec >= 60
          ? `已等待 ${Math.floor(elapsedSec / 60)} 分 ${elapsedSec % 60} 秒`
          : elapsedSec > 0
            ? `已等待 ${elapsedSec} 秒`
            : "";

      wrap.classList.add("ext-job-card");
      wrap.innerHTML = `
        <div class="side-card-head-flex">
          <div class="inline-btns" style="gap:6px">
            <strong class="card-head-title">${esc(c.title || "外部网页任务")}</strong>
            <span class="tool-id-pill">${esc(c.tool_name || c.tool_id || "外部网页工具")}</span>
          </div>
          <span class="ext-job-pill ${stCls}">${esc(stLabel)}</span>
        </div>
        <div class="mcard-meta" style="margin-top:4px">
          ${esc(c.progress_text || "后台持续监视进展中…")}${elapsedTxt ? ` · ${esc(elapsedTxt)}` : ""}
        </div>
        ${
          isPaused && c.user_action_reason
            ? `<div class="ext-job-alert is-warn"><strong>需要你手动处理：</strong>${esc(c.user_action_reason)}</div>`
            : ""
        }
        ${
          c.error_text
            ? `<div class="ext-job-alert is-error"><strong>执行未成功：</strong>${esc(c.error_text)}</div>`
            : ""
        }
        ${
          c.prompt_text
            ? `<details class="thought-fold" style="margin-top:6px">
                 <summary>查看本次提交的提示词</summary>
                 <div class="ext-job-prompt-box">${esc(c.prompt_text)}</div>
               </details>`
            : ""
        }
        ${
          outFiles.length
            ? `<div class="ext-job-files">
                 <div class="mcard-meta"><strong>已自动取回本协作组的成品文件（${outFiles.length}）：</strong></div>
                 <div class="inline-btns" style="flex-wrap:wrap;margin-top:4px">
                   ${outFiles
                     .map(
                       (fp) =>
                         `<button type="button" class="secondary-xs-btn ext-job-open-file" data-rel-path="${esc(fp)}">打开 ${esc(String(fp).split("/").pop() || fp)}</button>`
                     )
                     .join("")}
                 </div>
               </div>`
            : ""
        }
        <div class="card-actions" style="margin-top:8px"></div>
      `;

      $$(".ext-job-open-file", wrap).forEach((fb) => {
        fb.addEventListener("click", () => {
          const rp = fb.dataset.relPath || "";
          if (rp && onOpenRelPath) onOpenRelPath(rp);
        });
      });

      const actBox = $(".card-actions", wrap);
      const jid = String(c.job_id || "");
      const addJobBtn = (label, cls, endpoint, okMsg) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = cls;
        b.textContent = label;
        b.addEventListener("click", async () => {
          b.disabled = true;
          try {
            const r = await api(`/api/external-tools/jobs/${encodeURIComponent(jid)}/${endpoint}`, { method: "POST", body: {} });
            if (r && r.ok === false) {
              toast(r.error || "操作失败", 4500);
            } else if (okMsg) {
              toast(r?.note || okMsg);
            }
          } catch (err) {
            toast(err?.message || "操作失败", 4500);
          } finally {
            b.disabled = false;
          }
        });
        actBox.appendChild(b);
      };

      if (jid) {
        addJobBtn("切到网页查看", isPaused ? "primary-xs-btn" : "secondary-xs-btn", "focus", "已切换到对应 Chrome 网页标签");
        if (isPaused) {
          addJobBtn("处理好了，继续", "primary-xs-btn", "resume", "已恢复监视外部网页任务");
        }
        if (isLive || isPaused) {
          addJobBtn("立刻刷新进度", "ghost-xs-btn", "refresh", "已检查网页最新状态");
          addJobBtn("取消监视", "ghost-xs-btn", "cancel", "已取消该外部任务监视");
        }
        if (isFailed) {
          addJobBtn("重试提交", "secondary-xs-btn", "retry", "已重新提交外部网页任务");
        }
      }
      return wrap;
    }

    if (c.card_kind === "plan_card") {
      const lvl = Math.max(1, Math.min(3, Number(c.level || 2)));
      const mode = c.mode || "plan";
      const imp = c.importance || "normal";
      const impLabelMap = { critical: "核心必做", high: "重要", normal: "常规", low: "可缓做" };
      const stLabelMap = {
        backlog: "待分配",
        todo: "待开始",
        doing: "进行中",
        waiting_quota: "等待额度恢复",
        blocked: "阻塞中",
        review: "待核对",
        done: "已完成",
        deferred: "已暂缓",
      };
      const tierBadge =
        mode === "backlog"
          ? { cls: "is-backlog", label: "需求池条目" }
          : lvl === 1
            ? { cls: "is-l1", label: "一级主计划" }
            : lvl === 3
              ? { cls: "is-l3", label: "三级细节子计划" }
              : { cls: "is-l2", label: "二级任务计划" };
      const isPendingApproval = c.approval_status === "pending_owner" && c.status === "pending";
      const items = Array.isArray(c.items) ? c.items : [];
      const delta = c.delta && typeof c.delta === "object" ? c.delta : null;
      const details = document.createElement("details");
      details.className = `plan-chat-card is-level-${lvl} is-mode-${mode}`;
      if (isPendingApproval || c.collapsed === false) details.open = true;

      const metaParts = [];
      if (c.author) metaParts.push(`制定：${c.author}`);
      if (c.assignee) metaParts.push(`执行：${c.assignee}`);
      if (items.length) metaParts.push(`含 ${items.length} 项`);
      if (isPendingApproval) metaParts.push("待确认变更");

      const itemsHtml = items.length
        ? `<div class="plan-chat-items-list">${items
            .map((it) => {
              const d = Math.max(1, Math.min(3, Number(it.depth || lvl)));
              const stTxt = stLabelMap[it.status] || it.status || "待开始";
              return `<div class="plan-chat-item-row is-depth-${d}"><span class="step-status-badge ${esc(it.status || "todo")}">${esc(stTxt)}</span><strong>${esc(it.title || "")}</strong>${it.assignee ? `<span class="mcard-meta">@${esc(it.assignee)}</span>` : ""}</div>`;
            })
            .join("")}</div>`
        : "";

      const deltaHtml = delta
        ? `<div class="plan-delta-box">
             ${delta.reason ? `<div><strong>调整原因：</strong>${esc(delta.reason)}</div>` : ""}
             ${delta.before ? `<div class="mcard-meta">改前：${esc(delta.before.title || "")}${delta.before.status ? `（${esc(stLabelMap[delta.before.status] || delta.before.status)}）` : ""}</div>` : ""}
             ${delta.after ? `<div class="mcard-meta">改后：${esc(delta.after.title || (delta.after.deleted ? "移除该项" : delta.before?.title || ""))}${delta.after.status ? `（${esc(stLabelMap[delta.after.status] || delta.after.status)}）` : ""}</div>` : ""}
           </div>`
        : "";

      details.innerHTML = `
        <summary>
          <div class="plan-chat-card-head">
            <div class="plan-chat-card-title-row">
              <span class="debug-card-tag">组件：分层计划折叠卡</span>
              <span class="plan-tier-badge ${tierBadge.cls}">${esc(tierBadge.label)}</span>
              <span class="plan-imp-pill is-${esc(imp)}">${esc(impLabelMap[imp] || "常规")}</span>
              <strong>${esc(c.title || "任务计划")}</strong>
            </div>
            <div class="inline-btns" style="gap:4px">
              <button type="button" class="ghost-xs-btn pc-locate-btn">定位计划</button>
              <span class="mcard-meta">展开 ▾</span>
            </div>
          </div>
          ${metaParts.length || c.summary ? `<div class="mcard-meta">${esc([metaParts.join(" · "), c.summary].filter(Boolean).join(" — "))}</div>` : ""}
        </summary>
        <div class="plan-chat-card-body">
          ${c.summary ? `<div>${esc(c.summary)}</div>` : ""}
          ${deltaHtml}
          ${itemsHtml}
          <div class="inline-btns pc-actions"></div>
        </div>
      `;

      $(".pc-locate-btn", details)?.addEventListener("click", (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        openWidePlanModal({
          view: mode === "backlog" ? "backlog" : "tree",
          focusItemId: c.item_id || "",
        });
      });

      const actBox = $(".pc-actions", details);
      if (isPendingApproval) {
        const okB = document.createElement("button");
        okB.type = "button";
        okB.className = "primary-xs-btn";
        okB.textContent = "同意变更";
        okB.addEventListener("click", () =>
          runCardAction(actBox, okB, { busyText: "处理中…", doneText: "✓ 已同意" }, () =>
            onSubmit({ card_kind: "plan_card", action: "confirm" })
          )
        );
        const rejB = document.createElement("button");
        rejB.type = "button";
        rejB.className = "ghost-xs-btn";
        rejB.textContent = "退回变更";
        rejB.addEventListener("click", () =>
          runCardAction(actBox, rejB, { busyText: "退回中…", doneText: "已退回" }, () =>
            onSubmit({ card_kind: "plan_card", action: "cancel" })
          )
        );
        actBox.append(okB, rejB);
      } else if (c.user_summary || c.status === "cancelled") {
        actBox.innerHTML = renderCardResultBadgeHtml(c, "✓ 已处理", "已退回变更");
      }
      return details;
    }

    if (c.card_kind === "action_confirm_card") {
      const riskMap = {
        draft: { cls: "is-draft", label: "草稿写入" },
        external_send: { cls: "is-ext", label: "对外发送" },
        destructive: { cls: "is-danger", label: "高风险修改" },
      };
      const riskMeta = riskMap[c.risk_level] || riskMap.external_send;
      const targetInfo = [c.target_app, c.recipient].filter(Boolean).join(" · ");
      const eFields = Array.isArray(c.editable_fields) ? c.editable_fields : [];
      wrap.innerHTML = `
        <span class="debug-card-tag">组件8：操作确认与微调卡</span>
        <div class="side-card-head-flex">
          <strong class="card-head-title">${esc(c.title || "请确认即将执行的操作")}</strong>
          <span class="acc-risk-pill ${riskMeta.cls}">${esc(riskMeta.label)}</span>
        </div>
        ${targetInfo ? `<div class="mcard-meta">目标：<strong>${esc(targetInfo)}</strong></div>` : ""}
        ${c.action_summary ? `<div class="mcard-meta">${esc(c.action_summary)}</div>` : ""}
        <div class="acc-fields-stack"></div>
        ${
          c.body_text || !eFields.length
            ? `<label class="form-field" style="margin-top:6px">
                <span>执行正文（确认前可直接修改）</span>
                <textarea class="acc-body-inp" rows="4" ${isPending ? "" : "disabled"}>${esc(c.body_text || "")}</textarea>
              </label>`
            : ""
        }
        <div class="card-actions" style="margin-top:8px"></div>
      `;
      const fBox = $(".acc-fields-stack", wrap);
      const fieldEls = new Map();
      eFields.forEach((f) => {
        const lbl = document.createElement("label");
        lbl.className = "form-field";
        lbl.style.marginTop = "6px";
        const sp = document.createElement("span");
        sp.textContent = f.label || f.key;
        lbl.appendChild(sp);
        let inp;
        if (f.kind === "textarea") {
          inp = document.createElement("textarea");
          inp.rows = 3;
          inp.value = f.value || "";
        } else if (f.kind === "select" && Array.isArray(f.options) && f.options.length) {
          inp = document.createElement("select");
          f.options.forEach((opt) => {
            const o = document.createElement("option");
            o.value = opt;
            o.textContent = opt;
            if (opt === f.value) o.selected = true;
            inp.appendChild(o);
          });
        } else {
          inp = document.createElement("input");
          inp.type = "text";
          inp.value = f.value || "";
        }
        inp.disabled = !isPending;
        fieldEls.set(f.key, inp);
        lbl.appendChild(inp);
        fBox.appendChild(lbl);
      });

      const collectValues = () => {
        const vals = {};
        fieldEls.forEach((el, k) => {
          vals[k] = el.value;
        });
        const bodyInp = $(".acc-body-inp", wrap);
        return { values: vals, body_text: bodyInp ? bodyInp.value : c.body_text || "" };
      };

      const actBox = $(".card-actions", wrap);
      if (isPending) {
        const okB = document.createElement("button");
        okB.type = "button";
        okB.className = "primary-xs-btn";
        okB.textContent = c.confirm_label || "确认执行";
        okB.addEventListener("click", async () => {
          const { values, body_text } = collectValues();
          okB.disabled = true;
          try {
            await onSubmit({ card_kind: "action_confirm_card", action: "confirm", values, body_text });
          } finally {
            okB.disabled = false;
          }
        });
        actBox.appendChild(okB);

        if (c.allow_draft_save) {
          const draftB = document.createElement("button");
          draftB.type = "button";
          draftB.className = "ghost-xs-btn";
          draftB.textContent = "仅保存草稿";
          draftB.addEventListener("click", async () => {
            const { values, body_text } = collectValues();
            draftB.disabled = true;
            try {
              await onSubmit({ card_kind: "action_confirm_card", action: "draft", values, body_text });
            } finally {
              draftB.disabled = false;
            }
          });
          actBox.appendChild(draftB);
        }

        const cancelB = document.createElement("button");
        cancelB.type = "button";
        cancelB.className = "ghost-xs-btn";
        cancelB.textContent = "取消";
        cancelB.addEventListener("click", () => onSubmit({ card_kind: "action_confirm_card", action: "cancel" }));
        actBox.appendChild(cancelB);
      } else {
        const fallbackLbl =
          c.status === "cancelled" ? "已取消" : c.status === "draft_saved" ? "✓ 已保存草稿" : "✓ 已确认执行";
        actBox.innerHTML = `<span class="verify-badge-ok">${esc(c.user_summary || fallbackLbl)}</span>`;
      }
      return wrap;
    }

    if (c.card_kind === "diff_review_card") {
      const hunks = Array.isArray(c.hunks) ? c.hunks : [];
      const prevDecMap = new Map();
      const rawPrev = c.submission && c.submission.decisions;
      if (Array.isArray(rawPrev)) {
        rawPrev.forEach((d) => {
          if (d && d.id) prevDecMap.set(String(d.id), { decision: d.decision || "accept", comment: d.comment || "" });
        });
      }
      const stateMap = new Map();
      hunks.forEach((hk) => {
        const hid = String(hk.id);
        stateMap.set(hid, prevDecMap.get(hid) || { decision: "accept", comment: "" });
      });

      wrap.innerHTML = `
        <span class="debug-card-tag">组件9：局部改动逐块审阅卡</span>
        <div class="side-card-head-flex">
          <div>
            <strong class="card-head-title">${esc(c.title || "局部改动逐块审阅")}</strong>
            ${c.source_label ? `<span class="tool-id-pill">${esc(c.source_label)}</span>` : ""}
          </div>
          ${
            isPending
              ? `<div class="inline-btns">
                  <button type="button" class="ghost-xs-btn drc-all-accept">全部接受</button>
                  <button type="button" class="ghost-xs-btn drc-all-keep">全部保留</button>
                </div>`
              : ""
          }
        </div>
        ${c.summary ? `<div class="mcard-meta">${esc(c.summary)}</div>` : ""}
        <div class="drc-hunks-stack"></div>
        <div class="drc-footer-row">
          <span class="mcard-meta drc-stats"></span>
          <div class="inline-btns drc-actions"></div>
        </div>
      `;

      const hBox = $(".drc-hunks-stack", wrap);
      const statsEl = $(".drc-stats", wrap);
      const updateStats = () => {
        let acc = 0;
        let keep = 0;
        stateMap.forEach((v) => {
          if (v.decision === "keep") keep += 1;
          else acc += 1;
        });
        statsEl.textContent = `共 ${hunks.length} 处改动：接受 ${acc} 处 · 保留原样 ${keep} 处`;
      };

      const renderHunks = () => {
        hBox.innerHTML = "";
        hunks.forEach((hk, idx) => {
          const hid = String(hk.id);
          const st = stateMap.get(hid);
          const item = document.createElement("div");
          item.className = `drc-hunk-card ${st.decision === "keep" ? "is-kept" : "is-accepted"}`;
          item.innerHTML = `
            <div class="drc-hunk-head">
              <div>
                <strong>${idx + 1}. ${esc(hk.heading || hid)}</strong>
                ${hk.note ? `<span class="mcard-meta" style="margin-inline-start:6px">${esc(hk.note)}</span>` : ""}
              </div>
              <div class="inline-btns">
                <button type="button" class="drc-dec-btn ${st.decision === "accept" ? "active-accept" : ""}" data-dec="accept" ${isPending ? "" : "disabled"}>接受改动</button>
                <button type="button" class="drc-dec-btn ${st.decision === "keep" ? "active-keep" : ""}" data-dec="keep" ${isPending ? "" : "disabled"}>保留原样</button>
              </div>
            </div>
            <div class="drc-diff-grid">
              <div class="drc-pane is-before">
                <span class="drc-pane-lbl">修改前</span>
                <pre class="drc-pre">${esc(hk.before || "（原位置无内容）")}</pre>
              </div>
              <div class="drc-pane is-after">
                <span class="drc-pane-lbl">修改后</span>
                <pre class="drc-pre">${esc(hk.after || "（拟删除该段内容）")}</pre>
              </div>
            </div>
            <input type="text" class="pill-input-sm drc-comment-inp" placeholder="可选：给这处改动写一句批注…" value="${esc(st.comment || "")}" ${isPending ? "" : "disabled"}>
          `;
          $$(".drc-dec-btn", item).forEach((btn) => {
            btn.addEventListener("click", () => {
              if (!isPending) return;
              st.decision = btn.dataset.dec === "keep" ? "keep" : "accept";
              renderHunks();
            });
          });
          const cmInp = $(".drc-comment-inp", item);
          if (cmInp) {
            cmInp.addEventListener("input", () => {
              st.comment = cmInp.value;
            });
          }
          hBox.appendChild(item);
        });
        updateStats();
      };
      renderHunks();

      const allAccBtn = $(".drc-all-accept", wrap);
      const allKeepBtn = $(".drc-all-keep", wrap);
      if (allAccBtn) {
        allAccBtn.addEventListener("click", () => {
          stateMap.forEach((v) => (v.decision = "accept"));
          renderHunks();
        });
      }
      if (allKeepBtn) {
        allKeepBtn.addEventListener("click", () => {
          stateMap.forEach((v) => (v.decision = "keep"));
          renderHunks();
        });
      }

      const actBox = $(".drc-actions", wrap);
      if (isPending) {
        const subB = document.createElement("button");
        subB.type = "button";
        subB.className = "primary-xs-btn";
        subB.textContent = "提交审阅结果";
        subB.addEventListener("click", async () => {
          const decisions = hunks.map((hk) => {
            const hid = String(hk.id);
            const st = stateMap.get(hid) || { decision: "accept", comment: "" };
            return { id: hid, heading: hk.heading || hid, decision: st.decision, comment: (st.comment || "").trim() };
          });
          subB.disabled = true;
          try {
            await onSubmit({ card_kind: "diff_review_card", action: "confirm", decisions });
          } finally {
            subB.disabled = false;
          }
        });
        const cancelB = document.createElement("button");
        cancelB.type = "button";
        cancelB.className = "ghost-xs-btn";
        cancelB.textContent = "暂不处理";
        cancelB.addEventListener("click", () => onSubmit({ card_kind: "diff_review_card", action: "cancel" }));
        actBox.append(subB, cancelB);
      } else {
        actBox.innerHTML = `<span class="verify-badge-ok">${esc(c.user_summary || "✓ 已提交审阅")}</span>`;
      }
      return wrap;
    }

    if (c.card_kind === "resource_picker_card") {
      const mode = c.mode || "workspace_files";
      const isMulti = c.multi !== false;
      const gid = (ctxMeta && ctxMeta.groupId) || STATE.activeGroupId || "";
      const prevSub = c.submission || {};
      const selectedSet = new Set(
        [
          ...(prevSub.selected_paths || []),
          ...((prevSub.selected_items || []).map((x) => (typeof x === "string" ? x : x.path || x.id || x.label))),
        ].map(String)
      );
      const uploadedFiles = Array.isArray(prevSub.uploaded_files) ? [...prevSub.uploaded_files] : [];

      let candidateItems = [];
      if (mode === "candidate_list" || (c.items && c.items.length)) {
        candidateItems = (c.items || []).map((it, idx) => ({
          id: String(it.path || it.id || `res-${idx + 1}`),
          label: String(it.label || it.path || it.id || `条目 ${idx + 1}`),
          path: String(it.path || ""),
          detail: String(it.detail || ""),
          checked: Boolean(it.checked),
        }));
        if (!selectedSet.size) {
          candidateItems.forEach((it) => {
            if (it.checked) selectedSet.add(it.id);
          });
        }
      }

      wrap.innerHTML = `
        <span class="debug-card-tag">组件10：文件与资料拾取卡</span>
        <strong class="card-head-title">${esc(c.title || "请选择参考文件或资料")}</strong>
        ${c.prompt ? `<div class="mcard-meta">${esc(c.prompt)}</div>` : ""}
        ${
          mode !== "upload_request"
            ? `<div class="rpc-search-row">
                <input type="search" class="pill-input-sm rpc-search-inp" placeholder="输入文件名或关键词筛选…" value="${esc(c.filter_hint || "")}">
                <span class="mcard-meta rpc-count-lbl"></span>
              </div>`
            : ""
        }
        ${
          mode === "upload_request" && isPending
            ? `<div class="rpc-dropzone">
                <input type="file" class="rpc-file-inp" ${isMulti ? "multiple" : ""} hidden>
                <div class="mcard-meta">点击选择文件或把文件拖放到这里上传</div>
                <button type="button" class="ghost-xs-btn rpc-pick-btn">选择本地文件</button>
              </div>`
            : ""
        }
        <div class="rpc-list-box"></div>
        ${isPending ? `<input type="text" class="pill-input-sm rpc-note-inp" placeholder="可选：补充说明资料用途或重点页码…" style="width:100%">` : ""}
        <div class="card-actions" style="margin-top:8px"></div>
      `;

      const listBox = $(".rpc-list-box", wrap);
      const searchInp = $(".rpc-search-inp", wrap);
      const countLbl = $(".rpc-count-lbl", wrap);

      const drawList = () => {
        const kw = (searchInp ? searchInp.value : "").trim().toLowerCase();
        const combined = [
          ...candidateItems,
          ...uploadedFiles.map((uf, i) => ({
            id: String(uf.rel_path || uf.path || uf.name || `up-${i + 1}`),
            label: String(uf.name || uf.rel_path || `已上传文件 ${i + 1}`),
            path: String(uf.rel_path || uf.path || uf.name || ""),
            detail: "已上传附件",
          })),
        ];
        const filtered = kw
          ? combined.filter((it) => `${it.label} ${it.path} ${it.detail}`.toLowerCase().includes(kw))
          : combined;
        if (countLbl) countLbl.textContent = `已选 ${selectedSet.size} 项（共 ${filtered.length} 项）`;
        listBox.innerHTML = "";
        if (!filtered.length) {
          listBox.innerHTML = `<div class="mcard-meta" style="padding:8px 4px">${
            mode === "upload_request" ? "暂未上传文件，请先点击上方按钮添加文件。" : "当前筛选条件下暂无可选条目。"
          }</div>`;
          return;
        }
        filtered.slice(0, 120).forEach((it) => {
          const row = document.createElement("label");
          row.className = `rpc-item-row${selectedSet.has(it.id) ? " selected" : ""}`;
          const inp = document.createElement("input");
          inp.type = isMulti ? "checkbox" : "radio";
          inp.name = `rpc-${cardUid}`;
          inp.checked = selectedSet.has(it.id);
          inp.disabled = !isPending;
          inp.addEventListener("change", () => {
            if (!isPending) return;
            if (isMulti) {
              if (inp.checked) selectedSet.add(it.id);
              else selectedSet.delete(it.id);
            } else {
              selectedSet.clear();
              if (inp.checked) selectedSet.add(it.id);
            }
            drawList();
          });
          const body = document.createElement("div");
          body.className = "rpc-item-body";
          body.innerHTML = `<div class="rpc-item-title">${esc(it.label)}</div>${
            it.path && it.path !== it.label ? `<div class="mcard-meta rpc-item-path">${esc(it.path)}</div>` : ""
          }${it.detail ? `<div class="mcard-meta">${esc(it.detail)}</div>` : ""}`;
          row.append(inp, body);
          listBox.appendChild(row);
        });
      };

      if (mode === "workspace_files") {
        const hydrateWorkspaceTree = (tree) => {
          const flat = flattenTreePaths(tree || []);
          candidateItems = flat.map((rel) => ({
            id: rel,
            label: rel.split("/").pop() || rel,
            path: rel,
            detail: "",
          }));
          drawList();
        };
        const cached = gid && STATE.groupFiles[gid];
        if (cached && Array.isArray(cached.tree) && cached.tree.length) {
          hydrateWorkspaceTree(cached.tree);
        } else if (gid) {
          listBox.innerHTML = `<div class="mcard-meta" style="padding:8px 4px">正在加载当前工作区文件列表…</div>`;
          api(`/api/groups/${gid}/files`)
            .then((res) => {
              if (res && res.files) {
                STATE.groupFiles[gid] = res.files;
                hydrateWorkspaceTree(res.files.tree || []);
              } else {
                drawList();
              }
            })
            .catch(() => drawList());
        } else {
          drawList();
        }
      } else {
        drawList();
      }

      if (searchInp) searchInp.addEventListener("input", drawList);

      if (mode === "upload_request" && isPending) {
        const dropZone = $(".rpc-dropzone", wrap);
        const fileInp = $(".rpc-file-inp", wrap);
        const pickBtn = $(".rpc-pick-btn", wrap);
        const doUpload = async (filesList) => {
          const rawFiles = Array.from(filesList || []).filter(Boolean);
          if (!rawFiles.length) return;
          if (pickBtn) {
            pickBtn.disabled = true;
            pickBtn.textContent = "上传中…";
          }
          try {
            const encoded = await encodeBrowserFiles(rawFiles);
            const url = ctxMeta && ctxMeta.scope === "group" && gid ? `/api/groups/${gid}/attachments` : "/api/butler/attachments";
            const up = await api(url, { method: "POST", body: { files: encoded } });
            const items = up.saved_items || up.items || (up.saved_paths || []).map((p) => ({ name: p.split("/").pop(), rel_path: p }));
            items.forEach((it) => {
              const obj = typeof it === "string" ? { name: it.split("/").pop(), rel_path: it } : { name: it.name || it.rel_path, rel_path: it.rel_path || it.path || it.name };
              uploadedFiles.push(obj);
              selectedSet.add(String(obj.rel_path || obj.name));
            });
            drawList();
            toast(`已上传 ${items.length} 个文件`);
          } catch (err) {
            toast(`上传失败：${err.message || err}`);
          } finally {
            if (pickBtn) {
              pickBtn.disabled = false;
              pickBtn.textContent = "选择本地文件";
            }
          }
        };
        if (pickBtn && fileInp) {
          pickBtn.addEventListener("click", () => fileInp.click());
          fileInp.addEventListener("change", () => doUpload(fileInp.files));
        }
        if (dropZone) {
          dropZone.addEventListener("dragover", (e) => {
            e.preventDefault();
            dropZone.classList.add("is-dragover");
          });
          dropZone.addEventListener("dragleave", () => dropZone.classList.remove("is-dragover"));
          dropZone.addEventListener("drop", (e) => {
            e.preventDefault();
            dropZone.classList.remove("is-dragover");
            if (e.dataTransfer && e.dataTransfer.files) doUpload(e.dataTransfer.files);
          });
        }
      }

      const actBox = $(".card-actions", wrap);
      if (isPending) {
        const okB = document.createElement("button");
        okB.type = "button";
        okB.className = "primary-xs-btn";
        okB.textContent = "确认所选范围";
        okB.addEventListener("click", async () => {
          const allMap = new Map();
          candidateItems.forEach((it) => allMap.set(it.id, it));
          const selIds = Array.from(selectedSet);
          const selPaths = selIds.filter((id) => {
            const obj = allMap.get(id);
            return (obj && obj.path) || id.includes("/") || id.includes(".");
          });
          const selItems = selIds.map((id) => allMap.get(id) || { id, label: id, path: id });
          const noteVal = ($(".rpc-note-inp", wrap) && $(".rpc-note-inp", wrap).value.trim()) || "";
          okB.disabled = true;
          try {
            await onSubmit({
              card_kind: "resource_picker_card",
              action: "confirm",
              selected_paths: selPaths,
              selected_items: selItems,
              uploaded_files: uploadedFiles,
              note: noteVal,
            });
          } finally {
            okB.disabled = false;
          }
        });
        const cancelB = document.createElement("button");
        cancelB.type = "button";
        cancelB.className = "ghost-xs-btn";
        cancelB.textContent = "暂不处理";
        cancelB.addEventListener("click", () => onSubmit({ card_kind: "resource_picker_card", action: "cancel" }));
        actBox.append(okB, cancelB);
      } else {
        actBox.innerHTML = `<span class="verify-badge-ok">${esc(c.user_summary || "✓ 已确认资料范围")}</span>`;
      }
      return wrap;
    }

    if (c.card_kind === "data_view_card") {
      const cols = Array.isArray(c.columns) ? c.columns : [];
      const rows = Array.isArray(c.rows) ? c.rows : [];
      const selectable = Boolean(c.selectable);
      const tblId = `dvc-tbl-${String(cardUid).replace(/[^a-zA-Z0-9_-]/g, "")}`;
      const titleId = `${tblId}-title`;
      const prevIdxSet = new Set(((c.submission && c.submission.selected_indices) || []).map(Number));

      wrap.innerHTML = `
        <span class="debug-card-tag">组件11：数据表与轻量图表卡</span>
        <div class="side-card-head-flex">
          <strong id="${titleId}" class="card-head-title">${esc(c.title || "数据表格视图")}</strong>
          <div class="inline-btns">
            ${c.exportable !== false ? `<button type="button" class="ghost-xs-btn dvc-export-btn">导出 CSV</button>` : ""}
          </div>
        </div>
        ${c.summary ? `<div class="mcard-meta">${esc(c.summary)}</div>` : ""}
        <div class="dvc-chart-slot"></div>
        <div class="dvc-toolbar">
          <input type="search" class="pill-input-sm dvc-filter-inp" placeholder="按关键词筛选表格行…">
          <span class="mcard-meta dvc-match-cnt">共 ${rows.length} 行</span>
        </div>
        <div class="dvc-table-wrap" role="region" aria-labelledby="${titleId}" tabindex="0">
          <table id="${tblId}" class="dvc-table">
            <caption class="sr-only-live">${esc(c.title || "数据表格")}</caption>
            <thead><tr></tr></thead>
            <tbody></tbody>
          </table>
        </div>
        <div class="sr-only-live dvc-sort-status" role="status"></div>
        ${selectable ? `<div class="card-actions dvc-actions" style="margin-top:8px"></div>` : ""}
      `;

      const chartSlot = $(".dvc-chart-slot", wrap);
      if (c.chart && chartSlot) {
        const svgEl = buildDataViewSvgChart(c.chart, rows);
        if (svgEl) chartSlot.appendChild(svgEl);
      }

      const table = $(".dvc-table", wrap);
      const theadTr = $("thead tr", table);
      const tbody = $("tbody", table);
      const sortStatus = $(".dvc-sort-status", wrap);
      const matchCnt = $(".dvc-match-cnt", wrap);
      const filterInp = $(".dvc-filter-inp", wrap);

      if (selectable) {
        const thSel = document.createElement("th");
        thSel.scope = "col";
        thSel.className = "dvc-sel-col";
        thSel.textContent = "选";
        theadTr.appendChild(thSel);
      }
      cols.forEach((col) => {
        const th = document.createElement("th");
        th.scope = "col";
        th.dataset.type = col.type === "number" ? "number" : "text";
        if (col.sortable !== false) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "dvc-sort-btn";
          btn.setAttribute("commandfor", tblId);
          btn.setAttribute("command", "--sort");
          btn.innerHTML = `<span>${esc(col.label || col.key)}</span><span class="dvc-sort-ico" aria-hidden="true"></span>`;
          th.appendChild(btn);
        } else {
          th.textContent = col.label || col.key;
        }
        theadTr.appendChild(th);
      });

      const parseNumValue = (raw) => {
        const cleaned = String(raw ?? "").replace(/[,¥$%\s]/g, "");
        const n = Number(cleaned);
        return Number.isFinite(n) && cleaned !== "" ? n : NaN;
      };

      rows.forEach((r, idx) => {
        const tr = document.createElement("tr");
        tr.dataset.rowIdx = String(idx);
        tr.dataset.searchText = cols.map((col) => String(r[col.key] ?? "")).join(" ").toLowerCase();
        if (selectable) {
          const tdSel = document.createElement("td");
          tdSel.className = "dvc-sel-col";
          const cb = document.createElement("input");
          cb.type = "checkbox";
          cb.className = "dvc-row-cb";
          cb.checked = prevIdxSet.has(idx);
          cb.disabled = !isPending;
          cb.setAttribute("aria-label", `选择第 ${idx + 1} 行`);
          tdSel.appendChild(cb);
          tr.appendChild(tdSel);
        }
        cols.forEach((col) => {
          const td = document.createElement("td");
          const rawV = r[col.key] ?? "";
          td.textContent = String(rawV);
          if (col.type === "number") {
            const num = parseNumValue(rawV);
            if (!Number.isNaN(num)) td.dataset.value = String(num);
            td.classList.add("is-num");
          }
          tr.appendChild(td);
        });
        tbody.appendChild(tr);
      });

      const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });
      const sortByHeaderButton = (button) => {
        const th = button.closest("th");
        if (!th) return;
        const direction = th.getAttribute("aria-sort") === "ascending" ? "descending" : "ascending";
        for (const header of table.tHead.rows[0].cells) header.removeAttribute("aria-sort");
        th.setAttribute("aria-sort", direction);

        const colIdx = th.cellIndex;
        const colType = th.dataset.type || "text";
        const factor = direction === "ascending" ? 1 : -1;
        const rowEls = Array.from(tbody.rows);
        const keyed = rowEls.map((row) => {
          const cell = row.cells[colIdx];
          const valStr = cell ? (cell.dataset.value ?? cell.textContent.trim()) : "";
          return { row, valStr, numVal: colType === "number" ? Number(valStr) : NaN };
        });
        keyed.sort((a, b) => {
          if (colType === "number") {
            const aOk = Number.isFinite(a.numVal);
            const bOk = Number.isFinite(b.numVal);
            if (aOk && bOk) return factor * (a.numVal - b.numVal);
            if (aOk !== bOk) return aOk ? -1 : 1;
          }
          return factor * collator.compare(a.valStr, b.valStr);
        });
        for (const item of keyed) {
          if (typeof tbody.moveBefore === "function") tbody.moveBefore(item.row, null);
          else tbody.appendChild(item.row);
        }
        if (sortStatus) {
          sortStatus.textContent = `已按 ${button.textContent.trim()} ${direction === "ascending" ? "升序" : "降序"}排列，共 ${keyed.length} 行`;
        }
      };

      table.addEventListener("command", (ev) => {
        if (ev.command === "--sort" && ev.source) sortByHeaderButton(ev.source);
      });
      if (!("commandForElement" in HTMLButtonElement.prototype)) {
        for (const btn of table.tHead.querySelectorAll('button[command="--sort"]')) {
          btn.addEventListener("click", () => sortByHeaderButton(btn));
        }
      }

      if (filterInp) {
        filterInp.addEventListener("input", () => {
          const kw = filterInp.value.trim().toLowerCase();
          let shown = 0;
          for (const tr of tbody.rows) {
            const match = !kw || (tr.dataset.searchText || "").includes(kw);
            tr.hidden = !match;
            if (match) shown += 1;
          }
          if (matchCnt) matchCnt.textContent = kw ? `显示 ${shown} / ${rows.length} 行` : `共 ${rows.length} 行`;
        });
      }

      const expBtn = $(".dvc-export-btn", wrap);
      if (expBtn) {
        expBtn.addEventListener("click", () => {
          const visibleRows = Array.from(tbody.rows)
            .filter((tr) => !tr.hidden)
            .map((tr) => rows[Number(tr.dataset.rowIdx)])
            .filter(Boolean);
          downloadCsvFromDataView(c.title || "data_export", cols, visibleRows);
          toast(`已导出 ${visibleRows.length} 行 CSV 文件`);
        });
      }

      if (selectable) {
        const actBox = $(".dvc-actions", wrap);
        if (isPending) {
          const subB = document.createElement("button");
          subB.type = "button";
          subB.className = "primary-xs-btn";
          subB.textContent = "提交所选行";
          subB.addEventListener("click", async () => {
            const pickedIdx = [];
            const pickedRows = [];
            for (const tr of tbody.rows) {
              const cb = $(".dvc-row-cb", tr);
              if (cb && cb.checked) {
                const idx = Number(tr.dataset.rowIdx);
                pickedIdx.push(idx);
                if (rows[idx]) pickedRows.push(rows[idx]);
              }
            }
            subB.disabled = true;
            try {
              await onSubmit({
                card_kind: "data_view_card",
                action: "confirm",
                selected_indices: pickedIdx,
                selected_rows: pickedRows,
              });
            } finally {
              subB.disabled = false;
            }
          });
          const cancelB = document.createElement("button");
          cancelB.type = "button";
          cancelB.className = "ghost-xs-btn";
          cancelB.textContent = "暂不处理";
          cancelB.addEventListener("click", () => onSubmit({ card_kind: "data_view_card", action: "cancel" }));
          actBox.append(subB, cancelB);
        } else {
          actBox.innerHTML = `<span class="verify-badge-ok">${esc(c.user_summary || "✓ 已提交选择")}</span>`;
        }
      }
      return wrap;
    }

    if (c.card_kind === "snapshot_card") {
      const gid = (ctxMeta && ctxMeta.groupId) || STATE.activeGroupId || "";
      const fileList = Array.isArray(c.files) ? c.files : [];
      wrap.innerHTML = `
        <span class="debug-card-tag">平台协作工具：工作区安全快照</span>
        <div class="side-card-head-flex">
          <strong class="card-head-title">${esc(c.title || c.label || "改动前安全快照")}</strong>
          <span class="tool-id-pill">${esc(c.checkpoint_id || "")}</span>
        </div>
        <div class="mcard-meta">包含 <strong>${Number(c.file_count || fileList.length)}</strong> 个文件 · 创建于 ${esc(c.created_at || "")}</div>
        ${
          fileList.length
            ? `<details class="snap-files-details">
                <summary class="mcard-meta">查看快照包含的文件列表（${fileList.length} 项）</summary>
                <div class="snap-files-list">${fileList.map((f) => `<code>${esc(f)}</code>`).join("")}</div>
              </details>`
            : ""
        }
        <div class="card-actions snap-actions" style="margin-top:8px"></div>
      `;
      const actBox = $(".snap-actions", wrap);
      if (c.restored_at) {
        const bkTxt = c.backup_checkpoint_id ? `（恢复前自动备份：${c.backup_checkpoint_id}）` : "";
        actBox.innerHTML = `<span class="verify-badge-ok">✓ 已于 ${esc(c.restored_at)} 恢复到此快照${esc(bkTxt)}</span>`;
      } else if (!isReadonly && gid && c.checkpoint_id) {
        const restoreBtn = document.createElement("button");
        restoreBtn.type = "button";
        restoreBtn.className = "ghost-xs-btn";
        restoreBtn.textContent = "一键恢复到此快照";
        restoreBtn.addEventListener("click", () => {
          actBox.innerHTML = "";
          const confirmBtn = document.createElement("button");
          confirmBtn.type = "button";
          confirmBtn.className = "warn-xs-btn";
          confirmBtn.textContent = "确认覆盖恢复（恢复前自动备份当前状态）";
          const cancelBtn = document.createElement("button");
          cancelBtn.type = "button";
          cancelBtn.className = "ghost-xs-btn";
          cancelBtn.textContent = "取消";
          confirmBtn.addEventListener("click", async () => {
            confirmBtn.disabled = true;
            confirmBtn.textContent = "恢复中…";
            try {
              const res = await api(`/api/groups/${gid}/checkpoints/${encodeURIComponent(c.checkpoint_id)}/restore`, {
                method: "POST",
                body: { msg_id: (ctxMeta && ctxMeta.msgId) || "" },
              });
              c.restored_at = res.restored_at || "刚刚";
              c.backup_checkpoint_id = res.backup_checkpoint_id || "";
              toast(`已恢复 ${res.restored_count || 0} 个文件，恢复前已自动备份`);
              onRerender();
            } catch (err) {
              toast(`恢复快照失败：${err.message || err}`);
              confirmBtn.disabled = false;
              confirmBtn.textContent = "确认覆盖恢复（恢复前自动备份当前状态）";
            }
          });
          cancelBtn.addEventListener("click", () => onRerender());
          actBox.append(confirmBtn, cancelBtn);
        });
        actBox.appendChild(restoreBtn);
      }
      return wrap;
    }

    return wrap;
  }

  function flattenTreePaths(nodes, acc = []) {
    for (const n of nodes || []) {
      if (!n) continue;
      if (n.type === "dir" || Array.isArray(n.children)) {
        flattenTreePaths(n.children || [], acc);
      } else if (n.rel_path || n.path) {
        acc.push(String(n.rel_path || n.path));
      }
    }
    return acc;
  }

  function downloadCsvFromDataView(title, cols, rows) {
    const csvCell = (val) => {
      const s = String(val ?? "");
      return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
    };
    const lines = [cols.map((c) => csvCell(c.label || c.key)).join(",")];
    rows.forEach((r) => {
      lines.push(cols.map((c) => csvCell(r[c.key] ?? "")).join(","));
    });
    const blob = new Blob(["\uFEFF" + lines.join("\r\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${String(title || "table").replace(/[\\/:*?"<>|\s]+/g, "_").slice(0, 40)}.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function buildDataViewSvgChart(chart, rows) {
    const lKey = chart.label_key || chart.labelKey;
    const vKey = chart.value_key || chart.valueKey;
    const unit = chart.unit || "";
    const pts = [];
    for (const r of rows || []) {
      const lbl = String(r[lKey] ?? "").trim();
      const cleaned = String(r[vKey] ?? "").replace(/[,¥$%\s]/g, "");
      const num = Number(cleaned);
      if (lbl && Number.isFinite(num) && cleaned !== "") pts.push({ label: lbl, value: num });
    }
    if (!pts.length) return null;

    const wrap = document.createElement("div");
    wrap.className = "dvc-chart-box";
    const kind = chart.kind || "bar";
    const palette = ["#2563eb", "#0d9488", "#d97706", "#7c3aed", "#dc2626", "#059669", "#4f46e5", "#ea580c"];

    if (kind === "share") {
      const posPts = pts.filter((p) => p.value > 0);
      const total = posPts.reduce((s, p) => s + p.value, 0);
      if (total <= 0) return null;
      let accX = 0;
      const segs = posPts.map((p, i) => {
        const w = (p.value / total) * 460;
        const x = accX;
        accX += w;
        const pct = ((p.value / total) * 100).toFixed(1);
        return { ...p, x, w, pct, color: palette[i % palette.length] };
      });
      wrap.innerHTML = `
        ${chart.title ? `<div class="dvc-chart-title">${esc(chart.title)}</div>` : ""}
        <svg class="dvc-svg" viewBox="0 0 460 28" role="img" aria-label="${esc(chart.title || "占比图")}">
          ${segs.map((s) => `<rect x="${s.x.toFixed(1)}" y="4" width="${Math.max(1, s.w).toFixed(1)}" height="20" rx="2" fill="${s.color}"><title>${esc(s.label)}: ${s.value}${esc(unit)} (${s.pct}%)</title></rect>`).join("")}
        </svg>
        <div class="dvc-legend">${segs.map((s) => `<span class="dvc-legend-item"><i style="background:${s.color}"></i>${esc(s.label)} ${s.value}${esc(unit)} (${s.pct}%)</span>`).join("")}</div>
      `;
      return wrap;
    }

    if (kind === "line" && pts.length >= 2) {
      const vals = pts.map((p) => p.value);
      const minV = Math.min(...vals);
      const maxV = Math.max(...vals);
      const span = maxV - minV || 1;
      const W = 460;
      const H = 148;
      const padL = 42;
      const padR = 16;
      const padT = 16;
      const padB = 26;
      const innerW = W - padL - padR;
      const innerH = H - padT - padB;
      const coords = pts.map((p, i) => {
        const x = padL + (i / (pts.length - 1)) * innerW;
        const y = padT + innerH - ((p.value - minV) / span) * innerH;
        return { ...p, x, y };
      });
      const poly = coords.map((c) => `${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(" ");
      wrap.innerHTML = `
        ${chart.title ? `<div class="dvc-chart-title">${esc(chart.title)}</div>` : ""}
        <svg class="dvc-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(chart.title || "趋势折线图")}">
          <line x1="${padL}" y1="${padT}" x2="${W - padR}" y2="${padT}" class="dvc-grid-line" />
          <line x1="${padL}" y1="${padT + innerH}" x2="${W - padR}" y2="${padT + innerH}" class="dvc-grid-line" />
          <text x="${padL - 4}" y="${padT + 4}" text-anchor="end" class="dvc-axis-txt">${maxV}${esc(unit)}</text>
          <text x="${padL - 4}" y="${padT + innerH + 4}" text-anchor="end" class="dvc-axis-txt">${minV}${esc(unit)}</text>
          <polyline fill="none" stroke="${palette[0]}" stroke-width="2" points="${poly}" />
          ${coords
            .map(
              (c, i) => `<circle cx="${c.x.toFixed(1)}" cy="${c.y.toFixed(1)}" r="3.2" fill="${palette[0]}"><title>${esc(c.label)}: ${c.value}${esc(unit)}</title></circle>${
                pts.length <= 8 || i === 0 || i === pts.length - 1 || i % Math.ceil(pts.length / 6) === 0
                  ? `<text x="${c.x.toFixed(1)}" y="${H - 6}" text-anchor="middle" class="dvc-axis-txt">${esc(c.label.slice(0, 10))}</text>`
                  : ""
              }`
            )
            .join("")}
        </svg>
      `;
      return wrap;
    }

    // Default: horizontal bar chart
    const showPts = pts.slice(0, 12);
    const maxV = Math.max(...showPts.map((p) => Math.abs(p.value)), 1);
    const rowH = 24;
    const H = showPts.length * rowH + 10;
    const W = 460;
    const lblW = 112;
    const valW = 68;
    const barMaxW = W - lblW - valW - 16;
    wrap.innerHTML = `
      ${chart.title ? `<div class="dvc-chart-title">${esc(chart.title)}</div>` : ""}
      <svg class="dvc-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(chart.title || "柱状图")}">
        ${showPts
          .map((p, i) => {
            const y = i * rowH + 6;
            const bw = Math.max(2, (Math.abs(p.value) / maxV) * barMaxW);
            const col = palette[i % palette.length];
            return `
              <text x="${lblW - 6}" y="${y + 13}" text-anchor="end" class="dvc-axis-txt">${esc(p.label.slice(0, 14))}</text>
              <rect x="${lblW}" y="${y + 2}" width="${bw.toFixed(1)}" height="14" rx="3" fill="${col}" opacity="0.86"><title>${esc(p.label)}: ${p.value}${esc(unit)}</title></rect>
              <text x="${(lblW + bw + 6).toFixed(1)}" y="${y + 13}" class="dvc-val-txt">${p.value}${esc(unit)}</text>
            `;
          })
          .join("")}
      </svg>
    `;
    return wrap;
  }

  let MP_UID_SEQ = 0;

  const EFFORT_UI_META = {
    off: { id: "off", short: "关", label: "关 · 直出", full: "关（直出不推理）" },
    low: { id: "low", short: "低", label: "低 · 快", full: "低（快、省额度）" },
    medium: { id: "medium", short: "中", label: "中 · 均衡", full: "中（均衡）" },
    high: { id: "high", short: "高", label: "高 · 深度", full: "高（深度推理）" },
    xhigh: { id: "xhigh", short: "超高", label: "超高 · 精思", full: "超高（精细深推）" },
    max: { id: "max", short: "最高", label: "最高 · 深思", full: "最高（满档推理）" },
  };
  const EFFORT_UI_ORDER = ["off", "low", "medium", "high", "xhigh", "max"];

  function getSoftwareModelSpecs(sw) {
    if (!sw) return [];
    if (Array.isArray(sw.model_specs) && sw.model_specs.length > 0) {
      return sw.model_specs.map((sp) => ({
        ...sp,
        efforts: (sp.efforts || []).map((e) => (typeof e === "string" ? EFFORT_UI_META[e] || { id: e, short: e, label: e } : e)),
      }));
    }
    const swId = String(sw.id || "").toLowerCase();
    const swKind = String(sw.kind || "").toLowerCase();
    const rawEnabled = sw.enabled_models && sw.enabled_models.length ? sw.enabled_models : sw.models || [];
    const sourceModels = (rawEnabled.length ? rawEnabled : [sw.default_model || ""]).map((x) => String(x || "").trim()).filter(Boolean);
    const allModels = ((sw.models && sw.models.length ? sw.models : sourceModels) || []).map((x) => String(x || "").trim()).filter(Boolean);
    const suffixRe = /^(.+)-(low|medium|high|xhigh)$/i;
    const famMap = {};
    allModels.forEach((mid) => {
      const m = mid.match(suffixRe);
      if (m) {
        const base = m[1];
        const eff = m[2].toLowerCase();
        if (!famMap[base]) famMap[base] = {};
        famMap[base][eff] = mid;
      }
    });
    const specs = [];
    const seenBases = new Set();
    sourceModels.forEach((mid) => {
      const m = mid.match(suffixRe);
      if (m) {
        const base = m[1];
        const effS = m[2].toLowerCase();
        const vmap = famMap[base] || {};
        const enabledVmap = {};
        Object.entries(vmap).forEach(([k, v]) => {
          if (sourceModels.includes(v)) enabledVmap[k] = v;
        });
        const useMap = Object.keys(enabledVmap).length ? enabledVmap : vmap;
        if (Object.keys(useMap).length >= 2) {
          if (seenBases.has(base)) return;
          seenBases.add(base);
          const keys = EFFORT_UI_ORDER.filter((k) => useMap[k]);
          specs.push({
            id: base,
            label: base,
            efforts: keys.map((k) => EFFORT_UI_META[k]),
            default_effort: keys.includes("medium") ? "medium" : keys[0],
            variant_map: useMap,
            is_default: Object.values(useMap).includes(sw.default_model) || base === sw.default_model,
          });
          return;
        }
        specs.push({
          id: mid,
          label: mid,
          efforts: [],
          default_effort: effS,
          variant_map: {},
          is_default: mid === sw.default_model,
        });
        return;
      }
      const mLow = mid.toLowerCase();
      let keys = [];
      let defEff = "";
      if (swId === "gemini-cli" || mLow.includes("orchestrator")) {
        keys = [];
      } else if (swId === "codex" || swKind === "codex_app_server" || /^(gpt-5|o3|o4)/.test(mLow)) {
        keys = ["low", "medium", "high", "xhigh"];
        defEff = mLow.includes("pro") || mLow === "gpt-5.4" ? "medium" : "low";
      } else if (swId === "deepseek" || mLow.includes("deepseek")) {
        if (mLow !== "deepseek-chat") {
          keys = ["off", "low", "high", "max"];
          defEff = "high";
        }
      } else if (mLow === "gemini-2.5-flash") {
        keys = ["medium", "high"];
        defEff = "medium";
      } else if (mLow.startsWith("claude-sonnet-4") || mLow.startsWith("claude-opus-4") || mLow === "gemini-2.5-pro") {
        keys = ["low", "medium", "high"];
        defEff = "medium";
      }
      specs.push({
        id: mid,
        label: mid,
        efforts: keys.length >= 2 ? keys.map((k) => EFFORT_UI_META[k]) : [],
        default_effort: defEff,
        variant_map: {},
        is_default: mid === sw.default_model,
      });
    });
    return specs;
  }

  function resolveClientModelAndEffort(sw, rawModel, rawEffort) {
    const specs = getSoftwareModelSpecs(sw);
    if (!specs.length) {
      const fbM = rawModel || (sw && sw.default_model) || "";
      return {
        specs: [],
        spec: { id: fbM, label: fbM || "默认模型", efforts: [], default_effort: "", variant_map: {} },
        model: fbM,
        effort: "",
      };
    }
    const reqM = String(rawModel || "").trim();
    const reqE = String(rawEffort || "").trim().toLowerCase();
    let matched = null;
    let inferredEff = "";
    for (const sp of specs) {
      if (sp.id === reqM) {
        matched = sp;
        break;
      }
      const vmap = sp.variant_map || {};
      for (const [ek, vm] of Object.entries(vmap)) {
        if (vm === reqM) {
          matched = sp;
          inferredEff = ek;
          break;
        }
      }
      if (matched) break;
    }
    if (!matched) {
      matched = specs.find((sp) => sp.is_default) || specs[0];
    }
    const effKeys = (matched.efforts || []).map((e) => e.id);
    if (effKeys.length >= 2) {
      const chosenEff = effKeys.includes(reqE)
        ? reqE
        : inferredEff && effKeys.includes(inferredEff)
        ? inferredEff
        : effKeys.includes(matched.default_effort)
        ? matched.default_effort
        : effKeys[0];
      const finalModel = (matched.variant_map && matched.variant_map[chosenEff]) || matched.id;
      return { specs, spec: matched, model: finalModel, effort: chosenEff };
    }
    return {
      specs,
      spec: matched,
      model: matched.id,
      effort: matched.default_effort || "",
    };
  }

  function createModelEffortPicker({ swId, model, effort, disabled = false, softwaresPool = null, onChange }) {
    const pool = sortSoftwaresByConnection(softwaresPool && softwaresPool.length ? softwaresPool : STATE.softwares);
    let curSw = swById(swId) || pool[0] || STATE.softwares[0] || { id: swId || "antigravity", name: swId || "AI", icon_text: "AI", models: [model || ""], default_model: model || "" };
    let curSwId = curSw.id;
    let initRes = resolveClientModelAndEffort(curSw, model, effort);
    let curModel = initRes.model;
    let curEffort = initRes.effort;

    const popId = `mp-pop-${++MP_UID_SEQ}-${Math.random().toString(36).slice(2, 6)}`;
    const wrap = document.createElement("span");
    wrap.className = "mp-inline-wrap";

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "model-picker-trigger";
    if (disabled) {
      btn.disabled = true;
    } else {
      btn.setAttribute("popovertarget", popId);
    }
    btn.innerHTML = `
      <span class="mp-sw-chip"></span>
      <span class="mp-model-label"></span>
      <span class="mp-effort-badge"></span>
      <span class="mp-caret" aria-hidden="true">▾</span>
    `;
    wrap.appendChild(btn);

    let pop = null;
    if (!disabled) {
      pop = document.createElement("div");
      pop.id = popId;
      pop.setAttribute("popover", "auto");
      pop.className = "anchored-popover model-effort-popover";
      wrap.appendChild(pop);
    }

    const hidePopSafely = () => {
      if (pop && typeof pop.hidePopover === "function") {
        try {
          pop.hidePopover();
        } catch (_e) {
          // ignore if already hidden
        }
      }
    };

    const syncUI = () => {
      curSw = swById(curSwId) || pool.find((x) => x.id === curSwId) || curSw;
      const resolved = resolveClientModelAndEffort(curSw, curModel, curEffort);
      const specs = resolved.specs;
      const curSpec = resolved.spec;
      curModel = resolved.model;
      curEffort = resolved.effort;

      const chipEl = $(".mp-sw-chip", btn);
      const lblEl = $(".mp-model-label", btn);
      const effEl = $(".mp-effort-badge", btn);
      const bKey = resolveBrandKey(curSwId, curSw, curModel);
      chipEl.className = `mp-sw-chip brand-tone-${bKey}`;
      if (BRAND_LOGO_SVGS[bKey]) {
        chipEl.innerHTML = BRAND_LOGO_SVGS[bKey];
      } else {
        chipEl.textContent = (curSw && curSw.icon_text) || curSwId.slice(0, 2).toUpperCase();
      }
      const shortM = formatModelShortLabel(curSpec.label || curModel) || "默认模型";
      lblEl.textContent = shortM;

      const hasConfigurableEfforts = Array.isArray(curSpec.efforts) && curSpec.efforts.length >= 2;
      if (hasConfigurableEfforts) {
        const em = EFFORT_UI_META[curEffort] || curSpec.efforts.find((x) => x.id === curEffort) || curSpec.efforts[0];
        effEl.hidden = false;
        effEl.textContent = em.id;
        effEl.dataset.effort = em.id;
        btn.title = `${curSw ? curSw.name : curSwId} · 模型：${shortM} · 推理档位：${em.id}（点击切换）`;
        btn.setAttribute("data-tip", `${curSw ? curSw.name : curSwId} · ${shortM} · ${em.id}`);
      } else {
        effEl.hidden = true;
        effEl.textContent = "";
        delete effEl.dataset.effort;
        btn.title = `${curSw ? curSw.name : curSwId} · 模型：${shortM}（固定档位，点击切换模型）`;
        btn.setAttribute("data-tip", `${curSw ? curSw.name : curSwId} · ${shortM}`);
      }

      if (!pop) return;
      pop.innerHTML = "";

      if (pool.length > 1) {
        const swSec = document.createElement("div");
        swSec.className = "mp-sec-block";
        swSec.innerHTML = `<div class="mp-sec-title">所属软件</div><div class="mp-sw-tabs"></div>`;
        const tabsBox = $(".mp-sw-tabs", swSec);
        pool.forEach((s) => {
          const tb = document.createElement("button");
          tb.type = "button";
          tb.className = `mp-sw-tab${s.id === curSwId ? " active" : ""}`;
          tb.textContent = `${s.name}${s.status === "connected" ? "" : " (未连)"}`;
          tb.addEventListener("click", () => {
            if (curSwId === s.id) return;
            curSwId = s.id;
            const swRes = resolveClientModelAndEffort(s, s.default_model || "", "");
            curModel = swRes.model;
            curEffort = swRes.effort;
            syncUI();
            if (onChange) onChange({ swId: curSwId, model: curModel, effort: curEffort });
          });
          tabsBox.appendChild(tb);
        });
        pop.appendChild(swSec);
      }

      const mSec = document.createElement("div");
      mSec.className = "mp-sec-block";
      mSec.innerHTML = `<div class="mp-sec-title">选择模型（点击切换）</div><div class="mp-model-list"></div>`;
      const listBox = $(".mp-model-list", mSec);
      specs.forEach((sp) => {
        const ob = document.createElement("button");
        ob.type = "button";
        const isSel = sp.id === curSpec.id;
        const isDef = Boolean(sp.is_default);
        const tierHint = sp.efforts && sp.efforts.length >= 2 ? `${sp.efforts.length}档` : "";
        ob.className = `mp-model-opt${isSel ? " active" : ""}`;
        ob.innerHTML = `
          <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(formatModelShortLabel(sp.label || sp.id))}</span>
          <span class="mp-model-opt-right">${tierHint ? `<span>${tierHint}</span>` : ""}${isDef ? `<span>默认</span>` : ""}${isSel ? `<span>✓</span>` : ""}</span>
        `;
        ob.addEventListener("click", () => {
          const nextEffKeys = (sp.efforts || []).map((x) => x.id);
          const nextEff =
            nextEffKeys.length >= 2
              ? nextEffKeys.includes(curEffort)
                ? curEffort
                : sp.default_effort || nextEffKeys[0]
              : sp.default_effort || "";
          curModel = (sp.variant_map && sp.variant_map[nextEff]) || sp.id;
          curEffort = nextEff;
          syncUI();
          if (onChange) onChange({ swId: curSwId, model: curModel, effort: curEffort });
          if (nextEffKeys.length < 2) {
            hidePopSafely();
          }
        });
        listBox.appendChild(ob);
      });
      pop.appendChild(mSec);

      const eSec = document.createElement("div");
      eSec.className = "mp-sec-block";
      if (hasConfigurableEfforts) {
        eSec.innerHTML = `<div class="mp-sec-title">推理强度（共 ${curSpec.efforts.length} 档）</div><div class="mp-effort-seg" data-count="${curSpec.efforts.length}"></div>`;
        const segBox = $(".mp-effort-seg", eSec);
        curSpec.efforts.forEach((eObj) => {
          const eb = document.createElement("button");
          eb.type = "button";
          eb.className = `mp-effort-btn${curEffort === eObj.id ? " active" : ""}`;
          eb.textContent = eObj.label;
          eb.addEventListener("click", () => {
            curEffort = eObj.id;
            curModel = (curSpec.variant_map && curSpec.variant_map[curEffort]) || curSpec.id;
            syncUI();
            if (onChange) onChange({ swId: curSwId, model: curModel, effort: curEffort });
            hidePopSafely();
          });
          segBox.appendChild(eb);
        });
      } else {
        eSec.innerHTML = `<div class="mp-sec-title">推理强度</div><div class="mp-fixed-effort-note">该模型为固定推理档位，无需手动调节</div>`;
      }
      pop.appendChild(eSec);
    };

    syncUI();
    return wrap;
  }

  function renderButlerCard(bmsg) {
    const card = bmsg.card;
    const cardUid = `butler:${bmsg.id}`;
    const effState = getEffectiveButlerCardState(bmsg);
    const isPending = effState.isPending;
    let mountedEl = null;
    const rerender = () => {
      if (mountedEl && mountedEl.isConnected) {
        const fresh = renderButlerCard(bmsg);
        mountedEl.replaceWith(fresh);
        window.UniTableI18n?.scheduleApplyDom();
      } else {
        renderButlerChat(false);
      }
    };

    if (UNIVERSAL_WIDGET_KINDS.includes(card.card_kind)) {
      mountedEl = renderUniversalWidgetCard(
        cardUid,
        card,
        false,
        async (payload) => {
          await api(`/api/butler/cards/${bmsg.id}`, { method: "POST", body: payload });
        },
        rerender,
        null,
        { scope: "butler", msgId: bmsg.id }
      );
      return mountedEl;
    }

    if (!isPending && !STATE.expandedCardIds.has(cardUid)) {
      if (card.card_kind === "butler_group_card") {
        const targetGid = effState.matchedGroupId || card.created_group_id || "";
        const grpExists = Boolean(targetGid && STATE.groups.some((g) => g.id === targetGid));
        const effStatus =
          effState.status === "superseded"
            ? "superseded"
            : card.status === "group_deleted" || (card.status === "confirmed" && !grpExists)
            ? "group_deleted"
            : card.status;
        const sumTxt =
          effStatus === "superseded"
            ? grpExists
              ? `建议建群「${card.group_name || "协作组"}」（已创建同名协作组）`
              : `建议建群「${card.group_name || "协作组"}」（已被后续方案替代）`
            : effStatus === "group_deleted"
            ? `建议建群「${card.group_name || "协作组"}」（该群已被删除）`
            : effStatus === "confirmed"
            ? `已创建协作组「${card.group_name || "新协作组"}」`
            : `已暂不创建「${card.group_name || "新协作组"}」`;
        const extraBtn =
          (effStatus === "confirmed" || effStatus === "superseded") && grpExists
            ? {
                label: "进入该群 ▸",
                cls: effStatus === "confirmed" ? "primary-xs-btn" : "ghost-xs-btn",
                onClick: () => switchToGroup(targetGid),
              }
            : null;
        mountedEl = buildCollapsedCardBar(cardUid, sumTxt, effStatus, extraBtn, rerender);
        return mountedEl;
      }
      if (card.card_kind === "pref_confirm_card") {
        const isModelScope = card.card_scope === "model_preference";
        const effStatus = effState.status === "superseded" ? "superseded" : card.status;
        const sumTxt =
          effStatus === "superseded"
            ? isModelScope
              ? "模型偏好建议（已被后续新版替代）"
              : "个人偏好建议（已被后续新版替代）"
            : effStatus === "confirmed"
            ? isModelScope
              ? `已写入模型偏好与优化提示词：${card.title || "模型偏好更新"}`
              : `已写入《我的个人偏好》：${card.title || "偏好更新"}`
            : isModelScope
              ? "已暂不修改模型偏好"
              : "已暂不修改个人偏好";
        mountedEl = buildCollapsedCardBar(cardUid, sumTxt, effStatus, null, rerender);
        return mountedEl;
      }
      if (card.card_kind === "score_card") {
        const sumTxt = `已提交偏好贴合度评分：${card.score || 8} / 10 分`;
        mountedEl = buildCollapsedCardBar(cardUid, sumTxt, card.status, null, rerender);
        return mountedEl;
      }
    }

    const wrap = document.createElement("div");
    mountedEl = wrap;
    wrap.className = "uni-card";
    if (!isPending) appendCollapseDetailTrigger(wrap, cardUid, rerender);

    if (card.card_kind === "butler_group_card") {
      const conn = STATE.softwares.filter((s) => s.status === "connected");
      const swPool = conn.length ? conn : STATE.softwares;
      if (isPending && !STATE.pendingCardDrafts[cardUid]) {
        STATE.pendingCardDrafts[cardUid] = {
          groupName: card.group_name || "新协作组",
          folderPath: card.folder_path || "",
          goal: card.goal || "",
          members: (card.recommended_members || []).map((rm, idx) => {
            const initSw =
              swById(rm.swId || rm.sw_id) ||
              swPool[idx % Math.max(1, swPool.length)] ||
              { id: "antigravity", default_model: "", models: [] };
            const initResolved = resolveClientModelAndEffort(initSw, rm.model || initSw.default_model || "", rm.effort || "");
            return {
              ...rm,
              swId: initSw.id,
              model: initResolved.model,
              effort: initResolved.effort,
              perm: rm.perm || "read",
            };
          }),
        };
      }
      const bgcDraft = isPending
        ? STATE.pendingCardDrafts[cardUid]
        : {
            groupName: card.group_name || "新协作组",
            folderPath: card.folder_path || "",
            goal: card.goal || "",
            members: (card.recommended_members || []).map((rm, idx) => {
              const initSw =
                swById(rm.swId || rm.sw_id) ||
                swPool[idx % Math.max(1, swPool.length)] ||
                { id: "antigravity", default_model: "", models: [] };
              const initResolved = resolveClientModelAndEffort(initSw, rm.model || initSw.default_model || "", rm.effort || "");
              return {
                ...rm,
                swId: initSw.id,
                model: initResolved.model,
                effort: initResolved.effort,
                perm: rm.perm || "read",
              };
            }),
          };
      const members = bgcDraft.members;
      const drawInner = () => {
        wrap.innerHTML = "";
        if (!isPending) appendCollapseDetailTrigger(wrap, cardUid, rerender);
        const bodyFrag = document.createElement("div");
        bodyFrag.className = "form-stack";
        bodyFrag.innerHTML = `
          <span class="debug-card-tag">组件2：确认卡（建群与阵容建议）</span>
          <strong class="card-head-title">建议创建的协作组配置</strong>
          <div class="grid-2col">
            <label class="form-field"><span>群名称</span><input type="text" class="bgc-name pill-input-sm" value="${esc(bgcDraft.groupName)}" ${isPending ? "" : "disabled"}></label>
            <label class="form-field"><span>项目文件夹（留空自动建默认目录）</span><input type="text" class="bgc-folder pill-input-sm" value="${esc(bgcDraft.folderPath)}" placeholder="如 ~/Projects/demo" ${isPending ? "" : "disabled"}></label>
          </div>
          <label class="form-field"><span>一句话主目标</span><input type="text" class="bgc-goal pill-input-sm" value="${esc(bgcDraft.goal)}" ${isPending ? "" : "disabled"}></label>
          <div class="form-stack bgc-members"></div>
          <div class="inline-btns bgc-actions"></div>
        `;
        $(".bgc-name", bodyFrag)?.addEventListener("input", (e) => (bgcDraft.groupName = e.target.value));
        $(".bgc-folder", bodyFrag)?.addEventListener("input", (e) => (bgcDraft.folderPath = e.target.value));
        $(".bgc-goal", bodyFrag)?.addEventListener("input", (e) => (bgcDraft.goal = e.target.value));

        const mBox = $(".bgc-members", bodyFrag);
        members.forEach((rm, idx) => {
          const isOwnerRm = idx === 0 || Boolean(rm.isOwner);
          if (!rm.name) rm.name = isOwnerRm ? "群主" : "";
          const rmSw = swById(rm.swId);
          const r = document.createElement("div");
          r.className = "compact-member-row";
          const pKey = `${cardUid}:m:${idx}`;
          const editingP = STATE.editingCardPromptKeys.has(pKey);
          r.innerHTML = `
            <div class="cmr-main-grid cmr-main-grid--3col">
              <span class="cmr-name-cell cmr-identity-inputs">
                ${renderBrandAvatarHtml({ swId: rm.swId, swObj: rmSw, model: rm.model, fallbackText: rm.name || "AI", size: "xs", extraClass: "bgc-av-slot" })}
                <input type="text" class="bgc-m-name pill-input-sm cmr-name-inp" value="${esc(rm.name || (isOwnerRm ? "群主" : ""))}" placeholder="${isOwnerRm ? "群主" : "角色昵称"}" ${isPending ? "" : "disabled"}>
                <input type="text" class="bgc-m-role pill-input-sm cmr-duty-inp" value="${esc(formatDisplayDuty(rm.roleTitle || "", { is_owner: isOwnerRm, role_kind: isOwnerRm ? "owner" : rm.roleKind || "worker", role_prompt: rm.rolePrompt || "" }) || rm.roleTitle || "")}" placeholder="一句话主要职责" ${isPending ? "" : "disabled"}>
              </span>
              <span class="bgc-picker-slot"></span>
              <select class="bgc-m-perm pill-select" ${isPending ? "" : "disabled"}>
                <option value="read" ${rm.perm === "read" ? "selected" : ""}>只能看</option>
                <option value="write" ${rm.perm === "write" ? "selected" : ""}>能改文件</option>
                <option value="exec" ${rm.perm === "exec" ? "selected" : ""}>能执行命令</option>
              </select>
            </div>
            ${
              editingP && isPending
                ? `<textarea rows="2" class="cmr-prompt-textarea bgc-m-prompt">${esc(rm.rolePrompt || "")}</textarea>`
                : `<div class="cmr-prompt-summary" title="点击修改具体角色职责"><span class="cmr-prompt-summary-txt">职责：${esc(rm.rolePrompt || "按分工推进")}</span>${isPending ? `<span class="link-xs-btn">编辑职责</span>` : ""}</div>`
            }
          `;
          const slot = $(".bgc-picker-slot", r);
          slot.appendChild(
            createModelEffortPicker({
              swId: rm.swId,
              model: rm.model,
              effort: rm.effort,
              disabled: !isPending,
              softwaresPool: swPool,
              onChange: (next) => {
                rm.swId = next.swId;
                rm.model = next.model;
                rm.effort = next.effort;
                const avEl = $(".bgc-av-slot", r);
                if (avEl) {
                  avEl.outerHTML = renderBrandAvatarHtml({
                    swId: rm.swId,
                    swObj: swById(rm.swId),
                    model: rm.model,
                    fallbackText: rm.name || "AI",
                    size: "xs",
                    extraClass: "bgc-av-slot",
                  });
                }
              },
            })
          );
          $(".bgc-m-name", r).addEventListener("input", (e) => (rm.name = e.target.value));
          $(".bgc-m-role", r).addEventListener("input", (e) => (rm.roleTitle = e.target.value));
          $(".bgc-m-perm", r).addEventListener("change", (e) => (rm.perm = e.target.value));
          const sumLine = $(".cmr-prompt-summary", r);
          if (sumLine && isPending) {
            sumLine.addEventListener("click", () => {
              STATE.editingCardPromptKeys.add(pKey);
              const inlineTa = document.createElement("textarea");
              inlineTa.rows = 2;
              inlineTa.className = "cmr-prompt-textarea bgc-m-prompt";
              inlineTa.value = rm.rolePrompt || "";
              inlineTa.addEventListener("input", (e) => (rm.rolePrompt = e.target.value));
              sumLine.replaceWith(inlineTa);
              inlineTa.focus();
              inlineTa.setSelectionRange(inlineTa.value.length, inlineTa.value.length);
            });
          }
          const ta = $(".bgc-m-prompt", r);
          if (ta) {
            ta.addEventListener("input", (e) => (rm.rolePrompt = e.target.value));
          }
          mBox.appendChild(r);
        });
        const actBox = $(".bgc-actions", bodyFrag);
        if (isPending) {
          const okBtn = document.createElement("button");
          okBtn.type = "button";
          okBtn.className = "primary-send-btn";
          okBtn.textContent = "确认创建并进入该群";
          okBtn.addEventListener("click", () =>
            runCardAction(actBox, okBtn, { busyText: "创建中…", doneText: "✓ 已创建" }, async () => {
              const updatedMembers = members.map((rm, idx) => {
                const swObj = swById(rm.swId);
                return {
                  ...rm,
                  swId: rm.swId,
                  model: rm.model || (swObj ? swObj.default_model : ""),
                  effort: rm.effort || "medium",
                  roleTitle: (rm.roleTitle || "").trim(),
                  isOwner: idx === 0 || Boolean(rm.isOwner),
                };
              });
              const res = await api(`/api/butler/cards/${bmsg.id}`, {
                method: "POST",
                body: {
                  action: "confirm",
                  group_name: $(".bgc-name", bodyFrag).value.trim(),
                  goal: $(".bgc-goal", bodyFrag).value.trim(),
                  folder_path: $(".bgc-folder", bodyFrag).value.trim(),
                  members: updatedMembers,
                },
              });
              delete STATE.pendingCardDrafts[cardUid];
              if (res.group) await switchToGroup(res.group.id);
            })
          );
          const cancelBtn = document.createElement("button");
          cancelBtn.type = "button";
          cancelBtn.className = "ghost-sm-btn";
          cancelBtn.textContent = "暂不创建";
          cancelBtn.addEventListener("click", () =>
            runCardAction(actBox, cancelBtn, { busyText: "取消中…", doneText: "已取消" }, () => {
              delete STATE.pendingCardDrafts[cardUid];
              return api(`/api/butler/cards/${bmsg.id}`, { method: "POST", body: { action: "cancel" } });
            })
          );
          actBox.append(okBtn, cancelBtn);
        } else if (card.status === "confirmed" && card.created_group_id && STATE.groups.some((g) => g.id === card.created_group_id)) {
          const jumpBtn = document.createElement("button");
          jumpBtn.type = "button";
          jumpBtn.className = "ghost-sm-btn";
          jumpBtn.textContent = "✓ 已创建协作组（点击跳转）";
          jumpBtn.addEventListener("click", () => switchToGroup(card.created_group_id));
          actBox.appendChild(jumpBtn);
        } else if (effState.status === "superseded") {
          const note = document.createElement("span");
          note.className = "muted-note";
          note.textContent = "该建议已被后续方案替代";
          actBox.appendChild(note);
          if (effState.matchedGroupId && STATE.groups.some((g) => g.id === effState.matchedGroupId)) {
            const jumpBtn = document.createElement("button");
            jumpBtn.type = "button";
            jumpBtn.className = "ghost-sm-btn";
            jumpBtn.textContent = "进入已有协作组 ▸";
            jumpBtn.addEventListener("click", () => switchToGroup(effState.matchedGroupId));
            actBox.appendChild(jumpBtn);
          }
        } else if (card.status === "group_deleted") {
          actBox.innerHTML = `<span class="muted-note">该协作组已被删除</span>`;
        } else {
          actBox.innerHTML = `<span class="muted-note">已取消创建</span>`;
        }
        wrap.appendChild(bodyFrag);
      };
      drawInner();
      return wrap;
    }

    if (card.card_kind === "pref_confirm_card") {
      const items = card.items || [];
      const bodyDiv = document.createElement("div");
      bodyDiv.className = "form-stack";
      bodyDiv.innerHTML = `
        <span class="debug-card-tag">组件3：可勾选核对卡（个人偏好更新确认）</span>
        <strong class="card-head-title">${esc(card.title || "个人偏好修改确认")}</strong>
        <div class="form-stack pcc-items"></div>
        <div class="inline-btns pcc-actions"></div>
      `;
      const itemsBox = $(".pcc-items", bodyDiv);
      items.forEach((it, idx) => {
        const row = document.createElement("label");
        row.className = "compact-step-row check-field";
        row.style.alignItems = "flex-start";
        const mu = it.model_update && typeof it.model_update === "object" ? it.model_update : null;
        const muBadge = mu ? `<span class="role-pill" style="margin-left:4px">${mu.append_md || mu.custom_md ? "模型偏好 + 注意事项" : "模型偏好"}</span>` : "";
        const muMdPreview =
          mu && (mu.append_md || mu.custom_md)
            ? `<details class="thought-fold" style="margin-top:4px"><summary style="font-size:11px">查看拟补充的注意事项内容</summary><pre class="payload-raw-pre" style="margin-top:4px;font-size:11px"><code>${esc(mu.append_md || mu.custom_md)}</code></pre></details>`
            : "";
        row.innerHTML = `
          <input type="checkbox" class="pcc-chk" data-idx="${idx}" ${it.checked !== false ? "checked" : ""} ${isPending ? "" : "disabled"}>
          <div>
            <div><strong>【${esc(it.topic || "偏好更新")}】</strong>${muBadge} ${esc(it.after || "")}</div>
            <div class="mcard-meta">原内容：${esc(it.before || "无")} · 原因：${esc(it.reason || "近期对话反馈")}</div>
            ${muMdPreview}
          </div>
        `;
        itemsBox.appendChild(row);
      });
      const actBox = $(".pcc-actions", bodyDiv);
      const isModelCard = card.card_scope === "model_preference";
      if (isPending) {
        const okBtn = document.createElement("button");
        okBtn.type = "button";
        okBtn.className = "primary-send-btn";
        okBtn.textContent = isModelCard ? "确认写入模型偏好与档案" : "确认写入《我的个人偏好》";
        okBtn.addEventListener("click", () =>
          runCardAction(actBox, okBtn, { busyText: "写入中…", doneText: "✓ 已写入" }, async () => {
            const chks = $$(".pcc-chk", bodyDiv);
            const nextItems = items.map((it, i) => ({ ...it, checked: chks[i] ? chks[i].checked : true }));
            await api(`/api/butler/cards/${bmsg.id}`, {
              method: "POST",
              body: { action: "confirm", items: nextItems, summary_after: card.summary_after },
            });
            toast(isModelCard ? "已更新模型偏好与注意事项，下一轮调用生效" : "已更新《我的个人偏好》，各组下一轮自动生效");
          })
        );
        const cancelBtn = document.createElement("button");
        cancelBtn.type = "button";
        cancelBtn.className = "ghost-sm-btn";
        cancelBtn.textContent = "暂不修改";
        cancelBtn.addEventListener("click", () =>
          runCardAction(actBox, cancelBtn, { busyText: "取消中…", doneText: "已取消" }, () =>
            api(`/api/butler/cards/${bmsg.id}`, { method: "POST", body: { action: "cancel" } })
          )
        );
        actBox.append(okBtn, cancelBtn);
      } else {
        actBox.innerHTML =
          effState.status === "superseded"
            ? `<span class="muted-note">该建议已被后续方案替代</span>`
            : card.status === "confirmed"
              ? `<span class="verify-badge-ok">✓ 已写入个人偏好（下一轮生效）</span>`
              : `<span class="verify-badge-muted">已暂不修改</span>`;
      }
      wrap.appendChild(bodyDiv);
      return wrap;
    }

    if (card.card_kind === "score_card") {
      let curScore = Number(card.score || 8);
      const bodyDiv = document.createElement("div");
      bodyDiv.className = "form-stack";
      bodyDiv.innerHTML = `
        <span class="debug-card-tag">组件5：刻度打分条（1~10 分体验打分）</span>
        <strong>${esc(card.question || "偏好贴合度打分")}</strong>
        <div class="mcard-meta">${esc(card.low_label || "1分")} — ${esc(card.high_label || "10分")}</div>
        <div class="score-scale-row"></div>
        <input type="text" class="sc-comment pill-input-sm" placeholder="可选：补充哪一点遵守得不好或希望改进…" value="${esc(card.comment || "")}" ${isPending ? "" : "disabled"}>
        <div class="inline-btns sc-actions"></div>
      `;
      const scaleRow = $(".score-scale-row", bodyDiv);
      const renderNums = () => {
        scaleRow.innerHTML = "";
        for (let n = 1; n <= 10; n++) {
          const b = document.createElement("button");
          b.type = "button";
          b.className = `score-num-btn${n === curScore ? " selected" : ""}`;
          b.textContent = String(n);
          b.disabled = !isPending;
          b.addEventListener("click", () => {
            curScore = n;
            renderNums();
          });
          scaleRow.appendChild(b);
        }
      };
      renderNums();
      const actBox = $(".sc-actions", bodyDiv);
      if (isPending) {
        const subBtn = document.createElement("button");
        subBtn.type = "button";
        subBtn.className = "primary-xs-btn";
        subBtn.textContent = "提交评分";
        subBtn.addEventListener("click", () =>
          runCardAction(actBox, subBtn, { busyText: "提交中…", doneText: "✓ 已评分" }, async () => {
            await api(`/api/butler/cards/${bmsg.id}`, {
              method: "POST",
              body: { action: "confirm", score: curScore, comment: $(".sc-comment", bodyDiv).value.trim() },
            });
            toast("感谢反馈，全局管家已记录评分");
          })
        );
        actBox.appendChild(subBtn);
      } else {
        actBox.innerHTML = `<span class="verify-badge-ok">✓ 已提交评分：${curScore} / 10 分</span>`;
      }
      wrap.appendChild(bodyDiv);
      return wrap;
    }

    // Workflow Skill Inline Setup Card 1: Local AI Scan & Connection Status
    if (card.card_kind === "butler_scan_card") {
      wrap.classList.add("butler-setup-card");
      const bodyDiv = document.createElement("div");
      bodyDiv.className = "form-stack";
      const renderScanBody = () => {
        const sorted = sortSoftwaresByConnection(STATE.softwares || []);
        const connList = sorted.filter((s) => s.status === "connected");
        const loginList = sorted.filter((s) => s.status === "needs_login" || s.status === "unavailable");
        const otherCount = Math.max(0, sorted.length - connList.length - loginList.length);
        bodyDiv.innerHTML = `
          <div class="butler-setup-head">
            <div>
              <span class="butler-setup-badge">本机扫描与连接</span>
              <strong>${esc(card.title || "本机 AI 软件扫描与连接状态")}</strong>
            </div>
            <div class="inline-btns">
              <button type="button" class="primary-xs-btn js-bscan-rescan">重新扫描本机</button>
              <button type="button" class="ghost-xs-btn js-bscan-open-models">打开模型管理 →</button>
            </div>
          </div>
          ${card.subtitle ? `<div class="mcard-meta">${esc(card.subtitle)}</div>` : ""}
          <div class="butler-scan-summary">
            <span class="verify-badge-ok">已连接 ${connList.length} 款</span>
            ${loginList.length ? `<span class="butler-setup-warn-pill">待登录/待检查 ${loginList.length} 款</span>` : ""}
            ${otherCount ? `<span class="muted-note">未安装 ${otherCount} 款（已折叠）</span>` : ""}
          </div>
          <div class="butler-scan-list">
            ${
              connList.length + loginList.length === 0
                ? `<div class="muted-note">暂未检测到已登录的本机 AI 软件，可直接点下方按钮通过 API 密钥接入首个模型。</div>`
                : [...connList, ...loginList]
                    .map((s) => {
                      const ok = s.status === "connected";
                      const mCount = (s.enabled_models || s.models || []).length;
                      return `
                        <div class="butler-scan-row">
                          <div>
                            <strong><span class="status-dot ${ok ? "ok" : "warn"}"></span> ${esc(s.name)}</strong>
                            <div class="mcard-meta">${esc(s.status_detail || (ok ? `可用模型 ${mCount} 个` : "需登录或配置"))}</div>
                          </div>
                          <div class="inline-btns">
                            ${
                              ok
                                ? `<span class="verify-badge-ok">可用</span>`
                                : `<button type="button" class="ghost-xs-btn js-bscan-login" data-swid="${esc(s.id)}">去登录</button>
                                   <button type="button" class="secondary-xs-btn js-bscan-check" data-swid="${esc(s.id)}">检测</button>`
                            }
                          </div>
                        </div>`;
                    })
                    .join("")
            }
          </div>
          <div class="inline-btns butler-setup-foot" style="flex-wrap:wrap">
            ${
              card.show_api_shortcut !== false
                ? `<button type="button" class="secondary-xs-btn js-bscan-toggle-api">+ 填写 API 密钥接入云端模型</button>`
                : ""
            }
            ${
              card.show_wechat_shortcut
                ? `<button type="button" class="secondary-xs-btn js-bscan-launch-wx">去绑定微信远程通道 →</button>`
                : ""
            }
            ${
              card.workflow_id
                ? `<button type="button" class="ghost-xs-btn js-bscan-wf-done" data-wfid="${esc(card.workflow_id)}">标记引导已完成</button>`
                : ""
            }
          </div>
          <div class="js-bscan-inline-api-slot" hidden></div>
        `;

        $(".js-bscan-rescan", bodyDiv)?.addEventListener("click", async (ev) => {
          const btn = ev.currentTarget;
          btn.disabled = true;
          btn.textContent = "扫描中…";
          try {
            const r = await api("/api/softwares/scan", { method: "POST", body: {} });
            if (r.softwares) STATE.softwares = r.softwares;
            renderButlerHeaderSelectors();
            renderScanBody();
            toast("本机 AI 软件扫描完成");
          } catch (err) {
            toast(err.message || "扫描失败");
          } finally {
            btn.disabled = false;
          }
        });

        $(".js-bscan-open-models", bodyDiv)?.addEventListener("click", () => {
          openSettingsCenter("models", { highlightSelector: "#swmgr-left-list" });
        });

        $$(".js-bscan-login", bodyDiv).forEach((btn) => {
          btn.addEventListener("click", async () => {
            const r = await api(`/api/softwares/${encodeURIComponent(btn.dataset.swid)}/login`, { method: "POST" });
            toast(r.hint || "请完成登录后点击「检测」", 4500);
          });
        });

        $$(".js-bscan-check", bodyDiv).forEach((btn) => {
          btn.addEventListener("click", async () => {
            btn.disabled = true;
            btn.textContent = "检测中…";
            try {
              const r = await api("/api/softwares/scan", { method: "POST", body: { sw_id: btn.dataset.swid } });
              if (r.softwares) STATE.softwares = r.softwares;
              renderButlerHeaderSelectors();
              renderScanBody();
              toast("单项连接检测已完成");
            } catch (err) {
              toast(err.message || "检测失败");
            }
          });
        });

        $(".js-bscan-toggle-api", bodyDiv)?.addEventListener("click", () => {
          const slot = $(".js-bscan-inline-api-slot", bodyDiv);
          if (!slot) return;
          slot.hidden = !slot.hidden;
          if (!slot.hidden && !slot.dataset.mounted) {
            slot.dataset.mounted = "1";
            slot.appendChild(buildInlineApiKeyForm({ preset: "deepseek_api", onSaved: () => renderScanBody() }));
          }
        });

        $(".js-bscan-launch-wx", bodyDiv)?.addEventListener("click", async () => {
          const r = await api("/api/workflows/wf_wechat_channel_setup/run", { method: "POST", body: {} });
          if (r.tools_catalog) STATE.toolsCatalog = r.tools_catalog;
          if (r.message && !STATE.butlerMessages.some((m) => m.id === r.message.id)) {
            STATE.butlerMessages.push(r.message);
            renderButlerChat();
          }
        });

        $(".js-bscan-wf-done", bodyDiv)?.addEventListener("click", async (ev) => {
          const wid = ev.currentTarget.dataset.wfid;
          const r = await api("/api/tools/workflow-state", { method: "POST", body: { workflow_id: wid, status: "completed" } });
          if (r.tools_catalog) STATE.toolsCatalog = r.tools_catalog;
          toast("已标记首次引导完成，后续仍可在「4. Tools → Workflow Skills」随时重跑");
          ev.currentTarget.textContent = "✓ 已完成";
          ev.currentTarget.disabled = true;
        });
      };
      renderScanBody();
      wrap.appendChild(bodyDiv);
      return wrap;
    }

    // Workflow Skill Inline Setup Card 2: Encrypted Local API Key Quick-Add
    if (card.card_kind === "butler_api_key_card") {
      wrap.classList.add("butler-setup-card");
      const bodyDiv = document.createElement("div");
      bodyDiv.className = "form-stack";
      bodyDiv.innerHTML = `
        <div class="butler-setup-head">
          <div>
            <span class="butler-setup-badge is-secure">本地加密直连 · 密钥不经过 AI</span>
            <strong>${esc(card.title || "安全接入兼容 API 接口")}</strong>
          </div>
        </div>
        ${card.subtitle ? `<div class="mcard-meta">${esc(card.subtitle)}</div>` : ""}
      `;
      bodyDiv.appendChild(buildInlineApiKeyForm({ preset: card.preset || "" }));
      wrap.appendChild(bodyDiv);
      return wrap;
    }

    // Workflow Skill Inline Setup Card 3: Inline WeChat QR Bind / Rebind & Test
    if (card.card_kind === "butler_wechat_card") {
      wrap.classList.add("butler-setup-card");
      const bodyDiv = document.createElement("div");
      bodyDiv.className = "form-stack";
      let localQr = null;
      let localPollTimer = null;
      const stopLocalQrPoll = () => {
        if (localPollTimer) {
          clearTimeout(localPollTimer);
          localPollTimer = null;
        }
      };

      const renderWxCardBody = () => {
        const wx = STATE.wechatOpenclaw || { status: "disconnected", has_token: false };
        const isConn = wx.status === "connected" && wx.has_token;
        const qrHtml = (() => {
          if (!localQr) return "";
          const svg = localQr.qr_content && window.UniTableQrLocal ? window.UniTableQrLocal.renderQrSvg(localQr.qr_content, 176) : "";
          const stTxt =
            localQr.status === "scaned"
              ? "已扫码，请在手机微信上点击「确认登录」…"
              : localQr.status === "expired"
                ? "二维码已过期，请重新生成。"
                : localQr.status === "error"
                  ? localQr.error || "连接异常"
                  : "请用手机微信「扫一扫」完成绑定（二维码完全在本地浏览器生成）";
          return `
            <div class="butler-wx-qr-wrap">
              <div class="wx-qr-svg-wrap">${svg || `<div class="muted-note">无法生成二维码</div>`}</div>
              <div class="wx-qr-info">
                <strong>${esc(stTxt)}</strong>
                <div class="mcard-meta">微信官方 OpenClaw（iLink）扫码通道</div>
                <div class="inline-btns" style="margin-top:8px">
                  <button type="button" class="secondary-xs-btn js-bwx-qr-start">重新生成二维码</button>
                  <button type="button" class="ghost-xs-btn js-bwx-qr-cancel">取消</button>
                </div>
              </div>
            </div>`;
        })();

        bodyDiv.innerHTML = `
          <div class="butler-setup-head">
            <div class="inline-btns">
              <span class="butler-setup-badge">微信远程通道</span>
              <strong>${esc(card.title || "微信（OpenClaw 官方通道）绑定与管理")}</strong>
              <span class="${isConn ? "verify-badge-ok" : "ext-status-off"}">${isConn ? "已连接" : "未绑定"}</span>
            </div>
          </div>
          ${card.subtitle ? `<div class="mcard-meta">${esc(card.subtitle)}</div>` : ""}
          <div class="butler-wx-status-box">
            ${
              isConn
                ? `<div>机器人标识：<code>${esc(wx.bot_id_masked || "-")}</code> · 绑定本人：<code>${esc(wx.owner_user_masked || "-")}</code></div>
                   <div class="mcard-meta" style="margin-top:3px">${
                     wx.owner_has_reply_channel
                       ? "✓ 回复令牌已就绪（可主动接收提醒与远程审批）"
                       : "提示：请先用绑定好的手机微信给该机器人发任意一条消息，即可建立主动回复通道"
                   }${wx.last_poll_at ? ` · 最近拉取：${esc(wx.last_poll_at)}` : ""}</div>`
                : `<div class="mcard-meta">绑定后可在手机微信随时查询协作组进展、审批高风险操作，并接收重要提醒。</div>`
            }
          </div>
          ${qrHtml}
          <div class="inline-btns butler-setup-foot" style="flex-wrap:wrap">
            <button type="button" class="primary-xs-btn js-bwx-qr-start">${isConn ? "重新扫码换绑" : "生成微信绑定二维码"}</button>
            ${
              isConn
                ? `<button type="button" class="secondary-xs-btn js-bwx-send-test">发测试消息到我的微信</button>
                   <button type="button" class="ghost-xs-btn js-bwx-disconnect">断开并清除凭证</button>`
                : ""
            }
            ${
              card.show_notifications_jump !== false
                ? `<button type="button" class="ghost-xs-btn js-bwx-jump-notif">前往通知顺序设置 →</button>`
                : ""
            }
            <button type="button" class="ghost-xs-btn js-bwx-jump-ext">打开完整微信配置 →</button>
          </div>
        `;

        const triggerQr = async (btn) => {
          stopLocalQrPoll();
          btn.disabled = true;
          const oldTxt = btn.textContent;
          btn.textContent = "申请二维码…";
          try {
            const r = await api("/api/external-tools/wechat/qr/start", { method: "POST", body: {} });
            localQr = { qrcode: r.qrcode, qr_content: r.qr_content, status: r.status || "wait", error: "" };
            renderWxCardBody();
            const pollTick = async () => {
              if (!localQr || localQr.qrcode !== r.qrcode) return;
              try {
                const pr = await api(`/api/external-tools/wechat/qr/poll?qrcode=${encodeURIComponent(r.qrcode)}`);
                if (!localQr || localQr.qrcode !== r.qrcode) return;
                localQr.status = pr.status || "wait";
                if (pr.status === "confirmed") {
                  stopLocalQrPoll();
                  localQr = null;
                  if (pr.wechat) STATE.wechatOpenclaw = pr.wechat;
                  toast("微信扫码绑定成功！记得用手机微信给机器人发一条消息以激活主动提醒", 5000);
                  renderWxCardBody();
                  return;
                }
                if (pr.status === "expired") {
                  stopLocalQrPoll();
                  renderWxCardBody();
                  return;
                }
                renderWxCardBody();
                localPollTimer = setTimeout(pollTick, 650);
              } catch (err) {
                if (!localQr) return;
                localQr.status = "error";
                localQr.error = err.message || "轮询扫码状态失败";
                stopLocalQrPoll();
                renderWxCardBody();
              }
            };
            localPollTimer = setTimeout(pollTick, 500);
          } catch (err) {
            toast(err.message || "生成微信二维码失败");
            btn.disabled = false;
            btn.textContent = oldTxt;
          }
        };

        $$(".js-bwx-qr-start", bodyDiv).forEach((btn) => btn.addEventListener("click", () => triggerQr(btn)));
        $(".js-bwx-qr-cancel", bodyDiv)?.addEventListener("click", () => {
          stopLocalQrPoll();
          localQr = null;
          renderWxCardBody();
        });
        $(".js-bwx-send-test", bodyDiv)?.addEventListener("click", async (ev) => {
          const btn = ev.currentTarget;
          btn.disabled = true;
          btn.textContent = "发送中…";
          try {
            const r = await api("/api/external-tools/wechat/send-test", { method: "POST", body: {} });
            if (r.wechat) STATE.wechatOpenclaw = r.wechat;
            toast(r.ok ? "测试消息已发送到你的微信" : r.error || "发送失败");
          } catch (err) {
            toast(err.message || "发送测试消息失败");
          } finally {
            renderWxCardBody();
          }
        });
        $(".js-bwx-disconnect", bodyDiv)?.addEventListener("click", async (ev) => {
          const btn = ev.currentTarget;
          btn.disabled = true;
          try {
            stopLocalQrPoll();
            localQr = null;
            const r = await api("/api/external-tools/wechat/disconnect", { method: "POST", body: {} });
            if (r.wechat) STATE.wechatOpenclaw = r.wechat;
            if (r.tools_catalog) STATE.toolsCatalog = r.tools_catalog;
            toast("已断开微信绑定并清除本机凭证");
            renderWxCardBody();
          } catch (err) {
            toast(err.message || "断开失败");
            btn.disabled = false;
          }
        });
        $(".js-bwx-jump-notif", bodyDiv)?.addEventListener("click", () => {
          openSettingsCenter("notifications", { highlightSelector: "#uc-channel-list" });
        });
        $(".js-bwx-jump-ext", bodyDiv)?.addEventListener("click", () => {
          openSettingsCenter("tools", { subtab: "external", highlightSelector: ".ext-connector-card" });
        });
      };

      renderWxCardBody();
      wrap.appendChild(bodyDiv);
      return wrap;
    }

    // Workflow Skill Inline Setup Card 4: Settings Jump & Highlight Spotlight
    if (card.card_kind === "butler_settings_jump_card") {
      wrap.classList.add("butler-setup-card");
      const bodyDiv = document.createElement("div");
      bodyDiv.className = "form-stack";
      const targets = Array.isArray(card.targets) ? card.targets : [];
      bodyDiv.innerHTML = `
        <div class="butler-setup-head">
          <div>
            <span class="butler-setup-badge">直达定位</span>
            <strong>${esc(card.title || "直达对应设置项")}</strong>
          </div>
        </div>
        ${card.subtitle ? `<div class="mcard-meta">${esc(card.subtitle)}</div>` : ""}
        <div class="inline-btns butler-setup-foot" style="flex-wrap:wrap">
          ${targets
            .map(
              (tg, idx) =>
                `<button type="button" class="${idx === 0 ? "primary-xs-btn" : "secondary-xs-btn"} js-bjump-btn" data-tidx="${idx}">${esc(tg.label || "前往对应设置 →")}</button>`
            )
            .join("")}
        </div>
      `;
      $$(".js-bjump-btn", bodyDiv).forEach((btn) => {
        btn.addEventListener("click", () => {
          const tg = targets[Number(btn.dataset.tidx)];
          if (!tg) return;
          openSettingsCenter(tg.section || "models", {
            subtab: tg.subtab || "",
            highlightSelector: tg.highlightSelector || "",
          });
        });
      });
      wrap.appendChild(bodyDiv);
      return wrap;
    }

    return wrap;
  }

  function buildInlineApiKeyForm(opts = {}) {
    const box = document.createElement("div");
    box.className = "butler-api-inline-form";
    const presets = [
      { id: "deepseek_api", label: "DeepSeek API", name: "DeepSeek API", url: "https://api.deepseek.com/v1", fmt: "openai" },
      { id: "anthropic", label: "Anthropic Claude", name: "Anthropic Claude API", url: "https://api.anthropic.com/v1", fmt: "anthropic" },
      { id: "volcengine", label: "豆包 / 火山方舟", name: "豆包 / 火山方舟", url: "https://ark.cn-beijing.volces.com/api/v3", fmt: "openai" },
      { id: "hunyuan", label: "腾讯混元", name: "腾讯混元", url: "https://api.hunyuan.cloud.tencent.com/v1", fmt: "openai" },
      { id: "openrouter", label: "OpenRouter", name: "OpenRouter", url: "https://openrouter.ai/api/v1", fmt: "openai" },
      { id: "xai", label: "xAI Grok", name: "xAI Grok API", url: "https://api.x.ai/v1", fmt: "openai" },
      { id: "ollama", label: "Ollama 本地", name: "Ollama 本地", url: "http://127.0.0.1:11434/v1", fmt: "openai" },
      { id: "lmstudio", label: "LM Studio 本地", name: "LM Studio 本地", url: "http://127.0.0.1:1234/v1", fmt: "openai" },
    ];
    box.innerHTML = `
      <div class="inline-btns" style="flex-wrap:wrap;margin-bottom:8px">
        ${presets.map((p) => `<button type="button" class="qcollab-pill-btn js-bapi-preset" data-pid="${esc(p.id)}">${esc(p.label)}</button>`).join("")}
      </div>
      <div class="grid-2col">
        <label class="form-field"><span>名称</span><input type="text" class="js-bapi-name" placeholder="例如：DeepSeek API"></label>
        <label class="form-field"><span>接口地址</span><input type="text" class="js-bapi-url" autocorrect="off" autocapitalize="none" spellcheck="false" placeholder="https://api.deepseek.com/v1"></label>
      </div>
      <div class="grid-2col" style="margin-top:6px">
        <label class="form-field"><span>API 密钥（仅本机加密保存，不经 AI）</span><input type="password" class="js-bapi-key" placeholder="sk-..."></label>
        <label class="form-field"><span>接口格式</span>
          <select class="js-bapi-fmt">
            <option value="auto" selected>自动识别</option>
            <option value="openai">OpenAI 兼容</option>
            <option value="anthropic">Claude 原生</option>
          </select>
        </label>
      </div>
      <div class="form-field" style="margin-top:6px">
        <span>可用模型（可留空自动拉取，多个用逗号分隔）</span>
        <div class="input-with-btn">
          <input type="text" class="js-bapi-models" autocorrect="off" autocapitalize="none" spellcheck="false" placeholder="留空自动拉取，或填模型名">
          <button type="button" class="secondary-xs-btn js-bapi-probe">拉取模型</button>
        </div>
      </div>
      <div class="inline-btns" style="margin-top:8px">
        <button type="button" class="primary-xs-btn js-bapi-save">测试并连接</button>
        <span class="mcard-meta js-bapi-status"></span>
      </div>
    `;

    const applyPreset = (pid) => {
      const fromState = (STATE.apiPresets || []).find((x) => x.preset_id === pid);
      const fromLocal = presets.find((x) => x.id === pid);
      const p = fromState || fromLocal;
      if (!p) return;
      $(".js-bapi-name", box).value = p.name || fromLocal?.name || pid;
      $(".js-bapi-url", box).value = p.base_url || fromLocal?.url || "";
      $(".js-bapi-fmt", box).value = p.api_format || fromLocal?.fmt || "auto";
      if (Array.isArray(p.default_models) && p.default_models.length) {
        $(".js-bapi-models", box).value = p.default_models.join(", ");
      }
      $$(".js-bapi-preset", box).forEach((b) => b.classList.toggle("is-active", b.dataset.pid === pid));
    };

    $$(".js-bapi-preset", box).forEach((b) => b.addEventListener("click", () => applyPreset(b.dataset.pid)));
    if (opts.preset) applyPreset(opts.preset);

    $(".js-bapi-probe", box)?.addEventListener("click", async (ev) => {
      const btn = ev.currentTarget;
      const burl = $(".js-bapi-url", box).value.trim();
      if (!burl) return toast("请先填写接口地址");
      btn.disabled = true;
      btn.textContent = "拉取中…";
      try {
        const r = await api("/api/softwares/probe-models", {
          method: "POST",
          body: {
            base_url: burl,
            api_key: $(".js-bapi-key", box).value.trim(),
            api_format: $(".js-bapi-fmt", box).value || "auto",
          },
        });
        const ms = r.models || [];
        if (ms.length) {
          $(".js-bapi-models", box).value = ms.join(", ");
          toast(`已自动拉取 ${ms.length} 个模型`);
        } else {
          toast("接口未返回模型列表，可手动填模型名");
        }
      } catch (err) {
        toast(err.message || "拉取模型失败");
      } finally {
        btn.disabled = false;
        btn.textContent = "拉取模型";
      }
    });

    $(".js-bapi-save", box)?.addEventListener("click", async (ev) => {
      const btn = ev.currentTarget;
      const burl = $(".js-bapi-url", box).value.trim();
      if (!burl) return toast("请填写接口地址");
      btn.disabled = true;
      const stEl = $(".js-bapi-status", box);
      if (stEl) stEl.textContent = "正在加密保存并检测连通性…";
      try {
        const r = await api("/api/softwares/manual", {
          method: "POST",
          body: {
            name: $(".js-bapi-name", box).value.trim() || "兼容 API 接口",
            kind: "openai_api",
            base_url: burl,
            api_format: $(".js-bapi-fmt", box).value || "auto",
            models: $(".js-bapi-models", box).value.trim(),
            api_key: $(".js-bapi-key", box).value.trim(),
          },
        });
        if (r.softwares) STATE.softwares = r.softwares;
        $(".js-bapi-key", box).value = "";
        renderButlerHeaderSelectors();
        if (stEl) stEl.innerHTML = `<span class="verify-badge-ok">✓ 已加密保存并连上</span>`;
        toast("API 接口已安全保存到本机并完成连接");
        if (typeof opts.onSaved === "function") opts.onSaved(r);
      } catch (err) {
        if (stEl) stEl.textContent = err.message || "连接失败";
        toast(err.message || "保存接口失败");
      } finally {
        btn.disabled = false;
      }
    });

    return box;
  }

  function renderButlerRightPane() {
    // 1. Pending items
    const pendBox = $("#butler-pending-list");
    const pendCards = STATE.butlerMessages.filter((m) => getEffectiveButlerCardState(m).isPending);
    const pendNotes = (STATE.preferences && STATE.preferences.pending_notes) || [];
    if (pendCards.length === 0 && pendNotes.length === 0) {
      pendBox.textContent = "当前没有待确认事项";
    } else {
      pendBox.innerHTML = "";
      pendCards.forEach((m) => {
        const d = document.createElement("div");
        d.className = "consensus-row butler-pending-row";
        const jumpBtn = document.createElement("button");
        jumpBtn.type = "button";
        jumpBtn.className = "butler-pending-jump";
        jumpBtn.textContent = `待确认卡片：${m.card.title || m.card.group_name || "偏好体验打分"}`;
        jumpBtn.addEventListener("click", () => {
          CHAT_SCROLL.pause("butler");
          const row = document.getElementById(`butler-msg-${m.id}`);
          row?.scrollIntoView({ behavior: "smooth", block: "center" });
        });
        d.appendChild(jumpBtn);
        if (m.card.card_kind === "butler_group_card" || m.card.card_kind === "pref_confirm_card") {
          const disBtn = document.createElement("button");
          disBtn.type = "button";
          disBtn.className = "ghost-xs-btn";
          disBtn.textContent = "忽略";
          disBtn.title = "忽略此建议";
          disBtn.addEventListener("click", async () => {
            disBtn.disabled = true;
            await api(`/api/butler/cards/${m.id}`, { method: "POST", body: { action: "cancel" } });
            toast("已忽略该建议卡片");
          });
          d.appendChild(disBtn);
        }
        pendBox.appendChild(d);
      });
      if (pendNotes.length > 0) {
        const d = document.createElement("div");
        d.className = "consensus-row";
        d.textContent = `收集到 ${pendNotes.length} 条群内偏好观察，可点右侧「整理个人偏好」生成确认卡`;
        pendBox.appendChild(d);
      }
    }

    // 2. Preference summary
    const prefBox = $("#butler-pref-summary");
    if (prefBox && STATE.preferences) {
      prefBox.innerHTML = `
        <div class="mcard-meta" style="margin-bottom:4px">当前版本：${esc(STATE.preferences.version_label)}</div>
        <div>${esc(STATE.preferences.summary_text)}</div>
      `;
    }
    window.UniTableWorkbench?.renderButlerEnhancements();
  }

  // -------------------- Group Stage: 2-Row Compact Header (U-02, U-17) --------------------
  const DISPATCH_NAMES = {
    manual: "手动",
    plan: "按计划执行",
    decide: "代做常规决定",
    full: "全自动",
  };

  function renderGroupHeader() {
    const g = currentGroup();
    if (!g) return;
    $("#grp-header-name").textContent = g.name;
    $("#grp-header-name").title = g.name || "";
    $("#grp-header-goal").textContent = g.goal || "点击设置主目标";
    $("#btn-open-add-member").hidden = Boolean(g.archived);
    $("#btn-dispatch-trigger").disabled = Boolean(g.archived);
    $("#btn-pause-all").disabled = Boolean(g.archived);
    $("#lbl-dispatch-current").textContent = DISPATCH_NAMES[g.dispatch_mode] || "按计划执行";
    $$("#dispatch-popover .dispatch-opt").forEach((b) => {
      b.classList.toggle("active", b.dataset.mode === g.dispatch_mode);
    });

    const pauseBtn = $("#btn-pause-all");
    pauseBtn.dataset.paused = g.all_paused ? "1" : "0";
    pauseBtn.textContent = g.all_paused ? "恢复运行" : "全部暂停";

    // Filter popover member list
    const fmBox = $("#filter-member-list");
    fmBox.innerHTML = "";
    (g.members || []).forEach((m) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = `filter-opt${STATE.filterMode === `member:${m.id}` ? " active" : ""}`;
      b.textContent = `只看 ${m.name}（${m.role_title || "成员"}）`;
      b.addEventListener("click", () => {
        STATE.filterMode = `member:${m.id}`;
        const pop = $("#filter-popover");
        if (pop && pop.hidePopover) pop.hidePopover();
        renderGroupChat(false);
        renderGroupHeader();
      });
      fmBox.appendChild(b);
    });
    $$("#filter-popover .filter-opt[data-filter]").forEach((b) => {
      b.classList.toggle("active", STATE.filterMode === b.dataset.filter);
    });

    // Visible active filter badge + 1-click clear on header filter button (X-08)
    const filterBtn = $("#btn-filter-trigger");
    if (filterBtn) {
      const isFiltered = STATE.filterMode && STATE.filterMode !== "all";
      filterBtn.classList.toggle("is-active-filter", Boolean(isFiltered));
      if (!isFiltered) {
        filterBtn.innerHTML = `<span>筛选</span> <span class="hdr-chev" aria-hidden="true">▾</span>`;
      } else {
        let fLabel = "待我处理";
        if (STATE.filterMode.startsWith("member:")) {
          const mid = STATE.filterMode.slice("member:".length);
          const fm = (g.members || []).find((x) => x.id === mid);
          fLabel = fm ? `@${fm.name}` : "指定成员";
        }
        filterBtn.innerHTML = `<span>筛选：${esc(fLabel)}</span> <span class="filter-clear-x" title="恢复显示全部消息" aria-label="清除消息筛选">×</span>`;
        $(".filter-clear-x", filterBtn)?.addEventListener("click", (ev) => {
          ev.preventDefault();
          ev.stopPropagation();
          STATE.filterMode = "all";
          renderGroupChat(false);
          renderGroupHeader();
        });
      }
    }

    // Archived read-only banner (U-14)
    $("#archived-readonly-banner").hidden = !g.archived;
    $("#group-composer-form").hidden = Boolean(g.archived);

    // Row 2: Either Normal Task Status + Busy Ticker OR Orange Approval Bar (U-17)
    const apQueue = Array.isArray(g.pending_approvals) ? g.pending_approvals : g.pending_approval ? [g.pending_approval] : [];
    const ap = g.pending_approval || apQueue[0] || null;
    if (ap) {
      $("#header-row-2-normal").hidden = true;
      $("#header-row-2-approval").hidden = false;
      const moreCnt = Math.max(0, apQueue.length - 1);
      $("#ap-member-name").textContent = `${ap.member_name || "成员"}${moreCnt > 0 ? `（另有 ${moreCnt} 项待批）` : ""}`;
      $("#ap-cmd-short").textContent = (ap.command || "").slice(0, 56);
      $("#ap-cmd-full").textContent = ap.command || "";
      $("#ap-cwd").textContent = ap.cwd || g.folder_path || "";
      $("#ap-reason").textContent = ap.reason || "该命令涉及修改系统或删除操作，需你确认后执行";
    } else {
      $("#header-row-2-normal").hidden = false;
      $("#header-row-2-approval").hidden = true;
      $("#ap-detail-panel").hidden = true;
      $("#grp-status-dot").className = `status-dot ${g.dot_state || "idle"}`;
      $("#grp-status-text").textContent = g.status_text || "等待开工";

      // Busy members brief ticker (<=12 chars action_text + live elapsed timer)
      const ticker = $("#grp-member-ticker");
      ticker.innerHTML = "";
      const grpMsgs = STATE.groupMessages[g.id] || [];
      const busy = (g.members || []).filter((m) => m.state === "running" || m.state === "waiting_write");
      busy.slice(0, 3).forEach((m) => {
        const activeMsg = [...grpMsgs].reverse().find((x) => x.sender_id === m.id && x.exec_meta && x.exec_meta.active);
        const stAt = activeMsg && activeMsg.exec_meta && activeMsg.exec_meta.started_at ? Number(activeMsg.exec_meta.started_at) : 0;
        const initElap = stAt > 0 ? ` · ${formatDurationClock(Math.max(0, Date.now() / 1000 - stAt))}` : "";
        const chip = document.createElement("span");
        chip.className = "ticker-chip";
        chip.innerHTML = `<span class="status-dot running"></span><span>${esc(m.name)}：${esc((m.action_text || "运行中").slice(0, 12))}</span>${stAt > 0 ? `<span data-ticker-started="${stAt}" style="font-variant-numeric:tabular-nums">${esc(initElap)}</span>` : ""}`;
        ticker.appendChild(chip);
      });

      // Members popover grid
      const members = g.members || [];
      $("#lbl-members-count").textContent = `成员 (${members.length})`;
      const grid = $("#members-popover-grid");
      grid.innerHTML = "";
      members.forEach((m) => {
        const card = document.createElement("div");
        card.className = "mcard-item";
        const mSw = swById(m.sw_id);
        const permCn = m.perm === "exec" ? "能执行命令" : m.perm === "write" ? "能改文件" : "只能看";
        const stateCn =
          m.state === "running"
            ? `运行中（${m.action_text || "处理中"}）`
            : m.state === "waiting_write"
            ? m.action_text || "排队等写"
            : m.state === "paused"
            ? "已暂停"
            : m.state === "disconnected"
            ? "未连接"
            : "空闲";
        const isPm = m.role_kind === "pm";
        const isIso = m.workspace_mode === "isolated";
        const dutyTxt = formatDisplayDuty(m.role_title, m);
        const modBadge = formatCompactModelAndEffort(m.model, m.effort, mSw);
        const quotaPillHtml = buildMemberQuotaBadgeHtml(mSw, m.model);
        const showIdentityPill =
          (m.is_owner && m.name !== "群主")
            ? `<span class="identity-pill is-owner">群主</span>`
            : (isPm && m.name !== "项目经理")
            ? `<span class="identity-pill is-pm">项目经理</span>`
            : m.is_temp
            ? `<span class="identity-pill is-temp">临时</span>`
            : "";
        card.innerHTML = `
          <div class="mcard-top">
            <div class="mcard-top-id">
              ${renderBrandAvatarHtml({
                swId: m.sw_id,
                swObj: mSw,
                model: m.model,
                fallbackText: m.name,
                size: "sm",
                memberObj: m,
                clickable: true,
                title: `点击打开「${m.name}」成员设置`,
                ariaLabel: `打开 ${m.name} 设置`,
                extraClass: "mcard-av-btn",
              })}
              <strong class="mcard-name-txt">${m.is_owner ? OWNER_CROWN_SVG : ""}${esc(m.name)}</strong>
              ${showIdentityPill}
            </div>
            ${modBadge.label ? `<span class="model-short-pill" title="${esc(modBadge.fullTitle)}">${esc(modBadge.label)}</span>` : ""}
          </div>
          ${dutyTxt ? `<div class="mcard-duty-line" title="${esc(dutyTxt)}">${esc(dutyTxt)}</div>` : ""}
          <div class="mcard-meta">${renderPermMicroIconHtml(m.perm)}<span>${permCn}</span>${isIso ? ` · <span class="state-micro-pill is-iso">独立副本</span>` : ""} · ${esc(stateCn)}${(m.queue || []).length ? ` · 排队 ${m.queue.length} 条` : ""}${m.usage_tokens ? ` · 耗 ${fmtTok(m.usage_tokens)}` : ""}${quotaPillHtml ? ` ${quotaPillHtml}` : ""}</div>
          <div class="inline-btns" style="margin-top:4px;flex-wrap:wrap">
            <button type="button" class="ghost-xs-btn m-btn-edit">设置</button>
            <button type="button" class="ghost-xs-btn m-btn-dialogs">对话记录</button>
            <button type="button" class="ghost-xs-btn m-btn-native">原软件打开</button>
            ${
              m.state === "running"
                ? `<button type="button" class="warn-xs-btn m-btn-stop">停止</button>`
                : ""
            }
          </div>
        `;
        const openThisSettings = () => {
          const pop = $("#members-popover");
          if (pop && pop.hidePopover) pop.hidePopover();
          openMemberSettingsModal(m.id);
        };
        $(".mcard-av-btn", card)?.addEventListener("click", openThisSettings);
        $(".m-btn-edit", card).addEventListener("click", openThisSettings);
        $(".m-btn-dialogs", card).addEventListener("click", () => {
          const pop = $("#members-popover");
          if (pop && pop.hidePopover) pop.hidePopover();
          openMemberDialogsModal(m.id);
        });
        $(".m-btn-native", card).addEventListener("click", () => {
          const pop = $("#members-popover");
          if (pop && pop.hidePopover) pop.hidePopover();
          openMemberInNativeApp(m.id);
        });
        const stopBtn = $(".m-btn-stop", card);
        if (stopBtn) {
          stopBtn.addEventListener("click", async () => {
            await api(`/api/members/${m.id}`, { method: "PATCH", body: { state: "idle" } });
          });
        }
        grid.appendChild(card);
      });
    }
    updateInterruptButtonState();
    window.UniTableWorkbench?.renderGroupHeaderEnhancements();
  }

  async function openMemberInNativeApp(memberId) {
    const g = currentGroup();
    const mem = g && (g.members || []).find((x) => x.id === memberId);
    if (mem && mem.sw_id === "antigravity" && mem.state === "running") {
      toast("该成员正在运行中，建议等本轮空闲后再在终端打开，避免占用同一会话锁", 4500);
    }
    const r = await api(`/api/members/${memberId}/open-native`, { method: "POST" });
    const btns = [{ id: "close", label: "知道了", cls: "ghost-sm-btn" }];
    if (r.cli_cmd) {
      btns.unshift({ id: "copy", label: "复制终端恢复命令", cls: "primary-xs-btn" });
    }
    const extraLockTip =
      mem && mem.sw_id === "antigravity"
        ? "\n\n提醒：在系统终端查看完这通对话后，请连按两次 Ctrl+D 退出终端会话，再回群里继续派活，避免两边同时占用同一个会话记录。"
        : "";
    const ans = await showInlineAction({
      title: "已在原软件中打开项目文件夹",
      description: `${r.note || ""}${extraLockTip}${r.cli_cmd ? `\n\n终端恢复命令：${r.cli_cmd}` : ""}`,
      buttons: btns,
    });
    if (ans.choice === "copy" && r.cli_cmd) {
      const ok = await copyTextToClipboard(r.cli_cmd);
      toast(ok ? "已复制终端命令" : "复制失败，请手动选中复制");
    }
  }

  // -------------------- Low-Noise Group Chat Stream, Cards & Fold (U-03 ~ U-08, U-12) --------------------
  function renderGroupChat(scrollBottom, scrollOpts = {}) {
    const g = currentGroup();
    if (!g) return;
    const allMsgs = STATE.groupMessages[g.id] || [];
    let msgs = allMsgs;

    // Floating filter capsule (U-03)
    const capWrap = $("#floating-capsule-wrap");
    const cap = $("#floating-capsule");
    if (STATE.filterMode !== "all") {
      capWrap.hidden = false;
      let label = "当前正在按条件筛选消息";
      if (STATE.filterMode === "needs_me") {
        msgs = allMsgs.filter((m) => m.needs_me);
        label = `只看要我处理的事项（共 ${msgs.length} 条）`;
      } else if (STATE.filterMode.startsWith("member:")) {
        const mid = STATE.filterMode.split(":")[1];
        const mem = (g.members || []).find((x) => x.id === mid);
        msgs = allMsgs.filter((m) => m.sender_id === mid || (m.delivery && mem && m.delivery[mem.name]));
        label = `只看与 ${mem ? mem.name : "该成员"} 相关的消息（${msgs.length} 条）`;
      }
      cap.innerHTML = `<span class="icon-start filter-cap-txt">${esc(label)}</span><button type="button" class="link-xs-btn" id="btn-clear-filter">恢复显示全部</button>`;
      $("#btn-clear-filter", cap).addEventListener("click", () => {
        STATE.filterMode = "all";
        renderGroupChat(false);
        renderGroupHeader();
      });
    } else {
      capWrap.hidden = true;
    }

    const box = $("#group-chat-scroll");
    const sameGroup = box.dataset.renderedGroupId === String(g.id);
    const scrollSnap = CHAT_SCROLL.beforeRebuild("group");
    box.dataset.renderedGroupId = String(g.id);
    box.innerHTML = "";

    if (msgs.length === 0) {
      if (STATE.filterMode !== "all") {
        box.innerHTML = `<div class="ui-state-box" style="margin:24px auto;max-width:360px"><strong>当前筛选条件下暂无消息</strong><p>可以恢复查看全部群聊记录。</p><button type="button" class="primary-xs-btn js-empty-clear-filter">显示全部消息</button></div>`;
        $(".js-empty-clear-filter", box)?.addEventListener("click", () => {
          STATE.filterMode = "all";
          renderGroupChat(false);
          renderGroupHeader();
        });
      } else {
        box.innerHTML = `<div class="ui-state-box" style="margin:24px auto;max-width:380px"><strong>协作组已就绪</strong><p>在下方直接说出你的目标或想法，群主会自动梳理计划并协调成员分工。</p></div>`;
      }
    } else {
      msgs.forEach((m) => {
        box.appendChild(buildGroupMessageRow(g, m));
      });
    }

    window.UniTableWorkbench?.renderPinnedNeedsMeBar();
    CHAT_SCROLL.afterRebuild("group", scrollSnap, {
      forceBottom: Boolean(scrollBottom || !sameGroup),
      preserveScroll: sameGroup,
      isFullReply: Boolean(scrollOpts && scrollOpts.isFullReply),
      isStream: Boolean(scrollOpts && scrollOpts.isStream),
    });
  }

  function resolveMessageSenderMeta(g, m) {
    const isMine = m.sender_id === "user";
    const senderMem = !isMine ? (g.members || []).find((x) => x.id === m.sender_id) : null;
    const isButlerRelay = Boolean(m.exec_meta && m.exec_meta.butler_relay);
    const isDirectAudit = Boolean(m.exec_meta && m.exec_meta.direct_user_audit);
    const isSystemSender = !senderMem && (m.sender_id === "system" || m.sender_id === "butler" || isButlerRelay);
    const isRemovedMember = !isMine && !senderMem && !isSystemSender && Boolean(m.sender_id);
    const liveSwId = isButlerRelay ? "butler" : (senderMem && senderMem.sw_id) || m.sw_id;
    const sw = liveSwId && liveSwId !== "butler" ? swById(liveSwId) : null;
    const msgModelRaw = m.model_label || (senderMem && senderMem.model) || "";
    const msgEffortRaw =
      (m.exec_meta && m.exec_meta.model_effort) ||
      (senderMem && (!m.model_label || senderMem.model === m.model_label) ? senderMem.effort || "" : "");
    const compactModel = formatCompactModelAndEffort(msgModelRaw, msgEffortRaw, sw);
    const displayName = (senderMem && senderMem.name) || m.sender_name || "AI";
    return {
      isMine,
      senderMem,
      isButlerRelay,
      isDirectAudit,
      isSystemSender,
      isRemovedMember,
      liveSwId,
      sw,
      msgModelRaw,
      msgEffortRaw,
      compactModel,
      displayName,
    };
  }

  function buildMessageAvatarSlot(g, m, meta) {
    const { isMine, senderMem, isButlerRelay, isRemovedMember, liveSwId, sw, msgModelRaw, compactModel, displayName } = meta;
    const avatarClickable = !isMine && (Boolean(senderMem) || isButlerRelay || m.sender_id === "butler" || isRemovedMember);
    const avatarTip = senderMem
      ? `${g.archived ? "查看" : "点击打开"}「${displayName}」成员设置${sw ? `（${sw.name}${compactModel.label ? ` · ${compactModel.label}` : ""}）` : ""}`
      : isButlerRelay || m.sender_id === "butler"
      ? "点击前往全局管家"
      : isRemovedMember
      ? `${displayName}（已移出本协作组）`
      : "";

    const avWrap = document.createElement("div");
    avWrap.className = "msg-avatar-slot";
    avWrap.innerHTML = renderBrandAvatarHtml({
      swId: isMine ? "" : liveSwId,
      swObj: sw,
      model: msgModelRaw,
      fallbackText: displayName,
      size: "md",
      memberObj: senderMem,
      isRemoved: isRemovedMember,
      isMine,
      clickable: avatarClickable,
      title: avatarTip,
      ariaLabel: avatarTip || displayName,
    });
    const avBtn = $(".msg-avatar.is-clickable", avWrap);
    if (avBtn) {
      avBtn.addEventListener("click", () => {
        if (senderMem) {
          openMemberSettingsModal(senderMem.id);
        } else if (isButlerRelay || m.sender_id === "butler") {
          switchToButler();
        } else if (isRemovedMember) {
          toast(`「${displayName}」已移出本协作组，仅保留历史发言记录`);
        }
      });
    }
    return avWrap;
  }

  function buildAgentHeaderNode(g, m, meta) {
    const { senderMem, isButlerRelay, isDirectAudit, isRemovedMember, compactModel, displayName } = meta;
    const head = document.createElement("div");
    head.className = "agent-head-line";
    const isOwnerSender = Boolean((senderMem && senderMem.is_owner) || (!senderMem && m.sender_role === "群主"));
    const isPmSender = Boolean(senderMem && senderMem.role_kind === "pm");
    const isTempSender = Boolean(senderMem && senderMem.is_temp);
    const isIsoSender = Boolean(senderMem && senderMem.workspace_mode === "isolated");
    const dutyText = isButlerRelay || isDirectAudit
      ? ""
      : formatDisplayDuty((senderMem && senderMem.role_title) || m.sender_role || "", senderMem);

    const identityTagHtml = isButlerRelay
      ? `<span class="msg-audit-pill is-butler">${esc(m.sender_role || "全局管家转达")}</span>`
      : isDirectAudit
      ? `<span class="msg-audit-pill is-direct">${esc(m.sender_role || "成员直联留痕")}</span>`
      : isOwnerSender && displayName !== "群主"
      ? `<span class="identity-pill is-owner">群主</span>`
      : isPmSender && displayName !== "项目经理"
      ? `<span class="identity-pill is-pm">项目经理</span>`
      : isTempSender
      ? `<span class="identity-pill is-temp">临时</span>`
      : "";

    const modelPillHtml = compactModel.label
      ? `<span class="model-short-pill" title="${esc(compactModel.fullTitle)}">${esc(compactModel.label)}</span>`
      : "";
    const permIcoHtml = senderMem ? renderPermMicroIconHtml(senderMem.perm) : "";
    const isoPillHtml = isIsoSender
      ? `<span class="state-micro-pill is-iso" title="在独立工作副本中修改，完成后需合并到主目录">独立副本</span>`
      : "";
    const removedPillHtml = isRemovedMember ? `<span class="state-micro-pill is-removed">已移出</span>` : "";
    const stoppedPillHtml = m.interrupted ? `<span class="verify-badge-warn">已停止</span>` : "";
    const dutyHtml = dutyText
      ? `<span class="agent-duty-sep" aria-hidden="true">·</span><span class="agent-duty-text" title="${esc(dutyText)}">${esc(dutyText)}</span>`
      : "";
    const canMention = Boolean(senderMem && !g.archived);
    const nameNodeHtml = canMention
      ? `<button type="button" class="agent-name-btn${isOwnerSender ? " is-owner-name" : ""}" title="点击在输入框插入 @${esc(displayName)}">${isOwnerSender ? OWNER_CROWN_SVG : ""}<span>${esc(displayName)}</span></button>`
      : `<strong class="agent-name-strong${isOwnerSender ? " is-owner-name" : ""}">${isOwnerSender ? OWNER_CROWN_SVG : ""}${esc(displayName)}</strong>`;

    const filterActiveForThis = Boolean(senderMem && STATE.filterMode === `member:${senderMem.id}`);
    const filterOnlyBtnHtml = senderMem
      ? `<button type="button" class="head-filter-only-btn${filterActiveForThis ? " is-active" : ""}" aria-label="${filterActiveForThis ? `看全部（取消只看 ${esc(displayName)}）` : `只看它（${esc(displayName)}）`}" title="${filterActiveForThis ? "恢复显示全部消息" : `只看 ${esc(displayName)} 相关消息`}">${filterActiveForThis ? "看全部" : "只看它"}</button>`
      : "";
    const dislikeRecorded = Boolean(m.exec_meta && m.exec_meta.dislike_recorded);
    const canDislikeMem = Boolean(!isButlerRelay && !isDirectAudit && m.sender_id && m.sender_id !== "system" && (m.text || "").trim());
    const dislikeBtnHtml = canDislikeMem
      ? `<button type="button" class="head-filter-only-btn head-dislike-mem-btn${dislikeRecorded ? " is-active" : ""}" aria-label="${dislikeRecorded ? `已记入避雷（#${m.msg_no} ${esc(displayName)}）` : `记入避雷（#${m.msg_no} ${esc(displayName)}）`}" ${dislikeRecorded ? "disabled" : ""}>${dislikeRecorded ? "✓ 已记避雷" : "记入避雷"}</button>`
      : "";

    head.innerHTML = `
      <div class="agent-head-main">
        ${nameNodeHtml}
        ${identityTagHtml}
        ${modelPillHtml}
        ${permIcoHtml}
        ${isoPillHtml}
        ${removedPillHtml}
        ${stoppedPillHtml}
        ${dutyHtml}
      </div>
      <div class="agent-head-aside">
        ${dislikeBtnHtml}
        ${filterOnlyBtnHtml}
        <span class="agent-meta-muted">#${m.msg_no} · ${esc(m.time_str || "")}</span>
      </div>
    `;
    const nameBtn = $(".agent-name-btn", head);
    if (nameBtn && senderMem) {
      nameBtn.addEventListener("click", () => insertMentionIntoComposer(senderMem.name));
    }
    const dBtn = $(".head-dislike-mem-btn", head);
    if (dBtn && !dislikeRecorded) {
      dBtn.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        await runInlineBtnFeedback(dBtn, { busyText: "记录中…", doneText: "✓ 已记避雷", holdMs: 1200 }, async () => {
          const r = await api(`/api/groups/${g.id}/messages/${m.id}/dislike-memory`, {
            method: "POST",
            body: {},
          });
          if (r && r.ok) {
            m.exec_meta = Object.assign({}, m.exec_meta || {}, { dislike_recorded: true });
            dBtn.textContent = "✓ 已记避雷";
            dBtn.classList.add("is-active");
            dBtn.disabled = true;
            toast("已记入待确认避雷候选池，由全局管家汇总后供你勾选确认");
          }
        });
      });
    }
    const fBtn = $(".head-filter-only-btn", head);
    if (fBtn && senderMem) {
      fBtn.addEventListener("click", () => {
        STATE.filterMode = STATE.filterMode === `member:${senderMem.id}` ? "all" : `member:${senderMem.id}`;
        renderGroupChat(false);
        renderGroupHeader();
      });
    }
    return head;
  }

  function _memberVisualSig(mem) {
    if (!mem) return "";
    return [
      mem.name || "",
      mem.role_title || "",
      mem.sw_id || "",
      mem.perm || "",
      mem.role_kind || "",
      mem.workspace_mode || "",
      mem.state || "",
      mem.action_text || "",
      mem.is_owner ? "1" : "0",
      mem.is_temp ? "1" : "0",
      mem.model || "",
      mem.effort || "",
    ].join("|");
  }

  function syncGroupChatMemberVisuals(prevGroup, nextGroup) {
    if (!nextGroup) return;
    const box = $("#group-chat-scroll");
    if (!box || box.dataset.renderedGroupId !== String(nextGroup.id)) return;
    const archivedChanged = Boolean(prevGroup && Boolean(prevGroup.archived) !== Boolean(nextGroup.archived));
    const prevMap = new Map(((prevGroup && prevGroup.members) || []).map((m) => [m.id, _memberVisualSig(m)]));
    const nextMap = new Map(((nextGroup.members) || []).map((m) => [m.id, _memberVisualSig(m)]));
    const changedIds = new Set();
    for (const [id, sig] of prevMap.entries()) {
      if (nextMap.get(id) !== sig) changedIds.add(id);
    }
    for (const [id, sig] of nextMap.entries()) {
      if (prevMap.get(id) !== sig) changedIds.add(id);
    }
    if (!archivedChanged && changedIds.size === 0) return;

    const msgs = STATE.groupMessages[nextGroup.id] || [];
    const msgById = new Map(msgs.map((msg) => [String(msg.id || ""), msg]));
    $$(".msg-row.agent", box).forEach((row) => {
      const sid = row.dataset.senderId || "";
      if (!archivedChanged && !changedIds.has(sid)) return;
      const msg = msgById.get(String(row.dataset.msgId || ""));
      if (!msg) return;
      const meta = resolveMessageSenderMeta(nextGroup, msg);
      row.dataset.senderName = meta.displayName;
      const oldAv = $(".msg-avatar-slot", row);
      if (oldAv) oldAv.replaceWith(buildMessageAvatarSlot(nextGroup, msg, meta));
      const oldHead = $(".agent-head-line", row);
      if (oldHead) oldHead.replaceWith(buildAgentHeaderNode(nextGroup, msg, meta));
    });
  }

  function buildGroupMessageRow(g, m) {
    // System / Group Notice card (Component C)
    if (m.kind === "notice") {
      const row = document.createElement("div");
      row.className = "msg-row notice-row";
      row.id = `msg-no-${m.msg_no}`;
      row.dataset.msgId = String(m.id || "");
      const c = m.card || {};
      const levelCls = c.level === "warn" ? "warn" : c.level === "important" ? "important" : "";
      const summary = c.summary || m.text || "";
      const detail = c.detail || "";
      const undoInfo = c.undo_decision;
      row.innerHTML = `
        <div class="notice-bar-card ${levelCls}">
          <span class="debug-card-tag">组件C：通知条</span>
          <div class="notice-top-line">
            <span><strong>#${m.msg_no}</strong> · ${esc(summary)} <span class="agent-meta-muted">${esc(m.time_str || "")}</span></span>
            <span class="inline-btns">
              ${
                undoInfo && !undoInfo.undone
                  ? `<button type="button" class="warn-xs-btn btn-undo-dec">撤回这个决定</button>`
                  : ""
              }
              ${detail ? `<button type="button" class="ghost-xs-btn btn-toggle-ndetail">详情 ▾</button>` : ""}
            </span>
          </div>
          ${detail ? `<div class="mcard-meta notice-detail-body" hidden style="margin-top:6px;white-space:pre-wrap">${esc(detail)}</div>` : ""}
        </div>
      `;
      const dBtn = $(".btn-toggle-ndetail", row);
      if (dBtn) {
        dBtn.addEventListener("click", () => {
          const b = $(".notice-detail-body", row);
          b.hidden = !b.hidden;
          dBtn.textContent = b.hidden ? "详情 ▾" : "收起 ▴";
        });
      }
      const uBtn = $(".btn-undo-dec", row);
      if (uBtn) {
        uBtn.addEventListener("click", () => openUndoDecisionModal(g.id, m.id));
      }
      return row;
    }

    const senderMeta = resolveMessageSenderMeta(g, m);
    const { isMine, senderMem, displayName } = senderMeta;
    const row = document.createElement("div");
    row.className = `msg-row ${isMine ? "mine" : "agent"}`;
    row.id = `msg-no-${m.msg_no}`;
    row.dataset.msgId = String(m.id || "");
    row.dataset.msgNo = String(m.msg_no);
    row.dataset.senderId = String(m.sender_id || "");
    row.dataset.senderName = displayName;

    // Optional multi-select checkbox (U-08)
    if (STATE.multiSelectMode) {
      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.checked = STATE.selectedForwardMsgNos.has(m.msg_no);
      chk.style.marginTop = "8px";
      chk.addEventListener("change", () => {
        if (chk.checked) STATE.selectedForwardMsgNos.add(m.msg_no);
        else STATE.selectedForwardMsgNos.delete(m.msg_no);
        renderComposerPreviewBar();
      });
      row.appendChild(chk);
    }

    row.appendChild(buildMessageAvatarSlot(g, m, senderMeta));

    const col = document.createElement("div");
    col.className = "msg-col";

    // Agent Header (`D-51`, `S02-v2.3` Ch 4.1, `S07-v0.6` Ch 6)
    if (!isMine) {
      col.appendChild(buildAgentHeaderNode(g, m, senderMeta));
    } else if (m.exec_meta && m.exec_meta.direct_user_audit) {
      const head = document.createElement("div");
      head.className = "agent-head-line is-mine-audit";
      head.innerHTML = `<span class="msg-audit-pill is-direct">${esc(m.sender_role || "成员直联留痕")}</span><span class="agent-meta-muted">#${m.msg_no} · ${esc(m.time_str || "")}</span>`;
      col.appendChild(head);
    }

    // Message Bubble
    const bubble = document.createElement("div");
    bubble.className = "msg-bubble";

    const rawTxt = m.text || "";
    const grpMsgsArr = STATE.groupMessages[g.id] || [];
    const lastFromSender = !isMine ? [...grpMsgsArr].reverse().find((x) => x.sender_id === m.sender_id) : null;
    const isLatestFromSender = Boolean(lastFromSender && lastFromSender.id === m.id);
    const meta = m.exec_meta || null;
    const memberBusy = Boolean(
      senderMem &&
        (senderMem.state === "running" || senderMem.state === "waiting_write" || senderMem.state === "waiting_approval")
    );
    const recentActiveSignal = Boolean(
      meta && meta.active && meta.last_signal_at && Date.now() / 1000 - Number(meta.last_signal_at) < 120
    );
    const isActuallyRunning = Boolean(
      !isMine &&
        !m.interrupted &&
        !m.card &&
        !(senderMem && senderMem.state === "idle" && rawTxt) &&
        ((meta && meta.active && (memberBusy || recentActiveSignal)) ||
          (memberBusy && isLatestFromSender && !rawTxt && !m.card))
    );

    // 1) Live Execution Progress Card (`D-41`, `D-44`, `S03-v1.2` Ch 6 — shared with Global Butler)
    if (isActuallyRunning) {
      bubble.appendChild(
        buildLiveExecBoxNode(m, {
          defaultPhase:
            senderMem && senderMem.action_text
              ? `正在${senderMem.action_text}…`
              : "已送达本机软件，正在处理本轮任务…",
          onStop: async () => {
            if (!m.sender_id) return;
            await api(`/api/members/${m.sender_id}`, { method: "PATCH", body: { state: "idle" } });
            toast(`已停止 ${m.sender_name || "该成员"} 的当前执行`);
          },
          onResetRetry: async () => {
            await api(`/api/groups/${g.id}/messages/${m.id}/retry`, {
              method: "POST",
              body: { reset_session: true },
            });
            toast(`已重置 ${m.sender_name || "该成员"} 的底层连接并重新发起本轮任务`);
          },
        })
      );
    }

    // Compact horizontal process pill strip (`D-42` — shared with Global Butler)
    if (!isMine) {
      bubble.appendChild(buildProcessStripNode(m, isActuallyRunning));
    }

    // Quoted snippet jump (U-07) & Multi-Annotations jump (`D-44`)
    if (m.quote && m.quote.snippet) {
      const qDiv = document.createElement("div");
      qDiv.className = "msg-quote-ref";
      qDiv.textContent = `引用 #${m.quote.msgNo || ""} @${m.quote.author || ""}：「${m.quote.snippet}」`;
      if (m.quote.msgNo) {
        qDiv.addEventListener("click", () => scrollToMessageNo(m.quote.msgNo));
      }
      bubble.appendChild(qDiv);
    }
    if (Array.isArray(m.annotations) && m.annotations.length > 0) {
      m.annotations.forEach((ann) => {
        if (!ann || typeof ann !== "object") return;
        const aDiv = document.createElement("div");
        aDiv.className = "msg-quote-ref";
        const loc = ann.target_label || ann.file_path || (ann.msg_no ? `#${ann.msg_no}` : "内容片段");
        const sumTxt = ann.note ? `${ann.note}（原文：「${(ann.snippet || "").slice(0, 36)}」）` : `「${(ann.snippet || "").slice(0, 56)}」`;
        aDiv.textContent = `批注 ${loc}：${sumTxt}`;
        aDiv.addEventListener("click", () => jumpToAnnotationAnchor(ann));
        bubble.appendChild(aDiv);
      });
    }

    // Long message fold (>450 chars or >12 lines, with both expand AND collapse U-06)
    const lines = rawTxt.split("\n");
    const isLong = rawTxt.length > 450 || lines.length > 12;
    const isExpanded = STATE.expandedMsgIds.has(m.id);
    const txtSpan = document.createElement("div");
    txtSpan.dataset.msgText = m.id;
    if (isLong && !isExpanded) {
      let cutIdx = Math.min(lines.length, 10);
      while (cutIdx < lines.length && cutIdx < 14 && lines[cutIdx - 1] && lines[cutIdx - 1].trim().startsWith("|")) {
        cutIdx++;
      }
      let preview = lines.slice(0, cutIdx).join("\n");
      if (preview.length > 480) {
        preview = preview.slice(0, 460);
        if ((preview.match(/\*\*/g) || []).length % 2 === 1) preview += "**";
        preview += "…";
      } else {
        preview += "\n…";
      }
      txtSpan.innerHTML = fmtMd(preview);
    } else if (rawTxt) {
      txtSpan.innerHTML = fmtMd(rawTxt);
    } else if (!isMine && !isActuallyRunning && !m.card) {
      txtSpan.innerHTML = `<span class="agent-meta-muted">（上次执行中断未完成，未生成回复正文）</span>`;
    } else {
      txtSpan.innerHTML = "";
    }
    if (!isActuallyRunning && rawTxt && !g.archived) {
      decorateChatMessageBlocks(txtSpan, g, m);
    }
    bubble.appendChild(txtSpan);

    if (isLong) {
      const foldBtn = document.createElement("button");
      foldBtn.type = "button";
      foldBtn.className = "fold-toggle-btn";
      foldBtn.textContent = isExpanded ? `收起 ▴` : `展开全文（共 ${rawTxt.length} 字）▾`;
      foldBtn.addEventListener("click", () => {
        const collapsing = STATE.expandedMsgIds.has(m.id);
        const chatSc = $("#group-chat-scroll");
        const curRow = document.getElementById(`msg-no-${m.msg_no}`);
        const topWasAbove = Boolean(
          collapsing && chatSc && curRow && curRow.getBoundingClientRect().top < chatSc.getBoundingClientRect().top
        );
        if (collapsing) STATE.expandedMsgIds.delete(m.id);
        else STATE.expandedMsgIds.add(m.id);
        renderGroupChat(false);
        if (topWasAbove) {
          CHAT_SCROLL.pause("group");
          const nextRow = document.getElementById(`msg-no-${m.msg_no}`);
          nextRow?.scrollIntoView({ behavior: "smooth", block: "start" });
        }
      });
      bubble.appendChild(foldBtn);
    }

    // Compact Task Brief (`任务简报` U-05)
    if (m.brief) {
      bubble.appendChild(renderTaskBriefBox(m));
    }

    // Interactive Universal Cards inside group chat (`opening_card`, `add_member_card`, `disagree_card`)
    if (m.card) {
      bubble.appendChild(renderGroupInteractiveCard(g, m));
    }

    // User attachments (clickable image thumbnails + file chips) OR Agent modified file chips (`U-15`, `S08`, `D-44`)
    if (m.files && m.files.length > 0) {
      if (isMine) {
        const uAttRow = document.createElement("div");
        uAttRow.className = "msg-user-atts";
        m.files.forEach((fp) => {
          const clean = String(fp || "").replace(/（[^）]*）$/g, "").trim();
          if (!clean) return;
          if (isImageFilePath(clean)) {
            const img = document.createElement("img");
            img.className = "msg-img-thumb";
            const src = rawFileUrlFor(clean, "group", g.id);
            const fname = clean.split("/").pop() || clean;
            img.src = src;
            img.alt = fname;
            img.setAttribute("data-hover-img", src);
            img.setAttribute("data-hover-caption", fname);
            img.addEventListener("click", () => openImageLightbox(src, fname));
            uAttRow.appendChild(img);
          } else {
            const chip = document.createElement("button");
            chip.type = "button";
            chip.className = "file-chip-btn icon-start";
            chip.textContent = clean.split("/").pop() || clean;
            if (isHtmlFilePath(clean)) {
              chip.setAttribute("data-tip", `单击在右侧查看源码，双击直接用浏览器打开：${clean}`);
              chip.addEventListener("dblclick", (ev) => {
                ev.stopPropagation();
                openHtmlFileInBrowser(clean, g.id);
              });
            }
            chip.addEventListener("click", () => {
              STATE.rightCollapsed = false;
              switchRightGroupTab("files");
              loadAndShowFile(clean, "read");
            });
            uAttRow.appendChild(chip);
          }
        });
        bubble.appendChild(uAttRow);
      } else {
        const isoFiles = [];
        const mainFiles = [];
        m.files.forEach((fp) => {
          const s = String(fp || "");
          if (s.includes("独立副本待合并")) {
            isoFiles.push(s.replace(/（独立副本待合并）$/g, "").trim());
          } else {
            mainFiles.push(s.replace(/（[^）]*）$/g, "").trim() || s);
          }
        });
        if (mainFiles.length > 0) {
          const mediaFiles = mainFiles.filter((fp) => isVideoFilePath(fp) || isImageFilePath(fp) || isAudioFilePath(fp));
          if (mediaFiles.length > 0) {
            const gallery = document.createElement("div");
            gallery.className = "msg-media-gallery";
            mediaFiles.forEach((fp) => {
              const rawUrl = rawFileUrlFor(fp, "group", m.group_id || STATE.activeGroupId);
              if (!rawUrl) return;
              const openInSidebar = () => {
                STATE.rightCollapsed = false;
                switchRightGroupTab("files");
                loadAndShowFile(fp, "read");
              };
              if (isVideoFilePath(fp)) {
                const card = document.createElement("div");
                card.className = "msg-video-card";
                const vid = document.createElement("video");
                vid.className = "msg-video-player";
                vid.controls = true;
                vid.playsInline = true;
                vid.width = 480;
                vid.height = 270;
                vid.setAttribute("loading", "lazy");
                vid.setAttribute("preload", "metadata");
                vid.src = rawUrl;
                observeLazyMediaElement(vid);
                card.appendChild(vid);
                const cap = document.createElement("div");
                cap.className = "msg-media-caption";
                cap.innerHTML = `<span title="${esc(fp)}">${esc(fp)}</span><span class="inline-btns"><button type="button" class="ghost-xs-btn media-side-btn">在右侧预览 ▸</button><a class="ghost-xs-btn" href="${esc(rawUrl)}" download>下载文件</a></span>`;
                $(".media-side-btn", cap).addEventListener("click", openInSidebar);
                card.appendChild(cap);
                gallery.appendChild(card);
              } else if (isImageFilePath(fp)) {
                const card = document.createElement("div");
                card.className = "msg-image-card";
                const img = document.createElement("img");
                img.className = "msg-image-preview";
                img.loading = "lazy";
                img.src = rawUrl;
                img.alt = fp;
                img.addEventListener("click", () => openImageLightbox(rawUrl, fp));
                card.appendChild(img);
                const cap = document.createElement("div");
                cap.className = "msg-media-caption";
                cap.innerHTML = `<span title="${esc(fp)}">${esc(fp)}</span><span class="inline-btns"><button type="button" class="ghost-xs-btn media-side-btn">在右侧预览 ▸</button><a class="ghost-xs-btn" href="${esc(rawUrl)}" download>下载文件</a></span>`;
                $(".media-side-btn", cap).addEventListener("click", openInSidebar);
                card.appendChild(cap);
                gallery.appendChild(card);
              } else if (isAudioFilePath(fp)) {
                const card = document.createElement("div");
                card.className = "msg-audio-card";
                const aud = document.createElement("audio");
                aud.className = "msg-audio-player";
                aud.controls = true;
                aud.setAttribute("loading", "lazy");
                aud.setAttribute("preload", "metadata");
                aud.src = rawUrl;
                observeLazyMediaElement(aud);
                card.appendChild(aud);
                const cap = document.createElement("div");
                cap.className = "msg-media-caption";
                cap.innerHTML = `<span title="${esc(fp)}">${esc(fp)}</span><a class="ghost-xs-btn" href="${esc(rawUrl)}" download>下载文件</a>`;
                card.appendChild(cap);
                gallery.appendChild(card);
              }
            });
            bubble.appendChild(gallery);
          }
          const fRow = document.createElement("div");
          fRow.className = "msg-files-row";
          mainFiles.forEach((fp) => {
            const isMd = /\.(md|markdown)$/i.test(fp);
            const isMediaOrOut = isVideoFilePath(fp) || isImageFilePath(fp) || isAudioFilePath(fp) || /\.pdf$/i.test(fp) || fp.startsWith("outputs/");
            const chip = document.createElement("button");
            chip.type = "button";
            chip.className = "file-chip-btn icon-start";
            chip.textContent = isMd ? `${fp}（点此排版阅读）` : isHtmlFilePath(fp) ? `${fp}（单击查看 / 双击浏览器打开）` : isMediaOrOut ? `${fp}（点此查看生成文件）` : `${fp}（点此看改动对比）`;
            if (isHtmlFilePath(fp)) {
              chip.setAttribute("data-tip", `单击在右侧查看源码，双击直接用浏览器打开：${fp}`);
              chip.addEventListener("dblclick", (ev) => {
                ev.stopPropagation();
                openHtmlFileInBrowser(fp, m.group_id || STATE.activeGroupId);
              });
            }
            chip.addEventListener("click", () => {
              STATE.rightCollapsed = false;
              switchRightGroupTab("files");
              loadAndShowFile(fp, isMd || isMediaOrOut ? "read" : "diff");
            });
            fRow.appendChild(chip);
          });
          bubble.appendChild(fRow);
        }
        if (isoFiles.length > 0) {
          const isoBar = document.createElement("div");
          isoBar.className = "iso-merge-shortcut-bar";
          isoBar.innerHTML = `
            <span>独立工作副本已改 ${isoFiles.length} 个文件（${esc(isoFiles.slice(0, 3).join("、"))}${isoFiles.length > 3 ? "…" : ""}）</span>
            <button type="button" class="primary-xs-btn">去合并副本 ▸</button>
          `;
          $("button", isoBar).addEventListener("click", () => {
            STATE.rightCollapsed = false;
            STATE.fileSourceMode = "copies";
            switchRightGroupTab("files");
          });
          bubble.appendChild(isoBar);
        }
      }
    }

    // One-click Retry Bar for interrupted / orphaned / stopped member turns (`D-41`, `S03-v1.2` — shared with Global Butler)
    const alreadyRetried = Boolean(meta && meta.retried);
    if (!isMine && !isActuallyRunning && !alreadyRetried && (m.interrupted || (!rawTxt && !m.card))) {
      bubble.appendChild(
        buildInterruptedRetryBarNode(m, {
          onRetry: async () => {
            await api(`/api/groups/${g.id}/messages/${m.id}/retry`, {
              method: "POST",
              body: { reset_session: false },
            });
            toast(`已让 ${m.sender_name || "该成员"} 重新执行本轮任务`);
          },
          onResetRetry: async () => {
            await api(`/api/groups/${g.id}/messages/${m.id}/retry`, {
              method: "POST",
              body: { reset_session: true },
            });
            toast(`已重置 ${m.sender_name || "该成员"} 的连接并重新发起执行`);
          },
        })
      );
    }

    col.appendChild(bubble);

    // Lightweight preference observation `[对] [不对]` tag (`D-11`)
    if (m.pref_tag && m.pref_tag.text) {
      const pBar = document.createElement("div");
      pBar.className = "pref-light-bar";
      const v = m.pref_tag.vote;
      pBar.innerHTML = `
        <span>管家记下习惯：「${esc(m.pref_tag.text)}」</span>
        ${
          v === "up"
            ? `<span class="verify-badge-ok">已确认对</span>`
            : v === "down"
            ? `<span class="agent-meta-muted">已忽略</span>`
            : `<button type="button" class="ghost-xs-btn pv-yes">对</button><button type="button" class="ghost-xs-btn pv-no">不对</button>`
        }
      `;
      const yesB = $(".pv-yes", pBar);
      const noB = $(".pv-no", pBar);
      if (yesB) yesB.addEventListener("click", () => api(`/api/groups/${g.id}/cards/${m.id}`, { method: "POST", body: { card_kind: "pref_vote", accept: true } }));
      if (noB) noB.addEventListener("click", () => api(`/api/groups/${g.id}/cards/${m.id}`, { method: "POST", body: { card_kind: "pref_vote", accept: false } }));
      col.appendChild(pBar);
    }

    const appendDeliveryControlsToFooter = (footEl, emphasizeInterruptBtn = false) => {
      const delivery = m.delivery || {};
      const syncGrp = (res) => {
        if (res && res.group) {
          const gi = STATE.groups.findIndex((x) => x.id === res.group.id);
          if (gi >= 0) STATE.groups[gi] = res.group;
        }
        renderComposerQueueDock();
        renderGroupHeader();
      };
      Object.entries(delivery).forEach(([mName, dInfo]) => {
        const span = document.createElement("span");
        span.textContent = dInfo.label || "";
        footEl.appendChild(span);

        if (dInfo.status === "queued" || dInfo.status === "paused_queued" || dInfo.status === "disconnected_queued") {
          if (dInfo.status === "queued") {
            const iBtn = document.createElement("button");
            iBtn.type = "button";
            iBtn.className = emphasizeInterruptBtn ? "ghost-xs-btn" : "link-xs-btn";
            iBtn.textContent = "立刻打断并发送";
            iBtn.title = `只打断 @${mName} 当前运行并立即执行本条任务（不影响其他成员）`;
            iBtn.addEventListener("click", async () => {
              iBtn.disabled = true;
              try {
                const res = await api(`/api/groups/${g.id}/messages/${m.id}/promote-interrupt`, {
                  method: "POST",
                  body: { member_id: dInfo.member_id },
                });
                syncGrp(res);
                toast(`已立刻打断并发送给 @${mName}`);
              } finally {
                iBtn.disabled = false;
              }
            });
            footEl.appendChild(iBtn);
          }

          const wBtn = document.createElement("button");
          wBtn.type = "button";
          wBtn.className = "link-xs-btn";
          wBtn.textContent = "撤回";
          wBtn.addEventListener("click", async () => {
            const res = await api(`/api/groups/${g.id}/messages/${m.id}/withdraw`, {
              method: "POST",
              body: { member_id: dInfo.member_id },
            });
            syncGrp(res);
            toast(`已撤回待发给 @${mName} 的排队任务`);
          });
          footEl.appendChild(wBtn);

          const others = (g.members || []).filter((om) => om.id !== dInfo.member_id && !om.is_owner);
          if (others.length > 0) {
            const rBtn = document.createElement("button");
            rBtn.type = "button";
            rBtn.className = "link-xs-btn";
            rBtn.textContent = "改发给别人";
            rBtn.addEventListener("click", async () => {
              const targetBtns = others.map((om) => ({
                id: om.id,
                label: `改发给 ${om.name}`,
                cls: "primary-xs-btn",
              }));
              targetBtns.unshift({ id: "cancel", label: "取消", cls: "ghost-xs-btn" });
              const res = await showInlineAction({
                title: "改发给其他成员",
                description: "选择要立即接收这条消息的本组成员：",
                buttons: targetBtns,
              });
              if (res.choice && res.choice !== "cancel") {
                const rr = await api(`/api/groups/${g.id}/messages/${m.id}/reroute`, {
                  method: "POST",
                  body: { from_member_id: dInfo.member_id, to_member_id: res.choice },
                });
                syncGrp(rr);
              }
            });
            footEl.appendChild(rBtn);
          }
        }
      });
    };

    // User bubble outside footer: `#no · time` + delivery statuses + queue controls + `查看实际发出的内容` (U-04, D-08)
    if (isMine) {
      const foot = document.createElement("div");
      foot.className = "mine-foot-meta";
      foot.innerHTML = `<span>#${m.msg_no} · ${esc(m.time_str || "")}</span>`;
      appendDeliveryControlsToFooter(foot, false);

      if (g.show_actual_payload !== false && m.actual_payloads && Object.keys(m.actual_payloads).length > 0) {
        const pBtn = document.createElement("button");
        pBtn.type = "button";
        pBtn.className = "link-xs-btn";
        pBtn.textContent = "查看实际发出的内容";
        pBtn.addEventListener("click", () => openActualPayloadModal(m));
        foot.appendChild(pBtn);
      }

      col.appendChild(foot);
    } else if (m.delivery && Object.keys(m.delivery).length > 0) {
      // Group Owner `@member` delegation status & manual `[立刻打断并发送]` / `[撤回]` controls (`S03-v1.4` Ch 3.3)
      const oFoot = document.createElement("div");
      oFoot.className = "mine-foot-meta owner-delegation-foot";
      appendDeliveryControlsToFooter(oFoot, true);
      col.appendChild(oFoot);
    }

    row.appendChild(col);
    return row;
  }

  function renderTaskBriefBox(m) {
    const b = m.brief;
    const hasMismatch = Boolean(b.has_mismatch);
    const expanded = hasMismatch || STATE.expandedBriefIds.has(m.id);
    const box = document.createElement("div");
    box.className = "brief-box";
    const taskHtml = renderOutlineHtml(b.task_outline || b.task || "");
    const critHtml = renderOutlineHtml(b.criteria_outline || b.criteria || "");
    const notesHtml = b.notes ? renderOutlineHtml(b.notes) : "";
    box.innerHTML = `
      <div class="brief-summary-head">
        <span><strong>任务简报</strong> → @${esc(b.assignee || "")}</span>
        <span class="inline-btns">
          ${
            hasMismatch
              ? `<span class="verify-badge-warn">原话有改动（已自动附原文）</span>`
              : `<span class="verify-badge-ok">✓ 已核对原话</span>`
          }
          <button type="button" class="ghost-xs-btn btn-brief-toggle">${expanded ? "收起详情 ▴" : "展开详情 ▾"}</button>
        </span>
      </div>
      <div class="brief-core-lines">
        <div class="brief-sec-block">
          <div class="brief-sec-label">要做什么</div>
          ${taskHtml}
        </div>
        <div class="brief-sec-block">
          <div class="brief-sec-label">怎样算完成</div>
          ${critHtml}
        </div>
      </div>
      <div class="brief-detail-more" ${expanded ? "" : "hidden"}>
        ${b.notes ? `<div class="brief-sec-block"><div class="brief-sec-label">注意事项</div>${notesHtml}</div>` : ""}
        <div class="brief-quotes-list"></div>
        ${
          b.materials && b.materials.length
            ? `<div class="brief-sec-block"><div class="brief-sec-label">建议先读资料</div><div>${b.materials.map((fp) => `<code>${esc(fp)}</code>`).join(" ")}</div></div>`
            : ""
        }
      </div>
    `;
    const qList = $(".brief-quotes-list", box);
    (b.quotes || []).forEach((q) => {
      const qEl = document.createElement("div");
      qEl.className = "consensus-row";
      const ok = q.verified !== false;
      qEl.innerHTML = `
        <div>
          <button type="button" class="link-xs-btn q-jump-btn">#${q.msgNo} ${esc(q.speaker || "")}</button>：
          「${esc(q.text || "")}」
          <span class="${ok ? "verify-badge-ok" : "verify-badge-warn"}">${ok ? "✓ 原文一致" : "与原消息不一致"}</span>
        </div>
        ${
          !ok && q.full_fallback
            ? `<div class="mcard-meta" style="margin-top:4px">平台已自动附上 #${q.msgNo} 完整原话：${esc(q.full_fallback)}</div>`
            : ""
        }
      `;
      const jb = $(".q-jump-btn", qEl);
      if (jb && q.msgNo) jb.addEventListener("click", () => scrollToMessageNo(q.msgNo));
      qList.appendChild(qEl);
    });

    const briefTogBtn = $(".btn-brief-toggle", box);
    const detailMore = $(".brief-detail-more", box);
    briefTogBtn.addEventListener("click", () => {
      const nextOpen = !STATE.expandedBriefIds.has(m.id);
      if (nextOpen) STATE.expandedBriefIds.add(m.id);
      else STATE.expandedBriefIds.delete(m.id);
      if (detailMore) detailMore.hidden = !nextOpen;
      briefTogBtn.textContent = nextOpen ? "收起详情 ▴" : "展开详情 ▾";
    });
    return box;
  }

  function renderGroupInteractiveCard(g, m) {
    const c = m.card;
    const cardUid = `grp:${m.id}`;
    const isPending = c.status === "pending" && !g.archived;
    let mountedEl = null;
    const rerender = () => {
      if (mountedEl && mountedEl.isConnected) {
        const fresh = renderGroupInteractiveCard(g, m);
        mountedEl.replaceWith(fresh);
        window.UniTableI18n?.scheduleApplyDom();
      } else {
        renderGroupChat(false);
      }
    };

    // Universal Declarative Widgets (`S08-v0.1` + `S15-v0.2` — open to ALL group roles!)
    if (UNIVERSAL_WIDGET_KINDS.includes(c.card_kind)) {
      mountedEl = renderUniversalWidgetCard(
        cardUid,
        c,
        Boolean(g.archived),
        async (payload) => {
          await api(`/api/groups/${g.id}/widgets/${m.id}`, { method: "POST", body: payload });
          toast(
            payload.action === "cancel"
              ? "已跳过该卡片"
              : payload.action === "draft"
                ? "已仅保存草稿并通知发卡成员"
                : "已确认并自动把结果回传给发卡成员"
          );
        },
        rerender,
        (relPath) => {
          STATE.rightCollapsed = false;
          switchRightGroupTab("files");
          loadAndShowFile(relPath, "read");
        },
        { scope: "group", groupId: g.id, msgId: m.id }
      );
      return mountedEl;
    }

    const activeGroupDockedUid =
      isPending && c.card_kind === "disagree_card" && window.UniTableWorkbench?.getActiveDockedChoiceUid
        ? window.UniTableWorkbench.getActiveDockedChoiceUid("group", g.id)
        : "";
    if (isPending && activeGroupDockedUid === cardUid && !STATE.expandedCardIds.has(cardUid)) {
      mountedEl = buildCollapsedCardBar(cardUid, c.title || "方案分歧对比", "docked_pending", null, rerender);
      return mountedEl;
    }

    // Auto-collapse already-confirmed / cancelled cards into a clean 1-line summary bar (`S08` Ch 3)
    if (c.status && c.status !== "pending" && !STATE.expandedCardIds.has(cardUid)) {
      let sumTxt = "已处理卡片";
      if (c.card_kind === "opening_card") {
        const stepCnt = (c.plan || []).length;
        const memCnt = (c.members || []).filter((x) => !x.remove).length;
        sumTxt = `开场规划与分工已确认（共 ${stepCnt} 步 · ${memCnt} 名成员）`;
      } else if (c.card_kind === "add_member_card") {
        sumTxt = c.status === "cancelled" ? `已取消添加 ${c.member_name || "新成员"}` : `新成员 ${c.member_name || ""} 已确认入群`;
      } else if (c.card_kind === "disagree_card") {
        sumTxt = `方案分歧已选定：方案 ${c.selected_id || ""}`;
      } else if (c.card_kind === "propose_member_card") {
        sumTxt = c.status === "cancelled" ? "已暂不添加推荐成员" : `已拉新成员入群：${c.created_member_name || c.role_title || "新成员"}`;
      } else if (c.card_kind === "propose_step_card") {
        sumTxt = c.status === "cancelled" ? `已暂不加入步骤「${c.title || ""}」` : `已加入规划步骤：「${c.title || ""}」`;
      }
      mountedEl = buildCollapsedCardBar(cardUid, sumTxt, c.status, null, rerender);
      return mountedEl;
    }

    const wrap = document.createElement("div");
    mountedEl = wrap;
    wrap.className = "uni-card";
    if ((c.status && c.status !== "pending") || (isPending && activeGroupDockedUid === cardUid)) {
      appendCollapseDetailTrigger(wrap, cardUid, rerender);
    }

    // 1. Structured Editable Opening Card (`opening_card` U-12 + S08 Compact Column Alignment)
    if (c.card_kind === "opening_card") {
      if (isPending && !STATE.pendingCardDrafts[cardUid]) {
        STATE.pendingCardDrafts[cardUid] = {
          goal: c.goal || g.goal || "",
          planRows: (c.plan || []).map((s) => ({ ...s })),
          memRows: (c.members || []).map((mr) => ({ ...mr })),
        };
      }
      const ocDraft = isPending
        ? STATE.pendingCardDrafts[cardUid]
        : {
            goal: c.goal || g.goal || "",
            planRows: (c.plan || []).map((s) => ({ ...s })),
            memRows: (c.members || []).map((mr) => ({ ...mr })),
          };
      const planRows = ocDraft.planRows;
      const memRows = ocDraft.memRows;
      if (!(cardUid in STATE.cardSubfoldOpenMap)) {
        STATE.cardSubfoldOpenMap[cardUid] = c.created_from !== "butler";
      }

      const renderInner = (focusLastStep = false) => {
        const curFoldEl = $(".oc-members-fold", wrap);
        if (curFoldEl) {
          STATE.cardSubfoldOpenMap[cardUid] = curFoldEl.open;
        }
        const isFoldOpen = Boolean(STATE.cardSubfoldOpenMap[cardUid]);

        wrap.innerHTML = "";
        if (c.status && c.status !== "pending") appendCollapseDetailTrigger(wrap, cardUid, rerender);
        const inner = document.createElement("div");
        inner.className = "form-stack";
        inner.innerHTML = `
          <span class="debug-card-tag">组件2：确认卡（群主开场规划与成员分工）</span>
          <strong class="card-head-title">开场分步规划与本组分工确认</strong>
          ${
            c.created_from === "butler"
              ? `<div class="mcard-meta">成员阵容已在全局管家确认过，重点核对下方执行步骤即可。</div>`
              : ""
          }
          <label class="form-field">
            <span>本协作组主目标</span>
            <input type="text" class="oc-goal pill-input-sm" value="${esc(ocDraft.goal)}" ${isPending ? "" : "disabled"}>
          </label>
          <div class="side-card-head-flex">
            <strong>分步规划（共 ${planRows.length} 步）</strong>
            ${isPending ? `<button type="button" class="ghost-xs-btn oc-add-step">+ 增加一步</button>` : ""}
          </div>
          <div class="form-stack oc-steps"></div>
          <details class="oc-members-fold" ${isFoldOpen ? "open" : ""}>
            <summary style="cursor:pointer;font-weight:600;font-size:12.5px">各成员模型、推理强度、权限与 System Prompt（${memRows.filter((x) => !x.remove).length} 人）</summary>
            <div class="form-stack oc-members" style="margin-top:6px"></div>
          </details>
          <div class="inline-btns oc-actions"></div>
        `;

        $(".oc-goal", inner)?.addEventListener("input", (e) => {
          ocDraft.goal = e.target.value;
        });
        const foldDet = $(".oc-members-fold", inner);
        if (foldDet) {
          foldDet.addEventListener("toggle", () => {
            STATE.cardSubfoldOpenMap[cardUid] = foldDet.open;
          });
        }

        const stepsBox = $(".oc-steps", inner);
        planRows.forEach((s, idx) => {
          const r = document.createElement("div");
          r.className = "compact-step-row";
          const ownerOpts = memRows
            .filter((mr) => !mr.remove)
            .map((mr) => `<option value="${esc(mr.name)}" ${mr.name === s.owner ? "selected" : ""}>@${esc(mr.name)}</option>`)
            .join("");
          r.innerHTML = `
            <div class="cmr-main-grid cmr-step-grid">
              <span class="cmr-name-cell">
                <span class="outline-idx-pill">第 ${idx + 1} 步</span>
                <input type="text" class="oc-s-title pill-input-sm" value="${esc(s.title)}" placeholder="步骤内容" style="flex:1;min-inline-size:120px" ${isPending ? "" : "disabled"}>
              </span>
              <select class="oc-s-owner pill-select" ${isPending ? "" : "disabled"}>${ownerOpts}</select>
              ${
                isPending && planRows.length > 1
                  ? `<button type="button" class="ghost-xs-btn oc-s-del">删除</button>`
                  : `<span></span>`
              }
            </div>
            <input type="text" class="oc-s-crit pill-input-sm" value="${esc(s.criteria)}" placeholder="怎样算做完（验收标准）" style="width:100%" ${isPending ? "" : "disabled"}>
          `;
          $(".oc-s-owner", r).addEventListener("change", (e) => (s.owner = e.target.value));
          $(".oc-s-title", r).addEventListener("input", (e) => (s.title = e.target.value));
          $(".oc-s-crit", r).addEventListener("input", (e) => (s.criteria = e.target.value));
          const delB = $(".oc-s-del", r);
          if (delB) {
            delB.addEventListener("click", () => {
              planRows.splice(idx, 1);
              renderInner();
            });
          }
          stepsBox.appendChild(r);
        });

        const addSB = $(".oc-add-step", inner);
        if (addSB) {
          addSB.addEventListener("click", () => {
            const defOwner = (memRows.find((x) => !x.is_owner && !x.remove) || memRows[0] || {}).name || "";
            planRows.push({ title: "", owner: defOwner, criteria: "按要求完成并在群内给出核验依据" });
            renderInner(true);
          });
        }

        const memBox = $(".oc-members", inner);
        const syncPlanOwnerSelects = (oldVal, newVal) => {
          if (oldVal && newVal && oldVal !== newVal) {
            planRows.forEach((ps) => {
              if (ps.owner === oldVal) ps.owner = newVal;
            });
          }
          const activeNames = memRows.filter((x) => !x.remove && x.name).map((x) => x.name);
          $$(".oc-s-owner", stepsBox).forEach((sel, sIdx) => {
            const curO = (planRows[sIdx] && planRows[sIdx].owner) || sel.value;
            sel.innerHTML = activeNames
              .map((nm) => `<option value="${esc(nm)}" ${nm === curO ? "selected" : ""}>@${esc(nm)}</option>`)
              .join("");
          });
        };
        memRows.forEach((mr, mIdx) => {
          if (mr.remove) return;
          const mrSw = swById(mr.sw_id);
          if (mrSw) {
            const mrRes = resolveClientModelAndEffort(mrSw, mr.model, mr.effort);
            mr.model = mrRes.model;
            mr.effort = mrRes.effort;
          }
          const pKey = `${cardUid}:mem:${mr.id || mIdx}`;
          const editingP = STATE.editingCardPromptKeys.has(pKey);
          const cleanDutyVal = formatDisplayDuty(mr.role_title, mr) || mr.role_title || "";
          const d = document.createElement("div");
          d.className = "compact-member-row";
          d.innerHTML = `
            <div class="cmr-main-grid">
              <span class="cmr-name-cell cmr-identity-inputs">
                ${renderBrandAvatarHtml({ swId: mr.sw_id, swObj: mrSw, model: mr.model, fallbackText: mr.name, size: "xs", extraClass: "oc-av-slot" })}
                <input type="text" class="oc-m-name pill-input-sm cmr-name-inp" value="${esc(mr.name)}" placeholder="${mr.is_owner ? "群主" : "角色昵称"}" ${isPending ? "" : "disabled"}>
                ${mr.is_owner && mr.name !== "群主" ? `<span class="identity-pill is-owner">群主</span>` : ""}
                <input type="text" class="oc-m-role pill-input-sm cmr-duty-inp" value="${esc(cleanDutyVal)}" placeholder="一句话主要职责" ${isPending ? "" : "disabled"}>
              </span>
              <span class="oc-picker-slot"></span>
              <select class="oc-m-perm pill-select" ${isPending ? "" : "disabled"}>
                <option value="read" ${mr.perm === "read" ? "selected" : ""}>只能看</option>
                <option value="write" ${mr.perm === "write" ? "selected" : ""}>能改文件</option>
                <option value="exec" ${mr.perm === "exec" ? "selected" : ""}>能执行命令</option>
              </select>
              ${
                isPending && !mr.is_owner
                  ? `<button type="button" class="ghost-xs-btn oc-m-rem">移出</button>`
                  : `<span style="inline-size:2.4rem"></span>`
              }
            </div>
            ${
              editingP && isPending
                ? `<textarea rows="2" class="cmr-prompt-textarea oc-m-prompt">${esc(mr.role_prompt || "")}</textarea>`
                : `<div class="cmr-prompt-summary" title="点击展开修改该成员的 System Prompt"><span class="cmr-prompt-summary-txt">职责：${esc(mr.role_prompt || "按分工落实方案")}</span>${isPending ? `<span class="link-xs-btn">改职责</span>` : ""}</div>`
            }
          `;
          $(".oc-picker-slot", d).appendChild(
            createModelEffortPicker({
              swId: mr.sw_id,
              model: mr.model,
              effort: mr.effort,
              disabled: !isPending,
              onChange: (next) => {
                mr.sw_id = next.swId;
                mr.model = next.model;
                mr.effort = next.effort;
                const avEl = $(".oc-av-slot", d);
                if (avEl) {
                  avEl.outerHTML = renderBrandAvatarHtml({
                    swId: mr.sw_id,
                    swObj: swById(mr.sw_id),
                    model: mr.model,
                    fallbackText: mr.name,
                    size: "xs",
                    extraClass: "oc-av-slot",
                  });
                }
              },
            })
          );
          $(".oc-m-name", d).addEventListener("input", (e) => {
            const prevN = mr.name;
            const nextN = e.target.value.trim();
            if (nextN) {
              mr.name = nextN;
              syncPlanOwnerSelects(prevN, nextN);
            }
          });
          $(".oc-m-role", d).addEventListener("input", (e) => (mr.role_title = e.target.value));
          $(".oc-m-perm", d).addEventListener("change", (e) => (mr.perm = e.target.value));
          const pSum = $(".cmr-prompt-summary", d);
          if (pSum && isPending) {
            pSum.addEventListener("click", () => {
              STATE.editingCardPromptKeys.add(pKey);
              STATE.cardSubfoldOpenMap[cardUid] = true;
              const inlineTa = document.createElement("textarea");
              inlineTa.rows = 2;
              inlineTa.className = "cmr-prompt-textarea oc-m-prompt";
              inlineTa.value = mr.role_prompt || "";
              inlineTa.addEventListener("input", (e) => (mr.role_prompt = e.target.value));
              pSum.replaceWith(inlineTa);
              inlineTa.focus();
              inlineTa.setSelectionRange(inlineTa.value.length, inlineTa.value.length);
            });
          }
          const pTa = $(".oc-m-prompt", d);
          if (pTa) {
            pTa.addEventListener("input", (e) => (mr.role_prompt = e.target.value));
          }
          const remB = $(".oc-m-rem", d);
          if (remB) {
            remB.addEventListener("click", () => {
              mr.remove = true;
              STATE.cardSubfoldOpenMap[cardUid] = true;
              renderInner();
            });
          }
          memBox.appendChild(d);
        });

        const actBox = $(".oc-actions", inner);
        if (isPending) {
          const okB = document.createElement("button");
          okB.type = "button";
          okB.className = "primary-send-btn";
          okB.textContent = "确认分工并开始执行";
          okB.addEventListener("click", () =>
            runCardAction(actBox, okB, { busyText: "确认中…", doneText: "✓ 已启动" }, async () => {
              await api(`/api/groups/${g.id}/cards/${m.id}`, {
                method: "POST",
                body: {
                  card_kind: "opening_card",
                  goal: $(".oc-goal", inner).value.trim(),
                  plan: planRows,
                  members: memRows,
                },
              });
              delete STATE.pendingCardDrafts[cardUid];
              toast("已确认开场规划，写入右侧「进度与规划」并按档位启动");
            })
          );
          actBox.appendChild(okB);
        } else {
          actBox.innerHTML = `<span class="verify-badge-ok">✓ ${c.status === "auto_confirmed" ? "全自动档已直接确认并开工" : "已确认分工并启动"}</span>`;
        }
        wrap.appendChild(inner);
        if (focusLastStep) {
          const stepTitles = $$(".oc-s-title", stepsBox);
          stepTitles[stepTitles.length - 1]?.focus();
        }
      };

      renderInner();
      return wrap;
    }

    // 2. Mid-Group New Member Role Card (`add_member_card` U-13 & D-51)
    if (c.card_kind === "add_member_card") {
      const amSw = swById(c.sw_id);
      const amMod = formatCompactModelAndEffort(c.model, c.effort || "", amSw);
      wrap.innerHTML = `
        <span class="debug-card-tag">组件A：确认卡（新成员入群角色确认）</span>
        <strong class="card-head-title" style="display:inline-flex;align-items:center;gap:6px">${renderBrandAvatarHtml({ swId: c.sw_id, swObj: amSw, model: c.model, fallbackText: c.member_name, size: "xs" })}新成员入群确认：${esc(c.member_name)}${amMod.label ? ` <span class="model-short-pill">${esc(amMod.label)}</span>` : ""}</strong>
        <div class="grid-2col">
          <label class="form-field"><span>角色昵称（用于 @ 点名）</span><input type="text" class="amc-name pill-input-sm" value="${esc(c.member_name || "")}" ${isPending ? "" : "disabled"}></label>
          <label class="form-field"><span>一句话主要职责</span><input type="text" class="amc-title pill-input-sm" value="${esc(c.role_title || "")}" ${isPending ? "" : "disabled"}></label>
        </div>
        <label class="form-field"><span>职责说明</span><textarea rows="2" class="amc-prompt" ${isPending ? "" : "disabled"}>${esc(c.role_prompt || "")}</textarea></label>
        <div class="inline-btns amc-actions"></div>
      `;
      const actBox = $(".amc-actions", wrap);
      if (isPending) {
        const okB = document.createElement("button");
        okB.type = "button";
        okB.className = "primary-xs-btn";
        okB.textContent = "确认加入本组";
        okB.addEventListener("click", () =>
          runCardAction(actBox, okB, { busyText: "加入中…", doneText: "✓ 已加入" }, () =>
            api(`/api/groups/${g.id}/cards/${m.id}`, {
              method: "POST",
              body: {
                card_kind: "add_member_card",
                action: "confirm",
                name: ($(".amc-name", wrap) && $(".amc-name", wrap).value.trim()) || c.member_name,
                role_title: $(".amc-title", wrap).value.trim(),
                role_prompt: $(".amc-prompt", wrap).value.trim(),
              },
            })
          )
        );
        const cancelB = document.createElement("button");
        cancelB.type = "button";
        cancelB.className = "ghost-xs-btn";
        cancelB.textContent = "取消添加";
        cancelB.addEventListener("click", () =>
          runCardAction(actBox, cancelB, { busyText: "取消中…", doneText: "已取消" }, () =>
            api(`/api/groups/${g.id}/cards/${m.id}`, { method: "POST", body: { card_kind: "add_member_card", action: "cancel" } })
          )
        );
        actBox.append(okB, cancelB);
      } else {
        actBox.innerHTML =
          c.status === "cancelled"
            ? `<span class="verify-badge-muted">已取消加入</span>`
            : `<span class="verify-badge-ok">✓ 已正式加入本组</span>`;
      }
      return wrap;
    }

    // 3. Disagreement Comparison Selection Card (`disagree_card` Component B)
    if (c.card_kind === "disagree_card") {
      const opts = c.options || [];
      wrap.innerHTML = `
        <span class="debug-card-tag">组件4：对比卡（成员方案分歧对比）</span>
        <strong class="card-head-title">${esc(c.title || "方案分歧对比")}</strong>
        <table class="compare-table">
          <thead>
            <tr><th>方案</th><th>核心做法</th><th>优点 / 风险</th><th>与你的偏好贴合度</th></tr>
          </thead>
          <tbody>
            ${opts
              .map(
                (o) => `<tr>
                <td><strong>${esc(o.label || o.id)}</strong><br><span class="agent-meta-muted">${esc(o.author || "")}</span></td>
                <td>${esc(o.approach || "")}</td>
                <td>优点：${esc(o.pros || "")}<br>注意：${esc(o.cons || "")}</td>
                <td>${esc(o.prefFit || "")}</td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>
        ${c.reason ? `<div class="mcard-meta">群主建议（推荐 ${esc(c.recommended_id || "A")}）：${esc(c.reason)}</div>` : ""}
        ${isPending ? `<input type="text" class="dc-note pill-input-sm" placeholder="可选：补充你的额外要求（确认后一并写入本组共识）">` : ""}
        <div class="inline-btns dc-actions"></div>
      `;
      const actBox = $(".dc-actions", wrap);
      if (isPending) {
        opts.forEach((o) => {
          const b = document.createElement("button");
          b.type = "button";
          b.className = o.id === c.recommended_id ? "primary-xs-btn" : "ghost-sm-btn";
          b.textContent = `选 ${o.label || o.id}`;
          b.addEventListener("click", () =>
            runCardAction(actBox, b, { busyText: "提交中…", doneText: "✓ 已选定" }, () =>
              api(`/api/groups/${g.id}/cards/${m.id}`, {
                method: "POST",
                body: {
                  card_kind: "disagree_card",
                  selected_id: o.id,
                  note: ($(".dc-note", wrap) && $(".dc-note", wrap).value.trim()) || "",
                },
              })
            )
          );
          actBox.appendChild(b);
        });
      } else {
        actBox.innerHTML = `<span class="verify-badge-ok">✓ 已选定方案 ${esc(c.selected_id || "")}${c.status === "auto_decided" ? "（群主按档位代选，可从下方通知撤回）" : ""}</span>`;
      }
      return wrap;
    }

    // 4. Owner-Exclusive Proposed New Member Card (`propose_member_card` D-36 & D-51)
    if (c.card_kind === "propose_member_card") {
      const swList = STATE.softwares;
      const curSw = swById(c.sw_id) || swList[0] || { id: c.sw_id || "codex", models: [c.model || ""] };
      const models = (curSw.enabled_models && curSw.enabled_models.length ? curSw.enabled_models : curSw.models) || [c.model || ""];
      wrap.innerHTML = `
        <span class="debug-card-tag">组件2：确认卡（群主提议拉新成员入群）</span>
        <strong class="card-head-title" style="display:inline-flex;align-items:center;gap:6px">${renderBrandAvatarHtml({ swId: curSw.id, swObj: curSw, model: c.model, fallbackText: c.member_name || "AI", size: "xs", extraClass: "pmc-av-slot" })}群主提议向本组添加新成员</strong>
        ${c.reason ? `<div class="mcard-meta">推荐说明：${esc(c.reason)}</div>` : ""}
        <div class="grid-2col">
          <label class="form-field"><span>角色昵称（用于 @ 点名）</span><input type="text" class="pmc-name pill-input-sm" value="${esc(c.member_name || "")}" placeholder="如：UIUX分析 / 测试验证" ${isPending ? "" : "disabled"}></label>
          <label class="form-field"><span>一句话主要职责</span><input type="text" class="pmc-title pill-input-sm" value="${esc(c.role_title || "")}" placeholder="如：梳理页面流程与交互体验" ${isPending ? "" : "disabled"}></label>
        </div>
        <div class="grid-2col">
          <label class="form-field"><span>AI 软件</span><select class="pmc-sw pill-select" style="max-inline-size:100%" ${isPending ? "" : "disabled"}>${swList
            .map((s) => `<option value="${esc(s.id)}" ${s.id === c.sw_id ? "selected" : ""}>${esc(s.name)}</option>`)
            .join("")}</select></label>
          <label class="form-field"><span>具体模型</span><select class="pmc-model pill-select" style="max-inline-size:100%" ${isPending ? "" : "disabled"}>${models
            .map((md) => `<option value="${esc(md)}" ${md === c.model ? "selected" : ""}>${esc(formatModelShortLabel(md))}</option>`)
            .join("")}</select></label>
        </div>
        <div class="grid-2col">
          <label class="form-field"><span>权限</span><select class="pmc-perm pill-select" style="max-inline-size:100%" ${isPending ? "" : "disabled"}>
            <option value="read" ${c.perm === "read" ? "selected" : ""}>只能看</option>
            <option value="write" ${c.perm === "write" ? "selected" : ""}>能改文件</option>
            <option value="exec" ${c.perm === "exec" ? "selected" : ""}>能执行命令</option>
          </select></label>
          <label class="form-field"><span>目录方式</span><select class="pmc-ws pill-select" style="max-inline-size:100%" ${isPending ? "" : "disabled"}>
            <option value="shared" ${c.workspace_mode !== "isolated" ? "selected" : ""}>共用主文件夹</option>
            <option value="isolated" ${c.workspace_mode === "isolated" ? "selected" : ""}>独立工作副本</option>
          </select></label>
        </div>
        <label class="form-field"><span>具体职责提示词</span><textarea rows="2" class="pmc-prompt cmr-prompt-textarea" ${isPending ? "" : "disabled"}>${esc(c.role_prompt || "")}</textarea></label>
        <div class="inline-btns pmc-actions"></div>
      `;
      const swEl = $(".pmc-sw", wrap);
      const mEl = $(".pmc-model", wrap);
      if (swEl && mEl) {
        swEl.addEventListener("change", () => {
          const nsw = swById(swEl.value);
          const nms = (nsw && (nsw.enabled_models && nsw.enabled_models.length ? nsw.enabled_models : nsw.models)) || [""];
          mEl.innerHTML = nms.map((md) => `<option value="${esc(md)}">${esc(formatModelShortLabel(md))}</option>`).join("");
          const avEl = $(".pmc-av-slot", wrap);
          if (avEl) {
            avEl.outerHTML = renderBrandAvatarHtml({
              swId: swEl.value,
              swObj: nsw,
              model: mEl.value,
              fallbackText: ($(".pmc-name", wrap) && $(".pmc-name", wrap).value) || "AI",
              size: "xs",
              extraClass: "pmc-av-slot",
            });
          }
        });
      }
      const actBox = $(".pmc-actions", wrap);
      if (isPending) {
        const okB = document.createElement("button");
        okB.type = "button";
        okB.className = "primary-send-btn";
        okB.textContent = "确认试连并加入本组";
        okB.addEventListener("click", () =>
          runCardAction(actBox, okB, { busyText: "试连加入中…", doneText: "✓ 已加入" }, async () => {
            await api(`/api/groups/${g.id}/cards/${m.id}`, {
              method: "POST",
              body: {
                card_kind: "propose_member_card",
                action: "confirm",
                name: ($(".pmc-name", wrap) && $(".pmc-name", wrap).value.trim()) || c.member_name || "",
                sw_id: swEl.value,
                model: mEl.value,
                effort: c.effort || "low",
                perm: $(".pmc-perm", wrap).value,
                role_kind: c.role_kind || "worker",
                workspace_mode: $(".pmc-ws", wrap).value,
                role_title: $(".pmc-title", wrap).value.trim(),
                role_prompt: $(".pmc-prompt", wrap).value.trim(),
              },
            });
            toast("新成员已试连并加入本组");
          })
        );
        const cancelB = document.createElement("button");
        cancelB.type = "button";
        cancelB.className = "ghost-sm-btn";
        cancelB.textContent = "暂不添加";
        cancelB.addEventListener("click", () =>
          runCardAction(actBox, cancelB, { busyText: "取消中…", doneText: "已取消" }, () =>
            api(`/api/groups/${g.id}/cards/${m.id}`, { method: "POST", body: { card_kind: "propose_member_card", action: "cancel" } })
          )
        );
        actBox.append(okB, cancelB);
      } else {
        actBox.innerHTML =
          c.status === "cancelled"
            ? `<span class="verify-badge-muted">已暂不添加</span>`
            : `<span class="verify-badge-ok">✓ 已加入本组（${esc(c.created_member_name || c.added_member_name || c.member_name || "新成员")}）</span>`;
      }
      return wrap;
    }

    // 5. AI-Drafted Plan Step Confirmation Card (`propose_step_card` D-37)
    if (c.card_kind === "propose_step_card") {
      const memOpts = (g.members || [])
        .map((mem) => `<option value="${esc(mem.name)}" ${mem.name === c.owner ? "selected" : ""}>@${esc(mem.name)}（${esc(formatModelShortLabel(mem.model))}）</option>`)
        .join("");
      const recM = c.recommended_model || "";
      const curOwnerObj = (g.members || []).find((mem) => mem.name === c.owner);
      const showRecChk = Boolean(recM && (!curOwnerObj || curOwnerObj.model !== recM));
      wrap.innerHTML = `
        <span class="debug-card-tag">组件2：确认卡（拟定新增规划步骤）</span>
        <strong class="card-head-title">建议新增规划步骤（由 ${esc(c.proposed_by || m.sender_name || "成员")} 拟定）</strong>
        ${c.reason ? `<div class="mcard-meta">构思说明：${esc(c.reason)}</div>` : ""}
        <label class="form-field"><span>步骤名称</span><input type="text" class="psc-title pill-input-sm" value="${esc(c.title || "")}" ${isPending ? "" : "disabled"}></label>
        <label class="form-field"><span>负责成员</span><select class="psc-owner pill-select" style="max-inline-size:100%" ${isPending ? "" : "disabled"}>${memOpts}</select></label>
        ${
          showRecChk && isPending
            ? `<label class="check-field"><input type="checkbox" class="psc-apply-model" checked><span>同步将负责成员切换为推荐模型 <code>${esc(recM)}</code></span></label>`
            : ""
        }
        <label class="form-field"><span>核验标准（怎样算做完）</span><input type="text" class="psc-crit pill-input-sm" value="${esc(c.criteria || "")}" ${isPending ? "" : "disabled"}></label>
        <div class="inline-btns psc-actions"></div>
      `;
      const actBox = $(".psc-actions", wrap);
      if (isPending) {
        const okB = document.createElement("button");
        okB.type = "button";
        okB.className = "primary-send-btn";
        okB.textContent = "确认加入规划";
        okB.addEventListener("click", () =>
          runCardAction(actBox, okB, { busyText: "加入中…", doneText: "✓ 已加入" }, async () => {
            await api(`/api/groups/${g.id}/cards/${m.id}`, {
              method: "POST",
              body: {
                card_kind: "propose_step_card",
                action: "confirm",
                title: $(".psc-title", wrap).value.trim(),
                owner: $(".psc-owner", wrap).value,
                criteria: $(".psc-crit", wrap).value.trim(),
                after_step_index: Number(c.after_step_index ?? -1),
                recommended_model: recM,
                apply_recommended_model: Boolean($(".psc-apply-model", wrap)?.checked),
              },
            });
            toast("已将该步骤加入本组规划");
          })
        );
        const cancelB = document.createElement("button");
        cancelB.type = "button";
        cancelB.className = "ghost-sm-btn";
        cancelB.textContent = "暂不加入";
        cancelB.addEventListener("click", () =>
          runCardAction(actBox, cancelB, { busyText: "取消中…", doneText: "已取消" }, () =>
            api(`/api/groups/${g.id}/cards/${m.id}`, { method: "POST", body: { card_kind: "propose_step_card", action: "cancel" } })
          )
        );
        actBox.append(okB, cancelB);
      } else {
        actBox.innerHTML =
          c.status === "cancelled"
            ? `<span class="verify-badge-muted">已暂不加入</span>`
            : `<span class="verify-badge-ok">✓ 已写入右侧「当前任务规划」</span>`;
      }
      return wrap;
    }

    return wrap;
  }

  function scrollToMessageNo(msgNo) {
    let el = document.getElementById(`msg-no-${msgNo}`);
    if (!el && STATE.filterMode !== "all") {
      STATE.filterMode = "all";
      renderGroupChat(false);
      renderGroupHeader();
      el = document.getElementById(`msg-no-${msgNo}`);
    }
    if (!el) {
      toast(`未找到消息 #${msgNo}`);
      return;
    }
    let parent = el.parentElement;
    while (parent) {
      if (parent.tagName === "DETAILS") parent.open = true;
      if (parent.hidden) parent.hidden = false;
      parent = parent.parentElement;
    }
    CHAT_SCROLL.pause("group");
    el.scrollIntoView({ behavior: "smooth", block: "center" });
    el.classList.add("highlight-flash");
    setTimeout(() => el.classList.remove("highlight-flash"), 1800);
  }

  // -------------------- Multi-Annotation System & Line-Tracked Markdown / Code Reader (`D-44`) --------------------
  function getPendingAnnotations(gid) {
    const id = gid || STATE.activeGroupId;
    if (!id) return [];
    if (!Array.isArray(STATE.pendingAnnotationsByGroup[id])) {
      STATE.pendingAnnotationsByGroup[id] = [];
    }
    return STATE.pendingAnnotationsByGroup[id];
  }

  function collectSentAnnotations(gid) {
    const msgs = STATE.groupMessages[gid || STATE.activeGroupId] || [];
    const out = [];
    msgs.forEach((m) => {
      if (Array.isArray(m.annotations)) {
        m.annotations.forEach((a) => {
          if (a && typeof a === "object") {
            out.push({ ...a, sent_msg_no: m.msg_no, sent_msg_id: m.id });
          }
        });
      }
    });
    return out;
  }

  function addOrUpdatePendingAnnotation(gid, ann) {
    const list = getPendingAnnotations(gid);
    if (ann.id) {
      const idx = list.findIndex((x) => x.id === ann.id);
      if (idx >= 0) {
        list[idx] = { ...list[idx], ...ann };
        renderComposerAnnotationsDock();
        return list[idx];
      }
    }
    const created = {
      id: ann.id || `ann-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
      kind: ann.kind || "doc",
      target_label: ann.target_label || "",
      file_path: ann.file_path || "",
      line_start: ann.line_start || 0,
      line_end: ann.line_end || 0,
      msg_no: ann.msg_no || 0,
      author: ann.author || "",
      snippet: String(ann.snippet || "").slice(0, 260),
      note: String(ann.note || "").trim(),
    };
    list.push(created);
    renderComposerAnnotationsDock();
    return created;
  }

  function syncLiveDocOverlaysOrRerender() {
    const stages = $$(".md-doc-stage").filter((s) => typeof s._syncOverlay === "function");
    stages.forEach((s) => s._syncOverlay());
    const viewerHasLiveStage = Boolean($("#file-viewer-body .md-doc-stage"));
    if (!viewerHasLiveStage || STATE.mdEditing || STATE.fileViewerMode !== "render") {
      renderFileViewerPane();
    }
  }

  function removePendingAnnotation(gid, annId) {
    const id = gid || STATE.activeGroupId;
    if (!id) return;
    const removed = getPendingAnnotations(id).find((x) => x.id === annId);
    STATE.pendingAnnotationsByGroup[id] = getPendingAnnotations(id).filter((x) => x.id !== annId);
    renderComposerAnnotationsDock();
    if (!removed || removed.kind !== "chat") syncLiveDocOverlaysOrRerender();
    if (!removed || removed.kind === "chat") renderGroupChat(false);
  }

  function jumpToAnnotationAnchor(ann) {
    if (!ann) return;
    if (ann.kind === "chat" && ann.msg_no) {
      scrollToMessageNo(ann.msg_no);
      return;
    }
    if (ann.file_path) {
      STATE.rightCollapsed = false;
      $("#app-shell").classList.toggle("right-collapsed", false);
      switchRightGroupTab("files");
      loadAndShowFile(ann.file_path, "read").then(() => {
        if (ann.line_start) {
          const target = $(`#file-viewer-body [data-line-start="${ann.line_start}"]`) ||
            $$("#file-viewer-body [data-line-start]").find((el) => {
              const s = Number(el.dataset.lineStart || 0);
              const e = Number(el.dataset.lineEnd || s);
              return ann.line_start >= s && ann.line_start <= e;
            });
          if (target) {
            target.scrollIntoView({ behavior: "smooth", block: "center" });
            target.classList.add("highlight-flash");
            setTimeout(() => target.classList.remove("highlight-flash"), 1800);
          }
        }
      });
    }
  }

  function extractCleanBlockText(el) {
    if (!el) return "";
    const clone = el.cloneNode(true);
    $$(".annot-hover-plus, .annot-badge-row", clone).forEach((n) => n.remove());
    return (clone.textContent || "").replace(/\s+/g, " ").trim();
  }

  function openInlineCommentPopover(anchorEl, draftInfo, existingAnn = null, isSentView = false) {
    const pop = $("#inline-comment-popover");
    const g = currentGroup();
    if (!pop || !g || !anchorEl) return;
    // Capture anchor & host reading region rect BEFORE any caller hides anchorEl (e.g., floating quote btn)
    const anchorRect = anchorEl.getBoundingClientRect();
    const hostRegion =
      (anchorEl.closest && (anchorEl.closest("#wide-doc-body") || anchorEl.closest("#file-viewer-body") || anchorEl.closest("#right-sidebar"))) ||
      $("#group-chat-scroll");
    const hostRect = hostRegion ? hostRegion.getBoundingClientRect() : null;

    const positionToRegionRight = () => {
      const pw = pop.offsetWidth || 320;
      const ph = pop.offsetHeight || 160;
      let left;
      if (hostRect && hostRect.width > 0) {
        left = hostRect.right - pw - 14;
        left = Math.max(hostRect.left + 8, left);
      } else {
        left = window.innerWidth - pw - 16;
      }
      left = Math.max(10, Math.min(window.innerWidth - pw - 10, left));
      let top = anchorRect.height > 0 ? anchorRect.top : Math.max(80, window.innerHeight * 0.25);
      if (top + ph > window.innerHeight - 12) {
        top = Math.max(12, window.innerHeight - ph - 12);
      }
      pop.style.left = `${Math.round(left)}px`;
      pop.style.top = `${Math.round(top)}px`;
    };

    pop.innerHTML = "";

    const loc = draftInfo.target_label || draftInfo.file_path || (draftInfo.msg_no ? `#${draftInfo.msg_no}` : "内容片段");
    const head = document.createElement("div");
    head.style.cssText = "display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;gap:8px";
    head.innerHTML = `<strong style="font-size:0.78rem">${isSentView ? `已发批注（#${existingAnn?.sent_msg_no || ""}）` : `批注：${esc(loc)}`}</strong>`;
    const closeB = document.createElement("button");
    closeB.type = "button";
    closeB.className = "ghost-xs-btn";
    closeB.textContent = "关闭";
    closeB.addEventListener("click", () => {
      try { pop.hidePopover(); } catch {}
    });
    head.appendChild(closeB);
    pop.appendChild(head);

    if (draftInfo.snippet) {
      const qBox = document.createElement("div");
      qBox.className = "icp-quote-box";
      qBox.textContent = draftInfo.snippet.slice(0, 140);
      pop.appendChild(qBox);
    }

    if (isSentView && existingAnn) {
      const noteDiv = document.createElement("div");
      noteDiv.style.cssText = "font-size:0.8125rem;margin-bottom:8px;white-space:pre-wrap";
      noteDiv.textContent = existingAnn.note || "（无额外备注）";
      pop.appendChild(noteDiv);
      const foot = document.createElement("div");
      foot.className = "inline-btns";
      foot.style.justifyContent = "flex-end";
      if (existingAnn.sent_msg_no) {
        const jBtn = document.createElement("button");
        jBtn.type = "button";
        jBtn.className = "ghost-xs-btn";
        jBtn.textContent = `查看消息 #${existingAnn.sent_msg_no}`;
        jBtn.addEventListener("click", () => {
          try { pop.hidePopover(); } catch {}
          scrollToMessageNo(existingAnn.sent_msg_no);
        });
        foot.appendChild(jBtn);
      }
      if (!g.archived) {
        const reBtn = document.createElement("button");
        reBtn.type = "button";
        reBtn.className = "primary-xs-btn";
        reBtn.textContent = "修改并再次发起";
        reBtn.addEventListener("click", () => {
          try { pop.hidePopover(); } catch {}
          addOrUpdatePendingAnnotation(g.id, { ...existingAnn, id: "" });
          const inp = $("#chat-input");
          if (inp) inp.focus();
          toast("已带回输入框上方待提交批注栏，可修改后重新发起");
        });
        foot.appendChild(reBtn);
      }
      pop.appendChild(foot);
    } else {
      const ta = document.createElement("textarea");
      ta.rows = 2;
      ta.className = "icp-textarea";
      ta.placeholder = "输入批注…";
      ta.value = (existingAnn && existingAnn.note) || "";
      const autoGrow = () => {
        ta.style.height = "auto";
        ta.style.height = `${Math.min(240, Math.max(56, ta.scrollHeight))}px`;
        positionToRegionRight();
      };
      ta.addEventListener("input", autoGrow);
      pop.appendChild(ta);

      const foot = document.createElement("div");
      foot.className = "inline-btns";
      foot.style.justifyContent = "flex-end";
      const saveBtn = document.createElement("button");
      saveBtn.type = "button";
      saveBtn.className = "primary-xs-btn";
      saveBtn.textContent = existingAnn ? "保存修改" : "加入待提交";
      const doSave = () => {
        const note = ta.value.trim();
        addOrUpdatePendingAnnotation(g.id, {
          ...draftInfo,
          id: existingAnn ? existingAnn.id : "",
          note: note || "请重点核对并优化这一处",
        });
        try { pop.hidePopover(); } catch {}
        if (draftInfo.kind !== "chat") syncLiveDocOverlaysOrRerender();
        if (draftInfo.kind === "chat") renderGroupChat(false);
        toast("已加入待提交批注栏");
      };
      saveBtn.addEventListener("click", doSave);
      ta.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" && !ev.shiftKey) {
          if (ev.isComposing || ev.keyCode === 229) return;
          ev.preventDefault();
          doSave();
        } else if (ev.key === "Escape") {
          try { pop.hidePopover(); } catch {}
        }
      });
      foot.appendChild(saveBtn);
      pop.appendChild(foot);
      setTimeout(() => {
        autoGrow();
        ta.focus();
      }, 20);
    }

    if (pop.showPopover) {
      try { pop.showPopover(); } catch {}
    }
    positionToRegionRight();
  }

  function renderComposerAnnotationsDock() {
    const dock = $("#composer-annotations-dock");
    if (!dock) return;
    const g = currentGroup();
    if (!g || g.archived) {
      dock.hidden = true;
      dock.innerHTML = "";
      return;
    }
    const list = getPendingAnnotations(g.id);
    if (!list.length) {
      dock.hidden = true;
      dock.innerHTML = "";
      return;
    }
    dock.hidden = false;
    const svgSendNow = `<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8h10M9 4l4 4-4 4"/></svg>`;
    const svgEdit = `<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M11.2 2.8a1.5 1.5 0 0 1 2.1 2.1L6 12.2 3 13l.8-3 7.4-7.2z"/></svg>`;
    const svgTrash = `<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 4.5h10M6 4.5V3h4v1.5M5 4.5l.6 8.5h4.8l.6-8.5"/></svg>`;
    const svgChev = STATE.annotationsCollapsed
      ? `<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 10l4-4 4 4"/></svg>`
      : `<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 6l4 4 4-4"/></svg>`;
    const hasBusy = (g.members || []).some(isMemberBusyState);
    const sendTip = hasBusy ? "立刻打断并发送" : "立即发送此批注";

    dock.innerHTML = `
      <div class="ca-head">
        <div class="cq-head-left">
          <strong>待提交批注</strong>
          <span class="cq-count-pill">${list.length}</span>
          <span class="cq-sub-hint">发送消息时将一并打包送达</span>
        </div>
        <div class="inline-btns">
          <button type="button" class="ghost-xs-btn ca-clear-all">全部清空</button>
          <button type="button" class="cq-fold-btn ca-fold-btn" aria-label="${STATE.annotationsCollapsed ? "展开批注列表" : "收起批注列表"}" data-tip="${STATE.annotationsCollapsed ? "展开批注列表" : "收起批注列表"}">${svgChev}</button>
        </div>
      </div>
      <div class="ca-list" ${STATE.annotationsCollapsed ? "hidden" : ""}></div>
    `;
    $(".ca-fold-btn", dock).addEventListener("click", () => {
      STATE.annotationsCollapsed = !STATE.annotationsCollapsed;
      renderComposerAnnotationsDock();
    });
    $(".ca-clear-all", dock).addEventListener("click", () => {
      const hadChat = list.some((x) => x.kind === "chat");
      const hadFile = list.some((x) => x.kind !== "chat");
      STATE.pendingAnnotationsByGroup[g.id] = [];
      STATE.annotationsCollapsed = false;
      renderComposerAnnotationsDock();
      renderComposerQueueDock();
      if (hadFile) syncLiveDocOverlaysOrRerender();
      if (hadChat) renderGroupChat(false);
    });
    if (STATE.annotationsCollapsed) return;
    const listEl = $(".ca-list", dock);
    list.forEach((ann) => {
      const item = document.createElement("div");
      item.className = "ca-item";
      const loc = ann.target_label || ann.file_path || (ann.msg_no ? `#${ann.msg_no}` : "片段");
      item.innerHTML = `
        <button type="button" class="ca-loc-pill" data-tip="点击定位回原文">${esc(loc)}</button>
        <div class="ca-body">
          ${ann.snippet ? `<div class="ca-snippet">「${esc(ann.snippet.slice(0, 64))}」</div>` : ""}
          <div class="ca-note">${esc(ann.note || "")}</div>
        </div>
        <span class="cq-actions">
          <button type="button" class="cq-icon-btn ca-send-now" aria-label="${sendTip}" data-tip="${sendTip}">${svgSendNow}</button>
          <button type="button" class="cq-icon-btn ca-edit" aria-label="编辑批注" data-tip="编辑批注">${svgEdit}</button>
          <button type="button" class="cq-icon-btn is-danger ca-rm" aria-label="删除批注" data-tip="删除批注">${svgTrash}</button>
        </span>
      `;
      $(".ca-loc-pill", item).addEventListener("click", () => jumpToAnnotationAnchor(ann));
      $(".ca-send-now", item).addEventListener("click", async () => {
        removePendingAnnotation(g.id, ann.id);
        const res = await api(`/api/groups/${g.id}/messages`, {
          method: "POST",
          body: {
            text: ann.note || `请结合批注（${loc}）进行处理`,
            annotations: [ann],
            interrupt: hasBusy,
            queue_mode: false,
          },
        });
        if (res && res.group) {
          const gIdx = STATE.groups.findIndex((x) => x.id === res.group.id);
          if (gIdx >= 0) STATE.groups[gIdx] = res.group;
        }
        renderComposerQueueDock();
        renderGroupHeader();
        renderLeftSidebar();
        toast(hasBusy ? "已立刻打断并发送这条批注" : "已发送这条批注");
      });
      $(".ca-edit", item).addEventListener("click", (ev) => openInlineCommentPopover(ev.currentTarget, ann, ann, false));
      $(".ca-rm", item).addEventListener("click", () => removePendingAnnotation(g.id, ann.id));
      listEl.appendChild(item);
    });
  }

  function enhanceInlineFileAndMemberRefs(container, g) {
    if (!container || !g) return;
    const members = g.members || [];
    const memberByName = new Map(members.map((mm) => [String(mm.name || "").toLowerCase(), mm]));
    const gf = STATE.groupFiles[g.id] || {};
    const allFilePaths = [];
    const collectTree = (nodes) => {
      (nodes || []).forEach((n) => {
        if (!n) return;
        if (n.rel_path && !n.is_dir) allFilePaths.push(n.rel_path);
        if (Array.isArray(n.children)) collectTree(n.children);
      });
    };
    (gf.group_files || []).forEach((f) => {
      if (f && f.rel_path) allFilePaths.push(f.rel_path);
    });
    collectTree(gf.tree);

    const resolveFileMatch = (token) => {
      const clean = String(token || "").trim().replace(/^['"`]|['"`]$/g, "");
      if (!clean || clean.includes(" ") || clean.length > 180) return "";
      const exact = allFilePaths.find((p) => p === clean);
      if (exact) return exact;
      const bySuffix = allFilePaths.find((p) => p.endsWith(`/${clean}`) || p.split("/").pop() === clean);
      if (bySuffix) return bySuffix;
      if (/\.(md|markdown|py|js|ts|tsx|jsx|css|html|json|yaml|yml|txt|sh|sql)$/i.test(clean)) {
        return clean;
      }
      return "";
    };

    $$("code", container).forEach((codeEl) => {
      if (codeEl.closest("pre") || codeEl.dataset.refEnhanced) return;
      const raw = (codeEl.textContent || "").trim();
      if (!raw) return;

      const cleanMem = raw.replace(/^@/, "").toLowerCase();
      const matchedMember = memberByName.get(cleanMem);
      if (matchedMember) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "inline-ref-chip is-member";
        btn.textContent = raw;
        btn.dataset.refEnhanced = "1";
        btn.setAttribute(
          "data-tip",
          `${matchedMember.name}（${matchedMember.role_title || (matchedMember.is_owner ? "群主" : "成员")} · ${formatModelShortLabel(matchedMember.model)}）— 点击查看详情`
        );
        btn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          openMemberSettingsModal(matchedMember.id);
        });
        codeEl.replaceWith(btn);
        return;
      }

      const matchedFile = resolveFileMatch(raw);
      if (matchedFile) {
        const isMd = /\.(md|markdown)$/i.test(matchedFile);
        const isHtml = isHtmlFilePath(matchedFile);
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = `inline-ref-chip is-file${isHtml ? " is-html" : ""}`;
        btn.textContent = raw;
        btn.dataset.refEnhanced = "1";
        btn.setAttribute(
          "data-tip",
          isHtml
            ? `单击在右侧查看源码，双击直接用浏览器打开：${matchedFile}`
            : `点击在右侧查看文件：${matchedFile}`
        );
        btn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          STATE.rightCollapsed = false;
          $("#app-shell").classList.toggle("right-collapsed", false);
          switchRightGroupTab("files");
          loadAndShowFile(matchedFile, isMd ? "read" : STATE.fileViewerMode);
        });
        if (isHtml) {
          btn.addEventListener("dblclick", (ev) => {
            ev.stopPropagation();
            ev.preventDefault();
            openHtmlFileInBrowser(matchedFile, g.id);
          });
        }
        codeEl.replaceWith(btn);
      }
    });
  }

  function decorateChatMessageBlocks(container, g, m) {
    if (!container || !g || !m) return;
    enhanceInlineFileAndMemberRefs(container, g);
    const pending = getPendingAnnotations(g.id).filter((a) => a.kind === "chat" && a.msg_no === m.msg_no);
    const sent = collectSentAnnotations(g.id).filter((a) => a.kind === "chat" && a.msg_no === m.msg_no);
    const blocks = $$("p, li, pre, blockquote", container);
    const targets = blocks.length ? blocks : [container];
    targets.forEach((blk, idx) => {
      if (blk.closest("[data-annot-block]")) return;
      const snip = extractCleanBlockText(blk).slice(0, 180);
      if (!snip) return;
      blk.setAttribute("data-annot-block", "1");
      const draftInfo = {
        kind: "chat",
        target_label: `对话 #${m.msg_no} @${m.sender_name || ""}`,
        msg_no: m.msg_no,
        author: m.sender_name || "",
        line_start: idx + 1,
        line_end: idx + 1,
        snippet: snip,
      };
      const pMatch = pending.filter((a) => (a.snippet && snip.includes(a.snippet.slice(0, 20))) || a.line_start === idx + 1);
      const sMatch = sent.filter((a) => (a.snippet && snip.includes(a.snippet.slice(0, 20))) || a.line_start === idx + 1);
      if (pMatch.length) blk.classList.add("has-draft-annot");
      if (pMatch.length || sMatch.length) {
        const row = document.createElement("span");
        row.className = "annot-badge-row";
        pMatch.forEach((a) => {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "annot-badge is-draft";
          b.textContent = "待发批注";
          b.setAttribute("data-tip", a.note || "点击修改这条待提交批注");
          b.addEventListener("click", (ev) => {
            ev.stopPropagation();
            openInlineCommentPopover(b, draftInfo, a, false);
          });
          row.appendChild(b);
        });
        sMatch.forEach((a) => {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "annot-badge";
          b.textContent = `批注 #${a.sent_msg_no || ""}`;
          b.setAttribute("data-tip", a.note || "点击查看或再次发起");
          b.addEventListener("click", (ev) => {
            ev.stopPropagation();
            openInlineCommentPopover(b, draftInfo, a, true);
          });
          row.appendChild(b);
        });
        blk.appendChild(row);
      }
      const plus = document.createElement("button");
      plus.type = "button";
      plus.className = "annot-hover-plus";
      plus.textContent = "+";
      plus.setAttribute("aria-label", "添加批注");
      plus.setAttribute("data-tip", "添加批注到输入框上方");
      plus.addEventListener("click", (ev) => {
        ev.stopPropagation();
        openInlineCommentPopover(plus, draftInfo, null, false);
      });
      blk.appendChild(plus);
    });
  }

  const DOC_LIST_ITEM_RE = /^(\s*)([-*+•▪▸]|\d{1,3}[.)、]|[①-⑩])\s+(.*)$/;

  function parseNestedListGroups(lines, startIndex) {
    const groups = [];
    const stack = [];
    let i = startIndex;
    while (i < lines.length) {
      const m = lines[i].match(DOC_LIST_ITEM_RE);
      if (!m) break;
      const indent = m[1].replace(/\t/g, "  ").length;
      const isOrd = /^\d|[①-⑩]/.test(m[2]);
      const node = { rawItem: m[3], lineNo: i + 1, isOrd, childLists: [] };

      if (!stack.length) {
        const rootGroup = { isOrd, items: [node] };
        groups.push(rootGroup);
        stack.push({ indent, isOrd, items: rootGroup.items, lastNode: node });
      } else {
        while (stack.length > 1 && indent < stack[stack.length - 1].indent) {
          stack.pop();
        }
        const top = stack[stack.length - 1];
        if (indent > top.indent && top.lastNode) {
          const subGroup = { isOrd, items: [node] };
          top.lastNode.childLists.push(subGroup);
          stack.push({ indent, isOrd, items: subGroup.items, lastNode: node });
        } else {
          if (stack.length === 1 && indent < top.indent) {
            top.indent = indent;
          }
          if (isOrd !== top.isOrd) {
            if (stack.length === 1) {
              const newRoot = { isOrd, items: [node] };
              groups.push(newRoot);
              stack[0] = { indent: top.indent, isOrd, items: newRoot.items, lastNode: node };
            } else {
              const parent = stack[stack.length - 2];
              const subGroup = { isOrd, items: [node] };
              parent.lastNode.childLists.push(subGroup);
              stack[stack.length - 1] = { indent: top.indent, isOrd, items: subGroup.items, lastNode: node };
            }
          } else {
            top.items.push(node);
            top.lastNode = node;
          }
        }
      }
      i++;
    }
    return { groups, nextIndex: i };
  }

  function parseDetailsBlock(lines, startIndex) {
    const firstLine = lines[startIndex] || "";
    const openM = firstLine.match(/^\s*<details(?:\s+(open)(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?)?\s*>(.*)$/i);
    if (!openM) return null;
    const isOpen = Boolean(openM[1]);
    const restFirst = openM[2] || "";

    // Single-line <details><summary>Title</summary>Body</details>
    const singleM = restFirst.match(/^\s*<summary>([\s\S]*?)<\/summary>([\s\S]*?)<\/details>\s*$/i);
    if (singleM) {
      return {
        isOpen,
        summary: singleM[1].trim() || "折叠内容",
        bodyLines: singleM[2].trim() ? [singleM[2].trim()] : [],
        bodyStartOffset: startIndex + 1,
        startL: startIndex + 1,
        endL: startIndex + 1,
        nextIndex: startIndex + 1,
      };
    }

    let summary = "";
    let bodyStart = startIndex + 1;
    let i = startIndex + 1;
    let depth = 1;
    const collected = [];

    const firstSumM = restFirst.match(/^\s*<summary>([\s\S]*?)<\/summary>(.*)$/i);
    if (firstSumM) {
      summary = firstSumM[1].trim();
      if (firstSumM[2] && firstSumM[2].trim()) {
        collected.push(firstSumM[2]);
      }
    }

    while (i < lines.length) {
      const cur = lines[i];
      if (!summary && depth === 1) {
        const sumM = cur.match(/^\s*<summary>([\s\S]*?)<\/summary>(.*)$/i);
        if (sumM) {
          summary = sumM[1].trim();
          bodyStart = i + 2;
          if (sumM[2] && sumM[2].trim()) collected.push(sumM[2]);
          i++;
          continue;
        }
      }
      if (/^\s*<details[\s>]/i.test(cur) && !/<\/details>\s*$/i.test(cur)) {
        depth++;
      } else if (/^\s*<\/details>\s*$/i.test(cur)) {
        depth--;
        if (depth === 0) {
          return {
            isOpen,
            summary: summary || "折叠内容",
            bodyLines: collected,
            bodyStartOffset: bodyStart,
            startL: startIndex + 1,
            endL: i + 1,
            nextIndex: i + 1,
          };
        }
      }
      collected.push(cur);
      i++;
    }

    return {
      isOpen,
      summary: summary || "折叠内容",
      bodyLines: collected,
      bodyStartOffset: bodyStart,
      startL: startIndex + 1,
      endL: lines.length,
      nextIndex: lines.length,
    };
  }

  function setMdLiveSaveStatus(text, { sticky = false, clearAfterMs = 0 } = {}) {
    if (STATE.mdSaveStatusTimer) {
      clearTimeout(STATE.mdSaveStatusTimer);
      STATE.mdSaveStatusTimer = null;
    }
    STATE.mdSaveStatusText = text || "";
    syncMdDirtyBadges();
    if (!sticky && clearAfterMs > 0) {
      STATE.mdSaveStatusTimer = setTimeout(() => {
        STATE.mdSaveStatusTimer = null;
        if (!STATE.mdLiveDirty && !STATE.mdLiveSaving && !STATE.mdLiveConflict) {
          STATE.mdSaveStatusText = "";
          syncMdDirtyBadges();
        }
      }, clearAfterMs);
    }
  }

  function updateLiveMdConflictBannerDom() {
    $$(".md-live-conflict-bar").forEach((el) => {
      el.hidden = !STATE.mdLiveConflict;
    });
  }

  function hideMdInlineFloatBar() {
    const bar = document.getElementById("md-inline-float-bar");
    if (bar) bar.hidden = true;
  }

  function ensureMdInlineFloatBar() {
    let bar = document.getElementById("md-inline-float-bar");
    if (bar) return bar;
    bar = document.createElement("div");
    bar.id = "md-inline-float-bar";
    bar.className = "md-inline-float-bar";
    bar.hidden = true;
    bar.setAttribute("contenteditable", "false");
    bar.innerHTML = `
      <button type="button" class="md-fl-btn" data-fl-act="bold" data-tip="加粗 (Cmd/Ctrl+B)"><strong>B</strong></button>
      <button type="button" class="md-fl-btn" data-fl-act="italic" data-tip="斜体 (Cmd/Ctrl+I)"><em>I</em></button>
      <button type="button" class="md-fl-btn" data-fl-act="code" data-tip="行内代码">&lt;/&gt;</button>
      <span class="md-fl-sep"></span>
      <button type="button" class="md-fl-btn" data-fl-act="h2" data-tip="二级标题">H2</button>
      <button type="button" class="md-fl-btn" data-fl-act="quote" data-tip="引用">引用</button>
      <button type="button" class="md-fl-btn" data-fl-act="toggle" data-tip="收进折叠内容段">折叠块</button>
      <span class="md-fl-sep"></span>
      <button type="button" class="md-fl-btn is-accent" data-fl-act="annotate" data-tip="给选中内容添加批注发给 AI">+ 批注</button>
    `;
    bar.addEventListener("mousedown", (ev) => {
      ev.preventDefault();
    });
    bar.addEventListener("click", async (ev) => {
      const btn = ev.target.closest("[data-fl-act]");
      if (!btn) return;
      const act = btn.dataset.flAct;
      const root = STATE.mdLiveRootEl;
      if (!root) {
        hideMdInlineFloatBar();
        return;
      }
      if (act === "annotate") {
        const sel = window.getSelection();
        const selectedTxt = (sel ? sel.toString() : "").trim();
        const anchorBase = sel && sel.anchorNode
          ? (sel.anchorNode.nodeType === 1 ? sel.anchorNode : sel.anchorNode.parentElement)
          : null;
        const anchorEl = anchorBase?.closest("[data-annot-block]") || anchorBase?.closest(MD_ANNOT_BLOCK_SELECTOR) || null;
        const d = STATE.activeFileData;
        const relPath = d ? d.rel_path : STATE.activeFilePath || "";
        const shortName = relPath.split("/").pop() || relPath;
        const [lineStart, lineEnd] = resolveLiveBlockLineRange(root, anchorEl);
        const loc = lineStart === lineEnd ? `${shortName} L${lineStart}` : `${shortName} L${lineStart}-${lineEnd}`;
        const draftInfo = {
          kind: "doc",
          target_label: loc,
          file_path: relPath,
          line_start: lineStart,
          line_end: lineEnd,
          snippet: (selectedTxt || getBlockOwnText(anchorEl)).trim().slice(0, 160),
        };
        hideMdInlineFloatBar();
        openInlineCommentPopover(btn, draftInfo, null, false);
        return;
      }
      await applyWysiwygToolbarAction(root, act, () => {
        root.dispatchEvent(new Event("input", { bubbles: true }));
      });
      hideMdInlineFloatBar();
    });
    document.body.appendChild(bar);
    document.addEventListener("mousedown", (ev) => {
      if (!bar.hidden && !bar.contains(ev.target)) {
        hideMdInlineFloatBar();
      }
    });
    return bar;
  }

  function positionMdInlineFloatBar(root) {
    const bar = ensureMdInlineFloatBar();
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || !sel.rangeCount || !root || !root.isConnected) {
      bar.hidden = true;
      return;
    }
    const range = sel.getRangeAt(0);
    if (!root.contains(range.commonAncestorContainer)) {
      bar.hidden = true;
      return;
    }
    if (!sel.toString().trim()) {
      bar.hidden = true;
      return;
    }
    const rect = range.getBoundingClientRect();
    if (!rect || (!rect.width && !rect.height)) {
      bar.hidden = true;
      return;
    }
    bar.hidden = false;
    const bw = bar.offsetWidth || 280;
    const bh = bar.offsetHeight || 34;
    let left = rect.left + rect.width / 2 - bw / 2;
    left = Math.max(10, Math.min(window.innerWidth - bw - 10, left));
    let top = rect.top - bh - 8;
    if (top < 10) top = rect.bottom + 8;
    bar.style.left = `${Math.round(left)}px`;
    bar.style.top = `${Math.round(top)}px`;
  }

  async function flushLiveMdAutoSave({ force = false, explicit = false } = {}) {
    if (STATE.mdLiveSaveTimer) {
      clearTimeout(STATE.mdLiveSaveTimer);
      STATE.mdLiveSaveTimer = null;
    }
    const root = STATE.mdLiveRootEl;
    const g = currentGroup();
    const d = STATE.activeFileData;
    if (!root || !root.isConnected || !g || !d || !canEditActiveMarkdownFile()) return true;
    if (STATE.mdLiveSaving) return false;
    const nextMd = editableDomToMarkdown(root);
    if (!force && !explicit && (nextMd === STATE.mdLiveBaseNormalized || nextMd === String(d.content || ""))) {
      STATE.mdLiveDirty = false;
      setMdLiveSaveStatus("");
      return true;
    }

    STATE.mdLiveSaving = true;
    setMdLiveSaveStatus("保存中…", { sticky: true });
    try {
      if (d.is_wiki_page && d.wiki_rel_path) {
        const res = await api(`/api/groups/${g.id}/wiki/page`, {
          method: "PUT",
          body: { path: d.wiki_rel_path, content: nextMd, summary: `即时编辑 ${d.wiki_rel_path}` },
        });
        if (res.overview) STATE.projectWikis[g.id] = { ok: true, ...res.overview };
        d.content = nextMd;
        STATE.mdLiveBaseNormalized = nextMd;
        STATE.mdLiveDirty = false;
        STATE.mdLiveConflict = false;
        updateLiveMdConflictBannerDom();
        setMdLiveSaveStatus("已保存", { clearAfterMs: 1800 });
        if (explicit) toast("百科文档已保存");
        return true;
      }

      const res = await api(`/api/groups/${g.id}/file-content`, {
        method: "PUT",
        body: {
          path: d.rel_path,
          content: nextMd,
          expected_sha256: STATE.mdLiveBaseSha || "",
          force: Boolean(force),
          auto_save: !explicit,
        },
      });
      if (res.needs_confirm && res.conflict) {
        STATE.mdLiveConflict = true;
        updateLiveMdConflictBannerDom();
        setMdLiveSaveStatus("保存冲突", { sticky: true });
        return false;
      }
      if (!res.ok) {
        setMdLiveSaveStatus("保存失败", { sticky: true });
        toast(res.error || "保存失败");
        return false;
      }
      if (res.file) {
        STATE.activeFileData = res.file;
      } else {
        d.content = nextMd;
      }
      STATE.mdLiveBaseSha = String(STATE.activeFileData?.content_sha256 || "");
      STATE.mdLiveBaseNormalized = nextMd;
      STATE.mdLastSelfSaveSha = STATE.mdLiveBaseSha;
      STATE.mdLastSelfSaveAt = Date.now();
      STATE.mdLiveDirty = false;
      STATE.mdLiveConflict = false;
      updateLiveMdConflictBannerDom();
      if (res.files) {
        STATE.groupFiles[g.id] = res.files;
        renderGroupFilesTab();
      }
      const restoreBtn = $("#btn-restore-snapshot");
      const latest = STATE.activeFileData?.latest_snapshot;
      if (restoreBtn) {
        restoreBtn.hidden = !latest || Boolean(g && g.archived);
        if (latest) restoreBtn.onclick = () => handleRestoreSnapshot(latest.id, STATE.activeFileData.rel_path);
      }
      setMdLiveSaveStatus("已保存", { clearAfterMs: 1800 });
      if (explicit) toast(res.unchanged ? "内容无变化" : "已保存（修改前已自动留备份）");
      return true;
    } catch (err) {
      setMdLiveSaveStatus("保存失败", { sticky: true });
      toast(err?.message || "自动保存失败");
      return false;
    } finally {
      STATE.mdLiveSaving = false;
    }
  }

  function scheduleLiveMdAutoSave() {
    if (STATE.mdLiveSaveTimer) clearTimeout(STATE.mdLiveSaveTimer);
    if (STATE.mdLiveConflict) return;
    STATE.mdLiveSaveTimer = setTimeout(() => {
      STATE.mdLiveSaveTimer = null;
      flushLiveMdAutoSave({ force: false, explicit: false });
    }, 1200);
  }

  function applyHeadingFoldVisibility(containerRoot) {
    if (!containerRoot) return;
    const children = Array.from(containerRoot.children);
    let hideUntilLv = 0;
    for (const el of children) {
      const hm = el.tagName && el.tagName.match(/^H([1-6])$/i);
      const lv = hm ? Number(hm[1]) : 0;
      if (lv > 0 && hideUntilLv > 0 && lv <= hideUntilLv) {
        hideUntilLv = 0;
      }
      if (hideUntilLv > 0) {
        el.classList.add("is-heading-folded-hidden");
      } else {
        el.classList.remove("is-heading-folded-hidden");
        if (lv > 0 && lv <= 3 && el.dataset.folded === "1") {
          hideUntilLv = lv;
        }
      }
    }
  }

  function wireToggleBlockBehavior(det, isLiveEditable) {
    const sum = det.querySelector(":scope > summary.md-toggle-summary");
    if (!sum) return;
    const caret = sum.querySelector(":scope > .md-toggle-caret");
    const titleEl = sum.querySelector(":scope > .md-toggle-title");
    if (caret) {
      caret.addEventListener("click", (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        det.open = !det.open;
        requestAnimationFrame(() => det.closest(".md-doc-stage")?._syncOverlay?.());
      });
    }
    if (isLiveEditable) {
      sum.addEventListener("click", (ev) => {
        if (ev.target.closest(".md-toggle-caret") || ev.target.closest(".annot-hover-plus") || ev.target.closest(".annot-badge")) {
          return;
        }
        // Clicking title text in live-editable mode focuses text for editing instead of snapping toggle shut
        ev.preventDefault();
        if (titleEl && !titleEl.contains(ev.target)) {
          titleEl.focus?.();
        }
      });
      sum.addEventListener("keydown", (ev) => {
        if (ev.key === " ") {
          ev.preventDefault();
          try {
            document.execCommand("insertText", false, " ");
          } catch (_e) { /* noop */ }
        }
      });
    }
  }

  const MD_ANNOT_BLOCK_SELECTOR = "li, p, h1, h2, h3, h4, blockquote, pre, summary, .md-table-wrap";

  function getBlockOwnText(el) {
    if (!el || el.nodeType !== 1) return "";
    const tag = el.tagName.toUpperCase();
    if (tag === "LI") {
      const parts = [];
      Array.from(el.childNodes).forEach((ch) => {
        if (ch.nodeType === 3) {
          parts.push(ch.nodeValue || "");
        } else if (ch.nodeType === 1) {
          const cTag = ch.tagName.toUpperCase();
          if (cTag === "UL" || cTag === "OL" || cTag === "INPUT") return;
          if (ch.classList?.contains("annot-hover-plus") || ch.classList?.contains("annot-badge-row")) return;
          parts.push(ch.textContent || "");
        }
      });
      return parts.join("");
    }
    if (tag === "SUMMARY") {
      const t = el.querySelector(":scope > .md-toggle-title");
      return (t ? t.textContent : el.textContent) || "";
    }
    return el.textContent || "";
  }

  function isListItemEmpty(li) {
    if (!li || li.tagName !== "LI") return false;
    const own = getBlockOwnText(li).replace(/[\u200b\u00a0\s]/g, "");
    if (own.length > 0) return false;
    for (const ch of Array.from(li.childNodes)) {
      if (ch.nodeType === 1) {
        const t = ch.tagName.toUpperCase();
        if (t === "IMG" || t === "HR" || t === "TABLE") return false;
      }
    }
    return true;
  }

  function ensureEmptyListItemsClickable(root) {
    if (!root) return;
    root.querySelectorAll("li").forEach((li) => {
      if (li.classList.contains("md-task-item")) {
        const sp = li.querySelector(":scope > span");
        if (sp && !sp.textContent.replace(/[\u200b\u00a0]/g, "") && !sp.querySelector("br")) {
          sp.appendChild(document.createElement("br"));
        }
        return;
      }
      const firstSub = Array.from(li.children).find((c) => c.tagName === "UL" || c.tagName === "OL") || null;
      let hasOwnNode = false;
      for (const ch of Array.from(li.childNodes)) {
        if (ch === firstSub) break;
        if (ch.nodeType === 3 && (ch.nodeValue || "").replace(/\u200b/g, "").length > 0) {
          hasOwnNode = true;
          break;
        }
        if (ch.nodeType === 1) {
          if (ch.tagName === "BR") {
            hasOwnNode = true;
            break;
          }
          if (ch.tagName !== "UL" && ch.tagName !== "OL") {
            hasOwnNode = true;
            break;
          }
        }
      }
      if (!hasOwnNode) {
        const br = document.createElement("br");
        if (firstSub) li.insertBefore(br, firstSub);
        else li.appendChild(br);
      }
    });
  }

  function getCaretOffsetInOwnContent(el, sel) {
    if (!el || !sel || !sel.rangeCount) return 0;
    try {
      const range = document.createRange();
      const chk = el.tagName === "LI" ? el.querySelector(':scope > input[type="checkbox"].md-task-chk') : null;
      if (chk && chk.nextSibling) {
        range.setStartBefore(chk.nextSibling);
      } else {
        range.setStart(el, 0);
      }
      range.setEnd(sel.anchorNode, sel.anchorOffset);
      return range.toString().replace(/\u200b/g, "").length;
    } catch (_e) {
      return 0;
    }
  }

  function restoreCaretInOwnContent(el, targetOffset = 0, { toEnd = false } = {}) {
    if (!el) return;
    const sel = window.getSelection();
    if (!sel) return;
    const textNodes = [];
    const walk = (node) => {
      for (const ch of Array.from(node.childNodes)) {
        if (ch.nodeType === 3) {
          textNodes.push(ch);
        } else if (ch.nodeType === 1) {
          const t = ch.tagName.toUpperCase();
          if (t === "UL" || t === "OL" || ch.getAttribute("contenteditable") === "false") continue;
          walk(ch);
        }
      }
    };
    walk(el);
    const range = document.createRange();
    if (!textNodes.length) {
      const span = el.classList?.contains("md-task-item") ? el.querySelector(":scope > span") : null;
      const host = span || el;
      range.setStart(host, 0);
      range.collapse(true);
      sel.removeAllRanges();
      sel.addRange(range);
      return;
    }
    if (toEnd) {
      const last = textNodes[textNodes.length - 1];
      range.setStart(last, (last.nodeValue || "").length);
      range.collapse(true);
      sel.removeAllRanges();
      sel.addRange(range);
      return;
    }
    let rem = Math.max(0, targetOffset);
    for (const tn of textNodes) {
      const len = (tn.nodeValue || "").length;
      if (rem <= len) {
        range.setStart(tn, rem);
        range.collapse(true);
        sel.removeAllRanges();
        sel.addRange(range);
        return;
      }
      rem -= len;
    }
    const last = textNodes[textNodes.length - 1];
    range.setStart(last, (last.nodeValue || "").length);
    range.collapse(true);
    sel.removeAllRanges();
    sel.addRange(range);
  }

  function isCaretAtStartOfOwnContent(sel, el) {
    if (!sel || !sel.isCollapsed || !sel.rangeCount || !el) return false;
    return getCaretOffsetInOwnContent(el, sel) === 0;
  }

  function isCaretAtEndOfOwnContent(sel, el) {
    if (!sel || !sel.isCollapsed || !sel.rangeCount || !el) return false;
    const ownLen = getBlockOwnText(el).replace(/\u200b/g, "").length;
    const curOff = getCaretOffsetInOwnContent(el, sel);
    return curOff >= ownLen;
  }

  function indentListItem(li, root) {
    if (!li || li.tagName !== "LI" || !root || !root.contains(li)) return false;
    const prevLi = li.previousElementSibling;
    if (!prevLi || prevLi.tagName !== "LI") return false;
    const parentList = li.parentElement;
    if (!parentList || (parentList.tagName !== "UL" && parentList.tagName !== "OL")) return false;
    const sel = window.getSelection();
    const caretOff = getCaretOffsetInOwnContent(li, sel);

    let subList =
      prevLi.lastElementChild && (prevLi.lastElementChild.tagName === "UL" || prevLi.lastElementChild.tagName === "OL")
        ? prevLi.lastElementChild
        : null;
    if (!subList) {
      subList = document.createElement(parentList.tagName.toLowerCase());
      prevLi.appendChild(subList);
    }
    subList.appendChild(li);
    ensureEmptyListItemsClickable(root);
    restoreCaretInOwnContent(li, caretOff);
    return true;
  }

  function outdentListItem(li, root) {
    if (!li || li.tagName !== "LI" || !root || !root.contains(li)) return false;
    const parentList = li.parentElement;
    if (!parentList || (parentList.tagName !== "UL" && parentList.tagName !== "OL")) return false;
    const sel = window.getSelection();
    const caretOff = getCaretOffsetInOwnContent(li, sel);

    const followingSiblings = [];
    let sib = li.nextElementSibling;
    while (sib) {
      if (sib.tagName === "LI") followingSiblings.push(sib);
      sib = sib.nextElementSibling;
    }

    const grandParent = parentList.parentElement;
    if (grandParent && grandParent.tagName === "LI" && grandParent.parentElement) {
      if (followingSiblings.length) {
        let ownSub =
          li.lastElementChild && (li.lastElementChild.tagName === "UL" || li.lastElementChild.tagName === "OL")
            ? li.lastElementChild
            : null;
        if (!ownSub) {
          ownSub = document.createElement(parentList.tagName.toLowerCase());
          li.appendChild(ownSub);
        }
        followingSiblings.forEach((s) => ownSub.appendChild(s));
      }
      grandParent.parentElement.insertBefore(li, grandParent.nextSibling);
      if (!parentList.children.length) parentList.remove();
      ensureEmptyListItemsClickable(root);
      restoreCaretInOwnContent(li, caretOff);
      return true;
    }

    // Top-level list item -> convert to a clean <p> paragraph
    const hostParent = parentList.parentElement;
    if (!hostParent) return false;
    const p = document.createElement("p");
    const ownSubLists = [];
    Array.from(li.childNodes).forEach((ch) => {
      if (ch.nodeType === 1 && (ch.tagName === "UL" || ch.tagName === "OL")) {
        ownSubLists.push(ch);
      } else if (ch.nodeType === 1 && ch.classList?.contains("md-task-chk")) {
        // drop checkbox when exiting task list
      } else if (ch.nodeType === 1 && li.classList.contains("md-task-item") && ch.tagName === "SPAN") {
        while (ch.firstChild) p.appendChild(ch.firstChild);
      } else {
        p.appendChild(ch);
      }
    });
    if (!p.textContent.replace(/[\u200b\u00a0]/g, "") && !p.querySelector("br")) {
      p.innerHTML = "<br>";
    }
    li.remove();
    hostParent.insertBefore(p, parentList.nextSibling);
    let anchor = p;
    ownSubLists.forEach((sub) => {
      hostParent.insertBefore(sub, anchor.nextSibling);
      anchor = sub;
    });
    if (followingSiblings.length) {
      const tailList = document.createElement(parentList.tagName.toLowerCase());
      followingSiblings.forEach((s) => tailList.appendChild(s));
      hostParent.insertBefore(tailList, anchor.nextSibling);
    }
    if (!parentList.children.length) parentList.remove();
    ensureEmptyListItemsClickable(root);
    restoreCaretInOwnContent(p, caretOff);
    return true;
  }

  function looksLikeMarkdownSyntax(text) {
    const s = String(text || "").replace(/\r\n?/g, "\n");
    if (!s.trim()) return false;
    const lines = s.split("\n");
    if (lines.some((ln) => /^\s*([-*+•▪▸]|\d{1,3}[.)、]|[①-⑩])\s+\S/.test(ln))) return true;
    if (lines.some((ln) => /^\s*#{1,6}\s+\S/.test(ln))) return true;
    if (lines.some((ln) => /^\s*```/.test(ln))) return true;
    if (lines.some((ln) => /^\s*>\s+\S/.test(ln))) return true;
    if (lines.some((ln) => /^\s*<details[\s>]/i.test(ln))) return true;
    if (lines.some((ln, idx) => ln.includes("|") && idx + 1 < lines.length && /^\s*\|?[\s:-]+\|/.test(lines[idx + 1]))) return true;
    if (/\*\*[^*\n]+\*\*|`[^`\n]+`|\[[^\]]+\]\(https?:\/\/[^)]+\)/.test(s)) return true;
    return false;
  }

  function htmlFragmentToCleanMarkdown(html) {
    if (!html || typeof html !== "string") return "";
    try {
      const doc = new DOMParser().parseFromString(html, "text/html");
      const body = doc.body;
      if (!body) return "";
      body.querySelectorAll("script, style, meta, link, title, noscript").forEach((n) => n.remove());
      const hasSemantic = Boolean(
        body.querySelector("ul, ol, li, h1, h2, h3, h4, h5, h6, blockquote, pre, table, strong, b, em, i, del, s, a, details")
      );
      if (!hasSemantic) return "";
      // Unwrap Google Docs / external wrappers like <b style="font-weight:normal">
      body.querySelectorAll("b, strong").forEach((el) => {
        const fw = (el.style?.fontWeight || "").trim().toLowerCase();
        if (fw === "normal" || fw === "400" || fw === "300") {
          const frag = doc.createDocumentFragment();
          while (el.firstChild) frag.appendChild(el.firstChild);
          el.replaceWith(frag);
        }
      });
      body.querySelectorAll("span").forEach((sp) => {
        const fw = (sp.style?.fontWeight || "").trim().toLowerCase();
        const fs = (sp.style?.fontStyle || "").trim().toLowerCase();
        const isBold = fw === "bold" || fw === "bolder" || (Number(fw) >= 600);
        const isItalic = fs === "italic";
        if (isBold || isItalic) {
          let wrapped = doc.createDocumentFragment();
          while (sp.firstChild) wrapped.appendChild(sp.firstChild);
          if (isItalic) {
            const em = doc.createElement("em");
            em.appendChild(wrapped);
            wrapped = em;
          }
          if (isBold) {
            const st = doc.createElement("strong");
            st.appendChild(wrapped);
            wrapped = st;
          }
          sp.replaceWith(wrapped);
        }
      });
      return editableDomToMarkdown(body);
    } catch (_e) {
      return "";
    }
  }

  function insertPlainTextAtCaret(text) {
    try {
      document.execCommand("insertText", false, text);
    } catch (_e) {
      const sel = window.getSelection();
      if (sel && sel.rangeCount) {
        const range = sel.getRangeAt(0);
        range.deleteContents();
        range.insertNode(document.createTextNode(text));
        range.collapse(false);
      }
    }
  }

  function handleSmartMarkdownPaste(ev, editorRoot, onMutated) {
    const plainText = ev.clipboardData?.getData("text/plain") || "";
    const htmlData = ev.clipboardData?.getData("text/html") || "";
    if (!plainText && !htmlData) return;

    const sel = window.getSelection();
    const anchorEl =
      sel && sel.anchorNode
        ? sel.anchorNode.nodeType === 1
          ? sel.anchorNode
          : sel.anchorNode.parentElement
        : null;

    // Inside code block or inline code: paste verbatim plain text
    if (anchorEl && anchorEl.closest("pre, code")) {
      ev.preventDefault();
      insertPlainTextAtCaret(plainText);
      if (typeof onMutated === "function") onMutated();
      return;
    }

    const normPlain = plainText.replace(/\r\n?/g, "\n");
    const hasExplicitIndentedMd =
      /^\s{2,}[-*+]\s+\S/m.test(normPlain) ||
      /^[-*+]\s+\S/m.test(normPlain) ||
      /^#{1,6}\s+\S/m.test(normPlain) ||
      /^```/m.test(normPlain) ||
      /^\s*<details[\s>]/im.test(normPlain);
    const htmlHasList = /<(ul|ol)\b/i.test(htmlData);

    let mdSource = "";
    if (htmlHasList && !hasExplicitIndentedMd) {
      mdSource = htmlFragmentToCleanMarkdown(htmlData) || normPlain;
    } else if (looksLikeMarkdownSyntax(normPlain)) {
      mdSource = normPlain;
    } else {
      const fromHtml = htmlFragmentToCleanMarkdown(htmlData);
      mdSource = fromHtml || "";
    }

    // Pure plain text with no Markdown or rich HTML structure
    if (!mdSource) {
      ev.preventDefault();
      insertPlainTextAtCaret(normPlain);
      ensureEmptyListItemsClickable(editorRoot);
      if (typeof onMutated === "function") onMutated();
      return;
    }

    ev.preventDefault();
    const parsedHtml = markdownToEditableHtml(mdSource);
    const tmp = document.createElement("div");
    tmp.innerHTML = parsedHtml;
    const blocks = Array.from(tmp.children);
    if (!blocks.length) {
      insertPlainTextAtCaret(normPlain);
      if (typeof onMutated === "function") onMutated();
      return;
    }

    // Delete any selected range first
    if (sel && sel.rangeCount && !sel.isCollapsed) {
      sel.getRangeAt(0).deleteContents();
    }

    // Single inline paragraph -> insert inline at caret
    if (blocks.length === 1 && blocks[0].tagName === "P") {
      const innerHtml = blocks[0].innerHTML;
      try {
        document.execCommand("insertHTML", false, innerHtml);
      } catch (_e) {
        insertPlainTextAtCaret(blocks[0].textContent || normPlain);
      }
      ensureEmptyListItemsClickable(editorRoot);
      if (typeof onMutated === "function") onMutated();
      return;
    }

    // Multi-block or structured paste (lists, headings, code blocks, quotes, tables, toggles)
    const curNode =
      sel && sel.anchorNode
        ? sel.anchorNode.nodeType === 1
          ? sel.anchorNode
          : sel.anchorNode.parentElement
        : null;
    const curLi = curNode && editorRoot.contains(curNode) ? curNode.closest("li") : null;
    let lastFocusTarget = null;

    if (curLi && editorRoot.contains(curLi)) {
      const parentList = curLi.parentElement;
      const firstBlock = blocks[0];
      if ((firstBlock.tagName === "UL" || firstBlock.tagName === "OL") && parentList) {
        const pastedLis = Array.from(firstBlock.children).filter((c) => c.tagName === "LI");
        const afterBlocks = blocks.slice(1);
        const wasEmpty = isListItemEmpty(curLi);
        const atStart = !wasEmpty && isCaretAtStartOfOwnContent(sel, curLi);
        const atEnd = !wasEmpty && isCaretAtEndOfOwnContent(sel, curLi);

        if (wasEmpty) {
          pastedLis.forEach((pLi) => parentList.insertBefore(pLi, curLi));
          curLi.remove();
        } else if (atStart) {
          pastedLis.forEach((pLi) => parentList.insertBefore(pLi, curLi));
        } else if (atEnd) {
          let ref = curLi;
          pastedLis.forEach((pLi) => {
            parentList.insertBefore(pLi, ref.nextSibling);
            ref = pLi;
          });
        } else {
          // Mid-line split inside curLi
          const range = sel.getRangeAt(0);
          const tailRange = document.createRange();
          tailRange.setStart(range.endContainer, range.endOffset);
          const firstSub = Array.from(curLi.children).find((c) => c.tagName === "UL" || c.tagName === "OL");
          if (firstSub) tailRange.setEndBefore(firstSub);
          else tailRange.setEnd(curLi, curLi.childNodes.length);
          const tailFrag = tailRange.extractContents();
          const tailLi = document.createElement("li");
          tailLi.appendChild(tailFrag);
          let ref = curLi;
          pastedLis.forEach((pLi) => {
            parentList.insertBefore(pLi, ref.nextSibling);
            ref = pLi;
          });
          if (!isListItemEmpty(tailLi)) {
            parentList.insertBefore(tailLi, ref.nextSibling);
          }
        }
        lastFocusTarget = pastedLis[pastedLis.length - 1] || curLi;

        if (afterBlocks.length) {
          let topList = parentList;
          while (topList.parentElement && topList.parentElement.closest("ul, ol") && editorRoot.contains(topList.parentElement.closest("ul, ol"))) {
            topList = topList.parentElement.closest("ul, ol");
          }
          let refBlock = topList;
          afterBlocks.forEach((b) => {
            if (refBlock.parentElement) {
              refBlock.parentElement.insertBefore(b, refBlock.nextSibling);
              refBlock = b;
            }
          });
          lastFocusTarget = afterBlocks[afterBlocks.length - 1];
        }
      } else {
        // Pasting non-list blocks while inside an <li>
        let insertRef = curLi;
        if (isListItemEmpty(curLi)) {
          let guard = 0;
          while (insertRef && insertRef.tagName === "LI" && guard < 10) {
            outdentListItem(insertRef, editorRoot);
            const curSel = window.getSelection();
            const n = curSel && curSel.anchorNode ? (curSel.anchorNode.nodeType === 1 ? curSel.anchorNode : curSel.anchorNode.parentElement) : null;
            insertRef = n && editorRoot.contains(n) ? n.closest("li, p") : null;
            guard++;
          }
          if (insertRef && insertRef.tagName === "P" && insertRef.parentElement) {
            blocks.forEach((b) => insertRef.parentElement.insertBefore(b, insertRef));
            insertRef.remove();
            lastFocusTarget = blocks[blocks.length - 1];
          }
        }
        if (!lastFocusTarget) {
          let topList = curLi.closest("ul, ol");
          while (topList?.parentElement?.closest("ul, ol") && editorRoot.contains(topList.parentElement.closest("ul, ol"))) {
            topList = topList.parentElement.closest("ul, ol");
          }
          let ref = topList || editorRoot.lastElementChild;
          blocks.forEach((b) => {
            if (ref && ref.parentElement) {
              ref.parentElement.insertBefore(b, ref.nextSibling);
              ref = b;
            } else {
              editorRoot.appendChild(b);
            }
          });
          lastFocusTarget = blocks[blocks.length - 1];
        }
      }
    } else {
      const curBlock =
        curNode && editorRoot.contains(curNode)
          ? curNode.closest("p, h1, h2, h3, h4, h5, h6, blockquote, pre, details, .md-table-wrap")
          : null;
      if (curBlock && curBlock.parentElement && editorRoot.contains(curBlock)) {
        const isEmptyBlock = curBlock.tagName === "P" && !curBlock.textContent.replace(/[\u200b\u00a0\s]/g, "");
        if (isEmptyBlock) {
          blocks.forEach((b) => curBlock.parentElement.insertBefore(b, curBlock));
          curBlock.remove();
        } else if (isCaretAtStartOfOwnContent(sel, curBlock)) {
          blocks.forEach((b) => curBlock.parentElement.insertBefore(b, curBlock));
        } else {
          let ref = curBlock;
          blocks.forEach((b) => {
            ref.parentElement.insertBefore(b, ref.nextSibling);
            ref = b;
          });
        }
      } else {
        blocks.forEach((b) => editorRoot.appendChild(b));
      }
      lastFocusTarget = blocks[blocks.length - 1];
    }

    editorRoot.querySelectorAll("details.md-toggle-block").forEach((det) => {
      if (!det.dataset.toggleWired) {
        det.dataset.toggleWired = "1";
        wireToggleBlockBehavior(det, true);
      }
    });
    ensureEmptyListItemsClickable(editorRoot);
    if (lastFocusTarget) {
      let leaf = lastFocusTarget;
      if (leaf.tagName === "UL" || leaf.tagName === "OL") {
        const allLis = leaf.querySelectorAll("li");
        if (allLis.length) leaf = allLis[allLis.length - 1];
      }
      restoreCaretInOwnContent(leaf, 0, { toEnd: true });
    }
    if (typeof onMutated === "function") onMutated();
  }

  function handleLiveListKeydown(ev, editorRoot, onMutated) {
    if (ev.isComposing || ev.keyCode === 229) return false;
    const sel = window.getSelection();
    const anchorEl =
      sel && sel.anchorNode
        ? sel.anchorNode.nodeType === 1
          ? sel.anchorNode
          : sel.anchorNode.parentElement
        : null;
    const liNode = anchorEl && editorRoot.contains(anchorEl) ? anchorEl.closest("li") : null;

    if (ev.key === "Tab" && liNode && editorRoot.contains(liNode)) {
      ev.preventDefault();
      const changed = ev.shiftKey ? outdentListItem(liNode, editorRoot) : indentListItem(liNode, editorRoot);
      if (changed && typeof onMutated === "function") onMutated();
      return true;
    }

    if (ev.key === "Enter" && !ev.shiftKey && liNode && editorRoot.contains(liNode) && sel && sel.isCollapsed) {
      if (isListItemEmpty(liNode)) {
        ev.preventDefault();
        if (outdentListItem(liNode, editorRoot) && typeof onMutated === "function") onMutated();
        return true;
      }
      requestAnimationFrame(() => ensureEmptyListItemsClickable(editorRoot));
      return false;
    }

    if (ev.key === "Backspace" && liNode && editorRoot.contains(liNode) && sel && sel.isCollapsed) {
      if (isCaretAtStartOfOwnContent(sel, liNode)) {
        const parentList = liNode.parentElement;
        const isNested = Boolean(parentList && parentList.parentElement && parentList.parentElement.tagName === "LI");
        if (isNested || isListItemEmpty(liNode)) {
          ev.preventDefault();
          if (outdentListItem(liNode, editorRoot) && typeof onMutated === "function") onMutated();
          return true;
        }
      }
    }

    if (ev.key === " " || ev.key === "Enter") {
      if (sel && sel.isCollapsed && sel.anchorNode && sel.anchorNode.nodeType === 3) {
        const txtBefore = (sel.anchorNode.nodeValue || "").slice(0, sel.anchorOffset);
        if ((txtBefore === ">>" || txtBefore === "/折叠") && !sel.anchorNode.parentElement?.closest("pre, code")) {
          ev.preventDefault();
          const range = document.createRange();
          range.setStart(sel.anchorNode, 0);
          range.setEnd(sel.anchorNode, sel.anchorOffset);
          sel.removeAllRanges();
          sel.addRange(range);
          document.execCommand("delete");
          applyWysiwygToolbarAction(editorRoot, "toggle", onMutated);
          return true;
        }
        if (ev.key === " ") {
          const shortcutMap = {
            "#": "H1",
            "##": "H2",
            "###": "H3",
            ">": "BLOCKQUOTE",
            "-": "UL",
            "*": "UL",
            "1.": "OL",
          };
          const cmd = shortcutMap[txtBefore];
          if (cmd && !sel.anchorNode.parentElement?.closest("pre, code, summary")) {
            ev.preventDefault();
            const range = document.createRange();
            range.setStart(sel.anchorNode, 0);
            range.setEnd(sel.anchorNode, sel.anchorOffset);
            sel.removeAllRanges();
            sel.addRange(range);
            document.execCommand("delete");
            if (cmd === "UL") document.execCommand("insertUnorderedList");
            else if (cmd === "OL") document.execCommand("insertOrderedList");
            else document.execCommand("formatBlock", false, cmd);
            ensureEmptyListItemsClickable(editorRoot);
            if (typeof onMutated === "function") onMutated();
            return true;
          }
        }
      }
    }
    return false;
  }

  function resolveLiveBlockLineRange(root, blockEl) {
    if (!blockEl) return [1, 1];
    if (blockEl.dataset?.lineStart && !STATE.mdLiveDirty) {
      const ls = Number(blockEl.dataset.lineStart) || 1;
      const le = Number(blockEl.dataset.lineEnd) || ls;
      return [ls, le];
    }
    const ownText = getBlockOwnText(blockEl).trim();
    if (root && ownText) {
      const mdLines = editableDomToMarkdown(root).split("\n");
      const needle = ownText.slice(0, 48);
      const hintLine = Number(blockEl.dataset?.lineStart || 0);
      let bestIdx = -1;
      let bestDist = Infinity;
      for (let i = 0; i < mdLines.length; i++) {
        if (mdLines[i].includes(needle)) {
          const dist = hintLine ? Math.abs(i + 1 - hintLine) : 0;
          if (dist < bestDist) {
            bestDist = dist;
            bestIdx = i;
            if (!hintLine) break;
          }
        }
      }
      if (bestIdx >= 0) return [bestIdx + 1, bestIdx + 1];
    }
    const ls = Number(blockEl.dataset?.lineStart || 1);
    const le = Number(blockEl.dataset?.lineEnd || ls);
    return [ls, le];
  }

  function mountLiveDocOverlay(stage, root, relPath) {
    const overlay = document.createElement("div");
    overlay.className = "md-doc-overlay-layer";
    const foldsLayer = document.createElement("div");
    foldsLayer.className = "md-overlay-folds";
    const badgesLayer = document.createElement("div");
    badgesLayer.className = "md-overlay-badges";
    const plusBtn = document.createElement("button");
    plusBtn.type = "button";
    plusBtn.className = "annot-hover-plus md-overlay-plus";
    plusBtn.textContent = "+";
    plusBtn.setAttribute("aria-label", "为此行添加批注");
    overlay.appendChild(foldsLayer);
    overlay.appendChild(badgesLayer);
    overlay.appendChild(plusBtn);
    stage.appendChild(overlay);

    let hoveredBlock = null;
    const clearHoverHighlight = () => {
      if (hoveredBlock) {
        hoveredBlock.classList.remove("is-annot-hovered");
        hoveredBlock = null;
      }
      plusBtn.classList.remove("is-visible");
    };

    const positionPlusForBlock = (block) => {
      const g = currentGroup();
      if (!g || g.archived || !block || !root.contains(block)) {
        clearHoverHighlight();
        return;
      }
      if (block.classList.contains("is-heading-folded-hidden")) {
        clearHoverHighlight();
        return;
      }
      const stageRect = stage.getBoundingClientRect();
      const rect = block.getBoundingClientRect();
      if (!rect.height && !rect.width) {
        clearHoverHighlight();
        return;
      }
      if (hoveredBlock && hoveredBlock !== block) {
        hoveredBlock.classList.remove("is-annot-hovered");
      }
      hoveredBlock = block;
      block.classList.add("is-annot-hovered");
      const top = Math.max(0, Math.round(rect.top - stageRect.top + 1));
      plusBtn.style.insetBlockStart = `${top}px`;
      const shortName = relPath.split("/").pop() || relPath;
      const [ls, le] = resolveLiveBlockLineRange(root, block);
      const loc = ls === le ? `${shortName} L${ls}` : `${shortName} L${ls}-${le}`;
      plusBtn.setAttribute("aria-label", `为 ${loc} 添加批注`);
      plusBtn.setAttribute("data-tip", `批注 ${loc}`);
      plusBtn.classList.add("is-visible");
    };

    plusBtn.addEventListener("mousedown", (ev) => {
      ev.preventDefault();
    });
    plusBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const g = currentGroup();
      if (!g || g.archived || !hoveredBlock) return;
      const shortName = relPath.split("/").pop() || relPath;
      const [lineStart, lineEnd] = resolveLiveBlockLineRange(root, hoveredBlock);
      const loc = lineStart === lineEnd ? `${shortName} L${lineStart}` : `${shortName} L${lineStart}-${lineEnd}`;
      const snippet = getBlockOwnText(hoveredBlock).trim().slice(0, 140) || `(第 ${lineStart} 行)`;
      const draftInfo = { kind: "doc", target_label: loc, file_path: relPath, line_start: lineStart, line_end: lineEnd, snippet };
      openInlineCommentPopover(plusBtn, draftInfo, null, false);
    });

    stage.addEventListener("mousemove", (ev) => {
      if (overlay.contains(ev.target)) return;
      const raw = ev.target && ev.target.nodeType === 1 ? ev.target : ev.target?.parentElement;
      const block = raw ? raw.closest(MD_ANNOT_BLOCK_SELECTOR) : null;
      if (block && root.contains(block)) {
        if (block !== hoveredBlock || !plusBtn.classList.contains("is-visible")) {
          positionPlusForBlock(block);
        }
      } else {
        clearHoverHighlight();
      }
    });

    stage.addEventListener("mouseleave", () => {
      clearHoverHighlight();
    });

    const syncOverlayChrome = () => {
      if (!stage.isConnected || !root.isConnected) return;
      const stageRect = stage.getBoundingClientRect();
      if (!stageRect.width && !stageRect.height) return;

      // 1. Heading fold triangles (h1..h3) in left margin outside contenteditable DOM
      foldsLayer.innerHTML = "";
      root.querySelectorAll("h1, h2, h3").forEach((hEl) => {
        if (hEl.classList.contains("is-heading-folded-hidden")) return;
        const hRect = hEl.getBoundingClientRect();
        if (!hRect.height) return;
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = `md-heading-fold-btn md-overlay-fold-btn${hEl.dataset.folded === "1" ? " is-folded" : ""}`;
        btn.tabIndex = -1;
        btn.setAttribute("aria-label", "折叠或展开此章节");
        btn.setAttribute("data-tip", "折叠或展开此章节");
        const top = Math.max(0, Math.round(hRect.top - stageRect.top + Math.min(4, Math.max(0, (hRect.height - 18) / 2))));
        btn.style.insetBlockStart = `${top}px`;
        btn.addEventListener("mousedown", (ev) => ev.preventDefault());
        btn.addEventListener("click", (ev) => {
          ev.preventDefault();
          ev.stopPropagation();
          hEl.dataset.folded = hEl.dataset.folded === "1" ? "" : "1";
          applyHeadingFoldVisibility(hEl.parentElement);
          syncOverlayChrome();
        });
        foldsLayer.appendChild(btn);
      });

      // 2. Annotation badges aligned to annotated blocks
      badgesLayer.innerHTML = "";
      const g = currentGroup();
      root.querySelectorAll(".has-draft-annot").forEach((n) => n.classList.remove("has-draft-annot"));
      if (g && !g.archived) {
        const pending = getPendingAnnotations(g.id).filter((a) => a.file_path === relPath);
        const sent = collectSentAnnotations(g.id).filter((a) => a.file_path === relPath);
        if (pending.length || sent.length) {
          const shortName = relPath.split("/").pop() || relPath;
          const matchedP = new Set();
          const matchedS = new Set();
          root.querySelectorAll(MD_ANNOT_BLOCK_SELECTOR).forEach((el) => {
            if (el.classList.contains("is-heading-folded-hidden")) return;
            const rect = el.getBoundingClientRect();
            if (!rect.height) return;
            const ls = Number(el.dataset.lineStart || 0);
            const le = Number(el.dataset.lineEnd || ls);
            const ownTxt = getBlockOwnText(el).trim();
            const pMatch = pending.filter((a) => {
              if (matchedP.has(a.id)) return false;
              if (ls > 0 && a.line_start >= ls && a.line_start <= le) return true;
              if (a.snippet && ownTxt && ownTxt.includes(a.snippet.slice(0, 28))) return true;
              return false;
            });
            const sMatch = sent.filter((a) => {
              const key = `${a.sent_msg_no || ""}:${a.line_start}:${a.note || ""}`;
              if (matchedS.has(key)) return false;
              if (ls > 0 && a.line_start >= ls && a.line_start <= le) return true;
              if (a.snippet && ownTxt && ownTxt.includes(a.snippet.slice(0, 28))) return true;
              return false;
            });
            if (!pMatch.length && !sMatch.length) return;
            pMatch.forEach((a) => matchedP.add(a.id));
            sMatch.forEach((a) => matchedS.add(`${a.sent_msg_no || ""}:${a.line_start}:${a.note || ""}`));
            if (pMatch.length) el.classList.add("has-draft-annot");

            const [rStart, rEnd] = resolveLiveBlockLineRange(root, el);
            const loc = rStart === rEnd ? `${shortName} L${rStart}` : `${shortName} L${rStart}-${rEnd}`;
            const draftInfo = {
              kind: "doc",
              target_label: loc,
              file_path: relPath,
              line_start: rStart,
              line_end: rEnd,
              snippet: ownTxt.slice(0, 140),
            };
            const bRow = document.createElement("span");
            bRow.className = "annot-badge-row md-overlay-badge-row";
            bRow.style.insetBlockStart = `${Math.max(0, Math.round(rect.top - stageRect.top + 1))}px`;
            pMatch.forEach((a) => {
              const b = document.createElement("button");
              b.type = "button";
              b.className = "annot-badge is-draft";
              b.textContent = "待发批注";
              b.setAttribute("data-tip", a.note || "点击修改");
              b.addEventListener("mousedown", (ev) => ev.preventDefault());
              b.addEventListener("click", (ev) => {
                ev.stopPropagation();
                openInlineCommentPopover(b, draftInfo, a, false);
              });
              bRow.appendChild(b);
            });
            sMatch.forEach((a) => {
              const b = document.createElement("button");
              b.type = "button";
              b.className = "annot-badge";
              b.textContent = `批注 #${a.sent_msg_no || ""}`;
              b.setAttribute("data-tip", a.note || "点击查看或重提");
              b.addEventListener("mousedown", (ev) => ev.preventDefault());
              b.addEventListener("click", (ev) => {
                ev.stopPropagation();
                openInlineCommentPopover(b, draftInfo, a, true);
              });
              bRow.appendChild(b);
            });
            badgesLayer.appendChild(bRow);
          });
        }
      }

      // 3. Keep active hovered `+` aligned if block shifted
      if (hoveredBlock && root.contains(hoveredBlock) && plusBtn.classList.contains("is-visible")) {
        positionPlusForBlock(hoveredBlock);
      }
    };

    stage._syncOverlay = syncOverlayChrome;
    requestAnimationFrame(syncOverlayChrome);

    if (typeof ResizeObserver === "function") {
      const ro = new ResizeObserver(() => {
        if (!stage.isConnected) {
          ro.disconnect();
          return;
        }
        syncOverlayChrome();
      });
      ro.observe(stage);
      ro.observe(root);
    }

    return syncOverlayChrome;
  }

  function renderMarkdownDocument(mdText, relPath, container, tocContainer = null, opts = {}) {
    const g = currentGroup();
    const isLiveEditable = opts.editable !== undefined ? Boolean(opts.editable) : canEditActiveMarkdownFile();
    const lines = String(mdText || "").replace(/\r\n?/g, "\n").split("\n");
    const root = document.createElement("div");
    root.className = isLiveEditable ? "md-doc-rendered is-live-editable" : "md-doc-rendered";
    const headings = [];
    const pending = g ? getPendingAnnotations(g.id).filter((a) => a.file_path === relPath) : [];
    const sent = g ? collectSentAnnotations(g.id).filter((a) => a.file_path === relPath) : [];

    const attachDocBlockTools = (el, lineStart, lineEnd, snippet) => {
      if (!g || g.archived) return;
      el.setAttribute("data-annot-block", "1");
      el.dataset.lineStart = String(lineStart);
      el.dataset.lineEnd = String(lineEnd);
      // In live-editable mode, keep the contenteditable DOM 100% pure semantic HTML;
      // floating `+` trigger and annotation badges are rendered by the detached overlay layer.
      if (isLiveEditable) return;
      const shortName = relPath.split("/").pop() || relPath;
      const loc = lineStart === lineEnd ? `${shortName} L${lineStart}` : `${shortName} L${lineStart}-${lineEnd}`;
      const draftInfo = { kind: "doc", target_label: loc, file_path: relPath, line_start: lineStart, line_end: lineEnd, snippet };
      const pMatch = pending.filter((a) => a.line_start >= lineStart && a.line_start <= lineEnd);
      const sMatch = sent.filter((a) => a.line_start >= lineStart && a.line_start <= lineEnd);
      if (pMatch.length) el.classList.add("has-draft-annot");
      if (pMatch.length || sMatch.length) {
        const bRow = document.createElement("span");
        bRow.className = "annot-badge-row";
        bRow.setAttribute("contenteditable", "false");
        pMatch.forEach((a) => {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "annot-badge is-draft";
          b.textContent = "待发批注";
          b.setAttribute("data-tip", a.note || "点击修改");
          b.addEventListener("click", (ev) => { ev.stopPropagation(); openInlineCommentPopover(b, draftInfo, a, false); });
          bRow.appendChild(b);
        });
        sMatch.forEach((a) => {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "annot-badge";
          b.textContent = `批注 #${a.sent_msg_no || ""}`;
          b.setAttribute("data-tip", a.note || "点击查看或重提");
          b.addEventListener("click", (ev) => { ev.stopPropagation(); openInlineCommentPopover(b, draftInfo, a, true); });
          bRow.appendChild(b);
        });
        el.appendChild(bRow);
      }
      const plus = document.createElement("button");
      plus.type = "button";
      plus.className = "annot-hover-plus";
      plus.setAttribute("contenteditable", "false");
      plus.textContent = "+";
      plus.setAttribute("aria-label", `为 ${loc} 添加批注`);
      plus.setAttribute("data-tip", `批注 ${loc}`);
      plus.addEventListener("click", (ev) => {
        ev.stopPropagation();
        openInlineCommentPopover(plus, draftInfo, null, false);
      });
      el.appendChild(plus);
    };

    const renderBlocksInto = (targetParent, blockLines, lineOffset = 0, collectHeadings = false) => {
      let i = 0;
      while (i < blockLines.length) {
        const line = blockLines[i];
        if (!line.trim()) { i++; continue; }
        const startL = lineOffset + i + 1;

        // Collapsible Toggle Block (<details><summary>...</summary>...</details>)
        if (/^\s*<details[\s>]/i.test(line)) {
          const detInfo = parseDetailsBlock(blockLines, i);
          if (detInfo) {
            i = detInfo.nextIndex;
            const det = document.createElement("details");
            det.className = "md-toggle-block";
            if (detInfo.isOpen) det.open = true;
            const sum = document.createElement("summary");
            sum.className = "md-toggle-summary";
            const caret = document.createElement("span");
            caret.className = "md-toggle-caret";
            caret.setAttribute("contenteditable", "false");
            caret.setAttribute("role", "button");
            caret.setAttribute("aria-label", "展开或折叠内容段");
            const titleSpan = document.createElement("span");
            titleSpan.className = "md-toggle-title";
            titleSpan.innerHTML = fmtInline(detInfo.summary);
            sum.appendChild(caret);
            sum.appendChild(titleSpan);
            attachDocBlockTools(sum, lineOffset + detInfo.startL, lineOffset + detInfo.startL, detInfo.summary.slice(0, 140));
            det.appendChild(sum);
            const bodyDiv = document.createElement("div");
            bodyDiv.className = "md-toggle-body";
            if (detInfo.bodyLines.length) {
              renderBlocksInto(bodyDiv, detInfo.bodyLines, lineOffset + detInfo.bodyStartOffset - 1, false);
            } else {
              const emptyP = document.createElement("p");
              emptyP.innerHTML = "<br>";
              bodyDiv.appendChild(emptyP);
            }
            det.appendChild(bodyDiv);
            wireToggleBlockBehavior(det, isLiveEditable);
            targetParent.appendChild(det);
            continue;
          }
        }

        const fenceM = line.trim().match(/^```(.*)$/);
        if (fenceM) {
          const lang = (fenceM[1] || "").trim();
          const codeLines = [];
          i++;
          while (i < blockLines.length && !blockLines[i].trim().startsWith("```")) {
            codeLines.push(blockLines[i]);
            i++;
          }
          const endL = lineOffset + i + 1;
          i++;
          const pre = document.createElement("pre");
          if (lang) pre.setAttribute("data-lang", lang);
          pre.innerHTML = `<code>${esc(codeLines.join("\n"))}</code>`;
          attachDocBlockTools(pre, startL, endL, codeLines.slice(0, 3).join("\n"));
          targetParent.appendChild(pre);
          continue;
        }

        const hm = line.match(/^(#{1,4})\s+(.+)$/);
        if (hm) {
          const lv = hm[1].length;
          const hEl = document.createElement(`h${lv}`);
          const hid = `md-h-${startL}`;
          hEl.id = hid;
          if (isLiveEditable) {
            hEl.innerHTML = fmtInline(hm[2].trim());
          } else {
            if (lv <= 3) {
              const foldBtn = document.createElement("button");
              foldBtn.type = "button";
              foldBtn.className = "md-heading-fold-btn";
              foldBtn.setAttribute("contenteditable", "false");
              foldBtn.setAttribute("tabindex", "-1");
              foldBtn.setAttribute("aria-label", "折叠或展开此章节");
              foldBtn.setAttribute("data-tip", "折叠或展开此章节");
              foldBtn.addEventListener("click", (ev) => {
                ev.preventDefault();
                ev.stopPropagation();
                hEl.dataset.folded = hEl.dataset.folded === "1" ? "" : "1";
                applyHeadingFoldVisibility(hEl.parentElement);
              });
              hEl.appendChild(foldBtn);
            }
            const hTxtSpan = document.createElement("span");
            hTxtSpan.className = "md-heading-text";
            hTxtSpan.innerHTML = fmtInline(hm[2].trim());
            hEl.appendChild(hTxtSpan);
          }
          if (collectHeadings) headings.push({ lv, text: hm[2].trim(), id: hid, el: hEl });
          attachDocBlockTools(hEl, startL, startL, hm[2].trim());
          targetParent.appendChild(hEl);
          i++;
          continue;
        }

        if (/^\s*[-*_]{3,}\s*$/.test(line)) {
          targetParent.appendChild(document.createElement("hr"));
          i++;
          continue;
        }

        if (line.trim().startsWith(">")) {
          const qLines = [];
          while (i < blockLines.length && blockLines[i].trim().startsWith(">")) {
            qLines.push(blockLines[i].replace(/^\s*>\s?/, ""));
            i++;
          }
          const bq = document.createElement("blockquote");
          bq.innerHTML = fmtInline(qLines.join("\n")).replace(/\n/g, "<br>");
          attachDocBlockTools(bq, startL, lineOffset + i, qLines.join(" ").slice(0, 140));
          targetParent.appendChild(bq);
          continue;
        }

        if (line.includes("|") && i + 1 < blockLines.length && /^\s*\|?[\s:-]+\|/.test(blockLines[i + 1])) {
          const tblLines = [];
          while (i < blockLines.length && blockLines[i].includes("|")) {
            tblLines.push(blockLines[i]);
            i++;
          }
          const wrap = document.createElement("div");
          wrap.className = "md-table-wrap";
          wrap.innerHTML = fmtMd(tblLines.join("\n"));
          attachDocBlockTools(wrap, startL, lineOffset + i, tblLines[0]);
          targetParent.appendChild(wrap);
          continue;
        }

        if (DOC_LIST_ITEM_RE.test(line)) {
          const { groups, nextIndex } = parseNestedListGroups(blockLines, i);
          i = nextIndex;
          const buildListEl = (group) => {
            const listEl = document.createElement(group.isOrd ? "ol" : "ul");
            group.items.forEach((node) => {
              const li = document.createElement("li");
              const taskM = node.rawItem.match(/^\[( |x|X)\]\s+(.*)$/);
              if (isLiveEditable) {
                // Pure semantic <li> so Enter / Backspace / Tab / Shift+Tab and clicking empty items work seamlessly
                if (taskM) {
                  li.classList.add("md-task-item");
                  li.innerHTML = `<input type="checkbox" class="md-task-chk" contenteditable="false" ${taskM[1].toLowerCase() === "x" ? "checked" : ""}><span>${fmtInline(taskM[2]) || "<br>"}</span>`;
                } else {
                  li.innerHTML = fmtInline(node.rawItem) || "<br>";
                }
                attachDocBlockTools(li, lineOffset + node.lineNo, lineOffset + node.lineNo, node.rawItem.slice(0, 140));
                node.childLists.forEach((subGroup) => {
                  li.appendChild(buildListEl(subGroup));
                });
              } else {
                const lineBox = document.createElement("div");
                lineBox.className = "md-li-line";
                if (taskM) {
                  li.classList.add("md-task-item");
                  lineBox.innerHTML = `<input type="checkbox" class="md-task-chk" disabled ${taskM[1].toLowerCase() === "x" ? "checked" : ""}><span>${fmtInline(taskM[2])}</span>`;
                } else {
                  lineBox.innerHTML = fmtInline(node.rawItem);
                }
                attachDocBlockTools(lineBox, lineOffset + node.lineNo, lineOffset + node.lineNo, node.rawItem.slice(0, 140));
                li.appendChild(lineBox);
                node.childLists.forEach((subGroup) => {
                  li.appendChild(buildListEl(subGroup));
                });
              }
              listEl.appendChild(li);
            });
            return listEl;
          };
          groups.forEach((grp) => targetParent.appendChild(buildListEl(grp)));
          continue;
        }

        const pLines = [];
        while (
          i < blockLines.length &&
          blockLines[i].trim() &&
          !/^\s*<details[\s>]/i.test(blockLines[i]) &&
          !/^(#{1,4})\s+/.test(blockLines[i]) &&
          !blockLines[i].trim().startsWith("```") &&
          !blockLines[i].trim().startsWith(">") &&
          !DOC_LIST_ITEM_RE.test(blockLines[i]) &&
          !/^\s*[-*_]{3,}\s*$/.test(blockLines[i])
        ) {
          pLines.push(blockLines[i]);
          i++;
        }
        const pEl = document.createElement("p");
        pEl.innerHTML = fmtInline(pLines.join("\n")).replace(/\n/g, "<br>");
        attachDocBlockTools(pEl, startL, lineOffset + i, pLines.join(" ").slice(0, 160));
        targetParent.appendChild(pEl);
      }
    };

    renderBlocksInto(root, lines, 0, true);
    if (!root.children.length && isLiveEditable) {
      const pEl = document.createElement("p");
      pEl.innerHTML = "<br>";
      root.appendChild(pEl);
    }

    if (g && !isLiveEditable) enhanceInlineFileAndMemberRefs(root, g);
    container.innerHTML = "";

    const isWikiRel = Boolean(relPath && relPath.startsWith(".unitable/wiki/"));
    const jumpToWikiMsgRef = async (groupRef, msgNoNum) => {
      if (!msgNoNum || msgNoNum <= 0) return;
      let targetG = g;
      if (groupRef) {
        const cleanRef = String(groupRef).trim();
        const found = STATE.groups.find(
          (x) => x.id === cleanRef || x.name === cleanRef
        );
        if (found) targetG = found;
      }
      if (targetG && g && targetG.id !== g.id) {
        await switchToGroup(targetG.id);
        setTimeout(() => scrollToMessageNo(msgNoNum), 120);
        return;
      }
      scrollToMessageNo(msgNoNum);
    };

    if (isWikiRel && g) {
      // Collect unique message pointers (`grp-xxx` `#1-#2`, `[来源: xxx#5]`, or `#12`) for one-click jump without mutating contenteditable DOM
      const pointerList = [];
      const seenPtr = new Set();
      const fullTxt = String(mdText || "");
      const pairRe = /`(grp-[a-z0-9]+)`\s*`#(\d+)(?:-#(\d+))?`/gi;
      let mPair;
      while ((mPair = pairRe.exec(fullTxt)) !== null) {
        const gidRef = mPair[1];
        const mStart = Number(mPair[2]);
        const key = `${gidRef}#${mStart}`;
        if (!seenPtr.has(key) && mStart > 0) {
          seenPtr.add(key);
          const grpObj = STATE.groups.find((x) => x.id === gidRef);
          const lbl = `${grpObj ? grpObj.name : gidRef} #${mStart}${mPair[3] ? `-#${mPair[3]}` : ""}`;
          pointerList.push({ groupRef: gidRef, msgNo: mStart, label: lbl });
        }
      }
      const srcRe = /\[来源:\s*([^\]#·]+)#(\d+)/g;
      let mSrc;
      while ((mSrc = srcRe.exec(fullTxt)) !== null) {
        const gRef = mSrc[1].trim();
        const mNo = Number(mSrc[2]);
        const matchG = STATE.groups.find((x) => x.id === gRef || x.name === gRef);
        const key = `${matchG ? matchG.id : gRef}#${mNo}`;
        if (!seenPtr.has(key) && mNo > 0) {
          seenPtr.add(key);
          pointerList.push({ groupRef: matchG ? matchG.id : gRef, msgNo: mNo, label: `${gRef} #${mNo}` });
        }
      }
      if (pointerList.length > 0) {
        const jumpBar = document.createElement("div");
        jumpBar.className = "wiki-msg-jump-bar";
        jumpBar.innerHTML = `<span class="agent-meta-muted">原文直达：</span>`;
        pointerList.slice(0, 12).forEach((pt) => {
          const jb = document.createElement("button");
          jb.type = "button";
          jb.className = "ghost-xs-btn wiki-msg-jump-btn";
          jb.textContent = pt.label;
          jb.setAttribute("aria-label", `原文直达 ${pt.label}`);
          jb.addEventListener("click", () => jumpToWikiMsgRef(pt.groupRef, pt.msgNo));
          jumpBar.appendChild(jb);
        });
        container.appendChild(jumpBar);
      }

      root.addEventListener("click", (ev) => {
        const linkEl = ev.target && ev.target.closest ? ev.target.closest("a[href]") : null;
        if (linkEl) {
          const href = (linkEl.getAttribute("href") || "").trim();
          if (href && !/^(https?:|mailto:|file:)/i.test(href) && (href.startsWith("pages/") || href.endsWith(".md"))) {
            ev.preventDefault();
            loadAndShowWikiPage(href, { preserveScroll: false });
            return;
          }
        }
        const codeEl = ev.target && ev.target.closest ? ev.target.closest("code") : null;
        if (codeEl && !codeEl.closest("pre")) {
          const rawCode = (codeEl.textContent || "").trim();
          const mRange = rawCode.match(/^#(\d+)(?:-#\d+)?$/);
          if (mRange) {
            const prevSib = codeEl.previousElementSibling;
            const sibTxt = prevSib && prevSib.tagName === "CODE" ? (prevSib.textContent || "").trim() : "";
            const gRef = /^grp-[a-z0-9]+$/i.test(sibTxt) ? sibTxt : "";
            jumpToWikiMsgRef(gRef, Number(mRange[1]));
          }
        }
      });
    }

    if (isLiveEditable) {
      const conflictBar = document.createElement("div");
      conflictBar.className = "md-live-conflict-bar";
      conflictBar.hidden = !STATE.mdLiveConflict;
      conflictBar.innerHTML = `
        <span>该文件在编辑期间已被外部或群内成员更新。</span>
        <div class="inline-btns">
          <button type="button" class="warn-xs-btn md-lc-force">覆盖保存我的改动</button>
          <button type="button" class="ghost-xs-btn md-lc-diff">查看改动对比</button>
          <button type="button" class="ghost-xs-btn md-lc-reload">放弃改动并刷新</button>
        </div>
      `;
      $(".md-lc-force", conflictBar)?.addEventListener("click", () => {
        flushLiveMdAutoSave({ force: true, explicit: true });
      });
      $(".md-lc-diff", conflictBar)?.addEventListener("click", () => {
        STATE.fileViewerMode = "diff";
        renderFileViewerPane();
      });
      $(".md-lc-reload", conflictBar)?.addEventListener("click", async () => {
        STATE.mdLiveDirty = false;
        STATE.mdLiveConflict = false;
        setMdLiveSaveStatus("");
        await loadAndShowFile(relPath, STATE.fileViewerMode, { preserveScroll: true });
        toast("已重新读取磁盘最新内容");
      });
      container.appendChild(conflictBar);
    }

    if (isLiveEditable) {
      const stage = document.createElement("div");
      stage.className = "md-doc-stage";
      stage.appendChild(root);
      container.appendChild(stage);
      const syncOverlayChrome = mountLiveDocOverlay(stage, root, relPath);

      root.contentEditable = "true";
      root.spellcheck = false;
      root.setAttribute("role", "textbox");
      root.setAttribute("aria-multiline", "true");
      root.setAttribute("aria-label", `直接编辑 ${relPath}`);
      ensureEmptyListItemsClickable(root);
      STATE.mdLiveRootEl = root;
      STATE.mdLiveBaseSha = String(STATE.activeFileData?.content_sha256 || "");
      STATE.mdLiveBaseNormalized = editableDomToMarkdown(root);
      STATE.mdLiveDirty = false;
      STATE.mdLiveConflict = false;

      let overlaySyncTimer = null;
      const scheduleOverlaySync = () => {
        clearTimeout(overlaySyncTimer);
        overlaySyncTimer = setTimeout(() => syncOverlayChrome(), 80);
      };

      const onLiveEditMutated = () => {
        ensureEmptyListItemsClickable(root);
        scheduleOverlaySync();
        const curMd = editableDomToMarkdown(root);
        const diskMd = String(STATE.activeFileData?.content || "");
        const changed = curMd !== STATE.mdLiveBaseNormalized && curMd !== diskMd;
        STATE.mdLiveDirty = changed;
        if (changed) {
          if (!STATE.mdLiveConflict) setMdLiveSaveStatus("未保存", { sticky: true });
          scheduleLiveMdAutoSave();
        } else if (!STATE.mdLiveSaving && !STATE.mdLiveConflict) {
          setMdLiveSaveStatus("");
        }
      };

      root.addEventListener("input", onLiveEditMutated);
      root.addEventListener("change", (ev) => {
        if (ev.target && ev.target.matches('input[type="checkbox"].md-task-chk')) {
          onLiveEditMutated();
        }
      });
      root.addEventListener("blur", () => {
        setTimeout(() => {
          const bar = document.getElementById("md-inline-float-bar");
          if (bar && bar.contains(document.activeElement)) return;
          if (STATE.mdLiveDirty && !STATE.mdLiveConflict && !STATE.mdLiveSaving) {
            flushLiveMdAutoSave({ force: false, explicit: false });
          }
        }, 120);
      });
      root.addEventListener("mouseup", () => setTimeout(() => positionMdInlineFloatBar(root), 10));
      root.addEventListener("keyup", () => positionMdInlineFloatBar(root));
      root.addEventListener("paste", (ev) => {
        handleSmartMarkdownPaste(ev, root, onLiveEditMutated);
      });
      root.addEventListener("keydown", (ev) => {
        const mod = ev.metaKey || ev.ctrlKey;
        if (mod && ev.key.toLowerCase() === "s") {
          ev.preventDefault();
          flushLiveMdAutoSave({ force: false, explicit: true });
          return;
        }
        if (mod && ev.key.toLowerCase() === "b") {
          ev.preventDefault();
          applyWysiwygToolbarAction(root, "bold", onLiveEditMutated);
          return;
        }
        if (mod && ev.key.toLowerCase() === "i") {
          ev.preventDefault();
          applyWysiwygToolbarAction(root, "italic", onLiveEditMutated);
          return;
        }
        handleLiveListKeydown(ev, root, onLiveEditMutated);
      });
    } else {
      container.appendChild(root);
      if (STATE.mdLiveRootEl && !STATE.mdLiveRootEl.isConnected) {
        STATE.mdLiveRootEl = null;
      }
    }

    if (tocContainer) {
      tocContainer.innerHTML = "";
      const tocHeadings = headings.filter((h) => h.lv <= 3);
      if (tocHeadings.length === 0) {
        tocContainer.hidden = true;
        if (tocContainer.parentElement) tocContainer.parentElement.classList.add("no-toc");
      } else {
        tocContainer.hidden = false;
        if (tocContainer.parentElement) tocContainer.parentElement.classList.remove("no-toc");
        tocHeadings.forEach((h, hIdx) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = `wdoc-toc-item${hIdx === 0 ? " is-active" : ""}`;
          btn.dataset.lv = String(h.lv);
          btn.textContent = h.text;
          btn.title = h.text;
          btn.addEventListener("click", () => {
            $$(".wdoc-toc-item", tocContainer).forEach((x) => x.classList.remove("is-active"));
            btn.classList.add("is-active");
            h.el.scrollIntoView({ behavior: "smooth", block: "start" });
          });
          tocContainer.appendChild(btn);
        });
      }
    }
  }

  function renderCodeLinesView(text, relPath, container) {
    const g = currentGroup();
    const lines = String(text || "").split("\n");
    const wrap = document.createElement("div");
    wrap.className = "code-lines-view";
    const pending = g ? getPendingAnnotations(g.id).filter((a) => a.file_path === relPath) : [];
    const sent = g ? collectSentAnnotations(g.id).filter((a) => a.file_path === relPath) : [];
    const shortName = relPath.split("/").pop() || relPath;

    lines.forEach((ln, idx) => {
      const lno = idx + 1;
      const row = document.createElement("div");
      row.className = "code-line-row";
      row.setAttribute("data-annot-block", "1");
      row.dataset.lineStart = String(lno);
      row.dataset.lineEnd = String(lno);
      row.innerHTML = `<span class="code-line-no">${lno}</span><span class="code-line-txt">${esc(ln)}</span>`;
      if (g && !g.archived) {
        const draftInfo = {
          kind: "code",
          target_label: `${shortName} L${lno}`,
          file_path: relPath,
          line_start: lno,
          line_end: lno,
          snippet: ln.trim() || `(第 ${lno} 行)`,
        };
        const pMatch = pending.filter((a) => a.line_start === lno);
        const sMatch = sent.filter((a) => a.line_start === lno);
        if (pMatch.length) row.classList.add("has-draft-annot");
        if (pMatch.length || sMatch.length) {
          const bRow = document.createElement("span");
          bRow.className = "annot-badge-row";
          pMatch.forEach((a) => {
            const b = document.createElement("button");
            b.type = "button";
            b.className = "annot-badge is-draft";
            b.textContent = "待发批注";
            b.setAttribute("data-tip", a.note || "点击修改");
            b.addEventListener("click", (ev) => { ev.stopPropagation(); openInlineCommentPopover(b, draftInfo, a, false); });
            bRow.appendChild(b);
          });
          sMatch.forEach((a) => {
            const b = document.createElement("button");
            b.type = "button";
            b.className = "annot-badge";
            b.textContent = `批注 #${a.sent_msg_no || ""}`;
            b.setAttribute("data-tip", a.note || "点击查看或重提");
            b.addEventListener("click", (ev) => { ev.stopPropagation(); openInlineCommentPopover(b, draftInfo, a, true); });
            bRow.appendChild(b);
          });
          $(".code-line-txt", row).appendChild(bRow);
        }
        const plus = document.createElement("button");
        plus.type = "button";
        plus.className = "annot-hover-plus";
        plus.textContent = "+";
        plus.setAttribute("aria-label", `批注第 ${lno} 行`);
        plus.setAttribute("data-tip", `批注 ${shortName} L${lno}`);
        plus.addEventListener("click", (ev) => {
          ev.stopPropagation();
          openInlineCommentPopover(plus, draftInfo, null, false);
        });
        row.appendChild(plus);
      }
      wrap.appendChild(row);
    });

    container.innerHTML = "";
    container.appendChild(wrap);
  }

  function renderWideReaderContent() {
    const d = STATE.activeFileData;
    const body = $("#wide-doc-body");
    const toc = $("#wide-doc-toc");
    if (!d || !body) return;
    const isMd = /\.md$/i.test(d.rel_path || "");
    const canEdit = canEditActiveMarkdownFile();
    $("#wide-doc-title").textContent = d.rel_path || "文档阅读";
    syncMdDirtyBadges();
    const wEditBtn = $("#btn-wdoc-edit");
    if (wEditBtn) {
      wEditBtn.hidden = !canEdit;
      wEditBtn.textContent = STATE.mdEditing ? "收起格式栏" : "格式栏";
    }
    const modeSwitch = $("#wide-doc-mode-switch");
    if (modeSwitch) modeSwitch.hidden = Boolean(STATE.mdEditing);
    if ($("#btn-wdoc-read")) $("#btn-wdoc-read").classList.toggle("active", STATE.fileViewerMode === "read");
    if ($("#btn-wdoc-raw")) {
      $("#btn-wdoc-raw").hidden = !isMd;
      $("#btn-wdoc-raw").classList.toggle("active", STATE.fileViewerMode === "raw");
    }
    if ($("#btn-wdoc-diff")) $("#btn-wdoc-diff").classList.toggle("active", STATE.fileViewerMode === "diff");

    body.classList.toggle("is-md-editing", Boolean(canEdit && STATE.mdEditing));
    if (canEdit && STATE.mdEditing) {
      if (toc) { toc.hidden = true; if (toc.parentElement) toc.parentElement.classList.add("no-toc"); }
      mountMarkdownEditor(body, { wideMode: true });
      return;
    }

    if (STATE.fileViewerMode === "diff") {
      if (toc) { toc.hidden = true; if (toc.parentElement) toc.parentElement.classList.add("no-toc"); }
      body.innerHTML = "";
      const latest = d.latest_snapshot;
      if (!latest || !latest.diff_text) {
        body.innerHTML = `<div class="empty-hint">该文件暂无修改对比记录，可切换到「排版」查看全文。</div>`;
        return;
      }
      latest.diff_text.split("\n").forEach((line) => {
        const div = document.createElement("div");
        let cls = "";
        if (line.startsWith("+++") || line.startsWith("---") || line.startsWith("@@")) cls = "hdr";
        else if (line.startsWith("+")) cls = "add";
        else if (line.startsWith("-")) cls = "del";
        div.className = `diff-line ${cls}`;
        div.textContent = line;
        body.appendChild(div);
      });
    } else if (isMd && STATE.fileViewerMode === "read") {
      renderMarkdownDocument(d.content || "", d.rel_path, body, toc);
    } else {
      if (toc) { toc.hidden = true; if (toc.parentElement) toc.parentElement.classList.add("no-toc"); }
      renderCodeLinesView(d.content || "", d.rel_path, body);
    }
  }

  function openWideReaderModal() {
    if (!STATE.activeFileData) return;
    renderWideReaderContent();
    openModal("wide-doc-dialog");
  }

  // -------------------- 3-Layer Composer, @ Filter, Quote & Multi-Select (U-07 ~ U-09) --------------------
  function renderComposerPreviewBar() {
    renderComposerAnnotationsDock();
    const bar = $("#composer-preview-bar");
    const g = currentGroup();
    if (!g) {
      bar.hidden = true;
      return;
    }
    const hasQuote = Boolean(STATE.quoteDraft);
    const hasMulti = STATE.multiSelectMode;
    const pendingUploads = Number(STATE.uploadingPlaceholders.group || 0);
    const hasFiles = STATE.attachedFiles.length > 0 || pendingUploads > 0;
    const hasPathHints = (STATE.detectedLocalPathHints.group || []).length > 0;
    if (!hasQuote && !hasMulti && !hasFiles && !hasPathHints) {
      bar.hidden = true;
      bar.innerHTML = "";
      return;
    }
    bar.hidden = false;
    bar.innerHTML = "";

    const hintRow = renderLocalPathHintBar("group");
    if (hintRow) bar.appendChild(hintRow);

    if (hasQuote) {
      const q = STATE.quoteDraft;
      const d = document.createElement("div");
      d.className = "inline-btns";
      d.innerHTML = `
        <span>引用 <strong>#${q.msgNo} @${esc(q.author)}</strong>：「${esc(q.snippet.slice(0, 48))}」</span>
        <button type="button" class="ghost-xs-btn q-clear">取消引用</button>
      `;
      $(".q-clear", d).addEventListener("click", () => {
        STATE.quoteDraft = null;
        renderComposerPreviewBar();
        updateInterruptButtonState();
      });
      bar.appendChild(d);
    }

    if (hasMulti) {
      const d = document.createElement("div");
      d.className = "target-pills-row";
      const nos = Array.from(STATE.selectedForwardMsgNos).sort((a, b) => a - b);
      d.innerHTML = `<span>已勾选 <strong>${nos.length}</strong> 条（${nos.map((n) => "#" + n).join(", ") || "请在上方勾选"}）→ 发给：</span>`;
      (g.members || []).forEach((m) => {
        const p = document.createElement("button");
        p.type = "button";
        p.className = `target-select-pill${STATE.selectedForwardTargets.has(m.name) ? " selected" : ""}`;
        p.textContent = `@${m.name}`;
        p.addEventListener("click", () => {
          if (STATE.selectedForwardTargets.has(m.name)) STATE.selectedForwardTargets.delete(m.name);
          else STATE.selectedForwardTargets.add(m.name);
          renderComposerPreviewBar();
          updateInterruptButtonState();
        });
        d.appendChild(p);
      });
      const exitB = document.createElement("button");
      exitB.type = "button";
      exitB.className = "ghost-xs-btn";
      exitB.textContent = "退出多选";
      exitB.addEventListener("click", () => {
        STATE.multiSelectMode = false;
        STATE.selectedForwardMsgNos.clear();
        STATE.selectedForwardTargets.clear();
        renderComposerPreviewBar();
        renderGroupChat(false);
      });
      d.appendChild(exitB);
      bar.appendChild(d);
    }

    if (hasFiles) {
      bar.appendChild(
        renderAttachmentThumbStrip(
          STATE.attachedFiles,
          "group",
          g.id,
          (idx) => {
            STATE.attachedFiles.splice(idx, 1);
            renderComposerPreviewBar();
            updateInterruptButtonState();
          },
          () => {
            STATE.attachedFiles = [];
            renderComposerPreviewBar();
            updateInterruptButtonState();
          }
        )
      );
    }
  }

  function updateMentionDropdown() {
    const inp = $("#chat-input");
    const drop = $("#mention-dropdown");
    const g = currentGroup();
    if (!g || !inp) {
      drop.hidden = true;
      return;
    }
    const pos = inp.selectionStart || 0;
    const before = inp.value.slice(0, pos);
    const match = before.match(/@([A-Za-z0-9_\-\/\+\.\u4e00-\u9fa5]*)$/);
    if (!match) {
      drop.hidden = true;
      STATE.mentionCandidates = [];
      return;
    }
    const kw = (match[1] || "").toLowerCase();
    const allOpts = [
      { token: "all", label: "@all（全体成员）", sub: "本组所有人依次接收", searchHay: "all 全体 所有人", member: null },
      ...(g.members || []).map((m) => {
        const mSw = swById(m.sw_id);
        const duty = formatDisplayDuty(m.role_title, m);
        const mod = formatCompactModelAndEffort(m.model, m.effort, mSw);
        const stTxt = m.state === "running" ? "运行中" : m.state === "disconnected" ? "未连接" : m.state === "paused" ? "已暂停" : "";
        return {
          token: m.name,
          label: `@${m.name}`,
          sub: [duty, stTxt].filter(Boolean).join(" · "),
          modelLabel: mod.label,
          searchHay: `${m.name} ${duty} ${mod.label} ${mSw ? mSw.name : m.sw_id} ${m.is_owner ? "群主 owner" : ""}`.toLowerCase(),
          member: m,
          swObj: mSw,
        };
      }),
    ];
    const filtered = allOpts.filter(
      (o) => !kw || o.token.toLowerCase().includes(kw) || o.searchHay.includes(kw)
    );
    if (filtered.length === 0) {
      drop.hidden = true;
      STATE.mentionCandidates = [];
      return;
    }
    STATE.mentionCandidates = filtered;
    if (STATE.mentionActiveIdx >= filtered.length) STATE.mentionActiveIdx = 0;
    drop.hidden = false;
    drop.innerHTML = "";
    filtered.forEach((opt, i) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = `mention-opt${i === STATE.mentionActiveIdx ? " active" : ""}`;
      if (opt.member) {
        const m = opt.member;
        const idTag =
          m.is_owner && m.name !== "群主"
            ? `<span class="identity-pill is-owner">群主</span>`
            : m.role_kind === "pm" && m.name !== "项目经理"
            ? `<span class="identity-pill is-pm">项目经理</span>`
            : m.is_temp
            ? `<span class="identity-pill is-temp">临时</span>`
            : "";
        b.innerHTML = `
          <span class="mention-opt-left">
            ${renderBrandAvatarHtml({ swId: m.sw_id, swObj: opt.swObj, model: m.model, fallbackText: m.name, size: "xs", memberObj: m })}
            <strong>${m.is_owner ? OWNER_CROWN_SVG : ""}${esc(opt.label)}</strong>
            ${idTag}
            ${opt.modelLabel ? `<span class="model-short-pill">${esc(opt.modelLabel)}</span>` : ""}
          </span>
          <span class="mention-opt-sub">${esc(opt.sub)}</span>
        `;
      } else {
        b.innerHTML = `<strong>${esc(opt.label)}</strong><span class="mention-opt-sub">${esc(opt.sub)}</span>`;
      }
      b.addEventListener("mousedown", (e) => {
        e.preventDefault();
        applyMentionCandidate(opt.token);
      });
      drop.appendChild(b);
    });
  }

  const GROUP_SLASH_COMMANDS = [
    {
      cmd: "/持续完成",
      aliases: ["/auto", "/continue", "/无人值守"],
      desc: "开启或调整无人值守自动续跑（含保底预留余量滑块与成员勾选）",
      needsArg: false,
    },
    {
      cmd: "/停止持续完成",
      aliases: ["/stop", "/停止续跑"],
      desc: "立刻暂停本组无人值守续跑并停掉额度恢复唤醒定时器",
      needsArg: false,
    },
    {
      cmd: "/记入需求池",
      aliases: ["/backlog", "/需求池"],
      desc: "后面写上想法，零额度直接记入本组「待分配需求池」",
      needsArg: true,
    },
    {
      cmd: "/刷新额度",
      aliases: ["/quota", "/额度"],
      desc: "立即拉取所有已连接账号的最新官方额度与恢复倒计时",
      needsArg: false,
    },
    {
      cmd: "/查看计划",
      aliases: ["/plan", "/计划"],
      desc: "展开宽屏项目任务计划、依赖波次图与待分配需求池",
      needsArg: false,
    },
  ];
  let slashCandidates = [];
  let slashActiveIdx = 0;

  function updateSlashDropdown() {
    const inp = $("#chat-input");
    const drop = $("#slash-dropdown");
    const g = currentGroup();
    if (!g || !inp || !drop) {
      if (drop) drop.hidden = true;
      slashCandidates = [];
      return;
    }
    const raw = inp.value || "";
    const pos = inp.selectionStart || 0;
    const before = raw.slice(0, pos);
    const match = before.match(/^\/([^\s]*)$/);
    if (!match) {
      drop.hidden = true;
      slashCandidates = [];
      return;
    }
    const kw = (match[1] || "").toLowerCase();
    const filtered = GROUP_SLASH_COMMANDS.filter((c) => {
      if (!kw) return true;
      const hay = [c.cmd, ...(c.aliases || []), c.desc].join(" ").toLowerCase();
      return hay.includes(kw);
    });
    if (!filtered.length) {
      drop.hidden = true;
      slashCandidates = [];
      return;
    }
    slashCandidates = filtered;
    if (slashActiveIdx >= filtered.length) slashActiveIdx = 0;
    drop.hidden = false;
    drop.innerHTML = "";
    filtered.forEach((opt, i) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = `mention-opt${i === slashActiveIdx ? " active" : ""}`;
      b.innerHTML = `<span class="slash-opt-cmd">${esc(opt.cmd)}</span><span class="slash-opt-desc">${esc(opt.desc)}</span>`;
      b.addEventListener("mousedown", (e) => {
        e.preventDefault();
        applySlashCandidate(opt);
      });
      drop.appendChild(b);
    });
  }

  function applySlashCandidate(opt) {
    const inp = $("#chat-input");
    const drop = $("#slash-dropdown");
    if (!inp || !opt) return;
    if (drop) drop.hidden = true;
    slashCandidates = [];
    if (opt.needsArg) {
      inp.value = `${opt.cmd} `;
      inp.focus();
      inp.setSelectionRange(inp.value.length, inp.value.length);
    } else {
      inp.value = opt.cmd;
      handleGroupSlashCommand(opt.cmd);
    }
  }

  async function handleGroupSlashCommand(rawText) {
    const g = currentGroup();
    const txt = String(rawText || "").trim();
    if (!g || !txt.startsWith("/")) return false;
    const parts = txt.split(/\s+/);
    const head = (parts[0] || "").toLowerCase();
    const rest = txt.slice(parts[0].length).trim();
    const inp = $("#chat-input");
    const clearInput = () => {
      if (inp) {
        inp.value = "";
        inp.style.height = "auto";
      }
      if ($("#slash-dropdown")) $("#slash-dropdown").hidden = true;
      slashCandidates = [];
    };

    if (["/持续完成", "/auto", "/continue", "/无人值守"].includes(head)) {
      clearInput();
      try {
        const res = await api(`/api/groups/${g.id}/auto-continue/propose`, {
          method: "POST",
          body: { reason: rest || "你发起了 /持续完成，请确认保底预留余量与参与自动唤醒的成员。" },
        });
        if (res && res.ok) toast("已发出无人值守续跑确认卡，确认后立即生效");
      } catch (err) {
        toast((err && err.message) || "发起无人值守确认卡失败");
      }
      return true;
    }

    if (["/停止持续完成", "/stop", "/停止续跑"].includes(head)) {
      clearInput();
      try {
        const res = await api(`/api/groups/${g.id}/auto-continue/stop`, { method: "POST", body: {} });
        if (res && res.ok) toast("已停止本组无人值守自动续跑");
      } catch (err) {
        toast((err && err.message) || "停止无人值守续跑失败");
      }
      return true;
    }

    if (["/记入需求池", "/backlog", "/需求池"].includes(head)) {
      if (!rest) {
        toast("请在 /记入需求池 后面写上想法，例如：/记入需求池 增加关卡成就系统");
        if (inp) {
          inp.value = "/记入需求池 ";
          inp.focus();
        }
        return true;
      }
      clearInput();
      try {
        await api(`/api/groups/${g.id}/plan/items`, {
          method: "POST",
          body: { bucket: "backlog", title: rest, importance: "normal" },
        });
        toast(`已零消耗记入待分配需求池：「${rest.slice(0, 28)}」`);
      } catch (err) {
        toast((err && err.message) || "记入需求池失败");
      }
      return true;
    }

    if (["/刷新额度", "/quota", "/额度"].includes(head)) {
      clearInput();
      toast("正在拉取各已连接账号的最新官方额度…");
      try {
        const res = await api("/api/softwares/quota/refresh", { method: "POST", body: {} });
        if (res && res.softwares) STATE.softwares = res.softwares;
        renderGroupHeader();
        if (STATE.view === "settings") renderSoftwareManager();
        toast("已刷新所有已连接账号的最新官方额度");
      } catch (err) {
        toast((err && err.message) || "刷新额度失败");
      }
      return true;
    }

    if (["/查看计划", "/plan", "/计划"].includes(head)) {
      clearInput();
      openWidePlanModal({ view: "tree" });
      return true;
    }

    return false;
  }

  function applyMentionCandidate(token) {
    const inp = $("#chat-input");
    const pos = inp.selectionStart || 0;
    const before = inp.value.slice(0, pos).replace(/@([A-Za-z0-9_\-\/\+\.\u4e00-\u9fa5]*)$/, `@${token} `);
    const after = inp.value.slice(pos);
    inp.value = before + after;
    inp.focus();
    inp.setSelectionRange(before.length, before.length);
    $("#mention-dropdown").hidden = true;
    STATE.mentionCandidates = [];
    updateInterruptButtonState();
  }

  function isMemberBusyState(m) {
    return Boolean(m && (m.state === "running" || m.state === "waiting_write" || m.state === "waiting_approval"));
  }

  function isOwnerHoldingWriteLock(g, m) {
    if (!g || !m || !m.is_owner) return false;
    if (m.perm !== "write" && m.perm !== "exec") return false;
    if ((m.workspace_mode || "shared") === "isolated") return false;
    const wl = g.workspace_lock || {};
    if (Array.isArray(wl.active_disk_write_member_ids)) {
      return wl.active_disk_write_member_ids.includes(m.id);
    }
    const holder = wl.holder;
    return Boolean(holder && holder.member_id === m.id);
  }

  function resolveComposerTargets() {
    const g = currentGroup();
    if (!g) {
      return {
        targets: [],
        busyTargets: [],
        busyExplicitNonOwnerTargets: [],
        busyOwnerTarget: null,
        ownerAutoInterruptible: false,
        defaultEnterQueues: false,
        runningMembers: [],
        explicitMentioned: false,
        unmentioned: true,
      };
    }
    const members = g.members || [];
    const owner = members.find((m) => m.is_owner) || members[0] || null;
    const runningMembers = members.filter(isMemberBusyState);
    const txt = ($("#chat-input") && $("#chat-input").value) || "";
    const explicitNames = new Set();
    for (const t of STATE.selectedForwardTargets) explicitNames.add(t.replace(/^@/, ""));
    const matches = txt.match(/@([A-Za-z0-9_\-\/\+\.\u4e00-\u9fa5]+)/g) || [];
    const txtLower = txt.toLowerCase();
    matches.forEach((m) => {
      const tok = m.slice(1);
      if (tok === "all") {
        explicitNames.add("all");
      } else {
        const hit = members.find((mem) => mem.name === tok || (mem.name || "").toLowerCase() === tok.toLowerCase());
        if (hit) explicitNames.add(hit.name);
      }
    });
    for (const mem of [...members].sort((a, b) => (b.name || "").length - (a.name || "").length)) {
      if (mem.name && (txt.includes(`@${mem.name}`) || txtLower.includes(`@${mem.name.toLowerCase()}`))) {
        explicitNames.add(mem.name);
      }
    }
    const explicitMentioned = explicitNames.size > 0;
    const unmentioned = !explicitMentioned;

    // Unmentioned quote/annotation: route to author ONLY if idle (or is Owner); if busy non-Owner, route to Owner in real time!
    let quoteTarget = null;
    if (!explicitMentioned) {
      let qAuthor =
        STATE.quoteDraft && STATE.quoteDraft.author && STATE.quoteDraft.author !== "我"
          ? STATE.quoteDraft.author.replace(/^@/, "")
          : "";
      if (!qAuthor) {
        const anns = getPendingAnnotations(g.id);
        const firstChatAnn = anns.find((a) => (a.kind || a.target_kind || "chat") === "chat" && a.author && a.author !== "我");
        if (firstChatAnn) qAuthor = String(firstChatAnn.author || "").replace(/^@/, "");
      }
      if (qAuthor) {
        const qm = members.find((m) => m.name === qAuthor);
        if (qm) {
          if (qm.is_owner || (!isMemberBusyState(qm) && qm.state !== "paused" && qm.state !== "disconnected")) {
            quoteTarget = qm;
          } else if (owner) {
            quoteTarget = owner;
          }
        }
      }
    }

    let targets = [];
    if (explicitNames.has("all")) {
      targets = members.filter((m) => m.state !== "paused" && m.state !== "disconnected");
    } else if (explicitMentioned) {
      targets = members.filter((m) => explicitNames.has(m.name));
    } else if (quoteTarget) {
      targets = [quoteTarget];
    } else {
      const defTo = g.default_reply_to || "owner";
      if (defTo === "all") {
        targets = members.filter((m) => m.state !== "paused" && m.state !== "disconnected");
      } else if (defTo !== "owner") {
        const spec = members.find((m) => m.id === defTo || m.name === defTo);
        if (spec && (spec.is_owner || (!isMemberBusyState(spec) && spec.state !== "paused" && spec.state !== "disconnected"))) {
          targets = [spec];
        }
      }
      if (!targets.length && owner) {
        targets = [owner];
      }
    }

    const busyTargets = targets.filter(isMemberBusyState);
    const busyExplicitNonOwnerTargets = explicitMentioned ? busyTargets.filter((m) => !m.is_owner) : [];
    const busyOwnerTarget = busyTargets.find((m) => m.is_owner) || null;
    const ownerAutoInterruptible = Boolean(
      busyOwnerTarget &&
      !g.all_paused &&
      busyOwnerTarget.state !== "paused" &&
      !isOwnerHoldingWriteLock(g, busyOwnerTarget)
    );
    const defaultEnterQueues =
      targets.length > 0 &&
      targets.every((t) => isMemberBusyState(t) && (!t.is_owner || !ownerAutoInterruptible));

    return {
      targets,
      busyTargets,
      busyExplicitNonOwnerTargets,
      busyOwnerTarget,
      ownerAutoInterruptible,
      defaultEnterQueues,
      runningMembers,
      explicitMentioned,
      unmentioned,
    };
  }

  function resolveComposerBusyTargets() {
    return resolveComposerTargets().busyTargets;
  }

  function renderQueueDockShared(cfg) {
    const dock = cfg.dockEl;
    if (!dock) return;
    const entries = cfg.entries || [];
    if (entries.length === 0) {
      dock.hidden = true;
      dock.innerHTML = "";
      return;
    }
    dock.hidden = false;
    const collapsed = Boolean(cfg.collapsed);

    const svgQueue = `<svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" style="stroke:currentColor;fill:none;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round"><path d="M2.5 4h11M2.5 8h7.5M2.5 12h5.5"/><path d="M11.5 10l2 2-2 2"/></svg>`;
    const svgChev = collapsed
      ? `<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 10l4-4 4 4"/></svg>`
      : `<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 6l4 4 4-4"/></svg>`;
    const svgGrip = `<svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="5.5" cy="4" r="1" fill="currentColor" stroke="none"/><circle cx="10.5" cy="4" r="1" fill="currentColor" stroke="none"/><circle cx="5.5" cy="8" r="1" fill="currentColor" stroke="none"/><circle cx="10.5" cy="8" r="1" fill="currentColor" stroke="none"/><circle cx="5.5" cy="12" r="1" fill="currentColor" stroke="none"/><circle cx="10.5" cy="12" r="1" fill="currentColor" stroke="none"/></svg>`;
    const svgSendNow = `<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8h10M9 4l4 4-4 4"/></svg>`;
    const svgEdit = `<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M11.2 2.8a1.5 1.5 0 0 1 2.1 2.1L6 12.2 3 13l.8-3 7.4-7.2z"/></svg>`;
    const svgTrash = `<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 4.5h10M6 4.5V3h4v1.5M5 4.5l.6 8.5h4.8l.6-8.5"/></svg>`;

    dock.innerHTML = `
      <div class="cq-head">
        <div class="cq-head-left">
          ${svgQueue}
          <strong>待发送消息</strong>
          <span class="cq-count-pill">${entries.length}</span>
          <span class="cq-sub-hint">${esc(cfg.subHint || "当前成员完成工作后按顺序发送")}</span>
        </div>
        <button type="button" class="cq-fold-btn" aria-label="${collapsed ? "展开排队列表" : "收起排队列表"}" data-tip="${collapsed ? "展开排队列表" : "收起排队列表"}">${svgChev}</button>
      </div>
      <div class="cq-list" ${collapsed ? "hidden" : ""}></div>
    `;
    $(".cq-fold-btn", dock).addEventListener("click", () => cfg.onToggleCollapse());
    if (collapsed) return;

    const listEl = $(".cq-list", dock);
    let dragSourceId = "";

    entries.forEach((entry, idx) => {
      const q = entry.item;
      const qid = q.id || q.user_msg_id || "";
      const isEditing = cfg.editingId === qid;

      const row = document.createElement("div");
      row.className = "cq-item";
      row.dataset.queueId = qid;
      row.draggable = !isEditing;

      const grip = document.createElement("span");
      grip.className = "cq-drag-handle";
      grip.setAttribute("data-tip", "上下拖动调整发送顺序（也可用 Alt+↑/↓）");
      grip.innerHTML = svgGrip;
      row.appendChild(grip);

      const orderSpan = document.createElement("span");
      orderSpan.className = "cq-order";
      orderSpan.textContent = `#${idx + 1}`;
      row.appendChild(orderSpan);

      const targetSpan = document.createElement("span");
      targetSpan.className = "cq-target";
      targetSpan.textContent = entry.targetLabel || "@全局管家";
      row.appendChild(targetSpan);

      const midWrap = document.createElement("div");
      midWrap.style.cssText = "display:flex;align-items:center;gap:6px;min-inline-size:0;flex:1";

      const rawFiles = Array.isArray(q.files) ? q.files : [];
      const imgList = rawFiles
        .map((fp) => normalizeAttachmentEntry(fp, cfg.attachmentScope || "group", cfg.groupId || ""))
        .filter((it) => it.is_image && it.preview_url);
      if (imgList.length > 0) {
        const thumbsGroup = document.createElement("span");
        thumbsGroup.className = "cq-thumbs-group";
        const visibleImgs = imgList.slice(0, 2);
        visibleImgs.forEach((imgItem) => {
          const im = document.createElement("img");
          im.className = "cq-thumb";
          im.src = imgItem.preview_url;
          im.alt = imgItem.name;
          im.setAttribute("data-hover-img", imgItem.preview_url);
          im.setAttribute("data-hover-caption", imgItem.name);
          im.addEventListener("click", (ev) => {
            ev.stopPropagation();
            openImageLightbox(imgItem.preview_url, imgItem.name);
          });
          thumbsGroup.appendChild(im);
        });
        if (imgList.length > 2) {
          const restCount = imgList.length - 2;
          const moreBtn = document.createElement("button");
          moreBtn.type = "button";
          moreBtn.className = "cq-thumb-more";
          moreBtn.textContent = `+${restCount}`;
          moreBtn.setAttribute("aria-label", `还有 ${restCount} 张图片，悬停预览`);
          moreBtn.setAttribute(
            "data-hover-imgs",
            JSON.stringify(imgList.map((it) => ({ src: it.preview_url, name: it.name })))
          );
          moreBtn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            openImageLightbox(imgList[2].preview_url, `${imgList[2].name}（共 ${imgList.length} 张）`);
          });
          thumbsGroup.appendChild(moreBtn);
        }
        midWrap.appendChild(thumbsGroup);
      }

      if (Array.isArray(q.annotations) && q.annotations.length > 0) {
        const annTag = document.createElement("span");
        annTag.className = "annot-badge";
        annTag.textContent = `${q.annotations.length} 处批注`;
        annTag.setAttribute("data-tip", `本条附带 ${q.annotations.length} 处批注`);
        midWrap.appendChild(annTag);
      }

      if (isEditing) {
        const editWrap = document.createElement("div");
        editWrap.className = "cq-inline-edit-wrap";
        const inp = document.createElement("input");
        inp.type = "text";
        inp.className = "cq-inline-edit-input";
        inp.value = q.text || "";
        const saveB = document.createElement("button");
        saveB.type = "button";
        saveB.className = "primary-xs-btn";
        saveB.textContent = "保存";
        const pullB = document.createElement("button");
        pullB.type = "button";
        pullB.className = "ghost-xs-btn";
        pullB.textContent = "取回输入框";
        const cancelB = document.createElement("button");
        cancelB.type = "button";
        cancelB.className = "ghost-xs-btn";
        cancelB.textContent = "取消";

        const doSaveEdit = async () => {
          const nv = inp.value.trim();
          if (!nv) return;
          await cfg.onEditSave(entry, qid, nv);
        };
        saveB.addEventListener("click", doSaveEdit);
        cancelB.addEventListener("click", () => cfg.onEditToggle(""));
        pullB.addEventListener("click", async () => cfg.onPullToInput(entry, qid));
        inp.addEventListener("keydown", (ev) => {
          if (ev.key === "Enter") { ev.preventDefault(); doSaveEdit(); }
          else if (ev.key === "Escape") { cfg.onEditToggle(""); }
        });
        editWrap.appendChild(inp);
        editWrap.appendChild(saveB);
        editWrap.appendChild(pullB);
        editWrap.appendChild(cancelB);
        midWrap.appendChild(editWrap);
        setTimeout(() => inp.focus(), 20);
      } else {
        const txtSpan = document.createElement("span");
        txtSpan.className = "cq-text";
        txtSpan.textContent = q.text || "";
        txtSpan.setAttribute("data-tip", (q.text || "").slice(0, 120));
        midWrap.appendChild(txtSpan);
      }
      row.appendChild(midWrap);

      const actSpan = document.createElement("span");
      actSpan.className = "cq-actions";
      actSpan.innerHTML = `
        <button type="button" class="cq-icon-btn cq-btn-now" aria-label="立刻打断发送" data-tip="立刻打断并发送">${svgSendNow}</button>
        <button type="button" class="cq-icon-btn cq-btn-edit" aria-label="编辑排队消息" data-tip="编辑排队消息">${svgEdit}</button>
        <button type="button" class="cq-icon-btn is-danger cq-btn-rm" aria-label="删除排队消息" data-tip="删除排队消息">${svgTrash}</button>
      `;
      $(".cq-btn-now", actSpan).addEventListener("click", () => cfg.onSendNow(entry, qid));
      $(".cq-btn-edit", actSpan).addEventListener("click", () => cfg.onEditToggle(isEditing ? "" : qid));
      $(".cq-btn-rm", actSpan).addEventListener("click", () => cfg.onRemove(entry, qid));
      row.appendChild(actSpan);

      row.tabIndex = 0;
      row.addEventListener("keydown", (ev) => {
        if (isEditing || !ev.altKey) return;
        const ids = entries.map((e) => e.item.id || e.item.user_msg_id || "");
        if (ev.key === "ArrowUp" && idx > 0) {
          ev.preventDefault();
          [ids[idx - 1], ids[idx]] = [ids[idx], ids[idx - 1]];
          cfg.onReorder(ids);
        } else if (ev.key === "ArrowDown" && idx < ids.length - 1) {
          ev.preventDefault();
          [ids[idx], ids[idx + 1]] = [ids[idx + 1], ids[idx]];
          cfg.onReorder(ids);
        }
      });
      row.addEventListener("dragstart", (ev) => {
        dragSourceId = qid;
        row.classList.add("is-dragging");
        if (ev.dataTransfer) {
          ev.dataTransfer.effectAllowed = "move";
          ev.dataTransfer.setData("text/plain", qid);
        }
      });
      row.addEventListener("dragend", () => {
        dragSourceId = "";
        row.classList.remove("is-dragging");
        $$(".cq-item", listEl).forEach((el) => el.classList.remove("is-drop-before", "is-drop-after"));
      });
      row.addEventListener("dragover", (ev) => {
        if (!dragSourceId || dragSourceId === qid) return;
        ev.preventDefault();
        const rect = row.getBoundingClientRect();
        const before = ev.clientY < rect.top + rect.height / 2;
        row.classList.toggle("is-drop-before", before);
        row.classList.toggle("is-drop-after", !before);
      });
      row.addEventListener("dragleave", () => {
        row.classList.remove("is-drop-before", "is-drop-after");
      });
      row.addEventListener("drop", (ev) => {
        ev.preventDefault();
        const before = row.classList.contains("is-drop-before");
        row.classList.remove("is-drop-before", "is-drop-after");
        if (!dragSourceId || dragSourceId === qid) return;
        const ids = entries.map((e) => e.item.id || e.item.user_msg_id || "");
        const fromIdx = ids.indexOf(dragSourceId);
        let toIdx = ids.indexOf(qid);
        if (fromIdx < 0 || toIdx < 0) return;
        const [moved] = ids.splice(fromIdx, 1);
        toIdx = ids.indexOf(qid);
        ids.splice(before ? toIdx : toIdx + 1, 0, moved);
        cfg.onReorder(ids);
      });

      listEl.appendChild(row);
    });
  }

  function renderButlerQueueDock() {
    const dock = $("#butler-queue-dock");
    if (!dock) return;
    const entries = (STATE.butlerQueue || [])
      .slice()
      .sort((a, b) => Number(a.sort_order ?? a.queued_at ?? 0) - Number(b.sort_order ?? b.queued_at ?? 0))
      .map((item) => ({ item, targetLabel: "@全局管家" }));

    const syncButlerQueueRes = (res) => {
      if (res && Array.isArray(res.queue)) STATE.butlerQueue = res.queue;
      if (res && typeof res.running === "boolean") STATE.butlerRunning = res.running;
      renderButlerQueueDock();
      updateButlerComposerButtons();
    };

    renderQueueDockShared({
      dockEl: dock,
      entries,
      collapsed: STATE.butlerQueueCollapsed,
      editingId: STATE.editingButlerQueueId,
      subHint: "当前回复完成后按顺序发送",
      attachmentScope: "butler",
      groupId: "",
      onToggleCollapse: () => {
        STATE.butlerQueueCollapsed = !STATE.butlerQueueCollapsed;
        renderButlerQueueDock();
      },
      onEditToggle: (id) => {
        STATE.editingButlerQueueId = id;
        renderButlerQueueDock();
      },
      onReorder: async (orderedIds) => {
        const res = await api("/api/butler/queue/reorder", { method: "POST", body: { ordered_ids: orderedIds } });
        syncButlerQueueRes(res);
      },
      onEditSave: async (_entry, qid, nv) => {
        STATE.editingButlerQueueId = "";
        const res = await api(`/api/butler/queue/${encodeURIComponent(qid)}`, { method: "PATCH", body: { text: nv } });
        syncButlerQueueRes(res);
        toast("已更新排队消息内容");
      },
      onPullToInput: async (entry, qid) => {
        STATE.editingButlerQueueId = "";
        const res = await api(`/api/butler/queue/${encodeURIComponent(qid)}/remove`, { method: "POST" });
        const removed = (res && res.removed_item) || entry.item;
        const bi = $("#butler-input");
        if (bi) {
          const prev = bi.value.trim();
          bi.value = prev ? `${removed.text || ""}\n${prev}` : removed.text || "";
          bi.focus();
        }
        if (STATE.butlerAttachedFiles.length === 0 && Array.isArray(removed.files) && removed.files.length) {
          STATE.butlerAttachedFiles = removed.files.map((fp) => normalizeAttachmentEntry(fp, "butler", ""));
          renderButlerPreviewBar();
        }
        syncButlerQueueRes(res);
        toast("已取回到输入框，修改后可重新发送或排队");
      },
      onSendNow: async (_entry, qid) => {
        const res = await api(`/api/butler/queue/${encodeURIComponent(qid)}/send-now`, { method: "POST" });
        syncButlerQueueRes(res);
        toast("已立刻打断并发送给全局管家");
      },
      onRemove: async (_entry, qid) => {
        if (STATE.editingButlerQueueId === qid) STATE.editingButlerQueueId = "";
        const res = await api(`/api/butler/queue/${encodeURIComponent(qid)}/remove`, { method: "POST" });
        syncButlerQueueRes(res);
        toast("已从待发送队列移除");
      },
    });
  }

  function updateButlerComposerButtons() {
    const intBtn = $("#btn-butler-interrupt-send");
    const qBtn = $("#btn-butler-queue-send");
    const sendBtn = $("#btn-butler-send");
    if (!intBtn || !qBtn || !sendBtn) return;
    const isBusy =
      Boolean(STATE.butlerRunning) ||
      STATE.butlerMessages.some((m) => m.sender === "butler" && !m.interrupted && !m.card && m.exec_meta && m.exec_meta.active);
    if (isBusy) {
      intBtn.hidden = false;
      intBtn.textContent = "立刻打断并发送";
      intBtn.title = "立刻打断全局管家当前回复，并马上发送新消息";
      qBtn.hidden = false;
      qBtn.classList.remove("is-secondary");
      qBtn.textContent = "加入排队";
      qBtn.title = "先暂存在输入框上方队列，等当前回复完成后按顺序自动发出（回车默认加入排队）";
      sendBtn.hidden = true;
    } else {
      intBtn.hidden = true;
      qBtn.hidden = true;
      sendBtn.hidden = false;
      sendBtn.title = "发送消息";
    }
  }

  async function submitButlerMessage(opts = {}) {
    const interrupt = Boolean(opts.interrupt);
    const queueMode = Boolean(opts.queueMode);
    const butlerInput = $("#butler-input");
    const sendBtn = $("#btn-butler-send");
    const intBtn = $("#btn-butler-interrupt-send");
    const qBtn = $("#btn-butler-queue-send");
    if ((sendBtn && sendBtn.disabled) || (qBtn && qBtn.disabled)) return;
    const txt = butlerInput ? butlerInput.value.trim() : "";
    const prevRawVal = butlerInput ? butlerInput.value : "";
    const prevFiles = [...STATE.butlerAttachedFiles];
    const bFiles = attachmentRelPaths(prevFiles);
    if (!txt && bFiles.length === 0) return;
    if (butlerInput) butlerInput.value = "";
    STATE.butlerAttachedFiles = [];
    STATE.detectedLocalPathHints.butler = [];
    renderButlerPreviewBar();
    if (sendBtn) sendBtn.disabled = true;
    if (intBtn) intBtn.disabled = true;
    if (qBtn) qBtn.disabled = true;
    try {
      const res = await api("/api/butler/messages", {
        method: "POST",
        body: {
          text: txt || "请查看我附带的图片或文件",
          mode: "chat",
          files: bFiles,
          interrupt,
          queue_mode: queueMode,
          async: true,
        },
      });
      if (res && Array.isArray(res.queue)) STATE.butlerQueue = res.queue;
      if (res && typeof res.running === "boolean") STATE.butlerRunning = res.running;
      if (res && res.queued) {
        renderButlerQueueDock();
        updateButlerComposerButtons();
        toast("已暂存到输入框上方待发送队列，当前回复完成后按顺序自动发出");
      } else {
        updateButlerComposerButtons();
      }
    } catch (err) {
      if (butlerInput && !butlerInput.value) butlerInput.value = prevRawVal;
      if (prevFiles.length && STATE.butlerAttachedFiles.length === 0) {
        STATE.butlerAttachedFiles = prevFiles;
        renderButlerPreviewBar();
      }
      throw err;
    } finally {
      if (sendBtn) sendBtn.disabled = false;
      if (intBtn) intBtn.disabled = false;
      if (qBtn) qBtn.disabled = false;
      updateButlerComposerButtons();
    }
  }

  function renderComposerQueueDock() {
    const dock = $("#composer-queue-dock");
    if (!dock) return;
    const g = currentGroup();
    if (!g || g.archived) {
      dock.hidden = true;
      dock.innerHTML = "";
      return;
    }
    const entries = [];
    (g.members || []).forEach((m) => {
      (m.queue || []).forEach((q) => {
        entries.push({
          member: m,
          item: q,
          targetLabel: q.from_owner ? `群主 → @${m.name}` : `@${m.name}`,
        });
      });
    });
    entries.sort((a, b) => {
      const sa = Number(a.item.sort_order ?? a.item.queued_at ?? 0);
      const sb = Number(b.item.sort_order ?? b.item.queued_at ?? 0);
      return sa - sb;
    });

    const syncGroupFromRes = (res) => {
      if (res && res.group) {
        const gIdx = STATE.groups.findIndex((x) => x.id === res.group.id);
        if (gIdx >= 0) STATE.groups[gIdx] = res.group;
      }
      renderComposerQueueDock();
      renderGroupHeader();
      renderLeftSidebar();
    };

    renderQueueDockShared({
      dockEl: dock,
      entries,
      collapsed: STATE.queueCollapsed,
      editingId: STATE.editingQueueId,
      subHint: "当前成员完成工作后按顺序发送",
      attachmentScope: "group",
      groupId: g.id,
      onToggleCollapse: () => {
        STATE.queueCollapsed = !STATE.queueCollapsed;
        renderComposerQueueDock();
      },
      onEditToggle: (id) => {
        STATE.editingQueueId = id;
        renderComposerQueueDock();
      },
      onReorder: async (orderedIds) => {
        const res = await api(`/api/groups/${g.id}/queue/reorder`, {
          method: "POST",
          body: { ordered_ids: orderedIds },
        });
        syncGroupFromRes(res);
        const live = $("#queue-sort-live");
        if (live) live.textContent = "已更新待发送消息顺序";
      },
      onEditSave: async (entry, qid, nv) => {
        STATE.editingQueueId = "";
        const res = await api(`/api/groups/${g.id}/queue/${encodeURIComponent(qid)}`, {
          method: "PATCH",
          body: { member_id: entry.member.id, text: nv },
        });
        syncGroupFromRes(res);
        toast("已更新排队消息内容");
      },
      onPullToInput: async (entry, qid) => {
        STATE.editingQueueId = "";
        const res = await api(`/api/groups/${g.id}/queue/${encodeURIComponent(qid)}/remove`, {
          method: "POST",
          body: { member_id: entry.member.id },
        });
        const removed = (res && res.removed_item) || entry.item;
        const ci = $("#chat-input");
        if (ci) {
          const prev = ci.value.trim();
          ci.value = prev ? `${removed.text || ""}\n${prev}` : removed.text || "";
          ci.focus();
        }
        if (!STATE.quoteDraft && removed.quote) STATE.quoteDraft = removed.quote;
        if (STATE.attachedFiles.length === 0 && Array.isArray(removed.files) && removed.files.length) {
          STATE.attachedFiles = removed.files.map((fp) => normalizeAttachmentEntry(fp, "group", g.id));
        }
        if (Array.isArray(removed.annotations) && removed.annotations.length) {
          removed.annotations.forEach((a) => addOrUpdatePendingAnnotation(g.id, a));
        }
        renderComposerPreviewBar();
        syncGroupFromRes(res);
        toast("已取回到输入框，修改后可重新发送或排队");
      },
      onSendNow: async (entry, qid) => {
        const res = await api(`/api/groups/${g.id}/queue/${encodeURIComponent(qid)}/send-now`, {
          method: "POST",
          body: { member_id: entry.member.id },
        });
        syncGroupFromRes(res);
        toast(`已立刻打断并发送给 @${entry.member.name}`);
      },
      onRemove: async (entry, qid) => {
        if (STATE.editingQueueId === qid) STATE.editingQueueId = "";
        const res = await api(`/api/groups/${g.id}/queue/${encodeURIComponent(qid)}/remove`, {
          method: "POST",
          body: { member_id: entry.member.id },
        });
        syncGroupFromRes(res);
        toast("已从待发送队列移除");
      },
    });
  }

  function updateInterruptButtonState() {
    renderComposerQueueDock();
    const intBtn = $("#btn-interrupt-send");
    const qBtn = $("#btn-queue-send");
    const sendBtn = $("#btn-chat-send");
    if (!intBtn) return;
    const {
      busyExplicitNonOwnerTargets,
      busyOwnerTarget,
      ownerAutoInterruptible,
      defaultEnterQueues,
      runningMembers,
    } = resolveComposerTargets();

    // Case 1: User explicitly `@`-mentioned a busy non-Owner member, OR Owner is holding the shared file write lock ->
    // Enter defaults to safe queuing, and expose single-target `立刻打断并发送` ONLY for the addressed busy target(s).
    if (busyExplicitNonOwnerTargets.length > 0 || (busyOwnerTarget && !ownerAutoInterruptible)) {
      const whoList = busyExplicitNonOwnerTargets.length > 0
        ? busyExplicitNonOwnerTargets
        : [busyOwnerTarget];
      const who = whoList.map((x) => `@${x.name}`).join("、");
      intBtn.hidden = false;
      intBtn.textContent = "立刻打断并发送";
      intBtn.title = `只打断 ${who} 当前回合，并马上发送新消息（不影响其他正在运行的成员）`;
      if (qBtn) {
        qBtn.hidden = false;
        qBtn.classList.toggle("is-secondary", !defaultEnterQueues);
        qBtn.textContent = "加入排队";
        qBtn.title = defaultEnterQueues
          ? `先放入输入框上方队列，等 ${who} 本轮完成后按顺序自动发出（回车默认加入排队）`
          : `先放入队列，等 ${who} 本轮完成后发出`;
      }
      if (sendBtn) {
        sendBtn.hidden = defaultEnterQueues;
        if (!defaultEnterQueues) {
          sendBtn.title = `立即发给空闲成员与群主，${who} 则排队等本轮结束后送达`;
        }
      }
      return;
    }

    // Case 2: Group Owner is busy (thinking/outputting/reviewing, NOT holding file write lock) ->
    // Enter / main send automatically interrupts Owner in real time; secondary `加入排队` lets user wait if desired.
    if (busyOwnerTarget && ownerAutoInterruptible) {
      intBtn.hidden = true;
      if (qBtn) {
        qBtn.hidden = false;
        qBtn.classList.add("is-secondary");
        qBtn.textContent = "加入排队";
        qBtn.title = `不打断群主 @${busyOwnerTarget.name} 当前回复，等本轮结束后按顺序送达`;
      }
      if (sendBtn) {
        sendBtn.hidden = false;
        sendBtn.title = `直接发送：群主 @${busyOwnerTarget.name} 将立即停下旧回复实时响应你（不影响其他运行中成员）`;
      }
      return;
    }

    // Case 3: Addressed target(s) are idle (even while other non-Owner members are working!) ->
    // Never show an interrupt button that could disturb unmentioned working members; send straight to Owner/idle target.
    intBtn.hidden = true;
    if (qBtn) qBtn.hidden = true;
    if (sendBtn) {
      sendBtn.hidden = false;
      sendBtn.title =
        runningMembers.length > 0
          ? "直接发给群主实时响应，不会打断正在工作的其他成员"
          : "发送消息";
    }
  }

  async function submitGroupMessage(opts = false) {
    const interrupt = typeof opts === "object" && opts !== null ? Boolean(opts.interrupt) : Boolean(opts);
    const queueMode = typeof opts === "object" && opts !== null ? Boolean(opts.queueMode) : false;
    const g = currentGroup();
    if (!g || g.archived) return;
    const inp = $("#chat-input");
    const sendBtn = $("#btn-chat-send");
    const intBtn = $("#btn-interrupt-send");
    const qBtn = $("#btn-queue-send");
    if ((sendBtn && sendBtn.disabled) || (qBtn && qBtn.disabled)) return;
    const text = inp.value.trim();
    const prevRawVal = inp.value;
    const prevQuote = STATE.quoteDraft;
    const prevAttached = [...STATE.attachedFiles];
    const pendingAnns = [...getPendingAnnotations(g.id)];
    const prevMultiMode = STATE.multiSelectMode;
    const prevFwdNos = Array.from(STATE.selectedForwardMsgNos);
    const prevFwdTargets = Array.from(STATE.selectedForwardTargets);
    if (!text && prevFwdNos.length === 0 && prevAttached.length === 0 && pendingAnns.length === 0) return;

    const payload = {
      text: text || (pendingAnns.length ? `请结合我标注的 ${pendingAnns.length} 处批注意见进行处理` : "请查看我勾选转发的消息并处理"),
      quote: prevQuote,
      annotations: pendingAnns,
      forwarded_msg_nos: prevFwdNos,
      explicit_targets: prevFwdTargets,
      files: attachmentRelPaths(prevAttached),
      interrupt,
      queue_mode: queueMode,
    };
    inp.value = "";
    STATE.quoteDraft = null;
    STATE.attachedFiles = [];
    STATE.detectedLocalPathHints.group = [];
    STATE.pendingAnnotationsByGroup[g.id] = [];
    if (STATE.multiSelectMode) {
      STATE.multiSelectMode = false;
      STATE.selectedForwardMsgNos.clear();
      STATE.selectedForwardTargets.clear();
    }
    renderComposerPreviewBar();
    updateInterruptButtonState();
    if (sendBtn) sendBtn.disabled = true;
    if (intBtn) intBtn.disabled = true;
    if (qBtn) qBtn.disabled = true;
    try {
      const res = await api(`/api/groups/${g.id}/messages`, { method: "POST", body: payload });
      if (res && res.group) {
        const gIdx = STATE.groups.findIndex((x) => x.id === res.group.id);
        if (gIdx >= 0) STATE.groups[gIdx] = res.group;
      }
      if (res && res.queued) {
        renderComposerQueueDock();
        renderGroupHeader();
        renderLeftSidebar();
        toast("已暂存到输入框上方待发送队列，当前回合完成后按顺序自动发出");
      }
    } catch (err) {
      if (inp && !inp.value) inp.value = prevRawVal;
      if (prevQuote && !STATE.quoteDraft) STATE.quoteDraft = prevQuote;
      if (prevAttached.length && STATE.attachedFiles.length === 0) STATE.attachedFiles = prevAttached;
      if (pendingAnns.length && (!STATE.pendingAnnotationsByGroup[g.id] || STATE.pendingAnnotationsByGroup[g.id].length === 0)) {
        STATE.pendingAnnotationsByGroup[g.id] = pendingAnns;
      }
      if (prevMultiMode) {
        STATE.multiSelectMode = true;
        prevFwdNos.forEach((n) => STATE.selectedForwardMsgNos.add(n));
        prevFwdTargets.forEach((tId) => STATE.selectedForwardTargets.add(tId));
      }
      renderComposerPreviewBar();
      renderComposerAnnotationsDock?.();
      throw err;
    } finally {
      if (sendBtn) sendBtn.disabled = false;
      if (intBtn) intBtn.disabled = false;
      if (qBtn) qBtn.disabled = false;
      updateInterruptButtonState();
    }
  }

  // -------------------- Right Sidebar: 3 Group Tabs (Files / Plan / Group Settings) --------------------
  async function switchRightGroupTab(tabName) {
    if (STATE.rightGroupTab === "gsettings" && tabName !== "gsettings" && STATE.dirtyForms.gsettings) {
      const ok = await guardUnsavedFormBeforeLeave("gsettings", async () => {
        $("#btn-save-gsettings")?.click();
      });
      if (!ok) return;
    }
    STATE.rightGroupTab = tabName;
    $$('#right-group-pane [role="tab"]').forEach((t) => {
      const active = t.dataset.rtab === tabName;
      t.classList.toggle("active", active);
      t.setAttribute("aria-selected", active ? "true" : "false");
    });
    $("#rtab-files").hidden = tabName !== "files";
    $("#rtab-plan").hidden = tabName !== "plan";
    $("#rtab-gsettings").hidden = tabName !== "gsettings";
    $("#app-shell").classList.toggle("right-collapsed", STATE.rightCollapsed);
    syncRightSidebarButtons();
    renderGroupRightPane();
  }

  function renderGroupRightPane() {
    const g = currentGroup();
    if (!g) return;
    if (STATE.rightGroupTab === "files") renderGroupFilesTab();
    else if (STATE.rightGroupTab === "plan") renderGroupPlanTab();
    else if (STATE.rightGroupTab === "gsettings") renderGroupSettingsTab();
  }

  function getGroupExpandedDirs(groupId, treeNodes) {
    if (!STATE.expandedDirsByGroup[groupId]) {
      STATE.expandedDirsByGroup[groupId] = new Set();
    }
    const set = STATE.expandedDirsByGroup[groupId];
    if (!STATE.initializedTreeGroups.has(groupId) && Array.isArray(treeNodes) && treeNodes.length > 0) {
      STATE.initializedTreeGroups.add(groupId);
      treeNodes.forEach((n) => {
        if (n.type === "dir" && !String(n.name || "").startsWith(".")) {
          const kids = n.children || [];
          if (kids.length > 0 && kids.length <= 15) {
            set.add(n.rel_path || n.name);
          }
        }
      });
    }
    return set;
  }

  function revealFileInTree(groupId, relPath) {
    if (!groupId || !relPath) return;
    const fInfo = STATE.groupFiles[groupId] || {};
    const expSet = getGroupExpandedDirs(groupId, fInfo.tree || []);
    const segs = String(relPath).split("/").filter(Boolean);
    if (segs.length > 1) {
      let cur = "";
      for (let i = 0; i < segs.length - 1; i++) {
        cur = cur ? `${cur}/${segs[i]}` : segs[i];
        expSet.add(cur);
      }
    }
  }

  function sortTreeNodesForDisplay(nodes) {
    return [...(nodes || [])].sort((a, b) => {
      const aDot = String(a.name || "").startsWith(".");
      const bDot = String(b.name || "").startsWith(".");
      if (aDot !== bDot) return aDot ? 1 : -1;
      const aDir = a.type === "dir";
      const bDir = b.type === "dir";
      if (aDir !== bDir) return aDir ? -1 : 1;
      return String(a.name || "").localeCompare(String(b.name || ""), "zh-Hans-CN");
    });
  }

  function inspectDirSubtree(node, activeRelPath) {
    let hasActive = false;
    let hasModified = false;
    const walk = (kids) => {
      (kids || []).forEach((c) => {
        if (c.type === "dir") {
          walk(c.children || []);
        } else {
          if (activeRelPath && c.rel_path === activeRelPath) hasActive = true;
          if (c.badge) hasModified = true;
        }
      });
    };
    walk(node.children || []);
    return { hasActive, hasModified };
  }

  function syncCollapseAllDirsBtn(groupId) {
    const btn = $("#btn-collapse-all-dirs");
    if (!btn || !groupId) return;
    const set = STATE.expandedDirsByGroup[groupId];
    const hasOpen = Boolean(set && set.size > 0);
    btn.textContent = hasOpen ? "全部收起" : "展开首层";
  }

  function renderGroupFilesTab() {
    const g = currentGroup();
    if (!g) return;
    const fInfo = STATE.groupFiles[g.id] || { folder_path: g.folder_path, tree: [], group_files: [], lock: {} };
    const lock = fInfo.lock || g.workspace_lock || {};
    const lockBanner = $("#write-lock-banner");
    if (lock && lock.holder) {
      lockBanner.hidden = false;
      const waiters = (lock.waiters || []).map((w) => w.member_name).join("、");
      lockBanner.textContent = `${lock.holder.member_name} 正在修改此文件夹${waiters ? `（排队等写：${waiters}）` : ""}`;
    } else {
      lockBanner.hidden = true;
    }

    const copies = fInfo.isolated_copies || [];
    const pendingChanges = copies.reduce((acc, c) => acc + Number(c.clean_count || 0) + Number(c.conflict_count || 0), 0);
    const copyBtn = $("#btn-fsrc-copies");
    if (copyBtn) {
      copyBtn.textContent = pendingChanges > 0 ? `副本合并 (${pendingChanges})` : "副本合并";
      copyBtn.classList.toggle("active", STATE.fileSourceMode === "copies");
    }

    const wikiBtn = $("#btn-fsrc-wiki");
    const wikiEnabled = Boolean(g && (g.wiki_enabled || (!g.is_default_folder && g.folder_path)));
    if (!wikiEnabled && STATE.fileSourceMode === "wiki") {
      STATE.fileSourceMode = "group";
    }
    if (wikiBtn) {
      wikiBtn.hidden = !wikiEnabled;
      const wOv = STATE.projectWikis[g.id];
      const confCnt = wOv && Array.isArray(wOv.conflicts) ? wOv.conflicts.length : 0;
      wikiBtn.textContent = confCnt > 0 ? `项目百科 (${confCnt})` : "项目百科";
      wikiBtn.classList.toggle("active", STATE.fileSourceMode === "wiki");
    }

    $("#btn-fsrc-group").classList.toggle("active", STATE.fileSourceMode === "group");
    $("#btn-fsrc-tree").classList.toggle("active", STATE.fileSourceMode === "tree");
    const fullFolderPath = fInfo.folder_path || g.folder_path || "";
    const pathParts = fullFolderPath.split("/").filter(Boolean);
    const folderBaseName = pathParts.pop() || fullFolderPath;
    $("#folder-path-bar").hidden = STATE.fileSourceMode !== "tree";
    if ($("#lbl-folder-name")) {
      $("#lbl-folder-name").textContent = folderBaseName;
      $("#lbl-folder-name").title = fullFolderPath;
    }
    $("#lbl-folder-path").textContent = pathParts.length ? `/${pathParts.slice(-2).join("/")}` : fullFolderPath;
    $("#lbl-folder-path").title = fullFolderPath;

    const listBox = $("#files-list-container");
    const prevScroll = listBox.scrollTop;
    listBox.innerHTML = "";

    if (STATE.fileSourceMode === "wiki") {
      renderProjectWikiList(listBox, g);
      return;
    }

    if (STATE.fileSourceMode === "copies") {
      renderIsolatedCopiesList(listBox, g, copies);
      if (!STATE.activeFilePath) renderFileViewerPane();
      return;
    }

    if (STATE.fileSourceMode === "group") {
      const items = fInfo.group_files || [];
      if (items.length === 0) {
        listBox.innerHTML = `
          <div class="empty-hint">
            <div>暂无群内产出文件</div>
            ${
              !wikiEnabled && g && g.folder_path
                ? `<div style="margin-top:8px"><button type="button" class="ghost-xs-btn btn-enable-wiki-now">为本组开启项目百科</button></div>`
                : ""
            }
          </div>
        `;
        $(".btn-enable-wiki-now", listBox)?.addEventListener("click", async (ev) => {
          await runInlineBtnFeedback(ev.currentTarget, { busyText: "开启中…", doneText: "✓ 已开启", holdMs: 1000 }, async () => {
            const ov = await api(`/api/groups/${g.id}/wiki/enable`, { method: "POST", body: {} });
            g.wiki_enabled = true;
            STATE.projectWikis[g.id] = ov;
            STATE.fileSourceMode = "wiki";
            renderGroupFilesTab();
            if (ov && ov.initialized) {
              await loadAndShowWikiPage("INDEX.md", { preserveScroll: true });
            }
          });
        });
      } else {
        items.forEach((it) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.dataset.relPath = it.rel_path;
          btn.className = `file-item-btn${STATE.activeFilePath === it.rel_path ? " active" : ""}`;
          btn.innerHTML = `
            <span><span class="icon-start ${it.is_public_log ? "ico-log-row" : "ico-file-row"}">${esc(it.rel_path)}</span> ${it.stale ? '<span class="verify-badge-warn">有人刚改过</span>' : ""}</span>
            <span class="agent-meta-muted">${esc(it.badge || "")} · ${esc(it.member_name || "")}</span>
          `;
          btn.addEventListener("click", () => loadAndShowFile(it.rel_path, it.is_public_log ? "read" : STATE.fileViewerMode));
          if (isHtmlFilePath(it.rel_path)) {
            btn.setAttribute("data-tip", `单击右侧查看，双击直接用浏览器打开：${it.rel_path}`);
            btn.addEventListener("dblclick", (ev) => {
              ev.stopPropagation();
              openHtmlFileInBrowser(it.rel_path, g.id);
            });
          }
          listBox.appendChild(btn);
        });
      }
    } else {
      const tree = fInfo.tree || [];
      const expandedSet = getGroupExpandedDirs(g.id, tree);
      syncCollapseAllDirsBtn(g.id);

      if (tree.length === 0) {
        listBox.innerHTML = `<div class="empty-hint">项目文件夹当前为空</div>`;
      } else {
        const buildDomTree = (nodes, parentPath = "") => {
          const frag = document.createDocumentFragment();
          sortTreeNodesForDisplay(nodes).forEach((n) => {
            const dirPath = n.rel_path || (parentPath ? `${parentPath}/${n.name}` : n.name);
            if (n.type === "dir") {
              const kids = n.children || [];
              if (kids.length === 0) {
                const emptyRow = document.createElement("button");
                emptyRow.type = "button";
                emptyRow.className = "tree-dir-empty";
                emptyRow.dataset.dirPath = dirPath;
                emptyRow.innerHTML = `
                  <span class="tree-empty-left">
                    <span class="tree-chev-spacer" aria-hidden="true"></span>
                    <span class="tree-folder-ico is-empty" aria-hidden="true"></span>
                    <span class="tree-dir-name">${esc(n.name)}</span>
                  </span>
                  <span class="tree-empty-tag">（空）</span>
                `;
                emptyRow.addEventListener("click", () => toast(`文件夹「${n.name}」当前为空`));
                frag.appendChild(emptyRow);
                return;
              }

              const det = document.createElement("details");
              det.className = `tree-dir-details${String(n.name || "").startsWith(".") ? " is-hidden-dir" : ""}`;
              det.dataset.dirPath = dirPath;
              det.open = expandedSet.has(dirPath);

              const subInfo = inspectDirSubtree(n, STATE.activeFilePath);
              const renderSummaryRight = (isOpen) => {
                if (n.name === ".unitable") return `<span class="tree-dir-meta">平台记录与工具</span>`;
                if (!isOpen && subInfo.hasModified) return `<span class="tree-dir-mod-badge">含改动</span>`;
                if (!isOpen && subInfo.hasActive) return `<span class="tree-dir-active-dot" title="包含当前正在查看的文件"></span>`;
                return `<span class="tree-dir-meta">${kids.length} 项</span>`;
              };

              const summary = document.createElement("summary");
              summary.className = "tree-dir-summary";
              summary.innerHTML = `
                <span class="tree-dir-left">
                  <span class="ui-chev tree-chev" aria-hidden="true"></span>
                  <span class="tree-folder-ico" aria-hidden="true"></span>
                  <span class="tree-dir-name">${esc(n.name)}</span>
                </span>
                <span class="tree-dir-right">${renderSummaryRight(det.open)}</span>
              `;
              det.appendChild(summary);

              const childrenWrap = document.createElement("div");
              childrenWrap.className = "tree-dir-children";
              childrenWrap.appendChild(buildDomTree(kids, dirPath));
              det.appendChild(childrenWrap);

              det.addEventListener("toggle", () => {
                if (det.open) expandedSet.add(dirPath);
                else expandedSet.delete(dirPath);
                const rightSlot = $(".tree-dir-right", summary);
                if (rightSlot) rightSlot.innerHTML = renderSummaryRight(det.open);
                syncCollapseAllDirsBtn(g.id);
              });

              frag.appendChild(det);
            } else {
              const b = document.createElement("button");
              b.type = "button";
              b.dataset.relPath = n.rel_path;
              b.className = `file-item-btn tree-file-btn${STATE.activeFilePath === n.rel_path ? " active" : ""}`;
              b.innerHTML = `
                <span class="icon-start ico-file-row tree-file-name">${esc(n.name)}</span>
                <span class="agent-meta-muted">${esc(n.badge || "")}${n.by_who ? " · " + esc(n.by_who) : ""}</span>
              `;
              b.addEventListener("click", () => loadAndShowFile(n.rel_path, STATE.fileViewerMode));
              if (isHtmlFilePath(n.rel_path)) {
                b.setAttribute("data-tip", `单击右侧查看，双击直接用浏览器打开：${n.rel_path}`);
                b.addEventListener("dblclick", (ev) => {
                  ev.stopPropagation();
                  openHtmlFileInBrowser(n.rel_path, g.id);
                });
              }
              frag.appendChild(b);
            }
          });
          return frag;
        };
        listBox.appendChild(buildDomTree(tree));
      }
    }

    if (prevScroll > 0) {
      listBox.scrollTop = prevScroll;
    }
    if (!STATE.activeFilePath) {
      renderFileViewerPane();
    }
  }

  async function loadGroupWikiOverview(groupId, forceReload = false) {
    if (!groupId) return null;
    if (!forceReload && STATE.projectWikis[groupId]) {
      return STATE.projectWikis[groupId];
    }
    const r = await api(`/api/groups/${groupId}/wiki`);
    STATE.projectWikis[groupId] = r;
    return r;
  }

  async function loadAndShowWikiPage(relPath, opts = {}) {
    const g = currentGroup();
    if (!g || !relPath) return;
    if (!opts.isAutoRefresh && STATE.mdEditing && STATE.activeWikiRelPath !== relPath) {
      if (!(await confirmLeaveMdEditorIfDirty())) return;
    }
    STATE.activeWikiRelPath = relPath;
    resetMdEditorState();
    STATE.activeFilePath = `.unitable/wiki/${relPath}`;
    STATE.fileViewerMode = "read";
    if (!opts.preserveScroll) {
      renderGroupFilesTab();
    }
    const r = await api(`/api/groups/${g.id}/wiki/page?path=${encodeURIComponent(relPath)}`);
    if (STATE.activeWikiRelPath !== relPath) return;
    STATE.activeFileData = {
      rel_path: `.unitable/wiki/${relPath}`,
      wiki_rel_path: relPath,
      is_wiki_page: true,
      exists: true,
      media_kind: "text",
      content: r.content || "",
      latest_snapshot: null,
    };
    renderFileViewerPane();
  }

  function renderProjectWikiList(listBox, g) {
    const cached = STATE.projectWikis[g.id];
    if (!cached) {
      listBox.innerHTML = `<div class="ui-state-box"><p>正在读取项目百科…</p></div>`;
      loadGroupWikiOverview(g.id, true)
        .then((ov) => {
          if (STATE.activeGroupId === g.id && STATE.fileSourceMode === "wiki") {
            renderGroupFilesTab();
            if (ov && ov.initialized && !STATE.activeWikiRelPath) {
              loadAndShowWikiPage("INDEX.md", { preserveScroll: true });
            }
          }
        })
        .catch(() => {
          if (STATE.activeGroupId === g.id && STATE.fileSourceMode === "wiki") {
            listBox.innerHTML = `<div class="ui-state-box"><strong>读取项目百科失败</strong><p>请检查本地目录权限或服务连接后重试。</p><button type="button" class="primary-xs-btn js-wiki-retry">重新加载</button></div>`;
            $(".js-wiki-retry", listBox)?.addEventListener("click", () => {
              delete STATE.projectWikis[g.id];
              renderGroupFilesTab();
            });
          }
        });
      return;
    }

    if (!cached.enabled) {
      listBox.innerHTML = `<div class="empty-hint">${esc(cached.reason || "当前协作组未绑定专用项目文件夹。")}</div>`;
      return;
    }

    const conflicts = cached.conflicts || [];
    conflicts.forEach((cf) => {
      const card = document.createElement("div");
      card.className = "wiki-conflict-card";
      card.innerHTML = `
        <div class="wiki-conflict-head">
          <span>发现说法不一致：${esc(cf.topic || "待确认项")}</span>
        </div>
        <div class="mcard-meta">A：${esc(cf.option_a || "")}</div>
        <div class="mcard-meta">B：${esc(cf.option_b || "")}</div>
        <div class="inline-btns">
          <button type="button" class="secondary-xs-btn wk-pick-a">采用方案 A</button>
          <button type="button" class="secondary-xs-btn wk-pick-b">采用方案 B</button>
        </div>
      `;
      const resolveOpt = async (optKey, btnEl) => {
        await runInlineBtnFeedback(btnEl, { busyText: "处理中…", doneText: "✓ 已确认", holdMs: 1200 }, async () => {
          const res = await api(`/api/groups/${g.id}/wiki/resolve-conflict`, {
            method: "POST",
            body: { conflict_id: cf.id, chosen_option: optKey },
          });
          STATE.projectWikis[g.id] = { ok: true, ...res.overview };
          renderGroupFilesTab();
          if (STATE.activeWikiRelPath === "INDEX.md") {
            await loadAndShowWikiPage("INDEX.md", { preserveScroll: true });
          }
        });
      };
      $(".wk-pick-a", card).addEventListener("click", (e) => resolveOpt("a", e.currentTarget));
      $(".wk-pick-b", card).addEventListener("click", (e) => resolveOpt("b", e.currentTarget));
      listBox.appendChild(card);
    });

    const lastAt = (cached.cursor_state && cached.cursor_state.last_consolidated_at) || "";
    const toolbar = document.createElement("div");
    toolbar.className = "wiki-toolbar";
    toolbar.innerHTML = `
      <span class="agent-meta-muted">${lastAt ? `上次整理：${esc(lastAt)}` : "尚未执行整理"}</span>
      <span class="inline-btns">
        <button type="button" class="secondary-xs-btn wk-btn-fast">立即整理</button>
        <button type="button" class="ghost-xs-btn wk-btn-deep">深度梳理</button>
        <button type="button" class="ghost-xs-btn wk-btn-export">同步到项目 AGENTS.md</button>
      </span>
    `;
    const runConsol = async (modeStr, btnEl) => {
      await runInlineBtnFeedback(btnEl, { busyText: "整理中…", doneText: "✓ 已整理", holdMs: 1500 }, async () => {
        const res = await api(`/api/groups/${g.id}/wiki/consolidate`, {
          method: "POST",
          body: { mode: modeStr, force: true },
        });
        if (res.overview) STATE.projectWikis[g.id] = { ok: true, ...res.overview };
        renderGroupFilesTab();
        await loadAndShowWikiPage(STATE.activeWikiRelPath || "INDEX.md", { preserveScroll: true });
      });
    };
    $(".wk-btn-fast", toolbar).addEventListener("click", (e) => runConsol("fast", e.currentTarget));
    $(".wk-btn-deep", toolbar).addEventListener("click", (e) => runConsol("deep", e.currentTarget));
    $(".wk-btn-export", toolbar).addEventListener("click", async (e) => {
      await runInlineBtnFeedback(e.currentTarget, { busyText: "同步中…", doneText: "✓ 已同步", holdMs: 1500 }, async () => {
        await api(`/api/groups/${g.id}/wiki/export-agents-md`, {
          method: "POST",
          body: { write_to_project: true },
        });
      });
    });
    listBox.appendChild(toolbar);

    if (!cached.initialized) {
      const emptyEl = document.createElement("div");
      emptyEl.className = "empty-hint";
      emptyEl.textContent = "尚未生成项目百科；归档协作组或点上方「立即整理」即可从本组讨论中自动提炼生成。";
      listBox.appendChild(emptyEl);
      return;
    }

    const indexBtn = document.createElement("button");
    indexBtn.type = "button";
    indexBtn.className = `file-item-btn${STATE.activeWikiRelPath === "INDEX.md" ? " active" : ""}`;
    indexBtn.innerHTML = `
      <span><span class="icon-start ico-file-row"><strong>项目百科总目录 (INDEX.md)</strong></span></span>
      <span class="agent-meta-muted">${esc(String((cached.lint && cached.lint.index_lines) || 0))} 行</span>
    `;
    indexBtn.addEventListener("click", () => {
      indexBtn.classList.add("active");
      loadAndShowWikiPage("INDEX.md", { preserveScroll: true });
    });
    listBox.appendChild(indexBtn);

    (cached.pages || []).forEach((pg) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `file-item-btn${STATE.activeWikiRelPath === pg.rel_path ? " active" : ""}`;
      btn.innerHTML = `
        <span><span class="icon-start ico-file-row">${esc(pg.title || pg.rel_path)}</span></span>
        <span class="agent-meta-muted">${esc(pg.rel_path)}</span>
      `;
      btn.addEventListener("click", () => {
        btn.classList.add("active");
        loadAndShowWikiPage(pg.rel_path, { preserveScroll: true });
      });
      listBox.appendChild(btn);
    });

    const snaps = cached.snapshots || [];
    if (snaps.length > 0) {
      const snapDet = document.createElement("details");
      snapDet.className = "prefs-fold-details";
      snapDet.style.marginTop = "8px";
      snapDet.innerHTML = `
        <summary>
          <span class="prefs-fold-left"><span class="ui-chev" aria-hidden="true"></span><span>整理记录与一键回退</span></span>
          <span class="agent-meta-muted">${snaps.length} 份快照</span>
        </summary>
        <div class="prefs-fold-body wk-snaps-list"></div>
      `;
      const sBox = $(".wk-snaps-list", snapDet);
      snaps.forEach((sn) => {
        const sRow = document.createElement("div");
        sRow.className = "consensus-row";
        sRow.style.display = "flex";
        sRow.style.justifyContent = "space-between";
        sRow.style.alignItems = "center";
        sRow.style.gap = "8px";
        sRow.innerHTML = `
          <span><strong>${esc(sn.summary || sn.id)}</strong> · <span class="agent-meta-muted">${esc(sn.created_at || "")}</span></span>
          <button type="button" class="ghost-xs-btn wk-snap-restore">恢复此快照</button>
        `;
        $(".wk-snap-restore", sRow).addEventListener("click", async (e) => {
          await runInlineBtnFeedback(e.currentTarget, { busyText: "恢复中…", doneText: "✓ 已恢复", holdMs: 1400 }, async () => {
            const res = await api(`/api/groups/${g.id}/wiki/restore`, {
              method: "POST",
              body: { snapshot_id: sn.id },
            });
            if (res.overview) STATE.projectWikis[g.id] = { ok: true, ...res.overview };
            renderGroupFilesTab();
            await loadAndShowWikiPage(STATE.activeWikiRelPath || "INDEX.md", { preserveScroll: true });
          });
        });
        sBox.appendChild(sRow);
      });
      listBox.appendChild(snapDet);
    }

    if (!STATE.activeWikiRelPath && cached.initialized) {
      loadAndShowWikiPage("INDEX.md", { preserveScroll: true });
    }
  }

  function renderIsolatedCopiesList(listBox, g, copies) {
    if (!copies.length) {
      listBox.innerHTML = `<div class="empty-hint">本组当前没有启用「独立工作副本」的成员；可在成员设置或建群阵容（如并行研发四人组）中开启，多位写作者即可互不排队同时改文件。</div>`;
      return;
    }
    copies.forEach((cp) => {
      const det = document.createElement("details");
      det.className = "copy-accordion-item";
      det.open = true;
      const files = cp.files || cp.changed_files || [];
      const badgeHtml = cp.conflict_count > 0
        ? `<span class="verify-badge-warn">冲突 ${cp.conflict_count} 处</span>`
        : cp.clean_count > 0
        ? `<span class="verify-badge-ok">待合并 ${cp.clean_count} 个</span>`
        : `<span class="agent-meta-muted">与主目录一致</span>`;
      det.innerHTML = `
        <summary>
          <span><strong>${esc(cp.member_name)}</strong> <span class="agent-meta-muted">（${cp.is_legacy_unmerged ? "已切回共用目录·仍有未合并副本改动" : "独立副本"}）</span></span>
          <span>${badgeHtml}</span>
        </summary>
        <div class="copy-accordion-body">
          <div class="inline-btns" style="flex-wrap:wrap">
            ${cp.clean_count > 0 && !g.archived ? `<button type="button" class="primary-xs-btn cp-merge-clean">一键合并全部无冲突改动</button>` : ""}
            ${!g.archived ? `<button type="button" class="ghost-xs-btn cp-sync-main">同步主目录最新内容到此副本</button>` : ""}
          </div>
          <div class="cp-files-list form-stack"></div>
        </div>
      `;
      const fBox = $(".cp-files-list", det);
      if (!files.length) {
        fBox.innerHTML = `<div class="muted-note">该副本暂无未合并的文件改动。</div>`;
      } else {
        files.forEach((f) => {
          const isConf = f.status === "conflict";
          const actLabel = f.action === "added" ? "新增" : f.action === "deleted" ? "删除" : f.action === "modified" ? "已修改" : f.action || "可合并";
          const row = document.createElement("div");
          row.className = "consensus-row";
          row.innerHTML = `
            <div style="display:flex;justify-content:space-between;gap:6px;align-items:center;flex-wrap:wrap">
              <span class="icon-start ico-file-row"><strong>${esc(f.rel_path)}</strong> · ${isConf ? `<span class="verify-badge-warn">主目录也改过（冲突）</span>` : `<span class="verify-badge-ok">${esc(actLabel)}</span>`}</span>
              <span class="inline-btns">
                <button type="button" class="ghost-xs-btn cp-f-diff">看对比</button>
                ${!g.archived ? `<button type="button" class="primary-xs-btn cp-f-take">${isConf ? "用此副本覆盖" : "合并入主目录"}</button>` : ""}
                ${isConf && !g.archived ? `<button type="button" class="ghost-xs-btn cp-f-keep">保留主目录</button>` : ""}
              </span>
            </div>
          `;
          $(".cp-f-diff", row).addEventListener("click", () => showCopyFileDiff(cp.member_name, f));
          const takeB = $(".cp-f-take", row);
          if (takeB) {
            takeB.addEventListener("click", () => runCopyMerge(g.id, cp.member_id, "take_copy", [f.rel_path]));
          }
          const keepB = $(".cp-f-keep", row);
          if (keepB) {
            keepB.addEventListener("click", () => runCopyMerge(g.id, cp.member_id, "keep_main", [f.rel_path]));
          }
          fBox.appendChild(row);
        });
      }
      const cleanB = $(".cp-merge-clean", det);
      if (cleanB) cleanB.addEventListener("click", () => runCopyMerge(g.id, cp.member_id, "only_clean", []));
      const syncB = $(".cp-sync-main", det);
      if (syncB) {
        syncB.addEventListener("click", async () => {
          const dirtyCnt = Number(cp.clean_count || 0) + Number(cp.conflict_count || 0);
          if (dirtyCnt > 0) {
            const ans = await showInlineAction({
              title: "副本内还有未合并改动，确认覆盖？",
              description: `该独立副本当前还有 ${dirtyCnt} 个未合并改动文件，从主目录同步会覆盖这些改动。建议先合并或查看对比。`,
              buttons: [
                { id: "cancel", label: "先不覆盖", cls: "ghost-sm-btn" },
                { id: "ok", label: "确认用主目录覆盖副本", cls: "warn-sm-btn" },
              ],
            });
            if (ans.choice !== "ok") return;
          }
          await runCopyMerge(g.id, cp.member_id, "sync_from_main", []);
        });
      }
      listBox.appendChild(det);
    });
  }

  function showCopyFileDiff(memberName, fileItem) {
    resetMdEditorState();
    STATE.activeFilePath = `[${memberName} 副本] ${fileItem.rel_path}`;
    STATE.fileViewerMode = "diff";
    STATE.activeFileData = {
      rel_path: `${memberName} 副本 ⇄ 主目录：${fileItem.rel_path}`,
      exists: true,
      is_copy_diff: true,
      is_readonly: true,
      content: fileItem.diff_vs_main || "（内容相同）",
      latest_snapshot: {
        id: "",
        member_name: `${memberName} 独立副本`,
        msg_no: "-",
        time_str: fileItem.status === "conflict" ? "存在同文件冲突" : "无冲突可直接合并",
        diff_text: fileItem.diff_vs_main || "（与当前主目录无差异）",
      },
    };
    renderFileViewerPane();
    $("#btn-restore-snapshot").hidden = true;
  }

  async function runCopyMerge(groupId, memberId, resolution, relPaths) {
    const r = await api(`/api/groups/${groupId}/copy-merge`, {
      method: "POST",
      body: { member_id: memberId, resolution, rel_paths: relPaths },
    });
    if (r.files) STATE.groupFiles[groupId] = r.files;
    renderGroupFilesTab();
    toast(resolution === "sync_from_main" ? "已将主目录最新文件同步到该副本" : `已完成副本合并（共处理 ${(r.merged || []).length} 个文件）`);
  }

  async function loadAndShowFile(relPath, mode = "read", opts = {}) {
    const g = currentGroup();
    if (!g || !relPath) return;
    if (!opts.isAutoRefresh && STATE.activeFilePath !== relPath) {
      if (STATE.mdLiveDirty && STATE.mdLiveRootEl && !STATE.mdLiveConflict) {
        await flushLiveMdAutoSave({ force: false, explicit: false });
      }
      if (STATE.mdEditing) {
        if (!(await confirmLeaveMdEditorIfDirty())) return;
      }
    }
    if (!opts.isAutoRefresh && STATE.activeFilePath !== relPath) {
      resetMdEditorState();
    }
    STATE.activeFilePath = relPath;
    STATE.fileViewerMode = mode;
    revealFileInTree(g.id, relPath);
    if (!opts.preserveScroll) {
      renderGroupFilesTab();
      const activeBtn = $(`#files-list-container .file-item-btn.active`);
      activeBtn?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
    const bodyEl = $("#file-viewer-body");
    let slowTimer = setTimeout(() => {
      if (bodyEl) bodyEl.classList.add("is-loading-file");
      const fnEl = $("#viewer-filename");
      if (fnEl) fnEl.textContent = `${relPath} · 读取中…`;
    }, 150);
    try {
      const data = await api(`/api/groups/${g.id}/file-content?path=${encodeURIComponent(relPath)}`);
      clearTimeout(slowTimer);
      if (bodyEl) bodyEl.classList.remove("is-loading-file");
      if (STATE.activeFilePath !== relPath) return;
      STATE.activeFileData = data;
      renderFileViewerPane();
    } catch (err) {
      clearTimeout(slowTimer);
      if (bodyEl) {
        bodyEl.classList.remove("is-loading-file");
        bodyEl.innerHTML = `<div class="ui-state-box"><strong>文件读取失败</strong><p>${esc((err && err.message) || "无法加载该文件内容，请重试。")}</p><button type="button" class="primary-xs-btn js-file-retry">重新加载</button></div>`;
        $(".js-file-retry", bodyEl)?.addEventListener("click", () => loadAndShowFile(relPath, mode));
      }
      const fnEl = $("#viewer-filename");
      if (fnEl) fnEl.textContent = relPath;
    }
  }

  function isMdEditorDirty() {
    if (!STATE.mdEditing) return false;
    const draft = String(STATE.mdEditDraft ?? "");
    if (draft === STATE.mdEditBaseContent) return false;
    if (STATE.mdEditBaseNormalized && draft === STATE.mdEditBaseNormalized) return false;
    return true;
  }

  function canEditActiveMarkdownFile() {
    const d = STATE.activeFileData;
    const g = currentGroup();
    if (!d || !g || g.archived) return false;
    if (d.is_wiki_page && d.wiki_rel_path) return true;
    const rel = String(d.rel_path || "").replace(/\\/g, "/");
    if (!/\.md$/i.test(rel)) return false;
    if (d.exists === false || d.is_readonly || d.is_copy_diff) return false;
    if (d.media_kind && d.media_kind !== "text") return false;
    if (rel === ".unitable" || rel.startsWith(".unitable/")) return false;
    return true;
  }

  function resetMdEditorState() {
    if (STATE.mdLiveSaveTimer) {
      clearTimeout(STATE.mdLiveSaveTimer);
      STATE.mdLiveSaveTimer = null;
    }
    if (STATE.mdSaveStatusTimer) {
      clearTimeout(STATE.mdSaveStatusTimer);
      STATE.mdSaveStatusTimer = null;
    }
    STATE.mdEditing = false;
    STATE.wikiEditing = false;
    STATE.mdEditDraft = "";
    STATE.mdEditBaseContent = "";
    STATE.mdEditBaseNormalized = "";
    STATE.mdEditBaseSha = "";
    STATE.mdEditSurface = "visual";
    STATE.mdExternalUpdated = false;
    STATE.mdLiveDirty = false;
    STATE.mdLiveSaving = false;
    STATE.mdLiveConflict = false;
    STATE.mdLiveBaseSha = "";
    STATE.mdLiveBaseNormalized = "";
    STATE.mdLiveRootEl = null;
    STATE.mdSaveStatusText = "";
    hideMdInlineFloatBar();
    syncMdDirtyBadges();
  }

  function syncMdDirtyBadges() {
    const dirty = isMdEditorDirty();
    const statusTxt = dirty ? "未保存" : STATE.mdSaveStatusText || "";
    const isSavedState = statusTxt === "已保存";
    const isConflictState = statusTxt === "保存冲突" || statusTxt === "保存失败";
    const b1 = $("#viewer-dirty-badge");
    const b2 = $("#wide-doc-dirty-badge");
    [b1, b2].forEach((el) => {
      if (!el) return;
      el.hidden = !statusTxt;
      el.textContent = statusTxt || "未保存";
      el.classList.toggle("is-saved", isSavedState);
      el.classList.toggle("is-conflict", isConflictState);
    });
  }

  function updateMdEditorExternalWarnDom() {
    $$(".md-external-warn").forEach((el) => {
      el.hidden = !STATE.mdExternalUpdated;
    });
  }

  function enterMdEditMode() {
    if (!canEditActiveMarkdownFile()) return;
    const d = STATE.activeFileData;
    STATE.mdEditing = true;
    STATE.wikiEditing = Boolean(d.is_wiki_page);
    STATE.mdEditBaseContent = String(d.content || "");
    STATE.mdEditBaseNormalized = "";
    STATE.mdEditDraft = STATE.mdEditBaseContent;
    STATE.mdEditBaseSha = String(d.content_sha256 || "");
    STATE.mdEditSurface = "visual";
    STATE.mdExternalUpdated = false;
    renderFileViewerPane();
  }

  async function confirmLeaveMdEditorIfDirty() {
    if (!STATE.mdEditing) return true;
    if (!isMdEditorDirty()) {
      resetMdEditorState();
      return true;
    }
    const ans = await showInlineAction({
      title: "当前文档有未保存的修改",
      description: "离开编辑前，请选择如何处理已修改的内容：",
      buttons: [
        { label: "保存修改", value: "save", kind: "primary" },
        { label: "放弃修改", value: "discard", kind: "warn" },
        { label: "继续编辑", value: "cancel", kind: "ghost" },
      ],
    });
    if (!ans || ans.choice === "cancel") return false;
    if (ans.choice === "save") {
      return await saveActiveMarkdownFile();
    }
    if (ans.choice === "discard") {
      resetMdEditorState();
      return true;
    }
    return false;
  }

  function applyMdToolbarAction(ta, action) {
    if (!ta) return;
    ta.focus();
    const start = ta.selectionStart ?? 0;
    const end = ta.selectionEnd ?? start;
    const val = ta.value;
    const selected = val.slice(start, end);

    const replaceSel = (text, selStartOffset, selEndOffset) => {
      let inserted = false;
      try {
        inserted = document.execCommand("insertText", false, text);
      } catch (_e) {
        inserted = false;
      }
      if (!inserted) {
        ta.setRangeText(text, start, end, "end");
        ta.dispatchEvent(new Event("input", { bubbles: true }));
      }
      if (typeof selStartOffset === "number" && typeof selEndOffset === "number") {
        ta.setSelectionRange(start + selStartOffset, start + selEndOffset);
      }
    };

    const wrapInline = (prefix, suffix, placeholder) => {
      const inner = selected || placeholder;
      replaceSel(`${prefix}${inner}${suffix}`, prefix.length, prefix.length + inner.length);
    };

    const prefixLines = (prefix, placeholder) => {
      if (!selected) {
        const lineStart = val.lastIndexOf("\n", start - 1) + 1;
        const needNewline = start > lineStart && val.slice(lineStart, start).trim().length > 0;
        const lead = needNewline ? "\n" : "";
        const txt = `${lead}${prefix}${placeholder}`;
        replaceSel(txt, lead.length + prefix.length, txt.length);
        return;
      }
      const next = selected
        .split("\n")
        .map((ln) => (ln.startsWith(prefix) ? ln : `${prefix}${ln}`))
        .join("\n");
      replaceSel(next, 0, next.length);
    };

    switch (action) {
      case "h2":
        prefixLines("## ", "二级标题");
        break;
      case "h3":
        prefixLines("### ", "三级标题");
        break;
      case "bold":
        wrapInline("**", "**", "加粗文字");
        break;
      case "italic":
        wrapInline("*", "*", "斜体文字");
        break;
      case "ul":
        prefixLines("- ", "列表项");
        break;
      case "todo":
        prefixLines("- [ ] ", "待办事项");
        break;
      case "quote":
        prefixLines("> ", "引用内容");
        break;
      case "code":
        wrapInline("`", "`", "代码");
        break;
      case "codeblock": {
        const inner = selected || "在这里粘贴代码";
        const lead = start > 0 && val[start - 1] !== "\n" ? "\n" : "";
        const txt = `${lead}\`\`\`\n${inner}\n\`\`\`\n`;
        const off = lead.length + 4;
        replaceSel(txt, off, off + inner.length);
        break;
      }
      case "link": {
        const label = selected || "链接文字";
        const txt = `[${label}](https://)`;
        const urlStart = label.length + 3;
        replaceSel(txt, urlStart, txt.length - 1);
        break;
      }
      case "toggle": {
        const inner = selected || "在这里填写可折叠的大段内容…";
        const lead = start > 0 && val[start - 1] !== "\n" ? "\n" : "";
        const txt = `${lead}<details>\n<summary>折叠标题</summary>\n\n${inner}\n\n</details>\n`;
        const titleOff = lead.length + "<details>\n<summary>".length;
        replaceSel(txt, titleOff, titleOff + 4);
        break;
      }
      default:
        break;
    }
  }

  async function saveActiveMarkdownFile({ force = false, triggerBtn = null } = {}) {
    const g = currentGroup();
    const d = STATE.activeFileData;
    if (!g || !d || !canEditActiveMarkdownFile()) return false;
    if (!isMdEditorDirty() && !force) {
      resetMdEditorState();
      renderFileViewerPane();
      toast("内容无变化");
      return true;
    }
    const nextTxt = String(STATE.mdEditDraft ?? "");

    const execSave = async () => {
      if (d.is_wiki_page && d.wiki_rel_path) {
        const res = await api(`/api/groups/${g.id}/wiki/page`, {
          method: "PUT",
          body: { path: d.wiki_rel_path, content: nextTxt, summary: `手动编辑 ${d.wiki_rel_path}` },
        });
        if (res.overview) STATE.projectWikis[g.id] = { ok: true, ...res.overview };
        d.content = nextTxt;
        resetMdEditorState();
        renderGroupFilesTab();
        renderFileViewerPane();
        toast("百科文档已保存");
        return true;
      }

      const res = await api(`/api/groups/${g.id}/file-content`, {
        method: "PUT",
        body: {
          path: d.rel_path,
          content: nextTxt,
          expected_sha256: STATE.mdEditBaseSha || "",
          force: Boolean(force),
        },
      });
      if (res.needs_confirm && res.conflict) {
        const ans = await showInlineAction({
          title: "文件已被外部更新",
          description: res.message || `${d.rel_path} 在你编辑期间已被外部或群内成员修改，继续保存将覆盖最新内容。`,
          buttons: [
            { label: "覆盖保存", value: "force", kind: "warn" },
            { label: "放弃修改并刷新", value: "reload", kind: "ghost" },
            { label: "继续编辑", value: "cancel", kind: "ghost" },
          ],
        });
        if (ans && ans.choice === "force") {
          return await saveActiveMarkdownFile({ force: true, triggerBtn });
        }
        if (ans && ans.choice === "reload") {
          resetMdEditorState();
          await loadAndShowFile(d.rel_path, STATE.fileViewerMode, { preserveScroll: true });
          toast("已重新读取磁盘最新内容");
          return true;
        }
        return false;
      }
      if (!res.ok) {
        toast(res.error || "保存失败");
        return false;
      }
      if (res.files) STATE.groupFiles[g.id] = res.files;
      if (res.file) STATE.activeFileData = res.file;
      else d.content = nextTxt;
      resetMdEditorState();
      renderGroupFilesTab();
      renderFileViewerPane();
      toast(res.unchanged ? "内容无变化" : "文档已保存（修改前已自动留备份）");
      return true;
    };

    if (triggerBtn) {
      let ok = false;
      await runInlineBtnFeedback(triggerBtn, { busyText: "保存中…", doneText: "✓ 已保存", holdMs: 1200 }, async () => {
        ok = await execSave();
      });
      return ok;
    }
    return await execSave();
  }

  function markdownToEditableHtml(mdText) {
    const lines = String(mdText || "").replace(/\r\n?/g, "\n").split("\n");
    const parts = [];
    let i = 0;

    const parseTableRow = (rowStr) => {
      let s = String(rowStr || "").trim();
      if (s.startsWith("|")) s = s.slice(1);
      if (s.endsWith("|")) s = s.slice(0, -1);
      return s.split(/(?<!\\)\|/).map((c) => c.replace(/\\\|/g, "|").trim());
    };

    while (i < lines.length) {
      const line = lines[i];
      if (!line.trim()) {
        i++;
        continue;
      }

      if (/^\s*<details[\s>]/i.test(line)) {
        const detInfo = parseDetailsBlock(lines, i);
        if (detInfo) {
          i = detInfo.nextIndex;
          const openAttr = detInfo.isOpen ? " open" : "";
          const innerHtml = detInfo.bodyLines.length ? markdownToEditableHtml(detInfo.bodyLines.join("\n")) : "<p><br></p>";
          parts.push(
            `<details class="md-toggle-block"${openAttr}><summary class="md-toggle-summary"><span class="md-toggle-caret" contenteditable="false" role="button" aria-label="展开或折叠内容段"></span><span class="md-toggle-title">${fmtInline(detInfo.summary)}</span></summary><div class="md-toggle-body">${innerHtml}</div></details>`
          );
          continue;
        }
      }

      const fenceM = line.trim().match(/^```(.*)$/);
      if (fenceM) {
        const lang = (fenceM[1] || "").trim();
        const codeLines = [];
        i++;
        while (i < lines.length && !lines[i].trim().startsWith("```")) {
          codeLines.push(lines[i]);
          i++;
        }
        if (i < lines.length) i++;
        const langAttr = lang ? ` data-lang="${esc(lang)}"` : "";
        parts.push(`<pre${langAttr}><code>${esc(codeLines.join("\n"))}</code></pre>`);
        continue;
      }

      const hm = line.match(/^(#{1,6})\s+(.+)$/);
      if (hm) {
        const lv = hm[1].length;
        parts.push(`<h${lv}>${fmtInline(hm[2].trim())}</h${lv}>`);
        i++;
        continue;
      }

      if (/^\s*([-*_])\1{2,}\s*$/.test(line)) {
        parts.push("<hr>");
        i++;
        continue;
      }

      if (line.trim().startsWith(">")) {
        const qLines = [];
        while (i < lines.length && lines[i].trim().startsWith(">")) {
          qLines.push(lines[i].replace(/^\s*>\s?/, ""));
          i++;
        }
        parts.push(`<blockquote>${fmtInline(qLines.join("\n")).replace(/\n/g, "<br>")}</blockquote>`);
        continue;
      }

      if (line.includes("|") && i + 1 < lines.length && /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1])) {
        const headerCells = parseTableRow(line);
        i += 2;
        const bodyRows = [];
        while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
          bodyRows.push(parseTableRow(lines[i]));
          i++;
        }
        const thHtml = headerCells.map((c) => `<th>${fmtInline(c)}</th>`).join("");
        const tbHtml = bodyRows
          .map((r) => `<tr>${headerCells.map((_, idx) => `<td>${fmtInline(r[idx] || "")}</td>`).join("")}</tr>`)
          .join("");
        parts.push(`<table><thead><tr>${thHtml}</tr></thead><tbody>${tbHtml}</tbody></table>`);
        continue;
      }

      if (DOC_LIST_ITEM_RE.test(line)) {
        const { groups, nextIndex } = parseNestedListGroups(lines, i);
        i = nextIndex;
        const buildEditableListHtml = (group) => {
          const tag = group.isOrd ? "ol" : "ul";
          const itemsHtml = group.items
            .map((node) => {
              const subHtml = node.childLists.map(buildEditableListHtml).join("");
              const taskM = node.rawItem.match(/^\[( |x|X)\]\s*(.*)$/);
              if (taskM) {
                const checkedAttr = taskM[1].toLowerCase() === "x" ? " checked" : "";
                return `<li class="md-task-item"><input type="checkbox" class="md-task-chk" contenteditable="false"${checkedAttr}><span>${fmtInline(taskM[2]) || "<br>"}</span>${subHtml}</li>`;
              }
              return `<li>${fmtInline(node.rawItem) || "<br>"}${subHtml}</li>`;
            })
            .join("");
          return `<${tag}>${itemsHtml}</${tag}>`;
        };
        groups.forEach((grp) => parts.push(buildEditableListHtml(grp)));
        continue;
      }

      const pLines = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        !lines[i].trim().startsWith("```") &&
        !/^(#{1,6})\s+/.test(lines[i]) &&
        !/^\s*([-*_])\1{2,}\s*$/.test(lines[i]) &&
        !lines[i].trim().startsWith(">") &&
        !DOC_LIST_ITEM_RE.test(lines[i]) &&
        !(lines[i].includes("|") && i + 1 < lines.length && /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1]))
      ) {
        pLines.push(lines[i]);
        i++;
      }
      parts.push(`<p>${fmtInline(pLines.join("\n")).replace(/\n/g, "<br>")}</p>`);
    }

    return parts.length ? parts.join("") : "<p><br></p>";
  }

  function editableDomToMarkdown(rootEl) {
    if (!rootEl) return "";

    const cleanSpaces = (s) => String(s || "").replace(/\u00a0/g, " ");

    const isIgnoredUiChrome = (el) => {
      if (!el || el.nodeType !== 1) return false;
      const cl = el.classList;
      return (
        cl.contains("annot-hover-plus") ||
        cl.contains("annot-badge-row") ||
        cl.contains("md-heading-fold-btn") ||
        cl.contains("md-toggle-caret") ||
        cl.contains("md-live-conflict-bar") ||
        cl.contains("md-inline-float-bar")
      );
    };

    const inlineToMd = (node) => {
      if (!node) return "";
      if (node.nodeType === 3) {
        return cleanSpaces(node.nodeValue || "");
      }
      if (node.nodeType !== 1 || isIgnoredUiChrome(node)) return "";
      const tag = node.tagName.toUpperCase();
      if (tag === "BR") return "\n";
      if (tag === "INPUT") return "";
      if (tag === "UL" || tag === "OL" || tag === "DETAILS") return "";
      const inner = Array.from(node.childNodes).map(inlineToMd).join("");
      if (tag === "STRONG" || tag === "B") {
        return inner.trim() ? `**${inner}**` : inner;
      }
      if (tag === "EM" || tag === "I") {
        return inner.trim() ? `*${inner}*` : inner;
      }
      if (tag === "DEL" || tag === "S" || tag === "STRIKE") {
        return inner.trim() ? `~~${inner}~~` : inner;
      }
      if (tag === "CODE") {
        const raw = cleanSpaces(node.textContent || "");
        if (!raw) return "";
        return raw.includes("`") ? `\`\` ${raw} \`\`` : `\`${raw}\``;
      }
      if (tag === "A") {
        const href = node.getAttribute("href") || "";
        const label = inner.trim() || href;
        return href ? `[${label}](${href})` : label;
      }
      return inner;
    };

    const listToMd = (listEl, indent = "") => {
      const isOrd = listEl.tagName.toUpperCase() === "OL";
      const lines = [];
      let idx = 1;
      Array.from(listEl.children).forEach((li) => {
        if (li.tagName.toUpperCase() !== "LI") return;
        const chk = li.querySelector(':scope > input[type="checkbox"], :scope > .md-li-line > input[type="checkbox"]');
        const nestedLists = [];
        const inlineParts = [];
        Array.from(li.childNodes).forEach((ch) => {
          if (ch.nodeType === 1 && (ch.tagName.toUpperCase() === "UL" || ch.tagName.toUpperCase() === "OL")) {
            nestedLists.push(ch);
          } else if (ch !== chk && !isIgnoredUiChrome(ch)) {
            inlineParts.push(inlineToMd(ch));
          }
        });
        const text = inlineParts.join("").replace(/\n+$/, "").trim();
        if (!text && !nestedLists.length && !chk) return;
        let prefix = isOrd ? `${idx}. ` : "- ";
        if (chk) prefix = chk.checked ? "- [x] " : "- [ ] ";
        lines.push(`${indent}${prefix}${text}`);
        nestedLists.forEach((nl) => {
          const sub = listToMd(nl, `${indent}  `);
          if (sub) lines.push(sub);
        });
        idx++;
      });
      return lines.join("\n");
    };

    const tableToMd = (tblEl) => {
      const rows = Array.from(tblEl.querySelectorAll("tr"));
      if (!rows.length) return "";
      const normRow = (tr) =>
        Array.from(tr.children)
          .filter((c) => c.tagName.toUpperCase() === "TH" || c.tagName.toUpperCase() === "TD")
          .map((c) => inlineToMd(c).replace(/\n+/g, " ").replace(/\|/g, "\\|").trim());
      const head = normRow(rows[0]);
      if (!head.length) return "";
      const colCount = head.length;
      const sep = Array.from({ length: colCount }, () => "---");
      const out = [`| ${head.join(" | ")} |`, `| ${sep.join(" | ")} |`];
      rows.slice(1).forEach((tr) => {
        const cells = normRow(tr);
        while (cells.length < colCount) cells.push("");
        out.push(`| ${cells.slice(0, colCount).join(" | ")} |`);
      });
      return out.join("\n");
    };

    const blocks = [];
    Array.from(rootEl.childNodes).forEach((node) => {
      if (node.nodeType === 3) {
        const t = cleanSpaces(node.nodeValue || "").trim();
        if (t) blocks.push(t);
        return;
      }
      if (node.nodeType !== 1) return;
      const tag = node.tagName.toUpperCase();
      if (/^H[1-6]$/.test(tag)) {
        const lv = Number(tag.slice(1));
        const txt = inlineToMd(node).replace(/\n+/g, " ").trim();
        if (txt) blocks.push(`${"#".repeat(lv)} ${txt}`);
        return;
      }
      if (tag === "HR") {
        blocks.push("---");
        return;
      }
      if (tag === "PRE") {
        const lang = (node.getAttribute("data-lang") || "").trim();
        const codeNode = node.querySelector("code") || node;
        const codeTxt = cleanSpaces(codeNode.textContent || "").replace(/\n$/, "");
        blocks.push(`\`\`\`${lang}\n${codeTxt}\n\`\`\``);
        return;
      }
      if (tag === "BLOCKQUOTE") {
        const raw = inlineToMd(node).replace(/\n+$/, "");
        const qLines = raw.split("\n").map((ln) => `> ${ln.trimEnd()}`);
        if (qLines.some((l) => l.trim() !== ">")) blocks.push(qLines.join("\n"));
        return;
      }
      if (tag === "UL" || tag === "OL") {
        const mdList = listToMd(node, "");
        if (mdList) blocks.push(mdList);
        return;
      }
      if (tag === "TABLE") {
        const mdTbl = tableToMd(node);
        if (mdTbl) blocks.push(mdTbl);
        return;
      }
      if (tag === "DETAILS") {
        const titleEl = node.querySelector(":scope > summary > .md-toggle-title") || node.querySelector(":scope > summary");
        const title = titleEl ? inlineToMd(titleEl).replace(/\n+/g, " ").trim() : "折叠内容";
        const bodyEl = node.querySelector(":scope > .md-toggle-body");
        let bodyMd = "";
        if (bodyEl) {
          bodyMd = editableDomToMarkdown(bodyEl).trim();
        } else {
          const tmp = document.createElement("div");
          Array.from(node.childNodes).forEach((ch) => {
            if (ch.nodeType === 1 && ch.tagName.toUpperCase() === "SUMMARY") return;
            tmp.appendChild(ch.cloneNode(true));
          });
          bodyMd = editableDomToMarkdown(tmp).trim();
        }
        const safeTitle = title || "折叠内容";
        if (bodyMd) {
          blocks.push(`<details>\n<summary>${safeTitle}</summary>\n\n${bodyMd}\n\n</details>`);
        } else {
          blocks.push(`<details>\n<summary>${safeTitle}</summary>\n</details>`);
        }
        return;
      }
      if (tag === "P" || tag === "DIV") {
        if (isIgnoredUiChrome(node)) return;
        // Handle nested block elements browser might insert inside DIV
        const hasBlockChild = Array.from(node.children).some((c) =>
          ["P", "DIV", "H1", "H2", "H3", "H4", "H5", "H6", "UL", "OL", "PRE", "BLOCKQUOTE", "TABLE", "HR", "DETAILS"].includes(
            c.tagName.toUpperCase()
          )
        );
        if (hasBlockChild) {
          const innerBlocks = editableDomToMarkdown(node).trim();
          if (innerBlocks) blocks.push(innerBlocks);
          return;
        }
        const txt = inlineToMd(node).replace(/\n+$/, "");
        if (txt.trim()) blocks.push(txt);
      }
    });

    const joined = blocks.join("\n\n").replace(/\n{3,}/g, "\n\n").trimEnd();
    return joined ? `${joined}\n` : "";
  }

  async function applyWysiwygToolbarAction(surfaceEl, action, syncCb) {
    if (!surfaceEl) return;
    surfaceEl.focus();

    const insertHtmlAtCursor = (html) => {
      try {
        document.execCommand("insertHTML", false, html);
      } catch (_e) {
        const sel = window.getSelection();
        if (sel && sel.rangeCount) {
          const range = sel.getRangeAt(0);
          range.deleteContents();
          const tmp = document.createElement("div");
          tmp.innerHTML = html;
          const frag = document.createDocumentFragment();
          while (tmp.firstChild) frag.appendChild(tmp.firstChild);
          range.insertNode(frag);
        }
      }
    };

    switch (action) {
      case "p":
        document.execCommand("formatBlock", false, "P");
        break;
      case "h2":
        document.execCommand("formatBlock", false, "H2");
        break;
      case "h3":
        document.execCommand("formatBlock", false, "H3");
        break;
      case "bold":
        document.execCommand("bold");
        break;
      case "italic":
        document.execCommand("italic");
        break;
      case "ul":
        document.execCommand("insertUnorderedList");
        break;
      case "ol":
        document.execCommand("insertOrderedList");
        break;
      case "todo": {
        const selText = (window.getSelection()?.toString() || "").trim() || "待办事项";
        insertHtmlAtCursor(
          `<ul><li class="md-task-item"><input type="checkbox" class="md-task-chk" contenteditable="false"><span>${esc(selText)}</span></li></ul>`
        );
        break;
      }
      case "quote":
        document.execCommand("formatBlock", false, "BLOCKQUOTE");
        break;
      case "toggle": {
        const selText = (window.getSelection()?.toString() || "").trim();
        const bodyHtml = selText ? `<p>${esc(selText).replace(/\n/g, "<br>")}</p>` : "<p>在这里填写可折叠内容…</p>";
        insertHtmlAtCursor(
          `<details class="md-toggle-block" open><summary class="md-toggle-summary"><span class="md-toggle-caret" contenteditable="false" role="button" aria-label="展开或折叠内容段"></span><span class="md-toggle-title">折叠标题</span></summary><div class="md-toggle-body">${bodyHtml}</div></details><p><br></p>`
        );
        surfaceEl.querySelectorAll("details.md-toggle-block").forEach((det) => {
          if (!det.dataset.toggleWired) {
            det.dataset.toggleWired = "1";
            wireToggleBlockBehavior(det, true);
          }
        });
        break;
      }
      case "code": {
        const selText = window.getSelection()?.toString() || "代码";
        insertHtmlAtCursor(`<code>${esc(selText)}</code>&nbsp;`);
        break;
      }
      case "codeblock": {
        const selText = window.getSelection()?.toString() || "在这里粘贴代码";
        insertHtmlAtCursor(`<pre><code>${esc(selText)}</code></pre><p><br></p>`);
        break;
      }
      case "link": {
        const sel = window.getSelection();
        const savedRange = sel && sel.rangeCount ? sel.getRangeAt(0).cloneRange() : null;
        const selText = (sel ? sel.toString() : "").trim();
        const ans = await showInlineAction({
          title: "插入链接",
          description: "输入目标网址（如 https://example.com）：",
          inputPlaceholder: "https://",
          inputValue: "https://",
          buttons: [
            { label: "插入", value: "ok", kind: "primary" },
            { label: "取消", value: "cancel", kind: "ghost" },
          ],
        });
        if (!ans || ans.choice !== "ok") return;
        const url = String(ans.input || "").trim();
        if (!url) return;
        if (!/^(?:https?:\/\/|mailto:)/i.test(url)) {
          toast("链接仅支持 http://、https:// 或 mailto: 开头");
          return;
        }
        surfaceEl.focus();
        if (savedRange && sel) {
          sel.removeAllRanges();
          sel.addRange(savedRange);
        }
        const label = selText || url;
        insertHtmlAtCursor(`<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a>`);
        break;
      }
      default:
        break;
    }
    if (typeof syncCb === "function") syncCb();
  }

  function mountMarkdownEditor(container, { wideMode = false } = {}) {
    const d = STATE.activeFileData;
    if (!container || !d) return;
    const isWikiDoc = Boolean(d.is_wiki_page && d.wiki_rel_path);
    const isSource = STATE.mdEditSurface === "source";

    container.classList.remove("is-rich-doc");
    container.innerHTML = `
      <div class="md-editor-shell">
        <div class="md-editor-bar">
          <div class="md-editor-toolbar" role="toolbar" aria-label="Markdown 常用格式">
            <button type="button" class="md-tb-btn" data-md-act="p" data-tip="切换为正文段落">正文</button>
            <button type="button" class="md-tb-btn" data-md-act="h2" data-tip="二级标题">H2</button>
            <button type="button" class="md-tb-btn" data-md-act="h3" data-tip="三级标题">H3</button>
            <span class="md-tb-sep" aria-hidden="true"></span>
            <button type="button" class="md-tb-btn" data-md-act="bold" data-tip="加粗（Cmd/Ctrl + B）"><strong>B</strong></button>
            <button type="button" class="md-tb-btn" data-md-act="italic" data-tip="斜体（Cmd/Ctrl + I）"><em>I</em></button>
            <span class="md-tb-sep" aria-hidden="true"></span>
            <button type="button" class="md-tb-btn" data-md-act="ul" data-tip="无序列表">• 列表</button>
            <button type="button" class="md-tb-btn" data-md-act="ol" data-tip="有序列表">1. 编号</button>
            <button type="button" class="md-tb-btn" data-md-act="todo" data-tip="待办清单">☑ 待办</button>
            <button type="button" class="md-tb-btn" data-md-act="quote" data-tip="引用">❝ 引用</button>
            <span class="md-tb-sep" aria-hidden="true"></span>
            <button type="button" class="md-tb-btn" data-md-act="code" data-tip="行内代码">\`代码\`</button>
            <button type="button" class="md-tb-btn" data-md-act="codeblock" data-tip="代码块">代码块</button>
            <button type="button" class="md-tb-btn" data-md-act="toggle" data-tip="插入折叠内容段">折叠块</button>
            <button type="button" class="md-tb-btn" data-md-act="link" data-tip="插入链接">链接</button>
          </div>
          <div class="seg-switch md-editor-subtabs">
            <button type="button" class="seg-btn md-subtab-visual${!isSource ? " active" : ""}">排版编辑</button>
            <button type="button" class="seg-btn md-subtab-source${isSource ? " active" : ""}">源码</button>
          </div>
        </div>
        <div class="md-external-warn" ${STATE.mdExternalUpdated ? "" : "hidden"}>
          <span>该文件在你编辑期间有外部新改动，保存时会再次提醒确认。</span>
          <button type="button" class="ghost-xs-btn md-reload-latest">放弃修改并刷新</button>
        </div>
        <div class="md-editor-stage">
          <div class="md-wysiwyg-surface md-doc-rendered" contenteditable="true" spellcheck="false" role="textbox" aria-multiline="true" aria-label="排版编辑 Markdown 文档"${isSource ? " hidden" : ""}></div>
          <textarea class="md-editor-textarea" aria-label="源码编辑 Markdown 文档" placeholder="在这里输入 Markdown 内容…"${!isSource ? " hidden" : ""}></textarea>
        </div>
        <div class="md-editor-foot">
          <span class="md-editor-meta">保存前自动留备份快照 · Cmd/Ctrl + S 快捷保存</span>
          <div class="inline-btns">
            <button type="button" class="ghost-xs-btn md-edit-cancel">取消</button>
            <button type="button" class="primary-send-btn md-edit-save">${isWikiDoc ? "保存百科" : "保存"}</button>
          </div>
        </div>
      </div>
    `;

    const surfaceEl = $(".md-wysiwyg-surface", container);
    const ta = $(".md-editor-textarea", container);
    const metaEl = $(".md-editor-meta", container);

    surfaceEl.innerHTML = markdownToEditableHtml(STATE.mdEditDraft);
    if (!STATE.mdEditBaseNormalized) {
      STATE.mdEditBaseNormalized = editableDomToMarkdown(surfaceEl);
    }
    ta.value = STATE.mdEditDraft;

    const updateMeta = () => {
      const txt = String(STATE.mdEditDraft || "");
      const lines = txt ? txt.split("\n").length : 0;
      const dirtyTxt = isMdEditorDirty() ? "未保存 · " : "";
      metaEl.textContent = `${dirtyTxt}${txt.length} 字 · ${lines} 行 · Cmd/Ctrl + S 保存`;
      syncMdDirtyBadges();
    };

    const syncFromVisual = () => {
      STATE.mdEditDraft = editableDomToMarkdown(surfaceEl);
      ta.value = STATE.mdEditDraft;
      updateMeta();
    };

    let syncTimer = null;
    const scheduleSyncFromVisual = () => {
      clearTimeout(syncTimer);
      syncTimer = setTimeout(syncFromVisual, 80);
    };

    updateMeta();

    // Keep checkboxes clickable inside contenteditable surface
    surfaceEl.addEventListener("change", (ev) => {
      if (ev.target && ev.target.matches('input[type="checkbox"].md-task-chk')) {
        syncFromVisual();
      }
    });

    surfaceEl.addEventListener("input", () => {
      scheduleSyncFromVisual();
    });

    // Smart paste: preserves Markdown / rich-text lists & basic structure while stripping dirty web styles
    surfaceEl.addEventListener("paste", (ev) => {
      handleSmartMarkdownPaste(ev, surfaceEl, syncFromVisual);
    });

    surfaceEl.addEventListener("keydown", (ev) => {
      const mod = ev.metaKey || ev.ctrlKey;
      if (mod && ev.key.toLowerCase() === "s") {
        ev.preventDefault();
        syncFromVisual();
        saveActiveMarkdownFile({ triggerBtn: $(".md-edit-save", container) });
        return;
      }
      if (mod && ev.key.toLowerCase() === "b") {
        ev.preventDefault();
        applyWysiwygToolbarAction(surfaceEl, "bold", syncFromVisual);
        return;
      }
      if (mod && ev.key.toLowerCase() === "i") {
        ev.preventDefault();
        applyWysiwygToolbarAction(surfaceEl, "italic", syncFromVisual);
        return;
      }
      handleLiveListKeydown(ev, surfaceEl, syncFromVisual);
    });

    ta.addEventListener("input", () => {
      STATE.mdEditDraft = ta.value;
      updateMeta();
    });

    ta.addEventListener("keydown", (ev) => {
      const mod = ev.metaKey || ev.ctrlKey;
      if (mod && ev.key.toLowerCase() === "s") {
        ev.preventDefault();
        saveActiveMarkdownFile({ triggerBtn: $(".md-edit-save", container) });
        return;
      }
      if (mod && ev.key.toLowerCase() === "b") {
        ev.preventDefault();
        applyMdToolbarAction(ta, "bold");
        return;
      }
      if (mod && ev.key.toLowerCase() === "i") {
        ev.preventDefault();
        applyMdToolbarAction(ta, "italic");
        return;
      }
      if (ev.key === "Tab") {
        ev.preventDefault();
        let inserted = false;
        try {
          inserted = document.execCommand("insertText", false, "  ");
        } catch (_e) {
          inserted = false;
        }
        if (!inserted) {
          const s = ta.selectionStart ?? 0;
          const e = ta.selectionEnd ?? s;
          ta.setRangeText("  ", s, e, "end");
          ta.dispatchEvent(new Event("input", { bubbles: true }));
        }
      }
    });

    $$(".md-tb-btn", container).forEach((btn) => {
      // Prevent toolbar buttons from stealing selection focus inside contenteditable
      btn.addEventListener("mousedown", (ev) => ev.preventDefault());
      btn.addEventListener("click", () => {
        const act = btn.dataset.mdAct;
        if (STATE.mdEditSurface === "source") {
          if (act === "p") return;
          if (act === "ol") {
            applyMdToolbarAction(ta, "ul");
            return;
          }
          applyMdToolbarAction(ta, act);
        } else {
          applyWysiwygToolbarAction(surfaceEl, act, syncFromVisual);
        }
      });
    });

    $(".md-subtab-visual", container)?.addEventListener("click", () => {
      if (STATE.mdEditSurface === "visual") return;
      STATE.mdEditSurface = "visual";
      surfaceEl.innerHTML = markdownToEditableHtml(STATE.mdEditDraft);
      surfaceEl.hidden = false;
      ta.hidden = true;
      $(".md-subtab-visual", container)?.classList.add("active");
      $(".md-subtab-source", container)?.classList.remove("active");
      surfaceEl.focus();
    });

    $(".md-subtab-source", container)?.addEventListener("click", () => {
      if (STATE.mdEditSurface === "source") return;
      syncFromVisual();
      STATE.mdEditSurface = "source";
      ta.value = STATE.mdEditDraft;
      surfaceEl.hidden = true;
      ta.hidden = false;
      $(".md-subtab-visual", container)?.classList.remove("active");
      $(".md-subtab-source", container)?.classList.add("active");
      ta.focus();
    });

    $(".md-reload-latest", container)?.addEventListener("click", async () => {
      resetMdEditorState();
      if (isWikiDoc) {
        await loadAndShowWikiPage(d.wiki_rel_path, { preserveScroll: true });
      } else {
        await loadAndShowFile(d.rel_path, STATE.fileViewerMode, { preserveScroll: true });
      }
      toast("已重新读取最新内容");
    });

    $(".md-edit-cancel", container)?.addEventListener("click", async () => {
      if (STATE.mdEditSurface === "visual") syncFromVisual();
      if (await confirmLeaveMdEditorIfDirty()) {
        renderFileViewerPane();
      }
    });

    $(".md-edit-save", container)?.addEventListener("click", async (ev) => {
      if (STATE.mdEditSurface === "visual") syncFromVisual();
      await saveActiveMarkdownFile({ triggerBtn: ev.currentTarget });
    });

    if (!isSource && wideMode) {
      surfaceEl.focus();
    }
  }

  window.UniTableMdEditor = {
    markdownToEditableHtml,
    editableDomToMarkdown,
  };

  function renderFileViewerPane() {
    const d = STATE.activeFileData;
    const g = currentGroup();
    const isMd = Boolean(d && /\.md$/i.test(d.rel_path || ""));
    if (!isMd && STATE.fileViewerMode === "raw") STATE.fileViewerMode = "read";
    $("#btn-vmode-read").classList.toggle("active", STATE.fileViewerMode === "read");
    $("#btn-vmode-read").textContent = isMd ? "排版" : "阅读";
    if ($("#btn-vmode-raw")) {
      $("#btn-vmode-raw").hidden = !isMd;
      $("#btn-vmode-raw").classList.toggle("active", STATE.fileViewerMode === "raw");
    }
    $("#btn-vmode-diff").classList.toggle("active", STATE.fileViewerMode === "diff");
    const wideBtn = $("#btn-open-wide-reader");
    const htmlBrowserBtn = $("#btn-open-html-browser");
    const editMdBtn = $("#btn-edit-md-file");
    const body = $("#file-viewer-body");
    const restoreBtn = $("#btn-restore-snapshot");

    if (!d || !STATE.activeFilePath) {
      $("#viewer-filename").textContent = "选择上方文件查看内容";
      syncMdDirtyBadges();
      restoreBtn.hidden = true;
      if (wideBtn) wideBtn.hidden = true;
      if (htmlBrowserBtn) htmlBrowserBtn.hidden = true;
      if (editMdBtn) editMdBtn.hidden = true;
      body.classList.remove("is-rich-doc");
      body.innerHTML = `<div class="empty-hint">点击上方任意文件或群聊中的文件标签即可在这里阅读或对比修改前后内容。</div>`;
      return;
    }

    $("#viewer-filename").textContent = d.rel_path;
    if (htmlBrowserBtn) {
      htmlBrowserBtn.hidden = !d.exists || !isHtmlFilePath(d.rel_path);
    }
    const canEdit = canEditActiveMarkdownFile();
    if (!canEdit && STATE.mdEditing) {
      resetMdEditorState();
    }
    syncMdDirtyBadges();
    if (editMdBtn) {
      editMdBtn.hidden = !canEdit;
      editMdBtn.textContent = STATE.mdEditing ? "收起格式栏" : "格式栏";
    }

    if (canEdit && STATE.mdEditing) {
      restoreBtn.hidden = true;
      if (wideBtn) wideBtn.hidden = false;
      const wideDlg = $("#wide-doc-dialog");
      if (wideDlg && wideDlg.open) {
        body.classList.remove("is-rich-doc");
        body.innerHTML = `<div class="empty-hint">正在宽屏弹窗中编辑该文档，关闭宽屏窗口后可在此继续。</div>`;
        renderWideReaderContent();
      } else {
        mountMarkdownEditor(body, { wideMode: false });
      }
      return;
    }

    const latest = d.latest_snapshot;
    restoreBtn.hidden = !latest || Boolean(g && g.archived);
    const mediaKind = d.media_kind || (isVideoFilePath(d.rel_path) ? "video" : isImageFilePath(d.rel_path) ? "image" : isAudioFilePath(d.rel_path) ? "audio" : /\.pdf$/i.test(d.rel_path || "") ? "pdf" : "text");
    const rawUrl = d.raw_url || rawFileUrlFor(d.rel_path, "group", g ? g.id : "");
    const sizeNote = d.size_bytes ? ` · ${formatByteSize(d.size_bytes)}` : "";
    if (wideBtn) wideBtn.hidden = !d.exists || mediaKind !== "text";
    if (latest) {
      restoreBtn.onclick = () => handleRestoreSnapshot(latest.id, d.rel_path);
    }

    if (STATE.fileViewerMode === "read") {
      if (!d.exists) {
        body.classList.remove("is-rich-doc");
        body.textContent = "（该文件已被删除，可点右上角「恢复修改前版本」找回）";
      } else if (mediaKind === "video" && rawUrl) {
        body.classList.remove("is-rich-doc");
        body.innerHTML = `
          <div class="viewer-media-wrap">
            <video controls playsinline width="720" height="405" preload="metadata" src="${esc(rawUrl)}"></video>
            <div class="inline-btns">
              <span class="mcard-meta">${esc(d.rel_path)}${esc(sizeNote)}</span>
              <a class="ghost-xs-btn" href="${esc(rawUrl)}" download>下载文件</a>
            </div>
          </div>`;
      } else if (mediaKind === "image" && rawUrl) {
        body.classList.remove("is-rich-doc");
        body.innerHTML = `
          <div class="viewer-media-wrap">
            <img src="${esc(rawUrl)}" alt="${esc(d.rel_path)}">
            <div class="inline-btns">
              <span class="mcard-meta">${esc(d.rel_path)}${esc(sizeNote)}</span>
              <a class="ghost-xs-btn" href="${esc(rawUrl)}" download>下载文件</a>
            </div>
          </div>`;
        $("img", body)?.addEventListener("click", () => openImageLightbox(rawUrl, d.rel_path));
      } else if (mediaKind === "audio" && rawUrl) {
        body.classList.remove("is-rich-doc");
        body.innerHTML = `
          <div class="viewer-media-wrap">
            <audio controls preload="metadata" src="${esc(rawUrl)}"></audio>
            <div class="inline-btns">
              <span class="mcard-meta">${esc(d.rel_path)}${esc(sizeNote)}</span>
              <a class="ghost-xs-btn" href="${esc(rawUrl)}" download>下载文件</a>
            </div>
          </div>`;
      } else if (mediaKind === "pdf" && rawUrl) {
        body.classList.remove("is-rich-doc");
        body.innerHTML = `
          <div class="viewer-media-wrap">
            <iframe src="${esc(rawUrl)}" sandbox="allow-downloads" referrerpolicy="no-referrer" title="${esc(d.rel_path)}"></iframe>
            <div class="inline-btns">
              <span class="mcard-meta">${esc(d.rel_path)}${esc(sizeNote)}</span>
              <a class="ghost-xs-btn" href="${esc(rawUrl)}" target="_blank" rel="noopener noreferrer">新窗口打开 / 下载</a>
            </div>
          </div>`;
      } else if (isMd) {
        body.classList.add("is-rich-doc");
        renderMarkdownDocument(d.content || "", d.rel_path, body, null);
      } else {
        body.classList.remove("is-rich-doc");
        renderCodeLinesView(d.content || "", d.rel_path, body);
      }
    } else if (STATE.fileViewerMode === "raw") {
      body.classList.remove("is-rich-doc");
      renderCodeLinesView(d.content || "", d.rel_path, body);
    } else {
      body.classList.remove("is-rich-doc");
      body.innerHTML = "";
      if (!latest || !latest.diff_text) {
        body.innerHTML = `<div class="empty-hint">该文件暂无修改对比记录，可切换到「${isMd ? "排版" : "阅读"}」查看全文。</div>`;
        return;
      }
      const meta = document.createElement("div");
      meta.className = "mcard-meta";
      meta.style.marginBottom = "8px";
      meta.textContent = `最近改动：${latest.member_name}（#${latest.msg_no} · ${latest.time_str}）`;
      body.appendChild(meta);

      latest.diff_text.split("\n").forEach((line) => {
        const div = document.createElement("div");
        let cls = "";
        if (line.startsWith("+++") || line.startsWith("---") || line.startsWith("@@")) cls = "hdr";
        else if (line.startsWith("+")) cls = "add";
        else if (line.startsWith("-")) cls = "del";
        div.className = `diff-line ${cls}`;
        div.textContent = line;
        body.appendChild(div);
      });
    }
    const wideDlg = $("#wide-doc-dialog");
    if (wideDlg && wideDlg.open) {
      renderWideReaderContent();
    }
  }

  async function handleRestoreSnapshot(snapshotId, relPath) {
    const g = currentGroup();
    if (!g) return;
    const res = await fetch(`/api/groups/${g.id}/file-restore`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ snapshot_id: snapshotId, force: false }),
    }).then((r) => r.json());

    if (res.needs_confirm) {
      const ans = await showInlineAction({
        title: "存在后续修改，是否继续恢复？",
        description: res.message,
        buttons: [
          { id: "cancel", label: "取消", cls: "ghost-sm-btn" },
          { id: "force", label: "确认覆盖并恢复", cls: "warn-sm-btn" },
        ],
      });
      if (ans.choice === "force") {
        await api(`/api/groups/${g.id}/file-restore`, {
          method: "POST",
          body: { snapshot_id: snapshotId, force: true },
        });
        toast(`已恢复 ${relPath} 到修改前版本`);
        await loadAndShowFile(relPath, "read");
      }
      return;
    }
    if (res.ok) {
      toast(`已恢复 ${relPath} 到修改前版本`);
      await loadAndShowFile(relPath, "read");
    }
  }

  function renderGroupExternalJobs() {
    const sec = $("#external-jobs-sec-box");
    const box = $("#external-jobs-list-box");
    const g = currentGroup();
    if (!sec || !box || !g) return;
    const jobs = (STATE.externalJobs || []).filter((j) => j.group_id === g.id);
    if (!jobs.length) {
      sec.hidden = true;
      return;
    }
    sec.hidden = false;
    const stLabelMap = {
      queued: "等待提交",
      submitting: "正在提交",
      running: "网页处理中",
      needs_user_action: "需你处理",
      completed: "已完成",
      failed: "未成功",
      cancelled: "已取消",
    };
    box.className = "form-stack";
    box.innerHTML = jobs
      .slice(0, 6)
      .map((j) => {
        const st = String(j.status || "queued");
        const pillCls =
          st === "completed"
            ? "is-done"
            : st === "needs_user_action"
              ? "is-warn"
              : st === "failed"
                ? "is-error"
                : ["queued", "submitting", "running"].includes(st)
                  ? "is-running"
                  : "is-muted";
        return `
          <div class="ext-job-mini-row" data-job-id="${esc(j.id)}">
            <div class="side-card-head-flex">
              <strong>${esc(j.title || j.tool_name)}</strong>
              <span class="ext-job-pill ${pillCls}">${esc(stLabelMap[st] || st)}</span>
            </div>
            <div class="mcard-meta">${esc(j.tool_name || j.tool_id)} · ${esc(j.progress_text || "")}</div>
            <div class="inline-btns" style="margin-top:4px">
              <button type="button" class="ghost-xs-btn js-mini-job-focus">切到网页</button>
              ${["queued", "submitting", "running", "needs_user_action"].includes(st) ? `<button type="button" class="ghost-xs-btn js-mini-job-refresh">刷新</button>` : ""}
              ${(j.output_files || []).length ? `<button type="button" class="secondary-xs-btn js-mini-job-file" data-rel-path="${esc(j.output_files[0])}">看成品</button>` : ""}
            </div>
          </div>
        `;
      })
      .join("");
    $$(".ext-job-mini-row", box).forEach((row) => {
      const jid = row.dataset.jobId || "";
      $(".js-mini-job-focus", row)?.addEventListener("click", async () => {
        const r = await api(`/api/external-tools/jobs/${encodeURIComponent(jid)}/focus`, { method: "POST", body: {} });
        toast(r?.ok === false ? r.error || "切换失败" : r?.note || "已切换到对应 Chrome 标签");
      });
      $(".js-mini-job-refresh", row)?.addEventListener("click", async () => {
        await api(`/api/external-tools/jobs/${encodeURIComponent(jid)}/refresh`, { method: "POST", body: {} });
        toast("已刷新外部任务最新进展");
      });
      $(".js-mini-job-file", row)?.addEventListener("click", (e) => {
        const rp = e.currentTarget.dataset.relPath || "";
        if (rp) {
          STATE.rightCollapsed = false;
          switchRightGroupTab("files");
          loadAndShowFile(rp, "read");
        }
      });
    });
  }

  function renderGroupPlanTab() {
    const g = currentGroup();
    if (!g) return;
    $("#side-goal-text").textContent = g.goal || "未设置主目标";
    renderGroupExternalJobs();

    const pmBox = $("#pm-board-box");
    if (pmBox) {
      const pb = g.pm_board || {};
      const hasPm = (g.members || []).some((m) => m.role_kind === "pm");
      const mainSum = pb.goal_progress || pb.summary || "";
      if (pb && (mainSum || pb.step_summary || (pb.done_items && pb.done_items.length))) {
        pmBox.className = "pm-board-box";
        pmBox.innerHTML = `
          <div><strong>目标与总进度：</strong>${esc(mainSum || "推进中")}</div>
          ${pb.step_summary ? `<div class="mcard-meta">步骤概况：${esc(pb.step_summary)}</div>` : ""}
          ${(pb.done_items || []).length ? `<div class="mcard-meta">已完成：${esc(pb.done_items.join("；"))}</div>` : ""}
          ${(pb.doing_items || []).length ? `<div class="mcard-meta">进行中：${esc(pb.doing_items.join("；"))}</div>` : ""}
          ${pb.risks ? `<div class="mcard-meta">风险与偏差检查：${esc(pb.risks)}</div>` : ""}
          ${(pb.blockers || []).length ? `<div class="mcard-meta" style="color:var(--warn-fg)">卡点提醒：${esc(pb.blockers.join("；"))}</div>` : ""}
          ${pb.needs_user ? `<div class="mcard-meta">等你拍板：${esc(pb.needs_user)}</div>` : ""}
          ${pb.next_focus ? `<div class="mcard-meta">下一步重点：${esc(pb.next_focus)}</div>` : ""}
          <div class="agent-meta-muted">整理人：${esc(pb.updated_by || "项目经理")}${pb.ref_msg_no ? `（依据 #${pb.ref_msg_no}）` : ""} · ${esc(pb.updated_at || "")}</div>
        `;
      } else {
        pmBox.className = "pm-board-box muted-note";
        pmBox.textContent = hasPm
          ? "组内项目经理将在成员完成任务后自动更新进展摘要，你也可点右上角「立即刷新摘要」。"
          : "当前未设置独立「项目经理」角色，点右上角「立即刷新摘要」可由群主即时汇总进展。";
      }
    }

    // Consensus items CRUD (U-16)
    const cBox = $("#consensus-list-box");
    cBox.innerHTML = "";
    const consensus = g.consensus || [];
    if (consensus.length === 0) {
      cBox.innerHTML = `<div class="empty-hint">暂无本组共识条目</div>`;
    } else {
      consensus.forEach((txt, idx) => {
        const row = document.createElement("div");
        row.className = "consensus-row";
        row.innerHTML = `
          <div style="display:flex;justify-content:space-between;gap:8px;align-items:flex-start">
            <span>• ${esc(txt)}</span>
            ${
              g.archived
                ? ""
                : `<span class="inline-btns">
                    <button type="button" class="ghost-xs-btn c-edit">改</button>
                    <button type="button" class="ghost-xs-btn c-del">删</button>
                  </span>`
            }
          </div>
        `;
        const eb = $(".c-edit", row);
        const db = $(".c-del", row);
        if (eb) {
          eb.addEventListener("click", async () => {
            const ans = await showInlineAction({
              title: "修改本组共识",
              inputPlaceholder: "输入修改后的共识内容",
              inputValue: txt,
            });
            if (ans.choice === "ok" && ans.value) {
              const next = [...consensus];
              next[idx] = ans.value;
              await api(`/api/groups/${g.id}`, {
                method: "PATCH",
                body: { consensus: next, _change_note: `你修改了第 ${idx + 1} 条本组共识` },
              });
            }
          });
        }
        if (db) {
          db.addEventListener("click", async () => {
            const next = consensus.filter((_, i) => i !== idx);
            await api(`/api/groups/${g.id}`, {
              method: "PATCH",
              body: { consensus: next, _change_note: `你删除了一条本组共识` },
            });
          });
        }
        cBox.appendChild(row);
      });
    }

    const isArch = Boolean(g.archived);
    if ($("#btn-refresh-pm-board")) $("#btn-refresh-pm-board").disabled = isArch;
    if ($("#btn-add-consensus")) $("#btn-add-consensus").disabled = isArch;
    if ($("#btn-add-plan-step")) $("#btn-add-plan-step").disabled = isArch;
    if (isArch) {
      $("#consensus-editor-row").hidden = true;
      $("#plan-step-editor").hidden = true;
    }

    // Plan steps CRUD & status toggle (Phase 2: 3-Level Shared Plan + Unassigned Backlog + Legacy Fallback)
    const pBox = $("#plan-steps-list");
    pBox.innerHTML = "";
    const plan = g.plan || [];
    const planTree = Array.isArray(g.plan_tree) ? g.plan_tree : [];
    const planBacklog = Array.isArray(g.plan_backlog) ? g.plan_backlog : [];
    const planSumm = g.plan_summary || { total: plan.length, done: plan.filter((s) => s.status === "done").length, backlog_count: planBacklog.length };

    const sideProgEl = $("#plan-side-prog-pill");
    if (sideProgEl) {
      sideProgEl.textContent = planSumm.total > 0 ? `${planSumm.done}/${planSumm.total}` : "";
    }
    const sideBlEl = $("#plan-side-backlog-cnt");
    if (sideBlEl) {
      sideBlEl.textContent = `(${planSumm.backlog_count || 0})`;
    }
    if ($("#inp-quick-backlog")) $("#inp-quick-backlog").disabled = isArch;
    if ($("#btn-quick-backlog-add")) $("#btn-quick-backlog-add").disabled = isArch;

    const ownerSel = $("#sel-step-owner");
    ownerSel.innerHTML = (g.members || [])
      .map((m) => `<option value="${esc(m.name)}">@${esc(m.name)}（${esc(m.role_title || "成员")} · ${esc(formatModelShortLabel(m.model))}）</option>`)
      .join("");
    const drafterSel = $("#sel-step-drafter");
    if (drafterSel) {
      const prevVal = drafterSel.value;
      const sortedM = [...(g.members || [])].sort((a, b) => (b.is_owner ? 1 : 0) - (a.is_owner ? 1 : 0));
      drafterSel.innerHTML = sortedM
        .map(
          (m) =>
            `<option value="${esc(m.id)}">${m.is_owner ? "群主 · " : "@"}${esc(m.name)}（${esc(formatModelShortLabel(m.model))}）</option>`
        )
        .join("");
      if (prevVal && sortedM.some((m) => m.id === prevVal)) drafterSel.value = prevVal;
    }
    const afterSel = $("#sel-step-after");
    if (afterSel) {
      afterSel.innerHTML =
        `<option value="-1">追加在末尾</option>` +
        plan.map((s, idx) => `<option value="${idx}">插在第 ${idx + 1} 步「${esc((s.title || "").slice(0, 14))}」后</option>`).join("");
    }

    const sideFilter = STATE.planSideFilter || "active";
    $$("[data-plan-side-filter]").forEach((b) => b.classList.toggle("active", b.dataset.planSideFilter === sideFilter));

    const impLabelMap = { critical: "核心必做", high: "重要", normal: "常规", low: "可缓做" };
    const stLabelMap = {
      backlog: "待分配",
      todo: "待开始",
      doing: "进行中",
      waiting_quota: "等待额度恢复",
      blocked: "阻塞中",
      review: "待核对",
      done: "已完成",
      deferred: "已暂缓",
    };

    if (sideFilter === "backlog") {
      if (planBacklog.length === 0) {
        pBox.innerHTML = `<div class="empty-hint">待分配需求池目前为空，可在下方随时记下新想法。</div>`;
      } else {
        planBacklog.forEach((b) => {
          const row = document.createElement("div");
          row.className = "plan-side-compact-row is-backlog";
          const tipLines = [
            b.title,
            `重要度：${impLabelMap[b.importance] || "常规"} · 提出人：${b.created_by_name || "我"}`,
            b.description ? `说明：${b.description}` : "",
          ].filter(Boolean);
          row.setAttribute("data-tip", tipLines.join("\n"));
          row.setAttribute("data-tip-delay", "550");
          row.setAttribute("data-tip-side", "left");
          row.innerHTML = `
            <span class="plan-side-dot is-backlog" aria-hidden="true"></span>
            <span class="plan-side-title">${esc(b.title)}</span>
            ${b.importance === "critical" || b.importance === "high" ? `<span class="plan-imp-pill is-${esc(b.importance)}">${esc(impLabelMap[b.importance])}</span>` : ""}
            ${isArch ? "" : `<button type="button" class="ghost-xs-btn st-promote" style="padding:1px 6px;font-size:0.7rem">转入</button>`}
          `;
          row.addEventListener("click", (ev) => {
            if (ev.target.closest("button")) return;
            openWidePlanModal({ view: "backlog", focusItemId: b.id });
          });
          $(".st-promote", row)?.addEventListener("click", async () => {
            const firstMember = (g.members || []).find((m) => !m.is_owner) || (g.members || [])[0];
            await api(`/api/groups/${g.id}/plan/items/${encodeURIComponent(b.id)}/promote`, {
              method: "POST",
              body: { assignee_name: firstMember ? firstMember.name : "" },
            });
            toast(`已将「${b.title}」转入正式计划`);
          });
          pBox.appendChild(row);
        });
      }
    } else if (planTree.length > 0) {
      let shownThemes = 0;
      planTree.forEach((th) => {
        const l2All = Array.isArray(th.children) && th.children.length ? th.children : [th];
        const l2Visible =
          sideFilter === "active"
            ? l2All.filter((t) => t.status !== "done" && t.status !== "deferred")
            : l2All;
        if (sideFilter === "active" && l2Visible.length === 0) return;
        shownThemes += 1;
        const det = document.createElement("details");
        det.className = "plan-side-theme";
        const allDone = th.progress_total > 0 && th.progress_done >= th.progress_total;
        if (!allDone) det.open = true;
        det.innerHTML = `
          <summary title="${esc(th.title)}">
            <span class="plan-side-theme-title"><span class="plan-chev" aria-hidden="true">▸</span>${esc(th.title)}</span>
            <span class="mcard-meta">${th.progress_done || 0}/${th.progress_total || l2All.length}</span>
          </summary>
          <div class="plan-side-tasks"></div>
        `;
        const tBox = $(".plan-side-tasks", det);
        l2Visible.forEach((t) => {
          const row = document.createElement("div");
          row.className = "plan-side-compact-row";
          const l3List = Array.isArray(t.children) ? t.children : [];
          const l3Cnt = l3List.length;
          const isSideSubOpen = l3Cnt > 0 && STATE.sideExpandedSubIds.has(t.id);
          const stKey = t.status || "todo";
          const unmetDeps = Array.isArray(t.unmet_dependencies) ? t.unmet_dependencies : [];
          const tipLines = [
            t.title,
            `状态：${stLabelMap[stKey] || stKey} · 重要度：${impLabelMap[t.importance] || "常规"}`,
            `制定：${t.created_by_name || "群主"} → 执行：${t.assignee_name || "未指派"}${l3Cnt ? ` · ${l3Cnt} 项细节` : ""}`,
            unmetDeps.length ? `等待前置：${unmetDeps.map((d) => d.title).join("、")}` : "",
            t.criteria ? `验收：${t.criteria}` : "",
          ].filter(Boolean);
          row.setAttribute("data-tip", tipLines.join("\n"));
          row.setAttribute("data-tip-delay", "550");
          row.setAttribute("data-tip-side", "left");
          row.innerHTML = `
            ${l3Cnt > 0 ? `<button type="button" class="plan-side-sub-toggle st-sub-toggle" aria-expanded="${isSideSubOpen}" title="${isSideSubOpen ? "收起三级细节" : `展开 ${l3Cnt} 项三级细节`}">${isSideSubOpen ? "▾" : "▸"}</button>` : ""}
            <button type="button" class="plan-side-st-dot is-${esc(stKey)} st-cycle" aria-label="切换任务状态" title="点击切换状态（当前：${esc(stLabelMap[stKey] || stKey)}）" ${isArch ? "disabled" : ""}></button>
            <span class="plan-side-title${stKey === "done" ? " is-done" : ""}">${esc(t.title)}</span>
            ${unmetDeps.length ? `<span class="plan-side-dep-dot" title="等待前置任务完成">⏳</span>` : ""}
            ${t.pending_change ? `<span class="plan-side-dep-dot" title="有待审计划变更">!</span>` : ""}
            ${t.assignee_name ? `<span class="plan-side-who">${esc(t.assignee_name)}</span>` : ""}
            ${t.importance === "critical" || t.importance === "high" ? `<span class="plan-side-imp-dot is-${esc(t.importance)}" title="${esc(impLabelMap[t.importance])}"></span>` : ""}
          `;
          $(".st-sub-toggle", row)?.addEventListener("click", (ev) => {
            ev.stopPropagation();
            if (STATE.sideExpandedSubIds.has(t.id)) STATE.sideExpandedSubIds.delete(t.id);
            else STATE.sideExpandedSubIds.add(t.id);
            renderGroupPlanTab();
          });
          $(".st-cycle", row)?.addEventListener("click", async (ev) => {
            ev.stopPropagation();
            const order = ["todo", "doing", "done"];
            const nextSt = order[(order.indexOf(stKey) + 1) % order.length];
            await api(`/api/groups/${g.id}/plan/items/${encodeURIComponent(t.id)}`, {
              method: "PATCH",
              body: { status: nextSt, reason: "用户在右侧栏切换任务状态" },
            });
          });
          row.addEventListener("click", (ev) => {
            if (ev.target.closest("button")) return;
            openWidePlanModal({ view: "tree", focusItemId: t.id });
          });
          tBox.appendChild(row);
          if (isSideSubOpen) {
            const subWrap = document.createElement("div");
            subWrap.className = "plan-side-l3-list";
            l3List.forEach((sub) => {
              const subSt = sub.status || "todo";
              const sRow = document.createElement("div");
              sRow.className = "plan-side-l3-row";
              sRow.setAttribute("data-tip", `${sub.title}\n状态：${stLabelMap[subSt] || subSt}${sub.assignee_name ? ` · 执行：${sub.assignee_name}` : ""}`);
              sRow.setAttribute("data-tip-delay", "550");
              sRow.setAttribute("data-tip-side", "left");
              sRow.innerHTML = `
                <button type="button" class="plan-side-st-dot is-${esc(subSt)} st-sub-cycle" ${isArch ? "disabled" : ""} aria-label="切换细节状态"></button>
                <span class="plan-side-title${subSt === "done" ? " is-done" : ""}">${esc(sub.title)}</span>
              `;
              $(".st-sub-cycle", sRow)?.addEventListener("click", async (ev) => {
                ev.stopPropagation();
                const order = ["todo", "doing", "done"];
                const nextSt = order[(order.indexOf(subSt) + 1) % order.length];
                await api(`/api/groups/${g.id}/plan/items/${encodeURIComponent(sub.id)}`, {
                  method: "PATCH",
                  body: { status: nextSt, reason: "用户在右侧栏切换三级细节状态" },
                });
              });
              sRow.addEventListener("click", (ev) => {
                if (ev.target.closest("button")) return;
                WIDE_PLAN_STATE.expandedSubIds.add(t.id);
                openWidePlanModal({ view: "tree", focusItemId: sub.id });
              });
              subWrap.appendChild(sRow);
            });
            tBox.appendChild(subWrap);
          }
        });
        pBox.appendChild(det);
      });
      if (shownThemes === 0) {
        pBox.innerHTML = `<div class="empty-hint">当前所有任务均已完成，切换「全部」或点「展开完整计划」查看历史。</div>`;
      }
    } else if (plan.length === 0) {
      pBox.innerHTML = `<div class="empty-hint">暂无正式计划：可在群里让群主起草首版计划，或点「展开完整计划」新建主题，也可以直接在下方往需求池记想法。</div>`;
    } else {
      plan.forEach((s, idx) => {
        const card = document.createElement("div");
        card.className = "plan-step-card";
        const stLabel = s.status === "done" ? "已完成" : s.status === "doing" ? "进行中" : "待开始";
        card.innerHTML = `
          <div class="mcard-top">
            <button type="button" class="step-status-badge ${esc(s.status || "todo")} st-cycle" ${g.archived ? "disabled" : ""}>${stLabel}</button>
            <span class="agent-meta-muted">负责人：@${esc(s.owner || "未指定")}</span>
            ${
              g.archived
                ? ""
                : `<span class="inline-btns">
                    <button type="button" class="ghost-xs-btn st-edit">编辑</button>
                    <button type="button" class="ghost-xs-btn st-del">删除</button>
                  </span>`
            }
          </div>
          <div style="font-weight:600;margin-top:4px">${idx + 1}. ${esc(s.title)}</div>
          <div class="mcard-meta" style="margin-top:3px">${renderOutlineHtml(s.criteria || "按要求完成并附依据")}${s.evidence ? `<div style="margin-top:3px">完成依据：<button type="button" class="link-xs-btn ev-jump">${esc(s.evidence)}</button></div>` : ""}</div>
        `;
        $(".st-cycle", card).addEventListener("click", async () => {
          const order = ["todo", "doing", "done"];
          const nextSt = order[(order.indexOf(s.status || "todo") + 1) % order.length];
          const nextPlan = plan.map((it, i) => (i === idx ? { ...it, status: nextSt, evidence: nextSt === "done" ? it.evidence || "用户手动标为完成" : it.evidence } : it));
          await api(`/api/groups/${g.id}`, {
            method: "PATCH",
            body: { plan: nextPlan, _change_note: `你将第 ${idx + 1} 步「${s.title}」状态改为「${nextSt === "done" ? "已完成" : nextSt === "doing" ? "进行中" : "待开始"}」` },
          });
        });
        const ej = $(".ev-jump", card);
        if (ej && s.evidence) {
          const mNo = (s.evidence.match(/#(\d+)/) || [])[1];
          if (mNo) ej.addEventListener("click", () => scrollToMessageNo(Number(mNo)));
        }
        const eb = $(".st-edit", card);
        if (eb) {
          eb.addEventListener("click", () => {
            $("#inp-step-edit-idx").value = String(idx);
            $("#inp-step-title").value = s.title || "";
            $("#sel-step-owner").value = s.owner || "";
            $("#inp-step-criteria").value = s.criteria || "";
            $("#plan-step-editor").hidden = false;
          });
        }
        const db = $(".st-del", card);
        if (db) {
          db.addEventListener("click", async () => {
            const nextPlan = plan.filter((_, i) => i !== idx);
            await api(`/api/groups/${g.id}`, {
              method: "PATCH",
              body: { plan: nextPlan, _change_note: `你删除了规划步骤「${s.title}」` },
            });
          });
        }
        pBox.appendChild(card);
      });
    }
    window.UniTableWorkbench?.renderGroupPlanEnhancements();
  }

  // ==================== Phase 2: Wide-Screen Notion-Style Plan Table & Dependency Graph ====================
  const WIDE_PLAN_STATE = {
    view: "tree",
    impFilter: "all",
    hideDone: false,
    selectedItemId: "",
    revisions: [],
    collapsedThemeIds: new Set(),
    expandedSubIds: new Set(),
    inlineInsert: null, // { bucket: "plan"|"backlog", parentId: "", afterItemId: "", depth: 1|2|3 }
    editingTitleId: "",
  };

  async function openWidePlanModal(opts = {}) {
    const g = currentGroup();
    if (!g) return;
    if (opts.view) WIDE_PLAN_STATE.view = opts.view;
    if (opts.focusItemId !== undefined) WIDE_PLAN_STATE.selectedItemId = opts.focusItemId;
    WIDE_PLAN_STATE.inlineInsert = null;
    WIDE_PLAN_STATE.editingTitleId = "";
    try {
      const r = await api(`/api/groups/${g.id}/plan`);
      if (r && r.ok) {
        if (r.group) {
          const gi = STATE.groups.findIndex((x) => x.id === g.id);
          if (gi >= 0) STATE.groups[gi] = r.group;
        }
        WIDE_PLAN_STATE.revisions = Array.isArray(r.revisions) ? r.revisions : [];
      }
    } catch (_e) {}
    renderWidePlanModal();
    openModal("wide-plan-dialog");
  }

  async function refreshWidePlanData() {
    const g = currentGroup();
    if (!g) return;
    try {
      const r = await api(`/api/groups/${g.id}/plan`);
      if (r && r.ok) {
        if (r.group) {
          const gi = STATE.groups.findIndex((x) => x.id === g.id);
          if (gi >= 0) STATE.groups[gi] = r.group;
        }
        WIDE_PLAN_STATE.revisions = Array.isArray(r.revisions) ? r.revisions : [];
      }
    } catch (_e) {}
    renderGroupPlanTab();
    renderWidePlanModal();
  }

  function renderWidePlanModal() {
    const g = currentGroup();
    const main = $("#wide-plan-main");
    const detail = $("#wide-plan-detail");
    if (!g || !main || !detail) return;

    const isArch = Boolean(g.archived);
    const items = Array.isArray(g.plan_items) ? g.plan_items : [];
    const themes = Array.isArray(g.plan_tree) ? g.plan_tree : [];
    const backlog = Array.isArray(g.plan_backlog) ? g.plan_backlog : [];
    const depGraph = g.plan_dependency_graph || { layers: [], edges: [] };
    const summ = g.plan_summary || { total: 0, done: 0, backlog_count: backlog.length };
    const members = g.members || [];

    const impLabelMap = { critical: "核心必做", high: "重要", normal: "常规", low: "可缓做" };
    const stLabelMap = {
      backlog: "待分配",
      todo: "待开始",
      doing: "进行中",
      waiting_quota: "等待额度恢复",
      blocked: "阻塞中",
      review: "待核对",
      done: "已完成",
      deferred: "已暂缓",
    };

    $("#wide-plan-title").textContent = `${g.name} · 项目任务计划`;
    $("#wide-plan-prog-badge").textContent = `已完成 ${summ.done || 0}/${summ.total || 0}`;
    $("#wplan-backlog-badge").textContent = `(${summ.backlog_count || 0})`;
    $$("[data-wplan-view]").forEach((b) => b.classList.toggle("active", b.dataset.wplanView === WIDE_PLAN_STATE.view));
    if ($("#btn-wplan-new-theme")) $("#btn-wplan-new-theme").disabled = isArch;
    const toggleAllBtn = $("#btn-wplan-toggle-collapse");
    if (toggleAllBtn) {
      toggleAllBtn.hidden = WIDE_PLAN_STATE.view !== "tree" || themes.length === 0;
      const allCollapsed = themes.length > 0 && themes.every((th) => WIDE_PLAN_STATE.collapsedThemeIds.has(th.id));
      toggleAllBtn.textContent = allCollapsed ? "全部展开" : "全部收起";
    }

    const matchesFilter = (it) => {
      if (WIDE_PLAN_STATE.impFilter !== "all" && (it.importance || "normal") !== WIDE_PLAN_STATE.impFilter) return false;
      if (WIDE_PLAN_STATE.hideDone && (it.status === "done" || it.status === "deferred")) return false;
      return true;
    };

    const buildInlineBlankRow = (spec) => {
      const box = document.createElement("div");
      const d = spec.bucket === "backlog" ? 0 : spec.depth || 2;
      box.className = `notion-inline-new-row is-depth-${d}`;
      const ph =
        spec.bucket === "backlog"
          ? "输入新的需求池想法，回车保存（Shift+回车连续新建，Esc 取消）…"
          : d === 1
            ? "输入新的一级主题名称，回车保存…"
            : d === 3
              ? "输入三级关键细节，回车保存（Shift+回车连续新建）…"
              : "输入新任务标题，回车保存（Shift+回车连续新建，Esc 取消）…";
      box.innerHTML = `
        <span class="notion-plus-spacer" aria-hidden="true"></span>
        <span class="plan-tier-badge ${spec.bucket === "backlog" ? "is-backlog" : d === 1 ? "is-l1" : d === 3 ? "is-l3" : "is-l2"}">${spec.bucket === "backlog" ? "需求池" : d === 1 ? "主题" : d === 3 ? "细节" : "任务"}</span>
        <input type="text" class="notion-inline-input" placeholder="${esc(ph)}">
        <select class="notion-inline-sel wp-in-imp" aria-label="重要度">
          <option value="critical">核心必做</option>
          <option value="high" ${d === 1 ? "selected" : ""}>重要</option>
          <option value="normal" ${d !== 1 ? "selected" : ""}>常规</option>
          <option value="low">可缓做</option>
        </select>
        ${
          spec.bucket !== "backlog"
            ? `<select class="notion-inline-sel wp-in-ass" aria-label="执行人">
                 <option value="">未指派</option>
                 ${members.map((m) => `<option value="${esc(m.name)}" ${spec.defaultAssignee === m.name ? "selected" : ""}>@${esc(m.name)}</option>`).join("")}
               </select>`
            : ""
        }
        <button type="button" class="primary-xs-btn wp-in-ok">保存</button>
        <button type="button" class="ghost-xs-btn wp-in-cancel">取消</button>
      `;
      const inp = $(".notion-inline-input", box);
      const saveRow = async (continueNext) => {
        const title = (inp.value || "").trim();
        if (!title) {
          WIDE_PLAN_STATE.inlineInsert = null;
          renderWidePlanModal();
          return;
        }
        inp.disabled = true;
        try {
          const r = await api(`/api/groups/${g.id}/plan/items`, {
            method: "POST",
            body: {
              bucket: spec.bucket || "plan",
              parent_id: spec.parentId || "",
              insert_after_item_id: spec.afterItemId || "",
              title,
              importance: $(".wp-in-imp", box).value,
              assignee_name: $(".wp-in-ass", box)?.value || "",
            },
          });
          if (r && r.ok && r.item) {
            WIDE_PLAN_STATE.selectedItemId = r.item.id;
            WIDE_PLAN_STATE.inlineInsert = continueNext
              ? { ...spec, afterItemId: r.item.id }
              : null;
            await refreshWidePlanData();
          }
        } catch (err) {
          toast(err.message || "新建计划项失败");
          inp.disabled = false;
          inp.focus();
        }
      };
      $(".wp-in-ok", box).addEventListener("click", () => saveRow(false));
      $(".wp-in-cancel", box).addEventListener("click", () => {
        WIDE_PLAN_STATE.inlineInsert = null;
        renderWidePlanModal();
      });
      inp.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" && !ev.isComposing) {
          ev.preventDefault();
          saveRow(Boolean(ev.shiftKey));
        } else if (ev.key === "Escape") {
          ev.preventDefault();
          WIDE_PLAN_STATE.inlineInsert = null;
          renderWidePlanModal();
        }
      });
      requestAnimationFrame(() => inp.focus());
      return box;
    };

    const startInlineTitleEdit = (itemObj, hostSpan) => {
      if (isArch || !itemObj) return;
      WIDE_PLAN_STATE.editingTitleId = itemObj.id;
      const inp = document.createElement("input");
      inp.type = "text";
      inp.className = "notion-title-edit-inp";
      inp.value = itemObj.title || "";
      hostSpan.replaceWith(inp);
      inp.focus();
      inp.select();
      let done = false;
      const commit = async (save) => {
        if (done) return;
        done = true;
        WIDE_PLAN_STATE.editingTitleId = "";
        const nextTitle = (inp.value || "").trim();
        if (save && nextTitle && nextTitle !== itemObj.title) {
          await api(`/api/groups/${g.id}/plan/items/${encodeURIComponent(itemObj.id)}`, {
            method: "PATCH",
            body: { title: nextTitle, reason: "用户在计划表中行内修改标题" },
          });
          await refreshWidePlanData();
        } else {
          renderWidePlanModal();
        }
      };
      inp.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" && !ev.isComposing) {
          ev.preventDefault();
          commit(true);
        } else if (ev.key === "Escape") {
          ev.preventDefault();
          commit(false);
        }
      });
      inp.addEventListener("blur", () => commit(true));
    };

    main.innerHTML = "";

    // View 2: Dependency Topological Flow Graph (Pure HTML + SVG, zero calendar assumptions!)
    if (WIDE_PLAN_STATE.view === "deps") {
      const layers = Array.isArray(depGraph.layers) ? depGraph.layers : [];
      const edges = Array.isArray(depGraph.edges) ? depGraph.edges : [];
      if (layers.length === 0) {
        main.innerHTML = `<div class="empty-hint">暂无任务节点。请先在「正式计划」里创建任务，再在右侧详情勾选前置依赖，系统将自动生成依赖流图。</div>`;
      } else {
        const hintBar = document.createElement("div");
        hintBar.className = "mcard-meta";
        hintBar.style.padding = "0 2px";
        hintBar.textContent =
          edges.length > 0
            ? `横向按依赖批次排列（同一列可并行派发），共 ${edges.length} 条前置依赖连线；点击任意卡片可在右侧勾选或调整前置依赖。`
            : "当前尚未设置任务之间的前置依赖（所有任务处于第 1 批可并行开工）；点击右侧任意卡片勾选「前置依赖任务」即可连线。";
        main.appendChild(hintBar);

        const canvas = document.createElement("div");
        canvas.className = "dep-graph-canvas";
        const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        svg.setAttribute("class", "dep-graph-svg");
        canvas.appendChild(svg);

        const colsWrap = document.createElement("div");
        colsWrap.className = "dep-graph-cols";
        const nodeEls = new Map();

        layers.forEach((nodes, wIdx) => {
          const col = document.createElement("div");
          col.className = "dep-wave-col";
          const waveLbl = wIdx === 0 ? "第 1 批 · 可直接开工" : `第 ${wIdx + 1} 批 · 等前置完成`;
          col.innerHTML = `<div class="dep-wave-head"><strong>${esc(waveLbl)}</strong><span class="mcard-meta">${nodes.length} 项</span></div><div class="dep-wave-nodes"></div>`;
          const nBox = $(".dep-wave-nodes", col);
          nodes.forEach((nd) => {
            const card = document.createElement("div");
            card.className = `dep-node-card is-st-${esc(nd.status || "todo")}${WIDE_PLAN_STATE.selectedItemId === nd.id ? " is-selected" : ""}`;
            card.dataset.nodeId = nd.id;
            card.innerHTML = `
              <div class="dep-node-top">
                <span class="plan-side-st-dot is-${esc(nd.status || "todo")}"></span>
                <span class="dep-node-title" title="${esc(nd.title)}">${esc(nd.title)}</span>
              </div>
              <div class="dep-node-meta">
                <span>${esc(nd.assignee_name || "未指派")}</span>
                <span class="plan-imp-pill is-${esc(nd.importance || "normal")}">${esc(impLabelMap[nd.importance] || "常规")}</span>
                ${nd.status === "done" ? `<span class="sw-quota-pill is-ok">已完成</span>` : nd.is_ready ? `<span class="sw-quota-pill is-ok">就绪</span>` : `<span class="sw-quota-pill is-warn">等 ${nd.unmet_count} 项</span>`}
              </div>
            `;
            card.addEventListener("click", () => {
              WIDE_PLAN_STATE.selectedItemId = nd.id;
              renderWidePlanModal();
            });
            nodeEls.set(nd.id, card);
            nBox.appendChild(card);
          });
          colsWrap.appendChild(col);
        });

        canvas.appendChild(colsWrap);
        main.appendChild(canvas);

        // Draw crisp SVG bezier connectors after layout settles
        requestAnimationFrame(() => {
          const cRect = canvas.getBoundingClientRect();
          if (!cRect.width || !cRect.height) return;
          svg.setAttribute("width", String(Math.ceil(canvas.scrollWidth)));
          svg.setAttribute("height", String(Math.ceil(canvas.scrollHeight)));
          svg.innerHTML = `<defs><marker id="dep-arrow-ok" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="var(--ok)"/></marker><marker id="dep-arrow-wait" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="var(--border-control)"/></marker></defs>`;
          edges.forEach((ed) => {
            const fromEl = nodeEls.get(ed.from_id);
            const toEl = nodeEls.get(ed.to_id);
            if (!fromEl || !toEl) return;
            const fR = fromEl.getBoundingClientRect();
            const tR = toEl.getBoundingClientRect();
            const x1 = fR.right - cRect.left + canvas.scrollLeft;
            const y1 = fR.top + fR.height / 2 - cRect.top + canvas.scrollTop;
            const x2 = tR.left - cRect.left + canvas.scrollLeft;
            const y2 = tR.top + tR.height / 2 - cRect.top + canvas.scrollTop;
            const dx = Math.max(26, Math.abs(x2 - x1) * 0.45);
            const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
            path.setAttribute("d", `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`);
            path.setAttribute("class", `dep-edge-path ${ed.satisfied ? "is-ok" : "is-wait"}`);
            path.setAttribute("marker-end", ed.satisfied ? "url(#dep-arrow-ok)" : "url(#dep-arrow-wait)");
            svg.appendChild(path);
          });
        });
      }
    } else if (WIDE_PLAN_STATE.view === "backlog") {
      if (!isArch) {
        const addBar = document.createElement("div");
        addBar.className = "notion-backlog-quick-bar";
        addBar.innerHTML = `
          <input type="text" class="notion-inline-input wp-bl-title" placeholder="+ 输入突然想到的新需求或以后再做的事项，回车直接入池…">
          <select class="notion-inline-sel wp-bl-imp" aria-label="建议重要度">
            <option value="critical">核心必做</option>
            <option value="high">重要</option>
            <option value="normal" selected>常规</option>
            <option value="low">可缓做</option>
          </select>
          <button type="button" class="primary-xs-btn wp-bl-add">入池</button>
        `;
        const doBlAdd = async () => {
          const inp = $(".wp-bl-title", addBar);
          const title = (inp.value || "").trim();
          if (!title) return;
          await api(`/api/groups/${g.id}/plan/items`, {
            method: "POST",
            body: { bucket: "backlog", title, importance: $(".wp-bl-imp", addBar).value },
          });
          await refreshWidePlanData();
          toast("已记入待分配需求池");
        };
        $(".wp-bl-add", addBar).addEventListener("click", doBlAdd);
        $(".wp-bl-title", addBar).addEventListener("keydown", (ev) => {
          if (ev.key === "Enter" && !ev.isComposing) {
            ev.preventDefault();
            doBlAdd();
          }
        });
        main.appendChild(addBar);
      }
      const visBl = backlog.filter(matchesFilter);
      if (visBl.length === 0) {
        main.insertAdjacentHTML("beforeend", `<div class="empty-hint">待分配需求池里暂无条目。你在群聊或这里随时记下的点子都会集中存放在此处，所有成员均可按需查阅。</div>`);
      } else {
        visBl.forEach((b) => {
          const card = document.createElement("div");
          card.className = `notion-row-shell wplan-backlog-card${WIDE_PLAN_STATE.selectedItemId === b.id ? " is-selected" : ""}`;
          card.innerHTML = `
            <div class="notion-row-main">
              ${isArch ? `<span class="notion-plus-spacer"></span>` : `<button type="button" class="notion-row-plus wp-bl-insert-below" title="在下方插入空白需求池条目" aria-label="在下方新建">+</button>`}
              <span class="plan-imp-pill is-${esc(b.importance || "normal")}">${esc(impLabelMap[b.importance] || "常规")}</span>
              <span class="notion-row-title wp-bl-title-txt" title="点击行内编辑标题">${esc(b.title)}</span>
              <span class="mcard-meta" style="white-space:nowrap">${esc(b.created_by_name || "我")}${b.source_msg_no ? ` · #${b.source_msg_no}` : ""}</span>
              ${
                isArch
                  ? ""
                  : `<div class="inline-btns" style="gap:4px">
                       <select class="notion-inline-sel wp-pr-theme" aria-label="选择归属主题">
                         <option value="">默认主题</option>
                         ${themes.map((th) => `<option value="${esc(th.id)}">${esc(th.title)}</option>`).join("")}
                       </select>
                       <select class="notion-inline-sel wp-pr-ass" aria-label="选择执行人">
                         <option value="">暂不指派</option>
                         ${members.map((m) => `<option value="${esc(m.name)}">@${esc(m.name)}</option>`).join("")}
                       </select>
                       <button type="button" class="primary-xs-btn wp-pr-go">转入计划</button>
                       <button type="button" class="ghost-xs-btn wp-pr-del">移除</button>
                     </div>`
              }
            </div>
            ${b.description ? `<div class="mcard-meta" style="padding-left:26px">${esc(b.description)}</div>` : ""}
          `;
          card.addEventListener("click", (ev) => {
            if (ev.target.closest("button,select,input")) return;
            WIDE_PLAN_STATE.selectedItemId = b.id;
            renderWidePlanModal();
          });
          $(".wp-bl-title-txt", card)?.addEventListener("dblclick", (ev) => {
            ev.stopPropagation();
            startInlineTitleEdit(b, ev.currentTarget);
          });
          $(".wp-bl-insert-below", card)?.addEventListener("click", (ev) => {
            ev.stopPropagation();
            WIDE_PLAN_STATE.inlineInsert = { bucket: "backlog", parentId: "", afterItemId: b.id, depth: 1 };
            renderWidePlanModal();
          });
          $(".wp-pr-go", card)?.addEventListener("click", async () => {
            await api(`/api/groups/${g.id}/plan/items/${encodeURIComponent(b.id)}/promote`, {
              method: "POST",
              body: {
                parent_id: $(".wp-pr-theme", card).value,
                assignee_name: $(".wp-pr-ass", card).value,
              },
            });
            WIDE_PLAN_STATE.view = "tree";
            WIDE_PLAN_STATE.selectedItemId = b.id;
            await refreshWidePlanData();
            toast(`已将「${b.title}」转入正式计划`);
          });
          $(".wp-pr-del", card)?.addEventListener("click", async () => {
            await api(`/api/groups/${g.id}/plan/items/${encodeURIComponent(b.id)}`, { method: "DELETE" });
            if (WIDE_PLAN_STATE.selectedItemId === b.id) WIDE_PLAN_STATE.selectedItemId = "";
            await refreshWidePlanData();
          });
          main.appendChild(card);

          if (WIDE_PLAN_STATE.inlineInsert && WIDE_PLAN_STATE.inlineInsert.bucket === "backlog" && WIDE_PLAN_STATE.inlineInsert.afterItemId === b.id) {
            main.appendChild(buildInlineBlankRow(WIDE_PLAN_STATE.inlineInsert));
          }
        });
      }
    } else if (WIDE_PLAN_STATE.view === "members") {
      const byAss = (summ && summ.by_assignee) || {};
      const allNames = [...members.map((m) => m.name), ...Object.keys(byAss).filter((nm) => !members.some((m) => m.name === nm))];
      if (allNames.length === 0) {
        main.innerHTML = `<div class="empty-hint">暂无成员分工数据</div>`;
      } else {
        allNames.forEach((who) => {
          const mObj = members.find((m) => m.name === who);
          const list = (byAss[who] || []).filter((t) => matchesFilter(t));
          const col = document.createElement("div");
          col.className = "wplan-member-col";
          const runningBadge = mObj && mObj.state === "running" ? `<span class="sw-quota-pill is-ok">运行中</span>` : "";
          col.innerHTML = `
            <div class="side-card-head-flex">
              <div class="inline-btns" style="gap:6px">
                <strong>${mObj && mObj.is_owner ? "👑 " : ""}${esc(who)}</strong>
                ${mObj && mObj.role_title ? `<span class="mcard-meta">${esc(mObj.role_title)}</span>` : ""}
                ${runningBadge}
              </div>
              <span class="mcard-meta">${list.length} 项任务</span>
            </div>
            <div class="form-stack wp-m-tasks"></div>
          `;
          const box = $(".wp-m-tasks", col);
          if (list.length === 0) {
            box.innerHTML = `<div class="mcard-meta">当前无符合筛选条件的指派任务</div>`;
          } else {
            list.forEach((t, idx) => {
              const row = document.createElement("div");
              row.className = `notion-table-row${WIDE_PLAN_STATE.selectedItemId === t.id ? " is-selected" : ""}`;
              row.innerHTML = `
                <span class="plan-side-st-dot is-${esc(t.status || "todo")}"></span>
                <span class="mcard-meta">#${idx + 1}</span>
                <span class="notion-row-title">${esc(t.title)}</span>
                ${t.theme_title ? `<span class="mcard-meta" style="white-space:nowrap">${esc(t.theme_title)}</span>` : ""}
                <span class="plan-imp-pill is-${esc(t.importance || "normal")}">${esc(impLabelMap[t.importance] || "常规")}</span>
                <span class="step-status-badge ${t.status === "done" ? "done" : t.status === "doing" ? "doing" : "todo"}">${esc(stLabelMap[t.status] || t.status)}</span>
              `;
              row.addEventListener("click", () => {
                WIDE_PLAN_STATE.selectedItemId = t.id;
                renderWidePlanModal();
              });
              box.appendChild(row);
            });
          }
          main.appendChild(col);
        });
      }
    } else {
      // Formal Notion-Style Collapsible 3-Level Plan Table View
      if (WIDE_PLAN_STATE.inlineInsert && WIDE_PLAN_STATE.inlineInsert.bucket === "plan" && WIDE_PLAN_STATE.inlineInsert.depth === 1 && !WIDE_PLAN_STATE.inlineInsert.afterItemId) {
        main.appendChild(buildInlineBlankRow(WIDE_PLAN_STATE.inlineInsert));
      }

      if (themes.length === 0 && !WIDE_PLAN_STATE.inlineInsert) {
        main.insertAdjacentHTML(
          "beforeend",
          `<div class="empty-hint">当前还没有正式任务计划。<br>点击右上角「+ 新建主题」即可像 Notion 表格一样快速起草，或在群聊中告诉群主主目标让它拆解；也可以先切到「待分配需求池」记想法。</div>`
        );
      } else {
        themes.forEach((th) => {
          const l2Raw = Array.isArray(th.children) ? th.children : [];
          const l2Vis = l2Raw.filter(matchesFilter);
          if (WIDE_PLAN_STATE.impFilter !== "all" && !matchesFilter(th) && l2Vis.length === 0) return;
          if (WIDE_PLAN_STATE.hideDone && th.progress_total > 0 && th.progress_done >= th.progress_total && l2Vis.length === 0) return;

          const isThemeCollapsed = WIDE_PLAN_STATE.collapsedThemeIds.has(th.id);
          const card = document.createElement("div");
          card.className = `wplan-theme-card${isThemeCollapsed ? " is-collapsed" : ""}${WIDE_PLAN_STATE.selectedItemId === th.id ? " is-selected" : ""}`;
          card.innerHTML = `
            <div class="wplan-theme-head notion-row-shell">
              <div class="inline-btns" style="gap:6px;min-width:0;flex:1">
                ${isArch ? `<span class="notion-plus-spacer"></span>` : `<button type="button" class="notion-row-plus wp-insert-theme-below" title="在此主题下方新建新主题" aria-label="在下方新建主题">+</button>`}
                <button type="button" class="notion-chev-btn wp-toggle-theme" aria-expanded="${!isThemeCollapsed}" title="${isThemeCollapsed ? "展开次级任务" : "收起次级任务"}">${isThemeCollapsed ? "▸" : "▾"}</button>
                <span class="plan-tier-badge is-l1">一级主题</span>
                <span class="plan-imp-pill is-${esc(th.importance || "high")}">${esc(impLabelMap[th.importance] || "重要")}</span>
                <strong class="notion-row-title wp-th-title" title="双击行内改名">${esc(th.title)}</strong>
                <span class="mcard-meta" style="white-space:nowrap">${th.progress_done || 0}/${th.progress_total || l2Raw.length}</span>
              </div>
              <div class="inline-btns" style="gap:4px">
                ${isArch ? "" : `<button type="button" class="ghost-xs-btn wp-add-l2">+ 添加任务</button>`}
                <button type="button" class="ghost-xs-btn wp-sel-theme">详情</button>
              </div>
            </div>
            <div class="wplan-theme-body" ${isThemeCollapsed ? "hidden" : ""}></div>
          `;
          const toggleTheme = () => {
            if (WIDE_PLAN_STATE.collapsedThemeIds.has(th.id)) WIDE_PLAN_STATE.collapsedThemeIds.delete(th.id);
            else WIDE_PLAN_STATE.collapsedThemeIds.add(th.id);
            renderWidePlanModal();
          };
          $(".wp-toggle-theme", card)?.addEventListener("click", (ev) => {
            ev.stopPropagation();
            toggleTheme();
          });
          $(".wplan-theme-head", card)?.addEventListener("click", (ev) => {
            if (ev.target.closest("button,input")) return;
            toggleTheme();
          });
          $(".wp-th-title", card)?.addEventListener("dblclick", (ev) => {
            ev.stopPropagation();
            startInlineTitleEdit(th, ev.currentTarget);
          });
          $(".wp-insert-theme-below", card)?.addEventListener("click", (ev) => {
            ev.stopPropagation();
            WIDE_PLAN_STATE.inlineInsert = { bucket: "plan", parentId: "", afterItemId: th.id, depth: 1 };
            renderWidePlanModal();
          });
          $(".wp-add-l2", card)?.addEventListener("click", (ev) => {
            ev.stopPropagation();
            WIDE_PLAN_STATE.collapsedThemeIds.delete(th.id);
            const lastChild = l2Raw[l2Raw.length - 1];
            WIDE_PLAN_STATE.inlineInsert = {
              bucket: "plan",
              parentId: th.id,
              afterItemId: lastChild ? lastChild.id : "",
              depth: 2,
            };
            renderWidePlanModal();
          });
          $(".wp-sel-theme", card)?.addEventListener("click", (ev) => {
            ev.stopPropagation();
            WIDE_PLAN_STATE.selectedItemId = th.id;
            renderWidePlanModal();
          });

          const tBody = $(".wplan-theme-body", card);
          if (!isThemeCollapsed) {
            // If inserting first L2 task under an empty theme
            if (WIDE_PLAN_STATE.inlineInsert && WIDE_PLAN_STATE.inlineInsert.parentId === th.id && !WIDE_PLAN_STATE.inlineInsert.afterItemId) {
              tBody.appendChild(buildInlineBlankRow(WIDE_PLAN_STATE.inlineInsert));
            }
            if (l2Vis.length === 0 && !(WIDE_PLAN_STATE.inlineInsert && WIDE_PLAN_STATE.inlineInsert.parentId === th.id)) {
              tBody.innerHTML = `<div class="mcard-meta" style="padding:4px 8px">暂无任务，点击上方「+ 添加任务」快速录入</div>`;
            } else {
              l2Vis.forEach((t, tIdx) => {
                const l3List = Array.isArray(t.children) ? t.children : [];
                const isSubOpen = WIDE_PLAN_STATE.expandedSubIds.has(t.id);
                const assMember = members.find((m) => m.name === t.assignee_name);
                const runningDot = assMember && assMember.state === "running" ? `<span class="status-dot running" title="正在执行中"></span>` : "";
                const unmetDeps = Array.isArray(t.unmet_dependencies) ? t.unmet_dependencies : [];
                const hasDeps = Array.isArray(t.dependencies) && t.dependencies.length > 0;
                const depBadgeHtml = unmetDeps.length
                  ? `<button type="button" class="wplan-dep-chip is-wait wp-dep-jump" data-dep-id="${esc(unmetDeps[0].id)}" data-tip="等待前置任务完成：${esc(unmetDeps.map((d) => d.title).join("、"))}">⏳ 等前置</button>`
                  : hasDeps
                    ? `<span class="wplan-dep-chip is-ready" data-tip="所有前置依赖均已完成">✓ 就绪</span>`
                    : "";

                const rowWrap = document.createElement("div");
                rowWrap.className = `notion-task-block${WIDE_PLAN_STATE.selectedItemId === t.id ? " is-selected" : ""}`;
                const tipFull = [
                  `${t.title}`,
                  `制定：${t.created_by_name || "群主"} → 执行：${t.assignee_name || "未指派"}`,
                  t.criteria ? `验收：${t.criteria}` : "",
                  t.blocker_reason ? `阻塞：${t.blocker_reason}` : "",
                ].filter(Boolean).join("\n");

                rowWrap.innerHTML = `
                  <div class="notion-table-row notion-row-shell" data-tip="${esc(tipFull)}" data-tip-delay="550">
                    ${isArch ? `<span class="notion-plus-spacer"></span>` : `<button type="button" class="notion-row-plus wp-insert-l2-below" title="在此行下方插入空白任务" aria-label="在下方新建任务">+</button>`}
                    <button type="button" class="notion-chev-btn wp-toggle-l3${l3List.length === 0 ? " is-empty" : ""}" aria-expanded="${isSubOpen}" title="${isSubOpen ? "收起三级细节" : l3List.length > 0 ? `展开 ${l3List.length} 项三级细节` : "展开 / 添加三级细节"}">${isSubOpen ? "▾" : "▸"}${l3List.length > 0 ? `<span class="mcard-meta" style="font-size:0.65rem">${l3List.length}</span>` : ""}</button>
                    <span class="notion-row-title wp-l2-title${t.status === "done" ? " is-done" : ""}" title="双击直接行内改名">${esc(t.title)}</span>
                    ${t.pending_change ? `<span class="sw-quota-pill is-warn">待审</span>` : ""}
                    ${depBadgeHtml}
                    <span class="plan-imp-pill is-${esc(t.importance || "normal")}">${esc(impLabelMap[t.importance] || "常规")}</span>
                    <span class="notion-assignee-cell">${runningDot}${esc(t.assignee_name || "未指派")}</span>
                    <select class="notion-inline-sel wp-row-st" ${isArch ? "disabled" : ""} aria-label="任务状态">
                      ${Object.entries(stLabelMap)
                        .filter(([k]) => k !== "backlog")
                        .map(([k, v]) => `<option value="${k}" ${t.status === k ? "selected" : ""}>${esc(v)}</option>`)
                        .join("")}
                    </select>
                    ${isArch ? "" : `<button type="button" class="ghost-xs-btn wp-add-l3" title="在此任务下新建三级关键细节">+ 细节</button>`}
                  </div>
                  ${t.criteria ? `<div class="notion-row-submeta">${esc(t.criteria)}</div>` : ""}
                `;

                $(".wp-insert-l2-below", rowWrap)?.addEventListener("click", (ev) => {
                  ev.stopPropagation();
                  WIDE_PLAN_STATE.inlineInsert = {
                    bucket: "plan",
                    parentId: th.id,
                    afterItemId: t.id,
                    depth: 2,
                    defaultAssignee: t.assignee_name || "",
                  };
                  renderWidePlanModal();
                });
                $(".wp-toggle-l3", rowWrap)?.addEventListener("click", (ev) => {
                  ev.stopPropagation();
                  if (WIDE_PLAN_STATE.expandedSubIds.has(t.id)) {
                    WIDE_PLAN_STATE.expandedSubIds.delete(t.id);
                    if (WIDE_PLAN_STATE.inlineInsert && WIDE_PLAN_STATE.inlineInsert.parentId === t.id) {
                      WIDE_PLAN_STATE.inlineInsert = null;
                    }
                  } else {
                    WIDE_PLAN_STATE.expandedSubIds.add(t.id);
                    if (l3List.length === 0 && !isArch) {
                      WIDE_PLAN_STATE.inlineInsert = {
                        bucket: "plan",
                        parentId: t.id,
                        afterItemId: "",
                        depth: 3,
                        defaultAssignee: t.assignee_name || "",
                      };
                    }
                  }
                  renderWidePlanModal();
                });
                $(".wp-l2-title", rowWrap)?.addEventListener("dblclick", (ev) => {
                  ev.stopPropagation();
                  startInlineTitleEdit(t, ev.currentTarget);
                });
                $(".wp-dep-jump", rowWrap)?.addEventListener("click", (ev) => {
                  ev.stopPropagation();
                  WIDE_PLAN_STATE.selectedItemId = ev.currentTarget.dataset.depId || "";
                  renderWidePlanModal();
                });
                $(".wp-row-st", rowWrap)?.addEventListener("change", async (ev) => {
                  ev.stopPropagation();
                  await api(`/api/groups/${g.id}/plan/items/${encodeURIComponent(t.id)}`, {
                    method: "PATCH",
                    body: { status: ev.target.value, reason: "在项目计划面板更新状态" },
                  });
                  await refreshWidePlanData();
                });
                $(".wp-add-l3", rowWrap)?.addEventListener("click", (ev) => {
                  ev.stopPropagation();
                  WIDE_PLAN_STATE.expandedSubIds.add(t.id);
                  const lastSub = l3List[l3List.length - 1];
                  WIDE_PLAN_STATE.inlineInsert = {
                    bucket: "plan",
                    parentId: t.id,
                    afterItemId: lastSub ? lastSub.id : "",
                    depth: 3,
                    defaultAssignee: t.assignee_name || "",
                  };
                  renderWidePlanModal();
                });
                rowWrap.addEventListener("click", (ev) => {
                  if (ev.target.closest("button,select,input")) return;
                  WIDE_PLAN_STATE.selectedItemId = t.id;
                  renderWidePlanModal();
                });

                // Level-3 key detail sub-tasks (always expandable, with inline creator!)
                if (isSubOpen) {
                  const subBox = document.createElement("div");
                  subBox.className = "wplan-sub-list";
                  const insertingHere = Boolean(WIDE_PLAN_STATE.inlineInsert && WIDE_PLAN_STATE.inlineInsert.parentId === t.id);
                  if (insertingHere && !WIDE_PLAN_STATE.inlineInsert.afterItemId) {
                    subBox.appendChild(buildInlineBlankRow(WIDE_PLAN_STATE.inlineInsert));
                  }
                  l3List.forEach((sub) => {
                    const sRow = document.createElement("div");
                    sRow.className = `wplan-sub-row notion-row-shell${WIDE_PLAN_STATE.selectedItemId === sub.id ? " is-selected" : ""}`;
                    const subTip = [
                      sub.title,
                      `层级：三级关键细节 · 状态：${stLabelMap[sub.status || "todo"] || sub.status || "待开始"}`,
                      sub.assignee_name ? `执行：${sub.assignee_name}` : "",
                      sub.criteria ? `验收：${sub.criteria}` : "",
                    ].filter(Boolean).join("\n");
                    sRow.setAttribute("data-tip", subTip);
                    sRow.setAttribute("data-tip-delay", "550");
                    sRow.innerHTML = `
                      <div class="inline-btns" style="gap:6px;min-width:0;flex:1">
                        ${isArch ? `<span class="notion-plus-spacer"></span>` : `<button type="button" class="notion-row-plus wp-insert-l3-below" title="在下方插入空白细节子项" aria-label="在下方新建细节">+</button>`}
                        <button type="button" class="plan-side-st-dot is-${esc(sub.status || "todo")} wp-sub-cycle" title="点击切换状态" ${isArch ? "disabled" : ""}></button>
                        <span class="plan-tier-badge is-l3" style="font-size:0.64rem;padding:1px 5px">三级</span>
                        <span class="notion-row-title wp-l3-title${sub.status === "done" ? " is-done" : ""}" title="双击行内改名">${esc(sub.title)}</span>
                      </div>
                      <button type="button" class="ghost-xs-btn wp-sub-sel">详情</button>
                    `;
                    $(".wp-insert-l3-below", sRow)?.addEventListener("click", (ev) => {
                      ev.stopPropagation();
                      WIDE_PLAN_STATE.inlineInsert = {
                        bucket: "plan",
                        parentId: t.id,
                        afterItemId: sub.id,
                        depth: 3,
                        defaultAssignee: sub.assignee_name || t.assignee_name || "",
                      };
                      renderWidePlanModal();
                    });
                    $(".wp-sub-cycle", sRow)?.addEventListener("click", async (ev) => {
                      ev.stopPropagation();
                      const order = ["todo", "doing", "done"];
                      const nextSt = order[(order.indexOf(sub.status || "todo") + 1) % order.length];
                      await api(`/api/groups/${g.id}/plan/items/${encodeURIComponent(sub.id)}`, {
                        method: "PATCH",
                        body: { status: nextSt, reason: "更新三级细节状态" },
                      });
                      await refreshWidePlanData();
                    });
                    $(".wp-l3-title", sRow)?.addEventListener("dblclick", (ev) => {
                      ev.stopPropagation();
                      startInlineTitleEdit(sub, ev.currentTarget);
                    });
                    $(".wp-sub-sel", sRow)?.addEventListener("click", (ev) => {
                      ev.stopPropagation();
                      WIDE_PLAN_STATE.selectedItemId = sub.id;
                      renderWidePlanModal();
                    });
                    subBox.appendChild(sRow);

                    if (insertingHere && WIDE_PLAN_STATE.inlineInsert.afterItemId === sub.id) {
                      subBox.appendChild(buildInlineBlankRow(WIDE_PLAN_STATE.inlineInsert));
                    }
                  });
                  if (!isArch && !insertingHere) {
                    const ghostAdd = document.createElement("button");
                    ghostAdd.type = "button";
                    ghostAdd.className = "notion-add-l3-ghost";
                    ghostAdd.textContent = "+ 添加三级细节…";
                    ghostAdd.addEventListener("click", (ev) => {
                      ev.stopPropagation();
                      const lastSub = l3List[l3List.length - 1];
                      WIDE_PLAN_STATE.inlineInsert = {
                        bucket: "plan",
                        parentId: t.id,
                        afterItemId: lastSub ? lastSub.id : "",
                        depth: 3,
                        defaultAssignee: t.assignee_name || "",
                      };
                      renderWidePlanModal();
                    });
                    subBox.appendChild(ghostAdd);
                  }
                  rowWrap.appendChild(subBox);
                }

                tBody.appendChild(rowWrap);

                // Inline blank L2 row right below this L2 task!
                if (WIDE_PLAN_STATE.inlineInsert && WIDE_PLAN_STATE.inlineInsert.parentId === th.id && WIDE_PLAN_STATE.inlineInsert.afterItemId === t.id) {
                  tBody.appendChild(buildInlineBlankRow(WIDE_PLAN_STATE.inlineInsert));
                }
              });
            }
          }
          main.appendChild(card);

          // Inline blank L1 theme right below this theme!
          if (WIDE_PLAN_STATE.inlineInsert && WIDE_PLAN_STATE.inlineInsert.bucket === "plan" && WIDE_PLAN_STATE.inlineInsert.depth === 1 && WIDE_PLAN_STATE.inlineInsert.afterItemId === th.id) {
            main.appendChild(buildInlineBlankRow(WIDE_PLAN_STATE.inlineInsert));
          }
        });
      }
    }

    // Right Inspector Drawer (Modern Auto-Save Inspector + Expand-on-Demand Fields + Plain-Chinese Revision Timeline)
    const sel = items.find((x) => x.id === WIDE_PLAN_STATE.selectedItemId);
    if (!sel) {
      detail.innerHTML = `<div class="ui-state-box"><strong>选择左侧任意计划项查看详情</strong><p>点击任意一级主题、二级任务、三级细节或需求池条目，即可直接调整状态、执行人与前置依赖。<br>鼠标移到任意行前方点「+」可快速插入空白行，双击标题可直接行内改名。</p></div>`;
      return;
    }
    const itemRevs = (WIDE_PLAN_STATE.revisions || []).filter((r) => r.item_id === sel.id);
    const depCandidates = items.filter((x) => x.bucket === "plan" && x.id !== sel.id && x.depth === sel.depth);
    const curDeps = new Set(Array.isArray(sel.depends_on) ? sel.depends_on : []);
    const tierMeta =
      sel.bucket === "backlog"
        ? { cls: "is-backlog", label: "需求池" }
        : sel.depth === 1
          ? { cls: "is-l1", label: "一级主题" }
          : sel.depth === 3
            ? { cls: "is-l3", label: "三级细节" }
            : { cls: "is-l2", label: "二级任务" };

    const changeKindMap = {
      create: "新建",
      update: "更新内容",
      status: "更新状态",
      promote: "转入正式计划",
      propose_major: "提议重大调整",
      rollback: "回退版本",
      delete: "删除",
      approve: "同意变更",
      reject: "退回变更",
    };
    const approvalMap = {
      auto_applied: { label: "已自动生效", cls: "is-ok" },
      approved: { label: "已同意", cls: "is-ok" },
      pending_owner: { label: "待确认", cls: "is-warn" },
      rejected: { label: "已退回", cls: "is-muted" },
    };
    const patchFieldMap = {
      title: "标题",
      importance: "重要度",
      assignee_name: "执行人",
      status: "状态",
      criteria: "验收标准",
      description: "补充说明",
      blocker_reason: "阻塞备注",
      depends_on: "前置依赖",
      sort_order: "排序号",
    };
    const formatPatchPreview = (patchObj) => {
      if (!patchObj || typeof patchObj !== "object") return "";
      const entries = Object.entries(patchObj);
      if (!entries.length) return "";
      return `<ul class="wplan-patch-list">${entries
        .map(([k, v]) => {
          const kLbl = patchFieldMap[k] || k;
          let vLbl = "";
          if (k === "status") vLbl = stLabelMap[v] || String(v);
          else if (k === "importance") vLbl = impLabelMap[v] || String(v);
          else if (Array.isArray(v)) vLbl = v.length ? `${v.length} 项` : "无";
          else vLbl = String(v ?? "无");
          return `<li><span>${esc(kLbl)}：</span><strong>${esc(vLbl)}</strong></li>`;
        })
        .join("")}</ul>`;
    };

    const pendingHtml = sel.pending_change
      ? `<div class="wplan-pending-alert">
           <strong>待确认的计划调整（由 ${esc(sel.pending_change.actor_name || "成员")} 提出）</strong>
           <div>原因：${esc(sel.pending_change.reason || sel.pending_change.scope_reason || "需要确认变更范围")}</div>
           ${formatPatchPreview(sel.pending_change.patch)}
           ${
             isArch
               ? ""
               : `<div class="inline-btns wp-pending-acts">
                    <button type="button" class="primary-xs-btn wp-rev-approve">同意变更</button>
                    <button type="button" class="ghost-xs-btn wp-rev-reject">退回变更</button>
                  </div>`
           }
         </div>`
      : "";

    const hasCriteria = Boolean((sel.criteria || "").trim());
    const hasDesc = Boolean((sel.description || "").trim());
    const hasBlocker = Boolean((sel.blocker_reason || "").trim());
    const showDepsSection = sel.bucket === "plan" && depCandidates.length > 0;

    const depPickerHtml = showDepsSection
      ? `<div class="wp-opt-box" data-opt-box="deps" ${curDeps.size > 0 ? "" : "hidden"}>
           <div class="side-card-head-flex" style="margin-bottom:4px">
             <span class="mcard-meta" style="font-weight:600;color:var(--text-secondary)">前置依赖任务（已选 ${curDeps.size} 项）</span>
           </div>
           ${depCandidates.length >= 5 ? `<input type="text" class="wplan-dep-filter" placeholder="搜索同级任务…">` : ""}
           <div class="form-stack wp-dep-checks" style="margin-top:4px;max-height:140px;overflow-y:auto">
             ${depCandidates
               .map(
                 (dc) => `<label class="check-field wp-dep-row" data-dep-title="${esc((dc.title || "").toLowerCase())}" style="font-size:0.75rem">
                   <input type="checkbox" class="wp-dep-chk" value="${esc(dc.id)}" ${curDeps.has(dc.id) ? "checked" : ""} ${isArch ? "disabled" : ""}>
                   <span>${esc(dc.title)}（${esc(stLabelMap[dc.status] || "进行中")}）</span>
                 </label>`
               )
               .join("")}
           </div>
         </div>`
      : "";

    detail.innerHTML = `
      <div class="wplan-insp-head">
        <div class="inline-btns" style="gap:6px;min-width:0">
          <span class="plan-tier-badge ${tierMeta.cls}">${tierMeta.label}</span>
          <span class="mcard-meta">制定：${esc(sel.created_by_name || "我")}</span>
          <span class="wplan-save-ping" id="wp-save-ping">✓ 已自动保存</span>
        </div>
        ${isArch ? "" : `<button type="button" class="ghost-xs-btn wp-ed-del" style="color:var(--danger)">删除</button>`}
      </div>
      ${pendingHtml}
      <input type="text" class="wplan-insp-title wp-ed-title" value="${esc(sel.title || "")}" aria-label="计划标题" placeholder="输入标题…" ${isArch ? "disabled" : ""}>
      <div class="wplan-prop-strip">
        <label class="wplan-prop-pill">
          <span>当前状态</span>
          <select class="wp-ed-st" ${isArch ? "disabled" : ""}>
            ${Object.entries(stLabelMap)
              .filter(([k]) => (sel.bucket === "backlog" ? k === "backlog" || k === "deferred" : k !== "backlog"))
              .map(([k, v]) => `<option value="${k}" ${sel.status === k ? "selected" : ""}>${esc(v)}</option>`)
              .join("")}
          </select>
        </label>
        <label class="wplan-prop-pill">
          <span>执行人</span>
          <select class="wp-ed-ass" ${isArch ? "disabled" : ""}>
            <option value="">未指派</option>
            ${members.map((m) => `<option value="${esc(m.name)}" ${sel.assignee_name === m.name ? "selected" : ""}>@${esc(m.name)}</option>`).join("")}
          </select>
        </label>
        <label class="wplan-prop-pill">
          <span>重要度</span>
          <select class="wp-ed-imp" ${isArch ? "disabled" : ""}>
            ${Object.entries(impLabelMap)
              .map(([k, v]) => `<option value="${k}" ${sel.importance === k ? "selected" : ""}>${esc(v)}</option>`)
              .join("")}
          </select>
        </label>
      </div>

      <div class="wp-opt-box" data-opt-box="criteria" ${hasCriteria ? "" : "hidden"}>
        <label class="form-field"><span>验收标准</span><textarea rows="2" class="wp-ed-criteria" placeholder="写明怎样算做完，移开自动保存…" ${isArch ? "disabled" : ""}>${esc(sel.criteria || "")}</textarea></label>
      </div>
      <div class="wp-opt-box" data-opt-box="desc" ${hasDesc ? "" : "hidden"}>
        <label class="form-field"><span>补充说明</span><textarea rows="2" class="wp-ed-desc" placeholder="写下补充背景或注意事项，移开自动保存…" ${isArch ? "disabled" : ""}>${esc(sel.description || "")}</textarea></label>
      </div>
      <div class="wp-opt-box" data-opt-box="blocker" ${hasBlocker ? "" : "hidden"}>
        <label class="form-field"><span>阻塞 / 风险备注</span><input type="text" class="wp-ed-blocker" value="${esc(sel.blocker_reason || "")}" placeholder="说明卡点或潜在风险，移开自动保存…" ${isArch ? "disabled" : ""}></label>
      </div>
      ${depPickerHtml}

      ${
        isArch
          ? ""
          : `<div class="wplan-opt-chips">
               ${hasCriteria ? "" : `<button type="button" class="wplan-opt-chip" data-open-opt="criteria">+ 添加验收标准</button>`}
               ${hasDesc ? "" : `<button type="button" class="wplan-opt-chip" data-open-opt="desc">+ 添加补充说明</button>`}
               ${hasBlocker ? "" : `<button type="button" class="wplan-opt-chip" data-open-opt="blocker">+ 添加阻塞/风险</button>`}
               ${showDepsSection && curDeps.size === 0 ? `<button type="button" class="wplan-opt-chip" data-open-opt="deps">前置依赖 (0)</button>` : ""}
             </div>`
      }

      <details class="thought-fold" style="margin:2px 0">
        <summary>更多设置（排序号：${Number(sel.sort_order || 0)}）</summary>
        <div class="form-stack" style="margin-top:6px">
          <label class="form-field"><span>同级排序号（越小越靠前）</span><input type="number" class="wp-ed-sort" min="0" value="${Number(sel.sort_order || 0)}" ${isArch ? "disabled" : ""}></label>
        </div>
      </details>

      <hr class="subtle-hr">
      <div class="side-card-head-flex">
        <strong style="font-size:0.8rem">修改记录（${itemRevs.length} 条）</strong>
      </div>
      <div class="form-stack wp-revs-list">
        ${
          itemRevs.length === 0
            ? `<div class="mcard-meta">暂无修改记录</div>`
            : itemRevs
                .map((rv) => {
                  const kLabel = changeKindMap[rv.change_kind] || "调整计划";
                  const appInfo = approvalMap[rv.approval_status] || { label: "已记录", cls: "is-muted" };
                  const cleanReason = String(rv.reason || "")
                    .replace(/\s*\((?:auto_applied|approved|pending_owner|rejected)\)\s*/gi, "")
                    .trim();
                  return `<div class="wplan-rev-item">
                    <div class="side-card-head-flex" style="gap:4px">
                      <span><strong>${esc(rv.actor_name || "系统")}</strong> ${esc(kLabel)}</span>
                      <span class="wplan-rev-pill ${appInfo.cls}">${esc(appInfo.label)}</span>
                    </div>
                    <div class="mcard-meta">${esc(cleanReason || "无备注")}${rv.created_at ? ` · ${esc(rv.created_at)}` : ""}</div>
                    ${rv.before && !isArch ? `<button type="button" class="ghost-xs-btn wp-rev-rollback" data-rev-id="${esc(rv.id)}" style="align-self:flex-start;margin-top:2px">回退此版本</button>` : ""}
                  </div>`;
                })
                .join("")
        }
      </div>
    `;

    const flashSavePing = () => {
      const ping = $("#wp-save-ping", detail);
      if (!ping) return;
      ping.classList.add("show");
      clearTimeout(ping._t);
      ping._t = setTimeout(() => ping.classList.remove("show"), 1600);
    };

    const commitInspectorPatch = async (patchBody, opts = {}) => {
      if (isArch) return;
      try {
        const res = await api(`/api/groups/${g.id}/plan/items/${encodeURIComponent(sel.id)}`, {
          method: "PATCH",
          body: { ...patchBody, reason: opts.reason || "用户在项目计划面板更新详情" },
        });
        if (res && res.ok === false) {
          toast(res.error || "保存失败");
          return;
        }
        flashSavePing();
        await refreshWidePlanData();
      } catch (err) {
        toast((err && err.message) || "保存失败");
      }
    };

    $$("[data-open-opt]", detail).forEach((chip) => {
      chip.addEventListener("click", () => {
        const key = chip.dataset.openOpt;
        const box = $(`[data-opt-box="${key}"]`, detail);
        if (box) {
          box.hidden = false;
          chip.remove();
          const inp = $("input,textarea", box);
          if (inp) inp.focus();
        }
      });
    });

    $(".wplan-dep-filter", detail)?.addEventListener("input", (ev) => {
      const q = (ev.target.value || "").trim().toLowerCase();
      $$(".wp-dep-row", detail).forEach((row) => {
        row.hidden = Boolean(q && !(row.dataset.depTitle || "").includes(q));
      });
    });

    const titleEl = $(".wp-ed-title", detail);
    if (titleEl && !isArch) {
      const saveTitle = () => {
        const nv = (titleEl.value || "").trim();
        if (nv && nv !== (sel.title || "")) commitInspectorPatch({ title: nv }, { reason: "修改计划标题" });
      };
      titleEl.addEventListener("blur", saveTitle);
      titleEl.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" && !ev.isComposing) {
          ev.preventDefault();
          titleEl.blur();
        }
      });
    }
    $(".wp-ed-st", detail)?.addEventListener("change", (ev) =>
      commitInspectorPatch({ status: ev.target.value }, { reason: "更新任务状态" })
    );
    $(".wp-ed-ass", detail)?.addEventListener("change", (ev) =>
      commitInspectorPatch({ assignee_name: ev.target.value }, { reason: "调整执行人" })
    );
    $(".wp-ed-imp", detail)?.addEventListener("change", (ev) =>
      commitInspectorPatch({ importance: ev.target.value }, { reason: "调整重要度" })
    );
    $(".wp-ed-sort", detail)?.addEventListener("change", (ev) =>
      commitInspectorPatch({ sort_order: Number(ev.target.value || 0) }, { reason: "调整同级排序号" })
    );
    $(".wp-ed-criteria", detail)?.addEventListener("blur", (ev) => {
      const nv = (ev.target.value || "").trim();
      if (nv !== (sel.criteria || "").trim()) commitInspectorPatch({ criteria: nv }, { reason: "更新验收标准" });
    });
    $(".wp-ed-desc", detail)?.addEventListener("blur", (ev) => {
      const nv = (ev.target.value || "").trim();
      if (nv !== (sel.description || "").trim()) commitInspectorPatch({ description: nv }, { reason: "更新补充说明" });
    });
    $(".wp-ed-blocker", detail)?.addEventListener("blur", (ev) => {
      const nv = (ev.target.value || "").trim();
      if (nv !== (sel.blocker_reason || "").trim()) commitInspectorPatch({ blocker_reason: nv }, { reason: "更新阻塞备注" });
    });
    $$(".wp-dep-chk", detail).forEach((chk) => {
      chk.addEventListener("change", () => {
        const checkedDeps = $$(".wp-dep-chk:checked", detail).map((el) => el.value);
        commitInspectorPatch({ depends_on: checkedDeps }, { reason: "调整前置依赖任务" });
      });
    });

    const pendingActs = $(".wp-pending-acts", detail);
    $(".wp-rev-approve", detail)?.addEventListener("click", (ev) =>
      runCardAction(pendingActs, ev.currentTarget, { busyText: "处理中…", doneText: "✓ 已同意" }, async () => {
        await api(`/api/groups/${g.id}/plan/items/${encodeURIComponent(sel.id)}/review-change`, {
          method: "POST",
          body: { decision: "approve" },
        });
        await refreshWidePlanData();
        toast("已同意该计划变更");
      })
    );
    $(".wp-rev-reject", detail)?.addEventListener("click", (ev) =>
      runCardAction(pendingActs, ev.currentTarget, { busyText: "退回中…", doneText: "已退回" }, async () => {
        await api(`/api/groups/${g.id}/plan/items/${encodeURIComponent(sel.id)}/review-change`, {
          method: "POST",
          body: { decision: "reject" },
        });
        await refreshWidePlanData();
        toast("已退回该计划变更");
      })
    );
    $(".wp-ed-del", detail)?.addEventListener("click", async (ev) => {
      const delBtn = ev.currentTarget;
      const ans = await showInlineAction({
        title: `确认删除「${sel.title || "此计划项"}」？`,
        description: sel.depth < 3 ? "删除后该条目及其下属子项将从计划中移除，无法直接撤回。" : "删除后该条目将从计划中移除。",
        buttons: [
          { id: "cancel", label: "取消", cls: "ghost-sm-btn" },
          { id: "confirm", label: "确认删除", cls: "danger-sm-btn" },
        ],
      });
      if (ans.choice !== "confirm") return;
      await runInlineBtnFeedback(delBtn, { busyText: "删除中…", doneText: "已删除" }, async () => {
        await api(`/api/groups/${g.id}/plan/items/${encodeURIComponent(sel.id)}`, { method: "DELETE" });
        WIDE_PLAN_STATE.selectedItemId = "";
        await refreshWidePlanData();
        toast("已删除该计划项");
      });
    });
    $$(".wp-rev-rollback", detail).forEach((rb) => {
      rb.addEventListener("click", async () => {
        const ans = await showInlineAction({
          title: "确认回退到此历史版本？",
          description: "回退后将把当前计划项的内容恢复为此次修改前的状态，并留下一条新的回退记录。",
          buttons: [
            { id: "cancel", label: "取消", cls: "ghost-sm-btn" },
            { id: "confirm", label: "确认回退", cls: "primary-xs-btn" },
          ],
        });
        if (ans.choice !== "confirm") return;
        await runInlineBtnFeedback(rb, { busyText: "回退中…", doneText: "✓ 已回退" }, async () => {
          await api(`/api/groups/${g.id}/plan/revisions/${encodeURIComponent(rb.dataset.revId)}/rollback`, {
            method: "POST",
            body: {},
          });
          await refreshWidePlanData();
          toast("已回退到修改前内容");
        });
      });
    });
  }

  function renderGroupSettingsTab() {
    const g = currentGroup();
    if (!g) return;
    $("#inp-gset-name").value = g.name || "";
    $("#inp-gset-folder").value = g.folder_path || "";
    const normFreq = g.summary_freq === "manual" ? "manual" : "per_step";
    $("#sel-gset-sumfreq").value = normFreq;
    $("#chk-gset-orchestrate").checked = g.owner_orchestrate !== false;
    if ($("#chk-gset-pre-edit-ro")) {
      $("#chk-gset-pre-edit-ro").checked = Boolean(g.matter_ledger && g.matter_ledger.pre_edit_readonly);
    }
    $("#chk-gset-showpayload").checked = g.show_actual_payload !== false;
    $("#inp-gset-prompt").value = g.group_prompt || "";

    const replySel = $("#sel-gset-replyto");
    replySel.innerHTML = `
      <option value="owner">默认发给群主（推荐）</option>
      <option value="all">默认发给本组全体成员</option>
      ${(g.members || []).map((m) => `<option value="${esc(m.id)}">默认发给 ${esc(m.name)}</option>`).join("")}
    `;
    replySel.value = g.default_reply_to || "owner";

    const fbSel = $("#sel-gset-fallback");
    fbSel.innerHTML = `<option value="">不自动切换（停下询问我）</option>`;
    STATE.softwares
      .filter((s) => s.status === "connected")
      .forEach((s) => {
        const modelPool = s.enabled_models && s.enabled_models.length ? s.enabled_models : s.models || [];
        modelPool.forEach((md) => {
          const val = `${s.id}:${md}`;
          const opt = document.createElement("option");
          opt.value = val;
          opt.textContent = `${s.name} · ${formatModelShortLabel(md)}`;
          if (g.fallback_model === val) opt.selected = true;
          fbSel.appendChild(opt);
        });
      });

    const isArch = Boolean(g.archived);
    [
      "#inp-gset-name",
      "#inp-gset-folder",
      "#sel-gset-replyto",
      "#sel-gset-sumfreq",
      "#sel-gset-fallback",
      "#chk-gset-orchestrate",
      "#chk-gset-pre-edit-ro",
      "#chk-gset-showpayload",
      "#inp-gset-prompt",
      "#btn-save-gsettings",
    ].forEach((sel) => {
      if ($(sel)) $(sel).disabled = isArch;
    });
    setFormDirtyState("gsettings", false, $("#btn-save-gsettings"));
    $("#btn-archive-group").textContent = isArch ? "取消归档并恢复" : "归档本协作组";
  }

  // -------------------- Modals: Welcome, New Group, Software Manager, Member Settings & Inspect --------------------
  function renderWelcomeModal(simulateZero) {
    const list = $("#welcome-sw-list");
    list.innerHTML = "";
    const items = sortSoftwaresByConnection(
      simulateZero
        ? STATE.softwares.map((s) => ({ ...s, status: "needs_login", status_detail: "预览未登录状态：请先打开软件登录账号" }))
        : STATE.softwares
    );
    const anyConn = items.some((s) => s.status === "connected");
    $("#welcome-zero-guide").hidden = anyConn;

    items.forEach((s) => {
      const row = document.createElement("div");
      row.className = "welcome-sw-row";
      const ok = s.status === "connected";
      row.innerHTML = `
        <div>
          <strong><span class="status-dot ${ok ? "ok" : s.status === "needs_login" ? "warn" : "idle"}"></span> ${esc(s.name)}</strong>
          <div class="mcard-meta">${esc(s.status_detail || "")}</div>
        </div>
        <div class="inline-btns">
          ${
            ok
              ? `<span class="verify-badge-ok">可用</span>`
              : `<button type="button" class="ghost-xs-btn w-login-btn">去登录 / 配置</button>`
          }
        </div>
      `;
      const lb = $(".w-login-btn", row);
      if (lb) {
        lb.addEventListener("click", async () => {
          const r = await api(`/api/softwares/${s.id}/login`, { method: "POST" });
          toast(r.hint || "请完成登录后点重新检查本机", 4500);
        });
      }
      list.appendChild(row);
    });
  }

  function openNewGroupModal() {
    $("#inp-ng-name").value = "";
    $("#inp-ng-goal").value = "";
    $("#inp-ng-folder").value = "";
    $("#sel-ng-dispatch").value = "plan";

    const projSel = $("#sel-ng-local-proj");
    if (projSel) {
      projSel.innerHTML =
        `<option value="">选本机已有项目…</option>` +
        (STATE.localProjects || [])
          .map((p) => {
            const lbl = p.label || p.name || p.path || "本地项目";
            const srcTag = p.source ? ` · ${p.source}` : p.is_git ? " (Git)" : "";
            return `<option value="${esc(p.path)}">${esc(lbl)}${esc(srcTag)}</option>`;
          })
          .join("");
      projSel.onchange = () => {
        if (projSel.value) $("#inp-ng-folder").value = projSel.value;
      };
    }

    const ownerPresets = STATE.templates.filter((t) => t.category === "owner");
    const ownerSel = $("#sel-ng-owner-tpl");
    const conn = STATE.softwares.filter((s) => s.status === "connected");
    const ngZeroGuide = $("#ng-zero-sw-guide");
    if (ngZeroGuide) ngZeroGuide.hidden = conn.length > 0;
    const pool = conn.length ? conn : STATE.softwares;
    const s0 = pool[0] || { id: "antigravity", default_model: "" };
    const s1 = pool[1] || s0;

    STATE.newGroupDraftMembers = [
      {
        name: "群主",
        swId: s0.id,
        model: s0.default_model,
        effort: "low",
        perm: "exec",
        roleKind: "owner",
        workspaceMode: "shared",
        roleTitle: "统筹规划、分工与验收",
        rolePrompt: "负责拆解目标、派发简报并核对验收依据",
        isOwner: true,
      },
      {
        name: "开发实现",
        swId: s1.id,
        model: s1.default_model,
        effort: "low",
        perm: "write",
        roleKind: "worker",
        workspaceMode: "shared",
        roleTitle: "按简报落实方案或修改文件",
        rolePrompt: "负责按简报落实方案或修改项目文件",
        isOwner: false,
      },
    ];

    const applyOwnerPreset = (tplId) => {
      if (!STATE.newGroupDraftMembers.length) return;
      const ownerRow = STATE.newGroupDraftMembers[0];
      const tpl = ownerPresets.find((x) => x.id === tplId);
      if (tpl) {
        const isEn = Boolean(window.UniTableI18n && window.UniTableI18n.getLang() === "en");
        ownerRow.roleTitle = formatDisplayDuty(tpl.description || tpl.name, { is_owner: true }) || tpl.name || "统筹规划、分工与验收";
        ownerRow.rolePrompt = (isEn ? tpl.prompt_text : tpl.prompt_zh || tpl.prompt_text) || "";
        if (tpl.default_perm) ownerRow.perm = tpl.default_perm;
        if (tpl.effort) ownerRow.effort = tpl.effort;
        if (tpl.preferred_sw_id) {
          const psw = swById(tpl.preferred_sw_id);
          if (psw && psw.status === "connected") {
            ownerRow.swId = psw.id;
            ownerRow.model = tpl.preferred_model || psw.default_model || "";
          }
        }
      }
      renderNewGroupMemberRows();
    };

    if (ownerSel) {
      ownerSel.innerHTML =
        ownerPresets.map((t) => `<option value="${esc(t.id)}">${esc(t.name)}${t.description ? ` · ${esc(t.description.slice(0, 26))}` : ""}</option>`).join("") +
        `<option value="">自定义群主职责</option>`;
      ownerSel.onchange = () => applyOwnerPreset(ownerSel.value);
      if (ownerPresets.length > 0) {
        ownerSel.value = ownerPresets[0].id;
        applyOwnerPreset(ownerPresets[0].id);
      } else {
        renderNewGroupMemberRows();
      }
    } else {
      renderNewGroupMemberRows();
    }
    openModal("new-group-dialog");
  }

  function renderNewGroupMemberRows() {
    const box = $("#ng-members-rows");
    box.innerHTML = "";
    STATE.newGroupDraftMembers.forEach((m, idx) => {
      const sw = swById(m.swId) || STATE.softwares[0] || { id: "antigravity", models: [""], default_model: "" };
      const ngRes = resolveClientModelAndEffort(sw, m.model, m.effort);
      m.model = ngRes.model;
      m.effort = ngRes.effort;
      const row = document.createElement("div");
      row.className = "ng-member-row";
      row.innerHTML = `
        <span class="ng-id-cell">
          ${renderBrandAvatarHtml({ swId: m.swId, swObj: sw, model: m.model, fallbackText: m.name || "AI", size: "xs", extraClass: "ng-av-slot" })}
          <span class="ng-role-tag">${idx === 0 ? "群主" : `#${idx + 1}`}</span>
        </span>
        <input type="text" class="ng-name" value="${esc(m.name || (idx === 0 ? "群主" : ""))}" placeholder="${idx === 0 ? "群主" : "角色昵称"}">
        <input type="text" class="ng-role" value="${esc(m.roleTitle || "")}" placeholder="一句话主要职责">
        <span class="ng-picker-slot"></span>
        <select class="ng-perm">
          <option value="read" ${m.perm === "read" ? "selected" : ""}>只能看</option>
          <option value="write" ${m.perm === "write" ? "selected" : ""}>能改文件</option>
          <option value="exec" ${m.perm === "exec" ? "selected" : ""}>能跑命令</option>
        </select>
        ${
          idx === 0
            ? `<span class="role-pill" style="margin:0;text-align:center">统筹派活</span>`
            : `<select class="ng-rkind">
                <option value="worker" ${m.roleKind !== "pm" ? "selected" : ""}>执行/审查</option>
                <option value="pm" ${m.roleKind === "pm" ? "selected" : ""}>项目经理</option>
              </select>`
        }
        <select class="ng-wsmode" ${idx === 0 ? "disabled" : ""}>
          <option value="shared" ${m.workspaceMode !== "isolated" ? "selected" : ""}>共用主目录</option>
          <option value="isolated" ${m.workspaceMode === "isolated" ? "selected" : ""}>独立副本</option>
        </select>
        ${
          idx === 0
            ? `<span class="agent-meta-muted">保留</span>`
            : `<button type="button" class="ghost-xs-btn ng-del">删</button>`
        }
      `;
      $(".ng-picker-slot", row).appendChild(
        createModelEffortPicker({
          swId: m.swId,
          model: m.model,
          effort: m.effort,
          disabled: false,
          onChange: (next) => {
            m.swId = next.swId;
            m.model = next.model;
            m.effort = next.effort;
            const avEl = $(".ng-av-slot", row);
            if (avEl) {
              avEl.outerHTML = renderBrandAvatarHtml({
                swId: m.swId,
                swObj: swById(m.swId),
                model: m.model,
                fallbackText: m.name || "AI",
                size: "xs",
                extraClass: "ng-av-slot",
              });
            }
          },
        })
      );
      $(".ng-name", row).addEventListener("input", (e) => (m.name = e.target.value));
      $(".ng-perm", row).addEventListener("change", (e) => (m.perm = e.target.value));
      const rkSel = $(".ng-rkind", row);
      if (rkSel) {
        rkSel.addEventListener("change", (e) => {
          m.roleKind = e.target.value;
          if (m.roleKind === "pm") {
            if (!m.name || m.name === "代码核查" || m.name === "检查挑错") {
              m.name = "项目经理";
              $(".ng-name", row).value = "项目经理";
            }
            if (!m.roleTitle || m.roleTitle === "成员" || m.roleTitle === "检查挑错") {
              m.roleTitle = "跟进步骤进度与交付验收";
              $(".ng-role", row).value = m.roleTitle;
            }
          }
        });
      }
      $(".ng-wsmode", row).addEventListener("change", (e) => (m.workspaceMode = e.target.value));
      $(".ng-role", row).addEventListener("input", (e) => (m.roleTitle = e.target.value));
      const delB = $(".ng-del", row);
      if (delB) {
        delB.addEventListener("click", () => {
          STATE.newGroupDraftMembers.splice(idx, 1);
          renderNewGroupMemberRows();
        });
      }
      box.appendChild(row);
    });
  }

  function formatQuotaResetClock(ts, { compact = false } = {}) {
    const n = Number(ts || 0);
    if (!n || !Number.isFinite(n)) return "";
    const nowSec = Date.now() / 1000;
    const diff = Math.round(n - nowSec);
    if (diff <= 0) return "已到恢复时间";
    const dt = new Date(n * 1000);
    const nowDt = new Date(nowSec * 1000);
    const pad = (x) => String(x).padStart(2, "0");
    const sameDay =
      dt.getFullYear() === nowDt.getFullYear() &&
      dt.getMonth() === nowDt.getMonth() &&
      dt.getDate() === nowDt.getDate();
    const hm = `${pad(dt.getHours())}:${pad(dt.getMinutes())}`;
    const clockStr = sameDay ? hm : `${pad(dt.getMonth() + 1)}-${pad(dt.getDate())} ${hm}`;
    if (compact) return clockStr;
    const days = Math.floor(diff / 86400);
    const hours = Math.floor((diff % 86400) / 3600);
    const mins = Math.max(1, Math.floor((diff % 3600) / 60));
    let cd = "";
    if (days > 0) cd = hours > 0 ? `约 ${days} 天 ${hours} 小时后` : `约 ${days} 天后`;
    else if (hours > 0) cd = mins > 0 ? `约 ${hours} 小时 ${mins} 分后` : `约 ${hours} 小时后`;
    else cd = `约 ${mins} 分钟后`;
    return `${clockStr}（${cd}）`;
  }

  function formatQuotaCheckedTime(ts) {
    const n = Number(ts || 0);
    if (!n || !Number.isFinite(n)) return "";
    const diff = Math.max(0, Math.round(Date.now() / 1000 - n));
    if (diff < 60) return "刚刚更新";
    if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前更新`;
    const dt = new Date(n * 1000);
    const pad = (x) => String(x).padStart(2, "0");
    return `${pad(dt.getHours())}:${pad(dt.getMinutes())} 更新`;
  }

  function matchSoftwarePoolForModel(sw, modelName) {
    const q = (sw && sw.quota) || {};
    const pools = Array.isArray(q.pools) ? q.pools : [];
    if (!pools.length) return null;
    const mLow = String(modelName || "").trim().toLowerCase();
    if (!mLow) return pools[0];
    const direct = pools.find((p) => `${p.name || ""} ${p.models_desc || ""}`.toLowerCase().includes(mLow));
    if (direct) return direct;
    if (/(claude|sonnet|opus|haiku|gpt|\bo1\b|\bo3\b|\bo4\b)/i.test(mLow)) {
      const p3 = pools.find((p) => /(claude|gpt|3p)/i.test(`${p.name || ""} ${p.models_desc || ""}`));
      if (p3) return p3;
    }
    if (/(gemini|neon|carbon|helium|hydrogen|orchestrator|flash|pro)/i.test(mLow)) {
      const pg = pools.find((p) => /gemini/i.test(`${p.name || ""} ${p.models_desc || ""}`));
      if (pg) return pg;
    }
    return pools[0];
  }

  function buildMemberQuotaBadgeHtml(mSw, modelName) {
    if (!mSw || mSw.status !== "connected") return "";
    const q = mSw.quota || {};
    if (!q.supported || q.quota_kind !== "window_pct") return "";
    const pool = matchSoftwarePoolForModel(mSw, modelName);
    const target = pool || q;
    const st = target.state || q.state;
    const r5 = target.remaining_5h_pct;
    const r7 = target.remaining_7d_pct;
    const rst = target.next_reset_at || target.resets_5h_at || target.resets_7d_at;
    if (st === "exhausted" || target.window_5h_status === "blocked_by_weekly") {
      const rstClock = formatQuotaResetClock(rst, { compact: true });
      const label = rstClock ? `额度已满 · ${rstClock} 恢复` : "额度已满";
      return `<span class="member-quota-pill is-danger" title="点击左侧设置中心 → 模型与用量 查看详情">${esc(label)}</span>`;
    }
    if (st === "low") {
      const pct = r5 != null && !target.five_hour_disabled ? r5 : r7;
      if (pct != null) {
        return `<span class="member-quota-pill is-warn" title="当前窗口剩余额度偏低">余 ${pct}%</span>`;
      }
    }
    return "";
  }

  function buildSoftwareLeftQuotaSub(sw) {
    if (!sw || sw.status !== "connected") return "";
    const q = sw.quota || {};
    if (!q.supported) return "";
    if (q.quota_kind === "wallet_balance" && q.balance_text) {
      return ` · 余额 ${q.balance_text}`;
    }
    if (q.quota_kind === "window_pct") {
      if (q.state === "exhausted") {
        const rst = formatQuotaResetClock(q.next_reset_at || q.resets_5h_at || q.resets_7d_at, { compact: true });
        return rst ? ` · 已满(${rst}恢复)` : " · 额度已满";
      }
      if (q.state === "partial_exhausted") {
        return q.remaining_5h_pct != null ? ` · 5h余${q.remaining_5h_pct}%(部分池已满)` : " · 部分池已满";
      }
      if (q.five_hour_recovered) return " · 5小时已恢复";
      if (q.remaining_5h_pct != null) return ` · 5h余${q.remaining_5h_pct}%`;
      if (q.remaining_7d_pct != null) return ` · 7天余${q.remaining_7d_pct}%`;
    }
    return "";
  }

  function formatWindow5hBadge(status, recovered, disabled) {
    if (disabled || status === "blocked_by_weekly") {
      return `<span class="sw-quota-pill is-danger">周额度已满</span>`;
    }
    if (status === "exhausted") {
      return `<span class="sw-quota-pill is-danger">等待恢复</span>`;
    }
    if (recovered || status === "recovered") {
      return `<span class="sw-quota-pill is-ok">5 小时已恢复</span>`;
    }
    if (status === "active") {
      return `<span class="sw-quota-pill is-muted">窗口使用中</span>`;
    }
    return "";
  }

  function buildQuotaOverviewStripHtml(connectedList) {
    const supported = (connectedList || []).filter((s) => s.quota && s.quota.supported);
    if (!supported.length) return "";
    const chips = supported
      .map((s) => {
        const q = s.quota || {};
        let badgeCls = "is-ok";
        let summaryTxt = "";
        let subTxt = "";
        if (q.quota_kind === "wallet_balance") {
          badgeCls = q.state === "exhausted" ? "is-danger" : "is-ok";
          summaryTxt = `余额 ${q.balance_text || "可用"}`;
          subTxt = formatQuotaCheckedTime(q.checked_at) || "官方余额接口";
        } else if (q.quota_kind === "rpm_header") {
          const rl = q.rate_limit || {};
          badgeCls = q.state === "exhausted" ? "is-danger" : "is-muted";
          summaryTxt = q.state === "exhausted" ? "触发限流" : `余请求 ${rl.requests_remaining ?? "--"}`;
          subTxt = q.next_reset_at ? `恢复：${formatQuotaResetClock(q.next_reset_at)}` : formatQuotaCheckedTime(q.checked_at);
        } else if (Array.isArray(q.pools) && q.pools.length > 0) {
          badgeCls =
            q.state === "exhausted"
              ? "is-danger"
              : q.state === "partial_exhausted" || q.state === "low"
                ? "is-warn"
                : "is-ok";
          summaryTxt = q.pools
            .map((p) => {
              const shortNm = String(p.name || "").replace(/\s*models?/i, "").trim();
              if (p.state === "exhausted") return `${shortNm} 已满`;
              if (p.five_hour_recovered) return `${shortNm} 已恢复`;
              return `${shortNm} 5h:${p.remaining_5h_pct ?? "--"}%`;
            })
            .join(" · ");
          const nextRst = formatQuotaResetClock(q.next_reset_at);
          subTxt = nextRst ? `下次恢复：${nextRst}` : formatQuotaCheckedTime(q.checked_at);
        } else {
          badgeCls = q.state === "exhausted" ? "is-danger" : q.state === "low" ? "is-warn" : "is-ok";
          const s5 = q.five_hour_recovered
            ? "5小时已恢复"
            : q.remaining_5h_pct != null
              ? `5h 余 ${q.remaining_5h_pct}%`
              : "5h 未知";
          const s7 = q.remaining_7d_pct != null ? ` · 7天 余 ${q.remaining_7d_pct}%` : "";
          summaryTxt = `${s5}${s7}`;
          const rst = formatQuotaResetClock(q.resets_5h_at || q.next_reset_at);
          subTxt = rst ? `恢复：${rst}` : formatQuotaCheckedTime(q.checked_at);
        }
        return `
          <button type="button" class="sw-quota-chip ${badgeCls}" data-quota-swid="${esc(s.id)}">
            <div class="sw-quota-chip-top">
              <strong>${esc(s.name)}</strong>
              <span>${esc(summaryTxt)}</span>
            </div>
            ${subTxt ? `<div class="sw-quota-chip-sub">${esc(subTxt)}</div>` : ""}
          </button>
        `;
      })
      .join("");
    return `
      <div class="sw-quota-overview-wrap">
        <div class="sw-quota-overview-head">
          <span>已连接账号额度与恢复概览</span>
          <span class="mcard-meta">点击账号卡片查看详情</span>
        </div>
        <div class="sw-quota-overview-strip">${chips}</div>
      </div>
    `;
  }

  function openSoftwareManager(swId) {
    openSettingsCenter("models", { swId: swId || "" });
  }

  function renderSoftwareManager() {
    const left = $("#swmgr-left-list");
    const right = $("#swmgr-right-detail");
    if (!left || !right) return;
    left.innerHTML = "";

    const disconnList = getDisconnectedSoftwares();
    const disconnBanner = $("#swmgr-disconnect-banner");
    if (disconnBanner) {
      if (disconnList.length > 0) {
        disconnBanner.hidden = false;
        disconnBanner.innerHTML = `
          <div class="swmgr-disconnect-banner-head">
            <strong>有 ${disconnList.length} 款已连接软件已掉线</strong>
            <button type="button" class="ghost-xs-btn sw-dismiss-all-alerts">全部忽略</button>
          </div>
          <div class="swmgr-disconnect-items">
            ${disconnList
              .map((ds) => {
                const reason = (ds.extra && ds.extra.disconnected_reason) || ds.status_detail || "连接已断开，请重新登录";
                return `
                  <div class="swmgr-disconnect-item">
                    <span><strong>${esc(ds.name)}</strong> · ${esc(reason)}</span>
                    <div class="inline-btns">
                      <button type="button" class="primary-xs-btn sw-banner-focus" data-sw-id="${esc(ds.id)}">查看并重连</button>
                      <button type="button" class="ghost-xs-btn sw-banner-dismiss" data-sw-id="${esc(ds.id)}">忽略提醒</button>
                    </div>
                  </div>`;
              })
              .join("")}
          </div>
        `;
        $(".sw-dismiss-all-alerts", disconnBanner)?.addEventListener("click", async () => {
          const r = await api("/api/softwares/all/dismiss-alert", { method: "POST" });
          if (r.softwares) STATE.softwares = r.softwares;
          renderAll();
          renderSoftwareManager();
          toast("已清除全部掉线提醒");
        });
        $$(".sw-banner-focus", disconnBanner).forEach((btn) => {
          btn.addEventListener("click", () => {
            STATE.selectedSwMgrId = btn.dataset.swId || "";
            renderSoftwareManager();
          });
        });
        $$(".sw-banner-dismiss", disconnBanner).forEach((btn) => {
          btn.addEventListener("click", async () => {
            const sid = btn.dataset.swId;
            if (!sid) return;
            const r = await api(`/api/softwares/${sid}/dismiss-alert`, { method: "POST" });
            if (r.softwares) STATE.softwares = r.softwares;
            renderAll();
            renderSoftwareManager();
            toast("已忽略掉线提醒");
          });
        });
      } else {
        disconnBanner.hidden = true;
        disconnBanner.innerHTML = "";
      }
    }

    const connectedList = STATE.softwares.filter((s) => s.status === "connected");
    const sumBar = $("#swmgr-usage-summary-bar");
    if (sumBar) {
      const totalTok = STATE.softwares.reduce((acc, s) => acc + Number(s.usage_tokens || 0), 0);
      const ownerTok = STATE.softwares.reduce((acc, s) => acc + Number(s.owner_tokens || 0), 0);
      const cachedTok = STATE.softwares.reduce((acc, s) => acc + Number(s.cached_tokens || 0), 0);
      const grpList = (STATE.groups || []).filter((g) => Number(g.total_tokens || 0) > 0 || (g.members || []).some((m) => Number(m.usage_tokens || 0) > 0));
      const quotaOverviewHtml = buildQuotaOverviewStripHtml(connectedList);
      sumBar.innerHTML = `
        <div class="swmgr-usage-top-row">
          <div>
            <strong>本平台累计消耗：${fmtTok(totalTok)} Token</strong>
            <span class="muted-note"> · 其中群主协调 ${fmtTok(ownerTok)} Token${cachedTok > 0 ? ` · 缓存命中 ${fmtTok(cachedTok)} Token` : ""} · 已连接 ${connectedList.length} 款软件</span>
          </div>
          ${
            grpList.length > 0
              ? `<details class="thought-fold" style="margin:0"><summary>按协作组查看用量拆分（${grpList.length} 组）</summary><div class="usage-compact-grid" style="margin-top:8px">${grpList
                  .map((gu) => {
                    const gTotal =
                      Number(gu.total_tokens || 0) ||
                      (gu.members || []).reduce((a, m) => a + Number(m.usage_tokens || 0), 0);
                    const gOwner =
                      Number(gu.owner_tokens || 0) ||
                      (gu.members || []).filter((m) => m.is_owner).reduce((a, m) => a + Number(m.usage_tokens || 0), 0);
                    return `<div class="usage-sw-card"><div class="sw-metric-top"><strong>${esc(gu.name)}</strong><span>${fmtTok(gTotal)} Token</span></div><div class="mcard-meta">群主协调约 ${fmtTok(gOwner)} Token</div></div>`;
                  })
                  .join("")}</div></details>`
              : ""
          }
        </div>
        ${quotaOverviewHtml}
      `;
      $$(".sw-quota-chip", sumBar).forEach((chip) => {
        chip.addEventListener("click", () => {
          const sid = chip.dataset.quotaSwid;
          if (sid) {
            STATE.selectedSwMgrId = sid;
            renderSoftwareManager();
          }
        });
      });
    }

    const pendingList = sortSoftwaresByConnection(
      STATE.softwares.filter((s) => s.status !== "connected" && s.status !== "not_found")
    );
    const notFoundList = STATE.softwares.filter((s) => s.status === "not_found");
    if (!STATE.selectedSwMgrId || !STATE.softwares.some((s) => s.id === STATE.selectedSwMgrId)) {
      const defPick = connectedList[0] || pendingList[0] || STATE.softwares[0];
      STATE.selectedSwMgrId = defPick ? defPick.id : "";
    }

    const buildSwRow = (s) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = `group-nav-row${s.id === STATE.selectedSwMgrId ? " active" : ""}`;
      const isDisconn = isSoftwareDisconnectedAlert(s);
      const dot = s.status === "connected" ? "just_done" : isDisconn || s.status === "unavailable" ? "error" : s.status === "needs_login" ? "need_me" : "idle";
      const stTxt = s.status === "connected" ? "已连接" : isDisconn ? "已掉线" : s.status === "needs_login" ? "待登录" : s.status === "unavailable" ? "停服/不可用" : "未安装";
      const qSub = buildSoftwareLeftQuotaSub(s);
      const newCnt = ((s.extra && s.extra.newly_discovered_models) || []).length;
      b.innerHTML = `
        <span class="status-dot ${dot}"></span>
        <span class="group-nav-info">
          <div class="group-nav-name"><span class="sw-nav-title">${esc(s.name)}</span>${isDisconn ? `<span class="sw-disconnect-badge">掉线</span>` : ""}${newCnt > 0 ? `<span class="new-model-pill">+${newCnt} 新</span>` : ""}</div>
          <div class="group-nav-sub">${esc(stTxt + qSub)}</div>
        </span>
      `;
      b.addEventListener("click", () => {
        STATE.selectedSwMgrId = s.id;
        renderSoftwareManager();
      });
      return b;
    };

    const appendGroupLabel = (text, hasTopDivider) => {
      const lbl = document.createElement("div");
      lbl.className = `swmgr-group-label${hasTopDivider ? " has-top-divider" : ""}`;
      lbl.textContent = text;
      left.appendChild(lbl);
    };

    if (connectedList.length > 0) {
      appendGroupLabel(`已接入（${connectedList.length}）`, false);
      connectedList.forEach((s) => left.appendChild(buildSwRow(s)));
    }
    if (pendingList.length > 0) {
      appendGroupLabel(`尚未接入（${pendingList.length}）`, connectedList.length > 0);
      pendingList.forEach((s) => left.appendChild(buildSwRow(s)));
    }
    if (notFoundList.length > 0) {
      const fold = document.createElement("details");
      fold.className = "uninstalled-sw-fold";
      if (notFoundList.some((s) => s.id === STATE.selectedSwMgrId) || (connectedList.length === 0 && pendingList.length === 0)) fold.open = true;
      fold.innerHTML = `<summary>本机未检测到的其他支持软件（${notFoundList.length} 款）</summary><div class="form-stack" style="margin-top:4px"></div>`;
      const fBox = $("div", fold);
      notFoundList.forEach((s) => fBox.appendChild(buildSwRow(s)));
      left.appendChild(fold);
    }
    const dismissedList = Array.isArray(STATE.dismissedSoftwares) ? STATE.dismissedSoftwares : [];
    if (dismissedList.length > 0) {
      const dFold = document.createElement("details");
      dFold.className = "swmgr-dismissed-fold";
      dFold.innerHTML = `<summary>已隐藏的本机软件（${dismissedList.length} 款）</summary><div class="form-stack" style="margin-top:6px"></div>`;
      const dBox = $("div", dFold);
      dismissedList.forEach((ds) => {
        const row = document.createElement("div");
        row.className = "swmgr-dismissed-row";
        row.innerHTML = `<span>${esc(ds.name || ds.id)}</span><button type="button" class="ghost-xs-btn sw-btn-restore" data-sw-id="${esc(ds.id)}">恢复并检测</button>`;
        $(".sw-btn-restore", row)?.addEventListener("click", async () => {
          toast("正在检测该软件连接状态…");
          const r = await api(`/api/softwares/${ds.id}/restore`, { method: "POST" });
          if (r.softwares) STATE.softwares = r.softwares;
          if (Array.isArray(r.dismissed_softwares)) STATE.dismissedSoftwares = r.dismissed_softwares;
          STATE.selectedSwMgrId = ds.id;
          renderAll();
          renderSoftwareManager();
          toast(`已恢复 ${ds.name || ds.id} 并完成检测`);
        });
        dBox.appendChild(row);
      });
      left.appendChild(dFold);
    }

    const sw = swById(STATE.selectedSwMgrId);
    if (!sw) {
      right.innerHTML = `<div class="empty-hint">选择左侧软件查看连接详情</div>`;
      return;
    }
    const q = sw.quota || {};
    const progCls = (pct) => (pct <= 15 ? "low" : pct <= 35 ? "warn" : "");
    const checkedTxt = formatQuotaCheckedTime(q.checked_at);
    const srcLabelMap = {
      official_rpc: "官方实时数据",
      official_cli: "官方命令行读取",
      official_balance_api: "官方余额接口",
      header_observed: "接口响应头观测",
      error_parsed: "限流回报捕捉",
    };
    const srcLabel = srcLabelMap[q.source] || "";
    const reserveFloor = q.reserve_floor_pct != null ? Number(q.reserve_floor_pct) : 15;
    let quotaMainHtml = "";
    let reserveFloorHtml = "";

    if (q.supported && q.quota_kind === "wallet_balance") {
      quotaMainHtml = `
        <div class="sw-metric-card">
          <div class="sw-metric-top"><span>官方账户余额</span><span class="sw-metric-val">${esc(q.balance_text || "可用")}</span></div>
          <span class="mcard-meta">${esc([srcLabel, checkedTxt].filter(Boolean).join(" · ") || "按量计费账户")}</span>
        </div>`;
    } else if (q.supported && q.quota_kind === "rpm_header") {
      const rl = q.rate_limit || {};
      const rstTxt = formatQuotaResetClock(q.next_reset_at || rl.retry_after_at || rl.tokens_reset_at || rl.requests_reset_at);
      quotaMainHtml = `
        <div class="sw-metric-card">
          <div class="sw-metric-top"><span>接口并发限流状态</span><span class="sw-quota-pill ${q.state === "exhausted" ? "is-danger" : "is-ok"}">${q.state === "exhausted" ? "已触发限流" : "正常可用"}</span></div>
          <span class="mcard-meta">剩余请求：${rl.requests_remaining ?? "--"}${rl.requests_limit ? ` / ${rl.requests_limit}` : ""} · 剩余 Token：${rl.tokens_remaining ?? "--"}</span>
          ${rstTxt ? `<span class="mcard-meta">预计恢复：${esc(rstTxt)}</span>` : ""}
          ${checkedTxt ? `<span class="mcard-meta">${esc([srcLabel, checkedTxt].filter(Boolean).join(" · "))}</span>` : ""}
        </div>`;
    } else if (q.supported && q.quota_kind === "window_pct" && Array.isArray(q.pools) && q.pools.length > 0) {
      const poolCards = q.pools
        .map((p) => {
          const r5 = p.remaining_5h_pct;
          const r7 = p.remaining_7d_pct;
          const rst5 = formatQuotaResetClock(p.resets_5h_at);
          const rst7 = formatQuotaResetClock(p.resets_7d_at);
          const badge5 = formatWindow5hBadge(p.window_5h_status, p.five_hour_recovered, p.five_hour_disabled);
          return `
            <div class="sw-pool-card">
              <div class="sw-metric-top">
                <strong>${esc(p.name)}</strong>
                ${badge5}
              </div>
              ${p.models_desc ? `<div class="mcard-meta" style="margin-bottom:2px">${esc(p.models_desc)}</div>` : ""}
              <div class="sw-pool-row">
                <div class="sw-metric-top"><span>5 小时窗口</span><span class="sw-metric-val">${p.five_hour_disabled ? "停用（周限已满）" : r5 != null ? `${r5}%` : "--"}</span></div>
                ${!p.five_hour_disabled && r5 != null ? `<progress class="unitable-progress ${progCls(r5)}" max="100" value="${r5}" aria-label="5小时窗口剩余额度"></progress>` : ""}
                ${rst5 ? `<span class="mcard-meta">5 小时恢复：${esc(rst5)}</span>` : ""}
              </div>
              ${
                r7 != null
                  ? `<div class="sw-pool-row">
                       <div class="sw-metric-top"><span>7 天 / 周窗口</span><span class="sw-metric-val">${r7}%</span></div>
                       <progress class="unitable-progress ${progCls(r7)}" max="100" value="${r7}" aria-label="7天窗口剩余额度"></progress>
                       ${rst7 ? `<span class="mcard-meta">周额度恢复：${esc(rst7)}</span>` : ""}
                     </div>`
                  : ""
              }
            </div>
          `;
        })
        .join("");
      quotaMainHtml = `<div class="sw-pool-grid">${poolCards}</div>`;
      reserveFloorHtml = `
        <div class="sw-reserve-floor-row">
          <div class="sw-metric-top">
            <span>自动续跑保底预留余量（低于此值暂停自动续跑）</span>
            <strong class="sw-reserve-val">${reserveFloor}%</strong>
          </div>
          <input type="range" class="sw-reserve-slider" min="0" max="50" step="1" value="${reserveFloor}" aria-label="自动续跑保底预留余量百分比">
          <div class="mcard-meta">${esc([srcLabel, checkedTxt].filter(Boolean).join(" · "))}</div>
        </div>
      `;
    } else if (q.supported && q.quota_kind === "window_pct") {
      const p5 = q.remaining_5h_pct != null ? Number(q.remaining_5h_pct) : null;
      const p7 = q.remaining_7d_pct != null ? Number(q.remaining_7d_pct) : null;
      const rst5 = formatQuotaResetClock(q.resets_5h_at);
      const rst7 = formatQuotaResetClock(q.resets_7d_at);
      const badge5 = formatWindow5hBadge(q.window_5h_status, q.five_hour_recovered, q.five_hour_disabled);
      quotaMainHtml = `
        <div class="sw-metric-card">
          <div class="sw-metric-top"><span>5 小时窗口剩余 ${badge5}</span><span class="sw-metric-val">${p5 !== null ? `${p5}%` : "--"}</span></div>
          ${p5 !== null ? `<progress class="unitable-progress ${progCls(p5)}" max="100" value="${p5}" aria-label="5小时窗口剩余额度"></progress>` : ""}
          ${rst5 ? `<span class="mcard-meta">恢复时间：${esc(rst5)}</span>` : `<span class="mcard-meta">${q.five_hour_recovered ? "当前 5 小时窗口已恢复满额" : "官方未返回精确恢复时刻"}</span>`}
        </div>
        <div class="sw-metric-card">
          <div class="sw-metric-top"><span>7 天窗口剩余</span><span class="sw-metric-val">${p7 !== null ? `${p7}%` : "--"}</span></div>
          ${p7 !== null ? `<progress class="unitable-progress ${progCls(p7)}" max="100" value="${p7}" aria-label="7天窗口剩余额度"></progress>` : `<span class="mcard-meta">官方未返回 7 天刻度</span>`}
          ${rst7 ? `<span class="mcard-meta">恢复时间：${esc(rst7)}</span>` : ""}
        </div>`;
      reserveFloorHtml = `
        <div class="sw-reserve-floor-row">
          <div class="sw-metric-top">
            <span>自动续跑保底预留余量（低于此值暂停自动续跑）</span>
            <strong class="sw-reserve-val">${reserveFloor}%</strong>
          </div>
          <input type="range" class="sw-reserve-slider" min="0" max="50" step="1" value="${reserveFloor}" aria-label="自动续跑保底预留余量百分比">
          <div class="mcard-meta">${esc([srcLabel, checkedTxt].filter(Boolean).join(" · "))}</div>
        </div>
      `;
    } else {
      quotaMainHtml = `<div class="sw-metric-card"><div class="sw-metric-top"><span>官方账号额度</span><span class="agent-meta-muted">暂不支持读取</span></div><span class="mcard-meta">该软件暂不支持官方额度或恢复窗口读取</span></div>`;
    }
    const quotaHtml = `
      <div class="sw-compact-metrics">
        ${quotaMainHtml}
        <div class="sw-metric-card">
          <div class="sw-metric-top"><span>本平台累计新增</span><span class="sw-metric-val">${fmtTok(sw.usage_tokens || 0)} Token</span></div>
          <span class="mcard-meta">群主协调 ${fmtTok(sw.owner_tokens || 0)}${sw.cached_tokens ? ` · 缓存命中 ${fmtTok(sw.cached_tokens)}` : ""}</span>
        </div>
      </div>
      ${reserveFloorHtml}`;

    const enabledSet = new Set(sw.enabled_models && sw.enabled_models.length ? sw.enabled_models : sw.models || []);
    const newModelsSet = new Set((sw.extra && sw.extra.newly_discovered_models) || []);
    const activeMembers = sw.members || [];
    const supportsKeyOverride = ["claude-code", "gemini-cli", "grok", "workbuddy"].includes(sw.id) || sw.kind === "openai_api";
    const maskedKey = sw.extra && sw.extra.api_key_masked ? `（已保存：${sw.extra.api_key_masked}）` : "";
    const availModes = (sw.extra && sw.extra.available_modes) || [];
    const availHosts = (sw.extra && sw.extra.available_hosts) || [];
    const curMode = (sw.extra && sw.extra.preferred_mode) || sw.kind;
    const curHost = (sw.extra && sw.extra.browser_host) || "chrome_daily_cdp";
    const modeLabelMap = {
      acp: "后台标准协议连接（推荐）",
      desktop_cdp: "连接桌面软件聊天框",
      pty_cli: "连接官方终端工具",
    };
    const hostLabelMap = {
      chrome_daily_cdp: "直连日常 Chrome（推荐，免重登）",
      local_chrome_cdp: "共享独立 Chrome 窗口（共用 Google 登录）",
      antigravity_browser: "复用 Antigravity 内置浏览器（旧模式）",
    };
    const loginBtnLabel =
      sw.kind === "desktop_cdp"
        ? "启动并连接桌面端"
        : sw.kind === "web_browser"
          ? "打开浏览器登录"
          : "去登录";
    const showLoginBtn =
      sw.kind === "web_browser" ||
      (sw.kind === "desktop_cdp" && sw.status !== "connected") ||
      (sw.status !== "connected" && sw.status !== "not_found");
    const addrDisplay =
      (sw.extra && sw.extra.target_url) ||
      sw.binary_path ||
      (sw.extra && sw.extra.base_url) ||
      "未检测到";
    const canEditCustomConn =
      String(sw.id || "").startsWith("custom-") ||
      ["openai_api", "web_browser", "custom_cli", "desktop_cdp"].includes(sw.kind);
    const intelItem =
      ((STATE.assets && STATE.assets.model_intelligence) || []).find((it) => it.sw_id === sw.id) || null;
    const intelTips = (intelItem && intelItem.builtin_tips) || [];
    const userTips = (intelItem && intelItem.user_tips) || [];

    const showCheckBtn = sw.status !== "not_found";
    const checkBtnLabel = sw.status === "connected" ? "刷新此软件" : isSoftwareDisconnectedAlert(sw) ? "重新检测连接" : "测试并连接";
    const swIsDisconn = isSoftwareDisconnectedAlert(sw);
    const swDisconnReason = (sw.extra && sw.extra.disconnected_reason) || sw.status_detail || "连接已断开，请重新登录";

    right.innerHTML = `
      <div class="side-card-head-flex">
        <div>
          <h3 style="margin:0">${esc(sw.name)}</h3>
          <div class="mcard-meta">路径 / 地址：${esc(addrDisplay)}</div>
          <div class="mcard-meta">连接类型：${esc(sw.connection_kind_label || sw.kind)} · 状态：${esc(sw.status_detail || "")}</div>
        </div>
        <div class="inline-btns">
          ${showCheckBtn ? `<button type="button" class="${sw.status === "connected" ? "ghost-xs-btn" : "secondary-xs-btn"} sw-btn-check">${esc(checkBtnLabel)}</button>` : ""}
          ${showLoginBtn ? `<button type="button" class="primary-xs-btn sw-btn-login">${esc(loginBtnLabel)}</button>` : ""}
          ${canEditCustomConn ? `<button type="button" class="ghost-xs-btn sw-btn-edit-conn">编辑连接与模型列表</button>` : ""}
          <button type="button" class="warn-xs-btn sw-btn-remove">移除此软件</button>
        </div>
      </div>
      ${
        swIsDisconn
          ? `<div class="sw-detail-disconnect-alert">
               <span><strong>${esc(sw.name)} 此前已连接，但现在已掉线：${esc(swDisconnReason)}</strong></span>
               <div class="inline-btns">
                 <button type="button" class="primary-xs-btn sw-detail-recheck">重新检测连接</button>
                 <button type="button" class="ghost-xs-btn sw-detail-dismiss-alert">忽略此提醒</button>
               </div>
             </div>`
          : ""
      }
      ${
        canEditCustomConn
          ? `<div class="inline-edit-card sw-edit-conn-drawer" hidden>
               <div class="grid-2col">
                 <label class="form-field"><span>显示名称</span><input type="text" class="sw-ed-name" value="${esc(sw.name || "")}"></label>
                 <label class="form-field"><span>接口地址 / 网址 / 程序路径</span><input type="text" class="sw-ed-addr" value="${esc(addrDisplay === "未检测到" ? "" : addrDisplay)}"></label>
               </div>
               <label class="form-field">
                 <span>全部可用模型列表（逗号分隔，保存后在下方勾选显示项）</span>
                 <input type="text" class="sw-ed-models" value="${esc((sw.models || []).join(", "))}">
               </label>
               <div class="inline-btns">
                 <button type="button" class="primary-xs-btn sw-ed-save">保存修改</button>
                 <button type="button" class="ghost-xs-btn sw-ed-cancel">收起</button>
               </div>
             </div>`
          : ""
      }
      ${quotaHtml}
      ${
        availModes.length > 1
          ? `<label class="form-field">
               <span>连接方式</span>
               <select class="sw-conn-mode-sel">
                 ${availModes.map((m) => `<option value="${esc(m)}" ${m === curMode ? "selected" : ""}>${esc(modeLabelMap[m] || m)}</option>`).join("")}
               </select>
             </label>`
          : ""
      }
      ${
        availHosts.length > 1
          ? `<label class="form-field">
               <span>浏览器连接方式</span>
               <select class="sw-browser-host-sel">
                 ${availHosts.map((h) => `<option value="${esc(h)}" ${h === curHost ? "selected" : ""}>${esc(hostLabelMap[h] || h)}</option>`).join("")}
               </select>
             </label>`
          : ""
      }
      ${
        sw.kind === "openai_api"
          ? `<label class="form-field">
               <span>接口格式（支持 OpenAI 兼容与 Claude 原生格式）</span>
               <select class="sw-api-format-sel">
                 <option value="auto" ${((sw.extra && sw.extra.api_format) || "auto") === "auto" ? "selected" : ""}>自动识别（按地址判断）</option>
                 <option value="openai" ${(sw.extra && sw.extra.api_format) === "openai" ? "selected" : ""}>OpenAI 兼容格式（/chat/completions）</option>
                 <option value="anthropic" ${(sw.extra && sw.extra.api_format) === "anthropic" ? "selected" : ""}>Claude 原生格式（/messages）</option>
               </select>
             </label>`
          : ""
      }
      ${
        supportsKeyOverride
          ? `<label class="form-field">
               <span>可选接口密钥 ${esc(maskedKey)}</span>
               <div class="input-with-btn">
                 <input type="password" class="sw-api-key-inp" placeholder="填入或更换该软件 API Key（本机保存）">
                 <button type="button" class="secondary-xs-btn sw-save-key">保存密钥并连接</button>
               </div>
             </label>`
          : ""
      }
      <label class="form-field">
        <span>默认模型</span>
        <select class="sw-def-model">
          ${(sw.models || []).map((md) => `<option value="${esc(md)}" ${md === sw.default_model ? "selected" : ""}>${esc(formatModelShortLabel(md))}</option>`).join("")}
        </select>
      </label>
      <div class="plan-sec-box">
        <strong>勾选在新建群与成员下拉菜单里显示的模型（共 ${(sw.models || []).length} 个，上游新模型会自动勾选）</strong>
        ${
          (sw.models || []).length > 10
            ? `<div class="sw-models-filter-row">
                 <input type="search" class="sw-models-search" placeholder="筛选模型名称…" aria-label="筛选模型名称">
                 <button type="button" class="ghost-xs-btn sw-m-sel-all">全选可见</button>
                 <button type="button" class="ghost-xs-btn sw-m-sel-none">取消可见</button>
               </div>`
            : ""
        }
        <div class="sw-models-checks">
          ${(sw.models || [])
            .map(
              (md) => `<label class="check-field sw-m-item" data-model-hay="${esc(`${md} ${formatModelShortLabel(md)}`.toLowerCase())}"><input type="checkbox" class="sw-m-chk" value="${esc(md)}" ${enabledSet.has(md) ? "checked" : ""}><span>${esc(formatModelShortLabel(md))}${newModelsSet.has(md) ? '<span class="new-model-pill">新</span>' : ""}</span></label>`
            )
            .join("")}
        </div>
        <button type="button" class="primary-xs-btn sw-save-models" style="align-self:flex-start">保存模型配置</button>
      </div>
      <div class="plan-sec-box">
        <strong>当前正在使用此软件的协作组成员（${activeMembers.length} 个）</strong>
        ${(() => {
          if (activeMembers.length === 0) return `<div class="muted-note">暂无成员使用此软件</div>`;
          const stMap = {
            idle: "空闲",
            running: "正在回复",
            waiting_write: "等待写文件",
            waiting_approval: "等待审批",
            paused: "已暂停",
            disconnected: "未连接",
            interrupted: "已中断",
            error: "出错",
            stopped: "已停止",
          };
          const renderMemberRow = (am) => {
            const stCn = stMap[am.state] || am.state || "空闲";
            const mdl = formatModelShortLabel(am.model);
            return `<div class="consensus-row sw-member-row"><span>${esc(am.group_name)} · <strong>${esc(am.name)}</strong>（${esc(mdl)} · ${esc(stCn)}）</span><button type="button" class="ghost-xs-btn sw-jump-grp" data-gid="${esc(am.group_id)}">进入该群</button></div>`;
          };
          if (activeMembers.length <= 6) {
            return activeMembers.map(renderMemberRow).join("");
          }
          const visibleRows = activeMembers.slice(0, 5).map(renderMemberRow).join("");
          const hiddenRows = activeMembers.slice(5).map(renderMemberRow).join("");
          return `${visibleRows}<details class="thought-fold sw-members-more-fold"><summary>展开其余 ${activeMembers.length - 5} 个协作组成员</summary><div class="form-stack" style="margin-top:6px">${hiddenRows}</div></details>`;
        })()}
      </div>
      <details class="thought-fold">
        <summary>该软件特点与个人使用备注（${userTips.length > 0 ? `已记 ${userTips.length} 条经验 · ` : ""}管家与群主选人自动参考）</summary>
        <div class="form-stack" style="margin-top:8px">
          ${intelTips.length ? `<ul class="plain-bullet-list">${intelTips.map((t) => `<li>${esc(t)}</li>`).join("")}</ul>` : ""}
          ${userTips
            .map(
              (ut) => `<div class="consensus-row" style="display:flex;justify-content:space-between;align-items:center;gap:8px"><span>个人经验：${esc(ut.text)}</span><button type="button" class="ghost-xs-btn sw-ut-del" data-tip-id="${esc(ut.id)}">删除</button></div>`
            )
            .join("")}
          <div class="input-with-btn">
            <input type="text" class="sw-ut-inp" placeholder="补充一条你对 ${esc(sw.name)} 的使用经验…">
            <button type="button" class="secondary-xs-btn sw-ut-add">+ 记录经验</button>
          </div>
        </div>
      </details>
    `;

    const reserveSlider = $(".sw-reserve-slider", right);
    const reserveValEl = $(".sw-reserve-val", right);
    if (reserveSlider) {
      reserveSlider.addEventListener("input", () => {
        if (reserveValEl) reserveValEl.textContent = `${reserveSlider.value}%`;
      });
      reserveSlider.addEventListener("change", async () => {
        const pct = Number(reserveSlider.value);
        try {
          const r = await api(`/api/softwares/${encodeURIComponent(sw.id)}/quota-config`, {
            method: "PATCH",
            body: { reserve_floor_pct: pct },
          });
          if (r.softwares) STATE.softwares = r.softwares;
          toast(`已将 ${sw.name} 的自动续跑保底余量设为 ${pct}%`);
        } catch (err) {
          toast(err.message || "保底余量保存失败");
        }
      });
    }

    const edConnDrawer = $(".sw-edit-conn-drawer", right);
    $(".sw-btn-edit-conn", right)?.addEventListener("click", () => {
      if (edConnDrawer) edConnDrawer.hidden = !edConnDrawer.hidden;
    });
    $(".sw-ed-cancel", right)?.addEventListener("click", () => {
      if (edConnDrawer) edConnDrawer.hidden = true;
    });
    $(".sw-models-search", right)?.addEventListener("input", (ev) => {
      const q = (ev.target.value || "").trim().toLowerCase();
      $$(".sw-m-item", right).forEach((row) => {
        row.hidden = Boolean(q && !(row.dataset.modelHay || "").includes(q));
      });
    });
    $(".sw-m-sel-all", right)?.addEventListener("click", () => {
      $$(".sw-m-item:not([hidden]) .sw-m-chk", right).forEach((chk) => {
        chk.checked = true;
      });
      setFormDirtyState("swModels", true, $(".sw-save-models", right));
    });
    $(".sw-m-sel-none", right)?.addEventListener("click", () => {
      $$(".sw-m-item:not([hidden]) .sw-m-chk", right).forEach((chk) => {
        chk.checked = false;
      });
      setFormDirtyState("swModels", true, $(".sw-save-models", right));
    });

    $(".sw-ed-save", right)?.addEventListener("click", (ev) =>
      runInlineBtnFeedback(ev.currentTarget, { busyText: "保存中…", doneText: "✓ 已保存", holdMs: 900 }, async () => {
        const nextName = ($(".sw-ed-name", right)?.value || "").trim() || sw.name;
        const nextAddr = ($(".sw-ed-addr", right)?.value || "").trim();
        const nextModels = ($(".sw-ed-models", right)?.value || "")
          .split(/[,，\n]/)
          .map((x) => x.trim())
          .filter(Boolean);
        const patchBody = { name: nextName };
        if (nextModels.length) patchBody.models = nextModels;
        if (sw.kind === "openai_api") patchBody.base_url = nextAddr;
        else if (sw.kind === "web_browser") patchBody.target_url = nextAddr;
        else patchBody.binary_path = nextAddr;
        const r = await api(`/api/softwares/${sw.id}`, { method: "PATCH", body: patchBody });
        if (r.softwares) STATE.softwares = r.softwares;
        renderAll();
        renderSoftwareManager();
        toast("已更新软件连接信息与模型列表");
      })
    );

    $$(".sw-ut-del", right).forEach((b) => {
      b.addEventListener("click", async () => {
        const r = await api(`/api/model-tips/${b.dataset.tipId}`, { method: "DELETE" });
        if (r.assets) STATE.assets = r.assets;
        renderSoftwareManager();
      });
    });
    $(".sw-ut-add", right)?.addEventListener("click", (ev) => {
      const txt = ($(".sw-ut-inp", right)?.value || "").trim();
      if (!txt) return;
      runInlineBtnFeedback(ev.currentTarget, { busyText: "记录中…", doneText: "✓ 已记录", holdMs: 800 }, async () => {
        const r = await api("/api/model-tips", { method: "POST", body: { sw_id: sw.id, text: txt } });
        if (r.assets) STATE.assets = r.assets;
        renderSoftwareManager();
        toast("已记录软件使用经验");
      });
    });

    $$(".sw-jump-grp", right).forEach((jb) => {
      jb.addEventListener("click", () => {
        const gid = jb.dataset.gid;
        if (gid) switchToGroup(gid);
      });
    });

    const runSingleSoftwareCheck = async () => {
      toast("正在检测该软件连接状态…");
      const r = await api(`/api/softwares/${sw.id}/check`, { method: "POST" });
      if (r.softwares) STATE.softwares = r.softwares;
      if (Array.isArray(r.dismissed_softwares)) STATE.dismissedSoftwares = r.dismissed_softwares;
      renderAll();
      renderSoftwareManager();
      const checked = r.software || swById(sw.id);
      if (checked && checked.status === "connected") {
        toast(`${checked.name} 已连接成功`);
      } else if (checked) {
        toast(`${checked.name} 尚未连上：${checked.status_detail || "请先完成登录或密钥配置"}`, 4500);
      }
    };
    $(".sw-btn-check", right)?.addEventListener("click", runSingleSoftwareCheck);
    $(".sw-detail-recheck", right)?.addEventListener("click", runSingleSoftwareCheck);
    $(".sw-detail-dismiss-alert", right)?.addEventListener("click", async () => {
      const r = await api(`/api/softwares/${sw.id}/dismiss-alert`, { method: "POST" });
      if (r.softwares) STATE.softwares = r.softwares;
      renderAll();
      renderSoftwareManager();
      toast("已忽略掉线提醒");
    });

    const saveKeyB = $(".sw-save-key", right);
    if (saveKeyB) {
      saveKeyB.addEventListener("click", async () => {
        const keyVal = ($(".sw-api-key-inp", right)?.value || "").trim();
        await api(`/api/softwares/${sw.id}`, { method: "PATCH", body: { api_key: keyVal } });
        const checkRes = await api(`/api/softwares/${sw.id}/check`, { method: "POST" });
        if (checkRes.softwares) STATE.softwares = checkRes.softwares;
        renderAll();
        renderSoftwareManager();
        toast("已保存密钥并刷新模型与连接状态");
      });
    }

    const modeSel = $(".sw-conn-mode-sel", right);
    if (modeSel) {
      modeSel.addEventListener("change", async () => {
        const r = await api(`/api/softwares/${sw.id}`, {
          method: "PATCH",
          body: { preferred_mode: modeSel.value },
        });
        STATE.softwares = r.softwares || STATE.softwares;
        renderAll();
        renderSoftwareManager();
        toast("已切换连接方式");
      });
    }

    const apiFmtSel = $(".sw-api-format-sel", right);
    if (apiFmtSel) {
      apiFmtSel.addEventListener("change", async () => {
        const r = await api(`/api/softwares/${sw.id}`, {
          method: "PATCH",
          body: { api_format: apiFmtSel.value },
        });
        STATE.softwares = r.softwares || STATE.softwares;
        renderAll();
        renderSoftwareManager();
        toast("已切换推理 API 接口格式并刷新连接");
      });
    }

    const hostSel = $(".sw-browser-host-sel", right);
    if (hostSel) {
      hostSel.addEventListener("change", async () => {
        const r = await api(`/api/softwares/${sw.id}`, {
          method: "PATCH",
          body: { browser_host: hostSel.value },
        });
        STATE.softwares = r.softwares || STATE.softwares;
        renderAll();
        renderSoftwareManager();
        toast("已切换浏览器执行环境");
      });
    }

    const loginB = $(".sw-btn-login", right);
    if (loginB) {
      loginB.addEventListener("click", async () => {
        const r = await api(`/api/softwares/${sw.id}/login`, { method: "POST" });
        if (r.softwares) {
          STATE.softwares = r.softwares;
          renderAll();
          renderSoftwareManager();
        }
        toast(r.hint || "请在客户端或浏览器登录后点测试并连接", 4500);
      });
    }

    const swSaveBtn = $(".sw-save-models", right);
    setFormDirtyState("swModels", false, swSaveBtn);
    $$(".sw-m-chk, .sw-def-model", right).forEach((el) => {
      el.addEventListener("change", () => setFormDirtyState("swModels", true, swSaveBtn));
    });
    swSaveBtn.addEventListener("click", async () => {
      await runInlineBtnFeedback(swSaveBtn, { busyText: "保存中…", doneText: "✓ 已保存", holdMs: 1500 }, async () => {
        const enabled = $$(".sw-m-chk:checked", right).map((c) => c.value);
        const defModel = $(".sw-def-model", right).value;
        const r = await api(`/api/softwares/${sw.id}`, {
          method: "PATCH",
          body: { default_model: defModel, enabled_models: enabled.length ? enabled : [defModel] },
        });
        STATE.softwares = r.softwares;
        setFormDirtyState("swModels", false, swSaveBtn);
        renderLeftSidebar();
        renderButlerHeaderSelectors();
      });
    });

    // U-18: Inline explicit choice when removing software with active members
    $(".sw-btn-remove", right).addEventListener("click", async () => {
      const buttons =
        activeMembers.length > 0
          ? [
              { id: "cancel", label: "取消", cls: "ghost-sm-btn" },
              { id: "pause", label: "移除软件，相关成员先暂停保留", cls: "primary-xs-btn" },
              { id: "remove", label: "移除软件并把非群主成员移出群", cls: "warn-xs-btn" },
            ]
          : [
              { id: "cancel", label: "取消", cls: "ghost-sm-btn" },
              { id: "pause", label: "确认移除", cls: "warn-xs-btn" },
            ];
      const ans = await showInlineAction({
        title: `移除软件「${sw.name}」`,
        description:
          activeMembers.length > 0
            ? `当前有 ${activeMembers.length} 个群内成员正在使用此软件，请选择成员处理方式：`
            : "移除后后台不再自动检测，随时可在下方「已隐藏的本机软件」中找回。",
        buttons,
      });
      if (ans.choice === "pause" || ans.choice === "remove") {
        const r = await api(`/api/softwares/${sw.id}?member_action=${ans.choice}`, { method: "DELETE" });
        STATE.softwares = r.softwares;
        if (Array.isArray(r.dismissed_softwares)) STATE.dismissedSoftwares = r.dismissed_softwares;
        const firstAfterDel = sortSoftwaresByConnection(STATE.softwares)[0];
        STATE.selectedSwMgrId = (firstAfterDel && firstAfterDel.id) || "";
        renderAll();
        renderSoftwareManager();
        toast("已移除软件");
      }
    });
  }

  function openMemberSettingsModal(memberId) {
    const g = currentGroup();
    if (!g) return;
    const m = (g.members || []).find((x) => x.id === memberId);
    if (!m) return;
    const sw = swById(m.sw_id);
    const isArchived = Boolean(g.archived);
    const roleTpls = STATE.templates.filter((t) => t.category === (m.is_owner ? "owner" : "role"));
    const modBadge = formatCompactModelAndEffort(m.model, m.effort, sw);
    const cleanDuty = formatDisplayDuty(m.role_title, m);

    $("#mset-title").innerHTML = `<span class="mset-title-wrap">${renderBrandAvatarHtml({
      swId: m.sw_id,
      swObj: sw,
      model: m.model,
      fallbackText: m.name,
      size: "sm",
      memberObj: m,
    })}<span>成员设置：${esc(m.name)}</span>${
      m.is_owner && m.name !== "群主" ? `<span class="identity-pill is-owner">群主</span>` : ""
    }${m.role_kind === "pm" && m.name !== "项目经理" ? `<span class="identity-pill is-pm">项目经理</span>` : ""}${
      modBadge.label ? `<span class="model-short-pill">${esc(modBadge.label)}</span>` : ""
    }${isArchived ? `<span class="state-micro-pill is-removed">已归档 · 只读</span>` : ""}</span>`;
    const body = $("#mset-body");
    body.innerHTML = `
      ${isArchived ? `<div class="mset-readonly-banner">当前协作组已归档，成员设置处于只读查看模式；仍可查看历史对话记录或在原软件中打开。</div>` : ""}
      <div class="grid-2col">
        <label class="form-field"><span>群内角色昵称（用于 @ 点名）</span><input type="text" id="ms-name" value="${esc(m.name)}" placeholder="${m.is_owner ? "群主" : "如：UIUX分析 / 前端开发"}" autocorrect="off" autocapitalize="none" spellcheck="false"></label>
        <label class="form-field"><span>一句话主要职责（展示在消息头与成员列表）</span><input type="text" id="ms-role" value="${esc(cleanDuty || m.role_title || "")}" placeholder="${m.is_owner ? "如：统筹需求拆解、分工与验收" : "如：梳理页面流程与交互体验"}"></label>
      </div>
      <div class="grid-2col">
        <label class="form-field">
          <span>所属 AI 软件（群主与成员均可切换）</span>
          <select id="ms-sw">${sortSoftwaresByConnection(STATE.softwares)
            .map((s) => `<option value="${esc(s.id)}" ${s.id === m.sw_id ? "selected" : ""}>${esc(s.name)}${s.status === "connected" ? "" : " (未连)"}</option>`)
            .join("")}</select>
        </label>
        <label class="form-field">
          <span>当前模型（切换后下一轮生效）</span>
          <select id="ms-model"></select>
        </label>
      </div>
      <div id="ms-model-hint" class="member-model-hint-bar" hidden></div>
      <label class="checkbox-inline" style="margin-top:4px;font-size:12px">
        <input type="checkbox" id="ms-ma-enabled" ${m.model_adaptation_enabled !== false ? "checked" : ""}>
        <span>本成员启用「模型注意事项」（默认开启，换模型时自动切换对应提醒）</span>
      </label>
      <div class="grid-2col">
        <label class="form-field">
          <span>推理档位</span>
          <select id="ms-effort"></select>
        </label>
        <label class="form-field">
          <span>能做什么（成员权限硬限制）</span>
          <select id="ms-perm">
            <option value="read" ${m.perm === "read" ? "selected" : ""}>只能看</option>
            <option value="write" ${m.perm === "write" ? "selected" : ""}>能改文件</option>
            <option value="exec" ${m.perm === "exec" ? "selected" : ""}>能执行命令（危险命令仍问我）</option>
          </select>
        </label>
      </div>
      ${
        m.is_owner
          ? ""
          : `<div class="uc-member-perm-box">
               <label class="checkbox-inline" style="font-size:12.5px">
                 <input type="checkbox" id="ms-direct-contact-en" ${m.direct_user_contact_scope && m.direct_user_contact_scope !== "none" ? "checked" : ""}>
                 <span><strong>允许直接联系用户</strong>（普通成员默认关闭，仅个别长期汇报角色按需开启）</span>
               </label>
               <div id="ms-direct-contact-scope-wrap" class="uc-member-scope-row" ${m.direct_user_contact_scope && m.direct_user_contact_scope !== "none" ? "" : "hidden"}>
                 <label class="form-field" style="margin:0;flex:1">
                   <span>允许联系范围</span>
                   <select id="ms-direct-contact-scope">
                     <option value="desktop" ${m.direct_user_contact_scope === "desktop" ? "selected" : ""}>仅本机桌面提醒</option>
                     <option value="all" ${m.direct_user_contact_scope === "all" ? "selected" : ""}>本机与远程渠道（如微信）</option>
                   </select>
                 </label>
               </div>
               <div class="muted-note" style="margin-top:4px">开启后，该成员向你发出的消息及你的远程回复，都会完整留存在当前协作组聊天记录里。</div>
             </div>`
      }
      <div class="grid-2col">
        <label class="form-field">
          <span>群消息接收范围</span>
          <select id="ms-scope">
            <option value="related" ${m.msg_scope !== "full" ? "selected" : ""}>只收相关消息，其余超300字自动折叠（省额度）</option>
            <option value="full" ${m.msg_scope === "full" ? "selected" : ""}>接收群里每条消息完整内容（适合小组负责人）</option>
          </select>
        </label>
        <label class="form-field">
          <span>角色分工类型</span>
          <select id="ms-rkind" ${m.is_owner ? "disabled" : ""}>
            ${m.is_owner ? `<option value="owner" selected>群主（固定）</option>` : ""}
            <option value="worker" ${!m.is_owner && m.role_kind !== "pm" ? "selected" : ""}>执行 / 审查成员</option>
            <option value="pm" ${!m.is_owner && m.role_kind === "pm" ? "selected" : ""}>项目经理（专责跟进进度与催办）</option>
          </select>
        </label>
      </div>
      <label class="form-field">
        <span>工作目录方式（多写作者并行选独立副本）</span>
        <select id="ms-wsmode" ${m.is_owner ? "disabled" : ""}>
          <option value="shared" ${m.workspace_mode !== "isolated" ? "selected" : ""}>共用项目主文件夹</option>
          <option value="isolated" ${m.workspace_mode === "isolated" ? "selected" : ""}>独立工作副本（并行改文件不互锁）</option>
        </select>
      </label>
      <label class="form-field">
        <span>套用预设填充 System Prompt（可选）</span>
        <select id="ms-tpl">
          <option value="">保持当前 System Prompt</option>
          ${roleTpls.map((t) => `<option value="${esc(t.id)}">${esc(t.name)}</option>`).join("")}
        </select>
      </label>
      <label class="form-field">
        <span>职责说明（你可改）</span>
        <textarea id="ms-prompt" rows="3">${esc(m.role_prompt || "")}</textarea>
      </label>
      <div id="ms-v4-extra-slot" class="form-stack"></div>
      <details class="thought-fold">
        <summary>查看平台默认协作规则（只读，成员入群首轮自动发一次）</summary>
        <div style="margin-top:6px;white-space:pre-wrap">${esc(STATE.groupRulesText)}</div>
      </details>
    `;
    const msetFoot = $("#mset-foot");
    if (msetFoot) {
      msetFoot.innerHTML = `
        <div class="inline-btns" style="flex-wrap:wrap">
          ${isArchived ? "" : `<button type="button" class="ghost-sm-btn" id="ms-btn-pause">${m.state === "paused" ? "恢复接收消息" : "暂停该成员"}</button>`}
          <button type="button" class="ghost-sm-btn" id="ms-btn-dialogs">查看全部对话记录</button>
          <button type="button" class="ghost-sm-btn" id="ms-btn-native">在原软件中打开</button>
          ${m.is_owner || isArchived ? "" : `<button type="button" class="warn-sm-btn" id="ms-btn-remove">移出本协作组</button>`}
        </div>
        ${isArchived ? `<button type="button" class="ghost-sm-btn" data-close-dialog="member-settings-dialog">关闭</button>` : `<button type="button" class="primary-send-btn" id="ms-btn-save">保存设置</button>`}
      `;
    }
    const msetDlg = $("#member-settings-dialog");

    const syncMsModelAndEffort = (swIdVal, preferredModel, preferredEffort) => {
      const nsw = swById(swIdVal);
      const res = resolveClientModelAndEffort(nsw, preferredModel, preferredEffort);
      const specs = res.specs.length ? res.specs : [{ id: res.model, label: res.model, efforts: [], variant_map: {} }];
      const mSelEl = $("#ms-model", body);
      const eSelEl = $("#ms-effort", body);
      mSelEl.innerHTML = specs
        .map((sp) => `<option value="${esc(sp.id)}" ${sp.id === res.spec.id ? "selected" : ""}>${esc(formatModelShortLabel(sp.label || sp.id))}</option>`)
        .join("");
      const syncEffortOnly = () => {
        const curSp = specs.find((x) => x.id === mSelEl.value) || specs[0];
        if (curSp && curSp.efforts && curSp.efforts.length >= 2) {
          eSelEl.disabled = false;
          const curE = curSp.efforts.some((x) => x.id === eSelEl.value)
            ? eSelEl.value
            : curSp.efforts.some((x) => x.id === res.effort)
            ? res.effort
            : curSp.default_effort || curSp.efforts[0].id;
          eSelEl.innerHTML = curSp.efforts
            .map((eo) => `<option value="${esc(eo.id)}" ${eo.id === curE ? "selected" : ""}>${esc((EFFORT_UI_META[eo.id] && EFFORT_UI_META[eo.id].full) || eo.label)}</option>`)
            .join("");
        } else {
          eSelEl.disabled = true;
          eSelEl.innerHTML = `<option value="">固定档位（无需手动调节）</option>`;
        }
        window.UniTableWorkbench?.renderMemberModelHint($("#ms-model-hint", body), mSelEl.value);
      };
      mSelEl.onchange = syncEffortOnly;
      syncEffortOnly();
    };
    syncMsModelAndEffort(sw ? sw.id : m.sw_id, m.model, m.effort);

    $("#ms-sw", body).addEventListener("change", (e) => {
      const nsw = swById(e.target.value);
      syncMsModelAndEffort(e.target.value, nsw ? nsw.default_model : "", "");
      window.UniTableWorkbench?.refreshChecklistCompatibility(body, e.target.value);
    });
    $("#ms-perm", body).addEventListener("change", () => {
      window.UniTableWorkbench?.refreshChecklistCompatibility(body, $("#ms-sw", body).value);
    });
    window.UniTableWorkbench?.enhanceMemberSettings(body, m, g);

    const dcChk = $("#ms-direct-contact-en", body);
    const dcWrap = $("#ms-direct-contact-scope-wrap", body);
    if (dcChk && dcWrap) {
      dcChk.addEventListener("change", () => {
        dcWrap.hidden = !dcChk.checked;
      });
    }

    $("#ms-tpl", body).addEventListener("change", (e) => {
      const tpl = roleTpls.find((t) => t.id === e.target.value);
      if (tpl) {
        const isEn = Boolean(window.UniTableI18n && window.UniTableI18n.getLang() === "en");
        $("#ms-prompt", body).value = (isEn ? tpl.prompt_text : tpl.prompt_zh || tpl.prompt_text) || "";
        $("#ms-perm", body).value = tpl.default_perm || m.perm;
        if (!m.is_owner && tpl.workspace_mode && $("#ms-wsmode", body)) {
          $("#ms-wsmode", body).value = tpl.workspace_mode;
        }
        window.UniTableWorkbench?.refreshChecklistCompatibility(body, $("#ms-sw", body).value);
      }
    });

    $("#ms-btn-pause", msetDlg)?.addEventListener("click", (ev) =>
      runInlineBtnFeedback(ev.currentTarget, { busyText: "处理中…", doneText: "✓ 已更新" }, async () => {
        const nextState = m.state === "paused" ? "idle" : "paused";
        await api(`/api/members/${m.id}`, {
          method: "PATCH",
          body: { state: nextState, action_text: nextState === "paused" ? "已暂停" : "空闲" },
        });
        closeModal("member-settings-dialog");
        toast(nextState === "paused" ? `已暂停 ${m.name}` : `已恢复 ${m.name}`);
      })
    );

    $("#ms-btn-dialogs", msetDlg)?.addEventListener("click", () => {
      closeModal("member-settings-dialog");
      openMemberDialogsModal(m.id);
    });

    $("#ms-btn-native", msetDlg)?.addEventListener("click", () => {
      closeModal("member-settings-dialog");
      openMemberInNativeApp(m.id);
    });

    const remB = $("#ms-btn-remove", msetDlg);
    if (remB) {
      remB.addEventListener("click", async () => {
        const ans = await showInlineAction({
          title: `将 ${m.name} 移出本协作组？`,
          description: "移出后它的历史发言仍保留在群聊记录中，后续不再接收新消息。",
        });
        if (ans.choice === "ok") {
          await api(`/api/groups/${g.id}/members/${m.id}`, { method: "DELETE" });
          closeModal("member-settings-dialog");
          toast(`已移出 ${m.name}`);
        }
      });
    }

    if (isArchived) {
      $$("input, select, textarea", body).forEach((el) => {
        el.disabled = true;
      });
    }

    $("#ms-btn-save", msetDlg)?.addEventListener("click", async () => {
      const nextWsMode = m.is_owner ? "shared" : $("#ms-wsmode", body).value;
      if (m.workspace_mode === "isolated" && nextWsMode === "shared") {
        const copies = (STATE.groupFiles[g.id] && STATE.groupFiles[g.id].isolated_copies) || [];
        const myCopy = copies.find((c) => c.member_id === m.id);
        const dirtyCnt = myCopy ? Number(myCopy.clean_count || 0) + Number(myCopy.conflict_count || 0) : 0;
        if (dirtyCnt > 0) {
          const ans = await showInlineAction({
            title: "该成员独立副本还有未合并改动",
            description: `检测到 ${m.name} 的独立副本仍有 ${dirtyCnt} 个未合并文件。切回共用主目录后，右侧「副本合并」仍会保留这些改动供你合并。是否继续切换？`,
            buttons: [
              { id: "cancel", label: "先去合并副本", cls: "ghost-sm-btn" },
              { id: "ok", label: "继续切换", cls: "primary-xs-btn" },
            ],
          });
          if (ans.choice !== "ok") return;
        }
      }
      const saveBtn = $("#ms-btn-save", msetDlg);
      saveBtn.disabled = true;
      try {
        const msResolved = resolveClientModelAndEffort(swById($("#ms-sw", body).value), $("#ms-model", body).value, $("#ms-effort", body).value);
        const r = await api(`/api/members/${m.id}`, {
          method: "PATCH",
          body: {
            name: $("#ms-name", body).value.trim() || m.name,
            sw_id: $("#ms-sw", body).value,
            role_title: $("#ms-role", body).value.trim(),
            model: msResolved.model,
            effort: msResolved.effort,
            perm: $("#ms-perm", body).value,
            msg_scope: $("#ms-scope", body).value,
            role_kind: m.is_owner ? "owner" : $("#ms-rkind", body).value,
            workspace_mode: nextWsMode,
            role_prompt: $("#ms-prompt", body).value.trim(),
            model_adaptation_enabled: $("#ms-ma-enabled", body) ? Boolean($("#ms-ma-enabled", body).checked) : true,
            direct_user_contact_scope: m.is_owner
              ? "none"
              : $("#ms-direct-contact-en", body)?.checked
              ? $("#ms-direct-contact-scope", body)?.value || "desktop"
              : "none",
            checklists: window.UniTableWorkbench ? window.UniTableWorkbench.readSelectedChecklists(body, m) : (m.checklists || []),
          },
        });
        if (r.softwares) STATE.softwares = r.softwares;
        closeModal("member-settings-dialog");
        toast("成员设置已更新（下一轮生效）");
      } finally {
        saveBtn.disabled = false;
      }
    });

    openModal("member-settings-dialog");
  }

  function renderThreeLayerPartsHtml(parts, isPreview = false) {
    let layerState = "";
    let layerMissed = "";
    let layerTurn = "";
    let turnKind = "user";
    if (parts && (parts.version === "v2_3layer" || "layer_turn" in parts)) {
      layerState = String(parts.layer_state || "").trim();
      layerMissed = String(parts.layer_missed || "").trim();
      layerTurn = String(parts.layer_turn || "").trim();
      turnKind = parts.turn_kind || "user";
    } else if (parts) {
      const rawP1 = String(parts.part1 || "");
      const sp = rawP1.match(/(?:^|\n\n)### 本轮(?:请求|合并送达[^\n]*)\n([\s\S]*)$/);
      const userFromP1 = sp ? sp[1].trim() : "";
      layerState = (sp ? rawP1.slice(0, sp.index) : rawP1).trim();
      const p2 = String(parts.part2 || "").trim();
      if (p2) {
        turnKind = "brief";
        layerTurn = [userFromP1, p2].filter(Boolean).join("\n\n");
      } else {
        turnKind = "user";
        layerTurn = userFromP1;
      }
      layerMissed = [String(parts.part3 || "").trim(), String(parts.part4 || "").trim()].filter(Boolean).join("\n");
    }
    const rawFull = String(
      (parts && parts.full_prompt) || [layerState, layerMissed, layerTurn].filter(Boolean).join("\n\n")
    ).trim();
    const syncBar =
      renderSyncManifestHtml(parts && parts.sync_manifest) ||
      (!layerState ? `<div class="muted-note">本轮规则、主目标与共识无变动，已自动省略不发</div>` : "");
    const blocks = [syncBar];
    const maInfo = parts && parts.model_adaptation_info;
    if (maInfo && typeof maInfo === "object") {
      const maStatusMap = {
        initial: "首次注入",
        updated: "模型或文件变更已更新",
        unchanged: "内容未变，沿用会话缓存（0 字符）",
        disabled: "已关闭",
      };
      const maModeMap = {
        inline: "直接附带在消息里",
        file_reference: "由本机软件读取注意事项文件加载",
        disabled: "未启用",
      };
      const stLbl = maStatusMap[maInfo.status] || maInfo.status || "已关闭";
      const modeLbl = maModeMap[maInfo.delivery_mode] || maInfo.delivery_mode || "";
      const pathHint = maInfo.projected_rel_path ? ` · 文件：<code>${esc(maInfo.projected_rel_path)}</code>` : "";
      const tokHint = maInfo.token_estimate ? ` · 约 ${maInfo.token_estimate} Tokens` : "";
      const bodyDetail =
        maInfo.text && maInfo.status !== "unchanged"
          ? `<details class="thought-fold" style="margin-top:6px"><summary>展开查看实际附带的注意事项正文（共 ${maInfo.text.length} 字）</summary><pre class="payload-raw-pre" role="region" aria-label="模型注意事项层" tabindex="0"><code>${esc(maInfo.text)}</code></pre></details>`
          : "";
      blocks.push(
        `<div class="payload-ma-layer">
          <div style="font-size:12px">
            <strong>模型注意事项层</strong>
            <span class="role-pill" style="margin-left:6px">${esc(maInfo.display_name || maInfo.canonical_model_id || "model")}${maInfo.effort ? ` / ${esc(maInfo.effort)}` : ""}</span>
            <span class="role-pill" style="margin-left:4px">${esc(stLbl)}</span>
          </div>
          <div class="muted-note" style="margin-top:3px">下发方式：${esc(modeLbl)}${pathHint}${tokHint}</div>
          ${bodyDetail}
        </div>`
      );
    }
    if (layerState) {
      blocks.push(
        layerState.length > 360
          ? `<details class="thought-fold"><summary>第一层：规则与本组状态变化（共 ${layerState.length} 字，点击展开）</summary><pre class="payload-raw-pre" role="region" aria-label="规则与本组状态变化" tabindex="0"><code>${esc(layerState)}</code></pre></details>`
          : `<div class="consensus-row"><strong>第一层：规则与本组状态变化</strong><pre class="payload-raw-pre" role="region" aria-label="规则与本组状态变化" tabindex="0"><code>${esc(layerState)}</code></pre></div>`
      );
    }
    if (layerMissed) {
      blocks.push(
        `<div class="consensus-row"><strong>第二层：补齐上次发言后错过的群内消息</strong><pre class="payload-raw-pre" role="region" aria-label="错过的群内消息" tabindex="0"><code>${esc(layerMissed)}</code></pre></div>`
      );
    }
    if (layerTurn) {
      const turnTitle =
        turnKind === "brief" ? "本轮派发的任务简报" : isPreview ? "本轮你的发言（发送时填入）" : "本轮你的发言";
      const displayTurn = layerTurn.replace(/^## 【本轮用户发言】\n/, "");
      blocks.push(
        `<div class="consensus-row"><strong>${turnTitle}</strong><div style="margin-top:4px;white-space:pre-wrap">${esc(displayTurn)}</div></div>`
      );
    }
    if (rawFull) {
      blocks.push(
        `<details class="thought-fold"><summary>查看实际发给该软件的完整纯文本（共 ${rawFull.length} 字）</summary><pre class="payload-raw-pre" role="region" aria-label="实际发给该软件的完整纯文本" tabindex="0"><code>${esc(rawFull)}</code></pre></details>`
      );
    }
    return blocks.filter(Boolean).join("");
  }

  async function openMemberDialogsModal(memberId) {
    const r = await api(`/api/members/${memberId}/dialogs`);
    const m = r.member;
    const dialogs = r.dialogs || [];
    const preview = r.next_turn_preview || {};
    $("#pinspect-title").textContent = `${m.name} 的全部对话记录与下一轮发送预览`;
    const body = $("#pinspect-body");
    body.innerHTML = "";

    const prevBox = document.createElement("details");
    prevBox.className = "plan-sec-box";
    prevBox.innerHTML = `
      <summary style="cursor:pointer;font-weight:600">查看下一轮发给 ${esc(m.name)} 时将附带的内容预览</summary>
      <div class="form-stack" style="margin-top:8px;font-size:12px">
        ${renderThreeLayerPartsHtml(preview, true)}
      </div>
    `;
    body.appendChild(prevBox);

    if (dialogs.length === 0) {
      const empty = document.createElement("div");
      empty.className = "empty-hint";
      empty.textContent = "该成员目前还没有执行过完整回合";
      body.appendChild(empty);
    } else {
      const turnLabelMap = {
        opening: "开场问候与规划",
        owner_turn: "群主接话与统筹",
        member_turn: "成员执行与回复",
        pm_turn: "项目经理盘点",
        brief_dispatch: "按简报执行",
        onboarding: "首次进群问候",
        owner_dispatch: "群主接话与评估",
        direct_reply: "直接回复",
        pm_check: "项目经理盘点",
        skill_draft: "代拟建议",
        turn: "对话回合",
      };
      dialogs.forEach((d, i) => {
        const card = document.createElement("div");
        card.className = "plan-sec-box";
        const cTok = d.cached_tokens ? ` · 缓存 ${d.cached_tokens}` : "";
        const tLabel = turnLabelMap[d.turn_type] || d.turn_type || "对话回合";
        card.innerHTML = `
          <div class="mcard-top">
            <strong>第 ${i + 1} 轮（关联消息 #${d.msg_no} · ${esc(tLabel)}）</strong>
            <span class="agent-meta-muted">${esc(formatModelShortLabel(d.model_used || d.model || ""))} · 新增约 ${d.tokens_est || 0} Token${cTok}</span>
          </div>
          ${renderSyncManifestHtml(d.sync_manifest)}
          <details class="thought-fold">
            <summary>查看本轮实际发给该软件的完整输入</summary>
            <pre class="payload-raw-pre" role="region" aria-label="本轮实际完整输入" tabindex="0"><code>${esc(d.prompt_payload || d.prompt_sent || "")}</code></pre>
          </details>
          <div class="consensus-row" style="white-space:pre-wrap"><strong>模型原始回复：</strong>\n${esc(d.response_text || d.response_raw || "")}</div>
        `;
        body.appendChild(card);
      });
    }
    openModal("payload-inspect-dialog");
  }

  function openActualPayloadModal(userMsg) {
    $("#pinspect-title").textContent = `消息 #${userMsg.msg_no} 实际发给成员的内容`;
    const body = $("#pinspect-body");
    body.innerHTML = "";
    const payloads = userMsg.actual_payloads || {};
    Object.entries(payloads).forEach(([mName, parts]) => {
      const sec = document.createElement("div");
      sec.className = "plan-sec-box";
      sec.innerHTML = `
        <strong>发给 @${esc(mName)} 的实际内容</strong>
        ${renderThreeLayerPartsHtml(parts, false)}
      `;
      body.appendChild(sec);
    });
    openModal("payload-inspect-dialog");
  }

  // -------------------- Remaining Modals: Add Member, Preferences, Templates, Settings, Search, Undo --------------------
  function openAddMemberModal(presetTpl = null) {
    const g = currentGroup();
    if (!g) return;
    const swSel = $("#sel-addm-sw");
    const mSel = $("#sel-addm-model");
    const tplSel = $("#sel-addm-tpl");
    swSel.innerHTML = sortSoftwaresByConnection(STATE.softwares)
      .map((s) => `<option value="${esc(s.id)}">${esc(s.name)}${s.status === "connected" ? "" : " (未连接)"}</option>`)
      .join("");
    const fillModels = (preferredModel = "") => {
      const sw = swById(swSel.value) || STATE.softwares[0];
      const res = resolveClientModelAndEffort(sw, preferredModel || (sw ? sw.default_model : ""), "");
      const specs = res.specs.length ? res.specs : [{ id: res.model, label: res.model, efforts: [], variant_map: {} }];
      mSel.innerHTML = specs
        .map((sp) => `<option value="${esc(sp.id)}" ${sp.id === res.spec.id ? "selected" : ""}>${esc(formatModelShortLabel(sp.label || sp.id))}</option>`)
        .join("");
      const eSel = $("#sel-addm-effort");
      const syncAddmEffort = () => {
        if (!eSel) return;
        const curSp = specs.find((x) => x.id === mSel.value) || specs[0];
        if (curSp && curSp.efforts && curSp.efforts.length >= 2) {
          eSel.disabled = false;
          const defE = curSp.default_effort || curSp.efforts[0].id;
          eSel.innerHTML = curSp.efforts
            .map((eo) => `<option value="${esc(eo.id)}" ${eo.id === defE ? "selected" : ""}>${esc((EFFORT_UI_META[eo.id] && EFFORT_UI_META[eo.id].full) || eo.label)}</option>`)
            .join("");
        } else {
          eSel.disabled = true;
          eSel.innerHTML = `<option value="">固定档位（无需手动调节）</option>`;
        }
      };
      mSel.onchange = syncAddmEffort;
      syncAddmEffort();
    };
    swSel.onchange = () => fillModels("");
    fillModels("");

    const roleTpls = STATE.templates.filter((t) => t.category === "role");
    tplSel.innerHTML =
      `<option value="">不套用预设</option>` + roleTpls.map((t) => `<option value="${esc(t.id)}">${esc(t.name)}</option>`).join("");
    const applyRolePresetToForm = (t) => {
      if (!t) return;
      const isEn = Boolean(window.UniTableI18n && window.UniTableI18n.getLang() === "en");
      const isPmTpl = t.role_kind === "pm" || t.id === "tpl-role-pm" || (t.name || "").includes("项目经理");
      const cleanDuty = formatDisplayDuty(t.name || "", { role_kind: isPmTpl ? "pm" : "worker" }) || t.name;
      const tplNickMap = {
        "代码实现与自测": "代码实现",
        "页面结构与交互调整": "前端交互",
        "改动前挑错与找反例": "风险核查",
        "独立核对交付成果": "成果核对",
        "需求梳理与方案对比": "方案分析",
        "资料查证与长文撰写": "资料撰写",
        "测试编写与回归验证": "测试验证",
        "跟进耗时任务与异常提醒": "任务跟进",
      };
      const autoNick = isPmTpl ? "项目经理" : (tplNickMap[cleanDuty] || cleanDuty.split(/[与和及、，,（(]/)[0].slice(0, 8));
      if ($("#inp-addm-name")) $("#inp-addm-name").value = autoNick;
      $("#inp-addm-role").value = cleanDuty;
      $("#inp-addm-prompt").value = (isEn ? t.prompt_text : t.prompt_zh || t.prompt_text) || "";
      $("#sel-addm-perm").value = t.default_perm || "read";
      if ($("#sel-addm-rkind")) $("#sel-addm-rkind").value = isPmTpl ? "pm" : "worker";
      if ($("#sel-addm-wsmode")) $("#sel-addm-wsmode").value = t.workspace_mode || "shared";
      if (t.preferred_sw_id && swById(t.preferred_sw_id)) {
        swSel.value = t.preferred_sw_id;
        fillModels(t.preferred_model || "");
      }
    };
    tplSel.onchange = () => {
      const t = roleTpls.find((x) => x.id === tplSel.value);
      applyRolePresetToForm(t);
    };
    if ($("#sel-addm-rkind")) $("#sel-addm-rkind").value = "worker";
    if ($("#sel-addm-wsmode")) $("#sel-addm-wsmode").value = "shared";
    if ($("#inp-addm-ai-ask")) $("#inp-addm-ai-ask").value = "";
    if ($("#addm-ai-reason")) {
      $("#addm-ai-reason").hidden = true;
      $("#addm-ai-reason").textContent = "";
    }
    if ($("#inp-addm-name")) $("#inp-addm-name").value = "";
    $("#inp-addm-role").value = "";
    $("#inp-addm-prompt").value = "";
    if (presetTpl && typeof presetTpl === "object") {
      if (roleTpls.some((x) => x.id === presetTpl.id)) tplSel.value = presetTpl.id;
      applyRolePresetToForm(presetTpl);
    }
    openModal("add-member-dialog");
  }

  async function openPreferencesModal() {
    await openSettingsCenter("memory");
  }

  function renderPreferencesModal() {
    const p = STATE.preferences;
    if (!p) return;
    const body = $("#prefs-body");
    const rawSec = p.profile_sections || {};
    const forbiddenRules = (rawSec.forbidden_rules || (p.fixed_rules || []).map((t, i) => ({ id: `f-${i}`, text: t, locked: true }))).map((r) =>
      typeof r === "object" ? { id: r.id || `f-${Date.now()}`, text: r.text || "", locked: r.locked !== false } : { id: `f-${Date.now()}`, text: String(r), locked: true }
    );
    const dislikes = [...(rawSec.dislikes || [])];
    const workHabits = [...(rawSec.work_habits || [])];
    const userBg = {
      role_and_domain: (rawSec.user_background && rawSec.user_background.role_and_domain) || "",
      familiar_tech: (rawSec.user_background && rawSec.user_background.familiar_tech) || "",
      shorthand_notes: (rawSec.user_background && rawSec.user_background.shorthand_notes) || "",
    };
    const topics = (rawSec.specialty_topics || p.topics || []).map((t) => ({ ...t }));
    const dream = Object.assign(
      {
        dream_auto_enabled: true,
        dream_interval_hours: 12,
        dream_sw_id: "",
        dream_model: "",
      },
      STATE.dreamSettings || {}
    );
    let summaryText = p.summary_text || "";
    let importedCandidates = null;

    const markDirty = () => {
      const saveBtn = $(".pf-save", body);
      if (saveBtn) setFormDirtyState("prefs", true, saveBtn);
    };

    const draw = (keepDirty = false) => {
      const connectedSws = (STATE.softwares || []).filter((s) => s.status === "connected");
      body.innerHTML = `
        <form class="form-stack prefs-form-root" action="/api/preferences" method="POST" aria-labelledby="setsec-memory-heading">
          <div class="prefs-top-bar">
            <div class="mcard-meta">当前生效版本：<strong>${esc(p.version_label)}</strong>（更新时间：${esc(p.created_at)}）</div>
            <div class="inline-btns">
              <button type="button" class="ghost-xs-btn pf-scan-ext">从本机软件导入规则</button>
              <button type="button" class="ghost-xs-btn pf-export-agents">导出 AGENTS.md</button>
              <button type="submit" class="secondary-xs-btn pf-save">保存修改</button>
            </div>
          </div>

          <div class="ext-rules-drawer pf-ext-drawer" hidden></div>

          <div class="prefs-block-card">
            <div class="side-card-head-flex">
              <strong>1. 禁止 AI 做的事（必守红线）</strong>
              <button type="button" class="ghost-xs-btn pf-add-forbidden">+ 新增禁令</button>
            </div>
            <div class="form-stack pf-forbidden-list"></div>
          </div>

          <div class="prefs-block-card">
            <div class="side-card-head-flex">
              <strong>2. 排斥与厌恶清单（反感雷区）</strong>
              <button type="button" class="ghost-xs-btn pf-add-dislike">+ 新增排斥项</button>
            </div>
            <div class="form-stack pf-dislike-list"></div>
          </div>

          <div class="prefs-block-card">
            <div class="side-card-head-flex">
              <strong>3. 做事习惯与客观个人背景</strong>
              <button type="button" class="ghost-xs-btn pf-add-habit">+ 新增习惯</button>
            </div>
            <div class="form-stack pf-habit-list"></div>
            <div class="prefs-bg-grid" style="margin-top:4px">
              <div class="form-field">
                <label for="pf-bg-role">视角与长期关注领域</label>
                <input type="text" id="pf-bg-role" name="role_and_domain" value="${esc(userBg.role_and_domain)}">
              </div>
              <div class="form-field">
                <label for="pf-bg-tech">熟悉的技术与业务范围</label>
                <input type="text" id="pf-bg-tech" name="familiar_tech" value="${esc(userBg.familiar_tech)}">
              </div>
              <div class="form-field">
                <label for="pf-bg-short">常用简称与指代说明</label>
                <input type="text" id="pf-bg-short" name="shorthand_notes" value="${esc(userBg.shorthand_notes)}">
              </div>
            </div>
            <div class="form-field">
              <label for="pf-summary-inp">简短偏好总摘要（新会话默认带入）</label>
              <textarea id="pf-summary-inp" name="summary_text" rows="3" class="pf-summary">${esc(summaryText)}</textarea>
            </div>
          </div>

          <details class="prefs-fold-details">
            <summary>
              <span class="prefs-fold-left"><span class="ui-chev" aria-hidden="true"></span><span>4. 分场景细则与软件备注</span></span>
              <span class="agent-meta-muted">${topics.length} 项</span>
            </summary>
            <div class="prefs-fold-body">
              <div style="display:flex;justify-content:flex-end">
                <button type="button" class="ghost-xs-btn pf-add-topic">+ 新增主题</button>
              </div>
              <div class="form-stack pf-topics"></div>
            </div>
          </details>

          <details class="prefs-fold-details">
            <summary>
              <span class="prefs-fold-left"><span class="ui-chev" aria-hidden="true"></span><span>5. 后台定期整理设置</span></span>
              <span class="agent-meta-muted">${dream.dream_auto_enabled ? `已开启 · 每 ${dream.dream_interval_hours} 小时` : "仅手动与归档时整理"}</span>
            </summary>
            <div class="prefs-fold-body">
              <div class="dream-radio-opt">
                <input type="checkbox" id="pf-dream-auto" name="dream_auto_enabled" ${dream.dream_auto_enabled ? "checked" : ""}>
                <label for="pf-dream-auto">开启空闲定期自动整理（无新增对话时 0 消耗，有成员运行时自动延后）</label>
              </div>
              <fieldset class="dream-radio-fieldset">
                <legend class="dream-radio-legend">整理间隔</legend>
                <div class="dream-radio-group">
                  <span class="dream-radio-opt">
                    <input type="radio" id="pf-drm-6" name="dream_interval_hours" value="6" ${Number(dream.dream_interval_hours) === 6 ? "checked" : ""}>
                    <label for="pf-drm-6">每 6 小时</label>
                  </span>
                  <span class="dream-radio-opt">
                    <input type="radio" id="pf-drm-12" name="dream_interval_hours" value="12" ${Number(dream.dream_interval_hours) === 12 ? "checked" : ""}>
                    <label for="pf-drm-12">每 12 小时（推荐）</label>
                  </span>
                  <span class="dream-radio-opt">
                    <input type="radio" id="pf-drm-24" name="dream_interval_hours" value="24" ${Number(dream.dream_interval_hours) === 24 ? "checked" : ""}>
                    <label for="pf-drm-24">每 24 小时</label>
                  </span>
                </div>
              </fieldset>
              <div class="form-field">
                <label for="pf-dream-sw">整理所用轻量模型</label>
                <select id="pf-dream-sw" name="dream_sw_id">
                  <option value="">自动选用已连接轻量模型</option>
                  ${connectedSws
                    .map((sw) => {
                      const mList = sw.enabled_models && sw.enabled_models.length ? sw.enabled_models : sw.models && sw.models.length ? sw.models : [sw.default_model || ""];
                      return mList
                        .map((md) => {
                          const val = `${sw.id}::${md}`;
                          const isSel = dream.dream_sw_id === sw.id && (dream.dream_model ? dream.dream_model === md : md === (sw.default_model || mList[0]));
                          return `<option value="${esc(val)}" ${isSel ? "selected" : ""}>${esc(sw.name)} · ${esc(formatModelShortLabel(md || "默认"))}</option>`;
                        })
                        .join("");
                    })
                    .join("")}
                </select>
              </div>
              <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">
                <span class="agent-meta-muted pf-dream-run-result" role="status" aria-live="polite"></span>
                <button type="button" class="secondary-xs-btn pf-run-dream-now">立即检查整理</button>
              </div>
            </div>
          </details>

          <details class="prefs-fold-details pf-agents-preview-fold">
            <summary>
              <span class="prefs-fold-left"><span class="ui-chev" aria-hidden="true"></span><span>预览生成的 AGENTS.md 完整文本（只读预览，一键复制）</span></span>
              <span class="agent-meta-muted">与上方五区块同步</span>
            </summary>
            <div class="prefs-fold-body">
              <div style="display:flex;justify-content:flex-end">
                <button type="button" class="ghost-xs-btn pf-copy-agents-md">复制全文</button>
              </div>
              <pre class="payload-raw-pre pf-agents-md-pre" style="max-height:240px;overflow:auto"><code>展开后自动生成当前预览…</code></pre>
            </div>
          </details>

          <details class="prefs-fold-details">
            <summary>
              <span class="prefs-fold-left"><span class="ui-chev" aria-hidden="true"></span><span>6. 历史版本记录（可一键恢复）</span></span>
              <span class="agent-meta-muted">${STATE.preferenceVersions.length} 个版本</span>
            </summary>
            <div class="prefs-fold-body pf-vers"></div>
          </details>

          <div class="pf-sticky-save-bar">
            <span class="mcard-meta">修改完成后记得保存，各协作组将在下一轮自动生效</span>
            <button type="button" class="primary-send-btn pf-save-bottom">保存个人偏好</button>
          </div>
        </form>
      `;

      const formEl = $(".prefs-form-root", body);
      const pfSaveBtn = $(".pf-save", body);
      $(".pf-save-bottom", body)?.addEventListener("click", () => pfSaveBtn?.click());

      // 1. Forbidden redlines
      const fBox = $(".pf-forbidden-list", body);
      forbiddenRules.forEach((rl, i) => {
        const row = document.createElement("div");
        row.className = "prefs-row-item";
        const chkId = `pf-lock-${i}`;
        const inpId = `pf-forb-inp-${i}`;
        row.innerHTML = `
          <input type="checkbox" id="${chkId}" name="${chkId}" ${rl.locked ? "checked" : ""}>
          <label for="${chkId}" class="prefs-lock-label">${rl.locked ? "已加锁" : "加锁"}</label>
          <label for="${inpId}" class="visually-hidden">禁止事项 ${i + 1}</label>
          <input type="text" id="${inpId}" name="${inpId}" value="${esc(rl.text || "")}">
          <button type="button" class="ghost-xs-btn pf-del-row">删除</button>
        `;
        $(`#${chkId}`, row).addEventListener("change", (e) => {
          rl.locked = e.target.checked;
          $("label.prefs-lock-label", row).textContent = rl.locked ? "已加锁" : "加锁";
          markDirty();
        });
        $(`#${inpId}`, row).addEventListener("input", (e) => {
          rl.text = e.target.value;
          markDirty();
        });
        $(".pf-del-row", row).addEventListener("click", () => {
          forbiddenRules.splice(i, 1);
          draw(true);
        });
        fBox.appendChild(row);
      });
      $(".pf-add-forbidden", body).addEventListener("click", () => {
        forbiddenRules.push({ id: `forbid-${Date.now()}`, text: "", locked: true });
        draw(true);
        const lastInp = fBox.querySelector("input[type='text']:last-of-type");
        lastInp?.focus();
      });

      // 2. Dislikes
      const dBox = $(".pf-dislike-list", body);
      dislikes.forEach((dl, i) => {
        const row = document.createElement("div");
        row.className = "prefs-row-item";
        const inpId = `pf-dis-inp-${i}`;
        row.innerHTML = `
          <label for="${inpId}" class="visually-hidden">排斥项 ${i + 1}</label>
          <input type="text" id="${inpId}" name="${inpId}" value="${esc(dl)}">
          <button type="button" class="ghost-xs-btn pf-del-row">删除</button>
        `;
        $("input", row).addEventListener("input", (e) => {
          dislikes[i] = e.target.value;
          markDirty();
        });
        $(".pf-del-row", row).addEventListener("click", () => {
          dislikes.splice(i, 1);
          draw(true);
        });
        dBox.appendChild(row);
      });
      $(".pf-add-dislike", body).addEventListener("click", () => {
        dislikes.push("");
        draw(true);
      });

      // 3. Work habits & background
      const hBox = $(".pf-habit-list", body);
      workHabits.forEach((hb, i) => {
        const row = document.createElement("div");
        row.className = "prefs-row-item";
        const inpId = `pf-hab-inp-${i}`;
        row.innerHTML = `
          <label for="${inpId}" class="visually-hidden">做事习惯 ${i + 1}</label>
          <input type="text" id="${inpId}" name="${inpId}" value="${esc(hb)}">
          <button type="button" class="ghost-xs-btn pf-del-row">删除</button>
        `;
        $("input", row).addEventListener("input", (e) => {
          workHabits[i] = e.target.value;
          markDirty();
        });
        $(".pf-del-row", row).addEventListener("click", () => {
          workHabits.splice(i, 1);
          draw(true);
        });
        hBox.appendChild(row);
      });
      $(".pf-add-habit", body).addEventListener("click", () => {
        workHabits.push("");
        draw(true);
      });

      $("#pf-bg-role", body).addEventListener("input", (e) => {
        userBg.role_and_domain = e.target.value;
        markDirty();
      });
      $("#pf-bg-tech", body).addEventListener("input", (e) => {
        userBg.familiar_tech = e.target.value;
        markDirty();
      });
      $("#pf-bg-short", body).addEventListener("input", (e) => {
        userBg.shorthand_notes = e.target.value;
        markDirty();
      });
      $("#pf-summary-inp", body).addEventListener("input", (e) => {
        summaryText = e.target.value;
        markDirty();
      });

      // 4. Specialty topics
      const tBox = $(".pf-topics", body);
      topics.forEach((tp, i) => {
        const d = document.createElement("div");
        d.className = "consensus-row form-stack";
        const tId = `pf-tp-t-${i}`;
        const cId = `pf-tp-c-${i}`;
        d.innerHTML = `
          <div class="input-with-btn">
            <label for="${tId}" class="visually-hidden">细则标题</label>
            <input type="text" id="${tId}" name="${tId}" class="tp-t" value="${esc(tp.title || "")}">
            <button type="button" class="ghost-xs-btn tp-del">删除</button>
          </div>
          <label for="${cId}" class="visually-hidden">细则内容</label>
          <textarea id="${cId}" name="${cId}" rows="3" class="tp-c">${esc(tp.content || "")}</textarea>
        `;
        $(".tp-t", d).addEventListener("input", (e) => {
          tp.title = e.target.value;
          markDirty();
        });
        $(".tp-c", d).addEventListener("input", (e) => {
          tp.content = e.target.value;
          markDirty();
        });
        $(".tp-del", d).addEventListener("click", () => {
          topics.splice(i, 1);
          draw(true);
        });
        tBox.appendChild(d);
      });
      $(".pf-add-topic", body).addEventListener("click", () => {
        topics.push({ id: `tp-${Date.now()}`, title: "新场景细则", content: "" });
        const det = $(".pf-topics", body)?.closest("details");
        draw(true);
        if (det) $$(".prefs-fold-details", body)[0].open = true;
      });

      // 5. Dream settings controls
      $("#pf-dream-auto", body).addEventListener("change", (e) => {
        dream.dream_auto_enabled = e.target.checked;
        markDirty();
      });
      $$("input[name='dream_interval_hours']", body).forEach((rb) => {
        rb.addEventListener("change", (e) => {
          if (e.target.checked) {
            dream.dream_interval_hours = Number(e.target.value) || 12;
            markDirty();
          }
        });
      });
      $("#pf-dream-sw", body).addEventListener("change", (e) => {
        const raw = e.target.value || "";
        if (raw.includes("::")) {
          const [sid, mdl] = raw.split("::");
          dream.dream_sw_id = sid || "";
          dream.dream_model = mdl || "";
        } else {
          dream.dream_sw_id = raw;
          dream.dream_model = "";
        }
        markDirty();
      });
      const prevFold = $(".pf-agents-preview-fold", body);
      const prevPre = $(".pf-agents-md-pre code", body);
      prevFold?.addEventListener("toggle", async () => {
        if (!prevFold.open || !prevPre) return;
        const r = await api("/api/preferences/export-agents-md", { method: "POST", body: {} });
        prevPre.textContent = r.markdown || "";
      });
      $(".pf-copy-agents-md", body)?.addEventListener("click", async () => {
        const r = await api("/api/preferences/export-agents-md", { method: "POST", body: {} });
        if (r.markdown) {
          const ok = await copyTextToClipboard(r.markdown);
          toast(ok ? "已复制 AGENTS.md 完整文本" : "复制失败，请手动选中复制");
        }
      });
      $(".pf-run-dream-now", body).addEventListener("click", async (e) => {
        const resEl = $(".pf-dream-run-result", body);
        await runInlineBtnFeedback(e.currentTarget, { busyText: "检查整理中…", doneText: "✓ 已完成", holdMs: 1400 }, async () => {
          const r = await api("/api/memory/dream-run", { method: "POST", body: { manual_force: true } });
          const projCnt = Number(r.consolidated_count || (r.consolidated_projects || []).length || 0);
          const newNotes = Number((r.global_scan && r.global_scan.queued_new) || 0);
          const pendCnt = Number(r.pending_notes_count || 0);
          const summaryMsg =
            projCnt > 0 || newNotes > 0 || r.butler_triggered
              ? `已整理 ${projCnt} 个项目百科，新增 ${newNotes} 条偏好候选${r.butler_triggered ? "（已通知全局管家生成确认卡）" : ""}`
              : `暂无新增对话需整理（0 消耗跳过，当前待确认偏好 ${pendCnt} 条）`;
          if (resEl) resEl.textContent = summaryMsg;
          toast(summaryMsg);
        });
      });

      // Scan external local AI rules drawer
      const extDrawer = $(".pf-ext-drawer", body);
      const renderExtDrawer = () => {
        if (!importedCandidates) {
          extDrawer.hidden = true;
          return;
        }
        extDrawer.hidden = false;
        if (importedCandidates.length === 0) {
          extDrawer.innerHTML = `<div class="muted-note">未在本机默认目录检测到额外的 AGENTS.md 或 CLAUDE.md 规则文件。</div>`;
          return;
        }
        extDrawer.innerHTML = `<div class="mcard-meta">检测到 ${importedCandidates.length} 份本机规则文件（勾选需并入必守红线的条目）：</div>`;
        importedCandidates.forEach((cand, ci) => {
          const box = document.createElement("div");
          box.className = "form-stack";
          box.innerHTML = `<div><strong>${esc(cand.label)}</strong> · <span class="agent-meta-muted">${esc(cand.path)}</span></div>`;
          (cand.extracted_rules || []).slice(0, 6).forEach((rTxt, ri) => {
            const cid = `ext-r-${ci}-${ri}`;
            const line = document.createElement("div");
            line.className = "dream-radio-opt";
            line.innerHTML = `<input type="checkbox" id="${cid}" checked><label for="${cid}">${esc(rTxt)}</label>`;
            box.appendChild(line);
          });
          extDrawer.appendChild(box);
        });
        const actRow = document.createElement("div");
        actRow.className = "inline-btns";
        actRow.style.justifyContent = "flex-end";
        actRow.innerHTML = `
          <button type="button" class="ghost-xs-btn ext-cancel">收起</button>
          <button type="button" class="secondary-xs-btn ext-merge">并入上方草稿（待你保存）</button>
        `;
        $(".ext-cancel", actRow).addEventListener("click", () => {
          importedCandidates = null;
          renderExtDrawer();
        });
        $(".ext-merge", actRow).addEventListener("click", () => {
          $$("input[type='checkbox']:checked", extDrawer).forEach((ck) => {
            const lbl = ck.nextElementSibling?.textContent?.trim() || "";
            if (lbl && !forbiddenRules.some((x) => x.text === lbl)) {
              forbiddenRules.push({ id: `imp-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`, text: lbl, locked: true });
            }
          });
          importedCandidates = null;
          draw(true);
        });
        extDrawer.appendChild(actRow);
      };
      renderExtDrawer();

      $(".pf-scan-ext", body).addEventListener("click", async (e) => {
        await runInlineBtnFeedback(e.currentTarget, { busyText: "扫描中…", doneText: "✓ 已扫描", holdMs: 1200 }, async () => {
          const r = await api("/api/preferences/scan-external-rules");
          importedCandidates = r.candidates || [];
          renderExtDrawer();
        });
      });

      $(".pf-export-agents", body).addEventListener("click", async (e) => {
        await runInlineBtnFeedback(e.currentTarget, { busyText: "导出中…", doneText: "✓ 已下载", holdMs: 1400 }, async () => {
          const r = await api("/api/preferences/export-agents-md", { method: "POST", body: {} });
          const blob = new Blob([r.markdown || ""], { type: "text/markdown;charset=utf-8" });
          const url = URL.createObjectURL(blob);
          const a = document.createElement("a");
          a.href = url;
          a.download = "AGENTS.md";
          document.body.appendChild(a);
          a.click();
          a.remove();
          URL.revokeObjectURL(url);
        });
      });

      setFormDirtyState("prefs", keepDirty, pfSaveBtn);
      formEl.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        await runInlineBtnFeedback(pfSaveBtn, { busyText: "保存中…", doneText: "✓ 已保存", holdMs: 1500 }, async () => {
          const cleanForbidden = forbiddenRules
            .map((r) => ({ id: r.id, text: (r.text || "").trim(), locked: Boolean(r.locked) }))
            .filter((r) => r.text);
          const cleanTopics = topics.filter((t) => (t.title || "").trim());
          const nextProfileSections = {
            forbidden_rules: cleanForbidden,
            dislikes: dislikes.map((x) => x.trim()).filter(Boolean),
            work_habits: workHabits.map((x) => x.trim()).filter(Boolean),
            user_background: {
              role_and_domain: userBg.role_and_domain.trim(),
              familiar_tech: userBg.familiar_tech.trim(),
              shorthand_notes: userBg.shorthand_notes.trim(),
            },
            specialty_topics: cleanTopics,
          };
          const res = await api("/api/preferences", {
            method: "PUT",
            body: {
              fixed_rules: cleanForbidden.map((x) => x.text),
              summary_text: summaryText.trim(),
              topics: cleanTopics,
              profile_sections: nextProfileSections,
              dream_settings: dream,
            },
          });
          STATE.preferences = res.preferences;
          STATE.preferenceVersions = res.versions || [];
          STATE.dreamSettings = { ...dream };
          setFormDirtyState("prefs", false, pfSaveBtn);
          renderButlerRightPane();
        });
      });

      // 6. Version history
      const vBox = $(".pf-vers", body);
      STATE.preferenceVersions.forEach((v) => {
        const row = document.createElement("div");
        row.className = "consensus-row";
        row.style.display = "flex";
        row.style.justifyContent = "space-between";
        row.style.alignItems = "center";
        row.innerHTML = `
          <span><strong>${esc(v.version_label)}</strong> · <span class="agent-meta-muted">${esc(v.created_at)}</span></span>
          ${
            v.is_current
              ? `<span class="verify-badge-ok">当前使用中</span>`
              : `<button type="button" class="ghost-xs-btn v-restore">恢复此版本</button>`
          }
        `;
        const rb = $(".v-restore", row);
        if (rb) {
          rb.addEventListener("click", async (e) => {
            await runInlineBtnFeedback(e.currentTarget, { busyText: "恢复中…", doneText: "✓ 已恢复", holdMs: 1200 }, async () => {
              const res = await api("/api/preferences/restore", { method: "POST", body: { pref_id: v.id } });
              STATE.preferences = res.preferences;
              STATE.preferenceVersions = res.versions || [];
              renderButlerRightPane();
              renderPreferencesModal();
            });
          });
        }
        vBox.appendChild(row);
      });
      window.UniTableI18n?.scheduleApplyDom();
    };
    draw(false);
  }

  function openTemplatesModal(defaultSec = "skills") {
    openSettingsCenter(defaultSec === "agents" ? "agents" : "skills");
  }

  let agentPresetFilter = "all";
  let agentPresetEditingId = "";
  let agentPresetNewDraft = null;

  function renderTemplatesModal() {
    const panel = $("#tpl-panel-role");
    if (!panel) return;
    const isEn = Boolean(window.UniTableI18n && window.UniTableI18n.getLang() === "en");
    const g = currentGroup();

    // Unified Agent presets: merge owner + role presets (lineup removed per D-56 DEL-01)
    const allAgents = (STATE.templates || []).filter((t) => t.category === "owner" || t.category === "role");
    const classifyAgentGroup = (t) => {
      if (t.category === "owner" || t.role_kind === "owner") return "owner";
      if (t.role_kind === "pm" || t.id === "tpl-role-pm" || String(t.name || "").includes("项目经理")) return "pm";
      return "worker";
    };
    const filterDefs = [
      { id: "all", zh: "全部", en: "All" },
      { id: "worker", zh: "执行与审查角色", en: "Execution & Review" },
      { id: "owner", zh: "群主协调预设", en: "Lead Coordination" },
      { id: "pm", zh: "项目经理预设", en: "Project Manager" },
    ];
    const countFor = (fid) =>
      fid === "all" ? allAgents.length : allAgents.filter((t) => classifyAgentGroup(t) === fid).length;
    const visibleAgents = allAgents.filter((t) => agentPresetFilter === "all" || classifyAgentGroup(t) === agentPresetFilter);

    const permLabel = (p) =>
      p === "exec" ? (isEn ? "Run Commands" : "能执行命令") : p === "write" ? (isEn ? "Edit Files" : "能改文件") : isEn ? "Read-Only" : "只能看";
    const groupLabel = (gk) =>
      gk === "owner" ? (isEn ? "Group Lead" : "群主协调") : gk === "pm" ? (isEn ? "Project Manager" : "项目经理") : isEn ? "Execution / Review" : "执行与审查";

    const nd = agentPresetNewDraft;
    panel.innerHTML = `
      <div class="agent-preset-filter-bar">
        <div class="chk-cat-pills">
          ${filterDefs
            .map(
              (fd) =>
                `<button type="button" class="qcollab-pill-btn ${agentPresetFilter === fd.id ? "is-active" : ""}" data-ag-filter="${esc(fd.id)}">${esc(
                  isEn ? fd.en : fd.zh
                )} (${countFor(fd.id)})</button>`
            )
            .join("")}
        </div>
        <button type="button" class="primary-xs-btn btn-new-agent-preset">${isEn ? "+ New Agent Preset" : "+ 新建 Agent 预设"}</button>
      </div>

      <div class="inline-edit-card ag-new-drawer" ${nd ? "" : "hidden"}>
        <strong>新建 Agent 预设</strong>
        <div class="grid-2col">
          <label class="form-field"><span>预设名称（按具体干的活直白命名）</span><input type="text" class="agn-name" value="${esc((nd && nd.name) || "")}" placeholder="如：负责接口联调与回归核对"></label>
          <label class="form-field">
            <span>角色定位</span>
            <select class="agn-group">
              <option value="worker">执行与审查成员（默认）</option>
              <option value="owner">群主协调（建群首位可选）</option>
              <option value="pm">项目经理（专责跟进进度与验收）</option>
            </select>
          </label>
        </div>
        <div class="grid-2col">
          <label class="form-field">
            <span>默认权限</span>
            <select class="agn-perm">
              <option value="read" selected>只能看（默认安全）</option>
              <option value="write">能改文件</option>
              <option value="exec">能执行命令</option>
            </select>
          </label>
          <label class="form-field">
            <span>默认工作目录方式</span>
            <select class="agn-wsmode">
              <option value="shared" selected>共用项目主文件夹</option>
              <option value="isolated">独立工作副本（并行改文件不互锁）</option>
            </select>
          </label>
        </div>
        <div class="grid-2col">
          <label class="form-field"><span>推荐模型特点</span><input type="text" class="agn-trait" value="均衡推理型" placeholder="如：深度推理型 / 快速整理型 / 代码实现型"></label>
          <label class="form-field">
            <span>常用首选软件（可选）</span>
            <select class="agn-sw">
              <option value="">不限定软件（加入时按当前已连软件选）</option>
              ${STATE.softwares.map((s) => `<option value="${esc(s.id)}">${esc(s.name)}</option>`).join("")}
            </select>
          </label>
        </div>
        <label class="form-field"><span>一句话适用说明</span><input type="text" class="agn-desc" placeholder="简明说明适合在什么任务场景下使用"></label>
        <label class="form-field"><span>中文职责与完成标准（展示与派活直接参考）</span><textarea rows="3" class="agn-zh" placeholder="用大白话写清负责什么、边界是什么、怎样算做完…"></textarea></label>
        <div class="inline-btns">
          <button type="button" class="primary-xs-btn agn-save">保存预设</button>
          <button type="button" class="ghost-xs-btn agn-cancel">取消</button>
        </div>
      </div>

      <div class="ag-cards-list form-stack"></div>
    `;

    $$("[data-ag-filter]", panel).forEach((b) => {
      b.addEventListener("click", () => {
        agentPresetFilter = b.dataset.agFilter;
        renderTemplatesModal();
      });
    });

    $(".btn-new-agent-preset", panel)?.addEventListener("click", () => {
      agentPresetNewDraft = { name: "" };
      renderTemplatesModal();
      $(".agn-name", panel)?.focus();
    });
    $(".agn-cancel", panel)?.addEventListener("click", () => {
      agentPresetNewDraft = null;
      renderTemplatesModal();
    });
    $(".agn-save", panel)?.addEventListener("click", async () => {
      const name = $(".agn-name", panel).value.trim();
      if (!name) {
        toast("请填写 Agent 预设名称");
        return;
      }
      const grp = $(".agn-group", panel).value;
      const zhPrompt = $(".agn-zh", panel).value.trim() || $(".agn-desc", panel).value.trim() || `负责${name}相关任务，完成后用平实中文汇报依据。`;
      const r = await api("/api/templates", {
        method: "POST",
        body: {
          category: grp === "owner" ? "owner" : "role",
          name,
          description: $(".agn-desc", panel).value.trim() || name,
          prompt_zh: zhPrompt,
          prompt_text: zhPrompt,
          default_perm: $(".agn-perm", panel).value,
          role_kind: grp === "owner" ? "owner" : grp === "pm" ? "pm" : "worker",
          workspace_mode: $(".agn-wsmode", panel).value,
          recommended_model_trait: $(".agn-trait", panel).value.trim() || "均衡型",
          preferred_sw_id: $(".agn-sw", panel).value || "",
        },
      });
      if (r.templates) STATE.templates = r.templates;
      agentPresetNewDraft = null;
      renderTemplatesModal();
      toast("已新建 Agent 预设");
    });

    const listBox = $(".ag-cards-list", panel);
    visibleAgents.forEach((t) => {
      const gk = classifyAgentGroup(t);
      const isEditing = agentPresetEditingId === t.id;
      const dispDuty = isEn
        ? t.prompt_text || t.description || ""
        : t.prompt_zh || t.description || t.prompt_text || "";
      const prefSw = t.preferred_sw_id ? swById(t.preferred_sw_id) : null;
      const card = document.createElement("div");
      card.className = "plan-sec-box";
      card.innerHTML = `
        <div class="mcard-top">
          <div class="agent-preset-pills">
            <strong><span class="tpl-name-txt">${esc(t.name)}</span></strong>
            <span class="role-pill">${esc(groupLabel(gk))}</span>
            <span class="role-pill">默认：${esc(permLabel(t.default_perm || "read"))}</span>
            ${t.workspace_mode === "isolated" ? `<span class="state-micro-pill is-iso">独立工作副本</span>` : ""}
            ${t.recommended_model_trait ? `<span class="role-pill">${esc(t.recommended_model_trait)}</span>` : ""}
            ${prefSw ? `<span class="agent-meta-muted">常用：${esc(prefSw.name)}</span>` : ""}
            ${t.builtin ? `<span class="agent-meta-muted">${isEn ? "Built-in" : "官方内置"}</span>` : ""}
          </div>
          <span class="inline-btns">
            ${
              gk !== "owner" && g && !g.archived
                ? `<button type="button" class="primary-xs-btn ag-add-to-group">${isEn ? "Add to Group" : "加入当前组"}</button>`
                : ""
            }
            <button type="button" class="ghost-xs-btn ag-toggle-edit">${isEditing ? "收起编辑" : isEn ? "Edit" : "编辑"}</button>
            ${
              t.builtin
                ? `<button type="button" class="ghost-xs-btn ag-reset">${isEn ? "Restore Default" : "恢复默认"}</button>`
                : `<button type="button" class="warn-xs-btn ag-del">${isEn ? "Delete" : "删除"}</button>`
            }
          </span>
        </div>
        ${t.description && t.description !== dispDuty ? `<div class="mcard-meta" style="margin-top:3px">适用场景：${esc(t.description)}</div>` : ""}
        <div style="margin-top:4px;white-space:pre-wrap">${esc(dispDuty)}</div>

        <div class="inline-edit-card ag-edit-box" style="margin-top:8px" ${isEditing ? "" : "hidden"}>
          <div class="grid-2col">
            <label class="form-field"><span>预设名称</span><input type="text" class="t-name" value="${esc(t.name || "")}"></label>
            <label class="form-field"><span>一句话适用说明</span><input type="text" class="t-desc" value="${esc(t.description || "")}"></label>
          </div>
          <div class="grid-2col">
            <label class="form-field">
              <span>角色定位</span>
              <select class="t-group">
                <option value="worker" ${gk === "worker" ? "selected" : ""}>执行与审查成员</option>
                <option value="owner" ${gk === "owner" ? "selected" : ""}>群主协调</option>
                <option value="pm" ${gk === "pm" ? "selected" : ""}>项目经理</option>
              </select>
            </label>
            <label class="form-field">
              <span>默认权限</span>
              <select class="t-perm">
                <option value="read" ${(t.default_perm || "read") === "read" ? "selected" : ""}>只能看</option>
                <option value="write" ${t.default_perm === "write" ? "selected" : ""}>能改文件</option>
                <option value="exec" ${t.default_perm === "exec" ? "selected" : ""}>能执行命令</option>
              </select>
            </label>
          </div>
          <div class="grid-2col">
            <label class="form-field">
              <span>默认工作目录方式</span>
              <select class="t-wsmode" ${gk === "owner" ? "disabled" : ""}>
                <option value="shared" ${t.workspace_mode !== "isolated" ? "selected" : ""}>共用项目主文件夹</option>
                <option value="isolated" ${t.workspace_mode === "isolated" ? "selected" : ""}>独立工作副本</option>
              </select>
            </label>
            <label class="form-field">
              <span>常用首选软件（可选）</span>
              <select class="t-sw">
                <option value="">不限定软件</option>
                ${STATE.softwares.map((s) => `<option value="${esc(s.id)}" ${t.preferred_sw_id === s.id ? "selected" : ""}>${esc(s.name)}</option>`).join("")}
              </select>
            </label>
          </div>
          <label class="form-field"><span>推荐模型特点</span><input type="text" class="t-trait" value="${esc(t.recommended_model_trait || "")}" placeholder="如：深度推理型 / 均衡代码型"></label>
          <label class="form-field"><span>中文职责与完成标准（日常展示与派活参考）</span><textarea rows="3" class="t-zh">${esc(t.prompt_zh || t.description || "")}</textarea></label>
          <details class="thought-fold">
            <summary>高级：查看或修改底层英文 System Prompt（可选，留空自动沿用中文职责）</summary>
            <textarea rows="4" class="t-prompt" style="margin-top:6px">${esc(t.prompt_text || "")}</textarea>
          </details>
          <div class="inline-btns">
            <button type="button" class="primary-xs-btn t-save">保存修改</button>
            <button type="button" class="ghost-xs-btn t-cancel">取消</button>
          </div>
        </div>
      `;

      $(".ag-add-to-group", card)?.addEventListener("click", () => {
        closeSettingsCenter();
        openAddMemberModal(t);
      });
      $(".ag-toggle-edit", card)?.addEventListener("click", () => {
        agentPresetEditingId = isEditing ? "" : t.id;
        renderTemplatesModal();
      });
      $(".t-cancel", card)?.addEventListener("click", () => {
        agentPresetEditingId = "";
        renderTemplatesModal();
      });
      $(".t-save", card)?.addEventListener("click", async () => {
        const selGrp = $(".t-group", card).value;
        const zhVal = $(".t-zh", card).value.trim();
        const enVal = $(".t-prompt", card).value.trim() || zhVal;
        const r = await api("/api/templates", {
          method: "POST",
          body: {
            ...t,
            id: t.id,
            category: selGrp === "owner" ? "owner" : "role",
            name: $(".t-name", card).value.trim() || t.name,
            description: $(".t-desc", card).value.trim(),
            prompt_zh: zhVal,
            prompt_text: enVal,
            default_perm: $(".t-perm", card).value,
            role_kind: selGrp === "owner" ? "owner" : selGrp === "pm" ? "pm" : "worker",
            workspace_mode: selGrp === "owner" ? "shared" : $(".t-wsmode", card).value,
            recommended_model_trait: $(".t-trait", card).value.trim(),
            preferred_sw_id: $(".t-sw", card).value || "",
          },
        });
        if (r.templates) STATE.templates = r.templates;
        agentPresetEditingId = "";
        renderTemplatesModal();
        toast("已保存 Agent 预设修改");
      });
      $(".ag-reset", card)?.addEventListener("click", async () => {
        const r = await api(`/api/templates/${encodeURIComponent(t.id)}/reset`, { method: "POST", body: {} });
        if (r.templates) STATE.templates = r.templates;
        agentPresetEditingId = "";
        renderTemplatesModal();
        toast("已恢复为官方默认预设");
      });
      $(".ag-del", card)?.addEventListener("click", async () => {
        const r = await api(`/api/templates/${encodeURIComponent(t.id)}`, { method: "DELETE" });
        if (r.templates) STATE.templates = r.templates;
        renderTemplatesModal();
        toast("已删除自定义预设");
      });
      listBox.appendChild(card);
    });
  }

  function renderUserCommSettings() {
    const host = $("#user-comm-body");
    if (!host) return;
    const uc = STATE.userComm;
    if (!uc || !uc.policy) {
      host.innerHTML = `<div class="ui-state-box"><p>正在加载通知与远程沟通配置…</p></div>`;
      api("/api/user-comm/settings", { silentError: true })
        .then((r) => {
          if (r && r.user_comm) {
            STATE.userComm = r.user_comm;
            renderUserCommSettings();
          } else {
            throw new Error("未获取到配置");
          }
        })
        .catch(() => {
          host.innerHTML = `<div class="ui-state-box"><strong>加载通知与远程沟通配置失败</strong><p>请检查本地服务运行状态后重试。</p><button type="button" class="primary-xs-btn js-uc-reload">重新加载</button></div>`;
          $(".js-uc-reload", host)?.addEventListener("click", () => {
            STATE.userComm = null;
            renderUserCommSettings();
          });
        });
      return;
    }

    const pol = uc.policy;
    const channels = uc.channels_runtime || [];
    const clock = uc.runtime_clock || {};
    const groupOverrides = uc.group_overrides || [];
    const whitelisted = uc.whitelisted_members || [];
    const l1Labels = uc.l1_subtype_labels || {
      high_risk_approval: "高风险命令或大范围删改审批",
      unrecoverable_stall: "任务持续卡死且自动重连失败",
      cross_group_write_conflict: "跨群同时写入同一目录冲突",
    };
    const l1Set = new Set(pol.owner_blocked_allow_l1_types || []);
    const commonTzs = [
      "Asia/Shanghai",
      "Asia/Tokyo",
      "Asia/Hong_Kong",
      "Asia/Singapore",
      "UTC",
      "Europe/London",
      "Europe/Berlin",
      "America/New_York",
      "America/Los_Angeles",
    ];
    if (pol.timezone && !commonTzs.includes(pol.timezone)) {
      commonTzs.unshift(pol.timezone);
    }
    const relayMin = Math.max(1, Math.min(15, Math.round(Number(pol.relay_wait_seconds || 180) / 60)));

    const statusCnMap = {
      sent: "已送达",
      pending_relay: "等待接力",
      rerouted_butler: "已转交管家",
      deferred_digest: "已收入简报",
      handled: "已处理",
      blocked: "已拦截",
    };
    const tierCnMap = { L1: "紧急阻断", L2: "需要拍板", L3: "阶段进展" };
    const filterTabs = [
      { id: "all", label: "全部" },
      { id: "delivered", label: "已送达" },
      { id: "rerouted_butler", label: "已转交管家" },
      { id: "deferred_digest", label: "已收入简报" },
      { id: "blocked", label: "已拦截" },
    ];
    const activeFilter = STATE.userCommNotifFilter || "all";
    const notifs = uc.recent_notifications || [];

    host.innerHTML = `
      <!-- 区块 1：联系渠道与优先顺序 -->
      <section class="uc-section-card">
        <div class="uc-section-head">
          <div>
            <h3>1. 联系渠道与优先顺序</h3>
            <p class="muted-note">勾选启用想要接收提醒的渠道，并用上下按钮调整首选顺序；按序接力时优先发给排在最前面的在线渠道。</p>
          </div>
        </div>
        <div class="uc-channel-list" id="uc-channel-list">
          ${channels
            .map(
              (ch, idx) => `
            <div class="uc-channel-row" data-chid="${esc(ch.id)}">
              <div class="uc-channel-main">
                <label class="checkbox-inline">
                  <input type="checkbox" class="js-uc-ch-en" data-chid="${esc(ch.id)}" ${ch.enabled ? "checked" : ""}>
                  <span class="uc-rank-pill">#${idx + 1}</span>
                  <strong>${esc(ch.name)}</strong>
                </label>
                <span class="uc-status-pill ${ch.online && ch.can_push ? "is-ok" : "is-muted"}">${esc(ch.status_label || (ch.online ? "已连上" : "未连上"))}</span>
              </div>
              <div class="uc-channel-sub muted-note">${esc(ch.desc || "")}</div>
              <div class="uc-channel-actions">
                <button type="button" class="ghost-xs-btn js-uc-move" data-idx="${idx}" data-dir="-1" ${idx === 0 ? "disabled" : ""} title="提高优先级">↑ 上移</button>
                <button type="button" class="ghost-xs-btn js-uc-move" data-idx="${idx}" data-dir="1" ${idx === channels.length - 1 ? "disabled" : ""} title="降低优先级">↓ 下移</button>
                <button type="button" class="ghost-xs-btn js-uc-test" data-chid="${esc(ch.id)}">测试发送</button>
                ${
                  ch.id === "wechat_openclaw"
                    ? `<button type="button" class="secondary-xs-btn js-uc-bind-wx">${ch.can_push ? "管理 / 换绑微信 →" : "去绑定微信 →"}</button>`
                    : ""
                }
              </div>
            </div>`
            )
            .join("")}
        </div>
      </section>

      <!-- 区块 2：投递策略与时段保护 -->
      <section class="uc-section-card">
        <div class="uc-section-head">
          <div>
            <h3>2. 投递策略与时段保护</h3>
            <p class="muted-note">当前识别时间：${esc(clock.timezone || pol.timezone)} · ${esc(clock.local_time || "--:--")}${clock.in_dnd ? "（当前处于免打扰时段）" : ""}</p>
          </div>
        </div>
        <div class="form-stack">
          <div class="uc-mode-group">
            <label class="check-field">
              <input type="radio" name="uc-delivery-mode" value="ordered_relay" ${pol.delivery_mode !== "broadcast_all" ? "checked" : ""}>
              <span><strong>按顺序逐级接力（推荐）</strong>：先发首选在线渠道，若在等待时间内未处理则接力下一渠道，任一端处理后停止后续提醒</span>
            </label>
            <div class="uc-indent-row">
              <label class="inline-num-field">
                <span>每级等待时长（分钟）</span>
                <input type="number" id="uc-relay-min" min="1" max="15" value="${relayMin}" style="width:72px">
              </label>
            </div>
            <label class="check-field">
              <input type="radio" name="uc-delivery-mode" value="broadcast_all" ${pol.delivery_mode === "broadcast_all" ? "checked" : ""}>
              <span><strong>所有主动通知全渠道同时发送</strong>：凡经放行发出的提醒，同时推送给上方所有已勾选渠道</span>
            </label>
          </div>
          <label class="check-field">
            <input type="checkbox" id="uc-urgent-broadcast" ${pol.urgent_broadcast_all !== false ? "checked" : ""}>
            <span>第一档「紧急阻断」（高风险命令审批、任务彻底卡死等）同时发往所有已勾选渠道</span>
          </label>
          <div class="grid-2col" style="margin-top:4px">
            <label class="form-field">
              <span>所在时区（用于免打扰与管家判断）</span>
              <select id="uc-timezone">
                ${commonTzs.map((tz) => `<option value="${esc(tz)}" ${tz === pol.timezone ? "selected" : ""}>${esc(tz)}</option>`).join("")}
              </select>
            </label>
            <div class="form-field">
              <span>每日免打扰时段</span>
              <div class="uc-dnd-row">
                <label class="checkbox-inline" style="white-space:nowrap">
                  <input type="checkbox" id="uc-dnd-en" ${pol.dnd_enabled ? "checked" : ""}>
                  <span>开启</span>
                </label>
                <input type="time" id="uc-dnd-start" value="${esc(pol.dnd_start || "23:00")}">
                <span>至</span>
                <input type="time" id="uc-dnd-end" value="${esc(pol.dnd_end || "08:00")}">
              </div>
            </div>
          </div>
          <label class="check-field">
            <input type="checkbox" id="uc-dnd-allow-l1" ${pol.dnd_allow_l1 !== false ? "checked" : ""}>
            <span>免打扰期间仍允许第一档「紧急阻断」立即提醒</span>
          </label>
          <div class="uc-subpanel" style="margin-top:4px">
            <div class="uc-subpanel-title">勾选需要触发提醒的事件类型：</div>
            <label class="check-field"><input type="checkbox" id="uc-ev-cards" ${STATE.settings.notif_cards !== false ? "checked" : ""}><span>需要我确认开场或方案卡片时提醒</span></label>
            <label class="check-field"><input type="checkbox" id="uc-ev-approvals" ${STATE.settings.notif_approvals !== false ? "checked" : ""}><span>成员请求执行危险命令时提醒</span></label>
            <label class="check-field"><input type="checkbox" id="uc-ev-done" ${STATE.settings.notif_done !== false ? "checked" : ""}><span>协作组全部步骤完成时提醒</span></label>
            <label class="check-field"><input type="checkbox" id="uc-ev-errors" ${STATE.settings.notif_errors !== false ? "checked" : ""}><span>软件连接中断或额度耗尽时提醒</span></label>
          </div>
        </div>
      </section>

      <!-- 区块 3：谁可以直接联系我 -->
      <section class="uc-section-card">
        <div class="uc-section-head">
          <div>
            <h3>3. 谁可以直接联系我</h3>
            <p class="muted-note">全局管家始终可用；普通成员默认由底层拦截，只能回报群主。你可以决定协作群主能否直接找你。</p>
          </div>
        </div>
        <div class="form-stack">
          <label class="check-field">
            <input type="checkbox" id="uc-allow-owner" ${pol.allow_owner_direct_contact !== false ? "checked" : ""}>
            <span><strong>允许协作群主直接联系我</strong>（关闭后，群主的联系请求会自动转交给全局管家结合时区、免打扰和你的偏好把关）</span>
          </label>
          <div id="uc-l1-bypass-box" class="uc-subpanel" ${pol.allow_owner_direct_contact !== false ? "hidden" : ""}>
            <div class="uc-subpanel-title">关闭群主直联时，以下紧急情况仍允许直接提醒（不等管家判断）：</div>
            ${Object.entries(l1Labels)
              .map(
                ([k, lbl]) => `
              <label class="check-field">
                <input type="checkbox" class="js-uc-l1-sub" value="${esc(k)}" ${l1Set.has(k) ? "checked" : ""}>
                <span>${esc(lbl)}</span>
              </label>`
              )
              .join("")}
          </div>

          <div class="inline-btns" style="margin-top:4px">
            <button type="button" class="primary-xs-btn" id="uc-btn-save-policy">保存通知与权限设置</button>
            <span id="uc-save-hint" class="muted-note"></span>
          </div>

          <details class="thought-fold" style="margin-top:6px">
            <summary>按单个协作组单独设置群主直联（共 ${groupOverrides.length} 个活跃组）</summary>
            <div class="form-stack" style="margin-top:8px">
              ${
                groupOverrides.length === 0
                  ? `<div class="muted-note">暂无活跃协作组</div>`
                  : groupOverrides
                      .map(
                        (go) => `
                  <div class="uc-override-row">
                    <span>${esc(go.group_name)}</span>
                    <select class="js-uc-grp-override" data-gid="${esc(go.group_id)}">
                      <option value="inherit" ${go.override === "inherit" ? "selected" : ""}>跟随全局设置</option>
                      <option value="allow" ${go.override === "allow" ? "selected" : ""}>允许该群主直接联系</option>
                      <option value="butler" ${go.override === "butler" ? "selected" : ""}>始终转交全局管家判断</option>
                    </select>
                  </div>`
                      )
                      .join("")
              }
            </div>
          </details>

          <div class="uc-subpanel" style="margin-top:4px">
            <div class="uc-subpanel-title">已单独允许直联的普通成员（共 ${whitelisted.length} 人 · 全部往来均强制留痕群聊）</div>
            ${
              whitelisted.length === 0
                ? `<div class="muted-note">当前没有单独放行的普通成员。如需为个别成员放行，可在对应协作组的成员设置中开启。</div>`
                : whitelisted
                    .map(
                      (wm) => `
                <div class="uc-override-row">
                  <div>
                    <strong>${esc(wm.member_name)}</strong>
                    <span class="muted-note"> · ${esc(wm.group_name)} · ${wm.scope === "all" ? "本机与远程渠道" : "仅本机桌面提醒"}</span>
                  </div>
                  <button type="button" class="ghost-xs-btn js-uc-revoke-member" data-mid="${esc(wm.member_id)}" data-mname="${esc(wm.member_name)}">收回直联权限</button>
                </div>`
                    )
                    .join("")
            }
          </div>
        </div>
      </section>

      <!-- 区块 4：最近通知与拦截记录 -->
      <section class="uc-section-card">
        <div class="uc-section-head">
          <div>
            <h3>4. 最近通知与拦截记录</h3>
            <p class="muted-note">透明查看每条提醒的短编号、去向渠道、管家裁决理由或拦截原因。</p>
          </div>
          <div class="uc-filter-bar">
            ${filterTabs
              .map(
                (ft) =>
                  `<button type="button" class="qcollab-pill-btn js-uc-filter ${activeFilter === ft.id ? "is-active" : ""}" data-status="${esc(ft.id)}">${esc(ft.label)}</button>`
              )
              .join("")}
          </div>
        </div>
        <div class="uc-notif-list" id="uc-notif-list">
          ${
            notifs.length === 0
              ? `<div class="muted-note">当前筛选条件下暂无记录。</div>`
              : notifs
                  .map((n) => {
                    const stLbl = statusCnMap[n.status] || n.status;
                    const tierLbl = tierCnMap[n.tier] || n.tier;
                    const logs = Array.isArray(n.delivery_log) ? n.delivery_log : [];
                    return `
                    <details class="uc-notif-row">
                      <summary>
                        <span class="uc-notif-left">
                          ${n.short_code ? `<span class="uc-code-pill">${esc(n.short_code)}</span>` : ""}
                          <span class="uc-tier-pill is-${esc(String(n.tier || "L2").toLowerCase())}">${esc(tierLbl)}</span>
                          <strong>${esc(n.title || "未命名提醒")}</strong>
                          <span class="muted-note">· ${esc(n.group_name || n.caller_name || "全局管家")}</span>
                        </span>
                        <span class="uc-notif-right">
                          <span class="uc-status-pill ${n.status === "blocked" ? "is-warn" : n.status === "sent" || n.status === "handled" ? "is-ok" : "is-muted"}">${esc(stLbl)}</span>
                          <span class="agent-meta-muted">${esc((n.created_at || "").replace("T", " ").slice(5, 16))}</span>
                        </span>
                      </summary>
                      <div class="uc-notif-detail">
                        ${n.body ? `<div>${esc(n.body)}</div>` : ""}
                        ${n.butler_reason ? `<div class="muted-note">处理说明：${esc(n.butler_reason)}</div>` : ""}
                        ${
                          logs.length
                            ? `<div class="muted-note">投递轨迹：${logs.map((lg) => `${esc(lg.channel)}(${esc(lg.status)}: ${esc(lg.detail || "")})`).join(" → ")}</div>`
                            : ""
                        }
                      </div>
                    </details>`;
                  })
                  .join("")
          }
        </div>
      </section>
    `;

    // Helper: read current channel list order & enabled flags from DOM
    const collectChannelsFromDom = () =>
      $$("#uc-channel-list .uc-channel-row", host).map((row) => ({
        id: row.dataset.chid,
        enabled: Boolean($(".js-uc-ch-en", row)?.checked),
      }));

    const savePolicyPatch = async (patch, feedbackMsg = "已保存通知与远程沟通设置") => {
      const r = await api("/api/user-comm/settings", { method: "PATCH", body: patch });
      if (r.user_comm) STATE.userComm = r.user_comm;
      if (r.settings) STATE.settings = r.settings;
      toast(feedbackMsg);
      renderUserCommSettings();
    };

    // Channel up/down priority buttons
    $$(".js-uc-move", host).forEach((btn) => {
      btn.addEventListener("click", async () => {
        const idx = Number(btn.dataset.idx);
        const dir = Number(btn.dataset.dir);
        const list = collectChannelsFromDom();
        const nxt = idx + dir;
        if (nxt < 0 || nxt >= list.length) return;
        const tmp = list[idx];
        list[idx] = list[nxt];
        list[nxt] = tmp;
        await savePolicyPatch({ channels: list }, "已更新联系渠道优先顺序");
      });
    });

    // Channel enable checkboxes instant persist
    $$(".js-uc-ch-en", host).forEach((chk) => {
      chk.addEventListener("change", async () => {
        await savePolicyPatch({ channels: collectChannelsFromDom() }, "已更新渠道启用状态");
      });
    });

    // Channel test buttons
    $$(".js-uc-test", host).forEach((btn) => {
      btn.addEventListener("click", async () => {
        const cid = btn.dataset.chid;
        btn.disabled = true;
        try {
          const r = await api(`/api/user-comm/channels/${encodeURIComponent(cid)}/test`, { method: "POST", body: {} });
          toast(r.ok ? r.message || "测试消息已发送" : r.error || "测试发送失败");
        } catch (err) {
          toast(`测试失败：${err.message}`);
        } finally {
          btn.disabled = false;
        }
      });
    });

    // Jump to WeChat bind/rebind under 4. Tools -> External Software Tools with highlight
    $$(".js-uc-bind-wx", host).forEach((btn) => {
      btn.addEventListener("click", () => {
        openSettingsCenter("tools", { subtab: "external", highlightSelector: ".ext-connector-card" });
      });
    });

    // Toggle L1 bypass visibility when owner direct contact changes
    const allowOwnerChk = $("#uc-allow-owner", host);
    const l1Box = $("#uc-l1-bypass-box", host);
    if (allowOwnerChk && l1Box) {
      allowOwnerChk.addEventListener("change", () => {
        l1Box.hidden = allowOwnerChk.checked;
      });
    }

    // Save main policy button
    $("#uc-btn-save-policy", host)?.addEventListener("click", (ev) =>
      runInlineBtnFeedback(ev.currentTarget, { busyText: "保存中…", doneText: "✓ 已保存", holdMs: 1200 }, async () => {
        const modeEl = host.querySelector('input[name="uc-delivery-mode"]:checked');
        const waitMin = Math.max(1, Math.min(15, Number($("#uc-relay-min", host)?.value || 3)));
        const checkedL1 = $$(".js-uc-l1-sub", host)
          .filter((x) => x.checked)
          .map((x) => x.value);
        const stRes = await api("/api/settings", {
          method: "POST",
          body: {
            notif_cards: Boolean($("#uc-ev-cards", host)?.checked),
            notif_approvals: Boolean($("#uc-ev-approvals", host)?.checked),
            notif_done: Boolean($("#uc-ev-done", host)?.checked),
            notif_errors: Boolean($("#uc-ev-errors", host)?.checked),
          },
        });
        if (stRes.settings) STATE.settings = stRes.settings;
        await savePolicyPatch(
          {
            channels: collectChannelsFromDom(),
            delivery_mode: modeEl ? modeEl.value : "ordered_relay",
            relay_wait_seconds: waitMin * 60,
            urgent_broadcast_all: Boolean($("#uc-urgent-broadcast", host)?.checked),
            timezone: $("#uc-timezone", host)?.value || pol.timezone,
            dnd_enabled: Boolean($("#uc-dnd-en", host)?.checked),
            dnd_start: $("#uc-dnd-start", host)?.value || "23:00",
            dnd_end: $("#uc-dnd-end", host)?.value || "08:00",
            dnd_allow_l1: Boolean($("#uc-dnd-allow-l1", host)?.checked),
            allow_owner_direct_contact: Boolean($("#uc-allow-owner", host)?.checked),
            owner_blocked_allow_l1_types: checkedL1,
          },
          "通知与远程沟通设置已保存 ✓"
        );
        const hintEl = $("#uc-save-hint", host);
        if (hintEl) hintEl.textContent = "已于刚刚保存";
      })
    );

    // Per-group override dropdowns
    $$(".js-uc-grp-override", host).forEach((sel) => {
      sel.addEventListener("change", async () => {
        const gid = sel.dataset.gid;
        await api(`/api/groups/${encodeURIComponent(gid)}`, {
          method: "PATCH",
          body: { owner_direct_contact_override: sel.value },
        });
        toast("已更新该协作组的群主直联策略");
      });
    });

    // Revoke whitelisted member direct-contact permission
    $$(".js-uc-revoke-member", host).forEach((btn) => {
      btn.addEventListener("click", async () => {
        const mid = btn.dataset.mid;
        const mname = btn.dataset.mname || "该成员";
        await api(`/api/members/${encodeURIComponent(mid)}`, {
          method: "PATCH",
          body: { direct_user_contact_scope: "none" },
        });
        const r = await api("/api/user-comm/settings");
        if (r.user_comm) STATE.userComm = r.user_comm;
        toast(`已收回 ${mname} 的直接联系用户权限`);
        renderUserCommSettings();
      });
    });

    // Filter recent notifications
    $$(".js-uc-filter", host).forEach((btn) => {
      btn.addEventListener("click", async () => {
        STATE.userCommNotifFilter = btn.dataset.status || "all";
        const r = await api(
          `/api/user-comm/settings?status=${encodeURIComponent(STATE.userCommNotifFilter)}&limit=50`
        );
        if (r.user_comm) STATE.userComm = r.user_comm;
        renderUserCommSettings();
      });
    });
  }

  async function openGlobalSettingsModal() {
    await openSettingsCenter("models");
  }

  async function renderGlobalSettingsModal() {
    const st = STATE.settings;
    const storedTheme = getStoredThemeOverride() || "system";
    const curLang = window.UniTableI18n ? window.UniTableI18n.getLang() : st.ui_lang || "zh-CN";
    const sysDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
    // Tab 1: Language & Appearance (Notifications consolidated into Section 6 per D-56 DEL-09; score card removed per DEL-06)
    const pNotif = $("#set-panel-notif");
    pNotif.innerHTML = `
      <div class="grid-2col">
        <label class="form-field">
          <span>界面语言 / Language</span>
          <select id="st-ui-lang">
            <option value="zh-CN" ${curLang !== "en" ? "selected" : ""}>简体中文</option>
            <option value="en" ${curLang === "en" ? "selected" : ""}>English</option>
          </select>
        </label>
        <label class="form-field">
          <span>界面外观模式（质感淡灰 / 沉稳墨黑）</span>
          <select id="st-theme-mode">
            <option value="system" ${storedTheme === "system" ? "selected" : ""}>跟随系统（当前系统为${sysDark ? "深色" : "浅色"}）</option>
            <option value="light" ${storedTheme === "light" ? "selected" : ""}>浅色（质感淡灰）</option>
            <option value="dark" ${storedTheme === "dark" ? "selected" : ""}>深色（沉稳墨黑）</option>
          </select>
        </label>
      </div>
      <div class="uc-legacy-jump-bar">
        <span>联系渠道排序、提醒事件范围、免打扰时段与群主直联权限已统一在「6. 通知与远程沟通」管理。</span>
        <button type="button" class="secondary-xs-btn" id="st-jump-user-comm">前往管理 →</button>
      </div>
      <div class="mcard-meta">语言与外观切换后立即生效并自动保存，无需额外点击保存按钮。</div>
    `;
    $("#st-jump-user-comm", pNotif)?.addEventListener("click", () => {
      switchSettingsSection("notifications");
    });
    $("#st-ui-lang", pNotif).addEventListener("change", async (e) => {
      const chosenLang = e.target.value;
      window.UniTableI18n?.setLang(chosenLang);
      try {
        const r = await api("/api/settings", { method: "POST", body: { ui_lang: chosenLang } });
        if (r && r.settings) STATE.settings = r.settings;
        toast("已切换并保存界面语言");
      } catch (_err) {}
    });
    $("#st-theme-mode", pNotif).addEventListener("change", (e) => {
      applyColorSchemeMode(e.target.value);
      toast("已切换外观模式");
    });

    // Tab 2: Diagnostics
    const diag = await api("/api/diagnostics");
    $("#set-panel-diag").innerHTML = `
      <strong>最近连接诊断与运行记录（共 ${(diag.logs || []).length} 条）</strong>
      ${
        (diag.logs || []).length === 0
          ? `<div class="muted-note">一切正常，暂无异常报错记录</div>`
          : (diag.logs || [])
              .slice(0, 30)
              .map(
                (l) => `<div class="consensus-row"><strong>[${esc(l.level)}] ${esc(l.title)}</strong> · <span class="agent-meta-muted">${esc(l.created_at)}</span><div class="mcard-meta">${esc(l.detail)}</div></div>`
              )
              .join("")
      }
    `;

    // Tab 3: Storage & Backups (P-11: stData.db_bytes + S19 daily auto-backup)
    const stData = (await api("/api/storage")).storage;
    const dbBytes = Number(stData.db_bytes ?? stData.db_size_bytes ?? 0);
    const pBk = $("#set-panel-backup");
    pBk.innerHTML = `
      <div class="consensus-row">
        <div>本机数据目录：<code>${esc(stData.data_dir)}</code></div>
        <div>数据库大小：${Math.max(1, Math.round(dbBytes / 1024))} KB · 文件修改备份数：${stData.snapshot_count || 0} 条</div>
      </div>
      <label class="check-field">
        <input type="checkbox" id="bk-auto-daily" ${st.auto_daily_backup !== false ? "checked" : ""}>
        <span>开启每日自动备份（每天首次启动或后台运行满 24 小时自动留存 1 份，最多保留最近 14 份自动备份）</span>
      </label>
      <div class="inline-btns">
        <button type="button" class="primary-xs-btn" id="bk-create">立即新建备份</button>
        <button type="button" class="ghost-xs-btn" id="bk-clean">清理 7 天前旧文件快照</button>
      </div>
      <div class="form-stack">
        ${(stData.backups || [])
          .map(
            (b) => `<div class="consensus-row" style="display:flex;justify-content:space-between;align-items:center">
              <span>${esc(b.name)}（${Math.round((b.size_bytes || 0) / 1024)} KB）</span>
              <button type="button" class="ghost-xs-btn bk-rest" data-bname="${esc(b.name)}">恢复此备份</button>
            </div>`
          )
          .join("")}
      </div>
    `;
    $("#bk-auto-daily", pBk)?.addEventListener("change", async (ev) => {
      const enabled = Boolean(ev.target.checked);
      const r = await api("/api/settings", { method: "POST", body: { auto_daily_backup: enabled } });
      if (r.settings) STATE.settings = r.settings;
      toast(enabled ? "已开启每日自动备份" : "已关闭每日自动备份");
    });
    $("#bk-create", pBk).addEventListener("click", (ev) =>
      runInlineBtnFeedback(ev.currentTarget, { busyText: "备份中…", doneText: "✓ 已备份" }, async () => {
        await api("/api/backups", { method: "POST", body: { label: "手动备份" } });
        toast("已创建本地数据库备份");
        await renderGlobalSettingsModal();
      })
    );
    $("#bk-clean", pBk).addEventListener("click", (ev) =>
      runInlineBtnFeedback(ev.currentTarget, { busyText: "清理中…", doneText: "✓ 已清理" }, async () => {
        const r = await api("/api/snapshots/cleanup", { method: "POST", body: { days: 7 } });
        toast(`已清理 ${r.removed || 0} 条过期快照`);
        await renderGlobalSettingsModal();
      })
    );
    $$(".bk-rest", pBk).forEach((btn) => {
      btn.addEventListener("click", async () => {
        const bname = btn.dataset.bname || "";
        const ans = await showInlineAction({
          title: `确认恢复备份「${bname}」？`,
          description: "恢复后将覆盖当前本机数据库中的协作组、聊天记录与设置，建议先新建一份当前备份以防万一。",
          buttons: [
            { id: "cancel", label: "取消", cls: "ghost-sm-btn" },
            { id: "confirm", label: "确认恢复此备份", cls: "danger-sm-btn" },
          ],
        });
        if (ans.choice !== "confirm") return;
        await runInlineBtnFeedback(btn, { busyText: "恢复中…", doneText: "✓ 已恢复" }, async () => {
          await api("/api/backups/restore", { method: "POST", body: { name: bname } });
          toast("已恢复备份，正在刷新页面数据");
          const boot = await api("/api/bootstrap");
          STATE.groups = boot.groups || [];
          STATE.butlerMessages = boot.butler_messages || [];
          renderAll();
        });
      });
    });

    // Tab 5: Privacy
    const priv = await api("/api/privacy");
    $("#set-panel-privacy").innerHTML = `
      <div class="consensus-row">
        <strong>本地与第三方软件数据传输说明</strong>
        <p class="muted-note" style="margin-top:4px">UniTable 本身将所有群聊、个人偏好、模板与文件快照保存在你本机目录，不上传平台云端。当你把某 AI 软件加入协作组并发言时，发给该成员的四部分上下文及其按权限读取的项目文件，会通过本机软件发往你所登录的对应模型服务商。</p>
      </div>
      <strong>项目文件夹访问记录</strong>
      ${
        (priv.records || []).length === 0
          ? `<div class="muted-note">暂无文件夹访问记录</div>`
          : (priv.records || [])
              .map((r) => {
                const kindMap = { read: "只读", write: "读写", exec: "执行命令" };
                const rawKind = String(r.access_kind || r.access_level || "").trim();
                const kindLabel = kindMap[rawKind] || rawKind;
                const metaParts = [kindLabel, r.last_access_at ? `最近访问 ${r.last_access_at}` : ""].filter(Boolean);
                const metaSuffix = metaParts.length ? `（${esc(metaParts.join(" · "))}）` : "";
                return `<div class="consensus-row"><span class="icon-start ico-folder-row"><code>${esc(r.folder_path)}</code></span> · ${esc(r.sw_name)}${metaSuffix}</div>`;
              })
              .join("")
      }
    `;
  }

  async function openUndoDecisionModal(groupId, noticeMsgId) {
    STATE.undoTargetNoticeMsgId = noticeMsgId;
    const r = await api(`/api/groups/${groupId}/undo-preview/${noticeMsgId}`);
    const files = r.modified_files || [];
    const body = $("#undo-decision-body");
    body.innerHTML = `
      <p class="muted-note">撤回后，将从本组共识移除该条群主代做决定，并重新打开原方案分歧对比卡由你亲自选择。以下是该决定（#${r.decision_msg_no}）之后修改过的文件，请勾选需要一并回滚到决定前状态的文件：</p>
      <div class="form-stack undo-files-list">
        ${
          files.length === 0
            ? `<div class="consensus-row">该决定之后没有修改过任何文件，可直接撤回决定。</div>`
            : files
                .map(
                  (f) => `<label class="consensus-row check-field">
                    <input type="checkbox" class="undo-f-chk" value="${esc(f.rel_path)}" checked>
                    <span class="icon-start ico-file-row"><strong>${esc(f.rel_path)}</strong>（由 ${esc(f.member_name)} 在 #${f.msg_no} 修改）</span>
                  </label>`
                )
                .join("")
        }
      </div>
    `;
    openModal("undo-decision-dialog");
  }

  // -------------------- Static DOM Event Bindings --------------------
  function bindStaticEvents() {
    // Left navigation & Settings Center
    $("#btn-nav-butler").addEventListener("click", switchToButler);
    $("#btn-open-new-group").addEventListener("click", openNewGroupModal);
    $("#btn-open-settings").addEventListener("click", () => {
      if (STATE.view === "settings") closeSettingsCenter();
      else openSettingsCenter("models");
    });
    if ($("#btn-lang-toggle")) {
      $("#btn-lang-toggle").addEventListener("click", () => window.UniTableI18n?.toggleLang());
    }
    if ($("#btn-settings-back")) {
      $("#btn-settings-back").addEventListener("click", closeSettingsCenter);
    }
    $$("#settings-stage .settings-nav-btn").forEach((b) => {
      b.addEventListener("click", () => switchSettingsSection(b.dataset.setsec));
    });

    // Unified Chat Viewport & Auto-Follow Controller (global butler + all group chats)
    CHAT_SCROLL.bind();

    const openGlobalSearch = () => {
      $("#inp-global-search").value = "";
      $("#search-results-box").innerHTML = `<div class="empty-hint">输入关键词立即跨群、跨文件、跨管家搜索（支持 ↑↓ 选结果、回车跳转）</div>`;
      openModal("search-dialog");
      setTimeout(() => $("#inp-global-search").focus(), 40);
    };
    $("#btn-open-search").addEventListener("click", openGlobalSearch);

    // Global Cmd/Ctrl + K search, Cmd/Ctrl + , Settings Center, and Esc to exit Settings Center
    document.addEventListener("keydown", (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        openGlobalSearch();
      } else if ((e.metaKey || e.ctrlKey) && e.key === ",") {
        e.preventDefault();
        if (STATE.view === "settings") closeSettingsCenter();
        else openSettingsCenter("models");
      } else if (e.key === "Escape" && STATE.view === "settings") {
        const anyOpenDialog = Array.from(document.querySelectorAll("dialog")).some((d) => d.open);
        if (!anyOpenDialog) {
          e.preventDefault();
          closeSettingsCenter();
        }
      }
    });

    $("#chk-activity-top").addEventListener("change", async (e) => {
      const val = Boolean(e.target.checked);
      STATE.settings.sort_activity_top = val;
      renderLeftSidebar();
      await api("/api/settings", { method: "POST", body: { sort_activity_top: val } });
    });

    // Global Search input (180ms debounce + sequence race guard + listbox ARIA + hover sync)
    let globalSearchTimer = null;
    let globalSearchSeq = 0;
    $("#inp-global-search").addEventListener("input", (e) => {
      const q = e.target.value.trim();
      const box = $("#search-results-box");
      clearTimeout(globalSearchTimer);
      const mySeq = ++globalSearchSeq;
      if (!q) {
        box.innerHTML = `<div class="empty-hint">输入关键词立即搜索</div>`;
        return;
      }
      box.innerHTML = `<div class="ui-state-box"><p>正在搜索「${esc(q)}」…</p></div>`;
      globalSearchTimer = setTimeout(async () => {
        try {
          const r = await api(`/api/search?q=${encodeURIComponent(q)}`, { silentError: true });
          if (mySeq !== globalSearchSeq) return;
          const res = (r && r.results) || {};
          const items = [];
          (res.groups || res.group_messages || []).forEach((gm) => {
            items.push({
              title: `[${gm.group_name}] #${gm.msg_no} ${gm.sender_name}`,
              sub: (gm.text || "").slice(0, 90),
              onClick: async () => {
                closeModal("search-dialog");
                await switchToGroup(gm.group_id);
                setTimeout(() => scrollToMessageNo(gm.msg_no), 120);
              },
            });
          });
          (res.files || []).forEach((f) => {
            items.push({
              title: `[${f.group_name}] · 文件 ${f.rel_path}`,
              sub: `最近由 ${f.member_name} 修改`,
              onClick: async () => {
                closeModal("search-dialog");
                await switchToGroup(f.group_id);
                STATE.rightCollapsed = false;
                switchRightGroupTab("files");
                loadAndShowFile(f.rel_path, "read");
              },
            });
          });
          (res.butler || res.butler_messages || []).forEach((bm) => {
            items.push({
              title: `[全局管家] ${bm.sender === "user" ? "我" : "管家"}`,
              sub: (bm.text || "").slice(0, 90),
              onClick: () => {
                closeModal("search-dialog");
                switchToButler();
              },
            });
          });
          if (items.length === 0) {
            box.innerHTML = `<div class="ui-state-box"><strong>未找到匹配内容</strong><p>未找到与「${esc(q)}」相关的消息或文件，可换个关键词试试。</p></div>`;
          } else {
            box.innerHTML = "";
            items.forEach((it, idx) => {
              const b = document.createElement("button");
              b.type = "button";
              b.setAttribute("role", "option");
              b.setAttribute("aria-selected", idx === 0 ? "true" : "false");
              b.className = `group-nav-row search-result-row${idx === 0 ? " is-active" : ""}`;
              b.innerHTML = `<div class="group-nav-info"><div class="group-nav-name">${esc(it.title)}</div><div class="group-nav-sub">${esc(it.sub)}</div></div>`;
              b.addEventListener("mouseenter", () => {
                $$("#search-results-box .search-result-row").forEach((rEl) => {
                  const act = rEl === b;
                  rEl.classList.toggle("is-active", act);
                  rEl.setAttribute("aria-selected", act ? "true" : "false");
                });
              });
              b.addEventListener("click", it.onClick);
              box.appendChild(b);
            });
          }
        } catch (_err) {
          if (mySeq !== globalSearchSeq) return;
          box.innerHTML = `<div class="ui-state-box"><strong>搜索暂未响应</strong><p>请检查本地服务状态后重新输入。</p></div>`;
        }
      }, 180);
    });
    $("#inp-global-search").addEventListener("keydown", (e) => {
      if (e.isComposing) return;
      const rows = $$("#search-results-box .search-result-row");
      if (!rows.length) return;
      let curIdx = rows.findIndex((r) => r.classList.contains("is-active"));
      if (curIdx < 0) curIdx = 0;
      if (e.key === "ArrowDown") {
        e.preventDefault();
        rows[curIdx]?.classList.remove("is-active");
        const nextIdx = (curIdx + 1) % rows.length;
        rows[nextIdx]?.classList.add("is-active");
        rows[nextIdx]?.scrollIntoView({ block: "nearest" });
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        rows[curIdx]?.classList.remove("is-active");
        const prevIdx = (curIdx - 1 + rows.length) % rows.length;
        rows[prevIdx]?.classList.add("is-active");
        rows[prevIdx]?.scrollIntoView({ block: "nearest" });
      } else if (e.key === "Enter") {
        e.preventDefault();
        rows[curIdx]?.click();
      }
    });

    // Welcome modal buttons
    $("#btn-welcome-rescan").addEventListener("click", async () => {
      toast("正在扫描本机已安装的 AI 软件与登录状态…");
      const r = await api("/api/softwares/scan", { method: "POST" });
      STATE.softwares = r.softwares;
      renderWelcomeModal(false);
      renderAll();
    });
    $("#btn-welcome-sim-zero").addEventListener("click", () => {
      if (!isDebugModeActive()) return;
      closeSettingsCenter();
      renderWelcomeModal(true);
      openModal("welcome-dialog");
    });
    if ($("#btn-welcome-manual-sw")) {
      $("#btn-welcome-manual-sw").addEventListener("click", () => {
        closeModal("welcome-dialog");
        openSettingsCenter("models", { openManualAdd: true });
      });
    }
    $$(".js-welcome-preset").forEach((pb) => {
      pb.addEventListener("click", () => {
        const pid = pb.dataset.preset || "";
        const presetFallback = {
          deepseek_api: { name: "DeepSeek API", base_url: "https://api.deepseek.com/v1", api_format: "openai" },
          anthropic: { name: "Anthropic Claude API", base_url: "https://api.anthropic.com/v1", api_format: "anthropic" },
          openrouter: { name: "OpenRouter", base_url: "https://openrouter.ai/api/v1", api_format: "openai" },
          volcengine: { name: "豆包 / 火山方舟", base_url: "https://ark.cn-beijing.volces.com/api/v3", api_format: "openai" },
          ollama: { name: "Ollama 本地", base_url: "http://127.0.0.1:11434/v1", api_format: "openai" },
        };
        const p = (STATE.apiPresets || []).find((x) => x.preset_id === pid) || presetFallback[pid];
        if (!p) return;
        if ($("#inp-welcome-api-name")) $("#inp-welcome-api-name").value = p.name || pid;
        if ($("#inp-welcome-api-url")) $("#inp-welcome-api-url").value = p.base_url || "";
        if ($("#sel-welcome-api-fmt")) $("#sel-welcome-api-fmt").value = p.api_format || "auto";
        $$(".js-welcome-preset").forEach((b) => b.classList.toggle("is-active", b === pb));
      });
    });
    $("#btn-welcome-quick-api-save")?.addEventListener("click", async (ev) => {
      const btn = ev.currentTarget;
      const burl = ($("#inp-welcome-api-url")?.value || "").trim();
      if (!burl) return toast("请先选择常用接口或填写接口地址");
      btn.disabled = true;
      btn.textContent = "连接中…";
      try {
        const r = await api("/api/softwares/manual", {
          method: "POST",
          body: {
            name: ($("#inp-welcome-api-name")?.value || "").trim() || "兼容 API 接口",
            kind: "openai_api",
            base_url: burl,
            api_format: $("#sel-welcome-api-fmt")?.value || "auto",
            models: "",
            api_key: ($("#inp-welcome-api-key")?.value || "").trim(),
          },
        });
        if (r.softwares) STATE.softwares = r.softwares;
        if ($("#inp-welcome-api-key")) $("#inp-welcome-api-key").value = "";
        renderWelcomeModal(false);
        renderAll();
        toast("已安全保存并连上首个 AI，点下方「开始使用」即可进入全局管家！");
      } catch (err) {
        toast(err.message || "连接接口失败，请检查地址与密钥");
      } finally {
        btn.disabled = false;
        btn.textContent = "测试并连接首个 AI";
      }
    });
    $("#btn-welcome-start").addEventListener("click", async () => {
      await api("/api/settings", { method: "POST", body: { welcome_completed: true } });
      STATE.settings.welcome_completed = true;
      closeModal("welcome-dialog");
      const wfList = (STATE.toolsCatalog && STATE.toolsCatalog.workflow_skills) || [];
      const onboardWf = wfList.find((w) => w.id === "wf_first_time_onboarding");
      const anyConn = (STATE.softwares || []).some((s) => s.status === "connected");
      const activeGrps = (STATE.groups || []).filter((g) => !g.archived);
      if (onboardWf && onboardWf.enabled && onboardWf.status === "pending" && anyConn && activeGrps.length === 0) {
        try {
          const wr = await api("/api/workflows/wf_first_time_onboarding/run", {
            method: "POST",
            body: { auto_triggered: true },
          });
          if (wr.tools_catalog) STATE.toolsCatalog = wr.tools_catalog;
          if (wr.message && !STATE.butlerMessages.some((m) => m.id === wr.message.id)) {
            STATE.butlerMessages.push(wr.message);
          }
          openButlerFromWorkflow();
        } catch (_err) {}
      }
    });

    // Butler header & IME-safe composer (modern-web-guidance: ime-safe-enter-submit)
    $("#sel-butler-sw").addEventListener("change", async (e) => {
      const sw = swById(e.target.value);
      const defM = sw ? sw.default_model : "";
      const r = await api("/api/settings", { method: "POST", body: { butler_sw_id: e.target.value, butler_model: defM } });
      STATE.settings = r.settings;
      renderButlerHeaderSelectors();
    });
    $("#sel-butler-model").addEventListener("change", async (e) => {
      const r = await api("/api/settings", { method: "POST", body: { butler_model: e.target.value } });
      STATE.settings = r.settings;
    });
    $("#btn-toggle-right-butler").addEventListener("click", () => {
      STATE.rightCollapsed = !STATE.rightCollapsed;
      $("#app-shell").classList.toggle("right-collapsed", STATE.rightCollapsed);
      syncRightSidebarButtons();
    });

    const butlerForm = $("#butler-composer-form");
    const butlerInput = $("#butler-input");
    bindComposerPasteAndDrop(butlerForm, butlerInput, "butler");
    const butlerAttachInp = $("#inp-butler-attach-file") || $("#inp-butler-attach");
    if (butlerAttachInp) {
      butlerAttachInp.addEventListener("change", async (e) => {
        const rawFiles = Array.from(e.target.files || []);
        e.target.value = "";
        if (rawFiles.length) await uploadFilesToTarget(rawFiles, "butler");
      });
    }
    butlerInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey) {
        if (event.isComposing) return;
        event.preventDefault();
        if (event.keyCode === 229) return;
        submitButlerMessage({ queueMode: Boolean(STATE.butlerRunning), interrupt: false });
      }
    });
    butlerForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      await submitButlerMessage({ queueMode: Boolean(STATE.butlerRunning), interrupt: false });
    });
    $("#btn-butler-queue-send")?.addEventListener("click", () => submitButlerMessage({ queueMode: true, interrupt: false }));
    $("#btn-butler-interrupt-send")?.addEventListener("click", () => submitButlerMessage({ queueMode: false, interrupt: true }));
    const triggerOrganizePrefs = async () => {
      toast("全局管家正在为你整理《我的个人偏好》修改建议…");
      await api("/api/butler/messages", {
        method: "POST",
        body: { text: "请结合近期观察帮我整理《我的个人偏好》并生成修改确认卡", mode: "organize_prefs", async: true },
      });
    };
    $("#btn-butler-quick-organize").addEventListener("click", triggerOrganizePrefs);
    $("#btn-side-organize-prefs").addEventListener("click", triggerOrganizePrefs);
    $("#btn-side-open-prefs").addEventListener("click", openPreferencesModal);

    // New Group Dialog
    $("#btn-ng-add-row").addEventListener("click", () => {
      const s0 = STATE.softwares.find((s) => s.status === "connected") || STATE.softwares[0] || { id: "antigravity", default_model: "" };
      STATE.newGroupDraftMembers.push({
        name: "代码核查",
        swId: s0.id,
        model: s0.default_model,
        effort: "low",
        perm: "read",
        roleKind: "worker",
        workspaceMode: "shared",
        roleTitle: "只读挑错与核对风险边界",
        rolePrompt: "",
        isOwner: false,
      });
      renderNewGroupMemberRows();
    });
    $("#btn-ng-submit").addEventListener("click", async () => {
      const subBtn = $("#btn-ng-submit");
      if (subBtn.disabled) return;
      const name = $("#inp-ng-name").value.trim() || "新建协作组";
      const goal = $("#inp-ng-goal").value.trim() || name;
      const folder = $("#inp-ng-folder").value.trim();
      const mode = $("#sel-ng-dispatch").value;
      const oldNgTxt = subBtn.textContent;
      subBtn.disabled = true;
      subBtn.textContent = "正在创建并自动试连…";
      try {
        toast(`正在创建「${name}」并自动试连成员…`);
        const r = await api("/api/groups", {
          method: "POST",
          body: {
            name,
            goal,
            folder_path: folder,
            dispatch_mode: mode,
            members: STATE.newGroupDraftMembers,
            created_from: "direct",
          },
        });
        closeModal("new-group-dialog");
        if (r.group) await switchToGroup(r.group.id);
      } finally {
        subBtn.disabled = false;
        subBtn.textContent = oldNgTxt;
      }
    });

    // Software Manager & API Presets
    $("#btn-swmgr-refresh-quota")?.addEventListener("click", async () => {
      const btn = $("#btn-swmgr-refresh-quota");
      if (btn) btn.disabled = true;
      toast("正在拉取已连接账号的最新额度与恢复时间…");
      try {
        const r = await api("/api/softwares/quota/refresh", { method: "POST", body: {} });
        if (r.softwares) STATE.softwares = r.softwares;
        renderAll();
        renderSoftwareManager();
        toast("已完成账号额度刷新");
      } catch (err) {
        toast(err.message || "额度刷新失败");
      } finally {
        if (btn) btn.disabled = false;
      }
    });

    $("#btn-swmgr-rescan").addEventListener("click", async () => {
      toast("正在重新扫描本机 AI 软件与可用模型…");
      const r = await api("/api/softwares/scan", { method: "POST" });
      STATE.softwares = r.softwares;
      if (Array.isArray(r.dismissed_softwares)) STATE.dismissedSoftwares = r.dismissed_softwares;
      renderAll();
      renderSoftwareManager();
      await renderGlobalSettingsModal();
      const newMap = r.new_models || {};
      const newKeys = Object.keys(newMap);
      const disconn = Array.isArray(r.disconnected) ? r.disconnected : [];
      if (disconn.length) {
        toast(`扫描完成：${disconn.map((x) => x.name || x.id).join("、")} 已掉线，请检查并重新连接`, 5500);
      } else if (newKeys.length) {
        toast(`扫描完成，发现新增模型：${newKeys.map((k) => `${k}(+${newMap[k].length})`).join("、")}`, 4500);
      } else {
        toast("本机扫描已完成");
      }
    });
    $("#btn-swmgr-toggle-add").addEventListener("click", () => {
      $("#swmgr-manual-form").hidden = !$("#swmgr-manual-form").hidden;
    });
    $$("#swmgr-api-presets [data-api-preset]").forEach((pb) => {
      pb.addEventListener("click", () => {
        const pid = pb.dataset.apiPreset;
        const p = (STATE.apiPresets || []).find((x) => x.preset_id === pid);
        if (!p) return;
        $("#sel-msw-kind").value = "openai_api";
        $("#inp-msw-name").value = p.name || pid;
        $("#inp-msw-path").value = p.base_url || "";
        if ($("#sel-msw-api-format")) $("#sel-msw-api-format").value = p.api_format || "auto";
        $("#inp-msw-models").value = (p.fallback_models || []).join(", ");
        toast(`已填入 ${p.name} 接口地址${p.needs_key ? "，请填入密钥后点拉取模型或保存" : "，可直接点拉取模型"}`);
      });
    });
    $$("#swmgr-api-presets [data-web-preset]").forEach((wb) => {
      wb.addEventListener("click", () => {
        const wid = wb.dataset.webPreset;
        const w = (STATE.webToolPresets || []).find((x) => x.id === wid);
        $("#sel-msw-kind").value = "web_browser";
        $("#inp-msw-name").value = (w && w.name) || "网页工具";
        $("#inp-msw-path").value = (w && w.target_url) || "";
        $("#inp-msw-models").value = ((w && w.models) || ["default"]).join(", ");
      });
    });
    if ($("#btn-msw-fetch-models")) {
      $("#btn-msw-fetch-models").addEventListener("click", async () => {
        const burl = $("#inp-msw-path").value.trim();
        const akey = $("#inp-msw-key").value.trim();
        const afmt = ($("#sel-msw-api-format") && $("#sel-msw-api-format").value) || "auto";
        if (!burl) {
          toast("请先填写或点上方按钮填入接口 Base URL");
          return;
        }
        const r = await api("/api/softwares/probe-models", { method: "POST", body: { base_url: burl, api_key: akey, api_format: afmt } });
        const ms = r.models || [];
        if (ms.length) {
          $("#inp-msw-models").value = ms.join(", ");
          toast(`已自动拉取 ${ms.length} 个上游模型`);
        } else {
          toast("接口未返回模型列表，可手动填写模型名");
        }
      });
    }
    $("#btn-msw-cancel").addEventListener("click", () => ($("#swmgr-manual-form").hidden = true));
    $("#btn-msw-save").addEventListener("click", async () => {
      const kind = $("#sel-msw-kind").value;
      const pathOrUrl = $("#inp-msw-path").value.trim();
      const afmt = ($("#sel-msw-api-format") && $("#sel-msw-api-format").value) || "auto";
      const r = await api("/api/softwares/manual", {
        method: "POST",
        body: {
          name: $("#inp-msw-name").value.trim() || "手动添加软件",
          kind,
          binary_path: kind === "custom_cli" || kind === "desktop_cdp" ? pathOrUrl : "",
          base_url: kind === "openai_api" ? pathOrUrl : "",
          api_format: kind === "openai_api" ? afmt : "auto",
          target_url: kind === "web_browser" ? pathOrUrl : "",
          models: $("#inp-msw-models").value.trim(),
          api_key: $("#inp-msw-key").value.trim(),
        },
      });
      STATE.softwares = r.softwares;
      $("#swmgr-manual-form").hidden = true;
      renderAll();
      renderSoftwareManager();
      await renderGlobalSettingsModal();
      toast("已添加并更新连接列表");
    });

    $("#btn-refresh-ext-jobs")?.addEventListener("click", async () => {
      const g = currentGroup();
      if (!g) return;
      const jobs = (STATE.externalJobs || []).filter(
        (j) => j.group_id === g.id && ["queued", "submitting", "running", "needs_user_action"].includes(j.status)
      );
      for (const j of jobs) {
        await api(`/api/external-tools/jobs/${encodeURIComponent(j.id)}/refresh`, { method: "POST", body: {} });
      }
      const r = await api(`/api/external-tools/jobs?group_id=${encodeURIComponent(g.id)}`);
      if (Array.isArray(r.jobs)) {
        const others = (STATE.externalJobs || []).filter((j) => j.group_id !== g.id);
        STATE.externalJobs = [...r.jobs, ...others];
        renderGroupExternalJobs();
      }
      toast("已刷新当前协作组外部网页任务进展");
    });

    // Group Header Controls
    $("#btn-edit-goal-inline").addEventListener("click", () => {
      const g = currentGroup();
      if (!g || g.archived) return;
      const bar = $("#inline-goal-editor");
      bar.hidden = !bar.hidden;
      if (!bar.hidden) {
        $("#inp-inline-goal").value = g.goal || "";
        $("#inp-inline-goal").focus();
      }
    });
    $("#btn-cancel-inline-goal").addEventListener("click", () => ($("#inline-goal-editor").hidden = true));
    $("#btn-save-inline-goal").addEventListener("click", async () => {
      const g = currentGroup();
      if (!g) return;
      const val = $("#inp-inline-goal").value.trim();
      $("#inline-goal-editor").hidden = true;
      await api(`/api/groups/${g.id}`, {
        method: "PATCH",
        body: { goal: val, _change_note: `已将本协作组主目标更新为：「${val}」` },
      });
    });

    $$("#dispatch-popover .dispatch-opt").forEach((b) => {
      b.addEventListener("click", async () => {
        const g = currentGroup();
        if (!g) return;
        const pop = $("#dispatch-popover");
        if (pop && pop.hidePopover) pop.hidePopover();
        await api(`/api/groups/${g.id}`, { method: "PATCH", body: { dispatch_mode: b.dataset.mode } });
      });
    });

    $$("#filter-popover .filter-opt[data-filter]").forEach((b) => {
      b.addEventListener("click", () => {
        STATE.filterMode = b.dataset.filter;
        const pop = $("#filter-popover");
        if (pop && pop.hidePopover) pop.hidePopover();
        renderGroupChat(false);
        renderGroupHeader();
      });
    });

    $("#btn-pause-all").addEventListener("click", (ev) => {
      const g = currentGroup();
      if (!g) return;
      runInlineBtnFeedback(ev.currentTarget, { busyText: g.all_paused ? "恢复中…" : "暂停中…", doneText: g.all_paused ? "✓ 已恢复" : "✓ 已暂停", holdMs: 800 }, () =>
        api(`/api/groups/${g.id}/pause-all`, { method: "POST", body: { pause: !g.all_paused } })
      );
    });

    $("#btn-toggle-right-group").addEventListener("click", () => {
      STATE.rightCollapsed = !STATE.rightCollapsed;
      $("#app-shell").classList.toggle("right-collapsed", STATE.rightCollapsed);
      syncRightSidebarButtons();
    });

    $("#btn-task-status-jump").addEventListener("click", () => {
      STATE.rightCollapsed = false;
      switchRightGroupTab("plan");
    });

    $("#btn-open-add-member").addEventListener("click", () => {
      const pop = $("#members-popover");
      if (pop && pop.hidePopover) pop.hidePopover();
      openAddMemberModal();
    });
    if ($("#btn-addm-ai-draft")) {
      $("#btn-addm-ai-draft").addEventListener("click", async () => {
        const g = currentGroup();
        if (!g) return;
        const btn = $("#btn-addm-ai-draft");
        if (btn.disabled) return;
        const ask = ($("#inp-addm-ai-ask") && $("#inp-addm-ai-ask").value.trim()) || "请结合本组目标补充一位合适的成员";
        btn.disabled = true;
        const oldTxt = btn.textContent;
        btn.textContent = "群主正在挑人…";
        try {
          const r = await api(`/api/groups/${g.id}/ai-draft-member`, { method: "POST", body: { instruction: ask } });
          const d = r.draft || {};
          if (d.sw_id) {
            $("#sel-addm-sw").value = d.sw_id;
            if ($("#sel-addm-sw").onchange) $("#sel-addm-sw").onchange();
          }
          if (d.model) {
            const mSel = $("#sel-addm-model");
            if (!Array.from(mSel.options).some((o) => o.value === d.model)) {
              const opt = document.createElement("option");
              opt.value = d.model;
              opt.textContent = formatModelShortLabel(d.model);
              mSel.appendChild(opt);
            }
            mSel.value = d.model;
          }
          if (d.effort) $("#sel-addm-effort").value = d.effort;
          if (d.perm) $("#sel-addm-perm").value = d.perm;
          if (d.role_kind && $("#sel-addm-rkind")) $("#sel-addm-rkind").value = d.role_kind;
          if (d.workspace_mode && $("#sel-addm-wsmode")) $("#sel-addm-wsmode").value = d.workspace_mode;
          if (d.name !== undefined && $("#inp-addm-name")) $("#inp-addm-name").value = d.name;
          if (d.role_title !== undefined) $("#inp-addm-role").value = d.role_title;
          if (d.role_prompt !== undefined) $("#inp-addm-prompt").value = d.role_prompt;
          if ($("#addm-ai-reason")) {
            $("#addm-ai-reason").hidden = false;
            $("#addm-ai-reason").textContent = `✓ ${d.reason || "群主已为你填好推荐配置，确认无误即可加入"}`;
          }
          toast("群主已为你填好新成员配置");
        } finally {
          btn.disabled = false;
          btn.textContent = oldTxt;
        }
      });
    }
    $("#btn-addm-submit").addEventListener("click", () => {
      const g = currentGroup();
      if (!g) return;
      const subBtn = $("#btn-addm-submit");
      runInlineBtnFeedback(subBtn, { busyText: "试连并加入中…", doneText: "✓ 已发出确认卡", holdMs: 900 }, async () => {
        const addResolved = resolveClientModelAndEffort(swById($("#sel-addm-sw").value), $("#sel-addm-model").value, $("#sel-addm-effort").value);
        await api(`/api/groups/${g.id}/members`, {
          method: "POST",
          body: {
            name: ($("#inp-addm-name") && $("#inp-addm-name").value.trim()) || "",
            sw_id: $("#sel-addm-sw").value,
            model: addResolved.model,
            effort: addResolved.effort,
            perm: $("#sel-addm-perm").value,
            role_kind: $("#sel-addm-rkind") ? $("#sel-addm-rkind").value : "worker",
            workspace_mode: $("#sel-addm-wsmode") ? $("#sel-addm-wsmode").value : "shared",
            role_title: $("#inp-addm-role").value.trim(),
            role_prompt: $("#inp-addm-prompt").value.trim(),
          },
        });
        closeModal("add-member-dialog");
        toast("新成员已试连并发出确认卡");
      });
    });

    // Orange Command Approval Bar (`U-17`: persistent inline detail box!)
    $("#btn-ap-toggle-detail").addEventListener("click", () => {
      const p = $("#ap-detail-panel");
      p.hidden = !p.hidden;
      $("#btn-ap-toggle-detail").textContent = p.hidden ? "查看详情 ▾" : "收起详情 ▴";
    });
    $("#btn-ap-allow").addEventListener("click", (ev) => {
      const g = currentGroup();
      if (!g) return;
      const apId = (g.pending_approval && g.pending_approval.id) || "";
      runInlineBtnFeedback(ev.currentTarget, { busyText: "放行中…", doneText: "✓ 已放行", holdMs: 800 }, () =>
        api(`/api/groups/${g.id}/approval`, { method: "POST", body: { allow: true, approval_id: apId } })
      );
    });
    $("#btn-ap-reject").addEventListener("click", (ev) => {
      const g = currentGroup();
      if (!g) return;
      const apId = (g.pending_approval && g.pending_approval.id) || "";
      const note = $("#inp-ap-reject-note").value.trim();
      $("#inp-ap-reject-note").value = "";
      runInlineBtnFeedback(ev.currentTarget, { busyText: "拒绝中…", doneText: "已拒绝", holdMs: 800 }, () =>
        api(`/api/groups/${g.id}/approval`, { method: "POST", body: { allow: false, note, approval_id: apId } })
      );
    });

    $("#btn-unarchive-group").addEventListener("click", async () => {
      const g = currentGroup();
      if (!g) return;
      await api(`/api/groups/${g.id}`, { method: "PATCH", body: { archived: false, _notify_change: false } });
      toast("已恢复到活动协作组列表");
    });
    if ($("#btn-delete-archived-banner")) {
      $("#btn-delete-archived-banner").addEventListener("click", () => {
        const g = currentGroup();
        if (g) openDeleteGroupModal(g.id);
      });
    }

    // Text Selection Floating `💬 批注` Quote Button (`U-07`)
    const quoteBtn = $("#floating-quote-btn");
    document.addEventListener("mouseup", (e) => {
      if (e.target === quoteBtn || (e.target && e.target.closest && e.target.closest("button, a, .inline-ref-chip"))) {
        return;
      }
      const sel = window.getSelection();
      const text = sel ? sel.toString().trim() : "";
      if (!text || STATE.view !== "group") {
        quoteBtn.hidden = true;
        return;
      }
      const anchorEl = sel.anchorNode && (sel.anchorNode.nodeType === 1 ? sel.anchorNode : sel.anchorNode.parentElement);
      const msgRow = anchorEl && anchorEl.closest ? anchorEl.closest(".msg-row[data-msg-no]") : null;
      if (!msgRow) {
        quoteBtn.hidden = true;
        return;
      }
      const rect = sel.getRangeAt(0).getBoundingClientRect();
      quoteBtn.style.left = `${Math.max(16, Math.min(window.innerWidth - 110, rect.left))}px`;
      quoteBtn.style.top = `${Math.max(12, rect.top - 34)}px`;
      quoteBtn.dataset.msgNo = msgRow.dataset.msgNo;
      quoteBtn.dataset.author = msgRow.dataset.senderName;
      quoteBtn.dataset.snippet = text.slice(0, 120);
      quoteBtn.hidden = false;
    });

    quoteBtn.addEventListener("click", () => {
      const g = currentGroup();
      const author = quoteBtn.dataset.author || "";
      const msgNo = Number(quoteBtn.dataset.msgNo || 0);
      const snippet = quoteBtn.dataset.snippet || "";
      const anchorRectBtn = quoteBtn;
      window.getSelection().removeAllRanges();
      if (g && !g.archived) {
        openInlineCommentPopover(
          anchorRectBtn,
          {
            kind: "chat",
            target_label: `对话 #${msgNo} @${author}`,
            msg_no: msgNo,
            author,
            snippet,
          },
          null,
          false
        );
        quoteBtn.hidden = true;
        return;
      }
      quoteBtn.hidden = true;
    });

    // Group Composer + IME-safe Enter + `@` Keyboard Navigation (`U-09`)
    const gForm = $("#group-composer-form");
    const chatInput = $("#chat-input");
    chatInput.addEventListener("input", () => {
      updateMentionDropdown();
      updateSlashDropdown();
      updateInterruptButtonState();
    });
    chatInput.addEventListener("keydown", (event) => {
      const slashDrop = $("#slash-dropdown");
      if (slashDrop && !slashDrop.hidden && slashCandidates.length > 0) {
        if (event.key === "ArrowDown") {
          event.preventDefault();
          slashActiveIdx = (slashActiveIdx + 1) % slashCandidates.length;
          updateSlashDropdown();
          return;
        }
        if (event.key === "ArrowUp") {
          event.preventDefault();
          slashActiveIdx = (slashActiveIdx - 1 + slashCandidates.length) % slashCandidates.length;
          updateSlashDropdown();
          return;
        }
        if ((event.key === "Enter" || event.key === "Tab") && !event.isComposing && event.keyCode !== 229) {
          event.preventDefault();
          applySlashCandidate(slashCandidates[slashActiveIdx]);
          return;
        }
        if (event.key === "Escape") {
          slashDrop.hidden = true;
          return;
        }
      }
      const drop = $("#mention-dropdown");
      if (!drop.hidden && STATE.mentionCandidates.length > 0) {
        if (event.key === "ArrowDown") {
          event.preventDefault();
          STATE.mentionActiveIdx = (STATE.mentionActiveIdx + 1) % STATE.mentionCandidates.length;
          updateMentionDropdown();
          return;
        }
        if (event.key === "ArrowUp") {
          event.preventDefault();
          STATE.mentionActiveIdx =
            (STATE.mentionActiveIdx + STATE.mentionCandidates.length - 1) % STATE.mentionCandidates.length;
          updateMentionDropdown();
          return;
        }
        if (event.key === "Enter" && !event.isComposing && event.keyCode !== 229) {
          event.preventDefault();
          applyMentionCandidate(STATE.mentionCandidates[STATE.mentionActiveIdx].token);
          return;
        }
        if (event.key === "Escape") {
          drop.hidden = true;
          return;
        }
      }
      if (event.key === "Enter" && !event.shiftKey) {
        if (event.isComposing) return;
        event.preventDefault();
        if (event.keyCode === 229) return;
        gForm.requestSubmit();
      }
    });
    gForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (await handleGroupSlashCommand(chatInput.value)) {
        return;
      }
      const { defaultEnterQueues } = resolveComposerTargets();
      if (defaultEnterQueues) {
        submitGroupMessage({ interrupt: false, queueMode: true });
      } else {
        submitGroupMessage({ interrupt: false, queueMode: false });
      }
    });
    $("#btn-interrupt-send").addEventListener("click", () => submitGroupMessage({ interrupt: true, queueMode: false }));
    if ($("#btn-queue-send")) {
      $("#btn-queue-send").addEventListener("click", () => submitGroupMessage({ interrupt: false, queueMode: true }));
    }
    $("#btn-insert-at").addEventListener("click", () => {
      chatInput.value += (chatInput.value && !chatInput.value.endsWith(" ") ? " @" : "@");
      chatInput.focus();
      updateMentionDropdown();
    });
    $("#btn-insert-slash")?.addEventListener("click", () => {
      chatInput.value = "/";
      chatInput.focus();
      chatInput.setSelectionRange(1, 1);
      slashActiveIdx = 0;
      updateSlashDropdown();
    });
    bindComposerPasteAndDrop(gForm, chatInput, "group");
    $("#inp-attach-file").addEventListener("change", async (e) => {
      const rawFiles = Array.from(e.target.files || []);
      e.target.value = "";
      if (!rawFiles.length) return;
      await uploadFilesToTarget(rawFiles, "group");
    });
    $("#btn-toggle-multiselect").addEventListener("click", () => {
      STATE.multiSelectMode = !STATE.multiSelectMode;
      const msBtn = $("#btn-toggle-multiselect");
      if (msBtn) {
        msBtn.classList.toggle("is-active", STATE.multiSelectMode);
        msBtn.setAttribute("aria-pressed", STATE.multiSelectMode ? "true" : "false");
      }
      if (!STATE.multiSelectMode) {
        STATE.selectedForwardMsgNos.clear();
        STATE.selectedForwardTargets.clear();
      }
      renderComposerPreviewBar();
      renderGroupChat(false);
    });

    // Right Sidebar Tabs & Settings Center Sub-Tabs
    bindAccessibleTabs('#right-group-pane [role="tablist"]', "data-rtab", (val) => switchRightGroupTab(val));
    bindAccessibleTabs('#setsec-tools [role="tablist"]', "data-tooltab", (val) => {
      ["frontend", "platform", "external", "workflows"].forEach((k) => {
        const p = $(`#tools-panel-${k}`);
        if (p) p.hidden = k !== val;
      });
      window.UniTableWorkbench?.renderToolsCenter();
    });
    bindAccessibleTabs('#setsec-system [role="tablist"]', "data-settab", (val) => {
      ["notif", "diag", "backup", "privacy"].forEach((k) => {
        const p = $(`#set-panel-${k}`);
        if (p) p.hidden = k !== val;
      });
    });

    const resizer = $("#right-resizer");
    const resizerHandle = $("#right-resizer-handle");
    const resizerLive = $("#resizer-live");
    if (resizer) {
      if (resizerHandle) resizerHandle.hidden = false;
      let pendingPointerId = null;
      let dragging = false;
      let startX = 0;
      let startY = 0;
      let startWidth = 360;
      let liveTimer = null;

      const announceResize = (msg) => {
        if (!resizerLive) return;
        resizerLive.textContent = msg;
        if (liveTimer) clearTimeout(liveTimer);
        liveTimer = setTimeout(() => {
          if (resizerLive) resizerLive.textContent = "";
        }, 1000);
      };

      const commitSavedRightWidth = (w) => {
        if (!w) return;
        STATE.settings.right_panel_width = w;
        api("/api/settings", { method: "POST", body: { right_panel_width: w } });
      };

      const clearDragState = () => {
        const wasDragging = dragging;
        pendingPointerId = null;
        dragging = false;
        resizer.classList.remove("is-dragging");
        document.body.style.webkitUserSelect = "";
        document.body.style.userSelect = "";
        document.body.style.cursor = "";
        if (wasDragging) {
          const curW = parseInt(getComputedStyle(document.documentElement).getPropertyValue("--right-width"), 10);
          commitSavedRightWidth(curW);
        }
      };

      resizer.addEventListener("pointerdown", (e) => {
        if (e.button !== 0) return;
        pendingPointerId = e.pointerId;
        dragging = false;
        startX = e.clientX;
        startY = e.clientY;
        startWidth =
          parseInt(getComputedStyle(document.documentElement).getPropertyValue("--right-width"), 10) ||
          Number(STATE.settings.right_panel_width || 360);
        try {
          resizer.setPointerCapture(e.pointerId);
        } catch {}
      });

      resizer.addEventListener("pointermove", (e) => {
        if (pendingPointerId !== e.pointerId) return;
        const dx = e.clientX - startX;
        const dy = e.clientY - startY;
        if (!dragging) {
          if (Math.abs(dy) >= 6 && Math.abs(dy) > Math.abs(dx) * 1.25) {
            try {
              if (resizer.hasPointerCapture(e.pointerId)) resizer.releasePointerCapture(e.pointerId);
            } catch {}
            clearDragState();
            return;
          }
          if (Math.abs(dx) < 4 || Math.abs(dx) <= Math.abs(dy) * 1.2) return;
          dragging = true;
          resizer.classList.add("is-dragging");
          document.body.style.webkitUserSelect = "none";
          document.body.style.userSelect = "none";
          document.body.style.cursor = "col-resize";
        }
        applySafeRightWidth(startWidth - dx);
      });

      resizer.addEventListener("pointerup", (e) => {
        if (pendingPointerId !== e.pointerId) return;
        try {
          if (resizer.hasPointerCapture(e.pointerId)) resizer.releasePointerCapture(e.pointerId);
        } catch {}
        clearDragState();
      });
      resizer.addEventListener("pointercancel", clearDragState);
      resizer.addEventListener("lostpointercapture", clearDragState);

      resizer.addEventListener("dblclick", () => {
        const resetW = applySafeRightWidth(360);
        commitSavedRightWidth(resetW);
        announceResize("右侧栏已恢复默认宽度");
      });

      if (resizerHandle) {
        resizerHandle.addEventListener("keydown", (e) => {
          const curW =
            parseInt(getComputedStyle(document.documentElement).getPropertyValue("--right-width"), 10) ||
            Number(STATE.settings.right_panel_width || 360);
          if (e.key === "ArrowLeft") {
            e.preventDefault();
            const nextW = applySafeRightWidth(curW + 16);
            commitSavedRightWidth(nextW);
            announceResize("右侧栏已加宽");
          } else if (e.key === "ArrowRight") {
            e.preventDefault();
            const nextW = applySafeRightWidth(curW - 16);
            commitSavedRightWidth(nextW);
            announceResize("右侧栏已收窄");
          } else if (e.key === "Enter" || e.key === "Home") {
            e.preventDefault();
            const resetW = applySafeRightWidth(360);
            commitSavedRightWidth(resetW);
            announceResize("右侧栏已恢复默认宽度");
          }
        });
      }

      const canScrollVertically = (el, dy) => {
        if (!el || el.hidden) return false;
        const maxScroll = el.scrollHeight - el.clientHeight;
        if (maxScroll <= 1) return false;
        if (dy < 0) return el.scrollTop > 0;
        if (dy > 0) return el.scrollTop < maxScroll - 1;
        return true;
      };

      resizer.addEventListener(
        "wheel",
        (e) => {
          if (dragging || !e.deltaY || Math.abs(e.deltaY) <= Math.abs(e.deltaX)) return;
          const rect = resizer.getBoundingClientRect();
          const chatScroller = $("#butler-stage")?.hidden ? $("#group-chat-scroll") : $("#butler-chat-scroll");
          let rightCandidates = [];
          if (!$("#right-butler-pane")?.hidden) {
            rightCandidates = [$("#right-butler-pane")];
          } else {
            const activePanel = document.querySelector("#right-group-pane .rtab-panel:not([hidden])");
            if (activePanel?.id === "rtab-files") {
              const bottomBox = activePanel.querySelector(".files-bottom-pane");
              const bottomRect = bottomBox?.getBoundingClientRect();
              const viewerSc = activePanel.querySelector(".file-viewer-scroll");
              const listSc = activePanel.querySelector(".files-list-scroll");
              rightCandidates = bottomRect && e.clientY >= bottomRect.top ? [viewerSc, listSc] : [listSc, viewerSc];
            } else {
              rightCandidates = [activePanel?.querySelector(".rtab-scroll-inner") || null];
            }
          }
          const ordered = e.clientX <= rect.left + 2 ? [chatScroller, ...rightCandidates] : [...rightCandidates, chatScroller];
          const targetScroller = ordered.find((sc) => canScrollVertically(sc, e.deltaY)) || null;
          if (targetScroller) targetScroller.scrollBy({ top: e.deltaY, behavior: "auto" });
        },
        { passive: true }
      );
    }

    document.querySelectorAll(".chat-scroll").forEach((sc) => {
      sc.addEventListener("pointerdown", (e) => {
        if (e.button !== 0) return;
        const rect = sc.getBoundingClientRect();
        if (e.clientX < rect.left + sc.clientWidth - 2) return;
        sc.classList.add("is-scrollbar-dragging");
        const endScrollbarDrag = () => {
          sc.classList.remove("is-scrollbar-dragging");
          window.removeEventListener("pointerup", endScrollbarDrag, true);
          window.removeEventListener("mouseup", endScrollbarDrag, true);
          window.removeEventListener("pointercancel", endScrollbarDrag, true);
          window.removeEventListener("blur", endScrollbarDrag);
          window.removeEventListener("pointermove", checkScrollbarPressed, true);
        };
        const checkScrollbarPressed = (ev) => {
          if ((ev.buttons & 1) === 0) endScrollbarDrag();
        };
        window.addEventListener("pointerup", endScrollbarDrag, true);
        window.addEventListener("mouseup", endScrollbarDrag, true);
        window.addEventListener("pointercancel", endScrollbarDrag, true);
        window.addEventListener("blur", endScrollbarDrag);
        window.addEventListener("pointermove", checkScrollbarPressed, true);
      });
    });

    // Files tab buttons
    $("#btn-fsrc-group").addEventListener("click", () => {
      STATE.wikiEditing = false;
      STATE.fileSourceMode = "group";
      renderGroupFilesTab();
    });
    $("#btn-fsrc-tree").addEventListener("click", () => {
      STATE.wikiEditing = false;
      STATE.fileSourceMode = "tree";
      renderGroupFilesTab();
    });
    const wikiTabBtn = $("#btn-fsrc-wiki");
    if (wikiTabBtn) {
      wikiTabBtn.addEventListener("click", async () => {
        if (!(await confirmLeaveMdEditorIfDirty())) return;
        STATE.fileSourceMode = "wiki";
        renderGroupFilesTab();
      });
    }
    const editMdBtnEl = $("#btn-edit-md-file");
    if (editMdBtnEl) {
      editMdBtnEl.addEventListener("click", async () => {
        if (STATE.mdEditing) {
          if (await confirmLeaveMdEditorIfDirty()) renderFileViewerPane();
        } else {
          enterMdEditMode();
        }
      });
    }
    const copiesBtn = $("#btn-fsrc-copies");
    if (copiesBtn) {
      copiesBtn.addEventListener("click", () => {
        STATE.fileSourceMode = "copies";
        renderGroupFilesTab();
      });
    }
    const pmRefBtn = $("#btn-refresh-pm-board");
    if (pmRefBtn) {
      pmRefBtn.addEventListener("click", async () => {
        const g = currentGroup();
        if (!g || g.archived) return;
        toast("正在通知项目经理或群主更新本组进展摘要…");
        await api(`/api/groups/${g.id}/pm-refresh`, { method: "POST" });
      });
    }
    $("#btn-collapse-filelist").addEventListener("click", () => {
      const top = $("#files-top-pane");
      const collapsed = top.classList.toggle("collapsed");
      $("#btn-collapse-filelist").textContent = collapsed ? "展开列表 ▾" : "收起列表 ▴";
    });
    $("#btn-copy-folder-path")?.addEventListener("click", (ev) => {
      const g = currentGroup();
      const fInfo = (g && STATE.groupFiles[g.id]) || {};
      const fullPath = fInfo.folder_path || (g && g.folder_path) || "";
      if (fullPath) {
        const btn = ev.currentTarget;
        copyTextToClipboard(fullPath).then((ok) => {
          if (ok) flashInlineButtonSuccess(btn, "✓ 已复制", 1500);
          else toast("复制失败，请手动选中复制");
        });
      }
    });
    $("#btn-collapse-all-dirs")?.addEventListener("click", () => {
      const g = currentGroup();
      if (!g) return;
      const fInfo = STATE.groupFiles[g.id] || {};
      const expSet = getGroupExpandedDirs(g.id, fInfo.tree || []);
      if (expSet.size > 0) {
        expSet.clear();
      } else {
        (fInfo.tree || []).forEach((n) => {
          if (n.type === "dir" && !String(n.name || "").startsWith(".") && (n.children || []).length > 0) {
            expSet.add(n.rel_path || n.name);
          }
        });
      }
      renderGroupFilesTab();
    });
    $("#files-list-container")?.addEventListener("keydown", (ev) => {
      if (STATE.fileSourceMode !== "tree") return;
      if (!["ArrowDown", "ArrowUp", "ArrowRight", "ArrowLeft"].includes(ev.key)) return;
      const box = $("#files-list-container");
      const visibleRows = Array.from(
        box.querySelectorAll(".tree-dir-summary, .tree-dir-empty, .tree-file-btn")
      ).filter((el) => el.offsetParent !== null);
      const cur = document.activeElement;
      const idx = visibleRows.indexOf(cur);
      if (idx < 0) return;

      if (ev.key === "ArrowDown") {
        ev.preventDefault();
        visibleRows[Math.min(visibleRows.length - 1, idx + 1)]?.focus();
      } else if (ev.key === "ArrowUp") {
        ev.preventDefault();
        visibleRows[Math.max(0, idx - 1)]?.focus();
      } else if (ev.key === "ArrowRight") {
        const det = cur.tagName === "SUMMARY" ? cur.parentElement : null;
        if (det && det.tagName === "DETAILS") {
          ev.preventDefault();
          if (!det.open) det.open = true;
          else visibleRows[Math.min(visibleRows.length - 1, idx + 1)]?.focus();
        }
      } else if (ev.key === "ArrowLeft") {
        const det = cur.tagName === "SUMMARY" ? cur.parentElement : null;
        if (det && det.tagName === "DETAILS" && det.open) {
          ev.preventDefault();
          det.open = false;
        } else {
          const parentDet = cur.parentElement?.closest("details.tree-dir-details");
          if (parentDet) {
            ev.preventDefault();
            parentDet.querySelector(":scope > summary")?.focus();
          }
        }
      }
    });
    $("#btn-open-finder").addEventListener("click", (ev) => {
      const g = currentGroup();
      if (!g) return;
      runInlineBtnFeedback(ev.currentTarget, { busyText: "打开中…", doneText: "✓ 已打开", holdMs: 900 }, () =>
        api(`/api/groups/${g.id}/open-finder`, { method: "POST" })
      );
    });
    $("#btn-vmode-read").addEventListener("click", async () => {
      if (STATE.mdEditing && !(await confirmLeaveMdEditorIfDirty())) return;
      STATE.fileViewerMode = "read";
      renderFileViewerPane();
      if ($("#file-viewer-body")) $("#file-viewer-body").scrollTop = 0;
    });
    if ($("#btn-vmode-raw")) {
      $("#btn-vmode-raw").addEventListener("click", async () => {
        if (STATE.mdLiveDirty && STATE.mdLiveRootEl && !STATE.mdLiveConflict) {
          await flushLiveMdAutoSave({ force: false, explicit: false });
        }
        if (STATE.mdEditing && !(await confirmLeaveMdEditorIfDirty())) return;
        STATE.fileViewerMode = "raw";
        renderFileViewerPane();
        if ($("#file-viewer-body")) $("#file-viewer-body").scrollTop = 0;
      });
    }
    $("#btn-vmode-diff").addEventListener("click", async () => {
      if (STATE.mdLiveDirty && STATE.mdLiveRootEl && !STATE.mdLiveConflict) {
        await flushLiveMdAutoSave({ force: false, explicit: false });
      }
      if (STATE.mdEditing && !(await confirmLeaveMdEditorIfDirty())) return;
      STATE.fileViewerMode = "diff";
      renderFileViewerPane();
      if ($("#file-viewer-body")) $("#file-viewer-body").scrollTop = 0;
    });
    if ($("#btn-open-html-browser")) {
      $("#btn-open-html-browser").addEventListener("click", () => {
        if (STATE.activeFilePath && isHtmlFilePath(STATE.activeFilePath)) {
          openHtmlFileInBrowser(STATE.activeFilePath);
        }
      });
    }
    if ($("#btn-open-wide-reader")) {
      $("#btn-open-wide-reader").addEventListener("click", async () => {
        if (STATE.mdLiveDirty && STATE.mdLiveRootEl && !STATE.mdLiveConflict) {
          await flushLiveMdAutoSave({ force: false, explicit: false });
        }
        openWideReaderModal();
        if (STATE.mdEditing) renderFileViewerPane();
      });
    }
    if ($("#btn-wdoc-edit")) {
      $("#btn-wdoc-edit").addEventListener("click", async () => {
        if (STATE.mdEditing) {
          if (await confirmLeaveMdEditorIfDirty()) {
            renderFileViewerPane();
            renderWideReaderContent();
          }
        } else {
          enterMdEditMode();
          renderWideReaderContent();
        }
      });
    }
    const wideDocDlg = $("#wide-doc-dialog");
    const tryCloseWideDoc = async () => {
      if (STATE.mdLiveDirty && STATE.mdLiveRootEl && !STATE.mdLiveConflict) {
        await flushLiveMdAutoSave({ force: false, explicit: false });
      }
      if (STATE.mdEditing && !(await confirmLeaveMdEditorIfDirty())) return;
      closeModal("wide-doc-dialog");
    };
    if ($("#btn-wdoc-close")) {
      $("#btn-wdoc-close").addEventListener("click", tryCloseWideDoc);
    }
    if (wideDocDlg) {
      wideDocDlg.addEventListener("cancel", (ev) => {
        if (STATE.mdEditing || STATE.mdLiveDirty) {
          ev.preventDefault();
          tryCloseWideDoc();
        }
      });
      wideDocDlg.addEventListener("close", () => {
        if (STATE.mdEditing) renderFileViewerPane();
      });
    }
    if ($("#btn-wdoc-read")) {
      $("#btn-wdoc-read").addEventListener("click", async () => {
        if (STATE.mdEditing && !(await confirmLeaveMdEditorIfDirty())) return;
        STATE.fileViewerMode = "read";
        renderFileViewerPane();
      });
    }
    if ($("#btn-wdoc-raw")) {
      $("#btn-wdoc-raw").addEventListener("click", async () => {
        if (STATE.mdEditing && !(await confirmLeaveMdEditorIfDirty())) return;
        STATE.fileViewerMode = "raw";
        renderFileViewerPane();
      });
    }
    if ($("#btn-wdoc-diff")) {
      $("#btn-wdoc-diff").addEventListener("click", async () => {
        if (STATE.mdEditing && !(await confirmLeaveMdEditorIfDirty())) return;
        STATE.fileViewerMode = "diff";
        renderFileViewerPane();
      });
    }

    // Plan & Consensus inline editors
    $("#btn-add-consensus").addEventListener("click", () => {
      $("#inp-consensus-text").value = "";
      $("#consensus-editor-row").hidden = false;
      $("#inp-consensus-text").focus();
    });
    $("#btn-cancel-consensus").addEventListener("click", () => ($("#consensus-editor-row").hidden = true));
    $("#btn-save-consensus").addEventListener("click", async () => {
      const g = currentGroup();
      const val = $("#inp-consensus-text").value.trim();
      if (!g || !val) return;
      $("#consensus-editor-row").hidden = true;
      const next = [...(g.consensus || []), val];
      await api(`/api/groups/${g.id}`, {
        method: "PATCH",
        body: { consensus: next, _change_note: `你新增了一条本组共识：「${val}」` },
      });
    });

    $("#btn-open-wide-plan-hdr")?.addEventListener("click", () => openWidePlanModal());
    $("#btn-open-wide-plan")?.addEventListener("click", () => openWidePlanModal());
    $$("[data-plan-side-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        STATE.planSideFilter = btn.dataset.planSideFilter || "active";
        renderGroupPlanTab();
      });
    });
    const submitQuickBacklog = async () => {
      const g = currentGroup();
      const inp = $("#inp-quick-backlog");
      if (!g || !inp) return;
      const title = (inp.value || "").trim();
      if (!title) return;
      inp.disabled = true;
      try {
        await api(`/api/groups/${g.id}/plan/items`, {
          method: "POST",
          body: { bucket: "backlog", title, importance: "normal" },
        });
        inp.value = "";
        toast("已记入待分配需求池");
      } finally {
        inp.disabled = false;
      }
    };
    $("#btn-quick-backlog-add")?.addEventListener("click", submitQuickBacklog);
    $("#inp-quick-backlog")?.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        submitQuickBacklog();
      }
    });
    $$("[data-wplan-view]").forEach((btn) => {
      btn.addEventListener("click", () => {
        WIDE_PLAN_STATE.view = btn.dataset.wplanView || "tree";
        WIDE_PLAN_STATE.inlineInsert = null;
        renderWidePlanModal();
      });
    });
    $("#btn-wplan-toggle-collapse")?.addEventListener("click", () => {
      const g = currentGroup();
      const ths = (g && g.plan_tree) || [];
      const allCol = ths.length > 0 && ths.every((th) => WIDE_PLAN_STATE.collapsedThemeIds.has(th.id));
      if (allCol) {
        WIDE_PLAN_STATE.collapsedThemeIds.clear();
      } else {
        ths.forEach((th) => WIDE_PLAN_STATE.collapsedThemeIds.add(th.id));
      }
      renderWidePlanModal();
    });
    $("#sel-wplan-imp-filter")?.addEventListener("change", (ev) => {
      WIDE_PLAN_STATE.impFilter = ev.target.value || "all";
      renderWidePlanModal();
    });
    $("#chk-wplan-hide-done")?.addEventListener("change", (ev) => {
      WIDE_PLAN_STATE.hideDone = Boolean(ev.target.checked);
      renderWidePlanModal();
    });
    $("#btn-wplan-new-theme")?.addEventListener("click", () => {
      WIDE_PLAN_STATE.view = "tree";
      WIDE_PLAN_STATE.inlineInsert = { bucket: "plan", parentId: "", afterItemId: "", depth: 1 };
      renderWidePlanModal();
    });

    $("#btn-add-plan-step").addEventListener("click", () => {
      $("#inp-step-edit-idx").value = "-1";
      $("#inp-step-title").value = "";
      $("#inp-step-criteria").value = "";
      if ($("#inp-step-ai-ask")) $("#inp-step-ai-ask").value = "";
      if ($("#step-ai-reason")) {
        $("#step-ai-reason").hidden = true;
        $("#step-ai-reason").textContent = "";
      }
      if ($("#step-rec-model-wrap")) {
        $("#step-rec-model-wrap").hidden = true;
        $("#step-rec-model-wrap").dataset.recModel = "";
      }
      if ($("#sel-step-after")) $("#sel-step-after").value = "-1";
      $("#plan-step-editor").hidden = false;
      if ($("#inp-step-ai-ask")) $("#inp-step-ai-ask").focus();
      else $("#inp-step-title").focus();
    });
    if ($("#btn-step-ai-draft")) {
      $("#btn-step-ai-draft").addEventListener("click", async () => {
        const g = currentGroup();
        if (!g) return;
        const btn = $("#btn-step-ai-draft");
        if (btn.disabled) return;
        const ask = ($("#inp-step-ai-ask") && $("#inp-step-ai-ask").value.trim()) || "请结合本组目标让下一步更严谨可核对";
        const drafterId = ($("#sel-step-drafter") && $("#sel-step-drafter").value) || "";
        btn.disabled = true;
        const oldTxt = btn.textContent;
        btn.textContent = "正在构思…";
        try {
          const r = await api(`/api/groups/${g.id}/ai-draft-step`, {
            method: "POST",
            body: {
              drafter_member_id: drafterId,
              instruction: ask,
              current_draft: {
                title: $("#inp-step-title").value.trim(),
                owner: $("#sel-step-owner").value,
                criteria: $("#inp-step-criteria").value.trim(),
              },
            },
          });
          const d = r.draft || {};
          if (d.title) $("#inp-step-title").value = d.title;
          if (d.owner) $("#sel-step-owner").value = d.owner;
          if (d.criteria) $("#inp-step-criteria").value = d.criteria;
          if (d.after_step_index !== undefined && $("#sel-step-after")) {
            $("#sel-step-after").value = String(d.after_step_index);
          }
          if ($("#step-ai-reason")) {
            $("#step-ai-reason").hidden = false;
            $("#step-ai-reason").textContent = `✓ 由 @${d.drafter_name || "成员"} 拟定：${d.reason || "请查看上方内容，确认无误即可加入规划"}`;
          }
          const wrap = $("#step-rec-model-wrap");
          const assignee = (g.members || []).find((m) => m.name === $("#sel-step-owner").value);
          if (wrap && d.recommended_model && (!assignee || assignee.model !== d.recommended_model)) {
            wrap.hidden = false;
            wrap.dataset.recModel = d.recommended_model;
            $("#lbl-step-apply-model").textContent = `同步将 @${$("#sel-step-owner").value} 切换为推荐模型 ${d.recommended_model}`;
          } else if (wrap) {
            wrap.hidden = true;
            wrap.dataset.recModel = "";
          }
          toast("已自动填好步骤名称、负责人与核验标准");
        } finally {
          btn.disabled = false;
          btn.textContent = oldTxt;
        }
      });
    }
    $("#btn-cancel-plan-step").addEventListener("click", () => ($("#plan-step-editor").hidden = true));
    $("#btn-save-plan-step").addEventListener("click", async () => {
      const g = currentGroup();
      const title = $("#inp-step-title").value.trim();
      if (!g) return;
      if (!title) {
        toast("请先填写步骤名称，或用上方一句话让成员帮你拟定");
        $("#inp-step-title").focus();
        return;
      }
      const editIdx = Number($("#inp-step-edit-idx").value);
      const owner = $("#sel-step-owner").value;
      const criteria = $("#inp-step-criteria").value.trim();
      const afterIdx = Number(($("#sel-step-after") && $("#sel-step-after").value) || -1);
      const nextPlan = [...(g.plan || [])];
      if (editIdx >= 0 && nextPlan[editIdx]) {
        nextPlan[editIdx] = { ...nextPlan[editIdx], title, owner, criteria };
      } else {
        const newStep = { id: `step-${Date.now()}`, title, owner, criteria, status: "todo", evidence: "" };
        if (afterIdx >= 0 && afterIdx < nextPlan.length) nextPlan.splice(afterIdx + 1, 0, newStep);
        else nextPlan.push(newStep);
      }
      const recWrap = $("#step-rec-model-wrap");
      const recModel = recWrap && !recWrap.hidden && $("#chk-step-apply-model")?.checked ? recWrap.dataset.recModel : "";
      if (recModel) {
        const assignee = (g.members || []).find((m) => m.name === owner);
        if (assignee && assignee.model !== recModel) {
          await api(`/api/members/${assignee.id}`, { method: "PATCH", body: { model: recModel } });
        }
      }
      $("#plan-step-editor").hidden = true;
      await api(`/api/groups/${g.id}`, {
        method: "PATCH",
        body: { plan: nextPlan, _change_note: `你更新了任务规划步骤：「${title}」` },
      });
      toast("已将该步骤写入右侧任务规划");
    });

    // Group Settings Tab
    $("#btn-gset-finder").addEventListener("click", (ev) => {
      const g = currentGroup();
      if (!g) return;
      runInlineBtnFeedback(ev.currentTarget, { busyText: "打开中…", doneText: "✓ 已打开", holdMs: 900 }, () =>
        api(`/api/groups/${g.id}/open-finder`, { method: "POST" })
      );
    });
    const gsetPane = $("#rtab-gsettings");
    const gsetSaveBtn = $("#btn-save-gsettings");
    if (gsetPane && gsetSaveBtn) {
      const markGsetDirty = () => setFormDirtyState("gsettings", true, gsetSaveBtn);
      gsetPane.addEventListener("input", markGsetDirty);
      gsetPane.addEventListener("change", markGsetDirty);
    }
    $("#btn-save-gsettings").addEventListener("click", async (ev) => {
      const g = currentGroup();
      if (!g) return;
      await runInlineBtnFeedback(ev.currentTarget, { busyText: "保存中…", doneText: "✓ 已保存", holdMs: 1500 }, async () => {
        await api(`/api/groups/${g.id}`, {
          method: "PATCH",
          body: {
            name: $("#inp-gset-name").value.trim() || g.name,
            folder_path: $("#inp-gset-folder").value.trim(),
            default_reply_to: $("#sel-gset-replyto").value,
            summary_freq: $("#sel-gset-sumfreq").value,
            fallback_model: $("#sel-gset-fallback").value,
            owner_orchestrate: $("#chk-gset-orchestrate").checked,
            show_actual_payload: $("#chk-gset-showpayload").checked,
            group_prompt: $("#inp-gset-prompt").value.trim(),
            _notify_change: false,
          },
        });
        if ($("#chk-gset-pre-edit-ro")) {
          const nextRo = Boolean($("#chk-gset-pre-edit-ro").checked);
          if ($("#chk-pre-edit-readonly")) $("#chk-pre-edit-readonly").checked = nextRo;
          await api(`/api/groups/${g.id}/ledger`, {
            method: "POST",
            body: { pre_edit_readonly: nextRo },
          });
        }
        setFormDirtyState("gsettings", false, gsetSaveBtn);
        renderGroupChat(false);
      });
    });
    $("#btn-export-group-md").addEventListener("click", (ev) => {
      const g = currentGroup();
      if (!g) return;
      runInlineBtnFeedback(ev.currentTarget, { busyText: "导出中…", doneText: "✓ 已导出", holdMs: 1200 }, async () => {
        const r = await api(`/api/groups/${g.id}/export`);
        const blob = new Blob([r.markdown || ""], { type: "text/markdown;charset=utf-8" });
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = r.filename || `${g.name}.md`;
        a.click();
        URL.revokeObjectURL(a.href);
        toast("已导出本协作组完整记录");
      });
    });
    $("#btn-archive-group").addEventListener("click", (ev) => {
      const g = currentGroup();
      if (!g) return;
      const nextArch = !g.archived;
      runInlineBtnFeedback(ev.currentTarget, { busyText: nextArch ? "归档中…" : "恢复中…", doneText: nextArch ? "✓ 已归档" : "✓ 已恢复", holdMs: 1000 }, async () => {
        await api(`/api/groups/${g.id}`, { method: "PATCH", body: { archived: nextArch, _notify_change: false } });
        toast(nextArch ? "已归档到左侧栏「已归档」折叠区（只读可翻阅）" : "已恢复到活动协作组");
      });
    });
    if ($("#btn-delete-group-cur")) {
      $("#btn-delete-group-cur").addEventListener("click", () => {
        const g = currentGroup();
        if (g) openDeleteGroupModal(g.id);
      });
    }
    if ($("#btn-confirm-delete-group")) {
      $("#btn-confirm-delete-group").addEventListener("click", executeConfirmedDeleteGroup);
    }

    // Undo decision confirm button
    $("#btn-confirm-undo-decision").addEventListener("click", async () => {
      const g = currentGroup();
      if (!g || !STATE.undoTargetNoticeMsgId) return;
      const paths = $$("#undo-decision-body .undo-f-chk:checked").map((c) => c.value);
      await api(`/api/groups/${g.id}/undo-execute/${STATE.undoTargetNoticeMsgId}`, {
        method: "POST",
        body: { rollback_paths: paths },
      });
      closeModal("undo-decision-dialog");
      toast("已撤回该决定并回滚所选文件");
    });

    // Left bottom bar two-state comfort theme toggle + cross-tab storage sync (`D-39`)
    const themeBtn = $("#btn-theme-toggle");
    if (themeBtn) {
      themeBtn.addEventListener("click", () => {
        toggleComfortColorScheme();
      });
    }
    window.addEventListener("storage", (ev) => {
      if (ev.key === "color-scheme") {
        const meta = document.querySelector('meta[name="color-scheme"]');
        if (meta) meta.content = ev.newValue === "light" || ev.newValue === "dark" ? ev.newValue : "light dark";
      }
    });

    // Auth gate overlay, WS reconnect, Bootstrap retry, Zero-software shortcut & Narrow-screen sidebar drawer
    const authForm = $("#unitable-auth-form");
    if (authForm) {
      authForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const inp = $("#inp-auth-token");
        const subBtn = $("#btn-auth-submit");
        const tok = inp ? inp.value.trim() : "";
        if (!tok) {
          showAuthGateOverlay("请输入访问口令");
          return;
        }
        setAuthToken(tok);
        if (subBtn) subBtn.disabled = true;
        try {
          await bootstrap();
          if (inp) inp.value = "";
        } catch (err) {
          if (err && err._authRequired) {
            setAuthToken("");
            showAuthGateOverlay("访问口令无效，请核对后重试");
          }
        } finally {
          if (subBtn) subBtn.disabled = false;
        }
      });
    }
    $("#btn-ws-reconnect")?.addEventListener("click", () => {
      setWsDisconnectBanner(true, "正在重新连接实时通道…");
      connectWebSocket(true);
    });
    $("#btn-bootstrap-retry")?.addEventListener("click", () => {
      bootstrap().catch(() => {});
    });
    $("#btn-ng-go-settings")?.addEventListener("click", () => {
      closeModal("new-group-dialog");
      openSettingsCenter("models");
    });
    const setMobileNavOpen = (open) => {
      const shell = $("#app-shell");
      const bd = $("#mobile-sidebar-backdrop");
      if (open && window.innerWidth <= 960 && !STATE.rightCollapsed) {
        STATE.rightCollapsed = true;
        shell?.classList.add("right-collapsed");
      }
      if (shell) shell.classList.toggle("mobile-nav-open", Boolean(open));
      if (bd) bd.hidden = !open;
    };
    $$("[data-mobile-nav-toggle]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const isOpen = $("#app-shell")?.classList.contains("mobile-nav-open");
        setMobileNavOpen(!isOpen);
      });
    });
    $("#mobile-sidebar-backdrop")?.addEventListener("click", () => setMobileNavOpen(false));
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") {
        const fq = $("#floating-quote-btn");
        if (fq && !fq.hidden) fq.hidden = true;
        if ($("#app-shell")?.classList.contains("mobile-nav-open")) setMobileNavOpen(false);
      }
    });
    $$(".chat-scroll").forEach((sc) => {
      sc.addEventListener("scroll", () => {
        const fq = $("#floating-quote-btn");
        if (fq && !fq.hidden) fq.hidden = true;
      }, { passive: true });
    });
    $(".left-sidebar")?.addEventListener("click", (e) => {
      if (window.innerWidth <= 960 && e.target.closest("button, .group-nav-row")) {
        setMobileNavOpen(false);
      }
    });

    // Settings Demo & Verification Tools (Strictly Server --debug Only)
    if ($("#btn-exit-debug-mode")) {
      $("#btn-exit-debug-mode").addEventListener("click", () => {
        exitDebugMode();
      });
    }
    $("#chk-debug-card-badges").addEventListener("change", (e) => {
      if (!isDebugModeActive()) {
        e.target.checked = false;
        document.body.classList.remove("show-card-badges");
        return;
      }
      document.body.classList.toggle("show-card-badges", e.target.checked);
    });
    $("#btn-demo-welcome").addEventListener("click", () => {
      if (!isDebugModeActive()) return;
      closeSettingsCenter();
      renderWelcomeModal(false);
      openModal("welcome-dialog");
    });
    const runDemoScenario = async (sc) => {
      if (!isDebugModeActive()) {
        toast("仅在服务端开启 --debug 模式时允许触发演示事件");
        return;
      }
      closeSettingsCenter();
      const g = currentGroup();
      if (!g) {
        toast("请先进入或新建一个协作组再触发该群内演示场景");
        return;
      }
      await api(`/api/groups/${g.id}/demo-event`, {
        method: "POST",
        body: { scenario: sc },
      });
      toast("已注入演示事件");
    };
    $("#btn-demo-approval").addEventListener("click", () => runDemoScenario("approval"));
    $("#btn-demo-disagree").addEventListener("click", () => runDemoScenario("disagree_auto"));
    $("#btn-demo-mismatch").addEventListener("click", () => runDemoScenario("mismatch_brief"));
    if ($("#btn-demo-widgets")) {
      $("#btn-demo-widgets").addEventListener("click", () => runDemoScenario("widgets_demo"));
    }
    if ($("#btn-demo-longtask")) {
      $("#btn-demo-longtask").addEventListener("click", () => runDemoScenario("long_task_demo"));
    }
    window.UniTableWorkbench?.bindStaticEvents();
  }

  const DEBUG_MUTED_KEY = "unitable_debug_muted";

  function getDebugModeSource() {
    let sessionMuted = false;
    try {
      sessionMuted = sessionStorage.getItem(DEBUG_MUTED_KEY) === "1";
    } catch (_err) {}
    if (STATE.serverDebugMode && !sessionMuted) return "server";
    return "off";
  }

  function isDebugModeActive() {
    return getDebugModeSource() === "server";
  }

  function applyDebugModeUi(opts = {}) {
    const active = isDebugModeActive();
    STATE.debugMode = active;
    const fold = $("#debug-settings-fold");
    const chk = $("#chk-debug-card-badges");
    const hint = $("#debug-mode-source-hint");
    const exitBtn = $("#btn-exit-debug-mode");
    const t = (zh, en) => (window.UniTableI18n ? window.UniTableI18n.t(zh, en) : zh);
    if (fold) {
      fold.hidden = !active;
      if (!active) {
        fold.open = false;
      } else if (opts.autoOpen) {
        fold.open = true;
      }
    }
    if (!active) {
      if (chk) chk.checked = false;
      document.body.classList.remove("show-card-badges");
    } else {
      if (hint) {
        hint.textContent = t(
          "当前由服务启动参数开启调试模式；点击演示按钮会向当前协作组注入模拟消息。",
          "Debug mode was enabled by the server startup flag; demo buttons inject simulated messages into the current group."
        );
      }
      if (exitBtn) {
        exitBtn.textContent = t("本页暂时隐藏", "Hide for This Tab");
      }
      if (opts.scrollIntoView && fold) {
        requestAnimationFrame(() => fold.scrollIntoView({ behavior: "smooth", block: "nearest" }));
      }
    }
    window.UniTableWorkbench?.renderModelProfilesStudio?.(false);
  }

  function exitDebugMode() {
    try {
      if (STATE.serverDebugMode) {
        sessionStorage.setItem(DEBUG_MUTED_KEY, "1");
      } else {
        sessionStorage.removeItem(DEBUG_MUTED_KEY);
      }
    } catch (_err) {}
    applyDebugModeUi();
    toast(
      window.UniTableI18n
        ? window.UniTableI18n.t(
            "已在本页暂时隐藏调试工具；彻底关闭请去掉 --debug 参数重启服务",
            "Hidden for this tab; restart the server without --debug to disable globally"
          )
        : "已在本页暂时隐藏调试工具；彻底关闭请去掉 --debug 参数重启服务"
    );
  }

  function onLanguageChanged(lang) {
    STATE.settings.ui_lang = lang;
    applyDebugModeUi();
    renderLeftSidebar();
    if (STATE.view === "settings") {
      renderSoftwareManager();
      renderTemplatesModal();
      renderUserCommSettings?.();
      renderGlobalSettingsModal().catch(() => {});
      window.UniTableWorkbench?.renderModelProfilesStudio?.(false);
    } else {
      window.UniTableWorkbench?.renderAssetsTabs();
      window.UniTableWorkbench?.renderToolsCenter();
      window.UniTableWorkbench?.renderModelProfilesStudio?.(false);
    }
    if (STATE.view === "butler") {
      renderButlerRightPane();
      window.UniTableWorkbench?.renderButlerNeedsMeAndChoice?.();
    } else if (STATE.view === "group") {
      renderGroupHeader();
      renderGroupPlanTab();
      window.UniTableWorkbench?.renderPinnedNeedsMeBar();
    }
    window.UniTableI18n?.scheduleApplyDom?.();
  }

  window.UniTableHost = {
    STATE,
    $,
    $$,
    esc,
    api,
    toast,
    formatModelShortLabel,
    resolveBrandKey,
    formatCompactModelAndEffort,
    formatDisplayDuty,
    renderBrandAvatarHtml,
    renderPermMicroIconHtml,
    insertMentionIntoComposer,
    getEffectiveButlerCardState,
    currentGroup,
    swById,
    openModal,
    closeModal,
    openSettingsCenter,
    closeSettingsCenter,
    openButlerFromWorkflow,
    onLanguageChanged,
    showInlineAction,
    scrollToMessageNo,
    loadAndShowFile,
    switchRightGroupTab,
    switchToGroup,
    openTemplatesModal,
    openAddMemberModal,
    openMemberSettingsModal,
    renderAll,
    renderButlerChat,
    renderGroupChat,
    chatScroll: CHAT_SCROLL,
    renderGroupHeader,
    renderGroupPlanTab,
    renderTemplatesModal,
  };

  document.addEventListener("DOMContentLoaded", () => {
    bootstrap().catch((err) => {
      if (err && err._authRequired) return;
      if (!err || !err._toasted) toast(`初始化失败：${err ? err.message : "未知错误"}`, 5000);
    });
  });
})();
