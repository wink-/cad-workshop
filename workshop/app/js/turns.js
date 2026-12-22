// Shared async turn event polling helper for Studio Agent and Zen Designer.

import { api } from "./api.js";

function sendInterrupt(op, turnId) {
  api(op, { action: "interrupt", turn_id: turnId }, null, {
    global: true,
  }).catch(() => {});
}

export async function pollTurn({
  op,
  turnId,
  isLive,
  intervalMs = 250,
  abortKeyPrefix = op,
  onDelta,
  onStatus,
  onActivity,
  onDone,
  onCancelled,
  onError,
}) {
  let cursor = 0;
  let streamedText = "";
  let statusText = "";

  while (isLive()) {
    await new Promise((resolve) => setTimeout(resolve, intervalMs));
    if (!isLive()) {
      sendInterrupt(op, turnId);
      return "aborted";
    }
    const evRes = await api(
      op,
      { action: "events", turn_id: turnId, cursor },
      null,
      { abortKey: `${abortKeyPrefix}:events:${turnId}` },
    );
    if (!isLive()) {
      sendInterrupt(op, turnId);
      return "aborted";
    }
    if (Number.isFinite(evRes?.cursor)) cursor = evRes.cursor;

    let deltaChanged = false;
    let statusChanged = false;
    for (const ev of evRes?.events || []) {
      if (typeof ev === "string") {
        if (ev) {
          streamedText += ev;
          deltaChanged = true;
        }
        continue;
      }
      if (!ev || typeof ev !== "object") continue;
      const evType = String(ev.type || ev.kind || "").toLowerCase();
      if (evType === "status" && ev.phase) onActivity?.(ev);
      if (
        evType === "status" ||
        evType === "progress" ||
        evType === "thinking" ||
        evType === "tool"
      ) {
        const nextStatus =
          ev.text || ev.message || ev.detail || ev.status || "";
        if (nextStatus && nextStatus !== statusText) {
          statusText = nextStatus;
          statusChanged = true;
        }
      } else if (
        evType === "delta" ||
        evType === "text" ||
        evType === "chunk" ||
        evType === "assistant_delta" ||
        evType === "message_delta" ||
        typeof ev.delta === "string"
      ) {
        const chunk = ev.delta ?? ev.text ?? ev.content ?? "";
        if (chunk) {
          streamedText += chunk;
          deltaChanged = true;
        }
      } else if (typeof ev.text === "string" && ev.text) {
        streamedText += ev.text;
        deltaChanged = true;
      } else if (typeof ev.content === "string" && ev.content) {
        streamedText += ev.content;
        deltaChanged = true;
      } else if (typeof ev.message === "string" && ev.message) {
        if (ev.message !== statusText) {
          statusText = ev.message;
          statusChanged = true;
        }
      }
    }

    if (deltaChanged) onDelta?.(streamedText, statusText);
    if (statusChanged) onStatus?.(statusText, streamedText);

    const st = evRes?.status || "running";
    if (st === "done") {
      onDone?.(evRes, streamedText, statusText);
      return "done";
    }
    if (st === "cancelled") {
      onCancelled?.(evRes, streamedText, statusText);
      return "cancelled";
    }
    if (st === "error") {
      onError?.(evRes, streamedText, statusText);
      return "error";
    }
  }
  return "aborted";
}
