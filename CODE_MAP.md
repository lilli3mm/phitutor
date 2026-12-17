# CODE_MAP.md — Bản đồ Mỏ neo Toàn dự án PhiTutor

> **Mục đích:** Định vị nhanh theo **Tên hàm / Class / ID + Dải dòng** (không đọc cả tệp lớn).
> **Cập nhật lần cuối:** 17/12/2026 (dùng `.agent/workflows/sync-map.md` để đồng bộ lại sau khi sửa lớn).

---

## 1. Frontend SPA (`index.html` — 14.418 dòng)

* **Tỷ trọng:** JavaScript `9.464` dòng (`80,45%`) | HTML khung `1.319` dòng (`11,21%`) | CSS `<style>` `981` dòng (`8,34%`).
* **Thẻ `<style>` & `<script>`:**
  * `<style>` #1 (`<head>`): `L24–L1004` (`981` dòng).
  * `<script>` #1–#4 (CDN `<head>`): `katex.min.js` (`L20`, `defer`), `auto-render.min.js` (`L21`, `defer`), `marked.min.js` (`L22`), `mammoth.browser.min.js` (`L23`, `defer`).
  * `<script>` #5 (inline cuối `<body>`): `L2303–L11762` (`9.460` dòng).
  * **Template server (`{{ }}` / `{% %}`):** `0` kết quả Jinja2 (25 dòng `{{`/`}}` đều là LaTeX trong `KNOWLEDGE_BASE`).

### 1.1. Mỏ neo HTML (`L1008–L2301`)
| Thành phần / ID | Dải dòng | Thành phần / ID | Dải dòng |
| :--- | :---: | :--- | :---: |
| `#authGate` | `L1008–L1112` | `#confidencePanel` | `L1541–L1553` |
| `#student-workspace` | `L1115–L1555` | `#admin-workspace` | `L1559–L1765` |
| `#sidebar` | `L1119–L1189` | `#teacher-workspace` | `L1775–L1955` |
| `.topbar`, `#gradePopover` | `L1199–L1266` | `#exam-workspace` | `L1959–L1978` |
| `#view-chat` (`#chatBox`, `.composer-wrap`) | `L1269–L1323` | `settingsModal`, `driveBrowserModal` | `L1948–L2053` |
| `#view-handbook` | `L1326–L1387` | `guideModal`, `studentProgressModal` | `L2056–L2150` |
| `#view-quiz` | `L1390–L1508` | `examSubmitConfirmModal`, `feedbackReportModal` | `L2153–L2200` |
| `#quickHandbookDrawer` | `L1512–L1537` | `learnerOnboardingModal`, `promptSamplesModal`, `pdfViewerModal` | `L2215–L2301` |

### 1.2. Mỏ neo JavaScript (`L2303–L11762`)
| Cụm hàm / Biến chính | Dải dòng |
| :--- | :---: |
| `KNOWLEDGE_BASE` (dữ liệu công thức 6–12) | `L2304–L2909` |
| Guard `file://`, `API_BASE`, `apiFetch`, `retrieveTopK`, `state`, `loadScopedConversations` | `L2910–L3487` |
| `showToast`, `syncUIState`, `selectGrade`, `switchMainView`, `openTextbookPdf`, `openModal` | `L3488–L4148` |
| `processAttachedFile`, `openGoogleDrivePicker`, `toggleVoiceInput`, `openStudentProgressModal` | `L4149–L4809` |
| `renderQuickPalette`, `renderPersonalHandbook`, `formatPersonalNoteContent`, `renderQuickHandbookDrawerBody`, `renderFormulaCards` | `L5850–L6450` |
| `renderConversationMessages`, `sanitizeMarkedHtml`, `renderSafeMarkdown`, `typesetMath` | `L6450–L6800` |
| `showWelcomeCard`, `renderChatQuizCanvasHtml`, `checkSingleChatQuizQuestion`, `appendMessage`, `editUserMessage`, `sendMessage` | `L6800–L8350` |
| `saveSettingsAndProfile`, `renderDataMiningModal`, `renderPromptPickerHtml` | `L8350–L8750` |
| `showAuthGate`, `switchRole`, `applyRolePermissions`, `handleGateLogin`, `chooseOnboardingGrade` | `L8750–L9500` |
| `renderConfidenceDrawer`, `triggerIndependentJudgeAsync`, `buildFollowUpSuggestions`, `submitMessageFeedback`, `openFeedbackReportModal` | `L9500–L10280` |
| `initQuizView`, `renderQuizStatsSummary`, `onQuizCountModeChange`, `startGeneratedQuiz`, `renderQuizQuestions`, `submitCurrentQuiz`, `renderWeakClustersAndWrongList`, `updatePracticeScoreTrackingCard` | `L10280–L11200` |
| `runServerBenchmark`, `renderFeedbackTables`, `runDatasetSync`, `loadAdminUsers`, `saveAdminModelConfig` | `L11200–L12000` |
| `initTeacherFilters`, `setVariantsByClassSize`, `handleTeacherCustomExamUpload`, `generateTeacherExamSet`, `renderTeacherPapersPreview`, `publishTeacherExamLink`, `saveTeacherClassRoster`, `loadTeacherExamsList`, `toggleTeacherAiPopup` | `L12000–L13500` |
| `startOnlineExamMode`, `beginOnlineExamAttempt`, `renderActiveExamQuestions`, `updateOnlineExamTracker`, `jumpToNextUnansweredExamQuestion`, `requestSubmitOnlineExam`, `submitOnlineExam` | `L13500–L14200` |
| `saveChatInputDraft`, `restoreLocalDraftsIfAny`, Bootstrap & đăng ký `/sw.js` | `L14200–L14418` |

