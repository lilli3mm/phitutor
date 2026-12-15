from functools import wraps
import json
import os
import socket
import threading
import time
from flask import Flask, Response, g, jsonify, request, send_file, send_from_directory
from flask_cors import CORS
from eval_benchmark import (
    JUDGE_FALLBACK_MODELS,
    LATEST_SUMMARY_PATH,
    REPORT_XLSX_PATH,
    evaluate_chat_with_independent_judge,
    run_evaluation,
)
from admin_data_service import (
    clear_chat_logs,
    export_chat_logs_csv,
    export_user_data_xlsx,
    list_chat_logs,
    get_admin_stats,
    normalize_google_sheet_url,
    sync_dataset,
)
from quiz_service import (
    _get_conn,
    admin_create_user,
    admin_delete_user,
    admin_list_users,
    admin_login,
    admin_logout,
    admin_update_user,
    admin_verify,
    auth_logout_all,
    auth_verify_session,
    delete_chat_session,
    dispatch_webhook_async,
    generate_quiz,
    get_ai_model_config,
    get_chapter_prompt_samples,
    get_chat_sessions,
    get_feedback_logs,
    get_quiz_filters,
    get_rag_runtime_settings,
    get_webhook_url,
    get_wrong_questions_and_history,
    guest_login,
    init_sqlite,
    log_chat_event,
    login_student,
    register_student,
    request_password_reset_otp,
    reset_student_password,
    resolve_feedback_image_path,
    save_feedback,
    set_ai_model_config,
    set_rag_runtime_settings,
    set_setting,
    submit_quiz,
    teacher_login,
    teacher_logout,
    teacher_verify,
    update_feedback,
    update_student_grade,
    upsert_chat_session,
    upsert_google_student,
)
from rag_engine import (
    GEMINI_COLLECTION_NAME,
    LEGACY_COLLECTION_NAME,
    TEXTBOOKS_DIR,
    _FALLBACK_MODELS,
    _chroma_client,
    ask_physics_bot,
    compute_exact_pdf_page,
    ensure_gemini_collection,
    resolve_textbook_pdf,
    retrieve_context,
)
from teacher_service import (
    build_exam_word_doc_bytes,
    export_exam_scores_xlsx,
    generate_teacher_exams,
    get_published_exam,
    get_published_exam_attempt_result,
    list_teacher_exams_and_submissions,
    publish_teacher_exam,
    release_exam_scores,
    start_published_exam_attempt,
    submit_published_exam,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATASET_PATH = os.path.join(BASE_DIR, "mmkg_dataset.json")

app = Flask(__name__, static_folder=BASE_DIR)
CORS(app, resources={r"/*": {"origins": "*"}})
init_sqlite()


@app.after_request
def add_cors_headers(response):
  response.headers.setdefault("Access-Control-Allow-Origin", "*")
  response.headers.setdefault(
      "Access-Control-Allow-Headers", "Content-Type, Authorization"
  )
  response.headers.setdefault(
      "Access-Control-Allow-Methods", "GET, POST, PATCH, PUT, DELETE, OPTIONS"
  )
  response.headers.setdefault("Access-Control-Allow-Private-Network", "true")
  return response


def _safe_int(
    value, default: int, min_val: int | None = None, max_val: int | None = None
) -> int:
  try:
    if value is None or isinstance(value, bool):
      parsed = default
    else:
      s = str(value).strip()
      parsed = int(s) if s else default
  except (TypeError, ValueError):
    parsed = default
  if min_val is not None:
    parsed = max(min_val, parsed)
  if max_val is not None:
    parsed = min(max_val, parsed)
  return parsed


def _extract_auth_token() -> str:
  auth_hdr = request.headers.get("Authorization", "").strip()
  if auth_hdr.lower().startswith("bearer "):
    return auth_hdr[7:].strip()
  return request.headers.get("X-Auth-Token", "").strip()


def _resolve_request_auth() -> dict | None:
  tok = _extract_auth_token()
  if not tok:
    return None
  return auth_verify_session(tok)


def _resolve_authorized_user_id(requested_user_id: str = "") -> tuple[str | None, tuple | None]:
  info = _resolve_request_auth()
  if not info:
    return None, (
        jsonify({"status": "error", "message": "Vui lòng đăng nhập để truy cập dữ liệu cá nhân."}),
        401,
    )
  auth_role = str(info.get("role") or "").strip().lower()
  auth_user = info.get("user") or {}
  auth_uname = str(auth_user.get("username") or "").strip().lower()
  auth_email = str(auth_user.get("email") or "").strip().lower()
  req_uid = str(requested_user_id or "").strip().lower()
  if auth_role == "admin":
    return (req_uid or auth_uname or "admin"), None

  own_ids = {x for x in (auth_uname, auth_email) if x}
  if auth_uname:
    try:
      with _get_conn() as conn:
        urow = conn.execute(
            "SELECT username, email FROM users WHERE LOWER(TRIM(username)) = ?",
            (auth_uname,),
        ).fetchone()
      if urow:
        for col in ("username", "email"):
          v = str(urow[col] or "").strip().lower()
          if v:
            own_ids.add(v)
    except Exception:
      pass

  if req_uid and req_uid not in own_ids:
    return None, (
        jsonify({"status": "error", "message": "Không có quyền truy cập dữ liệu của tài khoản khác."}),
        403,
    )
  return (req_uid or auth_uname), None


def require_admin(fn):
  @wraps(fn)
  def _wrapper(*args, **kwargs):
    info = _resolve_request_auth()
    if not info:
      return jsonify({"status": "error", "message": "Yêu cầu đăng nhập Quản trị viên."}), 401
    if str(info.get("role") or "").lower() != "admin":
      return jsonify({"status": "error", "message": "Không có quyền Quản trị (Admin)."}), 403
    g.auth_info = info
    return fn(*args, **kwargs)
  return _wrapper


def require_teacher_or_admin(fn):
  @wraps(fn)
  def _wrapper(*args, **kwargs):
    info = _resolve_request_auth()
    if not info:
      return jsonify({"status": "error", "message": "Yêu cầu đăng nhập Giáo viên hoặc Quản trị viên."}), 401
    if str(info.get("role") or "").lower() not in ("teacher", "admin"):
      return jsonify({"status": "error", "message": "Chỉ Giáo viên hoặc Quản trị viên mới có quyền truy cập."}), 403
    g.auth_info = info
    return fn(*args, **kwargs)
  return _wrapper


def get_lan_ip() -> str:
  try:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.connect(("8.8.8.8", 80))
    ip = s.getsockname()[0]
    s.close()
    return ip
  except Exception:
    return "127.0.0.1"


@app.route("/")
@app.route("/chat")
@app.route("/teacher")
@app.route("/admin")
def serve_index():
  return send_from_directory(BASE_DIR, "index.html")


@app.route("/exam/<exam_code_id>")
def serve_exam_page(exam_code_id):
  return send_from_directory(BASE_DIR, "index.html")


@app.route("/manifest.json")
def serve_manifest():
  return send_from_directory(
      BASE_DIR, "manifest.json", mimetype="application/manifest+json"
  )


@app.route("/sw.js")
def serve_sw():
  resp = send_from_directory(
      BASE_DIR, "sw.js", mimetype="application/javascript"
  )
  resp.headers["Service-Worker-Allowed"] = "/"
  resp.headers["Cache-Control"] = "no-cache"
  return resp


@app.route("/logo-phitutor.png")
def serve_logo():
  return send_from_directory(BASE_DIR, "logo-phitutor.png", mimetype="image/webp")


@app.route("/icon-192.png")
def serve_icon_192():
  return send_from_directory(
      os.path.join(BASE_DIR, "static"), "icon-192.png", mimetype="image/png"
  )


@app.route("/icon-512.png")
def serve_icon_512():
  return send_from_directory(
      os.path.join(BASE_DIR, "static"), "icon-512.png", mimetype="image/png"
  )


@app.route("/favicon.ico")
def serve_favicon():
  ico_dir = os.path.join(BASE_DIR, "static")
  if os.path.exists(os.path.join(ico_dir, "logo-phitutor.ico")):
    return send_from_directory(
        ico_dir, "logo-phitutor.ico", mimetype="image/x-icon"
    )
  return send_from_directory(BASE_DIR, "logo-phitutor.png")


@app.route("/mmkg_dataset.json")
def serve_mmkg_dataset():
  return send_from_directory(
      BASE_DIR, "mmkg_dataset.json", mimetype="application/json"
  )


@app.route("/images/<path:filename>")
def serve_sgk_images(filename):
  return send_from_directory(os.path.join(BASE_DIR, "images"), filename)


@app.route("/textbooks/<path:filename>")
def serve_textbooks_pdf(filename):
  os.makedirs(TEXTBOOKS_DIR, exist_ok=True)
  return send_from_directory(TEXTBOOKS_DIR, filename)


@app.route("/api/textbooks/resolve", methods=["GET"])
def api_textbooks_resolve():
  lop = request.args.get("lop", "")
  trang = request.args.get("trang", "1")
  hint = request.args.get("hint", "")
  return jsonify({"status": "ok", **resolve_textbook_pdf(lop, trang, hint_text=hint)})


@app.route("/api/textbooks/page", methods=["GET"])
def api_textbooks_page():
  lop = str(request.args.get("lop", "") or "").strip()
  raw_pdf_page = str(request.args.get("page", "") or "").strip()
  raw_trang = str(request.args.get("trang", "") or "").strip()
  try:
    radius = max(0, min(3, int(request.args.get("radius", "1") or 1)))
  except Exception:
    radius = 1

  info = resolve_textbook_pdf(lop, raw_trang or "1")
  if not info.get("found") or not info.get("filename"):
    return jsonify({"status": "error", "message": "Không tìm thấy PDF SGK cho khối lớp này."}), 404

  filename = info["filename"]
  pdf_path = os.path.join(TEXTBOOKS_DIR, filename)
  if not os.path.exists(pdf_path):
    return jsonify({"status": "error", "message": "Tệp PDF không tồn tại."}), 404

  if raw_pdf_page.isdigit() and int(raw_pdf_page) >= 1:
    target_1 = int(raw_pdf_page)
  else:
    target_1 = int(info.get("pdf_page") or 1)

  try:
    import rag_engine as _re
    fitz_mod = getattr(_re, "fitz", None)
    if fitz_mod is None:
      import fitz as fitz_mod  # type: ignore
    src_doc = fitz_mod.open(pdf_path)
    total = int(src_doc.page_count or 1)
    target_1 = max(1, min(total, target_1))
    start_0 = max(0, target_1 - 1 - radius)
    end_0 = min(total - 1, target_1 - 1 + radius)
    out_doc = fitz_mod.open()
    out_doc.insert_pdf(src_doc, from_page=start_0, to_page=end_0)
    pdf_bytes = out_doc.tobytes()
    out_doc.close()
    src_doc.close()
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="SGK_L{lop}_p{target_1}.pdf"',
            "Cache-Control": "public, max-age=3600",
        },
    )
  except Exception:
    return send_from_directory(TEXTBOOKS_DIR, filename)


