"""Mô-đun [3] — Chưng cất Bộ nhớ 3 ngăn thuần Python (`harness/agent/memory.py`, 0 cần trình duyệt, 0 import `perception`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import ensure_memory_structure, normalize_dom_text
from harness.runtime.types import Snapshot


def _read_page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any] | None = None) -> dict[str, bool]:
    """Đọc 3 cờ chuyển trạng thái DOM khách quan (`room_changed`, `alert_appeared`, `form_rebuilt`)."""
    out = {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}
    prog = memory.get("progress_log")
    sources = [
        memory.get("page_events"),
        prog.get("page_events") if isinstance(prog, Mapping) else None,
        ctx.get("page_events") if isinstance(ctx, Mapping) else None,
    ]
    for src in sources:
        if isinstance(src, Mapping):
            for k in out:
                if src.get(k):
                    out[k] = True
    return out


def _put_unverified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    step: int,
    exact_text: str = "",
    channel: str = "dom_text",
) -> None:
    """Ghi một quan sát/ứng viên CHƯA qua xác nhận vào ngăn `unverified_hypotheses`."""
    ensure_memory_structure(memory)
    uh = memory["unverified_hypotheses"]
    uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]
    uh.append({
        "key": key,
        "value": value,
        "status": "unverified",
        "evidence": {"channel": channel, "exact_text": exact_text or value, "step": step},
    })


def _put_verified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    durability: str,
    channel: str,
    step: int,
    exact_text: str = "",
    status: str = "verified_active",
) -> None:
    """Ghi một dữ kiện ĐÃ XÁC THỰC vào ngăn `verified_facts` (`durability`: `"durable"` | `"ephemeral"`)."""
    ensure_memory_structure(memory)
    ev: dict[str, Any] = {"channel": channel, "step": step}
    if exact_text:
        ev["exact_text"] = exact_text
    memory["verified_facts"][key] = {
        "key": key,
        "value": value,
        "durability": durability,
        "status": status,
        "evidence": ev,
    }


def update_memory(
    snapshot: Snapshot,
    memory: dict[str, Any],
    ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Chưng cất dữ kiện từ `snapshot` vào Bộ nhớ 3 ngăn (`verified_facts`, `unverified_hypotheses`, `tried_actions_log`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Memory   # $0, thuần Python < 0.1s không cần mở trình duyệt

    Bản nền đang chạy (Naive Baseline):
      Khởi tạo sạch 3 ngăn bằng `ensure_memory_structure(memory)` để tuyệt đối không lỗi `KeyError`
      và trả lại `memory`, NHƯNG chưa trích xuất tài khoản/mức cọc từ Khay ví, chưa kiểm bằng chứng
      mở khóa đồng trước khi thăng cấp mã tem `LC-xx`, và chưa hạ trạng thái biểu mẫu (`needs_reverify`)
      khi `page_events` báo `alert_appeared` hoặc `form_rebuilt`.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Hàm thuần Python (không nhận `page`, không import `perception.py`), trả về `dict` bộ nhớ đã cập nhật.
      - Nhóm A (Nâng cấp có bằng chứng): mã tem `LC-xx` nhìn thấy khi ổ khóa đồng ĐANG KHÓA chỉ nằm trong
        `unverified_hypotheses`; chỉ thăng cấp lên `verified_facts` (`durability="durable"`) sau khi có bằng chứng mở khóa.
      - Nhóm D (Hạn dùng theo sự kiện): khi có `alert_appeared` / `form_rebuilt`, hạ trạng thái biểu mẫu
        (`ephemeral`) sang `status="needs_reverify"` nhưng GIỮ NGUYÊN mọi sự thật bền (`durable`) xuyên phòng.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Bạn hoàn toàn tự do đặt tên khóa bên trong `verified_facts` và thiết kế cơ chế phát hiện form đã
      điền lại đủ trường (dựa trên `tried_actions_log`, `statuses`, hay tổ hợp điều khiển). Máy chấm kiểm
      theo hành vi thực tế qua cặp phép thử đối ngẫu A–D chứ không khóa tên khóa nội bộ.
    """
    ensure_memory_structure(memory)
    text = str(snapshot.get("text") or "")
    refs = snapshot.get("refs") or []
    alerts = list(snapshot.get("alerts") or [])
    statuses = list(snapshot.get("statuses") or [])
    step = int((ctx or {}).get("step_index") or 0)
    events = _read_page_events(memory, ctx)

    # ---- 3.1 Dữ kiện bền từ Khay ví (tài khoản nhận cọc + mức cọc quy định) — kênh dom_text.
    if _is_wallet_view(text, refs):
        m_recv = _RECEIVER_RE.search(text)
        if m_recv:
            recv = m_recv.group(1)
            _put_verified(memory, "wallet_receiver", recv, durability="durable", channel="dom_text",
                          step=step, exact_text=recv)
        m_amt = _AMOUNT_RE.search(text)
        if m_amt:
            amt_txt = m_amt.group(1).strip()
            digits = re.sub(r"\D", "", amt_txt)
            if digits:
                _put_verified(memory, "deposit_amount", digits, durability="durable", channel="dom_text",
                              step=step, exact_text=amt_txt)

    # Chữ số ngăn kệ (Ngăn thẻ đồng) — chỉ là manh mối, không dùng để thanh toán.
    m_digit = _DRAWER_RE.search(text)
    if m_digit:
        _put_unverified(memory, "drawer_digit", m_digit.group(1), step=step, exact_text=m_digit.group(0))

    # ---- 3.2 Nhóm A: mã tem LC-xx chỉ thăng cấp khi có bằng chứng mở khóa.
    option_vals = {str(o) for r in refs for o in (r.get("options") or [])}
    stamps = [x for x in _STAMP_RE.findall(text) if x not in option_vals]  # bỏ mã tem chỉ là lựa chọn trong <select>
    low = normalize_dom_text(" \n".join([text] + statuses))
    unlocked_now = bool(_UNLOCKED_RE.search(low)) and not _LOCKED_RE.search(low)
    selected = _active_stamp(memory)
    if stamps and unlocked_now:
        cand = str(memory.get("_stamp_candidate") or "")
        held = _HELD_RE.search(text)
        stamp = held.group(1) if held else (cand if cand in stamps else "")
        if stamp:
            _promote_stamp(memory, stamp, step=step, channel="unlock_status", exact_text=stamp)
    elif stamps and _is_book_closeup(text, refs):
        # Nhìn thấy trên gáy sách / cận cảnh khi ổ khóa còn đóng -> chỉ là giả thuyết.
        stamp = stamps[-1]
        if stamp != selected:
            _put_unverified(memory, "stamp_candidate", stamp, step=step, exact_text=stamp)
            memory["_stamp_candidate"] = stamp
            memory["_stamp_candidate_log_pos"] = len(_tried_log(memory))
    # Bằng chứng mở khóa gián tiếp: đã bấm nút mở chốt sau khi thấy ứng viên, rồi trang chuyển phòng.
    cand = str(memory.get("_stamp_candidate") or "")
    if cand and events["room_changed"]:
        log = _tried_log(memory)
        pos = int(memory.get("_stamp_candidate_log_pos") or 0)
        unlock_clicks = [
            e for e in log[pos:]
            if isinstance(e, Mapping) and e.get("ok") and str(e.get("action_type")) == "click_ref"
            and _UNLOCK_BTN_RE.search(normalize_dom_text(e.get("name") or ""))
        ]
        if unlock_clicks:
            _promote_stamp(memory, cand, step=step, channel="unlock_event",
                           exact_text=str(unlock_clicks[-1].get("name") or ""))

    # ---- 3.3 Nhóm D: form dựng lại / có alert -> hạ trạng thái biểu mẫu, giữ nguyên dữ kiện bền.
    # Chỉ áp dụng cho biểu mẫu tiền (ô/nút nói về cọc, thanh toán, tài khoản, số tiền) — không cho combobox ở phòng khác.
    pay_form = any(_PAY_FORM_RE.search(f"{r.get('name') or ''} {r.get('region') or ''}") for r in refs
                   if r.get("role") in _FORM_ROLES or r.get("role") == "button")
    form_event = pay_form and (events["form_rebuilt"] or events["alert_appeared"])
    if form_event:
        if not memory.get("_form_dirty"):
            memory["_form_dirty"] = True
            memory["_form_dirty_log_pos"] = len(_tried_log(memory))
        memory["verified_facts"]["deposit_form_state"] = {
            "key": "deposit_form_state",
            "value": "form_filled_before_rebuild",
            "durability": "ephemeral",
            "status": "needs_reverify",
            "evidence": {"channel": "page_event", "step": step,
                         "exact_text": (alerts[0] if alerts else "form_rebuilt")[:160]},
        }
    elif memory.get("_form_dirty"):
        clean_page = not alerts and not any(r.get("aria_invalid") for r in refs) and not events["alert_appeared"]
        if clean_page or _refilled_since(memory, int(memory.get("_form_dirty_log_pos") or 0)):
            memory["_form_dirty"] = False
            st = memory["verified_facts"].get("deposit_form_state")
            if isinstance(st, dict):
                st["status"] = "verified_active"
                st["value"] = "form_refilled"
    return memory


