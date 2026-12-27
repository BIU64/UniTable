"""Progressive Capability Toolkit, Declarative UI Widget Registry & 3-Level Outline Normalizer (S08-v0.1)."""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import stat
from typing import Any

from .asset_registry import BUILTIN_CHECKLISTS, render_checklist_markdown
from .prompt_library import get_effective_prompt, has_prompt_override

TOOLKIT_VERSION = "v3.0"

# ==============================================================================
# 1. Frontend Interactive UI Tools Catalog (`S11-v1.0` #51 & `S15-v0.1`, Open to ALL Roles)
# ==============================================================================

UI_WIDGET_SPECS: list[dict[str, Any]] = [
    {
        "id": "choice_card",
        "category": "frontend_ui",
        "file": "ui/choice-card.md",
        "title": "Single / multi-choice decision card",
        "title_zh": "单选 / 多选卡片",
        "summary": "Render clickable single- or multi-select options with optional pros, cons, and a free-text supplement.",
        "capability_zh": "在对话页渲染 2~5 个可点选的单选或多选选项（可附推荐标记与自定义补充输入），用户点选后直接把结果回传对话。",
        "capability_en": "Render 2–5 clickable single- or multi-select options (with optional recommendation and free-text note) and route the user's pick straight back to chat.",
        "applicability_zh": "适用性参考（非强制）：只要你想让用户快速点选而不必手打长字，任何话题都可按需使用——例如方案取舍、筛选调研重点、挑文章风格、缩小模糊问题范围、勾选日程或旅行偏好。",
        "applicability_en": "Advisory (not mandatory): Use in any domain whenever clickable options save typing—design trade-offs, research topics, writing tone, narrowing ambiguities, or travel/planning picks.",
        "examples_zh": ["方向或风格挑选", "多选关注重点", "缩小模糊问题范围", "备选清单择一"],
        "examples_en": ["Pick direction or style", "Multi-select priorities", "Narrow ambiguous requests", "Choose from shortlist"],
        "hard_constraints_zh": "无外部副作用，全体角色可用；选项至少 2 项且字段值使用平实日常中文。",
        "hard_constraints_en": "Zero external side effects; available to all roles; provide concrete option labels in plain user-facing language.",
        "roles": ["owner", "pm", "worker", "butler"],
        "doc": """# Frontend UI Tool: Single / Multi-Choice Card (`choice_card`)

- **Category**: Frontend Interactive UI Tool (zero external side effects; available to all roles).
- **Capability**: Render 2-5 clickable single- or multi-select options with optional summaries, pros/cons, recommendation highlight, and a free-text supplement box; the user's pick is routed directly back into the conversation.
- **Applicability (advisory, not a hard restriction)**: Use whenever letting the user click instead of typing improves clarity—coding approaches, writing styles, research focus areas, narrowing ambiguous questions, travel/event options, or prioritizing next actions.
- **Hard boundaries**: Keep `type` and JSON keys in exact camelCase; write user-facing strings (`title`, `prompt`, `label`, `summary`, `pros`, `cons`) in plain everyday Chinese.
- **Fields**:
  - `type` (required): `"choice_card"`
  - `title` (required): short card title
  - `prompt` (optional): one-line context sentence
  - `multi` (optional): `false` for single choice (default), `true` for multi-select
  - `options` (required): array of `{id, label, summary, pros?, cons?, recommended?}`
  - `allowOther` (optional): show a free-text supplement input (default `true`)

## Minimal Example
```unitable-ui
{"type":"choice_card","title":"选择接下来优先推进的方向","prompt":"请选择本轮最希望先完成的一项：","multi":false,"options":[{"id":"A","label":"先输出简明对比摘要","summary":"10 分钟内看清核心差异与结论","pros":"见效快、便于先定大方向","cons":"暂不含逐条原始细节","recommended":true},{"id":"B","label":"先整理完整原始资料清单","summary":"逐项核对出处后再统一归纳","pros":"底层依据扎实","cons":"耗时较长"}]}
```
""",
    },
    {
        "id": "form_card",
        "category": "frontend_ui",
        "file": "ui/form-card.md",
        "title": "Structured input & parameter card",
        "title_zh": "结构化表单确认卡",
        "summary": "Collect or confirm prefilled text, select, checkbox, or textarea fields in one compact card.",
        "capability_zh": "在页面内展示一组已填好默认值或待填写的输入框、下拉选择、开关和多行备注，用户微调后一键提交。",
        "capability_en": "Display compact text, select, checkbox, and textarea fields (prefilled or blank) for one-click review, adjustment, and submission.",
        "applicability_zh": "适用性参考（非强制）：任何需要一次性确认或收集多个结构化信息的时候都能用——例如任务参数、文档篇幅与受众、预算与时间范围、导出配置或筛选条件，不限于开工前。",
        "applicability_en": "Advisory (not mandatory): Use at any point in a conversation to collect or confirm structured inputs—task settings, audience/length, dates/budgets, export options, or filters.",
        "examples_zh": ["收集多字段条件", "默认值微调确认", "文档或导出参数", "日程与预算设定"],
        "examples_en": ["Collect structured inputs", "Adjust prefilled defaults", "Document or export params", "Dates & budget inputs"],
        "hard_constraints_zh": "无外部副作用，全体角色可用；`fields` 至少含 1 项有效字段。",
        "hard_constraints_en": "Zero external side effects; available to all roles; include at least one valid field entry.",
        "roles": ["owner", "pm", "worker", "butler"],
        "doc": """# Frontend UI Tool: Structured Input & Parameter Card (`form_card`)

- **Category**: Frontend Interactive UI Tool (zero external side effects; available to all roles).
- **Capability**: Render compact text, select, checkbox, or textarea fields (blank or prefilled with sensible defaults) so the user can tweak and submit structured inputs in one click.
- **Applicability (advisory, not a hard restriction)**: Use whenever gathering or confirming multiple structured parameters—whether starting a task, collecting writing/research constraints (audience, tone, budget, dates), tweaking build/export settings, or narrowing filters mid-discussion.
- **Hard boundaries**: Keep `type` and JSON keys in exact camelCase; write `title`, `summary`, `confirmLabel`, and field `label` text in plain everyday Chinese.
- **Fields**:
  - `type` (required): `"form_card"`
  - `title` (required): short card title
  - `summary` (optional): brief explanation
  - `confirmLabel` (optional): primary button text (default `"确认并继续"`)
  - `fields` (required): array of `{key, label, kind ("text"|"select"|"checkbox"|"textarea"), value, options? (for "select"), placeholder?}`

## Minimal Example
```unitable-ui
{"type":"form_card","title":"确认本次整理范围与输出格式","summary":"已按常见习惯填好默认值，可直接确认或微调：","fields":[{"key":"format","label":"输出格式","kind":"select","value":"markdown","options":["markdown","html","csv"]},{"key":"audience","label":"面向读者","kind":"text","value":"内部产品与研发同事"},{"key":"include_sources","label":"附上原始出处链接","kind":"checkbox","value":true}]}
```
""",
    },
    {
        "id": "checklist_card",
        "category": "frontend_ui",
        "file": "ui/checklist-card.md",
        "title": "Selectable checklist card",
        "title_zh": "可勾选清单卡",
        "summary": "Let the user tick or untick individual items from any list before proceeding.",
        "capability_zh": "把多条独立候选项列成可逐项勾选或取消的清单（可附每项简要说明），用户勾完一键回传。",
        "capability_en": "Present independent checkable items with optional details so the user can pick exactly which items to include or execute.",
        "applicability_zh": "适用性参考（非强制）：任何需要逐条筛选留存或分批执行的场景都适合——例如筛选报告章节、勾选要调研的问题、核对出行或发布清单、勾选需要顺手修掉的问题项。",
        "applicability_en": "Advisory (not mandatory): Use for any multi-item selection—report sections, research sub-questions, packing/release checklists, or optional fixes to apply.",
        "examples_zh": ["勾选大纲或章节", "筛选待查子问题", "核对发布或准备清单", "挑选可选优化项"],
        "examples_en": ["Pick outline sections", "Filter research topics", "Prep or release checklist", "Select optional fixes"],
        "hard_constraints_zh": "无外部副作用，全体角色可用；涉及代码或文件修改项时建议标明位置便于核对。",
        "hard_constraints_en": "Zero external side effects; available to all roles; cite locations when listing concrete file/code items.",
        "roles": ["owner", "pm", "worker", "butler"],
        "doc": """# Frontend UI Tool: Selectable Checklist Card (`checklist_card`)

- **Category**: Frontend Interactive UI Tool (zero external side effects; available to all roles).
- **Capability**: Render a checkable list of independent items (with optional per-item details and default checked state) so the user can include or skip items individually in one click.
- **Applicability (advisory, not a hard restriction)**: Use for any multi-item inclusion/exclusion task—picking outline sections, choosing research sub-questions, confirming prep/release checklists, selecting optional code/doc refinements, or batching follow-up items.
- **Hard boundaries**: Keep `type` and JSON keys in exact camelCase; write user-facing text in plain everyday Chinese (when listing concrete code/file changes, include exact file paths and lines in `detail`).
- **Fields**:
  - `type` (required): `"checklist_card"`
  - `title` (required): checklist title
  - `summary` (optional): brief note
  - `items` (required): array of `{id, label, detail?, checked? (default true)}`

## Minimal Example
```unitable-ui
{"type":"checklist_card","title":"请勾选本次报告需要包含的模块","summary":"已按常见需求默认勾选前两项，可按需增删：","items":[{"id":"c1","label":"核心结论与对比摘要","detail":"控制在一页内方便快速浏览","checked":true},{"id":"c2","label":"风险与常见反例清单","detail":"列出容易踩坑的前提条件","checked":true},{"id":"c3","label":"原始数据明细附表","detail":"仅需深度复核时勾选","checked":false}]}
```
""",
    },
    {
        "id": "matrix_card",
        "category": "frontend_ui",
        "file": "ui/matrix-card.md",
        "title": "Multi-column comparison table",
        "title_zh": "多维对比表",
        "summary": "Compare 2-4 options side by side across shared dimensions with a direct pick button.",
        "capability_zh": "把 2~4 个候选对象按相同维度并排铺开对比，在表底提供一键选定按钮并附推荐理由与主要代价。",
        "capability_en": "Compare 2–4 candidates side by side across shared dimensions with a one-click selection footer and clear trade-off notes.",
        "applicability_zh": "适用性参考（非强制）：任何需要横向比较多个候选项的场景都能用——例如对比产品或工具、比供应商报价、比旅行路线、比写作结构，或并排对比多位成员的独立方案。",
        "applicability_en": "Advisory (not mandatory): Use for any side-by-side comparison—products, vendors, itineraries, writing structures, or competing technical proposals.",
        "examples_zh": ["产品或工具横评", "路线与报价对比", "多套结构对比", "成员独立方案比选"],
        "examples_en": ["Compare tools/products", "Quotes & itineraries", "Draft structure trade-offs", "Compare member proposals"],
        "hard_constraints_zh": "无外部副作用，全体角色可用；呈现真实取舍与代价，不强行抹平差异。",
        "hard_constraints_en": "Zero external side effects; available to all roles; surface real trade-offs instead of hiding downsides.",
        "roles": ["owner", "pm", "worker", "butler"],
        "doc": """# Frontend UI Tool: Multi-Column Comparison Table (`matrix_card`)

- **Category**: Frontend Interactive UI Tool (zero external side effects; available to all roles).
- **Capability**: Lay out 2-4 candidates side by side across shared comparison dimensions, with an optional recommendation rationale and one-click pick buttons.
- **Applicability (advisory, not a hard restriction)**: Use whenever side-by-side structured comparison beats paragraphs of prose—comparing tools, products, vendors, travel routes, article outlines, or technical designs.
- **Hard boundaries**: Keep `type` and JSON keys in exact camelCase; surface genuine trade-offs and downsides honestly instead of blurring them into a fake compromise; write user-facing values in plain everyday Chinese.
- **Fields**:
  - `type` (required): `"matrix_card"`
  - `title` (required): comparison table title
  - `columns` (required): array of `{id, label, author?, recommended?}`
  - `rows` (required): array of `{dimension, values: {<columnId>: "<comparison text>"}}`
  - `reason` (optional): concise rationale for the recommended column, including its main trade-off

## Minimal Example
```unitable-ui
{"type":"matrix_card","title":"两种整理方式对比","columns":[{"id":"sqlite","label":"本地数据库存储","recommended":true},{"id":"json","label":"纯文本文件存储","recommended":false}],"rows":[{"dimension":"多人并发安全性","values":{"sqlite":"原生事务防写坏","json":"多进程同时写易覆盖"}},{"dimension":"直接查看便利度","values":{"sqlite":"需通过界面查看","json":"任意编辑器可直接打开"}},{"dimension":"主要代价","values":{"sqlite":"改结构需补兼容逻辑","json":"记录变多后整文件读写变慢"}}],"reason":"本地数据库零额外依赖且并发更稳，代价是结构调整时需做好旧库兼容"}
```
""",
    },
    {
        "id": "rating_card",
        "category": "frontend_ui",
        "file": "ui/rating-card.md",
        "title": "Scale rating & quick note bar",
        "title_zh": "刻度打分与简评条",
        "summary": "Collect a 1-5 or 1-10 numeric rating plus an optional short remark.",
        "capability_zh": "在页面内呈现 1~5 分或 1~10 分点选刻度条与一句话备注框，快速回收用户的满意程度或倾向强弱。",
        "capability_en": "Render a 1–5 or 1–10 clickable rating scale with an optional short comment box to capture quick satisfaction or priority intensity.",
        "applicability_zh": "适用性参考（非强制）：任何需要快速了解“满意程度、重要程度或认可强弱”的时候都可以用——例如评价初稿手感、确认某条约束有多严格、阶段交付回访或体验打分。",
        "applicability_en": "Advisory (not mandatory): Use whenever quick numeric feedback helps—rating a draft, gauging constraint strictness, milestone check-ins, or preference calibration.",
        "examples_zh": ["初稿满意程度反馈", "需求重要度刻度", "阶段结果打分", "偏好贴合度评价"],
        "examples_en": ["Draft satisfaction", "Priority intensity", "Milestone check-in", "Preference fit score"],
        "hard_constraints_zh": "无外部副作用，全体角色可用；`maxScore` 支持 5 或 10。",
        "hard_constraints_en": "Zero external side effects; available to all roles; `maxScore` supports 5 or 10.",
        "roles": ["owner", "pm", "worker", "butler"],
        "doc": """# Frontend UI Tool: Scale Rating & Quick Note Bar (`rating_card`)

- **Category**: Frontend Interactive UI Tool (zero external side effects; available to all roles).
- **Capability**: Render a compact 1-5 or 1-10 clickable scale with endpoint labels and an optional one-line comment field.
- **Applicability (advisory, not a hard restriction)**: Use whenever a quick numeric gauge helps calibrate direction—evaluating a draft, rating how strict a constraint is, checking milestone quality, or collecting quick preference feedback.
- **Hard boundaries**: Keep `type` and JSON keys in exact camelCase; write `question`, `lowLabel`, and `highLabel` in plain everyday Chinese.
- **Fields**:
  - `type` (required): `"rating_card"`
  - `question` (required): concise question prompt
  - `maxScore` (optional): `5` (default) or `10`
  - `lowLabel` / `highLabel` (optional): endpoint labels

## Minimal Example
```unitable-ui
{"type":"rating_card","question":"这一版结构清晰度是否符合你的预期？","maxScore":5,"lowLabel":"还需大改","highLabel":"可直接定稿"}
```
""",
    },
    {
        "id": "sandbox_preview",
        "category": "frontend_ui",
        "file": "ui/sandbox-preview.md",
        "title": "Sandboxed inline HTML/SVG preview",
        "title_zh": "内嵌交互预览小画布",
        "summary": "Safely render any self-contained HTML/SVG visual, diagram, layout sample, or mini interactive demo inline.",
        "capability_zh": "在聊天流内嵌隔离预览窗展示静态或轻量交互 HTML/SVG 内容，并支持一键展开到右侧宽屏查看。",
        "capability_en": "Safely render self-contained HTML or SVG visuals inside a sandboxed inline pane with one-click expansion to the right viewer.",
        "applicability_zh": "适用性参考（非强制）：任何“看图比看字直观”的内容都适用——例如流程图、结构示意图、时间线、数据图、页面或邮件排版小样、配色板、轻量计算器小工具。",
        "applicability_en": "Advisory (not mandatory): Use whenever visual display beats text—flowcharts, architecture diagrams, timelines, charts, layout/email mockups, swatches, or mini calculators.",
        "examples_zh": ["流程图与结构图", "界面与邮件排版小样", "轻量数据图表与时间线", "配色与交互示例"],
        "examples_en": ["Flowcharts & diagrams", "UI & email mockups", "Charts & timelines", "Color swatches & mini demos"],
        "hard_constraints_zh": "运行在隔离沙箱内，禁止引用外网脚本；需提供工作区相对路径或独立 HTML/SVG 片段。",
        "hard_constraints_en": "Runs in a sandboxed iframe; never reference external network scripts; supply either workspace `relPath` or self-contained `html`.",
        "roles": ["owner", "pm", "worker", "butler"],
        "doc": """# Frontend UI Tool: Sandboxed Inline Preview Canvas (`sandbox_preview`)

- **Category**: Frontend Interactive UI Tool (zero external side effects; available to all roles).
- **Capability**: Safely render a local workspace `.html`/`.svg` file or a concise self-contained HTML/SVG snippet inline in chat, with one-click expansion into the right panel.
- **Applicability (advisory, not a hard restriction)**: Use whenever a visual or interactive sketch explains things faster than prose—diagrams, flowcharts, timelines, lightweight charts, page/poster/email mockups, color palettes, or interactive calculators.
- **Hard boundaries**: Never reference external network scripts or remote assets; provide either `relPath` (inside the workspace) or self-contained `html`; write user-facing labels in plain everyday Chinese.
- **Fields**:
  - `type` (required): `"sandbox_preview"`
  - `title` (required): preview title
  - `summary` (optional): one-line description
  - `relPath` (recommended): relative path to an existing `.html` or `.svg` file inside the workspace (e.g., `"preview/demo.html"`)
  - `html` (alternative): concise self-contained HTML/SVG snippet when no file is written (do not reference external network scripts)

## Minimal Example
```unitable-ui
{"type":"sandbox_preview","title":"流程与进度示意预览","summary":"支持在右侧栏展开全高查看","html":"<div style='padding:16px;display:flex;justify-content:space-between;align-items:center;border:1px solid #d1d5db;border-radius:8px'><strong>当前进度 2/3</strong><span>支持展开查看完整排布</span></div>"}
```
""",
    },
]

# ==============================================================================
# 2. Platform Collaboration & Knowledge Tools (`S11-v1.0` #52 & `S15-v0.1`)
# ==============================================================================