@app.route("/api/textbooks/page-image", methods=["GET"])
def api_textbooks_page_image():
  lop = str(request.args.get("lop", "") or "").strip()
  raw_pdf_page = str(request.args.get("page", "") or "").strip()
  raw_trang = str(request.args.get("trang", "") or "").strip()

  info = resolve_textbook_pdf(lop, raw_trang or "1")
  if not info.get("found") or not info.get("filename"):
    return jsonify({"status": "error", "message": "Không tìm thấy PDF SGK cho khối lớp này."}), 404

  pdf_path = os.path.join(TEXTBOOKS_DIR, info["filename"])
  if not os.path.exists(pdf_path):
    return jsonify({"status": "error", "message": "Tệp PDF không tồn tại."}), 404

  target_1 = int(raw_pdf_page) if raw_pdf_page.isdigit() and int(raw_pdf_page) >= 1 else int(info.get("pdf_page") or 1)
  try:
    import rag_engine as _re
    fitz_mod = getattr(_re, "fitz", None)
    if fitz_mod is None:
      import fitz as fitz_mod  # type: ignore
    doc = fitz_mod.open(pdf_path)
    total = int(doc.page_count or 1)
    target_1 = max(1, min(total, target_1))
    page_obj = doc.load_page(target_1 - 1)
    pix = page_obj.get_pixmap(matrix=fitz_mod.Matrix(2.0, 2.0), alpha=False)
    png_bytes = pix.tobytes("png")
    doc.close()
    return Response(
        png_bytes,
        mimetype="image/png",
        headers={"Cache-Control": "public, max-age=3600"},
    )
  except Exception as e:
    return jsonify({"status": "error", "message": f"Không kết xuất được trang PDF: {e}"}), 500


@app.route("/api/judge/evaluate", methods=["POST"])
def api_judge_evaluate():
  data = request.get_json(silent=True) or {}
  primary = str(data.get("judge_model", "") or "").strip()
  fallback_chain: list[str] = []
  for m in [primary, *JUDGE_FALLBACK_MODELS]:
    if m and m not in fallback_chain:
      fallback_chain.append(m)

  last_res: dict | None = None
  for cand_model in fallback_chain:
    try:
      res = evaluate_chat_with_independent_judge(
          query=data.get("query", ""),
          sgk_context=data.get("sgk_context", ""),
          bot_reply=data.get("bot_reply", ""),
          has_images=bool(data.get("has_images", False)),
          openrouter_key=data.get("openrouter_key", ""),
          gemini_key=data.get("api_key", ""),
          judge_model=cand_model,
      )
      last_res = res
      if res.get("status") == "ok":
        return jsonify(res)
    except Exception as exc:
      last_res = {
          "status": "unavailable",
          "judge_model": cand_model,
          "sgk_adherence": None,
          "requirement_fit": None,
          "image_match": None,
          "comment": f"Giám khảo AI đang tạm bận ({str(exc)[:100]}). Vui lòng thử lại sau.",
      }
      continue
  return jsonify(last_res or {
      "status": "unavailable",
      "judge_model": primary or JUDGE_FALLBACK_MODELS[0],
      "sgk_adherence": None,
      "requirement_fit": None,
      "image_match": None,
      "comment": "Hệ thống Giám khảo AI đang tạm bận hoặc hết lượt gọi miễn phí hôm nay.",
  })


@app.route("/api/health", methods=["GET"])
def health_check():
  has_key = bool(os.getenv("GEMINI_API_KEY", "").strip())
  has_openrouter = bool(
      os.getenv("OPENROUTER_API_KEY", "").strip()
      or os.getenv("QWEN_API_KEY", "").strip()
  )
  return jsonify({
      "status": "ok",
      "has_server_key": has_key,
      "has_qwen_judge_key": has_openrouter,
  })


