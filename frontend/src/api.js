// Thin wrapper around the copilot API. Every call throws an Error with a readable message.

async function request(path, options = {}) {
  let res;
  try {
    res = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...options,
      body: options.body ? JSON.stringify(options.body) : undefined,
    });
  } catch {
    throw new Error("Can't reach the API. Start it with: uvicorn app.main:app --port 8000");
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const data = await res.json();
      detail = typeof data.detail === "string" ? data.detail : data.detail?.message || detail;
    } catch { /* keep statusText */ }
    throw new Error(detail);
  }
  return res.json();
}

export const getStatus = () => request("/copilot/status");
export const getIncidents = () => request("/copilot/incidents");
export const getCase = (id) => request(`/copilot/payments/${encodeURIComponent(id)}/case`);
export const getInvestigation = (id) => request(`/copilot/investigations/${id}`);
export const getEvals = () => request("/copilot/evals/latest");
export const approve = (id) => request(`/copilot/investigations/${id}/approve`, { method: "POST" });
export const reject = (id) => request(`/copilot/investigations/${id}/reject`, { method: "POST", body: { note: "" } });
export const seedDemo = () => request("/copilot/demo/seed", { method: "POST", body: { n: 24, seed: Math.floor(Math.random() * 900) + 100 } });

// POST + streamed response (server-sent events). EventSource cannot POST, so we read the stream by hand.
export async function investigate(paymentId, mode, onStep) {
  let res;
  try {
    res = await fetch("/copilot/investigations/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ payment_id: paymentId, mode }),
    });
  } catch {
    throw new Error("Can't reach the API. Start it with: uvicorn app.main:app --port 8000");
  }
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new Error(typeof data.detail === "string" ? data.detail : res.statusText);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let result = null;
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const blocks = buffer.split("\n\n");
    buffer = blocks.pop();
    for (const block of blocks) {
      const kind = /^event: (.*)$/m.exec(block)?.[1];
      const data = /^data: (.*)$/m.exec(block)?.[1];
      if (!kind || !data) continue;
      const payload = JSON.parse(data);
      if (kind === "step") onStep(payload);
      if (kind === "error") throw new Error(payload.detail);
      if (kind === "done") result = payload;
    }
  }
  if (!result) throw new Error("The investigation ended without a result.");
  return result;
}
