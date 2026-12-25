-- 功能：7 个新业务域建表 + 权限 + 演示种子（ITIL 补全 + 行政加宽）
-- 数据流向：mysql mianshi < schema_domains_v2.sql → Java 新域 Controller/Service
-- 数据形状：变更 sf_change / 问题 sf_problem / 公告补列 / 值班 sf_oncall / 访客 sf_visitor /
--          盘点 sf_asset_count(+item) / 服务目录 sf_service_item
-- 幂等：CREATE TABLE IF NOT EXISTS + INSERT IGNORE + ALTER 尽量 IGNORE 包裹
-- 用法：mysql -uroot -p123456 --default-character-set=utf8mb4 mianshi < server/sql/schema_domains_v2.sql
USE mianshi;

-- ========== 1. 变更管理（ITIL change） ==========
CREATE TABLE IF NOT EXISTS sf_change_request (
  id              BIGINT AUTO_INCREMENT PRIMARY KEY,
  change_no       VARCHAR(32) NOT NULL,
  type            VARCHAR(16) NOT NULL DEFAULT 'standard',   -- standard|emergency
  title           VARCHAR(128) NOT NULL,
  description     VARCHAR(1000) DEFAULT NULL,
  window_start    DATETIME DEFAULT NULL,
  window_end      DATETIME DEFAULT NULL,
  rollback_plan   VARCHAR(1000) DEFAULT NULL,
  risk            VARCHAR(16) NOT NULL DEFAULT 'low',        -- low|medium|high
  status          VARCHAR(24) NOT NULL DEFAULT 'draft',
  -- draft→pending_approval→approved→scheduled→implemented→closed / rejected
  requester_id    BIGINT NOT NULL,
  approval_instance_id BIGINT DEFAULT NULL,
  created_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_change_no (change_no),
  KEY idx_status (status)
) COMMENT '变更申请';

-- ========== 2. 问题管理（ITIL problem + KEDB） ==========
CREATE TABLE IF NOT EXISTS sf_problem (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  problem_no    VARCHAR(32) NOT NULL,
  title         VARCHAR(128) NOT NULL,
  root_cause    VARCHAR(1000) DEFAULT NULL,
  workaround    VARCHAR(1000) DEFAULT NULL COMMENT '已知错误库(KEDB)处置方案',
  status        VARCHAR(24) NOT NULL DEFAULT 'open',   -- open→investigating→resolved→closed
  is_known_error TINYINT(1) NOT NULL DEFAULT 0,
  reporter_id   BIGINT NOT NULL,
  owner_id      BIGINT DEFAULT NULL,
  linked_tickets VARCHAR(500) DEFAULT NULL COMMENT '关联工单号,逗号分隔',
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uk_problem_no (problem_no),
  KEY idx_status (status)
) COMMENT '问题管理';

-- ========== 3. 公告补列（发布/单读/置顶） ==========
-- sf_notice 已存在：pinned 置顶列（全新库执行本句；重复执行报 1060 可忽略）
ALTER TABLE sf_notice ADD COLUMN pinned TINYINT(1) NOT NULL DEFAULT 0 AFTER read_flag;

-- ========== 4. 值班排班（oncall + 打卡位图的业务行） ==========
CREATE TABLE IF NOT EXISTS sf_oncall_shift (
  id          BIGINT AUTO_INCREMENT PRIMARY KEY,
  shift_date  DATE NOT NULL,
  shift_code  VARCHAR(8) NOT NULL DEFAULT 'full',   -- am|pm|full
  user_id     BIGINT NOT NULL,
  note        VARCHAR(128) DEFAULT NULL,
  created_by  BIGINT DEFAULT NULL,
  created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uk_date_shift (shift_date, shift_code),
  KEY idx_user (user_id)
) COMMENT '值班排班（同一班次仅一人）';

-- ========== 5. 访客预约 ==========
CREATE TABLE IF NOT EXISTS sf_visitor (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY,
  visitor_name  VARCHAR(64) NOT NULL,
  phone         VARCHAR(20) DEFAULT NULL,
  host_user_id  BIGINT NOT NULL COMMENT '接待人',
  expect_at     DATETIME NOT NULL,
  location      VARCHAR(64) DEFAULT NULL COMMENT '楼层/位置',
  purpose       VARCHAR(128) DEFAULT NULL,
  status        VARCHAR(16) NOT NULL DEFAULT 'expected',  -- expected→arrived→left / cancelled
  created_by    BIGINT NOT NULL,
  created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  KEY idx_status_time (status, expect_at)
) COMMENT '访客预约';

-- ========== 6. 资产盘点 ==========
CREATE TABLE IF NOT EXISTS sf_asset_count (
  id          BIGINT AUTO_INCREMENT PRIMARY KEY,
  count_no    VARCHAR(32) NOT NULL,
  title       VARCHAR(128) NOT NULL,
  status      VARCHAR(16) NOT NULL DEFAULT 'draft',   -- draft→counting→confirmed/cancelled
  creator_id  BIGINT NOT NULL,
  created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  confirmed_at DATETIME DEFAULT NULL,
  UNIQUE KEY uk_count_no (count_no)
) COMMENT '资产盘点任务';

CREATE TABLE IF NOT EXISTS sf_asset_count_item (
  id          BIGINT AUTO_INCREMENT PRIMARY KEY,
  count_id    BIGINT NOT NULL,
  asset_id    BIGINT NOT NULL,
  found       TINYINT(1) NOT NULL DEFAULT 0,
  location_note VARCHAR(128) DEFAULT NULL,
  counted_by  BIGINT DEFAULT NULL,
  counted_at  DATETIME DEFAULT NULL,
  UNIQUE KEY uk_count_asset (count_id, asset_id),
  KEY idx_count (count_id),
  CONSTRAINT fk_count_item FOREIGN KEY (count_id)
    REFERENCES sf_asset_count (id) ON DELETE CASCADE
) COMMENT '盘点明细';

