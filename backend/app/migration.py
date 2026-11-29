"""合同身份迁移：把历史还款记录里的两种旧合同引用归一成可核对的合同身份。

历史背景
--------
合同审核通过后自动生成的期次用 ``合同#<id>`` 关联合同，而人工还款登记允许
直接填写合同编号（如 ``CONT-0012``）。同一个合同因此可能同时出现两种引用，
旧清单、旧 CSV 和无法识别的文本也混在 ``关联合同`` 字段里。

迁移原则
--------
1. 只做“精确归一”，不对未知文本做模糊猜测；无法识别的引用保留原值并标记待核。
2. 迁移前已经确认的实收沿用原合同归属，合同编号更正/改名不会改动已入账收款。
3. 同一笔还款记录只生成一张收据（按来源还款 ID 幂等），迁移重复执行不会重复计数。
4. 未核实归属的款项 ``是否入账=False``，不计入任何合同的实收合计。
5. ``关联合同`` / ``原关联合同`` 保留旧字样，旧清单和旧 CSV 仍可按原值追查。

对外只暴露普通函数，全部接收当前 store，方便测试里 importlib.reload 后重新迁移。
"""
from __future__ import annotations

import datetime as _dt
import re
from typing import Any

IDENTITY_TABLE = "_contract_identity"
RECEIPT_TABLE = "_receipts"
HISTORY_TABLE = "_contract_ref_history"

ORIGINAL_REF_FIELD = "原关联合同"
MIGRATION_SOURCE_FIELD = "迁移来源"

IDENTITY_VALID = "有效"
IDENTITY_PENDING = "待核实"

RECEIPT_VERIFIED = "已核实"
RECEIPT_PENDING = "待核实"

REF_KIND_PERIOD = "期次编号"
REF_KIND_CONTRACT_NO = "合同编号"
REF_KIND_HISTORY = "历史合同编号"
REF_KIND_UNKNOWN = "未知文本"

_NUMBERED_REF = re.compile(r"^合同\s*#\s*(\d+)$")


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def _now() -> str:
    return _dt.datetime.now().replace(microsecond=0).isoformat(sep=" ")


def _text(value: Any) -> str:
    return str(value or "").strip()


def _norm(value: Any) -> str:
    return _text(value).casefold()


def as_float(value: Any) -> float:
    """把金额字段安全转成 float，兼容 '4280.0'、'4,280'、空值等历史写法。"""
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return 0.0


