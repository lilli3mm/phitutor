# CODE_MAP.md — Bản đồ Mỏ neo Toàn dự án PhiTutor

> **Mục đích:** Định vị nhanh theo **Tên hàm / Class / ID + Dải dòng** (không đọc cả tệp lớn).
> **Cập nhật lần cuối:** 18/12/2026 (đồng bộ theo thực tế tệp nguồn & ChromaDB).

---

## 1. Frontend SPA (`index.html` — 16.436 dòng)

* **Cấu trúc khối chính:**
  * `<style>`: `L25–L3095` (gồm CSS nền + theme sáng/tối).
  * HTML khung giao diện: `L2411–L5528`.
  * `<script>` (inline cuối `<body>`): `L5529–L22159`.
  * **Template server (`{{ }}` / `{% %}`):** `0` kết quả Jinja2 (các cặp ngoặc kép đều là LaTeX trong `KNOWLEDGE_BASE`).

### 1.1. Mỏ neo HTML (`L2411–L5528`)
| Thành phần / ID | Dải dòng | Thành phần / ID | Dải dòng |
| :--- | :---: | :--- | :---: |
| `#authGate` | `L2411+` | `#confidencePanel` | `L3848+` |
| `#student-workspace` | `L2520+` | `#admin-workspace` | `L3866+` |
| `#sidebar` | `L2524 / L3101` | `#teacher-workspace` | `L4076+` |
| `#gradePopover` | `L3226 / L3311` | `#exam-workspace` | `L4526+` |
| `#view-chat` | `L3431 / L3518` | `settingsModal`, `driveBrowserModal` | `L4655 / L4819` |
| `#view-handbook` | `L3587 / L3621` | `guideModal`, `studentProgressModal` | `L4838 / L4971` |
| `#view-quiz` | `L3681+` | `examSubmitConfirmModal`, `feedbackReportModal` | `L4990 / L5007` |
| `#quickHandbookDrawer` | `L3819+` | `learnerOnboardingModal`, `promptSamplesModal`, `pdfViewerModal` | `L5152 / L5220 / L5233` |

### 1.2. Mỏ neo JavaScript (`L5529–L22159`)
| Cụm hàm / Biến chính | Dải dòng |
| :--- | :---: |
| `KNOWLEDGE_BASE` (dữ liệu công thức 6–12) | `L5530–L6154` |
| `API_BASE`, `apiFetch`, `retrieveTopK`, `loadScopedConversations` | `L6155–L7113` |
| `showToast`, `syncUIState`, `selectGrade`, `switchMainView`, `openTextbookPdf`, `openModal` | `L7114–L8891` |
| `toggleVoiceInput`, `openStudentProgressModal`, `renderQuickPalette`, `processAttachedFile`, `openGoogleDrivePicker` | `L8892–L9785` |
| `formatPersonalNoteContent`, `renderPersonalHandbook`, `renderQuickHandbookDrawerBody`, `renderFormulaCards` | `L9786–L10581` |
| `renderConversationMessages`, `sanitizeMarkedHtml`, `renderSafeMarkdown`, `typesetMath`, `renderPromptPickerHtml` | `L10582–L11310` |
| `showWelcomeCard`, `renderChatQuizCanvasHtml`, `checkSingleChatQuizQuestion`, `appendMessage`, `editUserMessage`, `sendMessage` | `L11311–L13424` |
| `saveSettingsAndProfile`, `renderDataMiningModal`, `applyRolePermissions` | `L13425–L15395` |
| `showAuthGate`, `switchRole`, `handleGateLogin`, `chooseOnboardingGrade` | `L15396–L16214` |
| `triggerIndependentJudgeAsync`, `renderConfidenceDrawer`, `buildFollowUpSuggestions`, `submitMessageFeedback`, `openFeedbackReportModal` | `L16215–L17239` |
| `initQuizView`, `onQuizCountModeChange`, `renderQuizStatsSummary`, `updatePracticeScoreTrackingCard`, `startGeneratedQuiz`, `renderQuizQuestions`, `submitCurrentQuiz`, `renderWeakClustersAndWrongList` | `L17240–L18191` |
| `runServerBenchmark`, `renderFeedbackTables`, `runDatasetSync`, `loadAdminUsers`, `saveAdminModelConfig` | `L18192–L19203` |
| `initTeacherFilters`, `setVariantsByClassSize`, `handleTeacherCustomExamUpload`, `generateTeacherExamSet`, `renderTeacherPapersPreview`, `publishTeacherExamLink`, `saveTeacherClassRoster`, `loadTeacherExamsList`, `toggleTeacherAiPopup` | `L19204–L21310` |
| `startOnlineExamMode`, `beginOnlineExamAttempt`, `renderActiveExamQuestions`, `updateOnlineExamTracker`, `jumpToNextUnansweredExamQuestion`, `requestSubmitOnlineExam`, `submitOnlineExam` | `L21311–L21954` |
| `saveChatInputDraft`, `restoreLocalDraftsIfAny`, Bootstrap & đăng ký `/sw.js` | `L21955–L22162` |

