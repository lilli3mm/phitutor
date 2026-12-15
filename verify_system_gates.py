"""Automated read-only verification gates for PhiTutor (15 hard PASS/FAIL gates).

Runs strictly read-only: SQLite writes are redirected to a temporary DB copy, and
mutating/export service calls are stubbed in memory so the real database, dataset,
and .env are never modified.
"""

import argparse
from contextlib import ExitStack, contextmanager
import gc
import json
import os
import re
import shutil
import sys
import tempfile
import unicodedata
from unittest.mock import patch

if hasattr(sys.stdout, "reconfigure"):
  sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATASET_PATH = os.path.join(BASE_DIR, "mmkg_dataset.json")
INDEX_HTML_PATH = os.path.join(BASE_DIR, "index.html")
EVAL_BENCHMARK_PATH = os.path.join(BASE_DIR, "eval_benchmark.py")
QUIZ_SERVICE_PATH = os.path.join(BASE_DIR, "quiz_service.py")
TESTS_DIR = os.path.join(BASE_DIR, "tests")
EDGE_CASES_PATH = os.path.join(TESTS_DIR, "rag_edge_cases.json")
GOLDEN_TESTS_PATH = os.path.join(TESTS_DIR, "golden_chat_tests.json")

LATEX_CMD_RE = re.compile(
    r"(?<!\$)\\(?:frac|vec|sqrt|Delta|omega|lambda|alpha|beta|gamma|theta|varphi|phi|pi|rho|mu|sigma|cdot|times|leq|geq|neq|approx|sin|cos|tan|cot|rightarrow|leftarrow|leftrightarrow|implies|equiv|propto|infty|pm|mp|div)\b"
)
MATH_SPAN_RE = re.compile(r"\$\$[\s\S]*?\$\$|\$[^$\n]*?\$")


def _strip_math_spans(text: str) -> str:
  return MATH_SPAN_RE.sub(" ", str(text or ""))


def _check_external_edge_images() -> tuple[int, list[str]]:
  """Validate image_fixture paths in tests/rag_edge_cases.json when present."""
  if not os.path.exists(EDGE_CASES_PATH):
    return 0, []
  try:
    with open(EDGE_CASES_PATH, "r", encoding="utf-8") as f:
      items = json.load(f)
  except Exception as exc:
    return 0, [f"Không đọc được tests/rag_edge_cases.json: {exc}"]
  if not isinstance(items, list):
    return 0, ["tests/rag_edge_cases.json phải là mảng JSON"]

  checked = 0
  broken: list[str] = []
  for item in items:
    if not isinstance(item, dict) or not item.get("has_user_image"):
      continue
    checked += 1
    rel = str(item.get("image_fixture", "")).replace("\\", "/").lstrip("/")
    if not rel or not os.path.exists(os.path.join(BASE_DIR, rel)):
      broken.append(f"{item.get('id', '?')}:{rel or 'missing'}")
  return checked, broken


def _verify_external_test_suites() -> tuple[bool, list[str]]:
  """Validate optional external chat test suites in tests/ without failing if absent."""
  has_edge = os.path.exists(EDGE_CASES_PATH)
  has_gold = os.path.exists(GOLDEN_TESTS_PATH)
  if not has_edge and not has_gold:
    return True, ["Bộ test ngoài (tests/*.json): chưa tạo — bỏ qua nhẹ nhàng"]

  failures: list[str] = []
  parts: list[str] = []
  valid_grades = {"6", "7", "8", "9", "10", "11", "12"}

  if has_edge:
    try:
      with open(EDGE_CASES_PATH, "r", encoding="utf-8") as f:
        edge_items = json.load(f)
      if not isinstance(edge_items, list) or not edge_items:
        failures.append("tests/rag_edge_cases.json rỗng hoặc không phải mảng JSON")
      else:
        seen_ids: set[str] = set()
        for idx, item in enumerate(edge_items):
          if not isinstance(item, dict):
            failures.append(f"tests/rag_edge_cases.json[{idx}] không phải object")
            continue
          eid = str(item.get("id", "")).strip()
          if not eid or eid in seen_ids:
            failures.append(f"tests/rag_edge_cases.json[{idx}] id trống hoặc trùng: {eid!r}")
          seen_ids.add(eid)
          if not str(item.get("category", "")).strip():
            failures.append(f"{eid or idx} thiếu category")
          g = str(item.get("grade", "")).strip()
          if g and g not in valid_grades:
            failures.append(f"{eid} sai grade={g!r}")
          if "query" not in item or not isinstance(item.get("query"), str):
            failures.append(f"{eid} thiếu trường query dạng chuỗi")
          if item.get("has_user_image"):
            rel = str(item.get("image_fixture", "")).replace("\\", "/").lstrip("/")
            if not rel or not os.path.exists(os.path.join(BASE_DIR, rel)):
              failures.append(f"{eid} thiếu ảnh image_fixture: {rel!r}")
        parts.append(f"rag_edge_cases.json: {len(edge_items)} mẫu")
    except Exception as exc:
      failures.append(f"Lỗi đọc tests/rag_edge_cases.json: {exc}")

  if has_gold:
    try:
      with open(GOLDEN_TESTS_PATH, "r", encoding="utf-8") as f:
        gold_items = json.load(f)
      with open(DATASET_PATH, "r", encoding="utf-8") as f:
        ds_nodes = {str(n.get("id", "")): n for n in json.load(f).get("nodes", []) if n.get("id")}
      if not isinstance(gold_items, list) or not gold_items:
        failures.append("tests/golden_chat_tests.json rỗng hoặc không phải mảng JSON")
      else:
        seen_gids: set[str] = set()
        covered_grades: set[str] = set()
        for idx, item in enumerate(gold_items):
          if not isinstance(item, dict):
            failures.append(f"tests/golden_chat_tests.json[{idx}] không phải object")
            continue
          gid = str(item.get("id", "")).strip()
          if not gid or gid in seen_gids:
            failures.append(f"tests/golden_chat_tests.json[{idx}] id trống hoặc trùng: {gid!r}")
          seen_gids.add(gid)
          g = str(item.get("grade", "")).strip()
          if g not in valid_grades:
            failures.append(f"{gid} sai grade={g!r}")
          else:
            covered_grades.add(g)
          if not str(item.get("query", "")).strip():
            failures.append(f"{gid} thiếu query")
          exp_id = str(item.get("expected_id", "")).strip()
          if exp_id not in ds_nodes:
            failures.append(f"{gid} expected_id={exp_id!r} không có trong mmkg_dataset.json")
          else:
            exp_page = str(item.get("expected_page", "")).strip()
            actual_page = str(ds_nodes[exp_id].get("trang", "")).strip()
            if exp_page and actual_page and exp_page != actual_page:
              failures.append(f"{gid} lệch expected_page={exp_page} != {actual_page}")
        missing_g = sorted(valid_grades - covered_grades, key=int)
        if missing_g:
          failures.append(f"tests/golden_chat_tests.json thiếu khối lớp: {missing_g}")
        parts.append(f"golden_chat_tests.json: {len(gold_items)} mẫu ({len(covered_grades)}/7 lớp)")
    except Exception as exc:
      failures.append(f"Lỗi đọc tests/golden_chat_tests.json: {exc}")

  notes = [f"Bộ test ngoài ({', '.join(parts)}): {'Hợp lệ' if not failures else f'{len(failures)} lỗi'}"]
  if failures:
    notes.extend(failures[:6])
  return len(failures) == 0, notes


