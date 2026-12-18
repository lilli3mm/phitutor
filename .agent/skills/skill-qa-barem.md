# SKILL: QA Gatekeeper & Nghiệm thu Hồi quy 7 Khối lớp

## 1. Phạm vi tệp áp dụng
- `verify_system_gates.py`, `audit_dataset.py`, `master_question_report.py`
- Dữ liệu & hạ tầng kiểm định: `mmkg_dataset.json`, `images/`, `textbooks/`, `chroma_db/`, `storage/phitutor.sqlite3`
- Báo cáo chung & Excel theo dõi lỗi câu hỏi Lớp 6–12 (cập nhật nối tiếp tại chỗ): `storage/reports/tong_hop_cau_hoi_chatbot_L6_12.json`, `storage/reports/bao_cao_tong_hop_cau_hoi_chatbot_L6_12.pdf`, `storage/exports/tong_hop_cau_hoi_can_ra_soat_L6_12.xlsx`
- Server kiểm thử thực tế tại `http://127.0.0.1:8000` (dành cho `05_data_qa_gatekeeper`).
- *Tách vai trò:* Công thức 5 chỉ số định lượng, AI Judge fallback và xuất báo cáo `evaluation_report.xlsx` thuộc `skill-eval-metrics.md`, không trùng lặp tại đây.

## 2. Quy tắc & Điều kiện bắt buộc
- **Chuẩn đạt bộ dữ liệu (Lớp 6–12):**
  - Một khối lớp chỉ được đánh dấu **`Đạt`** khi có **$\ge 80$ câu hỏi thực tế** VÀ **đủ cả 3 dạng** (`trac_nghiem > 0`, `dung_sai > 0`, `tra_loi_ngan > 0`). Thiếu số lượng hoặc dạng nào phải cảnh báo rõ.
  - Đủ 9 trường metadata chuẩn Unicode NFC; ảnh trong `images/` dùng ASCII slug sạch và `0` link ảnh gãy.
- **Checklist nghiệm thu hồi quy hợp nhất (trên `http://127.0.0.1:8000`):**
  1. *Biên dịch & Cổng kiểm định tự động:* Vượt qua `python -m py_compile` cho mọi `.py` bị sửa, `node --check` cho `sw.js` + JS tách từ `index.html`, và chạy `wf-06-automated-security-and-e2e-gate.md` (`python -u verify_system_gates.py --quick` mặc định; chỉ chạy đủ `17/17` cổng khi tách `index.html`, đổi lớn lõi RAG/SQLite hoặc nghiệm thu phát hành).
  2. *Hồi quy 7 Khối lớp (`6 -> 12`):* `/api/textbooks/resolve` và `/api/retrieve` từng lớp `6..12` phải khớp `PAGE_OFFSETS` (`HTTP 200`), trả link `#page=<pdf_page>` đúng và cô lập khối lớp (`0` rò rỉ chéo lớp/ảnh).
  3. *Chặn Xã giao & Ngoài phạm vi:* Chào hỏi ngắn (`"xin chào"`, `"chào bạn"`) trả lời tự nhiên 1–2 câu không bung RAG/ảnh; mã lập trình hoặc ngoài Vật lý bị chặn (`out_of_scope`) dưới ngưỡng `OUT_OF_SCOPE_THRESHOLD` (mặc định `0.55`, phạm vi `0.30–0.85`).
  4. *Phân quyền & Phòng thi Azota:* Tách biệt 3 vai trò (`student`, `teacher`, `admin`), `/api/admin/*` & `/api/teacher/*` chặn request không có token (`401`/`403`); thí sinh nộp bài `/exam/<exam_code>` ở chế độ `hide_all` không lộ điểm/đáp án; dọn sạch bản ghi test tạm trong SQLite.
  5. *An toàn & Giao diện:* `0` console error trên trình duyệt, `0` lộ bí mật (`GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `credentials.json`).

## 3. Điều cấm
- Cấm dùng dữ liệu giả, sửa bài kiểm tra hoặc nới lỏng ngưỡng/điều kiện kiểm định để ép kết quả `PASS`.
- Cấm kết luận hoàn thành chỉ dựa trên đọc mã nguồn khi chưa chạy kiểm chứng thực tế sau lần sửa cuối.
- Cấm để sót dữ liệu test tạm trong `storage/phitutor.sqlite3` sau khi nghiệm thu.
