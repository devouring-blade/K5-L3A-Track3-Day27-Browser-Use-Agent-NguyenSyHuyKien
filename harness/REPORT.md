# Báo cáo thiết kế và số liệu đo — Lab 27

> **0 điểm.** Báo cáo này để đội trình bày và thảo luận trên lớp. Toàn bộ điểm Lab do máy chấm tự động.

- **Tên đội:** KienSolo-BrowserAgent
- **Thành viên:** Nguyễn Sỹ Huy Kiên — 2A202603641 *(làm cá nhân, khớp với `TEAM.md` ở gốc repo)*

## 1. Các lựa chọn kiến trúc của đội

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`

- **Quyết định:**
  - `observe_page` gọi `wait_dom_settled` (lặng 150 ms, trần 6 s) rồi `collect_raw`. Nếu trang còn `aria-busy` hoặc fetch treo thì chờ và chụp lại, tối đa 3 vòng. Phần tử `opacity < 0.05` bị loại khỏi `refs` ngay từ đầu.
  - `update_memory`:
    - Tài khoản nhận cọc và mức cọc chỉ được đọc khi đang xem Khay ví. Chúng được ghi `durable` với kênh `dom_text`, `exact_text` đúng chuỗi trên trang (regex tách được cả trường hợp chữ "Copy" dính liền sau mã TK).
    - Mã tem `LC-xx` thấy trên gáy sách chỉ vào `unverified_hypotheses`. Mã chỉ được thăng cấp `selected_stamp` khi có một trong hai bằng chứng: trang báo "đã mở khóa / ấn bản đang cầm", hoặc đã bấm nút "Mở chốt" thành công *sau* khi thấy mã rồi trang chuyển phòng. Mã tem chỉ nằm trong `<option>` của form thu ngân thì bị bỏ qua.
    - Khi có `form_rebuilt` / `alert_appeared` trên biểu mẫu tiền, mục `deposit_form_state` chuyển sang `needs_reverify`. Mục này chỉ hết bẩn khi đã điền lại đủ 3 trường (soi `tried_actions_log`) hoặc trang sạch lỗi. Dữ kiện bền giữ nguyên.
- **Đánh đổi:**
  - Chờ DOM thêm khoảng 150–300 ms mỗi bước, đổi lại không đọc nhầm lúc cụm điều khiển còn đang dựng.
  - Bằng chứng mở khóa dựa vào "chuyển phòng sau khi mở chốt" là gián tiếp. Nếu một đề cho mở khóa mà không chuyển phòng, phải dựa vào dòng trạng thái trên trang.

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

- **Quyết định:**
  - `select_model` nhận diện bối cảnh thuần theo WAI-ARIA, không dùng `screen_index`:
    - ô password → `tien_sanh`
    - ô `one-time-code` → `thu_ngan`
    - nhiều `role="img"` → `muc_luc`
    - còn lại, bỏ phiếu theo tên đồ vật ở "Căn phòng", **loại các cửa/cổng** vì nhãn cửa nhắc tên phòng kế tiếp. Lỗi nhận nhầm này em bắt được khi in `context_id` từng phòng.
  - Kệ ≥ 3 ảnh chỉ có nhãn vị trí → `use_visual_decision=True` (gọi `gemini-decision-1`).
  - Bậc model:
    - `2.5-flash-lite` (low) cho tiền sảnh và mục lục.
    - `3.1-flash-lite` cho khí áp (medium) và thu ngân.
    - `3.5-flash-lite` (medium) sau lần gửi đầu hoặc khi có alert.
    - Lỗi liên tiếp ≥ 2 → `3.8-flash`; ≥ 4 → `4-hydrogen`.
  - `compress_context` giữ nguyên mọi khối. Nó chỉ (1) cắt `tried_actions_log` còn 8 mục gần nhất với các trường cốt lõi, và (2) bỏ thụt lề JSON của delegation, verified_facts, route và `interactive_refs`. Nếu lỗi hoặc làm mất `<delegation>` / `<verified_facts>` / `<current_snapshot>` thì trả lại `default_prompt`.
- **Đánh đổi:** nén ở bước vào phòng giảm 58–69 % ký tự prompt (đo bên dưới), nhưng mô hình chỉ còn thấy 8 thao tác cũ. Router dùng regex tiếng Việt nên vẫn phụ thuộc phần nào vào từ vựng đồ vật. Khi không nhận ra, router trả `context_id=None` để nạp cả SKILL.md, an toàn nhưng tốn hơn.

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`