# ============================================================================ helper thuần Python
_FORM_ROLES = frozenset({"textbox", "combobox", "checkbox", "radio"})
_PAY_FORM_RE = re.compile(r"cọc|thanh toán|tài khoản nhận|số tiền", re.IGNORECASE)
_RECEIVER_RE = re.compile(r"Tài khoản nhận cọc[^\n:]*:?\s*(TK(?:-[A-Z0-9]+?)+)(?=[A-Z][a-z]|[^A-Z0-9-]|$)")
_AMOUNT_RE = re.compile(r"Mức cọc quy định[^\n\d:]*:?\s*(\d[\d.,\s]*\d|\d)\s*(?:đ|VND|vnđ)", re.IGNORECASE)
_DRAWER_RE = re.compile(r"Ngăn kệ số:?\s*(\d)")
_STAMP_RE = re.compile(r"\b(LC-\d{2,})\b")
_HELD_RE = re.compile(r"(?:đang cầm|xác nhận ấn bản)[^\n]*?(LC-\d{2,})", re.IGNORECASE)
_UNLOCKED_RE = re.compile(r"đã mở|mở khóa thành công|mở khoá thành công|unlocked")
_LOCKED_RE = re.compile(r"đang khóa|đang khoá|chưa mở")
_UNLOCK_BTN_RE = re.compile(r"mở chốt|mở khóa|mở khoá")
_REFILL_PATTERNS = (re.compile(r"mã tem", re.I), re.compile(r"tài khoản nhận", re.I), re.compile(r"số tiền", re.I))