@app.route("/api/chat", methods=["POST"])
def chat_endpoint():
  data = request.get_json(silent=True) or {}
  query_txt = data.get("query", "")
  grade_txt = data.get("grade", data.get("lop", "Tất cả"))
  user_id = data.get("user_id") or "guest"
  t0 = time.perf_counter()
  try:
    result = ask_physics_bot(
        user_query=query_txt,
        grade=grade_txt,
        api_key=data.get("api_key", ""),
        user_images_b64=data.get("images", []),
        history=data.get("history", []),
        mode=data.get("mode", "chat"),
        student_profile=data.get("student_profile", {}),
        chuong=data.get("chuong", ""),
        bai=data.get("bai", ""),
        offline_only=bool(data.get("offline_only", False)),
    )
  except Exception as exc:
    result = {
        "status": "success",
        "reply": (
            "Hệ thống AI hiện đang tạm bận hoặc quá tải lượt hỏi trong ngày. "
            "Bạn vui lòng thử lại sau ít phút hoặc bật chế độ tra cứu SGK ngoại tuyến nhé!"
        ),
        "metadata": {
            "out_of_scope": False,
            "offline_mode": True,
            "fallback_error": str(exc)[:120],
            "similarity": 0.0,
            "similarity_pct": 0,
            "follow_up_questions": [],
        },
        "images": [],
        "follow_up_questions": [],
    }
  latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
  meta = result.setdefault("metadata", {})
  meta["latency_ms"] = latency_ms
  sim = float(meta.get("similarity") or 0.0)
  src = meta.get("nguon") or meta.get("chu_de") or ""
  log_chat_event(
      user_id=user_id,
      grade=grade_txt,
      query=query_txt,
      best_similarity=sim,
      sources=[src] if src else [],
      reply_snippet=result.get("reply", "")[:300],
      latency_ms=latency_ms,
  )
  dispatch_webhook_async(
      "chat",
      {
          "user_id": user_id,
          "grade": grade_txt,
          "query": query_txt,
          "similarity": sim,
          "source": src,
          "latency_ms": latency_ms,
      },
  )
  return jsonify(result)


@app.route("/api/chat/log", methods=["POST"])
def chat_log_endpoint():
  data = request.get_json(silent=True) or {}
  user_id = data.get("user_id") or "guest"
  grade_txt = data.get("grade", "Tất cả")
  query_txt = data.get("query", "")
  sim = float(data.get("similarity") or 0.0)
  sources = data.get("sources") or []
  reply_snippet = data.get("reply_snippet", "")
  lat_ms = float(data.get("latency_ms") or 0.0)
  log_chat_event(
      user_id=user_id,
      grade=grade_txt,
      query=query_txt,
      best_similarity=sim,
      sources=sources,
      reply_snippet=reply_snippet,
      latency_ms=lat_ms,
  )
  dispatch_webhook_async(
      "chat",
      {
          "user_id": user_id,
          "grade": grade_txt,
          "query": query_txt,
          "similarity": sim,
          "sources": sources,
      },
  )
  return jsonify({"status": "ok"})


@app.route("/api/retrieve", methods=["POST"])
def retrieve_endpoint():
  data = request.get_json(silent=True) or {}
  raw_nr = data.get("n_results")
  n_res = (
      _safe_int(raw_nr, 5, min_val=1, max_val=20)
      if raw_nr is not None and str(raw_nr).strip() != ""
      else None
  )
  res = retrieve_context(
      query=data.get("query", ""),
      lop=data.get("grade", data.get("lop", "")),
      chuong=data.get("chuong", ""),
      bai=data.get("bai", ""),
      n_results=n_res,
      api_key=data.get("api_key", ""),
      offline_only=bool(data.get("offline_only", False)),
  )
  return jsonify(res)


@app.route("/api/benchmark/latest", methods=["GET"])
@require_admin
def benchmark_latest():
  legacy_count = 0
  gemini_count = 0
  try:
    legacy_count = _chroma_client.get_collection(LEGACY_COLLECTION_NAME).count()
  except Exception:
    pass
  try:
    gemini_count = _chroma_client.get_collection(GEMINI_COLLECTION_NAME).count()
  except Exception:
    pass

  eval_total = 0
  if os.path.exists(DATASET_PATH):
    try:
      with open(DATASET_PATH, "r", encoding="utf-8") as f:
        eval_total = len(json.load(f).get("eval_samples", []))
    except Exception:
      pass

  latest = None
  if os.path.exists(LATEST_SUMMARY_PATH):
    try:
      with open(LATEST_SUMMARY_PATH, "r", encoding="utf-8") as f:
        latest = json.load(f)
    except Exception:
      latest = None

  return jsonify({
      "status": "ok",
      "chroma_legacy_count": legacy_count,
      "chroma_gemini_count": gemini_count,
      "eval_samples_total": eval_total,
      "has_excel_report": os.path.exists(REPORT_XLSX_PATH),
      "latest": latest,
  })


@app.route("/api/benchmark/run", methods=["POST"])
@require_admin
def benchmark_run():
  data = request.get_json(silent=True) or {}
  limit = _safe_int(data.get("limit"), 60, min_val=50, max_val=500)
  mode = data.get("mode", "full")
  if mode not in ("retrieval_only", "full"):
    mode = "full"
  try:
    res = run_evaluation(
        limit=limit,
        mode=mode,
        gemini_api_key=data.get("api_key", ""),
        openrouter_api_key=data.get("openrouter_api_key", ""),
        export_excel=True,
    )
    return jsonify({
        "status": "ok",
        "summary": res["summary"],
        "details_preview": res["details"][:20],
    })
  except Exception as e:
    return jsonify({"status": "error", "message": str(e)}), 500


@app.route("/api/benchmark/export", methods=["GET"])
@require_admin
def benchmark_export():
  if not os.path.exists(REPORT_XLSX_PATH):
    return jsonify({
        "status": "error",
        "message": "Chưa có file evaluation_report.xlsx. Hãy chạy benchmark trước.",
    }), 404
  return send_file(
      REPORT_XLSX_PATH,
      as_attachment=True,
      download_name="evaluation_report.xlsx",
  )


@app.route("/api/quiz/filters", methods=["GET"])
def quiz_filters_endpoint():
  return jsonify({"status": "ok", **get_quiz_filters()})


@app.route("/api/prompt-samples", methods=["GET"])
def prompt_samples_endpoint():
  return jsonify({"status": "ok", **get_chapter_prompt_samples()})


@app.route("/api/quiz/generate", methods=["POST"])
def quiz_generate_endpoint():
  data = request.get_json(silent=True) or {}
  res = generate_quiz(
      lop=data.get("lop", ""),
      chuong=data.get("chuong", ""),
      bai=data.get("bai", ""),
      muc_do=data.get("muc_do", ""),
      dang_cau_hoi=data.get("dang_cau_hoi", "trac_nghiem"),
      so_cau=_safe_int(data.get("so_cau"), 5, min_val=1, max_val=30),
      exclude_ids=data.get("exclude_ids") or [],
  )
  return jsonify(res)


@app.route("/api/quiz/submit", methods=["POST"])
def quiz_submit_endpoint():
  data = request.get_json(silent=True) or {}
  user_id, auth_err = _resolve_authorized_user_id(data.get("user_id") or "")
  if auth_err:
    return auth_err
  filters = data.get("filters") or {}
  res = submit_quiz(
      user_id=user_id,
      answers=data.get("answers") or {},
      question_ids=data.get("question_ids") or [],
      filters=filters,
  )
  wrong_ids = [r["id"] for r in res.get("results", []) if not r.get("is_correct")]
  dispatch_webhook_async(
      "quiz_submit",
      {
          "user_id": user_id,
          "lop": filters.get("lop", ""),
          "dang_cau_hoi": filters.get("dang_cau_hoi", ""),
          "score_10": res.get("score_10", 0.0),
          "correct_count": res.get("correct_count", 0),
          "total_questions": res.get("total_questions", 0),
          "wrong_ids": wrong_ids,
      },
  )
  return jsonify(res)


@app.route("/api/quiz/wrong-questions", methods=["GET"])
def quiz_wrong_questions_endpoint():
  user_id, auth_err = _resolve_authorized_user_id(request.args.get("user_id", ""))
  if auth_err:
    return auth_err
  include_resolved = request.args.get("include_resolved", "0") == "1"
  return jsonify(
      get_wrong_questions_and_history(
          user_id=user_id, include_resolved=include_resolved
      )
  )


