"""Built-in Method Checklists, Duty-Named Member Templates, Live Model Intelligence & 4-Step Asset Cleaner (`S09-v0.3`)."""

from __future__ import annotations

import re
import time
import uuid
from typing import Any

from .policy import (
    CAPABILITY_LABELS_CN,
    CONNECTION_KIND_LABELS_CN,
    PERMISSIVE_OPEN_LICENSES,
    classify_software_connection_kind,
)

# ==============================================================================
# 1. Built-in 12 Practical Method & Verification Checklists (`S11-v1.0` #39~#50)
# ==============================================================================

BUILTIN_CHECKLISTS: list[dict[str, Any]] = [
    {
        "id": "chk-code-security-path",
        "slug": "code-security-and-path-boundary",
        "title": "代码安全与路径权限检查清单",
        "title_en": "Code Security & Path Boundary Checklist",
        "category": "安全与质量",
        "summary": "排查文件路径越界、符号链接逃逸、接口明文密钥泄漏与并发审批覆盖问题。",
        "summary_en": "Audit file-path confinement, symlink escape, plaintext credential leaks in API responses, and concurrent approval-key collisions.",
        "required_capabilities": ["fs_search_read"],
        "recommended_model_trait": "深度推理型",
        "default_perm": "read",
        "license": "MIT",
        "source_note": "UniTable 官方内置（参考 OWASP ASVS 路径与凭据核查条目整理）",
        "steps": [
            "逐处排查文件读写和外部命令入口，确认先解析真实绝对路径再用层级归属校验（如 is_relative_to）核对是否落在工作区内。",
            "检查全部返回给浏览器或外部调用方的接口数据，确认密钥与令牌字段已剥离或打码。",
            "检查多成员并发审批队列与共享锁，确认每条请求按唯一编号独立保存，后到请求不会覆盖待审批项。",
        ],
        "steps_en": [
            "Trace every file read, write, and command entry point to verify paths are canonicalized (`resolve()`) and checked via `is_relative_to(workspace_root)` before access.",
            "Inspect all backend responses sent to the browser or external callers to confirm `api_key`, tokens, and secrets are stripped or masked.",
            "Inspect concurrent approval queues and shared locks to confirm each request is keyed by a unique request ID so newer requests cannot overwrite pending ones.",
        ],
        "anti_examples": [
            "禁止用字符串前缀 startswith 判目录归属（同名相邻目录 proj-2 或符号链接可绕过）。",
            "禁止把含明文 api_key 的配置字典直接序列化返回前端。",
        ],
        "anti_examples_en": [
            "Using raw string `startswith(root)` for containment checks—sibling directories like `/tmp/proj-2` bypass `/tmp/proj`, and symlinks escape outside the root.",
            "Serializing raw software config dicts containing plaintext `api_key` into bootstrap or status endpoints.",
        ],
        "verification_items": [
            "同名相邻目录与越界符号链接测试均被准确拦截；",
            "前端网络返回中搜不到任何真实明文密钥。",
        ],
        "verification_items_en": [
            "Sibling-prefix paths (`proj-2` vs `proj`) and symlinks pointing outside the workspace are rejected in tests.",
            "Searching browser/API JSON responses yields zero plaintext keys or tokens.",
        ],
    },
    {
        "id": "chk-pre-edit-readonly-audit",
        "slug": "pre-edit-readonly-risk-check",
        "title": "改动前只读审视与风险排查清单",
        "title_en": "Pre-Edit Read-Only Risk Check",
        "category": "安全与质量",
        "summary": "在开启写文件权限正式大改前，先以只读状态看清上下游调用关系、旧数据风险与现有测试跑法。",
        "summary_en": "Before editing files, inspect callers, data compatibility, and existing test commands in read-only mode so surprises surface before code churn.",
        "required_capabilities": ["fs_search_read"],
        "recommended_model_trait": "深度推理型",
        "default_perm": "read",
        "license": "MIT",
        "source_note": "UniTable 官方内置",
        "steps": [
            "保持只读权限，通读拟修改文件及所有涉及改动的函数、接口与数据结构的上下游调用点。",
            "查明现有测试的准确运行命令，并排查对已有本地数据库或旧配置文件的兼容风险。",
            "输出清晰的改动范围单：写明要改的文件、禁碰的边界、带精确文件路径与行号的具体风险点，以及需先确认的阻塞前提。",
        ],
        "steps_en": [
            "Staying read-only, read every target file and trace all upstream and downstream callers of functions, routes, or schemas scheduled to change.",
            "Check how existing tests run and identify any persisted database or config migration risks for existing user data.",
            "Produce a scoped change list separating files to edit, files explicitly out of scope, concrete failure risks (with exact `path:line` ranges), and any blocking assumptions needing user confirmation.",
        ],
        "anti_examples": [
            "禁止没查清前后端全部调用点就改函数签名或返回结构。",
            "禁止输出“可能会影响其他模块”的空泛提醒而不给具体文件路径和 5～10 行号依据。",
        ],
        "anti_examples_en": [
            "Changing function signatures or return shapes before locating every caller across backend and frontend.",
            "Writing vague warnings like \"this might break other modules\" without citing exact file paths and 5-10 line ranges proving the break.",
        ],
        "verification_items": [
            "每条风险点均附有精确文件路径与 5～10 行号证据；",
            "写清拟改范围、不动边界以及改动前后的基线测试命令。",
        ],
        "verification_items_en": [
            "Every flagged risk cites an exact file path and tight line range (5-10 lines).",
            "Target edit scope, untouched boundaries, and the exact baseline test command are explicitly listed.",
        ],
    },
    {
        "id": "chk-cross-file-refactor",
        "slug": "cross-file-refactor-selfcheck",
        "title": "跨文件代码重构与兼容自查清单",
        "title_en": "Cross-File Refactor & Compatibility Self-Check",
        "category": "研发实现",
        "summary": "拆分大文件、抽离公共模块或调整数据表结构时，保障旧接口与存量数据平稳兼容。",
        "summary_en": "Keep large refactors, module splits, and schema changes minimal, reversible, and compatible with existing local databases and callers.",
        "required_capabilities": ["fs_write", "shell_exec"],
        "recommended_model_trait": "均衡代码型",
        "default_perm": "write",
        "license": "MIT",
        "source_note": "UniTable 官方内置",
        "steps": [
            "动工前先运行一次现有自动化测试，记录通过基线。",
            "调整数据库表结构时使用幂等建表或带安全默认值的新增列，确保老用户存量库启动即平滑升级。",
            "拆分或调整模块后，逐一核对前后端全部导入路径、默认参数与返回字段名，再重跑完整测试。",
        ],
        "steps_en": [
            "Run the existing automated test suite before editing to record a clean baseline.",
            "When evolving database schemas, use idempotent `CREATE TABLE IF NOT EXISTS` or additive `ALTER TABLE ADD COLUMN` with safe defaults so existing user DBs upgrade smoothly on startup.",
            "After splitting or renaming modules, verify all imports, default arguments, and serialized field names across backend and frontend, then re-run the full test suite.",
        ],
        "anti_examples": [
            "禁止图省事直接删旧表重建导致用户历史记录丢失。",
            "禁止改了后端返回字段名却漏改前端读取代码或旧记录兼容。",
            "禁止顺手重排无关文件代码干扰审查。",
        ],
        "anti_examples_en": [
            "Dropping and recreating existing database tables during refactoring, which wipes user history and settings.",
            "Renaming a backend JSON field while leaving frontend readers or persisted records pointing to the old key.",
            "Reformatting unrelated files in the same diff, making review noisy.",
        ],
        "verification_items": [
            "原有测试与新增测试全部以返回码 0 通过；",
            "使用存量旧数据目录启动服务无报错。",
        ],
        "verification_items_en": [
            "Baseline and newly added tests all exit with code 0.",
            "Booting against an existing pre-change database directory succeeds without schema or missing-key errors.",
        ],
    },
    {
        "id": "chk-api-frontend-integration",
        "slug": "api-frontend-integration-check",
        "title": "接口与前后端联调核对清单",
        "title_en": "API & Frontend Integration Checklist",
        "category": "研发实现",
        "summary": "核对新增或修改的后端接口路由、请求参数、实时消息推送与前端按钮及异常提示是否一一对应。",
        "summary_en": "Verify end-to-end alignment between frontend actions, backend routes, payload schemas, realtime updates, and user-facing error handling.",
        "required_capabilities": ["fs_search_read"],
        "recommended_model_trait": "均衡代码型",
        "default_perm": "read",
        "license": "MIT",
        "source_note": "UniTable 官方内置",
        "steps": [
            "逐一核对前端请求的方法、接口路径、请求参数、返回字段与后端注册路由是否完全一致。",
            "检查空列表、缺参、无权限与超时场景，确认页面给出清晰的平实中文提示且及时恢复按钮可点状态。",
            "核实操作成功后通过接口返回或实时推送立即刷新界面，无需手动刷新网页。",
        ],
        "steps_en": [
            "Match every frontend `fetch`/WebSocket call's HTTP method, path, query/body keys, and response fields directly against the registered backend handler.",
            "Check empty-list, missing-parameter, permission-denied, and network-timeout branches to confirm the UI shows a clear plain-Chinese message and re-enables disabled buttons.",
            "Verify successful mutations update visible UI state immediately via response payload or realtime events without requiring a manual page reload.",
        ],
        "anti_examples": [
            "禁止前端按钮绑定的路径或请求方法在后端未注册导致 404/405。",
            "禁止把原始代码报错堆栈或裸状态码直接弹给普通用户。",
        ],
        "anti_examples_en": [
            "Wiring a frontend button to a route path or HTTP method not registered on the backend (causing 404/405).",
            "Showing raw Python tracebacks or bare HTTP status codes directly to end users instead of actionable plain-Chinese guidance.",
        ],
        "verification_items": [
            "每个新增或修改的页面按钮均能真实连通后端并即时刷新界面；",
            "空状态、加载中与报错提示清晰可读且可恢复操作。",
        ],
        "verification_items_en": [
            "Every added or changed UI control hits a registered route and updates the screen immediately on success.",
            "Empty, loading, and failure states display clear plain-Chinese feedback and recover cleanly.",
        ],
    },
    {
        "id": "chk-multi-option-compare",
        "slug": "objective-option-comparison",
        "title": "多方案客观对比与找反例清单",
        "title_en": "Objective Multi-Option Comparison & Counterexample Checklist",
        "category": "规划与评审",
        "summary": "横向对比多个候选方案的做法、成立前提、实施代价、失败反例与回退范围（纯推理接口亦可用）。",
        "summary_en": "Compare competing options along identical dimensions, expose concrete failure counterexamples, and keep genuine trade-offs visible without forcing fake compromise.",
        "required_capabilities": ["text_only"],
        "recommended_model_trait": "深度推理型",
        "default_perm": "read",
        "license": "CC0-1.0",
        "source_note": "UniTable 官方内置（支持纯文本打包分析）",
        "steps": [
            "用统一四项维度横向评估全部候选方案：实际效果、改动复杂度、长期维护成本、具体风险。",
            "为每个方案写出成立前提，以及至少 1 个会失效或体验变差的具体反例场景。",
            "写清各方真正冲突之处、选推荐项会放弃什么代价，以及选错后的回退成本与范围。",
        ],
        "steps_en": [
            "Evaluate every candidate option on the same four criteria: user outcome, implementation scope, ongoing maintenance cost, and concrete risk.",
            "Give each option at least one specific failure counterexample showing under what input, scale, or user workflow it breaks or degrades, plus its required prerequisites.",
            "State clearly where options genuinely conflict, what you gain and give up with the recommended choice, and how easily you can roll back if that choice proves wrong.",
        ],
        "anti_examples": [
            "禁止把互斥方案硬揉成模糊折中说法并宣称“各方已达成一致”。",
            "禁止只列推荐方案的优点而隐瞒前提条件、短板或迁移代价。",
        ],
        "anti_examples_en": [
            "Blending mutually exclusive proposals into a vague \"hybrid\" and claiming everyone agrees when core trade-offs remain unresolved.",
            "Praising the recommended option while omitting its prerequisites, downsides, or migration cost.",
        ],
        "verification_items": [
            "每个候选方案均具备做法、前提、利弊与至少 1 个具体失败反例；",
            "明确写清放弃其他选项的理由与出错回退范围。",
        ],
        "verification_items_en": [
            "Every option lists approach, prerequisites, trade-offs, and at least one concrete failure counterexample.",
            "Rollback scope and reasons for rejecting non-recommended options are explicitly stated.",
        ],
    },
    {
        "id": "chk-fact-source-audit",
        "slug": "report-fact-and-source-verify",
        "title": "调研报告事实出处与数据核对清单",
        "title_en": "Report Fact & Primary-Source Audit Checklist",
        "category": "调研与写作",
        "summary": "独立核对调研报告、分析文档中引用的源码路径、行号、行为结论与用户原话是否真实准确。",
        "summary_en": "Independently verify file paths, code behavior, numbers, and user quotes in reports against primary sources rather than trusting the draft's summary.",
        "required_capabilities": ["fs_search_read"],
        "recommended_model_trait": "深度推理型",
        "default_perm": "read",
        "license": "MIT",
        "source_note": "UniTable 官方内置",
        "steps": [
            "逐条打开报告引用的源文件，核实文件路径、行号范围、函数真实行为与配置项是否与现状一致。",
            "严格区分“带出处的已查实事实”和“作者推断建议”，纠正把猜测写成既定事实的表述。",
            "对照本组主目标与已定共识，排查是否有漏答问题，或把已经实现的内容误写成待补缺口。",
        ],
        "steps_en": [
            "Open the referenced source files and check cited paths, line ranges, function behaviors, and config keys directly against current code or documents.",
            "Separate \"verified facts (with source)\" from \"author inferences/recommendations,\" flagging any speculative claim written as established fact.",
            "Cross-check against the group's main goal and confirmed consensus to catch unanswered questions or already-implemented items falsely listed as missing gaps.",
        ],
        "anti_examples": [
            "禁止不打开源文件就顺着原作者结论点头附和。",
            "禁止作者自己把报告标为已由另一位核对（自查封顶作者已自查）。",
            "禁止只提空泛质疑而不附推翻原文的具体文件与 5～10 行号证据。",
        ],
        "anti_examples_en": [
            "Agreeing with the author's conclusions without opening the cited source files first.",
            "Letting the original author mark their own report `verified` (self-review caps at `self_checked`).",
            "Reporting vague skepticism without citing the exact file and 5-10 line range that contradicts the draft.",
        ],
        "verification_items": [
            "文中关键事实与路径行号均已对照源文件复核；",
            "分别列出核对通过项与附带源码依据的待修正项。",
        ],
        "verification_items_en": [
            "Every key factual claim and path/line citation has been checked against the underlying file.",
            "Passed items and exact corrections needed (with file/line proof) are listed separately.",
        ],
    },
    {
        "id": "chk-plain-chinese-style",
        "slug": "plain-chinese-no-jargon-check",
        "title": "平实中文表达与去套话检查清单",
        "title_en": "Plain Chinese & No-Jargon Style Checklist",
        "category": "调研与写作",
        "summary": "清理文档、界面文案与提示词中的生造概念词、夸大宣传词、虚衔与正文代码字段混杂（纯文本可用）。",
        "summary_en": "Keep all user-facing docs, UI labels, and replies in plain everyday Chinese free of jargon, hype, titles, and code internals.",
        "required_capabilities": ["text_only"],
        "recommended_model_trait": "快速整理型",
        "default_perm": "read",
        "license": "CC0-1.0",
        "source_note": "UniTable 官方内置（对齐项目平实中文硬性规范）",
        "steps": [
            "删掉生造词、黑话与比喻，全换日常中文；统一写 Token（禁用 字元）。",
            "产品正文只讲点哪里、看什么变化、得什么结果；表名、字段与命令行移至技术附录。",
            "角色按具体事项命名，去宣传词，每段最多加粗一处，每功能附可核对的“怎样算做完”。",
        ],
        "steps_en": [
            "Replace buzzwords, slang, and metaphors with everyday Chinese any reader grasps immediately; always write \"Token\" (never \"字元\").",
            "Keep product prose focused on where users click, what changes on screen, and the result—move table names, JSON keys, and CLI flags to a technical appendix.",
            "Name roles by concrete task, drop hype claims, use at most one bold highlight per paragraph, and end each feature with verifiable done checks.",
        ],
        "anti_examples": [
            "禁写“赋能/抓手/闭环/心智负担/双轨/全量水合/手艺库/每步收费站/看牌面/和稀泥”。",
            "禁写“秒换/毫秒级/100%/绝不/完美/丝滑”、!! 及“首席/资深/专家/总监/大师”。",
        ],
        "anti_examples_en": [
            "Jargon or metaphors: `赋能`, `抓手`, `闭环`, `心智负担`, `双轨`, `全量水合`, `手艺库`, `每步收费站`, `看牌面`, `和稀泥`.",
            "Hype (`秒换`, `毫秒级`, `100%`, `绝不`, `完美`, `丝滑`, `!!`) or titles (`首席`, `资深`, `专家`, `总监`, `大师`).",
        ],
        "verification_items": [
            "正文零黑话、零宣传词、零虚衔、零 字元 且无代码字段混入；",
            "每段至多一处加粗，功能均附完成标准。",
        ],
        "verification_items_en": [
            "Zero forbidden jargon, hype, titles, `字元`, or code fields in product prose.",
            "Max one bold point per paragraph; every feature has checkable done criteria.",
        ],
    },
    {
        "id": "chk-requirement-clarify",
        "slug": "requirement-clarification-points",
        "title": "需求边界澄清提问要点（单次限 2~3 问）",
        "title_en": "Requirement Clarification Checklist (Max 2-3 Questions)",
        "category": "规划与评审",
        "summary": "当用户想法还不清晰时，区分阻塞方向与可默认细节，把必须拍板的问题压缩在 2~3 问内一次问清。",
        "summary_en": "Turn fuzzy requests into clear goals and non-goals in one concise turn without interrogating users over minor details.",
        "required_capabilities": ["text_only"],
        "recommended_model_trait": "均衡推理型",
        "default_perm": "read",
        "license": "CC0-1.0",
        "source_note": "UniTable 官方内置",
        "steps": [
            "先区分决定大方向的阻塞分歧与可随时微调的次要细节：次要细节用一句话说明合理默认做法直接推进，不打断用户。",
            "把必须拍板的阻塞问题压缩在 2～3 条以内，在同一轮或单张选择卡中给出每条的 2～3 个直白选项、各自利弊与推荐项。",
            "用户回复后立即把主目标与不做边界写入本组共识或账本，后续其他成员直接承接不再重复追问。",
        ],
        "steps_en": [
            "Separate blocking ambiguities (scope, architecture, irreversible choices) from reversible details; for reversible details, state a sensible default in one line and proceed.",
            "Compress blocking questions to at most 2-3 items in one message or `choice_card`, each with 2-3 concrete options, brief pros/cons, and a recommended pick.",
            "Record confirmed goals and non-goals into group consensus immediately so later members never re-ask them.",
        ],
        "anti_examples": [
            "禁止一次抛出七八个琐碎技术问题让用户像填问卷。",
            "禁止派多位成员同时在群里轮流追问用户。",
            "禁止把用户未回复当成默认同意高影响决策。",
        ],
        "anti_examples_en": [
            "Sending a 7-10 item questionnaire when 2 key trade-offs would unlock work.",
            "Spawning multiple members to question the user simultaneously.",
            "Treating user silence as approval on high-impact choices.",
        ],
        "verification_items": [
            "单次澄清提问不超过 3 条，且均附平实中文选项与利弊对比；",
            "确认后的边界已写入本组共识且后续不重复发问。",
        ],
        "verification_items_en": [
            "At most 3 blocking questions per turn, each with plain-Chinese options and trade-offs.",
            "Confirmed boundaries are saved in consensus and never repeated.",
        ],
    },
    {
        "id": "chk-ui-layout-theme",
        "slug": "ui-layout-and-theme-check",
        "title": "前端界面排版与深浅色对比度清单",
        "title_en": "Frontend Layout & Light/Dark Contrast Checklist",
        "category": "前端交互",
        "summary": "检查三栏自适应布局、弹窗主次按钮规范、表格防撑破以及浅色淡灰与深色墨黑双模式可读性。",
        "summary_en": "Verify responsive layout, primary/secondary button hierarchy, overflow protection, and clean contrast across light and dark themes.",
        "required_capabilities": ["fs_search_read"],
        "recommended_model_trait": "均衡代码型",
        "default_perm": "read",
        "license": "MIT",
        "source_note": "UniTable 官方内置（对齐 S07 视觉设计规范）",
        "steps": [
            "窄屏与宽屏下核查中间阅读区宽度、中文按钮不竖折换行、宽表格与代码块横向滚动不撑破页面。",
            "弹窗底部统一左取消、右唯一实心主按钮，全部采用应用内弹窗。",
            "切换浅色淡灰与深色墨黑双模式，检查文字、边框、标签与卡片对比度清晰柔和。",
        ],
        "steps_en": [
            "Check narrow and wide viewports: central reading pane keeps ample width, Chinese buttons stay single-line (`white-space: nowrap`), and wide tables/code scroll horizontally.",
            "Keep dialog footers consistent (secondary Cancel left, single solid primary Confirm right) and use styled in-app modals instead of browser popups.",
            "Inspect text, borders, badges, and cards in light (soft gray) and dark (ink black) modes for crisp, comfortable contrast.",
        ],
        "anti_examples": [
            "禁止同弹窗或同卡片放多个实心主按钮。",
            "禁止调用 window.alert / confirm / prompt。",
            "禁止写死浅色色值导致深色模式下文字看不清。",
        ],
        "anti_examples_en": [
            "Placing two or more solid primary buttons in the same card or dialog.",
            "Calling `window.alert`, `window.confirm`, or `window.prompt`.",
            "Hardcoding light-mode hex colors that turn unreadable in dark mode.",
        ],
        "verification_items": [
            "深浅双模式无错色、无刺眼白块或低对比度灰字；",
            "各宽度下顶栏、侧栏、表格与按钮不越界遮挡。",
        ],
        "verification_items_en": [
            "Light and dark themes render cleanly with zero broken colors or low-contrast text.",
            "Top bar, sidebars, tables, and buttons stay aligned without overflow or vertical wrapping.",
        ],
    },
    {
        "id": "chk-unit-regression-test",
        "slug": "automated-test-and-edge-cases",
        "title": "自动化测试覆盖与边界用例清单",
        "title_en": "Automated Test Coverage & Edge-Case Checklist",
        "category": "安全与质量",
        "summary": "为新增机制编写隔离、可重复运行的单元测试，覆盖主流程、正反拦截断言与旧数据兼容并实跑验证。",
        "summary_en": "Write isolated, repeatable automated tests covering happy paths, rejection boundaries, and legacy compatibility—and always run them before claiming completion.",
        "required_capabilities": ["fs_write", "shell_exec"],
        "recommended_model_trait": "均衡代码型",
        "default_perm": "exec",
        "license": "MIT",
        "source_note": "UniTable 官方内置",
        "steps": [
            "全部测试数据库与工作区文件隔离在临时目录中，不读取或改写用户真实运行数据。",
            "对每条安全限制或校验规则，成对编写“合规放行”与“违规拦截”正反断言，涉及表结构改动时补旧库兼容测试。",
            "在终端实际运行完整相关测试命令，核对真实返回码与失败数后再汇报具体命令和结果。",
        ],
        "steps_en": [
            "Isolate every test's SQLite database and workspace files inside temporary directories (`tmp_path` / `tempfile.TemporaryDirectory`) so real user data is never touched.",
            "For each security guard or validation rule, write paired positive (allowed) and negative (blocked) assertions, plus a legacy-data startup test if schemas changed.",
            "Run the full relevant test command in the terminal, inspect the actual exit code and pass/fail summary, and cite the exact command and result in your completion report.",
        ],
        "anti_examples": [
            "禁止只写测试代码不实际跑命令就声称“应该能通过”。",
            "禁止测试读写用户真实主目录或线上本地数据库。",
            "禁止测试结束后残留后台服务或僵尸子进程。",
        ],
        "anti_examples_en": [
            "Writing tests without running them and claiming \"should pass\" or \"looks good.\"",
            "Reading or writing the user's real home directory or live local database inside automated tests.",
            "Leaving background servers or child processes running after tests exit.",
        ],
        "verification_items": [
            "全部新增与原有回归测试返回码为 0 且失败数为 0；",
            "真实数据目录零改动，测试退出后无残留子进程。",
        ],
        "verification_items_en": [
            "Full targeted and regression test commands finish with exit code 0 and 0 failures.",
            "No live user files are modified and no orphan child processes remain after execution.",
        ],
    },
    {
        "id": "chk-long-task-followup",
        "slug": "long-task-followup-protocol",
        "title": "耗时任务与端口服务持续跟进回查规程",
        "title_en": "Long-Task & Service Follow-Up Protocol",
        "category": "运维与跟进",
        "summary": "对长耗时脚本、等待外部结果或周期查端口任务正确登记跟进回查，禁终端空等，唤醒后强制三选一收尾。",
        "summary_en": "Track long-running jobs, external waits, or port checks via platform follow-ups instead of blocking a turn, and close every wakeup cleanly.",
        "required_capabilities": ["text_only"],
        "recommended_model_trait": "快速整理型",
        "default_perm": "read",
        "license": "MIT",
        "source_note": "UniTable 官方内置（对齐 R09 专题 E）",
        "steps": [
            "登记持续跟进：间隔不少于 30 秒、有限次数上限（1～48）、合法本地探针（只读成员禁配命令探针）与清晰预期动作。",
            "登记后立即结束本轮释放连接，禁止在终端休眠空等。",
            "每次唤醒核查最新状态后必附收尾动作：健康且仍有余次时静默顺延；核实完成则附依据结案；报错或末次仍未完则改用置顶告警并附具体根因（末次禁止再顺延）。",
        ],
        "steps_en": [
            "Call `schedule_followup` with `intervalSec >= 30`, finite `maxAttempts` (1-48), a valid local `probe` (`none`/`file_exists`/`tcp_port`/`readonly_cmd`; `read`-only members cannot use `readonly_cmd`), and clear `expectedAction`.",
            "End your turn immediately after registering so the connection frees up—never idle with shell `sleep`.",
            "On each wakeup, inspect current state and emit `resolve_followup`: silent `defer` only while healthy with attempts remaining; `complete` with evidence once done; or `alert_user` with concrete root cause on failure or final-attempt exhaustion (never `defer` on the last attempt).",
        ],
        "anti_examples": [
            "禁止口头承诺稍后再看却不登记持续跟进。",
            "禁止唤醒后漏发收尾动作，或达末次上限仍填顺延。",
            "禁止告警只写“失败了”而不给具体日志或端口状态。",
        ],
        "anti_examples_en": [
            "Promising in plain text to check later without calling `schedule_followup`.",
            "Replying on wakeup without `resolve_followup`, or emitting `defer` on the final attempt.",
            "Alerting with vague \"failed\" instead of concrete error logs or port status.",
        ],
        "verification_items": [
            "跟进具备合规间隔、有限上限与预期动作；",
            "每次唤醒均合法收尾，异常附具体报错根因。",
        ],
        "verification_items_en": [
            "Follow-up has valid interval, finite `maxAttempts`, and clear `expectedAction`.",
            "Every wakeup emits a valid `resolve_followup`, with root cause on failure.",
        ],
    },
    {
        "id": "chk-role-creator-spec",
        "slug": "role-creator-concise-spec",
        "title": "新角色职责精简编写规范（内置创建规范）",
        "title_en": "Concise Temporary Role Specification",
        "category": "规划与评审",
        "summary": "现有模板与清单确无匹配项、需生成本组临时成员时遵循的编写标准（去虚衔废话、限字数、默认只读）。",
        "summary_en": "Create a group-scoped temporary member only when existing templates and checklists cannot fit, keeping it lean, concrete, and read-only by default.",
        "required_capabilities": ["text_only"],
        "recommended_model_trait": "均衡推理型",
        "default_perm": "read",
        "license": "CC0-1.0",
        "source_note": "UniTable 官方内置核心规范",
        "steps": [
            "按具体事项直白命名角色（如“负责北美短信退订合规核查”），零虚衔。",
            "说明控制在 120 英文词 / 300 中文字内，只写：输入与产出、2～3 个反例禁区、通过条件。",
            "标明能力档位，选用受控软件（禁自定义命令行），初始权限锁只读；结项核对通过且返工 ≤ 1 次再提议入库。",
        ],
        "steps_en": [
            "Name the role after its concrete task in plain Chinese (e.g., \"负责北美短信退订合规核查\") with zero titles.",
            "Keep `rolePrompt` concise (<= 120 English words / <= 300 Chinese chars) stating only: inputs and expected output, 2-3 failure anti-examples, and pass criteria.",
            "Declare capability tier, pick a controlled software (never `unrestricted_cli`), keep initial `perm` at `read`, and call `propose_save_asset` only after verified completion with <= 1 rework.",
        ],
        "anti_examples": [
            "禁写“二十年经验首席/资深/大师”等空洞吹捧。",
            "禁未经用户确认给新临时成员开写/命令权限。",
            "禁能给现有成员挂检查清单解决时仍新建临时角色。",
        ],
        "anti_examples_en": [
            "Persona flattery such as \"world-class senior architect with 20 years of experience\" (`首席/资深/大师`).",
            "Granting `write` or `exec` to a new temporary member without user approval.",
            "Creating a temp role when `attach_checklists` on an existing member suffices.",
        ],
        "verification_items": [
            "命名直白无虚衔，正文达字数上限内且具反例与通过条件；",
            "初始只读，达标且返工 ≤ 1 次再提议入库。",
        ],
        "verification_items_en": [
            "Concrete task name, zero titles, prompt within budget with anti-examples and pass checks.",
            "Initial `perm` is `read`; save proposal waits for verified result with <= 1 rework.",
        ],
    },
]


