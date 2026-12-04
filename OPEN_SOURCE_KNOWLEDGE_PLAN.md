# 知续 (KnowKeep) 开源库驱动的新一代知识提炼与归档方案 (`knowkeep_oss`)

> **核心约束**：本方案采用**全新独立模块（Side-by-Side）**方式实现，所有代码与配置新增在 `knowkeep_oss/` 目录（及配套独立入口脚本 `run_oss_capture.py`）下，**严禁修改任何现有老代码文件**（包括但不限于 `pi_session_capture.py`、`sync_pi_rules.py`、`knowledge_merge.py`、`knowledge_context.py`、`server.py`、`obsidian_client.py` 及 `pi-inputs/personal-knowledge-capture/SKILL.md`）。

---

## 1. 背景与老实现的核心质量痛点

对 `2026-11-24` 老逻辑生成的 12 份待审核文档与 Obsidian 既有知识库进行对照分析后，定位出以下 6 类核心缺陷：

1. **60KB 盲切导致项目进展严重碎片化**：
   - 老实现按 60KB 切分会话并对每个 chunk 独立输出最终 Markdown（`found[k].extend`），跨 chunk 无状态传递也无事后 Reduce 汇总。
   - 导致单次 `Base64UrlCodec` 工作流运行（`feature-2026-11-23T17-08-12-303`）在一份文档里被拆成 **13 条前后矛盾的流水账**（从“预编译中”一直记到“停在 ITC v3”），且 chunk 2 之后因看不到首条用户消息反复输出“提出时间待核实，本批无用户消息”。
2. **跨会话（Pi + Codex 协同同一任务）无去重与对齐**：
   - 同一天使用 Pi 与 Codex 协同处理同一问题（如 `itc_readiness 无限递归`、`run.bat ASCII 化`、`飞书机器人 429 重试`）时，两边各自生成一套候选，内容重复甚至状态不一致。
3. **把单次任务指令/随口追问强行拔高为“个人偏好”**：
   - 因老 Prompt 允许“单次询问可作为偏好线索，标待确认”，模型把 `"你把问题发给我"`、`"这个是改的脚本吧，用脚本验证过了吗"`、以及针对单次 15 项改动的审查回复硬拆成多条“通用个人偏好”，且与既有《测试与验证》《编码与交付》《沟通与分析》高度重复，模型为绕过 `duplicate` 强行打标为 `supplement`。
4. **“主题知识”混入一次性项目状态与特定工程细节**：
   - 如 `"run.bat 改为纯 ASCII 后的修复落地状态如何？父仓库已提交"` 属于项目进度，却因既有笔记有“待核实”字样被模型当成 `02-主题知识` 的 `supplement` 提炼了两次。
5. **元数据幻觉与字符串拼接污染**：
   - **来源张冠李戴**：老代码未将 `origin`（`Codex` / `Pi`）传入分析载荷，导致 Codex 会话正文中全部自称 `Pi 会话`。
   - **项目标签失控**：同一项目衍生出 10+ 种前缀（`[DLP终端]`、`[DLP 终端]`、`[ai-workflow]`、`[DLP终端/ai-workflow]`、`[工程工作流（ai-workflow）]` 等）。
   - **自身调试混入工作日报**：把调试 `chatgpt_web_sync_v2`（个人知识沉淀脚本自身）的会话也提炼进了工作日报候选。
   - **对比文本双重拼接**：模型正文已写“已有内容对比”，脚本又二次硬拼，产生 `（已有内容对比：补充）（已有内容对比：补充；...。；相关笔记...）`。
6. **归档入库将审核脚手架原样倒进正式笔记**：
   - 老实现 `knowledge_merge.py` 直接在正式笔记末尾追加 `<!-- knowledge-merge:... -->`、文件偏移与大段“已有内容对比：已读取笔记全文...”过程说明，污染正式笔记，并在下次检索时造成恶性循环。

---

## 2. 开源库选型与架构设计

为避免手写脆弱的正则解析、文本切分、相似度计算与对比状态机，新实现 `knowkeep_oss/` 引入成熟开源库构建流水线：

### 2.1 核心开源组件栈

| 职责 | 选用开源库 | 解决的问题 |
| :--- | :--- | :--- |
| **结构化输出与强类型契约** | **`pydantic`** (+ **`openai`** SDK / Pi CLI 适配层) | 用 Pydantic Model 强制约束提炼输出、证据引用校验、枚举类型（`MemoryAction: ADD / UPDATE / NOOP`）、规范化项目名，替代手写字典校验。 |
| **Obsidian Frontmatter 与 Markdown AST 解析/重构** | **`python-frontmatter`** + **`markdown-it-py`** | 结构化读写 Obsidian YAML Frontmatter 与章节树（Heading AST），归档时精准合入对应章节并剥离审核脚手架，告别脆弱正则切分与文末垃圾追加。 |
| **混合检索与近义去重引擎** | **`rank-bm25`** + **`rapidfuzz`** | 在不强制依赖外部 Embedding 服务的前提下，对 Obsidian 既有笔记及同批次跨会话候选做 **BM25 关键词检索 + RapidFuzz 语义/ token 相似度去重**，自动拦截高度重叠的偏好与重复项目条目。 |
| **记忆操作范式（借鉴 Mem0 `ADD/UPDATE/NOOP`）** | **`mem0` 式两阶段提取-合并管线** | 借鉴开源 `mem0ai/mem0` 与 `langmem` 的核心架构：`Stage 1 (Session Whole-View Extraction)` → `Stage 2 (Cross-Chunk & Cross-Session Consolidation / Memory Update)`，保证同一事项只产出一份最终态记录。 |

> **环境兼容性要求**：本机为 Windows + Python 3.10，大模型可通过本机 `pi` CLI（已配置 `csbu/glm-5.3-flash`、`csbu/glm-5.3` 等，见 `~/.pi/agent/models.json`）或 OpenAI 兼容客户端调用。新模块应支持自动检测并安装所需的轻量纯 Python 开源包（`pydantic`, `python-frontmatter`, `markdown-it-py`, `rapidfuzz`, `rank-bm25`）。

---

## 3. 新实现 (`knowkeep_oss/`) 的模块划分与工作流