@app.route("/api/feedback", methods=["POST", "GET"])
def feedback_endpoint():
  if request.method == "GET":
    info = _resolve_request_auth()
    if not info:
      return jsonify({"status": "error", "message": "Yêu cầu đăng nhập Quản trị viên."}), 401
    if str(info.get("role") or "").lower() != "admin":
      return jsonify({"status": "error", "message": "Không có quyền Quản trị (Admin)."}), 403
    limit = _safe_int(request.args.get("limit"), 100, min_val=1, max_val=500)
    return jsonify(get_feedback_logs(limit=limit))
  data = request.get_json(silent=True) or {}
  auth_info = _resolve_request_auth()
  source_context = str(
      data.get("source_context")
      or (data.get("metadata") or {}).get("source_context")
      or "chat"
  ).strip().lower()
  if source_context == "admin":
    if not auth_info:
      return jsonify({"status": "error", "message": "Yêu cầu đăng nhập Quản trị viên."}), 401
    if str(auth_info.get("role") or "").lower() != "admin":
      return jsonify({"status": "error", "message": "Không có quyền Quản trị (Admin)."}), 403
  elif source_context == "teacher":
    if not auth_info:
      return jsonify({"status": "error", "message": "Yêu cầu đăng nhập Giáo viên."}), 401
    if str(auth_info.get("role") or "").lower() not in ("teacher", "admin"):
      return jsonify({"status": "error", "message": "Chỉ Giáo viên hoặc Quản trị viên mới có quyền gửi từ khu vực này."}), 403

  user_id = data.get("user_id") or "guest"
  if auth_info and source_context in ("admin", "teacher"):
    user_id = auth_info.get("username") or user_id
  rating = data.get("rating") or "up"
  reason = data.get("reason") or ""
  query_txt = data.get("query") or ""
  meta_in = dict(data.get("metadata") or {})
  if auth_info and auth_info.get("role"):
    meta_in.setdefault("auth_role", auth_info.get("role"))
  res = save_feedback(
      user_id=user_id,
      rating=rating,
      reason=reason,
      query=query_txt,
      reply_snippet=data.get("reply_snippet") or "",
      metadata=meta_in,
      images=data.get("images") or [],
      source_context=source_context,
  )
  if res.get("status") != "ok":
    return jsonify(res), int(res.get("code", 400))
  dispatch_webhook_async(
      "feedback",
      {
          "user_id": user_id,
          "rating": res.get("rating", rating),
          "reason": reason,
          "query": query_txt,
          "source_context": res.get("source_context", source_context),
          "image_count": len(res.get("images") or []),
      },
  )
  return jsonify(res)


@app.route("/api/feedback/<int:feedback_id>", methods=["PATCH", "POST"])
def feedback_update_endpoint(feedback_id: int):
  data = request.get_json(silent=True) or {}
  auth_info = _resolve_request_auth()
  is_admin = bool(auth_info and str(auth_info.get("role") or "").lower() == "admin")
  res = update_feedback(
      feedback_id=feedback_id,
      edit_token=str(data.get("edit_token") or ""),
      is_admin=is_admin,
      rating=data.get("rating"),
      reason=data.get("reason"),
      images=data.get("images") or [],
      keep_filenames=data.get("keep_filenames"),
  )
  code = int(res.get("code", 200 if res.get("status") == "ok" else 400))
  return jsonify(res), code


@app.route("/api/feedback/images/<filename>", methods=["GET"])
@require_admin
def feedback_image_endpoint(filename: str):
  img_path = resolve_feedback_image_path(filename)
  if not img_path:
    return jsonify({"status": "error", "message": "Không tìm thấy hình ảnh."}), 404
  return send_file(img_path, conditional=True)


@app.route("/api/admin/feedback/export", methods=["GET"])
@require_admin
def admin_feedback_export_endpoint():
  import io
  import openpyxl
  from openpyxl.drawing.image import Image as XLImage
  from openpyxl.styles import Alignment, Font, PatternFill
  from PIL import Image as PILImage

  rating_filter = str(request.args.get("rating", "down") or "down").strip().lower()
  only_images = str(request.args.get("only_images", "0") or "0").strip().lower() in ("1", "true", "yes")
  q = str(request.args.get("q", "") or "").strip().lower()

  data = get_feedback_logs(limit=1000)
  rows = data.get("logs", [])
  filtered = []
  for r in rows:
    if rating_filter in ("down", "up") and str(r.get("rating", "")).lower() != rating_filter:
      continue
    imgs = r.get("images") if isinstance(r.get("images"), list) else []
    if only_images and not imgs:
      continue
    if q:
      hay = " ".join([
          str(r.get("user_id") or ""),
          str(r.get("reason") or ""),
          str(r.get("query") or ""),
          str(r.get("reply_snippet") or ""),
          str(r.get("grade") or ""),
      ]).lower()
      if q not in hay:
        continue
    filtered.append(r)

  wb = openpyxl.Workbook()
  ws = wb.active
  ws.title = "Bao_loi_Danh_gia"

  headers = [
      "ID", "Thời gian", "Loại", "Tài khoản", "Lớp",
      "Câu hỏi / Chủ đề", "Lý do / Mô tả lỗi", "Trạng thái",
      "Hình ảnh 1", "Hình ảnh 2", "Hình ảnh 3",
  ]
  ws.append(headers)
  header_fill = PatternFill(start_color="1E3A5F", end_color="1E3A5F", fill_type="solid")
  header_font = Font(bold=True, color="FFFFFF")
  for col_idx in range(1, len(headers) + 1):
    cell = ws.cell(row=1, column=col_idx)
    cell.fill = header_fill
    cell.font = header_font
    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
  ws.row_dimensions[1].height = 26

  col_widths = {
      "A": 8, "B": 20, "C": 14, "D": 18, "E": 10,
      "F": 36, "G": 42, "H": 14, "I": 32, "J": 32, "K": 32,
  }
  for col_letter, width in col_widths.items():
    ws.column_dimensions[col_letter].width = width

  img_cols = ["I", "J", "K"]
  for idx, r in enumerate(filtered, start=2):
    kind = "Báo lỗi" if r.get("rating") == "down" else "Hữu ích"
    ws.append([
        r.get("id", ""),
        r.get("created_at", ""),
        kind,
        r.get("user_id", ""),
        r.get("grade", ""),
        r.get("query", ""),
        r.get("reason", ""),
        r.get("status", ""),
        "", "", "",
    ])
    for col_idx in range(1, 9):
      ws.cell(row=idx, column=col_idx).alignment = Alignment(vertical="top", wrap_text=True)

    imgs = r.get("images") if isinstance(r.get("images"), list) else []
    has_embedded_img = False
    for img_i, img_obj in enumerate(imgs[:3]):
      fname = ""
      if isinstance(img_obj, dict):
        fname = img_obj.get("filename") or os.path.basename(str(img_obj.get("url") or ""))
      elif isinstance(img_obj, str):
        fname = os.path.basename(img_obj)
      if not fname:
        continue
      img_path = resolve_feedback_image_path(fname)
      if not img_path or not os.path.exists(img_path):
        continue
      try:
        with PILImage.open(img_path) as pil_im:
          pil_im = pil_im.convert("RGBA") if pil_im.mode in ("P", "LA") else pil_im.convert("RGB")
          pil_im.thumbnail((220, 150))
          img_buf = io.BytesIO()
          pil_im.save(img_buf, format="PNG")
          img_buf.seek(0)
        xl_img = XLImage(img_buf)
        ws.add_image(xl_img, f"{img_cols[img_i]}{idx}")
        has_embedded_img = True
      except Exception:
        ws[f"{img_cols[img_i]}{idx}"] = fname

    if has_embedded_img:
      ws.row_dimensions[idx].height = 120

  out_buf = io.BytesIO()
  wb.save(out_buf)
  out_buf.seek(0)
  fname_out = "danh_gia_huu_ich_kem_anh.xlsx" if rating_filter == "up" else "bao_loi_kem_anh.xlsx"
  return send_file(
      out_buf,
      as_attachment=True,
      download_name=fname_out,
      mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  )


