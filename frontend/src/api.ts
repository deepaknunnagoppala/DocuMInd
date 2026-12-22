import type { ChatMessage, ChatThread, DocumentItem, HealthStatus, SourceCitation } from "./types";

const RAW_BASE = (import.meta.env.VITE_API_BASE_URL ?? "").trim().replace(/\/+$/, "");
const API_BASE = RAW_BASE || "/api";

async function parseError(res: Response): Promise<string> {
  try {
    const data = await res.json();
    return data.detail || res.statusText || "Request failed";
  } catch {
    return res.statusText || "Request failed";
  }
}

function authHeaders(accessToken: string): HeadersInit {
  return { Authorization: `Bearer ${accessToken}` };
}

export async function fetchHealth(): Promise<HealthStatus> {
  const res = await fetch(`${API_BASE}/health`);
  if (!res.ok) throw new Error(await parseError(res));
  return res.json();
}

export async function fetchHealthWithRetry(
  onWakingUp?: () => void,
  maxAttempts = 4
): Promise<HealthStatus> {
  for (let attempt = 1; attempt <= maxAttempts; attempt++) {
    try {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 12000);
      const res = await fetch(`${API_BASE}/health`, { signal: controller.signal });
      clearTimeout(timer);
      if (res.ok) return res.json();
      throw new Error(await parseError(res));
    } catch (err) {
      if (attempt === 1) onWakingUp?.();
      if (attempt === maxAttempts) throw err;
      await new Promise((r) => setTimeout(r, 4000));
    }
  }
  throw new Error("Backend did not respond.");
}

export async function fetchDocuments(accessToken: string): Promise<DocumentItem[]> {
  const res = await fetch(`${API_BASE}/documents`, {
    headers: authHeaders(accessToken),
  });
  if (!res.ok) throw new Error(await parseError(res));
  const data = await res.json();
  return data.documents ?? [];
}

export async function uploadPdf(file: File, accessToken: string): Promise<DocumentItem> {
  const form = new FormData();
  form.append("file", file);

  const res = await fetch(`${API_BASE}/documents/upload`, {
    method: "POST",
    headers: authHeaders(accessToken),
    body: form,
  });
  if (!res.ok) throw new Error(await parseError(res));
  const data = await res.json();
  return data.document;
}

export async function fetchDocumentUrl(documentId: string, accessToken: string): Promise<string> {
  const res = await fetch(`${API_BASE}/documents/${documentId}/url`, {
    headers: authHeaders(accessToken),
  });
  if (!res.ok) throw new Error(await parseError(res));
  const data = await res.json();
  return data.url;
}

export async function removeDocument(documentId: string, accessToken: string): Promise<void> {
  const res = await fetch(`${API_BASE}/documents/${documentId}`, {
    method: "DELETE",
    headers: authHeaders(accessToken),
  });
  if (!res.ok) throw new Error(await parseError(res));
}

export async function fetchThreads(
  documentId: string | null,
  accessToken: string
): Promise<ChatThread[]> {
  const url = documentId
    ? `${API_BASE}/chat/threads?document_id=${encodeURIComponent(documentId)}`
    : `${API_BASE}/chat/threads`;
  const res = await fetch(url, { headers: authHeaders(accessToken) });
  if (!res.ok) throw new Error(await parseError(res));
  const data = await res.json();
  return data.threads ?? [];
}

export async function createThread(
  documentId: string | null,
  accessToken: string,
  title = "New Chat"
): Promise<ChatThread> {
  const res = await fetch(`${API_BASE}/chat/threads`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...authHeaders(accessToken),
    },
    body: JSON.stringify({ document_id: documentId, title }),
  });
  if (!res.ok) throw new Error(await parseError(res));
  const data = await res.json();
  return data.thread;
}

export async function deleteThread(threadId: string, accessToken: string): Promise<void> {
  const res = await fetch(`${API_BASE}/chat/threads/${threadId}`, {
    method: "DELETE",
    headers: authHeaders(accessToken),
  });
  if (!res.ok) throw new Error(await parseError(res));
}

export async function fetchChatHistory(
  documentId: string | null,
  threadId: string | null,
  accessToken: string
): Promise<ChatMessage[]> {
  const params = new URLSearchParams();
  if (documentId) params.set("document_id", documentId);
  if (threadId) params.set("thread_id", threadId);
  const qs = params.toString();
  const url = qs ? `${API_BASE}/chat/history?${qs}` : `${API_BASE}/chat/history`;

  const res = await fetch(url, { headers: authHeaders(accessToken) });
  if (!res.ok) throw new Error(await parseError(res));
  const data = await res.json();
  return (data.messages ?? []).map(
    (m: { id: string; role: "user" | "assistant"; content: string; sources?: SourceCitation[] }) => ({
      id: m.id,
      role: m.role,
      content: m.content,
      sources: m.sources ?? [],
    })
  );
}

export async function clearChatHistory(
  documentId: string | null,
  threadId: string | null,
  accessToken: string
): Promise<void> {
  const params = new URLSearchParams();
  if (documentId) params.set("document_id", documentId);
  if (threadId) params.set("thread_id", threadId);
  const qs = params.toString();
  const url = qs ? `${API_BASE}/chat/history?${qs}` : `${API_BASE}/chat/history`;

  const res = await fetch(url, {
    method: "DELETE",
    headers: authHeaders(accessToken),
  });
  if (!res.ok) throw new Error(await parseError(res));
}

export async function streamChatMessage(params: {
  question: string;
  documentId: string | null;
  threadId: string | null;
  history: { role: string; content: string }[];
  accessToken: string;
  onSources: (sources: SourceCitation[]) => void;
  onToken: (text: string) => void;
}): Promise<void> {
  const res = await fetch(`${API_BASE}/chat/stream`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...authHeaders(params.accessToken),
    },
    body: JSON.stringify({
      question: params.question,
      document_id: params.documentId,
      thread_id: params.threadId,
      history: params.history,
    }),
  });

  if (!res.ok) {
    throw new Error(await parseError(res));
  }
  if (!res.body) {
    throw new Error("Streaming response body is unavailable.");
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });
    const events = buffer.split("\n\n");
    buffer = events.pop() ?? "";

    for (const rawEvent of events) {
      const line = rawEvent.split("\n").find((l) => l.startsWith("data: "));
      if (!line) continue;

      const payload = JSON.parse(line.slice(6)) as
        | { type: "sources"; sources: SourceCitation[] }
        | { type: "token"; text: string }
        | { type: "done" }
        | { type: "error"; message: string };

      if (payload.type === "sources") {
        params.onSources(payload.sources);
      } else if (payload.type === "token") {
        params.onToken(payload.text);
      } else if (payload.type === "error") {
        throw new Error(payload.message);
      }
    }
  }
}