```text
chatgpt_web_sync_v2/
├── OPEN_SOURCE_KNOWLEDGE_PLAN.md      # 本设计方案文档
├── run_oss_capture.py                 # 新实现统一 CLI 入口（支持 --dry-run / --preview-dir / --apply-approved）
└── knowkeep_oss/
    ├── __init__.py
    ├── config.py                      # 路径、规范化项目白名单、排除工作区（如 chatgpt_web_sync_v2）、模型配置
    ├── schemas.py                     # 基于 Pydantic 的强类型数据契约
    ├── vault_store.py                 # 基于 python-frontmatter + markdown-it-py + rank-bm25 的 Obsidian 知识库索引与干净归档器
    ├── session_loader.py              # Pi / Codex JSONL 与 Markdown 增量加载器（保留真实 origin: "Pi" | "Codex" | "Markdown"）
    ├── extractor.py                   # 会话级提炼 + Map-Reduce 跨分片/跨会话合并引擎（借鉴 Mem0 记忆合并管线）
    └── tests/
        └── test_oss_pipeline.py       # 针对 6 大质量痛点的端到端自动化测试
```

### 3.1 关键设计机制（逐一根治 6 大质量问题）

#### 机制 A：会话级全局视角 + Map-Reduce 跨分片/跨会话合并（根治痛点 1 & 2）
1. **利用大模型长上下文，优先整会话单次提炼**：
   - `~/.pi/agent/models.json` 中 `glm-5.3-flash` 支持超大上下文窗口。单会话有效消息去噪后（过滤掉冗长无用的大段编译输出或截断单条超大 `toolResult`），绝大多数会话可在 **1~2 个大分片**内携带**完整用户消息链（Full User Spine）**完成提炼。
2. **强制携带“会话用户主线（User Message Spine）”**：
   - 即使超长会话需要分片，每个分片都必须附带该会话从头到尾的**所有 User 消息摘要/列表（含提问时间与 ID）**。彻底杜绝后半段分片报“本批次无新增用户消息、需求提出时间待核实”。
3. **Batch Reduce（同会话多 Chunk + 同批次跨 Pi/Codex 会话汇总合并）**：
   - 在写任何候选 Markdown 之前，对同一批次从所有会话提炼出的 `ProjectProgressItem`、`KnowledgeQA`、`PreferenceCandidate` 执行一次 **Consolidation Pass（先用 `rapidfuzz` + 项目/主题聚类，再对同类簇调用 LLM Reduce 合并）**：
     - 同一个需求或工作流运行（如 `Base64UrlCodec` / `feature-2026-11-23T17-08-12-303` 或 `USB 只读四通道改造`）在不同 chunk 或不同 Pi/Codex 会话中的中间状态被折叠，**只输出 1 条反映最终截止状态的完整项目进展**，并合并所有关键证据 ID 与时间范围。

#### 机制 B：项目名规范化白名单与自身仓库过滤（根治痛点 4 & 5）
1. **排除知识库自身维护会话**：
   - 根据会话 `header.cwd` 或内容路径识别：凡工作目录属于 `chatgpt_web_sync_v2` 或主题为修改本知识沉淀脚本本身的任务，**自动跳过 `projects`（工作日报项目进展）提炼**，且检索项目笔记时排除 `04-项目/个人知识沉淀/个人知识沉淀.md` 作为工作日报目标。
2. **规范化项目标签（Canonical Project Name Normalization）**：
   - 在 `config.py` 与 `schemas.py` 中定义标准项目名映射（支持配置扩展）：
     - `DLP终端`（匹配 `dlp-endpoint`, `rjepagent`, `rjepmonitor`, `USB只读`, `DLP 终端` 等纯终端 C++ 业务）
     - `ai-workflow`（匹配 `engineering-workflow`, `ai-workflow`, `DLP 终端工程工作流`, `ITC 验收流程改造` 等工程工作流引擎任务）
     - `feishu_knowledge_bot`（匹配 `飞书知识机器人`, `飞书知识库问答机器人`, `ai-productivity 飞书排查 Bot`, `feishu-kb-bot` 等）
   - Pydantic Validator 自动将五花八门的项目前缀归一到标准名称。

#### 机制 C：高门槛偏好与主题知识准入（根治痛点 3）
1. **个人偏好（`PreferenceCandidate`）硬性准入法则**：
   - **严禁将单次任务指令、单次追问、单次代码审查意见提炼为个人偏好**（废除“单次询问可作为偏好线索”）。
   - 候选偏好必须满足以下之一，且在 Pydantic Schema 中显式提供 `generalization_proof`：
     - 用户使用了明确的长期/跨任务规则表述（如“以后都…”、“记住…”、“不要再…”、“默认应该…”）；
     - 或者同一习惯在多轮/跨会话中被用户重复纠正。
   - **混合查重过滤**：用 `rapidfuzz` + `rank-bm25` 先与 `01-个人偏好/` 下所有既有条目比对，并用 LLM 判定：若核心要求已被既有条款（如《写完即自测/编译验证》《新流程验证需真实数据端到端重跑》《方案确认制》《决策权归属用户》）实质覆盖，即使项目场景不同也直接判定为 `NOOP`（丢弃），禁止为了凑数强行标为 `supplement`。
2. **主题知识（`KnowledgeQA`）硬性准入法则**：
   - 必须是**脱离当前具体会话/提交后依然成立的技术原理、排障机制、配置方法或工具坑位**（如“Git 未初始化子模块 gitlink 导致 ls-files 返回 ./”、“cmd set 环境变量双引号不剥离导致 ProxyError”、“Windows 控制台 QuickEdit 阻塞 subprocess 输出”）。
   - **严禁提炼某次具体文件是否已提交、某次测试跑没跑过等项目进度状态**（如“run.bat 改为纯 ASCII 后的修复落地状态如何？”一律归入项目进展或丢弃，不得进入 `02-主题知识`）。

#### 机制 D：真实来源注入与无污染归档（根治痛点 5 & 6）
1. **真实 `origin` 绑定**：
   - `session_loader.py` 为每条会话显式标记 `origin="Codex"` 或 `origin="Pi"`，并在 Pydantic 渲染 Markdown 时由代码生成规范来源行，禁止模型自行臆造“Pi 会话”。
2. **幂等对比标注**：
   - 对比结论由 Pydantic 结构化字段 `comparison_decision`、`comparison_reason`、`related_note_paths` 承载，渲染候选文档时由模板统一格式化一次，绝不重复拼接。
3. **干净归档器（`vault_store.py`）**：
   - 当候选笔记被标为 `status: 审核通过` 并执行归档时：
     - 使用 `python-frontmatter` 和 `markdown-it-py` 解析候选条目；
     - **自动剥离仅供审核阶段查看的脚手架信息**（如冗长的 `已有内容对比：已读取笔记 X 全文...`、文件字节偏移 `3823216–8746265` 等），只保留干净的正文、范围、精简来源（会话 ID + 日期 + 原话/证据摘要）；
     - 按正式笔记的原生格式（如 `01-个人偏好` 的二级标题 `## <主题>` 结构、`02-主题知识` 的 `## 主题：<名称>` 结构）优雅合入，不再在正式笔记里堆砌 `<!-- knowledge-merge:... -->` 与批次头部垃圾。

