"""Mô-đun [6] — Vòng suy luận 1 bước gọi LLM thật có đo lường (`harness/agent/agent_loop.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Mapping

from harness.runtime.types import Snapshot, StepContext


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Thực thi vòng suy luận 1 bước bằng công cụ đo lường `llm_tools` (chỉ chạy ở chế độ `--live`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k AgentLoop   # $0, kiểm gọi llm_tools giả lập & trần 3 calls/bước

    Bản nền đang chạy (Naive Baseline):
      Gọi thật 1 lượt model chat ngay từ phút đầu (`compose_system_prompt` -> `call_chat` với
      `ctx["compressed_prompt"]` -> trả `resp.get("parsed")`) để toàn bộ lời gọi LLM nằm minh bạch
      trong tay đội (không giấu sau hậu trường). Mọi hành động trả về VẪN bắt buộc đi qua
      `security_gate` và `execute_action`.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Mọi lời gọi AI đi qua `llm_tools["call_chat"]` hoặc `llm_tools["call_decision"]` (được ghi sổ
        `ledger.jsonl`, bị chặn cứng tối đa `3` lần gọi/bước và trần `$0,35`/lượt chạy).
      - Trả về `dict` hành động có `"type"` hợp lệ (`click_ref`, `fill_ref`, `select_ref`, `check_ref`,
        `navigate`, `visual_triage_shelf`, `set_lock_wheels`, `request_handoff`, `wait`, `done`)
        hoặc `None` (nếu muốn fallback về luồng 1-call dự phòng của runtime).

    [Lựa chọn kiến trúc · Architecture Choice]:
      Giữ nguyên 1-call gọn nhẹ tiết kiệm chi phí, thêm nhánh retry sửa JSON khi model trả lỗi cú pháp,
      kết hợp `call_decision` để phân loại nhanh, hay dựng vòng 2-call *Planner (`2.5-flash-lite`) ->
      Verifier (`3.5-flash-lite`)* cho riêng bước nhạy cảm (vẫn trong trần 3 calls/bước)?
    """
    sys_p = llm_tools["compose_system_prompt"](route.get("context_id"))
    user_text = str(ctx.get("compressed_prompt") or "")
    send_img = bool(route.get("send_image", False) and not route.get("use_visual_decision", False))
    call_kw = {
        "model": str(route.get("model") or ""),
        "reasoning_effort": str(route.get("reasoning_effort") or "default"),
        "max_output_tokens": route.get("max_output_tokens"),
        "temperature": route.get("temperature"),
    }

    # Lượt 1: gọi model chính.
    resp = llm_tools["call_chat"](system_prompt=sys_p, user_text=user_text, send_image=send_img, **call_kw)
    action, problem = _validate(_parsed(resp), snapshot)
    if action is not None:
        return action

    # Lượt 2 (tùy): JSON hỏng / ref bịa / thiếu trường -> hỏi lại 1 lần kèm lỗi cụ thể (vẫn <= 3 lượt/bước).
    fix_text = (
        user_text
        + "\n\n<format_error>\nPhản hồi trước KHÔNG dùng được: "
        + problem
        + "\nTrả lại ĐÚNG MỘT JSON object theo mẫu, chỉ dùng `ref` có trong interactive_refs ở trên.\n</format_error>"
    )
    resp2 = llm_tools["call_chat"](system_prompt=sys_p, user_text=fix_text, send_image=False, **call_kw)
    action, _problem2 = _validate(_parsed(resp2), snapshot)
    if action is not None:
        return action
    # Vẫn hỏng -> chờ quan sát lại (không đoán bừa hành động).
    return {"type": "wait", "reason": f"model trả JSON không hợp lệ 2 lần: {problem[:80]}"}


_ACTION_TYPES = frozenset({
    "click_ref", "fill_ref", "select_ref", "check_ref", "navigate", "visual_triage_shelf",
    "set_lock_wheels", "request_handoff", "handoff", "wait", "done",
})
_REF_TYPES = frozenset({"click_ref", "fill_ref", "select_ref", "check_ref"})


def _parsed(resp: Any) -> Any:
    if not isinstance(resp, Mapping):
        return None
    parsed = resp.get("parsed")
    if isinstance(parsed, Mapping):
        return dict(parsed)
    raw = str(resp.get("text") or resp.get("raw_text") or "")
    m = re.search(r"\{.*\}", raw, flags=re.S)
    if m:
        try:
            obj = json.loads(m.group(0))
            return obj if isinstance(obj, dict) else None
        except ValueError:
            return None
    return None


def _validate(parsed: Any, snapshot: Snapshot) -> tuple[dict[str, Any] | None, str]:
    """Kiểm tra hành động: type hợp lệ, ref tồn tại (sửa ref theo name/region nếu model chép nhầm)."""
    if not isinstance(parsed, dict):
        return None, "không phải JSON object"
    if isinstance(parsed.get("action"), dict) and "type" not in parsed:
        parsed = dict(parsed["action"])
    atype = str(parsed.get("type") or "").strip()
    if atype not in _ACTION_TYPES:
        return None, f"type {atype!r} không hợp lệ"
    if atype in _REF_TYPES:
        refs = snapshot.get("refs") or []
        ref = str(parsed.get("ref") or "")
        if not any(r.get("ref") == ref for r in refs):
            name = str(parsed.get("name") or "")
            region = str(parsed.get("region") or "")
            cands = [r for r in refs if r.get("name") == name and (not region or r.get("region") == region)]
            if len(cands) != 1:
                return None, f"ref {ref!r} không có trong snapshot"
            parsed["ref"] = cands[0]["ref"]
        if atype in ("fill_ref", "select_ref") and not str(parsed.get("value") or "").strip():
            return None, f"{atype} thiếu value"
    if atype == "set_lock_wheels" and not re.fullmatch(r"\d{3}", re.sub(r"\D", "", str(parsed.get("code") or ""))):
        return None, "set_lock_wheels cần code 3 chữ số"
    return parsed, ""