### 1.3. 6 điểm bẫy kỹ thuật khi tách `index.html`
1. `app = Flask(__name__, static_folder=BASE_DIR)` (`app.py:L100`) ánh xạ `/static/<file>` vào `BASE_DIR/<file>` thay vì `BASE_DIR/static/`.
2. `180` inline `on*=` handlers (`onclick=`, `onchange=`, `onsubmit=`) đòi hỏi hàm nằm trên `window.*` (không dùng ES Module thô).
3. Biến toàn cục (`state`, `API_BASE`, `KNOWLEDGE_BASE`) dùng chung xuyên workspace; `app-bootstrap.js` (`L11715–L11761`) phải nạp cuối cùng.
4. `sw.js` (`CACHE_NAME = "phitutor-v29"`): khi tách CSS/JS cần thêm vào `APP_SHELL_URLS` và tăng `CACHE_NAME`.
5. `marked.min.js` (`L22`) không có `defer`, còn `katex`/`auto-render`/`mammoth` có `defer`.
6. `KNOWLEDGE_BASE` (`606` dòng) nên tách trước; đồng thời rà lại assertion trong `verify_system_gates.py`.

---

## 2. Backend Python (`*.py`)

### 2.1. `app.py` (1.871 dòng)
* **Khởi tạo & CORS:** `app = Flask(__name__, static_folder=BASE_DIR)` (`L100`), `add_cors_headers` (`L106–L115`), `require_admin` (`L189–L199`), `require_teacher_or_admin` (`L202–L212`).
* **Giao diện & Tài nguyên tĩnh:** `serve_index` (`/`, `/chat`, `/teacher`, `/admin` `L230–L231`), `serve_exam_page` (`/exam/<exam_code_id>` `L235–L236`), `serve_manifest` (`L240–L243`), `serve_sw` (`L247–L253`), `serve_sgk_images` (`L293–L294`), `serve_textbooks_pdf` (`L298–L300`).
* **Textbook & RAG/Chat:** `api_textbooks_resolve` (`L304–L308`), `api_textbooks_page` (`L312–L359`), `api_textbooks_page_image` (`L363–L395`), `api_judge_evaluate` (`L399–L439`), `health_check` (`L443–L453`), `chat_endpoint` (`L457+`, hỗ trợ `role="teacher"` qua `_answer_teacher_assistant`), `chat_log_endpoint` (`L527–L555`), `retrieve_endpoint` (`L559–L576`).
* **Benchmark & Quiz:** `benchmark_latest` (`L581–L620`), `benchmark_run` (`L625–L645`), `benchmark_export` (`L650–L660`), `quiz_filters_endpoint` (`L664–L665`), `prompt_samples_endpoint` (`L669–L670`), `quiz_generate_endpoint` (`L674–L685`), `quiz_submit_endpoint` (`L689–L714`), `quiz_wrong_questions_endpoint` (`L718–L728`).
* **Feedback & Auth:** `feedback_endpoint` (`L732–L791`), `feedback_update_endpoint` (`L795–L809`), `chat_sessions_endpoint` (`L940–L954`), `auth_register_endpoint` (`L958–L979`), `auth_login_endpoint` (`L983–L1011`), `auth_me_endpoint` (`L1020–L1030`), `auth_grade_endpoint` (`L1070–L1088`), `auth_google_endpoint` (`L1092–L1117`).
* **Admin & Teacher & Exam:** `admin_stats_endpoint` (`L1157–L1162`), `admin_sync_dataset_endpoint` (`L1167–L1199`), `admin_settings_endpoint` (`L1305–L1309`), `admin_users_endpoint` (`L1314–L1331`), `admin_models_endpoint` (`L1446–L1535`), `teacher_exams_generate_endpoint` (`L1580–L1582`), `teacher_exams_publish_endpoint` (`L1587–L1606`), `teacher_classes_endpoint`, `teacher_classes_parse_excel_endpoint` (`/api/teacher/classes/parse-excel`), `teacher_room_status_endpoint` (`/api/teacher/exams/<id>/room-status`), `teacher_room_attempt_action_endpoint` (`/api/teacher/exams/<id>/attempt-action`), `teacher_export_scores_xlsx_endpoint`, `teacher_profile_endpoint` (`/api/teacher/profile`), `student_exam_get_endpoint`, `student_exam_start_endpoint`, `student_exam_event_endpoint` (`/api/exam/<id>/event`), `student_exam_submit_endpoint`, `student_exam_result_endpoint`.