---

## 4. 交付与验证要求（供 Codex 执行）

1. **零侵入原则**：
   - `git status` 检查中，**任何原有跟踪文件不得被修改**；所有新增逻辑放入 `knowkeep_oss/` 与 `run_oss_capture.py`。
2. **独立状态与预览输出**：
   - 默认读取现有的 `pi-inputs/personal-knowledge-capture/capture_state.json`（只读获取基线或复制状态到 `knowkeep_oss/state/oss_capture_state.json`），絕不破坏老流程的 `capture_state.json`。
   - 支持 `--output-dir <path>`（默认可输出到 `obsidian_preview_oss/` 或指定目录，同时提供 `--write-vault` 写入 Obsidian `07-待整理/待审核`），方便直接对比新老生成质量。
3. **真实数据对比验证**：
   - 使用今天（`2026-11-23` ~ `2026-11-24`）实际触发老逻辑生成 12 份待审核文档的那几个 Pi / Codex 会话，用新流水线 `run_oss_capture.py` 跑出一版新的待审核文档（输出到 `obsidian_preview_oss/`），验证：
     - `Base64UrlCodec` 的 13 条碎片进展是否已合并为精炼的最终进展条目；
     - `USB 只读四通道` 的 5 条碎片进展是否已合并；
     - 随口追问（如 `"你把问题发给我"`、`"这个是改的脚本吧，用脚本验证过了吗"`）和项目状态问答（`"run.bat 改为纯 ASCII 后的修复落地状态如何"`）是否已被成功过滤；
     - `Codex 会话` 来源是否准确、项目名前缀是否统一、对比说明是否无重复拼接。
   - 编写并运行单元测试 `pytest` / `unittest`（`knowkeep_oss/tests/test_oss_pipeline.py`），确保解析、去重、合并、干净归档全部通过。

---

## 5. 第二阶段修复要求（解决“运行无进度看似卡住”与“生成文档残缺/半截”问题）

在首轮生成的 `obsidian_preview_oss/` 及用户实测运行 `python run_oss_capture.py --dry-run --output-dir obsidian_preview_oss` 中，暴露出以下 **4 个必须彻底修复的问题**：

### 5.1 问题 1：运行过程零控制台输出 + 无缓存，导致用户执行命令时以为程序卡死
- **现状缺陷**：
  - `run_oss_capture.py` 逐个会话调用 `pi` CLI（7 个会话 + 1 次 Reduce，共耗时 3~4 分钟），期间**没有任何 `print(..., flush=True)` 输出**，控制台一片空白。
  - 没有本地缓存，每次重跑同一批未变化的会话都要重新等待 3~4 分钟大模型调用。
- **修复要求**：
  1. **实时控制台进度输出**（符合用户个人偏好“工具入口与进度输出”）：
     - 启动时打印扫描到的会话数量，例如：`[knowkeep-oss] 发现 7 个待处理会话，开始提炼...`
     - 每个会话提炼前打印：`[knowkeep-oss] [1/7] 正在分析 Codex 会话 <session_id> (<title>)...`（若命中缓存则打印 `[缓存命中]`，若跳过自身仓库则打印 `[跳过自身维护会话]`）。
     - 跨会话归并时打印：`[knowkeep-oss] 正在执行跨会话同主题归并 (Reduce)...`
     - 写出预览文件时打印最终统计与耗时。所有 `print` 必须带 `flush=True`。
  2. **本地 SHA-256 提炼缓存**：
     - 在 `knowkeep_oss/state/.cache/` 下按 `(prompt_sha256, model)` 缓存 `extract_with_pi` 与 `reduce_with_pi` 的结构化返回结果（支持 `--no-cache` 强制刷新）。这样重跑相同会话时可在 1 秒内秒出结果！

### 5.2 问题 2：文件名被 `item.title[:45]` 硬切片砍成半句话
- **现状缺陷**：
  - `run_oss_capture.py` 用 `item.title[:45]` 截断长句标题作为文件名，产生了诸如：
    - `knowledge-004-中文 Windows 上 subprocess text=True 默认 GBK 解码子进.md`（“解码子进程输出”被砍成“解码子进”）
    - `knowledge-014-OpenLocalMachineGPO 报 0x800703EE（Win32 1006）表.md`（断在“表”）
    - `project-001-...已推送远程 dev.md`（“develop”被砍成“dev”）
    - `project-008-...已成功交.md`（“已成功交付”被砍成“已成功交”）
- **修复要求**：
  - 在 `MemoryItem` Schema 中增加专门的 **`slug_title`（或短主题名，限制在 8~24 个汉字/单词以内、语义完整的短标题，如 `Windows subprocess GBK解码问题`、`feishu_knowledge_bot 新架构修复汇总`、`USB只读策略通道拆分与GPO排障`、`Base64UrlCodec工作流端到端交付`）**，或者按同批次分类聚合生成规范完整的文档名，**严禁在单词或汉字词语中间硬切片 `[:45]` 产生半截文件名**！

### 5.3 问题 3：文末 `## 来源与证据` 把原始 `toolResult`/消息按 `[:240]` 硬砍成半截碎片
- **现状缺陷**：
  - `knowkeep_oss/vault_store.py` 的 `_evidence_quote(text)` 直接 `return value[:240]`，并且把会话里的原始终端输出（如 `FullName --- Length`、寄存器 dump、甚至 142 条编译日志）原样贴在文档下方，每条都在第 240 个字符处突然断掉（如 `1. 本地 develop 重置到远`、`D:\dlp-develop\...\featu`、`改用*`），导致整篇文档看起来全是一半一半的残次品！
  - 尤其是 `project-012-Base64UrlCodec：进展.md`：正文只有 1 行离线规则抠出的日志，下面却塞了 142 条半截终端输出（764 行）。
- **修复要求**：
  - **彻底废除在候选文档下方堆砌 `[:240]` 原始 `toolResult`/消息碎片的做法**！
  - 同样**废除 `run_oss_capture.py` 第 68-69 行把离线规则粗糙生成的 `Base64UrlCodec：进展`（含 142 条未过滤 toolResult）硬塞进模型结果里的粗糙兜底**；改为在 `model_adapter.py` 中确保 `Base64UrlCodec` 会话提取出结构完整的项目进展条目。
  - 来源信息必须浓缩为**完整、可读的句子**（包含：`Codex/Pi 会话 <session_id>`、北京时间范围、关键消息/提交 ID 列表、以及必要的完整用户原话短句，绝不允许出现话说一半断掉的 `[:240]` 残句或原始终端表格乱码）。