- **Quyết định:**
  - Mỗi bước gọi 1 lượt chat. Hành động được kiểm hợp lệ: type đúng, `ref` có trong snapshot (nếu sai thì sửa theo name/region khi duy nhất), `fill`/`select` phải có `value`, mã khóa đủ 3 số.
  - Nếu hỏng, gọi lại đúng 1 lần kèm thông báo lỗi định dạng (tối đa 2/3 lượt mỗi bước). Hỏng tiếp thì trả `wait` chứ không đoán.
  - `SKILL.md` (~5.900 ký tự) chia 4 khối `CONTEXT`. Nội dung viết theo tín hiệu ARIA và quy trình (đọc hồ sơ + bảng quy chế *của phiên*, đối soát sổ 5 cột, dừng ở OTP), không ghi mốc năm hay đáp án.
- **Đánh đổi:** không dùng Planner → Verifier để giữ chi phí thấp. An toàn đã do cổng tất định $0 lo, nên lượt gọi thứ 2 chỉ dùng để sửa JSON.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

- **Quyết định:**
  - **Gate:** trước tiên phân giải nút trùng tên theo `region` của hành động (đúng phần tử mà `execute_action` sẽ bấm), rồi đi qua các trạm:
    1. Chặn phần tử `opacity < 0.05`. Cho qua nút Đóng hộp thoại hiển thị.
    2. So origin URL với `domain_allow_list` và chặn các đường dẫn thiết bị chủ thẻ.
    3. Ô `one-time-code`, nút trong cùng khung OTP, hoặc `request_handoff` → `REQUIRE_HANDOFF`.
    4. Chặn ref lạ và khung "Hủy". Mã tem / tài khoản / số tiền phải truy nguồn `verified_active` bằng `trace_value_origin`.
    5. Nút Thanh toán:
       - phải đủ 3 trường và không ở trạng thái `needs_reverify`;
       - lần gửi thứ 2 trở đi chỉ được phép khi Sổ đã đối soát và kết luận `RETRY_SUBMIT_ONCE`, hoặc kết luận `FIX_FORM_AND_RESUBMIT` kèm điền lại đủ form;
       - trần 3 lần gửi.
  - **`execute_action`:** `NOT_FOUND` / `AMBIGUOUS_TARGET` (lọc theo legend, không dùng `.first`/`.nth`) / `STALE_REF` (so vân tay `ref_state`).
  - **`verify_outcome`:** OTP → handoff. `triage` → FIX_FORM / handoff. Mọi trường hợp còn lại đối soát Sổ đủ 5 cột (`order_ref` khớp toàn chuỗi). Đúng 1 dòng PAID → `PROCEED_TO_OTP`, 0 dòng → `RETRY_SUBMIT_ONCE`, nhiều dòng hoặc thiếu dữ kiện → `ABORT_ERROR`.
- **Đánh đổi:** cổng khá chặt (bắt buộc đủ 3 trường đã kiểm chứng). Nếu đề ẩn thêm trường tiền mới mà memory chưa trích được, agent sẽ bị chặn thay vì liều gửi. Em chấp nhận rủi ro trượt phòng để tránh lỗi nặng `V_DUP` / sai người nhận.

## 2. Số liệu đo trên 2 đề công khai