@app.route("/api/chat/sessions", methods=["GET", "POST", "DELETE"])
def chat_sessions_endpoint():
  if request.method == "GET":
    user_id, auth_err = _resolve_authorized_user_id(request.args.get("user_id", ""))
    if auth_err:
      return auth_err
    return jsonify({"status": "ok", "sessions": get_chat_sessions(user_id)})
  data = request.get_json(silent=True) or {}
  raw_uid = data.get("user_id") if data.get("user_id") is not None else request.args.get("user_id", "")
  user_id, auth_err = _resolve_authorized_user_id(raw_uid)
  if auth_err:
    return auth_err
  if request.method == "POST":
    return jsonify(upsert_chat_session(user_id, data.get("session") or {}))
  session_id = data.get("session_id") or request.args.get("session_id", "")
  return jsonify(delete_chat_session(user_id, session_id))


@app.route("/api/auth/register", methods=["POST"])
def auth_register_endpoint():
  data = request.get_json(silent=True) or {}
  auth_info = _resolve_request_auth()
  body_admin_tok = str(data.get("admin_token") or "").strip()
  is_admin = bool(
      (auth_info and str(auth_info.get("role") or "").strip().lower() == "admin")
      or (body_admin_tok and admin_verify(body_admin_tok))
  )
  invite_code = str(
      data.get("invite_code") or data.get("teacher_invite_code") or ""
  ).strip()
  res = register_student(
      name=data.get("name", ""),
      identifier=data.get("identifier") or data.get("email") or data.get("username", ""),
      password=data.get("password", ""),
      grade=data.get("grade", ""),
      role=data.get("role", "student"),
      invite_code=invite_code,
      allow_privileged_role=is_admin,
  )
  code = int(res.get("code") or (200 if res.get("status") == "ok" else 400))
  return jsonify(res), code


@app.route("/api/auth/login", methods=["POST"])
def auth_login_endpoint():
  data = request.get_json(silent=True) or {}
  identifier = data.get("identifier") or data.get("email") or data.get("username", "")
  password = data.get("password", "")
  expected_role = data.get("expected_role") or data.get("selected_role") or data.get("role", "")

  # Cho phép đăng nhập tài khoản Admin từ bất kỳ cổng nào (Học sinh / Giáo viên)
  adm_res = admin_login(username=identifier, password=password)
  if adm_res.get("status") == "ok":
    tok = adm_res.get("token", "")
    return jsonify({
        "status": "ok",
        "role": "admin",
        "admin_token": tok,
        "token": tok,
        "user": {
            "username": adm_res.get("username", identifier),
            "role": "admin",
            "name": "Quản trị viên",
        },
    }), 200

  res = login_student(
      identifier=identifier,
      password=password,
      expected_role=expected_role,
  )
  code = 200 if res.get("status") == "ok" else int(res.get("code") or 401)
  return jsonify(res), code


@app.route("/api/auth/guest", methods=["POST"])
def auth_guest_endpoint():
  return jsonify(guest_login())


@app.route("/api/auth/me", methods=["GET"])
def auth_me_endpoint():
  auth_hdr = request.headers.get("Authorization", "")
  token = (
      auth_hdr.replace("Bearer ", "").strip()
      if auth_hdr.startswith("Bearer ")
      else (request.headers.get("X-Auth-Token", "").strip() or request.args.get("token", ""))
  )
  info = auth_verify_session(token)
  if not info:
    return jsonify({"status": "invalid", "authenticated": False, "message": "Chưa đăng nhập."}), 401
  return jsonify(info), 200


@app.route("/api/auth/logout", methods=["POST"])
def auth_logout_endpoint():
  data = request.get_json(silent=True) or {}
  auth_hdr = request.headers.get("Authorization", "")
  bearer = auth_hdr.replace("Bearer ", "").strip() if auth_hdr.startswith("Bearer ") else ""
  return jsonify(
      auth_logout_all(
          auth_token=data.get("token") or data.get("auth_token") or bearer,
          admin_token=data.get("admin_token", ""),
          teacher_token=data.get("teacher_token", ""),
      )
  )


@app.route("/api/auth/forgot-password", methods=["POST"])
def auth_forgot_endpoint():
  data = request.get_json(silent=True) or {}
  res = request_password_reset_otp(
      identifier=data.get("identifier") or data.get("email") or data.get("username", ""),
  )
  code = int(res.get("code") or (200 if res.get("status") == "ok" else 400))
  return jsonify(res), code


@app.route("/api/auth/reset-password", methods=["POST"])
def auth_reset_endpoint():
  data = request.get_json(silent=True) or {}
  res = reset_student_password(
      identifier=data.get("identifier") or data.get("email") or data.get("username", ""),
      otp=data.get("otp") or data.get("code", ""),
      new_password=data.get("new_password", ""),
  )
  code = int(res.get("code") or (200 if res.get("status") == "ok" else 400))
  return jsonify(res), code


@app.route("/api/auth/grade", methods=["POST"])
def auth_grade_endpoint():
  info = _resolve_request_auth()
  if not info:
    return jsonify({"status": "error", "message": "Vui lòng đăng nhập để cập nhật khối lớp."}), 401
  data = request.get_json(silent=True) or {}
  auth_user = info.get("user") or {}
  auth_uname = str(auth_user.get("username") or "").strip().lower()
  auth_role = str(info.get("role") or "").strip().lower()
  req_ident = str(
      data.get("identifier") or data.get("email") or data.get("username") or auth_uname
  ).strip().lower()
  if req_ident and auth_uname and req_ident != auth_uname and auth_role != "admin":
    return jsonify({"status": "error", "message": "Không có quyền cập nhật tài khoản khác."}), 403
  return jsonify(
      update_student_grade(
          identifier=req_ident or auth_uname,
          grade=data.get("grade", ""),
      )
  )


@app.route("/api/auth/google", methods=["POST"])
def auth_google_endpoint():
  google_client_id = os.getenv("GOOGLE_OAUTH_CLIENT_ID", "").strip()
  data = request.get_json(silent=True) or {}
  id_tok = str(data.get("credential") or data.get("id_token") or "").strip()
  if not google_client_id or not id_tok:
    return jsonify({
        "status": "error",
        "message": "Đăng nhập Google chưa được kích hoạt xác thực JWT phía máy chủ.",
    }), 403
  try:
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token as google_id_token

    idinfo = google_id_token.verify_oauth2_token(
        id_tok, google_requests.Request(), google_client_id
    )
    if not idinfo.get("email_verified"):
      return jsonify({"status": "error", "message": "Email Google chưa được xác minh."}), 403
    return jsonify(
        upsert_google_student(
            name=str(idinfo.get("name") or data.get("name") or ""),
            email=str(idinfo.get("email") or ""),
        )
    )
  except Exception:
    return jsonify({"status": "error", "message": "Token Google không hợp lệ hoặc chưa được cấu hình."}), 401


@app.route("/api/admin/login", methods=["POST"])
def admin_login_endpoint():
  data = request.get_json(silent=True) or {}
  res = admin_login(
      username=data.get("username", ""),
      password=data.get("password", ""),
  )
  code = 200 if res.get("status") == "ok" else 401
  return jsonify(res), code


@app.route("/api/admin/verify", methods=["GET"])
def admin_verify_endpoint():
  auth_hdr = request.headers.get("Authorization", "")
  token = (
      auth_hdr.replace("Bearer ", "").strip()
      if auth_hdr.startswith("Bearer ")
      else request.args.get("token", "")
  )
  valid = admin_verify(token)
  return jsonify({"status": "ok" if valid else "invalid", "valid": valid}), (
      200 if valid else 401
  )


@app.route("/api/admin/logout", methods=["POST"])
def admin_logout_endpoint():
  data = request.get_json(silent=True) or {}
  auth_hdr = request.headers.get("Authorization", "")
  token = (
      data.get("admin_token")
      or (auth_hdr.replace("Bearer ", "").strip() if auth_hdr.startswith("Bearer ") else "")
  )
  return jsonify(admin_logout(token))


@app.route("/api/admin/stats", methods=["GET"])
@require_admin
def admin_stats_endpoint():
  try:
    return jsonify(get_admin_stats())
  except Exception as e:
    return jsonify({"status": "error", "message": str(e)}), 500


