import { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import {
  AlertTriangle,
  Bot,
  ChevronDown,
  ChevronUp,
  Database,
  Eye,
  EyeOff,
  FileText,
  Loader2,
  LogOut,
  MessageSquarePlus,
  Send,
  Sparkles,
  Trash2,
  Upload,
  User,
  X,
} from "lucide-react";
import {
  clearChatHistory,
  createThread,
  deleteThread,
  fetchChatHistory,
  fetchDocumentUrl,
  fetchDocuments,
  fetchHealthWithRetry,
  fetchThreads,
  removeDocument,
  streamChatMessage,
  uploadPdf,
} from "../api";
import { useAuth } from "../contexts/AuthContext";
import type { ChatMessage, ChatThread, DocumentItem, HealthStatus } from "../types";

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function ChatWorkspace() {
  const { user, session, signOut } = useAuth();
  const accessToken = session?.access_token ?? "";

  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [wakingUp, setWakingUp] = useState(false);
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [selectedDocId, setSelectedDocId] = useState<string | null>(null);

  const [threads, setThreads] = useState<ChatThread[]>([]);
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null);

  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [input, setInput] = useState("");
  const [uploading, setUploading] = useState(false);
  const [sending, setSending] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [expandedSources, setExpandedSources] = useState<Record<string, boolean>>({});

  // Side-by-side PDF viewer state
  const [viewerOpen, setViewerOpen] = useState(false);
  const [viewerDocId, setViewerDocId] = useState<string | null>(null);
  const [viewerUrl, setViewerUrl] = useState<string | null>(null);
  const [viewerPage, setViewerPage] = useState<number>(1);
  const [viewerError, setViewerError] = useState<string | null>(null);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const messagesEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (accessToken) {
      void loadInitialState(accessToken);
    }
  }, [accessToken]);

  useEffect(() => {
    if (accessToken && health?.ready) {
      void loadScopeThreadsAndHistory(selectedDocId, accessToken);
    }
  }, [selectedDocId, accessToken, health?.ready]);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, sending]);

  async function loadInitialState(token: string) {
    try {
      const h = await fetchHealthWithRetry(() => setWakingUp(true));
      setWakingUp(false);
      setHealth(h);
      if (h.ready) {
        const docs = await fetchDocuments(token);
        setDocuments(docs);
      }
    } catch {
      setWakingUp(false);
      setHealth({
        status: "offline",
        supabase_configured: false,
        gemini_configured: false,
        ready: false,
      });
    }
  }

  async function loadScopeThreadsAndHistory(docId: string | null, token: string) {
    setLoadingHistory(true);
    try {
      let threadList = await fetchThreads(docId, token);
      if (threadList.length === 0) {
        const created = await createThread(docId, token, "New Chat");
        threadList = [created];
      }
      setThreads(threadList);
      const firstId = threadList[0].id;
      setActiveThreadId(firstId);
      const saved = await fetchChatHistory(docId, firstId, token);
      setMessages(saved);
    } catch {
      // Fallback to unthreaded history if threads table isn't migrated yet
      try {
        const saved = await fetchChatHistory(docId, null, token);
        setMessages(saved);
      } catch {
        setMessages([]);
      }
    } finally {
      setLoadingHistory(false);
    }
  }

  async function handleSelectThread(threadId: string) {
    if (!accessToken || threadId === activeThreadId) return;
    setActiveThreadId(threadId);
    setLoadingHistory(true);
    try {
      const saved = await fetchChatHistory(selectedDocId, threadId, accessToken);
      setMessages(saved);
    } catch {
      setMessages([]);
    } finally {
      setLoadingHistory(false);
    }
  }

  async function handleNewThread() {
    if (!accessToken) return;
    try {
      const created = await createThread(selectedDocId, accessToken, "New Chat");
      setThreads((prev) => [created, ...prev]);
      setActiveThreadId(created.id);
      setMessages([]);
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : "Could not create chat thread.");
    }
  }

  async function handleDeleteThread(threadId: string) {
    if (!accessToken) return;
    try {
      await deleteThread(threadId, accessToken);
      const remaining = threads.filter((t) => t.id !== threadId);
      if (remaining.length === 0) {
        const created = await createThread(selectedDocId, accessToken, "New Chat");
        setThreads([created]);
        setActiveThreadId(created.id);
        setMessages([]);
      } else {
        setThreads(remaining);
        if (activeThreadId === threadId) {
          setActiveThreadId(remaining[0].id);
          const saved = await fetchChatHistory(selectedDocId, remaining[0].id, accessToken);
          setMessages(saved);
        }
      }
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : "Could not delete thread.");
    }
  }

  async function openPdfAtPage(docId: string, page = 1) {
    if (!accessToken) return;
    setViewerOpen(true);
    setViewerPage(page);
    setViewerError(null);
    if (viewerDocId === docId && viewerUrl) return;

    setViewerDocId(docId);
    setViewerUrl(null);
    try {
      const signedUrl = await fetchDocumentUrl(docId, accessToken);
      setViewerUrl(signedUrl);
    } catch (err) {
      setViewerError(err instanceof Error ? err.message : "Could not load PDF preview.");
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
      if (viewerDocId === docId) {
        setViewerOpen(false);
        setViewerUrl(null);
        setViewerDocId(null);
      }
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : "Delete failed.");
    }
  }

  async function handleClearChat() {
    if (!accessToken) return;
    setMessages([]);
    try {
      await clearChatHistory(selectedDocId, activeThreadId, accessToken);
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
        threadId: activeThreadId,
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
      if (activeThreadId) {
        setThreads((prev) =>
          prev.map((t) =>
            t.id === activeThreadId && t.title === "New Chat"
              ? { ...t, title: question.slice(0, 48) }
              : t
          )
        );
      }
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
    <div className={`app-shell ${viewerOpen ? "with-viewer" : ""}`}>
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
              <span>Indexing PDF (OCR if scanned)…</span>
            </>
          ) : (
            <>
              <Upload size={22} />
              <span>Drop a PDF here or click to upload</span>
              <small>Max 25 MB · Text &amp; Scanned PDFs</small>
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
          <div className="header-actions">
            {activeDoc && (
              <button
                className="secondary-btn"
                onClick={() =>
                  viewerOpen && viewerDocId === activeDoc.id
                    ? setViewerOpen(false)
                    : void openPdfAtPage(activeDoc.id, 1)
                }
              >
                {viewerOpen && viewerDocId === activeDoc.id ? (
                  <>
                    <EyeOff size={14} />
                    <span>Hide PDF</span>
                  </>
                ) : (
                  <>
                    <Eye size={14} />
                    <span>View PDF</span>
                  </>
                )}
              </button>
            )}
            <button className="secondary-btn" onClick={() => void handleNewThread()}>
              <MessageSquarePlus size={14} />
              <span>New chat</span>
            </button>
            {messages.length > 0 && (
              <button className="secondary-btn" onClick={() => void handleClearChat()}>
                Clear
              </button>
            )}
          </div>
        </header>

        {/* Thread Bar */}
        {threads.length > 0 && (
          <div className="thread-bar">
            {threads.map((t) => (
              <div
                key={t.id}
                className={`thread-pill ${t.id === activeThreadId ? "active" : ""}`}
                onClick={() => void handleSelectThread(t.id)}
              >
                <span title={t.title}>{t.title}</span>
                {threads.length > 1 && (
                  <button
                    className="thread-close"
                    title="Delete chat thread"
                    onClick={(e) => {
                      e.stopPropagation();
                      void handleDeleteThread(t.id);
                    }}
                  >
                    <X size={12} />
                  </button>
                )}
              </div>
            ))}
          </div>
        )}

        {wakingUp && (
          <div className="setup-banner waking">
            <Loader2 className="spin" size={18} />
            <div>
              <strong>Waking up backend…</strong> Render’s free tier sleeps after inactivity and
              takes ~20–40 seconds to boot on the first request. Hanging tight automatically!
            </div>
          </div>
        )}

        {!wakingUp && health && !health.ready && (
          <div className="setup-banner">
            <AlertTriangle size={18} />
            <div>
              <strong>Backend offline or unconfigured:</strong>{" "}
              {!health.supabase_configured && "Missing SUPABASE_URL / SUPABASE_ANON_KEY. "}
              {!health.gemini_configured && "Missing GEMINI_API_KEY. "}
              Check your backend environment variables or refresh in a moment.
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
                Upload a text or scanned PDF in the sidebar, then ask questions to get streaming
                answers with clickable page citations.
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
                                  <button
                                    className="page-jump-btn"
                                    title="Jump to this page in PDF viewer"
                                    onClick={() => void openPdfAtPage(src.document_id, src.page_number)}
                                  >
                                    Page {src.page_number} · {(src.similarity * 100).toFixed(0)}% match
                                  </button>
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

      {/* Side-by-Side PDF Viewer */}
      {viewerOpen && (
        <aside className="pdf-viewer-pane">
          <div className="viewer-header">
            <span>PDF Preview · Page {viewerPage}</span>
            <button className="icon-btn" onClick={() => setViewerOpen(false)} title="Close preview">
              <X size={16} />
            </button>
          </div>
          {viewerError ? (
            <div className="viewer-empty">{viewerError}</div>
          ) : !viewerUrl ? (
            <div className="viewer-empty">
              <Loader2 className="spin" size={22} />
              <span>Loading PDF…</span>
            </div>
          ) : (
            <iframe
              key={`${viewerUrl}#page=${viewerPage}`}
              src={`${viewerUrl}#page=${viewerPage}`}
              title="PDF Preview"
              className="pdf-iframe"
            />
          )}
        </aside>
      )}
    </div>
  );
}
