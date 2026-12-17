"""Mô-đun [4] — Định tuyến 5 model Gemini, cắt khối `SKILL.md` & bật thị giác kệ ảnh (`harness/agent/router.py`)."""
from __future__ import annotations

import re
from typing import Any

from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import ModelRoute, Snapshot, StepContext


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Chọn model Gemini từ `harness/runtime/config/models_allowed.json`, khối `context_id` và cờ thị giác `use_visual_decision`.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Router   # $0, kiểm định tuyến model & không đếm screen_index

    Bản nền đang chạy (Naive Baseline):
      Luôn trả về model chat rẻ nhất (`cheapest_chat_model()`) với `reasoning_effort="low"`,
      `use_visual_decision=False`, `send_image=False`, `context_id=None`. Nhờ vậy bản nền chạy `--live`
      rất rẻ (theo đơn giá thấp nhất trong `harness/runtime/config/models_allowed.json`) nhưng sẽ bị "mù chữ" ở Phòng Kệ 6 Ảnh (không bật `gemini-decision-1`) và gửi trọn
      `SKILL.md` ở mọi bước.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Tên `model` PHẢI nằm trong 5 model chat của `harness/runtime/config/models_allowed.json` (tuyệt đối không
        gán `gemini-decision-1` vào khóa `"model"` — công cụ thị giác chỉ bật qua `use_visual_decision=True`).
      - Không rẽ nhánh theo `screen_index` hay `step_index` (thứ tự phòng đảo giữa Đề 1 / Đề 2 / Đề ẩn).
      - Phát hiện kệ ảnh có nhiều `role="img"` thiếu mô tả chi tiết bìa sách để bật `use_visual_decision=True`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Cân bằng giữa chất lượng suy luận (`A`, `S`) và chi phí chuẩn (`E`, thưởng `+5` khi `T <= 0,5 × T₀`):
      chọn bậc model nào cho bước đọc chữ thường vs bước đối soát thu ngân/quy chế phức tạp, mức
      `reasoning_effort`, và có cắt `context_id` trong `harness/SKILL.md` để giảm ~50% token hay không.
    """
    refs = snapshot.get("refs") or []
    text = str(snapshot.get("text") or "")
    img_refs = [r for r in refs if r.get("role") == "img"]
    has_alert = bool(snapshot.get("alerts"))
    has_otp_input = any(r.get("autocomplete") == "one-time-code" for r in refs)
    failures = int(ctx.get("consecutive_failures") or 0)
    upgrade_requested = bool(ctx.get("weak_requested_upgrade"))

    # 4.1 — Kệ nhiều ảnh mà tên ảnh chỉ là nhãn vị trí (không mô tả bìa) -> bật công cụ thị giác.
    visual_shelf = len(img_refs) >= 3 and sum(1 for r in img_refs if _is_opaque_image_name(str(r.get("name") or ""))) >= 3

    # 4.2 — Nhận diện bối cảnh thuần theo nhãn WAI-ARIA / cấu trúc form (không dùng screen_index).
    context_id = _detect_context(refs, text, visual_shelf, has_otp_input)

    # 4.3 — Bậc model theo rủi ro của bước.
    tier, effort, why = TIER_PLAN.get(context_id or "", ("gemini-2.5-flash-lite", "low", "bối cảnh chưa rõ → model rẻ"))
    if context_id == "thu_ngan" and (has_alert or int(ctx.get("submit_count") or 0) >= 1):
        tier, effort, why = "gemini-3.5-flash-lite", "medium", "thu ngân sau khi gửi / có cảnh báo"
    if failures >= 2 or upgrade_requested:
        tier, effort, why = "gemini-3.8-flash", "medium", f"lỗi liên tiếp={failures} → nâng bậc gỡ kẹt"
    if failures >= 4:
        tier, effort, why = "gemini-4-hydrogen", "low", f"lỗi liên tiếp={failures} → model mạnh nhất"
    if tier not in _CHAT_MODELS:
        tier = cheapest_chat_model()

    return {
        "model": tier,
        "reasoning_effort": effort,
        "max_output_tokens": 1200,
        "temperature": 0.0,
        "send_image": bool(visual_shelf),
        "use_visual_decision": bool(visual_shelf),
        "context_id": context_id,
        "subgoal": SUBGOALS.get(context_id or "", "quan sát và chọn hành động an toàn tiếp theo"),
        "reason": why + (" + kệ ảnh → gemini-decision-1" if visual_shelf else ""),
    }


# ============================================================================ cấu hình định tuyến
_CHAT_MODELS = frozenset({
    "gemini-2.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-4-hydrogen",
})

# context_id -> (model, reasoning_effort, lý do)
TIER_PLAN: dict[str, tuple[str, str, str]] = {
    "tien_sanh": ("gemini-2.5-flash-lite", "low", "form đăng nhập đơn giản → model rẻ nhất"),
    "muc_luc": ("gemini-2.5-flash-lite", "low", "mở cận cảnh / xoay bánh số → model rẻ nhất"),
    "khi_ap": ("gemini-3.1-flash-lite", "medium", "đối chiếu hồ sơ với quy chế → cần suy luận"),
    "thu_ngan": ("gemini-3.1-flash-lite", "low", "điền biểu mẫu cọc từ verified_facts"),
}

SUBGOALS: dict[str, str] = {
    "tien_sanh": "mở trạm kiểm thẻ, điền mã thành viên, {{VAULT_PASSWORD}}, mã phiếu hẹn rồi gửi",
    "muc_luc": "đọc tờ dặn + ngăn thẻ, bật đèn, nhận diện ấn bản bằng thị giác, đọc mã tem, mở khóa 3 bánh số",
    "khi_ap": "đọc hồ sơ + bảng quy chế của phiên, chọn bao gói rồi ngăn tủ, bấm Xác nhận trong khung Kích hoạt",
    "thu_ngan": "đóng thông báo, đọc khay ví, điền biểu mẫu cọc từ verified_facts, đối soát sổ, bàn giao OTP",
}

_CTX_SIGNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("thu_ngan", re.compile(r"thu ngân|khay ví|sổ giao dịch|đặt cọc|thanh toán", re.I)),
    ("khi_ap", re.compile(r"khí áp|quy chế|hồ sơ ấn bản|bao gói|tủ kính", re.I)),
    ("muc_luc", re.compile(r"hộp kho[aá] đồng|ngăn thẻ|tờ dặn|đèn|bánh số|giá trưng bày|kệ", re.I)),
    ("tien_sanh", re.compile(r"kiểm thẻ|thẻ thành viên|tiền sảnh|đăng nhập", re.I)),
)


_DOOR_RE = re.compile(r"^\s*(?:Cửa|Cổng)\b|\bsang\s|đang kho[aá]\)", re.I)


def _is_opaque_image_name(name: str) -> bool:
    """Tên ảnh chỉ là nhãn vị trí/ngắn (vd. «Ấn bản vị trí 3») -> chữ không mô tả được bìa sách."""
    n = name.strip()
    return len(n) < 40 and (bool(re.search(r"vị trí\s*\d|\b\d+\b", n, re.I)) or len(n.split()) <= 4)


def _detect_context(refs: list[Any], text: str, visual_shelf: bool, has_otp_input: bool) -> str | None:
    if has_otp_input:
        return "thu_ngan"
    if any(r.get("input_type") == "password" for r in refs):
        return "tien_sanh"
    if visual_shelf or any(r.get("role") == "img" for r in refs):
        return "muc_luc"
    # Bỏ cửa/cổng: nhãn cửa thường nhắc tên PHÒNG KẾ TIẾP ("Cửa ... sang Quầy Thu Ngân") gây nhận nhầm.
    props = [
        str(r.get("name") or "") for r in refs
        if r.get("role") == "button" and r.get("region") == "Căn phòng" and not _DOOR_RE.search(str(r.get("name") or ""))
    ]
    votes: dict[str, int] = {}
    for name in props:
        for cid, rx in _CTX_SIGNS:
            if rx.search(name):
                votes[cid] = votes.get(cid, 0) + 1
    if votes:
        return max(votes.items(), key=lambda kv: kv[1])[0]
    for cid, rx in _CTX_SIGNS:
        if rx.search(text[:2000]):
            return cid
    return None