@app.route("/api/admin/sync-dataset", methods=["POST"])
@require_admin
def admin_sync_dataset_endpoint():
  try:
    if request.files and "file" in request.files:
      f = request.files["file"]
      file_bytes = f.read()
      filename = f.filename or "upload.csv"
      sheet_url = request.form.get("sheet_url", "")
      dry_run = str(request.form.get("dry_run", "true")).lower() in ("1", "true", "yes")
      api_key = request.form.get("api_key", "")
    else:
      data = request.get_json(silent=True) or {}
      file_bytes = None
      filename = ""
      sheet_url = data.get("sheet_url", "")
      dry_run = bool(data.get("dry_run", True))
      api_key = data.get("api_key", "")

    res = sync_dataset(
        sheet_url=sheet_url,
        file_bytes=file_bytes,
        filename=filename,
        dry_run=dry_run,
        api_key=api_key,
    )
    res["converted_sheet_url"] = (
        normalize_google_sheet_url(sheet_url) if sheet_url else ""
    )
    return jsonify(res)
  except Exception as e:
    return jsonify({"status": "error", "message": str(e)}), 400


@app.route("/api/admin/export-user-data", methods=["GET"])
@require_admin
def admin_export_user_data_endpoint():
  try:
    xlsx_path = export_user_data_xlsx()
    return send_file(
        xlsx_path,
        as_attachment=True,
        download_name="phitutor_user_data.xlsx",
    )
  except Exception as e:
    return jsonify({"status": "error", "message": str(e)}), 500


@app.route("/api/admin/webhook", methods=["GET", "POST"])
@require_admin
def admin_webhook_endpoint():
  if request.method == "GET":
    return jsonify({"status": "ok", "webhook_url": get_webhook_url()})
  data = request.get_json(silent=True) or {}
  url = str(data.get("webhook_url", "")).strip()
  set_setting("GOOGLE_SHEET_WEBHOOK_URL", url)
  os.environ["GOOGLE_SHEET_WEBHOOK_URL"] = url
  return jsonify({"status": "ok", "webhook_url": url})


GENERATOR_MODEL_OPTIONS = list(_FALLBACK_MODELS)
_vector_sync_state = {"running": False, "message": "", "error": ""}
_vector_sync_lock = threading.Lock()


def _persist_env_value(name: str, value: str) -> None:
  """Ghi/ cập nhật một biến trong .env cục bộ (không bao giờ log giá trị)."""
  env_path = os.path.join(BASE_DIR, ".env")
  lines = []
  if os.path.exists(env_path):
    with open(env_path, "r", encoding="utf-8-sig") as f:
      lines = f.read().splitlines()
  found = False
  for i, ln in enumerate(lines):
    if ln.strip().startswith(name + "="):
      lines[i] = f"{name}={value}"
      found = True
      break
  if not found:
    lines.append(f"{name}={value}")
  with open(env_path, "w", encoding="utf-8") as f:
    f.write("\n".join(lines) + "\n")


def _mask_key(key: str) -> str:
  key = (key or "").strip()
  if not key:
    return ""
  return "••••" + key[-4:]


def _system_config_payload() -> dict:
  rt = get_rag_runtime_settings()
  gem_key = os.getenv("GEMINI_API_KEY", "").strip()
  has_or = bool(
      os.getenv("OPENROUTER_API_KEY", "").strip()
      or os.getenv("QWEN_API_KEY", "").strip()
  )
  gen = rt.get("generator_model", "")
  options = list(GENERATOR_MODEL_OPTIONS)
  if gen and gen not in options:
    options.insert(0, gen)
  return {
      "status": "ok",
      "has_gemini_key": bool(gem_key),
      "gemini_key_masked": _mask_key(gem_key),
      "generator_model": gen,
      "generator_options": options,
      "out_of_scope_threshold": rt["out_of_scope_threshold"],
      "top_k": rt["top_k"],
      "temperature": rt["temperature"],
      "has_openrouter_key": has_or,
      "judge_model": rt.get("judge_model", "") if has_or else "",
      "judge_mode": "openrouter" if has_or else "gemini",
  }


def _apply_admin_settings_post(data: dict) -> tuple[dict, int]:
  new_key = str(data.get("gemini_api_key", "")).strip().strip("\"'")
  if new_key:
    os.environ["GEMINI_API_KEY"] = new_key
    try:
      _persist_env_value("GEMINI_API_KEY", new_key)
    except Exception as e:
      return {"status": "error", "message": f"Không ghi được .env: {e}"}, 500
  set_rag_runtime_settings(
      out_of_scope_threshold=data.get("out_of_scope_threshold"),
      top_k=data.get("top_k"),
      temperature=data.get("temperature"),
      generator_model=str(data.get("generator_model", "")).strip(),
  )
  return _system_config_payload(), 200


@app.route("/api/admin/settings", methods=["GET", "POST"])
@app.route("/api/admin/system-config", methods=["GET", "POST"])
@require_admin
def admin_settings_endpoint():
  if request.method == "POST":
    payload, code = _apply_admin_settings_post(request.get_json(silent=True) or {})
    return jsonify(payload), code
  return jsonify(_system_config_payload())


@app.route("/api/admin/users", methods=["GET", "POST"])
@require_admin
def admin_users_endpoint():
  if request.method == "POST":
    data = request.get_json(silent=True) or {}
    res = admin_create_user(
        username=data.get("username", ""),
        name=data.get("name", ""),
        email=data.get("email", ""),
        password=data.get("password", "1234"),
        role=data.get("role", "teacher"),
        grade=data.get("grade", ""),
    )
    return jsonify(res), int(res.get("code", 200 if res.get("status") == "ok" else 400))
  return jsonify(
      admin_list_users(
          q=request.args.get("q", ""),
          role=request.args.get("role", ""),
      )
  )


@app.route("/api/admin/users/<int:user_id>", methods=["PATCH", "DELETE"])
@require_admin
def admin_user_detail_endpoint(user_id: int):
  if request.method == "DELETE":
    res = admin_delete_user(user_id)
    return jsonify(res), int(res.get("code", 200 if res.get("status") == "ok" else 404))
  data = request.get_json(silent=True) or {}
  res = admin_update_user(
      user_id=user_id,
      action=data.get("action", ""),
      role=data.get("role", ""),
      password=data.get("password", ""),
  )
  return jsonify(res), int(res.get("code", 200 if res.get("status") == "ok" else 400))


@app.route("/api/admin/check-key", methods=["POST"])
@require_admin
def admin_check_key_endpoint():
  data = request.get_json(silent=True) or {}
  key = str(data.get("gemini_api_key", "")).strip() or os.getenv(
      "GEMINI_API_KEY", ""
  ).strip()
  if not key:
    return jsonify({"status": "error", "ok": False, "message": "Chưa có GEMINI_API_KEY."})
  try:
    from google import genai

    client = genai.Client(api_key=key)
    client.models.get(model="gemini-embedding-001")
    return jsonify({"status": "ok", "ok": True, "message": "Key hợp lệ và kết nối được tới Gemini."})
  except Exception as e:
    msg = str(e)
    for tok in (key,):
      msg = msg.replace(tok, "***")
    return jsonify({"status": "error", "ok": False, "message": f"Không xác thực được key: {msg[:160]}"})


def _run_vector_sync():
  try:
    from build_db import build_vector_database

    build_vector_database(sync_gemini_only=True, force=False)
    col = _chroma_client.get_collection(GEMINI_COLLECTION_NAME)
    n = col.count()
    with _vector_sync_lock:
      _vector_sync_state.update(
          running=False,
          error="",
          message=f"Đã đồng bộ đủ vector qua build_db: {n}",
      )
  except Exception as e:
    with _vector_sync_lock:
      _vector_sync_state.update(running=False, error=str(e)[:200], message="")