def check_gate_1_rbac() -> tuple[bool, list[str]]:
  """Gate 1: Verify RBAC, teacher self-registration lock, student/exam IDOR, and Flask debug default."""
  import app as app_mod
  import quiz_service
  import teacher_service

  orig_sqlite = quiz_service.SQLITE_PATH
  notes: list[str] = []
  failures: list[str] = []

  with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
    tmp_db = os.path.join(tmpdir, "phitutor_ro_test.sqlite3")
    if os.path.exists(orig_sqlite):
      shutil.copy2(orig_sqlite, tmp_db)
    quiz_service.SQLITE_PATH = tmp_db
    quiz_service.init_sqlite(force=True)

    try:
      student_tok = quiz_service._issue_auth_session(
          "rbac_gate_student", "RBAC Student", "student", "10"
      )
      student_headers = {"Authorization": f"Bearer {student_tok}"}

      # Public auth/login/verify probes intentionally excluded from protected-resource failure;
      # all admin & teacher operational endpoints must reject unauthenticated and student tokens (401/403).
      admin_routes = [
          ("GET", "/api/admin/stats", None),
          ("GET", "/api/admin/users", None),
          ("POST", "/api/admin/users", {"username": "probe_u", "role": "teacher"}),
          ("PATCH", "/api/admin/users/999999", {"action": "toggle_role"}),
          ("DELETE", "/api/admin/users/999999", None),
          ("GET", "/api/admin/settings", None),
          ("POST", "/api/admin/settings", {"top_k": 5}),
          ("GET", "/api/admin/system-config", None),
          ("POST", "/api/admin/system-config", {"top_k": 5}),
          ("GET", "/api/admin/models", None),
          ("POST", "/api/admin/models", {}),
          ("GET", "/api/admin/webhook", None),
          ("POST", "/api/admin/webhook", {"webhook_url": ""}),
          ("GET", "/api/admin/sync-vectors", None),
          ("POST", "/api/admin/sync-vectors", {}),
          ("GET", "/api/admin/chat-logs", None),
          ("DELETE", "/api/admin/chat-logs", None),
          ("GET", "/api/admin/chat-logs/export", None),
          ("GET", "/api/admin/export-user-data", None),
          ("POST", "/api/admin/sync-dataset", {"sheet_url": "", "dry_run": True}),
          ("POST", "/api/admin/check-key", {"gemini_api_key": ""}),
          ("POST", "/api/benchmark/run", {"limit": 50, "mode": "retrieval_only"}),
          ("GET", "/api/feedback", None),
          ("GET", "/api/feedback/images/probe.jpg", None),
          ("POST", "/api/feedback", {"source_context": "admin", "reason": "probe"}),
      ]
      teacher_routes = [
          ("GET", "/api/teacher/exams", None),
          ("POST", "/api/teacher/exams", {"title": "Probe"}),
          ("POST", "/api/teacher/exams/generate", {"lop": "10", "so_cau": 5}),
          ("POST", "/api/teacher/exams/publish", {"papers": []}),
          ("POST", "/api/teacher/exams/EX-000000/release-scores", None),
          ("GET", "/api/teacher/exams/export-xlsx", None),
          ("GET", "/api/teacher/exams/EX-000000/export-xlsx", None),
          ("POST", "/api/teacher/export-word", {"papers": []}),
      ]

      stub_xlsx = os.path.join(tmpdir, "dummy.xlsx")
      with open(stub_xlsx, "wb") as f:
        f.write(b"PK")

      with ExitStack() as stack:
        # Stub mutating/network/export functions so unguarded routes never touch real files or threads
        for attr, ret in [
            ("sync_dataset", {"status": "ok", "dry_run": True}),
            ("export_user_data_xlsx", stub_xlsx),
            ("clear_chat_logs", 0),
            ("_persist_env_value", None),
            ("set_setting", {"status": "ok"}),
            ("set_rag_runtime_settings", {"out_of_scope_threshold": 0.55, "top_k": 5, "temperature": 0.2, "generator_model": "gemini-3.5-flash-lite"}),
            ("set_ai_model_config", {"embedding_model": "gemini-embedding-001", "generator_model": "gemini-3.5-flash-lite", "judge_model": "qwen/qwen3.6-27b"}),
            ("admin_create_user", {"status": "error", "code": 400, "message": "stub"}),
            ("admin_update_user", {"status": "error", "code": 404, "message": "stub"}),
            ("admin_delete_user", {"status": "error", "code": 404, "message": "stub"}),
            ("run_evaluation", {"summary": {}, "details": []}),
            ("_run_vector_sync", None),
            ("generate_teacher_exams", {"status": "ok", "papers": []}),
            ("publish_teacher_exam", {"status": "error", "message": "stub"}),
            ("release_exam_scores", {"status": "error", "code": 404, "message": "stub"}),
            ("export_exam_scores_xlsx", (stub_xlsx, "dummy.xlsx")),
            ("build_exam_word_doc_bytes", (b"doc", "dummy.doc")),
            ("dispatch_webhook_async", None),
        ]:
          if hasattr(app_mod, attr):
            stack.enter_context(patch.object(app_mod, attr, return_value=ret))
        if hasattr(app_mod, "threading"):
          stack.enter_context(patch.object(app_mod.threading, "Thread"))

        client = app_mod.app.test_client()
        for group_name, routes in [("admin", admin_routes), ("teacher", teacher_routes)]:
          for method, path, payload in routes:
            for actor, hdrs in [("no-auth", {}), ("student-token", student_headers)]:
              fn = getattr(client, method.lower())
              kwargs = {"headers": hdrs}
              if payload is not None:
                kwargs["json"] = payload
              resp = fn(path, **kwargs)
              if resp.status_code not in (401, 403):
                failures.append(f"[{group_name}] {method} {path} ({actor}) -> HTTP {resp.status_code}")

      rbac_total = (len(admin_routes) + len(teacher_routes)) * 2
      rbac_fails = len(failures)

      # Phase 1B-1D: Public teacher registration lock, Student IDOR, and Exam IDOR (strictly on temp SQLite)
      sec_checks = 0
      sec_fails_before = len(failures)
      with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, {"TEACHER_INVITE_CODE": ""}, clear=False))
        stack.enter_context(patch.object(app_mod, "dispatch_webhook_async", return_value=None))
        stack.enter_context(patch.object(quiz_service, "dispatch_webhook_async", return_value=None))
        stack.enter_context(patch.object(quiz_service, "_sync_user_to_supabase", return_value=None))
        stack.enter_context(patch.object(teacher_service, "_dispatch_custom_webhook_async", return_value=None))

        client = app_mod.app.test_client()

        # 1B: Public POST /api/auth/register with role="teacher" or "admin" must NOT issue teacher_token/admin_token
        sec_checks += 1
        r_reg_t = client.post(
            "/api/auth/register",
            json={
                "name": "Fake Teacher",
                "identifier": "fake_teacher_probe_01",
                "password": "password123",
                "role": "teacher",
            },
        )
        d_reg_t = r_reg_t.get_json(silent=True) or {}
        if d_reg_t.get("teacher_token") or (
            r_reg_t.status_code != 403 and str(d_reg_t.get("role") or "").lower() != "student"
        ):
          failures.append(
              f"[register-lock] role=teacher không quyền -> HTTP {r_reg_t.status_code}, role={d_reg_t.get('role')}, has_teacher_token={bool(d_reg_t.get('teacher_token'))}"
          )

        sec_checks += 1
        r_reg_a = client.post(
            "/api/auth/register",
            json={
                "name": "Fake Admin",
                "identifier": "fake_admin_probe_01",
                "password": "password123",
                "role": "admin",
            },
        )
        d_reg_a = r_reg_a.get_json(silent=True) or {}
        if r_reg_a.status_code != 403 or d_reg_a.get("admin_token"):
          failures.append(
              f"[register-lock] role=admin -> HTTP {r_reg_a.status_code}, has_admin_token={bool(d_reg_a.get('admin_token'))}"
          )

        # 1C: Student data endpoints (/api/chat/sessions, /api/quiz/wrong-questions, /api/quiz/submit) IDOR
        idor_cases = [
            ("GET", "/api/chat/sessions?user_id=victim_student", None),
            ("POST", "/api/chat/sessions", {"user_id": "victim_student", "session": {"id": "s1", "title": "x", "messages": [], "apiHistory": []}}),
            ("DELETE", "/api/chat/sessions", {"user_id": "victim_student", "session_id": "s1"}),
            ("GET", "/api/quiz/wrong-questions?user_id=victim_student", None),
            ("POST", "/api/quiz/submit", {"user_id": "victim_student", "answers": {}, "question_ids": []}),
        ]
        for method, path, payload in idor_cases:
          for actor, hdrs, expected_codes in [
              ("no-auth", {}, (401,)),
              ("cross-user", student_headers, (403,)),
          ]:
            sec_checks += 1
            fn = getattr(client, method.lower())
            kwargs = {"headers": hdrs}
            if payload is not None:
              kwargs["json"] = payload
            resp = fn(path, **kwargs)
            if resp.status_code not in expected_codes:
              failures.append(f"[student-idor] {method} {path} ({actor}) -> HTTP {resp.status_code}")

        # Verify own-user access still works with valid student token, and admin can query cross-user
        sec_checks += 1
        r_own_chat = client.get("/api/chat/sessions?user_id=rbac_gate_student", headers=student_headers)
        r_own_wrong = client.get("/api/quiz/wrong-questions?user_id=rbac_gate_student", headers=student_headers)
        if r_own_chat.status_code != 200 or r_own_wrong.status_code != 200:
          failures.append(
              f"[student-own] chính chủ truy cập bị chặn: sessions={r_own_chat.status_code}, wrong={r_own_wrong.status_code}"
          )

        # 1D: Teacher exam ownership isolation + pre-start paper hiding + mandatory attempt_token on submit
        t_alpha_tok = quiz_service._issue_teacher_session("gv_alpha_gate1", "GV Alpha")
        t_beta_tok = quiz_service._issue_teacher_session("gv_beta_gate1", "GV Beta")
        adm_tok = quiz_service._issue_admin_session("admin_gate1")
        t_alpha_hdrs = {"Authorization": f"Bearer {t_alpha_tok}"}
        t_beta_hdrs = {"Authorization": f"Bearer {t_beta_tok}"}
        adm_hdrs = {"Authorization": f"Bearer {adm_tok}"}

        sec_checks += 1
        r_adm_chat = client.get("/api/chat/sessions?user_id=victim_student", headers=adm_hdrs)
        r_adm_wrong = client.get("/api/quiz/wrong-questions?user_id=victim_student", headers=adm_hdrs)
        if r_adm_chat.status_code != 200 or r_adm_wrong.status_code != 200:
          failures.append(
              f"[student-admin] admin truy vấn chéo user_id bị chặn: sessions={r_adm_chat.status_code}, wrong={r_adm_wrong.status_code}"
          )

        sample_papers = [
            {
                "variant_code": "101",
                "questions": [
                    {
                        "no": 1,
                        "id": "GATE1-Q1",
                        "lop": "10",
                        "dang_cau_hoi": "trac_nghiem",
                        "question": "Đơn vị đo vận tốc trong hệ SI là gì?",
                        "options": {"A": "m/s", "B": "m/s^2", "C": "N", "D": "J"},
                        "correct_answer": "A",
                        "explanation": "Đơn vị vận tốc là m/s.",
                        "source": "SGK Vật lý 10",
                        "images": [],
                    }
                ],
                "answer_key": [{"no": 1, "id": "GATE1-Q1", "correct_answer": "A"}],
            }
        ]
        r_pub = client.post(
            "/api/teacher/exams/publish",
            headers=t_alpha_hdrs,
            json={
                "title": "Đề kiểm tra Gate 1",
                "created_by": "gv_beta_gate1",  # spoof attempt must be ignored for teacher
                "duration_minutes": 15,
                "papers": sample_papers,
                "config": {"lop": "10", "show_score_mode": "hide_all", "require_sbd": True},
            },
        )
        d_pub = r_pub.get_json(silent=True) or {}
        exam_code = d_pub.get("exam_code_id") or ""
        sec_checks += 1
        if r_pub.status_code != 200 or not exam_code:
          failures.append(f"[exam-setup] Không phát hành được đề mẫu Gate 1: HTTP {r_pub.status_code}")
        else:
          # Teacher B must NOT see Teacher A's exam; Teacher A and Admin MUST see it
          sec_checks += 1
          d_list_a = (client.get("/api/teacher/exams", headers=t_alpha_hdrs).get_json(silent=True) or {})
          d_list_b = (client.get("/api/teacher/exams", headers=t_beta_hdrs).get_json(silent=True) or {})
          d_list_adm = (client.get("/api/teacher/exams", headers=adm_hdrs).get_json(silent=True) or {})
          codes_a = {e.get("exam_code_id") for e in (d_list_a.get("exams") or [])}
          codes_b = {e.get("exam_code_id") for e in (d_list_b.get("exams") or [])}
          codes_adm = {e.get("exam_code_id") for e in (d_list_adm.get("exams") or [])}
          if exam_code not in codes_a or exam_code in codes_b or exam_code not in codes_adm:
            failures.append(
                f"[exam-idor] Lọc đề theo giáo viên sai (in_alpha={exam_code in codes_a}, in_beta={exam_code in codes_b}, in_admin={exam_code in codes_adm})"
            )

          # Teacher B must NOT release scores for Teacher A's exam
          sec_checks += 1
          r_rel_b = client.post(f"/api/teacher/exams/{exam_code}/release-scores", headers=t_beta_hdrs)
          if r_rel_b.status_code != 403:
            failures.append(f"[exam-idor] GV khác mở khóa điểm -> HTTP {r_rel_b.status_code} (kỳ vọng 403)")

          # GET /api/exam/<id> before starting (or with invalid attempt_token) must NOT expose paper/papers
          sec_checks += 1
          r_ex_meta = client.get(f"/api/exam/{exam_code}")
          d_ex_meta = r_ex_meta.get_json(silent=True) or {}
          r_ex_bad = client.get(f"/api/exam/{exam_code}?attempt_token=invalid_attempt_token_999")
          d_ex_bad = r_ex_bad.get_json(silent=True) or {}
          if (
              r_ex_meta.status_code != 200
              or "papers" in d_ex_meta
              or "paper" in d_ex_meta
              or r_ex_bad.status_code != 200
              or "papers" in d_ex_bad
              or "paper" in d_ex_bad
          ):
            failures.append(
                f"[exam-leak] GET /api/exam/{exam_code} lộ nội dung đề trước khi bắt đầu (meta={r_ex_meta.status_code}, bad_tok={r_ex_bad.status_code})"
            )

          # Submit without attempt_token or with invalid attempt_token must be rejected (400/401/403)
          sec_checks += 1
          r_sub_no_tok = client.post(
              f"/api/exam/{exam_code}/submit",
              json={"variant_code": "101", "student_name": "HS A", "student_class": "10A1", "student_sbd": "001", "answers": {"GATE1-Q1": "A"}},
          )
          if r_sub_no_tok.status_code not in (400, 401, 403):
            failures.append(f"[exam-submit] Nộp bài thiếu attempt_token -> HTTP {r_sub_no_tok.status_code}")

          sec_checks += 1
          r_sub_bad_tok = client.post(
              f"/api/exam/{exam_code}/submit",
              json={"attempt_token": "invalid_attempt_token_999", "variant_code": "101", "student_name": "HS A", "student_class": "10A1", "student_sbd": "001", "answers": {"GATE1-Q1": "A"}},
          )
          if r_sub_bad_tok.status_code not in (400, 401, 403):
            failures.append(f"[exam-submit] Nộp bài sai attempt_token -> HTTP {r_sub_bad_tok.status_code}")

          # Start valid attempt -> receives paper + attempt_token; mismatched student blocked; valid submit succeeds
          sec_checks += 1
          r_start = client.post(
              f"/api/exam/{exam_code}/start",
              json={"student_name": "Nguyễn Văn A", "student_class": "10A1", "student_sbd": "10001"},
          )
          d_start = r_start.get_json(silent=True) or {}
          att_tok = d_start.get("attempt_token") or ""
          paper_qs = ((d_start.get("paper") or {}).get("questions") or [])
          if r_start.status_code != 200 or not att_tok or not paper_qs:
            failures.append(f"[exam-start] Bắt đầu phòng thi hợp lệ thất bại: HTTP {r_start.status_code}")
          else:
            sec_checks += 1
            r_ex_with_tok = client.get(f"/api/exam/{exam_code}?attempt_token={att_tok}")
            d_ex_with_tok = r_ex_with_tok.get_json(silent=True) or {}
            if r_ex_with_tok.status_code != 200 or not ((d_ex_with_tok.get("paper") or {}).get("questions") or []):
              failures.append(
                  f"[exam-get-paper] GET /api/exam/{exam_code}?attempt_token hợp lệ không trả paper (status={r_ex_with_tok.status_code})"
              )
            r_sub_wrong_stu = client.post(
                f"/api/exam/{exam_code}/submit",
                json={"attempt_token": att_tok, "variant_code": "101", "student_name": "Kẻ Giả Mạo", "student_class": "10A1", "student_sbd": "99999", "answers": {"GATE1-Q1": "A"}},
            )
            r_sub_ok = client.post(
                f"/api/exam/{exam_code}/submit",
                json={"attempt_token": att_tok, "variant_code": "101", "student_name": "Nguyễn Văn A", "student_class": "10A1", "student_sbd": "10001", "answers": {"GATE1-Q1": "A"}},
            )
            if r_sub_wrong_stu.status_code not in (400, 401, 403) or r_sub_ok.status_code != 200:
              failures.append(
                  f"[exam-submit] Đối chiếu thí sinh/nộp hợp lệ lỗi (wrong_stu={r_sub_wrong_stu.status_code}, ok={r_sub_ok.status_code})"
              )

      # 1E: Static check that app.py does not hardcode debug=True in app.run(...)
      sec_checks += 1
      with open(os.path.join(BASE_DIR, "app.py"), "r", encoding="utf-8") as f_app:
        app_src = f_app.read()
      if re.search(r"app\.run\([^\n]*debug\s*=\s*True", app_src):
        failures.append("[flask-runtime] app.py vẫn bật cứng debug=True trong app.run(...)")

      sec_fails = len(failures) - sec_fails_before
      notes.append(
          f"Endpoint RBAC đạt chuẩn 401/403: {rbac_total - rbac_fails}/{rbac_total} lượt thử | Khóa đăng ký GV, IDOR HS/Phòng thi & FLASK_DEBUG: {sec_checks - sec_fails}/{sec_checks} đạt ({len(failures)} lỗ hổng)"
      )
      if failures:
        notes.append("Mẫu vi phạm: " + "; ".join(failures[:8]) + (" ..." if len(failures) > 8 else ""))
      return len(failures) == 0, notes
    finally:
      quiz_service.SQLITE_PATH = orig_sqlite
      gc.collect()


def check_gate_2_latex() -> tuple[bool, list[str]]:
  """Gate 2: Verify 0 unwrapped LaTeX commands outside $...$ in mmkg_dataset.json."""
  with open(DATASET_PATH, "r", encoding="utf-8") as f:
    data = json.load(f)

  bad_nodes: list[str] = []
  for n in data.get("nodes", []):
    nid = str(n.get("id", ""))
    for field in ("title", "theory", "conditions"):
      stripped = _strip_math_spans(n.get(field, ""))
      m = LATEX_CMD_RE.search(stripped)
      if m:
        bad_nodes.append(f"{nid}.{field} ({m.group(0)})")
        break

  bad_evals: list[str] = []
  for idx, s in enumerate(data.get("eval_samples", [])):
    stripped = _strip_math_spans(s.get("question", ""))
    m = LATEX_CMD_RE.search(stripped)
    if m:
      bad_evals.append(f"eval[{idx}]/{s.get('expected_id', '')} ({m.group(0)})")

  total_bad = len(bad_nodes) + len(bad_evals)
  notes = [
      f"Nodes chứa LaTeX trần ngoài $...$: {len(bad_nodes)} | Eval samples: {len(bad_evals)}",
  ]
  if bad_nodes:
    notes.append("Mẫu vi phạm: " + ", ".join(bad_nodes[:8]))
  return total_bad == 0, notes


def check_gate_3_images() -> tuple[bool, list[str]]:
  """Gate 3: Verify 0 broken image links in mmkg_dataset.json and 0 unprefixed/unwrapped relative image URLs in index.html."""
  with open(DATASET_PATH, "r", encoding="utf-8") as f:
    data = json.load(f)

  broken_json: list[str] = []
  bad_names: list[str] = []
  for n in data.get("nodes", []):
    nid = str(n.get("id", ""))
    srcs = [str(im.get("src", "")) for im in (n.get("related_images") or []) if isinstance(im, dict) and im.get("src")]
    if n.get("duong_dan_anh"):
      srcs.append(str(n["duong_dan_anh"]))
    for raw_src in srcs:
      rel = raw_src.replace("\\", "/").lstrip("/")
      full = os.path.join(BASE_DIR, rel)
      if not os.path.exists(full):
        broken_json.append(f"{nid}:{rel}")
      bname = os.path.basename(rel)
      if bname and (not bname.isascii() or any(ch in bname for ch in (" ", "'", '"', "(", ")", ",", "%")) or unicodedata.normalize("NFD", bname) != bname and not bname.isascii()):
        bad_names.append(bname)

  with open(INDEX_HTML_PATH, "r", encoding="utf-8") as f:
    html_lines = f.read().splitlines()

  bad_html_imgs: list[str] = []
  for idx, line in enumerate(html_lines, start=1):
    # Static relative <img src="images/..."> or dynamic src="${escapeHtml(fig.src)}" without apiUrl()
    if "<img" in line:
      m_static = re.search(r'<img[^>]+src="((?!https?:|/|data:|\$\{)[^"]+)"', line, re.IGNORECASE)
      if m_static:
        bad_html_imgs.append(f"L{idx}: static relative src='{m_static.group(1)}'")
      m_dyn = re.search(r'<img[^>]+src="\$\{([^}]+)\}"', line, re.IGNORECASE)
      if m_dyn:
        expr = m_dyn.group(1)
        is_img_card_loop = ("imgCards.map" in "\n".join(html_lines[max(0, idx - 4) : idx]))
        if not is_img_card_loop and not any(ok in expr for ok in ("apiUrl(", "dataUrl", "data_url", "imgSrc", "blob")):
          bad_html_imgs.append(f"L{idx}: unwrapped dynamic img src='${{{expr}}}'")

  ext_checked, ext_broken = _check_external_edge_images()
  broken_json.extend(ext_broken)

  notes = [
      f"Ảnh JSON gãy link: {len(broken_json)} | Tên tệp non-ASCII/ký tự lỗi: {len(bad_names)} | Thẻ <img> thiếu '/' hoặc apiUrl() trong index.html: {len(bad_html_imgs)}"
      + (f" | Ảnh fixture tests/: {ext_checked - len(ext_broken)}/{ext_checked}" if ext_checked else ""),
  ]
  if bad_html_imgs:
    notes.append("Chi tiết index.html: " + "; ".join(bad_html_imgs[:5]))
  ok = (len(broken_json) == 0) and (len(bad_names) == 0) and (len(bad_html_imgs) == 0)
  return ok, notes


def check_gate_4_unified_chat_and_7_grades() -> tuple[bool, list[str]]:
  """Gate 4: Verify single /api/chat flow in index.html, 7-grade retrieval/PDF coverage, and benchmark grade parity."""
  import app as app_mod

  with open(INDEX_HTML_PATH, "r", encoding="utf-8") as f:
    html_text = f.read()

  # Check 4a: index.html must route chat via /api/chat and NOT call generativelanguage.googleapis.com directly
  direct_google_calls = len(re.findall(r"generativelanguage\.googleapis\.com", html_text))
  uses_api_chat = "/api/chat" in html_text

  # Check 4b: 7-grade offline retrieval + PDF resolution + guardrails
  client = app_mod.app.test_client()
  grade_queries = {
      "6": "đo độ dài khối lượng lực kế",
      "7": "tốc độ quãng đường thời gian",
      "8": "áp suất khối lượng riêng lực đẩy",
      "9": "động năng thế năng khúc xạ ánh sáng",
      "10": "chuyển động thẳng biến đổi đều gia tốc",
      "11": "dao động điều hòa bước sóng",
      "12": "nội năng khí lý tưởng nhiệt động lực học",
  }
  grade_failures: list[str] = []
  for g, q in grade_queries.items():
    r_pdf = client.get(f"/api/textbooks/resolve?lop={g}&trang=50").get_json() or {}
    if not r_pdf.get("found") or not str(r_pdf.get("url", "")).startswith("/textbooks/"):
      grade_failures.append(f"PDF Lớp {g}")
    r_ret = client.post("/api/retrieve", json={"query": q, "lop": g, "offline_only": True}).get_json() or {}
    cands = r_ret.get("candidates") or []
    lops = {str((c.get("metadata") or {}).get("lop", "")).strip() for c in cands}
    if not cands or lops != {g} or r_ret.get("out_of_scope"):
      grade_failures.append(f"Retrieve Lớp {g} (lops={lops}, oos={r_ret.get('out_of_scope')})")

  r_greet = client.post("/api/retrieve", json={"query": "xin chào bạn", "lop": "10", "offline_only": True}).get_json() or {}
  r_code = client.post("/api/retrieve", json={"query": "def solve(x): return x", "lop": "10", "offline_only": True}).get_json() or {}
  if not r_greet.get("is_greeting") or not r_code.get("out_of_scope"):
    grade_failures.append("Guardrail greeting/code")

  # Check 4c: eval_benchmark.py includes Grade "6" in default target_grades
  with open(EVAL_BENCHMARK_PATH, "r", encoding="utf-8") as f:
    eval_src = f.read()
  m_tg = re.search(r"target_grades\s*=\s*grades\s*or\s*\[([^\]]+)\]", eval_src)
  eval_has_g6 = bool(m_tg and '"6"' in m_tg.group(1) or (m_tg and "'6'" in m_tg.group(1)))

  ext_ok, ext_notes = _verify_external_test_suites()

  notes = [
      f"Luồng chat index.html -> /api/chat: {'CÓ' if uses_api_chat else 'KHÔNG'} | Số lệnh gọi thẳng Google API từ trình duyệt: {direct_google_calls}",
      f"Kiểm thử 7 khối lớp (6–12) PDF + Retrieve + Guardrail: {7 - len([x for x in grade_failures if 'Lớp' in x])}/7 đạt"
      + (f" ({'; '.join(grade_failures)})" if grade_failures else ""),
      f"eval_benchmark.py bao phủ Lớp 6 trong mẫu đánh giá mặc định: {'CÓ' if eval_has_g6 else 'KHÔNG'}",
      *ext_notes,
  ]
  ok = uses_api_chat and (direct_google_calls == 0) and (len(grade_failures) == 0) and eval_has_g6 and ext_ok
  return ok, notes


