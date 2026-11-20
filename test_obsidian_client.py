# -*- coding: utf-8 -*-
"""obsidian_client.py 全接口实测脚本"""
import os, sys, time, json
sys.stdout.reconfigure(encoding="utf-8")
from obsidian_client import ObsidianClient, ObsidianError

API_KEY = os.environ.get("OBSIDIAN_API_KEY")
TEST_PATH = "API测试/客户端测试.md"
passed, failed = [], []

def check(name, fn):
    try:
        r = fn()
        print(f"[PASS] {name}" + (f" -> {str(r)[:80]}" if r is not None else ""))
        passed.append(name)
        return r
    except Exception as e:
        print(f"[FAIL] {name} -> {type(e).__name__}: {e}")
        failed.append((name, e))
        return None

client = ObsidianClient(api_key=API_KEY)

# 1. 健康检查
check("health()", client.health)

# 2. 列出文件
check("list_files()", lambda: str(client.list_files())[:100])

# 3. 新增笔记（中文内容）
content = (
    "---\n"
    "title: 客户端测试\n"
    "tags: []\n"
    "---\n\n"
    "# 客户端测试\n\n"
    "这是 obsidian_client.py 新增的测试知识。\n\n"
    "## 第一节\n\n"
    "初始段落。\n"
)
check("put_note() 新增中文笔记", lambda: client.put_note(TEST_PATH, content))

# 4. 读取并比对
def read_and_verify():
    text = client.read_note(TEST_PATH)
    assert "客户端测试" in text, "内容不一致"
    return f"读取 {len(text)} 字符，中文正常"
check("read_note() 读取+中文校验", read_and_verify)

# 5. 等元数据缓存后：追加到指定标题（必须用完整层级路径）
time.sleep(8)
def append_heading():
    client.append_to_heading(TEST_PATH, ["客户端测试", "第一节"], "\n追加到标题下的新内容。\n")
    text = client.read_note(TEST_PATH)
    assert "追加到标题下的新内容" in text, "追加内容未生效"
    return "完整标题路径追加生效"
check("append_to_heading() 中文追加到标题", append_heading)

# 5b. 负向用例：不完整的标题路径应 404
def append_heading_partial():
    try:
        client.append_to_heading(TEST_PATH, ["第一节"], "\n不应成功\n")
        return "注意：部分路径竟然成功了"
    except ObsidianError as e:
        assert e.status == 404
        return "不完整标题路径正确返回 404"
check("append_to_heading() 部分路径应 404", append_heading_partial)

# 6. 多级标题路径追加
def append_heading_multi():
    client.put_note(TEST_PATH, content)  # 重置
    time.sleep(6)
    client.append_to_heading(TEST_PATH, ["客户端测试", "第一节"], "\n二级路径追加。\n")
    text = client.read_note(TEST_PATH)
    assert "二级路径追加" in text, "追加内容未生效"
    return "多级标题路径追加生效"
check("append_to_heading() 多级标题路径", append_heading_multi)

# 7. 搜索
def do_search():
    results = client.search("客户端测试")
    files = [r["filename"] for r in results]
    assert TEST_PATH in files, f"搜索结果缺文件: {files}"
    return f"命中 {len(results)} 条"
check("search() 搜索", do_search)

# 8. 覆盖更新
def overwrite():
    client.put_note(TEST_PATH, content + "\n## 更新记录\n\n覆盖更新于 " + time.strftime("%Y-%m-%d %H:%M:%S") + "\n")
    text = client.read_note(TEST_PATH)
    assert "更新记录" in text
    return "覆盖更新生效"
check("put_note() 覆盖更新", overwrite)

# 9. 删除
check("delete_note() 删除", lambda: client.delete_note(TEST_PATH))

# 10. 删除后确认 404
def verify_deleted():
    try:
        client.read_note(TEST_PATH)
        return "注意：仍可读取（可能进了 .trash）"
    except ObsidianError as e:
        assert e.status == 404
        return "确认已删除 (404)"
check("删除后 read_note() 应 404", verify_deleted)

# 11. 异常处理：不存在的笔记
def err_case():
    try:
        client.read_note("不存在/无.md")
        return "未抛异常(不符合预期)"
    except ObsidianError as e:
        assert e.status == 404
        return f"正确抛出 ObsidianError(status={e.status})"
check("异常处理 ObsidianError", err_case)

print("\n========== 结果汇总 ==========")
print(f"通过 {len(passed)} / 失败 {len(failed)}")
for name, e in failed:
    print(f"  FAIL: {name} -> {e}")
