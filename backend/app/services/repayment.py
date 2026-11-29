"""还款记录领域服务：迁移旧合同引用、核实收款归属，并在逾期时联动催收。

还款记录是历史数据最杂的一张表：
- ``关联合同`` 可能是自动生成的 ``合同#<id>``，也可能是经办手填的合同编号；
- 旧 CSV 里还可能有完全无法识别的自由文本。

本服务把三种情况都交给 ``app.migration`` 统一迁移成合同身份与收据台账，
列表、筛选、核实动作都基于合同身份，而不是再去猜文本。
"""
from __future__ import annotations

from typing import Any

from app.migration import (
    ORIGINAL_REF_FIELD,
    RECEIPT_PENDING,
    RECEIPT_VERIFIED,
    as_float,
    _norm,
    period_ref,
    resolve_contract_id,
    resolve_contract_id_for_verification,
    run_migration,
)
from app.services.base import BaseModuleService

# 列表/导出里多带出迁移结果，旧清单仍能看到原始引用和原收据。
LIST_FIELDS = [
    "关联合同",
    ORIGINAL_REF_FIELD,
    "合同编号",
    "合同ID",
    "标准关联",
    "归属状态",
    "应还日期",
    "应还金额",
    "实还日期",
    "实还金额",
    "还款方式",
    "逾期天数",
    "待核原因",
    "原收据",
    "备注说明",
]

# 旧清单筛选允许命中的字段：既可以按原始字样查，也可以按合同身份查。
_REFERENCE_FILTER_FIELDS = {"关联合同", ORIGINAL_REF_FIELD, "合同编号", "标准关联"}
_TEXT_FIELDS = {"归属状态", "应还日期", "应还金额", "实还日期", "实还金额", "还款方式", "逾期天数", "待核原因", "原收据", "备注说明"}