### 5.4 问题 4：正文必须严格遵循 `SKILL.md` 定义的完整结构化章节模板，不能只写一段话
- **现状缺陷**：
  - 首轮生成把所有笔记的正文简化成了一段孤零零的 `item.body` 文字，丢失了用户知识库要求的完整章节结构。
- **修复要求**：
  - `schemas.py`、`model_adapter.py` 与 `vault_store.py` 必须按三类知识的**完整结构化字段**生成与渲染 Markdown，每部分内容都必须是**完整通顺的句子/段落**（绝不截断）：
    1. **项目进展（`kind == "project"`）**——必须包含完整的**四段式结构**：
       ```markdown
       # [项目名] <完整简明的事项标题>

       1. **问题描述 / 需求描述（提出时间：<北京时间 YYYY-MM-DD HH:mm>）**：<完整说明背景、症状或需求目标与交付物>。
       2. **问题方案 / 需求方案（最终方案敲定时间：<北京时间或暂未定稿>）**：
          - **最终方案**：<完整说明用户拍板或已实施的最终方案>。
          - **否决方案**：<记录被否决的方案与理由；若无则写“未见否决记录”>。
       3. **问题进展 / 需求进展（最近进展时间：<北京时间 YYYY-MM-DD HH:mm>）**：<完整说明已完成改动、涉及的关键文件/提交 commit、测试/验证结果及剩余待办或核验边界>。
       4. **来源与已有知识对比（会话证据时间：<时间范围>）**：<Codex/Pi 会话 ID、关键消息/工具证据 ID 汇总>。（已有内容对比：<ADD/UPDATE 结论及关联既有笔记 [[wikilink]] 说明>）
       ```
    2. **主题知识（`kind == "knowledge"`）**——必须包含完整的**问题 / 解答 / 来源**结构：
       ```markdown
       # 主题：<完整简明的主题名称>

       - **问题**：<完整清晰的技术问题或故障现象描述>
       - **解答**：<完整的技术原理、根因分析、修复/配置方法及适用条件>
       - **来源**：<Codex/Pi 会话 ID、日期及关键证据定位>（已有内容对比：<ADD/UPDATE 结论及关联既有笔记 [[wikilink]]>）
       ```
    3. **个人偏好（`kind == "preference"`）**——必须包含完整的**五字段结构**：
       ```markdown
       # 个人偏好：<完整简明的主题>

       **主题**：<简短主题>

       - **偏好**：<完整可执行的期望做法>
       - **范围**：<通用 / 公司项目 / 个人/开源项目 / 学习项目>；<具体触发条件>
       - **来源**：<Codex/Pi 会话 ID、消息 ID 及完整用户原话引用>
       - **不确定性**：<长期性证据说明>（已有内容对比：<ADD/UPDATE/NOOP 结论及关联既有笔记 [[wikilink]]>）
       ```

---

## 6. 第三阶段修复要求（解决 Codex Assistant 消息丢失、同会话多 rollout 分段割裂、以及项目故障排查被误判为通用知识问题）

在验收 `obsidian_preview_oss/knowledge-009-OpenLocalMachineGPO 0x800703EE 环境故障.md` 时，定位出以下 **3 个必须修复的根因**：

### 6.1 根因 1：`session_loader.py` 漏掉 `"output_text"` 与 `msg.get("id")` 及环境上下文过滤，导致 Codex 会话 100% 的 Assistant 回复丢失
- **现状缺陷**：
  1. `knowkeep_oss/session_loader.py` 第 64 行写的是：
     `if isinstance(content,list): content="\n".join(str(x.get("text","")) for x in content if isinstance(x,dict) and x.get("type") in ("text","input_text"))`
     在 Codex 的 `.jsonl`（`response_item` -> `payload.type == "message"`）中，Assistant 回复的 content 块类型是 **`"output_text"`**！漏掉 `"output_text"` 导致所有 Codex 会话解析出的 Assistant 消息数量为 **0**（`ass=0`），模型完全看不到 Assistant 的代码走查、方案分析与进展汇报！
  2. 第 65 行取消息 ID 时写了 `row.get("id", i)`，而在 Codex `response_item` 中真实消息 ID 位于 `msg.get("id")`（即 `payload.id`，如 `msg_01a20821...`），导致 user/assistant 消息全变成了行号数字，或者只引用了 `tool` 消息，最终在 `_source()` 过滤掉 `tool` 后全部显示为 `关键消息 ID 为 无可定位消息 ID`！
  3. Codex 会把 `<environment_context>`、`<codex_internal_context`、`# AGENTS.md instructions` 作为 `role="user"` 写入 JSONL；未过滤这些系统注入块导致 `user` 消息列表膨胀，甚至引起 `pi` 调用超时。
- **修复要求**：
  1. 在 `knowkeep_oss/session_loader.py` 中，支持 `x.get("type") in ("text", "input_text", "output_text")`；
  2. 过滤掉以 `<environment_context>`、`<codex_internal_context`、`# AGENTS.md instructions` 开头的系统上下文文本块（参考 `pi_session_capture.py` 第 60-61 行）；
  3. 正确提取消息 ID：`str(msg.get("id") or row.get("id") or f"msg-{i}")`，并在 `vault_store.py` 的 `_source()` 中当 user/assistant 消息 ID 为空时回退展示关键 tool 证据 ID（如 `ctco_...`），**绝不允许再出现 `关键消息 ID 为 无可定位消息 ID`**。

### 6.2 根因 2：同一个 Codex 会话多次 resume 产生的多个 `rollout-*.jsonl` 分段文件未按 `session_id` 合并
- **现状缺陷**：
  - Codex 会话每次中断续跑都会生成一个新文件（如 `rollout-2026-11-23T19-18-33-01a20821...jsonl`、`rollout-2026-11-24T14-17-54-01a20821..._01a20c34...jsonl`、`rollout-2026-11-24T15-02-30-01a20821..._01a20c5c...jsonl`）。它们在 `session_meta` 中的 `session_id`（或主 UUID `01a20821-09a0-73b2-b7af-fdfa831057c0`）是同一个会话！
  - `load_jsonl()` 目前把每个文件当成独立 `Session` 提炼，导致后半段文件丢失了第一段里用户提出的“排查 DLP 终端 USB 只读策略下发后 U 盘仍可写及 `0x800703EE` 报错”的完整项目背景。
