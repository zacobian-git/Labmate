-- ═══════════════════════════════════════════════════════════════════════════════
-- LABMATE — Supabase Storage RLS Policies
-- 
-- Run this in: Supabase Dashboard → SQL Editor → New Query → Run
--
-- These policies ensure:
--   1. The Flask backend (service_role) can always read/write/delete
--   2. Authenticated users can access files (if you ever use anon key)
--   3. Public buckets (avatars, logos) allow read access
-- ═══════════════════════════════════════════════════════════════════════════════

-- ── Drop existing policies (if any) to avoid conflicts ──────────────────────
DO $$
DECLARE
    pol RECORD;
BEGIN
    FOR pol IN
        SELECT policyname
        FROM pg_policies
        WHERE schemaname = 'storage' AND tablename = 'objects'
    LOOP
        EXECUTE format('DROP POLICY IF EXISTS %I ON storage.objects', pol.policyname);
    END LOOP;
END $$;


-- ── 1. Service role: full access (Flask backend) ────────────────────────────
-- The service_role key bypasses RLS by default, but this explicit policy
-- ensures it works even if Supabase changes default behavior.
CREATE POLICY "Service role has full access to storage"
ON storage.objects
FOR ALL
TO service_role
USING (true)
WITH CHECK (true);


-- ── 2. Authenticated users: read all files ──────────────────────────────────
-- Needed if you ever use per-user JWT clients (anon key + user token)
CREATE POLICY "Authenticated users can read files"
ON storage.objects
FOR SELECT
TO authenticated
USING (true);


-- ── 3. Authenticated users: upload files ────────────────────────────────────
CREATE POLICY "Authenticated users can upload files"
ON storage.objects
FOR INSERT
TO authenticated
WITH CHECK (true);


-- ── 4. Authenticated users: update/upsert files ────────────────────────────
CREATE POLICY "Authenticated users can update files"
ON storage.objects
FOR UPDATE
TO authenticated
USING (true)
WITH CHECK (true);


-- ── 5. Authenticated users: delete their files ─────────────────────────────
CREATE POLICY "Authenticated users can delete files"
ON storage.objects
FOR DELETE
TO authenticated
USING (true);


-- ── 6. Public read access for public buckets (avatars, logos) ───────────────
-- Allows unauthenticated read for buckets marked as 'public'
CREATE POLICY "Public read access for public buckets"
ON storage.objects
FOR SELECT
TO anon
USING (
    bucket_id IN ('avatars', 'org-logos')
);


-- ═══════════════════════════════════════════════════════════════════════════════
-- VERIFY: Run this after applying to confirm policies are in place
-- ═══════════════════════════════════════════════════════════════════════════════
-- SELECT policyname, cmd, roles, qual, with_check
-- FROM pg_policies
-- WHERE schemaname = 'storage' AND tablename = 'objects';
