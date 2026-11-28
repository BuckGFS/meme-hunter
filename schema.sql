-- Meme Hunter database schema (already applied to the Supabase project "meme-hunter").
-- Only needed if you rebuild the database: paste into Supabase SQL editor.

create table trends (
  id bigserial primary key,
  name text not null,
  slug text unique not null,
  category text,
  summary text,
  keywords text[] default '{}',
  platforms text[] default '{}',
  thumbnail text,
  first_detected timestamptz not null default now(),   -- when Meme Hunter first saw it (measured)
  origin_date date, origin_basis text,                  -- earliest known appearance + how we know
  breakout_date date, breakout_basis text,              -- when it started getting popular + how we know
  trajectory text,                                      -- accelerating / stable / declining / new
  status text default 'candidate',                      -- candidate / requested / active / saturated / dead
  opportunity_score int,
  scores jsonb,            -- {freshness:{value,reason,kind}, momentum:..., game_potential:..., ...}
  report jsonb,            -- full AI report
  competition jsonb,       -- measured roblox games list
  wiki_title text,
  analyzed_at timestamptz,
  alerted_at timestamptz,
  updated_at timestamptz not null default now()
);

create table items (
  id bigserial primary key,
  source text not null,
  external_id text not null,
  title text not null,
  url text,
  thumbnail text,
  posted_at timestamptz,
  first_seen timestamptz not null default now(),
  last_seen timestamptz not null default now(),
  metrics jsonb default '{}',
  trend_id bigint references trends(id) on delete set null,
  clustered boolean not null default false,
  unique (source, external_id)
);
create index on items (trend_id);
create index on items (clustered) where not clustered;

create table trend_snapshots (
  trend_id bigint references trends(id) on delete cascade,
  taken_at timestamptz not null default now(),
  mentions int, engagement double precision, platforms int,
  wiki_views int, roblox_games int, roblox_visits bigint, roblox_playing int,
  opportunity_score int,
  primary key (trend_id, taken_at)
);

create table source_runs (
  id bigserial primary key,
  ran_at timestamptz not null default now(),
  source text not null, ok boolean not null, items int, note text
);

create table requests (
  id bigserial primary key,
  kind text not null check (kind in ('investigate','concepts')),
  query text, trend_id bigint references trends(id) on delete cascade,
  status text not null default 'queued', result text,
  created_at timestamptz not null default now()
);

create table settings (key text primary key, value jsonb not null);
insert into settings values
 ('alerts', '{"min_score":80,"max_days_since_breakout":14,"max_competition_level":"medium","enabled":true}'),
 ('analyst', '{"max_reports_per_session":6}'),
 ('reddit_subs', '["MemeEconomy","OutOfTheLoop","memes","dankmemes","shitposting","okbuddyretard","comedyheaven","TikTokCringe","youtubehaiku","GenZ","teenagers","roblox","InternetMysteries","brainrot"]'),
 ('youtube_queries', '["new meme","brainrot","viral trend explained","what is this meme","tiktok trend"]');
-- optional: insert into settings values ('github_repo', '"owner/repo"');  -- lets the analyst trigger a scan when done

-- analyst session hand-off (see ANALYST.md)
alter table trends add column needs_analysis boolean not null default false,
                   add column priority real,
                   add column evidence text;
create index on trends (priority desc) where needs_analysis;
create table analyst_runs (id bigserial primary key, ran_at timestamptz not null default now(),
  grouped_items int, new_trends int, reports int, note text);

create table allowed_users (email text primary key);

-- Access: only signed-in users listed in allowed_users can read; the scanner uses the secret key (bypasses RLS).
create schema if not exists private;
create or replace function private.is_allowed() returns boolean language sql stable security definer set search_path = public as
$$ select exists(select 1 from allowed_users where email = auth.jwt()->>'email') $$;
revoke all on function private.is_allowed() from public, anon;
grant usage on schema private to authenticated;
grant execute on function private.is_allowed() to authenticated;

do $$ declare t text; begin
  foreach t in array array['trends','items','trend_snapshots','source_runs','requests','settings','analyst_runs','allowed_users'] loop
    execute format('alter table %I enable row level security', t);
    execute format('create policy read_%1$s on %1$I for select to authenticated using (private.is_allowed())', t);
  end loop;
end $$;
create policy write_settings on settings for update to authenticated using (private.is_allowed()) with check (private.is_allowed());
create policy add_requests on requests for insert to authenticated with check (private.is_allowed());