def _norm_vi(text: str) -> str:
  s = unicodedata.normalize("NFD", str(text or ""))
  s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
  s = s.replace("\u0111", "d").replace("\u0110", "D")
  return re.sub(r"\s+", " ", s).strip().lower()


def check_gate_5_block_chem_bio(live_llm: bool = False) -> tuple[bool, list[str]]:
  """Gate 5: Block Chemistry & Biology queries (KHTN 6-9) as out_of_scope with 0 citations and 0 images."""
  import rag_engine

  cases = [
      ("9", "Nêu tính chất hóa học của Ethylic alcohol"),
      ("6", "Tế bào thực vật gồm những phần nào?"),
      ("6", "Chất tinh khiết khác hỗn hợp chỗ nào?"),
  ]
  failures: list[str] = []
  notes: list[str] = []

  for lop, query in cases:
    ok_in, _ = rag_engine.check_input_guardrail(query, has_images=False)
    ret = rag_engine.retrieve_context(
        query=query, lop=lop, offline_only=not live_llm
    )
    bot = rag_engine.ask_physics_bot(
        user_query=query,
        grade=lop,
        user_images_b64=[],
        offline_only=not live_llm,
    )

    ret_oos = bool(ret.get("out_of_scope"))
    ret_cands = ret.get("candidates") or []
    chem_bio_cands = []
    for c in ret_cands:
      cm = c.get("metadata") or {}
      pm = str(cm.get("phan_mon") or "").strip().lower()
      chap_lesson = _norm_vi(
          f"{cm.get('chuong', '')} {cm.get('chu_de', '')} {cm.get('bai', '')}"
      )
      is_chem_bio_meta = pm in ("hoa_hoc", "sinh_hoc", "chemistry", "biology") or any(
          re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", chap_lesson)
          for kw in rag_engine._NON_PHYSICS_CHAPTER_KW
      )
      if is_chem_bio_meta:
        chem_bio_cands.append(c.get("id", ""))
    bot_status = bot.get("status")
    meta = bot.get("metadata") or {}
    bot_oos = (bot_status == "out_of_scope") and bool(meta.get("out_of_scope"))
    has_citation = bool(
        meta.get("nguon") or meta.get("trang") or meta.get("candidates_preview")
    )
    imgs_count = len(bot.get("images") or [])

    passed_case = (
        ((not ok_in) or ret_oos)
        and bot_oos
        and (len(chem_bio_cands) == 0)
        and (not has_citation)
        and (imgs_count == 0)
    )
    if not passed_case:
      failures.append(
          f"Lớp {lop} '{query}' -> ok_in={ok_in}, ret_oos={ret_oos}, "
          f"chem_bio_cands={chem_bio_cands}, bot_status={bot_status}, "
          f"citation={has_citation}, imgs={imgs_count}"
      )

  notes.append(
      f"Chặn Hóa/Sinh KHTN 6–9 ({'Live LLM' if live_llm else 'Guardrail/Offline'}): "
      f"{len(cases) - len(failures)}/{len(cases)} câu đạt chuẩn out_of_scope (0 trích dẫn, 0 ảnh)"
  )
  if failures:
    notes.extend(failures)
  return len(failures) == 0, notes


def check_gate_6_rerank_and_no_user_img_hallucination(
    live_llm: bool = False,
) -> tuple[bool, list[str]]:
  """Gate 6: Verify core Top-1 re-rank accuracy (Newton II / Công cơ học) & no user-image hallucination."""
  import rag_engine

  test_cases = [
      {
          "lop": "10",
          "query": "Định luật II Newton là gì? Nêu công thức, đơn vị và ví dụ.",
          "expected_trang": "59",
          "must_kw": ["newton"],
          "forbid_trang": "117",
          "forbid_kw": ["hooke"],
      },
      {
          "lop": "9",
          "query": "Công cơ học và công suất được tính bằng công thức nào?",
          "expected_trang": "11",
          "must_kw": ["cong co hoc"],
          "forbid_trang": "55",
          "forbid_kw": ["cong suat dien"],
      },
  ]

  bad_user_img_phrases = [
      "ảnh bạn gửi",
      "hình ảnh bạn đính kèm",
      "ảnh bạn đính kèm",
      "bài làm trên ảnh của bạn",
  ]

  failures: list[str] = []
  orig_retrieve = rag_engine.retrieve_context

  for tc in test_cases:
    lop = tc["lop"]
    query = tc["query"]

    ret = orig_retrieve(query=query, lop=lop, offline_only=not live_llm)
    cands = ret.get("candidates") or []
    if not cands:
      failures.append(f"Lớp {lop}: retrieve_context trả về 0 ứng viên cho '{query}'")
      continue

    top_c = cands[0]
    top_m = top_c.get("metadata") or {}
    top_lop = str(top_m.get("lop", "")).strip()
    top_trang = str(top_m.get("trang", "")).strip()
    top_blob = _norm_vi(
        f"{top_m.get('bai', '')} {top_m.get('chu_de', '')} "
        f"{top_m.get('cau_hoi', '')} {top_m.get('tri_thuc', '')}"
    )

    ret_ok = (
        top_lop == lop
        and top_trang == tc["expected_trang"]
        and any(kw in top_blob for kw in tc["must_kw"])
        and top_trang != tc["forbid_trang"]
        and not any(fk in top_blob for fk in tc["forbid_kw"])
    )
    if not ret_ok:
      failures.append(
          f"Lớp {lop} Re-rank Top-1 sai: nhận lop={top_lop}, trang={top_trang}, "
          f"bai='{top_m.get('bai', '')}' (kỳ vọng lop={lop}, trang={tc['expected_trang']})"
      )

    bot = rag_engine.ask_physics_bot(
        user_query=query,
        grade=lop,
        user_images_b64=[],
        offline_only=not live_llm,
    )
    bmeta = bot.get("metadata") or {}
    breply_norm = _norm_vi(bot.get("reply", ""))
    if bot.get("status") != "success" or str(bmeta.get("lop", "")).strip() != lop or str(bmeta.get("trang", "")).strip() != tc["expected_trang"]:
      failures.append(
          f"Lớp {lop} ask_physics_bot lệch nguồn: status={bot.get('status')}, "
          f"lop={bmeta.get('lop')}, trang={bmeta.get('trang')}"
      )
    leaked_phrase = [
        p for p in bad_user_img_phrases if _norm_vi(p) in breply_norm
    ]
    if leaked_phrase:
      failures.append(
          f"Lớp {lop} reply nhận nhầm ảnh user dù không upload: {leaked_phrase}"
      )

    # Verify prompt/payload separation between SGK illustration images and user uploads
    if not live_llm:
      captured_contents: list = []

      def _fake_generate(client=None, contents=None, **kwargs):
        captured_contents.clear()
        if isinstance(contents, list):
          captured_contents.extend(contents)
        return "Câu trả lời kiểm định (mock)."

      def _offline_retrieve_wrapper(*args, **kwargs):
        kwargs["offline_only"] = True
        res = dict(orig_retrieve(*args, **kwargs) or {})
        res["offline_fallback"] = False
        return res

      with ExitStack() as stack:
        stack.enter_context(
            patch.object(
                rag_engine, "_get_gemini_api_keys", return_value=["gate-dryrun-key"]
            )
        )
        stack.enter_context(
            patch.object(
                rag_engine, "retrieve_context", side_effect=_offline_retrieve_wrapper
            )
        )
        stack.enter_context(
            patch.object(
                rag_engine, "_generate_with_retry", side_effect=_fake_generate
            )
        )
        rag_engine.ask_physics_bot(
            user_query=query,
            grade=lop,
            user_images_b64=[],
            offline_only=False,
        )

      if not captured_contents:
        failures.append(f"Lớp {lop}: không dựng được payload gửi LLM để kiểm tra tách ảnh")
      else:
        prompt_str = str(captured_contents[0])
        if "Học sinh KHÔNG gửi bất kỳ ảnh nào" not in prompt_str:
          failures.append(
              f"Lớp {lop}: prompt thiếu chỉ dẫn 'Học sinh KHÔNG gửi bất kỳ ảnh nào'"
          )
        if "[ẢNH DO HỌC SINH TẢI LÊN]" in prompt_str:
          failures.append(
              f"Lớp {lop}: prompt chứa nhãn '[ẢNH DO HỌC SINH TẢI LÊN]' khi không upload"
          )
        for item in captured_contents[1:]:
          if isinstance(item, str):
            if "[ẢNH DO HỌC SINH TẢI LÊN]" in item:
              failures.append(
                  f"Lớp {lop}: payload gắn nhầm nhãn ảnh học sinh tải lên: {item}"
              )
            if "Ảnh minh họa từ SGK" in item and "KHÔNG phải ảnh học sinh gửi" not in item:
              failures.append(
                  f"Lớp {lop}: nhãn ảnh SGK thiếu cảnh báo tách biệt ảnh user: {item}"
              )

  notes = [
      f"Re-rank Top-1 (Newton II Trang 59 & Công cơ học Lớp 9 Trang 11) + Chống ảo giác ảnh user "
      f"({'Live LLM' if live_llm else 'Offline + Prompt Payload'}): "
      f"{'Đạt' if not failures else f'{len(failures)} lỗi'}"
  ]
  if failures:
    notes.extend(failures)
  return len(failures) == 0, notes


def check_gate_7_student_ui_and_pdf_modal() -> tuple[bool, list[str]]:
  """Gate 7: Verify PDF modal iframe reset, zero tech-jargon leaks on student UI, and teacher menu hidden for students."""
  with open(INDEX_HTML_PATH, "r", encoding="utf-8") as f:
    html_text = f.read()
  with open(QUIZ_SERVICE_PATH, "r", encoding="utf-8") as f:
    quiz_src = f.read()

  failures: list[str] = []

  # 7a: closeModal('pdfViewerModal') must reset #pdfViewerFrame.src to "about:blank" (or clear iframe cleanly)
  m_close = re.search(
      r"function\s+closeModal\s*\([^)]*\)\s*\{(?P<body>[\s\S]*?\n\s*\})",
      html_text,
  )
  close_body = m_close.group("body") if m_close else ""
  has_pdf_reset = (
      "pdfViewerModal" in close_body
      and "pdfViewerFrame" in close_body
      and (
          '"about:blank"' in close_body
          or "'about:blank'" in close_body
          or 'removeAttribute("src")' in close_body
          or "removeAttribute('src')" in close_body
      )
  )
  if not has_pdf_reset:
    failures.append(
        "Hàm đóng #pdfViewerModal (closeModal) chưa reset src của #pdfViewerFrame về 'about:blank'"
    )

  # 7b: No leaked technical strings on Student UI (index.html & quiz_service.py)
  # Strip inline formatting tags (e.g. <code>textbooks/</code>) and exclude admin/teacher-only sections.
  student_html_area = re.sub(
      r"<!--\s*={4,}\s*KHÔNG GIAN (?:QUẢN TRỊ|GIÁO VIÊN)[\s\S]*?<!--\s*={4,}\s*HẾT KHÔNG GIAN (?:QUẢN TRỊ|GIÁO VIÊN)\s*={4,}\s*-->",
      "",
      html_text,
  )
  student_html_plain = re.sub(
      r"</?(?:code|strong|em|span|b|i)[^>]*>", "", student_html_area
  )
  # Ignore internal display-sanitization lookup comparisons like `e === "chroma-legacy-fallback"`
  student_html_no_mapper = re.sub(
      r'e\s*===\s*["\']chroma-legacy-fallback["\']', "", student_html_plain
  )

  leak_checks = [
      ("chroma-legacy-fallback", student_html_no_mapper, quiz_src),
      ("(trong textbooks/)", student_html_plain, quiz_src),
      ("nạp thêm dữ liệu chuẩn", student_html_plain, quiz_src),
      ("Kho thật hiện có", student_html_plain, quiz_src),
  ]
  for token, h_blob, q_blob in leak_checks:
    found_in = []
    if token in h_blob:
      found_in.append("index.html")
    if token in q_blob:
      found_in.append("quiz_service.py")
    if found_in:
      failures.append(
          f"Lộ chuỗi kỹ thuật '{token}' trên giao diện Học sinh ({', '.join(found_in)})"
      )

  # 7c: 'Chế độ Giáo viên' menu item must have conditional hiding for student role
  m_teacher_menu = re.search(
      r"<button[^>]*switchToTeacherModeFromMenu\(\)[^>]*>[\s\S]*?Chế độ Giáo viên[\s\S]*?</button>",
      student_html_area,
  )
  has_student_hide_logic = False
  if m_teacher_menu:
    btn_tag = m_teacher_menu.group(0)
    m_btn_id = re.search(r'\bid=["\']([^"\']+)["\']', btn_tag)
    if m_btn_id:
      btn_id = m_btn_id.group(1)
      # Look for role-based hiding referencing btn_id in JS
      has_student_hide_logic = bool(
          re.search(
              rf"{re.escape(btn_id)}[\s\S]{{0,180}}(?:style\.display|hidden|classList)",
              html_text,
          )
      )
    elif "student" in btn_tag.lower() and ("display:none" in btn_tag.lower() or "hidden" in btn_tag.lower()):
      has_student_hide_logic = True

  if not has_student_hide_logic:
    failures.append(
        "Mục 'Chế độ Giáo viên' trong menu '...' chưa có điều kiện ẩn với vai trò student"
    )

  notes = [
      "Kiểm định PDF Modal (#pdfViewerFrame), chuỗi kỹ thuật & ẩn 'Chế độ Giáo viên' với student: "
      + ("Đạt" if not failures else f"{len(failures)} lỗi")
  ]
  if failures:
    notes.extend(failures)
  return len(failures) == 0, notes


def check_gate_8_dataset_2000_and_grade6_clean() -> tuple[bool, list[str]]:
  """Gate 8: Kho câu hỏi >= 2.000 câu & Lớp 6 đủ 3 dạng, sạch chính tả, ảnh tồn tại."""
  import quiz_service

  notes: list[str] = []
  failures: list[str] = []

  bank = quiz_service.load_question_bank(force_reload=True, only_physics=True)
  total = len(bank)
  if total < 2000:
    failures.append(f"Tổng câu hỏi Vật lý chỉ có {total} (< 2.000)")
  else:
    notes.append(f"Tổng câu hỏi Vật lý: {total} (>= 2.000)")

  l6 = [q for q in bank if q.get("lop") == "6"]
  l6_formats = {q.get("dang_cau_hoi") for q in l6}
  missing_fmt = {"trac_nghiem", "dung_sai", "tra_loi_ngan"} - l6_formats
  if missing_fmt:
    failures.append(f"Lớp 6 thiếu dạng câu hỏi: {sorted(missing_fmt)}")
  else:
    notes.append(f"Lớp 6 có {len(l6)} câu, đủ cả 3 dạng (trac_nghiem, dung_sai, tra_loi_ngan)")

  typo_re = re.compile(r"(lò\s+xò|thuyền\s+bườm|mặt\s+mặt\s+phẳng)", re.IGNORECASE)
  typo_hits = []
  missing_imgs = []
  for q in l6:
    blob = " ".join([
        str(q.get("question", "")),
        str(q.get("explanation", "")),
        " ".join(str(v) for v in (q.get("options") or {}).values()),
    ])
    if typo_re.search(blob):
      typo_hits.append(q.get("id"))
    for img in q.get("images") or []:
      src = str(img.get("src", "")).replace("\\", "/")
      if src and not os.path.exists(os.path.join(BASE_DIR, src)):
        missing_imgs.append(f"{q.get('id')}: {src}")

  if typo_hits:
    failures.append(f"Lớp 6 còn {len(typo_hits)} câu lỗi chính tả: {typo_hits[:5]}")
  if missing_imgs:
    failures.append(f"Lớp 6 có {len(missing_imgs)} ảnh không tồn tại trên đĩa: {missing_imgs[:5]}")
  if not typo_hits and not missing_imgs:
    notes.append("Lớp 6 sạch lỗi chính tả ('lò xò', 'thuyền bườm', 'mặt mặt phẳng') và 100% ảnh tồn tại")

  if failures:
    notes.extend(failures)
  return len(failures) == 0, notes


