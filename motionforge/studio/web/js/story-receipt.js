// A warning can accompany a successful queue write. Only the receipt state
// tells us whether it's a reply, a definite failure, or an unresolved send.
export function receiptLabel(row) {
  if (row.deliveryUncertain) return "待确认送达";
  if (row.state === "queued") return row.acknowledged ? "Agent 已收到" : "已入队";
  return { sending: "投递中", received: "已回复", failed: "未送达" }[row.state] || "等待回复";
}

export function pendingReceipt(row) {
  return row && (row.state === "sending" || row.state === "queued" ||
    (row.deliveryUncertain && Date.now() - Date.parse(row.createdAt) < 360000));
}

export function noteReceipt(rounds, draft) {
  const item = rounds.find(row => row.requestId === draft.requestId);
  if (!item) return "";
  if (item.text?.trim() !== draft.text.trim() || (item.protect || "").trim() !== (draft.protect || "").trim()) {
    return "changed";
  }
  if (item.deliveryUncertain) return "uncertain";
  if (item.state === "sending") return "waiting";
  return item.state === "failed" ? "failed" : "confirmed";
}
