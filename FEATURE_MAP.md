# FEATURE MAP — PHITUTOR (Bản đồ Tính năng Người dùng)

Tài liệu ánh xạ từng tính năng hiển thị trên màn hình sang đúng phần tử giao diện (`index.html`) và tệp xử lý phía máy chủ (`app.py`, `rag_engine.py`, `quiz_service.py`, `teacher_service.py`) để phục vụ kiểm thử đối chiếu end-to-end.

---

## 1. Không gian Học sinh (`#student-workspace`)

| Tính năng trên màn hình | Phần tử giao diện (`index.html`) | Xử lý phía sau (Backend / Hàm chính) |
| :--- | :--- | :--- |
| **Thanh tiêu đề — Chọn Lớp (6–12)** | `#gradePillBtn`, `#gradePopover` (`selectGrade()`) | Cập nhật `state.grade`, lọc truy vấn theo lớp khi gửi `/api/chat` & `/api/retrieve`. |
| **Thanh tiêu đề — Hướng dẫn sử dụng** | `#studentGuideBtn` → `#guideModal` (`#guide-student`, `#guide-teacher`) | `openModal('guideModal')`, `switchGuideTab()`, `dismissGuideModal()`. |
| **Thanh tiêu đề — Menu `...` (Tiện ích)** | `#moreToolsBtn` → `#morePopover` (Chế độ Giáo viên, Sáng/Tối, Đăng xuất) | `toggleDropdown('morePopover')`, `switchToTeacherModeFromMenu()`, `toggleTheme()`, `logoutAccount()`. |
| **Khung Chat — Khung Prompt `[...]`** | `#studentPromptsQuickBtn` → `#promptSamplesModal`, `#onboardingModal` | `insertPromptFrameToInput()`, `validatePromptPlaceholderOrRaw()`; lấy mẫu từ `GET /api/prompt-samples` (`quiz_service.py`). |
| **Khung Chat — Đính kèm ảnh & tệp** | `#fileUploadInput`, `#cameraInput`, `#dropOverlay`, `#stagingBar`, `#chatInput`, `#sendBtn` | `handleLocalFilesSelect()`, `sendMessage()` → `POST /api/chat` (`app.py` → `ask_physics_bot()` trong `rag_engine.py`). |
| **Khung Chat — Sửa / Gửi lại giữ nguyên ảnh** | Nút Sửa / Gửi lại dưới tin nhắn người học | `editUserMessage()`, `resendUserMessage()`, `restoreAttachmentsFromMessage()` giữ nguyên `stagedFiles` đính kèm. |
| **Khung Chat — Chế độ Đồng hành / Đảo vai Feynman** | `#modePillBtn` → `#modePopover` (`explain`, `diagnostic`, `feynman`, `quiz`) | `selectMode()` truyền `mode` vào `POST /api/chat` → `ask_physics_bot()` (`rag_engine.py`). |
| **Bảng Minh chứng SGK & Độ tin cậy** | `#evidenceDrawerBtn` → `#confidencePanel` | `toggleEvidenceDrawer()`, `renderConfidenceDrawer()`, chấm kiểm định qua `POST /api/judge/evaluate` (`app.py`). |
| **Gửi Báo lỗi & Đánh giá kèm ảnh (Chat / Trắc nghiệm / Giáo viên)** | Nút `👍 Hữu ích` / `👎 Báo lỗi` (`#${msgId}_fbBox`), nút `🚩 Báo lỗi câu hỏi`, nút `🐞 Báo lỗi / Đánh giá` → `#feedbackReportModal` | `onFeedbackThumbUp()`, `submitMessageFeedback()`, `openQuizFeedbackModal()`, `openTeacherFeedbackModal()`, `submitFeedbackModal()` → `POST /api/feedback`, `PATCH /api/feedback/<id>` (`app.py`, `quiz_service.py`). |
| **Cửa sổ xem PDF SGK gốc** | `#pdfViewerModal` (`#pdfViewerTitle`, `#pdfPageRenderImg`, `#pdfViewerFrame`, `#pdfPageNav`, `#pdfOpenNewTabLink`) | `openTextbookPdf()`, `closeModal('pdfViewerModal')`; gọi `GET /api/textbooks/resolve` & `GET /api/textbooks/page-image` (`app.py`, `rag_engine.py`). |
| **Sổ tay Công thức (6–12 & Cá nhân)** | `#navBtn-handbook` → `#view-handbook` (`#hb-library`, `#handbookSearch`, `#gradeTabs`, `#chapterTree`, `#formulaList`, `#hb-personal`, `#customNoteForm`) | `switchHandbookView()`, `debouncedRenderFormulaCards()`, `saveCustomNote()`, `reviewWeakTopicsWithAI()`. |
| **Luyện tập (Lọc `Lớp → Chương → Bài học`)** | `#navBtn-quiz` → `#view-quiz` → `#quiz-practice` (`#quizLopSelect`, `#quizChuongSelect`, `#quizBaiSelect`, `#quizMucDoSelect`, `#quizDangSelect`, `#quizCountSelect`) | `GET /api/quiz/filters`, `POST /api/quiz/generate`, `POST /api/quiz/submit` (`quiz_service.py`, `app.py`). |
| **Lịch sử điểm & Ôn câu sai** | `#quizTabWrong` → `#quiz-wrong` (`#wrongQuestionsList`, `#quizHistoryTableWrap`) | `loadWrongQuestionsAndHistory()`, `retryAllWrongQuestions()`, `GET /api/quiz/wrong-questions` (`quiz_service.py`). |
| **Phòng thi Giáo viên (Học sinh làm bài)** | `#quizTabTeacherExam` → `#quiz-teacher-exam` (`#studentExamCodeInput`, `#studentAvailableExamsWrap`) & `#exam-workspace` (`#onlineExamTimer`, `#onlineExamBody`) | `enterTeacherExamFromQuiz()`, `startOnlineExamMode()`; gọi `GET /api/exams/public`, `GET /api/exam/<id>`, `POST /api/exam/<id>/start`, `POST /api/exam/<id>/submit`, `GET /api/exam/<id>/result` (`app.py`, `teacher_service.py`). |

