# DocuMind — Chat with PDF (RAG + Supabase Auth + pgvector + FastAPI + React)

A full-stack Retrieval-Augmented Generation (RAG) web application protected by **Supabase Auth** and **Row-Level Security (RLS)**, using a **free Supabase PostgreSQL + pgvector** database.

## Architecture

- **Frontend (`frontend/`)**: React + TypeScript + Vite + React Router (`ProtectedRoute`, `/login`, `/signup`, `/`) + `@supabase/supabase-js`
- **Backend (`backend/`)**: Python FastAPI + Supabase JWT verification (`get_current_user`) + `pypdf` + `supabase` + `google-genai`
- **Database (`supabase/schema.sql`)**: Free Supabase PostgreSQL with `pgvector` (`vector(768)` + HNSW index + RLS policies per `auth.uid()` + `match_document_chunks` RPC)

## Free-Tier Setup Guide

### 1. Set up Supabase (Free Tier)
1. Create a free project at [supabase.com](https://supabase.com/dashboard).
2. Open **SQL Editor** in your Supabase dashboard, paste the contents of [`supabase/schema.sql`](supabase/schema.sql), and click **Run**.
3. Go to **Project Settings → API** and copy:
   - **Project URL** (`SUPABASE_URL` / `VITE_SUPABASE_URL`)
   - **anon / public** key (`SUPABASE_ANON_KEY` / `VITE_SUPABASE_ANON_KEY`)

### 2. Get a Free Gemini API Key
1. Visit [Google AI Studio](https://aistudio.google.com/apikey) and create a free API key (`GEMINI_API_KEY`).

### 3. Configure & Run Backend
```powershell
cd backend
Copy-Item .env.example .env
# Edit backend/.env with SUPABASE_URL, SUPABASE_ANON_KEY, and GEMINI_API_KEY
.\.venv\Scripts\uvicorn.exe app.main:app --reload --port 8000
```

### 4. Configure & Run Frontend
```powershell
cd frontend
Copy-Item .env.example .env
# Edit frontend/.env with VITE_SUPABASE_URL and VITE_SUPABASE_ANON_KEY
npm run dev
```
Open `http://localhost:5173` — unauthenticated visitors are redirected to `/login`, and each signed-in user can only view and chat with their own uploaded PDFs.
