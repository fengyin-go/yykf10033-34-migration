"""贷款申请领域服务：支持受理申请后自动触发风险评估创建。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService


class ApplicationService(BaseModuleService):
    MODULE = "application"
    ENTITY = "申请单"
    OPERATION_TERM = "受理申请"
    LIST_FIELDS = ["申请人", "身份证号", "贷款金额", "贷款期限", "贷款用途", "申请渠道", "申请日期", "备注说明"]
    REQUIRED_FIELDS = ["申请人", "身份证号", "贷款金额"]
    STATUS_ORDER = ["草稿", "待受理", "受理中", "已结清"]
    ACTION_RULES = {"受理申请": "受理中", "退回补充": "草稿", "标记结清": "已结清"}
    NEGATIVE_ACTIONS = []

    def run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        result = super().run_action(entry_id, action, values)
        entry, msg = result
        if entry is not None and action == "受理申请":
            from app.services.data_flow import run_flow_for_action
            run_flow_for_action(self.MODULE, entry_id, entry.get("status", ""))
        return result
