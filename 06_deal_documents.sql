-- 06_deal_documents.sql  (run on the PRIVATE demo copy only, after 05_documents.sql)
-- Documents that belong to one deal, with a padlock.
--
-- A document is either
--   * a general document (no deal): who sees it is unchanged (rbac.can_see_document, by region), or
--   * a deal document (Deal_ID set), with a padlock:
--       Locked (default) .. only people who can see the deal (rbac.can_see_deal: owner, deal team,
--                           region admins of the deal's region, admins)
--       Unlocked .......... a general document of the deal's region (rbac.can_see_document). People who cannot
--                           see the deal see only the file: the deal itself stays hidden by the deals rules.
-- Who may upload to a deal ....... anyone who can see the deal; the document's region is the deal's region.
-- Who may lock / unlock ........... the uploader, the deal owner, a region admin who can see the deal, an admin.
-- Who may delete ................. unchanged: the uploader or a system admin.
-- When a deal is deleted, its documents are hidden from everyone at once (rbac.can_see_doc) and the server removes
-- them (search data, PDF, row) within DEAL_CLEANUP_MINUTES (rbac.deal_docs_orphaned / doc_purge_orphan).
-- No foreign key to deals (same as production: the CRM's deals table gets no new trigger).
-- Nothing here changes rbac.can_see_deal, rbac.can_see_document or any CRM table.

alter table public.copilot_documents add column if not exists "Deal_ID" text;
alter table public.copilot_documents add column if not exists "Locked" boolean not null default true;

alter table public.copilot_documents drop constraint if exists copilot_documents_deal_fk;
create index if not exists copilot_documents_deal_idx on public.copilot_documents ("Deal_ID");

-- Who sees one document row.
create or replace function rbac.can_see_doc(p_region text, p_org uuid, p_deal_id text, p_locked boolean)
returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select case
    when p_deal_id is not null and not exists (select 1 from public.deals d where d."Deal_ID" = p_deal_id)
      then false                                     -- the deal was deleted: hidden from everyone until cleaned up
    when p_deal_id is not null and coalesce(p_locked, true)
      then rbac.cur_role() is not null and p_org = rbac.cur_org() and rbac.can_see_deal(p_deal_id)
    else rbac.can_see_document(p_region, p_org)
  end
$$;

drop policy if exists copilot_documents_select on public.copilot_documents;
create policy copilot_documents_select on public.copilot_documents
  for select using (rbac.can_see_doc("Region", "Organization_ID", "Deal_ID", "Locked"));

-- Upload to a deal: the caller must see the deal; region and organization come from the deal.
create or replace function rbac.doc_create_for_deal(p_doc_id text, p_filename text, p_deal_id text,
                                                    p_size bigint, p_s3_key text, p_locked boolean)
returns text
language plpgsql security definer set search_path = public, pg_temp as $$
declare v_region text; v_org uuid;
begin
  if rbac.cur_user() is null then
    raise exception 'not identified' using errcode = '28000';
  end if;
  if not rbac.can_see_deal(p_deal_id) then
    raise exception 'deal not found' using errcode = 'P0002';
  end if;
  select rbac.canon_region_one(d."Region"), d."Organization_ID" into v_region, v_org
    from public.deals d where d."Deal_ID" = p_deal_id;
  insert into public.copilot_documents
    ("Doc_ID", "Filename", "Region", "Owner_ID", "Organization_ID", "Size_Bytes", "S3_Key", "Deal_ID", "Locked")
  values (p_doc_id, p_filename, v_region, rbac.cur_user(), v_org, p_size, p_s3_key, p_deal_id,
          coalesce(p_locked, true));
  return v_region;
end
$$;

-- May the caller switch this document's padlock? (Used for the button too.)
create or replace function rbac.can_lock_doc(p_doc_id text) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select exists (
    select 1 from public.copilot_documents c
      join public.deals d on d."Deal_ID" = c."Deal_ID"
     where c."Doc_ID" = p_doc_id
       and rbac.can_see_doc(c."Region", c."Organization_ID", c."Deal_ID", c."Locked")
       and (c."Owner_ID" = rbac.cur_user()
            or d."Owner_ID" = rbac.cur_user()
            or rbac.cur_role() in ('System_Admin', 'Admin')
            or (rbac.cur_role() in ('Sales_Admin', 'Executive') and rbac.can_see_deal(c."Deal_ID")))
  )
$$;

create or replace function rbac.doc_set_lock(p_doc_id text, p_locked boolean) returns void
language plpgsql security definer set search_path = public, pg_temp as $$
declare d public.copilot_documents;
begin
  select * into d from public.copilot_documents where "Doc_ID" = p_doc_id;
  if not found or not rbac.can_see_doc(d."Region", d."Organization_ID", d."Deal_ID", d."Locked") then
    raise exception 'document not found' using errcode = 'P0002';
  end if;
  if d."Deal_ID" is null then
    raise exception 'only deal documents have a padlock' using errcode = '22023';
  end if;
  if not rbac.can_lock_doc(p_doc_id) then
    raise exception 'not allowed to lock or unlock this document' using errcode = '42501';
  end if;
  update public.copilot_documents set "Locked" = coalesce(p_locked, true), "Updated_At" = now()
   where "Doc_ID" = p_doc_id;
end
$$;

-- Delete: same rule as before (uploader or system admin), now also for deal documents.
create or replace function rbac.doc_delete(p_doc_id text)
returns table (s3_key text, chunk_count integer, status text)
language plpgsql security definer set search_path = public, pg_temp as $$
declare d public.copilot_documents;
begin
  select * into d from public.copilot_documents where "Doc_ID" = p_doc_id;
  if not found or not rbac.can_see_doc(d."Region", d."Organization_ID", d."Deal_ID", d."Locked") then
    raise exception 'document not found' using errcode = 'P0002';
  end if;
  if d."Owner_ID" is distinct from rbac.cur_user() and rbac.cur_role() not in ('System_Admin', 'Admin') then
    raise exception 'only the uploader or a system admin may delete' using errcode = '42501';
  end if;
  delete from public.copilot_documents where "Doc_ID" = p_doc_id;
  return query select d."S3_Key", d."Chunk_Count", d."Status";
end
$$;

-- Documents of deleted deals. The AI service calls these every few minutes (DEAL_CLEANUP_MINUTES): it deletes the
-- search data and the PDF, then the row. They only ever touch deal documents whose deal no longer exists.
create or replace function rbac.deal_docs_orphaned(p_limit integer)
returns table (doc_id text, s3_key text, chunk_count integer)
language sql stable security definer set search_path = public, pg_temp as $$
  select c."Doc_ID", c."S3_Key", c."Chunk_Count" from public.copilot_documents c
   where c."Deal_ID" is not null
     and not exists (select 1 from public.deals d where d."Deal_ID" = c."Deal_ID")
   order by c."Uploaded_At"
   limit greatest(coalesce(p_limit, 200), 1)
$$;

create or replace function rbac.doc_purge_orphan(p_doc_id text) returns boolean
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  delete from public.copilot_documents c
   where c."Doc_ID" = p_doc_id and c."Deal_ID" is not null
     and not exists (select 1 from public.deals d where d."Deal_ID" = c."Deal_ID");
  return found;
end
$$;

revoke execute on function rbac.can_see_doc(text, uuid, text, boolean),
  rbac.doc_create_for_deal(text, text, text, bigint, text, boolean), rbac.can_lock_doc(text),
  rbac.doc_set_lock(text, boolean), rbac.deal_docs_orphaned(integer), rbac.doc_purge_orphan(text) from public;
grant execute on function rbac.can_see_doc(text, uuid, text, boolean),
  rbac.doc_create_for_deal(text, text, text, bigint, text, boolean), rbac.can_lock_doc(text),
  rbac.doc_set_lock(text, boolean), rbac.deal_docs_orphaned(integer), rbac.doc_purge_orphan(text) to copilot_app;