---

## 2. Không gian Giáo viên (`#teacher-workspace`)

| Tính năng trên màn hình | Phần tử giao diện (`index.html`) | Xử lý phía sau (Backend / Hàm chính) |
| :--- | :--- | :--- |
| **Cấu hình Ma trận Đề (`Lớp → Chương → Bài`)** | `#teacherLopSelect`, `#teacherChuongSelect`, `#teacherBaiChecklist`, tỷ lệ `Nhận biết / Thông hiểu / Vận dụng`, số mã đề trộn (`1–24`) | `onTeacherLopChange()`, `onTeacherChuongChange()`, `generateTeacherExamSet()` → `POST /api/teacher/exams/generate` (`app.py`, `teacher_service.py`). |
| **Phát đề Online chuẩn Azota** | `#teacherShowScoreMode` (`hide_all` / `score_only` / `score_and_answers`), `#teacherRequireSbd`, `#teacherRandomVariant`, `#teacherAutoSubmit`, `#teacherExamWebhook` | `publishTeacherExamLink()` → `POST /api/teacher/exams/publish` (`app.py`, `teacher_service.py`). |
| **Xuất bản In / PDF (A4) & Word (`.doc`)** | `#teacherVariantTabsBar`, `#printExamArea`, nút In A4 & Xuất Word | `printTeacherExamsA4()`, `exportTeacherExamWord()` → `POST /api/teacher/export-word` (`app.py`, `teacher_service.py`). |
| **Theo dõi tiến độ, công bố điểm & xuất bảng điểm** | `#teacherExamFilterSelect`, `#teacherSelectedRoomBar`, `#teacherProgressCards`, `#teacherSubmissionsArea` | `loadTeacherExamsList()` → `GET /api/teacher/exams`, `POST /api/teacher/exams/<id>/release-scores`, `GET /api/teacher/exams/<id>/export-xlsx` (`app.py`, `teacher_service.py`). |

---

## 3. Không gian Quản trị (`#admin-workspace`)

| Tính năng trên màn hình | Phần tử giao diện (`index.html`) | Xử lý phía sau (Backend / Hàm chính) |
| :--- | :--- | :--- |
| **Bảng Báo lỗi & Đánh giá kèm ảnh** | Tab `5. Benchmark & Nhật ký` → `#logsSubA` (`#feedbackCounters`, `.fb-chip-btn`, `#fbOnlyImagesFilter`, `#fbSearchInput`, `#serverFeedbackWrap`) | `loadServerFeedbackLogs()`, `renderFeedbackTables()`, `hydrateFeedbackImages()` → `GET /api/feedback`, `GET /api/feedback/images/<tên tệp>` (chỉ Admin). |
| **Admin tự ghi nhận Báo lỗi / Đánh giá kèm ảnh** | `#adminToggleFbFormBtn` → `#adminFeedbackFormBox` (`#adminFbTarget`, `#adminFbReason`, `#adminFbImgInput`, dán `Ctrl+V`) | `submitAdminFeedbackForm()` → `POST /api/feedback` (`source_context=admin`). |
| **Xuất Excel kèm thông tin ảnh** | `#exportUserDataLink` | `export_user_data_xlsx()` (`admin_data_service.py`) — sheet `Phan_Hoi_Nguoi_Dung` có cột `Nguon_Gui`, `So_Anh_Dinh_Kem`, `Tep_Hinh_Anh`. |
