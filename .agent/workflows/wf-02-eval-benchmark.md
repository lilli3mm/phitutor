# WORKFLOW 02: Đánh giá Chất lượng & Xuất Báo cáo Excel
**Phụ trách:** `02_staff_ai_rag_engineer` + `05_data_qa_gatekeeper`
**Tham chiếu:** `strict_engineering_cycle.md` (Quy tắc 1, 4, 5), `skill-eval-metrics.md`.

## Các bước thực hiện
1. **Kiểm tra khóa AI & Fallback:** Xác nhận `.env` có `GEMINI_API_KEY`; nếu thiếu hoặc lỗi `OPENROUTER_API_KEY` cho `qwen/qwen3.6-27b`, kích hoạt tự động **Gemini Cross-Judge** theo `skill-eval-metrics.md`.
2. **Nạp tập mẫu thật:** Đọc tối thiểu 50–60 truy vấn thật từ `eval_samples` trong `mmkg_dataset.json` (phủ đủ 7 lớp `6–12`).
3. **Chạy Benchmark 5 chỉ số:** Gọi `POST /api/benchmark/run` (hoặc `python eval_benchmark.py --mode full`) trên `vat_ly_canh_dieu_gemini` để tính `Hit Rate@5`, `MRR`, `Semantic_Similarity_Pct`, `Accuracy_Faithfulness_Pct`, `Overall_Feasibility_Pct`.
4. **Xuất & Đối chiếu Báo cáo:** Kiểm tra 2 sheet (`Summary`, `Details`) trong `storage/exports/evaluation_report.xlsx` và hiển thị nhãn tiếng Việt sạch trên Tab 5 Admin (`#dm-logs`).
5. **Xác minh Endpoint:** Đảm bảo `GET /api/benchmark/export` trả về file `.xlsx` hợp lệ (`HTTP 200`).