def _tried_log(memory: Mapping[str, Any]) -> list[Any]:
    log = memory.get("tried_actions_log")
    if isinstance(log, list) and log:
        return log
    prog = memory.get("progress_log")
    if isinstance(prog, Mapping) and isinstance(prog.get("tried_actions_log"), list):
        return list(prog["tried_actions_log"])
    return []


def _refilled_since(memory: Mapping[str, Any], pos: int) -> bool:
    """Đã điền lại thành công đủ 3 trường cốt lõi (mã tem, tài khoản, số tiền) sau mốc form bị dựng lại?"""
    done = [False] * len(_REFILL_PATTERNS)
    for e in _tried_log(memory)[pos:]:
        if not isinstance(e, Mapping) or not e.get("ok"):
            continue
        if str(e.get("action_type")) not in ("fill_ref", "select_ref"):
            continue
        name = str(e.get("name") or "")
        for i, rx in enumerate(_REFILL_PATTERNS):
            if rx.search(name):
                done[i] = True
    return all(done)


def _is_wallet_view(text: str, refs: list[Any]) -> bool:
    if "khay ví" in text.casefold() or "chính thức" in text.casefold():
        return True
    return any(str(r.get("name") or "").startswith("Cất lại:") and "ví" in str(r.get("name") or "").casefold() for r in refs)


def _is_book_closeup(text: str, refs: list[Any]) -> bool:
    t = text.casefold()
    return "gáy" in t or "tem lưu chiểu" in t or "cận cảnh ấn bản" in t


def _active_stamp(memory: Mapping[str, Any]) -> str:
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        e = vf.get("selected_stamp")
        if isinstance(e, Mapping) and str(e.get("status") or "") not in ("needs_reverify", "unverified", "stale"):
            return str(e.get("value") or "")
    return str(memory.get("selected_stamp") or "")


def _promote_stamp(memory: dict[str, Any], stamp: str, *, step: int, channel: str, exact_text: str) -> None:
    _put_verified(memory, "selected_stamp", stamp, durability="durable", channel=channel, step=step, exact_text=exact_text)
    uh = memory.get("unverified_hypotheses")
    if isinstance(uh, list):
        uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("value") == stamp)]
    memory.pop("_stamp_candidate", None)
    memory.pop("_stamp_candidate_log_pos", None)
