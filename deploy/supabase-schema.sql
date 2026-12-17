-- CAD Workshop optional cloud sync schema for Supabase (Postgres + Storage).
-- Idempotent: safe to re-run in the Supabase SQL Editor or via migrations.

CREATE TABLE IF NOT EXISTS public.cad_projects (
    user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    project_name text NOT NULL,
    revision text NOT NULL DEFAULT '',
    design_hash text NOT NULL,
    design_toml text NOT NULL,
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    updated_at timestamptz NOT NULL DEFAULT now(),
    deleted_at timestamptz,
    PRIMARY KEY (user_id, project_name)
);

CREATE INDEX IF NOT EXISTS cad_projects_user_updated_idx
    ON public.cad_projects (user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS public.cad_catalog_events (
    user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    event_id text NOT NULL,
    time text NOT NULL,
    action text NOT NULL,
    data jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, event_id)
);

CREATE INDEX IF NOT EXISTS cad_catalog_events_user_time_idx
    ON public.cad_catalog_events (user_id, created_at ASC, event_id ASC);

CREATE TABLE IF NOT EXISTS public.cad_arsenal_items (
    user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    item_id text NOT NULL,
    payload jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    deleted_at timestamptz,
    PRIMARY KEY (user_id, item_id)
);

CREATE INDEX IF NOT EXISTS cad_arsenal_items_user_updated_idx
    ON public.cad_arsenal_items (user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS public.cad_packets (
    user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    project_name text NOT NULL,
    packet_key text NOT NULL,
    sha256 text NOT NULL,
    byte_size bigint NOT NULL CHECK (byte_size >= 0),
    content_type text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, project_name, packet_key)
);

CREATE INDEX IF NOT EXISTS cad_packets_user_sha256_idx
    ON public.cad_packets (user_id, sha256);

-- Lock down default roles and enforce strict per-user RLS (`auth.uid() = user_id`).
REVOKE ALL ON public.cad_projects FROM anon;
REVOKE ALL ON public.cad_catalog_events FROM anon;
REVOKE ALL ON public.cad_arsenal_items FROM anon;
REVOKE ALL ON public.cad_packets FROM anon;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.cad_projects TO authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.cad_catalog_events TO authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.cad_arsenal_items TO authenticated;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.cad_packets TO authenticated;

ALTER TABLE public.cad_projects ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.cad_catalog_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.cad_arsenal_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.cad_packets ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "cad_projects_select_own" ON public.cad_projects;
CREATE POLICY "cad_projects_select_own"
    ON public.cad_projects
    FOR SELECT
    TO authenticated
    USING (auth.uid() = user_id);

DROP POLICY IF EXISTS "cad_projects_insert_own" ON public.cad_projects;
CREATE POLICY "cad_projects_insert_own"
    ON public.cad_projects
    FOR INSERT
    TO authenticated
    WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS "cad_projects_update_own" ON public.cad_projects;
CREATE POLICY "cad_projects_update_own"
    ON public.cad_projects
    FOR UPDATE
    TO authenticated
    USING (auth.uid() = user_id)
    WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS "cad_projects_delete_own" ON public.cad_projects;
CREATE POLICY "cad_projects_delete_own"
    ON public.cad_projects
    FOR DELETE
    TO authenticated
    USING (auth.uid() = user_id);

DROP POLICY IF EXISTS "cad_catalog_events_select_own" ON public.cad_catalog_events;
CREATE POLICY "cad_catalog_events_select_own"
    ON public.cad_catalog_events
    FOR SELECT
    TO authenticated
    USING (auth.uid() = user_id);

DROP POLICY IF EXISTS "cad_catalog_events_insert_own" ON public.cad_catalog_events;
CREATE POLICY "cad_catalog_events_insert_own"
    ON public.cad_catalog_events
    FOR INSERT
    TO authenticated
    WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS "cad_catalog_events_update_own" ON public.cad_catalog_events;
CREATE POLICY "cad_catalog_events_update_own"
    ON public.cad_catalog_events
    FOR UPDATE
    TO authenticated
    USING (auth.uid() = user_id)
    WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS "cad_catalog_events_delete_own" ON public.cad_catalog_events;