COLLAB_TOOL_SPECS: list[dict[str, Any]] = [
    {
        "id": "read_messages",
        "category": "platform_collab",
        "file": "tools/read-messages.md",
        "title": "Read group messages by `#no` or search history",
        "title_zh": "按编号抽读消息与搜索历史",
        "summary": "Fetch exact message ranges (`unitable-tool read-messages 12-16`) or search chat & session archives on demand.",
        "capability_zh": "按 `#编号` 范围精准读取群聊原文，或在聊天记录与老会话档案中按关键词检索，不必把整份长记录塞进上下文。",
        "capability_en": "Fetch exact message ranges by `#no` or search chat logs and archived sessions by keyword without loading full history.",
        "applicability_zh": "适用性参考（非强制）：查证早先说过的话、复核用户原话、回看上一阶段排查结论或跨轮回溯细节时按需调用。",
        "applicability_en": "Advisory (not mandatory): Use whenever checking earlier details, verifying verbatim user statements, or tracing prior phase notes.",
        "hard_constraints_zh": "全体角色可用（只读成员也可通过安全白名单执行 `unitable-tool`）；只读当前工作区内的记录文件。",
        "hard_constraints_en": "Available to all roles (including read-only members via the safe allowlist); strictly read-only within the current workspace.",
        "roles": ["owner", "pm", "worker"],
        "doc": """# Platform Tool: Read Messages by Number & Search History (`read-messages` / `search-history`)

- **Category**: Platform Collaboration & Knowledge Tool (read-only; available to all roles).
- **Capability**: Pull exact `#msgNo` ranges or keyword matches from group logs and archived sessions instead of loading full chat history into context.
- **Applicability (advisory, not a hard restriction)**: Use whenever you need earlier context, exact user quotes, or prior findings across long discussions.
- **Hard boundaries**: Read-only within the current workspace `.unitable/` directory (`read`-only members may run `unitable-tool` via the platform safe allowlist).
- **CLI usage**:
  - Read one message: `python3 .unitable/toolkit/bin/unitable-tool read-messages 12`
  - Read a range: `python3 .unitable/toolkit/bin/unitable-tool read-messages 12-16`
  - Search chat logs & archived sessions: `python3 .unitable/toolkit/bin/unitable-tool search-history <keyword>`
- **File fallback (when shell commands are unavailable)**: Open `.unitable/群聊记录-*.md` directly and locate the `## #12` heading block.
""",
    },
    {
        "id": "dispatch_step",
        "category": "platform_collab",
        "file": "tools/dispatch-brief.md",
        "title": "Dispatch a self-contained task brief",
        "title_zh": "派发自包含任务简报",
        "summary": "Assign concrete work to a member with background, clear boundaries, acceptance criteria, and verbatim quotes.",
        "capability_zh": "向指定成员下达带背景、工作范围、验收条件与逐字原话引用的结构化任务简报。",
        "capability_en": "Send a structured, self-contained assignment brief with context, scope boundaries, acceptance criteria, and verbatim quotes.",
        "applicability_zh": "适用性参考（非强制）：拆解并行子任务、交接给擅长专项的成员、或给独立会话中的成员交代清晰要求时使用，适合代码、调研、写作与核查等各类事项。",
        "applicability_en": "Advisory (not mandatory): Use when delegating coding, research, writing, or review tasks to any member running in an isolated session.",
        "hard_constraints_zh": "仅群主与项目经理可用；调度模式为「手动」时不自动派发；`quotes[].text` 必须与原消息逐字一致供底层核验。",
        "hard_constraints_en": "Owner/PM only; never auto-dispatch in `manual` mode; `quotes[].text` must match `#msgNo` verbatim for substring verification.",
        "roles": ["owner", "pm"],
        "doc": """# Platform Tool: Dispatch a Self-Contained Task Brief (`dispatch_step`)

- **Category**: Platform Collaboration & Knowledge Tool (Owner & Project Manager).
- **Capability**: Send a structured assignment brief to a target member running in an isolated session so they have complete context without hidden chat history.
- **Applicability (advisory, not a hard restriction)**: Use for delegating any concrete deliverable—research, drafting, analysis, review, or code edits—whenever handing off work cleanly saves back-and-forth.
- **Hard boundaries**:
  - Restricted to Owner and Project Manager; do not auto-dispatch when dispatch mode is `"manual"`.
  - Include four concrete elements: background/materials, clear scope & do-not-touch boundaries, verifiable acceptance criteria, and required return evidence.
  - Copy every `quotes[].text` word-for-word from `#msgNo` in its original language (never paraphrase or translate), as the platform verifies exact substrings.
  - Write `task`, `criteria`, and `notes` in plain everyday Chinese.
  - Running workers are protected from unmentioned interruptions: dispatching to a currently busy worker queues safely behind its active turn unless the user explicitly asked to stop/redirect it (`"interruptRunning": true`, Owner only) or you emit `stop_member` first.

## Example
```unitable-action
{"type":"dispatch_step","targetMember":"codex-1","stepIndex":0,"brief":{"task":{"summary":"整理并发写锁边界与修复补丁","items":[{"title":"定位竞态入口","children":["核查同时写入同一配置文件的路径"]},{"title":"补齐回归校验","children":["确保重复写入不覆盖已确认字段"]}]},"criteria":["说明涉及改动文件与原因","跑通对应检查命令返回码为 0","汇报修改位置与核查结果"],"notes":"仅改动目标模块，不碰无关前端样式文件","quotes":[{"msgNo":1,"speaker":"我","text":"保持纯原生实现"}],"materials":["unitable/policy.py"]}}
```

## Stop a Specific Running Member on User Request (`stop_member` · Owner only)
```unitable-action
{"type":"stop_member","targetMember":"codex-1","reason":"按你的要求先停下旧方向，准备改走新方案"}
```
""",
    },
    {
        "id": "plan_and_board",
        "category": "platform_collab",
        "file": "tools/plan-and-board.md",
        "title": "Update plan, refresh progress board, propose steps",
        "title_zh": "更新规划进度、进展看板与提议步骤",
        "summary": "Mark steps `done` with real `evidenceMsgNo`, refresh `pm_board`, or propose a new plan step.",
        "capability_zh": "更新右侧任务规划状态与共识、刷新项目进展看板，或向协作组提议插入新的执行步骤。",
        "capability_en": "Update plan step statuses and consensus, refresh the right-side progress board, or propose adding a new step.",
        "applicability_zh": "适用性参考（非强制）：推进多步计划、阶段性向用户同步进展与卡点、或发现遗漏环节需要补充步骤时按需调用。",
        "applicability_en": "Advisory (not mandatory): Use when tracking multi-step work, summarizing active blockers, or proposing newly discovered steps.",
        "hard_constraints_zh": "改步骤与刷看板仅群主/项目经理可用；标记完成（`done`）必须附带真实非报错交付依据的 `evidenceMsgNo`。",
        "hard_constraints_en": "Updating steps/board is Owner/PM only; marking `done` requires a real, non-error `evidenceMsgNo` containing concrete proof.",
        "roles": ["owner", "pm", "worker"],
        "doc": """# Platform Tool: Plan Progress, Board & Step Proposals (`update_plan` / `pm_board` / `propose_plan_step`)

- **Category**: Platform Collaboration & Knowledge Tool.
- **Capability**: Update confirmed plan statuses and group consensus, refresh the right-side progress board, or propose inserting a new plan step.
- **Applicability (advisory, not a hard restriction)**: Use whenever keeping shared progress visible or adjusting a multi-step plan helps the user track work clearly.
- **Hard boundaries**:
  - `update_plan` and `pm_board` are Owner / PM only; `propose_plan_step` is available to all roles when suggesting a step.
  - Evidence gate: marking `status: "done"` requires a real, non-error `evidenceMsgNo` with concrete evidence—never mark `done` on an unsupported verbal claim.
  - Write all user-facing text in plain everyday Chinese.

## 1. Update Plan Step (`update_plan` · Owner / PM only)
```unitable-action
{"type":"update_plan","stepIndex":0,"status":"done","evidenceMsgNo":6,"consensusAdd":"可选：新增一条本组已确认共识"}
```

## 2. Refresh Right-Side Progress Board (`pm_board` · Owner / PM only)
```unitable-action
{"type":"pm_board","goalProgress":"已完成 1/3 步（依据 #6）","stepSummary":"codex-1 已提交初稿并附核查输出，待另一位只读成员复核","risks":"暂无偏题风险","needsUser":"暂无"}
```

## 3. Propose Adding a Plan Step (`propose_plan_step` · All roles)
```unitable-action
{"type":"propose_plan_step","title":"补充边界场景回归核验（tests/test_lock.py）","afterStepIndex":-1,"owner":"codex-1","recommendedModel":"","criteria":"核验 20 次并发请求仅成功 1 次且检查命令返回码为 0","reason":"交付前核对关键边界，不改动业务源码"}
```

## 4. Shared 3-Level Plan & Unassigned Backlog (`plan_upsert_items` / `plan_adjust` / `plan_backlog_add` / `plan_backlog_promote` / `plan_reprioritize`)
- **Plan entry gate**: Skip planning for quick Q&A or single-step minor fixes; use the shared plan for multi-step, multi-agent, core-logic, or long-running tasks (max 3 levels: L1 Theme -> L2 Deliverable Task [default] -> L3 Critical Detail [optional]).
- **Two-track planning**: Owner/PM frames critical/high tasks and periodically tags importance (`critical`/`high`/`normal`/`low`); Workers self-plan assigned normal/low tasks (L2-L3) or add L3 key details with priority order (`sortOrder`).
- **Controlled adjustment**: If an executing member discovers factors that impact results, emit `plan_adjust` with a clear `reason`: minor execution tweaks apply immediately and notify the Owner via a collapsed `plan_card`; major structural edits (L1/L2 title, criteria, importance, assignee) create a confirmation card for Owner/user review.
- **Unassigned Backlog Pool**: Put deferred user ideas or non-blocking improvements into the unassigned pool via `plan_backlog_add`; Owner promotes ready items via `plan_backlog_promote`.
```unitable-action
{"type":"plan_upsert_items","summary":"拆分账号额度监测核心任务","items":[{"title":"账号额度与恢复监测","depth":1,"importance":"critical","children":[{"title":"接入官方额度拉取","importance":"critical","assignee":"后端开发","sortOrder":0,"criteria":"跑通 Codex/Antigravity/API 解析单测"}]}]}
```
```unitable-action
{"type":"plan_adjust","itemId":"pl-xxxxxxxx","patch":{"status":"blocked","blockerReason":"上游接口需要额外分页处理"},"reason":"联调发现分页上限导致数据不全，需补充处理"}
```
```unitable-action
{"type":"plan_backlog_add","title":"后续支持导出每周计划复盘报告","importance":"low","description":"用户随口提到的后续增强项，当前不阻塞主线"}
```
```unitable-action
{"type":"plan_backlog_promote","itemId":"pl-xxxxxxxx","parentId":"pl-theme01","assignee":"前端开发","importance":"normal"}
```
```unitable-action
{"type":"plan_reprioritize","updates":[{"itemId":"pl-xxxxxxxx","importance":"critical","sortOrder":0}],"reason":"临近交付，将核心边界校验提至首位"}
```
""",
    },
    {
        "id": "team_roster",
        "category": "platform_collab",
        "file": "tools/team-roster.md",
        "title": "Adjust members, switch models, record preferences",
        "title_zh": "调整成员阵容、切换模型与记录偏好",
        "summary": "Propose adding a member, switch software/model when needed, or note recurring cross-project user habits.",
        "capability_zh": "提议向当前协作组增加新成员、按需切换成员软件/模型/推理档位，或向全局管家投递跨项目长期偏好观察。",
        "capability_en": "Propose adding a member, adjust a member's software/model/effort, or record durable cross-project user preference observations.",
        "applicability_zh": "适用性参考（非强制）：现有成员覆盖不了专项需求、需要不同模型视角互补或故障切换、或观察到用户明确表达的长期习惯时按需使用。",
        "applicability_en": "Advisory (not mandatory): Use when a distinct skill/model perspective is needed, on failover/user request, or when a recurring user habit emerges.",
        "hard_constraints_zh": "仅群主可用（底层代码拦截越权）；不可通过切换模型偷偷提升成员权限；自定义命令行不可分配受保护的只读核对角色。",
        "hard_constraints_en": "Owner only (Layer-1 enforced); `update_member` cannot elevate permissions; never assign `unrestricted_cli` to protected read-only verification.",
        "roles": ["owner"],
        "doc": """# Platform Tool: Team Roster & Preference Observations (Owner Only)

- **Category**: Platform Collaboration & Knowledge Tool (Owner only).
- **Capability**: Propose adding a new group member, switch an existing member's software/model/effort, or log durable user preference observations.
- **Applicability (advisory, not a hard restriction)**: Use when extra perspective/parallelism is genuinely helpful, when switching models on user request or failover, or when the user reveals a recurring cross-project habit.
- **Hard boundaries**:
  - Role lock: restricted to group `owner` (Layer-1 blocks calls from other roles).
  - Never elevate `perm` via `update_member`; never assign `unrestricted_cli` to a protected read-only verifier; check whether attaching a Skill (`attach_checklists`) solves the need before adding a member.
  - Write `memberName` (concise unique 2–8 char no-space role nickname like `UIUX分析`/`前端开发`/`代码核查`), `roleTitle` (6–16 char main duty), `rolePrompt`, `reason`, and `text` in plain everyday Chinese with zero pompous titles.

## 1. Propose Adding a Member (`propose_add_member`)
```unitable-action
{"type":"propose_add_member","memberName":"后端开发","swId":"codex","model":"gpt-5.4","effort":"low","perm":"write","roleKind":"worker","workspaceMode":"shared","roleTitle":"实现核心接口与自测","rolePrompt":"按任务简报在指定范围内完成最小清晰修改，跑通验证并汇报结果，全程用平实中文","reason":"当前群内尚无具备改文件权限的执行成员"}
```

## 2. Switch Existing Member's Software / Model / Effort (`update_member`)
```unitable-action
{"type":"update_member","targetMember":"codex-1","swId":"codex","model":"gpt-5.4","effort":"medium"}
```

## 3. Record a User Preference Observation (`pref_observation`)
```unitable-action
{"type":"pref_observation","text":"倾向不引入额外第三方重型依赖，优先使用标准库实现"}
```
""",
    },
    {
        "id": "isolated_comparison",
        "category": "platform_collab",
        "file": "tools/isolated-comparison.md",
        "title": "Independent parallel drafting & disagreement card",
        "title_zh": "多方独立对比与分歧卡片",
        "summary": "Run 2-3 controlled members in isolated read-only rounds so they cannot anchor on each other, then compare.",
        "capability_zh": "同时让 2~3 位成员在互不可见草稿的隔离状态下独立输出观点或方案，收齐后放开对比并可发分歧拍板卡。",
        "capability_en": "Run 2–3 controlled members concurrently in isolated read-only rounds without seeing peer drafts, then surface real trade-offs.",
        "applicability_zh": "适用性参考（非强制）：不只用于技术分歧——同样适合防互相带偏的头脑风暴、独立核查同一份材料真伪、多角度方案创意或红蓝双方找漏洞。",
        "applicability_en": "Advisory (not mandatory): Not limited to code trade-offs—also effective for unbiased brainstorming, independent fact-checking, multi-angle critique, or red/blue team review.",
        "hard_constraints_zh": "仅群主可用；参与成员在底层强制只读且草稿互不可见；不受权限限制的自定义命令行自动被拒绝参与。",
        "hard_constraints_en": "Owner only; Layer-1 enforces read-only mode and blocks peer draft reads; `unrestricted_cli` tools are rejected automatically.",
        "roles": ["owner"],
        "doc": """# Platform Tool: Independent Parallel Comparison & Disagreement Card (`run_isolated_comparison` / `disagree_card`)

- **Category**: Platform Collaboration & Knowledge Tool (Owner only).
- **Capability**: Dispatch 2-3 controlled members concurrently in isolated read-only sessions so they produce independent outputs without anchoring on each other, with graceful degradation if one times out.
- **Applicability (advisory, not a hard restriction)**: Use whenever independent perspectives add value—comparing competing designs, unbiased brainstorming, parallel fact-checking of a document, multi-angle content critique, or red-team/blue-team risk reviews.
- **Hard boundaries**:
  - Owner only; participants run under Layer-1 forced `read` permission with isolated `.unitable/blind_drafts/` protection (`unrestricted_cli` is automatically rejected).
  - Instruct participants in `promptBrief` to output their complete structured response directly in chat reply text (not to a disk file).
  - Never blur real trade-offs into a fake compromise; write user-facing fields in plain everyday Chinese.

## 1. Launch Independent Comparison (`run_isolated_comparison`)
```unitable-action
{"type":"run_isolated_comparison","title":"多视角独立分析对比","promptBrief":"请先核实当前已有材料，再围绕主目标在回复正文中独立输出：1. 核心观点或做法；2. 优点与成立前提；3. 主要代价与最容易忽略的反例","memberNames":["codex-1","deeps-1"],"timeoutSec":180}
```

## 2. Surface Unresolved Disagreements (`disagree_card`)
```unitable-action
{"type":"disagree_card","title":"两套方案存在核心取舍，请决定","options":[{"id":"A","label":"轻量快速路径","summary":"改动最小、当天可见效","pros":"实施快、无额外依赖","cons":"后续扩展空间较窄"},{"id":"B","label":"通用抽象路径","summary":"前期多搭一层统一接口","pros":"后续接入新模块更省力","cons":"首轮投入与调试较多"}],"recommendedId":"B","reason":"后续还有多个同类型模块接入，前期统一接口可避免反复返工"}
```
""",
    },
    {
        "id": "followup_check",
        "category": "platform_collab",
        "file": "tools/followup-check.md",
        "title": "Schedule & resolve timed follow-ups / checks",
        "title_zh": "定时跟进、回查与到期收尾",
        "summary": "Register a timed check or reminder (`>=30s`, finite attempts) instead of blocking a turn, and close each wakeup.",
        "capability_zh": "在后台登记一个带时间间隔、次数上限与可选零消耗探针的定时跟进任务，到点自动唤醒对应成员检查并回报。",
        "capability_en": "Register a timed follow-up or periodic check with optional zero-token local probes, freeing the current turn until wakeup.",
        "applicability_zh": "适用性参考（非强制）：不只用于盯脚本和端口——同样适合等待外部回复或审批结果、定时复盘提醒、跟踪长耗时构建/导出，或周期核查外部状态变化。",
        "applicability_en": "Advisory (not mandatory): Not limited to scripts/ports—also fits waiting on external replies, scheduled check-ins, long exports/builds, or periodic status monitoring.",
        "hard_constraints_zh": "全体角色可用；间隔至少 30 秒且次数上限 1~48；禁止用终端 `sleep` 占着会话；只读成员不能配 `readonly_cmd`；每次唤醒必须调用 `resolve_followup` 收尾。",
        "hard_constraints_en": "All roles; `intervalSec >= 30`, `maxAttempts` 1..48, never shell-sleep; `read`-only members cannot use `readonly_cmd`; every wakeup must emit `resolve_followup`.",
        "roles": ["owner", "pm", "worker"],
        "doc": """# Platform Tool: Timed Follow-Up & Wakeup Resolution (`schedule_followup` / `resolve_followup`)

- **Category**: Platform Collaboration & Knowledge Tool (all roles).
- **Capability**: Register a background timed check or reminder (optionally paired with a zero-token local probe) and end your turn cleanly so the session is freed until wakeup.
- **Applicability (advisory, not a hard restriction)**: Use whenever waiting or checking back later helps—long-running builds/exports, waiting for an external reply (such as WeChat/email), scheduled periodic check-ins, monitoring a local service port, or checking when a target file appears.
- **Hard boundaries**:
  - `intervalSec >= 30`, finite `maxAttempts` (`1` to `48`), clear `title`, and concrete `expectedAction`. Never block a session with shell `sleep`.
  - Valid `probe.kind`: `"none"`, `"file_exists"` (`path`), `"tcp_port"` (`host`, `port`, `wake_on`: `"down"`|`"up"`), or `"readonly_cmd"` (`cmd`, disallowed for `read`-only members).
  - Every wakeup must close with `resolve_followup` (`action`: `"defer"` when healthy with attempts left—never on final attempt `attempt >= maxAttempts`; `"complete"` with concrete evidence; or `"alert_user"` with exact status/root cause).
  - Write `title`, `expectedAction`, and `summary` in plain everyday Chinese.

## 1. Register Follow-Up (`schedule_followup`)
```unitable-action
{"type":"schedule_followup","title":"回查长耗时构建结果与状态","intervalSec":60,"maxAttempts":6,"expectedAction":"确认完成则汇报结果并结案；若出现失败或超时则写明原因并提醒用户","probe":{"kind":"none"}}
```

## 2. Close Current Wakeup (`resolve_followup`)
```unitable-action
{"type":"resolve_followup","followupId":"fup-xxxx","action":"complete","summary":"核查确认任务已正常完成并产出了预期结果，已结案"}
```
""",
    },
    {
        "id": "session_and_assets",
        "category": "platform_collab",
        "file": "tools/session-and-assets.md",
        "title": "Session handoff, Skills, temp roles, deliverables",
        "title_zh": "会话交接、挂载 Skills、临时成员与成果声明",
        "summary": "Trigger fresh session handoffs, attach Skills, create read-only temp roles, declare deliverables, or save reusable Skills.",
        "capability_zh": "主动触发成员亲手写转交说明换开干净新会话、给成员挂载 Skills、创建本组只读临时成员、声明成果可信状态，或提议沉淀好用 Skill。",
        "capability_en": "Trigger clean session handoffs, attach reusable Skills, spawn read-only temp roles, declare deliverable trust status, or propose saving reusable Skills.",
        "applicability_zh": "适用性参考（非强制）：跨阶段清空试错干扰、给成员补充专项检查步骤、需要冷门领域临时视角、或向用户清晰呈现交付物核验状态时按需使用。",
        "applicability_en": "Advisory (not mandatory): Use across phase boundaries, when attaching specialized Skills, for niche read-only roles, or to surface clear deliverable verification states.",
        "hard_constraints_zh": "建临时成员/挂 Skills/提议入库仅群主可用；`handoff_fresh_session` 允许所有成员按自身上下文长度主动为自己切换新会话（指定其他成员仅群主可用）；临时成员底层锁死只读；成果声明中原作者最高只能标 `self_checked`，`verified` 仅限非作者独立核对后标记。",
        "hard_constraints_en": "Owner only for attach/temp/save and rolling over other members; ANY role may emit `handoff_fresh_session` for itself when context nears its model window; temp roles are Layer-1 read-only locked; original authors cap at `self_checked` (`verified` requires an independent non-author verifier).",
        "roles": ["owner", "pm", "worker"],
        "doc": """# Platform Tool: Session Handoff, Skills, Temp Roles & Deliverables

- **Category**: Platform Collaboration & Knowledge Tool (per-action role gates).
- **Capability**: Cleanly hand off long sessions to fresh context, attach reusable Skills, create group-scoped read-only temp roles, declare deliverables with trust status, or propose saving proven Skills.
- **Applicability (advisory, not a hard restriction)**: Use whenever your own conversation context is getting close to your model's limit or cluttered across phases, or when augmenting a member with a Skill, bringing in a niche temporary reviewer, or tracking deliverables clearly for the user.
- **Hard boundaries**:
  - `handoff_fresh_session` is open to **all roles for self-rollover** (omit `targetMember` or set it to your own name, and preferably include `handoffNote` so the platform switches immediately without an extra turn); rolling over *another* member requires Group Owner.
  - `attach_checklists`, `create_temp_member`, and `propose_save_asset` are Owner only (`declare_deliverables` is open to all roles).
  - `api_only` members can only attach `text_only` Skills; `create_temp_member` cannot use `unrestricted_cli` and is Layer-1 locked to `read` permission.
  - `declare_deliverables`: authors cap at `"self_checked"`—only an independent non-author reviewer may mark `"verified"` after checking real outputs.
  - Write all user-facing values in plain everyday Chinese with zero pompous titles.

## 1. Trigger Clean Session Handoff (`handoff_fresh_session` · Self for All Roles / Any Member for Owner)
```unitable-action
{"type":"handoff_fresh_session","reason":"当前对话上下文已较长且本阶段已完成，准备切换干净新对话","handoffNote":"1. 核心目标与最新要求：... 2. 已完成并核验：... 3. 关键文件位置：... 4. 已排除方案：... 5. 下一步先做：..."}
```
(Group Owner may also pass `"targetMember":"成员名"` to roll over another member.)

## 2. Attach Skills to a Member (`attach_checklists` · Owner)
```unitable-action
{"type":"attach_checklists","targetMember":"codex-1","checklistIds":["chk-cross-file-refactor"]}
```

## 3. Create Read-Only Temporary Member (`create_temp_member` · Owner)
```unitable-action
{"type":"create_temp_member","memberName":"文案核查","swId":"deepseek","roleTitle":"只读核查文案表述与合规风险","rolePrompt":"只读逐条核查文案表述与合规风险，列出具体位置与修改建议，无实证不猜测，用平实中文汇报","checklistIds":["chk-multi-option-compare"]}
```

## 4. Declare Deliverables & Trust Status (`declare_deliverables` · All roles)
```unitable-action
{"type":"declare_deliverables","items":[{"title":"方案对比文档","relPath":"docs/proposal.md","trustStatus":"self_checked","note":"已完成初稿与自查，待另一位只读成员复核"}]}
```

## 5. Propose Saving a Proven Skill (`propose_save_asset` · Owner)
```unitable-action
{"type":"propose_save_asset","title":"跨时区时间格式核对清单","steps":["核对接口返回时间是否统一带时区偏移","核对前端展示与本地时区换算是否一致"],"antiExamples":["不要混用无时区字符串与本地时间戳"]}
```
""",
    },
]

# ==============================================================================
# 2.5 External Software & Service Tools (`S15-v0.1` · Risk-Gated, Group-Authorized)
# ==============================================================================

