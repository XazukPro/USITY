CREATE TABLE IF NOT EXISTS telegram_photos (
    chat_id VARCHAR(100) NOT NULL,
    topic_id VARCHAR(100) NOT NULL,
    message_id INTEGER NOT NULL,
    group_id VARCHAR(100) NOT NULL REFERENCES study_groups(id),
    file_id VARCHAR(512) NOT NULL,
    size_bytes INTEGER NOT NULL,
    blob_key VARCHAR(32),
    ocr_raw TEXT,
    ocr_model VARCHAR(100),
    attempts INTEGER NOT NULL DEFAULT 0,
    retry_at TIMESTAMP WITH TIME ZONE,
    failed BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (chat_id, topic_id, message_id)
);
CREATE INDEX IF NOT EXISTS ix_telegram_photos_group_id ON telegram_photos(group_id);
