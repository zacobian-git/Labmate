-- Kanban Task Management & Project Assignees Module Migration

-- 1. projects (ensures table exists if not already present)
CREATE TABLE IF NOT EXISTS projects (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    description TEXT,
    parent_id UUID REFERENCES projects(id) ON DELETE SET NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- 2. project_assignees (Project <-> Profile Many-to-Many join table)
CREATE TABLE IF NOT EXISTS project_assignees (
    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    profile_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    PRIMARY KEY (project_id, profile_id)
);
CREATE INDEX IF NOT EXISTS ix_project_assignees_profile_id ON project_assignees(profile_id);

-- 3. task_columns
CREATE TABLE IF NOT EXISTS task_columns (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    position INTEGER DEFAULT 0,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_task_columns_project_pos ON task_columns(project_id, position);

-- 4. tasks
CREATE TABLE IF NOT EXISTS tasks (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    column_id UUID NOT NULL REFERENCES task_columns(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    description TEXT,
    priority TEXT DEFAULT 'normal',
    due_date TIMESTAMP WITH TIME ZONE,
    start_date TIMESTAMP WITH TIME ZONE,
    position DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    created_by UUID REFERENCES profiles(id) ON DELETE SET NULL,
    parent_task_id UUID REFERENCES tasks(id) ON DELETE CASCADE,
    linked_item_type TEXT,
    linked_item_id UUID,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_tasks_project_col ON tasks(project_id, column_id);
CREATE INDEX IF NOT EXISTS ix_tasks_created_by ON tasks(created_by);

-- 5. task_assignees (Task <-> Profile Many-to-Many join table)
CREATE TABLE IF NOT EXISTS task_assignees (
    task_id UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    profile_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    PRIMARY KEY (task_id, profile_id)
);
CREATE INDEX IF NOT EXISTS ix_task_assignees_profile_id ON task_assignees(profile_id);

-- 6. task_tags
CREATE TABLE IF NOT EXISTS task_tags (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    color TEXT DEFAULT '#3b82f6'
);
CREATE INDEX IF NOT EXISTS ix_task_tags_project_id ON task_tags(project_id);

-- 7. task_tag_map
CREATE TABLE IF NOT EXISTS task_tag_map (
    task_id UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    tag_id UUID NOT NULL REFERENCES task_tags(id) ON DELETE CASCADE,
    PRIMARY KEY (task_id, tag_id)
);

-- 8. task_comments
CREATE TABLE IF NOT EXISTS task_comments (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    task_id UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    profile_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_task_comments_task_created ON task_comments(task_id, created_at);

-- 9. task_attachments
CREATE TABLE IF NOT EXISTS task_attachments (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    task_id UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    file_path TEXT NOT NULL,
    file_name TEXT NOT NULL,
    uploaded_by UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_task_attachments_task_id ON task_attachments(task_id);

-- 10. task_checklist_items
CREATE TABLE IF NOT EXISTS task_checklist_items (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    task_id UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    is_completed BOOLEAN DEFAULT FALSE,
    position INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_task_checklist_items_task_pos ON task_checklist_items(task_id, position);

-- 11. task_activity_logs
CREATE TABLE IF NOT EXISTS task_activity_logs (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    task_id UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    profile_id UUID REFERENCES profiles(id) ON DELETE SET NULL,
    action TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_task_activity_logs_task_created ON task_activity_logs(task_id, created_at);

-- 12. project_custom_fields
CREATE TABLE IF NOT EXISTS project_custom_fields (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    field_type TEXT DEFAULT 'text'
);
CREATE INDEX IF NOT EXISTS ix_project_custom_fields_project_id ON project_custom_fields(project_id);

-- 13. task_custom_field_values
CREATE TABLE IF NOT EXISTS task_custom_field_values (
    id UUID PRIMARY KEY,
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    task_id UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    field_id UUID NOT NULL REFERENCES project_custom_fields(id) ON DELETE CASCADE,
    value TEXT
);
CREATE INDEX IF NOT EXISTS ix_task_custom_field_values_task_field ON task_custom_field_values(task_id, field_id);