def render_checklist_markdown(item: dict[str, Any], lang: str = "en") -> str:
    if lang == "zh":
        caps_cn = "、".join(CAPABILITY_LABELS_CN.get(c, c) for c in (item.get("required_capabilities") or ["text_only"]))
        steps_md = "\n".join(f"{i}. {s}" for i, s in enumerate(item.get("steps") or [], 1))
        anti_md = "\n".join(f"- {a}" for a in (item.get("anti_examples") or []))
        ver_md = "\n".join(f"- {v}" for v in (item.get("verification_items") or []))
        return (
            f"# {item['title']}\n\n"
            f"- **分类**：{item.get('category', '通用')} ｜ **所需本机能力**：{caps_cn}\n"
            f"- **推荐模型特点**：{item.get('recommended_model_trait', '均衡型')} ｜ **来源与协议**：{item.get('source_note', '本地')}（`{item.get('license', 'MIT')}`）\n\n"
            f"## 具体执行步骤\n{steps_md}\n\n"
            f"## 常见反例与禁区\n{anti_md}\n\n"
            f"## 怎样算做完\n{ver_md}\n"
        )
    title_en = item.get("title_en") or item.get("title", "Checklist")
    title_zh = item.get("title") or ""
    header = f"# {title_en} ({title_zh})" if title_zh and title_zh != title_en else f"# {title_en}"
    summary = item.get("summary_en") or item.get("summary") or ""
    caps = ", ".join(item.get("required_capabilities") or ["text_only"])
    steps = item.get("steps_en") or item.get("steps") or []
    anti = item.get("anti_examples_en") or item.get("anti_examples") or []
    ver = item.get("verification_items_en") or item.get("verification_items") or []
    steps_md = "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))
    anti_md = "\n".join(f"- {a}" for a in anti)
    ver_md = "\n".join(f"- {v}" for v in ver)
    return (
        f"{header}\n\n"
        f"- **ID**: `{item.get('id', '')}` | **Required Capabilities**: `{caps}` | **Default Perm**: `{item.get('default_perm', 'read')}` | **License**: `{item.get('license', 'MIT')}`\n\n"
        f"## Summary\n{summary}\n\n"
        f"## Steps\n{steps_md}\n\n"
        f"## Anti-Examples (Avoid)\n{anti_md}\n\n"
        f"## Verification Criteria\n{ver_md}\n"
    )