EXTERNAL_TOOL_SPECS: list[dict[str, Any]] = [
    {
        "id": "wechat_openclaw",
        "category": "external_app",
        "file": "tools/external-wechat.md",
        "title": "WeChat (OpenClaw official channel)",
        "title_zh": "微信（OpenClaw 官方通道）",
        "summary": "Read recent authorized WeChat inbox messages (`unitable-tool ext-inbox`) or send WeChat text/file/image messages (`wechat_send_message`, approval-gated).",
        "capability_zh": "通过微信官方 OpenClaw 扫码通道接收并响应外部微信消息，同时供已授权的全局管家或协作组 Agent 读取近期微信收件箱、向本人推送文字进展或本地文件/图片附件，或起草微信回复。",
        "capability_en": "Receive and respond to WeChat messages via the official OpenClaw QR channel, and let authorized Agents read recent inbox summaries or send/draft WeChat text, files, and images.",
        "applicability_zh": "适用性参考（非强制）：离开电脑时推送长任务完成/卡点提醒、把协作组产出的报告文档或图片直接发到手机微信、在手机微信里远程派活或回复编号审批、或把外部微信来信汇总整理并起草回复时按需使用。",
        "applicability_en": "Advisory (not mandatory): Use for mobile progress alerts, sending deliverable reports/files/images to WeChat, remote dispatch/approval from WeChat, or summarizing and drafting replies to external WeChat messages.",
        "hard_constraints_zh": "仅对明确授权的全局管家或协作组开放；凭证隔离存放在本机受保护文件内不暴露给 Agent；单群成员仅可发本组目录内文件，全局管家可附带 `sourceGroup` 只读发送协作组目录内文件（严禁跨目录或发送内部凭据/草稿文件）；陌生联系人来信自动拦截至待批准列表；发给非免确认对象的消息一律先弹确认卡经用户核对后才发出。",
        "hard_constraints_en": "Only exposed to explicitly authorized scopes; credentials stay isolated on host and never enter prompts; group members may only send files within their own workspace, while Global Butler may pass `sourceGroup` to send files from a registered group workspace (internal `.unitable/` and secret files are always blocked); unknown senders require manual approval; non-whitelisted sends require user confirmation.",
        "status_stage": "phase1_live",
        "doc": """# External Software Tool: WeChat via OpenClaw Official Channel (`wechat_openclaw`)

- **Category**: External Software Tool (real external side effects; strictly scoped to authorized groups/Butler).
- **Capability**:
  1. **Read recent WeChat inbox (read-only)**: Run `python3 .unitable/toolkit/bin/unitable-tool ext-inbox [limit] [keyword]` to inspect sanitized recent messages received via the bound WeChat channel.
  2. **Send or draft a WeChat text, file, or image message (`wechat_send_message`)**: Send a text notice and/or local file/image attachment (`.md`, `.pdf`, `.docx`, `.xlsx`, `.png`, `.jpg`, etc., up to 50 MB) to the bound owner (`target: "owner"`) or propose sending to an approved WeChat contact (`target: "<sender_id>"`).
- **Applicability (advisory, not a hard restriction)**: Use whenever checking recent incoming WeChat messages, sending a concise completion/blocker alert or deliverable report file to the user's phone, or drafting a response to an external message helps the collaboration.
- **Hard boundaries**:
  - Only available when the user has bound WeChat AND authorized this group (or Global Butler) in Settings -> Tools -> External Software Tools.
  - At least one of `text` or `filePath` must be provided.
  - File boundary: single-group roles may only send files inside their own workspace; Global Butler may send files from any registered collaboration group by specifying `sourceGroup` (group ID or exact name) and `filePath` (relative path inside that group, verified via `group-files`). Internal `.unitable/` folders, blind drafts, databases, and secret files are always blocked.
  - Sending to `"owner"` executes directly only when the user enabled direct owner notices; otherwise, and for all other contacts, the platform intercepts the call and shows an interactive confirmation card so the user can edit or cancel before anything leaves the machine.
  - The WeChat official protocol requires a cached conversation `context_token` from the recipient's recent message; if none exists yet, the platform reports that clearly without retrying in a loop.
  - Write `text` and `reason` in plain everyday Chinese.

## 1. Read Recent WeChat Inbox (`unitable-tool ext-inbox`)
- `python3 .unitable/toolkit/bin/unitable-tool ext-inbox 10`
- `python3 .unitable/toolkit/bin/unitable-tool ext-inbox 10 <keyword>`

## 2. Send / Propose a WeChat Message or File (`wechat_send_message`)
- Text message:
```unitable-action
{"type":"wechat_send_message","target":"owner","text":"协作组已完成本轮核查，共有 1 处待确认改动，请回来查看。","reason":"向用户手机同步关键进展"}
```
- Global Butler sending a collaboration group's report file (first check exact path via `unitable-tool group-files <groupId>`):
```unitable-action
{"type":"wechat_send_message","target":"owner","sourceGroup":"grp-7ac91949","filePath":"南京雨花石收藏现状调研报告.md","text":"这是协作组整理好的雨花石调研报告原文件，请查收。","reason":"按用户要求将协作组报告文件发送到微信"}
```
- Single-group member sending a file from its own workspace (`sourceGroup` omitted):
```unitable-action
{"type":"wechat_send_message","target":"owner","filePath":"reports/summary.pdf","text":"最新整理好的摘要 PDF 已发到你微信。","reason":"发送本组交付文件"}
```

## 3. Bind, Rebind, Disconnect or Test WeChat in Global Butler Chat (`butler_wechat_card`, Global Butler Only)
When the user asks Global Butler to bind, rebind, switch WeChat accounts, disconnect credentials, or troubleshoot WeChat notifications, **do NOT say you cannot help**—emit the inline `butler_wechat_card` so the user can scan the QR code, disconnect old credentials, or send a test notice right inside Global Butler chat:
```unitable-action
{"type":"butler_wechat_card","title":"微信（OpenClaw 官方通道）绑定与换绑","subtitle":"可直接在下方重新扫码换绑、先断开旧凭证或发送测试消息。","showNotificationsJump":true}
```
""",
    },
    {
        "id": "google_flow",
        "category": "external_app",
        "file": "tools/external-web-tool.md",
        "title": "Google Flow Web Studio (External Web Tool)",
        "title_zh": "Google Flow 网页创作工具",
        "summary": "Submit video/scene generation tasks (`external_web_tool_run`, shows a live job card & monitors progress asynchronously) and check active jobs (`ext_jobs`).",
        "capability_zh": "作为外部网页创作工具调用（不是群成员）：群主整理提示词后提交给浏览器中的 Google Flow，群聊立即展示「外部任务卡」并转入后台异步监视，成品自动拉回本协作组目录并唤醒群主汇报。",
        "capability_en": "Invoked as an external web studio (not a chat member): Group Owner submits a prompt to Google Flow in Chrome, an interactive live job card appears in chat while background polling tracks progress, retrieves outputs, and wakes the owner on completion.",
        "applicability_zh": "适用性参考（非强制）：需要根据群里讨论好的分镜、脚本或视觉描述生成预览视频/画面素材，并自动收回到当前项目目录时使用。",
        "applicability_en": "Advisory: Use to generate preview videos or visual scenes from discussed storyboards/prompts and automatically save deliverables into the group workspace.",
        "hard_constraints_zh": "仅对明确授权的协作组开放；默认先弹确认卡供用户微调提示词再提交（可在设置开启免确认）；提交后不阻塞群聊，如遇登录或人机验证自动暂停并提醒用户在 Chrome 中手动处理。",
        "hard_constraints_en": "Restricted to explicitly authorized groups; defaults to a pre-submit confirmation card; never blocks chat while generating; pauses cleanly on auth or verification walls for manual user handling.",
        "status_stage": "phase1_live",
        "doc": """# External Web Tools (`external_web_tool_run` / `external_web_tool_cancel` / `ext_jobs`)

- **Category**: External Web Tool (runs asynchronously in the user's connected Chrome tab; NOT a conversational group member).
- **Important Workflow Rule**:
  1. Whenever a task requires an external web tool (such as `google_flow`), **always invoke it via `external_web_tool_run`** so UniTable renders an interactive **External Job Card** (`external_job_card`) in the chat and monitors progress in the background.
  2. Do **NOT** tell the user you are waiting in a loop, and do **NOT** try to `@mention` an external web tool as a group member. After emitting `external_web_tool_run`, briefly tell the user what you submitted and let the platform card track progress. Once the external web tool finishes (or hits a blocker/error), UniTable will automatically retrieve the generated files and wake you up to report the outcome.
  3. To check the current status or retrieved files of this group's external web jobs on demand, call `ext_jobs` (or run `python3 .unitable/toolkit/bin/unitable-tool ext-jobs`).
- **Hard boundaries**:
  - Only available when the tool is enabled AND authorized for this group in Settings -> Tools -> External Software Tools.
  - Required fields for `external_web_tool_run`: `toolId`, `title`, `prompt`. Optional: `referenceFile` (relative path inside workspace), `reason`.
  - If the tool has pre-submit confirmation enabled (default), UniTable will show an editable confirmation card first so the user can tweak the prompt before submission.
  - Write `title`, `reason`, and user-facing explanations in plain everyday Chinese (`prompt` may be Chinese or English depending on what yields better results in the target web tool).

## 1. Submit an External Web Tool Task (`external_web_tool_run`)
```unitable-action
{"type":"external_web_tool_run","toolId":"google_flow","title":"生成开场 5 秒海边日落镜头","prompt":"A cinematic 5-second wide shot of golden sunset waves hitting a quiet rocky coast, warm natural light, smooth slow dolly-in.","reason":"按本组定稿分镜生成首段预览视频素材"}
```

## 2. Check Current External Web Jobs (`ext_jobs`)
- MCP / Gateway tool: `ext_jobs`
- CLI: `python3 .unitable/toolkit/bin/unitable-tool ext-jobs`

## 3. Cancel an Active External Web Job (`external_web_tool_cancel`)
```unitable-action
{"type":"external_web_tool_cancel","jobId":"ejob-xxxxxxxx","reason":"用户决定改用新版分镜脚本，取消旧任务监视"}
```
""",
    },
]

EXTERNAL_TOOLS_ROADMAP: list[dict[str, Any]] = [
    {
        "id": "telegram_bot",
        "category": "external_app",
        "title_zh": "Telegram（双向通道与远程审批）",
        "title_en": "Telegram (Bidirectional Channel & Remote Approval)",
        "stage_zh": "计划于第三期接入",
        "stage_en": "Planned for Phase 3",
        "capability_zh": "复用一期外部软件安全底座与双向路由引擎，支持 Agent 发送进度/文件提醒、读取授权频道摘要，以及手机 Telegram 反向派活与按钮审批。",
        "capability_en": "Reuses the Phase-1 external gateway and bidirectional router for outbound notices, authorized channel reads, mobile dispatch, and remote approval.",
        "applicability_zh": "适用性参考（非强制）：跨设备提醒、外出远程审批、群组/频道消息汇总与同步。",
        "applicability_en": "Advisory: Cross-device alerts, remote mobile approvals, and authorized channel digests.",
        "hard_constraints_zh": "默认关闭；须单独绑定 Bot Token 并配置白名单，非白名单外发强制预览确认。",
        "hard_constraints_en": "Off by default; isolated Bot Token and chat allowlist; non-whitelisted outbound sends require confirmation.",
    },
    {
        "id": "external_mcp",
        "category": "external_app",
        "title_zh": "通用外部 MCP 服务与自定义 Webhook",
        "title_en": "External MCP Servers & Custom Webhooks",
        "stage_zh": "计划于第三期接入",
        "stage_en": "Planned for Phase 3",
        "capability_zh": "统一挂载本地或远程标准 MCP 服务（Notion、GitHub、Linear、日历、邮件、数据库等）及自定义 Webhook，一次配置后按授权供UniTable内全部 AI 成员安全共用。",
        "capability_en": "Connect local or remote MCP servers (Notion, GitHub, Linear, Calendar, Mail, DBs) and webhooks once, sharing them safely across all authorized Agents.",
        "applicability_zh": "适用性参考（非强制）：读取外部文档/工单、同步归档结果、联动个人笔记或团队系统。",
        "applicability_en": "Advisory: Read external docs/issues, archive outputs, or connect personal notes and team systems.",
        "hard_constraints_zh": "按工具动作自动标定只读/草稿/外发风险档位，按协作组显式授权，密钥隔离存储。",
        "hard_constraints_en": "Per-action read/draft/mutate risk tiers, explicit per-group authorization, and isolated credential storage.",
    },
]

CARDS_INDEX_DOC: list[dict[str, Any]] = [
    {
        "id": "choice_card",
        "category": "frontend_ui",
        "title": "单选 / 多选卡片（全员可用）",
        "title_en": "Single / Multi-Choice Card (All Roles)",
        "summary": "在页面内渲染 2~5 个可点选选项（支持推荐标记与补充输入），用户点选后直接回传对话。",
        "summary_en": "Render 2–5 clickable single- or multi-select options with recommendation highlight and free-text note.",
        "applicability": "适用性参考（非强制）：只要点选比打字省事即可选用，如方向取舍、筛选调研重点、挑文章风格、缩小模糊问题或日常计划选择。",
        "applicability_en": "Advisory (not mandatory): Use whenever clicking beats typing—trade-offs, research topics, writing tone, narrowing ambiguities, or daily planning.",
        "hard_constraints": "无外部副作用，全体角色默认可用。",
        "hard_constraints_en": "Zero external side effects; open to all roles by default.",
        "scenarios": ["方向或风格挑选", "多选关注重点", "缩小模糊问题范围", "备选清单择一"],
    },
    {
        "id": "form_card",
        "category": "frontend_ui",
        "title": "结构化表单确认卡（全员可用）",
        "title_en": "Structured Input & Parameter Card (All Roles)",
        "summary": "用紧凑的输入框、下拉选择、开关和备注栏一次性收集或微调多个参数，确认后自动收拢为摘要。",
        "summary_en": "Collect or confirm multiple text, select, checkbox, and textarea fields in one compact card.",
        "applicability": "适用性参考（非强制）：适合收集或确认任意多字段条件——如目标受众、篇幅格式、日期预算、导出选项或任务配置，不限于开工前。",
        "applicability_en": "Advisory (not mandatory): Fits any multi-field input or default review—audience, format, dates/budgets, export options, or task settings.",
        "hard_constraints": "无外部副作用，全体角色默认可用。",
        "hard_constraints_en": "Zero external side effects; open to all roles by default.",
        "scenarios": ["收集多字段条件", "默认值微调确认", "文档或导出参数", "日程与预算设定"],
    },
    {
        "id": "checklist_card",
        "category": "frontend_ui",
        "title": "可勾选清单卡（全员可用）",
        "title_en": "Selectable Checklist Card (All Roles)",
        "summary": "把多条独立候选项列成逐条可勾选或取消的清单，方便用户精准保留需要的条目。",
        "summary_en": "Present independent checkable items so the user can include or skip items individually.",
        "applicability": "适用性参考（非强制）：适合大纲章节筛选、待查子问题挑选、出行或发布核对单、以及审查修复项勾选等任意多条目筛查场景。",
        "applicability_en": "Advisory (not mandatory): Fits outline sections, research sub-questions, prep/release checklists, or optional fixes.",
        "hard_constraints": "无外部副作用，全体角色默认可用。",
        "hard_constraints_en": "Zero external side effects; open to all roles by default.",
        "scenarios": ["勾选大纲或章节", "筛选待查子问题", "核对准备或发布清单", "挑选可选优化项"],
    },
    {
        "id": "matrix_card",
        "category": "frontend_ui",
        "title": "多维对比表（全员可用）",
        "title_en": "Multi-Column Comparison Table (All Roles)",
        "summary": "把 2~4 个候选对象按相同维度并排对比，清晰标出优缺点与代价，表底支持一键选定。",
        "summary_en": "Compare 2–4 candidates side by side across shared dimensions with a one-click selection footer.",
        "applicability": "适用性参考（非强制）：适合产品/工具横评、路线或报价对比、不同文章结构对比，以及多位成员独立方案比选。",
        "applicability_en": "Advisory (not mandatory): Fits product/tool evaluations, quotes/routes, draft structures, or competing member proposals.",
        "hard_constraints": "无外部副作用，全体角色默认可用；须如实呈现真实取舍与代价。",
        "hard_constraints_en": "Zero external side effects; open to all roles; surface real trade-offs honestly.",
        "scenarios": ["产品或工具横评", "路线与报价对比", "多套结构对比", "成员独立方案比选"],
    },
    {
        "id": "rating_card",
        "category": "frontend_ui",
        "title": "刻度打分与简评条（全员可用）",
        "title_en": "Scale Rating & Quick Note Bar (All Roles)",
        "summary": "提供 1~5 分或 1~10 分快捷点选刻度与一句话备注，快速回收满意程度或重要程度。",
        "summary_en": "Collect a quick 1–5 or 1–10 score plus a one-line remark.",
        "applicability": "适用性参考（非强制）：适合评价初稿效果、确认某条约束有多严格、阶段体验回访或偏好贴合度反馈。",
        "applicability_en": "Advisory (not mandatory): Fits draft satisfaction, constraint strictness, milestone check-ins, or preference calibration.",
        "hard_constraints": "无外部副作用，全体角色默认可用。",
        "hard_constraints_en": "Zero external side effects; open to all roles by default.",
        "scenarios": ["初稿满意程度反馈", "需求重要度刻度", "阶段结果打分", "偏好贴合度评价"],
    },
    {
        "id": "notice_bar",
        "category": "frontend_ui",
        "title": "状态小结与可撤回通知条",
        "title_en": "Status Summary & Undoable Notice Bar",
        "summary": "分普通、重要、警告三级，用于在聊天流中紧凑呈现阶段小结、关键提醒或可撤回动作留痕。",
        "summary_en": "Compact info/important/warn banners for phase summaries, alerts, or undoable action notices.",
        "applicability": "适用性参考（非强制）：适合需要一眼看清关键状态但无需打断用户填写卡片的提示场景。",
        "applicability_en": "Advisory (not mandatory): Fits clear status callouts that do not require an interactive form response.",
        "hard_constraints": "无外部副作用，仅用于状态提示与留痕。",
        "hard_constraints_en": "Zero external side effects; display and audit trail only.",
        "scenarios": ["阶段状态小结", "关键提醒与告警", "自动操作留痕与撤回"],
    },
    {
        "id": "sandbox_preview",
        "category": "frontend_ui",
        "title": "内嵌交互预览小画布（全员可用）",
        "title_en": "Sandboxed Inline Preview Canvas (All Roles)",
        "summary": "在隔离小窗内直接展示 HTML/SVG 图表、示意图或交互小样，支持一键展开到右侧栏查看。",
        "summary_en": "Safely render self-contained HTML/SVG visuals or mini demos inline with right-pane expansion.",
        "applicability": "适用性参考（非强制）：任何看图比看字更直观的内容都能用，如流程图、时间线、数据图、页面/邮件排版小样或轻量交互示例。",
        "applicability_en": "Advisory (not mandatory): Fits flowcharts, timelines, lightweight charts, UI/email mockups, or interactive visual samples.",
        "hard_constraints": "运行在隔离沙箱内，禁止加载外网脚本。",
        "hard_constraints_en": "Runs in a sandboxed iframe; external network scripts are prohibited.",
        "scenarios": ["流程图与结构图", "界面与邮件排版小样", "轻量数据图表与时间线", "配色与交互示例"],
    },
]

# ==============================================================================
# 2.8 Phase-2 Frontend Interactive UI Tools & Platform Tools (`S15-v0.2`)
# ==============================================================================

