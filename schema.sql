-- OmniPlan 数据表 —— SQLite
-- 与《方案定稿》v1.1 §11 对应。时间格式 YYYY-MM-DD HH:MM（本地时区）。
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS setting (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS subject (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT    NOT NULL UNIQUE,
    sort INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS skill (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT    NOT NULL UNIQUE,
    sort INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS member (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT    NOT NULL UNIQUE,
    password_hash TEXT    NOT NULL DEFAULT '',
    display_name  TEXT    NOT NULL DEFAULT '',
    group_name    TEXT    NOT NULL DEFAULT ''
                  CHECK (group_name IN ('', '语文', '数学', '英语', '设计', '制作')),
    role          TEXT    NOT NULL DEFAULT 'member' CHECK (role IN ('admin', 'member')),
    active        INTEGER NOT NULL DEFAULT 1,
    created_at    INTEGER NOT NULL
);

-- 人员与录制棚统一为资源；人员资源与成员 1:1
CREATE TABLE IF NOT EXISTS resource (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL,
    kind        TEXT    NOT NULL CHECK (kind IN ('person', 'equipment')),
    member_id   INTEGER UNIQUE REFERENCES member(id) ON DELETE SET NULL,
    daily_hours REAL    NOT NULL DEFAULT 8,
    active      INTEGER NOT NULL DEFAULT 1,
    created_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS resource_skill (
    resource_id INTEGER NOT NULL REFERENCES resource(id) ON DELETE CASCADE,
    skill_id    INTEGER NOT NULL REFERENCES skill(id) ON DELETE CASCADE,
    PRIMARY KEY (resource_id, skill_id)
);

CREATE TABLE IF NOT EXISTS workflow (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT    NOT NULL,
    locked     INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS workflow_step (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    workflow_id    INTEGER NOT NULL REFERENCES workflow(id) ON DELETE CASCADE,
    sort           INTEGER NOT NULL DEFAULT 0,
    name           TEXT    NOT NULL,
    duration_hours REAL    NOT NULL DEFAULT 0,
    needs_room     INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS workflow_step_skill (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    step_id   INTEGER NOT NULL REFERENCES workflow_step(id) ON DELETE CASCADE,
    skill_id  INTEGER NOT NULL REFERENCES skill(id),
    role      TEXT    NOT NULL CHECK (role IN ('primary', 'participant')),
    UNIQUE (step_id, skill_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_step_primary
    ON workflow_step_skill (step_id) WHERE role = 'primary';

CREATE TABLE IF NOT EXISTS segment_type (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    subject_id  INTEGER NOT NULL REFERENCES subject(id) ON DELETE CASCADE,
    name        TEXT    NOT NULL,
    workflow_id INTEGER NOT NULL REFERENCES workflow(id),
    sort        INTEGER NOT NULL DEFAULT 0,
    UNIQUE (subject_id, name)
);

CREATE TABLE IF NOT EXISTS course (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    subject_id  INTEGER NOT NULL REFERENCES subject(id),
    title       TEXT    NOT NULL,
    launch_date TEXT,
    notes       TEXT    NOT NULL DEFAULT '',
    created_at  INTEGER NOT NULL,
    updated_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS segment (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id       INTEGER NOT NULL REFERENCES course(id) ON DELETE CASCADE,
    segment_type_id INTEGER NOT NULL REFERENCES segment_type(id),
    title           TEXT    NOT NULL,
    sort            INTEGER NOT NULL DEFAULT 0,
    notes           TEXT    NOT NULL DEFAULT '',
    created_at      INTEGER NOT NULL
);

-- 环节任务。parent_id 非空 = 临时环节；临时环节继承父任务的工种集合。
CREATE TABLE IF NOT EXISTS task (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id      INTEGER NOT NULL REFERENCES course(id) ON DELETE CASCADE,
    segment_id     INTEGER NOT NULL REFERENCES segment(id) ON DELETE CASCADE,
    step_id        INTEGER NOT NULL REFERENCES workflow_step(id),
    parent_id      INTEGER REFERENCES task(id) ON DELETE CASCADE,
    name           TEXT    NOT NULL,
    duration_hours REAL    NOT NULL DEFAULT 0,
    plan_start_at  TEXT,
    plan_end_at    TEXT,
    status         TEXT    NOT NULL DEFAULT 'pending'
                   CHECK (status IN ('pending', 'in_progress', 'blocked', 'done')),
    room_id        INTEGER REFERENCES resource(id) ON DELETE SET NULL,
    deliverable    TEXT    NOT NULL DEFAULT '',
    is_temp        INTEGER NOT NULL DEFAULT 0,
    sort           REAL    NOT NULL DEFAULT 0,
    created_at     INTEGER NOT NULL,
    updated_at     INTEGER NOT NULL,
    CHECK ((is_temp = 0 AND parent_id IS NULL) OR (is_temp = 1 AND parent_id IS NOT NULL))
);

CREATE TABLE IF NOT EXISTS task_assignee (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id     INTEGER NOT NULL REFERENCES task(id) ON DELETE CASCADE,
    skill_id    INTEGER NOT NULL REFERENCES skill(id),
    resource_id INTEGER NOT NULL REFERENCES resource(id) ON DELETE CASCADE,
    role        TEXT    NOT NULL CHECK (role IN ('primary', 'participant')),
    UNIQUE (task_id, skill_id)
);

CREATE TABLE IF NOT EXISTS task_plan_slice (
    task_id   INTEGER NOT NULL REFERENCES task(id) ON DELETE CASCADE,
    work_date TEXT    NOT NULL,
    start_at  TEXT    NOT NULL,
    end_at    TEXT    NOT NULL,
    PRIMARY KEY (task_id, start_at),
    CHECK (start_at < end_at)
);

CREATE TABLE IF NOT EXISTS task_status_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id    INTEGER NOT NULL REFERENCES task(id) ON DELETE CASCADE,
    status     TEXT    NOT NULL CHECK (status IN ('pending', 'in_progress', 'blocked', 'done')),
    changed_at TEXT    NOT NULL,
    actor_id   INTEGER REFERENCES member(id) ON DELETE SET NULL,
    note       TEXT    NOT NULL DEFAULT ''
);

-- 全局每日可用小时；未写入的日期按 setting 的工作日/周末默认值计算
CREATE TABLE IF NOT EXISTS day_capacity (
    date  TEXT PRIMARY KEY,
    hours REAL NOT NULL DEFAULT 0,
    note  TEXT NOT NULL DEFAULT ''
);

-- 某资源某天的可用小时覆盖（请假、检修等）
CREATE TABLE IF NOT EXISTS resource_day (
    resource_id INTEGER NOT NULL REFERENCES resource(id) ON DELETE CASCADE,
    date        TEXT    NOT NULL,
    hours       REAL    NOT NULL DEFAULT 0,
    note        TEXT    NOT NULL DEFAULT '',
    PRIMARY KEY (resource_id, date)
);

CREATE TABLE IF NOT EXISTS attachment (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_type  TEXT    NOT NULL CHECK (owner_type IN ('course', 'task')),
    owner_id    INTEGER NOT NULL,
    kind        TEXT    NOT NULL CHECK (kind IN ('file', 'link')),
    name        TEXT    NOT NULL DEFAULT '',
    url         TEXT    NOT NULL DEFAULT '',
    object_key  TEXT    NOT NULL DEFAULT '',
    size_bytes  INTEGER NOT NULL DEFAULT 0,
    uploader_id INTEGER REFERENCES member(id) ON DELETE SET NULL,
    created_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS upload_session (
    id            TEXT PRIMARY KEY NOT NULL,
    uploader_id   INTEGER NOT NULL REFERENCES member(id) ON DELETE CASCADE,
    owner_type    TEXT NOT NULL CHECK (owner_type IN ('course', 'task')),
    owner_id      INTEGER NOT NULL,
    object_key    TEXT NOT NULL UNIQUE,
    upload_id     TEXT NOT NULL,
    filename      TEXT NOT NULL,
    size_bytes    INTEGER NOT NULL CHECK (size_bytes > 0),
    sha256        TEXT NOT NULL,
    part_size     INTEGER NOT NULL CHECK (part_size > 0),
    status        TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'completed')),
    attachment_id INTEGER REFERENCES attachment(id) ON DELETE SET NULL,
    created_at    INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    entity     TEXT    NOT NULL,
    entity_id  INTEGER,
    action     TEXT    NOT NULL,
    detail     TEXT    NOT NULL DEFAULT '',
    actor_id   INTEGER REFERENCES member(id) ON DELETE SET NULL,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_course_subject   ON course (subject_id);
CREATE INDEX IF NOT EXISTS idx_segment_course   ON segment (course_id);
CREATE INDEX IF NOT EXISTS idx_task_course      ON task (course_id);
CREATE INDEX IF NOT EXISTS idx_task_segment     ON task (segment_id);
CREATE INDEX IF NOT EXISTS idx_task_parent      ON task (parent_id);
CREATE INDEX IF NOT EXISTS idx_task_status      ON task (status);
CREATE INDEX IF NOT EXISTS idx_task_plan        ON task (plan_start_at, plan_end_at);
CREATE INDEX IF NOT EXISTS idx_task_room        ON task (room_id);
CREATE INDEX IF NOT EXISTS idx_task_step        ON task (step_id);
CREATE INDEX IF NOT EXISTS idx_plan_slice_date  ON task_plan_slice (work_date);
CREATE INDEX IF NOT EXISTS idx_assignee_task    ON task_assignee (task_id);
CREATE INDEX IF NOT EXISTS idx_assignee_res     ON task_assignee (resource_id);
CREATE INDEX IF NOT EXISTS idx_status_log_task  ON task_status_log (task_id);
CREATE INDEX IF NOT EXISTS idx_attachment_owner ON attachment (owner_type, owner_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_attachment_file_key
    ON attachment (object_key) WHERE kind = 'file';
CREATE INDEX IF NOT EXISTS idx_upload_session_uploader ON upload_session (uploader_id, created_at);
CREATE INDEX IF NOT EXISTS idx_upload_session_attachment ON upload_session (attachment_id);
CREATE INDEX IF NOT EXISTS idx_resource_day     ON resource_day (date);
CREATE INDEX IF NOT EXISTS idx_audit_entity     ON audit_log (entity, entity_id);
CREATE INDEX IF NOT EXISTS idx_step_workflow    ON workflow_step (workflow_id);
