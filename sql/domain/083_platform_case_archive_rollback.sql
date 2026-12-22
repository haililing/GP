-- 仅平台库。回退后已归档的用例保持停用，归档时间将丢失。
ALTER TABLE test_case DROP COLUMN archived_at;
