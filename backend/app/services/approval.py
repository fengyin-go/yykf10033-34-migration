"""审批流程领域服务：审批通过后自动触发合同签订和抵押物关联。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService


class ApprovalService(BaseModuleService):
    MODULE = "approval"
    ENTITY = "审批单"
    OPERATION_TERM = "审批通过"
    LIST_FIELDS = ["关联申请", "审批节点", "审批人员", "审批意见", "审批时间", "审批结果", "下一节点", "备注说明"]
    REQUIRED_FIELDS = ["关联申请", "审批节点", "审批人员"]
    STATUS_ORDER = ["草稿", "审批中", "已通过", "已拒绝"]
    ACTION_RULES = {"审批通过": "已通过", "审批拒绝": "已拒绝", "退回补充": "审批中"}
    NEGATIVE_ACTIONS = []

    def run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        result = super().run_action(entry_id, action, values)
        entry, msg = result
        if entry is not None and action == "审批通过":
            from app.services.data_flow import run_flow_for_action
            run_flow_for_action(self.MODULE, entry_id, entry.get("status", ""))
        return result
