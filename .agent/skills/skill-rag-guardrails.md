# SKILL: Kiểm soát Đầu ra AI 5 Cổng (`rag_engine.py`)

## 1. Phạm vi tệp áp dụng
- `rag_engine.py` (pipeline tiếp nhận truy vấn, truy hồi ChromaDB, tạo sinh câu trả lời và gợi ý tiếp theo).
- Đọc cấu hình động từ `system_settings` theo chuẩn tham số tại `skill-backend-architecture.md` và tuân thủ schema dữ liệu/offset tại `skill-data-rag.md`.

## 2. Quy tắc & Điều kiện bắt buộc
- **Kiến trúc 5-Gate Output Control:**
  - **Gate 1 — Intent & Smalltalk Router:** Chào hỏi xã giao (`classify_social_greeting`) trả lời ngắn 1–2 câu thân thiện không truy vấn RAG/ảnh; mã lập trình/lạc đề (`check_input_guardrail`) từ chối ngay; yêu cầu luyện tập (`detect_interactive_quiz_intent`) trả payload Canvas trắc nghiệm (ẩn đáp án trước khi nộp).
  - **Gate 2 — All-Grade Scope Lock (Lớp 6–12):** Khi người dùng chọn lớp hoặc hỏi đích danh lớp `6..12`, lọc cứng `where={"lop": lop_filter}` trên `vat_ly_canh_dieu_gemini`, đồng thời áp dụng cùng bộ lọc cho nhánh fallback cục bộ và hậu kiểm chống rò rỉ chéo lớp.
  - **Gate 3 — Similarity & Source Verifier:** Chuẩn hóa `similarity_pct = round(max(0.0, min(1.0, score)) * 100)`. Đọc động từ `system_settings` theo đúng chuẩn thống nhất: `OUT_OF_SCOPE_THRESHOLD` (mặc định `0.55`, phạm vi `0.30–0.85`) và `RAG_TOP_K` (mặc định `5`, phạm vi `2–8`). Dưới ngưỡng (khi không có ảnh đính kèm) phải chặn LLM ngay; đính kèm tối đa 1–2 ảnh cùng bản ghi nguồn qua `seen_images` và tính trang PDF qua `resolve_textbook_pdf`.
  - **Gate 4 — Structured Pedagogical Prompt:** Đọc `RAG_TEMPERATURE` từ `system_settings` (mặc định `0.20`, phạm vi `0.0–0.5`); xưng `"tôi"` — gọi `"bạn"`, đi thẳng vào kiến thức SGK Cánh Diều chuẩn LaTeX (`$...$` / `$$...$$`).
  - **Gate 5 — Post-Check & Offline Fallback:** `check_output_guardrail()` gỡ bỏ nhãn hệ thống/bí mật rò rỉ; khi lỗi mạng/quota, tự động chuyển sang `_build_offline_sgk_reply()`.
- **Gợi ý tiếp theo (`follow_up_questions`):** Sinh đúng 3 câu hỏi tiếp theo bám sát chủ đề/bài học SGK vừa trả lời.

## 3. Điều cấm
- Cấm gán cứng tham số mặc định lệch chuẩn (`OUT_OF_SCOPE_THRESHOLD = 0.55`, `RAG_TOP_K = 5`, `RAG_TEMPERATURE = 0.20`).
- Cấm tự chèn câu hỏi trắc nghiệm lạc đề khi học sinh đang hỏi lý thuyết, hoặc đính kèm ảnh/trích dẫn khi truy vấn bị chặn `out_of_scope`.
- Cấm cắt ghép `follow_up_questions` từ caption mô tả ảnh crop hoặc mã STT.
- Cấm trộn kiến thức Hóa học/Sinh học (KHTN 6–9) hoặc bộ sách ngoài Cánh Diều vào câu trả lời.