### 2.2. `rag_engine.py` (5.731 dòng)
* **System Prompt & Chroma:** `load_tutor_system_instruction` (`L96–L129`), `rebind_chroma_collections` (`L289–L305`), `get_legacy_collection` (`L308–L312`), `_get_gemini_collection` (`L2836–L2843`), `ensure_gemini_collection` (`L2870–L2961`).
* **Guardrails & Ý định:** `_detect_syllabus_summary_query` (`L218–L267`), `_is_non_physics_khtn_query` (`L1144–L1207`), `_is_physics_record` (`L1216–L1244`), `_detect_unsafe_physics_experiment` (`L1284+`), `check_input_guardrail` (`L1333+`), `check_output_guardrail` (`L1416+`), `classify_social_greeting` (`L1447+`), `_is_physics_or_greeting` (`L1473+`), `_is_roleplay_answer_trap_with_physics` (`L2036+`), `detect_interactive_quiz_intent` (`L4592+`).
* **Trang SGK & Ảnh:** `extract_requested_page_and_grade` (`L1419–L1449`), `init_textbook_page_offsets` (`L1608–L1641`), `compute_exact_pdf_page` (`L2546–L2630`), `resolve_textbook_pdf` (`L2633–L2651`), `_is_mismatched_crop_image` (`L2714–L2727`), `_find_crop_images` (`L2730–L2749`), `_should_attach_sgk_image_for_chat` (`L4317–L4361`).
* **Truy hồi, Re-rank, Offline & LLM:** `_rerank_physics_candidates` (`L2180–L2451`), `_offline_keyword_search_dataset` (`L2453+`), `retrieve_context` (`L3223+`), `route_phitutor_query` (`L3910+`), `_generate_with_retry` (`L4032+`), `_build_offline_sgk_reply` (`L4236+`), `ask_physics_bot` (`L4814+`).

### 2.3. `quiz_service.py` (3.561 dòng)
* **SQLite & Auth:** `init_sqlite` (`L458–L736`), `register_student` (`L2389–L2489`), `login_student` (`L2492–L2624`), `auth_verify_session` (`L2648–L2708`), `admin_login` (`L2978–L3025`), `teacher_login` (`L3052–L3128`).
* **Lọc, Sinh đề & Chấm điểm:** `get_quiz_filters` (`L1023–L1139`), `generate_quiz` (`L1142–L1277`), `get_chapter_prompt_samples` (`L1280–L1366`), `_grade_short_answer` (`L1504–L1623`), `_grade_single` (`L1626–L1656`), `submit_quiz` (`L1659–L1776`), `get_wrong_questions_and_history` (`L1779–L1927`).
* **Feedback & Settings:** `save_feedback` (`L2026–L2080`), `get_feedback_logs` (`L2161–L2252`), `get_rag_runtime_settings` (`L3257–L3284`), `set_rag_runtime_settings` (`L3287–L3313`).