CREATE POLICY "cad_catalog_events_delete_own"
    ON public.cad_catalog_events
    FOR DELETE
    TO authenticated
    USING (auth.uid() = user_id);

DROP POLICY IF EXISTS "cad_arsenal_items_select_own" ON public.cad_arsenal_items;
CREATE POLICY "cad_arsenal_items_select_own"
    ON public.cad_arsenal_items
    FOR SELECT
    TO authenticated
    USING (auth.uid() = user_id);

DROP POLICY IF EXISTS "cad_arsenal_items_insert_own" ON public.cad_arsenal_items;
CREATE POLICY "cad_arsenal_items_insert_own"
    ON public.cad_arsenal_items
    FOR INSERT
    TO authenticated
    WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS "cad_arsenal_items_update_own" ON public.cad_arsenal_items;
CREATE POLICY "cad_arsenal_items_update_own"
    ON public.cad_arsenal_items
    FOR UPDATE
    TO authenticated
    USING (auth.uid() = user_id)
    WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS "cad_arsenal_items_delete_own" ON public.cad_arsenal_items;
CREATE POLICY "cad_arsenal_items_delete_own"
    ON public.cad_arsenal_items
    FOR DELETE
    TO authenticated
    USING (auth.uid() = user_id);

DROP POLICY IF EXISTS "cad_packets_select_own" ON public.cad_packets;
CREATE POLICY "cad_packets_select_own"
    ON public.cad_packets
    FOR SELECT
    TO authenticated
    USING (auth.uid() = user_id);

DROP POLICY IF EXISTS "cad_packets_insert_own" ON public.cad_packets;
CREATE POLICY "cad_packets_insert_own"
    ON public.cad_packets
    FOR INSERT
    TO authenticated
    WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS "cad_packets_update_own" ON public.cad_packets;
CREATE POLICY "cad_packets_update_own"
    ON public.cad_packets
    FOR UPDATE
    TO authenticated
    USING (auth.uid() = user_id)
    WITH CHECK (auth.uid() = user_id);

DROP POLICY IF EXISTS "cad_packets_delete_own" ON public.cad_packets;
CREATE POLICY "cad_packets_delete_own"
    ON public.cad_packets
    FOR DELETE
    TO authenticated
    USING (auth.uid() = user_id);

-- Private storage bucket `cad-packets` with strict per-user folder RLS (`{user_id}/...`).
INSERT INTO storage.buckets (id, name, public, file_size_limit)
VALUES ('cad-packets', 'cad-packets', false, 52428800)
ON CONFLICT (id) DO UPDATE
SET public = EXCLUDED.public,
    file_size_limit = EXCLUDED.file_size_limit;

DROP POLICY IF EXISTS "cad_packets_storage_select_own" ON storage.objects;
CREATE POLICY "cad_packets_storage_select_own"
    ON storage.objects
    FOR SELECT
    TO authenticated
    USING (
        bucket_id = 'cad-packets'
        AND (storage.foldername(name))[1] = auth.uid()::text
    );

DROP POLICY IF EXISTS "cad_packets_storage_insert_own" ON storage.objects;
CREATE POLICY "cad_packets_storage_insert_own"
    ON storage.objects
    FOR INSERT
    TO authenticated
    WITH CHECK (
        bucket_id = 'cad-packets'
        AND (storage.foldername(name))[1] = auth.uid()::text
    );

DROP POLICY IF EXISTS "cad_packets_storage_update_own" ON storage.objects;
CREATE POLICY "cad_packets_storage_update_own"
    ON storage.objects
    FOR UPDATE
    TO authenticated
    USING (
        bucket_id = 'cad-packets'
        AND (storage.foldername(name))[1] = auth.uid()::text
    )
    WITH CHECK (
        bucket_id = 'cad-packets'
        AND (storage.foldername(name))[1] = auth.uid()::text
    );

DROP POLICY IF EXISTS "cad_packets_storage_delete_own" ON storage.objects;
CREATE POLICY "cad_packets_storage_delete_own"
    ON storage.objects
    FOR DELETE
    TO authenticated
    USING (
        bucket_id = 'cad-packets'
        AND (storage.foldername(name))[1] = auth.uid()::text
    );
