-- 08-credit-limit.sql —— F11 A 额度线（2026-08 检测信号真实数据校准，signal-blindness-fix-plan）
-- account.credit_limit：个人授信额度，大额冷启动相对口径输入（单笔 ≥额度 50% 触发，
-- 无额度回落 br-large-amount-cold-min 绝对兜底 10000）。
-- 旧 dump 升级路径：ADD COLUMN IF NOT EXISTS 幂等；聚合侧 _fetch_credit_limit 防御读。
ALTER TABLE account ADD COLUMN IF NOT EXISTS credit_limit numeric(14,2);