def _tables(store: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    return (
        store.rows(IDENTITY_TABLE),
        store.rows(RECEIPT_TABLE),
        store.rows(HISTORY_TABLE),
    )


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def _contracts(store: Any) -> dict[int, dict[str, Any]]:
    return {int(row["id"]): row for row in store.rows("contract") if row.get("id") is not None}


def _current_number(contract: dict[str, Any] | None) -> str:
    return _text((contract or {}).get("合同编号"))


def period_ref(contract_id: int | None) -> str:
    return f"合同#{contract_id}" if contract_id is not None else "—"


# ---------------------------------------------------------------------------
# 合同身份表
# ---------------------------------------------------------------------------
def _register_identity(
    store: Any,
    *,
    contract_id: int | None,
    reference: str,
    kind: str,
    source: str,
    status: str = IDENTITY_VALID,
    reason: str = "",
) -> dict[str, Any] | None:
    """登记一条引用。相同 (合同ID, 引用值) 只保留一条，重复执行不膨胀。"""
    reference = _text(reference)
    if not reference:
        return None
    identities, _, _ = _tables(store)
    for row in identities:
        if row.get("合同ID") == contract_id and _norm(row.get("引用值")) == _norm(reference):
            # 已知引用后来被核实或登记来源更明确时，允许状态收敛，但不改写合同归属。
            if status == IDENTITY_VALID and row.get("状态") != IDENTITY_VALID:
                row["状态"] = IDENTITY_VALID
                row["待核原因"] = ""
            return row
    row = {
        "id": _next_id(identities),
        "合同ID": contract_id,
        "引用值": reference,
        "引用类型": kind,
        "状态": status,
        "来源": source,
        "待核原因": reason,
        "创建时间": _now(),
    }
    identities.append(row)
    return row


def _clear_unknown_identity(store: Any, reference: str) -> None:
    """某段未知文本被人工核实成某个合同后，撤掉原来“待核”的占位引用。"""
    if not reference:
        return
    identities, _, _ = _tables(store)
    kept = [
        row for row in identities
        if not (
            row.get("合同ID") is None
            and row.get("状态") == IDENTITY_PENDING
            and _norm(row.get("引用值")) == _norm(reference)
        )
    ]
    identities[:] = kept


def _register_contract_identities(store: Any) -> dict[int, dict[str, Any]]:
    """把合同当前编号、期次编号 ``合同#<id>`` 以及历史编号都登记为有效引用。"""
    contracts = _contracts(store)
    _, _, histories = _tables(store)
    for contract_id, contract in contracts.items():
        number = _current_number(contract)
        if number:
            _register_identity(
                store,
                contract_id=contract_id,
                reference=number,
                kind=REF_KIND_CONTRACT_NO,
                source="合同档案",
            )
        _register_identity(
            store,
            contract_id=contract_id,
            reference=period_ref(contract_id),
            kind=REF_KIND_PERIOD,
            source="合同档案",
        )
    for history in histories:
        contract_id = history.get("合同ID")
        old_number = _text(history.get("旧合同编号"))
        if contract_id is None or not old_number:
            continue
        _register_identity(
            store,
            contract_id=int(contract_id),
            reference=old_number,
            kind=REF_KIND_HISTORY,
            source="合同编号变更",
        )
    return contracts


def _identity_index(store: Any) -> dict[str, int]:
    identities, _, _ = _tables(store)
    index: dict[str, int] = {}
    for row in identities:
        if row.get("状态") != IDENTITY_VALID or row.get("合同ID") is None:
            continue
        index.setdefault(_norm(row.get("引用值")), int(row["合同ID"]))
    return index


def resolve_contract_id(store: Any, reference: Any) -> int | None:
    """按精确规则把旧引用解析成合同 ID；解析不了返回 None（绝不猜）。"""
    text = _text(reference)
    if not text:
        return None
    contracts = _contracts(store)
    match = _NUMBERED_REF.match(text)
    if match:
        contract_id = int(match.group(1))
        return contract_id if contract_id in contracts else None
    index = _identity_index(store)
    return index.get(_norm(text))


def resolve_contract_id_for_verification(store: Any, reference: Any) -> int | None:
    """人工核实入口：允许在“未知文本”上明确指定一个合同编号后确认归属。

    与 ``resolve_contract_id`` 的区别只在于它会重新读一遍合同当前编号，
    保证合同编号刚被更正时人工核实也能用新编号；仍然只接受精确匹配。
    """
    text = _text(reference)
    if not text:
        return None
    for contract in _contracts(store).values():
        if _norm(contract.get("合同编号")) == _norm(text):
            return int(contract["id"])
    return resolve_contract_id(store, text)


def resolve_contract_ids_for_query(store: Any, reference: Any) -> set[int]:
    """旧清单查询用：一个旧编号能命中它曾对应的合同，改名后依然可查。"""
    contract_id = resolve_contract_id(store, reference)
    return {contract_id} if contract_id is not None else set()


def add_contract_number_history(store: Any, contract_id: int, old_number: str, new_number: str) -> None:
    _, _, histories = _tables(store)
    histories.append({
        "id": _next_id(histories),
        "合同ID": contract_id,
        "旧合同编号": old_number,
        "新合同编号": new_number,
        "变更时间": _now(),
    })


def rename_contract(store: Any, contract_id: int, new_number: str) -> tuple[dict[str, Any] | None, str]:
    """更正合同编号：登记历史别名后重新迁移，已入账收款与旧引用都保持不变。"""
    contract = store.find("contract", contract_id)
    if contract is None:
        return None, f"合同 {contract_id} 不存在或已归档"
    new_number = _text(new_number)
    if not new_number:
        return None, "合同编号不能为空"
    old_number = _current_number(contract)
    if old_number == new_number:
        run_migration(store)
        return contract, "合同编号未发生变化"
    for other in store.rows("contract"):
        if int(other.get("id", 0)) != contract_id and _norm(other.get("合同编号")) == _norm(new_number):
            return None, f"合同编号 {new_number} 已被其他合同使用"
    contract["合同编号"] = new_number
    add_contract_number_history(store, contract_id, old_number, new_number)
    # 旧编号作为历史别名登记，改名后仍能按旧编号回查期次与原收据。
    _register_identity(
        store,
        contract_id=contract_id,
        reference=old_number,
        kind=REF_KIND_HISTORY,
        source="合同编号变更",
    )
    _register_identity(
        store,
        contract_id=contract_id,
        reference=new_number,
        kind=REF_KIND_CONTRACT_NO,
        source="合同档案",
    )
    run_migration(store)
    return contract, f"合同编号已由 {old_number or '空'} 更正为 {new_number}，原收款归属保持不变"


# ---------------------------------------------------------------------------
# 收据台账
# ---------------------------------------------------------------------------
def _find_receipt(store: Any, repayment_id: int) -> dict[str, Any] | None:
    _, receipts, _ = _tables(store)
    for row in receipts:
        if int(row.get("来源还款ID", 0)) == repayment_id:
            return row
    return None


def _upsert_receipt(
    store: Any,
    *,
    repayment: dict[str, Any],
    contract_id: int | None,
    contract_number: str,
    original_reference: str,
    reason: str,
) -> dict[str, Any]:
    """按来源还款 ID 幂等生成收据；已核实收据的归属和金额永不被改写。"""
    _, receipts, _ = _tables(store)
    repayment_id = int(repayment["id"])
    amount = as_float(repayment.get("实还金额"))
    paid_date = _text(repayment.get("实还日期"))
    receipt_no = f"RCPT-{repayment_id:04d}"
    existing = _find_receipt(store, repayment_id)
    now = _now()

    if existing is not None:
        if existing.get("归属状态") == RECEIPT_VERIFIED and existing.get("合同ID") is not None:
            # 已确认的实收继续留在原合同：即使编号更正、引用再次迁移也不动金额与归属。
            current = _current_number(_contracts(store).get(int(existing["合同ID"])))
            if current:
                existing["合同编号"] = current
            existing["原关联合同"] = existing.get("原关联合同") or original_reference
            return existing
        # 之前待核的收据：只有精确解析出合同后才补记入账，绝不按旧文本猜测。
        if contract_id is not None:
            existing["合同ID"] = contract_id
            existing["合同编号"] = contract_number
            existing["金额"] = amount
            existing["收款日期"] = paid_date
            existing["归属状态"] = RECEIPT_VERIFIED
            existing["是否入账"] = True
            existing["待核原因"] = ""
            existing["核对时间"] = now
            existing["原关联合同"] = existing.get("原关联合同") or original_reference
        return existing

    receipt = {
        "id": _next_id(receipts),
        "收据号": receipt_no,
        "来源还款ID": repayment_id,
        "合同ID": contract_id,
        "合同编号": contract_number,
        "金额": amount,
        "收款日期": paid_date,
        "归属状态": RECEIPT_VERIFIED if contract_id is not None else RECEIPT_PENDING,
        "是否入账": contract_id is not None,
        "原关联合同": original_reference,
        "待核原因": reason,
        "核对时间": now if contract_id is not None else "",
        "创建时间": now,
    }
    receipts.append(receipt)
    return receipt


def verify_receipt(store: Any, contract_id: int, receipt_id: int) -> tuple[dict[str, Any] | None, str]:
    """合同详情里核对一笔收款：只允许核对已归属本合同的收据。"""
    contract = store.find("contract", contract_id)
    if contract is None:
        return None, f"合同 {contract_id} 不存在或已归档"
    _, receipts, _ = _tables(store)
    receipt = next((row for row in receipts if int(row.get("id", 0)) == receipt_id), None)
    if receipt is None:
        return None, f"收据 {receipt_id} 不存在"
    if receipt.get("合同ID") is None or int(receipt["合同ID"]) != contract_id:
        return None, "该收据尚未核实归属本合同，不能计入实收"
    if receipt.get("归属状态") != RECEIPT_VERIFIED:
        return None, "该收据待核实，不能自动计入实收"
    receipt["是否入账"] = True
    receipt["核对时间"] = _now()
    receipt["待核原因"] = ""
    return receipt, f"收款 {receipt.get('收据号')} 已核对，计入合同实收"


# ---------------------------------------------------------------------------
# 迁移主流程
# ---------------------------------------------------------------------------
def run_migration(store: Any) -> dict[str, Any]:
    """扫描合同与还款记录，生成/更新合同身份和收据台账。幂等。"""
    _tables(store)  # 确保三张内部表存在
    contracts = _register_contract_identities(store)
    identities, receipts, _ = _tables(store)

    resolved_refs = 0
    pending_refs = 0
    for repayment in store.rows("repayment"):
        raw_reference = repayment.get(ORIGINAL_REF_FIELD) or repayment.get("关联合同")
        original_reference = _text(raw_reference)
        contract_id = resolve_contract_id(store, original_reference)
        if contract_id is None:
            # 未知关联合同一律保留原值并挂账待核，绝不静默丢弃、也绝不猜成某个合同。
            _register_identity(
                store,
                contract_id=None,
                reference=original_reference or f"还款#{repayment.get('id')}",
                kind=REF_KIND_UNKNOWN,
                source=_text(repayment.get(MIGRATION_SOURCE_FIELD)) or "还款记录",
                status=IDENTITY_PENDING,
                reason=_pending_reason(original_reference),
            )
            repayment[ORIGINAL_REF_FIELD] = original_reference
            repayment["合同ID"] = None
            repayment["合同编号"] = "—"
            repayment["标准关联"] = "—"
            repayment["归属状态"] = RECEIPT_PENDING
            # 已人工填写的原因优先保留，避免迁移覆盖人工核实结论。
            repayment["待核原因"] = repayment.get("待核原因") or _pending_reason(original_reference)
            pending_refs += 1
        else:
            contract_number = _current_number(contracts.get(contract_id))
            repayment[ORIGINAL_REF_FIELD] = original_reference
            repayment["合同ID"] = contract_id
            repayment["合同编号"] = contract_number
            repayment["标准关联"] = period_ref(contract_id)
            repayment["归属状态"] = RECEIPT_VERIFIED
            repayment["待核原因"] = ""
            resolved_refs += 1

        amount = as_float(repayment.get("实还金额"))
        paid_date = _text(repayment.get("实还日期"))
        posted = amount > 0 and paid_date not in ("", "—", "-")
        if posted:
            reason = "" if contract_id is not None else _pending_reason(original_reference)
            receipt = _upsert_receipt(
                store,
                repayment=repayment,
                contract_id=contract_id,
                contract_number=_current_number(contracts.get(contract_id)),
                original_reference=original_reference,
                reason=reason,
            )
            repayment["原收据"] = receipt.get("收据号", "")
        else:
            repayment.setdefault("原收据", "—")

    # 待核引用也回写收据原因，保证还款列表与合同详情看到同一套说法。
    pending_receipts = [row for row in receipts if row.get("归属状态") == RECEIPT_PENDING]
    booked_receipts = [row for row in receipts if row.get("是否入账")]
    return {
        "合同身份": len([row for row in identities if row.get("状态") == IDENTITY_VALID]),
        "待核引用": len([row for row in identities if row.get("状态") == IDENTITY_PENDING]),
        "已核实还款": resolved_refs,
        "待核实还款": pending_refs,
        "收据数": len(receipts),
        "已入账收据": len(booked_receipts),
        "待核收据": len(pending_receipts),
        "已入账金额": round(sum(as_float(row.get("金额")) for row in booked_receipts), 2),
        "待核原因": [
            {
                "收据号": row.get("收据号"),
                "原关联合同": row.get("原关联合同"),
                "待核原因": row.get("待核原因"),
            }
            for row in pending_receipts
        ],
    }


def _pending_reason(reference: str) -> str:
    if not reference:
        return "关联合同为空，无法确定归属"
    return f"无法识别关联合同「{reference}」，需人工核实归属"


# ---------------------------------------------------------------------------
# 查询辅助
# ---------------------------------------------------------------------------
def contract_detail(store: Any, contract_id: int) -> dict[str, Any] | None:
    contract = store.find("contract", contract_id)
    if contract is None:
        return None
    run_migration(store)
    _, receipts, _ = _tables(store)
    contract_receipts = [row for row in receipts if row.get("合同ID") == contract_id]
    booked = [row for row in contract_receipts if row.get("是否入账")]
    installments = [row for row in store.rows("repayment") if row.get("合同ID") == contract_id]
    identities = [
        row for row in store.rows(IDENTITY_TABLE)
        if row.get("合同ID") == contract_id
    ]
    # 本合同的待核收据：已挂账但还没精确归到任何合同的收款，按原关联合同文本
    # 与合同别名判断是否与本合同相关，供财务在该合同详情里继续跟进。
    contract_aliases = {_norm(row.get("引用值")) for row in identities}
    pending_for_contract = [
        row for row in store.rows(RECEIPT_TABLE)
        if row.get("归属状态") == RECEIPT_PENDING
        and (
            (row.get("合同ID") is not None and row.get("合同ID") == contract_id)
            or _norm(row.get("原关联合同")) in contract_aliases
        )
    ]
    return {
        "contract": contract,
        "contract_id": contract_id,
        "contract_number": _current_number(contract),
        "identities": identities,
        "receipts": contract_receipts,
        "installments": installments,
        "booked_amount": round(sum(as_float(row.get("金额")) for row in booked), 2),
        "booked_receipt_count": len(booked),
        "pending_receipts": pending_for_contract,
        "pending_receipt_count": len(pending_for_contract),
        # 全库待核收据数，方便在合同详情里看到“还有多少笔旧账未核实”。
        "global_pending_receipt_count": sum(
            1 for row in store.rows(RECEIPT_TABLE) if row.get("归属状态") == RECEIPT_PENDING
        ),
        "number_history": [
            row for row in store.rows(HISTORY_TABLE) if row.get("合同ID") == contract_id
        ],
    }


def migration_summary(store: Any) -> dict[str, Any]:
    summary = run_migration(store)
    summary["合同身份明细"] = list(store.rows(IDENTITY_TABLE))
    summary["收据明细"] = list(store.rows(RECEIPT_TABLE))
    return summary
