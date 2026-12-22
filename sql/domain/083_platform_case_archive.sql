-- 仅自动化测试平台库。由 Alembic zd20261214_case_archive 执行一次。
ALTER TABLE test_case ADD COLUMN archived_at DATETIME(6) NULL;