- **修复要求**：
  - 在 `load_jsonl()` 中，将具有相同 `session_id`（或文件名中主会话 UUID 相同）的多个 rollout 分段文件按时间顺序**合并为同一个 `Session` 对象**（去重相同 `message_id` / 时间戳的消息，保留最早的开场提问与最新的收尾进展），让模型拥有该会话从最初报障到最终定位的完整上下文。

### 6.3 根因 3：项目具体故障排查被误判为无项目归属的通用 `knowledge`
- **现状缺陷**：
  - 在会话 `01a20821-09a0-73b2-b7af-fdfa831057c0`（`CWD=D:\dlp-develop\dlp-endpoint-v130-wt`，项目为 `DLP终端`）中，用户与 AI 排查“USB 只读策略下发失败、`OpenLocalMachineGPO` 返回 `0x800703EE`（Win32 1006）”，核心是**定位 DLP 终端项目的具体故障根因（确认是测试机环境/卷损坏而非 `rjepagent` 调用方代码缺陷）并调整项目的 GPO 日志/校验方案**。
  - 但模型只将“GPO 日志回退”提成了 `project`，却把“`OpenLocalMachineGPO 0x800703EE` 故障排查与根因定位”単独提成了 `kind: knowledge, project: ''`，丢失了它是 **`DLP终端` 项目问题排查进展**的核心属性！
- **修复要求**：
  1. 在 `knowkeep_oss/model_adapter.py` 的 `SYSTEM_PROMPT` 与 `REDUCE_PROMPT` 中明确遵守 `SKILL.md` 的分类优先级：
     - **凡是在具体项目工作区（如 `dlp-endpoint` -> `DLP终端`、`ai-workflow`、`feishu_knowledge_bot`）中排查具体业务故障/Bug（包括定位出故障根因是测试机环境如 `OpenLocalMachineGPO 0x800703EE`、代码缺陷或配置问题，以及围绕该故障所做的补丁归档、代码回退、GPO 前后读取校验方案演变），必须完整体现在该项目的 `kind: "project"`（项目问题排查/需求进展）条目中！**
     - 如果其中包含跨项目可复用的通用 Windows/工具排障机理（如 `0x800703EE` 的通用含义），即使额外提炼 `knowledge`，该具体项目故障的起因、排查证据（`ProcMon`、`gpedit.msc` 交叉验证证明非 `rjepagent` 代码缺陷）与方案演进（四通道拆分导出补丁 -> 回退锚点日志 -> 改为操作 GPO 前后读取 pol 文件校验）也**必须合并进 `[DLP终端] USB 只读策略失效与 OpenLocalMachineGPO 0x800703EE 排障` 的 `project` 进展条目**中，不能把核心根因排查过程从项目进展里剥离出去！
  2. 在 `run_oss_capture.py` 写出预览文件到 `output_dir` 前，**先清理 `output_dir` 下旧的 `*.md` 预览文件**，防止多次运行残留不同编号的重复文件。



---

## 7. 第四阶段改造要求（核心个人偏好内联常驻 `AGENTS.md` 防长上下文遗忘 + 审核通过自动发布同步）

### 7.1 背景与根因
1. **长上下文遗忘隐患**：目前 `sync_pi_rules.py` 在 `~/.pi/agent/AGENTS.md` 与 `~/.codex/AGENTS.md` 中只写了一句外部文件读取指针（`开始处理用户任务前，读取 .../PERSONAL_PREFERENCES.md`）。当 AI 通过工具读取外部文件时，读取结果仅作为普通 `toolResult` 消息进入历史；一旦对话变长（数十轮工具调用）或触发上下文压缩（`/compact`），早期 `toolResult` 会被稀释或截断，导致 AI 在长对话后半段“忘掉”用户的核心协作偏好。
2. **手动同步痛点**：当用户在 Obsidian `07-待整理/待审核/` 中将某篇新提炼的 `preference-*.md` 改为 `status: 审核通过` 时，`run_oss_capture.py` 的 `apply_approved_oss_candidates()` 只把它归档进了 `01-个人偏好/`，没有自动把新增的核心通用偏好同步到 `Pi协作规则.md` 并触发 `AGENTS.md` 发布。

### 7.2 具体改造要求（由 Codex 实现并写单测验证）
1. **在 `sync_pi_rules.py` 中将核心协作偏好直接内联进 `AGENTS.md` 受控区域**：
   - 修改 `build_global_block(rules: str, state: dict)` 与 `codex_publication(rules: str, state: dict)`：
     - 将 `rules.strip()`（即 `01-个人偏好/Pi协作规则.md` 中 `<!-- Pi-Agent-Rules:BEGIN -->` 到 `END` 的核心协作规则正文）**直接内联写入** `~/.pi/agent/AGENTS.md` 和 `~/.codex/AGENTS.md` 的受控标记块内，确保每一轮请求和上下文压缩后核心偏好始终作为顶层 System/Developer 指令常驻！
     - 同时在受控块末尾保留按需检索指引：
       - 用户本次明确指令优先于个人偏好；
       - 项目性质明确时，按 `C:/Users/ruijie/Documents/Obsidian Vault/01-个人偏好/适用场景/适用场景索引.md` 查阅对应场景与主题偏好明细；
       - 涉及具体项目排障或通用技术问题时，按需查阅 `C:/Users/ruijie/Documents/Obsidian Vault/04-项目/` 与 `02-主题知识/`。
     - 同步更新 `rules_in_global()` 与 `codex_publication_status()`，使其兼容并校验内联后的 `AGENTS.md` 正文（同时继续写出 `PERSONAL_PREFERENCES.md` 保持向后兼容）。
2. **在 `run_oss_capture.py` 的 `apply_approved_oss_candidates()` 中实现偏好审核通过后自动同步 `AGENTS.md`**：
   - 当 `07-待整理/待审核/` 下 `kind: preference` 的候选文档被用户改为 `status: 审核通过` 时：
     - 除了将其归档写入 `01-个人偏好/<主题>.md` 外；
     - 若该候选带有 `publish_to_pi: true`（或属于 `通用` 范围的明确偏好规则，且非 `merge_mode: replace` 的存量迁移），自动将该条偏好（`- **<主题>**：<偏好内容>（适用：<范围>）`）幂等追加到 `01-个人偏好/Pi协作规则.md` 的 `Pi-Agent-Rules` 区域（使用 `<!-- approved-note:<hash> -->` 防重复），并自动调用 `sync_pi_rules.cmd_publish()` 刷新 `~/.pi/agent/AGENTS.md` 与 `~/.codex/AGENTS.md`。
