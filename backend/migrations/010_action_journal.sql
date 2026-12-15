CREATE TABLE IF NOT EXISTS action_events (
    id VARCHAR(100) PRIMARY KEY,
    group_id VARCHAR(100) NOT NULL REFERENCES study_groups(id),
    draft_id VARCHAR(100) REFERENCES review_drafts(id),
    event_key VARCHAR(200) NOT NULL,
    action VARCHAR(60) NOT NULL,
    details JSON NOT NULL,
    actor VARCHAR(100) NOT NULL,
    created_at TIMESTAMP NOT NULL,
    checked_by VARCHAR(100),
    checked_at TIMESTAMP,
    UNIQUE(group_id, event_key)
);
CREATE INDEX IF NOT EXISTS ix_action_events_group_id ON action_events(group_id);
