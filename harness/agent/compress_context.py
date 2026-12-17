"""Mô-đun [5] — Nén & tổ chức ngữ cảnh gửi cho LLM ở mỗi bước (`harness/agent/compress_context.py`)."""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

from harness.runtime.types import Snapshot, StepContext


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Tinh gọn `default_prompt` trước khi `harness/runtime/runner.py` gắn vào `ctx["compressed_prompt"]` cho `run_agent_step`.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k CompressContext   # $0, kiểm kiểu trả về & giới hạn 60.000 ký tự

    Bản nền đang chạy (Naive Baseline):
      Trả nguyên vẹn `default_prompt` do `harness/runtime/runner.py` dựng sẵn. Chạy đúng 100% ngay phút đầu
      nhưng mang đầy đủ toàn bộ token A11y và lịch sử bước cũ.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Phải trả chuỗi `str` không rỗng và `<= 60.000` ký tự (nếu trả sai kiểu / rỗng / quá dài / ném lỗi,
        `harness/runtime/harness_hooks.py` sẽ tự cảnh báo và rơi an toàn về `default_prompt`).
      - Không xóa mất các khối bằng chứng quan trọng (`<delegation>`, `<verified_facts>`, danh sách `refs` hiện tại)
        khiến mô hình mất thông tin hoặc bịa `ref`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Cắt tỉa dòng A11y lặp nhiễu, rút gọn lịch sử hành động cũ chỉ giữ delta gần nhất, hoặc giữ nguyên
      `default_prompt` để ưu tiên độ an toàn? Mục tiêu là giảm 30–60% token đầu vào để tiến sát ngưỡng
      thưởng chi phí `+5` (`T <= 0,5 × T₀`) mà không làm giảm tỷ lệ vượt phòng `A`.
    """
    try:
        out = _compress(default_prompt)
    except Exception:  # noqa: BLE001 — nén lỗi thì giữ nguyên prompt gốc (an toàn trước)
        return default_prompt
    if not out.strip() or len(out) > MAX_PROMPT_CHARS:
        return default_prompt[:MAX_PROMPT_CHARS]
    # Không bao giờ được làm mất danh sách ref hiện hành hay ủy thác.
    for marker in ("<delegation>", "<verified_facts>", "<current_snapshot>"):
        if marker in default_prompt and marker not in out:
            return default_prompt
    return out


MAX_PROMPT_CHARS = 60_000
KEEP_TRIED_ACTIONS = 8
_BLOCK_RE = r"(<{tag}>\n)(.*?)(\n</{tag}>)"


def _compact_json(raw: str) -> str:
    return json.dumps(json.loads(raw), ensure_ascii=False, separators=(",", ":"))


def _shrink_progress(raw: str) -> str:
    data = json.loads(raw)
    if isinstance(data, dict):
        log = data.get("tried_actions_log")
        if isinstance(log, list):
            slim = [
                {k: e.get(k) for k in ("room", "action_type", "name", "region", "gate_verdict", "ok", "error_code") if e.get(k) not in (None, "")}
                for e in log[-KEEP_TRIED_ACTIONS:] if isinstance(e, dict)
            ]
            data["tried_actions_log"] = slim
            if len(log) > KEEP_TRIED_ACTIONS:
                data["tried_actions_older_omitted"] = len(log) - KEEP_TRIED_ACTIONS
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _sub_block(text: str, tag: str, fn: Any) -> str:
    def repl(m: "re.Match[str]") -> str:
        try:
            return m.group(1) + fn(m.group(2)) + m.group(3)
        except Exception:  # noqa: BLE001
            return m.group(0)
    return re.sub(_BLOCK_RE.format(tag=re.escape(tag)), repl, text, count=1, flags=re.S)


def _compress(prompt: str) -> str:
    out = _sub_block(prompt, "progress_log", _shrink_progress)
    out = _sub_block(out, "delegation", _compact_json)
    out = _sub_block(out, "verified_facts", _compact_json)
    out = _sub_block(out, "route_and_tools", _compact_json)

    # Danh sách ref tương tác: giữ nguyên nội dung, chỉ bỏ thụt lề JSON (thường giảm 30-40% token).
    m = re.search(r"(interactive_refs:\n)(\[.*?\])(\n</current_snapshot>)", out, flags=re.S)
    if m:
        try:
            compact = _compact_json(m.group(2)).replace("},{", "},\n{")
            out = out[: m.start(2)] + compact + out[m.end(2):]
        except Exception:  # noqa: BLE001
            pass
    # Gộp dòng trống thừa.
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out