### 1.3. 6 điểm bẫy kỹ thuật khi bảo trì `index.html`
1. `app.py` cấu hình `static_folder=os.path.join(BASE_DIR, "static"), static_url_path="/static"` (`L128–L132`) kèm `block_sensitive_static_paths` (`L172–L185`) chặn tuyệt đối `.env`, `*.py`, `*.sqlite3*`, `*.json` dữ liệu, `storage/`, `chroma_db/`, `scratch/`.
2. `180+` inline `on*=` handlers (`onclick=`, `onchange=`, `onsubmit=`) đòi hỏi hàm nằm trên `window.*` (không dùng ES Module thô).
3. Biến toàn cục (`state`, `API_BASE`, `KNOWLEDGE_BASE`) dùng chung xuyên workspace; khối bootstrap cuối `<body>` phải nạp sau cùng.
4. `sw.js` (`CACHE_NAME = "phitutor-v37"`): khi sửa `index.html` hoặc tài nguyên frontend cần tăng `CACHE_NAME`.
5. `marked.min.js` không có `defer`, còn `katex`/`auto-render`/`mammoth` có `defer`.
6. Mọi thay đổi `index.html` cần đối chiếu lại assertion trong `verify_system_gates.py`.

---

## 2. Backend Python (`*.py`)

### 2.1. `app.py` (2.337 dòng)
* **Khởi tạo, CORS & Bảo mật:** `app = Flask(...)` (`L128–L132`), `add_cors_headers` (`L138–L147`), `block_sensitive_static_paths` (`L172–L185`), `require_admin` (`L259–L269`), `require_teacher_or_admin` (`L272–L282`).
* **Giao diện & Tài nguyên tĩnh:** `serve_index` (`/`, `/chat`, `/teacher`, `/admin` `L300–L301`), `serve_exam_page` (`/exam/<exam_code_id>` `L305–L307`), `serve_manifest` (`L311–L315`), `serve_sw` (`L319–L326`), `serve_logo` (`L330–L332`), `serve_icon_192` (`L335–L339`), `serve_icon_512` (`L342–L346`), `serve_favicon` (`L350–L357`), `serve_sgk_images` (`L367–L369`), `serve_textbooks_pdf` (`L372–L375`).
* **Textbook & RAG/Chat:** `api_textbooks_resolve` (`L378–L383`), `api_textbooks_page` (`L386–L434`), `api_textbooks_page_image` (`L437–L470`), `api_judge_evaluate` (`L473–L516`), `health_check` (`L519–L529`), `_answer_teacher_assistant` (`L573–L699`), `chat_endpoint` (`L702–L779`), `chat_log_endpoint` (`L782–L813`), `retrieve_endpoint` (`L816–L835`).
* **Benchmark & Quiz:** `benchmark_latest` (`L838–L879`), `benchmark_run` (`L882–L905`), `benchmark_export` (`L908–L919`), `quiz_filters_endpoint` (`L922–L924`), `prompt_samples_endpoint` (`L927–L929`), `quiz_generate_endpoint` (`L932–L953`), `quiz_submit_endpoint` (`L956–L982`), `quiz_wrong_questions_endpoint` (`L985–L996`).
* **Feedback & Auth:** `feedback_endpoint` (`L999–L1059`), `feedback_update_endpoint` (`L1062–L1078`), `chat_sessions_endpoint` (`L1207–L1222`), `auth_register_endpoint` (`L1225–L1247`), `auth_login_endpoint` (`L1250–L1279`), `auth_me_endpoint` (`L1287–L1298`), `auth_grade_endpoint` (`L1337–L1356`), `auth_google_endpoint` (`L1359–L1385`).
* **Admin, Teacher & Exam:** `admin_stats_endpoint` (`L1425–L1431`), `admin_sync_dataset_endpoint` (`L1434–L1468`), `admin_settings_endpoint` (`L1572–L1578`), `admin_users_endpoint` (`L1581–L1600`), `admin_models_endpoint` (`L1713–L1803`), `teacher_exams_generate_endpoint` (`L1821–L1828`), `teacher_exams_publish_endpoint` (`L1899–L1920`), `teacher_classes_parse_excel_endpoint` (`L2017–L2032`), `teacher_classes_endpoint` (`L2035–L2068`), `teacher_room_status_endpoint` (`L2071–L2082`), `teacher_room_attempt_action_endpoint` (`L2085–L2094`), `teacher_export_scores_xlsx_endpoint` (`L2111–L2129`), `teacher_profile_endpoint` (`L2132–L2141`), `student_exam_get_endpoint` (`L2166–L2174`), `student_exam_start_endpoint` (`L2177–L2189`), `student_exam_event_endpoint` (`L2192–L2201`), `student_exam_submit_endpoint` (`L2204–L2218`), `student_exam_result_endpoint` (`L2221–L2227`).

