ALTER TABLE runs RENAME COLUMN clip_id TO previous_clip_id;
ALTER TABLE runs ADD COLUMN clip_id TEXT REFERENCES clips(id);
UPDATE runs SET clip_id = previous_clip_id;
ALTER TABLE runs DROP COLUMN previous_clip_id;
