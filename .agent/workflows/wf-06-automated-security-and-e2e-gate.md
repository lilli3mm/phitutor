# WORKFLOW 06: Cổng Kiểm Định Bảo Mật & Chạy Thử Tự Động
**Phụ trách:** `05_data_qa_gatekeeper.md` + `01_principal_backend_architect.md` + `02_staff_ai_rag_engineer.md`
**Tham chiếu:** `strict_engineering_cycle.md`, `skill-backend-architecture.md`, `skill-data-rag.md`, `skill-qa-barem.md`.

## Cách thực thi cổng tự động nhanh (Chỉ đọc — Không làm bẩn DB thật)
Chạy lệnh kiểm định trực tiếp từ thư mục gốc dự án trước mọi lần bàn giao:
```bash
python -m py_compile verify_system_gates.py
python -u verify_system_gates.py
```
- Thêm `--live-llm` khi cần đối chiếu trực tiếp phản hồi Gemini thật cho Gate 5, 6, 9, 13, 14.
- Thêm `--gates 1,2,3,4` (hoặc `--gates 5-9,13,14`) để lọc chạy nhanh các cổng cần kiểm tra.
- Thêm `--skip-browser` (hoặc `--fast`) để bỏ qua phần Chrome/Edge headless CDP ở Gate 10 và Gate 11 khi cần kiểm tra nhanh.

## 14 Cổng kiểm tra bắt buộc trong `verify_system_gates.py` (`ALL 14 GATES PASSED`)
1. **Gate 1 — Bảo mật RBAC:** Toàn bộ `/api/admin/*`, `/api/teacher/*`, `/api/benchmark/run`, `GET /api/feedback` trả `401`/`403` khi thiếu token hoặc dùng token `student` (chạy trên bản sao SQLite tạm).
2. **Gate 2 — Sạch LaTeX (`mmkg_dataset.json`):** `0` lệnh LaTeX trần ngoài cặp `$...$` / `$$...$$`.
3. **Gate 3 — Đường dẫn Ảnh & Tuyệt đối gốc `/`:** `0` link ảnh gãy (gồm cả `image_fixture` trong `tests/rag_edge_cases.json` nếu có) và `0` đường dẫn tĩnh/ảnh tương đối thiếu `/` hoặc `apiUrl(...)` trong `index.html`.
4. **Gate 4 — Luồng Chat Thống nhất & Phủ 7 Khối lớp (`6..12`):** `index.html` đi qua `/api/chat` (không gọi thẳng Google API), truy hồi/PDF/benchmark phủ đủ 7 khối lớp `6–12`, và kiểm tra schema/độ phủ 7 lớp cho `tests/*.json` (nếu tồn tại).
5. **Gate 5 — Chặn Hóa học & Sinh học (KHTN 6–9):** Trả `out_of_scope` với `0` trích dẫn và `0` ảnh.
6. **Gate 6 — Re-rank & Chống ảo giác ảnh User:** Top-1 chính xác và không bịa ảnh học sinh khi không tải ảnh lên.
7. **Gate 7 — Giao diện Học sinh & PDF Modal:** Reset `iframe` PDF modal, không lộ thuật ngữ kỹ thuật, ẩn menu giáo viên với học sinh.
8. **Gate 8 — Kho câu hỏi ≥ 2.000 & Lớp 6 sạch:** Đủ số lượng, đủ 3 dạng, sạch chính tả và ảnh tồn tại.
9. **Gate 9 — Chuẩn hóa Vật lý 6:** Nhận diện Vật lý 6, chặn Hóa 6 (Oxygen), đúng trích dẫn ảnh & gợi ý.
10. **Gate 10 — Mobile UI (`390×844`) & Sổ tay Lớp 6:** Topbar không đè, `#sidebar` thu gọn và Sổ tay Lớp 6 chuẩn.
11. **Gate 11 — Bảo vệ Lớp 12, Model Fallback & Admin 5 tab:** Cô lập Lớp 12, hỏi tóm tắt hợp lệ, fallback `>1` model và Admin UI `0` console error.
12. **Gate 12 — Sổ tay Công thức (`6–12`) & Sinh đề 7 khối lớp:** Đủ thẻ công thức, chuẩn tên Chương và `/api/quiz/filters` + `/api/quiz/generate` đạt cho cả 7 lớp.
13. **Gate 13 — Chuẩn hóa Vật lý Lớp 7:** Nhận diện Vật lý 7, chặn Hóa/Sinh 7, đủ 3 dạng đề & Sổ tay Lớp 7.
14. **Gate 14 — Chuẩn hóa Vật lý Lớp 8:** Nhận diện Vật lý 8, chặn Hóa/Sinh 8, đủ 3 dạng × 4 chương, chấm TLN & Sổ tay Lớp 8.

## Bước tiếp theo khi nghiệm thu phát hành
Sau khi đạt `14/14` cổng tự động ở trên, thực hiện kiểm thử thủ công/trình duyệt đầy đủ trên server cổng `8000` theo **`.agent/skills/skill-qa-barem.md`**.
