-- Enable the pgvector extension to work with embedding vectors
create extension if not exists vector;

-- Table to store uploaded PDF metadata (scoped per user)
create table if not exists public.pdf_documents (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  filename text not null,
  file_size integer not null default 0,
  page_count integer not null default 0,
  chunk_count integer not null default 0,
  created_at timestamptz not null default now()
);

-- Table to store PDF text chunks and their 768-dim Gemini embeddings (scoped per user)
create table if not exists public.pdf_document_chunks (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  document_id uuid not null references public.pdf_documents(id) on delete cascade,
  chunk_index integer not null,
  page_number integer not null,
  content text not null,
  embedding vector(768) not null,
  created_at timestamptz not null default now()
);

-- Indexes for fast similarity search and per-user / per-document filtering
create index if not exists pdf_documents_user_id_idx
  on public.pdf_documents (user_id);

create index if not exists pdf_document_chunks_user_id_idx
  on public.pdf_document_chunks (user_id);

create index if not exists pdf_document_chunks_document_id_idx
  on public.pdf_document_chunks (document_id);

create index if not exists pdf_document_chunks_embedding_idx
  on public.pdf_document_chunks
  using hnsw (embedding vector_cosine_ops);

-- Enable Row-Level Security (RLS) on all exposed tables
alter table public.pdf_documents enable row level security;
alter table public.pdf_document_chunks enable row level security;

-- Documents RLS policies (authenticated users can only access their own rows)
drop policy if exists "Users can view their own documents" on public.pdf_documents;
create policy "Users can view their own documents"
  on public.pdf_documents for select
  to authenticated
  using ( (select auth.uid()) = user_id );

drop policy if exists "Users can insert their own documents" on public.pdf_documents;
create policy "Users can insert their own documents"
  on public.pdf_documents for insert
  to authenticated
  with check ( (select auth.uid()) = user_id );

drop policy if exists "Users can update their own documents" on public.pdf_documents;
create policy "Users can update their own documents"
  on public.pdf_documents for update
  to authenticated
  using ( (select auth.uid()) = user_id )
  with check ( (select auth.uid()) = user_id );

drop policy if exists "Users can delete their own documents" on public.pdf_documents;
create policy "Users can delete their own documents"
  on public.pdf_documents for delete
  to authenticated
  using ( (select auth.uid()) = user_id );

-- Document chunks RLS policies
drop policy if exists "Users can view their own chunks" on public.pdf_document_chunks;
create policy "Users can view their own chunks"
  on public.pdf_document_chunks for select
  to authenticated
  using ( (select auth.uid()) = user_id );

drop policy if exists "Users can insert their own chunks" on public.pdf_document_chunks;
create policy "Users can insert their own chunks"
  on public.pdf_document_chunks for insert
  to authenticated
  with check ( (select auth.uid()) = user_id );

drop policy if exists "Users can delete their own chunks" on public.pdf_document_chunks;
create policy "Users can delete their own chunks"
  on public.pdf_document_chunks for delete
  to authenticated
  using ( (select auth.uid()) = user_id );

-- RPC function for similarity search (SECURITY INVOKER respects RLS + filters by auth.uid())
create or replace function public.match_document_chunks (
  query_embedding vector(768),
  match_count int default 5,
  filter_document_id uuid default null,
  similarity_threshold float default 0.35
)
returns table (
  id uuid,
  document_id uuid,
  filename text,
  chunk_index int,
  page_number int,
  content text,
  similarity float
)
language sql stable
security invoker
set search_path = public
as $$
  select
    dc.id,
    dc.document_id,
    d.filename,
    dc.chunk_index,
    dc.page_number,
    dc.content,
    1 - (dc.embedding <=> query_embedding) as similarity
  from public.pdf_document_chunks dc
  join public.pdf_documents d on d.id = dc.document_id
  where
    dc.user_id = (select auth.uid())
    and (filter_document_id is null or dc.document_id = filter_document_id)
    and 1 - (dc.embedding <=> query_embedding) > similarity_threshold
  order by dc.embedding <=> query_embedding
  limit match_count;
$$;

