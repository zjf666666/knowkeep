
importScripts("config.js");

console.log("[V2] Background Service Worker started.");
console.log(
  "[V2] Token configured:",
  !!LOCAL_SYNC_TOKEN &&
  !LOCAL_SYNC_TOKEN.includes("PASTE_TOKEN")
);

chrome.runtime.onMessage.addListener(
  (message, sender, sendResponse) => {

    if (message?.type !== "CHATGPT_CAPTURE_ROUND") {
      return;
    }

    console.log("[V2] Received capture request.");
    console.log(
      "[V2] Conversation:",
      message.payload?.conversation_id
    );
    console.log(
      "[V2] Message count:",
      message.payload?.messages?.length
    );

    (async () => {
      try {
        if (
          !LOCAL_SYNC_TOKEN ||
          LOCAL_SYNC_TOKEN.includes("PASTE_TOKEN")
        ) {
          throw new Error("Local token not configured.");
        }

        console.log("[V2] Sending request to Python...");

        const response = await fetch(
          "http://127.0.0.1:8765/ingest_round",
          {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "X-Local-Token": LOCAL_SYNC_TOKEN
            },
            body: JSON.stringify(message.payload)
          }
        );

        console.log(
          "[V2] Python HTTP status:",
          response.status
        );

        const result = await response.json();

        if (!response.ok || !result.ok) {
          throw new Error(
            result.error || `HTTP ${response.status}`
          );
        }

        console.log("[V2] Save successful:", result);

        const status = {
          ok: true,
          time: new Date().toISOString(),
          ...result
        };

        await chrome.storage.local.set({
          lastCaptureStatus: status
        });

        sendResponse(status);

      } catch (error) {
        console.error("[V2] Capture failed:", error);

        const status = {
          ok: false,
          time: new Date().toISOString(),
          error: error.message || String(error)
        };

        await chrome.storage.local.set({
          lastCaptureStatus: status
        });

        sendResponse(status);
      }
    })();

    return true;
  }
);