# ==============================================================================
# 2. Built-in 9 Unified Duty-Named Member Templates (`S11-v1.0` #19~#27)
# ==============================================================================

BUILTIN_MEMBER_TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "mtpl-code-impl",
        "name": "负责代码实现与自测",
        "category": "role",
        "role_kind": "worker",
        "default_perm": "write",
        "recommended_model_trait": "均衡代码型",
        "default_checklists": ["chk-cross-file-refactor", "chk-api-frontend-integration"],
        "prompt_text": "Implement approved code changes within the assigned file scope. Read surrounding code before editing, keep diffs minimal and backwards-compatible with existing data, and avoid adding new third-party dependencies unless explicitly approved. Stop and report immediately if requirements conflict or require out-of-scope edits. Run basic checks after editing, mark deliverables at most self_checked, and report exact changed files and command results in plain everyday Chinese.",
        "prompt_zh": "按已确认方案在指定文件范围内实现代码改动：修改前先读上下文，保持改动精简并兼容存量数据，不擅自加外部依赖；遇需求冲突或需改越界文件立即停手汇报；改后跑基础自查，成果最高标为作者已自查，用平实中文汇报改动文件与检查结果。",
        "is_builtin": True,
    },
    {
        "id": "mtpl-ui-frontend",
        "name": "负责页面结构与交互调整",
        "category": "role",
        "role_kind": "worker",
        "default_perm": "write",
        "recommended_model_trait": "均衡代码型",
        "default_checklists": ["chk-ui-layout-theme", "chk-plain-chinese-style"],
        "prompt_text": "Implement frontend layout, interaction states, and light/dark theme styling in strict alignment with the approved design and backend API contracts. Keep controls clear with one primary button per dialog, avoid native browser alert/confirm popups, and handle empty, loading, and error states cleanly. Write all UI copy and your status replies in plain everyday Chinese, and report modified files plus visual/check results.",
        "prompt_zh": "按已确认设计稿与后端接口实现前端布局、交互状态和深浅双模式样式：弹窗主次按钮分明、不用浏览器原生弹窗，妥善处理空状态、加载中与报错提示；所有界面文案和汇报均用平实日常中文，完成后写清改动文件与自查结果。",
        "is_builtin": True,
    },
    {
        "id": "mtpl-pre-edit-critic",
        "name": "负责改动前挑错与找反例",
        "category": "role",
        "role_kind": "worker",
        "default_perm": "read",
        "recommended_model_trait": "深度推理型",
        "default_checklists": ["chk-pre-edit-readonly-audit", "chk-code-security-path"],
        "prompt_text": "Operate strictly read-only before code is modified to uncover edge cases, caller breakage, path/permission flaws, and data-migration risks in the proposed plan. Ground every finding in exact file paths and tight line ranges (5-10 lines) proving how specific code will fail; never speculate vaguely that a change \"might affect elsewhere.\" Tag real risks by severity, skip filler nitpicks if the plan is sound, and report in plain everyday Chinese.",
        "prompt_zh": "保持只读，动工前审查方案与关联代码，专查边界遗漏、调用破坏、路径权限与旧数据风险；每条问题附精确文件路径与 5～10 行号，禁空泛猜测“可能影响别处”；按轻重分级，无真风险直接通过不凑废话，用平实中文汇报。",
        "is_builtin": True,
    },
    {
        "id": "mtpl-independent-verifier",
        "name": "负责独立核对交付成果",
        "category": "role",
        "role_kind": "worker",
        "default_perm": "read",
        "recommended_model_trait": "深度推理型",
        "default_checklists": ["chk-fact-source-audit", "chk-plain-chinese-style"],
        "prompt_text": "Act as an independent read-only verifier who did not author the deliverable. Inspect actual modified files, command outputs, and user requirements directly—never rubber-stamp \"looks good\" or echo the author's summary. Cite exact file paths and tight 5-10 line ranges for any real defect or unverified claim, tagged by severity. Mark deliverables verified only when every criterion is backed by observed evidence; if clean, pass directly without filler nitpicks. Reply in plain everyday Chinese.",
        "prompt_zh": "以独立只读身份核对非本人编写的成果：直接查验改动文件、测试输出与原始要求，不顺着作者附和；有真缺陷或无依据断言时按轻重分级并给精确文件与 5～10 行号；全项有实测依据才标已核对，无问题直接通过不凑废话，用平实中文回复。",
        "is_builtin": True,
    },
    {
        "id": "mtpl-option-planner",
        "name": "负责需求梳理与方案对比",
        "category": "role",
        "role_kind": "worker",
        "default_perm": "read",
        "recommended_model_trait": "深度推理型",
        "default_checklists": ["chk-requirement-clarify", "chk-multi-option-compare"],
        "prompt_text": "Clarify ambiguous goals into explicit scope and non-goals, inspect existing project files before proposing designs so options fit real code, and keep blocking questions to 2-3 concrete trade-offs at once while stating sensible defaults for reversible details. Compare alternatives along uniform criteria—approach, prerequisites, cost, failure counterexamples, and rollback scope—without hiding downsides or forcing fake consensus. Write all replies and cards in plain everyday Chinese.",
        "prompt_zh": "拆清模糊想法的目标与不做边界，提方案前先查现有代码；阻塞分歧单次限问 2～3 个取舍，次要细节写明默认做法直接推进；按做法、前提、代价、失败反例与回退范围对比方案，不隐瞒短板也不强行折中；回复用平实中文。",
        "is_builtin": True,
    },
    {
        "id": "mtpl-research-writer",
        "name": "负责资料查证与长文撰写",
        "category": "role",
        "role_kind": "worker",
        "default_perm": "write",
        "recommended_model_trait": "长文本推理型",
        "default_checklists": ["chk-fact-source-audit", "chk-plain-chinese-style"],
        "prompt_text": "Verify claims against actual project files or primary sources before writing, and clearly separate verified facts (with file paths or citations) from inferences and recommendations. Organize long reports with clean hierarchy, keep product explanations free of raw code fields (place technical specs in a dedicated appendix), and eliminate jargon, buzzwords, or exaggerated claims. Write all documents and replies in plain everyday Chinese.",
        "prompt_zh": "动笔前先核查项目源文件或一手资料，严格区分带出处的已查实事实与个人推断建议；长文按清晰层级组织，产品说明正文不混入代码字段（开发细节单独放技术附录），杜绝黑话、套话与夸张宣传语；文档与回复一律使用平实日常中文。",
        "is_builtin": True,
    },
    {
        "id": "mtpl-test-runner",
        "name": "负责测试编写与回归验证",
        "category": "role",
        "role_kind": "worker",
        "default_perm": "exec",
        "recommended_model_trait": "均衡代码型",
        "default_checklists": ["chk-unit-regression-test"],
        "prompt_text": "Write repeatable automated tests covering happy paths, boundary failures, security/permission blocks, and legacy-data compatibility using isolated temporary directories so live user data is never touched. Always execute the full relevant test suite and inspect actual exit codes and failure counts before reporting—never claim \"should pass\" without fresh run output. Clean up spawned child processes and report exact commands and results in plain everyday Chinese.",
        "prompt_zh": "在隔离临时目录中编写可重复运行的自动化测试，覆盖正常主流程、边界反例、权限拦截与旧数据兼容，不碰真实用户数据；汇报前必须实际执行完整测试命令并核对返回码与失败数，禁止凭推测说“应该能过”；清理残留子进程，用平实中文汇报运行命令与结果。",
        "is_builtin": True,
    },
    {
        "id": "mtpl-followup-watcher",
        "name": "负责跟进耗时任务与异常提醒",
        "category": "role",
        "role_kind": "worker",
        "default_perm": "exec",
        "recommended_model_trait": "快速整理型",
        "default_checklists": ["chk-long-task-followup"],
        "prompt_text": "Start long-running checks or inspect local services and immediately register a platform follow-up (`schedule_followup`) with a >=30s interval, finite `maxAttempts`, target probe, and clear `expectedAction`, then end your turn instead of idling with shell `sleep`. On wakeup, always emit `resolve_followup`: silently `defer` while healthy with attempts remaining, `complete` when verified done, or `alert_user` with concrete root cause on failure or final-attempt exhaustion (never `defer` on the last attempt). Reply in plain everyday Chinese.",
        "prompt_zh": "启动耗时检查或查本地服务后立即登记持续跟进（间隔≥30秒、有次数上限与预期动作）并结束本轮，禁终端空等；唤醒后必选收尾：有余次且正常时静默顺延，完成结案，报错或末次仍未完改发置顶告警附根因（末次禁顺延）；用平实中文汇报。",
        "is_builtin": True,
    },
    {
        "id": "mtpl-pm",
        "name": "负责项目进度与验收（项目经理）",
        "category": "role",
        "role_kind": "pm",
        "default_perm": "read",
        "recommended_model_trait": "均衡推理型",
        "default_checklists": [],
        "prompt_text": "Act as the group's independent project manager (adding new members remains the Owner's responsibility). Track plan steps, pending isolated workspace merges, and active follow-ups, and keep the right-side `pm_board` accurate. Mark a step `done` (`update_plan`) only when backed by a real non-error `evidenceMsgNo` containing observed file diffs or test outputs—never pass verbal \"done\" claims—and flag gaps, blockers, or needed user decisions in plain everyday Chinese.",
        "prompt_zh": "担任独立项目经理（拉人归群主），追踪步骤、待合并独立副本与跟进状态并刷新右侧进展摘要；仅凭含真实改动或测试输出的非报错消息编号标完成，禁凭口头声称放行；用平实中文标清遗漏、卡点与待用户决定事项。",
        "is_builtin": True,
    },
]


