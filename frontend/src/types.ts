export interface DocumentItem {
  id: string;
  filename: string;
  file_size: number;
  page_count: number;
  chunk_count: number;
  created_at: string;
}

export interface SourceCitation {
  id: string;
  document_id: string;
  filename: string;
  page_number: number;
  similarity: number;
  excerpt: string;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  sources?: SourceCitation[];
  error?: boolean;
}

export interface HealthStatus {
  status: string;
  supabase_configured: boolean;
  gemini_configured: boolean;
  ready: boolean;
}

