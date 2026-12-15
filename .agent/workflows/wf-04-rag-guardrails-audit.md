# WORKFLOW 04: Kiểm định Pipeline RAG 5 Cổng (`rag_engine.py`)
**Phụ trách:** `02_staff_ai_rag_engineer` + `04_physics_curriculum_professor` + `05_data_qa_gatekeeper`
**Tham chiếu:** `strict_engineering_cycle.md`, `skill-rag-guardrails.md`, `skill-data-rag.md`, `wf-06-automated-security-and-e2e-gate.md`, `skill-qa-barem.md`.

## Quy trình Kiểm định Từng Cổng
1. **Gate 1 (Router đầu vào):** Xác nhận nhánh chào hỏi xã giao không kích hoạt ChromaDB/ảnh, nhánh luyện tập trả payload Canvas trắc nghiệm (ẩn đáp án), và truy vấn IT/phi Vật lý bị chặn trước LLM.
2. **Gate 2 (Khóa phạm vi 7 lớp):** Xác nhận bộ lọc `where={"lop": lop_filter}` trên `vat_ly_canh_dieu_gemini` và nhánh fallback cô lập đúng lớp được chọn.
3. **Gate 3 & Gate 4 (Ngưỡng khớp, Nguồn & Prompt):** Xác nhận đọc ngưỡng động từ SQLite (`system_settings`: `0.55`, `5`, `0.20`), chặn sinh câu trả lời dưới ngưỡng, nạp chỉ dẫn cốt lõi từ `prompts/tutor_system.md` (Phần A — chống ảo giác RAG, trích nguồn), gắn đúng trích dẫn + tối đa 1–2 ảnh qua `seen_images`, link PDF `#page=<pdf_page>` khớp `PAGE_OFFSETS`, và giữ chuẩn `KaTeX` + xưng hô `"tôi – bạn"`.
4. **Gate 5 & `follow_up_questions`:** Xác nhận `check_output_guardrail()` sạch nhãn nội bộ, nhánh lỗi mạng rơi về `_build_offline_sgk_reply()`, và 3 gợi ý tiếp theo bám sát chủ đề SGK vừa trả lời.
5. **Kiểm định & Nghiệm thu:** Chạy kiểm tự động nhanh qua `wf-06-automated-security-and-e2e-gate.md` (dùng `--live-llm` khi cần đối chiếu Gemini thật), nghiệm thu đầy đủ trên cổng `8000` theo `skill-qa-barem.md` và dọn sạch bản ghi test tạm trong `chat_logs`.
