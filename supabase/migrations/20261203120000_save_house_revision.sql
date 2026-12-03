-- HANDOFF PR 5: one transactional save with a revision check (was: read, insert version, patch as separate calls).
-- houses.revision counts saves. save_house stores the previous twin as a version and the new twin in one
-- transaction, only when the caller's expected revision still matches; a retry of a save that already landed
-- (same twin) returns the current revision instead of failing.

alter table public.houses add column if not exists revision int not null default 0;

create or replace function public.save_house(p_id text, p_twin jsonb, p_status text, p_expected int default null)
returns int
language plpgsql
security definer
set search_path = ''
as $$
declare
  cur int;
  prev jsonb;
begin
  select h.revision, h.twin into cur, prev from public.houses h where h.id = p_id for update;
  if not found then
    insert into public.houses (id, twin, status, revision) values (p_id, p_twin, p_status, 1);
    return 1;
  end if;
  if p_expected is not null and p_expected <> cur then
    if prev = p_twin then
      return cur;  -- the same save, retried after it already landed
    end if;
    raise exception 'revision_conflict' using errcode = 'P0001', hint = cur::text;
  end if;
  insert into public.house_versions (house_id, version, twin)
    values (p_id, coalesce((select max(v.version) from public.house_versions v where v.house_id = p_id), 0) + 1, prev);
  update public.houses set twin = p_twin, status = p_status, revision = cur + 1 where id = p_id;
  return cur + 1;
end $$;

revoke all on function public.save_house(text, jsonb, text, int) from public, anon, authenticated;
grant execute on function public.save_house(text, jsonb, text, int) to service_role;