### 2.4. `teacher_service.py` (2.104 dòng) & `admin_data_service.py` (1.021 dòng)
* `teacher_service.py`: `_filter_teacher_pool` (hỗ trợ đa chương/đa bài), `_select_questions_by_matrix`, `generate_teacher_exams`, `check_teacher_pool_capacity`, `generate_ai_draft_question`, `save_teacher_batch`, `list_teacher_batches`, `reopen_teacher_batch`, `generate_backup_batch_exam`, `publish_teacher_exam`, `set_teacher_exam_room_status`, `teacher_room_attempt_action`, `record_exam_client_event`, `submit_published_exam`, `list_teacher_classes` / `upsert_teacher_class` / `delete_teacher_class` / `parse_teacher_class_excel` (đa sheet, 25 dòng đầu, `student_uid` cố định), `list_teacher_exams_and_submissions`, `export_exam_scores_xlsx`, `get_teacher_profile` & `save_teacher_profile`, `build_exam_word_doc_bytes`, `parse_uploaded_teacher_exam`.
* `exam_shuffle_core.py`: `stratified_sample_questions`, `build_exam_variant`, `is_position_dependent_option`, `should_lock_ds_suborder`, `grade_dung_sai`, `grade_short_answer`, `estimate_exam_minutes`, `scan_missing_image_position_phrases`.
* `admin_data_service.py`: `get_admin_stats` (`L205–L397`), `list_chat_logs` (`L400–L446`), `sync_dataset` (`L484–L711`), `export_user_data_xlsx` (`L714–L807`), `sync_activity_to_google_sheet` (`L880+`), `trigger_google_sheet_sync_async` (`L1000+`).

### 2.5. `verify_system_gates.py` (3.702 dòng) & Các script khác
* `verify_system_gates.py`: `check_gate_1_rbac` (`L224–L583`) → `check_gate_17_grade11_standardization` (`L3053–L3433`); `_run_quick_core_checks` (chế độ `--quick`), `main` (cuối tệp).
* **10 gates phụ thuộc `index.html`:** `check_gate_3_images`, `check_gate_4_unified_chat_and_7_grades`, `check_gate_7_student_ui_and_pdf_modal`, `check_gate_10_mobile_ui_and_handbook_g6`, `check_gate_12_handbook_and_quiz_7_grades`, `check_gate_13_grade7_standardization`, `check_gate_14_grade8_standardization`, `check_gate_15_grade9_standardization`, `check_gate_16_grade10_standardization`, `check_gate_17_grade11_standardization`.
* Script phụ: `master_question_report.py` (`1.523` dòng), `load_exam_reference_bank.py` (`713` dòng), `eval_benchmark.py` (`684` dòng), `audit_dataset.py` (`501` dòng), `import_excel_to_dataset.py` (`290` dòng), `build_db.py` (`288` dòng), `roleplay_tracer.py` (`228` dòng), `xlsx_reader.py` (`56` dòng).

---

## 3. Cấu hình PWA, Prompts & Dữ liệu
* **`sw.js` (152 dòng):** `CACHE_NAME = "phitutor-v29"` (`L1`), `APP_SHELL_URLS` (`L3–L10`), `CDN_STATIC_URLS` (`L12–L18`), `install` (`L21`), `activate` (`L34`), `fetch` (`L79`).
* **`config/`:** `cognitive_rubric.json` (thước đo 3 mức độ + NL1–NL3), `exam_templates.json` (4 khuôn cấu trúc đề chuẩn).
* **`prompts/`:** `prompts/tutor_system.md` (runtime nạp Phần A).
* **`.agent/`:** `TEAM_CHARTER.md`, 5 agents (`01`–`05`), 7 skills (`skill-*`), 7 workflows (`strict_engineering_cycle.md`, `wf-01`..`wf-06`, `sync-map.md`).
* **`mmkg_dataset.json`:** Dict `['nodes', 'eval_samples', 'unanswerable_samples']`.
* **`chroma_db/`:** 2 collections — `vat_ly_canh_dieu` (`2.699` vectors), `vat_ly_canh_dieu_gemini` (`0` vectors).
* **`storage/phitutor.sqlite3` (19 bảng):** `users`, `auth_sessions`, `admin_sessions`, `teacher_sessions`, `chat_sessions`, `chat_logs`, `quiz_attempts`, `wrong_questions`, `teacher_exams`, `teacher_exam_batches`, `exam_submissions`, `feedback_logs`, `app_settings`, `system_settings`, `password_reset_otps`, `exam_reference_items`, `exam_reference_sources`, `exam_reference_structures`, `sqlite_sequence`.
