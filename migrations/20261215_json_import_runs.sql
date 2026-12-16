create table json_import_runs (
    import_name text primary key,
    source_sha256 char(64) not null,
    imported_at timestamptz not null default now(),
    report jsonb not null
);