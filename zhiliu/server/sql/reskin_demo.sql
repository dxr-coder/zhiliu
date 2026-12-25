-- 功能：知流皮肤贴面（互联网 ITSM 服务台）——对【已有演示库】幂等 UPDATE，不重置数据
-- 数据流向：mysql mianshi < reskin_demo.sql → sf_dept/sf_ticket/sf_meeting_room/sf_notice/sf_asset/sf_room_booking 变更展示文案
-- 数据形状：只改展示字段（title/name/body/resolution/tags），不动状态机/时间戳/外键 ID
-- 用法：mysql -uroot -p123456 --default-character-set=utf8mb4 mianshi < server/sql/reskin_demo.sql
-- 与 init.sql 的关系：init.sql 已同步为贴面后的值（全新库直接自带皮肤）；本脚本供旧库补丁

USE mianshi;

-- 1) 部门：研发中心 → 技术中心
UPDATE sf_dept SET name = '公司总部' WHERE id = 100;
UPDATE sf_dept SET name = '技术中心' WHERE id = 200;

-- 2) 会议室：编号名 → 星座名
UPDATE sf_meeting_room SET name = '天枢' WHERE id = 1;
UPDATE sf_meeting_room SET name = '天璇' WHERE id = 2;
UPDATE sf_meeting_room SET name = '玉衡' WHERE id = 3;

-- 3) 工单：英文标题/处理结果 → 中文互联网 ITSM 场景
UPDATE sf_ticket SET title = 'VPN 无法连接内网', resolution = '重置 VPN 策略后恢复' WHERE ticket_no = 'T-2026-1010-01';
UPDATE sf_ticket SET title = '显示器闪屏', resolution = '更换视频线解决' WHERE ticket_no = 'T-2026-1018-02';
UPDATE sf_ticket SET title = '年假余额不对', resolution = 'HR 已修正余额' WHERE ticket_no = 'T-2026-1025-03';
UPDATE sf_ticket SET title = '打印机脱机' WHERE ticket_no = 'T-2026-1101-04';
UPDATE sf_ticket SET title = '报销提交失败', resolution = '修复表单校验规则' WHERE ticket_no = 'T-2026-1105-05';
UPDATE sf_ticket SET title = '测试库权限申请' WHERE ticket_no = 'T-2026-1108-06';
UPDATE sf_ticket SET title = '会议室投屏无信号' WHERE ticket_no = 'T-2026-1110-07';
UPDATE sf_ticket SET title = '门禁打卡失败' WHERE ticket_no = 'T-2026-1112-08';
UPDATE sf_ticket SET title = '笔记本风扇异响' WHERE ticket_no = 'T-2026-1113-09';
UPDATE sf_ticket SET title = 'Jenkins 构建流水线失败', tags = 'ci,jenkins' WHERE ticket_no = 'T-2026-1114-10';
UPDATE sf_ticket SET title = '年假天数咨询', resolution = 'FAQ 已覆盖' WHERE ticket_no = 'T-2026-1114-11';
UPDATE sf_ticket SET title = '邮件附件被安全网关拦截' WHERE ticket_no = 'T-2026-1115-12';

-- 4) 会议室预订主题：英文 → 中文
UPDATE sf_room_booking SET title = '迭代评审' WHERE booking_no = 'M-2026-1020-01';
UPDATE sf_room_booking SET title = '一对一沟通' WHERE booking_no = 'M-2026-1028-02';
UPDATE sf_room_booking SET title = '周会同步' WHERE booking_no = 'M-2026-1105-03';
UPDATE sf_room_booking SET title = '跨部门对齐' WHERE booking_no = 'M-2026-1112-04';
UPDATE sf_room_booking SET title = '临时取消演示' WHERE booking_no = 'M-2026-1114-05';
UPDATE sf_room_booking SET title = '迭代计划' WHERE booking_no = 'M-2026-1118-06';
UPDATE sf_room_booking SET title = '招聘复盘' WHERE booking_no = 'M-2026-1120-07';
UPDATE sf_room_booking SET title = '已取消演示' WHERE booking_no = 'M-2026-1110-08';

-- 5) 资产名：英文 → 中文
UPDATE sf_asset SET name = 'Dell 24寸显示器', location = '工位 A12' WHERE sn = 'SN-MON-002';
UPDATE sf_asset SET name = '机械键盘', location = 'IT库房' WHERE sn = 'SN-KEY-001';
UPDATE sf_asset SET name = 'Type-C 扩展坞', location = '维修中' WHERE sn = 'SN-DOCK-01';
UPDATE sf_asset SET name = '旧台式机' WHERE sn = 'SN-OLD-001';

-- 6) 通知：英文 → 中文
UPDATE sf_notice SET title = '请假待审批 L-2026-1112-04', body = '等待主管审批' WHERE biz_type = 'leave' AND biz_id = 4 AND type = 'approval';
UPDATE sf_notice SET title = '报销已通过 E-2026-1111-03', body = '等待财务打款' WHERE biz_type = 'expense' AND biz_id = 3;
UPDATE sf_notice SET title = '工单 SLA 超时 T-2026-1113-09', body = '已自动升级优先级' WHERE type = 'sla_breach';
UPDATE sf_notice SET title = '工单已处理 T-2026-1105-05', body = '状态：已解决' WHERE biz_type = 'ticket' AND biz_id = 5;
UPDATE sf_notice SET title = '会议室爽约 M-2026-1028-02', body = '信用分 -1' WHERE biz_type = 'room' AND biz_id = 2;
UPDATE sf_notice SET title = '请假待人事终审 L-2026-1113-07', body = '主管已同意，等待 HR' WHERE biz_type = 'leave' AND biz_id = 7;
UPDATE sf_notice SET title = '资产已发放 SN-MON-002', body = '显示器已领用' WHERE type = 'ticket' AND biz_type = 'asset';
UPDATE sf_notice SET title = '新报销单 E-2026-1114-05', body = '金额 128.00 元' WHERE biz_type = 'expense' AND biz_id = 5;
UPDATE sf_notice SET title = '新工单 T-2026-1115-12', body = 'P1 邮件附件被拦截' WHERE biz_type = 'ticket' AND biz_id = 12;
UPDATE sf_notice SET title = '新报销单 E-2026-1113-04', body = '金额 553.00 元待付款' WHERE biz_type = 'expense' AND biz_id = 4;
UPDATE sf_notice SET title = '欢迎使用知流 · 内部智能服务台', body = '演示数据已刷新，可直接在对话里提需求' WHERE type = 'system' AND title IN ('welcome', 'demo data refreshed');
UPDATE sf_notice SET title = '报销已打款 E-2026-1106-02', body = '386.00 元已到账' WHERE biz_type = 'expense' AND biz_id = 2 AND type = 'approval';

SELECT 'reskin done' AS result;