class RepaymentService(BaseModuleService):
    MODULE = "repayment"
    ENTITY = "还款记录"
    OPERATION_TERM = "核对逾期"
    LIST_FIELDS = LIST_FIELDS
    REQUIRED_FIELDS = ["关联合同", "应还日期", "应还金额"]
    STATUS_ORDER = ["草稿", "已核对", "逾期中", "已结清"]
    ACTION_RULES = {"核对逾期": "已核对", "发起催收": "已核对", "标记结清": "已结清"}
    # “核实归属”不改变还款状态，只更新合同身份和收据台账，由 run_action 单独处理。
    NEGATIVE_ACTIONS = []

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def _migrated(self) -> None:
        run_migration(_store())

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        # 单条详情同样先迁移，刷新后直接打开某条待办也能看到最新的合同身份和待核原因。
        self._migrated()
        return super().get_entry(entry_id)

    def list_entries(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        self._migrated()
        rows = list(_store().rows(self.MODULE))
        for field, expected in (filters or {}).items():
            expected = (expected or "").strip()
            if not expected:
                continue
            if field in _REFERENCE_FILTER_FIELDS:
                rows = [row for row in rows if _matches_reference(row, expected)]
            elif field in _TEXT_FIELDS:
                rows = [
                    row for row in rows
                    if expected.casefold() in str(row.get(field, "")).casefold()
                ]
        if keyword:
            needle = keyword.strip().casefold()
            if needle:
                rows = [row for row in rows if _matches_keyword(row, needle)]
        if status:
            rows = [row for row in rows if row.get("status") == status]
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total

    # ------------------------------------------------------------------
    # 登记 / 旧记录导入
    # ------------------------------------------------------------------
    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super().create_entry(values)
        if entry is None:
            return entry, missing
        # 人工登记/旧 CSV 导入先按原始文本落库，再交给迁移统一判定归属。
        reference = str(entry.get("关联合同") or "").strip()
        entry["关联合同"] = reference
        entry["迁移来源"] = str(values.get("迁移来源") or "旧记录导入")
        entry["归属方式"] = "自动迁移"
        self._migrated()
        return entry, missing

    # ------------------------------------------------------------------
    # 动作
    # ------------------------------------------------------------------
    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        self._migrated()
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"还款记录 {entry_id} 不存在或已归档"
        values = values or {}
        if action == "核实归属":
            # 列表动作不区分“成功入账 / 仍待核”，都把最新结果回写在待办上。
            entry, message, _ok = self._verify_ownership(entry, values)
            return entry, message
        if action == "核对逾期":
            # 如果逾期天数>0，状态变为"逾期中"，否则"已核对"
            overdue_days = entry.get("逾期天数", "0")
            try:
                days = int(overdue_days)
            except (TypeError, ValueError):
                days = 0
            if days > 0:
                entry["status"] = "逾期中"
                entry["pending"] = False
                entry["abnormal"] = True
                from app.services.data_flow import run_flow_for_action
                run_flow_for_action(self.MODULE, entry_id, "逾期中")
                return entry, "还款记录标记为逾期中"
            entry["status"] = "已核对"
            entry["pending"] = False
            entry["abnormal"] = False
            return entry, "还款记录已核对"
        result = super().run_action(entry_id, action, values)
        return result

    def run_action_with_status(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[bool, dict[str, Any] | None, str]:
        # “核实归属”被受理但未匹配到合同身份时，动作本身不算成功（不能自动入账），
        # 但待核原因要回写到这条待办上，所以把 entry 一并返回。
        if action == "核实归属":
            self._migrated()
            entry = self.get_entry(entry_id)
            if entry is None:
                return False, None, f"还款记录 {entry_id} 不存在或已归档"
            entry, message, ok = self._verify_ownership(entry, values or {})
            return ok, entry, message
        return super().run_action_with_status(entry_id, action, values)

    def _verify_ownership(
        self, entry: dict[str, Any], values: dict[str, Any]
    ) -> tuple[dict[str, Any], str, bool]:
        """核实一笔还款的合同归属。

        只有精确匹配到已知合同身份（合同#编号 / 当前或历史合同编号）才入账；
        未知文本不会被猜测成任何合同，保持待核并回写原因。
        返回 (待办记录, 提示语, 是否成功入账)。
        """
        reference = (
            str(values.get("合同编号") or "").strip()
            or str(values.get("关联合同") or "").strip()
            or str(entry.get(ORIGINAL_REF_FIELD) or entry.get("关联合同") or "").strip()
        )
        if entry.get("合同ID") is not None and entry.get("归属状态") == RECEIPT_VERIFIED:
            note = f"该笔还款已归属合同 {entry.get('合同编号')}，无需重复核实"
            if reference and _norm(reference) != _norm(str(entry.get("合同编号") or "")) \
                    and _norm(reference) != _norm(str(entry.get(ORIGINAL_REF_FIELD) or "")) \
                    and _norm(reference) != _norm(period_ref(entry.get("合同ID"))):
                note += "；为避免改变已确认收款，未按新填编号改归属"
            return entry, note, True

        target_id = resolve_contract_id_for_verification(_store(), reference)
        if target_id is None:
            reason = (
                f"无法识别关联合同「{reference}」，未匹配到任何合同身份，"
                "已保留原值并继续挂账待核，不能自动入账"
            )
            entry["合同ID"] = None
            entry["合同编号"] = "—"
            entry["标准关联"] = "—"
            entry["归属状态"] = RECEIPT_PENDING
            entry["待核原因"] = reason
            entry["最近核实"] = _now_text()
            _sync_pending_receipt(entry, reason)
            return entry, reason, False

        contract = _store().find("contract", target_id)
        entry["合同ID"] = target_id
        entry["合同编号"] = str((contract or {}).get("合同编号") or "")
        entry["标准关联"] = period_ref(target_id)
        entry["归属状态"] = RECEIPT_VERIFIED
        entry["待核原因"] = ""
        entry["归属方式"] = "人工核实"
        entry["最近核实"] = _now_text()
        # 人工确认后的旧文本成为该合同的有效别名，旧清单按原值仍能追到。
        from app.migration import (
            REF_KIND_UNKNOWN,
            _clear_unknown_identity,
            _register_identity,
        )

        original = str(entry.get(ORIGINAL_REF_FIELD) or "").strip()
        if original:
            _clear_unknown_identity(_store(), original)
            _register_identity(
                _store(),
                contract_id=target_id,
                reference=original,
                kind=REF_KIND_UNKNOWN,
                source="人工核实",
            )
        self._refresh_receipt(entry, target_id, contract)
        return (
            entry,
            f"已核实归属合同 {entry['合同编号']}（{entry['标准关联']}），收款计入该合同实收",
            True,
        )

    def _refresh_receipt(
        self, entry: dict[str, Any], contract_id: int, contract: dict[str, Any] | None
    ) -> None:
        """人工核实后同步收据；同一来源还款只保留一张收据。"""
        from app.migration import _find_receipt  # 收据定位与迁移保持同一口径

        amount = as_float(entry.get("实还金额"))
        paid_date = str(entry.get("实还日期") or "").strip()
        if amount <= 0 or paid_date in ("", "—", "-"):
            return
        receipt = _find_receipt(_store(), int(entry["id"]))
        if receipt is None:
            return
        receipt["合同ID"] = contract_id
        receipt["合同编号"] = str((contract or {}).get("合同编号") or "")
        receipt["归属状态"] = RECEIPT_VERIFIED
        receipt["是否入账"] = True
        receipt["待核原因"] = ""
        receipt["核对时间"] = _now_text()
        entry["原收据"] = receipt.get("收据号", "")


def _now_text() -> str:
    import datetime as _dt

    return _dt.datetime.now().replace(microsecond=0).isoformat(sep=" ")


def _sync_pending_receipt(entry: dict[str, Any], reason: str) -> None:
    """核实失败时把原因回写到待核收据，金额与入账状态保持不动。"""
    from app.migration import _find_receipt

    receipt = _find_receipt(_store(), int(entry["id"]))
    if receipt is None:
        return
    receipt["待核原因"] = reason
    receipt["归属状态"] = RECEIPT_PENDING
    receipt["是否入账"] = False
    entry["原收据"] = receipt.get("收据号", "")


def _matches_reference(row: dict[str, Any], expected: str) -> bool:
    needle = expected.casefold()
    for field in ("关联合同", ORIGINAL_REF_FIELD, "合同编号", "标准关联"):
        if needle in str(row.get(field, "")).casefold():
            return True
    # 用旧编号查询时，先解析成合同身份，再按身份命中该合同的期次与原收据。
    contract_id = resolve_contract_id(_store(), expected)
    return contract_id is not None and row.get("合同ID") == contract_id


def _matches_keyword(row: dict[str, Any], needle: str) -> bool:
    if any(needle in str(row.get(field, "")).casefold() for field in ("关联合同", ORIGINAL_REF_FIELD, "合同编号", "标准关联", "备注说明")):
        return True
    contract_id = resolve_contract_id(_store(), needle)
    return contract_id is not None and row.get("合同ID") == contract_id


# 延迟导入，避免与 store 的模块级单例循环依赖。
def _store():
    import app.store as _sm

    return _sm.store