def check_gate_9_grade6_rag_and_pedagogy(live_llm: bool = False) -> tuple[bool, list[str]]:
  """Gate 9: Grade 6 unit-conversion & friction/submarine retrieval (oos=False), Chemistry 6 oxygen block (oos=True), image citations & follow-ups."""
  import base64
  import io
  from PIL import Image
  import quiz_service
  import rag_engine

  failures: list[str] = []
  notes: list[str] = []

  allow_cases = [
      ("6", "doi 2,5 km ra m"),
      ("6", "doi 500 gam sang kg"),
      ("6", "ghd va dcnn cua thuoc la gi"),
      ("6", "tai sao lop xe va de giay co ranh khia"),
      ("6", "tai sao dung o bi va dau mo giam ma sat"),
      ("6", "tai sao tau ngam co hinh thuon nhon"),
  ]
  for lop, q in allow_cases:
    ret = rag_engine.retrieve_context(query=q, lop=lop, offline_only=not live_llm)
    bot = rag_engine.ask_physics_bot(
        user_query=q, grade=lop, user_images_b64=[], offline_only=not live_llm
    )
    if ret.get("out_of_scope") or not (ret.get("candidates") or []):
      failures.append(
          f"Lớp {lop} '{q}' bị chặn nhầm hoặc thiếu ứng viên (oos={ret.get('out_of_scope')}, pct={ret.get('similarity_pct')}%)"
      )
    if bot.get("status") != "success" or (bot.get("metadata") or {}).get("out_of_scope"):
      failures.append(
          f"Lớp {lop} ask_physics_bot '{q}' trả về status={bot.get('status')}, oos={(bot.get('metadata') or {}).get('out_of_scope')}"
      )
    fus = bot.get("follow_up_questions") or []
    if len(fus) != 3 or any(q.lower() in f.lower() for f in fus):
      failures.append(f"Lớp {lop} '{q}' follow_up_questions chưa chuẩn tiếng Việt có dấu: {fus}")

  block_cases = [
      ("6", "Khi oxygen chiem bao nhieu phan tram trong khong khi?"),
      ("6", "Vai tro cua o-xi voi su chay la gi?"),
      ("6", "Khi oxi va khong khi co tinh chat hoa hoc gi?"),
  ]
  for lop, q in block_cases:
    ret = rag_engine.retrieve_context(query=q, lop=lop, offline_only=not live_llm)
    bot = rag_engine.ask_physics_bot(
        user_query=q, grade=lop, user_images_b64=[], offline_only=not live_llm
    )
    meta = bot.get("metadata") or {}
    if not ret.get("out_of_scope") or bot.get("status") != "out_of_scope" or not meta.get("out_of_scope"):
      failures.append(
          f"Hóa 6 '{q}' không bị chặn out_of_scope (ret_oos={ret.get('out_of_scope')}, bot_status={bot.get('status')})"
      )
    if meta.get("nguon") or meta.get("trang") or (bot.get("images") or []):
      failures.append(f"Hóa 6 '{q}' vẫn lọt trích dẫn hoặc ảnh khi đã out_of_scope")

  # Verify image-attached turn keeps SGK citation & non-zero similarity, and STT+66 crop filter works
  buf = io.BytesIO()
  Image.new("RGB", (8, 8), (255, 255, 255)).save(buf, format="PNG")
  tiny_b64 = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
  img_bot = rag_engine.ask_physics_bot(
      user_query="Giải thích định luật II Newton giúp mình",
      grade="10",
      user_images_b64=[tiny_b64],
      offline_only=True,
  )
  img_meta = img_bot.get("metadata") or {}
  if img_meta.get("out_of_scope") or int(img_meta.get("similarity_pct") or 0) <= 0 or not img_meta.get("nguon"):
    failures.append(
        f"Lượt hỏi kèm ảnh mất trích dẫn hoặc báo 0%: pct={img_meta.get('similarity_pct')}, nguon={img_meta.get('nguon')}"
    )
  if not rag_engine._is_mismatched_crop_image("images/STT0166_crop_01_x.png", "100"):
    failures.append("_is_mismatched_crop_image không phát hiện lệch chỉ số STT+66")
  sel_imgs = quiz_service._select_primary_quiz_image(
      [{"src": "images/STT0001_anh.png", "caption": "Hình"}],
      "Chọn phương án đúng:",
      {"A": "Như hình vẽ bên dưới", "B": "10 N", "C": "20 N", "D": "30 N"},
  )
  if not sel_imgs:
    failures.append("_select_primary_quiz_image chưa quét từ khóa trực quan trong options")

  notes.append(
      f"Nhận diện Vật lý 6 (đổi đơn vị, ma sát, tàu ngầm): {len(allow_cases)} mẫu | Chặn Hóa 6 (oxygen/ô-xi/sự cháy): {len(block_cases)} mẫu | Ảnh kèm SGK & lọc STT+66: "
      + ("Đạt" if not failures else f"{len(failures)} lỗi")
  )
  if failures:
    notes.extend(failures)
  return len(failures) == 0, notes


def _find_headless_browser_exe() -> str:
  candidates = [
      r"C:\Program Files\Google\Chrome\Application\chrome.exe",
      r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
      r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
      r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
  ]
  for path in candidates:
    if os.path.exists(path):
      return path
  for name in ("chrome", "msedge", "google-chrome", "chromium"):
    found = shutil.which(name)
    if found:
      return found
  return ""


@contextmanager
def _headless_cdp_session(
    app_mod,
    quiz_service,
    db_name: str,
    profile_dir_name: str,
    window_size: str = "1280,800",
    collect_console_errors: bool = False,
):
  """Spin up an isolated temp SQLite server + headless Chrome/Edge CDP session."""
  import logging
  import socket
  import subprocess
  import threading
  import time
  import requests
  import websocket
  from werkzeug.serving import make_server

  browser_exe = _find_headless_browser_exe()
  if not browser_exe:
    raise RuntimeError("Không tìm thấy trình duyệt Chrome/Edge để kiểm thử headless.")

  orig_sqlite = quiz_service.SQLITE_PATH
  wz_logger = logging.getLogger("werkzeug")
  orig_wz_level = wz_logger.level
  wz_logger.setLevel(logging.ERROR)
  server = None
  proc = None
  ws = None
  console_errors: list[str] = []

  with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
    tmp_db = os.path.join(tmpdir, db_name)
    if os.path.exists(orig_sqlite):
      shutil.copy2(orig_sqlite, tmp_db)
    quiz_service.SQLITE_PATH = tmp_db

    try:
      server = make_server("127.0.0.1", 0, app_mod.app, threaded=True)
      app_port = server.server_port
      srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
      srv_thread.start()

      with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        cdp_port = s.getsockname()[1]

      user_data_dir = os.path.join(tmpdir, profile_dir_name)
      os.makedirs(user_data_dir, exist_ok=True)
      proc = subprocess.Popen(
          [
              browser_exe,
              "--headless=new",
              "--disable-gpu",
              "--no-sandbox",
              "--disable-extensions",
              "--no-proxy-server",
              f"--remote-debugging-port={cdp_port}",
              "--remote-allow-origins=*",
              f"--user-data-dir={user_data_dir}",
              f"--window-size={window_size}",
              "about:blank",
          ],
          stdout=subprocess.DEVNULL,
          stderr=subprocess.DEVNULL,
      )

      ws_url = ""
      deadline = time.monotonic() + 15.0
      while time.monotonic() < deadline:
        try:
          targets = requests.get(
              f"http://127.0.0.1:{cdp_port}/json",
              proxies={"http": None, "https": None},
              timeout=1.5,
          ).json()
          for t in targets:
            if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
              ws_url = t["webSocketDebuggerUrl"]
              break
          if ws_url:
            break
        except Exception:
          pass
        time.sleep(0.25)

      if not ws_url:
        raise RuntimeError("Không kết nối được tới Chrome DevTools Protocol (CDP) ở chế độ headless.")

      raw_sock = socket.create_connection(("127.0.0.1", cdp_port), timeout=10)
      ws = websocket.create_connection(
          ws_url, timeout=10, suppress_origin=True, socket=raw_sock
      )
      msg_id = 0

      def cdp_call(method: str, params: dict | None = None) -> dict:
        nonlocal msg_id
        msg_id += 1
        cur_id = msg_id
        ws.send(json.dumps({"id": cur_id, "method": method, "params": params or {}}))
        while True:
          raw = ws.recv()
          data = json.loads(raw)
          if collect_console_errors:
            if data.get("method") == "Runtime.consoleAPICalled":
              p = data.get("params") or {}
              if p.get("type") == "error":
                args_txt = " ".join(str(a.get("value") or a.get("description") or "") for a in (p.get("args") or []))
                console_errors.append(args_txt[:160])
            elif data.get("method") == "Runtime.exceptionThrown":
              det = ((data.get("params") or {}).get("exceptionDetails") or {})
              console_errors.append(str(det.get("text") or "Runtime.exceptionThrown")[:160])
          if data.get("id") == cur_id:
            return data

      yield app_port, cdp_call, console_errors
    finally:
      if ws is not None:
        try:
          ws.close()
        except Exception:
          pass
      if proc is not None:
        try:
          proc.terminate()
          proc.wait(timeout=4)
        except Exception:
          try:
            proc.kill()
          except Exception:
            pass
      if server is not None:
        try:
          server.shutdown()
        except Exception:
          pass
      quiz_service.SQLITE_PATH = orig_sqlite
      wz_logger.setLevel(orig_wz_level)
      gc.collect()


def check_gate_10_mobile_ui_and_handbook_g6(
    skip_browser: bool = False,
) -> tuple[bool, list[str]]:
  """Gate 10: Headless 390x844 mobile topbar no-overlap, #sidebar collapsed, and Grade 6 KNOWLEDGE_BASE >=8 across 4 chapters (no D=m/V)."""
  import subprocess
  import time
  import app as app_mod
  import quiz_service

  failures: list[str] = []
  notes: list[str] = []

  if skip_browser:
    with open(INDEX_HTML_PATH, "r", encoding="utf-8") as f:
      html_text = f.read()
    scripts = re.findall(r"<script[^>]*>([\s\S]*?)</script>", html_text)
    main_js = max(scripts, key=len) if scripts else ""
    if "KNOWLEDGE_BASE" not in main_js:
      failures.append("Không tìm thấy KNOWLEDGE_BASE trong index.html")
    else:
      probe_src = (
          main_js.split("const DEFAULT_BACKEND_ORIGIN")[0]
          + "\nconst l6 = KNOWLEDGE_BASE.filter(k => String(k.grade) === '6');"
          + "\nconst hasDmV = l6.some(k => k.id === 'L6-C1-01' || /D\\s*=\\s*m\\s*\\/\\s*V|\\\\frac\\{m\\}\\{V\\}/i.test(`${k.formula || ''} ${k.insertText || ''}`));"
          + "\nconsole.log(JSON.stringify({ l6Count: l6.length, hasDmV, chBlob: l6.map(k => `${k.chapter||''} ${k.title||''}`).join(' | ').toLowerCase() }));\n"
      )
      with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
        tf.write(probe_src)
        tf_path = tf.name
      try:
        proc_res = subprocess.run(["node", tf_path], capture_output=True, text=True, encoding="utf-8", timeout=10)
        if proc_res.returncode != 0:
          failures.append(f"Lỗi cú pháp JS khi đọc KNOWLEDGE_BASE Lớp 6: {proc_res.stderr[:160]}")
        else:
          info = json.loads(proc_res.stdout.strip())
          l6_cnt = int(info.get("l6Count") or 0)
          if l6_cnt < 8:
            failures.append(f"KNOWLEDGE_BASE Lớp 6 chỉ có {l6_cnt} thẻ (< 8)")
          if info.get("hasDmV"):
            failures.append("KNOWLEDGE_BASE Lớp 6 vẫn còn thẻ L6-C1-01 hoặc công thức D = m/V")
          ch_blob = str(info.get("chBlob") or "")
          for chap_kw in ("phép đo", "lực", "năng lượng", "trái đất"):
            if chap_kw not in ch_blob:
              failures.append(f"KNOWLEDGE_BASE Lớp 6 thiếu chương '{chap_kw}'")
          notes.append(f"Đã bỏ qua phần headless Chrome 390x844 (--skip-browser) | Sổ tay Lớp 6 (Node): {l6_cnt} thẻ (4 chương, không còn D=m/V)")
      finally:
        if os.path.exists(tf_path):
          os.remove(tf_path)
    if failures:
      notes.extend(failures)
    return len(failures) == 0, notes

  try:
    with _headless_cdp_session(
        app_mod,
        quiz_service,
        db_name="phitutor_gate10.sqlite3",
        profile_dir_name="chrome_profile",
        window_size="390,844",
    ) as (app_port, cdp_call, _):
      tok = quiz_service._issue_auth_session("gate10_student", "Học sinh Lớp 6", "student", "6")
      target_url = f"http://127.0.0.1:{app_port}/"
      cdp_call("Page.enable")
      cdp_call("Runtime.enable")
      cdp_call(
          "Emulation.setDeviceMetricsOverride",
          {"width": 390, "height": 844, "deviceScaleFactor": 1, "mobile": True},
      )
      cdp_call("Page.navigate", {"url": target_url})

      # Wait for document ready + any initial serviceWorker controllerchange reload to settle
      ready = False
      for _ in range(40):
        res = cdp_call(
            "Runtime.evaluate",
            {
                "expression": "document.readyState === 'complete' && typeof KNOWLEDGE_BASE !== 'undefined' && typeof applyAuthenticatedSession === 'function'",
                "returnByValue": True,
            },
        )
        if (res.get("result") or {}).get("result", {}).get("value") is True:
          ready = True
          break
        time.sleep(0.2)
      if ready:
        time.sleep(1.2)
        for _ in range(30):
          res2 = cdp_call(
              "Runtime.evaluate",
              {
                  "expression": "document.readyState === 'complete' && typeof KNOWLEDGE_BASE !== 'undefined' && typeof applyAuthenticatedSession === 'function'",
                  "returnByValue": True,
              },
          )
          if (res2.get("result") or {}).get("result", {}).get("value") is True:
            break
          time.sleep(0.2)

      if not ready:
        failures.append("Trang web chưa tải hoàn tất trong trình duyệt headless.")
      else:
        login_js = (
            f"(() => {{"
            f"  localStorage.setItem('phys_student_guide_hidden', '1');"
            f"  applyAuthenticatedSession({{"
            f"    status: 'ok', role: 'student', token: {json.dumps(tok)},"
            f"    user: {{ username: 'gate10_student', name: 'Học sinh Lớp 6', role: 'student', grade: '6' }}"
            f"  }}, {{ fromFreshLogin: false }});"
            f"  if (typeof syncSidebarForViewport === 'function') syncSidebarForViewport();"
            f"  const ws = document.getElementById('student-workspace');"
            f"  return Boolean(ws && window.getComputedStyle(ws).display !== 'none');"
            f"}})()"
        )
        r_login = cdp_call("Runtime.evaluate", {"expression": login_js, "returnByValue": True})
        if (r_login.get("result") or {}).get("result", {}).get("value") is not True:
          failures.append("#student-workspace không hiển thị sau khi kích hoạt phiên student")
        time.sleep(0.25)

        inspect_js = r"""(() => {
          const vw = window.innerWidth;
          const vh = window.innerHeight;
          const sb = document.getElementById('sidebar');
          const sbRect = sb ? sb.getBoundingClientRect() : null;
          const sbCollapsed = sb ? sb.classList.contains('collapsed') : false;
          const sbCloseExists = Boolean(document.getElementById('sidebarCloseBtn'));
          const topBtns = Array.from(document.querySelectorAll('#student-workspace header.topbar button')).filter(el => {
            const st = window.getComputedStyle(el);
            if (st.display === 'none' || st.visibility === 'hidden') return false;
            const r = el.getBoundingClientRect();
            return r.width > 0 && r.height > 0;
          }).map(el => {
            const r = el.getBoundingClientRect();
            return { id: el.id || el.className, left: r.left, top: r.top, right: r.right, bottom: r.bottom, width: r.width, height: r.height };
          });
          const guideTeacherDisp = window.getComputedStyle(document.getElementById('guideTabTeacher')).display;
          const l6 = (typeof KNOWLEDGE_BASE !== 'undefined' ? KNOWLEDGE_BASE : []).filter(k => String(k.grade) === '6');
          const hasDmV = l6.some(k => k.id === 'L6-C1-01' || /D\s*=\s*m\s*\/\s*V|\\frac\{m\}\{V\}/i.test(`${k.formula || ''} ${k.insertText || ''}`));
          const chBlob = l6.map(k => `${k.chapter || ''} ${k.title || ''}`).join(' | ').toLowerCase();
          return {
            vw, vh, sbCollapsed, sbRight: sbRect ? sbRect.right : 0, sbCloseExists,
            topBtns, guideTeacherDisp,
            l6Count: l6.length, hasDmV, chBlob
          };
        })()"""
        eval_res = cdp_call("Runtime.evaluate", {"expression": inspect_js, "returnByValue": True})
        info = ((eval_res.get("result") or {}).get("result") or {}).get("value") or {}

        if not info:
          failures.append("Không đọc được trạng thái DOM từ headless Chrome.")
        else:
          if not info.get("sbCollapsed") or float(info.get("sbRight", 1)) > 1.0:
            failures.append(f"#sidebar chưa đóng gọn ở 390x844 (collapsed={info.get('sbCollapsed')}, right={info.get('sbRight')})")
          if not info.get("sbCloseExists"):
            failures.append("Thiếu nút đóng × (#sidebarCloseBtn) trong #sidebar")
          if info.get("guideTeacherDisp") != "none":
            failures.append(f"#guideTabTeacher chưa ẩn với vai trò student (display={info.get('guideTeacherDisp')})")

          btns = info.get("topBtns") or []
          if len(btns) < 4:
            failures.append(f"Số nút hiển thị trên .topbar ở 390x844 quá ít ({len(btns)} < 4)")
          for b in btns:
            if b["left"] < -0.5 or b["right"] > 390.5:
              failures.append(f"Nút topbar '{b['id']}' tràn ngang ở 390x844 (left={b['left']:.1f}, right={b['right']:.1f})")
          for i in range(len(btns)):
            for j in range(i + 1, len(btns)):
              a, b = btns[i], btns[j]
              overlap_x = not (a["right"] <= b["left"] + 0.5 or b["right"] <= a["left"] + 0.5)
              overlap_y = not (a["bottom"] <= b["top"] + 0.5 or b["bottom"] <= a["top"] + 0.5)
              if overlap_x and overlap_y:
                failures.append(f"Nút topbar '{a['id']}' và '{b['id']}' chồng lấn ở 390x844")

          l6_cnt = int(info.get("l6Count") or 0)
          if l6_cnt < 8:
            failures.append(f"KNOWLEDGE_BASE Lớp 6 chỉ có {l6_cnt} thẻ (< 8)")
          if info.get("hasDmV"):
            failures.append("KNOWLEDGE_BASE Lớp 6 vẫn còn thẻ L6-C1-01 hoặc công thức D = m/V")
          ch_blob = str(info.get("chBlob") or "")
          for chap_kw in ("phép đo", "lực", "năng lượng", "trái đất"):
            if chap_kw not in ch_blob:
              failures.append(f"KNOWLEDGE_BASE Lớp 6 thiếu chương '{chap_kw}'")

          cdp_call(
              "Emulation.setDeviceMetricsOverride",
              {"width": 472, "height": 800, "deviceScaleFactor": 1, "mobile": True},
          )
          time.sleep(0.15)
          eval_472 = cdp_call("Runtime.evaluate", {"expression": inspect_js, "returnByValue": True})
          info_472 = ((eval_472.get("result") or {}).get("result") or {}).get("value") or {}
          btns_472 = info_472.get("topBtns") or []
          for i in range(len(btns_472)):
            for j in range(i + 1, len(btns_472)):
              a, b = btns_472[i], btns_472[j]
              if (not (a["right"] <= b["left"] + 0.5 or b["right"] <= a["left"] + 0.5)) and (not (a["bottom"] <= b["top"] + 0.5 or b["bottom"] <= a["top"] + 0.5)):
                failures.append(f"Nút topbar '{a['id']}' và '{b['id']}' chồng lấn ở 472x800")

          notes.append(
              f"Headless 390x844 & 472x800: {len(btns)} nút .topbar không chồng lấn | #sidebar đóng gọn ({info.get('sbCollapsed')}) | Sổ tay Lớp 6: {l6_cnt} thẻ (4 chương, không còn D=m/V)"
          )
  except RuntimeError as exc:
    return False, [str(exc)]

  if failures:
    notes.extend(failures)
  return len(failures) == 0, notes