### 2.2. `rag_engine.py` (5.870 dòng)
* **System Prompt & Chroma:** `load_tutor_system_instruction`, `rebind_chroma_collections` (`L289+`), `get_legacy_collection`, `ensure_gemini_collection`.
* **Guardrails & Ý định:** `_detect_syllabus_summary_query`, `_is_non_physics_khtn_query`, `_is_physics_record`, `_detect_unsafe_physics_experiment`, `check_input_guardrail` (`L1333–L1371`), `check_output_guardrail`, `classify_social_greeting`, `_is_physics_or_greeting`, `_is_roleplay_answer_trap_with_physics`, `detect_interactive_quiz_intent`.
* **Trang SGK & Ảnh:** `extract_requested_page_and_grade`, `init_textbook_page_offsets`, `compute_exact_pdf_page`, `resolve_textbook_pdf`, `_is_mismatched_crop_image`, `_find_crop_images`, `_should_attach_sgk_image_for_chat`.
* **Truy hồi, Re-rank, Offline & LLM:** `_rerank_physics_candidates`, `_offline_keyword_search_dataset` (`L2453+`), `retrieve_context` (`L3223+`), `route_phitutor_query`, `_generate_with_retry`, `_build_offline_sgk_reply`, `ask_physics_bot`.

### 2.3. `quiz_service.py` (3.738 dòng)
* **SQLite & Auth:** `init_sqlite` (`L494–L791`), `register_student` (`L2562–L2658`), `login_student` (`L2659–L2793`), `auth_verify_session` (`L2815–L2877`), `admin_login` (`L3145–L3194`), `teacher_login` (`L3219–L3297`).
* **Lọc, Sinh đề & Chấm điểm:** `get_quiz_filters` (`L1076–L1194`), `generate_quiz` (`L1195–L1395`), `get_chapter_prompt_samples` (`L1396–L1484`), `_grade_short_answer` (`L1620–L1741`), `_grade_single` (`L1742–L1774`), `submit_quiz` (`L1775–L1910`), `get_wrong_questions_and_history` (`L1911–L2107`).
* **Feedback & Settings:** `save_feedback` (`L2199–L2255`), `get_feedback_logs` (`L2334–L2427`), `get_rag_runtime_settings` (`L3424–L3453`), `set_rag_runtime_settings` (`L3454–L3482`).

### 2.4. `teacher_service.py` (3.682 dòng) & `admin_data_service.py` (1.021 dòng)
* `teacher_service.py`: `_filter_teacher_pool` (`L275`), `_select_questions_by_matrix` (`L340`), `audit_teacher_exam` (`L404`), `generate_teacher_exams` (`L511`), `check_teacher_pool_capacity` (`L851`), `generate_ai_draft_question` (`L974`), `save_teacher_batch` (`L1050`), `list_teacher_batches` (`L1085`), `reopen_teacher_batch` (`L1147`), `generate_backup_batch_exam` (`L1195`), `publish_teacher_exam` (`L1334`), `set_teacher_exam_room_status` (`L1286`), `teacher_room_attempt_action` (`L1667`), `record_exam_client_event` (`L1704`), `submit_published_exam` (`L1753`), `parse_teacher_class_excel` (`L2206`), `list_teacher_classes` (`L2429`), `upsert_teacher_class` (`L2474`), `delete_teacher_class` (`L2573`), `list_teacher_exams_and_submissions` (`L2712`), `export_exam_scores_xlsx` (`L3153`), `get_teacher_profile` (`L3337`), `save_teacher_profile` (`L3355`), `build_exam_word_doc_bytes` (`L3449`), `parse_uploaded_teacher_exam` (`L3601`).
* `exam_shuffle_core.py` (`592` dòng): `stratified_sample_questions`, `build_exam_variant`, `is_position_dependent_option`, `should_lock_ds_suborder`, `grade_dung_sai`, `grade_short_answer`, `estimate_exam_minutes`, `scan_missing_image_position_phrases`.
* `admin_data_service.py` (`1.021` dòng): `get_admin_stats` (`L206–L400`), `list_chat_logs` (`L401–L449`), `sync_dataset` (`L485–L714`), `export_user_data_xlsx` (`L715–L815`), `sync_activity_to_google_sheet` (`L880–L997`), `trigger_google_sheet_sync_async` (`L998–L1021`).

