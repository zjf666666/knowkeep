# Obsidian Local REST API 客户端

需要启动 Obsidian 并启用 Local REST API 插件。本客户端使用 Python 标准库，默认连接 `http://127.0.0.1:27123`。通过环境变量 `OBSIDIAN_API_KEY` 或构造参数传入插件 API Key，避免将密钥写入代码或提交到仓库。

```python
from obsidian_client import ObsidianClient, ObsidianError

client = ObsidianClient()  # 从 OBSIDIAN_API_KEY 获取密钥
client.health()
client.list_files()  # 子目录示例：client.list_files("知识")
client.put_note("知识/例子.md", "# 想法\n\n内容\n")
# append_to_heading 的标题参数必须是从文档根开始的完整层级路径：
# 一级标题 ["想法"]，二级标题 ["想法", "细节"]；只写末级标题会 404。
client.append_to_heading("知识/例子.md", ["想法"], "\n新的内容\n")
text = client.read_note("知识/例子.md")
results = client.search("新的内容")
# client.delete_note("知识/例子.md")
```

`put_note` 会覆盖已有笔记；`delete_note` 会删除笔记。路径使用相对知识库根目录的正斜杠路径。HTTP 错误和连接错误抛出 `ObsidianError`，其中 `status` 和 `response` 提供服务端错误信息；连接问题的 `status` 为 `None`。列表和搜索返回插件原始 JSON 对象。

如使用 HTTPS，可传入 `base_url="https://127.0.0.1:27124"` 和正确配置信任插件证书的 `ssl_context`；默认保留 Python 的证书验证。该模块只提供接口封装，不自动修改知识库或启动 Obsidian。