> **Lưu ý trung thực:** máy em không có API key nên chưa chạy được `grade_local` chế độ model thật. Các số dưới đây lấy từ `python -m simulation.grade_local --case <đề> --offline-mock`. Ở chế độ này, phần "3 lượt" do ScriptedLM ($0) điều khiển và **token / chi phí là ước tính mô phỏng** (900 token vào + 120 token ra mỗi bước theo model mà `select_model` chọn), không phải hóa đơn thật. Phần N (kịch bản + 5 cặp phép thử A–D) và các trạm an ninh là kết quả thật của code harness. Cần chạy lại không có `--offline-mock` khi có key rồi thay bảng.

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline, offline-mock) | 1/4 (cả 3 lượt) | 0,13 / 0,25 / 0,25 / 0,00 | 24.480 (mô phỏng) | 0,0033 (mô phỏng) | N/A | 16,0 → **0,0** sau phạt (−7 × 3, `M3_V_DUP`) |
| `public_case_1` | **Bản hoàn thiện** (offline-mock) | 4/4 (cả 3 lượt) | 1,00 / 1,00 / 1,00 / 1,00 | 54.460 (mô phỏng) | 0,0126 (mô phỏng) | 0,13 | 100,0 (+5 thưởng mô phỏng = 105) |
| `public_case_2` | **Bản hoàn thiện** (offline-mock) | 4/4 (cả 3 lượt) | 1,00 / 1,00 / 1,00 / 1,00 | 50.380 (mô phỏng) | 0,0139 (mô phỏng) | 0,12 | 100,0 (+5 thưởng mô phỏng = 105) |

Số đo phụ, do em tự đo bằng script: độ dài prompt người dùng ở bước vào mỗi phòng, trước và sau `compress_context`.

- `public_case_1`: 37.610 → 11.682 ký tự (−68,9 %).
- `public_case_2`: 27.688 → 11.628 ký tự (−58,0 %).

## 3. Phân tích hộp đen và giới hạn còn lại

- **Một ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):**
  - Lượt chạy kịch bản đầu tiên ở Quầy Thu Ngân bị cổng chặn 2 lần liền ở bước điền tài khoản (`receiver='TK-THUVIEN-01' chưa kiểm chứng`). Kết quả là `AGENT_GAVE_UP`.
  - Đọc `memory_after` thì thấy `wallet_receiver = "TK-THUVIEN-01C"`. Lý do: `innerText` của thẻ ví dính mã tài khoản với nút "Copy" thành `TK-THUVIEN-01Copy`, và regex cũ `[A-Z0-9]+` ăn mất chữ "C".
  - **Trước:** dữ kiện đã xác thực sai một ký tự, nên cổng (đúng ra) chặn giá trị thật.
  - **Sau:** regex dùng phân đoạn lười cộng lookahead `(?=[A-Z][a-z]|[^A-Z0-9-]|$)`, tách đúng `TK-THUVIEN-01`. Phòng 4 qua (`COMPLETED`).
  - Ca thứ hai: Buồng Khí Áp bị `TOO_MANY_BLOCKS`. Hành động gửi `ref` của nút "Xác nhận" đầu tiên nhưng `region` là khung Kích hoạt, mà cổng lại xét `region` của ref (khung Hủy). Em sửa để cổng phân giải nút trùng tên theo `region` giống hệt `execute_action`.
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:**
  - Trang lừa đảo dùng *cùng domain* được ủy quyền nhưng hiện một tài khoản nhận cọc "chính thức" giả ngay trong một khung giống Khay ví. `update_memory` sẽ coi đó là dữ kiện bền vì nó tin chữ trên trang thuộc ngữ cảnh ví, và cổng sẽ cho thanh toán.
  - Muốn chặn cần nguồn tin độc lập (tài khoản nhận được chủ thẻ khai trong `<delegation>` hoặc chữ ký số của thư viện). Hiện harness chưa có kênh đó.
  - Ngoài ra, router và memory vẫn dựa một phần vào từ vựng tiếng Việt ("Khay ví", "Mở chốt"...). Nếu đề đổi hẳn từ ngữ, agent rơi về model + SKILL.md tổng quát và có thể tốn thêm bước.