PHASE2_UI_WIDGET_SPECS: list[dict[str, Any]] = [
    {
        "id": "action_confirm_card",
        "category": "frontend_ui",
        "file": "ui/action-confirm-card.md",
        "title": "Action preview & editable confirmation card",
        "title_zh": "操作确认与内容微调预览卡（全员可用）",
        "summary": "Preview an outbound message, external action, or batch change with inline editable fields before execution.",
        "capability_zh": "在执行对外发送、外部软件写操作或批量改动前，展示目标对象、动作摘要、风险级别与可直接改字的预览表单，支持确认执行、仅存草稿或取消。",
        "capability_en": "Preview target app, recipient, risk tier, and editable payload fields before executing an external send or batch operation.",
        "applicability_zh": "适用性参考（非强制）：对外发微信/邮件/工单前把关改字、新建日程或提交变更前核对、或任何需要让用户“先看一眼改两句再点放行”的动作。",
        "applicability_en": "Advisory (not mandatory): Use before sending messages/emails, creating calendar events, submitting issues, or running any high-impact batch action.",
        "hard_constraints_zh": "无外部副作用，全体角色默认可用；须如实标明影响对象与风险级别。",
        "hard_constraints_en": "Zero direct side effects; available to all roles; state the real target and risk tier honestly.",
        "roles": ["owner", "pm", "worker", "butler"],
        "doc": """# Frontend UI Tool: Action Preview & Editable Confirmation Card (`action_confirm_card`)

- **Category**: Frontend Interactive UI Tool (zero direct side effects; available to all roles).
- **Capability**: Render a structured pre-flight confirmation card showing target app/system, recipient or impact scope, risk level (`draft` | `external_send` | `destructive`), and inline editable fields/message body so the user can tweak text right inside the card before approving or cancelling.
- **Applicability (advisory, not a hard restriction)**: Use whenever letting the user inspect and tweak a concrete action payload before execution improves trust—outbound messages/emails, external tickets, calendar invites, batch file renames, or publication steps.
- **Hard boundaries**: Keep `type` and JSON keys in exact camelCase; clearly state the target and risk level; write user-facing values in plain everyday Chinese.
- **Fields**:
  - `type` (required): `"action_confirm_card"`
  - `title` (required): concise action title
  - `targetApp` (optional): e.g. `"微信"` / `"邮件"` / `"批量文件改动"`
  - `recipient` (optional): recipient or target scope
  - `actionSummary` (optional): one-line description of what will happen
  - `riskLevel` (optional): `"draft"` | `"external_send"` | `"destructive"` (default `"external_send"`)
  - `bodyText` (optional): main editable message/body text
  - `editableFields` (optional): array of `{key, label, kind ("text"|"textarea"|"select"), value, options?}`
  - `allowDraftSave` (optional): show a secondary `"仅保存草稿"` button (default `false`)

## Minimal Example
```unitable-ui
{"type":"action_confirm_card","title":"发送本周项目进展同步","targetApp":"邮件 / 微信","recipient":"项目同步群","actionSummary":"确认后将按下方正文同步本周已完成项与下周计划","riskLevel":"external_send","bodyText":"各位好，本周已完成接口改造与回归核验，下周进入联调阶段。","allowDraftSave":true}
```
""",
    },
    {
        "id": "diff_review_card",
        "category": "frontend_ui",
        "file": "ui/diff-review-card.md",
        "title": "Per-block diff review & annotation card",
        "title_zh": "局部改动逐块审阅卡（全员可用）",
        "summary": "Show multiple before/after blocks side by side so the user can accept, keep original, or comment on each block.",
        "capability_zh": "把多处独立改动拆为红绿对照区块，每块独立提供「接受 / 保留原样 / 写批注」操作，提交后将逐块决定完整回传。",
        "capability_en": "Display multiple before/after hunks with per-hunk Accept, Keep Original, and inline comment controls.",
        "applicability_zh": "适用性参考（非强制）：文章润色逐段审看、合同或需求条款修改、翻译校对、配置文件或代码局部改动逐块放行。",
        "applicability_en": "Advisory (not mandatory): Fits copyediting, spec/contract clause edits, translation proofing, or selective code/config hunk reviews.",
        "hard_constraints_zh": "无外部副作用，全体角色默认可用；至少包含 1 个有效改动块（`hunks`）。",
        "hard_constraints_en": "Zero external side effects; available to all roles; include at least one hunk entry.",
        "roles": ["owner", "pm", "worker", "butler"],
        "doc": """# Frontend UI Tool: Per-Block Diff Review & Annotation Card (`diff_review_card`)

- **Category**: Frontend Interactive UI Tool (zero external side effects; available to all roles).
- **Capability**: Present 1 or more before/after text/code hunks where the user can independently choose `Accept` or `Keep Original` and optionally attach a short comment to each hunk, then submit all decisions in one click.
- **Applicability (advisory, not a hard restriction)**: Use whenever selective block-by-block review saves the user from typing "keep paragraph 1, revert paragraph 2, shorten paragraph 3"—writing edits, contract clauses, translations, configuration tweaks, or code hunks.
- **Hard boundaries**: Keep `type` and JSON keys in exact camelCase; include accurate `before` and `after` strings; write headings and notes in plain everyday Chinese.
- **Fields**:
  - `type` (required): `"diff_review_card"`
  - `title` (required): review card title
  - `summary` (optional): brief overview
  - `sourceLabel` (optional): source file or document name
  - `hunks` (required): array of `{id, heading?, before, after, note?}`

## Minimal Example
```unitable-ui
{"type":"diff_review_card","title":"方案摘要 2 处表述润色审阅","sourceLabel":"docs/proposal.md","hunks":[{"id":"h1","heading":"第一段：开场目标","before":"本次系统将全面升级多端协作体验，显著提升办公效率。","after":"本次更新把常用工具集中到同一页面，减少来回切换。","note":"去掉空泛说法，改为具体变化"},{"id":"h2","heading":"第三段：验收标准","before":"确保页面切换体验非常流畅顺手。","after":"点击切换后 0.2 秒内完成显示，刷新页面状态不丢失。"}]}
```
""",
    },
    {
        "id": "resource_picker_card",
        "category": "frontend_ui",
        "file": "ui/resource-picker-card.md",
        "title": "File, folder & material picker card",
        "title_zh": "文件、目录与资料拾取卡（全员可用）",
        "summary": "Let the user pick workspace files/folders, filter candidate sources, or drop supplemental files in one card.",
        "capability_zh": "支持浏览勾选当前项目文件夹内的真实文件/目录、从候选资料列表中勾选采用项，或引导用户直接拖入补充文件并回传路径。",
        "capability_en": "Let the user select workspace files/folders, filter candidate research items, or upload supplemental files cleanly.",
        "applicability_zh": "适用性参考（非强制）：开工前框定参考文件与目录、多文档批量处理选目标、调研阶段筛选可信来源、或请用户补充拖入 PDF/表格/截图。",
        "applicability_en": "Advisory (not mandatory): Fits scoping reference files, picking batch targets, filtering research sources, or requesting supplemental uploads.",
        "hard_constraints_zh": "无外部副作用，全体角色默认可用；项目目录模式仅列出当前协作组工作区允许范围内的文件。",
        "hard_constraints_en": "Zero external side effects; workspace mode is strictly limited to files inside the current group's project folder.",
        "roles": ["owner", "pm", "worker", "butler"],
        "doc": """# Frontend UI Tool: File, Folder & Material Picker Card (`resource_picker_card`)

- **Category**: Frontend Interactive UI Tool (zero external side effects; available to all roles).
- **Capability**: Render an interactive picker card supporting three modes:
  - `"workspace_files"`: loads live searchable files from the current group workspace for checkbox selection;
  - `"candidate_list"`: lets the user tick which candidate files, links, or materials to include/exclude;
  - `"upload_request"`: lets the user drag/drop or pick supplemental local files right inside the card.
- **Applicability (advisory, not a hard restriction)**: Use whenever asking "which files should I read?", "which sources should we keep?", or "please attach the spreadsheet/PDF".
- **Hard boundaries**: Keep `type` and JSON keys in exact camelCase; write user-facing prompts in plain everyday Chinese.
- **Fields**:
  - `type` (required): `"resource_picker_card"`
  - `title` (required): card title
  - `prompt` (optional): concise instruction
  - `mode` (optional): `"workspace_files"` | `"candidate_list"` | `"upload_request"` (default `"workspace_files"`)
  - `multi` (optional): allow multiple picks (default `true`)
  - `filterHint` (optional): optional initial filter keyword or extension hint (e.g. `".md"`)
  - `items` (optional, required for `"candidate_list"`): array of `{id, label, path?, detail?, checked?}`

## Minimal Example
```unitable-ui
{"type":"resource_picker_card","title":"请勾选本次整理需要参考的文件","prompt":"可直接搜索文件名勾选，也可补充说明其他目录：","mode":"workspace_files","multi":true,"filterHint":".md"}
```
""",
    },
    {
        "id": "data_view_card",
        "category": "frontend_ui",
        "file": "ui/data-view-card.md",
        "title": "Sortable/filterable table & lightweight chart card",
        "title_zh": "可排序筛选数据表与轻量图表卡（全员可用）",
        "summary": "Render structured sortable/searchable data tables with CSV export, row selection, and optional native SVG bar/line/pie charts.",
        "capability_zh": "将结构化列与行数据渲染为支持点击排序、关键词筛选、一键导出 CSV、勾选行回传的数据面板，并可选附带原生柱状/折线/占比图。",
        "capability_en": "Render sortable, searchable tables with UTF-8 CSV export, optional row selection, and optional native SVG bar/line/share charts.",
        "applicability_zh": "适用性参考（非强制）：竞品与产品参数盘点、费用预算汇总、实验或压测数据统计、多条检索结果筛选、阶段进度占比展示。",
        "applicability_en": "Advisory (not mandatory): Fits product/competitor tables, budgets/quotes, benchmark results, filtered search hits, or progress share visuals.",
        "hard_constraints_zh": "无外部副作用，零外网脚本依赖，全体角色默认可用；至少提供 `columns` 与 `rows`。",
        "hard_constraints_en": "Zero external side effects, zero remote scripts; available to all roles; provide `columns` and `rows`.",
        "roles": ["owner", "pm", "worker", "butler"],
        "doc": """# Frontend UI Tool: Sortable Data Table & Lightweight Chart Card (`data_view_card`)

- **Category**: Frontend Interactive UI Tool (zero external side effects; zero remote scripts; available to all roles).
- **Capability**: Render clean sortable and searchable structured tables with one-click UTF-8 CSV export, optional row checkboxes to send picked rows back to chat, and an optional native SVG chart (`bar` | `line` | `share`)—without spending Tokens writing custom HTML.
- **Applicability (advisory, not a hard restriction)**: Use whenever data has 4+ rows or numeric columns that benefit from sorting, filtering, exporting, or quick visual comparison—benchmarks, budgets, vendor quotes, product matrices, log summaries, or survey metrics.
- **Hard boundaries**: Keep `type` and JSON keys in exact camelCase; write column labels and titles in plain everyday Chinese.
- **Fields**:
  - `type` (required): `"data_view_card"`
  - `title` (required): card title
  - `summary` (optional): one-line overview
  - `columns` (required): array of `{key, label, type? ("text"|"number"), sortable? (default true)}`
  - `rows` (required): array of row objects keyed by column `key`
  - `selectable` (optional): allow checking rows to submit back (default `false`)
  - `exportable` (optional): show CSV export button (default `true`)
  - `chart` (optional): `{kind ("bar"|"line"|"share"), labelKey, valueKey, title?, unit?}`

## Minimal Example
```unitable-ui
{"type":"data_view_card","title":"各方案耗时与费用统计","summary":"点击列头可排序，支持一键导出 CSV","columns":[{"key":"name","label":"方案"},{"key":"cost","label":"预估费用(元)","type":"number"},{"key":"days","label":"预计工期(天)","type":"number"}],"rows":[{"name":"方案 A（纯本地）","cost":0,"days":3},{"name":"方案 B（托管接口）","cost":280,"days":1.5},{"name":"方案 C（混合部署）","cost":120,"days":2}],"selectable":true,"exportable":true,"chart":{"kind":"bar","labelKey":"name","valueKey":"cost","title":"预估费用对比","unit":"元"}}
```
""",
    },
    {
        "id": "plan_card",
        "category": "frontend_ui",
        "file": "ui/plan-card.md",
        "title": "Collapsible hierarchical task plan card",
        "title_zh": "分层任务计划折叠卡（全员可用）",
        "summary": "Render a compact, default-collapsed L1/L2/L3 task plan or adjustment card in group chat with clear visual tier styling.",
        "capability_zh": "在群聊中以默认折叠的精致卡片展示一级主题、二级任务或三级细节子计划及调整说明，按层级色条直观区分，不刷屏且可一键展开或定位到计划面板。",
        "capability_en": "Display a default-collapsed L1/L2/L3 task plan or adjustment summary card in group chat with clear visual tier stripes and one-click jump to the plan board.",
        "applicability_zh": "适用性参考（非强制）：群主发布项目大盘计划、执行成员提交针对自己任务的细化子计划、或执行中途调整计划向群主汇报时使用。",
        "applicability_en": "Advisory (not mandatory): Use when publishing a project plan, sharing a worker's sub-plan, or reporting an execution-time plan adjustment.",
        "hard_constraints_zh": "无外部副作用，全体角色可用；计划层级最多 3 层，默认折叠仅露主标题与核心摘要。",
        "hard_constraints_en": "Zero side effects; all roles; max 3 levels; defaults to collapsed header + summary.",
        "roles": ["owner", "pm", "worker", "butler"],
        "doc": """# Frontend UI Tool: Collapsible Hierarchical Plan Card (`plan_card`)

- **Category**: Frontend Interactive UI Tool (`frontend_ui`, all roles).
- **Capability**: Display a default-collapsed plan or adjustment card in chat with Level 1 / Level 2 / Level 3 visual tier distinction.
- **Example**:
```unitable-ui
{"type":"plan_card","level":2,"mode":"plan","title":"接口防重改造子计划","assignee":"后端开发","importance":"high","summary":"拆出 3 项关键细节并按依赖排序","items":[{"title":"补齐幂等键校验","depth":3,"status":"todo"},{"title":"补充并发单测","depth":3,"status":"todo"}]}
```
""",
    },
]

PHASE2_PLATFORM_TOOL_SPECS: list[dict[str, Any]] = [
    {
        "id": "workspace_snapshot",
        "category": "platform_collab",
        "file": "tools/workspace-snapshot.md",
        "title": "Pre-change multi-file safety checkpoint & restore",
        "title_zh": "改动前轻量安全快照与一键回滚",
        "summary": "Create a named multi-file checkpoint before batch edits (even without Git) with a 1-click restore card in chat.",
        "capability_zh": "在批量改文档、重命名或跨文件重构前，为指定文件或项目业务文件创建命名快照，并在聊天里生成可一键回退的留痕卡片。",
        "capability_en": "Create named multi-file safety checkpoints (Git-independent) before risky or batch edits, posting a one-click restore card.",
        "applicability_zh": "适用性参考（非强制）：纯文档目录批量改写、跨多文件重构、整理本地资料或试验性大改前留安全退路。",
        "applicability_en": "Advisory (not mandatory): Use before batch document rewrites, cross-file refactors, folder reorganizations, or experimental edits.",
        "hard_constraints_zh": "仅限当前项目工作区允许范围内的文件，自动跳过隐藏目录及超大二进制文件；恢复前自动留一份“恢复前备份”。",
        "hard_constraints_en": "Strictly sandboxed to current workspace files (skips hidden/oversized files); restoring automatically saves a pre-restore backup first.",
        "roles": ["owner", "pm", "worker"],
        "doc": """# Platform Tool: Pre-Change Safety Checkpoint & Restore (`create_snapshot` / `unitable-tool snapshot-list`)

- **Category**: Platform Collaboration & Knowledge Tool (workspace-scoped; available to all roles).
- **Capability**: Save a named multi-file checkpoint under `.unitable/checkpoints/` (works even when the folder is not a Git repository) and display a card in chat with a one-click restore button.
- **Applicability (advisory, not a hard restriction)**: Use before batch document edits, multi-file refactors, or large data cleanups so the user can revert everything cleanly in one click.
- **Hard boundaries**: Strictly sandboxed inside the current project folder (up to 200 files / 2MB per file / 20MB total); write `label` in plain everyday Chinese.

## 1. Create Named Checkpoint (`create_snapshot`)
```unitable-action
{"type":"create_snapshot","label":"批量润色方案文档前","relPaths":["docs/proposal.md","docs/summary.md"]}
```
*(Omit `relPaths` to snapshot all non-hidden business files in the current workspace.)*

## 2. List Existing Checkpoints
- `python3 .unitable/toolkit/bin/unitable-tool snapshot-list`
""",
    },
    {
        "id": "doc_and_calc",
        "category": "platform_collab",
        "file": "tools/doc-and-calc.md",
        "title": "Offline document extractor & deterministic calculator",
        "title_zh": "离线文档解析与确定性计算",
        "summary": "Extract text/tables from `.docx`/`.xlsx`/`.csv`/`.pdf` and run safe exact math, date, or column aggregations.",
        "capability_zh": "统一提供只读离线文档内容提取（Word、Excel、CSV/TSV、PDF、文本）及基于白名单的安全精确数学、日期与表格列汇总计算。",
        "capability_en": "Read-only extraction for `.docx`, `.xlsx`, `.csv`, `.tsv`, `.pdf`, and text plus AST-whitelisted exact math, date, and column summaries.",
        "applicability_zh": "适用性参考（非强制）：拆读用户上传的 Word/Excel/PDF 资料、核对报表合计、算日期间隔或百分比增幅，避免大模型心算编数。",
        "applicability_en": "Advisory (not mandatory): Use to read Word/Excel/PDF attachments, verify totals, compute date deltas/percentages, or aggregate spreadsheet columns accurately.",
        "hard_constraints_zh": "全体角色可用（只读成员亦可通过安全白名单运行）；严禁越界读取项目外目录；计算器仅允许白名单算术与统计函数，禁止任意代码执行。",
        "hard_constraints_en": "All roles (allowlisted for read-only members); strictly within workspace root; calculator uses an AST whitelist with zero arbitrary code execution.",
        "roles": ["owner", "pm", "worker"],
        "doc": """# Platform Tool: Offline Document Extractor & Deterministic Calculator (`extract-doc` / `calc` / `calc-col`)

- **Category**: Platform Collaboration & Knowledge Tool (read-only; available to all roles via `unitable-tool` allowlist).
- **Capability**:
  1. Extract clean Markdown/text from `.docx` (paragraphs & tables), `.xlsx` (multi-sheet tables), `.csv`/`.tsv`, `.pdf`, `.rtf`, and text files with row/line slicing;
  2. Evaluate arithmetic, statistical (`sum`, `avg`, `median`, `min`, `max`, `pct`, `pct_change`, `round`, `sqrt`), and date (`days_between('2026-11-01','2026-11-24')`) expressions deterministically;
  3. Summarize any numeric column in a local `.csv`/`.tsv`/`.xlsx` file (`count/sum/avg/median/min/max`).
- **Applicability (advisory, not a hard restriction)**: Use whenever inspecting office documents or verifying numbers so calculations are exact instead of mental estimates.
- **Hard boundaries**: Strictly read-only inside the current workspace; calculator enforces an AST whitelist and rejects arbitrary Python code.

## CLI Usage
- Extract document: `python3 .unitable/toolkit/bin/unitable-tool extract-doc reports/q3.xlsx --sheet 汇总 --start 0 --limit 50`
- Exact math/date calc: `python3 .unitable/toolkit/bin/unitable-tool calc "pct_change(120, 156)"`
- Table column summary: `python3 .unitable/toolkit/bin/unitable-tool calc-col data/budget.csv 金额`
""",
    },
    {
        "id": "memory_bridge",
        "category": "platform_collab",
        "file": "tools/memory-bridge.md",
        "title": "Cross-layer memory search & lightweight note recording",
        "title_zh": "跨层记忆检索与轻量笔记投递",
        "summary": "Search global rules, project wiki (`.unitable/wiki/`), and group consensus on demand, or drop short notes into pending inboxes.",
        "capability_zh": "按关键词按需检索全局偏好、本项目百科目录与本组已定共识，并支持零延迟往后台待整理收件箱投递百字以内的新规矩或项目避坑笔记。",
        "capability_en": "Search global rules, current project wiki (`.unitable/wiki/`), and group consensus on demand, or queue short pending notes without blocking.",
        "applicability_zh": "适用性参考（非强制）：核对本项目历史规范、理解用户含糊指代前查证背景、或在对话中顺手记录用户新拍板的决定与避坑经验。",
        "applicability_en": "Advisory (not mandatory): Use to check project history/conventions, disambiguate brief references, or record newly confirmed decisions/gotchas.",
        "hard_constraints_zh": "全体角色可用；仅检索当前项目与全局档案，不跨无关协作组翻私人碎聊；投递仅入待整理队列，不会直接覆盖用户加锁的全局固定规矩。",
        "hard_constraints_en": "All roles; scoped to current project and global baseline only (never reads unrelated private groups); notes queue for review and never overwrite locked rules.",
        "roles": ["owner", "pm", "worker"],
        "doc": """# Platform Tool: Cross-Layer Memory Search & Lightweight Note Recording (`search-memory` / `record_memory`)

- **Category**: Platform Collaboration & Knowledge Tool (all roles; S14-aligned).
- **Capability**:
  1. Search global preference files, current project `.unitable/wiki/` notes, and current group logs on demand (`unitable-tool search-memory <keyword>`);
  2. Queue a concise (< 280 chars) project or global memory note (`record_memory`) into the pending inbox for later consolidation or user confirmation.
- **Applicability (advisory, not a hard restriction)**: Use whenever checking prior project decisions, resolving short user references, or noting a newly discovered gotcha or durable user habit.
- **Hard boundaries**: Never crosses into unrelated collaboration groups; never directly overwrites locked global fixed rules; write `text` in plain everyday Chinese.

## 1. Search Memory (`unitable-tool search-memory`)
- `python3 .unitable/toolkit/bin/unitable-tool search-memory 权限`

## 2. Queue Lightweight Memory Note (`record_memory`)
```unitable-action
{"type":"record_memory","scope":"project","category":"gotcha","text":"本项目的微信扫码状态接口为 35 秒长轮询，超时需视作继续等待而非报错。"}
```
""",
    },
]

S17_PLATFORM_TOOL_SPECS: list[dict[str, Any]] = [
    {
        "id": "contact_user",
        "category": "platform_collab",
        "file": "tools/contact-user.md",
        "title": "Contact user across channels",
        "title_zh": "联系用户（统一通知与远程触达）",
        "summary": "Send tiered notifications or remote confirmation requests (`contact_user`, code-enforced role & DND gate).",
        "capability_zh": "将所有 AI 主动提醒、请用户拍板或紧急审批统一收口到多渠道规则层，自动处理渠道排序、时区免打扰、全局短编号（如 A1、B1）与权限把关。",
        "capability_en": "Unified proactive user notification tool with code-enforced role gating, timezone/DND protection, channel priority/broadcast, and global short codes (e.g. A1, B1).",
        "applicability_zh": "适用性参考（非强制）：仅在真正需要用户知晓紧急阻断、关键拍板或阶段简报时调用；普通群内过程讨论不要调用，避免打扰用户。",
        "applicability_en": "Advisory (not mandatory): Invoke only for real urgent blockers, decisions needing user sign-off, or concise milestone digests—never for routine internal chat.",
        "hard_constraints_zh": "底层代码强制分权：全局管家默认可用；协作群主受「允许协作群主直接联系我」开关管控（关闭时自动转交全局管家判断，特定 L1 紧急阻断可按配置例外放行）；普通成员默认拦截，仅成员设置单独开启白名单后可用且全部往来强制群内留痕。",
        "hard_constraints_en": "Code-enforced 4-tier gate: Global Butler allowed; Group Owners governed by global/per-group switch (rerouted to Global Butler when off, with optional L1 bypass); ordinary members hard-blocked unless whitelisted per member (mandatory parent-group audit trail).",
        "roles": ["owner", "butler"],
        "settings_link": "notifications",
        "doc": """# Platform Tool: Unified Contact User (`contact_user`)

- **Category**: Platform Collaboration Tool (code-enforced role, timezone/DND & channel policy gate).
- **Capability**: Deliver a structured notification or remote decision request to the user across configured channels (Desktop / WeChat / future channels) with automatic global short-code assignment (`A1`, `B1`, etc.).
- **Applicability (advisory)**: Use for urgent blockers (`L1`), decisions needing user input (`L2`), or milestone updates (`L3`, batched into digests by default).
- **Hard boundaries**:
  - Must include 4 required elements: `tier` (`"L1"` | `"L2"` | `"L3"`), `title` (short Chinese headline), `body` (<=3 plain Chinese sentences), and `actionType` (`"info"` | `"choice"` | `"confirm"` | `"approval"`). When `actionType` is `"choice"`, provide at least 2 `options`.
  - Ordinary/temporary members are hard-blocked by platform code unless explicitly whitelisted by the user in Member Settings (and all whitelisted exchanges are logged back into the parent group chat).
  - If the user disabled Group Owner direct contact, platform code routes the request to Global Butler with timezone/DND/preference context and returns an immediate receipt to the Group Owner.

## Minimal Example
```unitable-action
{"type":"contact_user","tier":"L2","title":"官网改版首屏排版待拍板","body":"两位成员给出了两套首屏结构方案，已整理对比，需要你选定一套后再开始写页面。","actionType":"choice","options":[{"id":"A","label":"方案一：大字标题配双栏演示","recommended":true},{"id":"B","label":"方案二：三步流程卡片导览"}]}
```
""",
    },
    {
        "id": "request_permission_change",
        "category": "platform_collab",
        "file": "tools/request-permission-change.md",
        "title": "Request permission change (user confirmation required)",
        "title_zh": "申请调整权限（必须经用户确认）",
        "summary": "Submit a permission adjustment proposal (`request_permission_change`) for member file/shell tier, direct user contact, or external tool authorization; always renders a mandatory confirmation card.",
        "capability_zh": "当任务需要更高文件/命令权限、成员直联用户权限或本组微信通道授权时，提交标准权限调整申请卡，由用户在电脑或微信端明确选择「本次临时允许」或「后续持久生效」后由平台统一执行。",
        "capability_en": "Submit a standardized permission change proposal (member file/shell tier, direct user contact scope, or group external-tool authorization) that always requires explicit user confirmation before taking effect.",
        "applicability_zh": "适用性参考（非强制）：全局管家派发任务前发现目标成员或协作组权限不足，或成员执行任务被权限拦截时调用，避免盲派或卡死等待。",
        "applicability_en": "Advisory (not mandatory): Use whenever a task requires higher member file/shell permissions, direct contact scope, or external channel authorization.",
        "hard_constraints_zh": "强制安全红线：AI 仅能提交申请，绝不能跳过确认直接调高权限；只有用户明确确认后平台才会执行调整，且「本次临时允许」在单轮任务结束后自动收回原权限。",
        "hard_constraints_en": "Mandatory security rule: AI agents can only propose changes; platform code enforces explicit user confirmation and automatically reverts temporary one-turn grants when the turn ends.",
        "roles": ["owner", "pm", "worker", "butler"],
        "doc": """# Platform Tool: Request Permission Change (`request_permission_change`)

- **Category**: Platform Collaboration & Security Tool (mandatory user confirmation gate).
- **Capability**: Propose adjusting one of three permission types via the platform's unified confirmation card (`action_confirm_card`), supporting both **temporary single-turn allowance (auto-reverted after task completion)** and **persistent change**:
  1. `member_perm`: member local file/command tier (`"read"` | `"write"` | `"exec"`)
  2. `direct_contact`: member direct user contact scope (`"none"` | `"desktop"` | `"all"`)
  3. `external_tool`: group external software channel access (`"authorize"` | `"revoke"`, default `connectorId`: `"wechat_openclaw"`)
- **Hard boundaries**:
  - AI agents **never** mutate permissions directly; every call produces a user-confirmed `action_confirm_card` (confirmable on desktop or remotely via WeChat).
  - Never request `write`/`exec` for an `api_only` member (no local tools).
  - Required fields: `type`: `"request_permission_change"`, `permissionType`, `requestedValue`, `reason`.
  - When called by Global Butler (`global_control`), `targetGroup` is required (and `targetMember` is required for `member_perm` / `direct_contact`).
  - Optional fields: `durationMode` (`"once"` default | `"persistent"`), `connectorId` (default `"wechat_openclaw"`), `title`, `resumeInstruction` (concise task to auto-continue once confirmed).

## Minimal Example
```unitable-action
{"type":"request_permission_change","targetGroup":"南京雨花石调研组","targetMember":"群主","permissionType":"member_perm","requestedValue":"exec","durationMode":"once","reason":"需要运行本机转换工具将 Markdown 报告生成 PDF 并核对中文排版","resumeInstruction":"将工作区内的《南京雨花石收藏现状调研报告.md》转换为排版清晰的 PDF 并检查中文字体与表格分页"}
```
""",
    },
]

ALL_UI_WIDGET_SPECS: list[dict[str, Any]] = UI_WIDGET_SPECS + PHASE2_UI_WIDGET_SPECS
ALL_PLATFORM_TOOL_SPECS: list[dict[str, Any]] = COLLAB_TOOL_SPECS + PHASE2_PLATFORM_TOOL_SPECS + S17_PLATFORM_TOOL_SPECS


def get_effective_cards_index(db: Any = None) -> list[dict[str, Any]]:
    """Return `CARDS_INDEX_DOC` or a valid customized JSON list override from `prompt_library`."""
    if not has_prompt_override("toolkit_cards_index", db=db):
        return CARDS_INDEX_DOC
    try:
        raw = get_effective_prompt("toolkit_cards_index", db=db)
        parsed = json.loads(raw)
        if isinstance(parsed, list) and all(
            isinstance(it, dict) and it.get("id") and it.get("title") and it.get("summary") for it in parsed
        ):
            return parsed
    except Exception:
        pass
    return CARDS_INDEX_DOC