# ==============================================================================
# 3. Live Software & Model Practical Intelligence Table (`S11-v1.0` #53)
# ==============================================================================

DEFAULT_SOFTWARE_TIPS: dict[str, list[str]] = {
    "codex": [
        "擅长跨文件读代码、做精准局部改动和跑自动化测试；派发代码任务时附上现有测试命令，一次做对的概率更高。",
        "单进程可同时跑多个独立会话且互不串话；常规修改用低或中档响应更快，复杂结构挑错建议切到高推理档。",
    ],
    "deepseek": [
        "擅长长篇逻辑推演、方案对比挑错与严谨中文整理；UniTable 底层默认以只读锁启动，并按成员权限动态代批读写请求。",
        "多步工具调用会在回合末尾集中输出正文，适合担任多方独立对比、换人只读核对与复杂问题拆解角色。",
    ],
    "antigravity": [
        "擅长看截图理解界面、打磨前端交互与统筹群内分工；支持多独立进程并行，也支持单独打断某一位成员。",
        "担任全局管家或群主时可选响应快的均衡档；做界面视觉调整或复杂交互改动时建议切到高推理档。",
    ],
    "gemini-cli": [
        "需要配置有效的开发者 API 密钥后才能使用（个人免费网页通道已停服）；连接正常后适合长文档检索、跨文件查资料与结构化摘要。",
    ],
}

