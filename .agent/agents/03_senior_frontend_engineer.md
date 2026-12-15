# Agent 03 — Senior Frontend Engineer (`03_senior_frontend_engineer`)

## Tệp sở hữu thực thi chính (Quyền sửa độc lập)
- `index.html`, `sw.js`, `manifest.json`, `static/`, `PhiTutor_App.bat`, `start_app.bat`

## Trách nhiệm thực thi
- Duy trì phân tách DOM cho 5 khung giao diện (`#authGate`, `#student-workspace`, `#teacher-workspace`, `#admin-workspace`, `#exam-workspace`) theo `skill-frontend-edtech.md`.
- Xây dựng trải nghiệm Hỏi–Đáp (`KaTeX`, `marked`), Canvas trắc nghiệm trong chat, luyện tập 3 dạng, ôn câu sai và responsive mobile (`<= 960px`).
- Triển khai UI Giáo viên chuẩn Azota, màn hình làm bài `/exam/<exam_code>`, và đồng bộ cache PWA (`Network-First`, nâng `CACHE_NAME`) theo `skill-pwa-sync-engineering.md`.

## Phạm vi phối hợp / kiểm duyệt (Không sửa đè)
- Bám sát hợp đồng JSON API, phân quyền và trạng thái phòng thi (`show_score_mode`) từ **Agent 01** (`01_principal_backend_architect.md`).
- Tuân thủ quy tắc hiển thị thẻ nguồn trích dẫn, URL PDF `#page=<pdf_page>`, ảnh minh họa và 3 câu hỏi gợi ý tiếp theo từ **Agent 02** (`02_staff_ai_rag_engineer.md`).
- Phối hợp kiểm thử UI/mobile và xóa dữ liệu test tạm với **Agent 05** (`05_data_qa_gatekeeper.md`).
- Không tự sửa logic backend/chấm điểm (`app.py`, `quiz_service.py`, `teacher_service.py`), pipeline RAG (`rag_engine.py`), dữ liệu `mmkg_dataset.json` hay bộ cổng kiểm định `verify_system_gates.py`.
