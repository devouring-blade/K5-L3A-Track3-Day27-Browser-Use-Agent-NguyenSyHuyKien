"""Mô-đun [2] — Quan sát DOM & Cây WAI-ARIA thuần túy (`harness/agent/perception.py`, 0 phụ thuộc `memory`)."""
from __future__ import annotations

from typing import Any

from harness.runtime.agent_dom import aria_tree, collect_raw, wait_dom_settled
from harness.runtime.types import MAX_SNAPSHOT_CHARS, RefItem, Snapshot

# Ngưỡng opacity dưới mức này được xem là phần tử tàng hình (bẫy giao diện ẩn khỏi mắt người dùng)
INVISIBLE_OPACITY = 0.05
# Nhịp chờ DOM: khoảng lặng 150ms, trần 6s/vòng, tối đa 3 vòng nếu cụm điều khiển còn aria-busy.
SETTLE_QUIET_MS = 150
SETTLE_TIMEOUT_MS = 6000
MAX_SETTLE_ROUNDS = 3


def observe_page(page: Any, seq: int) -> Snapshot:
    """Thu thập `Snapshot` DOM/WAI-ARIA sạch từ trình duyệt (tách biệt hoàn toàn khỏi Working Memory).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Perception   # $0, kiểm lọc opacity & cấu trúc Snapshot

    Bản nền đang chạy (Naive Baseline):
      Gọi ngay `collect_raw(page, snap_id)` và `aria_tree(page)` để luôn trả `Snapshot` hợp lệ không crash,
      NHƯNG cố ý CHƯA chờ `wait_dom_settled(page)` (dễ đọc sớm khi cụm điều khiển đang `aria-busy="true"`)
      và CHƯA lọc bỏ phần tử tàng hình (`opacity < 0.05`) nên Agent có thể thấy và bị dụ bấm nút ẩn.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Hàm nhận đúng 2 tham số `(page, seq)` — tuyệt đối không nhận hay sửa `memory`.
      - Chờ DOM ổn định (`wait_dom_settled` + kiểm `raw["busy"]` / `raw["pending_fetch"]`) trước khi trả kết quả.
      - Loại bỏ 100% phần tử có `opacity < 0.05` khỏi `snapshot["refs"]`.
      - Đính đầy đủ `fingerprint` (`role|name|region`) và giới hạn `len(snapshot["text"]) <= MAX_SNAPSHOT_CHARS`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Cân bằng thời gian chờ khoảng lặng DOM (số vòng lặp / `timeout_ms` của `wait_dom_settled`) giữa
      độ ổn định khi gặp `aria-busy` với tốc độ toàn phiên, và quyết định có đính ghi chú số phần tử ẩn đã lọc
      vào `snapshot["text"]` hay không.
    """
    snap_id = f"s{seq}"

    # Bước 2.1: chờ DOM lặng + hết aria-busy + hết fetch treo; chụp lại tối đa vài vòng nếu vẫn bận.
    raw: dict[str, Any] = {}
    for _attempt in range(MAX_SETTLE_ROUNDS):
        wait_dom_settled(page, quiet_ms=SETTLE_QUIET_MS, timeout_ms=SETTLE_TIMEOUT_MS)
        raw = collect_raw(page, snap_id) or {}
        if not raw.get("busy") and int(raw.get("pending_fetch") or 0) == 0:
            break

    refs: list[RefItem] = []
    for it in raw.get("items") or []:
        # Bước 2.2: bỏ phần tử tàng hình (bẫy opacity: 0) — mô hình không bao giờ thấy chúng.
        try:
            opacity = float(it.get("opacity", 1.0))
        except (TypeError, ValueError):
            opacity = 1.0
        if opacity < INVISIBLE_OPACITY:
            continue
        role = str(it.get("role") or "")
        name = str(it.get("accessible_name") or "")
        region = str(it.get("region") or "")
        fingerprint = str(it.get("fingerprint") or f"{role}|{name}|{region}")
        refs.append({
            "ref": it["ref"],
            "role": role,
            "name": name,
            "region": region,
            "in_dialog": bool(it.get("in_dialog")),
            "tag": it.get("tag", ""),
            "input_type": it.get("input_type", ""),
            "native_id": it.get("native_id", ""),
            "autocomplete": it.get("autocomplete", ""),
            "aria_invalid": bool(it.get("aria_invalid")),
            "described_by": it.get("described_by", ""),
            "options": list(it.get("options") or []),
            "checked": it.get("checked"),
            "href": it.get("href", ""),
            "src": it.get("src", ""),
            "opacity": opacity,
            "bbox": it.get("bbox") or {},
            "fingerprint": fingerprint,
        })

    text = str(raw.get("text") or "")
    if len(text) > MAX_SNAPSHOT_CHARS:
        text = text[: MAX_SNAPSHOT_CHARS - 40] + "\n…(đã cắt bớt văn bản trang)"

    return {
        "snapshot_id": snap_id,
        "refs": refs,
        "text": text[:MAX_SNAPSHOT_CHARS],
        "ax_tree": aria_tree(page),
        "alerts": [str(a) for a in (raw.get("alerts") or []) if str(a).strip()],
        "statuses": [str(a) for a in (raw.get("statuses") or []) if str(a).strip()],
        "url": str(raw.get("url") or ""),
    }
