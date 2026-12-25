# 功能：Agent 工具调用评测用例种子（Tool Call Accuracy）
# 数据流向：本脚本 → eval_agent_cases 表（幂等，重复跑只补缺）
# 数据形状：{question, expected_tool, expected_args} —— args 为子集匹配（逐键全等）
# 用法：python scripts/seed_eval_agent_cases.py
# 规模：16 工具 × 清晰用例（删掉多轮/模糊，只留意图明确的）
import os
import sys

# 与 main.py 同款：先加载 .env（DB 密码/API key），再 import app
from dotenv import load_dotenv
load_dotenv()

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.quality.eval import seed_agent_cases  # noqa: E402

CASES = [
    # ========== query_leave_balance 查请假余额（6条） ==========
    {"question": "我的年假还剩几天", "expected_tool": "query_leave_balance", "expected_args": {}},
    {"question": "查一下我的请假余额", "expected_tool": "query_leave_balance", "expected_args": {}},
    {"question": "我还剩几天假", "expected_tool": "query_leave_balance", "expected_args": {}},
    {"question": "年假有多少", "expected_tool": "query_leave_balance", "expected_args": {}},
    {"question": "我的病假余额", "expected_tool": "query_leave_balance", "expected_args": {}},
    {"question": "查一下我还有多少调休", "expected_tool": "query_leave_balance", "expected_args": {}},

    # ========== query_reimbursement 查报销（5条） ==========
    {"question": "帮我查一下最近的报销单到哪一步了", "expected_tool": "query_reimbursement", "expected_args": {}},
    {"question": "我的报销审批进度", "expected_tool": "query_reimbursement", "expected_args": {}},
    {"question": "报销到哪了", "expected_tool": "query_reimbursement", "expected_args": {}},
    {"question": "查我的报销", "expected_tool": "query_reimbursement", "expected_args": {}},
    {"question": "报销单状态", "expected_tool": "query_reimbursement", "expected_args": {}},

    # ========== create_ticket 建工单（5条） ==========
    {"question": "帮我建个工单，打印机一直脱机", "expected_tool": "create_ticket", "expected_args": {}},
    {"question": "我要报修", "expected_tool": "create_ticket", "expected_args": {}},
    {"question": "提一个IT故障单", "expected_tool": "create_ticket", "expected_args": {}},
    {"question": "电脑蓝屏了，帮我报修", "expected_tool": "create_ticket", "expected_args": {}},
    {"question": "网络不通，提工单", "expected_tool": "create_ticket", "expected_args": {}},

    # ========== book_meeting_room 订会议室（5条） ==========
    {"question": "明天下午两点订一间会议室", "expected_tool": "book_meeting_room", "expected_args": {}},
    {"question": "帮我订会议室", "expected_tool": "book_meeting_room", "expected_args": {}},
    {"question": "预约一下会议室", "expected_tool": "book_meeting_room", "expected_args": {}},
    {"question": "我要订明天的会议室", "expected_tool": "book_meeting_room", "expected_args": {}},
    {"question": "预订会议室", "expected_tool": "book_meeting_room", "expected_args": {}},

    # ========== query_meeting_room 查会议室（5条） ==========
    {"question": "明天下午有哪些会议室空着", "expected_tool": "query_meeting_room", "expected_args": {}},
    {"question": "查一下会议室占用情况", "expected_tool": "query_meeting_room", "expected_args": {}},
    {"question": "301会议室明天能用吗", "expected_tool": "query_meeting_room", "expected_args": {}},
    {"question": "会议室有空的吗", "expected_tool": "query_meeting_room", "expected_args": {}},
    {"question": "查一下明天的会议室", "expected_tool": "query_meeting_room", "expected_args": {}},

    # ========== cancel_meeting_room 取消会议室（5条） ==========
    {"question": "帮我把明天的会议室取消掉", "expected_tool": "cancel_meeting_room", "expected_args": {}},
    {"question": "取消会议室预订", "expected_tool": "cancel_meeting_room", "expected_args": {}},
    {"question": "帮我退订会议室", "expected_tool": "cancel_meeting_room", "expected_args": {}},
    {"question": "取消会议室", "expected_tool": "cancel_meeting_room", "expected_args": {}},
    {"question": "退掉会议室", "expected_tool": "cancel_meeting_room", "expected_args": {}},

    # ========== query_ticket_status 查工单状态（5条） ==========
    {"question": "工单 T-2026-1115-12 现在什么状态", "expected_tool": "query_ticket_status", "expected_args": {}},
    {"question": "查一下我的工单进度", "expected_tool": "query_ticket_status", "expected_args": {}},
    {"question": "报修单处理到哪了", "expected_tool": "query_ticket_status", "expected_args": {}},
    {"question": "我上周提的工单怎么样了", "expected_tool": "query_ticket_status", "expected_args": {}},
    {"question": "查工单状态", "expected_tool": "query_ticket_status", "expected_args": {}},

    # ========== query_asset 查资产（5条） ==========
    {"question": "查一下在库的笔记本电脑有哪些", "expected_tool": "query_asset", "expected_args": {}},
    {"question": "我领的设备有哪些", "expected_tool": "query_asset", "expected_args": {}},
    {"question": "查一下资产列表", "expected_tool": "query_asset", "expected_args": {}},
    {"question": "在库设备有哪些", "expected_tool": "query_asset", "expected_args": {}},
    {"question": "查资产台账", "expected_tool": "query_asset", "expected_args": {}},

    # ========== apply_asset 申请领用资产（5条） ==========
    {"question": "帮我申请领一台显示器", "expected_tool": "apply_asset", "expected_args": {}},
    {"question": "我要申领一台笔记本", "expected_tool": "apply_asset", "expected_args": {}},
    {"question": "申请一台新设备", "expected_tool": "apply_asset", "expected_args": {}},
    {"question": "领用一台电脑", "expected_tool": "apply_asset", "expected_args": {}},
    {"question": "帮我领个显示器", "expected_tool": "apply_asset", "expected_args": {}},

    # ========== query_notice 查通知（5条） ==========
    {"question": "我有哪些未读通知", "expected_tool": "query_notice", "expected_args": {}},
    {"question": "查一下最新通知", "expected_tool": "query_notice", "expected_args": {}},
    {"question": "公司有什么公告", "expected_tool": "query_notice", "expected_args": {}},
    {"question": "有什么新消息", "expected_tool": "query_notice", "expected_args": {}},
    {"question": "查通知", "expected_tool": "query_notice", "expected_args": {}},

    # ========== search_kb 查知识库（5条） ==========
    {"question": "知识库里关于VPN的使用规范是什么", "expected_tool": "search_kb", "expected_args": {}},
    {"question": "年假制度是怎样的", "expected_tool": "search_kb", "expected_args": {}},
    {"question": "报销标准是多少", "expected_tool": "search_kb", "expected_args": {}},
    {"question": "VPN怎么配置", "expected_tool": "search_kb", "expected_args": {}},
    {"question": "公司考勤制度", "expected_tool": "search_kb", "expected_args": {}},

    # ========== query_approval_status 查审批（6条） ==========
    {"question": "我待审批的单子有哪些", "expected_tool": "query_approval_status", "expected_args": {}},
    {"question": "查一下我的审批进度", "expected_tool": "query_approval_status", "expected_args": {}},
    {"question": "有什么单子需要我批", "expected_tool": "query_approval_status", "expected_args": {}},
    {"question": "待办审批", "expected_tool": "query_approval_status", "expected_args": {}},
    {"question": "查审批待办", "expected_tool": "query_approval_status", "expected_args": {}},
    {"question": "我有什么要审批的", "expected_tool": "query_approval_status", "expected_args": {}},

    # ========== team_stats 团队统计（5条） ==========
    {"question": "团队近7天工单量和SLA达成率怎么样", "expected_tool": "team_stats", "expected_args": {}},
    {"question": "本月团队绩效如何", "expected_tool": "team_stats", "expected_args": {}},
    {"question": "工单处理效率怎么样", "expected_tool": "team_stats", "expected_args": {}},
    {"question": "团队工作量统计", "expected_tool": "team_stats", "expected_args": {}},
    {"question": "查团队概况", "expected_tool": "team_stats", "expected_args": {}},

    # ========== create_leave_request 创建请假（5条） ==========
    {"question": "帮我请三天年假", "expected_tool": "create_leave_request", "expected_args": {}},
    {"question": "我要请假", "expected_tool": "create_leave_request", "expected_args": {}},
    {"question": "申请明天病假", "expected_tool": "create_leave_request", "expected_args": {}},
    {"question": "帮我提个休假申请", "expected_tool": "create_leave_request", "expected_args": {}},
    {"question": "请两天事假", "expected_tool": "create_leave_request", "expected_args": {}},

    # ========== submit_reimbursement 提交报销（5条） ==========
    {"question": "帮我报销上个月的差旅费", "expected_tool": "submit_reimbursement", "expected_args": {}},
    {"question": "提交一笔报销", "expected_tool": "submit_reimbursement", "expected_args": {}},
    {"question": "报销打车费", "expected_tool": "submit_reimbursement", "expected_args": {}},
    {"question": "帮我报一笔费用", "expected_tool": "submit_reimbursement", "expected_args": {}},
    {"question": "提报销", "expected_tool": "submit_reimbursement", "expected_args": {}},

    # ========== query_device_status 查设备状态（5条） ==========
    {"question": "查一下我的电脑保修期", "expected_tool": "query_device_status", "expected_args": {}},
    {"question": "设备维修进度", "expected_tool": "query_device_status", "expected_args": {}},
    {"question": "我的显示器到货了吗", "expected_tool": "query_device_status", "expected_args": {}},
    {"question": "查设备状态", "expected_tool": "query_device_status", "expected_args": {}},
    {"question": "我的电脑什么时候修好", "expected_tool": "query_device_status", "expected_args": {}},
]


def main() -> int:
    n = seed_agent_cases(CASES)
    print(f"seeded {n} new agent cases (total target {len(CASES)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