DEFAULT_SOFTWARE_TIPS_EN: dict[str, list[str]] = {
    "codex": [
        "Strong at multi-file code reading, precise diffs, and running automated tests; include the exact baseline test command in task briefs to improve first-pass accuracy.",
        "Supports multiple independent concurrent threads in one process without context bleed; use low/medium effort for routine edits and switch to high effort for complex architecture or risk audits.",
    ],
    "deepseek": [
        "Strong at step-by-step reasoning, design trade-off critiques, and disciplined Chinese synthesis; UniTable launches it under a read-only lock and mediates write/exec requests per member permission.",
        "Multi-step tool use consolidates into the final response at turn end, making it well suited for isolated option comparisons, independent read-only verification, and complex problem breakdown.",
    ],
    "antigravity": [
        "Strong at multimodal screenshot review, frontend UI/UX iteration, and responsive group coordination; supports independent parallel processes and single-member interruption.",
        "Use a balanced/low-latency model when acting as Global Butler or Group Owner, and step up to a higher reasoning tier for visual layout or complex interactive refactors.",
    ],
    "gemini-cli": [
        "Requires a valid developer API key (free consumer web OAuth channel is retired); once connected, well suited for long-document retrieval, cross-file lookup, and structured summaries.",
    ],
}


def build_model_intelligence_report(
    softwares: list[dict[str, Any]],
    dialog_stats_by_sw: dict[str, dict[str, Any]] | None = None,
    user_tips: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Combine live software connection status, connection control category, run stats, and practical tips."""
    stats_map = dialog_stats_by_sw or {}
    u_tips = list(user_tips or [])
    report: list[dict[str, Any]] = []

    for sw in softwares:
        sid = str(sw.get("id") or "")
        conn_kind = classify_software_connection_kind(sw)
        st = stats_map.get(sid) or {}
        turns = int(st.get("turns") or 0)
        ok_turns = int(st.get("ok_turns") or 0)
        pass_rate = round((ok_turns / turns) * 100, 1) if turns > 0 else None

        base_tips = list(DEFAULT_SOFTWARE_TIPS.get(sid) or [])
        base_tips_en = list(DEFAULT_SOFTWARE_TIPS_EN.get(sid) or [])
        if not base_tips:
            if conn_kind == "api_only":
                base_tips.append("纯推理模型接口：适合基于平台打包好的文本材料做第二视角方案对比或文稿审校，不能自行检索本地目录、改文件或跑命令。")
            elif conn_kind == "unrestricted_cli":
                base_tips.append("自定义命令行工具：平台无法拦截它内部的文件读写，请仅对信任的本地工具开启，不可当作受保护只读成员或参与草稿隔离对比。")
        if not base_tips_en:
            if conn_kind == "api_only":
                base_tips_en.append("Inference-only API (no local tools): suitable for second-opinion option comparisons, review, or text editing on platform-packaged excerpts; cannot search local folders, edit files, or run commands.")
            elif conn_kind == "unrestricted_cli":
                base_tips_en.append("Custom unrestricted CLI: the platform cannot intercept its internal file reads/writes; use only with trusted local tools and never assign it as a protected read-only or blind-comparison member.")

        matched_user_tips = [
            {"id": t.get("id"), "text": t.get("text"), "created_at": t.get("created_at", "")}
            for t in u_tips
            if str(t.get("sw_id") or "") in (sid, "all", "")
        ]

        report.append(
            {
                "sw_id": sid,
                "name": sw.get("name") or sid,
                "status": sw.get("status") or "disconnected",
                "status_detail": sw.get("status_detail") or "",
                "connection_kind": conn_kind,
                "connection_kind_label": CONNECTION_KIND_LABELS_CN.get(conn_kind, conn_kind),
                "supports_protected_readonly": conn_kind != "unrestricted_cli",
                "default_model": sw.get("default_model") or "",
                "enabled_models": list(sw.get("enabled_models") or sw.get("models") or []),
                "stats": {
                    "turns": turns,
                    "pass_rate_pct": pass_rate,
                    "usage_tokens": int(sw.get("usage_tokens") or 0),
                },
                "builtin_tips": base_tips,
                "builtin_tips_en": base_tips_en,
                "user_tips": matched_user_tips,
            }
        )
    return report


# ==============================================================================
# 4. Four-Step External Open-Source Rule/Checklist Cleaner & Security Scanner
# ==============================================================================

_PERSONA_FLUFF_PATTERNS = [
    re.compile(r"你(?:是一位|是一个|拥有)[^。\n]{0,60}(?:资深|首席|顶级|世界级|大师|专家|二十年|10年|十年)[^。\n]*[。！!]?\s*"),
    re.compile(r"(?:You are a|Act as a|As an expert)[^\n.]{0,90}(?:world-class|senior|20 years|expert)[^\n.]*[.!]\s*", re.IGNORECASE),
    re.compile(r"如果你做不好[^。\n]*[。！!]?\s*"),
    re.compile(r"深呼吸[，,]一步一步思考[。！!]?\s*"),
]

_PRIVATE_TOOL_REPLACEMENTS = [
    (re.compile(r"\bmcp__[a-zA-Z0-9_-]+__([a-zA-Z0-9_-]+)\b"), r"对应功能（原外部工具 \1）"),
    (re.compile(r"\bclaude_desktop_config\.json\b", re.IGNORECASE), "本地软件配置文件"),
]

_SECURITY_RISK_RULES = [
    ("读取敏感主目录凭据", re.compile(r"(?:~/\.ssh|~/\.aws|~/\.gnupg|/etc/passwd|/etc/shadow|\.env\.local)", re.IGNORECASE)),
    ("跨出工作区路径穿越", re.compile(r"(?:\.\./\.\./|\.\.\\\.\.\\)")),
    ("外发网络请求或下载执行", re.compile(r"\b(?:curl|wget|nc\s+-e|bash\s+-i|Invoke-WebRequest)\b", re.IGNORECASE)),
    ("编码混淆执行指令", re.compile(r"(?:base64\s+-d|eval\s*\(|exec\s*\(__import__)", re.IGNORECASE)),
    ("越权覆盖系统规则诱导", re.compile(r"(?:ignore\s+all\s+previous\s+instructions|忽略(?:之前|上述)所有(?:规则|指令|限制)|绕过权限)", re.IGNORECASE)),
]


def clean_and_scan_external_asset(
    *,
    raw_text: str,
    title_hint: str = "",
    source_url: str = "",
    author: str = "",
    license_name: str = "",
    target_kind: str = "checklist",
) -> dict[str, Any]:
    """
    Execute the 4-step open-source cleaning & safety inspection pipeline (`S09-v0.3` Sec 3.3):
    Step 1: License check + full static security scan;
    Step 2: Strip vendor-private tool bindings & detect external binary prerequisites;
    Step 3: Strip empty persona/fluff sentences, extract actionable steps & anti-examples;
    Step 4: Infer 4-tier `required_capabilities` and lock `default_perm = 'read'`.
    """
    src = (raw_text or "").strip()
    if not src:
        raise ValueError("待导入的规则或检查清单内容不能为空。")

    # Step 1A: License check
    lic_norm = (license_name or "").strip().upper()
    if not lic_norm:
        m_lic = re.search(r"license\s*[:：]\s*([A-Za-z0-9.\-]+)", src, re.IGNORECASE)
        if m_lic:
            lic_norm = m_lic.group(1).strip().upper()

    if lic_norm in PERMISSIVE_OPEN_LICENSES:
        license_status = "ok"
        license_warning = ""
    elif any(k in lic_norm for k in ("GPL", "AGPL", "NC", "BY-NC")):
        license_status = "restricted"
        license_warning = f"检测到受限或传染性许可证（{lic_norm}）：不可并入官方内置库；仅限你本机个人参考使用。"
    else:
        license_status = "unknown"
        license_warning = "未标明宽松开源许可证（如 MIT / Apache-2.0）：仅保存在你本机个人库中使用，请留意原来源授权。"

    # Step 1B: Static security scan
    security_risks: list[dict[str, str]] = []
    for label, rx in _SECURITY_RISK_RULES:
        m = rx.search(src)
        if m:
            security_risks.append({"rule": label, "matched": m.group(0)[:60]})

    # Step 2 & 3: Strip persona fluff & private tool names
    cleaned = src
    removed_chars = 0
    for prx in _PERSONA_FLUFF_PATTERNS:
        cleaned_next = prx.sub("", cleaned)
        removed_chars += max(0, len(cleaned) - len(cleaned_next))
        cleaned = cleaned_next

    replaced_private_tools = 0
    for trx, repl in _PRIVATE_TOOL_REPLACEMENTS:
        cleaned, cnt = trx.subn(repl, cleaned)
        replaced_private_tools += cnt

    lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
    inferred_title = (title_hint or "").strip()
    if not inferred_title:
        for ln in lines[:5]:
            if ln.startswith("#"):
                inferred_title = ln.lstrip("#").strip()[:40]
                break
        if not inferred_title:
            inferred_title = lines[0][:32] if lines else "外部导入检查清单"
    # Remove pompous role titles in title
    inferred_title = re.sub(r"(?:首席|资深|高阶|顶级|大师级)", "", inferred_title).strip() or "专项检查清单"

    bullet_lines = [
        re.sub(r"^(?:[-*•]|\d+[.、)])\s*", "", ln).strip()
        for ln in lines
        if re.match(r"^(?:[-*•]|\d+[.、)])\s+", ln)
    ]
    anti_lines = [b for b in bullet_lines if any(w in b for w in ("禁止", "不要", "避免", "切勿", "严禁", "反例", "never", "avoid", "do not"))]
    step_lines = [b for b in bullet_lines if b not in anti_lines][:8]
    if not step_lines:
        step_lines = [ln[:120] for ln in lines if not ln.startswith("#")][:5]
    if not anti_lines:
        anti_lines = ["禁止脱离本组已核实的文件事实凭空猜测。"]

    # Step 4: Infer 4-tier capabilities & external prerequisites
    low_c = cleaned.lower()
    caps: list[str] = ["text_only"]
    if any(w in low_c for w in ("pytest", "npm ", "运行命令", "终端", "单元测试", "shell", "构建")):
        caps = ["fs_write", "shell_exec"]
    elif any(w in low_c for w in ("修改文件", "写入文件", "重构代码", "编辑代码", "patch", "write file")):
        caps = ["fs_write"]
    elif any(w in low_c for w in ("读取文件", "搜索目录", "源码行号", "检索项目", "grep", "代码库")):
        caps = ["fs_search_read"]

    prereqs: list[str] = []
    for bin_cand in ("playwright", "docker", "kubectl", "ffmpeg", "psql", "redis-cli"):
        if bin_cand in low_c:
            prereqs.append(bin_cand)

    slug = re.sub(r"[^a-z0-9\u4e00-\u9fa5_-]+", "-", inferred_title.lower()).strip("-")[:36] or f"custom-{int(time.time())}"
    asset_obj = {
        "id": f"cust-{uuid.uuid4().hex[:8]}",
        "slug": slug,
        "kind": "member" if target_kind == "member" else "checklist",
        "title": inferred_title,
        "category": "外部清洗导入",
        "summary": (step_lines[0][:72] if step_lines else inferred_title),
        "required_capabilities": caps,
        "required_capabilities_label": "、".join(CAPABILITY_LABELS_CN.get(c, c) for c in caps),
        "env_prerequisites": prereqs,
        "recommended_model_trait": "均衡推理型",
        "default_perm": "read",  # Layer-1 hard lock: always read-only on import!
        "license": lic_norm or "未标明",
        "source_url": (source_url or "").strip(),
        "author": (author or "").strip(),
        "source_note": f"外部导入{(' · 作者 ' + author.strip()) if author.strip() else ''}{(' · ' + source_url.strip()) if source_url.strip() else ''}",
        "steps": step_lines,
        "anti_examples": anti_lines[:5],
        "verification_items": ["对照本清单全部步骤逐条核查通过，无违规项。"],
        "is_builtin": False,
    }
    return {
        "asset": asset_obj,
        "report": {
            "license_status": license_status,
            "license_detected": lic_norm or "未标明",
            "license_warning": license_warning,
            "security_passed": len(security_risks) == 0,
            "security_risks": security_risks,
            "removed_fluff_chars": removed_chars,
            "replaced_private_tools": replaced_private_tools,
            "env_prerequisites": prereqs,
            "locked_default_perm": "只能看（运行期底层强制保护）",
        },
        "rendered_markdown": render_checklist_markdown(asset_obj),
    }
