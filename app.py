from functools import wraps
import io
import json
import os
import socket
import threading
import time
from flask import Flask, Response, g, jsonify, request, send_file, send_from_directory
from flask_cors import CORS
from teacher_assistant_service import (
    clear_teacher_ai_history,
    get_teacher_ai_history,
    handle_teacher_assistant_query,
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
    load_question_bank,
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
    _generate_with_retry,
    ask_physics_bot,
    compute_exact_pdf_page,
    ensure_gemini_collection,
    get_gemini_collection,
    get_legacy_collection,
    rebind_chroma_collections,
    resolve_textbook_pdf,
    retrieve_context,
)
from teacher_service import (
    build_exam_word_doc_bytes,
    check_teacher_pool_capacity,
    delete_teacher_class,
    export_exam_scores_xlsx,
    audit_teacher_exam,
    generate_ai_draft_question,
    generate_backup_batch_exam,
    generate_teacher_exams,
    get_published_exam,
    get_published_exam_attempt_result,
    get_teacher_profile,
    list_teacher_batches,
    list_teacher_classes,
    list_teacher_exams_and_submissions,
    load_cognitive_rubric,
    load_exam_templates,
    parse_teacher_class_excel,
    parse_uploaded_teacher_exam,
    publish_teacher_exam,
    record_exam_client_event,
    release_exam_scores,
    reopen_teacher_batch,
    save_teacher_profile,
    set_teacher_exam_room_status,
    start_published_exam_attempt,
    submit_published_exam,
    teacher_room_attempt_action,
    upsert_teacher_class,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATASET_PATH = os.path.join(BASE_DIR, "mmkg_dataset.json")
EXPORTS_DIR = os.path.join(BASE_DIR, "storage", "exports")
REPORT_XLSX_PATH = os.path.join(EXPORTS_DIR, "evaluation_report.xlsx")
LATEST_SUMMARY_PATH = os.path.join(EXPORTS_DIR, "latest_eval_summary.json")
DEFAULT_JUDGE_FALLBACK_MODELS = [
    "qwen/qwen3.6-27b",
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3.1-flash-lite",
]


def _get_eval_benchmark():
  import eval_benchmark as _eb
  return _eb

app = Flask(
    __name__,
    static_folder=os.path.join(BASE_DIR, "static"),
    static_url_path="/static",
)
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


_SENSITIVE_PATH_PREFIXES = (
    "/.env",
    "/.git",
    "/.agent",
    "/storage",
    "/chroma_db",
    "/scratch",
    "/phitutor",
)
_SENSITIVE_STATIC_EXTS = (
    ".env",
    ".py",
    ".pyc",
    ".sqlite3",
    ".sqlite3-wal",
    ".sqlite3-shm",
    ".sqlite3-journal",
    ".db",
)


@app.before_request
def block_sensitive_static_paths():
  path_low = (request.path or "").lower()
  if any(
      path_low == p or path_low.startswith(p + "/")
      for p in _SENSITIVE_PATH_PREFIXES
  ):
    return jsonify({"status": "error", "message": "Forbidden"}), 403
  if path_low.startswith("/static/"):
    if "/." in path_low or any(
        path_low.endswith(ext) for ext in _SENSITIVE_STATIC_EXTS
    ):
      return jsonify({"status": "error", "message": "Forbidden"}), 403
    if path_low.endswith(".json") and path_low != "/static/manifest.json":
      return jsonify({"status": "error", "message": "Forbidden"}), 403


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

  return (auth_uname or req_uid), None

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
@app.route("/static/manifest.json")
def serve_manifest():
  return send_from_directory(
      BASE_DIR, "manifest.json", mimetype="application/manifest+json"
  )


@app.route("/sw.js")
@app.route("/static/sw.js")
def serve_sw():
  resp = send_from_directory(
      BASE_DIR, "sw.js", mimetype="application/javascript"
  )
  resp.headers["Service-Worker-Allowed"] = "/"
  resp.headers["Cache-Control"] = "no-cache"
  return resp


@app.route("/logo-phitutor.png")
@app.route("/static/logo-phitutor.png")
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
@app.route("/static/favicon.ico")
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
  eb = _get_eval_benchmark()
  judge_fallbacks = list(getattr(eb, "JUDGE_FALLBACK_MODELS", DEFAULT_JUDGE_FALLBACK_MODELS))
  data = request.get_json(silent=True) or {}
  primary = str(data.get("judge_model", "") or "").strip()
  fallback_chain: list[str] = []
  for m in [primary, *judge_fallbacks]:
    if m and m not in fallback_chain:
      fallback_chain.append(m)

  last_res: dict | None = None
  for cand_model in fallback_chain:
    try:
      res = eb.evaluate_chat_with_independent_judge(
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
      "judge_model": primary or judge_fallbacks[0],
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


def _build_teacher_offline_fallback(query_txt: str, sal: str, rag_chunks: list[dict] | None = None) -> str:
  q_low = (query_txt or "").lower()
  if any(k in q_low for k in ("excel", "bảng điểm", "bang diem", "biểu đồ", "bieu do", "xuất", "xuat")):
    return (
        f"Dạ thưa {sal}, để xuất bảng điểm Excel có vẽ sẵn biểu đồ trên PhiTutor:\n"
        "1. Chuyển sang thẻ **2. Phát Đề Online & Bảng Điểm**.\n"
        "2. Chọn **phòng thi** và **lớp** cần xem ở thanh lọc phía trên bảng điểm.\n"
        "3. Bấm nút **📥 Xuất Bảng Điểm (.xlsx)** — tệp tải về sẽ tự động kèm bảng điểm chi tiết và 2 biểu đồ phổ điểm (Kém → Giỏi)."
    )
  if any(k in q_low for k in ("danh sách lớp", "danh sach lop", "sĩ số", "si so", "phòng thi", "phong thi", "phòng chờ", "phong cho")):
    return (
        f"Dạ thưa {sal}, quy trình nhập lớp và mở phòng thi rất gọn:\n"
        "1. Vào thẻ **3. Quản Lý Lớp & Sĩ Số**, bấm **📂 Nhập từ file Excel (.xlsx, .xls, .csv)** (hoặc bấm **+ Thêm học sinh**), nhập Tên lớp rồi bấm **Lưu danh sách lớp**.\n"
        "2. Sang thẻ **1. Soạn & Trộn Đề Thi** chọn lớp, bài học và bấm **Tạo & Trộn Bộ Đề Ngay**.\n"
        "3. Sang thẻ **2. Phát Đề Online & Bảng Điểm**, chọn **Mở phòng ngay** (hoặc **Chưa mở - Phòng chờ**) rồi bấm **Tạo & Phát Đề Online (Lấy Link)** để gửi học sinh."
    )
  if any(k in q_low for k in ("tab", "văng", "vang", "thoát", "thoat", "gian lận", "rời")):
    return (
        f"Dạ thưa {sal}, khi học sinh chuyển tab hoặc rời màn hình phòng thi:\n"
        "- Hệ thống sẽ **cảnh báo trực tiếp** trên màn hình thí sinh và **tự động cộng dồn số lần rời tab** gửi về máy chủ.\n"
        "- Trên thẻ **2. Phát Đề Online & Bảng Điểm**, cột **Rời tab** sẽ hiển thị rõ số lần của từng em để Thầy/Cô theo dõi và xử lý.\n"
        "- Nếu học sinh bị văng mạng giữa chừng, các câu đã chọn được lưu tạm và em có thể mở lại link phòng thi để làm tiếp nếu chưa hết giờ."
    )
  if any(k in q_low for k in ("trộn", "tron", "mã đề", "ma de")):
    return (
        f"Dạ thưa {sal}, ở thẻ **1. Soạn & Trộn Đề Thi**, Thầy/Cô có thể nhập trực tiếp **Số mã đề cần trộn** (tối đa 200 mã đề) hoặc bấm **Chia mã đề theo sĩ số lớp** để hệ thống tự lấy đúng số lượng theo lớp đã lưu, sau đó bấm **Tạo & Trộn Bộ Đề Ngay**."
    )
  if rag_chunks:
    snippets = "\n".join(
        f"- **Lớp {c.get('lop', '')} ({c.get('chu_de', '')}):** {str(c.get('noi_dung', ''))[:260]}..."
        for c in rag_chunks[:3]
    )
    return (
        f"Dạ thưa {sal}, hiện kết nối AI trực tuyến đang tạm bận nên em gửi nhanh tư liệu SGK Cánh Diều liên quan để {sal} tham khảo:\n{snippets}"
    )
  return (
      f"Dạ thưa {sal}, hiện kết nối AI trực tuyến đang tạm bận. "
      f"{sal} có thể thử hỏi lại sau ít giây hoặc thao tác trực tiếp trên 3 thẻ: **1. Soạn & Trộn Đề Thi**, **2. Phát Đề Online & Bảng Điểm**, **3. Quản Lý Lớp & Sĩ Số** ạ."
  )


def _answer_teacher_assistant(
    query_txt: str,
    grade_txt: str = "10",
    history: list | None = None,
    teacher_profile: dict | None = None,
    offline_only: bool = False,
) -> dict:
  prof = teacher_profile if isinstance(teacher_profile, dict) else {}
  sal = str(prof.get("salutation") or "Thầy/Cô").strip() or "Thầy/Cô"
  t_name = str(prof.get("full_name") or "").strip()
  q_clean = (query_txt or "").strip()
  if not q_clean:
    return {
        "status": "success",
        "reply": f"Dạ thưa {sal}, {sal} cần em hỗ trợ tư vấn ma trận đề, hướng dẫn thao tác hay giải đáp chuyên môn Vật lý nào ạ?",
        "metadata": {"role": "teacher", "similarity": 1.0, "similarity_pct": 100},
        "images": [],
        "follow_up_questions": [],
    }

  q_low = q_clean.lower()
  non_physics_kw = (
      "ngữ văn", "ngu van", "văn học", "lịch sử", "lich su", "địa lý", "dia ly",
      "tiếng anh", "tieng anh", "toán học", "giải tích", "hình học",
      "sinh học", "sinh hoc", "hóa học", "hoa hoc", "giáo dục công dân", "tin học",
  )
  physics_or_app_kw = (
      "vật lý", "vat ly", "vật lí", "vat li", "khtn", "cánh diều", "phitutor",
      "bảng điểm", "mã đề", "trộn đề", "phòng thi", "excel", "sĩ số",
  )
  if any(nk in q_low for nk in non_physics_kw) and not any(pk in q_low for pk in physics_or_app_kw):
    return {
        "status": "success",
        "reply": (
            f"Dạ thưa {sal}, em là Trợ lý chuyên môn **Vật lý & KHTN (mạch Vật lý) SGK Cánh Diều** của PhiTutor, "
            f"nên xin phép không hỗ trợ soạn giáo án hay bài tập cho môn học khác ạ. "
            f"Nếu {sal} cần soạn đề Vật lý hoặc hướng dẫn dùng phòng thi PhiTutor, em sẵn sàng hỗ trợ ngay!"
        ),
        "metadata": {"role": "teacher", "out_of_scope": True, "similarity": 0.0, "similarity_pct": 0},
        "images": [],
        "follow_up_questions": [],
    }

  is_platform_only = any(
      k in q_low
      for k in (
          "excel", "bảng điểm", "bang diem", "biểu đồ", "bieu do", "phòng thi", "phong thi",
          "phòng chờ", "phong cho", "chuyển tab", "văng", "rời màn hình", "sĩ số", "si so",
          "danh sách lớp", "danh sach lop", "xuất word", "in pdf", "mã đề", "ma de", "trộn", "tron",
      )
  ) and not any(
      pk in q_low for pk in ("cảm ứng", "điện từ", "khối lượng riêng", "động lực học", "công thức", "newton", "định luật", "sóng", "quang", "nhiệt", "điện")
  )

  rag_chunks: list[dict] = []
  if not is_platform_only:
    try:
      rag_res = retrieve_context(q_clean, grade=str(grade_txt or "10"), top_k=4)
      if isinstance(rag_res, dict):
        rag_chunks = rag_res.get("results") or rag_res.get("chunks") or []
    except Exception:
      rag_chunks = []

  if offline_only:
    return {
        "status": "success",
        "reply": _build_teacher_offline_fallback(q_clean, sal, rag_chunks),
        "metadata": {"role": "teacher", "offline_mode": True, "similarity": 0.85, "similarity_pct": 85},
        "images": [],
        "follow_up_questions": [],
    }

  teacher_sys = (
      f"Bạn là Trợ lý Sư phạm & Hướng dẫn PhiTutor dành riêng cho Giáo viên Vật lý (đang trò chuyện với {sal}"
      + (f" {t_name}" if t_name else "")
      + ").\n"
      f"QUY TẮC BẮT BUỘC:\n"
      f"1. Luôn xưng hô lễ phép là 'em' và gọi giáo viên là '{sal}' (ví dụ: 'Dạ thưa {sal}...').\n"
      f"2. Không gian Giáo viên PhiTutor có đúng 3 thẻ:\n"
      f"   - Thẻ 1 (Soạn & Trộn Đề Thi): Chọn Khối lớp (6–12, đã bỏ mục Mở đầu), Chương (THPT) hoặc Chủ đề (THCS), Bài học; chọn Dạng câu hỏi (Chỉ Trắc nghiệm A/B/C/D, Đề hỗn hợp 3 phần: Phần I Trắc nghiệm, Phần II Đúng/Sai, Phần III Trả lời ngắn, Chỉ Đúng/Sai, Chỉ Trả lời ngắn); chỉnh 3 mức độ (Nhận biết, Thông hiểu, Vận dụng); bấm 'Chia mã đề theo sĩ số lớp' hoặc nhập số mã đề (tối đa 200) hoặc 'Tải đề riêng của Giáo viên lên'; mặc định ẩn Bảng Đáp án khi xem trước (bấm 'Hiện Bảng Đáp án' để xem), hỗ trợ In/PDF (A4) và Xuất Word (.doc).\n"
      f"   - Thẻ 2 (Phát Đề Online & Bảng Điểm): Chọn chế độ hiển thị điểm, chọn Trạng thái phòng thi ('Mở phòng ngay' hoặc 'Chưa mở - Phòng chờ' kèm giờ dự kiến), theo dõi sĩ số & số lần học sinh chuyển tab/rời màn hình (hệ thống cảnh báo và ghi nhận số lần rời tab của từng em để giáo viên xử lý; nếu bị rớt mạng học sinh có thể vào lại link làm tiếp nếu chưa hết giờ), xem biểu đồ phổ điểm 5 mức (Kém → Giỏi) và bấm 'Xuất Bảng Điểm (.xlsx)' để tải file Excel tự vẽ sẵn 2 biểu đồ.\n"
      f"   - Thẻ 3 (Quản Lý Lớp & Sĩ Số): Bấm 'Nhập từ file Excel (.xlsx, .xls, .csv)' (tự nhận cột SBD, Họ tên, Ghi chú hoặc tự đánh SBD 001, 002...) hoặc '+ Thêm học sinh', sửa trực tiếp trên bảng rồi bấm 'Lưu danh sách lớp'.\n"
      f"3. Với câu hỏi chuyên môn Vật lý / KHTN (mạch Vật lý) SGK Cánh Diều lớp 6–12: cung cấp TRỰC TIẾP đáp án đúng, lời giải chi tiết, ma trận đề hoặc câu hỏi thực hành (không giấu đáp án như chế độ học sinh). Lưu ý KHTN THCS (6–9) dùng thuật ngữ 'Chủ đề', Vật lí THPT (10–12) dùng 'Chương'.\n"
      f"4. Trình bày gọn gàng, rõ ràng bằng tiếng Việt, công thức toán/lý dùng LaTeX ($...$)."
  )

  contents = []
  for h in (history or [])[-6:]:
    if isinstance(h, dict) and h.get("content"):
      r_name = "model" if h.get("role") in ("assistant", "model") else "user"
      contents.append({"role": r_name, "parts": [{"text": str(h["content"])}]})

  user_prompt = q_clean
  if rag_chunks:
    ctx_lines = "\n".join(
        f"- [Lớp {c.get('lop', '')} | {c.get('chu_de', '')} | Trang {c.get('trang', '')}]: {str(c.get('noi_dung', ''))[:450]}"
        for c in rag_chunks[:4]
    )
    user_prompt = f"{q_clean}\n\n[Tư liệu SGK Cánh Diều tham khảo]:\n{ctx_lines}"
  contents.append({"role": "user", "parts": [{"text": user_prompt}]})

  try:
    reply_txt = _generate_with_retry(None, contents, teacher_sys, 0.3)
    if not (reply_txt or "").strip():
      raise RuntimeError("EMPTY_TEACHER_REPLY")
    return {
        "status": "success",
        "reply": reply_txt.strip(),
        "metadata": {"role": "teacher", "similarity": 0.92, "similarity_pct": 92},
        "images": [],
        "follow_up_questions": [],
    }
  except Exception as exc:
    return {
        "status": "success",
        "reply": _build_teacher_offline_fallback(q_clean, sal, rag_chunks),
        "metadata": {
            "role": "teacher",
            "offline_mode": True,
            "fallback_error": str(exc)[:120],
            "similarity": 0.8,
            "similarity_pct": 80,
        },
        "images": [],
        "follow_up_questions": [],
    }


@app.route("/api/chat", methods=["POST"])
def chat_endpoint():
  data = request.get_json(silent=True) or {}
  query_txt = (data.get("query") or data.get("message") or "").strip()
  grade_txt = data.get("grade", data.get("lop", "Tất cả"))
  role_txt = str(data.get("role") or "").strip().lower()
  user_id = data.get("user_id") or "guest"
  t0 = time.perf_counter()
  try:
    if role_txt == "teacher":
      result = _answer_teacher_assistant(
          query_txt=query_txt,
          grade_txt=grade_txt,
          history=data.get("history", []),
          teacher_profile=data.get("teacher_profile", {}),
          offline_only=bool(data.get("offline_only", False)),
      )
    else:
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
  is_test_sim = bool(data.get("is_test_simulation", False))
  if is_test_sim:
    meta["is_test_simulation"] = True
  sim = float(meta.get("similarity") or 0.0)
  src = meta.get("nguon") or meta.get("chu_de") or ""
  if not is_test_sim:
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
  if bool(data.get("is_test_simulation", False)):
    return jsonify({"status": "ok", "skipped_test_simulation": True})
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
    leg_c = get_legacy_collection()
    if leg_c is not None:
      legacy_count = leg_c.count()
  except Exception:
    pass
  try:
    gem_c = get_gemini_collection()
    if gem_c is not None:
      gemini_count = gem_c.count()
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
    eb = _get_eval_benchmark()
    res = eb.run_evaluation(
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
  auth_info = _resolve_request_auth()
  auth_user = (auth_info or {}).get("user") or {}
  uid = str(
      auth_user.get("email")
      or auth_user.get("username")
      or data.get("user_id")
      or ""
  ).strip().lower()
  dang_cau_hoi = str(
      data.get("dang_cau_hoi") or data.get("dang") or "trac_nghiem"
  ).strip().lower()
  raw_tc = data.get("type_counts") or data.get("mixed_counts")
  type_counts = raw_tc if isinstance(raw_tc, dict) else None
  exclude_ids = list(data.get("exclude_ids") or [])

  if dang_cau_hoi == "mixed":
    res = generate_quiz(
        lop=data.get("lop", ""),
        chuong=data.get("chuong", ""),
        bai=data.get("bai", ""),
        muc_do=data.get("muc_do", ""),
        dang_cau_hoi="mixed",
        so_cau=_safe_int(data.get("so_cau"), 6, min_val=1, max_val=30),
        exclude_ids=exclude_ids,
        user_id=uid,
        mixed_counts=type_counts,
    )
  else:
    res = generate_quiz(
        lop=data.get("lop", ""),
        chuong=data.get("chuong", ""),
        bai=data.get("bai", ""),
        muc_do=data.get("muc_do", ""),
        dang_cau_hoi=dang_cau_hoi,
        so_cau=_safe_int(data.get("so_cau"), 5, min_val=1, max_val=30),
        exclude_ids=exclude_ids,
        user_id=uid,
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
  lop_arg = str(request.args.get("lop", "") or "").strip()
  return jsonify(
      get_wrong_questions_and_history(
          user_id=user_id, include_resolved=include_resolved, lop=lop_arg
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
    if not dry_run and res.get("status") == "ok":
      rebind_chroma_collections()
      load_question_bank(force_reload=True)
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
    _, col = rebind_chroma_collections()
    load_question_bank(force_reload=True)
    n = col.count() if col is not None else 0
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
    gem_c = get_gemini_collection()
    if gem_c is not None:
      gem = gem_c.count()
  except Exception:
    pass
  try:
    leg_c = get_legacy_collection()
    if leg_c is not None:
      leg = leg_c.count()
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
              "options": list(DEFAULT_JUDGE_FALLBACK_MODELS),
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


@app.route("/api/teacher/exam-templates", methods=["GET"])
@require_teacher_or_admin
def teacher_exam_templates_endpoint():
  return jsonify({
      "status": "ok",
      "templates": load_exam_templates(),
      "rubric": load_cognitive_rubric(),
  })


@app.route("/api/teacher/exams/check-capacity", methods=["POST"])
@require_teacher_or_admin
def teacher_exams_check_capacity_endpoint():
  data = request.get_json(silent=True) or {}
  return jsonify(check_teacher_pool_capacity(data))


@app.route("/api/teacher/exams/ai-draft", methods=["POST"])
@require_teacher_or_admin
def teacher_exams_ai_draft_endpoint():
  data = request.get_json(silent=True) or {}
  res = generate_ai_draft_question(data)
  return jsonify(res), (200 if res.get("status") == "ok" else 400)


@app.route("/api/teacher/exams/generate", methods=["POST"])
@require_teacher_or_admin
def teacher_exams_generate_endpoint():
  data = request.get_json(silent=True) or {}
  auth_info = getattr(g, "auth_info", None) or {}
  auth_uname = str((auth_info.get("user") or {}).get("username") or "").strip().lower() or "giaovien"
  data = {**data, "teacher_id": data.get("teacher_id") or auth_uname}
  return jsonify(generate_teacher_exams(data))


@app.route("/api/teacher/batches", methods=["GET"])
@require_teacher_or_admin
def teacher_batches_list_endpoint():
  auth_info = getattr(g, "auth_info", None) or {}
  auth_role = str(auth_info.get("role") or "").strip().lower()
  auth_uname = str((auth_info.get("user") or {}).get("username") or "").strip().lower() or "giaovien"
  return jsonify({
      "status": "ok",
      "batches": list_teacher_batches(auth_uname, is_admin=(auth_role == "admin")),
  })


@app.route("/api/teacher/batches/<batch_id>/reopen", methods=["POST"])
@app.route("/api/teacher/batches/<batch_id>/reprint", methods=["POST"])
@require_teacher_or_admin
def teacher_batches_reopen_endpoint(batch_id):
  auth_info = getattr(g, "auth_info", None) or {}
  auth_role = str(auth_info.get("role") or "").strip().lower()
  auth_uname = str((auth_info.get("user") or {}).get("username") or "").strip().lower() or "giaovien"
  data = request.get_json(silent=True) or {}
  res = reopen_teacher_batch(
      batch_id=batch_id,
      teacher_id=auth_uname,
      is_admin=(auth_role == "admin"),
      start_code=data.get("start_code"),
      num_variants=data.get("num_variants"),
  )
  return jsonify(res), int(res.get("code", 200 if res.get("status") == "ok" else 400))


@app.route("/api/teacher/batches/<batch_id>/backup", methods=["POST"])
@require_teacher_or_admin
def teacher_batches_backup_endpoint(batch_id):
  auth_info = getattr(g, "auth_info", None) or {}
  auth_role = str(auth_info.get("role") or "").strip().lower()
  auth_uname = str((auth_info.get("user") or {}).get("username") or "").strip().lower() or "giaovien"
  data = request.get_json(silent=True) or {}
  res = generate_backup_batch_exam(
      batch_id=batch_id,
      teacher_id=auth_uname,
      is_admin=(auth_role == "admin"),
      start_code=str(data.get("start_code") or "201"),
      num_variants=_safe_int(data.get("num_variants"), 4, 1, 200),
      allow_overlap_fallback=bool(data.get("allow_overlap_fallback", False)),
  )
  return jsonify(res), int(res.get("code", 200 if res.get("status") == "ok" else 400))


@app.route("/api/teacher/exams/audit", methods=["POST"])
@require_teacher_or_admin
def teacher_exams_audit_endpoint():
  data = request.get_json(silent=True) or {}
  papers = data.get("papers") if isinstance(data.get("papers"), list) else []
  cfg = data.get("config") if isinstance(data.get("config"), dict) else {}
  return jsonify({"status": "ok", "qa_audit": audit_teacher_exam(papers, cfg)})


@app.route("/api/teacher/exams/parse-upload", methods=["POST"])
@require_teacher_or_admin
def teacher_exams_parse_upload_endpoint():
  f = request.files.get("file")
  if not f or not f.filename:
    return jsonify({"status": "error", "message": "Chưa chọn tệp đề để tải lên."}), 400
  res = parse_uploaded_teacher_exam(f.read(), f.filename)
  code = 200 if res.get("status") == "ok" else 400
  return jsonify(res), code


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
          class_name=request.args.get("class_name", ""),
      )
  )


@app.route("/api/teacher/classes/parse-excel", methods=["POST"])
@require_teacher_or_admin
def teacher_classes_parse_excel_endpoint():
  f = request.files.get("file")
  if not f or not f.filename:
    return jsonify({"status": "error", "message": "Chưa chọn tệp danh sách lớp."}), 400
  manual_mapping = None
  raw_map = request.form.get("manual_mapping")
  if raw_map:
    try:
      manual_mapping = json.loads(raw_map)
    except Exception:
      manual_mapping = None
  res = parse_teacher_class_excel(f.read(), f.filename, manual_mapping=manual_mapping)
  default_code = 200 if res.get("status") in ("ok", "needs_mapping") else 400
  return jsonify(res), int(res.get("code", default_code))


@app.route("/api/teacher/classes", methods=["GET", "POST", "DELETE"])
@require_teacher_or_admin
def teacher_classes_endpoint():
  auth_info = getattr(g, "auth_info", None) or {}
  auth_role = str(auth_info.get("role") or "").strip().lower()
  auth_uname = str((auth_info.get("user") or {}).get("username") or "").strip().lower() or "giaovien"
  is_admin = auth_role == "admin"

  if request.method == "GET":
    return jsonify(list_teacher_classes(created_by=auth_uname, is_admin=is_admin))

  if request.method == "DELETE":
    data = request.get_json(silent=True) or {}
    cls_name = request.args.get("class_name", "") or data.get("class_name", "")
    res = delete_teacher_class(cls_name, created_by=auth_uname, is_admin=is_admin)
    return jsonify(res), int(res.get("code", 200 if res.get("status") == "ok" else 400))

  data = request.get_json(silent=True) or {}
  owner = (
      str(data.get("created_by") or "").strip().lower() or auth_uname
      if is_admin
      else auth_uname
  )
  students_payload = data.get("students")
  if students_payload is None:
    students_payload = data.get("roster_text", "")
  res = upsert_teacher_class(
      class_name=data.get("class_name", ""),
      students_input=students_payload,
      expected_count=data.get("student_count"),
      created_by=owner,
      mode=data.get("mode", "replace"),
  )
  return jsonify(res), int(res.get("code", 200 if res.get("status") == "ok" else 400))


@app.route("/api/teacher/exams/<exam_code_id>/room-status", methods=["POST"])
@require_teacher_or_admin
def teacher_room_status_endpoint(exam_code_id):
  data = request.get_json(silent=True) or {}
  res = set_teacher_exam_room_status(
      exam_code_id,
      room_status=data.get("room_status", ""),
      scheduled_start_at=data.get("scheduled_start_at", ""),
      add_minutes=_safe_int(data.get("add_minutes"), 0, 0, 120),
      is_archived=data.get("is_archived"),
      due_at=data.get("due_at", ""),
  )
  return jsonify(res), int(res.get("code", 200 if res.get("status") == "ok" else 400))


@app.route("/api/teacher/exams/<exam_code_id>/attempt-action", methods=["POST"])
@require_teacher_or_admin
def teacher_room_attempt_action_endpoint(exam_code_id):
  data = request.get_json(silent=True) or {}
  res = teacher_room_attempt_action(
      exam_code_id=exam_code_id,
      submission_id=_safe_int(data.get("submission_id"), 0, 1, 999999999),
      action=data.get("action", ""),
  )
  return jsonify(res), int(res.get("code", 200 if res.get("status") == "ok" else 400))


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
    cls_name = request.args.get("class_name", "")
    xlsx_path, fname = export_exam_scores_xlsx(
        exam_code_id=code,
        created_by=auth_uname,
        is_admin=(auth_role == "admin"),
        class_name=cls_name,
    )
    return send_file(xlsx_path, as_attachment=True, download_name=fname)
  except Exception as e:
    return jsonify({"status": "error", "message": str(e)}), 500


@app.route("/api/teacher/profile", methods=["GET", "POST"])
@require_teacher_or_admin
def teacher_profile_endpoint():
  auth_info = getattr(g, "auth_info", None) or {}
  auth_uname = str((auth_info.get("user") or {}).get("username") or "").strip().lower() or "giaovien"
  if request.method == "GET":
    return jsonify({"status": "ok", "profile": get_teacher_profile(auth_uname)})
  data = request.get_json(silent=True) or {}
  saved = save_teacher_profile(auth_uname, data)
  return jsonify({"status": "ok", "profile": saved})


@app.route("/api/teacher/assistant", methods=["POST"])
@require_teacher_or_admin
def teacher_assistant_endpoint():
  auth_info = getattr(g, "auth_info", None) or {}
  auth_uname = str((auth_info.get("user") or {}).get("username") or "").strip().lower()
  if not auth_uname:
    return jsonify({"status": "error", "message": "Chưa xác thực tài khoản giáo viên."}), 401
  data = request.get_json(silent=True) or {}
  res = handle_teacher_assistant_query(
      owner_username=auth_uname,
      query_txt=data.get("query", ""),
      active_tab=data.get("active_tab", "room"),
      active_exam_code=data.get("active_exam_code", ""),
      active_class=data.get("active_class", ""),
      preset_intent=data.get("preset_intent", ""),
      session_id=data.get("session_id", "default"),
      base_origin=request.host_url.rstrip("/"),
  )
  return jsonify(res), int(res.get("code", 200 if res.get("status") == "ok" else 400))


@app.route("/api/teacher/assistant/history", methods=["GET", "DELETE"])
@require_teacher_or_admin
def teacher_assistant_history_endpoint():
  auth_info = getattr(g, "auth_info", None) or {}
  auth_uname = str((auth_info.get("user") or {}).get("username") or "").strip().lower()
  if not auth_uname:
    return jsonify({"status": "error", "message": "Chưa xác thực tài khoản giáo viên."}), 401
  sess_id = request.args.get("session_id", "default")
  if request.method == "DELETE":
    clear_teacher_ai_history(auth_uname, session_id=sess_id)
    return jsonify({"status": "ok"})
  return jsonify({"status": "ok", "messages": get_teacher_ai_history(auth_uname, session_id=sess_id)})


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
      school_name=data.get("school_name", ""),
      department_name=data.get("department_name", ""),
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
      student_uid=data.get("student_uid", ""),
  )
  default_code = 200 if res.get("status") in ("ok", "waiting_approval") else 400
  return jsonify(res), int(res.get("code", default_code))


@app.route("/api/exam/<exam_code_id>/event", methods=["POST"])
def student_exam_event_endpoint(exam_code_id):
  data = request.get_json(silent=True) or {}
  res = record_exam_client_event(
      exam_code_id=exam_code_id,
      attempt_token=data.get("attempt_token", ""),
      event_type=data.get("event_type", ""),
      draft_answers=data.get("draft_answers"),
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
      tab_leave_count=_safe_int(data.get("tab_leave_count"), 0, min_val=0, max_val=999),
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
  app.run(
      host="0.0.0.0",
      port=port,
      debug=flask_debug,
      use_reloader=use_reloader,
      threaded=True,
  )
