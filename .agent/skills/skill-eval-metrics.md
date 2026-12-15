# SKILL: Evaluation & Benchmark Metrics (`phitutor`)

## 1. Phạm vi tệp áp dụng
- `eval_benchmark.py`
- Endpoint `/api/benchmark/*` và `/api/judge/evaluate` trong `app.py`
- Đầu ra đánh giá: `storage/exports/evaluation_report.xlsx` và `storage/exports/latest_eval_summary.json`
- Dữ liệu đầu vào benchmark: tập mẫu `eval_samples` trong `mmkg_dataset.json` (tối thiểu `50–60` mẫu phủ đủ Lớp `6–12`).
- *Tách vai trò:* Việc kiểm toán toàn kho câu hỏi (`>= 80` câu/lớp) và checklist nghiệm thu UI/RBAC thuộc `skill-qa-barem.md`, không trùng lặp tại đây.

## 2. Quy tắc & Điều kiện bắt buộc
- **Công thức 5 chỉ số định lượng:**
  - `Hit Rate@5 (%) = (1 / N) * sum(rank_i <= 5) * 100`
  - `MRR = (1 / N) * sum(1 / rank_i)` (`0` nếu trượt Top-5)
  - `Semantic_Similarity_Pct (%)`: độ tương đồng cosine giữa embedding đáp án chuẩn SGK và câu trả lời sinh ra (`0–100%`).
  - `Accuracy_Faithfulness_Pct (%) = ((score_1..5 - 1) / 4) * 100` (AI Judge chấm thang `1–5`).
  - `Overall_Feasibility_Pct (%) = 0.4 * Semantic_Similarity_Pct + 0.6 * Accuracy_Faithfulness_Pct`.
- **Cơ chế Fallback AI Judge:** Khi chạy benchmark hoặc `/api/judge/evaluate`, ưu tiên OpenRouter (`qwen/qwen3.6-27b`) nếu có `OPENROUTER_API_KEY`; nếu thiếu hoặc gặp lỗi (`429`, `503`, timeout), tự động chuyển sang **Gemini Cross-Judge** bằng `GEMINI_API_KEY` phía server.
- **Chuẩn xuất Excel:** Xuất `storage/exports/evaluation_report.xlsx` gồm đúng 2 sheet (`Summary`, `Details`) kèm nhãn tiếng Việt sạch.

## 3. Điều cấm
- Cấm bịa đặt số liệu đánh giá, làm tròn khống chỉ số hoặc tự sinh mẫu `eval_samples` giả.
- Cấm trả về nhãn lỗi thiếu API key giả khi server đã cấu hình `GEMINI_API_KEY` cho nhánh Cross-Judge.
- Cấm thay đổi công thức trọng số `0.4 / 0.6` hoặc gộp logic nghiệm thu dữ liệu/giao diện của `skill-qa-barem.md` vào tệp này.
