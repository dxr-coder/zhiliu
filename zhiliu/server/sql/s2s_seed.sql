-- 功能：S2S 服务身份种子（Python java_bridge 的兜底账号从"真人 zhangsan"改为独立服务身份）
-- 数据流向：mysql mianshi < s2s_seed.sql → sf_role(7=service) + sf_user(svc_ai) + 权限副本
-- 设计：service 角色权限 = 员工副本（桥接是代客下单，写权限合理）；身份独立 → 审计如实挂 svc_ai，
--       不再冒充演示真人；密码 {noop} 由 PasswordSeed 启动时转 BCrypt（生产用 env 换密钥）
-- 幂等：INSERT IGNORE + 权限先删后拷，可重复执行
-- 用法：mysql -uroot -p123456 --default-character-set=utf8mb4 mianshi < server/sql/s2s_seed.sql
--       然后重启 smartflow-server（PasswordSeed 给 svc_ai 转密码哈希）

USE mianshi;

-- 1) service 角色
INSERT IGNORE INTO sf_role (id, role_code, name, description) VALUES
  (7, 'service', '服务身份', 'AI 桥接专用账号（java_bridge 兜底），单据如实挂本身份，不冒充真人');

-- 2) 服务账号（密码占位，启动时 PasswordSeed 转 BCrypt(123456)；生产改 JAVA_SERVICE_PASS）
INSERT IGNORE INTO sf_user (id, emp_no, username, password_hash, real_name, dept_id, status) VALUES
  (90010, 'SVC001', 'svc_ai', '{noop}123456', 'AI服务身份', 200, 'active');

-- 3) 权限 = 员工副本（桥接代客执行员工级操作；admin 类接口仍被 requireAdmin 拦住）
DELETE FROM sf_role_permission WHERE role_id = 7;
INSERT INTO sf_role_permission (role_id, perm_id)
  SELECT 7, perm_id FROM sf_role_permission WHERE role_id = 1;

-- 4) 绑定角色
INSERT IGNORE INTO sf_user_role (user_id, role_id) VALUES (90010, 7);

SELECT 's2s seed done' AS result;