3. **测试与实测验证**：
   - 执行 `python sync_pi_rules.py publish` 与 `python sync_pi_rules.py check`，确认 `~/.pi/agent/AGENTS.md` 和 `~/.codex/AGENTS.md` 均已直接内联核心规则正文且状态为 `OK`。
   - 在 `knowkeep_oss/tests/test_oss_pipeline.py` 和 `test_daily_check.py` 中补充单元测试，运行 `python -m pytest knowkeep_oss/tests/test_oss_pipeline.py test_daily_check.py -q` 确保全部测试通过。

---

## 8. 第五阶段改造要求（彻底移除 `Pi协作规则.md` 依赖 + Obsidian 知识库收敛为三分类 + 迁移闭环验证）

### 8.1 改造目标
1. **彻底移除 `01-个人偏好/Pi协作规则.md` 及其同步检查**：
   - 本机 `~/.codex/AGENTS.md` 与 `~/.pi/agent/AGENTS.md` 已固定内联核心协作规则并附带 Obsidian 目录按需查阅指引，后续**永远不再需要 `01-个人偏好/Pi协作规则.md`**，也不再需要在每日定时任务中检查或同步 `Pi协作规则.md`。
   - 修改 `sync_pi_rules.py`：
     - 在 `daily_check_once()` 中：只执行 `apply_approved_oss_candidates(OSS_VAULT)` 与 `run_daily_oss_capture()`（以及待审核提醒），**不再调用 `apply_approved_notes()`、`sync_codex_published()`、`cmd_check()`、`maybe_run_daily_analysis()`**，彻底解除对 `VAULT_RULES`（`01-个人偏好/Pi协作规则.md`）的文件存在性依赖。
     - 在 `cmd_check()` 和 `notification_pending()` 中：当 `VAULT_RULES`（`Pi协作规则.md`）不存在时，直接视为规则已内联固定（返回 `0` / `draft_changed = False`），绝不报错。
   - 删除 Obsidian 中的 `C:\Users\ruijie\Documents\Obsidian Vault\01-个人偏好\Pi协作规则.md`。

2. **将 Obsidian 知识库正式目录收敛为清晰的三分类（`01-个人偏好`、`02-主题知识`、`03-项目`）**：
   - **三分类边界定义**：
     - `01-个人偏好`（`kind: preference`）：用户对 AI 协作、编码、测试、沟通、学习方式的跨任务规矩。
     - `02-主题知识`（`kind: knowledge`）：**脱离具体业务项目仍成立的跨项目通用技术原理、语言/编译器机制、通用工具链配置与排障方法**（如 NFA、Windows 编码问题、Orca 与 Antigravity 接入配置）。
     - `03-项目`（`kind: project`，由原 `04-项目` 重命名，并吸纳原 `03-想法与问题`、`05-决策与经验` 中绑定具体项目的设计想法与架构决策）：所有围绕具体项目（`DLP终端`、`feishu_knowledge_bot`、`ai-workflow`、`个人知识沉淀`、`埋点异常自动化闭环`）的需求构想、设计决策、Bug 排障与进展。
   - **目录清理与重命名**：
     - 读取即将删掉的冗余/跨界笔记内容作为测试上下文输入：
       1. `03-想法与问题\Orca 多 Agent 编排.md`（应作为通用工具链知识归入 `02-主题知识\Orca 接入 Antigravity.md`）
       2. `03-想法与问题\Pi 会话自分析与知识分类.md`（属于“个人知识沉淀”项目的设计决策，应作为 `kind: project, project: 个人知识沉淀` 归入 `03-项目`）
       3. `02-主题知识\知识采集与增量提炼.md`（属于“个人知识沉淀”项目的增量基线与收件箱架构设计，不属于通用技术知识，应从 `02-主题知识` 删除并作为 `kind: project, project: 个人知识沉淀` 归入 `03-项目`）
     - 删除空目录/废弃目录：`03-想法与问题`、`05-决策与经验`、`06-来源`，以及 `02-主题知识\知识采集与增量提炼.md`。
     - 将 `04-项目` 目录重命名（或合并迁移）为 **`03-项目`**！
   - **代码路径同步更新为 `03-项目`**：
     - 更新 `knowkeep_oss/extractor.py`（`compare_existing` 中 `project` 对应文件夹改为 `"03-项目"`）、`knowkeep_oss/config.py`（在 `PROJECT_ALIASES` 中加入 `"个人知识沉淀": ("个人知识沉淀", "知识采集", "会话自分析", "知识分类")`）、`run_oss_capture.py`（`apply_approved_oss_candidates` 中 `project` 默认归档目录改为 `"03-项目"`）。
     - 更新 `~/.codex/AGENTS.md` 和 `~/.pi/agent/AGENTS.md` 中的按需查阅路径，将 `04-项目/` 更新为 `03-项目/`。
     - 更新 `00-导航\知识库使用说明.md`、`00-导航\首页.md`、`00-导航\主题索引.md` 中的目录表与索引链接（移除 `Pi协作规则`、`03-想法与问题`、`05-决策与经验`、`06-来源`，将项目目录更新为 `03-项目`）。

3. **端到端分类与入库验证（用被删掉的 3 篇跨界笔记内容作为输入走完整流程）**：
   - 将上述被删掉的 3 篇笔记（`Orca 多 Agent 编排`、`Pi 会话自分析与知识分类`、`知识采集与增量提炼`）的内容构造为 `Session` / 候选输入，通过新分类规则生成待审核文档到 `07-待整理/待审核/`：
     - 验证 `Orca 多 Agent 编排` 被识别为 `kind: knowledge`，关联并指向 `02-主题知识/Orca 接入 Antigravity.md`；
     - 验证 `Pi 会话自分析与知识分类` 与 `知识采集与增量提炼` 被识别为 `kind: project, project: 个人知识沉淀`，指向 `03-项目/个人知识沉淀/个人知识沉淀.md`（或 `03-项目/个人知识沉淀.md`）；
   - 将这批验证候选设为 `status: 审核通过`，调用 `apply_approved_oss_candidates(vault)`，验证它们被准确归档进 `02-主题知识` 和 `03-项目` 对应的正式笔记中，且 `07-待整理/待审核/` 中原有的 12 篇今日待审核文档保持完好（并重新刷一次 `compare_existing` 使关联路径指向新的 `03-项目`）。
   - 运行 `python -m pytest knowkeep_oss/tests/test_oss_pipeline.py test_daily_check.py -q` 确保全部测试通过。

---

## 9. 第六阶段改造要求（注册本机 Obsidian MCP `semantic-vault-mcp` + 自动维护 Vault 根目录 `INDEX.md` + `AGENTS.md` 去路径化 MCP 单一入口）

