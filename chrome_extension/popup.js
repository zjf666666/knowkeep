const statusBox = document.getElementById("status");

async function renderStatus() {
  const data = await chrome.storage.local.get("lastCaptureStatus");
  const status = data.lastCaptureStatus;

  if (!status) {
    statusBox.textContent =
      "尚无采集记录。\n打开 ChatGPT 会话并完成一轮问答，扩展会自动采集。";
    return;
  }

  if (!status.ok) {
    statusBox.textContent =
      `最近一次采集失败：\n${status.error}\n时间：${status.time}`;
    return;
  }

  statusBox.textContent =
    `最近采集成功：${status.status}\n` +
    `会话：${status.title}\n` +
    `本轮新增：${status.inserted}\n` +
    `本轮更新：${status.updated}\n` +
    `本轮重复：${status.unchanged}\n` +
    `会话累计消息：${status.total_messages}\n` +
    `时间：${status.time}\n\n` +
    `文件：\n${status.markdown}`;
}

renderStatus();