-- Table to store per-user chat history (persisted across reloads)
create table if not exists public.pdf_chat_messages (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  document_id uuid references public.pdf_documents(id) on delete cascade,
  role text not null check (role in ('user', 'assistant')),
  content text not null,
  sources jsonb not null default '[]'::jsonb,
  created_at timestamptz not null default now()
);

create index if not exists pdf_chat_messages_user_doc_idx
  on public.pdf_chat_messages (user_id, document_id, created_at);

alter table public.pdf_chat_messages enable row level security;

drop policy if exists "Users can view their own chat messages" on public.pdf_chat_messages;
create policy "Users can view their own chat messages"
  on public.pdf_chat_messages for select
  to authenticated
  using ( (select auth.uid()) = user_id );

drop policy if exists "Users can insert their own chat messages" on public.pdf_chat_messages;
create policy "Users can insert their own chat messages"
  on public.pdf_chat_messages for insert
  to authenticated
  with check ( (select auth.uid()) = user_id );

drop policy if exists "Users can delete their own chat messages" on public.pdf_chat_messages;
create policy "Users can delete their own chat messages"
  on public.pdf_chat_messages for delete
  to authenticated
  using ( (select auth.uid()) = user_id );

-- Add storage_path to pdf_documents for side-by-side PDF viewing
alter table public.pdf_documents
  add column if not exists storage_path text;

-- Table to store multiple chat threads per user / document
create table if not exists public.pdf_chat_threads (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  document_id uuid references public.pdf_documents(id) on delete cascade,
  title text not null default 'New Chat',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists pdf_chat_threads_user_doc_idx
  on public.pdf_chat_threads (user_id, document_id, updated_at desc);

alter table public.pdf_chat_threads enable row level security;

drop policy if exists "Users can view their own threads" on public.pdf_chat_threads;
create policy "Users can view their own threads"
  on public.pdf_chat_threads for select
  to authenticated
  using ( (select auth.uid()) = user_id );

drop policy if exists "Users can insert their own threads" on public.pdf_chat_threads;
create policy "Users can insert their own threads"
  on public.pdf_chat_threads for insert
  to authenticated
  with check ( (select auth.uid()) = user_id );

drop policy if exists "Users can update their own threads" on public.pdf_chat_threads;
create policy "Users can update their own threads"
  on public.pdf_chat_threads for update
  to authenticated
  using ( (select auth.uid()) = user_id )
  with check ( (select auth.uid()) = user_id );

drop policy if exists "Users can delete their own threads" on public.pdf_chat_threads;
create policy "Users can delete their own threads"
  on public.pdf_chat_threads for delete
  to authenticated
  using ( (select auth.uid()) = user_id );

-- Link chat messages to threads
alter table public.pdf_chat_messages
  add column if not exists thread_id uuid references public.pdf_chat_threads(id) on delete cascade;

create index if not exists pdf_chat_messages_thread_idx
  on public.pdf_chat_messages (thread_id, created_at);

-- Private Supabase Storage bucket for uploaded PDFs
insert into storage.buckets (id, name, public)
values ('pdfs', 'pdfs', false)
on conflict (id) do nothing;

drop policy if exists "Users can upload their own PDFs" on storage.objects;
create policy "Users can upload their own PDFs"
  on storage.objects for insert
  to authenticated
  with check (
    bucket_id = 'pdfs'
    and (storage.foldername(name))[1] = (select auth.uid())::text
  );

drop policy if exists "Users can view their own PDFs" on storage.objects;
create policy "Users can view their own PDFs"
  on storage.objects for select
  to authenticated
  using (
    bucket_id = 'pdfs'
    and (storage.foldername(name))[1] = (select auth.uid())::text
  );

drop policy if exists "Users can update their own PDFs" on storage.objects;
create policy "Users can update their own PDFs"
  on storage.objects for update
  to authenticated
  using (
    bucket_id = 'pdfs'
    and (storage.foldername(name))[1] = (select auth.uid())::text
  );

drop policy if exists "Users can delete their own PDFs" on storage.objects;
create policy "Users can delete their own PDFs"
  on storage.objects for delete
  to authenticated
  using (
    bucket_id = 'pdfs'
    and (storage.foldername(name))[1] = (select auth.uid())::text
  );
