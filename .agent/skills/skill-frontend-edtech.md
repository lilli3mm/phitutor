# SKILL: Frontend UI/UX & EdTech (`index.html`)

## 1. Phạm vi tệp áp dụng
- Giao diện đơn trang `index.html`.
- Quy tắc cache PWA, phiên bản `CACHE_NAME` và đường dẫn gốc `/` áp dụng đồng thời theo `skill-pwa-sync-engineering.md`.

## 2. Quy tắc & Điều kiện bắt buộc
- **Cổng Đăng nhập (`#authGate`) & Cách ly 5 Không gian:**
  - `#authGate` chỉ hiển thị 2 lựa chọn tự đăng nhập/đăng ký (`Học sinh`, `Giáo viên`); tài khoản `admin` tự định tuyến sang `#admin-workspace` (`/admin`).
  - Tại một thời điểm chỉ **1 trong 5 container** hiển thị (`#authGate`, `#student-workspace`, `#teacher-workspace`, `#admin-workspace`, `#exam-workspace`); 4 container còn lại bắt buộc `display: none`.
- **Học sinh (`#student-workspace`) & Giáo viên (`#teacher-workspace`):**
  - Render công thức Vật lý (`$...$`, `$$...$$`) qua `KaTeX` + Markdown GFM qua `marked.js`.
  - Thẻ trích dẫn hiển thị **Môn · Bộ sách · Lớp · Chương · Bài · Trang** kèm nút mở `<iframe id="pdfViewerFrame">` tới `/textbooks/<encoded_file>#page=<pdf_page>`.
  - Canvas trắc nghiệm trong chat cho phép chọn `A/B/C/D` trực tiếp và ẩn đáp án/giải thích trước khi nộp; duy trì 3 gợi ý tiếp theo sát bài học, nút `👍`/`👎` và Drawer mobile (`<= 960px`).
  - Tab `#view-quiz` hỗ trợ 3 dạng câu hỏi thật, liệt kê bài cần ôn lại và ôn câu sai.
  - Giáo viên chọn bắt buộc 1 Khối lớp (`6–12`) → Chương → Bài (checkbox), trộn `1–24` mã đề, cân bằng 3 mức độ, cấu hình `show_score_mode` chuẩn Azota, sao chép link `/exam/<exam_code>` 1 chạm và xuất `.xlsx` / `.doc`.
- **Văn phong giao diện:** Xưng `"tôi"` — gọi `"bạn"`.

## 3. Điều cấm
- Cấm hiển thị nút dùng thử khách, mật khẩu mẫu, cảnh báo kỹ thuật thiếu Client ID, hoặc nút/lối vào Admin trong giao diện Học sinh/Giáo viên.
- Cấm gọi `"học sinh mặc định"` hoặc để lộ tên biến/thuật ngữ nội bộ (`legacy`, `N/A`, `null`, `undefined`, tên cột DB) trên giao diện người dùng.
- Cấm gọi thẳng Google API từ trình duyệt (mọi luồng hỏi đáp phải đi qua `/api/chat`).
