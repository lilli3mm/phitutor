# WORKFLOW: Chu trình Kỹ thuật Nghiêm ngặt
Nguồn chuẩn duy nhất cho **5 Quy tắc Bất di bất dịch** và chu trình thực thi cho mọi thay đổi trên **PhiTutor**.

## Phần A — 5 Quy tắc Bất di bất dịch
1. **Zero Hallucination:** Tuyệt đối không dùng AI tự sinh câu hỏi, đáp án, trích dẫn trang hay số liệu giả; thiếu dữ liệu hoặc PDF thì báo rỗng rõ ràng; chỉ báo cáo kết quả test đã chạy sau lần sửa cuối cùng.
2. **Strict Role Isolation:** Tại một thời điểm chỉ 1 trong 5 container hiển thị (`#authGate`, `#student-workspace`, `#teacher-workspace`, `#admin-workspace`, `#exam-workspace`); không lộ nút/API quản trị cho Học sinh/Giáo viên; khóa điểm/đáp án ở server khi phòng thi bật `hide_all`.
3. **All-Grade Parity:** Mọi bộ lọc truy xuất, hiệu chuẩn `PAGE_OFFSETS` 7 file PDF và kiểm soát đầu ra áp dụng đồng nhất cho đủ 7 khối lớp `6–12`, cô lập đúng khối lớp được chọn.
4. **Clean UI Copy:** Văn phong ngắn gọn, tự nhiên, chuẩn sư phạm tiếng Việt; cấm lộ tên biến/thuật ngữ nội bộ (`legacy`, `N/A`, `null`, `undefined`, tên cột DB) trên giao diện người dùng.
5. **Mandatory Verification (Phân tầng Gate):** Trước khi bàn giao bắt buộc vượt qua `python -m py_compile`, `node --check` (trên `sw.js` + JS trong `index.html`), tăng version `CACHE_NAME` trong `sw.js` theo `skill-pwa-sync-engineering.md` (nếu sửa frontend), và mặc định chạy `python -u verify_system_gates.py --quick` (~1,1 giây). **CẤM** chạy đủ 17 gates (`verify_system_gates.py`) ở các lượt sửa thông thường; chỉ chạy đủ 17 gates khi (a) tách `index.html` thành nhiều tệp, (b) thay đổi lớn lõi RAG/SQLite, hoặc (c) người dùng yêu cầu rõ *"chạy đủ 17 gates"*.

## Phần B — Chu trình Thực thi 5 Bước
1. **Định vị thẳng (Bỏ đóng vai tuần tự):** Tra bảng định tuyến trong `GEMINI.md` và tọa độ trong `CODE_MAP.md` để xác định vùng sửa; không tự tạo hội thoại đóng vai qua lại giữa 5 agent và không tự mở đọc lại `ARCHITECTURE.md`, `FEATURE_MAP.md`, `LIVE_PROGRESS.md` trừ khi được yêu cầu.
2. **Đọc Hiện trạng Thật:** Đọc trực tiếp đoạn code và dữ liệu liên quan (`mmkg_dataset.json`, SQLite, `textbooks/`, `sw.js`), không suy đoán từ trí nhớ.
3. **Sửa Tối giản & An toàn:** Vá đúng phần cần thiết trên kiến trúc hiện có, tuân thủ Quy tắc 1–4.
4. **Kiểm chứng & Rà quét liên hoàn:** Thực hiện đầy đủ Quy tắc 5, chạy `wf-06-automated-security-and-e2e-gate.md`, checklist nghiệm thu tại `skill-qa-barem.md`, và bắt buộc thực hiện **Ripple Scan** (Mục 7 của `GEMINI.md`) để tự động đồng bộ các tệp điều phối/tài liệu liên quan trong phạm vi cho phép khi phát hiện lệch pha.
5. **Bàn giao Trung thực & Báo cáo Tác động Chéo:** Chỉ nêu tệp, endpoint, số liệu và kết quả test đã quan sát trực tiếp sau lần sửa cuối; bắt buộc kèm mục **Rà soát ảnh hưởng chéo** (các tệp đã rà/đồng bộ cùng và điểm lệch pha còn tồn đọng ở vùng khóa cứng nếu có), và hoàn tất đủ 4 mục trong **Quy chuẩn Tự động Đồng bộ sau mọi thay đổi** của `GEMINI.md`.
