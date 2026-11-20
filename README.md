# 知续 · KnowKeep

从 AI 对话与 Markdown 中提炼个人知识，审核后归入 Obsidian 主题笔记，并同步协作偏好到 Pi。

## 当前能力

- Chrome 扩展采集 ChatGPT 网页已完成的对话，写入本地 SQLite 并导出 Markdown。
- 增量读取 Pi、Codex 会话和外部 Markdown，调用本机 Pi 提炼偏好、想法、主题知识与项目进展。
- Obsidian 候选审核通过后，LLM 匹配已有主题页或建议新主题，由程序追加原文和来源。
- 保存归档方案与写入标记，支持部分失败后重试。
- 通过本地审核页管理网页偏好候选，通过 Obsidian 规则源发布 Pi 全局协作规则。
- Windows 登录和每天 09:00 执行日检，失败每分钟重试，最多重试 10 次。

## 环境

当前实现面向 Windows，使用 Python 3.10+ 标准库。会话提炼需要已安装并配置好的 Pi CLI，当前调用的提供商和模型为 `csbu/glm-5.3-flash`。请在本机配置相应提供商。

默认知识库为用户目录下的 `Documents/Obsidian Vault`。当前目录、模型等配置位于 `pi_session_capture.py` 和 `sync_pi_rules.py` 顶部。运行前检查这些设置。

## ChatGPT 网页采集

1. 运行 `python server.py`，首次启动会生成本地令牌。
2. 将 `chrome_extension/config.example.js` 复制为 `chrome_extension/config.js`，填入 `local_token.txt` 中的令牌。
3. 在 Chrome 扩展页面启用开发者模式，加载 `chrome_extension` 目录。
4. 刷新 ChatGPT 页面。服务监听 `http://127.0.0.1:8765`，对话写入 `data` 和 `obsidian_output`。

采集范围受网页当前已加载的消息限制。扩展依赖 ChatGPT 网页 DOM 结构。

## 会话与资料提炼

首次运行前创建采集状态，设置要开始采集的固定时间基线。下面的 PowerShell 命令以当前时间初始化，已有状态文件时跳过。

```powershell
python -c "import datetime,json,pathlib; p=pathlib.Path('pi-inputs/personal-knowledge-capture/capture_state.json'); p.parent.mkdir(parents=True,exist_ok=True); p.write_text(json.dumps({'baseline_at':datetime.datetime.now().astimezone().isoformat(),'session_files':[]}),encoding='utf-8') if not p.exists() else None"
```

若需要处理历史会话，在首次提炼前编辑 `baseline_at`，使用带时区的 ISO 时间。

将外部 Markdown 放入 `markdown_inbox`，然后运行 `python pi_session_capture.py`。会话按保存的文件位置增量读取，Markdown 按内容哈希重读，不受会话基线限制。

## 审核与规则发布

- 偏好、想法和知识候选写入 `07-待整理/待审核`。删除不接受的条目后，将笔记属性设置为 `status: 审核通过`。
- 下次日检会将条目归入 `01-个人偏好`、`02-主题知识` 或 `03-想法与问题` 的主题页，校验后删除候选。
- 项目进展写入 `04-项目/待核实的会话进展`，需要进一步核对。
- `python sync_pi_rules.py review-ui` 打开本地审核页，默认地址为 `http://127.0.0.1:8766/`。
- Pi 规则维护源为 `01-个人偏好/Pi协作规则.md`。在文件中用 `<!-- Pi-Agent-Rules:BEGIN -->` 和 `<!-- Pi-Agent-Rules:END -->` 包围规则正文。
- `python sync_pi_rules.py publish` 将规则发布到用户目录下 `.pi/agent/AGENTS.md` 的管理区域。候选中的 `publish_to_pi: true` 允许偏好在状态一致时随审核入库发布。

## 日检

`python sync_pi_rules.py daily-check` 执行日检。`install_pi_rules_watcher.bat` 安装并启动登录及每日计划任务，安装前完成模型、知识库规则源和采集状态配置。

当天会话完整批次成功后跳过重复提炼，网页 SQLite 使用独立游标和 24 小时节流。日检日志保存在本机 `rules_watcher.log`。

## 源码

| 文件 | 用途 |
|---|---|
| `server.py`、`chrome_extension/` | 网页采集与存储 |
| `pi_session_capture.py` | 会话及 Markdown 提炼 |
| `sync_pi_rules.py` | 日检、审核页与规则发布 |
| `knowledge_merge.py` | 审核后主题归档 |
| `obsidian_client.py` | Obsidian Local REST API 客户端 |
| `pi-inputs/personal-knowledge-capture/SKILL.md` | 提炼格式和证据约定 |

Obsidian API 客户端说明见 `OBSIDIAN_CLIENT.md`。`test_obsidian_client.py` 是连接实际 Obsidian 的接口实测脚本，运行前设置 `OBSIDIAN_API_KEY`，脚本会创建、更新和清理专用测试笔记。

## 当前边界

归档采用主题匹配后追加原文，跨批次近义条目合并仍待实现。项目进展的正式汇总及远程知识库备份仍待接入。调用 Pi 时会将待提炼内容发送给本机配置的模型提供商，模式脱敏覆盖范围有限。

仓库只包含源码、说明和配置示例。本地凭据、会话、SQLite、笔记产物、日志、状态、调试材料和缓存均由 `.gitignore` 排除。
