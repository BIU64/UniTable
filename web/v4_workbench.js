/* UniTable Workbench Module — Plain Language, Zero Native Alert/Prompt */
(() => {
  "use strict";

  const CAP_LABELS = {
    text_only: "纯文本可运行",
    fs_search_read: "需读项目文件",
    fs_write: "需改项目文件",
    shell_exec: "需运行命令",
  };

  const TRUST_META = {
    draft: { label: "初稿", cls: "trust-badge-draft" },
    self_checked: { label: "作者已自查", cls: "trust-badge-self" },
    verified: { label: "已由另一位核对", cls: "trust-badge-verified" },
    accepted: { label: "用户已接受", cls: "trust-badge-accepted" },
  };

  const FOLLOWUP_STATUS_META = {
    active: { label: "跟进中", cls: "fup-st-active" },
    paused: { label: "已暂停", cls: "fup-st-paused" },
    alerted: { label: "需你关注", cls: "fup-st-alerted" },
    completed: { label: "已结案", cls: "fup-st-done" },
    cancelled: { label: "已取消", cls: "fup-st-paused" },
  };

  let checklistSearchQuery = "";
  let checklistCategoryFilter = "all";
  let importPreviewCache = null;

  function host() {
    return window.UniTableHost || null;
  }

  function classifySwKindClient(sw) {
    if (!sw) return "native_app";
    const kind = String(sw.kind || "").toLowerCase();
    if (kind === "openai_api") return "api_only";
    if (kind === "custom_cli") return "unrestricted_cli";
    return "native_app";
  }

  function isChecklistCompatibleWithSw(chk, sw) {
    const reqs = Array.isArray(chk.required_capabilities) ? chk.required_capabilities : ["text_only"];
    const swKind = classifySwKindClient(sw);
    if (swKind === "api_only") {
      return reqs.every((r) => r === "text_only");
    }
    return true;
  }

  function highestCapLabel(reqs) {
    const arr = Array.isArray(reqs) && reqs.length ? reqs : ["text_only"];
    if (arr.includes("shell_exec")) return CAP_LABELS.shell_exec;
    if (arr.includes("fs_write")) return CAP_LABELS.fs_write;
    if (arr.includes("fs_search_read")) return CAP_LABELS.fs_search_read;
    return CAP_LABELS.text_only;
  }

  const CONFIRM_BAR_STATE = {
    indexByScope: {},
    listOpenByScope: {},
  };

  const CHOICE_DOCK_STATE = {
    indexByScope: {},
    collapsedByScope: {},
    dismissedUids: new Set(),
    selectedByUid: {},
    otherNoteByUid: {},
  };

  async function withInlineFeedback(btn, opts, asyncFn) {
    if (!btn) return asyncFn();
    const { busyText = "处理中…", doneText = "✓ 已完成", holdMs = 1500 } = opts || {};
    if (btn.dataset.inlineBusy === "1") return;
    const origText = btn.dataset.origText || btn.textContent;
    btn.dataset.origText = origText;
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
        btn.textContent = btn.dataset.origText || origText;
      }, holdMs);
      return res;
    } catch (err) {
      btn.classList.remove("is-inline-busy", "is-inline-done");
      btn.disabled = false;
      btn.dataset.inlineBusy = "0";
      btn.textContent = origText;
      throw err;
    }
  }

  // -------------------- 1. "待确认" (Top Red-Icon Bar) vs "待选择" (Composer Choice Dock) --------------------
  function classifyPendingCard(card) {
    if (!card || card.status !== "pending") return null;
    const ck = String(card.card_kind || "");
    if (ck === "sandbox_preview" || ck === "notice" || ck === "snapshot_card") return null;
    if (ck === "data_view_card" && !card.selectable) return null;
    if (ck === "choice_card" && Array.isArray(card.options) && card.options.length >= 2) {
      return "choice";
    }
    if (ck === "disagree_card" && Array.isArray(card.options) && card.options.length >= 2) {
      return "choice";
    }
    if (ck === "matrix_card" && Array.isArray(card.columns) && card.columns.length >= 2) {
      return "choice";
    }
    return "confirm";
  }

  function formatConfirmCardTitle(card) {
    if (!card) return "事项待确认";
    if (card.title) return card.title;
    if (card.question) return card.question;
    switch (card.card_kind) {
      case "opening_card":
        return "开场分步规划与本组分工确认";
      case "add_member_card":
        return `新成员入群确认：${card.member_name || "新成员"}`;
      case "propose_member_card":
        return `提议添加新成员：${card.role_title || "新成员"}`;
      case "propose_step_card":
        return `建议新增规划步骤：${card.title || "新步骤"}`;
      case "form_card":
        return "参数与配置待确认";
      case "checklist_card":
        return "核对清单待确认";
      case "rating_card":
        return "效果评分待确认";
      case "butler_group_card":
        return `建议创建的协作组配置：${card.group_name || "新协作组"}`;
      case "pref_confirm_card":
        return `个人偏好更新待确认`;
      case "score_card":
        return "偏好贴合度评分待确认";
      case "external_send_card":
        return `外部软件消息待确认：${card.target_label || card.connector_name || "微信"}`;
      case "action_confirm_card":
        return `操作执行前待确认：${card.target_app || card.recipient || "待审核操作"}`;
      case "diff_review_card":
        return `局部改动待逐块审阅${card.source_label ? `：${card.source_label}` : ""}`;
      case "resource_picker_card":
        return "参考文件与资料范围待选择";
      case "data_view_card":
        return "数据表条目待勾选确认";
      default:
        return "卡片内容待确认";
    }
  }

  function buildChoiceDescriptor(scope, groupId, msg) {
    const c = msg.card || {};
    const ck = c.card_kind;
    const uid = scope === "butler" ? `butler:${msg.id}` : `grp:${msg.id}`;
    const prefix = msg.msg_no ? `#${msg.msg_no} ` : "";
    let options = [];
    let isMulti = false;
    let allowOther = true;
    let otherLabel = String(c.other_label || "").trim();
    let otherSummary = String(c.other_summary || "").trim();
    let title = `${prefix}${c.title || c.question || "请选择推进方案"}`;

    if (ck === "choice_card") {
      isMulti = Boolean(c.multi);
      allowOther = c.allow_other !== false;
      options = (c.options || []).map((o) => ({
        id: String(o.id),
        label: o.label || String(o.id),
        summary: o.summary || (o.pros ? `优点：${o.pros}` : ""),
        recommended: Boolean(o.recommended),
      }));
    } else if (ck === "disagree_card") {
      const recId = String(c.recommended_id || "");
      options = (c.options || []).map((o) => ({
        id: String(o.id),
        label: o.label || `方案 ${o.id}`,
        summary: o.approach || (o.pros ? `优点：${o.pros}` : ""),
        recommended: Boolean(o.recommended || (recId && String(o.id) === recId)),
      }));
      title = `${prefix}${c.title || "方案分歧待你选定方向"}`;
    } else if (ck === "matrix_card") {
      const recId = String(c.recommended_id || "");
      options = (c.columns || []).map((col) => ({
        id: String(col.id),
        label: col.label || String(col.id),
        summary: col.author ? `来自 @${col.author}` : "",
        recommended: Boolean(col.recommended || (recId && String(col.id) === recId)),
      }));
      title = `${prefix}${c.title || "多方案对比待你选择"}`;
    }

    // Merge redundant trailing "custom input / fill below" option into the unified last integrated input option
    if (allowOther && options.length >= 2) {
      const tail = options[options.length - 1];
      const tailHay = `${tail.label || ""} ${tail.summary || ""}`;
      if (/(?:请在下方|在下方补充|自定义方向|自定义方案|其他想法|其他方向|按我自己的.*?(?:构思|想法|方向|补充)|custom|specify below|other direction)/i.test(tailHay)) {
        if (!otherLabel) {
          otherLabel = String(tail.label || "").replace(/[（(]\s*(?:请)?在下方(?:补充|填写|输入).*?[）)]/g, "").trim();
        }
        if (!otherSummary) {
          otherSummary = String(tail.summary || "").trim();
        }
        options = options.slice(0, -1);
      }
    }

    return {
      uid,
      scope,
      groupId,
      msg,
      card: c,
      cardKind: ck,
      title,
      prompt: c.prompt || c.reason || "",
      options,
      isMulti,
      allowOther,
      otherLabel: otherLabel || "按我自己的方向",
      otherSummary,
    };
  }

  function flashHighlightTarget(el) {
    if (!el) return;
    el.classList.remove("highlight-flash");
    void el.offsetWidth;
    el.classList.add("highlight-flash");
    setTimeout(() => el.classList.remove("highlight-flash"), 1600);
  }

  function jumpToMessageCard(scope, msg) {
    const h = host();
    if (!h || !msg) return;
    const { STATE, scrollToMessageNo, renderGroupChat } = h;
    if (scope === "butler") {
      h.chatScroll?.pause("butler");
      const bUid = `butler:${msg.id}`;
      const wasFolded = !STATE.expandedCardIds.has(bUid);
      STATE.expandedCardIds.add(bUid);
      if (wasFolded && typeof h.renderButlerChat === "function") h.renderButlerChat(false);
      const row = document.getElementById(`butler-msg-${msg.id}`);
      if (row) {
        const cardEl = row.querySelector(".uni-card, .card-collapsed-bar") || row;
        cardEl.scrollIntoView({ behavior: "smooth", block: "center" });
        flashHighlightTarget(cardEl);
      }
      return;
    }
    h.chatScroll?.pause("group");
    const uid = `grp:${msg.id}`;
    const wasCollapsed = !STATE.expandedCardIds.has(uid);
    STATE.expandedCardIds.add(uid);
    if (wasCollapsed) renderGroupChat(false);
    scrollToMessageNo(msg.msg_no);
    const row = document.getElementById(`msg-no-${msg.msg_no}`);
    const cardEl = row && row.querySelector(".uni-card");
    if (cardEl) flashHighlightTarget(cardEl);
  }

  function getActiveDockedChoiceUid(scope, groupId) {
    const h = host();
    if (!h) return "";
    const { STATE } = h;
    const scopeKey = scope === "butler" ? "butler" : `grp:${groupId || ""}`;
    if (CHOICE_DOCK_STATE.collapsedByScope[scopeKey]) return "";
    const msgs = scope === "butler" ? STATE.butlerMessages || [] : STATE.groupMessages[groupId] || [];
    const visibleDescs = [];
    msgs.forEach((m) => {
      if (!m.card) return;
      const isPending =
        scope === "butler" && h.getEffectiveButlerCardState
          ? h.getEffectiveButlerCardState(m).isPending
          : m.card.status === "pending";
      if (!isPending) return;
      if (classifyPendingCard(m.card) === "choice") {
        const desc = buildChoiceDescriptor(scope, groupId, m);
        if (!CHOICE_DOCK_STATE.dismissedUids.has(desc.uid)) visibleDescs.push(desc);
      }
    });
    if (!visibleDescs.length) return "";
    let curIdx = Number(CHOICE_DOCK_STATE.indexByScope[scopeKey] || 0);
    if (curIdx >= visibleDescs.length) curIdx = visibleDescs.length - 1;
    if (curIdx < 0) curIdx = 0;
    return visibleDescs[curIdx].uid;
  }

  function renderNeedsMeTopBarForScope(barEl, scopeKey, confirmItems, hiddenChoiceCount, onRestoreChoices) {
    const h = host();
    if (!h || !barEl) return;
    const { $, esc } = h;

    if (confirmItems.length === 0 && hiddenChoiceCount === 0) {
      CONFIRM_BAR_STATE.listOpenByScope[scopeKey] = false;
      barEl.hidden = true;
      barEl.innerHTML = "";
      return;
    }

    if (confirmItems.length <= 1) {
      CONFIRM_BAR_STATE.listOpenByScope[scopeKey] = false;
      CONFIRM_BAR_STATE.indexByScope[scopeKey] = 0;
    }

    barEl.hidden = false;
    barEl.innerHTML = "";

    const mainWrap = document.createElement("div");
    mainWrap.className = "pinned-nm-main";

    if (confirmItems.length === 1) {
      const single = confirmItems[0];
      const singleBtn = document.createElement("button");
      singleBtn.type = "button";
      singleBtn.className = "pinned-confirm-single";
      singleBtn.title = single.label;
      singleBtn.setAttribute("data-tip", "定位到原卡片");
      singleBtn.innerHTML = `
        <span class="pinned-red-icon" aria-hidden="true"></span>
        <span class="pinned-nm-lead">待确认</span>
        <span class="pinned-single-sep" aria-hidden="true">·</span>
        <span class="pinned-single-title">${esc(single.label)}</span>
        <span class="pinned-row-arrow" aria-hidden="true">↗</span>
      `;
      singleBtn.addEventListener("click", single.onClick);
      mainWrap.appendChild(singleBtn);
    } else if (confirmItems.length > 1) {
      let curIdx = Number(CONFIRM_BAR_STATE.indexByScope[scopeKey] || 0);
      if (curIdx >= confirmItems.length) curIdx = confirmItems.length - 1;
      if (curIdx < 0) curIdx = 0;
      CONFIRM_BAR_STATE.indexByScope[scopeKey] = curIdx;
      const isListOpen = Boolean(CONFIRM_BAR_STATE.listOpenByScope[scopeKey]);
      const activeItem = confirmItems[curIdx];

      const dropTrigger = document.createElement("button");
      dropTrigger.type = "button";
      dropTrigger.className = `pinned-nm-dropdown-trigger${isListOpen ? " is-open" : ""}`;
      dropTrigger.setAttribute("aria-expanded", isListOpen ? "true" : "false");
      dropTrigger.setAttribute("data-tip", isListOpen ? "收起待确认列表" : "查看全部待确认事项");
      dropTrigger.innerHTML = `
        <span class="pinned-red-icon" aria-hidden="true"></span>
        <span class="pinned-nm-lead">待确认 ${confirmItems.length}</span>
        <span class="ui-chev ${isListOpen ? "is-open" : ""}" aria-hidden="true"></span>
      `;
      dropTrigger.addEventListener("click", (ev) => {
        ev.stopPropagation();
        CONFIRM_BAR_STATE.listOpenByScope[scopeKey] = !CONFIRM_BAR_STATE.listOpenByScope[scopeKey];
        renderNeedsMeTopBarForScope(barEl, scopeKey, confirmItems, hiddenChoiceCount, onRestoreChoices);
      });
      mainWrap.appendChild(dropTrigger);

      const sep = document.createElement("span");
      sep.className = "pinned-v-divider";
      sep.setAttribute("aria-hidden", "true");
      mainWrap.appendChild(sep);

      const activeBtn = document.createElement("button");
      activeBtn.type = "button";
      activeBtn.className = "pinned-confirm-active-btn";
      activeBtn.title = activeItem.label;
      activeBtn.setAttribute("data-tip", "定位到原卡片");
      activeBtn.innerHTML = `
        <span class="pinned-single-title">${esc(activeItem.label)}</span>
        <span class="pinned-row-arrow" aria-hidden="true">↗</span>
      `;
      activeBtn.addEventListener("click", () => {
        CONFIRM_BAR_STATE.listOpenByScope[scopeKey] = false;
        activeItem.onClick();
      });
      mainWrap.appendChild(activeBtn);

      const stepper = document.createElement("div");
      stepper.className = "pinned-nm-stepper";
      stepper.innerHTML = `
        <button type="button" class="cdock-icon-btn pnm-prev" aria-label="上一项" ${curIdx === 0 ? "disabled" : ""}>←</button>
        <span class="cdock-page-num">${curIdx + 1}/${confirmItems.length}</span>
        <button type="button" class="cdock-icon-btn pnm-next" aria-label="下一项" ${curIdx >= confirmItems.length - 1 ? "disabled" : ""}>→</button>
      `;
      $(".pnm-prev", stepper)?.addEventListener("click", (ev) => {
        ev.stopPropagation();
        CONFIRM_BAR_STATE.indexByScope[scopeKey] = Math.max(0, curIdx - 1);
        renderNeedsMeTopBarForScope(barEl, scopeKey, confirmItems, hiddenChoiceCount, onRestoreChoices);
      });
      $(".pnm-next", stepper)?.addEventListener("click", (ev) => {
        ev.stopPropagation();
        CONFIRM_BAR_STATE.indexByScope[scopeKey] = Math.min(confirmItems.length - 1, curIdx + 1);
        renderNeedsMeTopBarForScope(barEl, scopeKey, confirmItems, hiddenChoiceCount, onRestoreChoices);
      });
      mainWrap.appendChild(stepper);

      if (isListOpen) {
        const dropPanel = document.createElement("div");
        dropPanel.className = "pinned-confirm-dropdown";
        dropPanel.setAttribute("role", "listbox");
        confirmItems.forEach((it, idx) => {
          const rowWrap = document.createElement("div");
          rowWrap.className = `pnm-drop-row${idx === curIdx ? " is-current" : ""}`;
          const itemBtn = document.createElement("button");
          itemBtn.type = "button";
          itemBtn.className = `pnm-drop-item${idx === curIdx ? " is-current" : ""}`;
          itemBtn.innerHTML = `
            <span class="cdock-num-badge">${idx + 1}</span>
            <span class="pnm-drop-label">${esc(it.label)}</span>
            <span class="pinned-row-arrow" aria-hidden="true">↗</span>
          `;
          itemBtn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            CONFIRM_BAR_STATE.indexByScope[scopeKey] = idx;
            CONFIRM_BAR_STATE.listOpenByScope[scopeKey] = false;
            renderNeedsMeTopBarForScope(barEl, scopeKey, confirmItems, hiddenChoiceCount, onRestoreChoices);
            it.onClick();
          });
          rowWrap.appendChild(itemBtn);
          if (typeof it.onDismiss === "function") {
            const disBtn = document.createElement("button");
            disBtn.type = "button";
            disBtn.className = "pnm-drop-dismiss";
            disBtn.title = "忽略此建议";
            disBtn.setAttribute("aria-label", "忽略此建议");
            disBtn.textContent = "×";
            disBtn.addEventListener("click", async (ev) => {
              ev.stopPropagation();
              disBtn.disabled = true;
              await it.onDismiss();
            });
            rowWrap.appendChild(disBtn);
          }
          dropPanel.appendChild(rowWrap);
        });
        barEl.appendChild(dropPanel);
      }
    }

    barEl.appendChild(mainWrap);

    if (hiddenChoiceCount > 0) {
      const restoreBtn = document.createElement("button");
      restoreBtn.type = "button";
      restoreBtn.className = "pinned-choice-restore-btn";
      restoreBtn.setAttribute("data-tip", "展开底部待选择面板");
      restoreBtn.innerHTML = `<span class="cdock-q-mini" aria-hidden="true"></span><span>待选择 ${hiddenChoiceCount}</span>`;
      restoreBtn.addEventListener("click", onRestoreChoices);
      barEl.appendChild(restoreBtn);
    }
  }

  function syncComposerPlaceholderForChoiceDock(scopeKey, active) {
    const inp = document.getElementById(scopeKey === "butler" ? "butler-input" : "chat-input");
    if (!inp) return;
    if (!inp.dataset.origPlaceholder) {
      inp.dataset.origPlaceholder = inp.getAttribute("placeholder") || "";
    }
    if (active) {
      inp.setAttribute("placeholder", "上方有待选方案卡片，建议直接在上方点选确认；这里发送的是普通聊天消息…");
    } else if (inp.dataset.origPlaceholder) {
      inp.setAttribute("placeholder", inp.dataset.origPlaceholder);
    }
  }

  function renderChoiceDockForScope(dockEl, scopeKey, allChoiceDescs) {
    const h = host();
    if (!h || !dockEl) return;
    const { $, $$, esc, api, toast } = h;

    const visibleDescs = allChoiceDescs.filter((d) => !CHOICE_DOCK_STATE.dismissedUids.has(d.uid));
    if (visibleDescs.length === 0) {
      dockEl.hidden = true;
      dockEl.innerHTML = "";
      syncComposerPlaceholderForChoiceDock(scopeKey, false);
      return;
    }

    let curIdx = Number(CHOICE_DOCK_STATE.indexByScope[scopeKey] || 0);
    if (curIdx >= visibleDescs.length) curIdx = visibleDescs.length - 1;
    if (curIdx < 0) curIdx = 0;
    CHOICE_DOCK_STATE.indexByScope[scopeKey] = curIdx;

    const cur = visibleDescs[curIdx];
    const isCollapsed = Boolean(CHOICE_DOCK_STATE.collapsedByScope[scopeKey]);
    syncComposerPlaceholderForChoiceDock(scopeKey, !isCollapsed);

    // Preserve active typing / IME composition if background WS refresh re-renders the exact same choice card
    const activeEl = document.activeElement;
    if (
      activeEl &&
      dockEl.contains(activeEl) &&
      activeEl.classList?.contains("cdock-other-input") &&
      dockEl.dataset.activeUid === cur.uid &&
      dockEl.dataset.collapsed === String(isCollapsed) &&
      Number(dockEl.dataset.visibleCount || 0) === visibleDescs.length
    ) {
      return;
    }

    // Initialize default selection (pre-select recommended or first option)
    if (!CHOICE_DOCK_STATE.selectedByUid[cur.uid]) {
      const recOpt = cur.options.find((o) => o.recommended) || cur.options[0];
      CHOICE_DOCK_STATE.selectedByUid[cur.uid] = new Set(recOpt ? [recOpt.id] : []);
    }
    const selSet = CHOICE_DOCK_STATE.selectedByUid[cur.uid];
    const otherVal = CHOICE_DOCK_STATE.otherNoteByUid[cur.uid] || "";

    dockEl.hidden = false;
    dockEl.dataset.activeUid = cur.uid;
    dockEl.dataset.collapsed = String(isCollapsed);
    dockEl.dataset.visibleCount = String(visibleDescs.length);
    dockEl.classList.toggle("is-collapsed", isCollapsed);
    dockEl.innerHTML = `
      <div class="cdock-head">
        <div class="cdock-title-wrap">
          <span class="cdock-q-icon" aria-hidden="true"></span>
          <button type="button" class="cdock-title-jump cdock-jump-btn" title="${esc(cur.title)}" data-tip="定位到原卡片">
            <strong class="cdock-title">${esc(cur.title)}</strong>
            <span class="cdock-title-arrow" aria-hidden="true">↗</span>
          </button>
        </div>
        <div class="cdock-nav-tools">
          ${
            visibleDescs.length > 1
              ? `<button type="button" class="cdock-icon-btn cdock-prev" aria-label="上一条待选择" ${curIdx === 0 ? "disabled" : ""}>←</button>
                 <span class="cdock-page-num">${curIdx + 1}/${visibleDescs.length}</span>
                 <button type="button" class="cdock-icon-btn cdock-next" aria-label="下一条待选择" ${curIdx >= visibleDescs.length - 1 ? "disabled" : ""}>→</button>`
              : ""
          }
          <button type="button" class="cdock-icon-btn cdock-fold-btn" aria-expanded="${!isCollapsed}" data-tip="${isCollapsed ? "展开选项" : "收起选项"}">
            <span class="ui-chev ${isCollapsed ? "" : "is-open"}" aria-hidden="true"></span>
          </button>
          <button type="button" class="cdock-icon-btn cdock-dismiss-btn" data-tip="暂隐到顶部">×</button>
        </div>
      </div>
      <div class="cdock-body" ${isCollapsed ? "hidden" : ""}>
        ${cur.prompt ? `<div class="cdock-prompt-note">${esc(cur.prompt)}</div>` : ""}
        <div class="cdock-opt-list" role="listbox" aria-label="${esc(cur.title)}"></div>
        <div class="cdock-foot">
          <span class="cdock-foot-hint">${cur.isMulti ? "可多选" : ""}</span>
          <div class="cdock-foot-btns">
            <button type="button" class="cdock-skip-btn">暂不决定</button>
            <button type="button" class="cdock-submit-btn">确认选择 <span class="cdock-enter-glyph" aria-hidden="true">↵</span></button>
          </div>
        </div>
      </div>
    `;

    const optListEl = $(".cdock-opt-list", dockEl);
    const syncRowSelectionUI = () => {
      $$(".cdock-opt-row", optListEl).forEach((r) => {
        const oid = r.dataset.optId;
        const active = selSet.has(oid);
        r.classList.toggle("is-selected", active);
        r.setAttribute("aria-selected", active ? "true" : "false");
      });
    };

    cur.options.forEach((opt, idx) => {
      const row = document.createElement("button");
      row.type = "button";
      row.role = "option";
      row.dataset.optId = opt.id;
      row.className = `cdock-opt-row${selSet.has(opt.id) ? " is-selected" : ""}`;
      row.setAttribute("aria-selected", selSet.has(opt.id) ? "true" : "false");
      row.innerHTML = `
        <span class="cdock-num-badge">${idx + 1}</span>
        <span class="cdock-opt-text">
          <span class="cdock-opt-main">${opt.recommended ? `<span class="cdock-rec-tag">（推荐）</span>` : ""}${esc(opt.label)}</span>
          ${opt.summary ? `<small class="cdock-opt-sub">${esc(opt.summary)}</small>` : ""}
        </span>
      `;
      row.addEventListener("click", () => {
        if (cur.isMulti) {
          if (selSet.has(opt.id)) selSet.delete(opt.id);
          else selSet.add(opt.id);
        } else {
          selSet.clear();
          selSet.add(opt.id);
        }
        syncRowSelectionUI();
      });
      optListEl.appendChild(row);
    });

    let otherInputEl = null;
    if (cur.allowOther) {
      const otherIdx = cur.options.length + 1;
      const otherRow = document.createElement("div");
      otherRow.dataset.optId = "__other__";
      otherRow.className = `cdock-opt-row cdock-other-row cdock-other-unified${selSet.has("__other__") ? " is-selected" : ""}`;
      otherRow.innerHTML = `
        <span class="cdock-num-badge">${otherIdx}</span>
        <span class="cdock-opt-text cdock-other-body">
          <span class="cdock-opt-main">${esc(cur.otherLabel || "按我自己的方向")}</span>
          ${cur.otherSummary ? `<small class="cdock-opt-sub">${esc(cur.otherSummary)}</small>` : ""}
          <input type="text" class="cdock-other-input" placeholder="请输入你觉得需要做的方向或具体想法…" value="${esc(otherVal)}">
        </span>
      `;
      otherInputEl = $(".cdock-other-input", otherRow);
      const activateOther = () => {
        if (!cur.isMulti) {
          selSet.clear();
        }
        selSet.add("__other__");
        syncRowSelectionUI();
      };
      otherRow.addEventListener("click", (ev) => {
        activateOther();
        if (ev.target !== otherInputEl) otherInputEl.focus();
      });
      otherInputEl.addEventListener("mousedown", () => {
        activateOther();
      });
      otherInputEl.addEventListener("focus", () => {
        activateOther();
      });
      otherInputEl.addEventListener("compositionstart", () => {
        activateOther();
      });
      otherInputEl.addEventListener("input", (ev) => {
        const txt = ev.target.value;
        CHOICE_DOCK_STATE.otherNoteByUid[cur.uid] = txt;
        activateOther();
      });
      optListEl.appendChild(otherRow);
    }

    const submitChoice = async () => {
      const submitBtn = $(".cdock-submit-btn", dockEl);
      const rawNoteTxt = (otherInputEl ? otherInputEl.value : CHOICE_DOCK_STATE.otherNoteByUid[cur.uid] || "").trim();
      const otherSelected = selSet.has("__other__");
      const chosenIds = Array.from(selSet).filter((x) => x !== "__other__");
      const noteTxt = otherSelected ? rawNoteTxt : "";
      if (otherSelected && !rawNoteTxt && chosenIds.length === 0) {
        toast("请先在输入框填写你的自定义方向，或改选上方预设方案");
        if (otherInputEl) otherInputEl.focus();
        return;
      }
      if (chosenIds.length === 0 && !noteTxt) {
        toast("请先选择一项方案，或在最后一行填写你的其他想法");
        if (otherInputEl) otherInputEl.focus();
        return;
      }
      const primaryId = chosenIds[0] || "自定义方案";
      const allIds = chosenIds.length ? chosenIds : [primaryId];

      await withInlineFeedback(submitBtn, { busyText: "提交中…", doneText: "✓ 已提交", holdMs: 900 }, async () => {
        if (cur.scope === "butler") {
          await api(`/api/butler/cards/${cur.msg.id}`, {
            method: "POST",
            body: {
              card_kind: cur.cardKind,
              action: "confirm",
              selected_id: primaryId,
              selected_ids: allIds,
              note: noteTxt,
            },
          });
        } else if (cur.cardKind === "disagree_card") {
          await api(`/api/groups/${cur.groupId}/cards/${cur.msg.id}`, {
            method: "POST",
            body: {
              card_kind: "disagree_card",
              selected_id: primaryId,
              note: noteTxt,
            },
          });
        } else {
          await api(`/api/groups/${cur.groupId}/widgets/${cur.msg.id}`, {
            method: "POST",
            body: {
              card_kind: cur.cardKind,
              action: "confirm",
              selected_id: primaryId,
              selected_ids: allIds,
              note: noteTxt,
            },
          });
        }
      });
      delete CHOICE_DOCK_STATE.selectedByUid[cur.uid];
      delete CHOICE_DOCK_STATE.otherNoteByUid[cur.uid];
      CHOICE_DOCK_STATE.dismissedUids.delete(cur.uid);
      renderPinnedNeedsMeBar();
    };

    const skipChoice = async () => {
      const skipBtn = $(".cdock-skip-btn", dockEl);
      if (cur.cardKind === "disagree_card") {
        // Disagreement cards stay pending in group consensus until resolved; temporarily tuck to top bar
        CHOICE_DOCK_STATE.dismissedUids.add(cur.uid);
        renderPinnedNeedsMeBar();
        toast("已暂收到顶部待确认条，可随时点击恢复选择");
        return;
      }
      await withInlineFeedback(skipBtn, { busyText: "跳过中…", doneText: "已跳过", holdMs: 600 }, async () => {
        if (cur.scope === "butler") {
          await api(`/api/butler/cards/${cur.msg.id}`, {
            method: "POST",
            body: { card_kind: cur.cardKind, action: "cancel" },
          });
        } else {
          await api(`/api/groups/${cur.groupId}/widgets/${cur.msg.id}`, {
            method: "POST",
            body: { card_kind: cur.cardKind, action: "cancel" },
          });
        }
      });
      renderPinnedNeedsMeBar();
    };

    const rerenderChatForDock = () => {
      if (scopeKey === "butler") h.renderButlerChat?.(false);
      else h.renderGroupChat?.(false);
    };
    $(".cdock-jump-btn", dockEl)?.addEventListener("click", () => jumpToMessageCard(cur.scope, cur.msg));
    $(".cdock-prev", dockEl)?.addEventListener("click", () => {
      CHOICE_DOCK_STATE.indexByScope[scopeKey] = Math.max(0, curIdx - 1);
      renderChoiceDockForScope(dockEl, scopeKey, allChoiceDescs);
      rerenderChatForDock();
    });
    $(".cdock-next", dockEl)?.addEventListener("click", () => {
      CHOICE_DOCK_STATE.indexByScope[scopeKey] = Math.min(visibleDescs.length - 1, curIdx + 1);
      renderChoiceDockForScope(dockEl, scopeKey, allChoiceDescs);
      rerenderChatForDock();
    });
    $(".cdock-fold-btn", dockEl)?.addEventListener("click", () => {
      CHOICE_DOCK_STATE.collapsedByScope[scopeKey] = !CHOICE_DOCK_STATE.collapsedByScope[scopeKey];
      renderChoiceDockForScope(dockEl, scopeKey, allChoiceDescs);
      rerenderChatForDock();
    });
    $(".cdock-dismiss-btn", dockEl)?.addEventListener("click", () => {
      allChoiceDescs.forEach((d) => CHOICE_DOCK_STATE.dismissedUids.add(d.uid));
      renderPinnedNeedsMeBar();
      rerenderChatForDock();
    });
    $(".cdock-submit-btn", dockEl)?.addEventListener("click", submitChoice);
    $(".cdock-skip-btn", dockEl)?.addEventListener("click", skipChoice);

    dockEl.onkeydown = (ev) => {
      if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) {
        ev.preventDefault();
        ev.stopPropagation();
        submitChoice();
        return;
      }
      if (ev.target === otherInputEl) return;
      if (/^[1-9]$/.test(ev.key)) {
        const n = Number(ev.key) - 1;
        if (n < cur.options.length) {
          ev.preventDefault();
          const picked = cur.options[n];
          if (cur.isMulti) {
            if (selSet.has(picked.id)) selSet.delete(picked.id);
            else selSet.add(picked.id);
          } else {
            selSet.clear();
            selSet.add(picked.id);
          }
          syncRowSelectionUI();
        } else if (n === cur.options.length && otherInputEl) {
          ev.preventDefault();
          if (!cur.isMulti) selSet.clear();
          selSet.add("__other__");
          syncRowSelectionUI();
          otherInputEl.focus();
        }
      }
    };
  }

  function renderButlerNeedsMeAndChoice() {
    const h = host();
    if (!h) return;
    const { STATE, $, api, toast } = h;
    const topBar = $("#butler-needs-me-bar");
    const dockEl = $("#butler-choice-dock");
    if (!topBar && !dockEl) return;

    const confirmItems = [];
    const choiceDescs = [];
    (STATE.butlerMessages || []).forEach((bm) => {
      if (!bm.card) return;
      const isPending = h.getEffectiveButlerCardState
        ? h.getEffectiveButlerCardState(bm).isPending
        : bm.card.status === "pending";
      if (!isPending) return;
      const cat = classifyPendingCard(bm.card);
      if (cat === "choice") {
        choiceDescs.push(buildChoiceDescriptor("butler", null, bm));
      } else if (cat === "confirm") {
        const canDismiss =
          bm.card.card_kind === "butler_group_card" || bm.card.card_kind === "pref_confirm_card";
        confirmItems.push({
          kind: "card",
          label: formatConfirmCardTitle(bm.card),
          onClick: () => jumpToMessageCard("butler", bm),
          onDismiss: canDismiss
            ? async () => {
                await api(`/api/butler/cards/${bm.id}`, { method: "POST", body: { action: "cancel" } });
                toast("已忽略该建议卡片");
              }
            : null,
        });
      }
    });

    const hiddenChoices = choiceDescs.filter((d) => CHOICE_DOCK_STATE.dismissedUids.has(d.uid)).length;
    renderNeedsMeTopBarForScope(topBar, "butler", confirmItems, hiddenChoices, () => {
      choiceDescs.forEach((d) => CHOICE_DOCK_STATE.dismissedUids.delete(d.uid));
      CHOICE_DOCK_STATE.collapsedByScope.butler = false;
      renderButlerNeedsMeAndChoice();
    });
    renderChoiceDockForScope(dockEl, "butler", choiceDescs);
    h.chatScroll?.syncPillOffset?.("butler");
    if (h.chatScroll?.isFollowing?.("butler")) {
      h.chatScroll.sync("butler", { immediate: false });
    }
  }

  function renderPinnedNeedsMeBar() {
    const h = host();
    if (!h) return;
    const { STATE, $, currentGroup, switchRightGroupTab } = h;

    if (STATE.view === "butler") {
      renderButlerNeedsMeAndChoice();
    }

    const bar = $("#pinned-needs-me-bar");
    const dockEl = $("#composer-choice-dock");
    const g = currentGroup();
    if (!g || g.archived) {
      if (bar) {
        bar.hidden = true;
        bar.innerHTML = "";
      }
      if (dockEl) {
        dockEl.hidden = true;
        dockEl.innerHTML = "";
      }
      return;
    }

    const scopeKey = `grp:${g.id}`;
    const confirmItems = [];
    const choiceDescs = [];

    const apQueue = Array.isArray(g.pending_approvals)
      ? g.pending_approvals
      : g.pending_approval
      ? [g.pending_approval]
      : [];
    const apBannerVisible = Boolean($("#header-row-2-approval") && !$("#header-row-2-approval").hidden);
    if (!(apQueue.length === 1 && apBannerVisible)) {
      apQueue.forEach((ap, idx) => {
        confirmItems.push({
          kind: "approval",
          label:
            idx === 0
              ? `命令运行申请：@${ap.member_name || "成员"} 请求运行 ${(ap.command || "").slice(0, 28)}`
              : `排队待审命令 #${idx + 1}：@${ap.member_name || "成员"}`,
          onClick: () => {
            const apBar = $("#header-row-2-approval");
            const apDetail = $("#ap-detail-panel");
            if (apDetail && apDetail.hidden) {
              apDetail.hidden = false;
              const detBtn = $("#btn-ap-toggle-detail");
              if (detBtn) detBtn.textContent = "收起详情 ▴";
            }
            if (apBar && !apBar.hidden) {
              apBar.scrollIntoView({ behavior: "smooth", block: "nearest" });
              flashHighlightTarget(apBar);
            }
          },
        });
      });
    }

    const msgs = STATE.groupMessages[g.id] || [];
    msgs.forEach((m) => {
      if (!m.card || m.card.status !== "pending") return;
      const cat = classifyPendingCard(m.card);
      if (cat === "choice") {
        choiceDescs.push(buildChoiceDescriptor("group", g.id, m));
      } else if (cat === "confirm") {
        confirmItems.push({
          kind: "card",
          label: `#${m.msg_no} ${formatConfirmCardTitle(m.card)}`,
          onClick: () => jumpToMessageCard("group", m),
        });
      }
    });

    const alertedFups = (g.followups || []).filter((f) => f.status === "alerted");
    alertedFups.forEach((f) => {
      confirmItems.push({
        kind: "followup",
        label: `定时跟进异常提醒：${f.title || "耗时任务需关注"}`,
        onClick: () => {
          STATE.rightCollapsed = false;
          $("#app-shell")?.classList.remove("right-collapsed");
          switchRightGroupTab("plan");
          flashHighlightTarget($("#followups-sec-box"));
        },
      });
    });

    const hiddenChoices = choiceDescs.filter((d) => CHOICE_DOCK_STATE.dismissedUids.has(d.uid)).length;
    renderNeedsMeTopBarForScope(bar, scopeKey, confirmItems, hiddenChoices, () => {
      choiceDescs.forEach((d) => CHOICE_DOCK_STATE.dismissedUids.delete(d.uid));
      CHOICE_DOCK_STATE.collapsedByScope[scopeKey] = false;
      renderPinnedNeedsMeBar();
    });
    renderChoiceDockForScope(dockEl, scopeKey, choiceDescs);
    h.chatScroll?.syncPillOffset?.("group");
    if (h.chatScroll?.isFollowing?.("group")) {
      h.chatScroll.sync("group", { immediate: false });
    }
  }

  // -------------------- 2. Group Header & Quick Collaboration Bar --------------------
  function syncCompareTriggerState() {
    const h = host();
    if (!h) return;
    const btn = h.$("#btn-qcollab-compare");
    const drawer = h.$("#quick-compare-drawer");
    if (!btn || !drawer) return;
    const isOpen = !drawer.hidden;
    btn.classList.toggle("is-active", isOpen);
    btn.setAttribute("aria-expanded", isOpen ? "true" : "false");
  }

  function renderGroupHeaderEnhancements() {
    const h = host();
    if (!h) return;
    const { $, currentGroup } = h;
    const g = currentGroup();
    if (!g) return;
    const roChk = $("#chk-pre-edit-readonly");
    if (roChk) {
      roChk.checked = Boolean(g.pre_edit_readonly);
      roChk.disabled = Boolean(g.archived);
    }
    const bar = $("#quick-collab-bar");
    if (bar) bar.hidden = Boolean(g.archived);
    const drawer = $("#quick-compare-drawer");
    if (drawer && g.archived) drawer.hidden = true;
    syncCompareTriggerState();
    renderPinnedNeedsMeBar();
  }

  function openQuickCompareDrawer() {
    const h = host();
    if (!h) return;
    const { $, $$, esc, api, toast, currentGroup, swById } = h;
    const g = currentGroup();
    const drawer = $("#quick-compare-drawer");
    if (!g || !drawer) return;
    if (!drawer.hidden) {
      drawer.hidden = true;
      syncCompareTriggerState();
      return;
    }
    const chatInput = $("#chat-input");
    const prefill = (chatInput && chatInput.value.trim()) || g.goal || "";
    const candidates = (g.members || []).filter((m) => m.state !== "paused" && m.state !== "disconnected");

    drawer.hidden = false;
    syncCompareTriggerState();
    drawer.innerHTML = `
      <div class="qcd-head">
        <strong>多成员独立出方案并汇总对比（未收齐前草稿物理隔离，互不参考）</strong>
        <button type="button" class="ghost-xs-btn qcd-close">收起</button>
      </div>
      <label class="form-field">
        <span>要大家分别思考的问题或方案要求</span>
        <input type="text" class="qcd-topic" value="${esc(prefill)}" placeholder="输入需要对比方案的问题…">
      </label>
      <div class="qcd-members-row">
        <span class="mcard-meta">勾选参与独立出方案的成员（至少 2 位受平台权限管控的成员）：</span>
        <div class="qcd-checks"></div>
      </div>
      <div class="inline-btns" style="justify-content:flex-end">
        <button type="button" class="ghost-xs-btn qcd-cancel">取消</button>
        <button type="button" class="primary-xs-btn qcd-run">开始独立出方案并对比</button>
      </div>
    `;
    const checksBox = $(".qcd-checks", drawer);
    let defaultCheckedCount = 0;
    candidates.forEach((m) => {
      const sw = swById(m.sw_id);
      const unrestricted = classifySwKindClient(sw) === "unrestricted_cli";
      const canUse = !unrestricted;
      const checked = canUse && !m.is_owner && defaultCheckedCount < 3;
      if (checked) defaultCheckedCount += 1;
      const lbl = document.createElement("label");
      lbl.className = `qcd-chk-pill ${unrestricted ? "is-disabled" : ""}`;
      const dutyTxt = (h.formatDisplayDuty ? h.formatDisplayDuty(m.role_title, m) : m.role_title) || (m.is_owner ? "统筹规划与验收" : "成员");
      lbl.innerHTML = `
        <input type="checkbox" class="qcd-m-chk" value="${esc(m.name)}" ${checked ? "checked" : ""} ${canUse ? "" : "disabled"}>
        <span>@${esc(m.name)}（${esc(dutyTxt)}）${unrestricted ? "· 自定义命令行不可隔离" : ""}</span>
      `;
      checksBox.appendChild(lbl);
    });
    if (defaultCheckedCount < 2) {
      $$(".qcd-m-chk:not(:disabled)", checksBox)
        .slice(0, 2)
        .forEach((c) => {
          c.checked = true;
        });
    }

    const closeIt = () => {
      drawer.hidden = true;
      syncCompareTriggerState();
    };
    $(".qcd-close", drawer).addEventListener("click", closeIt);
    $(".qcd-cancel", drawer).addEventListener("click", closeIt);
    drawer.onkeydown = (ev) => {
      if (ev.key === "Escape") {
        ev.stopPropagation();
        closeIt();
      }
    };
    requestAnimationFrame(() => $(".qcd-topic", drawer)?.focus());
    $(".qcd-run", drawer).addEventListener("click", async () => {
      const topic = $(".qcd-topic", drawer).value.trim();
      const picked = $$(".qcd-m-chk:checked", checksBox).map((c) => c.value);
      if (!topic) {
        toast("请先填写要大家分别出方案的问题");
        return;
      }
      if (picked.length < 2) {
        toast("请至少勾选 2 位受管控成员参与独立对比");
        return;
      }
      const runBtn = $(".qcd-run", drawer);
      await withInlineFeedback(runBtn, { busyText: "正在安排…", doneText: "✓ 已安排", holdMs: 900 }, async () => {
        await api(`/api/groups/${g.id}/quick-collab`, {
          method: "POST",
          body: {
            action_kind: "isolated_compare",
            prompt_text: topic,
            member_names: picked,
          },
        });
        if (chatInput && chatInput.value.trim() === topic) chatInput.value = "";
        closeIt();
        const cmpBtn = $("#btn-qcollab-compare");
        if (cmpBtn) {
          const old = cmpBtn.textContent;
          cmpBtn.textContent = "✓ 已安排对比";
          setTimeout(() => {
            if (cmpBtn.isConnected) cmpBtn.textContent = old;
          }, 1500);
        }
      });
    });
  }

  // -------------------- 3. Right Plan Tab: Deliverables, Followups & Matter Ledger --------------------
  function renderGroupPlanEnhancements() {
    const h = host();
    if (!h) return;
    const { STATE, $, esc, api, toast, currentGroup, loadAndShowFile, switchRightGroupTab, scrollToMessageNo } = h;
    const g = currentGroup();
    if (!g) return;
    const isArch = Boolean(g.archived);

    if ($("#btn-add-deliverable")) $("#btn-add-deliverable").disabled = isArch;
    if ($("#btn-add-followup")) $("#btn-add-followup").disabled = isArch;
    if ($("#btn-edit-ledger-extra")) $("#btn-edit-ledger-extra").disabled = isArch;

    // 3A. Deliverables & 4-Tier Trust Status
    const dlvBox = $("#deliverables-list-box");
    if (dlvBox) {
      const dlvs = Array.isArray(g.deliverables) ? g.deliverables : [];
      if (dlvs.length === 0) {
        dlvBox.className = "deliverables-list-box muted-note";
        dlvBox.textContent = "成员修改文件或登记成果后在此列出，清晰标明「初稿 / 作者已自查 / 已由另一位核对 / 用户已接受」。";
      } else {
        dlvBox.className = "deliverables-list-box form-stack";
        dlvBox.innerHTML = "";
        dlvs.forEach((d) => {
          const meta = TRUST_META[d.trust_status] || TRUST_META.draft;
          const row = document.createElement("div");
          row.className = "deliverable-card-row";
          row.innerHTML = `
            <div class="mcard-top">
              <button type="button" class="link-xs-btn dlv-open-file" title="在文件阅读区打开查看">${esc(d.rel_path || d.title || "未命名文件")}</button>
              <span class="trust-badge ${meta.cls}">${esc(meta.label)}</span>
            </div>
            <div class="mcard-meta">
              提交人：${esc(d.author || "成员")}${d.verifier ? ` · 核对人：@${esc(d.verifier)}` : ""}${d.msg_no ? ` · <button type="button" class="link-xs-btn dlv-jump-msg">#${d.msg_no}</button>` : ""}${d.updated_at ? ` · ${esc(d.updated_at)}` : ""}
            </div>
            ${d.note ? `<div class="mcard-meta">${esc(d.note)}</div>` : ""}
            ${
              isArch
                ? ""
                : `<div class="inline-btns" style="margin-top:4px">
                    ${
                      d.trust_status !== "verified" && d.trust_status !== "accepted"
                        ? `<button type="button" class="ghost-xs-btn dlv-btn-verify">找另一位核对</button>`
                        : ""
                    }
                    ${
                      d.trust_status !== "accepted"
                        ? `<button type="button" class="primary-xs-btn dlv-btn-accept">标为已接受</button>`
                        : `<button type="button" class="ghost-xs-btn dlv-btn-reopen">退回初稿</button>`
                    }
                  </div>`
            }
          `;
          $(".dlv-open-file", row)?.addEventListener("click", () => {
            if (d.rel_path) {
              STATE.rightCollapsed = false;
              switchRightGroupTab("files");
              loadAndShowFile(d.rel_path, "read");
            }
          });
          $(".dlv-jump-msg", row)?.addEventListener("click", () => {
            if (d.msg_no) scrollToMessageNo(Number(d.msg_no));
          });
          $(".dlv-btn-verify", row)?.addEventListener("click", (ev) => {
            withInlineFeedback(ev.currentTarget, { busyText: "正在指派…", doneText: "✓ 已安排", holdMs: 1400 }, async () => {
              await api(`/api/groups/${g.id}/quick-collab`, {
                method: "POST",
                body: { action_kind: "independent_verify", target_rel_path: d.rel_path || "" },
              });
            });
          });
          $(".dlv-btn-accept", row)?.addEventListener("click", (ev) => {
            withInlineFeedback(ev.currentTarget, { busyText: "标记中…", doneText: "✓ 已接受", holdMs: 1200 }, async () => {
              const r = await api(`/api/groups/${g.id}/deliverables`, {
                method: "POST",
                body: { id: d.id || d.rel_path, trust_status: "accepted" },
              });
              if (r.group) syncUpdatedGroup(r.group);
            });
          });
          $(".dlv-btn-reopen", row)?.addEventListener("click", (ev) => {
            withInlineFeedback(ev.currentTarget, { busyText: "退回中…", doneText: "✓ 已退回", holdMs: 1200 }, async () => {
              const r = await api(`/api/groups/${g.id}/deliverables`, {
                method: "POST",
                body: { id: d.id || d.rel_path, trust_status: "draft" },
              });
              if (r.group) syncUpdatedGroup(r.group);
            });
          });
          dlvBox.appendChild(row);
        });
      }
    }

    // 3B. Continuous Follow-ups & Unattended Auto-Continue Status
    const acBar = $("#auto-continue-status-bar");
    if (acBar) {
      const ac = g.auto_continue && typeof g.auto_continue === "object" ? g.auto_continue : {};
      if (ac.enabled && !isArch) {
        acBar.hidden = false;
        acBar.innerHTML = `
          <div class="auto-continue-bar-head">
            <strong>无人值守续跑已开启（保底 ${Number(ac.reserve_floor_pct ?? 15)}%）</strong>
            <span class="inline-btns" style="gap:4px">
              <button type="button" class="ghost-xs-btn ac-tune-btn">调整</button>
              <button type="button" class="warn-xs-btn ac-stop-btn">停止续跑</button>
            </span>
          </div>
          <div class="mcard-meta">${esc(ac.status_text || "运行中，额度恢复后将自动唤醒继续推进")}</div>
        `;
        $(".ac-tune-btn", acBar)?.addEventListener("click", (ev) => {
          withInlineFeedback(ev.currentTarget, { busyText: "发起中…", doneText: "✓ 已发卡片", holdMs: 800 }, async () => {
            await api(`/api/groups/${g.id}/auto-continue/propose`, { method: "POST", body: { reason: "调整无人值守续跑的保底预留余量或参与成员" } });
            toast("已在群聊中发出无人值守设置确认卡");
          });
        });
        $(".ac-stop-btn", acBar)?.addEventListener("click", (ev) => {
          withInlineFeedback(ev.currentTarget, { busyText: "停止中…", doneText: "✓ 已停止", holdMs: 900 }, async () => {
            const r = await api(`/api/groups/${g.id}/auto-continue/stop`, { method: "POST", body: {} });
            if (r.group) syncUpdatedGroup(r.group);
            toast("已停止本组无人值守自动续跑");
          });
        });
      } else {
        acBar.hidden = true;
        acBar.innerHTML = "";
      }
    }

    const fupBox = $("#followups-list-box");
    if (fupBox) {
      const fups = Array.isArray(g.followups) ? g.followups : [];
      if (fups.length === 0) {
        fupBox.className = "followups-list-box muted-note";
        fupBox.textContent = "暂无持续跟进回查任务；耗时编译、服务监听、或输入 /持续完成 登记的额度恢复定时唤醒都会展示在这里。";
      } else {
        fupBox.className = "followups-list-box form-stack";
        fupBox.innerHTML = "";
        fups.forEach((f) => {
          const stMeta = FOLLOWUP_STATUS_META[f.status] || FOLLOWUP_STATUS_META.active;
          const kindTag =
            f.trigger_kind === "quota_resume"
              ? `<span class="fup-kind-pill">额度恢复唤醒 · 重启有效</span>`
              : f.trigger_kind === "scheduled_plan"
                ? `<span class="fup-kind-pill">无人值守巡检 · 重启有效</span>`
                : "";
          const row = document.createElement("div");
          row.className = `followup-row is-${esc(f.status || "active")}`;
          row.innerHTML = `
            <div class="mcard-top">
              <span class="inline-btns" style="gap:5px"><strong>${esc(f.title || "持续跟进项")}</strong>${kindTag}</span>
              <span class="fup-badge ${stMeta.cls}">${esc(stMeta.label)}</span>
            </div>
            <div class="mcard-meta">
              负责人：@${esc(f.member_name || "成员")} · 每 ${Number(f.interval_sec || 60)} 秒检查 · 已查 ${Number(f.attempts_used || 0)}/${Number(f.max_attempts || 10)} 次
            </div>
            ${f.last_probe_summary ? `<div class="mcard-meta">最近结果：${esc(f.last_probe_summary)}</div>` : ""}
            ${
              isArch || f.status === "completed" || f.status === "cancelled"
                ? ""
                : `<div class="inline-btns" style="margin-top:4px">
                    ${
                      f.status === "paused"
                        ? `<button type="button" class="primary-xs-btn fup-resume">恢复跟进</button>`
                        : `<button type="button" class="ghost-xs-btn fup-pause">暂停</button>`
                    }
                    <button type="button" class="warn-xs-btn fup-cancel">取消跟进</button>
                  </div>`
            }
          `;
          $(".fup-pause", row)?.addEventListener("click", (ev) => {
            withInlineFeedback(ev.currentTarget, { busyText: "暂停中…", doneText: "✓ 已暂停", holdMs: 1200 }, async () => {
              const r = await api(`/api/groups/${g.id}/followups/${f.id}`, { method: "PATCH", body: { action: "pause" } });
              if (r.group) syncUpdatedGroup(r.group);
            });
          });
          $(".fup-resume", row)?.addEventListener("click", (ev) => {
            withInlineFeedback(ev.currentTarget, { busyText: "恢复中…", doneText: "✓ 已恢复", holdMs: 1200 }, async () => {
              const r = await api(`/api/groups/${g.id}/followups/${f.id}`, { method: "PATCH", body: { action: "resume" } });
              if (r.group) syncUpdatedGroup(r.group);
            });
          });
          $(".fup-cancel", row)?.addEventListener("click", (ev) => {
            withInlineFeedback(ev.currentTarget, { busyText: "取消中…", doneText: "✓ 已取消", holdMs: 1200 }, async () => {
              const r = await api(`/api/groups/${g.id}/followups/${f.id}`, { method: "PATCH", body: { action: "cancel" } });
              if (r.group) syncUpdatedGroup(r.group);
              toast("已取消该跟进任务");
            });
          });
          fupBox.appendChild(row);
        });
      }
    }

    // 3C. Matter Ledger: Non-Goals (Boundaries) & Materials/Questions
    const ledBox = $("#ledger-extra-box");
    if (ledBox) {
      const ledger = g.matter_ledger || {};
      const bounds = Array.isArray(ledger.boundaries) ? ledger.boundaries : [];
      const quests = Array.isArray(ledger.materials_and_questions) ? ledger.materials_and_questions : [];
      if (bounds.length === 0 && quests.length === 0) {
        ledBox.className = "ledger-extra-box muted-note";
        ledBox.textContent = "可记录明确不做的范围与待核实的疑问，切换或新增成员时自动同步。";
      } else {
        ledBox.className = "ledger-extra-box form-stack";
        ledBox.innerHTML = `
          ${
            bounds.length
              ? `<div><strong>明确不做的范围：</strong><ul class="plain-bullet-list">${bounds.map((b) => `<li>${esc(b)}</li>`).join("")}</ul></div>`
              : ""
          }
          ${
            quests.length
              ? `<div><strong>资料与待查问题：</strong><ul class="plain-bullet-list">${quests.map((q) => `<li>${esc(q)}</li>`).join("")}</ul></div>`
              : ""
          }
        `;
      }
    }
  }

  function syncUpdatedGroup(updatedGrp) {
    const h = host();
    if (!h || !updatedGrp) return;
    const idx = h.STATE.groups.findIndex((x) => x.id === updatedGrp.id);
    if (idx >= 0) h.STATE.groups[idx] = updatedGrp;
    h.renderGroupHeader();
    h.renderGroupPlanTab();
  }

  function toggleFollowupEditor() {
    const h = host();
    if (!h) return;
    const { $, esc, api, toast, currentGroup } = h;
    const g = currentGroup();
    const box = $("#followup-editor-box");
    if (!g || !box) return;
    if (!box.hidden) {
      box.hidden = true;
      return;
    }
    const memOpts = (g.members || [])
      .map((m) => {
        const dutyTxt = (h.formatDisplayDuty ? h.formatDisplayDuty(m.role_title, m) : m.role_title) || (m.is_owner ? "统筹规划与验收" : "成员");
        return `<option value="${esc(m.id)}">@${esc(m.name)}（${esc(dutyTxt)}）</option>`;
      })
      .join("");
    box.hidden = false;
    box.innerHTML = `
      <label class="form-field">
        <span>跟进事项说明</span>
        <input type="text" class="fe-title" placeholder="例如：等待本地构建产物生成并核对结果">
      </label>
      <div class="grid-2col">
        <label class="form-field"><span>负责成员</span><select class="fe-member">${memOpts}</select></label>
        <label class="form-field">
          <span>本地检查方式（平时不耗额度）</span>
          <select class="fe-pkind">
            <option value="none">到点直接唤醒成员核查</option>
            <option value="file_exists">检查指定文件是否生成</option>
            <option value="tcp_port">检查本机端口是否连通</option>
          </select>
        </label>
      </div>
      <label class="form-field fe-ptarget-wrap" hidden>
        <span class="fe-ptarget-lbl">检查目标</span>
        <input type="text" class="fe-ptarget" placeholder="相对路径（如 dist/app.js）或端口号（如 8080）">
      </label>
      <div class="grid-2col">
        <label class="form-field"><span>检查间隔（秒，至少 30）</span><input type="number" class="fe-int" min="30" max="3600" value="60"></label>
        <label class="form-field"><span>最多检查次数（1~48）</span><input type="number" class="fe-max" min="1" max="48" value="10"></label>
      </div>
      <label class="form-field">
        <span>触发后要求成员做什么</span>
        <input type="text" class="fe-exp" value="核实结果并在群内汇报，处理完毕后结案；若有异常立即置顶提醒我">
      </label>
      <div class="inline-btns">
        <button type="button" class="primary-xs-btn fe-save">启动跟进</button>
        <button type="button" class="ghost-xs-btn fe-cancel">取消</button>
      </div>
    `;
    const pkSel = $(".fe-pkind", box);
    const ptWrap = $(".fe-ptarget-wrap", box);
    pkSel.addEventListener("change", () => {
      ptWrap.hidden = pkSel.value === "none";
      $(".fe-ptarget-lbl", box).textContent = pkSel.value === "tcp_port" ? "本机端口号（如 8080）" : "项目内相对文件路径";
    });
    $(".fe-cancel", box).addEventListener("click", () => {
      box.hidden = true;
    });
    $(".fe-save", box).addEventListener("click", async () => {
      const title = $(".fe-title", box).value.trim();
      if (!title) {
        toast("请填写跟进事项说明");
        return;
      }
      const pkind = pkSel.value;
      const ptarget = $(".fe-ptarget", box).value.trim();
      const probe =
        pkind === "tcp_port"
          ? { kind: "tcp_port", port: Number(ptarget || 0) }
          : pkind === "file_exists"
          ? { kind: "file_exists", path: ptarget }
          : { kind: "none" };
      const r = await api(`/api/groups/${g.id}/followups`, {
        method: "POST",
        body: {
          title,
          member_id: $(".fe-member", box).value,
          intervalSec: Number($(".fe-int", box).value || 60),
          maxAttempts: Number($(".fe-max", box).value || 10),
          probe,
          expectedAction: $(".fe-exp", box).value.trim(),
        },
      });
      box.hidden = true;
      if (r.group) syncUpdatedGroup(r.group);
      toast("已启动持续跟进回查");
    });
  }

  function toggleLedgerExtraEditor() {
    const h = host();
    if (!h) return;
    const { $, esc, api, toast, currentGroup } = h;
    const g = currentGroup();
    const box = $("#ledger-extra-editor");
    if (!g || !box) return;
    if (!box.hidden) {
      box.hidden = true;
      return;
    }
    const ledger = g.matter_ledger || {};
    const bTxt = (ledger.boundaries || []).join("\n");
    const qTxt = (ledger.materials_and_questions || []).join("\n");
    box.hidden = false;
    box.innerHTML = `
      <label class="form-field">
        <span>明确不做的范围（每行一条）</span>
        <textarea rows="2" class="le-bounds" placeholder="例如：本次只改登录校验，不改动支付结算表">${esc(bTxt)}</textarea>
      </label>
      <label class="form-field">
        <span>参考资料与待查问题（每行一条）</span>
        <textarea rows="2" class="le-quests" placeholder="例如：需确认旧版导出文件编码格式">${esc(qTxt)}</textarea>
      </label>
      <div class="inline-btns">
        <button type="button" class="primary-xs-btn le-save">保存修改</button>
        <button type="button" class="ghost-xs-btn le-cancel">取消</button>
      </div>
    `;
    $(".le-cancel", box).addEventListener("click", () => {
      box.hidden = true;
    });
    $(".le-save", box).addEventListener("click", async () => {
      const boundaries = $(".le-bounds", box)
        .value.split("\n")
        .map((s) => s.trim())
        .filter(Boolean);
      const materials_and_questions = $(".le-quests", box)
        .value.split("\n")
        .map((s) => s.trim())
        .filter(Boolean);
      const r = await api(`/api/groups/${g.id}/ledger`, {
        method: "POST",
        body: { boundaries, materials_and_questions },
      });
      box.hidden = true;
      if (r.group) syncUpdatedGroup(r.group);
      toast("已更新本组不做边界与待查问题");
    });
  }

  // -------------------- 4. Butler Enhancements (Cross-Group Pending & Folder Conflict Guard) --------------------
  function renderButlerEnhancements() {
    renderButlerNeedsMeAndChoice();
    const h = host();
    if (!h) return;
    const { STATE, $, esc, switchToGroup } = h;
    const pendBox = $("#butler-pending-list");
    if (!pendBox) return;

    const groupAlerts = (STATE.groups || []).filter(
      (g) => !g.archived && (g.pending_approval || g.dot_state === "need_me")
    );
    const conflicts = Array.isArray(STATE.folderConflicts) ? STATE.folderConflicts : [];
    if (groupAlerts.length === 0 && conflicts.length === 0) return;

    if (pendBox.textContent === "当前没有待确认事项") {
      pendBox.innerHTML = "";
    }
    groupAlerts.forEach((g) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "file-item-btn";
      btn.innerHTML = `<span>协作组「${esc(g.name)}」有待处理事项</span><span class="verify-badge-warn">去查看</span>`;
      btn.addEventListener("click", () => switchToGroup(g.id));
      pendBox.appendChild(btn);
    });
    conflicts.forEach((cf) => {
      const warn = document.createElement("div");
      warn.className = "consensus-row folder-conflict-warn";
      const gNames = (cf.groups || []).map((x) => x.name).join("、");
      warn.innerHTML = `<strong>同目录多群并发提醒：</strong>协作组「${esc(gNames)}」绑定了同一个项目文件夹 <code>${esc(cf.folder_path || "")}</code>，建议在其中一个群将写作者设为「独立工作副本」以免互相覆盖改动。`;
      pendBox.appendChild(warn);
    });
  }

  // -------------------- 5. DeepSeek Harness Compatible SKILL.md Library + 4-Step Asset Cleaner --------------------
  let editingSkillDraft = null;

  function renderAssetsTabs() {
    renderChecklistsPanel();
  }

  function renderChecklistsPanel() {
    const h = host();
    if (!h) return;
    const { STATE, $, $$, esc, api, toast, currentGroup, showInlineAction } = h;
    const panel = $("#tpl-panel-checklists");
    if (!panel) return;
    const isEn = Boolean(window.UniTableI18n && window.UniTableI18n.getLang() === "en");
    const allList = (STATE.assets && (STATE.assets.skills || STATE.assets.checklists)) || [];

    const sourceTabs = [
      { id: "all", zh: "全部", en: "All" },
      { id: "project", zh: "当前项目目录", en: "Project (.dsh/.agents)" },
      { id: "user_dsh", zh: "本机 DeepSeek 与通用目录", en: "User (~/.dsh/~/.agents)" },
      { id: "custom", zh: "UniTable 自建与导入", en: "Custom & Imported" },
      { id: "builtin", zh: "官方内置", en: "Built-in" },
      { id: "plugin", zh: "本机插件", en: "Local Plugins" },
    ];
    const matchSourceGroup = (c, gid) => {
      if (gid === "all") return true;
      const sg = c.source_group || "builtin";
      if (gid === "user_dsh") return sg === "user_dsh" || sg === "user_agents";
      if (gid === "plugin") return sg === "user_other" || sg === "plugin";
      return sg === gid;
    };
    const countForGroup = (gid) => allList.filter((c) => matchSourceGroup(c, gid)).length;

    const catFiltered = allList.filter((c) => matchSourceGroup(c, checklistCategoryFilter));
    const buildSearchHay = (c) =>
      [
        c.name,
        c.title,
        c.title_en,
        c.description || c.summary,
        c.whenToUse || c.when_to_use,
        c.source_label || c.category,
      ]
        .map((v) => String(v || "").toLowerCase())
        .join("\n");

    const ed = editingSkillDraft;
    panel.innerHTML = `
      <div class="skill-toolbar-row">
        <input type="search" class="chk-search-inp" style="flex:1;min-width:220px" value="${esc(checklistSearchQuery)}" placeholder="${isEn ? "Search Skills by name, trigger scenario, or keyword…" : "搜索 Skill 标识、中文名称、触发场景或关键词…"}">
        <div class="inline-btns">
          <button type="button" class="ghost-xs-btn btn-rescan-skills">${isEn ? "Rescan Local Skills" : "重新扫描本机 Skills"}</button>
          <button type="button" class="primary-xs-btn btn-new-skill">${isEn ? "+ New Skill" : "+ 新建 Skill"}</button>
          <button type="button" class="secondary-xs-btn btn-toggle-asset-import">${isEn ? "+ Import External Skill" : "+ 导入外部开源 Skill"}</button>
        </div>
      </div>
      <div class="chk-cat-pills">
        ${sourceTabs
          .filter((st) => st.id === "all" || countForGroup(st.id) > 0 || checklistCategoryFilter === st.id)
          .map(
            (st) =>
              `<button type="button" class="qcollab-pill-btn ${checklistCategoryFilter === st.id ? "is-active" : ""}" data-chk-cat="${esc(st.id)}">${esc(
                isEn ? st.en : st.zh
              )} (${countForGroup(st.id)})</button>`
          )
          .join("")}
        <span class="chk-search-count muted-note" style="margin-inline-start:auto;align-self:center"></span>
      </div>

      <div class="skill-create-drawer inline-edit-card" ${ed ? "" : "hidden"}>
        <strong>${ed && ed.isEdit ? "编辑自建 SKILL.md 技能" : "新建兼容 DeepSeek Harness 的 SKILL.md 技能"}</strong>
        <div class="mcard-meta">保存为标准 <code>&lt;name&gt;/SKILL.md</code> 文件（严格使用连字符小写名称与 kebab-case 字段），本机与当前项目内的 Agent 遇到匹配场景时会自动读取全文。</div>
        <div class="grid-2col">
          <label class="form-field"><span>中文标题（便于浏览识别）</span><input type="text" class="sk-inp-title" value="${esc((ed && ed.title) || "")}" placeholder="例如：接口幂等与并发锁检查"></label>
          <label class="form-field"><span>标准英文标识（小写字母、数字与连字符，如 api-idempotency-check）</span><input type="text" class="sk-inp-name" value="${esc((ed && ed.name) || "")}" placeholder="留空可按标题自动生成"></label>
        </div>
        <label class="form-field"><span>一句话功能描述（description · 进入简短目录）</span><input type="text" class="sk-inp-desc" value="${esc((ed && ed.description) || "")}" placeholder="简明说明这项技能解决什么问题"></label>
        <label class="form-field"><span>何时自动选用（whenToUse · 写清触发条件与不适用边界）</span><input type="text" class="sk-inp-when" value="${esc((ed && ed.when_to_use) || "")}" placeholder="例如：当涉及支付、扣款、订单状态流转或并发写入接口改动时选用"></label>
        <div class="grid-2col">
          <label class="form-field">
            <span>最低成员权限要求（权限不足的成员不会看到此目录项）</span>
            <select class="sk-sel-perm">
              <option value="read" ${!ed || ed.requires_permission === "read" ? "selected" : ""}>只能看即可参考（默认）</option>
              <option value="write" ${ed && ed.requires_permission === "write" ? "selected" : ""}>需「能改文件」权限</option>
              <option value="exec" ${ed && ed.requires_permission === "exec" ? "selected" : ""}>需「能执行命令」权限</option>
            </select>
          </label>
          <label class="check-field" style="align-self:end;padding-bottom:6px">
            <input type="checkbox" class="sk-chk-manual-only" ${ed && ed.disable_model_invocation ? "checked" : ""}>
            <span>禁止 Agent 自动选用（设为 disable-model-invocation，仅手动点名时读取）</span>
          </label>
        </div>
        <label class="form-field">
          <span>SKILL.md 正文（按 Markdown 编写具体执行步骤、禁止反例与怎样算做完）</span>
          <textarea rows="7" class="sk-inp-body" placeholder="## 执行步骤\n1. ...\n\n## 禁止反例\n- ...\n\n## 怎样算做完\n- ...">${esc((ed && ed.body) || "")}</textarea>
        </label>
        <div class="inline-btns">
          <button type="button" class="primary-xs-btn sk-btn-save">保存 SKILL.md</button>
          <button type="button" class="ghost-xs-btn sk-btn-cancel">取消</button>
        </div>
      </div>

      <div class="asset-import-drawer inline-edit-card" hidden>
        <strong>${isEn ? "Import External Open-Source Skill (4-Step Safety Sanitizer)" : "导入外部开源 Skill（自动执行四步清洗与安全检查）"}</strong>
        <div class="mcard-meta">平台会自动剥离浮夸头衔与恐吓语、替换私有工具名、检查开源协议与路径/联网注入风险，并保存为只读安全的本地 Skill。</div>
        <div class="grid-2col">
          <label class="form-field"><span>名称（可选，留空自动提取）</span><input type="text" class="imp-title" placeholder="例如：数据库索引变更核查 Skill"></label>
          <label class="form-field"><span>开源许可证（如 MIT / Apache-2.0）</span><input type="text" class="imp-license" value="MIT"></label>
        </div>
        <label class="form-field"><span>来源链接或作者备注（可选）</span><input type="text" class="imp-source" placeholder="如 GitHub 仓库地址"></label>
        <label class="form-field">
          <span>粘贴外部 SKILL.md 或 Markdown 规则原文</span>
          <textarea rows="4" class="imp-raw" placeholder="粘贴需要清洗转写的原文…"></textarea>
        </label>
        <div class="inline-btns">
          <button type="button" class="secondary-xs-btn imp-btn-preview">1. 清洗并做安全检查预览</button>
          <button type="button" class="ghost-xs-btn imp-btn-close">收起</button>
        </div>
        <div class="imp-preview-result" hidden></div>
      </div>
      <div class="chk-cards-list form-stack"></div>
    `;

    const applySkillSearchFilter = () => {
      const q = checklistSearchQuery.toLowerCase();
      const cards = $$(".chk-cards-list > .plan-sec-box", panel);
      let visibleCount = 0;
      cards.forEach((card) => {
        const matched = !q || (card.dataset.searchHay || "").includes(q);
        card.hidden = !matched;
        if (matched) visibleCount += 1;
      });
      const emptyEl = $(".chk-empty-hint", panel);
      if (emptyEl) emptyEl.hidden = visibleCount > 0;
      const countEl = $(".chk-search-count", panel);
      if (countEl) {
        if (q) {
          countEl.textContent = isEn ? `Matched ${visibleCount} / ${cards.length}` : `命中 ${visibleCount} / ${cards.length} 条`;
        } else {
          countEl.textContent = cards.length ? (isEn ? `${cards.length} Skills` : `共 ${cards.length} 条`) : "";
        }
      }
    };

    const sInp = $(".chk-search-inp", panel);
    sInp.addEventListener("input", () => {
      checklistSearchQuery = sInp.value.trim();
      applySkillSearchFilter();
    });

    $$("[data-chk-cat]", panel).forEach((b) => {
      b.addEventListener("click", () => {
        checklistCategoryFilter = b.dataset.chkCat;
        renderChecklistsPanel();
      });
    });

    $(".btn-rescan-skills", panel)?.addEventListener("click", async (ev) => {
      const g = currentGroup?.();
      await withInlineFeedback(ev.currentTarget, { busyText: "扫描中…", doneText: "✓ 已刷新", holdMs: 1200 }, async () => {
        const r = await api("/api/assets/skills/rescan", {
          method: "POST",
          body: { workspace_root: (g && g.folder_path) || "" },
        });
        if (r.assets) STATE.assets = r.assets;
        renderChecklistsPanel();
      });
    });

    $(".btn-new-skill", panel)?.addEventListener("click", () => {
      editingSkillDraft = {
        isEdit: false,
        title: "",
        name: "",
        description: "",
        when_to_use: "",
        requires_permission: "read",
        disable_model_invocation: false,
        body: "## 执行步骤\n1. \n\n## 禁止反例\n- \n\n## 怎样算做完\n- ",
      };
      renderChecklistsPanel();
      $(".sk-inp-title", panel)?.focus();
    });

    $(".sk-btn-cancel", panel)?.addEventListener("click", () => {
      editingSkillDraft = null;
      renderChecklistsPanel();
    });

    $(".sk-btn-save", panel)?.addEventListener("click", async (ev) => {
      const title = $(".sk-inp-title", panel).value.trim();
      const name = $(".sk-inp-name", panel).value.trim();
      const description = $(".sk-inp-desc", panel).value.trim();
      const when_to_use = $(".sk-inp-when", panel).value.trim();
      const requires_permission = $(".sk-sel-perm", panel).value;
      const disable_model_invocation = Boolean($(".sk-chk-manual-only", panel).checked);
      const body = $(".sk-inp-body", panel).value.trim();
      if (!title && !name) {
        toast("请填写 Skill 的中文标题或英文标识");
        return;
      }
      await withInlineFeedback(ev.currentTarget, { busyText: "保存中…", doneText: "✓ 已保存", holdMs: 1000 }, async () => {
        const r = await api("/api/assets/skills", {
          method: "POST",
          body: {
            title,
            name,
            description: description || title,
            when_to_use,
            requires_permission,
            disable_model_invocation,
            user_invocable: true,
            body,
          },
        });
        if (r.assets) STATE.assets = r.assets;
        editingSkillDraft = null;
        renderChecklistsPanel();
        toast("已保存标准 SKILL.md 技能");
      });
    });

    const impDrawer = $(".asset-import-drawer", panel);
    $(".btn-toggle-asset-import", panel).addEventListener("click", () => {
      impDrawer.hidden = !impDrawer.hidden;
    });
    $(".imp-btn-close", panel).addEventListener("click", () => {
      impDrawer.hidden = true;
    });

    $(".imp-btn-preview", panel).addEventListener("click", async (ev) => {
      const raw_text = $(".imp-raw", impDrawer).value.trim();
      if (!raw_text) {
        toast("请先粘贴需要导入的 Skill 原文");
        return;
      }
      await withInlineFeedback(ev.currentTarget, { busyText: "解析检查中…", doneText: "✓ 已生成预览", holdMs: 900 }, async () => {
        const r = await api("/api/assets/preview-import", {
          method: "POST",
          body: {
            raw_text,
            title: $(".imp-title", impDrawer).value.trim(),
            kind: "checklist",
            license: $(".imp-license", impDrawer).value.trim(),
            source_url: $(".imp-source", impDrawer).value.trim(),
          },
        });
        importPreviewCache = r;
        const rep = r.report || {};
        const ast = r.asset || {};
        const prevBox = $(".imp-preview-result", impDrawer);
        prevBox.hidden = false;
        const risks = rep.security_risks || [];
        const riskText = risks
          .map((rk) => (rk && typeof rk === "object" ? `${rk.rule || "风险提示"}${rk.matched ? `（${rk.matched}）` : ""}` : String(rk)))
          .join("；");
        prevBox.innerHTML = `
          <div class="consensus-row form-stack">
            <div class="mcard-top">
              <strong>清洗后标题：${esc(ast.title || ast.name || "未命名")}</strong>
              <span class="${rep.security_passed ? "verify-badge-ok" : "verify-badge-warn"}">
                ${rep.security_passed ? "✓ 安全检查通过" : `发现 ${risks.length} 处潜在风险`}
              </span>
            </div>
            <div class="mcard-meta">
              协议状态：${esc(rep.license_warning || rep.license_detected || "宽松开源协议")} · 已剥离夸张人设/修饰 ${Number(rep.removed_fluff_chars || 0)} 字 · 默认权限锁定为「只能看」 · 能力要求：${esc(highestCapLabel(ast.required_capabilities))}
            </div>
            ${
              risks.length
                ? `<div class="mcard-meta" style="color:var(--warn-fg)">风险明细：${esc(riskText)}</div>
                   <label class="check-field"><input type="checkbox" class="imp-confirm-risky"><span>我已核对上述提示，确认仅作为只读参考技能保存</span></label>`
                : ""
            }
            ${
              (ast.steps || []).length
                ? `<div><strong>提炼步骤（${ast.steps.length} 条）：</strong><ul class="plain-bullet-list">${ast.steps
                    .slice(0, 5)
                    .map((s) => `<li>${esc(s)}</li>`)
                    .join("")}</ul></div>`
                : `<div class="mcard-meta">${esc(ast.prompt_text || ast.summary || "")}</div>`
            }
            <div class="inline-btns">
              <button type="button" class="primary-xs-btn imp-btn-commit">2. 确认存入本地 Skills 库</button>
            </div>
          </div>
        `;
        $(".imp-btn-commit", prevBox).addEventListener("click", async (commitEv) => {
          await withInlineFeedback(commitEv.currentTarget, { busyText: "存入中…", doneText: "✓ 已存入", holdMs: 1000 }, async () => {
            const confirm_risky = Boolean($(".imp-confirm-risky", prevBox)?.checked);
            const savedRes = await api("/api/assets/import", {
              method: "POST",
              body: {
                raw_text,
                title: $(".imp-title", impDrawer).value.trim(),
                kind: "checklist",
                license: $(".imp-license", impDrawer).value.trim(),
                source_url: $(".imp-source", impDrawer).value.trim(),
                confirm_risky,
              },
            });
            if (savedRes.assets) STATE.assets = savedRes.assets;
            importPreviewCache = null;
            renderChecklistsPanel();
            toast("已清洗并存入本地 Skills 库");
          });
        });
      });
    });

    const listBox = $(".chk-cards-list", panel);
    const emptyHint = document.createElement("div");
    emptyHint.className = "empty-hint chk-empty-hint";
    emptyHint.textContent = isEn ? "No matching Skills found" : "没有匹配的 Skills";
    emptyHint.hidden = true;
    listBox.appendChild(emptyHint);

    catFiltered.forEach((chk) => {
      const card = document.createElement("div");
      const isEnabled = chk.enabled !== false;
      card.className = `plan-sec-box${isEnabled ? "" : " is-disabled"}`;
      card.dataset.searchHay = buildSearchHay(chk);
      const capLbl = highestCapLabel(chk.required_capabilities);
      const dispTitle = (isEn && chk.title_en) || chk.title || chk.name;
      const dispSummary = (isEn && chk.summary_en) || chk.description || chk.summary || "";
      const whenTxt = chk.whenToUse || chk.when_to_use || "";
      const dispSteps = (isEn && chk.steps_en && chk.steps_en.length ? chk.steps_en : chk.steps) || [];
      const dispAnti = (isEn && chk.anti_examples_en && chk.anti_examples_en.length ? chk.anti_examples_en : chk.anti_examples) || [];
      const dispVerif = (isEn && chk.verification_items_en && chk.verification_items_en.length ? chk.verification_items_en : chk.verification_items) || [];
      const manualOnly = Boolean(chk.disableModelInvocation || chk.disable_model_invocation);
      const usageCnt = Number(chk.usage_count || 0);
      const canDelete =
        !chk.is_builtin &&
        (chk.source_group === "custom" ||
          String(chk.id || "").startsWith("cust-") ||
          String(chk.id || "").startsWith("custom-"));
      const canEdit = Boolean(chk.editable);
      const resources = Array.isArray(chk.resources) ? chk.resources : [];

      card.innerHTML = `
        <div class="mcard-top">
          <div class="skill-meta-pills">
            <strong>${esc(dispTitle)}</strong>
            ${chk.name ? `<code>${esc(chk.name)}</code>` : ""}
            <span class="skill-source-pill">${esc(chk.source_label || chk.category || "官方内置")}</span>
            <span class="role-pill">${esc(capLbl)}</span>
            <span class="skill-invoc-pill ${manualOnly ? "is-manual" : ""}">${manualOnly ? "仅手动点名" : "Agent 按需自选"}</span>
            ${usageCnt > 0 ? `<span class="agent-meta-muted">已参考 ${usageCnt} 次</span>` : ""}
          </div>
          <span class="inline-btns">
            <label class="tool-switch-lbl">
              <input type="checkbox" class="sk-toggle-en" ${isEnabled ? "checked" : ""}>
              <span class="sk-toggle-lbl">${isEnabled ? "启用" : "停用"}</span>
            </label>
            ${canEdit ? `<button type="button" class="ghost-xs-btn chk-edit">${isEn ? "Edit" : "编辑"}</button>` : ""}
            ${canDelete ? `<button type="button" class="warn-xs-btn chk-del">${isEn ? "Delete" : "删除"}</button>` : ""}
          </span>
        </div>
        ${dispSummary ? `<div style="margin-top:4px">${esc(dispSummary)}</div>` : ""}
        ${whenTxt && whenTxt !== dispSummary ? `<div class="mcard-meta" style="margin-top:3px">触发条件：${esc(whenTxt)}</div>` : ""}
        <details class="thought-fold" style="margin-top:6px">
          <summary>${isEn ? "Inspect SKILL.md Content & Resources" : "展开查看 SKILL.md 全文、步骤与同目录附件"}</summary>
          <div class="form-stack" style="margin-top:6px">
            ${chk.file_path || chk.source_path ? `<div class="mcard-meta">文件路径：<code>${esc(chk.file_path || chk.source_path)}</code></div>` : ""}
            ${
              resources.length
                ? `<div class="mcard-meta">同目录附属脚本/参考文件：${resources.map((rp) => `<code>${esc(rp)}</code>`).join("、")}</div>`
                : ""
            }
            ${
              (chk.instructions_md || chk.body) && (!dispSteps.length || chk.source_group !== "builtin")
                ? `<pre class="payload-raw-pre" style="max-height:240px;overflow:auto"><code>${esc(chk.instructions_md || chk.body)}</code></pre>`
                : `
                  ${dispSteps.length ? `<div><strong>${isEn ? "Steps:" : "执行步骤："}</strong><ol class="plain-bullet-list">${dispSteps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol></div>` : ""}
                  ${dispAnti.length ? `<div><strong>${isEn ? "Avoid:" : "禁止反例："}</strong><ul class="plain-bullet-list">${dispAnti.map((a) => `<li>${esc(a)}</li>`).join("")}</ol></div>` : ""}
                  ${dispVerif.length ? `<div><strong>${isEn ? "Done when:" : "怎样算做完："}</strong><ul class="plain-bullet-list">${dispVerif.map((v) => `<li>${esc(v)}</li>`).join("")}</ul></div>` : ""}
                `
            }
          </div>
        </details>
      `;

      $(".sk-toggle-en", card)?.addEventListener("change", async (ev) => {
        const cb = ev.currentTarget;
        const nextEn = Boolean(cb.checked);
        cb.disabled = true;
        try {
          const r = await api("/api/assets/skills/toggle", {
            method: "POST",
            body: { skill_key: chk.name || chk.id, enabled: nextEn },
          });
          if (r.assets) STATE.assets = r.assets;
          if (r.settings) STATE.settings = r.settings;
          chk.enabled = nextEn;
          card.classList.toggle("is-disabled", !nextEn);
          const lbl = $(".sk-toggle-lbl", card);
          if (lbl) lbl.textContent = nextEn ? "启用" : "停用";
          toast(nextEn ? `已启用 Skill：${dispTitle}` : `已停用 Skill：${dispTitle}`);
        } catch (err) {
          cb.checked = !nextEn;
          toast((err && err.message) || "切换 Skill 状态失败");
        } finally {
          cb.disabled = false;
        }
      });

      $(".chk-edit", card)?.addEventListener("click", () => {
        const reqCaps = Array.isArray(chk.required_capabilities) ? chk.required_capabilities : [];
        const reqPerm = chk.requires_permission || (reqCaps.includes("shell_exec") ? "exec" : reqCaps.includes("fs_write") ? "write" : "read");
        editingSkillDraft = {
          isEdit: true,
          title: chk.title || "",
          name: chk.name || "",
          description: chk.description || chk.summary || "",
          when_to_use: chk.whenToUse || chk.when_to_use || "",
          requires_permission: reqPerm,
          disable_model_invocation: manualOnly,
          body: chk.instructions_md || chk.body || "",
        };
        renderChecklistsPanel();
        $(".skill-create-drawer", panel)?.scrollIntoView({ behavior: "smooth", block: "nearest" });
      });

      $(".chk-del", card)?.addEventListener("click", async (ev) => {
        const delBtn = ev.currentTarget;
        if (typeof showInlineAction === "function") {
          const ans = await showInlineAction({
            title: isEn ? "Delete Custom Skill" : "确认删除自定义 Skill",
            description: isEn
              ? `Delete "${dispTitle}"? This removes the local SKILL.md file and cannot be undone.`
              : `确定删除自定义 Skill「${dispTitle}」吗？删除后本地 SKILL.md 文件将一并移除且无法恢复。`,
            buttons: [
              { id: "cancel", label: isEn ? "Cancel" : "取消", cls: "ghost-sm-btn" },
              { id: "ok", label: isEn ? "Delete" : "确认删除", cls: "warn-sm-btn" },
            ],
          });
          if (ans.choice !== "ok") return;
        } else if (delBtn.dataset.confirmPending !== "1") {
          delBtn.dataset.confirmPending = "1";
          delBtn.textContent = isEn ? "Click again" : "再点一次确认删除";
          setTimeout(() => {
            if (delBtn.isConnected && delBtn.dataset.confirmPending === "1") {
              delBtn.dataset.confirmPending = "0";
              delBtn.textContent = isEn ? "Delete" : "删除";
            }
          }, 3000);
          return;
        }
        await withInlineFeedback(
          delBtn,
          { busyText: isEn ? "Deleting…" : "删除中…", doneText: isEn ? "✓ Deleted" : "✓ 已删除", holdMs: 800 },
          async () => {
            const r = await api(`/api/assets/${chk.id}`, { method: "DELETE" });
            if (r.assets) STATE.assets = r.assets;
            renderChecklistsPanel();
            toast("已删除自定义 Skill");
          }
        );
      });
      listBox.appendChild(card);
    });
    applySkillSearchFilter();
  }

  // -------------------- 6. Member Settings: Auto-Discovered Skills Summary & Session Handoff --------------------
  function enhanceMemberSettings(bodyEl, member, group) {
    const h = host();
    if (!h || !bodyEl || !member) return;
    const { $, esc, api, toast, closeModal } = h;
    const slot = $("#ms-v4-extra-slot", bodyEl);
    if (!slot) return;

    const pastSessions = Array.isArray(member.past_sessions) ? member.past_sessions : [];

    slot.innerHTML = `
      <div class="plan-sec-box">
        <div class="side-card-head-flex">
          <strong>本成员可用 Skills（自动按权限过滤目录，遇到匹配任务按需加载全文）</strong>
          <button type="button" class="ghost-xs-btn" id="ms-btn-open-skills">管理 Skills 库 →</button>
        </div>
        <div class="mcard-meta" id="ms-chk-compat-hint" style="margin-top:4px"></div>
      </div>
      <div class="plan-sec-box">
        <div class="side-card-head-flex">
          <strong>长对话续接与成员自写转交说明</strong>
          <button type="button" class="secondary-xs-btn" id="ms-btn-handoff" ${
            group && group.archived ? "disabled" : ""
          }>让它写转交说明并换新会话</button>
        </div>
        <div class="mcard-meta" style="margin-top:4px">
          当前外部会话编号：<code>${esc(member.ext_session_id || "尚未开启（首次发言时自动创建）")}</code>
          · 历任老会话记录：<strong>${pastSessions.length}</strong> 段（完整对话自动归档在项目目录 <code>.unitable/sessions/</code> 下）
        </div>
        ${
          (member.last_handoff && member.last_handoff.handoff_rel_path) || member.last_handoff_rel_path
            ? `<div class="mcard-meta">最近一次转交说明：<code>${esc(
                (member.last_handoff && member.last_handoff.handoff_rel_path) || member.last_handoff_rel_path
              )}</code></div>`
            : ""
        }
      </div>
    `;

    refreshChecklistCompatibility(bodyEl, ($("#ms-sw", bodyEl) && $("#ms-sw", bodyEl).value) || member.sw_id);

    $("#ms-btn-open-skills", slot)?.addEventListener("click", () => {
      closeModal("member-settings-dialog");
      h.openSettingsCenter?.("skills");
    });

    $("#ms-btn-handoff", slot)?.addEventListener("click", async () => {
      const btn = $("#ms-btn-handoff", slot);
      btn.disabled = true;
      const oldTxt = btn.textContent;
      btn.textContent = "正在整理转交并切换会话…";
      try {
        const r = await api(`/api/members/${member.id}/handoff-session`, {
          method: "POST",
          body: { reason: "你在成员设置中触发换开新会话" },
        });
        if (r.group) syncUpdatedGroup(r.group);
        closeModal("member-settings-dialog");
        toast(`已完成转交说明归档并为 ${member.name} 准备好空白新会话`);
      } finally {
        btn.disabled = false;
        btn.textContent = oldTxt;
      }
    });
  }

  function refreshChecklistCompatibility(bodyEl, swId) {
    const h = host();
    if (!h || !bodyEl) return;
    const { STATE, $, swById } = h;
    const sw = swById(swId);
    const permVal = ($("#ms-perm", bodyEl) && $("#ms-perm", bodyEl).value) || "read";
    const allSkills = ((STATE.assets && (STATE.assets.skills || STATE.assets.checklists)) || []).filter(
      (s) => s.enabled !== false && !(s.disableModelInvocation || s.disable_model_invocation)
    );
    const compatible = allSkills.filter((sk) => {
      if (!isChecklistCompatibleWithSw(sk, sw)) return false;
      const reqs = Array.isArray(sk.required_capabilities) ? sk.required_capabilities : ["text_only"];
      if (permVal === "read" && (reqs.includes("fs_write") || reqs.includes("shell_exec"))) return false;
      if (permVal === "write" && reqs.includes("shell_exec")) return false;
      return true;
    });
    const hint = $("#ms-chk-compat-hint", bodyEl);
    if (hint) {
      const permCn = permVal === "exec" ? "能执行命令" : permVal === "write" ? "能改文件" : "只能看";
      const swKind = classifySwKindClient(sw);
      const rawModel = ($("#ms-model", bodyEl) && $("#ms-model", bodyEl).value) || (sw && sw.default_model) || "";
      const mdlTxt = rawModel && h.formatModelShortLabel ? `（当前模型：${h.formatModelShortLabel(rawModel)}）` : "";
      hint.textContent =
        `当前按「${permCn}」权限${swKind === "api_only" ? "与纯推理接口边界" : ""}${mdlTxt}向该成员开放 ${compatible.length} / ${allSkills.length} 项技能简短目录；成员无需你手动勾选，遇到匹配任务会自动读取对应 SKILL.md 全文并在消息过程条标明「已参考技能」。`;
    }
  }

  function readSelectedChecklists(_bodyEl, member) {
    return (member && Array.isArray(member.checklists) ? member.checklists : []);
  }

  // -------------------- 7. Static Event Wiring --------------------
  function bindStaticEvents() {
    const h = host();
    if (!h) return;
    const { $, api, toast, currentGroup, showInlineAction, openSettingsCenter } = h;

    $("#btn-butler-open-library")?.addEventListener("click", () => {
      openSettingsCenter?.("agents");
    });

    $("#models-subtab-bar")?.addEventListener("click", (e) => {
      const btn = e.target.closest(".models-subtab-btn");
      if (!btn) return;
      switchModelsSubtab(btn.dataset.modelsSubtab || "sw");
    });

    $("#chk-pre-edit-readonly")?.addEventListener("change", async (e) => {
      const g = currentGroup();
      if (!g) return;
      const enabled = Boolean(e.target.checked);
      if ($("#chk-gset-pre-edit-ro")) $("#chk-gset-pre-edit-ro").checked = enabled;
      const r = await api(`/api/groups/${g.id}/ledger`, {
        method: "POST",
        body: { pre_edit_readonly: enabled },
      });
      if (r.group) syncUpdatedGroup(r.group);
      toast(enabled ? "已开启「改动前先只读检查」" : "已关闭「改动前先只读检查」");
    });

    $("#btn-qcollab-compare")?.addEventListener("click", () => {
      openQuickCompareDrawer();
    });

    $("#btn-qcollab-execute")?.addEventListener("click", async (ev) => {
      const btn = ev.currentTarget;
      const g = currentGroup();
      if (!g || g.archived) return;
      const chatInput = $("#chat-input");
      let txt = (chatInput && chatInput.value.trim()) || "";
      if (!txt) {
        const ans = await showInlineAction({
          title: "按已确认方向开始执行",
          description: "确认后将自动指派合适的执行成员落实（一人能做完的直接单人完成）：",
          inputPlaceholder: "补充一句话具体执行要求…",
          inputValue: g.goal || "请按本组当前已敲定的方向与共识直接完成实现",
        });
        if (ans.choice !== "ok" || !ans.value) return;
        txt = ans.value.trim();
      } else if (chatInput) {
        chatInput.value = "";
      }
      await withInlineFeedback(btn, { busyText: "正在安排…", doneText: "✓ 已安排", holdMs: 1500 }, async () => {
        await api(`/api/groups/${g.id}/quick-collab`, {
          method: "POST",
          body: {
            action_kind: "execute_direction",
            prompt_text: txt,
            pre_edit_readonly: Boolean($("#chk-pre-edit-readonly")?.checked),
          },
        });
      });
    });

    $("#btn-qcollab-verify")?.addEventListener("click", async (ev) => {
      const btn = ev.currentTarget;
      const g = currentGroup();
      if (!g || g.archived) return;
      const chatInput = $("#chat-input");
      const extraNote = (chatInput && chatInput.value.trim()) || "";
      const latestRel = (g.deliverables && g.deliverables[0] && g.deliverables[0].rel_path) || "";
      await withInlineFeedback(btn, { busyText: "正在安排…", doneText: "✓ 已安排", holdMs: 1500 }, async () => {
        await api(`/api/groups/${g.id}/quick-collab`, {
          method: "POST",
          body: {
            action_kind: "independent_verify",
            prompt_text: extraNote,
            target_rel_path: latestRel,
          },
        });
        if (extraNote && chatInput) chatInput.value = "";
      });
    });

    $("#btn-add-deliverable")?.addEventListener("click", async () => {
      const g = currentGroup();
      if (!g || g.archived) return;
      const ans = await showInlineAction({
        title: "登记本组交付成果文件",
        description: "输入项目文件夹内的相对路径（登记后可跟踪 4 档可信状态并一键找另一位成员核对）：",
        inputPlaceholder: "例如：docs/plan.md 或 src/server.py",
      });
      if (ans.choice === "ok" && ans.value) {
        const r = await api(`/api/groups/${g.id}/deliverables`, {
          method: "POST",
          body: { rel_path: ans.value.trim(), trust_status: "draft" },
        });
        if (r.group) syncUpdatedGroup(r.group);
        toast("已登记到成果列表");
      }
    });

    document.addEventListener("click", (ev) => {
      const anyOpen = Object.values(CONFIRM_BAR_STATE.listOpenByScope).some(Boolean);
      if (!anyOpen) return;
      if (ev.target && ev.target.closest && ev.target.closest(".pinned-needs-me-bar")) return;
      Object.keys(CONFIRM_BAR_STATE.listOpenByScope).forEach((k) => {
        CONFIRM_BAR_STATE.listOpenByScope[k] = false;
      });
      renderPinnedNeedsMeBar();
    });

    document.addEventListener("keydown", (ev) => {
      if (ev.key !== "Escape") return;
      const anyOpen = Object.values(CONFIRM_BAR_STATE.listOpenByScope).some(Boolean);
      if (!anyOpen) return;
      Object.keys(CONFIRM_BAR_STATE.listOpenByScope).forEach((k) => {
        CONFIRM_BAR_STATE.listOpenByScope[k] = false;
      });
      renderPinnedNeedsMeBar();
    });

    $("#btn-add-followup")?.addEventListener("click", toggleFollowupEditor);
    $("#btn-edit-ledger-extra")?.addEventListener("click", toggleLedgerExtraEditor);
  }

  // -------------------- 6. Tools Center (3 Categories + WeChat OpenClaw Official Channel · S15-v0.1) --------------------
  let wechatQrPollTimer = null;
  let wechatQrActiveState = null; // { qrcode, qr_content, status, error }
  let toolsCatalogFetching = false;
  let toolsCatalogError = "";

  function stopWechatQrPolling() {
    if (wechatQrPollTimer) {
      clearTimeout(wechatQrPollTimer);
      wechatQrPollTimer = null;
    }
  }

  function renderToolsCenter(targetTab) {
    const h = host();
    if (!h) return;
    const { STATE, $, $$, esc, api, toast } = h;
    const isEn = Boolean(window.UniTableI18n && window.UniTableI18n.getLang() === "en");
    const validTabs = ["frontend", "platform", "external", "workflows"];
    const requestedTab = typeof targetTab === "object" && targetTab !== null ? targetTab.tab : targetTab;
    const forceReload = Boolean(typeof targetTab === "object" && targetTab !== null && targetTab.forceReload);
    const detectActiveToolTab = () => {
      const activeBtn = $('#setsec-tools [role="tab"][aria-selected="true"]') || $('#setsec-tools [role="tab"].active');
      if (activeBtn && validTabs.includes(activeBtn.dataset.tooltab)) {
        return activeBtn.dataset.tooltab;
      }
      for (const k of validTabs) {
        const p = $(`#tools-panel-${k}`);
        if (p && !p.hidden) return k;
      }
      return "frontend";
    };
    const activeTab = validTabs.includes(requestedTab) ? requestedTab : detectActiveToolTab();
    const shouldRenderTab = (k) => requestedTab === "all" || activeTab === k;

    if (!STATE.toolsCatalog) {
      if (!toolsCatalogFetching && (!toolsCatalogError || forceReload)) {
        toolsCatalogError = "";
        toolsCatalogFetching = true;
        api("/api/tools/catalog")
          .then((r) => {
            if (r.tools_catalog) STATE.toolsCatalog = r.tools_catalog;
            if (r.wechat_openclaw) STATE.wechatOpenclaw = r.wechat_openclaw;
            if (r.browser_bridge) STATE.browserBridge = r.browser_bridge;
            if (Array.isArray(r.web_tools)) STATE.webTools = r.web_tools;
            toolsCatalogError = "";
          })
          .catch((err) => {
            toolsCatalogError = (err && err.message) || (isEn ? "Failed to load tools catalog." : "工具清单加载失败，请检查本地服务状态后重试。");
          })
          .finally(() => {
            toolsCatalogFetching = false;
            renderToolsCenter();
          });
      }
      const placeholderKeys = requestedTab === "all" ? validTabs : [activeTab];
      placeholderKeys.forEach((k) => {
        const panelEl = $(`#tools-panel-${k}`);
        if (!panelEl) return;
        if (toolsCatalogFetching || !toolsCatalogError) {
          panelEl.innerHTML = `<div class="ui-state-box"><div>${isEn ? "Loading tools catalog…" : "正在加载工具清单…"}</div></div>`;
        } else {
          panelEl.innerHTML = `
            <div class="ui-state-box is-error">
              <strong>${isEn ? "Failed to load tools catalog" : "工具清单加载失败"}</strong>
              <div>${esc(toolsCatalogError)}</div>
              <button type="button" class="secondary-xs-btn btn-tools-retry-load">${isEn ? "Reload" : "重新加载"}</button>
            </div>
          `;
          $(".btn-tools-retry-load", panelEl)?.addEventListener("click", () => {
            toolsCatalogError = "";
            renderToolsCenter({ tab: activeTab, forceReload: true });
          });
        }
      });
      return;
    }

    const cat = STATE.toolsCatalog || {
      frontend_ui: [],
      platform_collab: [],
      external_apps: [],
      workflow_skills: [],
    };

    // 1. Frontend Interactive UI Tools
    const pFront = shouldRenderTab("frontend") ? $("#tools-panel-frontend") : null;
    if (pFront) {
      const items = cat.frontend_ui || [];
      pFront.innerHTML = `
        <div class="tools-cat-banner">
          <strong>${isEn ? "Frontend Interactive UI Tools (Zero External Side Effects)" : "前端交互 Tools（仅作用于当前页面，无外部副作用）"}</strong>
          <div class="muted-note">${
            isEn
              ? "Available to all roles (including read-only and API-only models). Applicability notes below are advisory examples, not mandatory restrictions—Agents may pick any enabled card whenever it makes collaboration clearer."
              : "默认对全体成员开放（含只读成员与纯推理接口）。下方「适用性参考」仅为常见示例而非强制限定，只要能减少打字或让沟通更直观，Agent 均可在任意合适话题按需调用。"
          }</div>
        </div>
        <div class="tools-cards-grid">
          ${items
            .map((it) => {
              const title = isEn ? it.title_en || it.title_zh : it.title_zh;
              const cap = isEn ? it.capability_en || it.capability_zh : it.capability_zh;
              const appNote = isEn ? it.applicability_en || it.applicability_zh : it.applicability_zh;
              const hard = isEn ? it.hard_constraints_en || it.hard_constraints_zh : it.hard_constraints_zh;
              return `
                <div class="plan-sec-box tool-spec-card ${it.enabled ? "" : "is-disabled"}">
                  <div class="mcard-top">
                    <div>
                      <strong>${esc(title)}</strong>
                      <span class="tool-id-pill" ${STATE.debugMode ? "" : "hidden"}>${esc(it.id)}</span>
                    </div>
                    ${
                      it.toggleable
                        ? `<label class="tool-switch-lbl"><input type="checkbox" class="chk-ui-tool-toggle" data-tool-id="${esc(it.id)}" ${it.enabled ? "checked" : ""}><span>${it.enabled ? (isEn ? "Enabled" : "已启用") : (isEn ? "Disabled" : "已停用")}</span></label>`
                        : `<span class="verify-badge-ok">${isEn ? "Always On" : "基础常开"}</span>`
                    }
                  </div>
                  <div class="tool-meta-row"><span class="tool-meta-k">${isEn ? "Capability" : "能力说明"}</span><span>${esc(cap)}</span></div>
                  <div class="tool-meta-row"><span class="tool-meta-k">${isEn ? "Applicability" : "适用性参考"}</span><span>${esc(appNote)}</span></div>
                  <div class="tool-meta-row is-hard"><span class="tool-meta-k">${isEn ? "Hard Boundary" : "硬性边界"}</span><span>${esc(hard)}</span></div>
                </div>
              `;
            })
            .join("")}
        </div>
      `;
      $$(".chk-ui-tool-toggle", pFront).forEach((chk) => {
        chk.addEventListener("change", async () => {
          const tid = chk.dataset.toolId;
          const en = chk.checked;
          try {
            const r = await api("/api/tools/ui-toggle", { method: "POST", body: { tool_id: tid, enabled: en } });
            if (r.tools_catalog) STATE.toolsCatalog = r.tools_catalog;
            renderToolsCenter();
          } catch (err) {
            chk.checked = !en;
            toast(err.message || "更新开关失败");
          }
        });
      });
    }

    // 2. Platform Collaboration & Knowledge Tools
    const pPlat = shouldRenderTab("platform") ? $("#tools-panel-platform") : null;
    if (pPlat) {
      const items = cat.platform_collab || [];
      pPlat.innerHTML = `
        <div class="tools-cat-banner">
          <strong>${isEn ? "Platform Collaboration & Knowledge Tools (Internal State · Role-Gated)" : "平台协作 Tools（操作 UniTable 内部状态与知识，按角色分权）"}</strong>
          <div class="muted-note">${
            isEn
              ? "Executed locally by UniTable's backend engine. Examples under applicability are advisory; only items marked as Hard Boundaries are strictly enforced by platform code."
              : "由 UniTable 本地后端内核执行。除标明的「硬性边界」由底层代码强制拦截外，其余适用性说明均为参考建议，Agent 可按实际任务自由组合。"
          }</div>
        </div>
        <div class="tools-cards-grid">
          ${items
            .map((it) => {
              const title = isEn ? it.title_en || it.title_zh : it.title_zh;
              const scope = isEn ? it.scope_en || it.scope_zh : it.scope_zh;
              const cap = isEn ? it.capability_en || it.capability_zh : it.capability_zh;
              const appNote = isEn ? it.applicability_en || it.applicability_zh : it.applicability_zh;
              const hard = isEn ? it.hard_constraints_en || it.hard_constraints_zh : it.hard_constraints_zh;
              return `
                <div class="plan-sec-box tool-spec-card">
                  <div class="mcard-top">
                    <div>
                      <strong>${esc(title)}</strong>
                      <span class="tool-id-pill" ${STATE.debugMode ? "" : "hidden"}>${esc(it.id)}</span>
                    </div>
                    <span class="tool-scope-pill">${esc(scope)}</span>
                  </div>
                  <div class="tool-meta-row"><span class="tool-meta-k">${isEn ? "Capability" : "能力说明"}</span><span>${esc(cap)}</span></div>
                  <div class="tool-meta-row"><span class="tool-meta-k">${isEn ? "Applicability" : "适用性参考"}</span><span>${esc(appNote)}</span></div>
                  <div class="tool-meta-row is-hard"><span class="tool-meta-k">${isEn ? "Hard Boundary" : "硬性边界"}</span><span>${esc(hard)}</span></div>
                  ${
                    it.settings_link === "notifications"
                      ? `<div class="tool-link-foot"><button type="button" class="secondary-xs-btn js-jump-user-comm">${
                          isEn ? "Configure Channels & Permissions →" : "前往「6. 通知与远程沟通」设置渠道与权限 →"
                        }</button></div>`
                      : ""
                  }
                </div>
              `;
            })
            .join("")}
        </div>
      `;
      pPlat.querySelectorAll(".js-jump-user-comm").forEach((btn) => {
        btn.addEventListener("click", () => {
          window.UniTableHost?.openSettingsCenter?.("notifications");
        });
      });
    }

    // 3. External Software & Service Tools (Phase 1 Live: WeChat OpenClaw Official Channel + Phase 3 Roadmap)
    const pExt = shouldRenderTab("external") ? $("#tools-panel-external") : null;
    if (pExt) {
      const prevAddForm = $(".wt-add-form", pExt);
      const savedWtDraft =
        prevAddForm && !prevAddForm.hidden
          ? {
              open: true,
              name: $(".wt-new-name", prevAddForm)?.value || "",
              url: $(".wt-new-url", prevAddForm)?.value || "",
              desc: $(".wt-new-desc", prevAddForm)?.value || "",
            }
          : null;
      const wx = STATE.wechatOpenclaw || (cat.external_apps && cat.external_apps[0]) || {
        status: "disconnected",
        enabled: false,
        has_token: false,
        receive_enabled: false,
        routing_mode: "butler",
        target_group_id: "",
        authorized_butler: true,
        authorized_group_ids: [],
        direct_owner_send: true,
        push_pending_cards: true,
        approved_contacts: [],
        pending_contacts: [],
        recent_inbox: [],
        audit_logs: [],
      };
      const isConn = wx.status === "connected" && wx.has_token;
      const activeGroups = (STATE.groups || []).filter((g) => !g.archived);
      const authGroupSet = new Set(wx.authorized_group_ids || []);
      const qrBoxHtml = (() => {
        if (!wechatQrActiveState) return "";
        const qst = wechatQrActiveState.status || "wait";
        const svg =
          wechatQrActiveState.qr_content && window.UniTableQrLocal
            ? window.UniTableQrLocal.renderQrSvg(wechatQrActiveState.qr_content, 196)
            : "";
        const stText =
          qst === "scaned"
            ? isEn
              ? "Scanned! Tap Confirm on your phone WeChat…"
              : "已扫码，请在手机微信上点击「确认登录」…"
            : qst === "expired"
              ? isEn
                ? "QR code expired. Click Refresh to generate a new one."
                : "二维码已过期，请点击重新生成。"
              : qst === "error"
                ? wechatQrActiveState.error || "连接异常"
                : isEn
                  ? "Scan this QR code with your mobile WeChat app (rendered locally in your browser)"
                  : "请用手机微信「扫一扫」完成绑定（二维码完全在本地生成，不经第三方网站）";
        return `
          <div class="wx-qr-box">
            <div class="wx-qr-svg-wrap">${svg || `<div class="muted-note">无法生成二维码</div>`}</div>
            <div class="wx-qr-info">
              <strong>${esc(stText)}</strong>
              <div class="mcard-meta">${isEn ? "Protocol: Official WeChat OpenClaw iLink QR Bind" : "协议：微信官方 OpenClaw（iLink）扫码通道"}</div>
              <div class="inline-btns" style="margin-top:8px">
                <button type="button" class="secondary-xs-btn btn-wx-qr-refresh">${isEn ? "Refresh QR" : "重新生成二维码"}</button>
                <button type="button" class="ghost-xs-btn btn-wx-qr-cancel">${isEn ? "Cancel" : "取消"}</button>
              </div>
            </div>
          </div>
        `;
      })();

      const bridge = STATE.browserBridge || {
        host_mode: "chrome_daily_cdp",
        cdp_port: 9231,
        debug_url: "chrome://inspect/#remote-debugging",
        connected: false,
        detail: "尚未检测本机 Chrome 连接",
      };
      const webTools = Array.isArray(STATE.webTools)
        ? STATE.webTools
        : (cat.external_apps || []).filter((x) => x && x.kind === "web_tool");
      const bridgeIsDaily = (bridge.host_mode || "chrome_daily_cdp") === "chrome_daily_cdp";

      const renderWebToolCardHtml = (wt) => {
        const wtAuthSet = new Set(wt.authorized_group_ids || []);
        const wtActiveJobs = Number(wt.active_jobs_count || 0);
        const recentJobs = Array.isArray(wt.recent_jobs) ? wt.recent_jobs : [];
        return `
          <div class="plan-sec-box ext-web-tool-card" data-web-tool-id="${esc(wt.id)}">
            <div class="mcard-top">
              <div class="inline-btns">
                <strong>${esc(isEn ? wt.name_en || wt.name_zh : wt.name_zh)}</strong>
                <span class="tool-id-pill" ${STATE.debugMode ? "" : "hidden"}>${esc(wt.id)}</span>
                <span class="${wt.enabled && bridge.connected ? "verify-badge-ok" : "ext-status-off"}">${
                  !wt.enabled
                    ? isEn
                      ? "Disabled"
                      : "已停用"
                    : bridge.connected
                      ? isEn
                        ? "Ready"
                        : "就绪可用"
                      : isEn
                        ? "Waiting for Chrome"
                        : "待连接 Chrome"
                }</span>
                ${wtActiveJobs > 0 ? `<span class="ext-job-pill is-running">运行中 ${wtActiveJobs}</span>` : ""}
              </div>
              <div class="inline-btns">
                <button type="button" class="secondary-xs-btn btn-wt-open-page">${isEn ? "Open Web Page" : "打开网页检查登录"}</button>
                <button type="button" class="primary-xs-btn btn-wt-save-cfg">${isEn ? "Save" : "保存配置"}</button>
              </div>
            </div>
            <div class="mcard-meta" style="margin-top:4px">${esc(isEn ? wt.description_en || wt.description_zh : wt.description_zh)}</div>
            <div class="wx-config-grid" style="margin-top:8px">
              <label class="check-field">
                <input type="checkbox" class="wt-inp-enabled" ${wt.enabled ? "checked" : ""}>
                <span>${isEn ? "Enable this external web tool" : "启用此外部网页工具（供已授权协作组群主调用）"}</span>
              </label>
              <label class="check-field">
                <input type="checkbox" class="wt-inp-confirm" ${wt.require_confirm !== false ? "checked" : ""}>
                <span>${isEn ? "Show editable confirmation card before submitting (recommended)" : "提交到网页前先弹出确认卡，让我核对或微调提示词（推荐）"}</span>
              </label>
              <div class="wx-auth-groups-box">
                <div class="mcard-meta" style="margin-bottom:4px">${isEn ? "Authorized Collaboration Groups:" : "授权可调用此网页工具的协作组（未勾选的群主默认无权直接调用）："}</div>
                <div class="wx-auth-groups-list">
                  ${
                    activeGroups.length
                      ? activeGroups
                          .map(
                            (g) =>
                              `<label class="check-field wx-grp-chk"><input type="checkbox" class="wt-inp-auth-grp" value="${esc(g.id)}" ${wtAuthSet.has(g.id) ? "checked" : ""}><span>${esc(g.name)}</span></label>`
                          )
                          .join("")
                      : `<span class="muted-note">${isEn ? "No active collaboration groups yet" : "当前暂无活跃协作组"}</span>`
                  }
                </div>
              </div>
            </div>
            <details class="thought-fold" style="margin-top:8px">
              <summary>${isEn ? `Advanced Settings & Recent Jobs (${recentJobs.length})` : `高级设置与近期任务记录（${recentJobs.length} 条）`}</summary>
              <div class="form-stack" style="margin-top:8px">
                <div class="grid-2col">
                  <label class="form-field"><span>目标网页地址</span><input type="text" class="wt-inp-url" value="${esc(wt.target_url || "")}"></label>
                  <label class="form-field"><span>成品保存子目录（位于 outputs/ 下）</span><input type="text" class="wt-inp-subdir" value="${esc(wt.output_subdir || wt.id)}"></label>
                </div>
                <div class="grid-2col">
                  <label class="form-field"><span>后台巡检间隔（秒，5~120）</span><input type="number" class="wt-inp-poll" min="5" max="120" value="${esc(wt.poll_interval_sec || 15)}"></label>
                  <label class="form-field"><span>单任务最长等待（秒，60~3600）</span><input type="number" class="wt-inp-timeout" min="60" max="3600" value="${esc(wt.timeout_sec || 600)}"></label>
                </div>
                ${
                  recentJobs.length
                    ? `<div class="mcard-meta" style="margin-top:4px"><strong>近期外部任务</strong></div>` +
                      recentJobs
                        .slice(0, 6)
                        .map(
                          (rj) =>
                            `<div class="mcard-meta">[${esc(rj.created_at || "")}] ${esc(rj.title || rj.tool_name)} · 状态：${esc(rj.status)} · ${esc(rj.progress_text || "")}</div>`
                        )
                        .join("")
                    : `<div class="muted-note">暂无外部网页任务记录。</div>`
                }
              </div>
            </details>
          </div>
        `;
      };

      pExt.innerHTML = `
        <div class="tools-cat-banner">
          <strong>${isEn ? "External Software Tools (Web Studios & Messaging Channels · Group-Authorized)" : "外部软件 Tools（外部网页工具与双向通讯通道，按组授权、异步监视）"}</strong>
          <div class="muted-note">${
            isEn
              ? "External web tools (like Google Flow) are invoked on demand by Group Owners with a live job card and background monitoring; credentials never enter prompts."
              : "外部网页创作工具（如 Google Flow）不再伪装成群聊成员，而是由群主按需调用、在群聊中展示「外部任务卡」并后台监视进展与回收成品；外部账号与凭据不会暴露给任何 AI。"
          }</div>
        </div>

        <div class="plan-sec-box chrome-bridge-card">
          <div class="mcard-top">
            <div class="inline-btns">
              <strong>${isEn ? "Shared Local Chrome Connection" : "本机 Chrome 共享连接（供外部网页工具使用）"}</strong>
              <span class="${bridge.connected ? "verify-badge-ok" : "ext-status-off"}">${
                bridge.connected ? (isEn ? "Connected" : "已连接") : isEn ? "Not Connected" : "未连接"
              }</span>
            </div>
            <div class="inline-btns">
              <button type="button" class="primary-xs-btn btn-bridge-probe">${isEn ? "Test Connection" : "测试并连接 Chrome"}</button>
            </div>
          </div>
          <div class="mcard-meta" style="margin-top:4px">${esc(bridge.detail || "")}${bridge.checked_at ? ` · 最近检测：${esc(bridge.checked_at)}` : ""}</div>
          <div class="grid-2col" style="margin-top:8px">
            <label class="form-field">
              <span>连接方式</span>
              <select class="bridge-sel-host">
                <option value="chrome_daily_cdp" ${bridgeIsDaily ? "selected" : ""}>直连你日常 Chrome（推荐，免重复登录）</option>
                <option value="local_chrome_cdp" ${!bridgeIsDaily ? "selected" : ""}>共享独立 Chrome 窗口（所有网页工具共用一份登录）</option>
              </select>
            </label>
            <label class="form-field bridge-port-wrap" ${bridgeIsDaily ? "hidden" : ""}>
              <span>共享独立 Chrome 调试端口</span>
              <input type="number" class="bridge-inp-port" min="1024" max="65535" value="${esc(bridge.cdp_port || 9231)}">
            </label>
          </div>
          ${
            bridgeIsDaily && !bridge.connected
              ? `<div class="wx-tip-note" style="margin-top:8px">
                   <div><strong>两步开启日常 Chrome 直连（无需安装插件）：</strong></div>
                   <div>1. 在你的日常 Chrome 地址栏打开 <code>${esc(bridge.debug_url || "chrome://inspect/#remote-debugging")}</code> 并勾选开启远程调试；</div>
                   <div>2. 回到这里点击「测试并连接 Chrome」，在 Chrome 官方弹窗点「允许」即可（外部网页工具将自动就绪）。</div>
                   <div class="inline-btns" style="margin-top:6px">
                     <button type="button" class="secondary-xs-btn btn-bridge-copy-url">一键复制 Chrome 设置页地址</button>
                   </div>
                 </div>`
              : ""
          }
        </div>

        <div class="side-card-head-flex" style="margin-top:14px">
          <strong style="font-size:13px">${isEn ? "External Web Tools (Creative / Async Web Apps)" : "外部网页工具类别（创作 / 处理类网页，群主调用并异步监视）"}</strong>
          <button type="button" class="ghost-xs-btn btn-wt-toggle-add">${isEn ? "+ Add Web Tool" : "+ 添加外部网页工具"}</button>
        </div>
        <div class="inline-edit-card wt-add-form" hidden style="margin-top:6px">
          <div class="grid-2col">
            <label class="form-field"><span>工具名称</span><input type="text" class="wt-new-name" placeholder="如：即梦 / 可灵 / Suno / NotebookLM"></label>
            <label class="form-field"><span>工具网址</span><input type="text" class="wt-new-url" placeholder="https://..."></label>
          </div>
          <label class="form-field"><span>用途说明（会展示给群主判断何时调用）</span><input type="text" class="wt-new-desc" placeholder="例如：根据分镜提示词生成配图或短视频并下载到项目目录"></label>
          <div class="inline-btns" style="margin-top:6px">
            <button type="button" class="primary-xs-btn btn-wt-create-save">确认添加</button>
            <button type="button" class="ghost-xs-btn btn-wt-create-cancel">取消</button>
          </div>
        </div>
        ${webTools.map(renderWebToolCardHtml).join("")}

        <div class="side-card-head-flex" style="margin-top:16px">
          <strong style="font-size:13px">${isEn ? "External Messaging & Notification Channels" : "外部消息与双向通讯通道"}</strong>
        </div>

        <div class="plan-sec-box ext-connector-card">
          <div class="mcard-top">
            <div class="inline-btns">
              <strong>${isEn ? "WeChat (OpenClaw Official Channel)" : "微信（OpenClaw 官方通道）"}</strong>
              <span class="tool-id-pill" ${STATE.debugMode ? "" : "hidden"}>wechat_openclaw</span>
              <span class="${isConn ? "verify-badge-ok" : "ext-status-off"}">${
                isConn ? (isEn ? "Connected" : "已连接") : isEn ? "Not Bound" : "未绑定"
              }</span>
            </div>
            <div class="inline-btns">
              <button type="button" class="primary-xs-btn btn-wx-qr-start">${
                isConn ? (isEn ? "Rebind via QR" : "重新扫码绑定") : isEn ? "Generate WeChat Bind QR" : "生成微信绑定二维码"
              }</button>
              ${
                isConn
                  ? `<button type="button" class="ghost-xs-btn btn-wx-disconnect">${isEn ? "Disconnect" : "断开并清除凭证"}</button>`
                  : ""
              }
            </div>
          </div>

          <div class="mcard-meta" style="margin-top:4px">
            ${
              isConn
                ? `${isEn ? "Bot ID: " : "机器人标识："}<code>${esc(wx.bot_id_masked || "-")}</code> · ${isEn ? "Bound Owner: " : "绑定本人："}<code>${esc(wx.owner_user_masked || "-")}</code> · ${
                    wx.owner_has_reply_channel
                      ? isEn
                        ? "Reply channel ready"
                        : "回复令牌已就绪（可主动发提醒）"
                      : isEn
                        ? "Send one message from WeChat to activate outbound replies"
                        : "提示：请先在手机微信给该机器人发任意一条消息，即可建立回复令牌"
                  }${wx.last_poll_at ? ` · ${isEn ? "Last poll: " : "最近拉取："}${esc(wx.last_poll_at)}` : ""}`
                : isEn
                  ? "Follows Tencent's official OpenClaw WeChat QR binding and long-polling interface to receive and respond to messages or push alerts."
                  : "复用微信官方面向 OpenClaw 开放的扫码绑定与长轮询收发接口：既可给 UniTable 发指令与远程确认卡片，也可用于接收和响应其他外部来信。"
            }
          </div>
          ${
            wx.local_openclaw_detected
              ? `<div class="wx-tip-note">${
                  isEn
                    ? "Local ~/.openclaw directory detected. Scanning a dedicated QR inside UniTable is recommended so two processes do not compete for the same polling cursor."
                    : "检测到本机存在 ~/.openclaw 目录：建议直接在 UniTable 页面单独扫码绑定一条专用连接，避免与外部运行中的 OpenClaw 争抢同一条拉取游标。"
                }</div>`
              : ""
          }
          ${wx.last_error ? `<div class="wx-err-note">${esc(wx.last_error)}</div>` : ""}

          ${qrBoxHtml}

          <div class="wx-config-grid" style="margin-top:10px">
            <label class="check-field">
              <input type="checkbox" class="wx-inp-recv" ${wx.receive_enabled ? "checked" : ""} ${isConn ? "" : "disabled"}>
              <span>${isEn ? "Enable background WeChat message receiving & responses" : "开启微信消息后台接收与自动响应"}</span>
            </label>
            <label class="check-field">
              <input type="checkbox" class="wx-inp-auth-butler" ${wx.authorized_butler ? "checked" : ""}>
              <span>${isEn ? "Authorize Global Butler to use WeChat Tools (read inbox & send/draft)" : "授权「全局管家」按需调用微信 Tools（读取收件箱与发送/起草消息）"}</span>
            </label>
            <div class="uc-legacy-jump-bar" style="margin-top:2px">
              <span>${isEn ? "Notification priority, quiet hours, and direct-send rules are managed in '6. Notifications & Remote Channels'." : "主动提醒顺序、免打扰时段与群主直联规则已统一归入「6. 通知与远程沟通」管理。"}</span>
              <button type="button" class="secondary-xs-btn js-wx-jump-uc">${isEn ? "Configure Delivery →" : "前往通知与远程沟通 →"}</button>
            </div>

            <div class="grid-2col" style="margin-top:4px">
              <label class="form-field">
                <span>${isEn ? "Inbound Message Handling Mode" : "收到合规微信来信时的处理策略"}</span>
                <select class="wx-sel-routing">
                  <option value="butler" ${wx.routing_mode === "butler" ? "selected" : ""}>${isEn ? "Route to Global Butler & reply (supports /list, /group, remote approval)" : "交给全局管家处理并回复（支持 /列表、/切 与回复编号远程审批）"}</option>
                  <option value="group" ${wx.routing_mode === "group" ? "selected" : ""}>${isEn ? "Route to a specific Collaboration Group & reply" : "交给指定协作组处理并回复（适合对接固定事务或外部信息响应）"}</option>
                  <option value="inbox_only" ${wx.routing_mode === "inbox_only" ? "selected" : ""}>${isEn ? "Store in WeChat Inbox only (authorized Agents read on demand)" : "仅收入微信收件箱（不自动秒回，供已授权 Agent 按需查阅汇总）"}</option>
                </select>
              </label>
              <label class="form-field wx-target-grp-wrap" ${wx.routing_mode === "group" ? "" : "hidden"}>
                <span>${isEn ? "Target Collaboration Group" : "指定承接来信的协作组"}</span>
                <select class="wx-sel-target-grp">
                  <option value="">${isEn ? "-- Select a group --" : "-- 请选择协作组 --"}</option>
                  ${activeGroups
                    .map((g) => `<option value="${esc(g.id)}" ${wx.target_group_id === g.id ? "selected" : ""}>${esc(g.name)}</option>`)
                    .join("")}
                </select>
              </label>
            </div>

            <div class="wx-auth-groups-box">
              <div class="mcard-meta" style="margin-bottom:4px">${isEn ? "Authorized Collaboration Groups (only checked groups see WeChat in their Tools index):" : "授权可调用微信 Tools 的协作组（未勾选的协作组对微信工具不可见且底层拦截）："}</div>
              <div class="wx-auth-groups-list">
                ${
                  activeGroups.length
                    ? activeGroups
                        .map(
                          (g) => `<label class="check-field wx-grp-chk"><input type="checkbox" class="wx-inp-auth-grp" value="${esc(g.id)}" ${authGroupSet.has(g.id) ? "checked" : ""}><span>${esc(g.name)}</span></label>`
                        )
                        .join("")
                    : `<span class="muted-note">${isEn ? "No active collaboration groups yet" : "当前暂无活跃协作组"}</span>`
                }
              </div>
            </div>

            <div class="inline-btns" style="margin-top:8px;flex-wrap:wrap">
              <button type="button" class="primary-xs-btn btn-wx-save-cfg">${isEn ? "Save WeChat Settings" : "保存微信配置"}</button>
              ${
                isConn
                  ? `<button type="button" class="secondary-xs-btn btn-wx-send-test">${isEn ? "Send Test Notice" : "发测试消息到我的微信"}</button>
                     <button type="button" class="ghost-xs-btn btn-wx-poll-once">${isEn ? "Poll Once Now" : "立即拉取一次"}</button>`
                  : ""
              }
            </div>
          </div>

          ${
            (wx.pending_contacts || []).length
              ? `
            <div class="wx-subpanel">
              <strong>${isEn ? `Pending External Senders (${wx.pending_contacts.length})` : `待批准的外部微信联系人（${wx.pending_contacts.length}）`}</strong>
              <div class="mcard-meta">${isEn ? "Unapproved senders are safely blocked from triggering local AI until you approve them." : "以下为未在白名单内的微信来信，系统已拦截未交给 AI 处理；确认可信后可批准入白名单："}</div>
              ${wx.pending_contacts
                .map(
                  (pc) => `
                  <div class="wx-contact-row" data-sender-id="${esc(pc.sender_id)}">
                    <div>
                      <strong>${esc(pc.sender_masked)}</strong>
                      <div class="mcard-meta">来信：${esc(pc.last_text)}（${esc(pc.last_at)}）</div>
                    </div>
                    <div class="inline-btns">
                      <input type="text" class="wx-approve-lbl-inp" placeholder="${isEn ? "Contact note" : "备注名（如：测试群/同事）"}">
                      <button type="button" class="primary-xs-btn btn-wx-approve-contact">${isEn ? "Approve" : "批准入白名单"}</button>
                      <button type="button" class="ghost-xs-btn btn-wx-ignore-contact">${isEn ? "Ignore" : "忽略"}</button>
                    </div>
                  </div>`
                )
                .join("")}
            </div>`
              : ""
          }

          ${
            (wx.approved_contacts || []).length
              ? `
            <div class="wx-subpanel">
              <strong>${isEn ? `Approved WeChat Allowlist (${wx.approved_contacts.length})` : `已批准微信联系人白名单（${wx.approved_contacts.length}）`}</strong>
              ${wx.approved_contacts
                .map(
                  (ac) => `
                  <div class="wx-contact-row" data-sender-id="${esc(ac.sender_id)}">
                    <div>
                      <strong>${esc(ac.label)}</strong>
                      <span class="mcard-meta">(${esc(ac.sender_masked)} · ${ac.has_reply_channel ? (isEn ? "reply channel ready" : "可回复") : (isEn ? "no context_token yet" : "待对方来信建通道")})</span>
                    </div>
                    <button type="button" class="ghost-xs-btn btn-wx-remove-contact">${isEn ? "Remove" : "移除"}</button>
                  </div>`
                )
                .join("")}
            </div>`
              : ""
          }

          <details class="thought-fold" style="margin-top:10px">
            <summary>${isEn ? `Recent WeChat Inbox (${(wx.recent_inbox || []).length}) & Audit Trail (${(wx.audit_logs || []).length})` : `查看近期微信收件箱（${(wx.recent_inbox || []).length} 条）与调用留痕（${(wx.audit_logs || []).length} 条）`}</summary>
            <div class="form-stack" style="margin-top:8px">
              ${
                (wx.recent_inbox || []).length
                  ? wx.recent_inbox
                      .slice(0, 10)
                      .map(
                        (im) => `<div class="wx-log-row"><span class="mcard-meta">[${esc(im.created_at)}] ${esc(im.sender_label)} · ${esc(im.status)}</span><div>${esc(im.text)}</div>${im.reply_text ? `<div class="mcard-meta">↳ 回复：${esc(im.reply_text.slice(0, 120))}</div>` : ""}</div>`
                      )
                      .join("")
                  : `<div class="muted-note">${isEn ? "No incoming WeChat messages yet." : "暂无微信收件箱记录。"}</div>`
              }
              ${
                (wx.audit_logs || []).length
                  ? `<div class="mcard-meta" style="margin-top:6px"><strong>${isEn ? "Audit Logs" : "调用与拦截留痕"}</strong></div>` +
                    wx.audit_logs
                      .slice(0, 10)
                      .map(
                        (al) => `<div class="mcard-meta">[${esc(al.created_at)}] (${esc(al.direction)}/${esc(al.status)}) ${esc(al.actor)} → ${esc(al.target)}：${esc(al.summary)}</div>`
                      )
                      .join("")
                  : ""
              }
            </div>
          </details>
        </div>
      `;

      // Wire Shared Chrome Bridge & External Web Tools interactions
      const bridgeHostSel = $(".bridge-sel-host", pExt);
      const bridgePortWrap = $(".bridge-port-wrap", pExt);
      bridgeHostSel?.addEventListener("change", () => {
        if (bridgePortWrap) bridgePortWrap.hidden = bridgeHostSel.value === "chrome_daily_cdp";
      });
      $(".btn-bridge-copy-url", pExt)?.addEventListener("click", async () => {
        const dbgUrl = bridge.debug_url || "chrome://inspect/#remote-debugging";
        try {
          await navigator.clipboard.writeText(dbgUrl);
          toast(`已复制 ${dbgUrl}，请粘贴到日常 Chrome 地址栏打开`);
        } catch (_e) {
          toast(`请手动复制：${dbgUrl}`, 4500);
        }
      });
      $(".btn-bridge-probe", pExt)?.addEventListener("click", async (e) => {
        await withInlineFeedback(
          e.currentTarget,
          { busyText: "连接中（请看 Chrome 弹窗点「允许」）…", doneText: "检测完成" },
          async () => {
          const host_mode = bridgeHostSel?.value || "chrome_daily_cdp";
          const cdp_port = Number($(".bridge-inp-port", pExt)?.value || bridge.cdp_port || 9231);
          const r = await api("/api/external-tools/browser-bridge", {
            method: "POST",
            body: { host_mode, cdp_port },
          });
          if (r.browser_bridge) STATE.browserBridge = r.browser_bridge;
          if (Array.isArray(r.web_tools)) STATE.webTools = r.web_tools;
          if (Array.isArray(r.softwares)) STATE.softwares = r.softwares;
          renderToolsCenter();
          toast(r.browser_bridge?.connected ? r.browser_bridge.detail || "Chrome 连接成功" : r.browser_bridge?.detail || "暂未连上 Chrome", 4500);
        });
      });

      const addForm = $(".wt-add-form", pExt);
      if (addForm && savedWtDraft && savedWtDraft.open) {
        addForm.hidden = false;
        const nameInp = $(".wt-new-name", addForm);
        const urlInp = $(".wt-new-url", addForm);
        const descInp = $(".wt-new-desc", addForm);
        if (nameInp) nameInp.value = savedWtDraft.name;
        if (urlInp) urlInp.value = savedWtDraft.url;
        if (descInp) descInp.value = savedWtDraft.desc;
      }
      $(".btn-wt-toggle-add", pExt)?.addEventListener("click", () => {
        if (addForm) addForm.hidden = !addForm.hidden;
      });
      $(".btn-wt-create-cancel", pExt)?.addEventListener("click", () => {
        if (addForm) addForm.hidden = true;
      });
      $(".btn-wt-create-save", pExt)?.addEventListener("click", async (e) => {
        const name = ($(".wt-new-name", pExt)?.value || "").trim();
        const target_url = ($(".wt-new-url", pExt)?.value || "").trim();
        const description_zh = ($(".wt-new-desc", pExt)?.value || "").trim();
        if (!name || !target_url) {
          toast("请填写工具名称和网址");
          return;
        }
        await withInlineFeedback(e.currentTarget, { busyText: "添加中…", doneText: "已添加" }, async () => {
          const r = await api("/api/external-tools/web-tools", {
            method: "POST",
            body: { name, target_url, description_zh },
          });
          if (Array.isArray(r.web_tools)) STATE.webTools = r.web_tools;
          if (r.tools_catalog) STATE.toolsCatalog = r.tools_catalog;
          if (addForm) addForm.hidden = true;
          renderToolsCenter("external");
        });
      });

      $$(".ext-web-tool-card", pExt).forEach((cardEl) => {
        const tid = cardEl.dataset.webToolId || "";
        $(".btn-wt-open-page", cardEl)?.addEventListener("click", async (e) => {
          await withInlineFeedback(e.currentTarget, { busyText: "打开中…", doneText: "已定位" }, async () => {
            const r = await api(`/api/external-tools/web-tools/${encodeURIComponent(tid)}/open`, { method: "POST", body: {} });
            if (r.browser_bridge) STATE.browserBridge = r.browser_bridge;
            if (Array.isArray(r.web_tools)) STATE.webTools = r.web_tools;
            renderToolsCenter();
            toast(r.ok ? r.note || "已在 Chrome 中打开目标网页" : r.error || "未能打开网页", 4500);
          });
        });
        $(".btn-wt-save-cfg", cardEl)?.addEventListener("click", async (e) => {
          await withInlineFeedback(e.currentTarget, { busyText: "保存中…", doneText: "✓ 已保存" }, async () => {
            const authorized_group_ids = $$(".wt-inp-auth-grp:checked", cardEl).map((el) => el.value);
            const r = await api(`/api/external-tools/web-tools/${encodeURIComponent(tid)}/config`, {
              method: "POST",
              body: {
                enabled: Boolean($(".wt-inp-enabled", cardEl)?.checked),
                require_confirm: Boolean($(".wt-inp-confirm", cardEl)?.checked),
                authorized_group_ids,
                target_url: ($(".wt-inp-url", cardEl)?.value || "").trim(),
                output_subdir: ($(".wt-inp-subdir", cardEl)?.value || "").trim(),
                poll_interval_sec: Number($(".wt-inp-poll", cardEl)?.value || 15),
                timeout_sec: Number($(".wt-inp-timeout", cardEl)?.value || 600),
              },
            });
            if (Array.isArray(r.web_tools)) STATE.webTools = r.web_tools;
            if (r.tools_catalog) STATE.toolsCatalog = r.tools_catalog;
            renderToolsCenter();
          });
        });
      });

      // Wire WeChat interactions
      const isToolsExternalVisible = () => {
        const extRoot = $("#tools-panel-external") || $("#tools-external-root");
        return Boolean(extRoot && extRoot.offsetParent !== null);
      };
      const startQrFlow = async (btn) => {
        stopWechatQrPolling();
        await withInlineFeedback(btn, { busyText: "申请二维码…", doneText: "已生成" }, async () => {
          const r = await api("/api/external-tools/wechat/qr/start", { method: "POST", body: {} });
          wechatQrActiveState = { qrcode: r.qrcode, qr_content: r.qr_content, status: r.status || "wait", error: "" };
          renderToolsCenter();
          const pollTick = async () => {
            if (!wechatQrActiveState || wechatQrActiveState.qrcode !== r.qrcode || !isToolsExternalVisible()) {
              stopWechatQrPolling();
              return;
            }
            try {
              const pr = await api(`/api/external-tools/wechat/qr/poll?qrcode=${encodeURIComponent(r.qrcode)}`);
              if (!wechatQrActiveState || wechatQrActiveState.qrcode !== r.qrcode || !isToolsExternalVisible()) {
                stopWechatQrPolling();
                return;
              }
              wechatQrActiveState.status = pr.status || "wait";
              if (pr.status === "confirmed") {
                stopWechatQrPolling();
                wechatQrActiveState = null;
                if (pr.wechat) STATE.wechatOpenclaw = pr.wechat;
                toast("微信（OpenClaw 官方通道）扫码绑定成功");
                renderToolsCenter();
                return;
              }
              if (pr.status === "expired") {
                stopWechatQrPolling();
                renderToolsCenter();
                return;
              }
              renderToolsCenter();
              if (isToolsExternalVisible()) {
                wechatQrPollTimer = setTimeout(pollTick, 600);
              } else {
                stopWechatQrPolling();
              }
            } catch (err) {
              if (!wechatQrActiveState) return;
              wechatQrActiveState.status = "error";
              wechatQrActiveState.error = err.message || "轮询扫码状态失败";
              stopWechatQrPolling();
              renderToolsCenter();
            }
          };
          if (isToolsExternalVisible()) {
            wechatQrPollTimer = setTimeout(pollTick, 500);
          }
        });
      };

      $(".btn-wx-qr-start", pExt)?.addEventListener("click", (e) => startQrFlow(e.currentTarget));
      $(".btn-wx-qr-refresh", pExt)?.addEventListener("click", (e) => startQrFlow(e.currentTarget));
      $(".btn-wx-qr-cancel", pExt)?.addEventListener("click", () => {
        stopWechatQrPolling();
        wechatQrActiveState = null;
        renderToolsCenter();
      });

      const routingSel = $(".wx-sel-routing", pExt);
      const targetWrap = $(".wx-target-grp-wrap", pExt);
      routingSel?.addEventListener("change", () => {
        if (targetWrap) targetWrap.hidden = routingSel.value !== "group";
      });

      $(".js-wx-jump-uc", pExt)?.addEventListener("click", () => {
        window.UniTableHost?.openSettingsCenter?.("notifications");
      });

      $(".btn-wx-save-cfg", pExt)?.addEventListener("click", async (e) => {
        await withInlineFeedback(e.currentTarget, { busyText: "保存中…", doneText: "✓ 已保存" }, async () => {
          const authGroups = $$(".wx-inp-auth-grp:checked", pExt).map((el) => el.value);
          const r = await api("/api/external-tools/wechat/config", {
            method: "POST",
            body: {
              receive_enabled: Boolean($(".wx-inp-recv", pExt)?.checked),
              routing_mode: $(".wx-sel-routing", pExt)?.value || "butler",
              target_group_id: $(".wx-sel-target-grp", pExt)?.value || "",
              authorized_butler: Boolean($(".wx-inp-auth-butler", pExt)?.checked),
              authorized_group_ids: authGroups,
              direct_owner_send: wx.direct_owner_send !== false,
              push_pending_cards: wx.push_pending_cards !== false,
            },
          });
          if (r.wechat) STATE.wechatOpenclaw = r.wechat;
          if (r.tools_catalog) STATE.toolsCatalog = r.tools_catalog;
          renderToolsCenter();
        });
      });

      $(".btn-wx-disconnect", pExt)?.addEventListener("click", async (e) => {
        await withInlineFeedback(e.currentTarget, { busyText: "断开中…", doneText: "✓ 已断开" }, async () => {
          stopWechatQrPolling();
          wechatQrActiveState = null;
          const r = await api("/api/external-tools/wechat/disconnect", { method: "POST", body: {} });
          if (r.wechat) STATE.wechatOpenclaw = r.wechat;
          if (r.tools_catalog) STATE.toolsCatalog = r.tools_catalog;
          renderToolsCenter();
        });
      });

      $(".btn-wx-send-test", pExt)?.addEventListener("click", async (e) => {
        try {
          await withInlineFeedback(e.currentTarget, { busyText: "发送中…", doneText: "✓ 已发送" }, async () => {
            const r = await api("/api/external-tools/wechat/send-test", { method: "POST", body: {} });
            if (r.wechat) STATE.wechatOpenclaw = r.wechat;
            if (!r.ok) throw new Error(r.error || "发送失败");
          });
        } catch (err) {
          toast(err.message || "测试消息发送失败");
        }
      });

      $(".btn-wx-poll-once", pExt)?.addEventListener("click", async (e) => {
        await withInlineFeedback(e.currentTarget, { busyText: "拉取中…", doneText: "✓ 已拉取" }, async () => {
          const r = await api("/api/external-tools/wechat/poll-once", { method: "POST", body: {} });
          if (r.wechat) STATE.wechatOpenclaw = r.wechat;
          renderToolsCenter();
        });
      });

      $$(".btn-wx-approve-contact", pExt).forEach((btn) => {
        btn.addEventListener("click", async () => {
          const row = btn.closest(".wx-contact-row");
          const sid = row?.dataset.senderId || "";
          const lbl = $(".wx-approve-lbl-inp", row)?.value.trim() || "";
          const r = await api("/api/external-tools/wechat/contacts/approve", {
            method: "POST",
            body: { sender_id: sid, label: lbl },
          });
          if (r.wechat) STATE.wechatOpenclaw = r.wechat;
          renderToolsCenter();
          toast("已批准加入微信联系人白名单");
        });
      });

      $$(".btn-wx-ignore-contact", pExt).forEach((btn) => {
        btn.addEventListener("click", async () => {
          const sid = btn.closest(".wx-contact-row")?.dataset.senderId || "";
          const r = await api("/api/external-tools/wechat/contacts/ignore", { method: "POST", body: { sender_id: sid } });
          if (r.wechat) STATE.wechatOpenclaw = r.wechat;
          renderToolsCenter();
        });
      });

      $$(".btn-wx-remove-contact", pExt).forEach((btn) => {
        btn.addEventListener("click", async () => {
          const sid = btn.closest(".wx-contact-row")?.dataset.senderId || "";
          const r = await api("/api/external-tools/wechat/contacts/remove", { method: "POST", body: { sender_id: sid } });
          if (r.wechat) STATE.wechatOpenclaw = r.wechat;
          renderToolsCenter();
          toast("已移出白名单");
        });
      });
    }

    // 4. Workflow Skills (Condition-Triggered & On-Demand Guided Procedures)
    const pWf = shouldRenderTab("workflows") ? $("#tools-panel-workflows") : null;
    if (pWf) {
      const wfItems = cat.workflow_skills || [];
      const statusLabelMap = isEn
        ? { pending: "Ready", in_progress: "In Progress", completed: "Completed", skipped: "Skipped" }
        : { pending: "待运行", in_progress: "进行中", completed: "已完成", skipped: "已跳过" };
      const cardLabelMap = isEn
        ? {
            butler_scan_card: "Local Scan Card",
            butler_api_key_card: "Encrypted API Card",
            butler_wechat_card: "WeChat QR Card",
            butler_settings_jump_card: "Settings Jump Card",
            butler_group_card: "Group Setup Card",
            choice_card: "Choice Card",
          }
        : {
            butler_scan_card: "本机扫描结果卡",
            butler_api_key_card: "加密 API 接入卡",
            butler_wechat_card: "微信扫码换绑卡",
            butler_settings_jump_card: "设置直达高亮卡",
            butler_group_card: "建组确认卡",
            choice_card: "单选/多选卡",
          };
      pWf.innerHTML = `
        <div class="tools-cat-banner">
          <strong>${isEn ? "Workflow Skills (Condition-Triggered & On-Demand Guided Procedures)" : "Workflow Skills（按条件自动触发或按需运行的引导与办事流程）"}</strong>
          <div class="muted-note">${
            isEn
              ? "Standard procedures followed by Global Butler when onboarding new users, connecting or repairing AI tools, binding/rebinding WeChat, or preparing backups—rendered directly inside Butler chat via secure interactive cards."
              : "由全局管家在特定条件下默认遵守、或随时按需执行的分步引导流程。涉及密钥填写、扫码绑定、跳转定位等操作均直接在全局管家对话页内通过安全卡片完成，平时不占用额外上下文。"
          }</div>
        </div>
        <div class="tools-cards-grid wf-skills-grid">
          ${wfItems
            .map((wf) => {
              const title = isEn ? wf.title_en || wf.title_zh : wf.title_zh;
              const trigLbl = isEn ? wf.trigger_label_en || wf.trigger_label_zh : wf.trigger_label_zh;
              const trigCond = isEn ? wf.trigger_condition_en || wf.trigger_condition_zh : wf.trigger_condition_zh;
              const summary = isEn ? wf.summary_en || wf.summary_zh : wf.summary_zh;
              const steps = isEn ? wf.steps_en || wf.steps_zh || [] : wf.steps_zh || [];
              const stKey = wf.status || "pending";
              const stText = statusLabelMap[stKey] || stKey;
              const autoNote = isEn ? wf.auto_reason_en || "" : wf.auto_reason_zh || "";
              const cardBadges = (wf.cards || [])
                .map((cid) => `<span class="wf-card-chip">${esc(cardLabelMap[cid] || cid)}</span>`)
                .join("");
              return `
                <div class="plan-sec-box tool-spec-card wf-skill-card ${wf.enabled ? "" : "is-disabled"}" data-wf-id="${esc(wf.id)}">
                  <div class="mcard-top">
                    <div class="inline-btns" style="flex-wrap:wrap">
                      <strong>${esc(title)}</strong>
                      <span class="tool-id-pill" ${STATE.debugMode ? "" : "hidden"}>${esc(wf.id)}</span>
                      <span class="wf-status-pill is-${esc(stKey)}">${esc(stText)}</span>
                      ${wf.auto_ready ? `<span class="wf-auto-pill">${isEn ? "Recommended Now" : "当前建议运行"}</span>` : ""}
                    </div>
                    <label class="tool-switch-lbl">
                      <input type="checkbox" class="chk-wf-toggle" data-wf-id="${esc(wf.id)}" ${wf.enabled ? "checked" : ""}>
                      <span>${wf.enabled ? (isEn ? "Enabled" : "已启用") : (isEn ? "Disabled" : "已停用")}</span>
                    </label>
                  </div>
                  <div class="tool-meta-row"><span class="tool-meta-k">${isEn ? "Trigger" : "触发方式"}</span><span><strong>${esc(trigLbl)}</strong> · ${esc(trigCond)}</span></div>
                  <div class="tool-meta-row"><span class="tool-meta-k">${isEn ? "Summary" : "流程说明"}</span><span>${esc(summary)}</span></div>
                  ${
                    autoNote
                      ? `<div class="wf-auto-hint">${esc(autoNote)}</div>`
                      : ""
                  }
                  <ol class="wf-steps-list">
                    ${steps.map((s) => `<li>${esc(s)}</li>`).join("")}
                  </ol>
                  <div class="wf-card-chips-row">
                    <span class="tool-meta-k">${isEn ? "Inline Cards" : "配套对话卡片"}</span>
                    <div class="inline-btns" style="flex-wrap:wrap">${cardBadges}</div>
                  </div>
                  <div class="inline-btns wf-actions-row">
                    <button type="button" class="primary-xs-btn btn-wf-run" data-wf-id="${esc(wf.id)}" ${wf.enabled ? "" : "disabled"}>${isEn ? "Run in Global Butler →" : "在全局管家立即运行 →"}</button>
                    ${
                      stKey !== "pending"
                        ? `<button type="button" class="ghost-xs-btn btn-wf-reset" data-wf-id="${esc(wf.id)}">${isEn ? "Reset Status" : "重置为待运行"}</button>`
                        : wf.trigger_mode === "once_auto"
                          ? `<button type="button" class="ghost-xs-btn btn-wf-skip" data-wf-id="${esc(wf.id)}">${isEn ? "Mark Skipped" : "跳过一次性引导"}</button>`
                          : ""
                    }
                  </div>
                </div>
              `;
            })
            .join("")}
        </div>
      `;

      $$(".chk-wf-toggle", pWf).forEach((chk) => {
        chk.addEventListener("change", async () => {
          const wid = chk.dataset.wfId;
          const en = chk.checked;
          try {
            const r = await api("/api/tools/workflow-toggle", { method: "POST", body: { workflow_id: wid, enabled: en } });
            if (r.tools_catalog) STATE.toolsCatalog = r.tools_catalog;
            renderToolsCenter();
            toast(en ? "已启用该 Workflow Skill" : "已停用该 Workflow Skill");
          } catch (err) {
            chk.checked = !en;
            toast(err.message || "更新开关失败");
          }
        });
      });

      $$(".btn-wf-run", pWf).forEach((btn) => {
        btn.addEventListener("click", async () => {
          const wid = btn.dataset.wfId;
          btn.disabled = true;
          try {
            const r = await api(`/api/workflows/${encodeURIComponent(wid)}/run`, { method: "POST", body: {} });
            if (r.tools_catalog) STATE.toolsCatalog = r.tools_catalog;
            if (r.message && !STATE.butlerMessages.some((m) => m.id === r.message.id)) {
              STATE.butlerMessages.push(r.message);
            }
            window.UniTableHost?.openButlerFromWorkflow?.();
            toast("已在全局管家开启流程引导");
          } catch (err) {
            toast(err.message || "启动流程失败");
          } finally {
            btn.disabled = false;
          }
        });
      });

      $$(".btn-wf-reset", pWf).forEach((btn) => {
        btn.addEventListener("click", async () => {
          const wid = btn.dataset.wfId;
          const r = await api("/api/tools/workflow-state", { method: "POST", body: { workflow_id: wid, status: "pending" } });
          if (r.tools_catalog) STATE.toolsCatalog = r.tools_catalog;
          renderToolsCenter();
          toast("已重置为待运行状态");
        });
      });

      $$(".btn-wf-skip", pWf).forEach((btn) => {
        btn.addEventListener("click", async () => {
          const wid = btn.dataset.wfId;
          const r = await api("/api/tools/workflow-state", { method: "POST", body: { workflow_id: wid, status: "skipped" } });
          if (r.tools_catalog) STATE.toolsCatalog = r.tools_catalog;
          renderToolsCenter();
          toast("已跳过首次自动引导，后续仍可随时点此运行");
        });
      });
    }
  }

  // -------------------- 9. Model Profiles, Per-Task Preferences & Guidance Studio (`S15-v0.3`) --------------------
  let activeModelsSubtab = "sw";
  let selectedProfileKey = "";
  let mpFilterMode = "auto";
  let mpSkillFilter = "";
  let mpSearchQuery = "";
  let mpCompareMode = false;
  let mpCompareKeys = [];
  let mpGlobalDrawerOpen = false;
  let mpSelectedPrefCat = "";

  function canonicalModelClient(raw) {
    let s = String(raw || "").trim();
    if (!s) return "";
    if (s.startsWith("[") && s.endsWith("]")) {
      try {
        const arr = JSON.parse(s);
        if (Array.isArray(arr)) {
          const items = arr.map((x) => String(x || "").trim()).filter(Boolean);
          if (items.length) {
            const picked = items.filter((x) => !/(?:^|[-_])(account|auth|profile|provider|default)$/i.test(x));
            s = (picked.length ? picked[picked.length - 1] : items[items.length - 1]) || s;
          }
        }
      } catch (_err) {
        const m = [...s.matchAll(/['"]([^'"]+)['"]/g)].map((x) => x[1].trim()).filter(Boolean);
        if (m.length) s = m[m.length - 1];
      }
    }
    const low = s.replace(/^['"\s]+|['"\s]+$/g, "").toLowerCase();
    if (!low) return "";
    const noVendor = low.includes("/") && !low.startsWith("http") ? low.replace(/^[a-z0-9._-]+\//i, "") : low;
    return noVendor.replace(/-(off|low|medium|high|xhigh|max)$/i, "").trim();
  }

  function findModelProfileClient(modelId) {
    const h = host();
    if (!h) return null;
    const list = h.STATE.modelProfiles || [];
    const canon = canonicalModelClient(modelId);
    if (!canon) return list[0] || null;
    return (
      list.find((p) => String(p.canonical_model_id || "").toLowerCase() === canon || String(p.profile_key || "").toLowerCase() === canon) ||
      null
    );
  }

  function switchModelsSubtab(subtab) {
    const h = host();
    if (!h) return;
    const { $, $$ } = h;
    activeModelsSubtab = subtab === "profiles" ? "profiles" : "sw";
    $$("#models-subtab-bar .models-subtab-btn").forEach((b) => {
      const isAct = b.dataset.modelsSubtab === activeModelsSubtab;
      b.classList.toggle("active", isAct);
      b.setAttribute("aria-selected", isAct ? "true" : "false");
    });
    const swPane = $("#models-subpanel-sw");
    const profPane = $("#models-subpanel-profiles");
    if (swPane) swPane.hidden = activeModelsSubtab !== "sw";
    if (profPane) profPane.hidden = activeModelsSubtab !== "profiles";
    if (activeModelsSubtab === "profiles") {
      renderModelProfilesStudio();
    }
  }

  async function openModelProfileInSettings(modelId) {
    const h = host();
    if (!h) return;
    const canon = canonicalModelClient(modelId);
    if (canon) {
      selectedProfileKey = canon;
      mpSelectedPrefCat = "";
    }
    h.closeModal?.("member-settings-dialog");
    h.closeModal?.("add-member-dialog");
    h.openSettingsCenter?.("models");
    switchModelsSubtab("profiles");
    if (!h.STATE.modelProfiles || !h.STATE.modelProfiles.length) {
      const r = await h.api("/api/model-profiles");
      if (r.profiles) h.STATE.modelProfiles = r.profiles;
      if (r.dimensions) h.STATE.modelEvalDimensions = r.dimensions;
      if (r.task_categories) h.STATE.modelTaskCategories = r.task_categories;
      renderModelProfilesStudio();
    }
  }

  function prefLevelLabel(lvl, isEn) {
    if (lvl === "high") return isEn ? "Preferred" : "顺手";
    if (lvl === "low") return isEn ? "Weak" : "偏弱";
    if (lvl === "balanced") return isEn ? "Balanced" : "均衡";
    return isEn ? "Observing" : "待观察";
  }

  function renderMemberModelHint(containerEl, modelId, onOpenProfile) {
    const h = host();
    if (!h || !containerEl) return;
    const { esc } = h;
    const isEn = Boolean(window.UniTableI18n && window.UniTableI18n.getLang() === "en");
    const prof = findModelProfileClient(modelId);
    if (!prof) {
      containerEl.innerHTML = "";
      containerEl.hidden = true;
      return;
    }
    containerEl.hidden = false;
    const topStr = ((isEn ? prof.strengths_en : prof.strengths_zh) || [])[0] || "";
    const topPref = (prof.task_preferences || []).find((tp) => tp.level === "high");
    const prefTag = topPref
      ? `${isEn ? topPref.label_en : topPref.label_zh}: ${prefLevelLabel(topPref.level, isEn)}`
      : "";
    const adaptTxt = prof.effective_enabled
      ? isEn
        ? "Guidance ON"
        : "已开启模型注意事项"
      : isEn
        ? "Guidance OFF"
        : "模型注意事项已关";
    const summaryParts = [prefTag, topStr.slice(0, 38), adaptTxt].filter(Boolean).join(" · ");
    containerEl.innerHTML = `
      <span style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(summaryParts)}</span>
      <button type="button" class="link-xs-btn mp-jump-profile-btn" style="flex-shrink:0">${isEn ? "View Profile" : "查看档案"}</button>
    `;
    containerEl.querySelector(".mp-jump-profile-btn")?.addEventListener("click", () => {
      if (typeof onOpenProfile === "function") onOpenProfile(prof.profile_key);
      else openModelProfileInSettings(prof.profile_key);
    });
  }

  async function renderModelProfilesStudio(forceFetch = false) {
    const h = host();
    if (!h) return;
    const { STATE, $, $$, esc, api, toast } = h;
    const root = $("#models-subpanel-profiles");
    if (!root) return;
    const isEn = Boolean(window.UniTableI18n && window.UniTableI18n.getLang() === "en");
    const isDebug = Boolean(STATE.debugMode);

    if (forceFetch || !Array.isArray(STATE.modelProfiles) || STATE.modelProfiles.length === 0) {
      try {
        const r = await api("/api/model-profiles");
        if (r.profiles) STATE.modelProfiles = r.profiles;
        if (r.dimensions) STATE.modelEvalDimensions = r.dimensions;
        if (r.task_categories) STATE.modelTaskCategories = r.task_categories;
        if (r.settings) STATE.settings = r.settings;
      } catch (_err) {}
    }

    const allProfiles = STATE.modelProfiles || [];
    const dims = STATE.modelEvalDimensions || [];
    const globalEnabled = STATE.settings.model_adaptation_enabled !== false;
    const evalAutoSync = STATE.settings.model_eval_auto_sync !== false;
    const evalSyncDays = Number(STATE.settings.model_eval_sync_days || 7);
    const lastSyncAt = String(STATE.settings.model_eval_last_sync_at || "");
    const lastSyncSum = STATE.settings.model_eval_last_sync_summary || null;
    const hasAaKey = Boolean(STATE.settings.has_aa_api_key);
    const aaMasked = String(STATE.settings.aa_api_key_masked || "");
    const butlerReviewOn = STATE.settings.butler_model_review_enabled !== false;
    const butlerReviewDays = Number(STATE.settings.butler_model_review_days || 7);
    const lastRevAt = String(STATE.settings.butler_model_last_review_at || "");
    const lastRevSum = String(STATE.settings.butler_model_last_review_summary || "");

    const hasAnyLocal = allProfiles.some((p) => p.is_local);
    const effectiveFilter = mpFilterMode === "auto" ? (hasAnyLocal ? "local" : "all") : mpFilterMode;

    const matchesFilter = (p) => {
      if (mpSearchQuery.trim()) {
        const q = mpSearchQuery.trim().toLowerCase();
        const hay = `${p.display_name} ${p.canonical_model_id} ${p.family_name_zh} ${p.family_name_en} ${(p.sw_names || []).join(" ")}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      if (effectiveFilter === "local" && !p.is_local) return false;
      if (effectiveFilter === "high_pref" && !(p.task_preferences || []).some((tp) => tp.level === "high")) return false;
      const sc = p.scores || {};
      if (mpSkillFilter === "coding" && Number(sc.coding_exec || 0) < 5) return false;
      if (mpSkillFilter === "reasoning" && Number(sc.reasoning_plan || 0) < 5) return false;
      if (mpSkillFilter === "writing" && Number(sc.writing_zh || 0) < 5) return false;
      if (mpSkillFilter === "low_halluc" && !String((p.engineering || {}).hallucination_zh || "").includes("低")) return false;
      return true;
    };

    const filtered = allProfiles.filter(matchesFilter);
    const localList = filtered.filter((p) => p.is_local);
    const builtinList = filtered.filter((p) => !p.is_local);

    if (!selectedProfileKey || !allProfiles.some((p) => p.profile_key === selectedProfileKey)) {
      selectedProfileKey = (localList[0] || filtered[0] || allProfiles[0] || {}).profile_key || "";
      mpSelectedPrefCat = "";
    }
    const activeProf = allProfiles.find((p) => p.profile_key === selectedProfileKey) || filtered[0] || null;

    const mainFilters = [
      { id: "local", zh: "本机已启用", en: "Local Active" },
      { id: "all", zh: "全部", en: "All" },
      { id: "high_pref", zh: "我的高偏好", en: "My Preferred" },
    ];

    const renderListItem = (p) => {
      const isSel = activeProf && p.profile_key === activeProf.profile_key;
      const isCmp = mpCompareKeys.includes(p.profile_key);
      const hiPref = (p.task_preferences || []).find((tp) => tp.level === "high");
      const swTag = (p.sw_names || []).slice(0, 2).join(" / ");
      return `
        <div class="mp-list-item ${isSel && !mpCompareMode ? "active" : ""}" data-mp-key="${esc(p.profile_key)}" role="button" tabindex="0">
          ${mpCompareMode ? `<input type="checkbox" class="mp-cmp-chk" data-mp-key="${esc(p.profile_key)}" ${isCmp ? "checked" : ""} style="margin-top:3px">` : `<span class="mp-dot ${p.effective_enabled ? "on" : "off"}" title="${p.effective_enabled ? "模型注意事项已开启" : "模型注意事项已关闭"}"></span>`}
          <div class="mp-list-item-main">
            <div class="mp-list-item-name">${esc(p.display_name || p.canonical_model_id)}</div>
            <div class="mp-list-item-sub">
              <span>${esc(swTag || (isEn ? p.family_name_en : p.family_name_zh))}</span>
              ${hiPref ? `<span class="mp-pref-badge high">${esc(isEn ? hiPref.label_en : hiPref.label_zh)}</span>` : ""}
            </div>
          </div>
        </div>
      `;
    };

    const renderGlobalSettingsDrawer = () => {
      const syncDateShort = lastSyncAt ? lastSyncAt.replace("T", " ").slice(0, 16) : "";
      const syncCountTxt =
        lastSyncSum && Number(lastSyncSum.updated_count || 0) > 0
          ? isEn
            ? ` · ${lastSyncSum.updated_count} models updated`
            : ` · 已更新 ${lastSyncSum.updated_count} 个模型`
          : "";
      const revDateShort = lastRevAt ? lastRevAt.replace("T", " ").slice(0, 16) : "";
      const debugSourcesLine =
        lastSyncSum && Array.isArray(lastSyncSum.sources)
          ? lastSyncSum.sources
              .map((sr) => `${esc(sr.source)} ${sr.status === "ok" ? "✓" : sr.status === "skipped" ? "—" : "×"}`)
              .join(" / ")
          : isEn
            ? "Sources: models.dev, OpenRouter, LiteLLM (free) + optional Artificial Analysis key"
            : "数据源：models.dev、OpenRouter、LiteLLM（免登录）及可选 Artificial Analysis 密钥";

      return `
        <div id="mp-global-settings-drawer" class="mp-global-drawer" ${mpGlobalDrawerOpen ? "" : "hidden"}>
          <div class="mp-setting-row">
            <div class="mp-setting-main">
              <label style="display:flex;align-items:center;gap:6px;font-size:12.5px;font-weight:600;cursor:pointer">
                <input type="checkbox" id="mp-global-enabled" ${globalEnabled ? "checked" : ""}>
                <span>${isEn ? "Enable Model Guidance for All Members" : "全员启用模型注意事项"}</span>
              </label>
              <div class="muted-note" style="margin-top:2px;margin-left:20px">
                ${isEn ? "Applies to members, Group Owner, PM, and Global Butler; individual models can still be toggled off." : "覆盖普通成员、群主、项目经理与全局管家；单个模型仍可单独关闭。"}
              </div>
            </div>
          </div>

          <div class="mp-setting-row">
            <div class="mp-setting-main">
              <label style="display:flex;align-items:center;gap:6px;font-size:12.5px;cursor:pointer">
                <input type="checkbox" id="mp-auto-sync-evals" ${evalAutoSync ? "checked" : ""}>
                <span>${isEn ? "Auto-update objective benchmarks & specs (0 Tokens)" : "定期自动更新客观评测与规格（零 Token）"}</span>
              </label>
              <div class="muted-note" style="margin-top:2px;margin-left:20px">
                ${syncDateShort ? `${isEn ? "Last updated:" : "上次更新："}${esc(syncDateShort)}${esc(syncCountTxt)}` : isEn ? "Only updates objective specs and public scores; never changes your guidance or preferences." : "只更新客观规格和参考评分，不会改动你的注意事项或偏好。"}
              </div>
            </div>
            <div class="mp-setting-actions">
              <select id="mp-auto-sync-days" style="font-size:12px;padding:3px 8px" ${evalAutoSync ? "" : "disabled"}>
                <option value="3" ${evalSyncDays === 3 ? "selected" : ""}>${isEn ? "Every 3 days" : "每 3 天"}</option>
                <option value="7" ${evalSyncDays === 7 ? "selected" : ""}>${isEn ? "Every 7 days" : "每 7 天"}</option>
                <option value="14" ${evalSyncDays === 14 ? "selected" : ""}>${isEn ? "Every 14 days" : "每 14 天"}</option>
              </select>
              <button type="button" class="ghost-xs-btn" id="mp-btn-sync-evals">${isEn ? "Update Now" : "立即更新"}</button>
            </div>
          </div>

          <div class="mp-setting-row">
            <div class="mp-setting-main">
              <label style="display:flex;align-items:center;gap:6px;font-size:12.5px;cursor:pointer">
                <input type="checkbox" id="mp-butler-review-on" ${butlerReviewOn ? "checked" : ""}>
                <span>${isEn ? "Periodically ask Global Butler to assess model preferences" : "定期让管家评估模型偏好变化"}</span>
              </label>
              <div class="muted-note" style="margin-top:2px;margin-left:20px">
                ${revDateShort || lastRevSum ? `${isEn ? "Last assessment:" : "上次评估："}${revDateShort ? `${esc(revDateShort)} · ` : ""}${esc(lastRevSum)}` : isEn ? "Stays quiet when nothing changed; sends a confirmation card only when warranted." : "无明显变化时安静不打扰，确有必要时才发确认卡给你。"}
              </div>
            </div>
            <div class="mp-setting-actions">
              <select id="mp-butler-review-days" style="font-size:12px;padding:3px 8px" ${butlerReviewOn ? "" : "disabled"}>
                <option value="3" ${butlerReviewDays === 3 ? "selected" : ""}>${isEn ? "Every 3 days" : "每 3 天"}</option>
                <option value="7" ${butlerReviewDays === 7 ? "selected" : ""}>${isEn ? "Every 7 days" : "每 7 天"}</option>
                <option value="14" ${butlerReviewDays === 14 ? "selected" : ""}>${isEn ? "Every 14 days" : "每 14 天"}</option>
              </select>
              <button type="button" class="ghost-xs-btn" id="mp-btn-butler-review">${isEn ? "Assess Now" : "让管家评估一次"}</button>
            </div>
          </div>

          ${
            isDebug
              ? `
            <div class="mp-debug-subbox">
              <div style="display:flex;align-items:center;gap:6px;font-size:12px;font-weight:600">
                <span class="debug-mode-badge">${isEn ? "Debug Mode" : "调试模式"}</span>
                <span>${isEn ? "External Data Sources & Optional API Key" : "外部公开数据源明细与可选密钥"}</span>
              </div>
              <div class="muted-note">${debugSourcesLine}</div>
              <div style="display:flex;flex-wrap:wrap;align-items:center;gap:6px">
                <span class="muted-note">${isEn ? "Artificial Analysis Key (Optional):" : "Artificial Analysis 密钥（可选）："}</span>
                <input type="password" id="mp-aa-key-inp" style="width:210px;padding:3px 8px;font-size:12px" placeholder="${hasAaKey ? esc(`已保存 ${aaMasked}（重填覆盖）`) : isEn ? "Optional API key…" : "留空也能同步免费公开源…"}">
                <button type="button" class="ghost-xs-btn" id="mp-btn-save-aa-key">${isEn ? "Save Key" : "保存密钥"}</button>
                ${hasAaKey ? `<button type="button" class="ghost-xs-btn" id="mp-btn-clear-aa-key">${isEn ? "Clear" : "清除"}</button>` : ""}
              </div>
            </div>
          `
              : ""
          }
        </div>
      `;
    };

    const renderCompareView = () => {
      const picked = mpCompareKeys
        .map((k) => allProfiles.find((p) => p.profile_key === k))
        .filter(Boolean)
        .slice(0, 4);
      if (picked.length < 2) {
        return `<div class="mp-card"><div class="muted-note">${isEn ? "Check 2 to 4 models on the left to compare capabilities, task preferences, strengths, and pitfalls side by side." : "请在左侧勾选 2~4 个模型，即可在此并排对比能力、我的分任务偏好、优缺点与注意事项状态。"}</div></div>`;
      }
      const dimRows = dims
        .map(
          (d) => `
          <tr>
            <th>${esc(isEn ? d.label_en : d.label_zh)}</th>
            ${picked.map((p) => `<td><strong>${Number((p.scores || {})[d.id] || 0)}/5</strong></td>`).join("")}
          </tr>`
        )
        .join("");
      return `
        <div class="mp-card">
          <div class="mp-card-head">
            <h3>${isEn ? `Side-by-Side Model Comparison (${picked.length})` : `多模型并排对比（已选 ${picked.length} 个）`}</h3>
            <button type="button" class="ghost-xs-btn" id="mp-exit-compare">${isEn ? "Exit Compare" : "退出对比"}</button>
          </div>
          <div class="mp-compare-wrap">
            <table class="mp-compare-table">
              <thead>
                <tr>
                  <th>${isEn ? "Dimension" : "对比项"}</th>
                  ${picked.map((p) => `<th>${esc(p.display_name)}${isDebug ? `<br><small style="font-weight:400;color:var(--text-muted)">${esc(p.canonical_model_id)}</small>` : ""}</th>`).join("")}
                </tr>
              </thead>
              <tbody>
                ${dimRows}
                <tr>
                  <th>${isEn ? "Hallucination & Honesty" : "编造风险"}</th>
                  ${picked.map((p) => `<td>${esc(isEn ? (p.engineering || {}).hallucination_en : (p.engineering || {}).hallucination_zh)}</td>`).join("")}
                </tr>
                <tr>
                  <th>${isEn ? "Speed & Cost" : "速度与成本"}</th>
                  ${picked.map((p) => `<td>${esc(isEn ? (p.engineering || {}).speed_cost_en : (p.engineering || {}).speed_cost_zh)}</td>`).join("")}
                </tr>
                <tr>
                  <th>${isEn ? "My Task Preferences" : "我的分任务偏好"}</th>
                  ${picked
                    .map((p) => {
                      const items = (p.task_preferences || [])
                        .filter((tp) => tp.total > 0 || tp.manual_level)
                        .map((tp) => `<span class="mp-pref-badge ${esc(tp.level)}">${esc(isEn ? tp.label_en : tp.label_zh)}: ${esc(prefLevelLabel(tp.level, isEn))}</span>`)
                        .join(" ");
                      return `<td>${items || `<span class="muted-note">${isEn ? "Observing" : "待观察"}</span>`}</td>`;
                    })
                    .join("")}
                </tr>
                <tr>
                  <th>${isEn ? "Strengths" : "擅长什么"}</th>
                  ${picked.map((p) => `<td>${((isEn ? p.strengths_en : p.strengths_zh) || []).map((s) => `• ${esc(s)}`).join("<br>")}</td>`).join("")}
                </tr>
                <tr>
                  <th>${isEn ? "Known Pitfalls" : "容易踩的坑"}</th>
                  ${picked.map((p) => `<td>${((isEn ? p.weaknesses_en : p.weaknesses_zh) || []).map((w) => `• ${esc(w)}`).join("<br>")}</td>`).join("")}
                </tr>
                <tr>
                  <th>${isEn ? "Model Guidance" : "模型注意事项"}</th>
                  ${picked
                    .map(
                      (p) =>
                        `<td>${p.effective_enabled ? (isEn ? "Enabled" : "已开启") : isEn ? "Disabled" : "已关闭"}${isDebug ? ` · ${esc(p.load_mode)} · ~${p.full_file_token_estimate} Tokens` : ""}</td>`
                    )
                    .join("")}
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      `;
    };

    const renderTaskActionBarHtml = (tp) =>
      tp
        ? `
          <div class="mp-task-action-bar">
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
              <strong>${esc(isEn ? tp.label_en : tp.label_zh)}</strong>
              <span class="muted-note">${isEn ? `Signals: +${tp.pos_count} / -${tp.neg_count}` : `已累积 +${tp.pos_count} / -${tp.neg_count}`}</span>
            </div>
            <div class="inline-btns">
              <button type="button" class="ghost-xs-btn mp-quick-fb" data-cat="${esc(tp.category)}" data-sig="thumbs_up">${isEn ? "Mark Good" : "记一次顺手"}</button>
              <button type="button" class="ghost-xs-btn mp-quick-fb" data-cat="${esc(tp.category)}" data-sig="thumbs_down">${isEn ? "Mark Weak" : "记一次不顺手"}</button>
              <select class="mp-manual-pref-sel" data-cat="${esc(tp.category)}" style="font-size:12px;padding:3px 6px">
                <option value="" ${!tp.manual_level ? "selected" : ""}>${isEn ? "Auto" : "自动统计"}</option>
                <option value="high" ${tp.manual_level === "high" ? "selected" : ""}>${isEn ? "Pin: Preferred" : "固定：顺手"}</option>
                <option value="balanced" ${tp.manual_level === "balanced" ? "selected" : ""}>${isEn ? "Pin: Balanced" : "固定：均衡"}</option>
                <option value="low" ${tp.manual_level === "low" ? "selected" : ""}>${isEn ? "Pin: Weak" : "固定：偏弱"}</option>
              </select>
              <button type="button" class="ghost-xs-btn" id="mp-close-pref-bar" title="${isEn ? "Close" : "收起"}">×</button>
            </div>
          </div>
        `
        : "";

    const renderDetailView = (p) => {
      if (!p) {
        return `<div class="mp-card"><div class="muted-note">${isEn ? "No matching model profiles." : "没有符合当前筛选条件的模型。"}</div></div>`;
      }
      const eng = p.engineering || {};
      const verdictText = isEn ? p.summary_en || "" : p.summary_zh || "";
      const evalCaption =
        p.eval_status === "inherited_baseline"
          ? isEn
            ? "No public external benchmark yet · referencing family baseline"
            : "暂无外部公开评测，当前参考同系列表现"
          : isEn
            ? `Public benchmark reference${p.eval_updated_at ? ` · updated ${p.eval_updated_at}` : ""}`
            : `综合公开评测参考${p.eval_updated_at ? ` · 更新于 ${p.eval_updated_at}` : ""}`;

      const scoreBars = dims
        .map((d) => {
          const v = Number((p.scores || {})[d.id] || 0);
          const pct = Math.max(0, Math.min(100, (v / 5) * 100));
          return `
            <div class="mp-score-row" title="${esc(d.basis || "")}">
              <div class="mp-score-label">
                <span>${esc(isEn ? d.label_en : d.label_zh)}</span>
                <strong>${v}/5</strong>
              </div>
              <div class="mp-score-track"><div class="mp-score-fill" style="width:${pct}%"></div></div>
            </div>
          `;
        })
        .join("");

      const debugOverviewExtra = isDebug
        ? `
          <div class="mp-debug-subbox" style="margin-top:10px;font-size:12px">
            <div style="display:flex;flex-wrap:wrap;align-items:center;gap:6px">
              <span class="debug-mode-badge">${isEn ? "Debug" : "调试"}</span>
              <span class="muted-note">${isEn ? "Model ID:" : "内部标识："} <code>${esc(p.canonical_model_id || p.profile_key)}</code></span>
              ${(p.sources || []).length ? `<span class="muted-note">· ${isEn ? "Sources:" : "来源："} ${esc((p.sources || []).join(" / "))}</span>` : ""}
            </div>
            ${
              (p.run_stats || []).length
                ? `<div style="color:var(--text-secondary)">
                    ${isEn ? "Local telemetry:" : "本机运行统计："}
                    ${(p.run_stats || [])
                      .map(
                        (rs) =>
                          `<span class="role-pill" style="margin-left:4px">${esc(rs.sw_id)}${rs.effort ? `/${esc(rs.effort)}` : ""} · ${rs.turns}${isEn ? " turns" : "轮"} · ${rs.pass_rate_pct ?? 100}%</span>`
                      )
                      .join("")}
                  </div>`
                : `<div class="muted-note">${isEn ? "No local run turns recorded yet." : "本机暂无该模型的运行统计记录。"}</div>`
            }
          </div>
        `
        : "";

      const taskPrefs = p.task_preferences || [];
      const activeTp = mpSelectedPrefCat ? taskPrefs.find((tp) => tp.category === mpSelectedPrefCat) || null : null;
      const taskChipsHtml = taskPrefs
        .map((tp) => {
          const isChosen = activeTp && activeTp.category === tp.category;
          return `
            <button type="button" class="mp-task-chip lvl-${esc(tp.level)} ${isChosen ? "selected active" : ""}" aria-pressed="${isChosen ? "true" : "false"}" data-cat="${esc(tp.category)}">
              <span style="font-weight:500">${esc(isEn ? tp.label_en : tp.label_zh)}</span>
              <span class="mp-pref-badge ${esc(tp.level)}">${esc(prefLevelLabel(tp.level, isEn))}${tp.manual_level ? " · *" : ""}</span>
            </button>
          `;
        })
        .join("");

      const taskActionBarHtml = renderTaskActionBarHtml(activeTp);

      const visibleSections = (p.sections || []).filter((sec) => isDebug || sec.scope !== "api_only" || p.connection_kind === "api_only");
      const secChecklistHtml = visibleSections
        .map((sec) => {
          return `
            <label class="mp-rule-item">
              <input type="checkbox" class="mp-sec-toggle" data-sec-id="${esc(sec.id)}" ${sec.enabled ? "checked" : ""} style="margin-top:2px;flex-shrink:0">
              <div style="min-width:0;flex:1">
                <div style="font-size:12.5px;font-weight:500">${esc(isEn ? sec.title_en : sec.title_zh)}</div>
                <div class="muted-note" style="margin-top:2px">${esc(isEn ? sec.target_weakness_en : sec.target_weakness_zh)}</div>
              </div>
            </label>
          `;
        })
        .join("");

      const debugSourceCard = isDebug
        ? `
          <!-- 4. Debug Mode Only: Full .md Source Editor, Load Mode & Outbound Payload Inspector -->
          <div class="mp-card mp-debug-card">
            <div class="mp-card-head">
              <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
                <span class="debug-mode-badge">${isEn ? "Debug Mode" : "调试模式"}</span>
                <h4 style="margin:0">${isEn ? "Full .md Source & Outbound Delivery Inspector" : "完整 .md 源码与实际下发排查"}</h4>
              </div>
              <div class="inline-btns">
                <span class="muted-note mp-debug-token-count">${isEn ? `~${p.full_file_word_count} words · ~${p.full_file_token_estimate} Tokens` : `约 ${p.full_file_word_count} 词 · 约 ${p.full_file_token_estimate} Tokens`}</span>
                <select id="mp-load-mode" style="font-size:12px;padding:3px 8px">
                  <option value="auto" ${p.load_mode === "auto" ? "selected" : ""}>${isEn ? "Auto (inline short / file long)" : "自动按篇幅选择（默认）"}</option>
                  <option value="file" ${p.load_mode === "file" ? "selected" : ""}>${isEn ? "Downstream File Load (.md)" : "要求下游软件读取文件加载"}</option>
                  <option value="inline" ${p.load_mode === "inline" ? "selected" : ""}>${isEn ? "Direct Inline Injection" : "直接编排进提示词"}</option>
                </select>
              </div>
            </div>
            <div class="form-stack">
              <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px">
                <span class="muted-note">${isEn ? "Edit the raw Markdown file directly or inspect exact payloads sent to CLI vs pure API." : "可直接编辑完整 Markdown 源码，或核对发给本机命令行软件与纯推理接口的原始下发内容。"}</span>
                <div class="inline-btns">
                  <button type="button" class="ghost-xs-btn" id="mp-btn-preview">${isEn ? "Preview Outbound" : "预览实际下发"}</button>
                  <button type="button" class="primary-xs-btn" id="mp-btn-save-md">${isEn ? "Save Raw .md" : "保存完整源码"}</button>
                </div>
              </div>
              <textarea id="mp-md-editor" class="mp-md-editor" spellcheck="false">${esc(p.full_markdown || "")}</textarea>
              <div id="mp-preview-box" class="inline-edit-card" hidden></div>
            </div>
          </div>
        `
        : "";

      return `
        <!-- 1. Model Overview (Conclusion First, Compact Capabilities) -->
        <div class="mp-card">
          <div class="mp-card-head">
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
              <h3 style="margin:0">${esc(p.display_name)}</h3>
              <span class="role-pill">${esc(isEn ? p.family_name_en : p.family_name_zh)}</span>
              <span class="role-pill">${p.is_connected ? (isEn ? "Connected" : "本机已连接") : p.is_local ? (isEn ? "Installed" : "本机已记录") : isEn ? "Reference" : "参考档案"}</span>
            </div>
            <label style="display:flex;align-items:center;gap:5px;font-size:12px;cursor:pointer;flex-shrink:0">
              <input type="checkbox" id="mp-model-enabled" ${p.enabled ? "checked" : ""}>
              <span>${isEn ? "Enable Guidance" : "启用注意事项"}</span>
            </label>
          </div>

          ${verdictText ? `<div class="mp-verdict-bar">${esc(verdictText)}</div>` : ""}

          <div class="grid-2col" style="margin-bottom:10px">
            <div>
              <strong style="font-size:12px">${isEn ? "Best At" : "擅长做什么"}</strong>
              <ul class="plain-bullet-list" style="margin-top:4px;font-size:12px">
                ${((isEn ? p.strengths_en : p.strengths_zh) || []).slice(0, 3).map((s) => `<li>${esc(s)}</li>`).join("")}
              </ul>
            </div>
            <div>
              <strong style="font-size:12px">${isEn ? "Common Pitfalls" : "容易踩的坑"}</strong>
              <ul class="plain-bullet-list" style="margin-top:4px;font-size:12px">
                ${((isEn ? p.weaknesses_en : p.weaknesses_zh) || []).slice(0, 3).map((w) => `<li>${esc(w)}</li>`).join("")}
              </ul>
            </div>
          </div>

          <div class="mp-meta-strip">
            <div class="mp-eng-cell">
              <small>${isEn ? "Hallucination Risk" : "编造风险"}</small>
              <div>${esc(isEn ? eng.hallucination_en : eng.hallucination_zh)}</div>
            </div>
            <div class="mp-eng-cell">
              <small>${isEn ? "Speed & Cost" : "速度与成本"}</small>
              <div>${esc(isEn ? eng.speed_cost_en : eng.speed_cost_zh)}</div>
            </div>
            <div class="mp-eng-cell">
              <small>${isEn ? "Window & Effort" : "窗口与档位建议"}</small>
              <div>${esc(eng.context_window || "-")} · ${esc(isEn ? p.effort_guidance_en : p.effort_guidance_zh)}</div>
            </div>
          </div>

          <div class="mp-score-grid" style="margin-top:12px">${scoreBars}</div>
          <div class="muted-note" style="margin-top:8px">${esc(evalCaption)}</div>
          ${debugOverviewExtra}
        </div>

        <!-- 2. My Per-Task Preferences (Compact 6 Chips, Click to Adjust) -->
        <div class="mp-card">
          <div class="mp-card-head" style="margin-bottom:8px">
            <div>
              <h4 style="margin:0">${isEn ? "My Per-Task Preferences" : "我的分任务偏好"}</h4>
              <div class="muted-note" style="margin-top:2px">${isEn ? "Learned quietly from everyday use (accept, thumbs up/down, rollback, switch). Click any task to adjust." : "随平时采纳、点对/不对、回滚或换模型自动累积；点任意任务可手动微调。"}</div>
            </div>
          </div>
          <div class="mp-task-chip-grid">${taskChipsHtml}</div>
          <div class="mp-task-action-slot">${taskActionBarHtml}</div>
        </div>

        <!-- 3. Model Guidance (Plain Chinese Checklist + User Plain-Text Extra Note + Import/Download) -->
        <div class="mp-card">
          <div class="mp-card-head">
            <div>
              <h4 style="margin:0">${isEn ? "Guidance for This Model" : "给这个模型的注意事项"}</h4>
              <div class="muted-note" style="margin-top:2px">${isEn ? "Automatically sent alongside tasks for this model to curb common pitfalls without rewriting member roles or Skills." : "调用这个模型时自动附带，帮它避开上面提到的毛病，不影响成员职责和 Skills。"}</div>
            </div>
            <div class="inline-btns">
              <button type="button" class="ghost-xs-btn" id="mp-btn-toggle-import">${isEn ? "Import .md" : "导入 .md"}</button>
              <button type="button" class="ghost-xs-btn" id="mp-btn-download">${isEn ? "Download .md" : "下载 .md"}</button>
              ${p.has_prev_version ? `<button type="button" class="ghost-xs-btn" id="mp-btn-reset-prev">${isEn ? "Undo" : "恢复上一版"}</button>` : ""}
              <button type="button" class="ghost-xs-btn" id="mp-btn-reset-default">${isEn ? "Reset Default" : "恢复默认"}</button>
            </div>
          </div>

          <div id="mp-import-box" class="inline-edit-card" style="margin-bottom:10px" hidden>
            <div class="form-stack">
              <div style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px">
                <input type="file" id="mp-import-file" accept=".md,.txt,text/markdown,text/plain" style="font-size:12px">
                <div class="inline-btns">
                  <select id="mp-import-mode" style="font-size:12px;padding:3px 6px">
                    <option value="replace">${isEn ? "Replace current file" : "替换当前注意事项文件"}</option>
                    <option value="append">${isEn ? "Append to current file" : "追加到当前文件末尾"}</option>
                  </select>
                  <label style="display:flex;align-items:center;gap:4px;font-size:12px;cursor:pointer">
                    <input type="checkbox" id="mp-import-clean" checked>
                    <span>${isEn ? "Run safety check" : "启用安全检查"}</span>
                  </label>
                </div>
              </div>
              <textarea id="mp-import-text" class="mp-md-editor" style="min-height:110px" placeholder="${isEn ? "Choose a local .md/.txt file above, or paste model guidance here..." : "点击上方选择本地 .md / .txt 文件，或直接把外部注意事项粘贴到这里…"}"></textarea>
              <div class="inline-btns">
                <button type="button" class="primary-xs-btn" id="mp-btn-do-import">${isEn ? "Confirm Import" : "确认导入并保存"}</button>
                <button type="button" class="ghost-xs-btn" id="mp-btn-cancel-import">${isEn ? "Cancel" : "取消"}</button>
              </div>
            </div>
          </div>

          ${
            p.has_custom_md
              ? `<div class="muted-note" style="padding:8px 10px;border-radius:8px;background:var(--bg-subtle);border:1px solid var(--border)">
                  ${isEn ? `Using your imported or custom full guidance file (~${p.full_file_word_count} words). Click "Download .md" to back up, or "Reset Default" to switch back to the built-in checklist.` : `当前正在使用你导入或自定义的完整注意事项文件（约 ${p.full_file_word_count} 词）。可点右上角「下载 .md」备份，或点「恢复默认」切回内置勾选清单。`}
                </div>`
              : `<div class="form-stack">${secChecklistHtml}</div>`
          }

          <div class="mp-extra-note-box">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:6px">
              <strong style="font-size:12px">${isEn ? "My Additional Reminders for This Model (Optional)" : "我给这个模型的补充提醒（选填）"}</strong>
              <button type="button" class="primary-xs-btn" id="mp-btn-save-extra-note">${isEn ? "Save Reminder" : "保存补充提醒"}</button>
            </div>
            <textarea id="mp-extra-note-inp" class="mp-extra-note-ta" placeholder="${isEn ? "Write plain instructions in your own words, e.g., 'Give a summary table first before details'..." : "用大白话写下你对这个模型的额外要求，比如：写方案先给对比表少铺垫、改代码别顺手改注释…"}">${esc(p.user_extra_note || "")}</textarea>
          </div>

          ${
            !isDebug
              ? `<div class="mp-debug-hint">${isEn ? "Need to edit raw .md source, change load mode, or inspect exact outbound prompts? Start the UniTable server with --debug to unlock Debug Mode." : "提示：如需查看或编辑完整 .md 源码、切换加载方式或核对实际发给模型的原文，请使用 --debug 参数启动服务以开启调试模式。"}</div>`
              : ""
          }
        </div>

        ${debugSourceCard}
      `;
    };

    const scrollWrap = root.closest(".settings-content-scroll") || $("#settings-content-scroll");
    const prevScrollTop = scrollWrap ? scrollWrap.scrollTop : 0;
    const prevListScrollTop = $(".mp-left-list", root)?.scrollTop || 0;
    const prevSearchFocused = document.activeElement && document.activeElement.id === "mp-search-inp";
    const prevSelStart = prevSearchFocused ? document.activeElement.selectionStart : null;
    const prevSelEnd = prevSearchFocused ? document.activeElement.selectionEnd : null;

    root.innerHTML = `
      <div class="mp-toolbar">
        <div class="mp-filter-row">
          <input type="search" id="mp-search-inp" value="${esc(mpSearchQuery)}" placeholder="${isEn ? "Search model or family…" : "搜索模型名或系列…"}" style="width:170px;padding:5px 9px;font-size:12px">
          ${mainFilters
            .map(
              (f) =>
                `<button type="button" class="mp-pill-btn ${effectiveFilter === f.id ? "active" : ""}" data-mp-filter="${esc(f.id)}">${esc(isEn ? f.en : f.zh)}</button>`
            )
            .join("")}
          <select id="mp-skill-filter" style="font-size:12px;padding:4px 8px">
            <option value="" ${!mpSkillFilter ? "selected" : ""}>${isEn ? "Any Strength" : "按擅长筛选：不限"}</option>
            <option value="coding" ${mpSkillFilter === "coding" ? "selected" : ""}>${isEn ? "Top Coding" : "代码强"}</option>
            <option value="reasoning" ${mpSkillFilter === "reasoning" ? "selected" : ""}>${isEn ? "Top Reasoning" : "推理强"}</option>
            <option value="writing" ${mpSkillFilter === "writing" ? "selected" : ""}>${isEn ? "Top Writing" : "中文写作稳"}</option>
            <option value="low_halluc" ${mpSkillFilter === "low_halluc" ? "selected" : ""}>${isEn ? "Low Hallucination" : "低编造风险"}</option>
          </select>
        </div>
        <div class="inline-btns">
          ${isDebug ? `<span class="debug-mode-badge">${isEn ? "Debug Mode" : "调试模式"}</span>` : ""}
          <button type="button" class="${mpCompareMode ? "primary-xs-btn" : "ghost-xs-btn"}" id="mp-toggle-compare">${mpCompareMode ? (isEn ? `Comparing (${mpCompareKeys.length})` : `对比中（已选 ${mpCompareKeys.length}）`) : isEn ? "Compare" : "并排对比"}</button>
          <button type="button" class="${mpGlobalDrawerOpen ? "primary-xs-btn" : "ghost-xs-btn"}" id="mp-toggle-global-drawer">${isEn ? "Updates & Assessment" : "更新与评估设置"}${globalEnabled ? "" : isEn ? " (OFF)" : "（总开关已关）"} ${mpGlobalDrawerOpen ? "▴" : "▾"}</button>
        </div>
      </div>

      ${renderGlobalSettingsDrawer()}

      <div class="mp-split">
        <div class="mp-left-list">
          ${localList.length ? `<div class="mp-group-title">${isEn ? `Local Models (${localList.length})` : `本机可用模型（${localList.length}）`}</div>${localList.map(renderListItem).join("")}` : ""}
          ${
            builtinList.length
              ? `<details class="thought-fold" ${localList.length === 0 || effectiveFilter === "all" || Boolean(mpSearchQuery.trim()) ? "open" : ""} style="margin-top:6px">
                  <summary style="font-size:12px">${isEn ? `Reference Models (${builtinList.length})` : `更多内置参考模型（${builtinList.length}）`}</summary>
                  <div class="form-stack" style="margin-top:6px">${builtinList.map(renderListItem).join("")}</div>
                </details>`
              : ""
          }
          ${!localList.length && !builtinList.length ? `<div class="muted-note" style="padding:8px">${isEn ? "No matching models." : "没有找到符合条件的模型。"}</div>` : ""}
        </div>
        <div class="mp-detail-col">
          ${mpCompareMode ? renderCompareView() : renderDetailView(activeProf)}
        </div>
      </div>
    `;

    if (prevSearchFocused) {
      const sInp = $("#mp-search-inp", root);
      if (sInp) {
        sInp.focus();
        if (prevSelStart !== null && prevSelEnd !== null) {
          try {
            sInp.setSelectionRange(prevSelStart, prevSelEnd);
          } catch (_e) {}
        }
      }
    }
    const nextListEl = $(".mp-left-list", root);
    if (nextListEl && prevListScrollTop > 0) nextListEl.scrollTop = prevListScrollTop;
    if (scrollWrap && prevScrollTop > 0) scrollWrap.scrollTop = prevScrollTop;

    // Bind toolbar & global drawer events
    $("#mp-search-inp", root)?.addEventListener("input", (e) => {
      mpSearchQuery = e.target.value || "";
      renderModelProfilesStudio(false);
    });
    $$(".mp-pill-btn", root).forEach((b) => {
      b.addEventListener("click", () => {
        mpFilterMode = b.dataset.mpFilter || "all";
        renderModelProfilesStudio(false);
      });
    });
    $("#mp-skill-filter", root)?.addEventListener("change", (e) => {
      mpSkillFilter = e.target.value || "";
      renderModelProfilesStudio(false);
    });
    $("#mp-toggle-global-drawer", root)?.addEventListener("click", () => {
      mpGlobalDrawerOpen = !mpGlobalDrawerOpen;
      renderModelProfilesStudio(false);
    });
    $("#mp-toggle-compare", root)?.addEventListener("click", () => {
      mpCompareMode = !mpCompareMode;
      if (mpCompareMode && mpCompareKeys.length === 0) {
        mpCompareKeys = filtered.slice(0, 3).map((p) => p.profile_key);
      }
      renderModelProfilesStudio(false);
    });
    $("#mp-exit-compare", root)?.addEventListener("click", () => {
      mpCompareMode = false;
      renderModelProfilesStudio(false);
    });

    // Global settings controls (always wired regardless of activeProf or compare mode)
    $("#mp-global-enabled", root)?.addEventListener("change", async (e) => {
      const val = Boolean(e.target.checked);
      const r = await api("/api/settings", { method: "POST", body: { model_adaptation_enabled: val } });
      if (r.settings) STATE.settings = r.settings;
      await renderModelProfilesStudio(true);
      toast(val ? "已为全员启用模型注意事项" : "已全局关闭模型注意事项");
    });
    $("#mp-btn-sync-evals", root)?.addEventListener("click", async (e) => {
      await withInlineFeedback(e.currentTarget, { busyText: "更新中…", doneText: "✓ 已更新" }, async () => {
        const r = await api("/api/model-profiles/sync-evals", { method: "POST", body: {} });
        if (r.profiles) STATE.modelProfiles = r.profiles;
        if (r.settings) STATE.settings = r.settings;
        renderModelProfilesStudio(false);
        const s = r.sync_summary || {};
        toast(`已更新 ${s.updated_count || 0} 个模型的客观规格与参考评测`);
      });
    });
    $("#mp-btn-butler-review", root)?.addEventListener("click", async (e) => {
      await withInlineFeedback(e.currentTarget, { busyText: "评估中…", doneText: "✓ 评估完成" }, async () => {
        const r = await api("/api/model-profiles/butler-review", { method: "POST", body: {} });
        if (r.profiles) STATE.modelProfiles = r.profiles;
        if (r.settings) STATE.settings = r.settings;
        renderModelProfilesStudio(false);
        if (r.card_created) {
          toast("平台管家发现值得更新的条目，已在全局管家发起确认卡", 4500);
        } else {
          toast(r.summary || "管家已完成评估，当前无需改动", 3800);
        }
      });
    });
    $("#mp-btn-save-aa-key", root)?.addEventListener("click", async () => {
      const k = ($("#mp-aa-key-inp", root)?.value || "").trim();
      if (!k) {
        toast("请先输入 Artificial Analysis 密钥");
        return;
      }
      const r = await api("/api/settings", { method: "POST", body: { artificial_analysis_api_key: k } });
      if (r.settings) STATE.settings = r.settings;
      renderModelProfilesStudio(false);
      toast("已安全保存密钥（点立即更新生效）");
    });
    $("#mp-btn-clear-aa-key", root)?.addEventListener("click", async () => {
      const r = await api("/api/settings", { method: "POST", body: { artificial_analysis_api_key: "" } });
      if (r.settings) STATE.settings = r.settings;
      renderModelProfilesStudio(false);
      toast("已清除密钥");
    });
    $("#mp-auto-sync-evals", root)?.addEventListener("change", async (e) => {
      const r = await api("/api/settings", { method: "POST", body: { model_eval_auto_sync: Boolean(e.target.checked) } });
      if (r.settings) STATE.settings = r.settings;
      renderModelProfilesStudio(false);
    });
    $("#mp-auto-sync-days", root)?.addEventListener("change", async (e) => {
      const r = await api("/api/settings", { method: "POST", body: { model_eval_sync_days: Number(e.target.value) || 7 } });
      if (r.settings) STATE.settings = r.settings;
    });
    $("#mp-butler-review-on", root)?.addEventListener("change", async (e) => {
      const r = await api("/api/settings", { method: "POST", body: { butler_model_review_enabled: Boolean(e.target.checked) } });
      if (r.settings) STATE.settings = r.settings;
      renderModelProfilesStudio(false);
    });
    $("#mp-butler-review-days", root)?.addEventListener("change", async (e) => {
      const r = await api("/api/settings", { method: "POST", body: { butler_model_review_days: Number(e.target.value) || 7 } });
      if (r.settings) STATE.settings = r.settings;
    });

    // Bind list selection / compare checkboxes
    $$(".mp-list-item", root).forEach((row) => {
      row.addEventListener("click", (e) => {
        const key = row.dataset.mpKey || "";
        if (mpCompareMode) {
          const chk = row.querySelector(".mp-cmp-chk");
          if (e.target !== chk && chk) chk.checked = !chk.checked;
          if (chk && chk.checked) {
            if (!mpCompareKeys.includes(key)) {
              if (mpCompareKeys.length >= 4) {
                chk.checked = false;
                toast("最多同时并排对比 4 个模型");
                return;
              }
              mpCompareKeys.push(key);
            }
          } else {
            mpCompareKeys = mpCompareKeys.filter((x) => x !== key);
          }
          renderModelProfilesStudio(false);
          return;
        }
        if (selectedProfileKey !== key) {
          selectedProfileKey = key;
          mpSelectedPrefCat = "";
        }
        renderModelProfilesStudio(false);
      });
    });

    if (mpCompareMode || !activeProf) return;
    const encKey = encodeURIComponent(activeProf.profile_key);

    // Per-model enable & (debug) load mode
    $("#mp-model-enabled", root)?.addEventListener("change", async (e) => {
      const r = await api(`/api/model-profiles/${encKey}`, { method: "PUT", body: { enabled: Boolean(e.target.checked) } });
      if (r.profiles) STATE.modelProfiles = r.profiles;
      renderModelProfilesStudio(false);
      toast(e.target.checked ? "已开启本模型注意事项" : "已关闭本模型注意事项");
    });
    $("#mp-load-mode", root)?.addEventListener("change", async (e) => {
      const r = await api(`/api/model-profiles/${encKey}`, { method: "PUT", body: { load_mode: e.target.value } });
      if (r.profiles) STATE.modelProfiles = r.profiles;
      renderModelProfilesStudio(false);
      toast("已更新该模型的加载方式");
    });

    // Built-in Chinese checklist toggles (local DOM update to keep scroll & focus)
    $$(".mp-sec-toggle", root).forEach((cb) => {
      cb.addEventListener("change", async () => {
        const nextChecked = Boolean(cb.checked);
        const disabled = $$(".mp-sec-toggle", root)
          .filter((el) => !el.checked)
          .map((el) => el.dataset.secId);
        try {
          const r = await api(`/api/model-profiles/${encKey}`, { method: "PUT", body: { disabled_sections: disabled } });
          if (r.profiles) STATE.modelProfiles = r.profiles;
          const updatedProf = (STATE.modelProfiles || []).find((p) => p.profile_key === activeProf.profile_key) || activeProf;
          const tokenCountEl = $(".mp-debug-token-count", root);
          if (tokenCountEl && updatedProf) {
            tokenCountEl.textContent = isEn
              ? `~${updatedProf.full_file_word_count} words · ~${updatedProf.full_file_token_estimate} Tokens`
              : `约 ${updatedProf.full_file_word_count} 词 · 约 ${updatedProf.full_file_token_estimate} Tokens`;
          }
          const mdEditor = $("#mp-md-editor", root);
          if (mdEditor && updatedProf && typeof updatedProf.full_markdown === "string") {
            mdEditor.value = updatedProf.full_markdown;
          }
        } catch (err) {
          cb.checked = !nextChecked;
          toast((err && err.message) || "更新注意事项条目失败");
        }
      });
    });

    // Save plain-text additional reminder (without wiping built-in switches)
    $("#mp-btn-save-extra-note", root)?.addEventListener("click", async (e) => {
      const noteVal = ($("#mp-extra-note-inp", root)?.value || "").trim();
      await withInlineFeedback(e.currentTarget, { busyText: "保存中…", doneText: "✓ 已保存" }, async () => {
        const r = await api(`/api/model-profiles/${encKey}`, { method: "PUT", body: { user_extra_note: noteVal } });
        if (r.profiles) STATE.modelProfiles = r.profiles;
        renderModelProfilesStudio(false);
      });
    });

    // Task preference chips -> local DOM toggle & action bar update without losing scroll or focus
    const renderPrefActionSlot = (profObj) => {
      const slot = $(".mp-task-action-slot", root);
      if (!slot) return;
      const prefs = (profObj && profObj.task_preferences) || [];
      const activeTp = mpSelectedPrefCat ? prefs.find((tp) => tp.category === mpSelectedPrefCat) || null : null;
      $$(".mp-task-chip", root).forEach((btn) => {
        const cat = btn.dataset.cat || "";
        const tp = prefs.find((x) => x.category === cat);
        const isChosen = Boolean(activeTp && activeTp.category === cat);
        btn.classList.toggle("selected", isChosen);
        btn.classList.toggle("active", isChosen);
        btn.setAttribute("aria-pressed", isChosen ? "true" : "false");
        if (tp) {
          btn.classList.remove("lvl-high", "lvl-balanced", "lvl-low", "lvl-insufficient");
          if (tp.level) btn.classList.add(`lvl-${tp.level}`);
          const badge = $(".mp-pref-badge", btn);
          if (badge) {
            badge.className = `mp-pref-badge ${tp.level}`;
            badge.textContent = `${prefLevelLabel(tp.level, isEn)}${tp.manual_level ? " · *" : ""}`;
          }
        }
      });
      slot.innerHTML = renderTaskActionBarHtml(activeTp);
      wirePrefActionSlotEvents(profObj);
    };

    const wirePrefActionSlotEvents = (profObj) => {
      const slot = $(".mp-task-action-slot", root);
      if (!slot) return;
      $("#mp-close-pref-bar", slot)?.addEventListener("click", () => {
        mpSelectedPrefCat = "";
        renderPrefActionSlot(profObj);
      });
      $$(".mp-quick-fb", slot).forEach((btn) => {
        btn.addEventListener("click", async () => {
          const r = await api("/api/model-profiles/feedback", {
            method: "POST",
            body: {
              canonical_model_id: profObj.canonical_model_id || profObj.profile_key,
              task_category: btn.dataset.cat,
              signal_type: btn.dataset.sig,
              note: "在模型档案页手动记录偏好反馈",
            },
          });
          if (r.profiles) STATE.modelProfiles = r.profiles;
          const nextProf = (STATE.modelProfiles || []).find((p) => p.profile_key === profObj.profile_key) || profObj;
          renderPrefActionSlot(nextProf);
          toast("已记录偏好反馈");
        });
      });
      $$(".mp-manual-pref-sel", slot).forEach((sel) => {
        sel.addEventListener("change", async () => {
          const nextManual = {};
          (profObj.task_preferences || []).forEach((tp) => {
            if (tp.manual_level) nextManual[tp.category] = tp.manual_level;
          });
          const cat = sel.dataset.cat || "";
          if (sel.value) nextManual[cat] = sel.value;
          else delete nextManual[cat];
          const r = await api(`/api/model-profiles/${encKey}`, { method: "PUT", body: { manual_task_prefs: nextManual } });
          if (r.profiles) STATE.modelProfiles = r.profiles;
          const nextProf = (STATE.modelProfiles || []).find((p) => p.profile_key === profObj.profile_key) || profObj;
          renderPrefActionSlot(nextProf);
          toast("已更新分任务偏好");
        });
      });
    };

    $$(".mp-task-chip", root).forEach((chip) => {
      chip.addEventListener("click", () => {
        const cat = chip.dataset.cat || "";
        mpSelectedPrefCat = mpSelectedPrefCat === cat ? "" : cat;
        const latestProf = (STATE.modelProfiles || []).find((p) => p.profile_key === activeProf.profile_key) || activeProf;
        renderPrefActionSlot(latestProf);
      });
    });
    wirePrefActionSlotEvents(activeProf);

    // Debug mode: save edited full raw markdown
    $("#mp-btn-save-md", root)?.addEventListener("click", async (e) => {
      const mdVal = ($("#mp-md-editor", root)?.value || "").trim();
      await withInlineFeedback(e.currentTarget, { busyText: "保存中…", doneText: "✓ 已保存" }, async () => {
        const r = await api(`/api/model-profiles/${encKey}`, { method: "PUT", body: { custom_md: mdVal } });
        if (r.profiles) STATE.modelProfiles = r.profiles;
        renderModelProfilesStudio(false);
      });
    });

    // Debug mode: preview rendered outbound Layer 2 (native vs API)
    $("#mp-btn-preview", root)?.addEventListener("click", async () => {
      const pBox = $("#mp-preview-box", root);
      if (!pBox) return;
      if (!pBox.hidden) {
        pBox.hidden = true;
        return;
      }
      const r = await api(`/api/model-profiles/${encKey}`);
      const pn = r.preview_native || {};
      const pa = r.preview_api || {};
      pBox.hidden = false;
      pBox.innerHTML = `
        <div class="form-stack" style="font-size:12px">
          <div>
            <strong>${isEn ? "Native CLI Software Delivery:" : "本机命令行软件实际下发："}</strong>
            <span class="role-pill">${esc(pn.delivery_mode || "disabled")}</span>
            ${pn.projected_rel_path ? `<span class="muted-note"> · ${esc(pn.projected_rel_path)}</span>` : ""}
            <pre class="payload-raw-pre" style="margin-top:4px"><code>${esc(pn.prompt_text || "(已关闭或无内容)")}</code></pre>
          </div>
          <div>
            <strong>${isEn ? "API-Only / Pure Inference Delivery:" : "纯推理接口实际下发："}</strong>
            <span class="role-pill">${esc(pa.delivery_mode || "disabled")}</span>
            <pre class="payload-raw-pre" style="margin-top:4px"><code>${esc(pa.prompt_text || "(已关闭或无内容)")}</code></pre>
          </div>
        </div>
      `;
    });

    // Download .md file
    $("#mp-btn-download", root)?.addEventListener("click", async () => {
      const r = await api(`/api/model-profiles/${encKey}/download`);
      if (!r.ok) return;
      const blob = new Blob([r.markdown || ""], { type: "text/markdown;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = r.filename || `${activeProf.profile_key}-model-prompt.md`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      toast(`已下载 ${a.download}`);
    });

    // Import external .md / .txt file
    const impBox = $("#mp-import-box", root);
    $("#mp-btn-toggle-import", root)?.addEventListener("click", () => {
      if (impBox) impBox.hidden = !impBox.hidden;
    });
    $("#mp-btn-cancel-import", root)?.addEventListener("click", () => {
      if (impBox) impBox.hidden = true;
    });
    $("#mp-import-file", root)?.addEventListener("change", (e) => {
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = () => {
        const ta = $("#mp-import-text", root);
        if (ta) ta.value = String(reader.result || "");
      };
      reader.readAsText(file);
    });
    $("#mp-btn-do-import", root)?.addEventListener("click", async () => {
      const rawTxt = ($("#mp-import-text", root)?.value || "").trim();
      if (!rawTxt) {
        toast("请先选择文件或粘贴注意事项内容");
        return;
      }
      const mode = $("#mp-import-mode", root)?.value || "replace";
      const runCleaner = Boolean($("#mp-import-clean", root)?.checked);
      try {
        const r = await api(`/api/model-profiles/${encKey}/import`, {
          method: "POST",
          body: { raw_text: rawTxt, mode, run_cleaner: runCleaner },
        });
        if (!r.ok) {
          toast(r.error || "导入未通过安全检查", 4500);
          return;
        }
        if (r.profiles) STATE.modelProfiles = r.profiles;
        renderModelProfilesStudio(false);
        toast("已导入模型注意事项文件（下一轮调用生效）");
      } catch (err) {
        toast(err.message || "导入失败", 4500);
      }
    });

    // Undo / Reset to default
    $("#mp-btn-reset-prev", root)?.addEventListener("click", async () => {
      const r = await api(`/api/model-profiles/${encKey}/reset`, { method: "POST", body: { mode: "prev" } });
      if (r.profiles) STATE.modelProfiles = r.profiles;
      renderModelProfilesStudio(false);
      toast("已恢复到上一版");
    });
    $("#mp-btn-reset-default", root)?.addEventListener("click", async () => {
      const r = await api(`/api/model-profiles/${encKey}/reset`, { method: "POST", body: { mode: "builtin" } });
      if (r.profiles) STATE.modelProfiles = r.profiles;
      renderModelProfilesStudio(false);
      toast("已恢复默认注意事项");
    });
  }

  window.UniTableWorkbench = {
    bindStaticEvents,
    classifyPendingCard,
    getActiveDockedChoiceUid,
    withInlineFeedback,
    stopWechatQrPolling,
    renderPinnedNeedsMeBar,
    renderButlerNeedsMeAndChoice,
    renderGroupHeaderEnhancements,
    renderGroupPlanEnhancements,
    renderButlerEnhancements,
    renderAssetsTabs,
    renderToolsCenter,
    renderModelProfilesStudio,
    switchModelsSubtab,
    openModelProfileInSettings,
    renderMemberModelHint,
    enhanceMemberSettings,
    refreshChecklistCompatibility,
    readSelectedChecklists,
  };
})();
