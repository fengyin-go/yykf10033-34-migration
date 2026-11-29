"""贷后检查领域服务：审核通过后联动报表逾期率更新。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService


class ReviewReportService(BaseModuleService):
    MODULE = "review_report"
    ENTITY = "检查单"
    OPERATION_TERM = "审核检查"
    LIST_FIELDS = ["关联合同", "检查类型", "检查结论", "风险变化", "检查日期", "检查人员", "整改要求", "备注说明"]
    REQUIRED_FIELDS = ["关联合同", "检查类型", "检查结论"]
    STATUS_ORDER = ["草稿", "待审核", "已审核", "已整改"]
    ACTION_RULES = {"审核检查": "已审核", "下发整改": "待审核", "确认整改": "已整改"}
    NEGATIVE_ACTIONS = []

    def run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        result = super().run_action(entry_id, action, values)
        entry, msg = result
        if entry is not None and action == "审核检查":
            from app.services.data_flow import run_flow_for_action
            run_flow_for_action(self.MODULE, entry_id, entry.get("status", ""))
        return result