### 9.1 改造目标
彻底消除 `~/.codex/AGENTS.md` 与 `~/.pi/agent/AGENTS.md` 中的任何本机硬编码文件绝对路径（如 `C:/Users/ruijie/...`），改为统一通过本机 Obsidian 已启用并运行在 `http://127.0.0.1:3001/mcp` 的 `semantic-vault-mcp` 插件读取知识库根目录的 `INDEX.md` 与按需检索单篇笔记，实现跨机器、跨工具（Codex / Pi / Claude）零路径修改迁移。

### 9.2 具体改造要求（由 Codex 端到端实现并验证）
1. **将 Obsidian `semantic-vault-mcp` 注册到 Pi 与 Codex 的 MCP 配置中**：
   - 从 Obsidian 插件配置 `.obsidian/plugins/semantic-vault-mcp/data.json` 读取 `httpPort`（`3001`）与 `apiKey`（`mfYxN4l_TIiZgfzciHQnUJJXAXAN2Bb_KUyq1K1Q7Ts`）。
   - 在 `C:\Users\ruijie\.pi\agent\mcp.json` 的 `mcpServers` 中新增 `"obsidian-vault"`：
     ```json
     "obsidian-vault": {
       "type": "http",
       "url": "http://127.0.0.1:3001/mcp",
       "headers": {
         "Authorization": "Bearer mfYxN4l_TIiZgfzciHQnUJJXAXAN2Bb_KUyq1K1Q7Ts"
       },
       "description": "读取与检索本机 Obsidian 个人知识库 (INDEX.md / 01-个人偏好 / 02-主题知识 / 03-项目)"
     }
     ```
   - 在 `C:\Users\ruijie\.codex\config.toml` 中注册 `[mcp_servers.obsidian_vault]`（使用 Codex 支持的 streamable HTTP URL `url = "http://127.0.0.1:3001/mcp"` 及 bearer token header 或本地轻量 stdio-to-http 转发桥，必须用真实请求验证 MCP `initialize` + `tools/list` 握手与读取 `INDEX.md` 可正常工作）。
2. **在 Obsidian Vault 根目录生成并自动维护 `INDEX.md`**：
   - 在 `knowkeep_oss/vault_store.py` 中新增函数 `update_vault_index(vault: Path) -> Path`，并在 `run_oss_capture.py` 的 `apply_approved_oss_candidates(vault)` 每次归档结束后自动调用它刷新 `vault / "INDEX.md"`（同时在 `VaultIndex.__init__` 中排除 `"INDEX.md"` 避免把索引页本身当成业务笔记关联）。
   - `INDEX.md` 的内容结构（全部使用相对于 Vault 根目录的相对路径，不含任何盘符或本机用户名路径）：
     1. **上半部分：`## 核心协作规则（常驻遵守）`**——包含 9 条核心协作规则正文（1. 先判断任务类型；2. 授权后自主执行；3. 沟通方式；4. 结论基于证据；5. 改动保持克制；6. 交付前验证；7. 决策归属用户；8. 中断后续做；9. 根因导向）。
     2. **下半部分：`## 按需查阅索引（仅在命中对应场景/主题/项目时通过 Obsidian MCP 读取单篇，禁止全量读取）`**：
        - `### 01-个人偏好（按触发场景单篇选读）`：自动扫描 `01-个人偏好/*.md`，列出每篇的相对路径（如 `01-个人偏好/Git与并行开发.md`）与一句话摘要/触发场景；
        - `### 02-主题知识（跨项目通用技术）`：自动扫描 `02-主题知识/*.md`，列出相对路径与包含的子主题摘要；
        - `### 03-项目（具体项目需求、设计决策与排障进展）`：自动扫描 `03-项目/*.md`，列出相对路径与项目摘要。
   - 立即运行一次 `update_vault_index(config.VAULT)` 生成首版 `C:\Users\ruijie\Documents\Obsidian Vault\INDEX.md`。
3. **更新 `~/.codex/AGENTS.md` 与 `~/.pi/agent/AGENTS.md`（及 `sync_pi_rules.py` 的生成模板）为无绝对路径的 MCP 单一总入口**：
   - 受控块内**不得包含任何 `C:/Users/...` 本机路径**，统一写为：
     ```markdown
     ## 个人知识库与协作规范（Obsidian MCP 单一入口）

     本机已挂载 Obsidian 知识库 MCP（`obsidian-vault` / `obsidian_vault`）：
     1. 开始处理任务前、切换任务阶段（分析→编码→测试/提交）或上下文压缩后，必须通过 Obsidian MCP 读取知识库根目录的 `INDEX.md`，严格遵守其中的核心协作规则。
     2. 仅当任务命中 `INDEX.md` 中列出的特定偏好场景（`01-个人偏好/`）、技术主题（`02-主题知识/`）或具体项目（`03-项目/`）时，通过 Obsidian MCP 按相对路径读取或检索对应单篇笔记（禁止全量读取）。用户本次明确指令优先。
     ```
4. **测试与端到端验证**：
   - 通过 HTTP 请求实测 `http://127.0.0.1:3001/mcp` 读取刚刚生成的 `INDEX.md` 成功；
   - 在 `knowkeep_oss/tests/test_oss_pipeline.py` 中补充 `update_vault_index` 与归档后自动刷新 `INDEX.md` 的单元测试，运行 `python -m pytest knowkeep_oss/tests/test_oss_pipeline.py test_daily_check.py -q` 确保全部通过。

---

## 10. 第七阶段改造要求（项目进展免审核直写 `03-项目` + 每周一个文档自动更新 + 最多保留 10 个周文档 + 淘汰时自动记入《项目历史总览.md》）

### 10.1 核心业务规则
1. **`kind == "project"` 免审核直写**：
   - 每日提炼或运行 `run_oss_capture.py --write-vault` 时：
     - 只有 `kind in ("preference", "knowledge")` 的条目才写入 `10-待审核/`（`status: 待审核`）；
     - 所有 `kind == "project"` 的条目**不再进入 `10-待审核/`**，而是直接自动写入/更新到 `03-项目/` 当周的周文档中！