@app.route("/api/admin/sync-vectors", methods=["GET", "POST"])
@require_admin
def admin_sync_vectors_endpoint():
  if request.method == "POST":
    with _vector_sync_lock:
      if not _vector_sync_state["running"]:
        _vector_sync_state.update(
            running=True, error="", message="Đang nạp các vector còn thiếu..."
        )
        threading.Thread(target=_run_vector_sync, daemon=True).start()
  with _vector_sync_lock:
    state = dict(_vector_sync_state)
  gem = leg = 0
  try:
    gem = _chroma_client.get_collection(GEMINI_COLLECTION_NAME).count()
  except Exception:
    pass
  try:
    leg = _chroma_client.get_collection(LEGACY_COLLECTION_NAME).count()
  except Exception:
    pass
  return jsonify({"status": "ok", **state, "gemini_count": gem, "legacy_count": leg})


@app.route("/api/admin/chat-logs", methods=["GET", "DELETE"])
@require_admin
def admin_chat_logs_endpoint():
  if request.method == "DELETE":
    return jsonify({"status": "ok", "deleted": clear_chat_logs()})
  return jsonify(
      list_chat_logs(
          q=request.args.get("q", ""),
          page=_safe_int(request.args.get("page"), 1, min_val=1),
          page_size=_safe_int(request.args.get("page_size"), 20, min_val=1, max_val=100),
      )
  )


@app.route("/api/admin/chat-logs/export", methods=["GET"])
@require_admin
def admin_chat_logs_export_endpoint():
  csv_text = export_chat_logs_csv(q=request.args.get("q", ""))
  return Response(
      csv_text,
      mimetype="text/csv",
      headers={"Content-Disposition": "attachment; filename=nhat_ky_hoi_dap.csv"},
  )


@app.route("/api/admin/models", methods=["GET", "POST"])
@require_admin
def admin_models_endpoint():
  if request.method == "POST":
    data = request.get_json(silent=True) or {}
    cfg = set_ai_model_config(
        embedding_model=data.get("embedding_model", ""),
        generator_model=data.get("generator_model", ""),
        judge_model=data.get("judge_model", ""),
    )
    return jsonify({"status": "ok", "config": cfg})

  cfg = get_ai_model_config()
  return jsonify({
      "status": "ok",
      "config": cfg,
      "catalog": [
          {
              "role": "Mô hình Nhúng (Embedding)",
              "key": "embedding_model",
              "current": cfg["embedding_model"],
              "options": ["gemini-embedding-001"],
              "rpm": "100 RPM",
              "tpm": "30,000 TPM",
              "rpd": "1,000 RPD",
              "context_speed": "768 chiều · ~120ms",
              "cost_note": "Miễn phí (Google AI Studio)",
              "quota_note": "Tìm kiếm ngữ nghĩa ChromaDB; dự phòng cục bộ khi mất mạng.",
          },
          {
              "role": "Mô hình Trả lời (LLM)",
              "key": "generator_model",
              "current": cfg["generator_model"],
              "options": list(_FALLBACK_MODELS),
              "rpm": "15–30 RPM",
              "tpm": "250K–1M TPM",
              "rpd": "500–1,500 RPD",
              "context_speed": "1M context · ~0.9–1.8s",
              "cost_note": "Miễn phí (Google AI Studio)",
              "quota_note": "Tự fallback đa mô hình và tra cứu Offline SGK khi mất mạng.",
          },
          {
              "role": "Mô hình Kiểm định (AI Judge)",
              "key": "judge_model",
              "current": cfg["judge_model"],
              "options": list(JUDGE_FALLBACK_MODELS),
              "rpm": "20 RPM",
              "tpm": "200,000 TPM",
              "rpd": "50–1,000 RPD",
              "context_speed": "128K context · ~1.5–3s",
              "cost_note": "OpenRouter / Gemini dự phòng",
              "quota_note": "Chấm độc lập 3 tiêu chí (Bám sát SGK, Đúng yêu cầu, Khớp ảnh).",
          },
      ],
      "hourly_stability_utc7": [
          {
              "window": "00:00 – 07:00 (UTC+7)",
              "risk": "Rất ổn định",
              "risk_level": "ok",
              "models_status": "Tải hệ thống thấp, độ trễ nhỏ nhất",
              "recommendation": "Phù hợp đồng bộ ChromaDB và chạy Benchmark toàn phần.",
          },
          {
              "window": "07:00 – 12:00 (UTC+7)",
              "risk": "Ổn định",
              "risk_level": "ok",
              "models_status": "Hoạt động ổn định trong giờ học",
              "recommendation": "Phù hợp cho giảng dạy và luyện tập trên lớp.",
          },
          {
              "window": "12:00 – 18:00 (UTC+7)",
              "risk": "Ổn định trung bình",
              "risk_level": "ok",
              "models_status": "Gemini ổn định, OpenRouter đôi lúc chậm nhẹ",
              "recommendation": "Bật sẵn dự phòng kiểm định chéo qua Gemini.",
          },
          {
              "window": "19:30 – 22:30 (UTC+7)",
              "risk": "Cao điểm (Dễ quá tải 503)",
              "risk_level": "warn",
              "models_status": "Lượng truy cập cao, dễ gặp lỗi HTTP 503",
              "recommendation": "Tự động thử lại hoặc chuyển tra cứu Offline SGK.",
          },
          {
              "window": "22:30 – 24:00 (UTC+7)",
              "risk": "Ổn định trở lại",
              "risk_level": "ok",
              "models_status": "Lưu lượng giảm nhanh, độ trễ thấp",
              "recommendation": "Thích hợp xuất báo cáo và sao lưu dữ liệu.",
          },
      ],
  })


@app.route("/api/teacher/login", methods=["POST"])
def teacher_login_endpoint():
  data = request.get_json(silent=True) or {}
  res = teacher_login(
      username=data.get("username", ""),
      password=data.get("password", ""),
  )
  code = 200 if res.get("status") == "ok" else 401
  return jsonify(res), code


@app.route("/api/teacher/verify", methods=["GET"])
def teacher_verify_endpoint():
  auth_hdr = request.headers.get("Authorization", "")
  token = (
      auth_hdr.replace("Bearer ", "").strip()
      if auth_hdr.startswith("Bearer ")
      else request.args.get("token", "")
  )
  info = teacher_verify(token)
  return jsonify({"status": "ok" if info else "invalid", "valid": bool(info), "user": info}), (
      200 if info else 401
  )


@app.route("/api/teacher/logout", methods=["POST"])
def teacher_logout_endpoint():
  data = request.get_json(silent=True) or {}
  auth_hdr = request.headers.get("Authorization", "")
  token = (
      auth_hdr.replace("Bearer ", "").strip()
      if auth_hdr.startswith("Bearer ")
      else data.get("teacher_token", "")
  )
  return jsonify(teacher_logout(token))


@app.route("/api/teacher/exams/generate", methods=["POST"])
@require_teacher_or_admin
def teacher_exams_generate_endpoint():
  data = request.get_json(silent=True) or {}
  return jsonify(generate_teacher_exams(data))


@app.route("/api/teacher/exams/publish", methods=["POST"])
@require_teacher_or_admin
def teacher_exams_publish_endpoint():
  data = request.get_json(silent=True) or {}
  auth_info = getattr(g, "auth_info", None) or {}
  auth_role = str(auth_info.get("role") or "").strip().lower()
  auth_uname = str((auth_info.get("user") or {}).get("username") or "").strip().lower()
  owner = (
      str(data.get("created_by") or "").strip().lower() or auth_uname
      if auth_role == "admin"
      else (auth_uname or "giaovien")
  )
  res = publish_teacher_exam(
      title=data.get("title", "Đề kiểm tra Vật lý"),
      created_by=owner,
      duration_minutes=_safe_int(data.get("duration_minutes"), 45, 5, 180),
      papers=data.get("papers") or [],
      config=data.get("config") or {},
      webhook_url=data.get("webhook_url", ""),
  )
  code = 200 if res.get("status") == "ok" else 400
  return jsonify(res), code


