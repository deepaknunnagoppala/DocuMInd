import { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import {
  AlertTriangle,
  Bot,
  ChevronDown,
  ChevronUp,
  Database,
  FileText,
  Loader2,
  LogOut,
  Send,
  Sparkles,
  Trash2,
  Upload,
  User,
} from "lucide-react";
import {
  clearChatHistory,
  fetchChatHistory,
  fetchDocuments,
  fetchHealth,
  removeDocument,
  streamChatMessage,
  uploadPdf,
} from "../api";
import { useAuth } from "../contexts/AuthContext";
import type { ChatMessage, DocumentItem, HealthStatus } from "../types";

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function ChatWorkspace() {
  const { user, session, signOut } = useAuth();
  const accessToken = session?.access_token ?? "";

  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [selectedDocId, setSelectedDocId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [input, setInput] = useState("");
  const [uploading, setUploading] = useState(false);
  const [sending, setSending] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [expandedSources, setExpandedSources] = useState<Record<string, boolean>>({});

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const messagesEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (accessToken) {
      void loadInitialState(accessToken);
    }
  }, [accessToken]);

  useEffect(() => {
    if (accessToken && health?.ready) {
      void loadHistory(selectedDocId, accessToken);
    }
  }, [selectedDocId, accessToken, health?.ready]);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, sending]);

  async function loadInitialState(token: string) {
    try {
      const h = await fetchHealth();
      setHealth(h);
      if (h.ready) {
        const docs = await fetchDocuments(token);
        setDocuments(docs);
      }
    } catch {
      setHealth({
        status: "offline",
        supabase_configured: false,
        gemini_configured: false,
        ready: false,
      });
    }
  }

  async function loadHistory(docId: string | null, token: string) {
    setLoadingHistory(true);
    try {
      const saved = await fetchChatHistory(docId, token);
      setMessages(saved);
    } catch {
      // Keep UI usable even if history fetch fails
    } finally {
      setLoadingHistory(false);
    }
  }

  async function handleFileUpload(file: File | undefined) {
    if (!file || !accessToken) return;
    setUploadError(null);
    if (!file.name.toLowerCase().endsWith(".pdf")) {
      setUploadError("Please select a valid .pdf file.");
      return;
    }

    setUploading(true);
    try {
      const doc = await uploadPdf(file, accessToken);
      setDocuments((prev) => [doc, ...prev]);
      setSelectedDocId(doc.id);
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : "Upload failed.");
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }

  async function handleDelete(docId: string) {
    if (!accessToken) return;
    try {
      await removeDocument(docId, accessToken);
      setDocuments((prev) => prev.filter((d) => d.id !== docId));
      if (selectedDocId === docId) setSelectedDocId(null);
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : "Delete failed.");
    }
  }

  async function handleClearChat() {
    if (!accessToken) return;
    setMessages([]);
    try {
      await clearChatHistory(selectedDocId, accessToken);
    } catch {
      // Non-fatal
    }
  }

  async function handleSend(e?: React.FormEvent) {
    e?.preventDefault();
    const question = input.trim();
    if (!question || sending || !accessToken) return;

    const userMsg: ChatMessage = {
      id: crypto.randomUUID(),
      role: "user",
      content: question,
    };
    const assistantId = crypto.randomUUID();
    const placeholderAssistant: ChatMessage = {
      id: assistantId,
      role: "assistant",
      content: "",
      sources: [],
    };

    const historyPayload = [...messages, userMsg].slice(-6).map((m) => ({
      role: m.role,
      content: m.content,
    }));

    setMessages((prev) => [...prev, userMsg, placeholderAssistant]);
    setInput("");
    setSending(true);

    try {
      await streamChatMessage({
        question,
        documentId: selectedDocId,
        history: historyPayload,
        accessToken,
        onSources: (sources) => {
          setMessages((prev) =>
            prev.map((m) => (m.id === assistantId ? { ...m, sources } : m))
          );
        },
        onToken: (text) => {
          setMessages((prev) =>
            prev.map((m) =>
              m.id === assistantId ? { ...m, content: m.content + text } : m
            )
          );
        },
      });
    } catch (err) {
      const errorText = err instanceof Error ? err.message : "Something went wrong.";
      setMessages((prev) =>
        prev.map((m) =>
          m.id === assistantId ? { ...m, content: errorText, error: true } : m
        )
      );
    } finally {
      setSending(false);
    }
  }

  const activeDoc = documents.find((d) => d.id === selectedDocId) ?? null;

  return (
    <div className="app-shell">
      {/* Sidebar */}
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-icon">
            <Sparkles size={18} />
          </div>
          <div>
            <h1>DocuMind</h1>
            <p>PDF RAG · Supabase pgvector</p>
          </div>
        </div>

        {/* Dropzone */}
        <div
          className={`dropzone ${dragOver ? "drag-over" : ""} ${uploading ? "disabled" : ""}`}
          onDragOver={(e) => {
            e.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragOver(false);
            void handleFileUpload(e.dataTransfer.files?.[0]);
          }}
          onClick={() => !uploading && fileInputRef.current?.click()}
        >
          <input
            ref={fileInputRef}
            type="file"
            accept="application/pdf,.pdf"
            hidden
            onChange={(e) => void handleFileUpload(e.target.files?.[0])}
          />
          {uploading ? (
            <>
              <Loader2 className="spin" size={22} />
              <span>Indexing PDF into Supabase…</span>
            </>
          ) : (
            <>
              <Upload size={22} />
              <span>Drop a PDF here or click to upload</span>
              <small>Max 25 MB · Text-based PDFs</small>
            </>
          )}
        </div>

        {uploadError && <div className="error-banner">{uploadError}</div>}

        <div className="doc-section-header">
          <span>Your PDFs ({documents.length})</span>
          {selectedDocId && (
            <button className="link-btn" onClick={() => setSelectedDocId(null)}>
              Search all
            </button>
          )}
        </div>

        <div className="doc-list">
          <button
            className={`doc-item ${selectedDocId === null ? "active" : ""}`}
            onClick={() => setSelectedDocId(null)}
          >
            <Database size={16} />
            <div className="doc-meta">
              <span className="doc-name">All Uploaded PDFs</span>
              <span className="doc-sub">Cross-document search</span>
            </div>
          </button>

          {documents.map((doc) => (
            <div
              key={doc.id}
              className={`doc-item ${selectedDocId === doc.id ? "active" : ""}`}
              onClick={() => setSelectedDocId(doc.id)}
            >
              <FileText size={16} />
              <div className="doc-meta">
                <span className="doc-name" title={doc.filename}>
                  {doc.filename}
                </span>
                <span className="doc-sub">
                  {doc.page_count}p · {doc.chunk_count} chunks · {formatBytes(doc.file_size)}
                </span>
              </div>
              <button
                className="icon-btn"
                title="Delete PDF"
                onClick={(e) => {
                  e.stopPropagation();
                  void handleDelete(doc.id);
                }}
              >
                <Trash2 size={14} />
              </button>
            </div>
          ))}
        </div>

        <div className="sidebar-footer user-footer">
          <div className="user-info">
            <span className={`status-dot ${health?.ready ? "ok" : "warn"}`} />
            <span className="user-email" title={user?.email ?? ""}>
              {user?.email ?? "Authenticated"}
            </span>
          </div>
          <button className="icon-btn" title="Sign out" onClick={() => void signOut()}>
            <LogOut size={15} />
          </button>
        </div>
      </aside>

      {/* Main Chat Area */}
      <main className="chat-main">
        <header className="chat-header">
          <div>
            <h2>
              {activeDoc ? `Chatting with: ${activeDoc.filename}` : "Chat with All PDFs"}
            </h2>
            <p>
              Streaming answers grounded in your private documents, saved to Supabase.
            </p>
          </div>
          {messages.length > 0 && (
            <button className="secondary-btn" onClick={() => void handleClearChat()}>
              Clear chat
            </button>
          )}
        </header>

        {health && !health.ready && (
          <div className="setup-banner">
            <AlertTriangle size={18} />
            <div>
              <strong>Backend configuration needed:</strong>{" "}
              {!health.supabase_configured && "Missing SUPABASE_URL / SUPABASE_ANON_KEY. "}
              {!health.gemini_configured && "Missing GEMINI_API_KEY. "}
              Copy <code>backend/.env.example</code> to <code>backend/.env</code>, run{" "}
              <code>supabase/schema.sql</code> in your Supabase SQL Editor, and restart the backend.
            </div>
          </div>
        )}

        <div className="messages-container">
          {loadingHistory ? (
            <div className="empty-state">
              <Loader2 className="spin" size={24} />
              <p>Loading saved chat history…</p>
            </div>
          ) : messages.length === 0 ? (
            <div className="empty-state">
              <div className="empty-icon">
                <FileText size={32} />
              </div>
              <h3>Ask anything about your PDFs</h3>
              <p>
                Upload a PDF in the sidebar, then ask questions to get streaming answers with
                exact page citations. Your documents &amp; chat history are saved in Supabase.
              </p>
              <div className="suggestions">
                {[
                  "Summarize the key takeaways from this document.",
                  "What are the main conclusions or recommendations?",
                  "List any important dates, numbers, or metrics mentioned.",
                ].map((q) => (
                  <button key={q} className="suggestion-chip" onClick={() => setInput(q)}>
                    {q}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            messages.map((msg) => {
              const isExpanded = !!expandedSources[msg.id];
              const isStreamingEmpty = msg.role === "assistant" && !msg.content && sending;
              return (
                <div key={msg.id} className={`message-row ${msg.role}`}>
                  <div className="avatar">
                    {msg.role === "user" ? <User size={16} /> : <Bot size={16} />}
                  </div>
                  <div className={`bubble ${msg.error ? "error" : ""} ${isStreamingEmpty ? "loading" : ""}`}>
                    {isStreamingEmpty ? (
                      <>
                        <Loader2 className="spin" size={16} />
                        <span>Searching PDF chunks &amp; generating answer…</span>
                      </>
                    ) : (
                      <div className="markdown-body">
                        <ReactMarkdown>{msg.content}</ReactMarkdown>
                      </div>
                    )}

                    {msg.sources && msg.sources.length > 0 && (
                      <div className="sources-box">
                        <button
                          className="sources-toggle"
                          onClick={() =>
                            setExpandedSources((prev) => ({
                              ...prev,
                              [msg.id]: !prev[msg.id],
                            }))
                          }
                        >
                          <span>
                            {msg.sources.length} source{msg.sources.length > 1 ? "s" : ""} cited
                          </span>
                          {isExpanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
                        </button>

                        {isExpanded && (
                          <div className="sources-list">
                            {msg.sources.map((src, idx) => (
                              <div key={src.id} className="source-card">
                                <div className="source-meta">
                                  <strong>
                                    [Source {idx + 1}] {src.filename}
                                  </strong>
                                  <span>
                                    Page {src.page_number} · {(src.similarity * 100).toFixed(0)}% match
                                  </span>
                                </div>
                                <p>{src.excerpt}</p>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                </div>
              );
            })
          )}
          <div ref={messagesEndRef} />
        </div>

        <form className="chat-input-bar" onSubmit={handleSend}>
          <input
            type="text"
            placeholder={
              documents.length === 0
                ? "Upload a PDF first, then ask a question…"
                : "Ask a question about your PDF…"
            }
            value={input}
            onChange={(e) => setInput(e.target.value)}
            disabled={sending}
          />
          <button type="submit" disabled={sending || !input.trim()}>
            <Send size={16} />
            <span>Send</span>
          </button>
        </form>
      </main>
    </div>
  );
}
