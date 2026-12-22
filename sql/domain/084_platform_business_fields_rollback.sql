-- 回滚前备份新配置并回退对应应用版本
ALTER TABLE element DROP COLUMN business;
ALTER TABLE page DROP COLUMN menu_labels;