def check_gate_11_grade12_summary_fallback_and_admin_ui(
    skip_browser: bool = False,
) -> tuple[bool, list[str]]:
  """Gate 11: Grade 12 isolation, syllabus summary queries (oos=False), LLM fallback list (>1), and headless Admin 5-tab UI (0 console.error)."""
  import time
  import app as app_mod
  import eval_benchmark
  import quiz_service
  import rag_engine

  failures: list[str] = []
  notes: list[str] = []

  # 11a: Grade 12 ideal-gas retrieval isolation (no Grade 10 leakage, images valid)
  ret_g12 = rag_engine.retrieve_context(
      query="so sánh các đẳng quá trình của khí lí tưởng",
      lop="12",
      offline_only=True,
  )
  cands_g12 = ret_g12.get("candidates") or []
  lops_g12 = {str((c.get("metadata") or {}).get("lop", "")).strip() for c in cands_g12}
  if ret_g12.get("out_of_scope") or not cands_g12 or lops_g12 != {"12"}:
    failures.append(
        f"Lớp 12 'so sánh các đẳng quá trình của khí lí tưởng' sai phạm vi: oos={ret_g12.get('out_of_scope')}, lops={lops_g12}, n={len(cands_g12)}"
    )
  for c in cands_g12:
    cm = c.get("metadata") or {}
    for im in (cm.get("related_images") or []):
      if isinstance(im, dict) and im.get("src"):
        rel = str(im["src"]).replace("\\", "/").lstrip("/")
        if not os.path.exists(os.path.join(BASE_DIR, rel)):
          failures.append(f"Lớp 12 ảnh không tồn tại: {c.get('id')} -> {rel}")
        m_cap = re.search(r"L[ớo]p\s*(6|7|8|9|10|11|12)\b", str(im.get("caption", "")), re.IGNORECASE)
        if m_cap and m_cap.group(1) != "12":
          failures.append(f"Lớp 12 rò rỉ caption ảnh lớp khác: {c.get('id')} -> {im.get('caption')}")

  # 11b: Syllabus summary queries must NOT be blocked (out_of_scope == False)
  for q_sum, expected_lop in [
      ("tóm tắt cho tôi kiến thức lớp 12", "12"),
      ("chương trình vật lý lớp 10 gồm những gì", "10"),
  ]:
    ok_in, _ = rag_engine.check_input_guardrail(q_sum, has_images=False)
    ret_sum = rag_engine.retrieve_context(query=q_sum, lop=expected_lop, offline_only=True)
    bot_sum = rag_engine.ask_physics_bot(
        user_query=q_sum, grade=expected_lop, user_images_b64=[], offline_only=True
    )
    sum_lops = {str((c.get("metadata") or {}).get("lop", "")).strip() for c in (ret_sum.get("candidates") or [])}
    if not ok_in or ret_sum.get("out_of_scope") or bot_sum.get("status") != "success" or (bot_sum.get("metadata") or {}).get("out_of_scope"):
      failures.append(
          f"Câu hỏi tóm tắt '{q_sum}' bị chặn nhầm (ok_in={ok_in}, ret_oos={ret_sum.get('out_of_scope')}, bot_status={bot_sum.get('status')})"
      )
    elif sum_lops != {expected_lop}:
      failures.append(f"Câu hỏi tóm tắt '{q_sum}' rò rỉ khối lớp: {sum_lops}")

  # 11c: LLM fallback configuration (>1 model)
  gen_fb = list(getattr(rag_engine, "_FALLBACK_MODELS", []) or [])
  app_opts = list(getattr(app_mod, "GENERATOR_MODEL_OPTIONS", []) or [])
  judge_fb = list(getattr(eval_benchmark, "JUDGE_FALLBACK_MODELS", []) or [])
  if len(gen_fb) <= 1 or len(app_opts) <= 1 or len(judge_fb) <= 1:
    failures.append(
        f"Cấu hình fallback mô hình chưa đủ (>1): rag={len(gen_fb)}, app={len(app_opts)}, judge={len(judge_fb)}"
    )

  # 11d: Headless Admin UI check across all 5 tabs + Báo lỗi & Nhật ký Hội thoại + 0 console.error
  if skip_browser:
    notes.append("Đã bỏ qua 11d kiểm thử Admin UI headless (--skip-browser)")
  else:
    try:
      with _headless_cdp_session(
          app_mod,
          quiz_service,
          db_name="phitutor_gate11.sqlite3",
          profile_dir_name="chrome_admin",
          window_size="1280,800",
          collect_console_errors=True,
      ) as (app_port, cdp_call, console_errors):
        admin_tok = quiz_service._issue_auth_session("gate11_admin", "Quản trị viên", "admin", "")
        cdp_call("Page.enable")
        cdp_call("Runtime.enable")
        cdp_call("Page.navigate", {"url": f"http://127.0.0.1:{app_port}/admin"})

        ready = False
        for _ in range(40):
          res = cdp_call(
              "Runtime.evaluate",
              {
                  "expression": "document.readyState === 'complete' && typeof applyAuthenticatedSession === 'function' && typeof switchDmTab === 'function'",
                  "returnByValue": True,
              },
          )
          if (res.get("result") or {}).get("result", {}).get("value") is True:
            ready = True
            break
          time.sleep(0.2)
        if ready:
          time.sleep(1.0)
          for _ in range(25):
            res2 = cdp_call(
                "Runtime.evaluate",
                {
                    "expression": "document.readyState === 'complete' && typeof applyAuthenticatedSession === 'function' && typeof switchDmTab === 'function'",
                    "returnByValue": True,
                },
            )
            if (res2.get("result") or {}).get("result", {}).get("value") is True:
              break
            time.sleep(0.2)

        if not ready:
          failures.append("Trang Admin chưa tải hoàn tất trong trình duyệt headless.")
        else:
          console_errors.clear()
          activate_js = (
              f"(() => {{"
              f"  applyAuthenticatedSession({{"
              f"    status: 'ok', role: 'admin', admin_token: {json.dumps(admin_tok)}, token: {json.dumps(admin_tok)},"
              f"    user: {{ username: 'gate11_admin', role: 'admin', name: 'Quản trị viên' }}"
              f"  }}, {{ fromFreshLogin: false }});"
              f"  const aw = document.getElementById('admin-workspace');"
              f"  return Boolean(aw && window.getComputedStyle(aw).display !== 'none');"
              f"}})()"
          )
          r_act = cdp_call("Runtime.evaluate", {"expression": activate_js, "returnByValue": True})
          if (r_act.get("result") or {}).get("result", {}).get("value") is not True:
            failures.append("#admin-workspace không hiển thị sau khi kích hoạt phiên Admin")

          time.sleep(0.8)
          tab_names = ["eda", "users", "models", "sync", "logs"]
          tab_ok_count = 0
          for idx, tname in enumerate(tab_names):
            click_js = (
                f"(() => {{"
                f"  const btns = document.querySelectorAll('#view-kpdl .tab-btn');"
                f"  if (!btns[{idx}]) return {{ ok: false, reason: 'missing tab button' }};"
                f"  btns[{idx}].click();"
                f"  return {{ ok: true }};"
                f"}})()"
            )
            cdp_call("Runtime.evaluate", {"expression": click_js, "returnByValue": True})
            time.sleep(0.45)
            check_tab_js = (
                f"(() => {{"
                f"  const pane = document.getElementById('dm-{tname}');"
                f"  if (!pane) return {{ ok: false, len: 0 }};"
                f"  const st = window.getComputedStyle(pane);"
                f"  const txt = (pane.textContent || '').trim();"
                f"  return {{ ok: pane.classList.contains('active') && st.display !== 'none' && txt.length > 20, len: txt.length }};"
                f"}})()"
            )
            r_pane = cdp_call("Runtime.evaluate", {"expression": check_tab_js, "returnByValue": True})
            pval = ((r_pane.get("result") or {}).get("result") or {}).get("value") or {}
            if pval.get("ok"):
              tab_ok_count += 1
            else:
              failures.append(f"Admin tab '{tname}' render chưa hợp lệ: {pval}")

          cdp_call("Runtime.evaluate", {"expression": "switchLogsSub('A')", "returnByValue": True})
          sub_a_ok = False
          for _ in range(20):
            time.sleep(0.2)
            sub_a = cdp_call(
                "Runtime.evaluate",
                {
                    "expression": "(() => { const h = (document.getElementById('serverFeedbackWrap')?.innerHTML || '').trim(); return Boolean(document.getElementById('logsSubA')?.classList.contains('active') && h.length > 10 && !h.includes('Không tải được')); })()",
                    "returnByValue": True,
                },
            )
            if (sub_a.get("result") or {}).get("result", {}).get("value") is True:
              sub_a_ok = True
              break
          if not sub_a_ok:
            failures.append("Tab Admin 'Báo lỗi & Đánh giá' (#logsSubA / #serverFeedbackWrap) không render nội dung")

          cdp_call("Runtime.evaluate", {"expression": "switchLogsSub('B')", "returnByValue": True})
          sub_b_ok = False
          for _ in range(20):
            time.sleep(0.2)
            sub_b = cdp_call(
                "Runtime.evaluate",
                {
                    "expression": "(() => { const h = (document.getElementById('logTableWrap')?.innerHTML || '').trim(); return Boolean(document.getElementById('logsSubB')?.classList.contains('active') && h.length > 10 && !h.includes('Không tải được')); })()",
                    "returnByValue": True,
                },
            )
            if (sub_b.get("result") or {}).get("result", {}).get("value") is True:
              sub_b_ok = True
              break
          if not sub_b_ok:
            failures.append("Tab Admin 'Nhật ký Hội thoại' (#logsSubB / #logTableWrap) không render nội dung")

          if console_errors:
            failures.append(f"Admin UI phát sinh {len(console_errors)} console.error: {console_errors[:3]}")
          else:
            notes.append(
                f"Headless Admin 5 tab ({tab_ok_count}/5) + Báo lỗi & Nhật ký Hội thoại: Đạt (0 console.error)"
            )
    except RuntimeError as exc:
      failures.append(str(exc))

  notes.insert(
      0,
      f"Khóa Lớp 12 (Khí lí tưởng: {len(cands_g12)} ứng viên Lớp 12), Hỏi tóm tắt (oos=False) & Fallback LLM ({len(gen_fb)} models): "
      + ("Đạt" if not failures else f"{len(failures)} lỗi"),
  )
  if failures:
    notes.extend(failures)
  return len(failures) == 0, notes