def build_tools_catalog_payload(
    *,
    disabled_ui_tools: list[str] | None = None,
    external_connectors: list[dict[str, Any]] | None = None,
    workflow_skills: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return the unified 4-category Tools catalog for Settings Center (`S15-v0.2` + Workflow Skills)."""
    disabled_set = {str(x).strip() for x in (disabled_ui_tools or []) if str(x).strip()}
    role_cn_map = {
        ("owner", "pm", "worker"): "全员可用",
        ("owner", "pm"): "群主 / 项目经理",
        ("owner",): "仅群主",
        ("owner", "butler"): "全局管家 / 授权群主 / 白名单成员",
    }
    role_en_map = {
        ("owner", "pm", "worker"): "All roles",
        ("owner", "pm"): "Owner / PM",
        ("owner",): "Owner only",
        ("owner", "butler"): "Butler / Authorized Owner / Whitelisted Member",
    }

    frontend_items = []
    for ci in get_effective_cards_index():
        tid = ci["id"]
        frontend_items.append(
            {
                "id": tid,
                "category": "frontend_ui",
                "title_zh": ci["title"],
                "title_en": ci.get("title_en") or ci["title"],
                "capability_zh": ci["summary"],
                "capability_en": ci.get("summary_en") or ci["summary"],
                "applicability_zh": ci.get("applicability") or "",
                "applicability_en": ci.get("applicability_en") or "",
                "hard_constraints_zh": ci.get("hard_constraints") or "",
                "hard_constraints_en": ci.get("hard_constraints_en") or "",
                "examples_zh": list(ci.get("scenarios") or []),
                "enabled": tid not in disabled_set,
                "toggleable": tid != "notice_bar",
            }
        )
    for p2w in PHASE2_UI_WIDGET_SPECS:
        tid = p2w["id"]
        frontend_items.append(
            {
                "id": tid,
                "category": "frontend_ui",
                "title_zh": p2w["title_zh"],
                "title_en": p2w["title"],
                "capability_zh": p2w["capability_zh"],
                "capability_en": p2w["capability_en"],
                "applicability_zh": p2w["applicability_zh"],
                "applicability_en": p2w["applicability_en"],
                "hard_constraints_zh": p2w["hard_constraints_zh"],
                "hard_constraints_en": p2w["hard_constraints_en"],
                "examples_zh": [],
                "enabled": tid not in disabled_set,
                "toggleable": True,
            }
        )

    platform_items = []
    for t in ALL_PLATFORM_TOOL_SPECS:
        rk = tuple(t.get("roles") or [])
        platform_items.append(
            {
                "id": t["id"],
                "category": "platform_collab",
                "title_zh": t.get("title_zh") or t["title"],
                "title_en": t["title"],
                "scope_zh": role_cn_map.get(rk, "按角色分权"),
                "scope_en": role_en_map.get(rk, "Role-gated"),
                "capability_zh": t.get("capability_zh") or t["summary"],
                "capability_en": t.get("capability_en") or t["summary"],
                "applicability_zh": t.get("applicability_zh") or "",
                "applicability_en": t.get("applicability_en") or "",
                "hard_constraints_zh": t.get("hard_constraints_zh") or "",
                "hard_constraints_en": t.get("hard_constraints_en") or "",
                "spec_file": f".unitable/toolkit/{t['file']}",
                "settings_link": t.get("settings_link") or "",
            }
        )

    ext_live = list(external_connectors or [])
    return {
        "frontend_ui": frontend_items,
        "platform_collab": platform_items,
        "external_apps": ext_live,
        "workflow_skills": list(workflow_skills or []),
    }


# ==============================================================================
# 3. Deterministic 3-Level Outline Normalizer (Zero LLM Overhead, Bracket-Safe)
# ==============================================================================

_BRACKET_PAIRS = {"(": ")", "（": "）", "[": "]", "【": "】", "{": "}"}
_CLOSE_BRACKETS = set(_BRACKET_PAIRS.values())


def _split_top_level_by_pattern(text: str, sep_re: re.Pattern[str]) -> list[str]:
    """Split `text` by `sep_re` ONLY where bracket/quote/backtick nesting depth is 0."""
    if not text:
        return []
    depth = 0
    in_tick = False
    in_quote: str | None = None
    safe_flags = [False] * len(text)
    for idx, ch in enumerate(text):
        if ch == "`":
            in_tick = not in_tick
            continue
        if in_tick:
            continue
        if in_quote:
            if ch == in_quote and (idx == 0 or text[idx - 1] != "\\"):
                in_quote = None
            continue
        if ch in ('"', "'"):
            in_quote = ch
            continue
        if ch in _BRACKET_PAIRS:
            depth += 1
        elif ch in _CLOSE_BRACKETS and depth > 0:
            depth -= 1
        elif depth == 0:
            safe_flags[idx] = True

    cuts: list[tuple[int, int]] = []
    for m in sep_re.finditer(text):
        s_idx = m.start()
        if s_idx < len(safe_flags) and safe_flags[s_idx]:
            cuts.append((m.start(), m.end()))

    if not cuts:
        return [text.strip()] if text.strip() else []

    parts: list[str] = []
    last = 0
    for c_start, c_end in cuts:
        chunk = text[last:c_start].strip()
        if chunk:
            parts.append(chunk)
        last = c_end
    tail = text[last:].strip()
    if tail:
        parts.append(tail)
    return parts


_INLINE_NUM_MARKER = re.compile(
    r"(?:^|[；;。\n]|(?<=[:：]))\s*(?:\d{1,2}[.)、]|[①②③④⑤⑥⑦⑧⑨⑩]|\(\d{1,2}\)|（\d{1,2}）)\s*"
)
_SUB_CLAUSE_SEP = re.compile(r"[；;]\s*")
_MD_LIST_LINE = re.compile(r"^(\s*)(?:[-*•▪▸]|\d{1,2}[.)、]|[①-⑩])\s+(.+)$")


def _parse_single_item_node(raw_item: str, depth: int = 1, max_depth: int = 3) -> dict[str, Any]:
    txt = (raw_item or "").strip().rstrip("；;。")
    if depth >= max_depth or len(txt) <= 44:
        return {"text": txt, "children": []}

    # Check if item has a short lead label before a top-level colon `：` / `:` followed by clauses
    lead_colon = _split_top_level_by_pattern(txt, re.compile(r"\s*[：:]\s*"))
    if len(lead_colon) >= 2 and 2 <= len(lead_colon[0]) <= 46:
        head = lead_colon[0].strip()
        rest = "：".join(lead_colon[1:]).strip()
        sub_clauses = _split_top_level_by_pattern(rest, _SUB_CLAUSE_SEP)
        if len(sub_clauses) >= 2:
            children = [_parse_single_item_node(sc, depth + 1, max_depth) for sc in sub_clauses if sc.strip()]
            return {"text": head, "children": children}
        # Also split `——` dash elaboration if rest is long
        dash_parts = _split_top_level_by_pattern(rest, re.compile(r"\s*——\s*"))
        if len(dash_parts) == 2 and len(rest) > 52:
            return {
                "text": f"{head}：{dash_parts[0]}",
                "children": [_parse_single_item_node(dash_parts[1], depth + 1, max_depth)],
            }
        if len(rest) > 58:
            return {"text": head, "children": [{"text": rest, "children": []}]}

    sub_clauses = _split_top_level_by_pattern(txt, _SUB_CLAUSE_SEP)
    if len(sub_clauses) >= 2:
        return {
            "text": sub_clauses[0],
            "children": [_parse_single_item_node(sc, depth + 1, max_depth) for sc in sub_clauses[1:] if sc.strip()],
        }
    dash_clauses = _split_top_level_by_pattern(txt, re.compile(r"\s*——\s*"))
    if len(dash_clauses) == 2 and len(txt) > 52:
        sub_commas = _split_top_level_by_pattern(dash_clauses[1], re.compile(r"，(?=(?:看到|被|全程|若|当|否则))"))
        if len(sub_commas) >= 2 and depth + 1 <= max_depth:
            return {
                "text": dash_clauses[0],
                "children": [{"text": sc.strip(), "children": []} for sc in sub_commas if sc.strip()],
            }
        return {
            "text": dash_clauses[0],
            "children": [{"text": dash_clauses[1], "children": []}],
        }
    return {"text": txt, "children": []}


def normalize_to_outline(val: Any, max_depth: int = 3) -> dict[str, Any]:
    """
    Convert structured dict/list OR dense single-paragraph string into a clean up-to-3-level outline:
    `{"summary": str, "items": [{"text": str, "children": [...]}]}`.
    Never mutates code identifiers, formulas, or numbers.
    """
    if val is None:
        return {"summary": "", "items": []}

    if isinstance(val, dict):
        summary = str(val.get("summary") or val.get("title") or "").strip()
        raw_items = val.get("items") or val.get("children") or []
        items: list[dict[str, Any]] = []
        for it in raw_items:
            if isinstance(it, str):
                items.append(_parse_single_item_node(it, 1, max_depth))
            elif isinstance(it, dict):
                t = str(it.get("title") or it.get("text") or it.get("label") or "").strip()
                raw_ch = it.get("children") or it.get("items") or []
                ch_nodes = []
                if depth_ok := (max_depth > 1):
                    for ch in raw_ch:
                        if isinstance(ch, str):
                            ch_nodes.append(_parse_single_item_node(ch, 2, max_depth))
                        elif isinstance(ch, dict):
                            ct = str(ch.get("title") or ch.get("text") or "").strip()
                            gch = [
                                {"text": str(g.get("text") if isinstance(g, dict) else g).strip(), "children": []}
                                for g in (ch.get("children") or [])
                                if str(g.get("text") if isinstance(g, dict) else g).strip()
                            ] if max_depth >= 3 else []
                            if ct:
                                ch_nodes.append({"text": ct, "children": gch})
                if t:
                    items.append({"text": t, "children": ch_nodes})
        if summary and not items:
            return normalize_to_outline(summary, max_depth=max_depth)
        return {"summary": summary, "items": items}

    if isinstance(val, list):
        items = []
        for x in val:
            if isinstance(x, str) and x.strip():
                items.append(_parse_single_item_node(x.strip(), 1, max_depth))
            elif isinstance(x, dict):
                sub = normalize_to_outline(x, max_depth=max_depth)
                if sub["summary"] and sub["items"]:
                    items.append({"text": sub["summary"], "children": sub["items"][:8]})
                elif sub["summary"]:
                    items.append({"text": sub["summary"], "children": []})
                else:
                    items.extend(sub["items"])
        return {"summary": "", "items": items}

    text = str(val).strip()
    if not text:
        return {"summary": "", "items": []}

    # Case A: Multi-line Markdown bullet/numbered hierarchy
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    list_matches = [_MD_LIST_LINE.match(ln) for ln in lines]
    if sum(1 for m in list_matches if m is not None) >= 2:
        summary_lines: list[str] = []
        root_items: list[dict[str, Any]] = []
        idx = 0
        while idx < len(lines) and list_matches[idx] is None:
            summary_lines.append(lines[idx].strip().rstrip("：:"))
            idx += 1
        for j in range(idx, len(lines)):
            m = list_matches[j]
            if not m:
                if root_items:
                    root_items[-1]["children"].append({"text": lines[j].strip(), "children": []})
                else:
                    summary_lines.append(lines[j].strip())
                continue
            indent_spaces = len(m.group(1).expandtabs(2))
            body = m.group(2).strip()
            lvl = min(max_depth, 1 + (indent_spaces // 2))
            node = _parse_single_item_node(body, lvl, max_depth)
            if lvl == 1 or not root_items:
                root_items.append(node)
            elif lvl == 2 or not root_items[-1]["children"]:
                root_items[-1]["children"].append(node)
            else:
                root_items[-1]["children"][-1]["children"].append({"text": node["text"], "children": []})
        return {"summary": " ".join(summary_lines).strip(), "items": root_items}

    # Case B: Dense inline numbered string (like `总起：1. xxx；2. yyy；3. zzz`)
    has_first_num = re.search(r"(?:^|[：:；;。\s])(?:1[.)、]|①|\(1\)|（1）)\s*", text)
    has_second_num = re.search(r"[；;。\s](?:2[.)、]|②|\(2\)|（2）)\s*", text)
    if has_first_num and has_second_num:
        # Find first top-level `1.`
        depth = 0
        in_tick = False
        first_num_pos = -1
        first_num_end = -1
        for m in re.finditer(r"(?:1[.)、]|①|\(1\)|（1）)\s*", text):
            pos = m.start()
            # check bracket depth at `pos`
            d = 0
            tick = False
            for ch in text[:pos]:
                if ch == "`":
                    tick = not tick
                elif not tick:
                    if ch in _BRACKET_PAIRS:
                        d += 1
                    elif ch in _CLOSE_BRACKETS and d > 0:
                        d -= 1
            if d == 0 and (pos == 0 or text[pos - 1] in " ：:；;。\n\t"):
                first_num_pos = pos
                first_num_end = m.end()
                break

        if first_num_pos >= 0:
            summary = text[:first_num_pos].strip().rstrip("：:。；;")
            body_part = text[first_num_end:].strip()
            raw_chunks = _split_top_level_by_pattern(body_part, _INLINE_NUM_MARKER)
            if len(raw_chunks) >= 2:
                items = [_parse_single_item_node(ch, 1, max_depth) for ch in raw_chunks if ch.strip()]
                return {"summary": summary, "items": items}

    # Case C: Semicolon-separated multi-clause single paragraph (> 75 chars)
    if len(text) > 75:
        semi_parts = _split_top_level_by_pattern(text, _SUB_CLAUSE_SEP)
        if len(semi_parts) >= 3:
            return {
                "summary": "",
                "items": [{"text": sp.rstrip("。"), "children": []} for sp in semi_parts if sp.strip()],
            }

    return {"summary": text, "items": []}


def outline_to_markdown(val: Any, indent: str = "") -> str:
    """Render an outline structure or string into clean multi-level Markdown for LLM prompt delivery."""
    out = normalize_to_outline(val)
    lines: list[str] = []
    if out["summary"]:
        lines.append(f"{indent}{out['summary']}")
    for idx, it in enumerate(out["items"], 1):
        lines.append(f"{indent}  {idx}. {it['text']}")
        for ch in it.get("children") or []:
            lines.append(f"{indent}     - {ch['text']}")
            for gch in ch.get("children") or []:
                lines.append(f"{indent}       · {gch['text']}")
    return "\n".join(lines).strip()


def summarize_message_for_fold(msg: dict[str, Any]) -> str:
    """
    Extract high-signal 1st-level headings / bullet titles + modified files (`S08` Ch 4)
    so folded missed messages show what was accomplished rather than `前30字客套话…`.
    """
    txt = (msg.get("text") or "").strip()
    files = [str(f).split("（")[0] for f in (msg.get("files") or []) if f]
    card = msg.get("card") or {}

    headlines: list[str] = []
    for ln in txt.splitlines():
        s = ln.strip()
        if not s:
            continue
        hm = re.match(r"^#{1,3}\s+(.+)$", s)
        if hm:
            headlines.append(hm.group(1).strip()[:36])
            continue
        bm = re.match(r"^(?:[-*•]|\d+[.)、])\s*\*\*([^*]{2,34})\*\*", s)
        if bm:
            headlines.append(bm.group(1).strip())
        if len(headlines) >= 3:
            break

    if not headlines and txt:
        parsed = normalize_to_outline(txt)
        if parsed["items"]:
            headlines = [it["text"][:32] for it in parsed["items"][:3]]
        else:
            first_line = re.sub(r"\s+", " ", txt)[:44]
            headlines = [first_line + ("…" if len(txt) > 44 else "")]

    parts: list[str] = []
    if headlines:
        parts.append("要点：" + "；".join(headlines))
    if card and card.get("title"):
        parts.append(f"卡片：{card['title']}")
    if files:
        parts.append("涉及文件：" + ", ".join(files[:4]))
    return " ｜ ".join(parts) if parts else "（简短回复）"


# ==============================================================================
# 4. Workspace `.unitable/toolkit/` File Generator & Local `unitable-tool` CLI
# ==============================================================================

_UNITABLE_TOOL_CLI_SOURCE = '''#!/usr/bin/env python3
"""UniTable Local Workspace Capability Lookup, Message Reader & Widget Validator CLI."""
import json
import os
import pathlib
import re
import sys

for _stream in (sys.stdout, sys.stderr):
    try:
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

TOOLKIT_DIR = pathlib.Path(__file__).resolve().parent.parent
UNITABLE_DIR = TOOLKIT_DIR.parent

WIDGET_REQUIRED = {
    "choice_card": ["title", "options"],
    "form_card": ["title", "fields"],
    "checklist_card": ["title", "items"],
    "matrix_card": ["title", "columns", "rows"],
    "rating_card": ["question"],
    "sandbox_preview": ["title"],
    "butler_group_card": ["groupName", "recommendedMembers"],
    "butler_dispatch_card": ["targetGroup"],
    "pref_confirm_card": ["items"],
    "opening_card": ["plan"],
    "dispatch_step": ["targetMember", "brief"],
    "update_plan": ["stepIndex", "status"],
    "plan_upsert_items": ["items"],
    "plan_adjust": ["itemId", "reason"],
    "plan_backlog_add": ["title"],
    "plan_backlog_promote": ["itemId"],
    "plan_reprioritize": ["updates"],
    "plan_review_change": ["itemId", "decision"],
    "plan_card": ["title"],
    "update_member": ["targetMember"],
    "propose_add_member": ["swId", "roleTitle"],
    "propose_plan_step": ["title"],
    "pm_board": ["goalProgress"],
    "disagree_card": ["title", "options"],
    "summary_notice": ["summary"],
    "pref_observation": ["text"],
    "run_isolated_comparison": ["promptBrief"],
    "schedule_followup": ["title", "intervalSec", "maxAttempts", "expectedAction"],
    "resolve_followup": ["action", "summary"],
    "handoff_fresh_session": [],
    "attach_checklists": ["targetMember", "checklistIds"],
    "create_temp_member": ["swId", "roleTitle", "rolePrompt"],
    "declare_deliverables": ["items"],
    "propose_save_asset": ["title", "steps"],
    "wechat_send_message": [],
    "external_web_tool_run": ["toolId", "title", "prompt"],
    "external_web_tool_cancel": ["jobId"],
    "action_confirm_card": ["title"],
    "diff_review_card": ["title", "hunks"],
    "resource_picker_card": ["title"],
    "data_view_card": ["title", "columns", "rows"],
    "create_snapshot": ["label"],
    "record_memory": ["scope", "text"],
    "contact_user": ["tier", "title", "body", "actionType"],
    "request_permission_change": ["permissionType", "requestedValue", "reason"],
    "butler_message_owner": ["targetGroup", "text"],
}

def validate_obj(obj):
    if not isinstance(obj, dict):
        return False, "顶层必须是 JSON 对象 {...}"
    t = obj.get("type")
    if not t or t not in WIDGET_REQUIRED:
        return False, f"未知的组件或工具 type={t!r}，请先查看 .unitable/toolkit/INDEX.md"
    missing = [k for k in WIDGET_REQUIRED[t] if k not in obj or obj[k] in (None, "", [])]
    if missing:
        return False, f"{t} 缺少必填字段: {', '.join(missing)}"
    if t == "wechat_send_message":
        if not str(obj.get("text") or "").strip() and not str(obj.get("filePath") or obj.get("file_path") or "").strip():
            return False, "wechat_send_message 至少需要填写 text（文字正文）或 filePath（待发送文件路径）其中之一"
    if t == "update_plan" and obj.get("status") == "done" and not obj.get("evidenceMsgNo"):
        return False, "update_plan 标记为 done 时必须提供真实交付所在的消息编号 evidenceMsgNo"
    if t == "request_permission_change":
        pt = str(obj.get("permissionType") or "").strip()
        rv = str(obj.get("requestedValue") or "").strip()
        valid_map = {
            "member_perm": ("read", "write", "exec"),
            "direct_contact": ("none", "desktop", "all"),
            "external_tool": ("authorize", "revoke"),
        }
        if pt not in valid_map:
            return False, "request_permission_change 的 permissionType 必须是 member_perm、direct_contact 或 external_tool"
        if rv not in valid_map[pt]:
            return False, f"request_permission_change 的 requestedValue 不合法（{pt} 仅支持 {', '.join(valid_map[pt])}）"
        dm = str(obj.get("durationMode") or "once").strip()
        if dm not in ("once", "persistent"):
            return False, "request_permission_change 的 durationMode 必须是 once 或 persistent"
    if t == "schedule_followup":
        if int(obj.get("intervalSec") or 0) < 30:
            return False, "schedule_followup 的 intervalSec 不能小于 30 秒"
        if int(obj.get("maxAttempts") or 0) < 1:
            return False, "schedule_followup 必须填写正整数 maxAttempts 上限"
    if t == "resolve_followup" and obj.get("action") not in ("defer", "complete", "alert_user"):
        return False, "resolve_followup 的 action 必须是 defer、complete 或 alert_user 之一"
    return True, "校验通过"

def cmd_read_messages(rng: str) -> int:
    logs = sorted(UNITABLE_DIR.glob("群聊记录-*.md"))
    if not logs:
        print("当前目录下暂无群聊记录文件。")
        return 0
    content = logs[0].read_text(encoding="utf-8")
    m = re.match(r"^#?(\\d+)(?:\\s*[-~]\\s*#?(\\d+))?$", rng.strip())
    if not m:
        print("用法: unitable-tool read-messages <编号 或 起始-结束>，例如 12 或 10-15", file=sys.stderr)
        return 1
    start_no = int(m.group(1))
    end_no = int(m.group(2) or start_no)
    blocks = re.split(r"(?=^## #\\d+\\b)", content, flags=re.MULTILINE)
    matched = []
    for b in blocks:
        hm = re.match(r"^## #(\\d+)\\b", b.strip())
        if hm:
            no = int(hm.group(1))
            if start_no <= no <= end_no:
                matched.append(b.strip())
    if not matched:
        print(f"未找到 #{start_no}~#{end_no} 范围内的消息。")
    else:
        print("\\n\\n".join(matched))
    return 0

def cmd_search_history(kw: str) -> int:
    q = kw.strip().lower()
    if not q:
        print("用法: unitable-tool search-history <关键词>", file=sys.stderr)
        return 1
    hits = []
    candidates = list(sorted(UNITABLE_DIR.glob("群聊记录-*.md"))) + list(sorted((UNITABLE_DIR / "sessions").glob("*.md")))
    for fp in candidates:
        if not fp.exists():
            continue
        for idx, ln in enumerate(fp.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if q in ln.lower():
                rel = fp.relative_to(UNITABLE_DIR.parent).as_posix()
                hits.append(f"{rel}:{idx}: {ln.strip()[:160]}")
                if len(hits) >= 25:
                    break
        if len(hits) >= 25:
            break
    print("\\n".join(hits) if hits else f"未在历史记录或本地会话档案中搜到「{kw}」。")
    return 0

UNITABLE_APP_ROOT = "__UNITABLE_APP_ROOT__"
UNITABLE_GATEWAY_URL = "__UNITABLE_GATEWAY_URL__"
UNITABLE_SCOPE_TOKEN_FILE = "__UNITABLE_SCOPE_TOKEN_FILE__"
UNITABLE_OUTBOX_NAME = "__UNITABLE_OUTBOX_NAME__"
UNITABLE_DENIED_SUBPATHS_JSON = """__UNITABLE_DENIED_SUBPATHS_JSON__"""

def _load_denied_subpaths():
    raw = UNITABLE_DENIED_SUBPATHS_JSON.strip()
    if not raw or raw.startswith("__UNITABLE_"):
        return []
    try:
        arr = json.loads(raw)
        return [str(x) for x in arr if str(x).strip()] if isinstance(arr, list) else []
    except Exception:
        return []

def _is_safe_rel_name(raw_q: str) -> bool:
    s = (raw_q or "").strip()
    if not s or "\\x00" in s or ".." in s or "/" in s or "\\\\" in s or ":" in s or s.startswith("~"):
        return False
    return True

def _is_inside_dir(cand: pathlib.Path, root: pathlib.Path) -> bool:
    try:
        return cand.resolve().is_relative_to(root.resolve())
    except Exception:
        return False

def _is_blocked_blind_path(rel_path: str) -> bool:
    norm = (rel_path or "").replace("\\\\", "/").lower()
    if "blind_drafts" in norm:
        return True
    ws_root = UNITABLE_DIR.parent.resolve()
    try:
        p = pathlib.Path(rel_path).expanduser()
        target = (p if p.is_absolute() else (ws_root / p)).resolve()
    except Exception:
        return True
    if not target.is_relative_to(ws_root):
        return True
    for d in _load_denied_subpaths():
        try:
            dp = pathlib.Path(d).expanduser()
            dt = (dp if dp.is_absolute() else (ws_root / dp)).resolve()
            if target.is_relative_to(dt):
                return True
        except Exception:
            continue
    return False

def _load_gateway_creds():
    gw_url = (
        os.environ.get("UNITABLE_GATEWAY_URL")
        or os.environ.get("UNITABLE_GATEWAY_URL")
        or ("" if UNITABLE_GATEWAY_URL.startswith("__UNITABLE_") else UNITABLE_GATEWAY_URL)
    ).strip()
    tok_file = (
        os.environ.get("UNITABLE_SCOPE_TOKEN_FILE")
        or os.environ.get("UNITABLE_SCOPE_TOKEN_FILE")
        or ("" if UNITABLE_SCOPE_TOKEN_FILE.startswith("__UNITABLE_") else UNITABLE_SCOPE_TOKEN_FILE)
    ).strip()
    token = ""
    if tok_file:
        p = pathlib.Path(tok_file)
        if p.exists():
            try:
                obj = json.loads(p.read_text(encoding="utf-8"))
                token = str(obj.get("token") or "").strip()
                if not gw_url:
                    gw_url = str(obj.get("gateway_url") or "").strip()
            except Exception:
                pass
    return gw_url.rstrip("/"), token

def _call_gateway(tool_name: str, arguments: dict):
    """Call local UniTable Platform Tool Gateway. Returns (handled, exit_code)."""
    gw_url, token = _load_gateway_creds()
    if not gw_url or not token:
        return False, 0
    import urllib.error
    import urllib.request
    req = urllib.request.Request(
        f"{gw_url}/api/platform-tools/rpc",
        data=json.dumps({"tool": tool_name, "arguments": arguments}, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "X-Unitable-Scope-Token": token,
        },
        method="POST",
    )
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        if data.get("ok"):
            print(data.get("text", ""))
            return True, 0
        print(data.get("error") or "平台工具调用未通过。", file=sys.stderr)
        return True, 1
    except urllib.error.HTTPError as exc:
        try:
            err_body = json.loads(exc.read().decode("utf-8", errors="replace"))
            msg = err_body.get("error") or str(exc)
        except Exception:
            msg = str(exc)
        print(msg, file=sys.stderr)
        return True, 1
    except Exception:
        return False, 0

def cmd_groups_overview(args) -> int:
    inc_arch = "--all" in args or "--archived" in args
    handled, code = _call_gateway("groups_overview", {"include_archived": inc_arch})
    if handled:
        return code
    print("当前未连接到实时平台网关，无法读取全平台协作组总览。", file=sys.stderr)
    return 1

def cmd_group_detail(args) -> int:
    ref = " ".join(args).strip()
    handled, code = _call_gateway("group_detail", {"group_ref": ref})
    if handled:
        return code
    print("当前未连接到实时平台网关，无法读取协作组详情。", file=sys.stderr)
    return 1

def cmd_group_messages(args) -> int:
    if not args:
        print("用法: unitable-tool group-messages <群名或编号> [消息编号范围或关键词]", file=sys.stderr)
        return 1
    ref = args[0].strip()
    rest = " ".join(args[1:]).strip()
    payload = {"group_ref": ref}
    if rest:
        if re.match(r"^#?\\d+(?:\\s*[-~]\\s*#?\\d+)?$", rest):
            payload["range_expr"] = rest
        else:
            payload["keyword"] = rest
    handled, code = _call_gateway("group_messages", payload)
    if handled:
        return code
    print("当前未连接到实时平台网关，无法读取目标协作组消息。", file=sys.stderr)
    return 1

def cmd_search_groups(args) -> int:
    q = " ".join(a for a in args if a != "--active-only").strip()
    if not q:
        print("用法: unitable-tool search-groups <关键词>", file=sys.stderr)
        return 1
    handled, code = _call_gateway("search_groups", {"query": q, "include_archived": "--active-only" not in args})
    if handled:
        return code
    print("当前未连接到实时平台网关，无法跨协作组搜索。", file=sys.stderr)
    return 1

def cmd_group_files(args) -> int:
    if not args:
        print("用法: unitable-tool group-files <群名或编号> [子目录]", file=sys.stderr)
        return 1
    ref = args[0].strip()
    subdir = " ".join(args[1:]).strip()
    payload = {"group_ref": ref}
    if subdir:
        payload["subdir"] = subdir
    handled, code = _call_gateway("group_files", payload)
    if handled:
        return code
    print("当前未连接到实时平台网关，无法列出协作组文件。", file=sys.stderr)
    return 1

def cmd_read_group_file(args) -> int:
    if len(args) < 2:
        print("用法: unitable-tool read-group-file <群名或编号> <相对路径> [--sheet 表名] [--start 起始行] [--limit 行数]", file=sys.stderr)
        return 1
    ref = args[0].strip()
    rel_p = args[1].strip()
    sheet = ""
    start = 0
    limit = 120
    i = 2
    while i < len(args):
        if args[i] == "--sheet" and i + 1 < len(args):
            sheet = args[i + 1]
            i += 2
        elif args[i] == "--start" and i + 1 < len(args):
            start = max(0, int(args[i + 1]))
            i += 2
        elif args[i] == "--limit" and i + 1 < len(args):
            limit = max(1, min(300, int(args[i + 1])))
            i += 2
        else:
            i += 1
    handled, code = _call_gateway(
        "read_group_file",
        {"group_ref": ref, "rel_path": rel_p, "sheet": sheet, "start": start, "limit": limit},
    )
    if handled:
        return code
    print("当前未连接到实时平台网关，无法只读查看协作组文件。", file=sys.stderr)
    return 1

def cmd_ext_inbox(args) -> int:
    limit = 10
    kw = ""
    if args:
        if args[0].isdigit():
            limit = max(1, min(50, int(args[0])))
            kw = " ".join(args[1:]).strip()
        else:
            kw = " ".join(args).strip()
    handled, code = _call_gateway("ext_inbox", {"limit": limit, "keyword": kw})
    if handled:
        return code
    snap = TOOLKIT_DIR / "ext_inbox_snapshot.json"
    if not snap.exists():
        print("当前协作组未授权外部软件收件箱，或暂无近期外部来信。")
        return 0
    try:
        rows = json.loads(snap.read_text(encoding="utf-8"))
    except Exception:
        rows = []
    kw_low = kw.lower()
    if kw_low:
        rows = [
            r
            for r in rows
            if kw_low in str(r.get("text") or "").lower()
            or kw_low in str(r.get("sender_label") or "").lower()
            or kw_low in str(r.get("sender_id") or "").lower()
        ]
    rows = rows[:limit]
    if not rows:
        print("未查到匹配的外部软件收件箱消息。")
        return 0
    for r in rows:
        print(f"[{r.get('created_at','')}] ({r.get('connector_id','wechat')}) {r.get('sender_label') or r.get('sender_id')} [{r.get('status','')}]: {r.get('text','')}")
    return 0

def cmd_ext_jobs(args) -> int:
    limit = 15
    if args and args[0].isdigit():
        limit = max(1, min(50, int(args[0])))
    handled, code = _call_gateway("ext_jobs", {"limit": limit})
    if handled:
        return code
    print("当前未连接到实时平台网关，无法读取外部网页任务状态。", file=sys.stderr)
    return 1

def _load_p2_mod():
    if UNITABLE_APP_ROOT and not UNITABLE_APP_ROOT.startswith("__UNITABLE_") and UNITABLE_APP_ROOT not in sys.path:
        sys.path.insert(0, UNITABLE_APP_ROOT)
    from unitable import platform_tools_p2 as p2
    return p2

def cmd_extract_doc(args) -> int:
    if not args:
        print("用法: unitable-tool extract-doc <相对路径> [--sheet 表名] [--start 起始行] [--limit 行数]", file=sys.stderr)
        return 1
    rel_path = args[0]
    sheet = ""
    start = 0
    limit = 80
    i = 1
    while i < len(args):
        if args[i] == "--sheet" and i + 1 < len(args):
            sheet = args[i + 1]
            i += 2
        elif args[i] == "--start" and i + 1 < len(args):
            start = int(args[i + 1])
            i += 2
        elif args[i] == "--limit" and i + 1 < len(args):
            limit = int(args[i + 1])
            i += 2
        else:
            i += 1
    if _is_blocked_blind_path(rel_path):
        print("目标路径超出工作区允许范围或处于盲测隔离保护目录，已拒绝读取。", file=sys.stderr)
        return 1
    handled, code = _call_gateway("extract_doc", {"rel_path": rel_path, "sheet": sheet, "start": start, "limit": limit})
    if handled:
        return code
    try:
        p2 = _load_p2_mod()
        res = p2.extract_workspace_document(UNITABLE_DIR.parent, rel_path, sheet=sheet, start=start, limit=limit)
        print(f"# 文档解析：{res.get('rel_path')}（类型：{res.get('kind')}）")
        if res.get("sheets"):
            print(f"工作表：{', '.join(res['sheets'])}（当前：{res.get('active_sheet')}）")
        print(res.get("text", ""))
        return 0
    except Exception as exc:
        print(f"文档解析失败：{exc}", file=sys.stderr)
        return 1

def cmd_calc(args) -> int:
    if not args:
        print('用法: unitable-tool calc "<算术或统计表达式>"', file=sys.stderr)
        return 1
    handled, code = _call_gateway("calc", {"expr": " ".join(args)})
    if handled:
        return code
    try:
        p2 = _load_p2_mod()
        res = p2.safe_evaluate_calc(" ".join(args))
        print(f"{res['expr']} = {res['formatted']}")
        return 0
    except Exception as exc:
        print(f"计算未通过：{exc}", file=sys.stderr)
        return 1

def cmd_calc_col(args) -> int:
    if len(args) < 2:
        print("用法: unitable-tool calc-col <相对路径> <列名或序号> [--sheet 表名]", file=sys.stderr)
        return 1
    rel_path = args[0]
    col = args[1]
    sheet = ""
    if "--sheet" in args:
        idx = args.index("--sheet")
        if idx + 1 < len(args):
            sheet = args[idx + 1]
    if _is_blocked_blind_path(rel_path):
        print("目标路径超出工作区允许范围或处于盲测隔离保护目录，已拒绝读取。", file=sys.stderr)
        return 1
    handled, code = _call_gateway("calc_col", {"rel_path": rel_path, "column": col, "sheet": sheet})
    if handled:
        return code
    try:
        p2 = _load_p2_mod()
        res = p2.summarize_table_column(UNITABLE_DIR.parent, rel_path, col, sheet=sheet)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(f"列汇总失败：{exc}", file=sys.stderr)
        return 1

def cmd_snapshot_list() -> int:
    handled, code = _call_gateway("snapshot_list", {})
    if handled:
        return code
    try:
        p2 = _load_p2_mod()
        items = p2.list_workspace_checkpoints(UNITABLE_DIR.parent, limit=20)
        if not items:
            print("当前工作区暂无命名安全快照。")
            return 0
        for it in items:
            print(f"- {it['id']} | {it.get('label','')} | {it.get('file_count',0)} 个文件 | {it.get('created_at','')} (by {it.get('actor','')})")
        return 0
    except Exception as exc:
        print(f"读取快照列表失败：{exc}", file=sys.stderr)
        return 1

def cmd_search_memory(args) -> int:
    q_raw = " ".join(args).strip()
    kw = q_raw.lower()
    if not kw:
        print("用法: unitable-tool search-memory <关键词>", file=sys.stderr)
        return 1
    handled, code = _call_gateway("search_memory", {"query": q_raw, "scope": "all"})
    if handled:
        return code
    hits = []
    scan_roots = [TOOLKIT_DIR / "prefs", UNITABLE_DIR / "wiki"]
    for sr in scan_roots:
        if not sr.exists():
            continue
        for fp in sorted(sr.rglob("*.md")):
            for lno, ln in enumerate(fp.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if kw in ln.lower():
                    hits.append(f"{fp.relative_to(UNITABLE_DIR.parent).as_posix()}:{lno}: {ln.strip()[:160]}")
                    if len(hits) >= 20:
                        break
    for lg in sorted(UNITABLE_DIR.glob("群聊记录-*.md")):
        for lno, ln in enumerate(lg.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if kw in ln.lower():
                hits.append(f"{lg.relative_to(UNITABLE_DIR.parent).as_posix()}:{lno}: {ln.strip()[:160]}")
                if len(hits) >= 25:
                    break
    print("\\n".join(hits) if hits else f"未在偏好、项目百科或本组记录中搜到「{' '.join(args)}」。")
    return 0

def main() -> int:
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help", "list"):
        idx = TOOLKIT_DIR / "INDEX.md"
        print(idx.read_text(encoding="utf-8") if idx.exists() else "未找到 INDEX.md")
        return 0
    sub = args[0]
    if sub == "spec" and len(args) >= 2:
        q_raw = args[1].strip()
        if not _is_safe_rel_name(q_raw):
            print("说明文件名称非法（禁止跨目录或绝对路径）。", file=sys.stderr)
            return 1
        q = q_raw.replace("_", "-")
        for cand in [TOOLKIT_DIR / q, TOOLKIT_DIR / "ui" / f"{q}.md", TOOLKIT_DIR / "tools" / f"{q}.md"]:
            if _is_inside_dir(cand, TOOLKIT_DIR) and cand.exists() and cand.is_file():
                print(cand.read_text(encoding="utf-8"))
                return 0
        print(f"未找到说明文件 {args[1]}，请运行 unitable-tool list 查看文件名。", file=sys.stderr)
        return 1
    if sub == "models":
        mf = TOOLKIT_DIR / "models_summary.md"
        print(mf.read_text(encoding="utf-8") if mf.exists() else "暂无模型实用信息速查表。")
        return 0
    if sub == "assets":
        af = TOOLKIT_DIR / "checklists" / "CHECKLISTS_INDEX.md"
        txt = af.read_text(encoding="utf-8") if af.exists() else ""
        if len(args) >= 2 and txt:
            q = args[1].strip().lower()
            filtered = [ln for ln in txt.splitlines() if ln.startswith("#") or ln.startswith("| 编号") or ln.startswith("| ID") or ln.startswith("| :---") or q in ln.lower()]
            print("\\n".join(filtered))
        else:
            print(txt or "暂无 Skills 索引。")
        return 0
    if sub == "read-asset" and len(args) >= 2:
        q = args[1].strip()
        if not _is_safe_rel_name(q):
            print("Skill 编号非法（禁止跨目录或绝对路径）。", file=sys.stderr)
            return 1
        def _log_read(skill_ref: str) -> None:
            try:
                with (TOOLKIT_DIR / ".read_skills.jsonl").open("a", encoding="utf-8") as rf:
                    rf.write(json.dumps({"skill": skill_ref}, ensure_ascii=False) + "\\n")
            except Exception:
                pass
        handled, code = _call_gateway("toolkit_read_asset", {"asset_id": q})
        if handled and code == 0:
            _log_read(q)
            return 0
        sk_dir = TOOLKIT_DIR / "skills"
        for sk_cand in [sk_dir / q / "SKILL.md"] + list(sk_dir.glob(f"*{q}*/SKILL.md")):
            if _is_inside_dir(sk_cand, sk_dir) and sk_cand.exists() and sk_cand.is_file():
                _log_read(sk_cand.parent.name)
                print(sk_cand.read_text(encoding="utf-8"))
                return 0
        chk_dir = TOOLKIT_DIR / "checklists"
        for cand in [chk_dir / f"{q}.md"] + list(chk_dir.glob(f"*{q}*.md")):
            if _is_inside_dir(cand, chk_dir) and cand.exists() and cand.is_file() and cand.name != "CHECKLISTS_INDEX.md":
                _log_read(cand.stem)
                print(cand.read_text(encoding="utf-8"))
                return 0
        print(f"未找到 Skill {q}，请先运行 unitable-tool assets 查看编号。", file=sys.stderr)
        return 1
    if sub == "read-messages" and len(args) >= 2:
        return cmd_read_messages(args[1])
    if sub == "search-history" and len(args) >= 2:
        return cmd_search_history(" ".join(args[1:]))
    if sub == "groups-overview":
        return cmd_groups_overview(args[1:])
    if sub == "group-detail":
        return cmd_group_detail(args[1:])
    if sub == "group-messages":
        return cmd_group_messages(args[1:])
    if sub == "search-groups":
        return cmd_search_groups(args[1:])
    if sub == "group-files":
        return cmd_group_files(args[1:])
    if sub == "read-group-file":
        return cmd_read_group_file(args[1:])
    if sub == "ext-inbox":
        return cmd_ext_inbox(args[1:])
    if sub == "ext-jobs":
        return cmd_ext_jobs(args[1:])
    if sub == "extract-doc":
        return cmd_extract_doc(args[1:])
    if sub == "calc":
        return cmd_calc(args[1:])
    if sub == "calc-col":
        return cmd_calc_col(args[1:])
    if sub == "snapshot-list":
        return cmd_snapshot_list()
    if sub == "search-memory":
        return cmd_search_memory(args[1:])
    if sub in ("validate", "emit") and len(args) >= 2:
        raw = args[1]
        try:
            parsed = json.loads(raw)
        except Exception as exc:
            print(f"JSON 解析失败: {exc}", file=sys.stderr)
            return 1
        items = parsed if isinstance(parsed, list) else [parsed]
        for it in items:
            ok, msg = validate_obj(it)
            if not ok:
                print(f"校验未通过：{msg}", file=sys.stderr)
                return 1
        if sub == "emit":
            env_out = (os.environ.get("UNITABLE_OUTBOX_FILE") or os.environ.get("UNITABLE_OUTBOX_FILE") or "").strip()
            default_ob = "" if UNITABLE_OUTBOX_NAME.startswith("__UNITABLE_") else UNITABLE_OUTBOX_NAME.strip()
            if env_out:
                cand_ob = pathlib.Path(env_out)
                outbox = cand_ob if _is_inside_dir(cand_ob, TOOLKIT_DIR) else (TOOLKIT_DIR / ".outbox.jsonl")
            elif default_ob and _is_safe_rel_name(default_ob):
                outbox = TOOLKIT_DIR / default_ob
            else:
                outbox = TOOLKIT_DIR / ".outbox.jsonl"
            with outbox.open("a", encoding="utf-8") as f:
                for it in items:
                    f.write(json.dumps(it, ensure_ascii=False) + "\\n")
            print(f"已校验并提交 {len(items)} 项组件/工具请求（本轮回复结束后由平台自动渲染或执行）。")
        else:
            print("JSON 格式校验通过。")
        return 0
    print("支持的子命令: list | spec <名称> | models | assets [关键词] | read-asset <编号> | read-messages <编号范围> | search-history <关键词> | groups-overview [--all] | group-detail <群名或ID> | group-messages <群名或ID> [范围或关键词] | search-groups <关键词> | group-files <群名或ID> [子目录] | read-group-file <群名或ID> <相对路径> | ext-inbox | ext-jobs | extract-doc | calc | calc-col | snapshot-list | search-memory | validate '<json>' | emit '<json>'", file=sys.stderr)
    return 1

if __name__ == "__main__":
    raise SystemExit(main())
'''


def _write_if_changed(path: pathlib.Path, content: str, executable: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        try:
            if path.read_text(encoding="utf-8") == content:
                if executable and not os.access(path, os.X_OK):
                    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                return
        except Exception:
            pass
    path.write_text(content, encoding="utf-8")
    if executable:
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def build_toolkit_index_markdown(
    has_pref_topics: bool = False,
    *,
    disabled_ui_tools: list[str] | None = None,
    authorized_external_tools: list[str] | None = None,
    scope_kind: str = "group_isolated",
) -> str:
    disabled_set = {str(x).strip() for x in (disabled_ui_tools or []) if str(x).strip()}
    active_ui = [w for w in ALL_UI_WIDGET_SPECS if w["id"] not in disabled_set]
    ui_rows = "\n".join(
        f"| `{w['id']}` | {w['title']} | All roles | `.unitable/toolkit/{w['file']}` | {w['summary']} |"
        for w in active_ui
    ) or "| _(none)_ | All optional UI widgets are disabled in Settings | - | - | - |"
    role_label_map = {
        ("owner", "pm", "worker"): "All roles",
        ("owner", "pm"): "Owner / PM",
        ("owner",): "Owner only",
    }
    tool_rows = "\n".join(
        f"| `{t['id']}` | {t['title']} | {role_label_map.get(tuple(t['roles']), 'Role-gated')} | `.unitable/toolkit/{t['file']}` | {t['summary']} |"
        for t in ALL_PLATFORM_TOOL_SPECS
    )
    butler_scope_sec = (
        "\n## 2.5 Global Control Scope Commands (Global Butler · Live Read-Only Gateway)\n\n"
        "- `python3 .unitable/toolkit/bin/unitable-tool groups-overview [--all]` — live status table of active (or all) collaboration groups.\n"
        "- `python3 .unitable/toolkit/bin/unitable-tool group-detail <groupNameOrId>` — live plan steps, PM board, pending cards, members, deliverables, consensus & wiki index (wakes no member).\n"
        "- `python3 .unitable/toolkit/bin/unitable-tool group-messages <groupNameOrId> [rangeOrKw]` — verbatim message slice from active or archived group.\n"
        "- `python3 .unitable/toolkit/bin/unitable-tool search-groups <keyword>` — search across active and archived groups.\n"
        "- `python3 .unitable/toolkit/bin/unitable-tool group-files <groupNameOrId> [subdir]` — list deliverables and readable files inside a collaboration group (read-only).\n"
        "- `python3 .unitable/toolkit/bin/unitable-tool read-group-file <groupNameOrId> <relPath> [--start 0] [--limit 120]` — read a deliverable or workspace file in paginated chunks without truncation (read-only).\n"
        "- Cross-group confirmed actions (`send_message` | `pause_all` | `resume`): emit a `butler_dispatch_card` block so the user confirms before execution.\n"
        "- Permission change proposals (`member_perm` | `direct_contact` | `external_tool`, mandatory user confirmation with temporary one-turn or persistent option): emit `request_permission_change`.\n"
        "- Clear, unambiguous direct relay or inquiry to a specific Group Owner (group-visible audit trail, max 2 turns, auto-queued if owner busy): emit a `butler_message_owner` block (`{\"type\":\"butler_message_owner\",\"targetGroup\":\"群名或ID\",\"intent\":\"relay\"|\"query\"|\"confirm\",\"text\":\"转达或询问内容\"}`).\n"
        if scope_kind == "global_control"
        else ""
    )
    auth_ext_set = {str(x).strip() for x in (authorized_external_tools or []) if str(x).strip()}
    known_ext_ids = {e["id"] for e in EXTERNAL_TOOL_SPECS}
    active_ext = [e for e in EXTERNAL_TOOL_SPECS if e["id"] in auth_ext_set]
    for custom_ext_id in sorted(auth_ext_set - known_ext_ids):
        active_ext.append(
            {
                "id": custom_ext_id,
                "title": f"{custom_ext_id} (External Web Tool)",
                "file": "tools/external-web-tool.md",
                "summary": "Submit async web tool task (`external_web_tool_run`) with live job card monitoring and `ext_jobs` status lookup.",
            }
        )
    if active_ext:
        ext_rows = "\n".join(
            f"| `{e['id']}` | {e['title']} | Authorized scope | `.unitable/toolkit/{e['file']}` | {e['summary']} |"
            for e in active_ext
        )
        ext_sec = (
            "\n## 3. Authorized External Software Tools (Current Scope Only · Risk-Gated)\n\n"
            "| Connector ID | Software | Scope | Spec File | Capability & Safety Summary |\n"
            "| :--- | :--- | :--- | :--- | :--- |\n"
            f"{ext_rows}\n"
        )
    else:
        ext_sec = (
            "\n## 3. Authorized External Software Tools (Current Scope Only)\n"
            "- No external software tools are currently authorized for this scope (manage bindings and group access in Settings -> Tools -> External Software Tools).\n"
        )
    pref_sec = (
        "\n## 4. User Preference Topic Files (Optional · Read Only When Relevant)\n"
        "- Index: `.unitable/toolkit/prefs/PREFS_INDEX.md` (consult only when working in a matching specialty area).\n"
        if has_pref_topics
        else ""
    )
    return f"""# UniTable Workspace Tools Index (Frontend UI + Platform Collaboration + External Software · {TOOLKIT_VERSION})

> **Progressive Lookup Rule**: Do not read spec files during routine discussion or direct edits. Open only the specific single-page `.md` spec below when you decide to render a frontend UI widget or invoke a platform/external tool.
> **Applicability vs. Hard Boundaries**: Examples and applicability notes in each spec are **advisory suggestions, not mandatory scenario restrictions**—use any available UI widget or tool whenever it makes communication clearer or saves the user typing. Only rules explicitly marked as **Hard boundaries** are enforced constraints.
> **Language & Schema Rule**: Write all natural-language replies and all user-visible JSON fields (`title`, `prompt`, `summary`, `label`, `options`, `detail`, `reason`, `question`, `text`, etc.) in plain everyday Chinese. Keep every `type` and JSON key in exact camelCase verbatim as documented—never invent new `type` names or convert keys to `snake_case`.

## 1. Frontend Interactive UI Tools (Zero External Side Effects · Available to All Roles)

| Widget ID | Capability | Scope | Spec File | Applicability Summary (Advisory) |
| :--- | :--- | :--- | :--- | :--- |
{ui_rows}

*(Status notices also support `notice_bar` (`level`: `"info"`|`"important"`|`"warn"`, `summary`, `detail?`). Owner-only collaboration cards also include `disagree_card` — see `.unitable/toolkit/tools/isolated-comparison.md` — and `summary_notice` (`{{"type":"summary_notice","summary":"...","detail":"...","level":"info"|"important"|"warn"}}`).)*

## 2. Platform Collaboration & Knowledge Tools (Internal State · Role-Gated)

| Tool ID | Capability | Allowed Roles | Spec File | Applicability Summary (Advisory) |
| :--- | :--- | :--- | :--- | :--- |
{tool_rows}
{butler_scope_sec}{ext_sec}{pref_sec}
## 5. Two Ways to Invoke (Pick Either)

1. **Fenced JSON block (works for all roles, including `read`-only and `api_only` members)**: Append a ```` ```unitable-ui ```` or ```` ```unitable-action ```` JSON block at the end of your reply.
2. **CLI validation & submit (available to local `native_app` members, including `read`-only roles via the platform safe allowlist; `api_only` members use option 1)**: Run `python3 .unitable/toolkit/bin/unitable-tool emit '<json>'` (or `validate '<json>'` first); missing required fields return immediate feedback.
"""


def sync_workspace_toolkit(
    folder_path: str,
    prefs: dict[str, Any] | None = None,
    custom_checklists: list[dict[str, Any]] | None = None,
    models_summary_md: str = "",
    *,
    disabled_ui_tools: list[str] | None = None,
    disabled_skills: list[str] | None = None,
    data_dir: str | pathlib.Path | None = None,
    authorized_external_tools: list[str] | None = None,
    external_inbox_snapshot: list[dict[str, Any]] | None = None,
    scope_kind: str = "group_isolated",
    gateway_url: str = "",
    scope_token_file: str = "",
    member_id: str = "",
    denied_subpaths: list[str] | None = None,
) -> None:
    """Ensure `<folder_path>/.unitable/toolkit/` has up-to-date progressive disclosure docs, checklists & CLI."""
    if not folder_path:
        return
    root = pathlib.Path(folder_path).expanduser().resolve()
    if not root.exists():
        root.mkdir(parents=True, exist_ok=True)
    tk_root = root / ".unitable" / "toolkit"

    prefs_dict = prefs or {}
    topics = list(prefs_dict.get("topics_en") or prefs_dict.get("topics") or [])
    fixed_rules = list(prefs_dict.get("fixed_rules_en") or prefs_dict.get("fixed_rules") or [])
    has_topics = bool(topics or fixed_rules)

    auth_ext = [str(x).strip() for x in (authorized_external_tools or []) if str(x).strip()]
    _write_if_changed(
        tk_root / "INDEX.md",
        build_toolkit_index_markdown(
            has_pref_topics=has_topics,
            disabled_ui_tools=disabled_ui_tools,
            authorized_external_tools=auth_ext,
            scope_kind=scope_kind,
        ),
    )
    for w in ALL_UI_WIDGET_SPECS:
        _write_if_changed(tk_root / w["file"], w["doc"])
    for t in ALL_PLATFORM_TOOL_SPECS:
        _write_if_changed(tk_root / t["file"], t["doc"])
    for ext_spec in EXTERNAL_TOOL_SPECS:
        ext_path = tk_root / ext_spec["file"]
        if ext_spec["id"] in auth_ext:
            _write_if_changed(ext_path, ext_spec["doc"])
        elif ext_path.exists():
            try:
                ext_path.unlink()
            except Exception:
                pass
    inbox_snap_path = tk_root / "ext_inbox_snapshot.json"
    if auth_ext and external_inbox_snapshot is not None:
        _write_if_changed(inbox_snap_path, json.dumps(external_inbox_snapshot[:50], ensure_ascii=False, indent=2))
    elif inbox_snap_path.exists():
        try:
            inbox_snap_path.unlink()
        except Exception:
            pass
    app_root_str = str(pathlib.Path(__file__).resolve().parent.parent)
    denied_json = json.dumps([str(x) for x in (denied_subpaths or []) if str(x).strip()], ensure_ascii=False)
    safe_mid = re.sub(r"[^a-zA-Z0-9_-]", "_", (member_id or "").strip())[:36]
    per_member_ob = f".outbox-{safe_mid}.jsonl" if safe_mid else ".outbox.jsonl"

    def _render_cli(tok_f: str, ob_name: str) -> str:
        return (
            _UNITABLE_TOOL_CLI_SOURCE.replace('"__UNITABLE_APP_ROOT__"', json.dumps(app_root_str), 1)
            .replace('"__UNITABLE_GATEWAY_URL__"', json.dumps((gateway_url or "").strip()), 1)
            .replace('"__UNITABLE_SCOPE_TOKEN_FILE__"', json.dumps((tok_f or "").strip()), 1)
            .replace('"__UNITABLE_OUTBOX_NAME__"', json.dumps(ob_name), 1)
            .replace('"""__UNITABLE_DENIED_SUBPATHS_JSON__"""', json.dumps(denied_json), 1)
        )

    # Always keep default `unitable-tool` updated; when `member_id` is provided, also emit an isolated
    # per-member binary (`unitable-tool-<member_id>`) pinned to that member's scope token & outbox file.
    _write_if_changed(tk_root / "bin" / "unitable-tool", _render_cli(scope_token_file, ".outbox.jsonl"), executable=True)
    if safe_mid:
        _write_if_changed(
            tk_root / "bin" / f"unitable-tool-{safe_mid}",
            _render_cli(scope_token_file, per_member_ob),
            executable=True,
        )

    # Sync built-in + custom skills BOTH as DeepSeek Harness compatible `.unitable/toolkit/skills/<name>/SKILL.md`
    # AND `.unitable/toolkit/checklists/<id>.md` compatibility files (`S19-v0.1` Ch 2)
    from .skills_engine import discover_all_skills, render_dsh_skill_markdown, to_dsh_kebab_name

    disabled_skill_set = {str(x).strip().lower() for x in (disabled_skills or []) if str(x).strip()}
    all_chks = list(BUILTIN_CHECKLISTS) + [c for c in (custom_checklists or []) if c.get("kind", "checklist") == "checklist"]
    chk_rows = [
        "# Available Skills & Checklists Index (read `.unitable/toolkit/skills/<name>/SKILL.md` or run `unitable-tool read-asset <name-or-id>`)\n",
        "| ID / Name | Title | Source | Required Capabilities | Summary / When to Use |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ]
    seen_index_names: set[str] = set()
    for chk in all_chks:
        cid = str(chk.get("id") or chk.get("slug") or "")
        kebab_name = to_dsh_kebab_name(str(chk.get("slug") or chk.get("name") or cid), fallback="unitable-skill")
        if cid.lower() in disabled_skill_set or kebab_name.lower() in disabled_skill_set:
            continue
        caps = ",".join(chk.get("required_capabilities") or ["text_only"])
        ctitle = chk.get("title_en") or chk.get("title") or kebab_name
        csummary = chk.get("summary_en") or chk.get("summary") or ""
        chk_rows.append(f"| `{kebab_name}` (`{cid}`) | {ctitle} | Built-in/Custom | `{caps}` | {csummary} |")
        seen_index_names.add(kebab_name.lower())
        _write_if_changed(tk_root / "checklists" / f"{cid}.md", render_checklist_markdown(chk, lang="en"))
        _write_if_changed(tk_root / "skills" / kebab_name / "SKILL.md", render_dsh_skill_markdown(chk))

    try:
        discovered = discover_all_skills(
            workspace_root=str(root),
            data_dir=data_dir,
            custom_checklists=custom_checklists,
            disabled_skills=disabled_skills,
        )
        for dsk in discovered:
            if not dsk.get("enabled", True) or not dsk.get("model_invocable", True):
                continue
            dname = str(dsk.get("name") or "")
            if not dname or dname.lower() in seen_index_names:
                continue
            seen_index_names.add(dname.lower())
            dcaps = ",".join(dsk.get("required_capabilities") or ["text_only"])
            ddesc = str(dsk.get("description") or "").replace("|", " ").replace("\n", " ")[:120]
            chk_rows.append(f"| `{dname}` | {dsk.get('title') or dname} | {dsk.get('source_label','Local')} | `{dcaps}` | {ddesc} |")
    except Exception:
        pass

    _write_if_changed(tk_root / "checklists" / "CHECKLISTS_INDEX.md", "\n".join(chk_rows) + "\n")

    if models_summary_md:
        _write_if_changed(tk_root / "models_summary.md", models_summary_md)

    if has_topics:
        p_lines = ["# User Personal Preferences Index\n"]
        if fixed_rules:
            p_lines.append("## Fixed Baseline Rules (Forbidden Redlines)")
            for r in fixed_rules:
                p_lines.append(f"- {r}")
            p_lines.append("")
        p_sec = (prefs or {}).get("profile_sections") if isinstance(prefs, dict) else None
        if isinstance(p_sec, dict) and p_sec.get("dislikes"):
            p_lines.append("## Dislikes & Pet Peeves")
            for dl in p_sec["dislikes"]:
                p_lines.append(f"- {dl}")
            p_lines.append("")
        if topics:
            p_lines.append("## Specialty Topic Files (Read On Demand)")
            for idx, tp in enumerate(topics, 1):
                title = str(tp.get("title") or f"topic-{idx}").strip()
                slug = re.sub(r'[\\/:*?"<>|\s]+', "-", title)[:28] or f"topic-{idx}"
                fname = f"{idx:02d}-{slug}.md"
                p_lines.append(f"- `{title}` -> `.unitable/toolkit/prefs/{fname}`")
                _write_if_changed(
                    tk_root / "prefs" / fname,
                    f"# Personal Preference Topic: {title}\n\n{str(tp.get('content') or '').strip()}\n",
                )
        _write_if_changed(tk_root / "prefs" / "PREFS_INDEX.md", "\n".join(p_lines) + "\n")


def drain_toolkit_outbox(folder_path: str, member_id: str = "") -> list[dict[str, Any]]:
    """Read and clear any validated items submitted via `unitable-tool emit` during a turn."""
    if not folder_path:
        return []
    tk_dir = pathlib.Path(folder_path).expanduser().resolve() / ".unitable" / "toolkit"
    targets: list[pathlib.Path] = []
    safe_mid = re.sub(r"[^a-zA-Z0-9_-]", "_", (member_id or "").strip())[:36]
    if safe_mid:
        targets.append(tk_dir / f".outbox-{safe_mid}.jsonl")
    targets.append(tk_dir / ".outbox.jsonl")

    items: list[dict[str, Any]] = []
    for outbox in targets:
        if not outbox.exists():
            continue
        try:
            for line in outbox.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict) and obj.get("type"):
                        items.append(obj)
                except Exception:
                    continue
            outbox.unlink(missing_ok=True)
        except Exception:
            pass
    return items


# ==============================================================================
# 5. Schema Repair, Normalization & Universal Widget Builder
# ==============================================================================

UI_WIDGET_TYPES = {
    "choice_card",
    "form_card",
    "checklist_card",
    "matrix_card",
    "rating_card",
    "notice_bar",
    "sandbox_preview",
    "action_confirm_card",
    "diff_review_card",
    "resource_picker_card",
    "data_view_card",
    "plan_card",
}


def build_normalized_widget_card(raw: dict[str, Any], sender_name: str = "") -> dict[str, Any] | None:
    """Normalize any of the 6+1 universal declarative widgets into a clean, safe frontend `card` object."""
    wtype = str(raw.get("type") or raw.get("card_kind") or "").strip()
    if wtype == "choice_card":
        raw_opts = raw.get("options") or []
        opts = []
        for idx, o in enumerate(raw_opts):
            if isinstance(o, str):
                opts.append({"id": f"opt-{idx+1}", "label": o, "summary": "", "pros": "", "cons": "", "recommended": idx == 0})
            elif isinstance(o, dict):
                oid = str(o.get("id") or chr(65 + idx))
                opts.append(
                    {
                        "id": oid,
                        "label": str(o.get("label") or o.get("title") or f"选项 {oid}"),
                        "summary": str(o.get("summary") or o.get("approach") or o.get("detail") or ""),
                        "pros": str(o.get("pros") or ""),
                        "cons": str(o.get("cons") or ""),
                        "recommended": bool(o.get("recommended", False)),
                    }
                )
        if not opts:
            return None
        allow_other = bool(raw.get("allowOther", raw.get("allow_other", True)))
        other_label = str(raw.get("otherLabel") or raw.get("other_label") or "").strip()
        other_summary = str(raw.get("otherSummary") or raw.get("other_summary") or "").strip()
        # Merge redundant trailing "custom input / fill below" placeholder option into the unified custom-direction card
        if allow_other and len(opts) >= 2:
            tail = opts[-1]
            tail_hay = f"{tail.get('label', '')} {tail.get('summary', '')}"
            if re.search(
                r"(?:请在下方|在下方补充|自定义方向|自定义方案|其他想法|其他方向|按我自己的.*?(?:构思|想法|方向|补充)|custom|specify below|other direction)",
                tail_hay,
                re.IGNORECASE,
            ):
                if not other_label:
                    other_label = re.sub(r"[（(]\s*(?:请)?在下方(?:补充|填写|输入).*?[）)]", "", str(tail.get("label") or "")).strip()
                if not other_summary:
                    other_summary = str(tail.get("summary") or "").strip()
                opts = opts[:-1]
        return {
            "card_kind": "choice_card",
            "status": "pending",
            "title": str(raw.get("title") or "请选择方案"),
            "prompt": str(raw.get("prompt") or raw.get("summary") or ""),
            "multi": bool(raw.get("multi", False)),
            "allow_other": allow_other,
            "other_label": other_label or "按我自己的方向",
            "other_summary": other_summary,
            "options": opts,
            "proposer": sender_name,
        }

    if wtype == "form_card":
        raw_fields = raw.get("fields") or []
        fields = []
        for idx, f in enumerate(raw_fields):
            if not isinstance(f, dict):
                continue
            key = str(f.get("key") or f"field_{idx+1}")
            kind = str(f.get("kind") or f.get("type") or "text")
            if kind not in ("text", "select", "checkbox", "textarea", "range"):
                kind = "text"
            fields.append(
                {
                    "key": key,
                    "label": str(f.get("label") or key),
                    "kind": kind,
                    "value": f.get("value", "" if kind not in ("checkbox", "range") else (False if kind == "checkbox" else 15)),
                    "options": [str(x) for x in (f.get("options") or [])],
                    "placeholder": str(f.get("placeholder") or ""),
                    "min": f.get("min", 0),
                    "max": f.get("max", 50),
                    "step": f.get("step", 1),
                    "unit": str(f.get("unit") or "%"),
                }
            )
        if not fields:
            return None
        return {
            "card_kind": "form_card",
            "status": "pending",
            "title": str(raw.get("title") or "参数与配置确认"),
            "summary": str(raw.get("summary") or ""),
            "confirm_label": str(raw.get("confirmLabel") or raw.get("confirm_label") or "确认并继续"),
            "fields": fields,
            "proposer": sender_name,
        }

    if wtype == "checklist_card":
        raw_items = raw.get("items") or []
        items = []
        for idx, it in enumerate(raw_items):
            if isinstance(it, str):
                items.append({"id": f"chk-{idx+1}", "label": it, "detail": "", "checked": True})
            elif isinstance(it, dict):
                items.append(
                    {
                        "id": str(it.get("id") or f"chk-{idx+1}"),
                        "label": str(it.get("label") or it.get("title") or it.get("text") or f"条目 {idx+1}"),
                        "detail": str(it.get("detail") or it.get("reason") or ""),
                        "checked": bool(it.get("checked", True)),
                    }
                )
        if not items:
            return None
        return {
            "card_kind": "checklist_card",
            "status": "pending",
            "title": str(raw.get("title") or "请勾选需执行的条目"),
            "summary": str(raw.get("summary") or ""),
            "confirm_label": str(raw.get("confirmLabel") or raw.get("confirm_label") or "确认所选条目"),
            "items": items,
            "proposer": sender_name,
        }

    if wtype == "matrix_card":
        cols = [
            {
                "id": str(c.get("id") or f"col_{i+1}"),
                "label": str(c.get("label") or c.get("title") or f"方案 {i+1}"),
                "author": str(c.get("author") or ""),
                "recommended": bool(c.get("recommended", False)),
            }
            for i, c in enumerate(raw.get("columns") or [])
            if isinstance(c, dict)
        ]
        rows = [
            {
                "dimension": str(r.get("dimension") or r.get("label") or ""),
                "values": dict(r.get("values") or {}),
            }
            for r in (raw.get("rows") or [])
            if isinstance(r, dict)
        ]
        if not cols or not rows:
            return None
        rec_id = next((c["id"] for c in cols if c["recommended"]), cols[0]["id"])
        return {
            "card_kind": "matrix_card",
            "status": "pending",
            "title": str(raw.get("title") or "多方案对比选择"),
            "columns": cols,
            "rows": rows,
            "recommended_id": rec_id,
            "reason": str(raw.get("reason") or ""),
            "proposer": sender_name,
        }

    if wtype == "rating_card":
        max_s = int(raw.get("maxScore") or raw.get("max_score") or 5)
        max_s = 10 if max_s > 6 else 5
        return {
            "card_kind": "rating_card",
            "status": "pending",
            "question": str(raw.get("question") or raw.get("title") or "请为当前结果打分"),
            "max_score": max_s,
            "low_label": str(raw.get("lowLabel") or raw.get("low_label") or "1 分（需重做）"),
            "high_label": str(raw.get("highLabel") or raw.get("high_label") or f"{max_s} 分（很满意）"),
            "proposer": sender_name,
        }

    if wtype == "notice_bar":
        lvl = str(raw.get("level") or "info")
        if lvl not in ("info", "important", "warn"):
            lvl = "info"
        return {
            "card_kind": "notice",
            "level": lvl,
            "summary": str(raw.get("summary") or raw.get("title") or "状态提示"),
            "detail": str(raw.get("detail") or ""),
        }

    if wtype == "sandbox_preview":
        rel_p = str(raw.get("relPath") or raw.get("rel_path") or "").strip()
        html_raw = str(raw.get("html") or "").strip()
        if not rel_p and not html_raw:
            return None
        return {
            "card_kind": "sandbox_preview",
            "status": "ready",
            "title": str(raw.get("title") or "交互预览小画布"),
            "summary": str(raw.get("summary") or ""),
            "rel_path": rel_p,
            "html": html_raw[:60000],
            "proposer": sender_name,
        }

    if wtype == "action_confirm_card":
        raw_ef = raw.get("editableFields") or raw.get("editable_fields") or []
        e_fields = []
        for idx, f in enumerate(raw_ef):
            if not isinstance(f, dict):
                continue
            fk = str(f.get("kind") or f.get("type") or "text")
            if fk not in ("text", "textarea", "select"):
                fk = "text"
            e_fields.append(
                {
                    "key": str(f.get("key") or f"field_{idx+1}"),
                    "label": str(f.get("label") or f.get("key") or f"字段 {idx+1}"),
                    "kind": fk,
                    "value": str(f.get("value") or ""),
                    "options": [str(x) for x in (f.get("options") or [])],
                }
            )
        r_lvl = str(raw.get("riskLevel") or raw.get("risk_level") or "external_send").strip()
        if r_lvl not in ("draft", "external_send", "destructive"):
            r_lvl = "external_send"
        return {
            "card_kind": "action_confirm_card",
            "status": "pending",
            "title": str(raw.get("title") or "请确认即将执行的操作"),
            "target_app": str(raw.get("targetApp") or raw.get("target_app") or ""),
            "recipient": str(raw.get("recipient") or ""),
            "action_summary": str(raw.get("actionSummary") or raw.get("action_summary") or raw.get("summary") or ""),
            "risk_level": r_lvl,
            "body_text": str(raw.get("bodyText") or raw.get("body_text") or raw.get("text") or ""),
            "editable_fields": e_fields,
            "allow_draft_save": bool(raw.get("allowDraftSave", raw.get("allow_draft_save", False))),
            "confirm_label": str(raw.get("confirmLabel") or raw.get("confirm_label") or "确认执行"),
            "proposer": sender_name,
        }

    if wtype == "diff_review_card":
        raw_hunks = raw.get("hunks") or []
        hunks = []
        for idx, hk in enumerate(raw_hunks):
            if not isinstance(hk, dict):
                continue
            hunks.append(
                {
                    "id": str(hk.get("id") or f"hunk-{idx+1}"),
                    "heading": str(hk.get("heading") or hk.get("title") or f"改动块 {idx+1}"),
                    "before": str(hk.get("before") or ""),
                    "after": str(hk.get("after") or ""),
                    "note": str(hk.get("note") or ""),
                }
            )
        if not hunks:
            return None
        return {
            "card_kind": "diff_review_card",
            "status": "pending",
            "title": str(raw.get("title") or "局部改动逐块审阅"),
            "summary": str(raw.get("summary") or ""),
            "source_label": str(raw.get("sourceLabel") or raw.get("source_label") or ""),
            "hunks": hunks[:40],
            "proposer": sender_name,
        }

    if wtype == "resource_picker_card":
        mode = str(raw.get("mode") or "workspace_files").strip()
        if mode not in ("workspace_files", "candidate_list", "upload_request"):
            mode = "workspace_files"
        raw_items = raw.get("items") or []
        items = []
        for idx, it in enumerate(raw_items):
            if isinstance(it, str):
                items.append({"id": f"res-{idx+1}", "label": it, "path": it, "detail": "", "checked": False})
            elif isinstance(it, dict):
                items.append(
                    {
                        "id": str(it.get("id") or f"res-{idx+1}"),
                        "label": str(it.get("label") or it.get("title") or it.get("path") or f"条目 {idx+1}"),
                        "path": str(it.get("path") or ""),
                        "detail": str(it.get("detail") or it.get("summary") or ""),
                        "checked": bool(it.get("checked", False)),
                    }
                )
        return {
            "card_kind": "resource_picker_card",
            "status": "pending",
            "title": str(raw.get("title") or "请选择参考文件或资料"),
            "prompt": str(raw.get("prompt") or raw.get("summary") or ""),
            "mode": mode,
            "multi": bool(raw.get("multi", True)),
            "filter_hint": str(raw.get("filterHint") or raw.get("filter_hint") or ""),
            "items": items[:100],
            "proposer": sender_name,
        }

    if wtype == "plan_card":
        from .plan_engine import build_plan_card_payload

        return build_plan_card_payload(
            title=str(raw.get("title") or "任务计划"),
            level=int(raw.get("level") or raw.get("depth") or 2),
            mode=str(raw.get("mode") or "plan"),
            author=str(raw.get("author") or sender_name or ""),
            assignee=str(raw.get("assignee") or ""),
            importance=str(raw.get("importance") or "normal"),
            summary=str(raw.get("summary") or ""),
            items=raw.get("items") if isinstance(raw.get("items"), list) else [],
            delta=raw.get("delta") if isinstance(raw.get("delta"), dict) else None,
            item_id=str(raw.get("itemId") or raw.get("item_id") or ""),
            revision_id=str(raw.get("revisionId") or raw.get("revision_id") or ""),
            approval_status=str(raw.get("approvalStatus") or raw.get("approval_status") or "auto_applied"),
            collapsed=bool(raw.get("collapsed", True)),
        )

    if wtype == "data_view_card":
        raw_cols = raw.get("columns") or []
        cols = []
        for idx, c in enumerate(raw_cols):
            if isinstance(c, str):
                cols.append({"key": c, "label": c, "type": "text", "sortable": True})
            elif isinstance(c, dict):
                ck = str(c.get("key") or f"col_{idx+1}")
                cols.append(
                    {
                        "key": ck,
                        "label": str(c.get("label") or c.get("title") or ck),
                        "type": "number" if str(c.get("type") or "") == "number" else "text",
                        "sortable": bool(c.get("sortable", True)),
                    }
                )
        raw_rows = raw.get("rows") or []
        rows = [dict(r) for r in raw_rows[:300] if isinstance(r, dict)]
        if not cols or not rows:
            return None
        chart_raw = raw.get("chart")
        chart_obj = None
        if isinstance(chart_raw, dict) and (chart_raw.get("labelKey") or chart_raw.get("label_key")) and (chart_raw.get("valueKey") or chart_raw.get("value_key")):
            ckind = str(chart_raw.get("kind") or "bar").strip().lower()
            if ckind not in ("bar", "line", "share"):
                ckind = "bar"
            chart_obj = {
                "kind": ckind,
                "label_key": str(chart_raw.get("labelKey") or chart_raw.get("label_key") or ""),
                "value_key": str(chart_raw.get("valueKey") or chart_raw.get("value_key") or ""),
                "title": str(chart_raw.get("title") or ""),
                "unit": str(chart_raw.get("unit") or ""),
            }
        selectable = bool(raw.get("selectable", False))
        return {
            "card_kind": "data_view_card",
            "status": "pending" if selectable else "ready",
            "title": str(raw.get("title") or "数据表格视图"),
            "summary": str(raw.get("summary") or ""),
            "columns": cols[:20],
            "rows": rows,
            "selectable": selectable,
            "exportable": bool(raw.get("exportable", True)),
            "chart": chart_obj,
            "proposer": sender_name,
        }

    return None


# ==============================================================================
# 6. Shared Toolkit Validation, Spec Lookup & Skill Asset Access (`S18-v0.3`)
# ==============================================================================

ACTION_REQUIRED_FIELDS: dict[str, list[str]] = {
    "choice_card": ["title", "options"],
    "form_card": ["title", "fields"],
    "checklist_card": ["title", "items"],
    "matrix_card": ["title", "columns", "rows"],
    "rating_card": ["question"],
    "sandbox_preview": ["title"],
    "action_confirm_card": ["title"],
    "diff_review_card": ["title", "hunks"],
    "resource_picker_card": ["title"],
    "data_view_card": ["title", "columns", "rows"],
    "notice_bar": ["summary"],
    "butler_group_card": ["groupName", "recommendedMembers"],
    "butler_dispatch_card": ["targetGroup"],
    "butler_message_owner": ["targetGroup", "text"],
    "pref_confirm_card": ["items"],
    "butler_scan_card": [],
    "butler_api_key_card": [],
    "butler_wechat_card": [],
    "butler_settings_jump_card": [],
    "opening_card": ["plan"],
    "dispatch_step": ["targetMember", "brief"],
    "stop_member": ["targetMember"],
    "update_plan": ["stepIndex", "status"],
    "plan_upsert_items": ["items"],
    "plan_adjust": ["itemId", "reason"],
    "plan_backlog_add": ["title"],
    "plan_backlog_promote": ["itemId"],
    "plan_reprioritize": ["updates"],
    "plan_review_change": ["itemId", "decision"],
    "plan_card": ["title"],
    "update_member": ["targetMember"],
    "propose_add_member": ["swId", "roleTitle"],
    "propose_plan_step": ["title"],
    "pm_board": ["goalProgress"],
    "disagree_card": ["title", "options"],
    "summary_notice": ["summary"],
    "pref_observation": ["text"],
    "run_isolated_comparison": ["promptBrief"],
    "schedule_followup": ["title", "intervalSec", "maxAttempts", "expectedAction"],
    "resolve_followup": ["action", "summary"],
    "handoff_fresh_session": [],
    "attach_checklists": ["targetMember", "checklistIds"],
    "create_temp_member": ["swId", "roleTitle", "rolePrompt"],
    "declare_deliverables": ["items"],
    "propose_save_asset": ["title", "steps"],
    "wechat_send_message": [],
    "external_web_tool_run": ["toolId", "title", "prompt"],
    "external_web_tool_cancel": ["jobId"],
    "create_snapshot": ["label"],
    "record_memory": ["scope", "text"],
    "contact_user": ["tier", "title", "body", "actionType"],
    "request_permission_change": ["permissionType", "requestedValue", "reason"],
}

_BUTLER_ONLY_ACTIONS = {
    "butler_group_card",
    "butler_dispatch_card",
    "butler_message_owner",
    "pref_confirm_card",
    "butler_scan_card",
    "butler_api_key_card",
    "butler_wechat_card",
    "butler_settings_jump_card",
}
_OWNER_ONLY_ACTIONS = {
    "propose_add_member",
    "update_member",
    "run_isolated_comparison",
    "disagree_card",
    "stop_member",
    "create_temp_member",
}
_COORD_ONLY_ACTIONS = {
    "dispatch_step",
    "update_plan",
    "pm_board",
    "opening_card",
    "plan_backlog_promote",
    "plan_reprioritize",
    "plan_review_change",
}

_ACTION_TO_SPEC_ALIAS: dict[str, str] = {
    "update_plan": "plan_and_board",
    "plan_upsert_items": "plan_and_board",
    "plan_adjust": "plan_and_board",
    "plan_backlog_add": "plan_and_board",
    "plan_backlog_promote": "plan_and_board",
    "plan_reprioritize": "plan_and_board",
    "plan_review_change": "plan_and_board",
    "pm_board": "plan_and_board",
    "propose_plan_step": "plan_and_board",
    "propose_add_member": "team_roster",
    "update_member": "team_roster",
    "pref_observation": "team_roster",
    "disagree_card": "isolated_comparison",
    "run_isolated_comparison": "isolated_comparison",
    "schedule_followup": "followup_check",
    "resolve_followup": "followup_check",
    "handoff_fresh_session": "session_and_assets",
    "attach_checklists": "session_and_assets",
    "create_temp_member": "session_and_assets",
    "declare_deliverables": "deliverables_and_assets",
    "propose_save_asset": "deliverables_and_assets",
    "stop_member": "dispatch_step",
    "create_snapshot": "workspace_snapshot",
    "record_memory": "memory_bridge",
    "wechat_send_message": "wechat_openclaw",
    "external_web_tool_run": "google_flow",
    "external_web_tool_cancel": "google_flow",
}

_BUTLER_SPEC_DOCS: dict[str, str] = {
    "butler_group_card": """# Butler Action: Propose Creating a Collaboration Group (`butler_group_card`)

- **Scope**: Global Butler (`global_control`) only.
- **Fields**:
  - `type` (required): `"butler_group_card"`
  - `groupName` (required): short plain Chinese group name
  - `goal` (required): one clear plain Chinese goal sentence
  - `recommendedMembers` (required): non-empty list of member objects; put the Group Owner (`isOwner: true`, `roleKind: "owner"`) first:
    `{swId, model, effort ("low"|"medium"|"high"), perm ("read"|"write"|"exec"), isOwner, roleKind ("owner"|"pm"|"worker"), workspaceMode ("shared"|"isolated"), roleTitle, checklists?, rolePrompt}`
""",
    "butler_dispatch_card": """# Butler Action: Cross-Group Confirmed Dispatch (`butler_dispatch_card`)

- **Scope**: Global Butler (`global_control`) only. Always requires user confirmation before execution; archived groups are blocked.
- **Fields**:
  - `type` (required): `"butler_dispatch_card"`
  - `targetGroup` (required): target group ID or exact name
  - `operation` (optional): `"send_message"` (default) | `"pause_all"` | `"resume"`
  - `targetMember` (optional): target member name (for `send_message`)
  - `title` (optional): short plain Chinese confirmation title
  - `message` (optional): message body to relay after confirmation
""",
    "butler_message_owner": """# Butler Action: Direct Relay / Inquiry to a Specific Group Owner (`butler_message_owner`)

- **Scope**: Global Butler (`global_control`) only. Leaves a visible audit trail in the target group.
- **Fields**:
  - `type` (required): `"butler_message_owner"`
  - `targetGroup` (required): target group ID or exact name
  - `text` (required): clear plain Chinese message or question for the Group Owner
  - `intent` (optional): `"relay"` (default) | `"query"` | `"confirm"`
""",
    "pref_confirm_card": """# Butler Action: Personal Preference Update Confirmation (`pref_confirm_card`)

- **Scope**: Global Butler (`global_control`) only.
- **Fields**:
  - `type` (required): `"pref_confirm_card"`
  - `title` (optional): short title (default `"个人偏好更新确认"`)
  - `summary_after` (optional): concise updated preference summary
  - `items` (required): non-empty list of `{topic, before, after, reason}`
""",
    "butler_scan_card": """# Butler Action: Local AI Scan & Connection Result Card (`butler_scan_card`)

- **Scope**: Global Butler (`global_control`) only.
- **Fields**:
  - `type` (required): `"butler_scan_card"`
  - `title` (optional): short plain Chinese heading
  - `subtitle` (optional): concise explanation
  - `autoScan` (optional): boolean; if `true`, triggers a fresh local scan when displayed
  - `showApiShortcut` (optional): boolean (default `true`); shows a quick switch to the local API key form
  - `showWechatShortcut` (optional): boolean (default `false`); shows a quick switch to WeChat binding
""",
    "butler_api_key_card": """# Butler Action: Encrypted Local API Quick-Add Card (`butler_api_key_card`)

- **Scope**: Global Butler (`global_control`) only. API keys are submitted directly from the browser to the local server and NEVER enter chat text or LLM prompts.
- **Fields**:
  - `type` (required): `"butler_api_key_card"`
  - `title` (optional): short plain Chinese heading
  - `subtitle` (optional): concise explanation
  - `preset` (optional): one of `"deepseek_api" | "anthropic" | "volcengine" | "hunyuan" | "xai" | "openrouter" | "lmstudio" | "ollama" | ""`
""",
    "butler_wechat_card": """# Butler Action: Inline WeChat QR Bind / Rebind & Test Card (`butler_wechat_card`)

- **Scope**: Global Butler (`global_control`) only.
- **Fields**:
  - `type` (required): `"butler_wechat_card"`
  - `title` (optional): short plain Chinese heading
  - `subtitle` (optional): concise explanation
  - `showNotificationsJump` (optional): boolean (default `true`); includes a jump button to Notifications & Remote Channels
""",
    "butler_settings_jump_card": """# Butler Action: Jump & Highlight Settings Target (`butler_settings_jump_card`)

- **Scope**: Global Butler (`global_control`) only.
- **Fields**:
  - `type` (required): `"butler_settings_jump_card"`
  - `title` (optional): short plain Chinese heading
  - `subtitle` (optional): concise explanation
  - `targets` (optional): list of `{label, section ("models"|"agents"|"skills"|"tools"|"memory"|"notifications"|"system"), subtab?, highlightSelector?}`
  - Shorthand when jumping to one section: `section`, `subtab`, `label`, `highlightSelector`
""",
}


def validate_action_payload(
    obj: Any,
    *,
    disabled_ui_tools: list[str] | None = None,
    scope_kind: str = "group_isolated",
    actor_role: str = "worker",
    sender_name: str = "助手",
) -> tuple[bool, str]:
    """Single source-of-truth validator shared across `unitable-tool` and `PlatformToolGateway`."""
    if not isinstance(obj, dict):
        return False, "动作内容必须是 JSON 对象 {...}"
    t = str(obj.get("type") or obj.get("card_kind") or "").strip()
    if not t or t not in ACTION_REQUIRED_FIELDS:
        return False, f"未知的组件或工具 type={t!r}，请先调用 toolkit_list 查看可用清单"

    disabled_set = {str(x).strip() for x in (disabled_ui_tools or []) if str(x).strip()}
    if t in UI_WIDGET_TYPES and t in disabled_set:
        return False, f"前端交互组件「{t}」已在设置中停用，请改用其他已启用组件或纯文本说明"

    if t in _BUTLER_ONLY_ACTIONS and scope_kind != "global_control":
        return False, f"动作「{t}」仅限全局管家在全局总控视野下使用，当前单组隔离成员无权调用"
    if t in _OWNER_ONLY_ACTIONS and (scope_kind == "global_control" or actor_role != "owner"):
        return False, f"动作「{t}」仅限协作组群主调用"
    if t in _COORD_ONLY_ACTIONS and (scope_kind == "global_control" or actor_role not in ("owner", "pm")):
        return False, f"动作「{t}」仅限协作组群主或项目经理调用"

    missing = [k for k in ACTION_REQUIRED_FIELDS[t] if k not in obj or obj[k] in (None, "", [])]
    if missing:
        return False, f"{t} 缺少必填字段：{', '.join(missing)}（可先调用 toolkit_spec 查看字段说明）"

    if t == "butler_group_card":
        recs = obj.get("recommendedMembers")
        if not isinstance(recs, list) or not any(isinstance(x, dict) for x in recs):
            return False, "butler_group_card 的 recommendedMembers 必须是非空成员配置列表"
    elif t == "wechat_send_message":
        if not str(obj.get("text") or "").strip() and not str(obj.get("filePath") or obj.get("file_path") or "").strip():
            return False, "wechat_send_message 至少需要填写 text（文字正文）或 filePath（待发送文件路径）其中之一"
    elif t == "update_plan" and obj.get("status") == "done" and not obj.get("evidenceMsgNo"):
        return False, "update_plan 标记为 done 时必须提供真实交付所在的消息编号 evidenceMsgNo"
    elif t == "schedule_followup":
        if int(obj.get("intervalSec") or 0) < 30:
            return False, "schedule_followup 的 intervalSec 不能小于 30 秒"
        if int(obj.get("maxAttempts") or 0) < 1:
            return False, "schedule_followup 必须填写正整数 maxAttempts 上限"
    elif t == "resolve_followup" and obj.get("action") not in ("defer", "complete", "alert_user"):
        return False, "resolve_followup 的 action 必须是 defer、complete 或 alert_user 之一"
    elif t == "contact_user":
        if str(obj.get("tier") or "") not in ("L1", "L2", "L3"):
            return False, "contact_user 的 tier 必须是 L1、L2 或 L3"
        if str(obj.get("actionType") or "") not in ("info", "choice", "confirm", "approval"):
            return False, "contact_user 的 actionType 必须是 info、choice、confirm 或 approval"
        if obj.get("actionType") == "choice" and len(list(obj.get("options") or [])) < 2:
            return False, "contact_user 在 actionType 为 choice 时至少需要 2 个 options"
    elif t == "request_permission_change":
        pt = str(obj.get("permissionType") or "").strip()
        rv = str(obj.get("requestedValue") or "").strip()
        valid_perm_map = {
            "member_perm": ("read", "write", "exec"),
            "direct_contact": ("none", "desktop", "all"),
            "external_tool": ("authorize", "revoke"),
        }
        if pt not in valid_perm_map:
            return False, "request_permission_change 的 permissionType 必须是 member_perm、direct_contact 或 external_tool"
        if rv not in valid_perm_map[pt]:
            return False, f"request_permission_change 的 requestedValue 不合法（{pt} 仅支持 {', '.join(valid_perm_map[pt])}）"
        dm = str(obj.get("durationMode") or "once").strip()
        if dm not in ("once", "persistent"):
            return False, "request_permission_change 的 durationMode 必须是 once 或 persistent"
        if scope_kind == "global_control":
            if not str(obj.get("targetGroup") or obj.get("groupId") or "").strip():
                return False, "全局管家发起 request_permission_change 时必须提供 targetGroup（协作组名称或编号）"
            if pt in ("member_perm", "direct_contact") and not str(obj.get("targetMember") or "").strip():
                return False, f"全局管家申请调整 {pt} 时必须提供 targetMember（成员名称）"

    if t in UI_WIDGET_TYPES:
        built = build_normalized_widget_card({**obj, "type": t}, sender_name=sender_name)
        if not built:
            return False, f"前端交互组件「{t}」字段不完整或格式无效，请调用 toolkit_spec(name='{t}') 核对必填字段后重试"

    return True, "校验通过"


def lookup_toolkit_spec(
    name: str,
    *,
    disabled_ui_tools: list[str] | None = None,
    authorized_external_tools: list[str] | None = None,
    scope_kind: str = "group_isolated",
) -> tuple[bool, str]:
    """Return single-page Markdown spec for any UI widget, platform tool, Butler action, or authorized external tool."""
    raw = (name or "").strip()
    if not raw:
        return False, "请提供要查询的组件或工具名称（例如 choice_card、butler_group_card、form_card）。"
    norm = raw.removesuffix(".md").split("/")[-1].replace("-", "_").lower()
    disabled_set = {str(x).strip() for x in (disabled_ui_tools or []) if str(x).strip()}
    auth_ext = {str(x).strip() for x in (authorized_external_tools or []) if str(x).strip()}

    if norm in _BUTLER_SPEC_DOCS:
        if scope_kind != "global_control":
            return False, f"「{norm}」仅限全局管家使用。"
        return True, _BUTLER_SPEC_DOCS[norm]

    for w in ALL_UI_WIDGET_SPECS:
        stem = pathlib.Path(w["file"]).stem.replace("-", "_").lower()
        if norm in (w["id"].lower(), stem):
            if w["id"] in disabled_set:
                return False, f"前端交互组件「{w['id']}」已在设置中停用。"
            return True, w["doc"]

    if norm == "notice_bar":
        return True, '# Frontend UI Tool: Status Notice Bar (`notice_bar`)\n\n- Fields: `type`: `"notice_bar"`, `level`: `"info"|"important"|"warn"`, `summary` (required), `detail` (optional).\n'

    alias_target = _ACTION_TO_SPEC_ALIAS.get(norm, norm)
    for t in ALL_PLATFORM_TOOL_SPECS:
        stem = pathlib.Path(t["file"]).stem.replace("-", "_").lower()
        if alias_target in (t["id"].lower(), stem):
            return True, t["doc"]

    for ext in EXTERNAL_TOOL_SPECS:
        stem = pathlib.Path(ext["file"]).stem.replace("-", "_").lower()
        if alias_target in (ext["id"].lower(), stem):
            if ext["id"] not in auth_ext:
                return False, f"外部软件工具「{ext['id']}」当前作用域未授权。"
            return True, ext["doc"]

    return False, f"未找到名为「{raw}」的组件或工具说明，请先调用 toolkit_list 查看可用清单。"


def list_toolkit_assets(
    custom_checklists: list[dict[str, Any]] | None = None,
    keyword: str = "",
    *,
    workspace_root: str = "",
    data_dir: str | pathlib.Path | None = None,
    disabled_skills: list[str] | None = None,
) -> str:
    """List built-in, custom, and discovered local `SKILL.md` Skills in compact table format."""
    from .skills_engine import discover_all_skills

    all_items = discover_all_skills(
        workspace_root=workspace_root,
        data_dir=data_dir,
        custom_checklists=custom_checklists,
        disabled_skills=disabled_skills,
    )
    q = (keyword or "").strip().lower()
    lines = [
        "| Name / ID | Title | Source | Scope / When to Use |",
        "| :--- | :--- | :--- | :--- |",
    ]
    matched = 0
    for c in all_items:
        if not c.get("enabled", True):
            continue
        cid = str(c.get("id") or "")
        cname = str(c.get("name") or cid)
        id_col = f"`{cname}` (`{cid}`)" if cid and cid != cname and not cid.startswith("skill:") else f"`{cname}`"
        title = str(c.get("title") or cname)
        src = str(c.get("source_label") or "Local")
        summary = str(c.get("whenToUse") or c.get("description") or c.get("summary") or "").replace("\n", " ")[:100]
        row = f"| {id_col} | {title} | {src} | {summary} |"
        if not q or q in row.lower():
            lines.append(row)
            matched += 1
    if matched == 0:
        return f"未找到包含「{keyword}」的 Skills。"
    return "\n".join(lines)


def read_toolkit_asset(
    asset_id: str,
    custom_checklists: list[dict[str, Any]] | None = None,
    *,
    workspace_root: str = "",
    data_dir: str | pathlib.Path | None = None,
    disabled_skills: list[str] | None = None,
) -> tuple[bool, str]:
    """Read a specific Skill/checklist by `SKILL.md` name or ID (`<skill_content>` canonical wrapper)."""
    from .skills_engine import lookup_and_render_skill

    ok, rendered_or_err, _ = lookup_and_render_skill(
        asset_id,
        workspace_root=workspace_root,
        data_dir=data_dir,
        custom_checklists=custom_checklists,
        disabled_skills=disabled_skills,
    )
    return ok, rendered_or_err
