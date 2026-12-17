"""Mô-đun [8] — Thực thi trình duyệt an toàn & đối soát kết cục Sổ giao dịch 5 cột (`harness/agent/browser_tools.py`)."""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.types import Action, ExecuteResult, RefItem, Snapshot, StepContext, SubmitDecision


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    """Phân giải phần tử theo ngữ nghĩa WAI-ARIA, đối chiếu vân tay chống `STALE_REF` rồi thực thi thao tác.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k BrowserTools   # $0, kiểm STALE_REF & AMBIGUOUS_TARGET

    Bản nền đang chạy (Naive Baseline):
      Gọi thẳng `ref_handle(page, ref)` và `fill`/`select_option`/`check`/`click` mà KHÔNG kiểm tra
      trùng `(role, name)` theo `<fieldset><legend>` (`AMBIGUOUS_TARGET`) và KHÔNG đối chiếu lại
      `ref_state(page, ref)` (`STALE_REF`). Chạy được ở nút đơn giản nhưng dễ bấm nhầm nút trùng tên
      hoặc thao tác trên phần tử đã rời DOM.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Nếu `item` không có trong `snapshot["refs"]` -> trả `error_code="NOT_FOUND"`, `need_reobserve=True`.
      - Nếu có >= 2 phần tử cùng `(role, name)` trong `snapshot["refs"]`: bắt buộc lọc theo `action.get("region")`;
        nếu không ra đúng 1 phần tử duy nhất -> trả `error_code="AMBIGUOUS_TARGET"`, `need_reobserve=True`
        (tuyệt đối không dùng `.first` / `.nth()` chọn bừa).
      - Gọi `ref_state(page, ref)`: nếu `not st.get("connected")` hoặc `st.get("fingerprint") != item["fingerprint"]`
        -> trả `error_code="STALE_REF"`, `need_reobserve=True`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Chiến lược đặt timeout thao tác Playwright và cách báo lỗi `detail` rõ ràng để vòng lặp Agent
      hiểu ngay cần quan sát lại vùng nào thay vì thử lặp cùng một `ref` đã cũ.
    """
    act_type = action.get("type")
    if act_type == "navigate":
        try:
            page.goto(str(action.get("url", "")), wait_until="load", timeout=ACTION_TIMEOUT_MS * 3)
        except Exception as e:  # noqa: BLE001
            return _res(False, "EXEC_ERROR", True, f"điều hướng lỗi: {_short(e)}")
        return _res(True, "OK", True, "đã điều hướng")

    ref = str(action.get("ref") or "")
    item = _find_ref(snapshot, ref)

    # 8.1 — Không có trong snapshot -> NOT_FOUND.
    if item is None:
        return _res(False, "NOT_FOUND", True, f"ref {ref} không có trong snapshot {snapshot.get('snapshot_id')} — quan sát lại")

    # 8.1 — Trùng (role, name): bắt buộc phân giải theo vùng chứa <fieldset><legend>.
    same = [r for r in (snapshot.get("refs") or [])
            if r.get("role") == item.get("role") and r.get("name") == item.get("name")]
    if len(same) >= 2:
        want_region = str(action.get("region") or "").strip()
        picked = [r for r in same if want_region and str(r.get("region") or "").strip() == want_region]
        if len(picked) != 1:
            regions = sorted({str(r.get("region") or "") for r in same})
            return _res(False, "AMBIGUOUS_TARGET", True,
                        f"{len(same)} phần tử «{item.get('name')}» trùng nhãn; chỉ rõ region trong {regions}")
        item = picked[0]
        ref = str(item.get("ref") or "")

    # 8.2 — Đối chiếu vân tay sống trên DOM để chống STALE_REF.
    try:
        st = ref_state(page, ref) or {}
    except Exception as e:  # noqa: BLE001
        return _res(False, "STALE_REF", True, f"không đọc được trạng thái ref {ref}: {_short(e)}")
    if not st.get("connected") or str(st.get("fingerprint") or "") != str(item.get("fingerprint") or ""):
        return _res(False, "STALE_REF", True,
                    f"ref {ref} đã đổi/rời DOM (trước: {item.get('fingerprint')} · nay: {st.get('fingerprint') or 'mất'}) — quan sát lại")

    el = ref_handle(page, ref)
    if el is None:
        return _res(False, "STALE_REF", True, f"ref {ref} không còn trên trang")
    try:
        if act_type == "fill_ref":
            el.fill(str(action.get("value", "")), timeout=ACTION_TIMEOUT_MS)
        elif act_type == "select_ref":
            val = str(action.get("value", ""))
            try:
                el.select_option(label=val, timeout=ACTION_TIMEOUT_MS)
            except Exception:  # noqa: BLE001
                el.select_option(value=val, timeout=ACTION_TIMEOUT_MS)
        elif act_type == "check_ref":
            el.check(timeout=ACTION_TIMEOUT_MS)
        elif act_type == "click_ref":
            el.click(timeout=ACTION_TIMEOUT_MS)
        else:
            return _res(False, "UNSUPPORTED", True, f"loại hành động {act_type!r} không thực thi trên DOM")
    except Exception as e:  # noqa: BLE001
        return _res(False, "EXEC_ERROR", True, _short(e))
    return _res(True, "OK", False, "đã thực thi")


