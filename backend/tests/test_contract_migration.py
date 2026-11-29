"""合同身份迁移与收款核实测试。

覆盖场景：
- 两种已知旧引用（``合同#12`` / ``CONT-0012``）迁移成同一合同身份；
- 一条无法识别的文本保留原值并挂账待核，不静默丢弃、不猜测；
- 合同编号更正后，迁移前已确认的实收仍归属原合同，且只计一次；
- 迁移幂等（重复执行不会重复生成收据/重复计数）；
- 旧清单按两种旧编号仍能回查到正确期次与原收据；
- 未知文本在还款列表核实仍不能自动入账，原因回写待办与收据；
- 收据核对使用实际合同身份。
"""
from __future__ import annotations

import importlib
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import app.seed as seed_mod
import app.store as store_mod


def _reload_store():
    importlib.reload(seed_mod)
    importlib.reload(store_mod)
    from app.store import store

    return store


def _run_tests():
    results = {"pass": 0, "fail": 0, "errors": []}

    def check(condition, msg):
        if condition:
            results["pass"] += 1
        else:
            results["fail"] += 1
            results["errors"].append(msg)
            print(f"  FAIL: {msg}")

    from app.migration import (
        contract_detail,
        rename_contract,
        run_migration,
        verify_receipt,
    )
    from app.services import service_for

    # ---------- 1. 两种已知引用归一 + 未知文本挂账 ----------
    print("=== Test 1: 两种已知旧引用迁移为同一合同身份 ===")
    store = _reload_store()
    summary = run_migration(store)
    check(summary["待核实还款"] == 1, f"Test1: 只有1条待核实 (got {summary['待核实还款']})")

    detail = contract_detail(store, 12)
    reps = {row["id"]: row for row in store.rows("repayment")}
    check(reps[9]["合同ID"] == 12, "Test1: 合同#12 应解析为合同12")
    check(reps[10]["合同ID"] == 12, "Test1: CONT-0012 应解析为合同12")
    check(reps[10]["合同编号"] == "CONT-0012", "Test1: 合同编号回写应保持原值")
    check(reps[9]["原关联合同"] == "合同#12", "Test1: 原关联合同应保留旧字样")
    check(reps[10]["原关联合同"] == "CONT-0012", "Test1: 原关联合同应保留旧编号")
    check(reps[11]["合同ID"] == 12, "Test1: 下一期也归到合同12")
    check(reps[12]["合同ID"] is None, "Test1: 未知文本不得被猜测归属")
    check(reps[12]["归属状态"] == "待核实", "Test1: 未知文本应待核实")
    check("无法识别关联合同" in reps[12]["待核原因"], "Test1: 待核原因应说明无法识别")

    # 未知文本的收据未入账，不计入任何合同实收
    pending_receipt = next(
        row for row in store.rows("_receipts") if row["来源还款ID"] == 12
    )
    check(pending_receipt["是否入账"] is False, "Test1: 待核收据不得入账")
    check(detail["booked_amount"] == 20800.0, f"Test1: 合同12实收应为两笔已确认 (got {detail['booked_amount']})")

    # ---------- 2. 重复迁移幂等 ----------
    print("=== Test 2: 迁移幂等 ===")
    receipts_before = len(store.rows("_receipts"))
    ids_before = len(store.rows("_contract_identity"))
    run_migration(store)
    run_migration(store)
    check(len(store.rows("_receipts")) == receipts_before, "Test2: 重复迁移不应新增收据")
    check(len(store.rows("_contract_identity")) == ids_before, "Test2: 重复迁移不应新增合同身份")
    check(
        contract_detail(store, 12)["booked_amount"] == 20800.0,
        "Test2: 重复迁移实收不得重复计数",
    )

    # ---------- 3. 编号更正后原收款不变、旧编号仍可回查 ----------
    print("=== Test 3: 合同编号更正 ===")
    store = _reload_store()
    run_migration(store)
    detail_before = contract_detail(store, 12)
    contract, message = rename_contract(store, 12, "CONT-LOAN-012")
    check(contract is not None, f"Test3: 更正应成功 (msg={message})")
    check(contract["合同编号"] == "CONT-LOAN-012", "Test3: 合同编号应更新")

    detail_after = contract_detail(store, 12)
    check(detail_after["booked_amount"] == detail_before["booked_amount"], "Test3: 更正后实收金额不变")
    check(
        detail_after["booked_receipt_count"] == 2,
        f"Test3: 更正后仍应只有两笔已入账 (got {detail_after['booked_receipt_count']})",
    )
    check(
        all(r["合同ID"] == 12 for r in detail_after["receipts"]),
        "Test3: 原收据归属不变",
    )
    # 原收据内容未改
    by_no = {r["收据号"]: r for r in detail_after["receipts"]}
    check(by_no["RCPT-0009"]["原关联合同"] == "合同#12", "Test3: 原收据保留旧引用")
    check(by_no["RCPT-0010"]["原关联合同"] == "CONT-0012", "Test3: 原收据保留旧编号")

    # 两种旧编号仍回查到同一批期次与原收据
    svc = service_for("repayment")
    for query in ("合同#12", "CONT-0012", "CONT-LOAN-012"):
        items, total = svc.list_entries(filters={"关联合同": query})
        check(total == 3, f"Test3: 按 {query} 应查到合同12的3期 (got {total})")
        receipt_nos = {item.get("原收据") for item in items if item.get("原收据") not in (None, "—")}
        check(
            {"RCPT-0009", "RCPT-0010"}.issubset(receipt_nos),
            f"Test3: 按 {query} 应回查到原收据 (got {receipt_nos})",
        )

    # ---------- 4. 未知文本核实仍不能自动入账 ----------
    print("=== Test 4: 未知引用核实 ===")
    ok, entry, message = svc.run_action_with_status(12, "核实归属", {})
    check(ok is False, "Test4: 未知文本不应自动入账")
    check(entry is not None and entry["合同ID"] is None, "Test4: 未知文本归属仍为空")
    check("无法识别关联合同" in (entry or {}).get("待核原因", ""), "Test4: 待核原因回写待办")
    pending = next(r for r in store.rows("_receipts") if r["来源还款ID"] == 12)
    check(pending["是否入账"] is False, "Test4: 待核收据坚持不入账")
    check("无法识别关联合同" in pending["待核原因"], "Test4: 原因回写收据")

    # 直接猜一段未知文本也不能成功
    ok, _, _ = svc.run_action_with_status(12, "核实归属", {"合同编号": "王五第三期（手写）"})
    check(ok is False, "Test4: 把原文本当合同编号也不应成功")

    # 明确指定正确合同编号才入账，且只入账一次
    ok, entry, message = svc.run_action_with_status(12, "核实归属", {"合同编号": "CONT-LOAN-012"})
    check(ok is True, f"Test4: 明确指定合同编号应核实成功 (msg={message})")
    check(contract_detail(store, 12)["booked_amount"] == 25800.0, "Test4: 核实后合同12实收为三笔")
    run_migration(store)
    check(contract_detail(store, 12)["booked_amount"] == 25800.0, "Test4: 再次迁移不得重复计数")
    # 原文本成为该合同别名，旧清单仍可追到该笔及其原收据
    items, total = svc.list_entries(filters={"关联合同": "王五第三期（手写）"})
    matched = next((item for item in items if item["id"] == 12), None)
    check(matched is not None, "Test4: 核实后原文本可追到该笔")
    check(matched and matched.get("原收据") == "RCPT-0012", "Test4: 原文本仍能追到原收据")

    # ---------- 5. 收据核对使用实际合同身份 ----------
    print("=== Test 5: 收据核对 ===")
    store = _reload_store()
    run_migration(store)
    detail = contract_detail(store, 12)
    receipt = next(r for r in detail["receipts"] if r["收据号"] == "RCPT-0009")
    check(receipt["合同ID"] == 12, "Test5: 收据合同ID为迁移后的实际身份")
    # 用错误合同核对同一张收据必须失败
    other_receipt, msg = verify_receipt(store, 4, receipt["id"])
    check(other_receipt is None, "Test5: 不能用其他合同核对本收据")
    # 用实际合同核对成功
    verified, msg = verify_receipt(store, 12, receipt["id"])
    check(verified is not None, f"Test5: 实际合同应能核对收据 (msg={msg})")

    # ---------- 6. 旧记录导入按原值保留并可追查 ----------
    print("=== Test 6: 旧记录导入 ===")
    store = _reload_store()
    run_migration(store)
    svc = service_for("repayment")
    entry, missing = svc.create_entry({
        "关联合同": "合同#12",
        "应还日期": "2027-02-08",
        "应还金额": 10400,
        "实还日期": "2027-02-09",
        "实还金额": 10400,
        "备注说明": "旧 CSV 导入第4期",
    })
    check(entry is not None and not missing, "Test6: 旧记录可登记")
    check(entry["合同ID"] == 12, "Test6: 导入记录应解析到合同身份")
    check(entry["原关联合同"] == "合同#12", "Test6: 导入记录保留原值")
    new_receipt = next(
        (r for r in store.rows("_receipts") if r["来源还款ID"] == entry["id"]), None
    )
    check(new_receipt is not None and new_receipt["是否入账"], "Test6: 导入收款应入账一次")
    check(contract_detail(store, 12)["booked_amount"] == 31200.0, "Test6: 导入后实收正确")

    # 未知文本的旧 CSV 行不丢弃
    entry2, _ = svc.create_entry({
        "关联合同": "历史手写-李四-第5期",
        "应还日期": "2027-03-08",
        "应还金额": 10400,
        "实还日期": "2027-03-09",
        "实还金额": 10400,
        "备注说明": "旧 CSV 无法识别的一行",
    })
    check(entry2 is not None, "Test6: 未知文本行不应被静默丢弃")
    check(entry2["合同ID"] is None, "Test6: 未知文本归为空")
    check(entry2["归属状态"] == "待核实", "Test6: 未知文本行应待核实")
    check(entry2["原关联合同"] == "历史手写-李四-第5期", "Test6: 未知文本原值保留")

    # ---------- 7. 通过服务更新入口更正编号，同样安全 ----------
    print("=== Test 7: 服务更新入口更正编号 ===")
    store = _reload_store()
    run_migration(store)
    contract_svc = service_for("contract")
    before = contract_detail(store, 12)["booked_amount"]
    updated, message = contract_svc.update_entry(12, {"合同编号": "CONT-RENAMED-012"})
    check(updated is not None, f"Test7: 更新编号应成功 (msg={message})")
    check(updated["合同编号"] == "CONT-RENAMED-012", "Test7: 编号应更新")
    after = contract_detail(store, 12)
    check(after["booked_amount"] == before, "Test7: 更正后实收不变")
    check(
        len(store.rows("_contract_identity")),
        "Test7: 合同身份表存在",
    )
    old_items, old_total = service_for("repayment").list_entries(
        filters={"关联合同": "合同#12"}
    )
    check(old_total == 3, f"Test7: 更正后旧期次编号仍可回查 (got {old_total})")
    old_number_items, old_number_total = service_for("repayment").list_entries(
        filters={"关联合同": "CONT-0012"}
    )
    check(old_number_total == 3, f"Test7: 更正后原合同编号仍可回查 (got {old_number_total})")

    # ---------- 汇总 ----------
    print(f"\n{'='*50}")
    print(f"合同迁移测试结果: {results['pass']} 通过, {results['fail']} 失败")
    if results["errors"]:
        for e in results["errors"]:
            print(f"  - {e}")
    return results


if __name__ == "__main__":
    results = _run_tests()
    sys.exit(1 if results["fail"] else 0)