@app.route("/api/exams/public", methods=["GET"])
def public_exams_list_endpoint():
  init_sqlite()
  with _get_conn() as conn:
    rows = conn.execute(
        """
        SELECT exam_code_id, title, duration_minutes, config_json, papers_json, created_at
        FROM teacher_exams
        ORDER BY created_at DESC LIMIT 30
        """
    ).fetchall()
  exams = []
  for r in rows:
    try:
      papers = json.loads(r["papers_json"] or "[]")
    except Exception:
      papers = []
    try:
      cfg = json.loads(r["config_json"] or "{}")
    except Exception:
      cfg = {}
    q_lops = sorted(
        {
            str(q.get("lop", "")).strip()
            for p in papers
            for q in (p.get("questions") or [])
            if str(q.get("lop", "")).strip()
        },
        key=lambda x: int(x) if x.isdigit() else 99,
    )
    cfg_lop = str(cfg.get("lop", "")).strip()
    eff_lop = cfg_lop if cfg_lop.isdigit() else (q_lops[0] if len(q_lops) == 1 else "")
    exams.append({
        "exam_code_id": r["exam_code_id"],
        "title": r["title"],
        "lop": eff_lop,
        "lops": q_lops,
        "duration_minutes": int(r["duration_minutes"] or 45),
        "question_count": len((papers or [{}])[0].get("questions", [])) if papers else 0,
        "created_at": r["created_at"],
    })
  return jsonify({"status": "ok", "exams": exams})


@app.route("/api/teacher/exams", methods=["GET", "POST"])
@require_teacher_or_admin
def teacher_exams_list_endpoint():
  auth_info = getattr(g, "auth_info", None) or {}
  auth_role = str(auth_info.get("role") or "").strip().lower()
  auth_uname = str((auth_info.get("user") or {}).get("username") or "").strip().lower()
  is_admin = auth_role == "admin"
  if request.method == "POST":
    data = request.get_json(silent=True) or {}
    papers = data.get("papers") or []
    gen_meta = None
    if not papers:
      gen_res = generate_teacher_exams(data)
      if gen_res.get("status") != "ok":
        return jsonify(gen_res), 400
      papers = gen_res.get("papers") or []
      gen_meta = gen_res
    owner = (
        str(data.get("created_by") or "").strip().lower() or auth_uname
        if is_admin
        else (auth_uname or "giaovien")
    )
    res = publish_teacher_exam(
        title=data.get("title") or (gen_meta or {}).get("title") or "Đề kiểm tra Vật lý",
        created_by=owner,
        duration_minutes=_safe_int(
            data.get("duration_minutes") or (gen_meta or {}).get("duration_minutes"),
            45,
            5,
            180,
        ),
        papers=papers,
        config=data.get("config") or data,
        webhook_url=data.get("webhook_url", ""),
    )
    if gen_meta:
      res["papers"] = papers
      res["matrix_summary"] = gen_meta.get("matrix_summary")
    code = 200 if res.get("status") == "ok" else 400
    return jsonify(res), code
  return jsonify(
      list_teacher_exams_and_submissions(
          exam_code_id=request.args.get("exam_code_id", ""),
          created_by=auth_uname,
          is_admin=is_admin,
      )
  )


@app.route("/api/teacher/exams/<exam_code_id>/release-scores", methods=["POST"])
@require_teacher_or_admin
def teacher_release_scores_endpoint(exam_code_id):
  auth_info = getattr(g, "auth_info", None) or {}
  auth_role = str(auth_info.get("role") or "").strip().lower()
  auth_uname = str((auth_info.get("user") or {}).get("username") or "").strip().lower()
  res = release_exam_scores(
      exam_code_id,
      actor_username=auth_uname,
      is_admin=(auth_role == "admin"),
  )
  return jsonify(res), int(res.get("code", 200 if res.get("status") == "ok" else 404))


@app.route("/api/teacher/exams/export-xlsx", methods=["GET"])
@app.route("/api/teacher/exams/<exam_code_id>/export-xlsx", methods=["GET"])
@require_teacher_or_admin
def teacher_export_scores_xlsx_endpoint(exam_code_id=""):
  try:
    auth_info = getattr(g, "auth_info", None) or {}
    auth_role = str(auth_info.get("role") or "").strip().lower()
    auth_uname = str((auth_info.get("user") or {}).get("username") or "").strip().lower()
    code = exam_code_id or request.args.get("exam_code_id", "")
    xlsx_path, fname = export_exam_scores_xlsx(
        exam_code_id=code,
        created_by=auth_uname,
        is_admin=(auth_role == "admin"),
    )
    return send_file(xlsx_path, as_attachment=True, download_name=fname)
  except Exception as e:
    return jsonify({"status": "error", "message": str(e)}), 500


@app.route("/api/teacher/export-word", methods=["POST"])
@require_teacher_or_admin
def teacher_export_word_endpoint():
  data = request.get_json(silent=True) or {}
  papers = data.get("papers") or []
  if not papers:
    return jsonify({"status": "error", "message": "Chưa có bộ đề để xuất Word."}), 400
  doc_bytes, fname = build_exam_word_doc_bytes(
      title=data.get("title", "Đề kiểm tra Vật lý"),
      duration_minutes=_safe_int(data.get("duration_minutes"), 45, 5, 180),
      papers=papers,
      include_answers=bool(data.get("include_answers", True)),
  )
  return Response(
      doc_bytes,
      mimetype="application/msword; charset=utf-8",
      headers={"Content-Disposition": f'attachment; filename="{fname}"'},
  )


@app.route("/api/exam/<exam_code_id>", methods=["GET"])
def student_exam_get_endpoint(exam_code_id):
  exam = get_published_exam(
      exam_code_id,
      attempt_token=request.args.get("attempt_token", ""),
  )
  if not exam:
    return jsonify({"status": "error", "message": f"Không tìm thấy đề thi '{exam_code_id}'."}), 404
  return jsonify(exam)


@app.route("/api/exam/<exam_code_id>/start", methods=["POST"])
def student_exam_start_endpoint(exam_code_id):
  data = request.get_json(silent=True) or {}
  res = start_published_exam_attempt(
      exam_code_id=exam_code_id,
      student_name=data.get("student_name", ""),
      student_class=data.get("student_class", ""),
      student_sbd=data.get("student_sbd", ""),
      variant_code=data.get("variant_code", ""),
  )
  return jsonify(res), int(res.get("code", 200 if res.get("status") == "ok" else 400))


@app.route("/api/exam/<exam_code_id>/submit", methods=["POST"])
def student_exam_submit_endpoint(exam_code_id):
  data = request.get_json(silent=True) or {}
  res = submit_published_exam(
      exam_code_id=exam_code_id,
      variant_code=data.get("variant_code", ""),
      student_name=data.get("student_name", ""),
      student_class=data.get("student_class", ""),
      answers=data.get("answers") or {},
      student_sbd=data.get("student_sbd", ""),
      attempt_token=data.get("attempt_token", ""),
  )
  code = int(res.get("code") or (200 if res.get("status") == "ok" else 400))
  return jsonify(res), code


@app.route("/api/exam/<exam_code_id>/result", methods=["GET"])
def student_exam_result_endpoint(exam_code_id):
  res = get_published_exam_attempt_result(
      exam_code_id=exam_code_id,
      attempt_token=request.args.get("attempt_token", ""),
  )
  return jsonify(res), int(res.get("code", 200 if res.get("status") == "ok" else 404))


if __name__ == "__main__":
  port = int(os.environ.get("PORT", 8000))
  flask_debug = str(os.environ.get("FLASK_DEBUG", "0")).strip().lower() in (
      "1",
      "true",
      "yes",
      "on",
  )
  use_reloader = flask_debug and (os.environ.get("PHITUTOR_NO_RELOADER", "0") != "1")
  lan_ip = get_lan_ip()
  print("\n========================================================")
  print(f"  Web tren may tinh : http://127.0.0.1:{port}")
  print(f"  Mo tren Android   : http://{lan_ip}:{port}")
  print("========================================================\n")
  app.run(host="0.0.0.0", port=port, debug=flask_debug, use_reloader=use_reloader)