### 2.5. `verify_system_gates.py` (3.702 dòng) & Các script khác
* `verify_system_gates.py`: `check_gate_1_rbac` (`L224–L585`) → `check_gate_17_grade11_standardization` (`L3053–L3433`); `_run_quick_core_checks` (`L3507–L3561`, cờ `--quick`), `main` (`L3564–L3702`, cờ `--fast` / `--skip-browser`).
* **10 gates phụ thuộc `index.html`:** `check_gate_3_images`, `check_gate_4_unified_chat_and_7_grades`, `check_gate_7_student_ui_and_pdf_modal`, `check_gate_10_mobile_ui_and_handbook_g6`, `check_gate_12_handbook_and_quiz_7_grades`, `check_gate_13_grade7_standardization`, `check_gate_14_grade8_standardization`, `check_gate_15_grade9_standardization`, `check_gate_16_grade10_standardization`, `check_gate_17_grade11_standardization`.
* Script phụ: `master_question_report.py` (`1.523` dòng), `load_exam_reference_bank.py` (`713` dòng), `eval_benchmark.py` (`684` dòng), `audit_dataset.py` (`501` dòng), `import_excel_to_dataset.py` (`290` dòng), `build_db.py` (`288` dòng), `roleplay_tracer.py` (`228` dòng), `check_phitutor_env.py` (`182` dòng), `find_unused_images.py` (`103` dòng), `clean_mmkg.py` (`98` dòng), `move_unused_images.py` (`87` dòng), `xlsx_reader.py` (`56` dòng).

---

## 3. Cấu hình PWA, Prompts & Dữ liệu
* **`sw.js` (152 dòng):** `CACHE_NAME = "phitutor-v37"` (`L1`), `APP_SHELL_URLS` (`L3–L10`), `CDN_STATIC_URLS` (`L12–L18`), `install` (`L21`), `activate` (`L34`), `fetch` (`L79`).
* **`config/`:** `cognitive_rubric.json` (thước đo 3 mức độ + NL1–NL3), `exam_templates.json` (4 khuôn cấu trúc đề chuẩn).
* **`prompts/`:** `prompts/tutor_system.md` (runtime nạp Phần A).
* **`.agent/`:** `TEAM_CHARTER.md`, 5 agents (`01`–`05`), 7 skills (`skill-*`), 7 workflows (`strict_engineering_cycle.md`, `wf-01`..`wf-06`, `sync-map.md`).
* **`mmkg_dataset.json`:** Dict `['nodes', 'eval_samples', 'unanswerable_samples']` (`2.780` nodes, `2.281` eval_samples, `18` unanswerable_samples).
* **`chroma_db/`:** 2 collections — `vat_ly_canh_dieu` (`2.720` vectors sau khi dọn 59 ID thừa; 60 ID mới như `L12-C4-DS01..10` sẽ bổ sung khi đồng bộ lại embedding sau reset quota ngày), `vat_ly_canh_dieu_gemini` (`170` vectors — đang tạm chờ reset quota ngày; `retrieve_context()` tự động fallback sang `vat_ly_canh_dieu` khi chưa đủ).
* **`storage/phitutor.sqlite3` (19 bảng):** `admin_sessions`, `app_settings`, `auth_sessions`, `chat_logs`, `chat_sessions`, `exam_reference_items`, `exam_reference_sources`, `exam_reference_structures`, `exam_submissions`, `feedback_logs`, `password_reset_otps`, `quiz_attempts`, `sqlite_sequence`, `system_settings`, `teacher_classes`, `teacher_exams`, `teacher_sessions`, `users`, `wrong_questions`.
