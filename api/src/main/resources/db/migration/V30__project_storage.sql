-- #246 where a project keeps keel's files, stored once and never guessed from the disk:
-- NULL or 'legacy' = the project's own .keel/ (or docs/), as before; 'store' = keel's own storage
-- ($KEEL_DATA/projects/<id>/); 'export' = config and rules in the repo's .keel/ on purpose.
ALTER TABLE projects ADD COLUMN storage TEXT;
