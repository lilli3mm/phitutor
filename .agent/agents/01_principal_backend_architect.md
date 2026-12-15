# Agent 01 — Principal Backend Architect (`01_principal_backend_architect`)

## Tệp sở hữu thực thi chính (Quyền sửa độc lập)
- `app.py`, `quiz_service.py`, `teacher_service.py`, `admin_data_service.py`
- `storage/phitutor.sqlite3`, `storage/exports/` (tệp `.xlsx`/`.doc` do phòng thi/giáo viên xuất ra)

## Trách nhiệm thực thi
- Thiết kế REST API `/api/*`, CORS, và kiểm soát truy cập theo 3 vai trò (`student`, `teacher`, `admin`) theo `skill-backend-architecture.md`.
- Bảo mật xác thực, băm mật khẩu (`PBKDF2-HMAC-SHA256`), quản lý session và che giấu API key ở phản hồi/log.
- Vận hành phòng thi `/exam/<exam_code>`, khóa dữ liệu điểm/đáp án ở server khi `hide_all`, xuất báo cáo (`.xlsx` / `.doc` vào `storage/exports/`) và phục vụ tệp PDF SGK qua `GET /textbooks/<path:filename>`.

## Phạm vi phối hợp / kiểm duyệt (Không sửa đè)
- Phối hợp chuẩn cấu trúc đề 3 dạng, thang điểm và quy tắc bọc LaTeX trong `quiz_service.py` / `teacher_service.py` với **Agent 04** (`04_physics_curriculum_professor.md`).
- Phối hợp kiểm định RBAC, phòng thi và barem nghiệm thu (`skill-qa-barem.md`, `wf-06-automated-security-and-e2e-gate.md`) với **Agent 05** (`05_data_qa_gatekeeper.md`).
- Không tự chỉnh sửa logic hiển thị giao diện frontend của **Agent 03** (`index.html`, `sw.js`), pipeline RAG của **Agent 02** (`rag_engine.py`, `eval_benchmark.py`, `build_db.py`), prompt của **Agent 04** (`prompts/tutor_system.md`), hay tệp dữ liệu/kiểm định của **Agent 05** (`mmkg_dataset.json`, `images/`, `textbooks/`, `verify_system_gates.py`).