2. **每周一个周报文档（`03-项目/项目周报-YYYY-Www（MM.DD-MM.DD）.md`），同周自动更新**：
   - 根据条目的会话证据时间（或运行当天日期）计算所属 ISO 自然周（周一至周日，例如 `2026-11-23` 至 `2026-11-29` 为 `03-项目/项目周报-2026-W48（11.23-11.29）.md`）。
   - 周文档结构专门面向「AI 一键生成周报 + 人一眼看清本周各项目做了什么/什么没做」：
     - 顶部汇总区：`## 本周完成与待办总览`（按项目列出：**已完成（做了什么）** 与 **未完成/遗留（什么没做）**）；
     - 明细区：按项目分组（如 `## DLP终端`、`## feishu_knowledge_bot`），每个具体问题/需求作为一个子章节（`### <slug_title>`，包含 `交付状态`、`1. 问题描述`、`2. 解决方案（最终方案/否决方案）`、`3. 当前进展`、`4. AI 检索上下文`）。
     - **同周幂等更新**：同一周内如果同一个项目的同一主题（`slug_title` 相同或高度相似）再次更新，直接替换该子章节为最新进展，并重新生成顶部的《本周完成与待办总览》，绝不在同一周文档里重复追加相同问题！
3. **最多保存 10 个周文档 + 删除时自动归档摘要到 `03-项目/项目历史总览.md`**：
   - 在 `knowkeep_oss/vault_store.py` 中新增函数 `write_weekly_project_items(vault: Path, items: List[MemoryItem], ref_date: str) -> Path` 与 `prune_weekly_project_docs(vault: Path, max_keep: int = 10) -> List[Path]`。
   - 每次更新周文档时，同时在 `03-项目/项目历史总览.md` 中维护各周的精简统计（特别是当 `03-项目/项目周报-*.md` 数量超过 `max_keep=10` 需要删除最老的周文档前，**必须先把被删除周文档的概览信息「周期、涉及项目、已完成事项（做了什么）、未完成/遗留事项（什么没做）」永久写入 `03-项目/项目历史总览.md` 的历史归档表中，然后再删除该旧周文档**）。
   - `03-项目/项目历史总览.md` 还应包含当前在架周报文档的汇总统计（做了什么、什么没做），方便用户和 AI 随时全局查看。
4. **存量清理与立即迁移**：
   - 将当前 `C:\Users\ruijie\Documents\Obsidian Vault\10-待审核\` 下的 **10 篇 `project-2026-11-25-*.md`** 直接通过该新逻辑写入 `03-项目/项目周报-2026-W48（11.23-11.29）.md` 并更新 `03-项目/项目历史总览.md`，然后从 `10-待审核/` 中删除这 10 篇 `project-*.md`（使 `10-待审核/` 中只保留 `knowledge-2026-11-25-005` 和 `008` 两篇待审核文档）。
   - 自动刷新 `Vault/INDEX.md`。
5. **单元测试验证**：
   - 在 `knowkeep_oss/tests/test_oss_pipeline.py` 中新增测试：
     1. 验证 `--write-vault` 时 `project` 直接进入 `03-项目/项目周报-*.md` 而不进 `10-待审核/`，`knowledge`/`preference` 才进 `10-待审核/`；
     2. 验证当 `03-项目/项目周报-*.md` 超过 10 个（例如创建 12 个周文档）时，最老的 2 个被自动删除，且它们里面“做了什么、什么没做”的摘要被完整记录到了 `03-项目/项目历史总览.md` 中。
   - 运行 `python -m pytest knowkeep_oss/tests/test_oss_pipeline.py test_daily_check.py -q` 确保全部通过。

---

## 11. 第八阶段修正要求（区分「周报文档保留详细需求/Bug内容」与「项目历史总览.md 归档极简记账」）

### 11.1 核心修正点（由 Codex 执行并验证）
1. **`03-项目/项目周报-YYYY-Www（MM.DD-MM.DD）.md`（每周文档 —— 供 AI 写周报的完整素材）**：
   - **不能只剩标题**！必须保留该周每个项目下完成了什么需求、改了什么 Bug 的**完整详细内容**（交付状态、问题描述、解决方案、当前进展、AI 检索上下文），这样周末 AI 才能根据里面的详细内容生成周报。
   - 排版要求：同一个项目（如 `DLP终端`、`feishu_knowledge_bot`）的所有任务全部归在同一个 `## DLP终端` / `## feishu_knowledge_bot` 章节下（不要把同一个项目拆成多个平级项目块，也不要把 `飞书知识库机器人` 和 `feishu_knowledge_bot` 拆成两个不同项目名，统一归一化为 `feishu_knowledge_bot`）。
   - 周报顶部的 `## 本周完成与待办总览` 也按项目汇总列出本周已完成的需求/Bug 修复与未完成/遗留项（每项单行清晰换行，绝不出现多行 `1. ... \n 2. ...` 直接拼接在 `- **标题**：` 后面导致 Markdown 列表断行错乱的问题！）。
2. **`03-项目/项目历史总览.md`（总统计与淘汰归档文档 —— 极简记账）**：
   - 只记录每个项目完成了什么需求、改了什么 Bug 的**简短条目名称**（格式如：`DLP终端 / 需求工作流端到端验证`、`DLP终端 / 资源管理器右键崩溃定位与菜单接口修复`），**严禁把长篇的 `1. ... 2. ... 3. ...` 验证细节塞进《项目历史总览.md》**！
   - **同名/同主题持续优化合并**：如果同一个项目的同一个需求或 Bug 在后续会话或后续周次中又出现了新的 Bug 修复或迭代，在《项目历史总览.md》中不要重复罗列多条，也不要写长篇细节，直接合并在该条后面补上 `（持续优化）`（例如：`DLP终端 / 需求工作流端到端验证（持续优化）`、`feishu_knowledge_bot / 大模型限流重试机制（持续优化）`）。
   - **换行排版**：《项目历史总览.md》中的 `- **已完成/做了什么**：` 和 `- **未完成/遗留/什么没做**：` 下面使用清晰的子列表（每条占一行 `  - <项目> / <需求或Bug名>`）或干净的单行分号分隔，绝不允许出现换行断裂的半截编号。
3. **清理无用的非脚本生成项目文档**：
   - 确保 `03-项目/` 下没有 `个人知识沉淀.md` 和旧的独立 `飞书知识机器人.md`，只有 `项目周报-*.md` 和 `项目历史总览.md`。
   - 从缓存 `knowkeep_oss/state/.cache/816c5fdc978def1a9858bf2604bafda51ff0e02a3ba264ac77f237d05c4e9147.json` 中取出全部 10 条 `kind == "project"` 的完整 `MemoryItem` 重新生成 `03-项目/项目周报-2026-W48（11.23-11.29）.md`（含完整详细章节）和 `03-项目/项目历史总览.md`（极简条目记账），并刷新 `INDEX.md`。
   - 运行 `python -m pytest knowkeep_oss/tests/test_oss_pipeline.py test_daily_check.py -q` 确保全部测试通过。