-- ========== 7. 服务目录 ==========
CREATE TABLE IF NOT EXISTS sf_service_item (
  id          BIGINT AUTO_INCREMENT PRIMARY KEY,
  code        VARCHAR(32) NOT NULL,
  name        VARCHAR(64) NOT NULL,
  category    VARCHAR(32) NOT NULL DEFAULT 'it',     -- it|hr|finance|admin
  description VARCHAR(500) DEFAULT NULL,
  target      VARCHAR(16) NOT NULL DEFAULT 'ticket' -- 点击去向：leave|expense|ticket|room|asset
  ,
  active      TINYINT(1) NOT NULL DEFAULT 1,
  sort_no     INT NOT NULL DEFAULT 0,
  created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uk_svc_code (code)
) COMMENT '服务目录（标准化服务请求入口）';

-- ========== 权限 ==========
INSERT IGNORE INTO sf_permission (id, perm_code, name) VALUES
  (53, 'notice:publish', '发布公告'),
  (54, 'oncall:manage', '值班管理');
-- admin(6) 全量 + manager(2) 可发公告
INSERT IGNORE INTO sf_role_permission (role_id, perm_id) VALUES
  (6, 53), (6, 54),
  (2, 53);

-- ========== 演示种子 ==========
INSERT IGNORE INTO sf_change_request
  (change_no, type, title, description, window_start, window_end, rollback_plan, risk, status, requester_id, created_at) VALUES
  ('C-2026-1201-01', 'standard', '订单导出服务扩容', '导出任务队列从2扩到4个worker',
   '2026-12-20 22:00:00', '2026-12-20 23:00:00', 'worker数改回2并重启队列', 'low', 'approved', 3001, '2026-12-10 10:00:00'),
  ('C-2026-1210-02', 'emergency', '支付回调网关热修复', '修复回调签名校验误杀',
   '2026-12-14 02:00:00', '2026-12-14 03:00:00', '回退上一版本镜像', 'high', 'implemented', 1, '2026-12-13 23:30:00');

INSERT IGNORE INTO sf_problem
  (problem_no, title, root_cause, workaround, status, is_known_error, reporter_id, owner_id, linked_tickets, created_at) VALUES
  ('PB-2026-1101-01', '会议室投影仪间歇无信号', 'HDMI 线材老化接触不良',
   '更换线材；备一根备用线放会议室', 'closed', 1, 10086, 3001, 'T-2026-1110-07', '2026-11-01 09:00:00'),
  ('PB-2026-1210-02', 'VPN 高峰期连接超时', NULL, NULL, 'investigating', 0, 10086, NULL, 'T-2026-1010-01', '2026-12-10 14:00:00');

INSERT IGNORE INTO sf_oncall_shift (shift_date, shift_code, user_id, note, created_by) VALUES
  (CURDATE(), 'full', 3001, '当日值班（演示）', 1),
  (CURDATE() + INTERVAL 1 DAY, 'am', 3001, NULL, 1),
  (CURDATE() + INTERVAL 1 DAY, 'pm', 4001, NULL, 1);

INSERT IGNORE INTO sf_visitor (visitor_name, phone, host_user_id, expect_at, location, purpose, status, created_by) VALUES
  ('张伟', '13800001111', 10086, DATE_ADD(NOW(), INTERVAL 2 HOUR), '3F-A 前台', '商务洽谈', 'expected', 10086),
  ('李娜', '13800002222', 3001, DATE_ADD(NOW(), INTERVAL 1 DAY), '5F 会议区', '候选人面试', 'expected', 3001);

INSERT IGNORE INTO sf_asset_count (count_no, title, status, creator_id, created_at) VALUES
  ('K-2026-1201-01', '2026 Q4 IT 资产盘点', 'counting', 1, '2026-12-01 09:00:00');

INSERT IGNORE INTO sf_asset_count_item (count_id, asset_id, found, counted_by, counted_at) VALUES
  (1, 1, 1, 1, '2026-12-02 10:00:00'),
  (1, 2, 1, 1, '2026-12-02 10:05:00'),
  (1, 3, 0, NULL, NULL);

INSERT IGNORE INTO sf_service_item (code, name, category, description, target, sort_no) VALUES
  ('SVC-LEAVE', '请假申请', 'hr', '年假/病假/事假/调休在线提交，走审批链', 'leave', 10),
  ('SVC-EXPENSE', '报销提报', 'finance', '差旅/日常费用报销，上传票据', 'expense', 20),
  ('SVC-TICKET', 'IT 故障报修', 'it', '设备/网络/账号问题报修', 'ticket', 30),
  ('SVC-VPN', 'VPN 权限申请', 'it', '外网访问 VPN 开通/续期', 'ticket', 40),
  ('SVC-ROOM', '会议室预订', 'admin', '按时段预订会议室', 'room', 50),
  ('SVC-ASSET', '领用办公设备', 'it', '笔记本/显示器等资产申领', 'asset', 60),
  ('SVC-VISITOR', '访客预约', 'admin', '外部访客到访登记', 'ticket', 70),
  ('SVC-CHANGE', '变更申请', 'it', '系统变更/停机窗口申请', 'ticket', 80);

SELECT 'domains v2 seed done' AS result;