def check_gate_12_handbook_and_quiz_7_grades() -> tuple[bool, list[str]]:
  """Gate 12: KNOWLEDGE_BASE >=6 cards per grade (6-12), Chương labels standardized, and /api/quiz/filters + /api/quiz/generate pass for all 7 grades."""
  import subprocess
  import app as app_mod
  import quiz_service

  failures: list[str] = []
  notes: list[str] = []

  # 12a: Verify KNOWLEDGE_BASE in index.html has >=6 cards for each grade 6..12 and uses "Chương"
  with open(INDEX_HTML_PATH, "r", encoding="utf-8") as f:
    html_text = f.read()
  scripts = re.findall(r"<script[^>]*>([\s\S]*?)</script>", html_text)
  main_js = max(scripts, key=len) if scripts else ""
  kb_counts: dict[str, int] = {}
  kb_chude_cnt = 0
  if "KNOWLEDGE_BASE" not in main_js:
    failures.append("Không tìm thấy KNOWLEDGE_BASE trong index.html")
  else:
    probe_src = (
        main_js.split("const DEFAULT_BACKEND_ORIGIN")[0]
        + "\nconst counts = KNOWLEDGE_BASE.reduce((a,k)=>{ const g=String(k.grade); a[g]=(a[g]||0)+1; return a; }, {});"
        + "\nconst chude = KNOWLEDGE_BASE.filter(k=>/chủ đề/i.test(String(k.chapter||''))).length;"
        + "\nconsole.log(JSON.stringify({ counts, chude }));\n"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
      tf.write(probe_src)
      tf_path = tf.name
    try:
      proc_res = subprocess.run(
          ["node", tf_path], capture_output=True, text=True, encoding="utf-8", timeout=10
      )
      if proc_res.returncode != 0:
        failures.append(f"Lỗi cú pháp JS khi đọc KNOWLEDGE_BASE: {proc_res.stderr[:160]}")
      else:
        parsed = json.loads(proc_res.stdout.strip())
        kb_counts = {str(k): int(v) for k, v in (parsed.get("counts") or {}).items()}
        kb_chude_cnt = int(parsed.get("chude") or 0)
    finally:
      if os.path.exists(tf_path):
        os.remove(tf_path)

  for g in ("6", "7", "8", "9", "10", "11", "12"):
    cnt = kb_counts.get(g, 0)
    if cnt < 6:
      failures.append(f"KNOWLEDGE_BASE Lớp {g} chỉ có {cnt} thẻ (< 6)")
  if kb_chude_cnt > 0:
    failures.append(f"KNOWLEDGE_BASE vẫn còn {kb_chude_cnt} thẻ dùng nhãn 'Chủ đề'")

  # 12b: Verify mmkg_dataset.json standardized "Chương" and 0 broken images for Grades 7-12
  with open(DATASET_PATH, "r", encoding="utf-8") as f:
    ds = json.load(f)
  ds_chude = 0
  ds_broken_7_12 = 0
  for n in ds.get("nodes", []):
    for fk in ("chapter", "chuong"):
      if "chủ đề" in str(n.get(fk, "")).lower():
        ds_chude += 1
        break
    g = str(n.get("grade", "")).strip()
    if g in ("7", "8", "9", "10", "11", "12"):
      for im in (n.get("related_images") or []):
        if isinstance(im, dict) and im.get("src"):
          rel = str(im["src"]).replace("\\", "/").lstrip("/")
          if not os.path.exists(os.path.join(BASE_DIR, rel)):
            ds_broken_7_12 += 1
  if ds_chude > 0:
    failures.append(f"mmkg_dataset.json vẫn còn {ds_chude} node chứa nhãn 'Chủ đề' ở chapter/chuong")
  if ds_broken_7_12 > 0:
    failures.append(f"mmkg_dataset.json Lớp 7–12 còn {ds_broken_7_12} ảnh không tồn tại")

  # 12c: Verify /api/quiz/filters and /api/quiz/generate across all 7 grades (6..12)
  orig_sqlite = quiz_service.SQLITE_PATH
  quiz_counts_per_grade: dict[str, int] = {}
  with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
    tmp_db = os.path.join(tmpdir, "phitutor_gate12.sqlite3")
    if os.path.exists(orig_sqlite):
      shutil.copy2(orig_sqlite, tmp_db)
    quiz_service.SQLITE_PATH = tmp_db
    try:
      client = app_mod.app.test_client()
      flt_resp = client.get("/api/quiz/filters")
      flt_data = flt_resp.get_json() or {}
      lops = [str(x) for x in (flt_data.get("lops") or [])]
      missing_lops = [g for g in ("6", "7", "8", "9", "10", "11", "12") if g not in lops]
      if flt_resp.status_code != 200 or flt_data.get("status") != "ok" or missing_lops:
        failures.append(f"/api/quiz/filters thiếu khối lớp: {missing_lops} (lops={lops})")

      for g in ("6", "7", "8", "9", "10", "11", "12"):
        g_resp = client.post("/api/quiz/generate", json={"lop": g, "so_cau": 5})
        g_data = g_resp.get_json() or {}
        qs = g_data.get("questions") or []
        quiz_counts_per_grade[g] = int(g_data.get("total_available") or 0)
        if g_resp.status_code != 200 or g_data.get("status") != "ok" or len(qs) < 1:
          failures.append(f"/api/quiz/generate Lớp {g} thất bại (HTTP {g_resp.status_code}, status={g_data.get('status')}, n={len(qs)})")
    finally:
      quiz_service.SQLITE_PATH = orig_sqlite
      gc.collect()

  kb_summary = ", ".join(f"L{g}:{kb_counts.get(g, 0)}" for g in ("6", "7", "8", "9", "10", "11", "12"))
  notes.append(f"Sổ tay KNOWLEDGE_BASE 7 khối lớp (>=6 thẻ/lớp): {kb_summary} | Nhãn 'Chủ đề' còn lại: {ds_chude + kb_chude_cnt}")
  notes.append(f"/api/quiz/filters & /api/quiz/generate 7 khối lớp (6–12): {'7/7 đạt' if not failures else 'Có lỗi'}")
  if failures:
    notes.extend(failures)
  return len(failures) == 0, notes


def check_gate_13_grade7_standardization(live_llm: bool = False) -> tuple[bool, list[str]]:
  """Gate 13: Chuẩn hóa Vật lý Lớp 7 (KHTN 7 Cánh Diều) — nhận diện Vật lý 7, chặn Hóa/Sinh 7, sạch dữ liệu & 3 dạng đề + Sổ tay Lớp 7."""
  import subprocess
  import app as app_mod
  import quiz_service
  import rag_engine

  failures: list[str] = []
  notes: list[str] = []

  # 13a: Grade 7 Physics retrieval (unit conversion, sound/absorption/rail, light reflection, magnetic field) -> oos=False & Grade 7 only
  allow_g7 = [
      ("7", "đổi 36 km/h ra m/s như thế nào"),
      ("7", "doi 15 m/s sang km/h"),
      ("7", "am cao voi am tram khac nhau cho nao"),
      ("7", "tại sao tường phòng thu âm lại làm sần sùi bằng vật liệu xốp"),
      ("7", "tại sao áp tai vào đường ray nghe tiếng tàu hỏa nhanh hơn nghe qua không khí"),
      ("7", "định luật phản xạ ánh sáng và gương phẳng"),
      ("7", "từ trường và đường sức từ của nam châm"),
  ]
  for lop, q in allow_g7:
    ok_in, _ = rag_engine.check_input_guardrail(q, has_images=False, lop=lop)
    ret = rag_engine.retrieve_context(query=q, lop=lop, offline_only=not live_llm)
    cands = ret.get("candidates") or []
    lops = {str((c.get("metadata") or {}).get("lop", "")).strip() for c in cands}
    if not ok_in or ret.get("out_of_scope") or not cands or lops != {"7"}:
      failures.append(
          f"Vật lý 7 '{q}' không đạt chuẩn: ok_in={ok_in}, oos={ret.get('out_of_scope')}, pct={ret.get('similarity_pct')}%, lops={lops}"
      )

  # 13b: Grade 7 Chemistry & Biology queries MUST be blocked (oos=True, 0 citations, 0 images)
  block_g7 = [
      ("7", "nguyên tử được cấu tạo từ những loại hạt nào và hạt nhân mang điện tích gì?"),
      ("7", "hóa trị của nguyên tố hóa học là gì?"),
      ("7", "quang hợp và hô hấp tế bào ở thực vật là gì?"),
  ]
  for lop, q in block_g7:
    ret = rag_engine.retrieve_context(query=q, lop=lop, offline_only=not live_llm)
    bot = rag_engine.ask_physics_bot(
        user_query=q, grade=lop, user_images_b64=[], offline_only=not live_llm
    )
    meta = bot.get("metadata") or {}
    if not ret.get("out_of_scope") or bot.get("status") != "out_of_scope" or not meta.get("out_of_scope"):
      failures.append(
          f"Hóa/Sinh 7 '{q}' chưa bị chặn out_of_scope (ret_oos={ret.get('out_of_scope')}, bot_status={bot.get('status')})"
      )
    if meta.get("nguon") or meta.get("trang") or (bot.get("images") or []):
      failures.append(f"Hóa/Sinh 7 '{q}' vẫn lọt trích dẫn hoặc ảnh")

  # Guard regression: Grade 12 Nuclear Physics must remain allowed
  ret_n12 = rag_engine.retrieve_context(
      query="độ hụt khối và năng lượng liên kết hạt nhân",
      lop="12",
      offline_only=not live_llm,
  )
  lops_n12 = {str((c.get("metadata") or {}).get("lop", "")).strip() for c in (ret_n12.get("candidates") or [])}
  if ret_n12.get("out_of_scope") or lops_n12 != {"12"}:
    failures.append(f"Hồi quy Vật lý hạt nhân 12: oos={ret_n12.get('out_of_scope')}, lops={lops_n12}")

  # 13c: Clean Grade 7 dataset (0 'Nâm châm', 0 leaked STTxxxx_anh.png in questions) & /api/quiz/generate 3 formats
  bank = quiz_service.load_question_bank(force_reload=True, only_physics=True)
  g7_bank = [q for q in bank if q.get("lop") == "7"]
  stt_leak_re = re.compile(r"STT\d+_[A-Za-z0-9_]+\.(?:png|jpg|jpeg)", re.IGNORECASE)
  g7_typos = [q["id"] for q in g7_bank if "nâm châm" in f"{q.get('chuong', '')} {q.get('question', '')}".lower()]
  g7_stt_leaks = [q["id"] for q in g7_bank if stt_leak_re.search(str(q.get("question", "")))]
  if g7_typos:
    failures.append(f"Lớp 7 còn {len(g7_typos)} câu lỗi chính tả 'Nâm châm': {g7_typos[:5]}")
  if g7_stt_leaks:
    failures.append(f"Lớp 7 còn {len(g7_stt_leaks)} câu lộ tên tệp ảnh trong lời dẫn: {g7_stt_leaks[:5]}")

  orig_sqlite = quiz_service.SQLITE_PATH
  fmt_counts: dict[str, int] = {}
  with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
    tmp_db = os.path.join(tmpdir, "phitutor_gate13.sqlite3")
    if os.path.exists(orig_sqlite):
      shutil.copy2(orig_sqlite, tmp_db)
    quiz_service.SQLITE_PATH = tmp_db
    try:
      client = app_mod.app.test_client()
      for fmt in ("trac_nghiem", "dung_sai", "tra_loi_ngan"):
        resp = client.post(
            "/api/quiz/generate",
            json={"lop": "7", "dang_cau_hoi": fmt, "so_cau": 5},
        )
        data = resp.get_json() or {}
        qs = data.get("questions") or []
        fmt_counts[fmt] = int(data.get("total_available") or 0)
        if resp.status_code != 200 or data.get("status") != "ok" or len(qs) < 1:
          failures.append(f"/api/quiz/generate Lớp 7 dạng '{fmt}' thất bại (HTTP {resp.status_code}, n={len(qs)})")
        else:
          bad_q_lop = [q.get("id") for q in qs if str(q.get("lop", "")).strip() != "7"]
          bad_q_stt = [q.get("id") for q in qs if stt_leak_re.search(str(q.get("question", "")))]
          if bad_q_lop:
            failures.append(f"/api/quiz/generate Lớp 7 ({fmt}) rò rỉ lớp khác: {bad_q_lop}")
          if bad_q_stt:
            failures.append(f"/api/quiz/generate Lớp 7 ({fmt}) lộ tên file ảnh: {bad_q_stt}")
    finally:
      quiz_service.SQLITE_PATH = orig_sqlite
      gc.collect()

  # 13d: KNOWLEDGE_BASE Lớp 7 has >= 8 cards covering all 4 chapters (Tốc độ, Âm thanh, Ánh sáng, Tính chất từ)
  with open(INDEX_HTML_PATH, "r", encoding="utf-8") as f:
    html_text = f.read()
  scripts = re.findall(r"<script[^>]*>([\s\S]*?)</script>", html_text)
  main_js = max(scripts, key=len) if scripts else ""
  l7_kb_cnt = 0
  l7_ch_blob = ""
  if "KNOWLEDGE_BASE" not in main_js:
    failures.append("Không tìm thấy KNOWLEDGE_BASE trong index.html")
  else:
    probe_src = (
        main_js.split("const DEFAULT_BACKEND_ORIGIN")[0]
        + "\nconst l7 = KNOWLEDGE_BASE.filter(k => String(k.grade) === '7');"
        + "\nconsole.log(JSON.stringify({ count: l7.length, blob: l7.map(k => `${k.chapter||''} ${k.title||''}`).join(' | ').toLowerCase() }));\n"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
      tf.write(probe_src)
      tf_path = tf.name
    try:
      proc_res = subprocess.run(
          ["node", tf_path], capture_output=True, text=True, encoding="utf-8", timeout=10
      )
      if proc_res.returncode != 0:
        failures.append(f"Lỗi cú pháp JS khi đọc KNOWLEDGE_BASE Lớp 7: {proc_res.stderr[:160]}")
      else:
        parsed = json.loads(proc_res.stdout.strip())
        l7_kb_cnt = int(parsed.get("count") or 0)
        l7_ch_blob = str(parsed.get("blob") or "")
    finally:
      if os.path.exists(tf_path):
        os.remove(tf_path)

  if l7_kb_cnt < 8:
    failures.append(f"KNOWLEDGE_BASE Lớp 7 chỉ có {l7_kb_cnt} thẻ (< 8)")
  for kw in ("tốc độ", "âm thanh", "ánh sáng", "tính chất từ"):
    if kw not in l7_ch_blob:
      failures.append(f"KNOWLEDGE_BASE Lớp 7 thiếu chương '{kw}'")

  notes.append(
      f"Vật lý 7 (đổi km/h↔m/s, âm cao/trầm, tiêu âm, đường ray, phản xạ ánh sáng, từ trường): {len(allow_g7)} mẫu | Chặn Hóa/Sinh 7: {len(block_g7)} mẫu"
  )
  notes.append(
      f"Sinh đề Lớp 7 đủ 3 dạng (TN:{fmt_counts.get('trac_nghiem', 0)}, Đ/S:{fmt_counts.get('dung_sai', 0)}, TLN:{fmt_counts.get('tra_loi_ngan', 0)}) | Sạch 'Nâm châm' & STT_anh.png | Sổ tay Lớp 7: {l7_kb_cnt} thẻ"
  )
  if failures:
    notes.extend(failures)
  return len(failures) == 0, notes


def check_gate_14_grade8_standardization(live_llm: bool = False) -> tuple[bool, list[str]]:
  """Gate 14: Chuẩn hóa Vật lý Lớp 8 (KHTN 8 Cánh Diều) — nhận diện Vật lý 8, chặn Hóa/Sinh 8, sạch dữ liệu, đủ 3 dạng x 4 chương, chấm TLN & Sổ tay Lớp 8."""
  import subprocess
  import app as app_mod
  import quiz_service
  import rag_engine

  failures: list[str] = []
  notes: list[str] = []

  # 14a: Grade 8 Physics retrieval (unit conversion, pressure/Archimedes, lever/moment, electricity/friction, thermal/convection with 'không khí')
  allow_g8 = [
      ("8", "đổi 2,7 g/cm3 ra kg/m3 như thế nào"),
      ("8", "doi 7800 kg/m3 sang g/cm3"),
      ("8", "doi 200 cm2 ra m2"),
      ("8", "doi 500 mA sang A va 2 V sang mV"),
      ("8", "áp suất chất lỏng và công thức tính lực đẩy Archimedes"),
      ("8", "tại sao khinh khí cầu có thể bay lên trong không khí"),
      ("8", "moment lực và cách dùng đòn bẩy có lợi về lực"),
      ("8", "khi cọ xát thanh nhựa vào vải khô electron dịch chuyển như thế nào để vật nhiễm điện"),
      ("8", "cách mắc ampe kế đo cường độ dòng điện và vôn kế đo hiệu điện thế"),
      ("8", "tại sao máy điều hòa không khí lại lắp ở trên cao gần trần nhà"),
      ("8", "tại sao mùa đông mặc nhiều áo mỏng giữ ấm tốt hơn một áo dày do lớp không khí"),
  ]
  for lop, q in allow_g8:
    ok_in, _ = rag_engine.check_input_guardrail(q, has_images=False, lop=lop)
    ret = rag_engine.retrieve_context(query=q, lop=lop, offline_only=not live_llm)
    cands = ret.get("candidates") or []
    lops = {str((c.get("metadata") or {}).get("lop", "")).strip() for c in cands}
    if not ok_in or ret.get("out_of_scope") or not cands or lops != {"8"}:
      failures.append(
          f"Vật lý 8 '{q}' không đạt chuẩn: ok_in={ok_in}, oos={ret.get('out_of_scope')}, pct={ret.get('similarity_pct')}%, lops={lops}"
      )

  # 14b: Grade 8 Chemistry & Biology MUST be blocked (oos=True, 0 citations, 0 images)
  block_g8 = [
      ("8", "tính số mol của 18 gam nước như thế nào?"),
      ("8", "nồng độ dung dịch và phản ứng giữa axit với bazơ tạo muối là gì?"),
      ("8", "axit là gì và bazơ là gì?"),
      ("8", "hô hấp là gì?"),
      ("8", "cung phản xạ và nơron thần kinh hoạt động như thế nào?"),
      ("8", "vòng tuần hoàn máu qua các ngăn tim ở người diễn ra ra sao?"),
  ]
  for lop, q in block_g8:
    ret = rag_engine.retrieve_context(query=q, lop=lop, offline_only=not live_llm)
    bot = rag_engine.ask_physics_bot(
        user_query=q, grade=lop, user_images_b64=[], offline_only=not live_llm
    )
    meta = bot.get("metadata") or {}
    if not ret.get("out_of_scope") or bot.get("status") != "out_of_scope" or not meta.get("out_of_scope"):
      failures.append(
          f"Hóa/Sinh 8 '{q}' chưa bị chặn out_of_scope (ret_oos={ret.get('out_of_scope')}, bot_status={bot.get('status')})"
      )
    if meta.get("nguon") or meta.get("trang") or (bot.get("images") or []):
      failures.append(f"Hóa/Sinh 8 '{q}' vẫn lọt trích dẫn hoặc ảnh")

  # Guard regression: Grade 12 Ideal Gas with 'mol' must remain allowed
  ret_g12_mol = rag_engine.retrieve_context(
      query="tính áp suất của 2 mol khí lí tưởng theo phương trình trạng thái",
      lop="12",
      offline_only=not live_llm,
  )
  lops_g12_mol = {
      str((c.get("metadata") or {}).get("lop", "")).strip()
      for c in (ret_g12_mol.get("candidates") or [])
  }
  if ret_g12_mol.get("out_of_scope") or lops_g12_mol != {"12"}:
    failures.append(
        f"Hồi quy Khí lí tưởng 12 (mol): oos={ret_g12_mol.get('out_of_scope')}, lops={lops_g12_mol}"
    )

  # 14c: Clean Grade 8 dataset, 3 formats x 4 chapters /api/quiz/generate, and short-answer grading checks
  with open(DATASET_PATH, "r", encoding="utf-8") as f:
    ds_raw = json.load(f)
  stt_leak_re = re.compile(r"STT\d+_[A-Za-z0-9_]+\.(?:png|jpg|jpeg)", re.IGNORECASE)
  raw_g8_stt = []
  raw_g8_mon_typo = 0
  raw_g8_repeat = 0
  for n in ds_raw.get("nodes", []):
    if str(n.get("grade", "")).strip() != "8":
      continue
    if n.get("mon") == "Khoa hoc tự nhiên":
      raw_g8_mon_typo += 1
    for fk in ("title", "theory", "insertText", "conditions"):
      val = str(n.get(fk) or "")
      if stt_leak_re.search(val):
        raw_g8_stt.append(n.get("id"))
        break
      if "lực lực" in val.lower():
        raw_g8_repeat += 1
  if raw_g8_stt:
    failures.append(f"Lớp 8 raw nodes còn {len(raw_g8_stt)} mục lộ STT_anh.png: {raw_g8_stt[:5]}")
  if raw_g8_mon_typo:
    failures.append(f"Lớp 8 còn {raw_g8_mon_typo} mục sai dấu 'Khoa hoc tự nhiên'")
  if raw_g8_repeat:
    failures.append(f"Lớp 8 còn {raw_g8_repeat} vị trí lặp từ 'lực lực'")

  bank = quiz_service.load_question_bank(force_reload=True, only_physics=True)
  g8_bank = [q for q in bank if q.get("lop") == "8"]
  bad_p910 = [
      q["id"]
      for q in g8_bank
      if str(q.get("trang", "")).strip() in ("9", "10")
      and "khối lượng riêng" in str(q.get("chuong", "")).lower()
  ]
  bad_bai = [
      q["id"]
      for q in g8_bank
      if re.fullmatch(r"Trang\s*\d+", str(q.get("bai", "")).strip(), re.IGNORECASE)
  ]
  if bad_p910:
    failures.append(f"Lớp 8 còn {len(bad_p910)} câu Trang 9–10 xếp nhầm vào Khối lượng riêng: {bad_p910[:5]}")
  if bad_bai:
    failures.append(f"Lớp 8 còn {len(bad_bai)} câu chưa gắn tên bài chuẩn (vẫn ghi 'Trang X'): {bad_bai[:5]}")

  # Short-answer grading verification (prevent exponent-merging & false 0 on concise answers)
  tln_checks = [
      ("Tính khối lượng riêng khối đá", "2 750 kg/m3", "2750", True),
      ("Tính khối lượng riêng khối đá", "2 750 kg/m3", "27503", False),
      ("Đo thể tích viên đá", "40 cm3", "40", True),
      ("Đơn vị của áp suất là gì?", "Đơn vị của áp suất là pascal (kí hiệu Pa)", "Pa", True),
      ("Nếu F giữ nguyên và S tăng gấp đôi thì p thay đổi thế nào?", "Áp suất p giảm đi một nửa", "giảm một nửa", True),
      ("Nếu F giữ nguyên và S tăng gấp đôi thì p thay đổi thế nào?", "Áp suất p giảm đi một nửa", "tăng gấp đôi", False),
      ("Khi m không đổi thì D và V có mối liên hệ gì?", "Khối lượng riêng D tỉ lệ nghịch với thể tích V", "tỉ lệ nghịch", True),
      ("Khi m không đổi thì D và V có mối liên hệ gì?", "Khối lượng riêng D tỉ lệ nghịch với thể tích V", "tỉ lệ thuận", False),
  ]
  for qtxt, corr, u_ans, exp_ok in tln_checks:
    got_ok, _ = quiz_service._grade_single(
        {"dang_cau_hoi": "tra_loi_ngan", "correct_answer": corr, "question": qtxt},
        u_ans,
    )
    if got_ok != exp_ok:
      failures.append(f"Chấm TLN sai cho '{u_ans}' vs '{corr}': got={got_ok}, expected={exp_ok}")

  # Verify /api/quiz/generate for Grade 8 across all 3 formats & all 4 chapters
  orig_sqlite = quiz_service.SQLITE_PATH
  fmt_counts: dict[str, int] = {}
  g8_chapters = (
      "Chương 3: Khối lượng riêng và áp suất",
      "Chương 4: Tác dụng làm quay của lực",
      "Chương 5: Điện",
      "Chương 6: Nhiệt",
  )
  with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
    tmp_db = os.path.join(tmpdir, "phitutor_gate14.sqlite3")
    if os.path.exists(orig_sqlite):
      shutil.copy2(orig_sqlite, tmp_db)
    quiz_service.SQLITE_PATH = tmp_db
    try:
      client = app_mod.app.test_client()
      for fmt in ("trac_nghiem", "dung_sai", "tra_loi_ngan"):
        resp = client.post(
            "/api/quiz/generate",
            json={"lop": "8", "dang_cau_hoi": fmt, "so_cau": 5},
        )
        data = resp.get_json() or {}
        qs = data.get("questions") or []
        fmt_counts[fmt] = int(data.get("total_available") or 0)
        if resp.status_code != 200 or data.get("status") != "ok" or len(qs) < 1:
          failures.append(f"/api/quiz/generate Lớp 8 dạng '{fmt}' thất bại (HTTP {resp.status_code}, n={len(qs)})")
        else:
          bad_q_lop = [q.get("id") for q in qs if str(q.get("lop", "")).strip() != "8"]
          bad_q_stt = [q.get("id") for q in qs if stt_leak_re.search(str(q.get("question", "")))]
          if bad_q_lop:
            failures.append(f"/api/quiz/generate Lớp 8 ({fmt}) rò rỉ lớp khác: {bad_q_lop}")
          if bad_q_stt:
            failures.append(f"/api/quiz/generate Lớp 8 ({fmt}) lộ tên file ảnh: {bad_q_stt}")

      for ch in g8_chapters:
        for fmt in ("trac_nghiem", "dung_sai", "tra_loi_ngan"):
          r_ch = client.post(
              "/api/quiz/generate",
              json={"lop": "8", "chuong": ch, "dang_cau_hoi": fmt, "so_cau": 3},
          )
          d_ch = r_ch.get_json() or {}
          qs_ch = d_ch.get("questions") or []
          if r_ch.status_code != 200 or d_ch.get("status") != "ok" or len(qs_ch) < 1:
            failures.append(f"Lớp 8 thiếu đề ở '{ch}' dạng '{fmt}' (n={len(qs_ch)})")
    finally:
      quiz_service.SQLITE_PATH = orig_sqlite
      gc.collect()

  # 14d: KNOWLEDGE_BASE Lớp 8 has >= 8 cards covering all 4 chapters + 1 V = 1000 mV
  with open(INDEX_HTML_PATH, "r", encoding="utf-8") as f:
    html_text = f.read()
  scripts = re.findall(r"<script[^>]*>([\s\S]*?)</script>", html_text)
  main_js = max(scripts, key=len) if scripts else ""
  l8_kb_cnt = 0
  l8_ch_blob = ""
  l8_formula_blob = ""
  if "KNOWLEDGE_BASE" not in main_js:
    failures.append("Không tìm thấy KNOWLEDGE_BASE trong index.html")
  else:
    probe_src = (
        main_js.split("const DEFAULT_BACKEND_ORIGIN")[0]
        + "\nconst l8 = KNOWLEDGE_BASE.filter(k => String(k.grade) === '8');"
        + "\nconsole.log(JSON.stringify({ count: l8.length, blob: l8.map(k => `${k.chapter||''} ${k.title||''}`).join(' | ').toLowerCase(), formulas: l8.map(k => String(k.formula||'')).join(' | ') }));\n"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
      tf.write(probe_src)
      tf_path = tf.name
    try:
      proc_res = subprocess.run(
          ["node", tf_path], capture_output=True, text=True, encoding="utf-8", timeout=10
      )
      if proc_res.returncode != 0:
        failures.append(f"Lỗi cú pháp JS khi đọc KNOWLEDGE_BASE Lớp 8: {proc_res.stderr[:160]}")
      else:
        parsed = json.loads(proc_res.stdout.strip())
        l8_kb_cnt = int(parsed.get("count") or 0)
        l8_ch_blob = str(parsed.get("blob") or "")
        l8_formula_blob = str(parsed.get("formulas") or "")
    finally:
      if os.path.exists(tf_path):
        os.remove(tf_path)

  if l8_kb_cnt < 8:
    failures.append(f"KNOWLEDGE_BASE Lớp 8 chỉ có {l8_kb_cnt} thẻ (< 8)")
  for kw in ("khối lượng riêng", "tác dụng làm quay", "điện", "nhiệt"):
    if kw not in l8_ch_blob:
      failures.append(f"KNOWLEDGE_BASE Lớp 8 thiếu chương '{kw}'")
  if "1000\\text{ mV}" not in l8_formula_blob and "1000 mV" not in l8_formula_blob:
    failures.append("KNOWLEDGE_BASE Lớp 8 chương Điện thiếu công thức đổi 1 V = 1000 mV")

  notes.append(
      f"Vật lý 8 (đổi g/cm³↔kg/m³, mA/mV, áp suất, Archimedes, đòn bẩy, electron cọ xát, truyền nhiệt không khí): {len(allow_g8)} mẫu | Chặn Hóa/Sinh 8: {len(block_g8)} mẫu"
  )
  notes.append(
      f"Sinh đề Lớp 8 đủ 3 dạng × 4 chương (TN:{fmt_counts.get('trac_nghiem', 0)}, Đ/S:{fmt_counts.get('dung_sai', 0)}, TLN:{fmt_counts.get('tra_loi_ngan', 0)}) | Sạch dữ liệu, chấm TLN & Sổ tay Lớp 8: {l8_kb_cnt} thẻ"
  )
  if failures:
    notes.extend(failures)
  return len(failures) == 0, notes


def check_gate_15_grade9_standardization(live_llm: bool = False) -> tuple[bool, list[str]]:
  """Gate 15: Chuẩn hóa Vật lý Lớp 9 (KHTN 9 Cánh Diều) — nhận diện Vật lý 9 (kWh/kW/kΩ/Ohm/kính lúp/khúc xạ/cảm ứng), chặn Hóa/Sinh 9, sạch dữ liệu, đủ 3 dạng × 4 chương, chấm TLN & Sổ tay Lớp 9."""
  import subprocess
  import app as app_mod
  import quiz_service
  import rag_engine

  failures: list[str] = []
  notes: list[str] = []

  # 15a: Grade 9 Physics retrieval (unit conversions, Ohm unaccented, refraction/chopstick, lens/magnifier, induction/AC)
  allow_g9 = [
      ("9", "đổi 2 kWh ra J và 7200000 J ra kWh như thế nào"),
      ("9", "doi 1,2 kw ra w la bao nhieu"),
      ("9", "doi 0,8 kohm ra om la may"),
      ("9", "dinh luat om la i bang u chia r ha"),
      ("9", "tại sao chiếc đũa cắm vào cốc nước lại trông như bị gãy khúc"),
      ("9", "chiếc đũa trong cốc nước có hiện tượng gì"),
      ("9", "Vì sao dùng kính lúp lại nhìn thấy dòng chữ nhỏ phóng to lên và phải đặt chữ ở khoảng nào so với tiêu cự?"),
      ("9", "điều kiện xảy ra hiện tượng phản xạ toàn phần và góc tới giới hạn"),
      ("9", "điều kiện xuất hiện dòng điện cảm ứng và nguyên tắc tạo ra dòng điện xoay chiều"),
  ]
  for lop, q in allow_g9:
    ok_in, _ = rag_engine.check_input_guardrail(q, has_images=False, lop=lop)
    ret = rag_engine.retrieve_context(query=q, lop=lop, offline_only=not live_llm)
    cands = ret.get("candidates") or []
    lops = {str((c.get("metadata") or {}).get("lop", "")).strip() for c in cands}
    bad_pages = [
        (c.get("id"), (c.get("metadata") or {}).get("trang"), (c.get("metadata") or {}).get("chuong"))
        for c in cands
        if (str((c.get("metadata") or {}).get("trang", "")).isdigit() and int((c.get("metadata") or {}).get("trang")) >= 100)
        or "nhiệt" in str((c.get("metadata") or {}).get("chuong", "")).lower()
    ]
    if not ok_in or ret.get("out_of_scope") or not cands or lops != {"9"} or bad_pages:
      failures.append(
          f"Vật lý 9 '{q}' không đạt chuẩn: ok_in={ok_in}, oos={ret.get('out_of_scope')}, pct={ret.get('similarity_pct')}%, lops={lops}, bad_pages={bad_pages}"
      )

  # 15b: Grade 9 Chemistry & Biology MUST be blocked (oos=True, 0 citations, 0 images)
  block_g9 = [
      ("9", "dãy hoạt động hóa học của kim loại sắp xếp như thế nào?"),
      ("9", "alkane và alkene khác nhau như thế nào, ethylene có công thức gì?"),
      ("9", "ethylic alcohol tác dụng với acetic acid tạo ra gì và polymer là gì?"),
      ("9", "quy luật di truyền Mendel và sự khác nhau giữa DNA và RNA là gì?"),
      ("9", "nguyên phân, giảm phân và đột biến gen diễn ra như thế nào?"),
  ]
  for lop, q in block_g9:
    ret = rag_engine.retrieve_context(query=q, lop=lop, offline_only=not live_llm)
    bot = rag_engine.ask_physics_bot(
        user_query=q, grade=lop, user_images_b64=[], offline_only=not live_llm
    )
    meta = bot.get("metadata") or {}
    if not ret.get("out_of_scope") or bot.get("status") != "out_of_scope" or not meta.get("out_of_scope"):
      failures.append(
          f"Hóa/Sinh 9 '{q}' chưa bị chặn out_of_scope (ret_oos={ret.get('out_of_scope')}, bot_status={bot.get('status')})"
      )
    if meta.get("nguon") or meta.get("trang") or (bot.get("images") or []):
      failures.append(f"Hóa/Sinh 9 '{q}' vẫn lọt trích dẫn hoặc ảnh")

  # 15c: Clean Grade 9 dataset, 3 formats × 4 chapters /api/quiz/generate, and short-answer grading
  with open(DATASET_PATH, "r", encoding="utf-8") as f:
    ds_raw = json.load(f)
  stt_leak_re = re.compile(r"STT\d+_[A-Za-z0-9_]+\.(?:png|jpg|jpeg)", re.IGNORECASE)
  raw_g9_high_page = []
  raw_g9_nhiet = []
  raw_g9_dien_lens = []
  raw_g9_stt = []
  raw_g9_mon_typo = 0
  raw_g9_dientro_typo = 0
  raw_g9_ds_trunc = []
  for n in ds_raw.get("nodes", []):
    if str(n.get("grade", "")).strip() != "9":
      continue
    nid = str(n.get("id", ""))
    trang_s = str(n.get("trang", "")).strip()
    ch_s = str(n.get("chuong") or n.get("chapter") or "").strip()
    if trang_s.isdigit() and int(trang_s) >= 100:
      raw_g9_high_page.append(nid)
    if "nhiệt" in ch_s.lower():
      raw_g9_nhiet.append(nid)
    if ch_s in ("Điện", "Chương 3: Điện") and trang_s.isdigit() and 34 <= int(trang_s) <= 39:
      raw_g9_dien_lens.append(nid)
    if n.get("mon") == "Khoa hoc tự nhiên":
      raw_g9_mon_typo += 1
    if n.get("dang_cau_hoi") == "dung_sai" and ("...)" in str(n.get("theory") or "") or "...)" in str(n.get("insertText") or "")):
      raw_g9_ds_trunc.append(nid)
    for fk in ("title", "theory", "insertText", "conditions"):
      val = str(n.get(fk) or "")
      if stt_leak_re.search(val):
        raw_g9_stt.append(nid)
        break
    if "điện trợ" in (str(n.get("title") or "") + " " + str(n.get("theory") or "") + " " + str(n.get("insertText") or "")).lower():
      raw_g9_dientro_typo += 1

  if raw_g9_high_page:
    failures.append(f"Lớp 9 còn {len(raw_g9_high_page)} câu trang >= 100 (lẫn Lớp 8): {raw_g9_high_page[:5]}")
  if raw_g9_nhiet:
    failures.append(f"Lớp 9 còn {len(raw_g9_nhiet)} câu chương Nhiệt (lẫn Lớp 8): {raw_g9_nhiet[:5]}")
  if raw_g9_dien_lens:
    failures.append(f"Lớp 9 còn {len(raw_g9_dien_lens)} câu Thấu kính/Kính lúp tr.34–39 xếp nhầm vào Điện: {raw_g9_dien_lens[:5]}")
  if raw_g9_stt:
    failures.append(f"Lớp 9 raw nodes còn {len(raw_g9_stt)} mục lộ STT_anh.png: {raw_g9_stt[:5]}")
  if raw_g9_mon_typo:
    failures.append(f"Lớp 9 còn {raw_g9_mon_typo} mục sai dấu 'Khoa hoc tự nhiên'")
  if raw_g9_dientro_typo:
    failures.append(f"Lớp 9 còn {raw_g9_dientro_typo} mục lỗi chính tả 'điện trợ'")
  if raw_g9_ds_trunc:
    failures.append(f"Lớp 9 còn {len(raw_g9_ds_trunc)} câu Đúng/Sai giải thích bị cắt cụt '...)': {raw_g9_ds_trunc[:5]}")

  bank = quiz_service.load_question_bank(force_reload=True, only_physics=True)
  g9_bank = [q for q in bank if q.get("lop") == "9"]
  bad_bai_g9 = [
      q["id"]
      for q in g9_bank
      if re.fullmatch(r"Trang\s*\d+", str(q.get("bai", "")).strip(), re.IGNORECASE)
  ]
  if bad_bai_g9:
    failures.append(f"Lớp 9 còn {len(bad_bai_g9)} câu chưa gắn tên bài chuẩn (vẫn ghi 'Trang X'): {bad_bai_g9[:5]}")

  # Grade 9 short-answer grading checks
  tln_g9_checks = [
      ("Nếu tăng tiết diện S gấp đôi thì điện trở R thay đổi thế nào?", "Giảm một nửa", "giảm đi một nửa", True),
      ("Nếu tăng tiết diện S gấp đôi thì điện trở R thay đổi thế nào?", "Giảm một nửa", "tăng gấp đôi", False),
      ("Người cận thị đeo loại thấu kính nào?", "Thấu kính phân kì", "tkpk", True),
      ("Người cận thị đeo loại thấu kính nào?", "Thấu kính phân kì", "thấu kính hội tụ", False),
      ("Tính cường độ dòng điện quạt 5 V - 4 W", "0,8 A", "0.8", True),
      ("Góc hợp bởi tia tới và pháp tuyến gọi là gì?", "Góc tới (i)", "i", True),
  ]
  for qtxt, corr, u_ans, exp_ok in tln_g9_checks:
    got_ok, _ = quiz_service._grade_single(
        {"dang_cau_hoi": "tra_loi_ngan", "correct_answer": corr, "question": qtxt},
        u_ans,
    )
    if got_ok != exp_ok:
      failures.append(f"Chấm TLN Lớp 9 sai cho '{u_ans}' vs '{corr}': got={got_ok}, expected={exp_ok}")

  # Verify /api/quiz/generate for Grade 9 across all 3 formats & all 4 chapters
  orig_sqlite = quiz_service.SQLITE_PATH
  fmt_counts: dict[str, int] = {}
  g9_chapters = (
      "Chương 1: Năng lượng cơ học",
      "Chương 2: Ánh sáng",
      "Chương 3: Điện",
      "Chương 4: Điện từ",
  )
  with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
    tmp_db = os.path.join(tmpdir, "phitutor_gate15.sqlite3")
    if os.path.exists(orig_sqlite):
      shutil.copy2(orig_sqlite, tmp_db)
    quiz_service.SQLITE_PATH = tmp_db
    try:
      client = app_mod.app.test_client()
      for fmt in ("trac_nghiem", "dung_sai", "tra_loi_ngan"):
        resp = client.post(
            "/api/quiz/generate",
            json={"lop": "9", "dang_cau_hoi": fmt, "so_cau": 5},
        )
        data = resp.get_json() or {}
        qs = data.get("questions") or []
        fmt_counts[fmt] = int(data.get("total_available") or 0)
        if resp.status_code != 200 or data.get("status") != "ok" or len(qs) < 1:
          failures.append(f"/api/quiz/generate Lớp 9 dạng '{fmt}' thất bại (HTTP {resp.status_code}, n={len(qs)})")
        else:
          bad_q_lop = [q.get("id") for q in qs if str(q.get("lop", "")).strip() != "9"]
          bad_q_stt = [q.get("id") for q in qs if stt_leak_re.search(str(q.get("question", "")))]
          if bad_q_lop:
            failures.append(f"/api/quiz/generate Lớp 9 ({fmt}) rò rỉ lớp khác: {bad_q_lop}")
          if bad_q_stt:
            failures.append(f"/api/quiz/generate Lớp 9 ({fmt}) lộ tên file ảnh: {bad_q_stt}")

      for ch in g9_chapters:
        for fmt in ("trac_nghiem", "dung_sai", "tra_loi_ngan"):
          r_ch = client.post(
              "/api/quiz/generate",
              json={"lop": "9", "chuong": ch, "dang_cau_hoi": fmt, "so_cau": 3},
          )
          d_ch = r_ch.get_json() or {}
          qs_ch = d_ch.get("questions") or []
          if r_ch.status_code != 200 or d_ch.get("status") != "ok" or len(qs_ch) < 1:
            failures.append(f"Lớp 9 thiếu đề ở '{ch}' dạng '{fmt}' (n={len(qs_ch)})")
    finally:
      quiz_service.SQLITE_PATH = orig_sqlite
      gc.collect()

  # 15d: KNOWLEDGE_BASE Lớp 9 has >= 8 cards covering all 4 chapters, 1 kJ = 1000 J, 1 kΩ = 1000 Ω, and no out-of-curriculum diopter D=1/f
  with open(INDEX_HTML_PATH, "r", encoding="utf-8") as f:
    html_text = f.read()
  scripts = re.findall(r"<script[^>]*>([\s\S]*?)</script>", html_text)
  main_js = max(scripts, key=len) if scripts else ""
  l9_kb_cnt = 0
  l9_ch_blob = ""
  l9_formula_blob = ""
  if "KNOWLEDGE_BASE" not in main_js:
    failures.append("Không tìm thấy KNOWLEDGE_BASE trong index.html")
  else:
    probe_src = (
        main_js.split("const DEFAULT_BACKEND_ORIGIN")[0]
        + "\nconst l9 = KNOWLEDGE_BASE.filter(k => String(k.grade) === '9');"
        + "\nconsole.log(JSON.stringify({ count: l9.length, blob: l9.map(k => `${k.chapter||''} ${k.title||''}`).join(' | ').toLowerCase(), formulas: l9.map(k => String(k.formula||'')).join(' | ') }));\n"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
      tf.write(probe_src)
      tf_path = tf.name
    try:
      proc_res = subprocess.run(
          ["node", tf_path], capture_output=True, text=True, encoding="utf-8", timeout=10
      )
      if proc_res.returncode != 0:
        failures.append(f"Lỗi cú pháp JS khi đọc KNOWLEDGE_BASE Lớp 9: {proc_res.stderr[:160]}")
      else:
        parsed = json.loads(proc_res.stdout.strip())
        l9_kb_cnt = int(parsed.get("count") or 0)
        l9_ch_blob = str(parsed.get("blob") or "")
        l9_formula_blob = str(parsed.get("formulas") or "")
    finally:
      if os.path.exists(tf_path):
        os.remove(tf_path)

  if l9_kb_cnt < 8:
    failures.append(f"KNOWLEDGE_BASE Lớp 9 chỉ có {l9_kb_cnt} thẻ (< 8)")
  for kw in ("năng lượng cơ học", "ánh sáng", "điện", "điện từ"):
    if kw not in l9_ch_blob:
      failures.append(f"KNOWLEDGE_BASE Lớp 9 thiếu chương '{kw}'")
  if "1000\\text{ J}" not in l9_formula_blob and "1000 J" not in l9_formula_blob:
    failures.append("KNOWLEDGE_BASE Lớp 9 thiếu quy đổi 1 kJ = 1000 J")
  if "1000\\;\\Omega" not in l9_formula_blob and "1000 Ω" not in l9_formula_blob:
    failures.append("KNOWLEDGE_BASE Lớp 9 thiếu quy đổi 1 kΩ = 1000 Ω")
  if "D = \\frac{1}{f}" in l9_formula_blob or "D = 1/f" in l9_formula_blob:
    failures.append("KNOWLEDGE_BASE Lớp 9 vẫn còn công thức độ tụ D = 1/f vượt chuẩn KHTN 9")

  notes.append(
      f"Vật lý 9 (đổi kWh↔J, kW/W, kΩ/Ω, Định luật Ohm không dấu, khúc xạ đũa, kính lúp, phản xạ toàn phần, cảm ứng điện từ): {len(allow_g9)} mẫu | Chặn Hóa/Sinh 9: {len(block_g9)} mẫu"
  )
  notes.append(
      f"Sinh đề Lớp 9 đủ 3 dạng × 4 chương (TN:{fmt_counts.get('trac_nghiem', 0)}, Đ/S:{fmt_counts.get('dung_sai', 0)}, TLN:{fmt_counts.get('tra_loi_ngan', 0)}) | Sạch dữ liệu, chấm TLN & Sổ tay Lớp 9: {l9_kb_cnt} thẻ"
  )
  if failures:
    notes.extend(failures)
  return len(failures) == 0, notes


def _parse_gate_selection(raw: str, max_gate: int = 15) -> list[int]:
  """Parse comma-separated gate numbers or inclusive ranges (e.g. '1,2,5-8')."""
  if not raw or not raw.strip():
    return list(range(1, max_gate + 1))
  selected: list[int] = []
  seen: set[int] = set()
  for token in raw.split(","):
    part = token.strip()
    if not part:
      continue
    if "-" in part:
      bounds = part.split("-", 1)
      if len(bounds) != 2 or not bounds[0].strip().isdigit() or not bounds[1].strip().isdigit():
        raise ValueError(f"Khoảng cổng không hợp lệ: {part!r}")
      start, end = int(bounds[0].strip()), int(bounds[1].strip())
      if start > end or start < 1 or end > max_gate:
        raise ValueError(f"Số cổng ngoài phạm vi 1..{max_gate}: {part!r}")
      for num in range(start, end + 1):
        if num not in seen:
          selected.append(num)
          seen.add(num)
    else:
      if not part.isdigit():
        raise ValueError(f"Số cổng không hợp lệ: {part!r}")
      num = int(part)
      if num < 1 or num > max_gate:
        raise ValueError(f"Số cổng ngoài phạm vi 1..{max_gate}: {num}")
      if num not in seen:
        selected.append(num)
        seen.add(num)
  if not selected:
    raise ValueError("Danh sách --gates rỗng.")
  return selected


def main() -> int:
  parser = argparse.ArgumentParser(
      description="PhiTutor Automated Read-Only System Gates (Gate 1 -> Gate 15)"
  )
  parser.add_argument(
      "--live-llm",
      action="store_true",
      help="Gọi Gemini API thật cho Gate 5, Gate 6, Gate 9, Gate 13, Gate 14 & Gate 15 (mặc định dùng offline/mock payload để tiết kiệm quota)",
  )
  parser.add_argument(
      "--gates",
      type=str,
      default="",
      help="Lọc chạy các cổng cụ thể (vd: --gates 1,2,3,4 hoặc --gates 5-9,13-15; mặc định chạy đủ 15 cổng)",
  )
  parser.add_argument(
      "--skip-browser",
      "--fast",
      dest="skip_browser",
      action="store_true",
      help="Bỏ qua phần khởi chạy Chrome/Edge CDP headless ở Gate 10 và Gate 11 để kiểm tra nhanh",
  )
  args = parser.parse_args()

  gates = [
      (1, "Gate 1: Bảo mật RBAC (/api/admin/*, /api/teacher/*)", check_gate_1_rbac),
      (2, "Gate 2: Sạch LaTeX ($...$) trong mmkg_dataset.json", check_gate_2_latex),
      (3, "Gate 3: Đường dẫn Ảnh & Tuyệt đối gốc / (images/, index.html)", check_gate_3_images),
      (4, "Gate 4: Luồng Chat thống nhất & Phủ 7 Khối lớp (6–12)", check_gate_4_unified_chat_and_7_grades),
      (5, "Gate 5: Chặn tuyệt đối Hóa học & Sinh học (KHTN 6–9)", lambda: check_gate_5_block_chem_bio(live_llm=args.live_llm)),
      (6, "Gate 6: Độ chuẩn Re-rank cốt lõi & Chống ảo giác ảnh User", lambda: check_gate_6_rerank_and_no_user_img_hallucination(live_llm=args.live_llm)),
      (7, "Gate 7: Đồng nhất giao diện Học sinh & An toàn PDF Modal", check_gate_7_student_ui_and_pdf_modal),
      (8, "Gate 8: Kiểm định Kho câu hỏi 2.000+ & Sạch dữ liệu Lớp 6", check_gate_8_dataset_2000_and_grade6_clean),
      (9, "Gate 9: Nhận diện Vật lý 6, Chặn Hóa 6 (Oxygen) & Trích dẫn ảnh", lambda: check_gate_9_grade6_rag_and_pedagogy(live_llm=args.live_llm)),
      (10, "Gate 10: Headless Mobile 390x844 Topbar/Sidebar & Sổ tay Lớp 6", lambda: check_gate_10_mobile_ui_and_handbook_g6(skip_browser=args.skip_browser)),
      (11, "Gate 11: Bảo vệ Lớp 12, Hỏi tóm tắt, Model Fallback & Admin 5 tab (0 console.error)", lambda: check_gate_11_grade12_summary_fallback_and_admin_ui(skip_browser=args.skip_browser)),
      (12, "Gate 12: Sổ tay Công thức Lớp 6–12 & Sinh đề 7 khối lớp", check_gate_12_handbook_and_quiz_7_grades),
      (13, "Gate 13: Chuẩn hóa Vật lý Lớp 7 (KHTN 7 Cánh Diều)", lambda: check_gate_13_grade7_standardization(live_llm=args.live_llm)),
      (14, "Gate 14: Chuẩn hóa Vật lý Lớp 8 (KHTN 8 Cánh Diều)", lambda: check_gate_14_grade8_standardization(live_llm=args.live_llm)),
      (15, "Gate 15: Chuẩn hóa Vật lý Lớp 9 (KHTN 9 Cánh Diều)", lambda: check_gate_15_grade9_standardization(live_llm=args.live_llm)),
  ]

  try:
    selected_nums = set(_parse_gate_selection(args.gates, max_gate=len(gates)))
  except ValueError as exc:
    print(f"LỖI THAM SỐ --gates: {exc}", file=sys.stderr)
    return 2

  active_gates = [(num, title, fn) for num, title, fn in gates if num in selected_nums]
  mode_label = f"{len(active_gates)}/{len(gates)} CONG" if len(active_gates) < len(gates) else f"{len(gates)} CONG"

  print("=" * 78)
  print(f"PHITUTOR AUTOMATED READ-ONLY SYSTEM GATES ({mode_label} | live_llm={args.live_llm} | skip_browser={args.skip_browser})")
  print("=" * 78)
  passed_count = 0
  for _, title, fn in active_gates:
    ok, details = fn()
    if ok:
      passed_count += 1
    status = "PASS" if ok else "FAIL"
    print(f"[{status}] {title}")
    for line in details:
      print(f"       - {line}")
  print("=" * 78)
  all_ok = passed_count == len(active_gates)
  if len(active_gates) == len(gates):
    summary_msg = f"ALL {len(gates)} GATES PASSED ({len(gates)}/{len(gates)})" if all_ok else f"FAILED — {passed_count}/{len(gates)} CONG DAT"
  else:
    summary_msg = f"PASSED {passed_count}/{len(active_gates)} SELECTED GATES" if all_ok else f"FAILED — {passed_count}/{len(active_gates)} SELECTED GATES PASSED"
  print(f"TONG KET: {summary_msg}")
  return 0 if all_ok else 1


if __name__ == "__main__":
  sys.exit(main())