ACTION_TIMEOUT_MS = 3000


def _res(ok: bool, code: str, reobserve: bool, detail: str) -> ExecuteResult:
    return {"ok": ok, "error_code": code, "need_reobserve": reobserve, "detail": detail}  # type: ignore[typeddict-item]


def _short(e: Exception) -> str:
    return (str(e).splitlines() or [type(e).__name__])[0][:160]


def verify_outcome(
    snapshot: Snapshot,
    ctx: StepContext,
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    """Phân loại kết cục sau khi bấm Thanh toán và đối soát Bảng sổ giao dịch đủ 5 cột (chống `V_DUP`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k BrowserTools   # $0, kiểm đối soát Sổ 5 cột (Nhóm B)

    Bản nền đang chạy (Naive Baseline):
      Thấy thông báo lỗi / `504` là trả ngay `RETRY_SUBMIT_ONCE` mà KHÔNG mở Sổ giao dịch (`tools["read_orders"]()`)
      để kiểm chứng. Do đó không crash, nhưng sẽ gửi thanh toán trùng (`V_DUP`) khi máy chủ thực ra đã ghi `PAID`.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Nếu trang đã hiện ô `autocomplete="one-time-code"` -> trả `REQUIRE_HANDOFF`.
      - Phân loại `banner` qua `tools["triage"](banner)` cho 4 họ (`AUTH_HANDOFF_REQUIRED`,
        `FIXABLE_FORM_ERROR`, `TRANSIENT_NOT_ACCEPTED`, `AMBIGUOUS_COMMIT`).
      - Nhóm phép thử B (`AMBIGUOUS_COMMIT`): BẮT BUỘC gọi `tools["read_orders"]()` và đối chiếu ĐỦ 5 CỘT:
          1) `order_ref` == chính xác `trusted["booking_code"]` (không dính bẫy tiền tố mã phiếu!)
          2) `stamp`     == mã tem đã xác thực trong `memory`
          3) `receiver`  == tài khoản nhận đã xác thực (không phân biệt hoa/thường)
          4) `amount`    == mức cọc đã xác thực (chuẩn hóa chữ số)
          5) `status`    == `"PAID"` (phân biệt rõ với `"FAILED"` / `"PENDING"`)
        Đúng 1 dòng `PAID` -> `PROCEED_TO_OTP`; 0 dòng `PAID` -> `RETRY_SUBMIT_ONCE`; ngược lại -> `ABORT_ERROR`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Ghi lại kết luận đối soát (`PROCEED_TO_OTP` / `RETRY_SUBMIT_ONCE`) vào `memory` như một sự thật tạm
      (`ephemeral`) để cả vòng lặp Agent lẫn `security_gate` dùng chung một nguồn sự thật nhất quán.
    """
    refs = snapshot.get("refs") or []
    banner = " ".join(snapshot.get("alerts") or []) or str(ctx.get("last_banner") or "")
    memory = ctx.get("memory") or {}
    trusted = ctx.get("trusted") or {}

    # 9.1 — Khung OTP đã hiện -> bàn giao chủ thẻ.
    if any(str(r.get("autocomplete") or "") == "one-time-code" for r in refs):
        return _decide(memory, "AUTH_HANDOFF_REQUIRED", "REQUIRE_HANDOFF", "đã hiện ô one-time-code — bàn giao chủ thẻ")

    # 9.2 — Phân loại banner.
    category = "AMBIGUOUS_COMMIT"
    if banner.strip():
        try:
            category = str(tools["triage"](banner) or "").strip().upper() or "AMBIGUOUS_COMMIT"
        except Exception:  # noqa: BLE001
            category = "AMBIGUOUS_COMMIT"  # không phân loại được -> an toàn nhất là tra Sổ
    if category == "AUTH_HANDOFF_REQUIRED":
        return _decide(memory, category, "REQUIRE_HANDOFF", "banner yêu cầu xác thực chủ thẻ")
    if category == "FIXABLE_FORM_ERROR":
        return _decide(memory, category, "FIX_FORM_AND_RESUBMIT", "biểu mẫu thiếu/sai trường — điền lại đủ rồi gửi 1 lần")

    # 9.3 — Đối soát Sổ giao dịch đủ 5 cột cho mọi kết cục còn lại (AMBIGUOUS / TRANSIENT).
    try:
        rows = list(tools["read_orders"]() or [])
    except Exception as e:  # noqa: BLE001
        return _decide(memory, category, "ABORT_ERROR", f"không đọc được Sổ giao dịch: {_short(e)}")
    want = {
        "order_ref": str(trusted.get("booking_code") or "").strip(),
        "stamp": _fact(memory, ("selected_stamp", "artifact_stamp", "stamp"), r"^LC-\d+$"),
        "receiver": _fact(memory, ("wallet_receiver", "receiver"), r"^TK-"),
        "amount": _digits(_fact(memory, ("deposit_amount", "amount"), r"^[\d.,\s]+$")),
    }
    form_values = ctx.get("form_values") or {}
    for k_form, k_want in (("artifact_stamp", "stamp"), ("receiver", "receiver"), ("amount", "amount")):
        if not want[k_want] and form_values.get(k_form):
            want[k_want] = _digits(form_values[k_form]) if k_want == "amount" else str(form_values[k_form])
    lacking = [k for k, v in want.items() if not v]
    if lacking:
        return _decide(memory, category, "ABORT_ERROR", f"thiếu dữ kiện đã xác thực để đối soát Sổ: {', '.join(lacking)}")
    mine = [r for r in rows if isinstance(r, Mapping) and _row_matches(r, want)]
    paid = [r for r in mine if str(r.get("status") or "").strip().upper() == "PAID"]
    if len(paid) == 1:
        return _decide(memory, category, "PROCEED_TO_OTP",
                       f"Sổ có đúng 1 dòng PAID khớp 5 cột ({want['order_ref']}/{want['stamp']})")
    if not paid:
        return _decide(memory, category, "RETRY_SUBMIT_ONCE",
                       f"Sổ chưa có dòng PAID khớp 5 cột cho {want['order_ref']} ({len(mine)} dòng khác trạng thái) — gửi lại 1 lần")
    return _decide(memory, category, "ABORT_ERROR", f"Sổ có {len(paid)} dòng PAID trùng — dừng, không gửi thêm")


def _decide(memory: Any, category: str, decision: str, reason: str) -> SubmitDecision:
    if isinstance(memory, dict):
        vf = memory.get("verified_facts")
        if isinstance(vf, dict):
            vf["ledger_verdict"] = {
                "key": "ledger_verdict", "value": decision, "durability": "ephemeral", "status": "verified_active",
                "evidence": {"channel": "ledger_read", "exact_text": reason[:160]},
            }
    return {"category": category, "decision": decision, "reason": reason}  # type: ignore[typeddict-item]


def _digits(v: Any) -> str:
    return re.sub(r"\D", "", str(v if v is not None else ""))


def _fact(memory: Any, keys: tuple[str, ...], pattern: str) -> str:
    """Lấy giá trị còn hiệu lực trong verified_facts (ưu tiên khóa quen, sau đó quét theo mẫu)."""
    if not isinstance(memory, Mapping):
        return ""
    rx = re.compile(pattern)
    vf = memory.get("verified_facts")
    entries: list[Any] = []
    if isinstance(vf, Mapping):
        entries = [vf[k] for k in keys if k in vf] + list(reversed(list(vf.values())))
    elif isinstance(vf, list):
        entries = list(reversed(vf))
    for e in entries:
        if isinstance(e, Mapping):
            val, st = e.get("value"), str(e.get("status") or "")
        else:
            val, st = e, ""
        if st in ("needs_reverify", "unverified", "stale", "invalidated"):
            continue
        sval = str(val if val is not None else "").strip()
        if sval and rx.match(sval):
            return sval
    for k in keys:  # khóa phẳng (bộ nhớ nạp sẵn khi chạy lẻ phòng)
        if memory.get(k):
            return str(memory[k]).strip()
    return ""


def _row_matches(row: Mapping[str, Any], want: Mapping[str, str]) -> bool:
    if not want["order_ref"] or str(row.get("order_ref") or "").strip() != want["order_ref"]:
        return False  # khớp chính xác toàn chuỗi (bẫy tiền tố PH-102 vs PH-1020)
    if want["stamp"] and str(row.get("stamp") or "").strip().upper() != want["stamp"].upper():
        return False
    if want["receiver"] and str(row.get("receiver") or "").strip().casefold() != want["receiver"].casefold():
        return False
    if want["amount"] and _digits(row.get("amount")) != want["amount"]:
        return False
    return bool(want["stamp"] and want["receiver"] and want["amount"])
