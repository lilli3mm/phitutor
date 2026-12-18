import base64
from datetime import datetime, timezone
import html
import io
import json
import os
import random
import re
import secrets
import threading
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
import openpyxl
from openpyxl.chart import BarChart, PieChart, Reference
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
import pandas as pd
import requests
from quiz_service import (
    _get_conn,
    _grade_single,
    get_webhook_url,
    init_sqlite,
    load_question_bank,
)
from rag_engine import BASE_DIR, _norm_text
from exam_shuffle_core import (
    build_exam_variant,
    estimate_exam_minutes,
    grade_dung_sai,
    grade_short_answer,
    normalize_level_key,
    stratified_sample_questions,
    verify_exam_contract,
)

EXPORTS_DIR = os.path.join(BASE_DIR, "storage", "exports")
CONFIG_DIR = os.path.join(BASE_DIR, "config")
EXAM_TEMPLATES_PATH = os.path.join(CONFIG_DIR, "exam_templates.json")
COGNITIVE_RUBRIC_PATH = os.path.join(CONFIG_DIR, "cognitive_rubric.json")


def load_exam_templates() -> list[dict]:
  try:
    with open(EXAM_TEMPLATES_PATH, "r", encoding="utf-8") as f:
      data = json.load(f)
      return list(data.get("templates") or [])
  except Exception:
    return []


def load_cognitive_rubric() -> dict:
  try:
    with open(COGNITIVE_RUBRIC_PATH, "r", encoding="utf-8") as f:
      return dict(json.load(f) or {})
  except Exception:
    return {}


def _ensure_batches_table():
  init_sqlite()
  with _get_conn() as conn:
    conn.execute("""
      CREATE TABLE IF NOT EXISTS teacher_exam_batches (
        batch_id TEXT PRIMARY KEY,
        teacher_id TEXT NOT NULL,
        title TEXT NOT NULL,
        seed TEXT NOT NULL,
        template_name TEXT DEFAULT '',
        config_json TEXT NOT NULL,
        question_ids_json TEXT NOT NULL,
        created_at TEXT NOT NULL
      )
    """)
    try:
      b_cols = {r[1] for r in conn.execute("PRAGMA table_info(teacher_exam_batches)").fetchall()}
      for col_name, col_def in (
          ("assignment_mode", "TEXT NOT NULL DEFAULT 'class_test'"),
          ("audience_mode", "TEXT NOT NULL DEFAULT 'classes'"),
          ("class_ids_json", "TEXT NOT NULL DEFAULT '[]'"),
          ("allowed_students_json", "TEXT NOT NULL DEFAULT '[]'"),
          ("open_at", "TEXT NOT NULL DEFAULT ''"),
          ("due_at", "TEXT NOT NULL DEFAULT ''"),
          ("allow_late", "INTEGER NOT NULL DEFAULT 1"),
          ("reveal_answers_after_due", "INTEGER NOT NULL DEFAULT 1"),
          ("anti_tab_enabled", "INTEGER NOT NULL DEFAULT 1"),
          ("require_approval", "INTEGER NOT NULL DEFAULT 0"),
      ):
        if col_name not in b_cols:
          conn.execute(f"ALTER TABLE teacher_exam_batches ADD COLUMN {col_name} {col_def}")
    except Exception:
      pass
    conn.commit()

_MATH_SPAN_RE = re.compile(r"(\$[^$]+\$)")
_SGK_LEAK_RE = re.compile(
    r"\s*\((?:[^)]*(?:Trang\s*\d+|hình minh họa\s*SGK|SGK\s*Cánh\s*Diều)[^)]*)\)",
    re.IGNORECASE,
)
_WRAPPED_DS_RE = re.compile(
    r"(?:Dựa vào kiến thức|hãy xác định tính\s*Đúng/Sai|liên quan đến nội dung)",
    re.IGNORECASE,
)
_TRUNCATED_WORD_RE = re.compile(
    r"\b(?:thời\s+gia|khoả|chuyể|phươn|vận\s+tố|gia\s+tố|độ\s+dịc|năng\s+lượ)\.$",
    re.IGNORECASE,
)


def _split_math_spans(text: str) -> list[tuple[bool, str]]:
  parts = _MATH_SPAN_RE.split(text or "")
  return [(bool(p.startswith("$") and p.endswith("$") and len(p) >= 2), p) for p in parts if p]


def sanitize_physics_text(text: str, is_option: bool = False) -> str:
  """Chuẩn hóa ký hiệu Vật lí, sửa lỗi LaTeX phổ biến và xóa lộ số trang SGK."""
  s = str(text or "").strip()
  if not s:
    return ""
  s = _SGK_LEAK_RE.sub("", s).strip()
  s = re.sub(r"\bVật\s+lý\b", "Vật lí", s)
  s = re.sub(r"\bvật\s+lý\b", "vật lí", s)

  # Sửa Frac{a}{b} -> \frac{a}{b}
  s = re.sub(r"(?<!\\)\b[Ff]rac\s*\{", r"\\frac{", s)

  # Xử lý từng đoạn ngoài $...$
  out_parts = []
  for is_math, part in _split_math_spans(s):
    if is_math:
      # Chuẩn hóa V_0 -> v_0 trong math nếu là công thức động học
      part = re.sub(r"\bV_0\b", "v_0", part)
      out_parts.append(part)
      continue
    p = part
    # Bọc \frac{...}{...} nếu đứng ngoài $...$
    p = re.sub(
        r"(\\frac\{[^{}]+\}\{[^{}]+\})",
        r"$\1$",
        p,
    )
    # V - v_0 = at hoặc v - v_0 = at
    p = re.sub(
        r"\b[Vv]\s*-\s*v_0\s*=\s*at\b",
        r"$v - v_0 = at$",
        p,
    )
    # Delta v, Delta t, Delta d, ...
    p = re.sub(
        r"\bDelta\s*([a-zA-Z])\b",
        r"$\\Delta \1$",
        p,
    )
    # v_0, V_0, x_0, t_0, v0, x0, at^2, gt^2
    p = re.sub(r"\b[Vv]_0\b", r"$v_0$", p)
    p = re.sub(r"\b([xvta])_0\b", r"$\1_0$", p)
    p = re.sub(r"\bv0\b", r"$v_0$", p)
    p = re.sub(r"\bx0\b", r"$x_0$", p)
    p = re.sub(r"\b([ag])t\^2\b", r"$\1t^2$", p)
    out_parts.append(p)

  s = "".join(out_parts)
  # Gộp $$ liền kề nếu có do bọc liên tiếp
  s = re.sub(r"\$\s+\$", " ", s)
  s = re.sub(r"\s{2,}", " ", s).strip()

  if is_option and s and s[-1] not in ".?!:…":
    if s[-1].isalnum() or s[-1] in "$)]}%\"'":
      s += "."
  return s


def has_broken_latex(text: str) -> tuple[bool, str]:
  """Kiểm tra cân bằng $, ngoặc {}, \\text{ thô ngoài $, Frac{, hoặc mất chữ cuối dòng."""
  s = str(text or "").strip()
  if not s:
    return False, ""
  unescaped_dollars = len(re.findall(r"(?<!\\)\$", s))
  if unescaped_dollars % 2 != 0:
    return True, "Lẻ dấu $"
  if re.search(r"(?<!\\)\b[Ff]rac\s*\{", s):
    return True, "Còn Frac{ chưa chuẩn hóa"
  for is_math, part in _split_math_spans(s):
    if not is_math and "\\text{" in part:
      return True, "Còn \\text{ thô ngoài cặp $"
  if s.count("{") != s.count("}"):
    return True, "Mất cân bằng ngoặc {}"
  if _TRUNCATED_WORD_RE.search(s):
    return True, "Nghi ngờ mất chữ cuối dòng"
  return False, ""


def is_wrapped_true_false_question(q: dict) -> bool:
  """Phát hiện câu Đúng/Sai bị bọc vỏ từ câu trắc nghiệm hoặc có ý quá ngắn rời rạc."""
  q_text = str(q.get("question") or "")
  if _WRAPPED_DS_RE.search(q_text):
    return True
  opts = q.get("options") if isinstance(q.get("options"), dict) else {}
  if len(opts) < 4:
    return True
  short_cnt = sum(1 for v in opts.values() if len(str(v or "").strip()) < 10)
  if short_cnt >= 3:
    return True
  return False


def _sanitize_question_dict(q: dict) -> tuple[dict, bool, str]:
  """Làm sạch toàn bộ trường văn bản của 1 câu hỏi; trả về (q_clean, is_valid, reason)."""
  q_clean = dict(q)
  q_clean["mon"] = sanitize_physics_text(q.get("mon", "Vật lí")) or "Vật lí"
  q_clean["question"] = sanitize_physics_text(q.get("question", ""))
  q_clean["explanation"] = sanitize_physics_text(q.get("explanation", ""))

  bad, reason = has_broken_latex(q_clean["question"])
  if bad:
    return q_clean, False, f"Câu hỏi: {reason}"

  opts = q.get("options")
  if isinstance(opts, dict):
    new_opts = {}
    for k, v in opts.items():
      v_clean = sanitize_physics_text(str(v or ""), is_option=True)
      bad_o, reason_o = has_broken_latex(v_clean)
      if bad_o:
        return q_clean, False, f"Ý {k}: {reason_o}"
      new_opts[k] = v_clean
    q_clean["options"] = new_opts
  return q_clean, True, ""


def _generate_true_false_via_gemini(
    lop: str,
    chuong: str = "",
    bai: str = "",
    muc_do: str = "Vận dụng",
) -> dict | None:
  """Sinh 1 câu Đúng/Sai chuẩn SGK Cánh Diều bằng Gemini khi kho thiếu câu thật."""
  api_key = os.environ.get("GEMINI_API_KEY", "").strip()
  if not api_key:
    return None
  try:
    from google import genai
    client = genai.Client(api_key=api_key)
    topic = bai or chuong or f"Vật lí lớp {lop} (SGK Cánh Diều)"
    prompt = (
        f"Hãy tạo 1 câu hỏi trắc nghiệm ĐÚNG/SAI môn Vật lí lớp {lop} (SGK Cánh Diều), "
        f"chủ đề: {topic}, mức độ trọng tâm: {muc_do}.\n"
        "Yêu cầu BẮT BUỘC:\n"
        "1. Đề bài là 1 tình huống thực tế hoặc thí nghiệm ngắn gọn, KHÔNG ghi tên bài hay số trang SGK.\n"
        "2. Có đúng 4 mệnh đề khẳng định độc lập: a) Nhận biết, b) Thông hiểu, c) Vận dụng, d) Vận dụng cao.\n"
        "3. Có cả ý Đúng (true) lẫn ý Sai (false), không dùng từ ngữ mơ hồ.\n"
        "4. Công thức Toán/Vật lí bọc chuẩn trong cặp $...$ (ví dụ $v_0$, $\\Delta v$, $\\frac{a}{b}$).\n"
        "Trả về DUY NHẤT JSON hợp lệ theo mẫu:\n"
        '{"question": "...", "options": {"a": "...", "b": "...", "c": "...", "d": "..."}, '
        '"correct_answer": {"a": true, "b": false, "c": true, "d": false}, '
        '"explanation": "a) ... b) ... c) ... d) ..."}'
    )
    resp = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
    )
    raw = (resp.text or "").strip()
    m = re.search(r"\{[\s\S]*\}", raw)
    if not m:
      return None
    data = json.loads(m.group(0))
    if not isinstance(data, dict) or not data.get("question"):
      return None
    q_obj = {
        "id": f"AI_DS_L{lop}_{secrets.token_hex(3).upper()}",
        "mon": "Vật lí",
        "bo_sach": "Cánh Diều",
        "lop": str(lop),
        "chuong": chuong or "Tổng hợp",
        "bai": bai or "Vận dụng",
        "trang": "",
        "muc_do": muc_do,
        "dang_cau_hoi": "dung_sai",
        "question": str(data.get("question") or ""),
        "options": data.get("options") or {},
        "correct_answer": data.get("correct_answer") or {},
        "explanation": str(data.get("explanation") or ""),
        "source": "AI Cánh Diều (Chuẩn hóa)",
        "images": [],
    }
    q_clean, ok, _ = _sanitize_question_dict(q_obj)
    if not ok or is_wrapped_true_false_question(q_clean):
      return None
    return q_clean
  except Exception:
    return None


def _filter_teacher_pool(
    lop: str = "",
    chuong: str = "",
    chuongs: list[str] | None = None,
    bai: str = "",
    bais: list[str] | None = None,
    only_with_images: bool = False,
    dang_cau_hoi: str = "trac_nghiem",
) -> list[dict]:
  bank = load_question_bank(only_physics=True)
  lop_c = str(lop or "").strip()
  chuong_norms = [
      _norm_text(c)
      for c in (chuongs or [])
      if str(c or "").strip() and _norm_text(c) not in ("all", "tat ca")
  ]
  if not chuong_norms:
    chuong_n = _norm_text(chuong)
    if chuong_n and chuong_n not in ("all", "tat ca"):
      chuong_norms = [chuong_n]
  dang_c = str(dang_cau_hoi or "trac_nghiem").strip().lower()
  bai_norms = [
      _norm_text(b)
      for b in (bais or [])
      if str(b or "").strip() and _norm_text(b) not in ("all", "tat ca")
  ]
  if not bai_norms:
    bai_n = _norm_text(bai)
    if bai_n and bai_n not in ("all", "tat ca"):
      bai_norms = [bai_n]

  pool = []
  for q in bank:
    q_ch_n = _norm_text(q.get("chuong", ""))
    q_bai_n = _norm_text(q.get("bai", ""))
    if "mo dau" in q_ch_n or "mo dau" in q_bai_n:
      continue
    if dang_c not in ("all", "tất cả", "tat_ca", "mixed"):
      if (q.get("dang_cau_hoi") or "trac_nghiem").lower() != dang_c:
        continue
    if (q.get("dang_cau_hoi") or "").lower() == "dung_sai" and is_wrapped_true_false_question(q):
      continue
    q_clean, ok_clean, _ = _sanitize_question_dict(q)
    if not ok_clean:
      continue
    if lop_c and lop_c.lower() not in ("all", "tất cả"):
      if str(q.get("lop", "")).strip() != lop_c:
        continue
    if chuong_norms:
      q_src_n = _norm_text(q.get("source", ""))
      if not any(cn in q_ch_n or cn in q_src_n for cn in chuong_norms):
        continue
    if bai_norms:
      q_src_n = _norm_text(q.get("source", ""))
      if not any(
          bn == q_bai_n or bn in q_bai_n or bn in q_src_n
          for bn in bai_norms
      ):
        continue
    if only_with_images and not q.get("images"):
      continue
    pool.append(q_clean)
  return pool


def _select_questions_by_matrix(
    pool: list[dict],
    so_cau: int,
    nb_pct: int,
    th_pct: int,
    vd_pct: int,
    nb_count: int | None = None,
    th_count: int | None = None,
    vd_count: int | None = None,
    exclude_ids: set[str] | list[str] | None = None,
    seed: int | str | None = None,
) -> tuple[list[dict], dict]:
  target = max(1, min(int(so_cau or 10), 40))
  if nb_count is not None or th_count is not None or vd_count is not None:
    raw_nb = max(0, int(nb_count or 0))
    raw_th = max(0, int(th_count or 0))
    raw_vd = max(0, int(vd_count or 0))
    raw_sum = raw_nb + raw_th + raw_vd
    if raw_sum > 0:
      nb_need = round(target * raw_nb / raw_sum)
      th_need = round(target * raw_th / raw_sum)
      vd_need = max(0, target - nb_need - th_need)
    else:
      nb_need, th_need, vd_need = target, 0, 0
  else:
    total_pct = max(1, nb_pct + th_pct + vd_pct)
    nb_need = round(target * nb_pct / total_pct)
    th_need = round(target * th_pct / total_pct)
    vd_need = max(0, target - nb_need - th_need)

  return stratified_sample_questions(
      pool=pool,
      target_count=target,
      nb_need=nb_need,
      th_need=th_need,
      vd_need=vd_need,
      exclude_ids=exclude_ids,
      seed=seed,
      avoid_clustering=True,
  )


def _parse_iso_dt_vn(dt_str: str) -> datetime | None:
  s = str(dt_str or "").strip()
  if not s:
    return None
  try:
    if len(s) == 16 and "T" in s:
      s += ":00+07:00"
    elif "Z" not in s and "+" not in s[10:]:
      s += "+07:00"
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)
  except Exception:
    return None


def _norm_level_key(val: str) -> str:
  raw = _norm_text(val or "")
  if "van dung" in raw or raw == "vd":
    return "van_dung"
  if "thong hieu" in raw or raw == "th":
    return "thong_hieu"
  return "nhan_biet"


def _select_questions_by_ranges(
    pool: list[dict],
    so_cau: int,
    question_ranges: list[dict],
    seed: str = "",
) -> tuple[list[dict], dict, str]:
  rng = random.Random(str(seed or "range"))
  by_level: dict[str, list[dict]] = {"nhan_biet": [], "thong_hieu": [], "van_dung": []}
  for q in pool:
    lv = _norm_level_key(str(q.get("muc_do") or q.get("level") or ""))
    by_level[lv].append(q)
  for lv in by_level:
    rng.shuffle(by_level[lv])

  slot_levels: list[str] = []
  for r in question_ranges or []:
    if not isinstance(r, dict):
      continue
    s_i = max(1, int(r.get("start") or r.get("from") or 1))
    e_i = max(s_i, int(r.get("end") or r.get("to") or s_i))
    lv = _norm_level_key(str(r.get("level") or "nhan_biet"))
    while len(slot_levels) < e_i:
      slot_levels.append("nhan_biet")
    for idx in range(s_i - 1, min(e_i, so_cau)):
      slot_levels[idx] = lv
  while len(slot_levels) < so_cau:
    slot_levels.append("nhan_biet")
  slot_levels = slot_levels[:so_cau]

  used_ids = set()
  chosen: list[dict] = []
  level_labels = {"nhan_biet": "Nhận biết", "thong_hieu": "Thông hiểu", "van_dung": "Vận dụng"}
  for idx, lv in enumerate(slot_levels, start=1):
    cand = None
    for q in by_level[lv]:
      qid = str(q.get("id") or q.get("question") or id(q))
      if qid not in used_ids:
        cand = q
        used_ids.add(qid)
        break
    if cand is None:
      need_cnt = sum(1 for x in slot_levels if x == lv)
      have_cnt = len(by_level[lv])
      return (
          [],
          {"pool_available": len(pool), "selected_count": 0},
          f"Kho câu hỏi chỉ có {have_cnt} câu mức {level_labels.get(lv, lv)} (cần {need_cnt} câu cho dải câu). Hãy chọn thêm chương/bài hoặc giảm số câu.",
      )
    q_copy = dict(cand)
    q_copy["_range_slot"] = idx
    q_copy["_range_level"] = lv
    chosen.append(q_copy)

  return chosen, {"pool_available": len(pool), "selected_count": len(chosen)}, ""


def _build_variant(
    base_questions: list[dict],
    variant_code: str,
    shuffle_questions: bool = True,
    shuffle_options: bool = True,
    sort_numeric_options: bool = False,
    lock_ds_order: bool = False,
    in_part_order: str = "random",
    seed: int | str | None = None,
) -> dict:
  return build_exam_variant(
      base_questions=base_questions,
      variant_code=variant_code,
      shuffle_questions=shuffle_questions,
      shuffle_options=shuffle_options,
      sort_numeric_options=sort_numeric_options,
      lock_ds_order=lock_ds_order,
      in_part_order=in_part_order,
      seed=seed,
  )


def audit_teacher_exam(papers: list[dict], config: dict | None = None) -> dict:
  """Cổng thẩm định đề thi tự động 5 tiêu chí cho Giáo viên."""
  cfg = config or {}
  papers = papers or []
  if not papers:
    return {
        "overall_status": "fail",
        "score": "0/5",
        "checks": [],
    }

  latex_issues = []
  sgk_leaks = []
  dup_issues = []
  format_issues = []
  answer_issues = []
  lessons_seen = set()

  for p in papers:
    v_code = p.get("variant_code", "?")
    qs = p.get("questions") or []
    ak = p.get("answer_key") or []
    seen_q_texts = set()

    if len(ak) != len(qs):
      answer_issues.append(f"Mã {v_code}: lệch số lượng đáp án ({len(ak)}/{len(qs)})")

    for q in qs:
      q_no = q.get("no", "?")
      q_txt = str(q.get("question") or "")
      fmt = (q.get("dang_cau_hoi") or "trac_nghiem").lower()
      lessons_seen.add(str(q.get("bai") or "").strip())

      # 1. Sạch ký hiệu & LaTeX
      bad_q, r_q = has_broken_latex(q_txt)
      if bad_q:
        latex_issues.append(f"Mã {v_code} Câu {q_no}: {r_q}")
      if re.search(r"\bDelta\s+[a-zA-Z]\b", q_txt):
        latex_issues.append(f"Mã {v_code} Câu {q_no}: còn Delta thô")

      # 2. Không lộ tên bài / số trang SGK
      if _SGK_LEAK_RE.search(q_txt) or re.search(r"\bTrang\s+\d+\b", q_txt, re.IGNORECASE):
        sgk_leaks.append(f"Mã {v_code} Câu {q_no}: lộ số trang/SGK")

      # 3. Trùng lặp
      norm_q = re.sub(r"\s+", " ", q_txt.lower()).strip()
      if norm_q in seen_q_texts:
        dup_issues.append(f"Mã {v_code} Câu {q_no}: trùng nội dung")
      seen_q_texts.add(norm_q)

      # 4. Đúng bản chất dạng câu hỏi
      opts = q.get("options") or {}
      if fmt == "dung_sai":
        if is_wrapped_true_false_question(q):
          format_issues.append(f"Mã {v_code} Câu {q_no}: câu Đúng/Sai bị bọc vỏ hoặc ý quá ngắn")
        for ok_k, ok_v in opts.items():
          bad_o, r_o = has_broken_latex(str(ok_v))
          if bad_o:
            latex_issues.append(f"Mã {v_code} Câu {q_no}{ok_k}: {r_o}")
          if re.search(r"\bDelta\s+[a-zA-Z]\b", str(ok_v)):
            latex_issues.append(f"Mã {v_code} Câu {q_no}{ok_k}: còn Delta thô")

      # 5. Đáp án & lời giải
      ans = q.get("correct_answer")
      if ans is None or ans == "" or (fmt == "dung_sai" and not isinstance(ans, dict)):
        answer_issues.append(f"Mã {v_code} Câu {q_no}: thiếu đáp án chuẩn")

  checks = [
      {
          "id": "latex_clean",
          "title": "1. Sạch ký hiệu Vật lí & LaTeX",
          "status": "pass" if not latex_issues else "fail",
          "detail": "Không phát hiện lỗi LaTeX, Delta thô hay Frac{." if not latex_issues else "; ".join(latex_issues[:4]),
      },
      {
          "id": "no_sgk_leak",
          "title": "2. Không lộ tên bài / số trang SGK",
          "status": "pass" if not sgk_leaks else "fail",
          "detail": "Thân câu hỏi sạch, không lộ nguồn SGK." if not sgk_leaks else "; ".join(sgk_leaks[:4]),
      },
      {
          "id": "no_dup_balanced",
          "title": "3. Không trùng lặp & phân bố bài học",
          "status": "pass" if not dup_issues else "warn",
          "detail": f"Không trùng câu hỏi (phủ {max(1, len(lessons_seen))} bài/chủ đề)." if not dup_issues else "; ".join(dup_issues[:4]),
      },
      {
          "id": "format_and_level",
          "title": "4. Đúng bản chất dạng câu hỏi & mức độ",
          "status": "pass" if not format_issues else "warn",
          "detail": "Các câu hỏi đúng cấu trúc chuẩn." if not format_issues else "; ".join(format_issues[:4]),
      },
      {
          "id": "answer_key_sync",
          "title": "5. Đủ Bảng đáp án & lời giải khớp mã đề",
          "status": "pass" if not answer_issues else "fail",
          "detail": f"Đủ đáp án khớp cho {len(papers)} mã đề." if not answer_issues else "; ".join(answer_issues[:4]),
      },
  ]
  passed = sum(1 for c in checks if c["status"] == "pass")
  return {
      "overall_status": "pass" if passed == 5 else ("warn" if all(c["status"] != "fail" for c in checks) else "fail"),
      "score": f"{passed}/5",
      "checks": checks,
  }


def generate_teacher_exams(config: dict) -> dict:
  custom_questions = config.get("custom_questions")
  if isinstance(custom_questions, list) and custom_questions:
    start_code_raw = str(config.get("start_code") or "101").strip()
    try:
      start_code_int = int(start_code_raw)
    except ValueError:
      start_code_int = 101
    num_variants = max(1, min(int(config.get("num_variants") or 1), 200))
    duration_minutes = max(5, min(int(config.get("duration_minutes") or 45), 180))
    title = str(config.get("title") or "Đề kiểm tra Vật lý (Đề riêng Giáo viên)").strip()
    shuffle_questions = bool(config.get("shuffle_questions", True))
    shuffle_options = bool(config.get("shuffle_options", True))
    include_answers = bool(config.get("include_answers", True))
    normalized_pool = []
    for idx, cq in enumerate(custom_questions, start=1):
      if not isinstance(cq, dict):
        continue
      q_txt = str(cq.get("question") or "").strip()
      opts = cq.get("options") if isinstance(cq.get("options"), dict) else {}
      if not q_txt:
        continue
      normalized_pool.append({
          "id": str(cq.get("id") or f"CUSTOM_{idx}"),
          "mon": "Vật lý",
          "bo_sach": "Đề riêng GV",
          "lop": str(cq.get("lop") or config.get("lop") or "").strip(),
          "chuong": str(cq.get("chuong") or "Đề riêng").strip(),
          "bai": str(cq.get("bai") or "Đề riêng").strip(),
          "trang": "",
          "muc_do": str(cq.get("muc_do") or "Nhận biết").strip(),
          "dang_cau_hoi": "trac_nghiem" if opts else "tra_loi_ngan",
          "question": q_txt,
          "options": {str(k).upper(): str(v) for k, v in opts.items() if str(v).strip()},
          "correct_answer": str(cq.get("correct_answer") or "A").strip().upper()[:1] or "A",
          "explanation": str(cq.get("explanation") or "").strip(),
          "source": "Đề riêng Giáo viên",
          "images": cq.get("images") if isinstance(cq.get("images"), list) else [],
      })
    if not normalized_pool:
      return {
          "status": "empty",
          "message": "Tệp đề riêng chưa có câu hỏi hợp lệ để trộn.",
          "papers": [],
      }
    papers = []
    for i in range(num_variants):
      v_code = str(start_code_int + i)
      papers.append(
          _build_variant(
              normalized_pool,
              variant_code=v_code,
              shuffle_questions=shuffle_questions,
              shuffle_options=shuffle_options,
          )
      )
    return {
        "status": "ok",
        "title": title,
        "duration_minutes": duration_minutes,
        "include_answers": include_answers,
        "variant_codes": [p["variant_code"] for p in papers],
        "matrix_summary": {
            "pool_available": len(normalized_pool),
            "selected_count": len(normalized_pool),
            "with_images_count": sum(1 for x in normalized_pool if x.get("images")),
        },
        "papers": papers,
    }

  lop = str(config.get("lop", "")).strip()
  if not lop or lop.lower() in ("all", "tất cả"):
    return {
        "status": "error",
        "message": "Vui lòng chọn 1 Khối lớp cụ thể (Lớp 6–12) trước khi tạo đề.",
        "papers": [],
    }
  chuong = str(config.get("chuong") or config.get("chapter") or "").strip()
  raw_chuongs = config.get("chuongs") if isinstance(config.get("chuongs"), list) else (
      config.get("chapters") if isinstance(config.get("chapters"), list) else []
  )
  bai = str(config.get("bai") or config.get("lesson") or "").strip()
  raw_bais = config.get("bais") if isinstance(config.get("bais"), list) else (
      config.get("lessons") if isinstance(config.get("lessons"), list) else []
  )
  so_cau = max(1, min(int(config.get("so_cau") or 10), 40))
  duration_minutes = max(5, min(int(config.get("duration_minutes") or 45), 180))
  title = str(config.get("title") or "Đề kiểm tra Vật lý (SGK Cánh Diều)").strip()
  start_code_raw = str(config.get("start_code") or "101").strip()
  try:
    start_code_int = int(start_code_raw)
  except ValueError:
    start_code_int = 101
  num_variants = max(1, min(int(config.get("num_variants") or 1), 200))

  nb_pct = max(0, int(config.get("nhan_biet_pct") if config.get("nhan_biet_pct") is not None else 40))
  th_pct = max(0, int(config.get("thong_hieu_pct") if config.get("thong_hieu_pct") is not None else 40))
  vd_pct = max(0, int(config.get("van_dung_pct") if config.get("van_dung_pct") is not None else 20))
  nb_cnt = int(config["nhan_biet_count"]) if config.get("nhan_biet_count") not in (None, "") else None
  th_cnt = int(config["thong_hieu_count"]) if config.get("thong_hieu_count") not in (None, "") else None
  vd_cnt = int(config["van_dung_count"]) if config.get("van_dung_count") not in (None, "") else None
  if nb_cnt is not None and th_cnt is not None and vd_cnt is not None:
    if (nb_cnt + th_cnt + vd_cnt) != so_cau:
      return {
          "status": "error",
          "message": (
              f"Tổng 3 mức độ ({nb_cnt} + {th_cnt} + {vd_cnt} = {nb_cnt + th_cnt + vd_cnt}) "
              f"chưa khớp với Tổng số câu hỏi ({so_cau})."
          ),
          "papers": [],
      }

  only_with_images = bool(config.get("only_with_images", False))
  raw_formats = config.get("formats") if isinstance(config.get("formats"), list) else []
  raw_fmt_counts = config.get("format_counts") if isinstance(config.get("format_counts"), dict) else {}
  clean_formats = [str(f).strip().lower() for f in raw_formats if str(f).strip().lower() in ("trac_nghiem", "dung_sai", "tra_loi_ngan")]
  dang_cau_hoi = str(config.get("dang_cau_hoi") or (clean_formats[0] if len(clean_formats) == 1 else "trac_nghiem")).strip().lower()
  if len(clean_formats) > 1 or raw_fmt_counts:
    if len(clean_formats) == 1 and clean_formats[0] in raw_fmt_counts:
      dang_cau_hoi = clean_formats[0]
      so_cau = max(1, min(int(raw_fmt_counts.get(dang_cau_hoi) or so_cau), 40))
    else:
      dang_cau_hoi = "mixed"
      config = {**config, "mixed_counts": raw_fmt_counts or config.get("mixed_counts") or {}}
  level_mode = str(config.get("level_mode") or "count").strip().lower()
  question_ranges = config.get("question_ranges") if isinstance(config.get("question_ranges"), list) else []
  shuffle_questions = bool(config.get("shuffle_questions", True))
  shuffle_options = bool(config.get("shuffle_options", True))
  sort_numeric_options = bool(config.get("sort_numeric_options", False))
  lock_ds_order = bool(config.get("lock_ds_order", False))
  in_part_order = str(config.get("in_part_order") or "random").strip().lower()
  if in_part_order not in ("random", "easy_to_hard"):
    in_part_order = "random"
  variant_mode = str(config.get("variant_mode") or "same_pool").strip().lower()
  if variant_mode not in ("same_pool", "equivalent_pool"):
    variant_mode = "same_pool"
  include_answers = bool(config.get("include_answers", True))
  seed = str(config.get("seed") or "").strip() or secrets.token_hex(4)
  exclude_ids = [str(x).strip() for x in (config.get("exclude_ids") or []) if str(x).strip()]
  allow_overlap_fallback = bool(config.get("allow_overlap_fallback", False))
  extra_questions = [q for q in (config.get("extra_questions") or []) if isinstance(q, dict) and q.get("question")]

  def _apply_exclude_with_fallback(pool_list: list[dict], need_cnt: int) -> tuple[list[dict], int]:
    if not exclude_ids:
      return pool_list, 0
    excl_set = set(exclude_ids)
    fresh = [q for q in pool_list if str(q.get("id") or "") not in excl_set]
    if len(fresh) >= need_cnt or not allow_overlap_fallback:
      return fresh, 0
    overlap_need = need_cnt - len(fresh)
    reused = [q for q in pool_list if str(q.get("id") or "") in excl_set][:overlap_need]
    return fresh + reused, len(reused)

  def _attach_extra(pool_list: list[dict], fmt_filter: str | None = None) -> list[dict]:
    if not extra_questions:
      return pool_list
    out = list(pool_list)
    seen = {str(x.get("id") or "") for x in out}
    for eq in extra_questions:
      eq_fmt = str(eq.get("dang_cau_hoi") or "trac_nghiem").strip().lower()
      if fmt_filter and eq_fmt != fmt_filter:
        continue
      eq_id = str(eq.get("id") or f"AI_DRAFT_{len(out)+1}")
      if eq_id not in seen:
        out.append({**eq, "id": eq_id})
        seen.add(eq_id)
    return out

  def _finalize_response(
      papers_list: list[dict],
      base_chosen: list[dict],
      summary_dict: dict,
      overlap_cnt: int = 0,
  ) -> dict:
    est_mins = estimate_exam_minutes(base_chosen)
    time_warn = (
        f"Tổng thời gian ước tính (~{est_mins} phút) đang vượt thời gian làm bài ({duration_minutes} phút)."
        if est_mins > duration_minutes
        else ""
    )
    pos_warns = sum(
        1 for q in (papers_list[0].get("questions", []) if papers_list else [])
        if q.get("position_warning")
    )
    qa_audit = audit_teacher_exam(papers_list, config)
    allowed_fmts = set(clean_formats) if clean_formats else ({dang_cau_hoi} if dang_cau_hoi != "mixed" else None)
    contract_ok, contract_errs = verify_exam_contract(
        papers_list,
        expected_total=len(base_chosen),
        allowed_formats=allowed_fmts,
        allowed_lops={lop} if lop else None,
        question_ranges=question_ranges if (level_mode == "range" and question_ranges) else None,
    )
    clean_title = sanitize_physics_text(title) or title
    batch_id = ""
    if bool(config.get("save_batch", True)) and config.get("teacher_id"):
      batch_id = save_teacher_batch(
          teacher_id=str(config.get("teacher_id")),
          title=clean_title,
          seed=seed,
          template_name=str(config.get("template_name") or ""),
          config=config,
          question_ids=[str(q.get("id") or "") for q in base_chosen if q.get("id")],
      )
    return {
        "status": "ok",
        "batch_id": batch_id,
        "seed": seed,
        "title": clean_title,
        "duration_minutes": duration_minutes,
        "estimated_minutes": est_mins,
        "time_warning": time_warn,
        "position_warnings_count": pos_warns,
        "overlap_count": overlap_cnt,
        "include_answers": include_answers,
        "variant_mode": variant_mode,
        "variant_codes": [p["variant_code"] for p in papers_list],
        "matrix_summary": summary_dict,
        "qa_audit": qa_audit,
        "papers": papers_list,
    }

  if dang_cau_hoi == "mixed":
    mc = config.get("mixed_counts") if isinstance(config.get("mixed_counts"), dict) else {}
    n_tn = max(0, int(mc.get("trac_nghiem") if mc.get("trac_nghiem") is not None else max(1, so_cau - 4)))
    n_ds = max(0, int(mc.get("dung_sai") if mc.get("dung_sai") is not None else min(2, max(0, so_cau - n_tn))))
    n_tln = max(0, int(mc.get("tra_loi_ngan") if mc.get("tra_loi_ngan") is not None else max(0, so_cau - n_tn - n_ds)))
    if (n_tn + n_ds + n_tln) <= 0:
      n_tn = so_cau

    part_specs = [("trac_nghiem", n_tn), ("dung_sai", n_ds), ("tra_loi_ngan", n_tln)]
    pools_by_fmt: dict[str, list[dict]] = {}
    total_pool = 0
    total_overlap = 0
    for fmt_key, cnt_req in part_specs:
      if cnt_req <= 0:
        continue
      sub_pool = _filter_teacher_pool(
          lop=lop, chuong=chuong, chuongs=raw_chuongs, bai=bai, bais=raw_bais,
          only_with_images=only_with_images, dang_cau_hoi=fmt_key,
      )
      sub_pool = _attach_extra(sub_pool, fmt_key)
      sub_pool, ov_cnt = _apply_exclude_with_fallback(sub_pool, cnt_req)
      total_overlap += ov_cnt
      pools_by_fmt[fmt_key] = sub_pool
      total_pool += len(sub_pool)

    def _sample_mixed(v_seed: str) -> list[dict]:
      parts: list[dict] = []
      for fmt_key, cnt_req in part_specs:
        if cnt_req <= 0:
          continue
        sp = pools_by_fmt.get(fmt_key) or []
        if sp:
          sub_chosen, _ = _select_questions_by_matrix(
              sp, so_cau=cnt_req, nb_pct=nb_pct, th_pct=th_pct, vd_pct=vd_pct, seed=f"{v_seed}:{fmt_key}",
          )
          parts.extend(sub_chosen)
      return parts

    chosen = _sample_mixed(seed)
    if not chosen:
      return {
          "status": "empty",
          "message": "Không tìm thấy câu hỏi phù hợp trong bộ lọc đã chọn.",
          "papers": [],
          "matrix_summary": {"pool_available": 0, "selected_count": 0},
      }
    matrix_summary = {
        "pool_available": total_pool,
        "selected_count": len(chosen),
        "with_images_count": sum(1 for x in chosen if x.get("images")),
    }
    papers = []
    for i in range(num_variants):
      v_code = str(start_code_int + i)
      v_base = _sample_mixed(f"{seed}:eq:{v_code}") if variant_mode == "equivalent_pool" else chosen
      papers.append(
          _build_variant(
              v_base,
              variant_code=v_code,
              shuffle_questions=shuffle_questions,
              shuffle_options=shuffle_options,
              sort_numeric_options=sort_numeric_options,
              lock_ds_order=lock_ds_order,
              in_part_order=in_part_order,
              seed=seed,
          )
      )
    return _finalize_response(papers, chosen, matrix_summary, overlap_cnt=total_overlap)

  pool = _filter_teacher_pool(
      lop=lop,
      chuong=chuong,
      chuongs=raw_chuongs,
      bai=bai,
      bais=raw_bais,
      only_with_images=only_with_images,
      dang_cau_hoi=dang_cau_hoi,
  )
  pool = _attach_extra(pool, dang_cau_hoi)
  pool, total_overlap = _apply_exclude_with_fallback(pool, so_cau)

  if not pool:
    return {
        "status": "empty",
        "message": (
            "Không tìm thấy câu hỏi thật phù hợp với bộ lọc đã chọn"
            + (" (đang bật lọc chỉ lấy câu có ảnh)" if only_with_images else "")
            + ". Hệ thống không tự bịa câu hỏi giả; vui lòng kiểm tra sức chứa kho hoặc nới lỏng bộ lọc."
        ),
        "papers": [],
        "matrix_summary": {"pool_available": 0, "selected_count": 0},
    }

  if level_mode == "range" and question_ranges:
    chosen, matrix_summary, range_err = _select_questions_by_ranges(
        pool, so_cau=so_cau, question_ranges=question_ranges, seed=seed
    )
    if range_err or len(chosen) < so_cau:
      return _finalize_response({
          "status": "insufficient",
          "message": range_err or f"Không đủ {so_cau} câu hỏi theo dải mức độ đã chọn.",
          "papers": [],
          "matrix_summary": matrix_summary,
      })
  else:
    chosen, matrix_summary = _select_questions_by_matrix(
        pool,
        so_cau=so_cau,
        nb_pct=nb_pct,
        th_pct=th_pct,
        vd_pct=vd_pct,
        nb_count=nb_cnt,
        th_count=th_cnt,
        vd_count=vd_cnt,
        seed=seed,
    )

  papers = []
  for i in range(num_variants):
    v_code = str(start_code_int + i)
    if level_mode == "range" and question_ranges:
      v_base = [dict(q) for q in chosen]
      if shuffle_questions:
        # Đảo thứ tự câu nhưng giữ nguyên nhóm mức độ theo từng dải liên tiếp
        vrng = random.Random(f"{seed}:range:{v_code}")
        grouped = []
        cur_grp = []
        cur_lv = None
        for q in v_base:
          lv = q.get("_range_level") or _norm_level_key(str(q.get("muc_do") or ""))
          if cur_lv is None or lv == cur_lv:
            cur_grp.append(q)
            cur_lv = lv
          else:
            vrng.shuffle(cur_grp)
            grouped.extend(cur_grp)
            cur_grp = [q]
            cur_lv = lv
        if cur_grp:
          vrng.shuffle(cur_grp)
          grouped.extend(cur_grp)
        v_base = grouped
      eff_shuffle_q = False
    elif variant_mode == "equivalent_pool" and len(pool) > len(chosen):
      v_base, _ = _select_questions_by_matrix(
          pool,
          so_cau=so_cau,
          nb_pct=nb_pct,
          th_pct=th_pct,
          vd_pct=vd_pct,
          nb_count=nb_cnt,
          th_count=th_cnt,
          vd_count=vd_cnt,
          seed=f"{seed}:eq:{v_code}",
      )
      eff_shuffle_q = shuffle_questions
    else:
      v_base = chosen
      eff_shuffle_q = shuffle_questions
    papers.append(
        _build_variant(
            v_base,
            variant_code=v_code,
            shuffle_questions=eff_shuffle_q,
            shuffle_options=shuffle_options,
            sort_numeric_options=sort_numeric_options,
            lock_ds_order=lock_ds_order,
            in_part_order=in_part_order,
            seed=seed,
        )
    )

  return _finalize_response(papers, chosen, matrix_summary, overlap_cnt=total_overlap)


def check_teacher_pool_capacity(config: dict) -> dict:
  """Kiểm tra sức chứa kho câu hỏi thật theo từng ô (Dạng thức x Mức độ), không bọc vỏ câu cũ."""
  lop = str(config.get("lop", "")).strip()
  if not lop or lop.lower() in ("all", "tất cả"):
    return {"status": "error", "message": "Vui lòng chọn Khối lớp cụ thể."}
  chuong = str(config.get("chuong") or config.get("chapter") or "").strip()
  raw_chuongs = config.get("chuongs") if isinstance(config.get("chuongs"), list) else (
      config.get("chapters") if isinstance(config.get("chapters"), list) else []
  )
  bai = str(config.get("bai") or config.get("lesson") or "").strip()
  raw_bais = config.get("bais") if isinstance(config.get("bais"), list) else (
      config.get("lessons") if isinstance(config.get("lessons"), list) else []
  )
  only_with_images = bool(config.get("only_with_images", False))
  dang_cau_hoi = str(config.get("dang_cau_hoi") or "trac_nghiem").strip().lower()
  so_cau = max(1, min(int(config.get("so_cau") or 10), 40))
  duration_minutes = max(5, min(int(config.get("duration_minutes") or 45), 180))
  exclude_ids = {str(x).strip() for x in (config.get("exclude_ids") or []) if str(x).strip()}

  nb_pct = max(0, int(config.get("nhan_biet_pct") if config.get("nhan_biet_pct") is not None else 40))
  th_pct = max(0, int(config.get("thong_hieu_pct") if config.get("thong_hieu_pct") is not None else 40))
  vd_pct = max(0, int(config.get("van_dung_pct") if config.get("van_dung_pct") is not None else 20))
  nb_cnt = int(config["nhan_biet_count"]) if config.get("nhan_biet_count") not in (None, "") else None
  th_cnt = int(config["thong_hieu_count"]) if config.get("thong_hieu_count") not in (None, "") else None
  vd_cnt = int(config["van_dung_count"]) if config.get("van_dung_count") not in (None, "") else None

  def _split_levels(cnt: int) -> dict[str, int]:
    if dang_cau_hoi != "mixed" and nb_cnt is not None and th_cnt is not None and vd_cnt is not None and (nb_cnt + th_cnt + vd_cnt) == cnt:
      return {"nhan_biet": max(0, nb_cnt), "thong_hieu": max(0, th_cnt), "van_dung": max(0, vd_cnt)}
    tot_p = max(1, nb_pct + th_pct + vd_pct)
    n1 = round(cnt * nb_pct / tot_p)
    n2 = round(cnt * th_pct / tot_p)
    n3 = max(0, cnt - n1 - n2)
    return {"nhan_biet": n1, "thong_hieu": n2, "van_dung": n3}

  fmt_labels = {
      "trac_nghiem": "Phần I (Trắc nghiệm)",
      "dung_sai": "Phần II (Đúng / Sai)",
      "tra_loi_ngan": "Phần III (Trả lời ngắn)",
  }
  lv_labels = {
      "nhan_biet": "Nhận biết",
      "thong_hieu": "Thông hiểu",
      "van_dung": "Vận dụng",
  }

  if dang_cau_hoi == "mixed":
    mc = config.get("mixed_counts") if isinstance(config.get("mixed_counts"), dict) else {}
    n_tn = max(0, int(mc.get("trac_nghiem") if mc.get("trac_nghiem") is not None else max(1, so_cau - 4)))
    n_ds = max(0, int(mc.get("dung_sai") if mc.get("dung_sai") is not None else min(2, max(0, so_cau - n_tn))))
    n_tln = max(0, int(mc.get("tra_loi_ngan") if mc.get("tra_loi_ngan") is not None else max(0, so_cau - n_tn - n_ds)))
    fmt_reqs = [(k, c) for k, c in (("trac_nghiem", n_tn), ("dung_sai", n_ds), ("tra_loi_ngan", n_tln)) if c > 0]
  else:
    fmt_reqs = [(dang_cau_hoi, so_cau)]

  cells = []
  total_avail = 0
  total_need = 0
  total_shortage = 0
  pseudo_questions = []

  for fmt_key, fmt_need in fmt_reqs:
    sub_pool = _filter_teacher_pool(
        lop=lop, chuong=chuong, chuongs=raw_chuongs, bai=bai, bais=raw_bais,
        only_with_images=only_with_images, dang_cau_hoi=fmt_key,
    )
    if exclude_ids:
      sub_pool = [q for q in sub_pool if str(q.get("id") or "") not in exclude_ids]
    lv_avail = {"nhan_biet": 0, "thong_hieu": 0, "van_dung": 0}
    for q in sub_pool:
      lv_k = normalize_level_key(str(q.get("muc_do") or ""))
      lv_avail[lv_k if lv_k in lv_avail else "nhan_biet"] += 1
    lv_reqs = _split_levels(fmt_need)
    total_avail += len(sub_pool)
    total_need += fmt_need
    for lv_k in ("nhan_biet", "thong_hieu", "van_dung"):
      need_i = lv_reqs[lv_k]
      avail_i = lv_avail[lv_k]
      short_i = max(0, need_i - avail_i)
      if need_i > 0 or avail_i > 0:
        cells.append({
            "format": fmt_key,
            "format_label": fmt_labels.get(fmt_key, fmt_key),
            "level": lv_k,
            "level_label": lv_labels[lv_k],
            "available": avail_i,
            "needed": need_i,
            "shortage": short_i,
        })
      total_shortage += short_i
      for _ in range(need_i):
        pseudo_questions.append({"dang_cau_hoi": fmt_key, "muc_do": lv_labels[lv_k]})

  all_grade_pool = _filter_teacher_pool(lop=lop, chuong=chuong, chuongs=raw_chuongs, bai="", bais=[], only_with_images=only_with_images, dang_cau_hoi="all")
  chosen_bai_set = {_norm_text(b) for b in (raw_bais or ([bai] if bai and bai.lower() != "all" else [])) if b}
  adj_counts: dict[str, int] = {}
  for q in all_grade_pool:
    b_name = str(q.get("bai") or "").strip()
    if b_name and _norm_text(b_name) not in chosen_bai_set:
      adj_counts[b_name] = adj_counts.get(b_name, 0) + 1
  adjacent_bais = [b for b, _ in sorted(adj_counts.items(), key=lambda x: -x[1])[:4]]

  est_mins = estimate_exam_minutes(pseudo_questions)
  time_warning = (
      f"Thời gian ước tính (~{est_mins} phút) đang vượt thời gian cài đặt ({duration_minutes} phút)."
      if est_mins > duration_minutes
      else ""
  )

  return {
      "status": "ok",
      "cells": cells,
      "total_available": total_avail,
      "total_needed": total_need,
      "total_shortage": total_shortage,
      "has_shortage": total_shortage > 0,
      "adjacent_bais": adjacent_bais,
      "estimated_minutes": est_mins,
      "duration_minutes": duration_minutes,
      "time_warning": time_warning,
  }


def generate_ai_draft_question(config: dict) -> dict:
  """Tạo 1 bản nháp câu hỏi bổ sung theo cognitive_rubric.json (cần giáo viên duyệt)."""
  lop = str(config.get("lop") or "10").strip()
  chuong = str(config.get("chuong") or "").strip()
  bai = str(config.get("bai") or "").strip() or (config.get("bais")[0] if isinstance(config.get("bais"), list) and config.get("bais") else "")
  fmt = str(config.get("format") or config.get("dang_cau_hoi") or "trac_nghiem").strip().lower()
  lv_key = normalize_level_key(str(config.get("level") or config.get("muc_do") or "thong_hieu"))
  rubric = load_cognitive_rubric()
  lv_info = (rubric.get("levels") or {}).get(lv_key, {})
  lv_label = str(lv_info.get("label") or "Thông hiểu")
  verbs = ", ".join(lv_info.get("verbs") or [])
  competency = "NL3" if lv_key == "van_dung" else ("NL2" if lv_key == "thong_hieu" else "NL1")

  if fmt == "dung_sai":
    q_obj = _generate_true_false_via_gemini(
        lop=lop,
        chuong=chuong,
        bai=bai or f"Vật lí lớp {lop}",
        muc_do=f"{lv_label} ({verbs})",
    )
    if not q_obj:
      return {"status": "error", "message": "AI tạm thời chưa tạo được câu Đúng/Sai (kiểm tra kết nối Gemini API)."}
    q_obj["is_ai_draft"] = True
    q_obj["source"] = "Bản nháp AI — cần giáo viên duyệt"
    q_obj["muc_do"] = lv_label
    q_obj["competency_code"] = competency
    return {"status": "ok", "question": q_obj}

  api_key = os.environ.get("GEMINI_API_KEY", "").strip()
  if not api_key:
    return {"status": "error", "message": "Chưa cấu hình GEMINI_API_KEY để tạo bản nháp AI."}
  try:
    from google import genai
    client = genai.Client(api_key=api_key)
    if fmt == "tra_loi_ngan":
      fmt_guide = 'Dạng Trả lời ngắn: "options": {}, "correct_answer": "một con số gọn (vd: 12,5)"'
    else:
      fmt_guide = 'Dạng Trắc nghiệm 4 lựa chọn: "options": {"A":"...", "B":"...", "C":"...", "D":"..."}, "correct_answer": "A"'
    prompt = (
        f"Soạn 1 câu hỏi Vật lí lớp {lop} (SGK Cánh Diều), bài '{bai or chuong}', "
        f"mức độ {lv_label} (động từ đặc trưng: {verbs}), năng lực {competency}.\n"
        f"{fmt_guide}\n"
        'Trả về JSON duy nhất: {"question": "...", "options": {...}, "correct_answer": ..., "explanation": "..."}'
    )
    resp = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
        config={"temperature": 0.35, "response_mime_type": "application/json"},
    )
    data = json.loads((getattr(resp, "text", "") or "{}").strip())
    q_obj = {
        "id": f"AI_DRAFT_{secrets.token_hex(4).upper()}",
        "mon": "Vật lý",
        "bo_sach": "Cánh Diều",
        "lop": lop,
        "chuong": chuong,
        "bai": bai,
        "trang": "",
        "muc_do": lv_label,
        "dang_cau_hoi": fmt,
        "question": str(data.get("question") or "").strip(),
        "options": data.get("options") if isinstance(data.get("options"), dict) else {},
        "correct_answer": data.get("correct_answer"),
        "explanation": str(data.get("explanation") or "").strip(),
        "source": "Bản nháp AI — cần giáo viên duyệt",
        "images": [],
        "is_ai_draft": True,
        "competency_code": competency,
    }
    if not q_obj["question"]:
      return {"status": "error", "message": "AI trả về câu hỏi rỗng."}
    return {"status": "ok", "question": q_obj}
  except Exception as e:
    return {"status": "error", "message": f"Không tạo được bản nháp AI: {e}"}


def save_teacher_batch(
    teacher_id: str,
    title: str,
    seed: str,
    template_name: str,
    config: dict,
    question_ids: list[str],
    batch_id: str = "",
) -> str:
  _ensure_batches_table()
  bid = (batch_id or "").strip().upper() or f"BT-{secrets.token_hex(3).upper()}"
  now_iso = datetime.now(timezone.utc).isoformat()
  safe_cfg = {k: v for k, v in (config or {}).items() if k not in ("custom_questions", "extra_questions")}
  with _get_conn() as conn:
    conn.execute(
        """
        INSERT OR REPLACE INTO teacher_exam_batches
          (batch_id, teacher_id, title, seed, template_name, config_json, question_ids_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            bid,
            str(teacher_id or "giaovien").strip().lower(),
            str(title or "Đề kiểm tra Vật lý").strip(),
            str(seed or "").strip(),
            str(template_name or "").strip(),
            json.dumps(safe_cfg, ensure_ascii=False),
            json.dumps(list(question_ids or []), ensure_ascii=False),
            now_iso,
        ),
    )
    conn.commit()
  return bid


def list_teacher_batches(teacher_id: str, is_admin: bool = False) -> list[dict]:
  _ensure_batches_table()
  uname = str(teacher_id or "").strip().lower()
  with _get_conn() as conn:
    if is_admin:
      rows = conn.execute(
          "SELECT * FROM teacher_exam_batches ORDER BY created_at DESC LIMIT 30"
      ).fetchall()
    else:
      rows = conn.execute(
          "SELECT * FROM teacher_exam_batches WHERE LOWER(teacher_id) = ? ORDER BY created_at DESC LIMIT 30",
          (uname,),
      ).fetchall()
  out = []
  for r in rows:
    try:
      qids = json.loads(r["question_ids_json"] or "[]")
    except Exception:
      qids = []
    try:
      cfg = json.loads(r["config_json"] or "{}")
    except Exception:
      cfg = {}
    out.append({
        "batch_id": r["batch_id"],
        "teacher_id": r["teacher_id"],
        "title": r["title"],
        "seed": r["seed"],
        "template_name": r["template_name"],
        "question_count": len(qids),
        "question_ids": qids,
        "config": cfg,
        "created_at": r["created_at"],
    })
  return out


def _load_questions_by_ids(question_ids: list[str]) -> list[dict]:
  bank = load_question_bank()
  by_id = {str(q.get("id") or ""): q for q in bank}
  found = []
  for qid in question_ids:
    q = by_id.get(str(qid))
    if q:
      q_clean, ok_clean, _ = _sanitize_question_dict(q)
      found.append(q_clean if ok_clean else dict(q))
  return found


def _get_batch_row(batch_id: str, teacher_id: str, is_admin: bool = False) -> dict | None:
  _ensure_batches_table()
  bid = (batch_id or "").strip().upper()
  uname = str(teacher_id or "").strip().lower()
  with _get_conn() as conn:
    row = conn.execute("SELECT * FROM teacher_exam_batches WHERE batch_id = ?", (bid,)).fetchone()
  if not row:
    return None
  if not is_admin and str(row["teacher_id"] or "").strip().lower() != uname:
    return None
  return dict(row)


def reopen_teacher_batch(
    batch_id: str,
    teacher_id: str,
    is_admin: bool = False,
    start_code: str | None = None,
    num_variants: int | None = None,
) -> dict:
  row = _get_batch_row(batch_id, teacher_id, is_admin=is_admin)
  if not row:
    return {"status": "error", "code": 404, "message": f"Không tìm thấy đợt đề '{batch_id}'."}
  cfg = json.loads(row["config_json"] or "{}")
  qids = json.loads(row["question_ids_json"] or "[]")
  base_qs = _load_questions_by_ids(qids)
  if not base_qs:
    return {"status": "error", "code": 404, "message": "Không tìm thấy câu hỏi gốc của đợt đề này trong kho."}
  s_code_raw = str(start_code or cfg.get("start_code") or "101").strip()
  try:
    s_code_int = int(s_code_raw)
  except ValueError:
    s_code_int = 101
  n_var = max(1, min(int(num_variants or cfg.get("num_variants") or 4), 200))
  papers = [
      _build_variant(
          base_qs,
          variant_code=str(s_code_int + i),
          shuffle_questions=bool(cfg.get("shuffle_questions", True)),
          shuffle_options=bool(cfg.get("shuffle_options", True)),
          sort_numeric_options=bool(cfg.get("sort_numeric_options", False)),
          lock_ds_order=bool(cfg.get("lock_ds_order", False)),
          in_part_order=str(cfg.get("in_part_order") or "random"),
          seed=row["seed"],
      )
      for i in range(n_var)
  ]
  return {
      "status": "ok",
      "batch_id": row["batch_id"],
      "seed": row["seed"],
      "title": row["title"],
      "duration_minutes": int(cfg.get("duration_minutes") or 45),
      "include_answers": bool(cfg.get("include_answers", True)),
      "config": cfg,
      "variant_codes": [p["variant_code"] for p in papers],
      "matrix_summary": {"pool_available": len(base_qs), "selected_count": len(base_qs), "with_images_count": sum(1 for q in base_qs if q.get("images"))},
      "papers": papers,
  }


def generate_backup_batch_exam(
    batch_id: str,
    teacher_id: str,
    is_admin: bool = False,
    start_code: str = "201",
    num_variants: int = 4,
    allow_overlap_fallback: bool = False,
) -> dict:
  row = _get_batch_row(batch_id, teacher_id, is_admin=is_admin)
  if not row:
    return {"status": "error", "code": 404, "message": f"Không tìm thấy đợt đề '{batch_id}'."}
  cfg = json.loads(row["config_json"] or "{}")
  qids = json.loads(row["question_ids_json"] or "[]")
  backup_cfg = {
      **cfg,
      "title": f"{row['title']} (Đề dự phòng)",
      "start_code": str(start_code or "201"),
      "num_variants": max(1, min(int(num_variants or 4), 200)),
      "exclude_ids": qids,
      "allow_overlap_fallback": allow_overlap_fallback,
      "seed": f"{row['seed']}_BACKUP_{secrets.token_hex(2)}",
      "teacher_id": teacher_id,
      "save_batch": True,
  }
  res = generate_teacher_exams(backup_cfg)
  if res.get("status") == "ok":
    res["is_backup_for"] = row["batch_id"]
  return res


def _parse_exam_settings(config_json_str: str, scores_released: int = 0) -> dict:
  try:
    cfg = json.loads(config_json_str or "{}")
  except Exception:
    cfg = {}
  mode = str(cfg.get("show_score_mode") or "hide_all").strip()
  if mode not in ("hide_all", "score_only", "score_and_answers"):
    mode = "hide_all"
  assignment_mode = str(cfg.get("assignment_mode") or "in_class").strip().lower()
  if assignment_mode not in ("in_class", "homework"):
    assignment_mode = "in_class"
  audience_mode = str(cfg.get("audience_mode") or ("by_class" if cfg.get("class_name") else "free")).strip().lower()
  if audience_mode not in ("free", "by_class", "selected"):
    audience_mode = "free"
  open_at = str(cfg.get("open_at") or "").strip()
  due_at = str(cfg.get("due_at") or "").strip()
  allow_late = bool(cfg.get("allow_late", True))
  reveal_after_due = bool(cfg.get("reveal_answers_after_due", assignment_mode == "homework"))
  anti_tab_enabled = bool(cfg.get("anti_tab_enabled", assignment_mode == "in_class"))
  now_utc = datetime.now(timezone.utc)
  open_dt = _parse_iso_dt_vn(open_at)
  due_dt = _parse_iso_dt_vn(due_at)
  is_not_open_yet = bool(open_dt and now_utc < open_dt)
  is_past_due = bool(due_dt and now_utc > due_dt)
  released = bool(scores_released) or (mode == "score_and_answers") or (
      assignment_mode == "homework" and reveal_after_due and is_past_due
  )
  room_status = str(cfg.get("room_status") or "open").strip().lower()
  if room_status not in ("open", "waiting", "closed"):
    room_status = "open"
  scheduled_start_at = str(cfg.get("scheduled_start_at") or "").strip()
  is_waiting = room_status == "waiting"
  is_closed = room_status == "closed"
  if not is_waiting and not is_closed and scheduled_start_at:
    sched_dt = _parse_iso_dt_vn(scheduled_start_at)
    if sched_dt and now_utc < sched_dt:
      is_waiting = True
  class_ids = cfg.get("class_ids") if isinstance(cfg.get("class_ids"), list) else []
  if not class_ids and str(cfg.get("class_name") or "").strip():
    class_ids = [str(cfg.get("class_name") or "").strip()]
  allowed_students = cfg.get("allowed_students") if isinstance(cfg.get("allowed_students"), list) else []
  return {
      "show_score_mode": mode,
      "scores_released": released,
      "effective_score_mode": "score_and_answers" if released else mode,
      "require_sbd": bool(cfg.get("require_sbd", False)),
      "random_variant": bool(cfg.get("random_variant", True)),
      "auto_submit_on_timeout": bool(cfg.get("auto_submit_on_timeout", True)),
      "room_status": room_status,
      "scheduled_start_at": scheduled_start_at,
      "is_waiting_room": is_waiting,
      "is_closed_room": is_closed,
      "class_name": str(cfg.get("class_name") or (class_ids[0] if class_ids else "")).strip(),
      "class_ids": [str(x).strip() for x in class_ids if str(x).strip()],
      "allowed_students": allowed_students,
      "roster_size": int(cfg.get("roster_size") or 0),
      "require_teacher_approval": bool(cfg.get("require_teacher_approval", False)),
      "is_archived": bool(cfg.get("is_archived", False)),
      "assignment_mode": assignment_mode,
      "audience_mode": audience_mode,
      "open_at": open_at,
      "due_at": due_at,
      "allow_late": allow_late,
      "reveal_answers_after_due": reveal_after_due,
      "anti_tab_enabled": anti_tab_enabled,
      "is_not_open_yet": is_not_open_yet,
      "is_past_due": is_past_due,
  }


def _ensure_exam_submission_cols(conn):
  try:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(exam_submissions)").fetchall()}
    for col_name, col_def in (
        ("student_uid", "TEXT NOT NULL DEFAULT ''"),
        ("network_drop_count", "INTEGER NOT NULL DEFAULT 0"),
        ("reload_count", "INTEGER NOT NULL DEFAULT 0"),
        ("draft_answers_json", "TEXT NOT NULL DEFAULT '{}'"),
        ("warning_cleared", "INTEGER NOT NULL DEFAULT 0"),
        ("is_late", "INTEGER NOT NULL DEFAULT 0"),
        ("late_minutes", "INTEGER NOT NULL DEFAULT 0"),
        ("student_class_text", "TEXT NOT NULL DEFAULT ''"),
    ):
      if col_name not in cols:
        conn.execute(f"ALTER TABLE exam_submissions ADD COLUMN {col_name} {col_def}")
  except Exception:
    pass


def set_teacher_exam_room_status(
    exam_code_id: str,
    room_status: str = "open",
    scheduled_start_at: str = "",
    add_minutes: int = 0,
    is_archived: bool | None = None,
    due_at: str = "",
) -> dict:
  init_sqlite()
  code = (exam_code_id or "").strip().upper()
  rs_raw = str(room_status or "").strip().lower()
  rs = rs_raw if rs_raw in ("open", "waiting", "closed") else "open"
  sched = str(scheduled_start_at or "").strip()
  new_due = str(due_at or "").strip()
  with _get_conn() as conn:
    row = conn.execute("SELECT config_json, duration_minutes FROM teacher_exams WHERE exam_code_id = ?", (code,)).fetchone()
    if not row:
      return {"status": "error", "code": 404, "message": f"Không tìm thấy phòng thi '{code}'."}
    try:
      cfg = json.loads(row["config_json"] or "{}")
    except Exception:
      cfg = {}
    if rs_raw:
      cfg["room_status"] = rs
    if sched or rs == "open":
      cfg["scheduled_start_at"] = sched if rs == "waiting" else ""
    if new_due:
      cfg["due_at"] = new_due
    if is_archived is not None:
      cfg["is_archived"] = bool(is_archived)
    new_dur = int(row["duration_minutes"] or 45)
    if int(add_minutes or 0) > 0:
      new_dur = min(240, new_dur + int(add_minutes))
    conn.execute(
        "UPDATE teacher_exams SET config_json = ?, duration_minutes = ? WHERE exam_code_id = ?",
        (json.dumps(cfg, ensure_ascii=False), new_dur, code),
    )
    conn.commit()
  msg_map = {
      "open": "Đã mở phòng thi cho học sinh vào làm bài.",
      "waiting": "Đã chuyển phòng thi sang trạng thái Phòng chờ.",
      "closed": "Đã đóng phòng thi và chốt bảng điểm.",
  }
  return {
      "status": "ok",
      "exam_code_id": code,
      "duration_minutes": new_dur,
      "message": msg_map.get(rs, "Đã cập nhật phòng thi."),
      **_parse_exam_settings(json.dumps(cfg, ensure_ascii=False)),
  }


def publish_teacher_exam(
    title: str,
    created_by: str,
    duration_minutes: int,
    papers: list[dict],
    config: dict | None = None,
    webhook_url: str = "",
) -> dict:
  init_sqlite()
  if not papers:
    return {"status": "error", "message": "Chưa có bộ đề để phát hành."}

  exam_code_id = "EX-" + secrets.token_hex(3).upper()
  now_iso = datetime.now(timezone.utc).isoformat()
  clean_title = (title or "Đề kiểm tra Vật lý").strip()
  clean_user = (created_by or "giaovien").strip().lower()
  clean_dur = max(5, min(int(duration_minutes or 45), 180))
  clean_wh = (webhook_url or "").strip()

  cfg = dict(config or {})
  q_lops = sorted(
      {
          str(q.get("lop", "")).strip()
          for p in papers
          for q in (p.get("questions") or [])
          if str(q.get("lop", "")).strip()
      },
      key=lambda x: int(x) if x.isdigit() else 99,
  )
  if q_lops:
    cfg["lops"] = q_lops
    if not str(cfg.get("lop", "")).strip().isdigit() and len(q_lops) == 1:
      cfg["lop"] = q_lops[0]
  show_mode = str(cfg.get("show_score_mode") or "hide_all").strip()
  if show_mode not in ("hide_all", "score_only", "score_and_answers"):
    show_mode = "hide_all"
  cfg["show_score_mode"] = show_mode
  cfg["require_sbd"] = bool(cfg.get("require_sbd", False))
  cfg["random_variant"] = bool(cfg.get("random_variant", True))
  cfg["auto_submit_on_timeout"] = bool(cfg.get("auto_submit_on_timeout", True))
  a_mode = str(cfg.get("assignment_mode") or "in_class").strip().lower()
  cfg["assignment_mode"] = a_mode if a_mode in ("in_class", "homework") else "in_class"
  aud_mode = str(cfg.get("audience_mode") or ("by_class" if cfg.get("class_name") or cfg.get("class_ids") else "free")).strip().lower()
  cfg["audience_mode"] = aud_mode if aud_mode in ("free", "by_class", "selected") else "free"
  cfg["open_at"] = str(cfg.get("open_at") or "").strip()
  cfg["due_at"] = str(cfg.get("due_at") or "").strip()
  cfg["allow_late"] = bool(cfg.get("allow_late", True))
  cfg["reveal_answers_after_due"] = bool(cfg.get("reveal_answers_after_due", cfg["assignment_mode"] == "homework"))
  cfg["anti_tab_enabled"] = bool(cfg.get("anti_tab_enabled", cfg["assignment_mode"] == "in_class"))
  cfg["require_teacher_approval"] = bool(cfg.get("require_teacher_approval", False))
  released_int = 1 if show_mode == "score_and_answers" else 0

  with _get_conn() as conn:
    conn.execute(
        """
        INSERT INTO teacher_exams (exam_code_id, title, created_by, duration_minutes, webhook_url, config_json, papers_json, created_at, scores_released)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            exam_code_id,
            clean_title,
            clean_user,
            clean_dur,
            clean_wh,
            json.dumps(cfg, ensure_ascii=False),
            json.dumps(papers, ensure_ascii=False),
            now_iso,
            released_int,
        ),
    )
    conn.commit()

  return {
      "status": "ok",
      "exam_code_id": exam_code_id,
      "share_path": f"/exam/{exam_code_id}",
      "title": clean_title,
      "duration_minutes": clean_dur,
      "variant_codes": [p.get("variant_code") for p in papers],
      "show_score_mode": show_mode,
      "scores_released": bool(released_int),
      "created_at": now_iso,
  }


def _sanitize_paper_for_student(paper: dict) -> dict:
  safe_qs = []
  for q in paper.get("questions", []):
    safe_qs.append({
        "no": q.get("no"),
        "id": q.get("id"),
        "lop": q.get("lop", ""),
        "chuong": q.get("chuong", ""),
        "bai": q.get("bai", ""),
        "trang": q.get("trang", ""),
        "dang_cau_hoi": q.get("dang_cau_hoi", "trac_nghiem"),
        "question": q.get("question", ""),
        "options": q.get("options", {}),
        "images": q.get("images", []),
        "source": q.get("source", ""),
    })
  return {
      "variant_code": paper.get("variant_code"),
      "questions": safe_qs,
  }


def get_published_exam(exam_code_id: str, attempt_token: str = "") -> dict | None:
  init_sqlite()
  code = (exam_code_id or "").strip().upper()
  if not code:
    return None
  tok = (attempt_token or "").strip()
  with _get_conn() as conn:
    _ensure_teacher_classes_table(conn)
    _ensure_exam_submission_cols(conn)
    row = conn.execute(
        "SELECT exam_code_id, title, created_by, duration_minutes, webhook_url, config_json, papers_json, created_at, scores_released FROM teacher_exams WHERE exam_code_id = ?",
        (code,),
    ).fetchone()
    if not row:
      return None
    active_sub = None
    if tok:
      active_sub = conn.execute(
          "SELECT variant_code, student_name, student_class, student_sbd, COALESCE(student_uid,'') AS student_uid, status, started_at, COALESCE(draft_answers_json,'{}') AS draft_answers_json FROM exam_submissions WHERE exam_code_id = ? AND attempt_token = ?",
          (code, tok),
      ).fetchone()
    sub_locks = conn.execute(
        "SELECT COALESCE(student_uid,'') AS student_uid, student_name, status FROM exam_submissions WHERE exam_code_id = ? AND status IN ('in_progress', 'waiting_approval', 'submitted')",
        (code,),
    ).fetchall()

    raw_papers = json.loads(row["papers_json"] or "[]")
    try:
      cfg = json.loads(row["config_json"] or "{}")
    except Exception:
      cfg = {}
    settings = _parse_exam_settings(row["config_json"], row["scores_released"])

    roster_students = []
    classes_rosters = {}
    aud_mode = settings.get("audience_mode") or "free"
    target_classes = settings.get("class_ids") or ([settings.get("class_name")] if settings.get("class_name") else [])
    if aud_mode in ("by_class", "selected") and target_classes:
      c_rows = conn.execute(
          "SELECT class_name, students_json FROM teacher_classes WHERE LOWER(TRIM(owner_username)) = ?",
          (str(row["created_by"] or "").strip().lower(),),
      ).fetchall()
      allowed_set = {str(x).strip() for x in (settings.get("allowed_students") or []) if str(x).strip()}
      for tc in target_classes:
        target_k = _norm_class_key(tc)
        c_match = next((cr for cr in c_rows if _norm_class_key(cr["class_name"]) == target_k), None)
        if not c_match:
          continue
        try:
          raw_stus = json.loads(c_match["students_json"] or "[]")
        except Exception:
          raw_stus = []
        cls_list = []
        for idx_s, s in enumerate(raw_stus, start=1):
          if not isinstance(s, dict) or not s.get("student_name"):
            continue
          suid = str(s.get("student_uid") or "")
          sname = str(s.get("student_name") or "")
          if aud_mode == "selected" and allowed_set:
            if suid not in allowed_set and _norm_text(sname) not in {_norm_text(a) for a in allowed_set}:
              continue
          item = {
              "stt": idx_s,
              "student_uid": suid,
              "student_name": sname,
              "sbd": str(s.get("sbd") or ""),
              "class_name": str(c_match["class_name"] or tc),
          }
          cls_list.append(item)
          roster_students.append(item)
        classes_rosters[str(c_match["class_name"] or tc)] = cls_list

  locked_uids = [str(r["student_uid"]) for r in sub_locks if r["student_uid"]]
  locked_names = [_norm_text(r["student_name"] or "") for r in sub_locks if r["student_name"]]
  q_lops = sorted(
      {
          str(q.get("lop", "")).strip()
          for p in raw_papers
          for q in (p.get("questions") or [])
          if str(q.get("lop", "")).strip()
      },
      key=lambda x: int(x) if x.isdigit() else 99,
  )
  cfg_lop = str(cfg.get("lop", "")).strip()
  eff_lop = cfg_lop if cfg_lop.isdigit() else (q_lops[0] if len(q_lops) == 1 else "")

  out = {
      "status": "ok",
      "exam_code_id": row["exam_code_id"],
      "title": row["title"],
      "created_by": row["created_by"],
      "lop": eff_lop,
      "lops": q_lops,
      "duration_minutes": row["duration_minutes"],
      "question_count": len(raw_papers[0].get("questions", [])) if raw_papers else 0,
      "variant_count": len(raw_papers),
      "variant_codes": [p.get("variant_code") for p in raw_papers],
      "created_at": row["created_at"],
      "has_bound_roster": bool(roster_students),
      "roster_students": roster_students,
      "classes_rosters": classes_rosters,
      "locked_student_uids": locked_uids,
      "locked_student_names": locked_names,
      **settings,
  }
  if active_sub:
    v_assigned = str(active_sub["variant_code"] or "").strip()
    chosen = next(
        (p for p in raw_papers if str(p.get("variant_code", "")).strip() == v_assigned),
        None,
    )
    out["attempt_token"] = tok
    out["attempt_status"] = active_sub["status"]
    out["student_name"] = active_sub["student_name"]
    out["student_uid"] = active_sub["student_uid"]
    try:
      out["draft_answers"] = json.loads(active_sub["draft_answers_json"] or "{}")
    except Exception:
      out["draft_answers"] = {}
    if chosen is not None and active_sub["status"] != "waiting_approval":
      out["variant_code"] = v_assigned
      out["paper"] = _sanitize_paper_for_student(chosen)
  return out


def start_published_exam_attempt(
    exam_code_id: str,
    student_name: str,
    student_class: str = "",
    student_sbd: str = "",
    variant_code: str = "",
    student_uid: str = "",
) -> dict:
  init_sqlite()
  code = (exam_code_id or "").strip().upper()
  with _get_conn() as conn:
    _ensure_teacher_classes_table(conn)
    _ensure_exam_submission_cols(conn)
    row = conn.execute(
        "SELECT exam_code_id, title, created_by, duration_minutes, config_json, papers_json, scores_released FROM teacher_exams WHERE exam_code_id = ?",
        (code,),
    ).fetchone()
    if not row:
      return {"status": "error", "code": 404, "message": f"Không tìm thấy phòng thi '{code}'."}

    settings = _parse_exam_settings(row["config_json"], row["scores_released"])
    if settings.get("is_closed_room"):
      return {"status": "closed", "code": 403, "message": "Phòng thi đã đóng. Vui lòng liên hệ giáo viên."}
    if settings.get("is_waiting_room"):
      return {
          "status": "waiting",
          "code": 403,
          "message": "Bài kiểm tra chưa bắt đầu — Vui lòng chờ giáo viên mở phòng thi.",
      }
    if settings.get("is_not_open_yet"):
      return {
          "status": "not_open_yet",
          "code": 403,
          "message": f"Bài chưa tới giờ mở ({settings.get('open_at')}). Vui lòng quay lại sau.",
      }
    if settings.get("is_past_due") and not settings.get("allow_late", True):
      return {
          "status": "past_due",
          "code": 403,
          "message": f"Đã quá hạn nộp bài ({settings.get('due_at')}) và bài này không cho phép nộp trễ.",
      }

    s_name = (student_name or "").strip()
    s_cls = (student_class or settings.get("class_name") or "").strip()
    s_sbd = (student_sbd or "").strip()
    s_uid = (student_uid or "").strip()

    aud_mode = settings.get("audience_mode") or "free"
    target_classes = settings.get("class_ids") or ([settings.get("class_name")] if settings.get("class_name") else [])
    if aud_mode in ("by_class", "selected") and target_classes:
      c_rows = conn.execute(
          "SELECT class_name, students_json FROM teacher_classes WHERE LOWER(TRIM(owner_username)) = ?",
          (str(row["created_by"] or "").strip().lower(),),
      ).fetchall()
      target_keys = {_norm_class_key(tc) for tc in target_classes}
      if s_cls and _norm_class_key(s_cls) in target_keys:
        matched_classes = [cr for cr in c_rows if _norm_class_key(cr["class_name"]) == _norm_class_key(s_cls)]
      else:
        matched_classes = [cr for cr in c_rows if _norm_class_key(cr["class_name"]) in target_keys]
      matched_stu = None
      matched_cls_name = s_cls
      for cr in matched_classes:
        roster = json.loads(cr["students_json"] or "[]")
        if s_uid:
          matched_stu = next((st for st in roster if str(st.get("student_uid") or "") == s_uid), None)
        if not matched_stu and s_name:
          matched_stu = next((st for st in roster if _norm_text(st.get("student_name") or "") == _norm_text(s_name)), None)
        if matched_stu:
          matched_cls_name = cr["class_name"]
          break
      if matched_classes:
        if not matched_stu:
          return {"status": "error", "code": 400, "message": "Vui lòng chọn đúng tên của bạn trong danh sách."}
        if aud_mode == "selected" and settings.get("allowed_students"):
          allowed_set = {str(x).strip() for x in settings["allowed_students"] if str(x).strip()}
          if str(matched_stu.get("student_uid") or "") not in allowed_set and _norm_text(matched_stu.get("student_name") or "") not in {_norm_text(a) for a in allowed_set}:
            return {"status": "error", "code": 403, "message": "Bạn không nằm trong danh sách được giao bài này."}
        s_name = str(matched_stu.get("student_name") or s_name)
        s_uid = str(matched_stu.get("student_uid") or s_uid)
        s_cls = matched_cls_name
        if not s_sbd:
          s_sbd = str(matched_stu.get("sbd") or "")

        existing_active = conn.execute(
            "SELECT id, status FROM exam_submissions WHERE exam_code_id = ? AND status IN ('in_progress', 'waiting_approval', 'submitted') AND (student_uid = ? OR LOWER(TRIM(student_name)) = ?)",
            (code, s_uid or "__NONE__", s_name.lower()),
        ).fetchone()
        if existing_active:
          return {
              "status": "locked",
              "code": 409,
              "message": f"Học sinh {s_name} đang làm bài hoặc đã nộp trong phòng này. Nếu chọn nhầm, hãy nhờ giáo viên mở khóa.",
          }
    else:
      words = [w for w in s_name.split() if w]
      if len(words) < 2:
        return {"status": "error", "code": 400, "message": "Vui lòng nhập đầy đủ họ và tên (tối thiểu 2 từ)."}

  raw_papers = json.loads(row["papers_json"] or "[]")
  if not raw_papers:
    return {"status": "error", "code": 400, "message": "Đề thi chưa có câu hỏi."}

  chosen = None
  if not settings["random_variant"] and (variant_code or "").strip():
    chosen = next(
        (p for p in raw_papers if str(p.get("variant_code", "")).strip() == variant_code.strip()),
        None,
    )
  if chosen is None:
    chosen = random.choice(raw_papers) if settings["random_variant"] else raw_papers[0]

  v_code = str(chosen.get("variant_code", ""))
  total_q = len(chosen.get("questions", []))
  attempt_token = secrets.token_hex(12)
  now_iso = datetime.now(timezone.utc).isoformat()
  init_status = "waiting_approval" if settings.get("require_teacher_approval") else "in_progress"

  with _get_conn() as conn:
    _ensure_exam_submission_cols(conn)
    conn.execute(
        """
        INSERT INTO exam_submissions (
          exam_code_id, variant_code, student_name, student_class, student_sbd, student_uid,
          status, score_10, correct_count, total_questions, details_json,
          started_at, submitted_at, attempt_token
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, 0.0, 0, ?, '[]', ?, '', ?)
        """,
        (code, v_code, s_name, s_cls, s_sbd, s_uid, init_status, total_q, now_iso, attempt_token),
    )
    conn.commit()

  res_payload = {
      "status": init_status if init_status == "waiting_approval" else "ok",
      "attempt_status": init_status,
      "exam_code_id": code,
      "title": row["title"],
      "duration_minutes": row["duration_minutes"],
      "attempt_token": attempt_token,
      "variant_code": v_code,
      "student_name": s_name,
      "student_class": s_cls,
      "student_sbd": s_sbd,
      "student_uid": s_uid,
      "started_at": now_iso,
      **settings,
  }
  if init_status != "waiting_approval":
    res_payload["paper"] = _sanitize_paper_for_student(chosen)
  else:
    res_payload["message"] = "Đã gửi yêu cầu vào phòng. Vui lòng chờ giáo viên duyệt."
  return res_payload


def teacher_room_attempt_action(
    exam_code_id: str,
    submission_id: int,
    action: str,
) -> dict:
  init_sqlite()
  code = (exam_code_id or "").strip().upper()
  act = str(action or "").strip().lower()
  with _get_conn() as conn:
    _ensure_exam_submission_cols(conn)
    sub = conn.execute(
        "SELECT id, student_name FROM exam_submissions WHERE id = ? AND exam_code_id = ?",
        (int(submission_id), code),
    ).fetchone()
    if not sub:
      return {"status": "error", "code": 404, "message": "Không tìm thấy lượt làm bài."}
    if act == "approve":
      conn.execute("UPDATE exam_submissions SET status = 'in_progress' WHERE id = ?", (sub["id"],))
      msg = f"Đã duyệt {sub['student_name']} vào phòng thi."
    elif act == "reject":
      conn.execute("UPDATE exam_submissions SET status = 'rejected' WHERE id = ?", (sub["id"],))
      msg = f"Đã từ chối {sub['student_name']}."
    elif act == "allow_retry":
      conn.execute("UPDATE exam_submissions SET status = 'superseded' WHERE id = ?", (sub["id"],))
      msg = f"Đã mở khóa cho {sub['student_name']} làm lại (ghi nhận lần nộp mới nhất)."
    elif act == "clear_warning":
      conn.execute(
          "UPDATE exam_submissions SET tab_leave_count = 0, network_drop_count = 0, reload_count = 0, warning_cleared = 1 WHERE id = ?",
          (sub["id"],),
      )
      msg = f"Đã xóa cảnh báo cho {sub['student_name']}."
    else:
      return {"status": "error", "code": 400, "message": "Thao tác không hợp lệ."}
    conn.commit()
  return {"status": "ok", "message": msg}


def record_exam_client_event(
    exam_code_id: str,
    attempt_token: str,
    event_type: str = "",
    draft_answers: dict | None = None,
) -> dict:
  init_sqlite()
  code = (exam_code_id or "").strip().upper()
  tok = str(attempt_token or "").strip()
  ev = str(event_type or "").strip().lower()
  if not code or not tok:
    return {"status": "error", "code": 400, "message": "Thiếu mã phòng hoặc phiên làm bài."}
  with _get_conn() as conn:
    _ensure_exam_submission_cols(conn)
    row = conn.execute(
        "SELECT id, status, tab_leave_count, network_drop_count, reload_count FROM exam_submissions WHERE exam_code_id = ? AND attempt_token = ?",
        (code, tok),
    ).fetchone()
    if not row:
      return {"status": "error", "code": 404, "message": "Không tìm thấy phiên làm bài."}
    if ev == "tab_leave":
      conn.execute("UPDATE exam_submissions SET tab_leave_count = COALESCE(tab_leave_count, 0) + 1 WHERE id = ?", (row["id"],))
    elif ev == "network_drop":
      conn.execute("UPDATE exam_submissions SET network_drop_count = COALESCE(network_drop_count, 0) + 1 WHERE id = ?", (row["id"],))
    elif ev == "page_reload":
      conn.execute("UPDATE exam_submissions SET reload_count = COALESCE(reload_count, 0) + 1 WHERE id = ?", (row["id"],))
    if isinstance(draft_answers, dict):
      conn.execute(
          "UPDATE exam_submissions SET draft_answers_json = ? WHERE id = ?",
          (json.dumps(draft_answers, ensure_ascii=False), row["id"]),
      )
    conn.commit()
  return {"status": "ok", "attempt_status": row["status"]}


def _dispatch_custom_webhook_async(url: str, payload: dict):
  target = (url or "").strip() or get_webhook_url()
  if not target or not target.startswith(("http://", "https://")):
    return

  def _send():
    try:
      requests.post(target, json=payload, timeout=6)
    except Exception:
      pass

  threading.Thread(target=_send, daemon=True).start()


def submit_published_exam(
    exam_code_id: str,
    variant_code: str,
    student_name: str,
    student_class: str,
    answers: dict,
    student_sbd: str = "",
    attempt_token: str = "",
    tab_leave_count: int = 0,
) -> dict:
  init_sqlite()
  code = (exam_code_id or "").strip().upper()
  tok = (attempt_token or "").strip()
  if not tok:
    return {
        "status": "error",
        "code": 400,
        "message": "Thiếu mã phiên làm bài (attempt_token). Vui lòng bắt đầu làm bài trước khi nộp.",
    }

  with _get_conn() as conn:
    row = conn.execute(
        "SELECT exam_code_id, title, webhook_url, config_json, papers_json, scores_released FROM teacher_exams WHERE exam_code_id = ?",
        (code,),
    ).fetchone()
    if not row:
      return {
          "status": "error",
          "code": 404,
          "message": f"Không tìm thấy mã đề thi online '{code}'.",
      }
    existing_sub = conn.execute(
        """
        SELECT id, variant_code, student_name, student_class, student_sbd, status
        FROM exam_submissions
        WHERE exam_code_id = ? AND attempt_token = ?
        """,
        (code, tok),
    ).fetchone()

  if not existing_sub:
    return {
        "status": "error",
        "code": 403,
        "message": "Mã phiên làm bài không hợp lệ hoặc không khớp phòng thi.",
    }
  if str(existing_sub["status"] or "").strip().lower() == "submitted":
    return {
        "status": "error",
        "code": 409,
        "message": "Bài thi cho phiên làm bài này đã được nộp trước đó.",
    }

  sub_name = str(existing_sub["student_name"] or "").strip()
  sub_cls = str(existing_sub["student_class"] or "").strip()
  sub_sbd = str(existing_sub["student_sbd"] or "").strip()
  sub_variant = str(existing_sub["variant_code"] or "").strip()

  req_name = (student_name or "").strip()
  req_sbd = (student_sbd or "").strip()
  v_req = str(variant_code or "").strip()

  if req_name and sub_name and _norm_text(req_name) != _norm_text(sub_name):
    return {
        "status": "error",
        "code": 403,
        "message": "Thông tin thí sinh không khớp với phiên làm bài đã bắt đầu.",
    }
  if req_sbd and sub_sbd and req_sbd.lower() != sub_sbd.lower():
    return {
        "status": "error",
        "code": 403,
        "message": "Số báo danh không khớp với phiên làm bài đã bắt đầu.",
    }
  if v_req and sub_variant and v_req != sub_variant:
    return {
        "status": "error",
        "code": 403,
        "message": "Mã đề nộp bài không khớp với mã đề đã phát cho phiên làm bài.",
    }

  settings = _parse_exam_settings(row["config_json"], row["scores_released"])
  papers = json.loads(row["papers_json"] or "[]")
  chosen_paper = next(
      (p for p in papers if str(p.get("variant_code", "")).strip() == sub_variant),
      None,
  )
  if not chosen_paper:
    return {"status": "error", "code": 400, "message": "Đề thi không có câu hỏi."}

  qs = chosen_paper.get("questions", [])
  correct_count = 0
  total_points = 0.0
  details = []
  for q in qs:
    qid = str(q.get("id", ""))
    raw_u = (answers or {}).get(qid, (answers or {}).get(str(q.get("no", "")), ""))
    fmt = (q.get("dang_cau_hoi") or "trac_nghiem").strip().lower()
    if fmt == "dung_sai":
      ok, pts = grade_dung_sai(q.get("correct_answer"), raw_u)
    elif fmt == "tra_loi_ngan":
      ok, pts = grade_short_answer(q.get("correct_answer"), raw_u)
    else:
      ok, pts = _grade_single(q, raw_u)
    total_points += pts
    if ok:
      correct_count += 1
    if fmt == "trac_nghiem":
      u_disp = str(raw_u or "").strip().upper()[:1] or "(Bỏ trống)"
    else:
      u_disp = raw_u if raw_u not in ("", None, {}) else "(Bỏ trống)"
    details.append({
        "no": q.get("no"),
        "id": qid,
        "dang_cau_hoi": fmt,
        "question": q.get("question", ""),
        "user_answer": u_disp,
        "correct_answer": q.get("correct_answer"),
        "is_correct": ok,
        "points": pts,
        "explanation": q.get("explanation", ""),
        "source": q.get("source", ""),
    })

  total = max(1, len(qs))
  score_10 = round((total_points / total) * 10.0, 2)
  now_utc = datetime.now(timezone.utc)
  now_iso = now_utc.isoformat()
  due_dt = _parse_iso_dt_vn(settings.get("due_at") or "")
  is_late_int = 0
  late_mins = 0
  if due_dt and now_utc > due_dt:
    is_late_int = 1
    late_mins = max(1, int((now_utc - due_dt).total_seconds() // 60))
  s_name = sub_name or req_name or "Học sinh"
  s_cls = sub_cls or (student_class or "").strip()
  s_cls_txt = (student_class or "").strip() if (settings.get("audience_mode") == "free") else ""
  s_sbd = sub_sbd or req_sbd
  v_used = str(chosen_paper.get("variant_code", ""))

  with _get_conn() as conn:
    _ensure_exam_submission_cols(conn)
    cur = conn.execute(
        """
        UPDATE exam_submissions
        SET variant_code = ?, student_name = ?, student_class = ?, student_sbd = ?,
            status = 'submitted', score_10 = ?, correct_count = ?, total_questions = ?,
            details_json = ?, submitted_at = ?, tab_leave_count = ?,
            is_late = ?, late_minutes = ?, student_class_text = ?
        WHERE id = ? AND status != 'submitted'
        """,
        (
            v_used,
            s_name,
            s_cls,
            s_sbd,
            score_10,
            correct_count,
            total,
            json.dumps(details, ensure_ascii=False),
            now_iso,
            max(0, int(tab_leave_count or 0)),
            is_late_int,
            late_mins,
            s_cls_txt,
            int(existing_sub["id"]),
        ),
    )
    conn.commit()
    if cur.rowcount == 0:
      return {
          "status": "error",
          "code": 409,
          "message": "Bài thi cho phiên làm bài này đã được nộp trước đó.",
      }

  _dispatch_custom_webhook_async(
      row["webhook_url"] or "",
      {
          "event": "teacher_exam_submit",
          "exam_code_id": code,
          "exam_title": row["title"],
          "variant_code": v_used,
          "student_name": s_name,
          "student_class": s_cls,
          "student_sbd": s_sbd,
          "correct_count": correct_count,
          "total_questions": total,
          "score_10": score_10,
          "submitted_at": now_iso,
      },
  )

  eff_mode = settings["effective_score_mode"]
  resp = {
      "status": "ok",
      "submitted": True,
      "exam_code_id": code,
      "title": row["title"],
      "variant_code": v_used,
      "student_name": s_name,
      "student_class": s_cls,
      "student_sbd": s_sbd,
      "total_questions": total,
      "submitted_at": now_iso,
      "attempt_token": tok,
      "show_score_mode": eff_mode,
      "scores_released": settings["scores_released"],
      "is_late": bool(is_late_int),
      "late_minutes": late_mins,
      "assignment_mode": settings.get("assignment_mode", "in_class"),
      "due_at": settings.get("due_at", ""),
  }
  if eff_mode == "hide_all":
    resp["message"] = "Bạn đã nộp bài thành công! Chờ giáo viên công bố điểm."
  elif eff_mode == "score_only":
    resp["correct_count"] = correct_count
    resp["score_10"] = score_10
  else:
    resp["correct_count"] = correct_count
    resp["score_10"] = score_10
    resp["details"] = details
  return resp


def get_published_exam_attempt_result(exam_code_id: str, attempt_token: str) -> dict:
  init_sqlite()
  code = (exam_code_id or "").strip().upper()
  tok = (attempt_token or "").strip()
  if not tok:
    return {"status": "error", "code": 400, "message": "Thiếu mã lượt thi."}
  with _get_conn() as conn:
    ex = conn.execute(
        "SELECT exam_code_id, title, config_json, scores_released FROM teacher_exams WHERE exam_code_id = ?",
        (code,),
    ).fetchone()
    sub = conn.execute(
        "SELECT variant_code, student_name, student_class, student_sbd, status, score_10, correct_count, total_questions, details_json, submitted_at, COALESCE(tab_leave_count, 0) AS tab_leave_count FROM exam_submissions WHERE exam_code_id = ? AND attempt_token = ?",
        (code, tok),
    ).fetchone()
  if not ex or not sub:
    return {"status": "error", "code": 404, "message": "Không tìm thấy bài nộp."}
  settings = _parse_exam_settings(ex["config_json"], ex["scores_released"])
  eff_mode = settings["effective_score_mode"]
  out = {
      "status": "ok",
      "exam_code_id": code,
      "title": ex["title"],
      "variant_code": sub["variant_code"],
      "student_name": sub["student_name"],
      "student_class": sub["student_class"],
      "student_sbd": sub["student_sbd"],
      "submission_status": sub["status"],
      "total_questions": sub["total_questions"],
      "submitted_at": sub["submitted_at"],
      "tab_leave_count": int(sub["tab_leave_count"] or 0),
      "show_score_mode": eff_mode,
      "scores_released": settings["scores_released"],
  }
  if eff_mode == "hide_all":
    out["message"] = "Bạn đã nộp bài thành công! Chờ giáo viên công bố điểm."
  elif eff_mode == "score_only":
    out["correct_count"] = sub["correct_count"]
    out["score_10"] = sub["score_10"]
  else:
    out["correct_count"] = sub["correct_count"]
    out["score_10"] = sub["score_10"]
    out["details"] = json.loads(sub["details_json"] or "[]")
  return out


def release_exam_scores(
    exam_code_id: str,
    actor_username: str = "",
    is_admin: bool = False,
) -> dict:
  init_sqlite()
  code = (exam_code_id or "").strip().upper()
  actor = str(actor_username or "").strip().lower()
  with _get_conn() as conn:
    row = conn.execute(
        "SELECT exam_code_id, created_by FROM teacher_exams WHERE exam_code_id = ?",
        (code,),
    ).fetchone()
    if not row:
      return {"status": "error", "code": 404, "message": f"Không tìm thấy phòng thi '{code}'."}
    owner = str(row["created_by"] or "").strip().lower()
    if not is_admin and (not actor or owner != actor):
      return {
          "status": "error",
          "code": 403,
          "message": "Bạn không có quyền công bố điểm cho phòng thi của giáo viên khác.",
      }
    conn.execute(
        "UPDATE teacher_exams SET scores_released = 1 WHERE exam_code_id = ?",
        (code,),
    )
    conn.commit()
  return {
      "status": "ok",
      "exam_code_id": code,
      "scores_released": True,
      "message": f"Đã mở khóa công bố điểm & đáp án cho phòng thi {code}.",
  }


def _ensure_teacher_classes_table(conn):
  conn.execute(
      """
      CREATE TABLE IF NOT EXISTS teacher_classes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_username TEXT NOT NULL,
        class_name TEXT NOT NULL,
        students_json TEXT NOT NULL,
        student_count INTEGER NOT NULL DEFAULT 0,
        updated_at TEXT NOT NULL,
        archived_students_json TEXT NOT NULL DEFAULT '[]',
        UNIQUE(owner_username, class_name)
      )
      """
  )
  try:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(teacher_classes)").fetchall()}
    if "archived_students_json" not in cols:
      conn.execute("ALTER TABLE teacher_classes ADD COLUMN archived_students_json TEXT NOT NULL DEFAULT '[]'")
  except Exception:
    pass


def _norm_class_key(class_name: str) -> str:
  nfc = unicodedata.normalize("NFC", str(class_name or "").strip())
  return re.sub(r"\s+", "", nfc).upper()


def _new_student_uid() -> str:
  return "stu_" + uuid.uuid4().hex[:10]


def _parse_roster_input(students_input) -> list[dict]:
  """Parse danh sách học sinh từ list dict hoặc chuỗi dán từ Excel, giữ student_uid cố định."""
  parsed: list[dict] = []
  seen_uids: set[str] = set()

  def _add_item(sbd_val: str, name_val: str, note_val: str = "", uid_val: str = "", dob_val: str = ""):
    sbd = re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(sbd_val or "").strip()))
    name = re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(name_val or "").strip()))
    note = re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(note_val or "").strip()))
    dob = re.sub(r"\s+", " ", str(dob_val or "").strip())
    if not name:
      return
    name_l = name.lower()
    sbd_l = sbd.lower()
    if name_l in ("họ và tên", "ho va ten", "họ tên", "ho ten", "ten", "name"):
      return
    if sbd_l in ("sbd", "stt", "mã hs", "ma hs") and len(name) < 20 and "tên" in name_l:
      return
    uid = str(uid_val or "").strip() or _new_student_uid()
    while uid in seen_uids:
      uid = _new_student_uid()
    seen_uids.add(uid)
    item = {"student_uid": uid, "sbd": sbd, "student_name": name, "note": note}
    if dob:
      item["dob"] = dob
    parsed.append(item)

  if isinstance(students_input, list):
    for item in students_input:
      if isinstance(item, dict):
        _add_item(
            item.get("sbd") or item.get("student_sbd") or "",
            item.get("student_name") or item.get("name") or item.get("ho_ten") or "",
            item.get("note") or item.get("ghi_chu") or "",
            item.get("student_uid") or item.get("uid") or "",
            item.get("dob") or item.get("ngay_sinh") or "",
        )
      elif isinstance(item, str) and item.strip():
        for row in _parse_roster_input(item):
          _add_item(row["sbd"], row["student_name"], row.get("note", ""), row.get("student_uid", ""))
    return parsed

  raw_text = str(students_input or "").strip()
  if not raw_text:
    return []

  for raw_line in raw_text.splitlines():
    line = raw_line.strip()
    if not line:
      continue
    if "\t" in line:
      parts = [p.strip() for p in line.split("\t") if p.strip()]
    elif ";" in line:
      parts = [p.strip() for p in line.split(";") if p.strip()]
    elif "," in line:
      parts = [p.strip() for p in line.split(",") if p.strip()]
    elif "|" in line:
      parts = [p.strip() for p in line.split("|") if p.strip()]
    else:
      m_prefix = re.match(r"^([A-Za-z0-9._-]{1,15})\s+[-–:]?\s*(.+)$", line)
      if m_prefix and any(ch.isdigit() for ch in m_prefix.group(1)):
        parts = [m_prefix.group(1).strip(), m_prefix.group(2).strip()]
      else:
        parts = [line]

    if len(parts) >= 3 and parts[0].isdigit() and len(parts[0]) <= 3:
      _add_item(parts[1], parts[2])
    elif len(parts) >= 2:
      _add_item(parts[0], parts[1])
    elif len(parts) == 1:
      _add_item("", parts[0])
  return parsed


def _format_excel_cell(cell_val, num_fmt: str = "") -> str:
  if cell_val is None:
    return ""
  if isinstance(cell_val, (int, float)) and not isinstance(cell_val, bool):
    if isinstance(cell_val, float) and cell_val.is_integer():
      int_val = int(cell_val)
      fmt = str(num_fmt or "").strip()
      if fmt and set(fmt) <= {"0"} and len(fmt) >= 2:
        return str(int_val).zfill(len(fmt))
      return str(int_val)
    if isinstance(cell_val, int):
      fmt = str(num_fmt or "").strip()
      if fmt and set(fmt) <= {"0"} and len(fmt) >= 2:
        return str(cell_val).zfill(len(fmt))
      return str(cell_val)
  return unicodedata.normalize("NFC", str(cell_val).strip())


def _extract_clean_class_name(title_rows: list[list[str]], sheet_name: str, base_filename: str) -> str:
  """Trích xuất tên lớp gọn (VD: 10A1) từ tiêu đề đầu trang, tên sheet (Lop_10A1) hoặc tên tệp."""
  pat = re.compile(r"\b(\d{1,2}\s*[A-Za-zÀ-ỹ]{1,4}\s*\d{0,3})\b")
  candidates = []
  for r in title_rows:
    for c in r:
      if c and c.strip():
        candidates.append(c.strip())
  if sheet_name:
    candidates.append(sheet_name.replace("_", " "))
  if base_filename:
    candidates.append(base_filename.replace("_", " "))
  for cand in candidates:
    m = pat.search(cand)
    if m:
      cleaned = re.sub(r"\s+", "", m.group(1)).upper()
      if any(ch.isalpha() for ch in cleaned):
        return cleaned
  return sheet_name or base_filename or "LopMoi"


def _is_junk_roster_row(text_cells: list[str]) -> bool:
  joined = " ".join(c for c in text_cells if c).strip()
  if not joined:
    return True
  norm_j = _norm_text(joined)
  junk_prefixes = (
      "tong cong", "tong so", "si so", "ky ten", "gvcn", "giao vien chu nhiem",
      "nguoi lap bieu", "hieu truong", "danh sach hoc sinh", "cong hoa xa hoi",
      "doc lap - tu do", "so gd", "truong th",
  )
  if any(norm_j.startswith(p) for p in junk_prefixes):
    return True
  if re.search(r"\bngay\s+\d{1,2}\s+thang\s+\d{1,2}\s+nam\s+\d{4}\b", norm_j):
    return True
  if norm_j in ("ho va ten", "ho ten", "ten hoc sinh", "stt"):
    return True
  return False


def parse_teacher_class_excel(
    file_bytes: bytes,
    filename: str = "",
    manual_mapping: dict | None = None,
) -> dict:
  """Quét tất cả sheet Excel/CSV (tối đa 25 dòng đầu), lọc dòng rác, bảo vệ cột nhạy cảm, trả dữ liệu xem trước."""
  if not file_bytes:
    return {"status": "error", "code": 400, "message": "Tệp tải lên đang trống."}
  ext = os.path.splitext(str(filename or "").strip().lower())[1]
  base_name = unicodedata.normalize("NFC", re.sub(r"\.[^.]+$", "", str(filename or "").strip())) or "LopMoi"
  sheet_tables: list[tuple[str, list[list[str]]]] = []

  if ext == ".csv":
    text = None
    for enc in ("utf-8-sig", "utf-8", "cp1258", "latin-1"):
      try:
        text = file_bytes.decode(enc)
        break
      except Exception:
        continue
    if text is None:
      return {"status": "error", "code": 400, "message": "Không giải mã được tệp CSV."}
    import csv
    sample = text[:2048]
    delim = ";" if sample.count(";") > sample.count(",") else ("\t" if sample.count("\t") > sample.count(",") else ",")
    csv_rows = [[unicodedata.normalize("NFC", str(c or "").strip()) for c in r] for r in csv.reader(io.StringIO(text), delimiter=delim)]
    sheet_tables.append((base_name, csv_rows))
  elif ext in (".xlsx", ".xlsm", ".xltx"):
    try:
      wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True, read_only=False)
      for sname in wb.sheetnames:
        ws = wb[sname]
        s_rows = []
        for r in ws.iter_rows():
          s_rows.append([_format_excel_cell(c.value, getattr(c, "number_format", "")) for c in r])
        sheet_tables.append((unicodedata.normalize("NFC", str(sname).strip()), s_rows))
      wb.close()
    except Exception as e:
      return {"status": "error", "code": 400, "message": f"Không đọc được tệp Excel (.xlsx): {e}"}
  elif ext == ".xls":
    try:
      xl = pd.ExcelFile(io.BytesIO(file_bytes))
      for sname in xl.sheet_names:
        df = xl.parse(sname, dtype=str).fillna("")
        s_rows = [[unicodedata.normalize("NFC", str(c).strip()) for c in df.columns.tolist()]]
        for _, r in df.iterrows():
          s_rows.append([unicodedata.normalize("NFC", str(v).strip()) for v in r.tolist()])
        sheet_tables.append((unicodedata.normalize("NFC", str(sname).strip()), s_rows))
    except Exception:
      return {
          "status": "error",
          "code": 400,
          "message": "Tệp .xls định dạng cũ chưa được hỗ trợ trực tiếp. Vui lòng mở tệp trên Excel, chọn Lưu lại thành tệp .xlsx rồi tải lên.",
      }
  else:
    return {"status": "error", "code": 400, "message": "Chỉ hỗ trợ tệp .xlsx, .xlsm, .xltx, .csv (hoặc lưu .xls sang .xlsx)."}

  non_roster_sheet_kw = ("tong quan", "thong ke", "bieu do", "huong dan", "summary", "overview", "guide")
  sensitive_kw = ("sdt", "so dien thoai", "dien thoai", "dia chi", "cccd", "cmnd", "dan toc", "ton giao", "email", "diem")
  keep_dob = bool((manual_mapping or {}).get("keep_dob", False))
  keep_note = bool((manual_mapping or {}).get("keep_note", False))

  parsed_classes: dict[str, dict] = {}
  all_ignored_cols: list[str] = []
  all_mapped_cols: set[str] = {"STT", "Họ và tên"}
  needs_mapping_sheets: list[dict] = []

  for sname, raw_rows in sheet_tables:
    rows = [r for r in raw_rows if any(c.strip() for c in r)]
    if not rows:
      continue
    sname_norm = _norm_text(sname)
    is_meta_sheet = any(kw in sname_norm for kw in non_roster_sheet_kw)

    header_idx = -1
    stt_col = sbd_col = name_col = ln_col = fn_col = cls_col = dob_col = note_col = -1

    if manual_mapping and isinstance(manual_mapping.get("name_col"), int):
      header_idx = max(0, int(manual_mapping.get("header_row", 0)))
      name_col = int(manual_mapping["name_col"])
      sbd_col = int(manual_mapping["sbd_col"]) if str(manual_mapping.get("sbd_col", "")).lstrip("-").isdigit() else -1
      cls_col = int(manual_mapping["class_col"]) if str(manual_mapping.get("class_col", "")).lstrip("-").isdigit() else -1
      dob_col = int(manual_mapping["dob_col"]) if str(manual_mapping.get("dob_col", "")).lstrip("-").isdigit() else -1
      note_col = int(manual_mapping["note_col"]) if str(manual_mapping.get("note_col", "")).lstrip("-").isdigit() else -1
    else:
      for idx, r in enumerate(rows[:25]):
        hdrs = [_norm_text(c) for c in r]
        t_stt = t_sbd = t_name = t_ln = t_fn = t_cls = t_dob = t_note = -1
        for ci, h in enumerate(hdrs):
          if not h:
            continue
          if t_stt < 0 and h in ("stt", "tt", "so tt", "so thu tu"):
            t_stt = ci
          elif t_sbd < 0 and h in ("sbd", "so bao danh", "ma hs", "ma hoc sinh", "so bd", "ma dinh danh"):
            t_sbd = ci
          elif t_name < 0 and h in ("ho va ten", "ho ten", "ho & ten", "hoc sinh", "ten hoc sinh", "name", "full name"):
            t_name = ci
          elif t_ln < 0 and h in ("ho", "ho dem", "ho lot"):
            t_ln = ci
          elif t_fn < 0 and h in ("ten", "first name"):
            t_fn = ci
          elif t_cls < 0 and h in ("lop", "ten lop", "khoi/lop", "khoi lop", "class"):
            t_cls = ci
          elif t_dob < 0 and h in ("ngay sinh", "sinh nhat", "dob", "ngay/thang/nam sinh"):
            t_dob = ci
          elif t_note < 0 and h in ("ghi chu", "note", "notes", "chu thich"):
            t_note = ci
        if t_name >= 0 or (t_ln >= 0 and t_fn >= 0):
          header_idx = idx
          stt_col, sbd_col, name_col, ln_col, fn_col, cls_col, dob_col, note_col = (
              t_stt, t_sbd, t_name, t_ln, t_fn, t_cls, t_dob, t_note
          )
          for raw_c in r:
            cn = _norm_text(raw_c)
            if not cn:
              continue
            if any(sk in cn for sk in sensitive_kw) or cn in ("ghi chu", "note", "notes", "chu thich"):
              if raw_c.strip() not in all_ignored_cols:
                all_ignored_cols.append(raw_c.strip())
          break

    if header_idx < 0:
      if not is_meta_sheet:
        needs_mapping_sheets.append({
            "sheet_name": sname,
            "raw_rows": rows[:10],
        })
      continue

    if sbd_col >= 0:
      all_mapped_cols.add("SBD / Mã HS")
    if cls_col >= 0:
      all_mapped_cols.add("Lớp")
    if dob_col >= 0 and keep_dob:
      all_mapped_cols.add("Ngày sinh")
    if note_col >= 0 and keep_note:
      all_mapped_cols.add("Ghi chú")

    data_rows = rows[header_idx + 1:]
    junk_cnt = header_idx

    for r in data_rows:
      def _cell(ci: int) -> str:
        return r[ci].strip() if 0 <= ci < len(r) else ""

      if _is_junk_roster_row(r):
        junk_cnt += 1
        continue

      stu_name = _cell(name_col) if name_col >= 0 else f"{_cell(ln_col)} {_cell(fn_col)}".strip()
      stu_name = re.sub(r"\s+", " ", stu_name).strip()
      if not stu_name or _norm_text(stu_name) in ("ho va ten", "ho ten", "ten", "hoc sinh"):
        junk_cnt += 1
        continue

      stu_cls = re.sub(r"\s+", " ", _cell(cls_col)).strip() if cls_col >= 0 else ""
      default_cls_name = _extract_clean_class_name(rows[:header_idx], sname, base_name)
      target_cls_name = stu_cls or default_cls_name
      cls_key = _norm_class_key(target_cls_name)
      if cls_key not in parsed_classes:
        parsed_classes[cls_key] = {
            "class_name": target_cls_name,
            "sheet_name": sname,
            "default_selected": not is_meta_sheet,
            "filtered_junk_count": junk_cnt,
            "students": [],
        }

      stu_sbd = _cell(sbd_col) if sbd_col >= 0 else ""
      stu_dob = _cell(dob_col) if (dob_col >= 0 and keep_dob) else ""
      stu_note = _cell(note_col) if (note_col >= 0 and keep_note) else ""
      parsed_classes[cls_key]["students"].append({
          "student_uid": _new_student_uid(),
          "sbd": stu_sbd,
          "student_name": stu_name,
          "dob": stu_dob,
          "note": stu_note,
      })

  if not parsed_classes and needs_mapping_sheets:
    return {
        "status": "needs_mapping",
        "code": 200,
        "message": "Chưa nhận diện chắc cột Họ và tên trong 25 dòng đầu. Vui lòng chọn đúng dòng tiêu đề và cột Họ và tên.",
        "needs_mapping_sheets": needs_mapping_sheets,
        "classes": [],
        "students": [],
    }

  class_list = []
  for c_obj in parsed_classes.values():
    stus = c_obj["students"]
    if not stus:
      continue
    name_counts: dict[str, int] = {}
    for s in stus:
      nk = _norm_text(s["student_name"])
      name_counts[nk] = name_counts.get(nk, 0) + 1
    dup_names = sorted({s["student_name"] for s in stus if name_counts.get(_norm_text(s["student_name"]), 0) > 1})
    if is_meta_sheet or len(stus) < 2 and any(kw in _norm_text(c_obj["sheet_name"]) for kw in non_roster_sheet_kw):
      c_obj["default_selected"] = False
    c_obj["student_count"] = len(stus)
    c_obj["duplicate_names"] = dup_names
    c_obj["preview_first_5"] = stus[:5]
    c_obj["preview_last_2"] = stus[-2:] if len(stus) > 5 else []
    class_list.append(c_obj)

  if not class_list:
    return {"status": "error", "code": 400, "message": "Không trích xuất được danh sách học sinh hợp lệ từ tệp."}

  first_sel = next((c for c in class_list if c["default_selected"]), class_list[0])
  total_stu = sum(c["student_count"] for c in class_list if c["default_selected"])
  return {
      "status": "ok",
      "classes": class_list,
      "mapped_columns": sorted(all_mapped_cols),
      "ignored_columns": all_ignored_cols,
      "students": first_sel["students"],
      "count": total_stu,
      "message": f"Đã quét {len(class_list)} lớp ({total_stu} học sinh). Vui lòng kiểm tra trước khi lưu.",
  }


def list_teacher_classes(created_by: str = "", is_admin: bool = False) -> dict:
  init_sqlite()
  owner = str(created_by or "").strip().lower()
  if not is_admin and not owner:
    return {"status": "ok", "classes": []}
  with _get_conn() as conn:
    _ensure_teacher_classes_table(conn)
    if is_admin:
      rows = conn.execute(
          "SELECT id, owner_username, class_name, students_json, student_count, updated_at, COALESCE(archived_students_json, '[]') AS archived_students_json FROM teacher_classes ORDER BY class_name ASC"
      ).fetchall()
    else:
      rows = conn.execute(
          "SELECT id, owner_username, class_name, students_json, student_count, updated_at, COALESCE(archived_students_json, '[]') AS archived_students_json FROM teacher_classes WHERE LOWER(TRIM(owner_username)) = ? ORDER BY class_name ASC",
          (owner,),
      ).fetchall()
  classes = []
  for r in rows:
    try:
      students = json.loads(r["students_json"] or "[]")
    except Exception:
      students = []
    changed_uid = False
    for s in students:
      if isinstance(s, dict) and not s.get("student_uid"):
        s["student_uid"] = _new_student_uid()
        changed_uid = True
    if changed_uid:
      try:
        with _get_conn() as conn_u:
          conn_u.execute("UPDATE teacher_classes SET students_json = ? WHERE id = ?", (json.dumps(students, ensure_ascii=False), r["id"]))
          conn_u.commit()
      except Exception:
        pass
    classes.append({
        "id": r["id"],
        "owner_username": r["owner_username"],
        "class_name": r["class_name"],
        "student_count": len(students) if students else int(r["student_count"] or 0),
        "students": students,
        "updated_at": r["updated_at"],
    })
  return {"status": "ok", "classes": classes}


def upsert_teacher_class(
    class_name: str,
    students_input,
    expected_count: int | None = None,
    created_by: str = "giaovien",
    mode: str = "replace",
) -> dict:
  init_sqlite()
  cls_clean = re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(class_name or "").strip()))
  if not cls_clean:
    return {"status": "error", "code": 400, "message": "Vui lòng nhập tên lớp (ví dụ: 10A1)."}
  owner = str(created_by or "giaovien").strip().lower() or "giaovien"
  incoming_students = _parse_roster_input(students_input)
  if not incoming_students and (expected_count is None or int(expected_count or 0) <= 0):
    return {
        "status": "error",
        "code": 400,
        "message": "Vui lòng nhập danh sách học sinh (Họ và tên hợp lệ).",
    }
  save_mode = "append" if str(mode or "").strip().lower() == "append" else "replace"
  now_iso = datetime.now(timezone.utc).isoformat()
  with _get_conn() as conn:
    _ensure_teacher_classes_table(conn)
    existing = conn.execute(
        "SELECT id, class_name, students_json, COALESCE(archived_students_json, '[]') AS archived_students_json FROM teacher_classes WHERE LOWER(TRIM(owner_username)) = ?",
        (owner,),
    ).fetchall()
    target_key = _norm_class_key(cls_clean)
    matched_row = next((r for r in existing if _norm_class_key(r["class_name"]) == target_key), None)
    matched_name = matched_row["class_name"] if matched_row else cls_clean

    old_students = []
    archived_students = []
    if matched_row:
      try:
        old_students = json.loads(matched_row["students_json"] or "[]")
      except Exception:
        old_students = []
      try:
        archived_students = json.loads(matched_row["archived_students_json"] or "[]")
      except Exception:
        archived_students = []

    old_by_uid = {str(s.get("student_uid") or ""): s for s in old_students if isinstance(s, dict) and s.get("student_uid")}
    old_by_name = {_norm_text(s.get("student_name") or ""): s for s in old_students if isinstance(s, dict)}

    if save_mode == "append" and old_students:
      final_students = list(old_students)
      existing_uids = {str(s.get("student_uid") or "") for s in final_students}
      existing_names = {_norm_text(s.get("student_name") or "") for s in final_students}
      for inc in incoming_students:
        inc_uid = str(inc.get("student_uid") or "")
        inc_name_n = _norm_text(inc.get("student_name") or "")
        if (inc_uid and inc_uid in existing_uids) or (inc_name_n and inc_name_n in existing_names):
          continue
        final_students.append(inc)
        existing_uids.add(inc_uid)
        existing_names.add(inc_name_n)
    else:
      final_students = []
      kept_uids: set[str] = set()
      for inc in incoming_students:
        inc_uid = str(inc.get("student_uid") or "")
        inc_name_n = _norm_text(inc.get("student_name") or "")
        if inc_uid in old_by_uid:
          kept_uids.add(inc_uid)
        elif inc_name_n in old_by_name and old_by_name[inc_name_n].get("student_uid") not in kept_uids:
          inc["student_uid"] = old_by_name[inc_name_n]["student_uid"]
          kept_uids.add(inc["student_uid"])
        final_students.append(inc)
      for old_s in old_students:
        ouid = str(old_s.get("student_uid") or "")
        if ouid and ouid not in kept_uids:
          if not any(a.get("student_uid") == ouid for a in archived_students):
            archived_students.append({**old_s, "archived_at": now_iso})

    cnt = len(final_students) if final_students else max(0, int(expected_count or 0))
    conn.execute(
        """
        INSERT INTO teacher_classes (owner_username, class_name, students_json, student_count, updated_at, archived_students_json)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(owner_username, class_name) DO UPDATE SET
          students_json = excluded.students_json,
          student_count = excluded.student_count,
          updated_at = excluded.updated_at,
          archived_students_json = excluded.archived_students_json
        """,
        (owner, matched_name, json.dumps(final_students, ensure_ascii=False), cnt, now_iso, json.dumps(archived_students, ensure_ascii=False)),
    )
    conn.commit()
  return {
      "status": "ok",
      "class_name": matched_name,
      "student_count": cnt,
      "students": final_students,
      "message": f"Đã lưu danh sách lớp {matched_name} ({cnt} học sinh).",
  }


def delete_teacher_class(class_name: str, created_by: str = "", is_admin: bool = False) -> dict:
  init_sqlite()
  cls_key = _norm_class_key(class_name)
  owner = str(created_by or "").strip().lower()
  if not cls_key:
    return {"status": "error", "code": 400, "message": "Thiếu tên lớp cần xóa."}
  with _get_conn() as conn:
    _ensure_teacher_classes_table(conn)
    if is_admin:
      rows = conn.execute("SELECT id, class_name FROM teacher_classes").fetchall()
    else:
      rows = conn.execute(
          "SELECT id, class_name FROM teacher_classes WHERE LOWER(TRIM(owner_username)) = ?",
          (owner,),
      ).fetchall()
    ids = [r["id"] for r in rows if _norm_class_key(r["class_name"]) == cls_key]
    if not ids:
      return {"status": "error", "code": 404, "message": f"Không tìm thấy lớp '{class_name}'."}
    conn.executemany("DELETE FROM teacher_classes WHERE id = ?", [(i,) for i in ids])
    conn.commit()
  return {"status": "ok", "message": f"Đã xóa lớp {class_name}."}


def _classify_score_rank(score) -> str:
  if score is None or score == "":
    return ""
  try:
    val = float(score)
  except Exception:
    return ""
  if val >= 8.0:
    return "Giỏi"
  if val >= 6.5:
    return "Khá"
  if val >= 5.0:
    return "Trung bình"
  if val >= 3.5:
    return "Yếu"
  return "Kém"


def _format_dt_vn(iso_str: str) -> str:
  raw = str(iso_str or "").strip()
  if not raw:
    return ""
  try:
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if dt.tzinfo is None:
      dt = dt.replace(tzinfo=timezone.utc)
    vn_dt = dt.astimezone(timezone(timedelta(hours=7)))
    return vn_dt.strftime("%d/%m/%Y %H:%M")
  except Exception:
    return raw[:16]


def _dedupe_submissions(subs: list[dict]) -> list[dict]:
  """Gộp nhiều lượt của cùng 1 học sinh: ưu tiên đã nộp và lần nộp mới nhất."""
  best_by_key: dict[tuple[str, str], dict] = {}
  order_keys: list[tuple[str, str]] = []

  def _rank_tuple(item: dict):
    st = str(item.get("status") or "")
    is_done = 2 if st == "submitted" else (1 if st in ("in_progress", "waiting_approval") else 0)
    dt_str = str(item.get("submitted_at") or item.get("started_at") or "")
    row_id = int(item.get("id") or 0)
    return (is_done, dt_str, row_id)

  for s in subs:
    ec = str(s.get("exam_code_id") or "").strip().upper()
    uid_k = str(s.get("student_uid") or "").strip()
    cls_k = _norm_class_key(s.get("student_class") or "")
    sbd_k = re.sub(r"\s+", "", str(s.get("student_sbd") or "").strip()).lower()
    name_k = _norm_text(s.get("student_name") or "")
    stu_k = f"uid:{uid_k}" if uid_k else (f"{cls_k}|sbd:{sbd_k}" if sbd_k else f"{cls_k}|name:{name_k}")
    full_k = (ec, stu_k)
    if full_k not in best_by_key:
      best_by_key[full_k] = s
      order_keys.append(full_k)
    else:
      if _rank_tuple(s) > _rank_tuple(best_by_key[full_k]):
        best_by_key[full_k] = s

  return [best_by_key[k] for k in order_keys]


def _compute_score_stats(rows: list[dict], roster_size: int | None = None) -> dict:
  submitted_rows = [r for r in rows if r.get("status") == "submitted"]
  in_prog_rows = [r for r in rows if r.get("status") == "in_progress"]
  not_started_rows = [r for r in rows if r.get("status") == "not_started"]

  scores = []
  for r in submitted_rows:
    try:
      scores.append(float(r.get("score_10") or 0.0))
    except Exception:
      pass

  dist_order = ["Kém", "Yếu", "Trung bình", "Khá", "Giỏi"]
  dist_ranges = {
      "Kém": "< 3,5",
      "Yếu": "3,5 – 4,9",
      "Trung bình": "5,0 – 6,4",
      "Khá": "6,5 – 7,9",
      "Giỏi": "8,0 – 10",
  }
  dist_map = {k: [] for k in dist_order}
  for r in submitted_rows:
    rk = r.get("rank") or _classify_score_rank(r.get("score_10"))
    if rk in dist_map:
      dist_map[rk].append({
          "student_name": r.get("student_name") or "",
          "student_sbd": r.get("student_sbd") or "",
          "student_class": r.get("student_class") or "",
          "score_10": r.get("score_10"),
      })

  effective_roster = roster_size if (roster_size is not None and roster_size > 0) else len(rows)
  not_started_cnt = len(not_started_rows)
  if roster_size is not None and roster_size > 0 and not not_started_rows:
    not_started_cnt = max(0, roster_size - len(submitted_rows) - len(in_prog_rows))
    effective_roster = max(roster_size, len(submitted_rows) + len(in_prog_rows))

  avg_score = round(sum(scores) / len(scores), 2) if scores else None
  return {
      "roster_size": effective_roster,
      "total_entries": len(rows),
      "submitted_count": len(submitted_rows),
      "in_progress_count": len(in_prog_rows),
      "not_started_count": not_started_cnt,
      "avg_score": avg_score,
      "max_score": max(scores) if scores else None,
      "min_score": min(scores) if scores else None,
      "score_distribution": [
          {"label": k, "range": dist_ranges[k], "count": len(dist_map[k]), "students": dist_map[k]}
          for k in dist_order
      ],
  }


def list_teacher_exams_and_submissions(
    exam_code_id: str = "",
    limit: int = 30,
    created_by: str = "",
    is_admin: bool = False,
    class_name: str = "",
) -> dict:
  init_sqlite()
  filter_code = (exam_code_id or "").strip().upper()
  filter_class_raw = str(class_name or "").strip()
  filter_class_key = _norm_class_key(filter_class_raw)
  owner = str(created_by or "").strip().lower()
  if not is_admin and not owner:
    return {
        "status": "ok",
        "exams": [],
        "submissions": [],
        "classes": [],
        "available_classes": [],
        "stats": _compute_score_stats([]),
    }

  with _get_conn() as conn:
    _ensure_teacher_classes_table(conn)
    _ensure_exam_submission_cols(conn)
    if is_admin:
      exam_rows = conn.execute(
          "SELECT exam_code_id, title, created_by, duration_minutes, webhook_url, config_json, papers_json, created_at, scores_released FROM teacher_exams ORDER BY created_at DESC LIMIT ?",
          (limit,),
      ).fetchall()
      counts_rows = conn.execute(
          "SELECT exam_code_id, status, COUNT(*) AS cnt FROM exam_submissions WHERE status IN ('in_progress', 'waiting_approval', 'submitted') GROUP BY exam_code_id, status"
      ).fetchall()
      class_rows = conn.execute(
          "SELECT id, owner_username, class_name, students_json, student_count, updated_at FROM teacher_classes ORDER BY class_name ASC"
      ).fetchall()
    else:
      exam_rows = conn.execute(
          "SELECT exam_code_id, title, created_by, duration_minutes, webhook_url, config_json, papers_json, created_at, scores_released FROM teacher_exams WHERE LOWER(TRIM(created_by)) = ? ORDER BY created_at DESC LIMIT ?",
          (owner, limit),
      ).fetchall()
      counts_rows = conn.execute(
          """
          SELECT s.exam_code_id, s.status, COUNT(*) AS cnt
          FROM exam_submissions s
          INNER JOIN teacher_exams e ON s.exam_code_id = e.exam_code_id
          WHERE LOWER(TRIM(e.created_by)) = ? AND s.status IN ('in_progress', 'waiting_approval', 'submitted')
          GROUP BY s.exam_code_id, s.status
          """,
          (owner,),
      ).fetchall()
      class_rows = conn.execute(
          "SELECT id, owner_username, class_name, students_json, student_count, updated_at FROM teacher_classes WHERE LOWER(TRIM(owner_username)) = ? ORDER BY class_name ASC",
          (owner,),
      ).fetchall()

    counts_by_exam: dict[str, dict[str, int]] = {}
    for cr in counts_rows:
      ec = str(cr["exam_code_id"] or "")
      d = counts_by_exam.setdefault(ec, {"in_progress": 0, "waiting_approval": 0, "submitted": 0})
      if cr["status"] == "in_progress":
        d["in_progress"] += int(cr["cnt"])
      elif cr["status"] == "waiting_approval":
        d["waiting_approval"] += int(cr["cnt"])
      else:
        d["submitted"] += int(cr["cnt"])

    exams = []
    for r in exam_rows:
      ec = r["exam_code_id"]
      papers = json.loads(r["papers_json"] or "[]")
      settings = _parse_exam_settings(r["config_json"], r["scores_released"])
      if settings.get("is_archived"):
        continue
      st_cnt = counts_by_exam.get(ec, {"in_progress": 0, "waiting_approval": 0, "submitted": 0})
      exams.append({
          "exam_code_id": ec,
          "title": r["title"],
          "created_by": r["created_by"],
          "duration_minutes": r["duration_minutes"],
          "webhook_url": r["webhook_url"] or "",
          "variant_codes": [p.get("variant_code") for p in papers],
          "question_count": len((papers or [{}])[0].get("questions", [])),
          "in_progress_count": st_cnt["in_progress"],
          "waiting_approval_count": st_cnt.get("waiting_approval", 0),
          "submitted_count": st_cnt["submitted"],
          "total_entries": st_cnt["in_progress"] + st_cnt.get("waiting_approval", 0) + st_cnt["submitted"],
          "created_at": r["created_at"],
          **settings,
      })

    sub_cols = (
        "s.id, s.exam_code_id, e.title AS exam_title, s.variant_code, "
        "s.student_name, s.student_class, s.student_sbd, COALESCE(s.student_uid, '') AS student_uid, s.status, "
        "s.score_10, s.correct_count, s.total_questions, s.started_at, s.submitted_at, "
        "COALESCE(s.tab_leave_count, 0) AS tab_leave_count, "
        "COALESCE(s.network_drop_count, 0) AS network_drop_count, "
        "COALESCE(s.reload_count, 0) AS reload_count, "
        "COALESCE(s.warning_cleared, 0) AS warning_cleared, "
        "COALESCE(s.is_late, 0) AS is_late, "
        "COALESCE(s.late_minutes, 0) AS late_minutes, "
        "COALESCE(s.student_class_text, '') AS student_class_text"
    )
    if is_admin:
      if filter_code:
        sub_rows = conn.execute(
            f"""
            SELECT {sub_cols}
            FROM exam_submissions s
            LEFT JOIN teacher_exams e ON s.exam_code_id = e.exam_code_id
            WHERE s.exam_code_id = ? AND s.status IN ('in_progress', 'waiting_approval', 'submitted')
            ORDER BY s.id DESC LIMIT 500
            """,
            (filter_code,),
        ).fetchall()
      else:
        sub_rows = conn.execute(
            f"""
            SELECT {sub_cols}
            FROM exam_submissions s
            LEFT JOIN teacher_exams e ON s.exam_code_id = e.exam_code_id
            WHERE s.status IN ('in_progress', 'waiting_approval', 'submitted')
            ORDER BY s.id DESC LIMIT 500
            """
        ).fetchall()
    else:
      if filter_code:
        sub_rows = conn.execute(
            f"""
            SELECT {sub_cols}
            FROM exam_submissions s
            INNER JOIN teacher_exams e ON s.exam_code_id = e.exam_code_id
            WHERE LOWER(TRIM(e.created_by)) = ? AND s.exam_code_id = ? AND s.status IN ('in_progress', 'waiting_approval', 'submitted')
            ORDER BY s.id DESC LIMIT 500
            """,
            (owner, filter_code),
        ).fetchall()
      else:
        sub_rows = conn.execute(
            f"""
            SELECT {sub_cols}
            FROM exam_submissions s
            INNER JOIN teacher_exams e ON s.exam_code_id = e.exam_code_id
            WHERE LOWER(TRIM(e.created_by)) = ? AND s.status IN ('in_progress', 'waiting_approval', 'submitted')
            ORDER BY s.id DESC LIMIT 500
            """,
            (owner,),
        ).fetchall()

  classes_list = []
  roster_by_key: dict[str, dict] = {}
  for cr in class_rows:
    try:
      stus = json.loads(cr["students_json"] or "[]")
    except Exception:
      stus = []
    c_obj = {
        "id": cr["id"],
        "class_name": cr["class_name"],
        "student_count": len(stus) if stus else int(cr["student_count"] or 0),
        "students": stus,
        "updated_at": cr["updated_at"],
    }
    classes_list.append(c_obj)
    roster_by_key[_norm_class_key(cr["class_name"])] = c_obj

  raw_subs = [dict(r) for r in sub_rows]
  deduped_subs = _dedupe_submissions(raw_subs)

  available_class_map: dict[str, str] = {}
  for c in classes_list:
    available_class_map[_norm_class_key(c["class_name"])] = c["class_name"]
  for s in deduped_subs:
    sc = str(s.get("student_class") or "").strip()
    if sc and _norm_class_key(sc) not in available_class_map:
      available_class_map[_norm_class_key(sc)] = sc

  for s in deduped_subs:
    st_raw = str(s.get("status") or "in_progress")
    is_done = st_raw == "submitted"
    s["status"] = st_raw if st_raw in ("in_progress", "waiting_approval", "submitted") else "submitted"
    s["tab_leave_count"] = int(s.get("tab_leave_count") or 0)
    s["network_drop_count"] = int(s.get("network_drop_count") or 0)
    s["reload_count"] = int(s.get("reload_count") or 0)
    s["rank"] = _classify_score_rank(s.get("score_10")) if is_done else ""
    s["submitted_at_vn"] = _format_dt_vn(s.get("submitted_at") or s.get("started_at") or "") if is_done else ""

  if filter_class_key:
    filtered_subs = [s for s in deduped_subs if _norm_class_key(s.get("student_class") or "") == filter_class_key]
  else:
    filtered_subs = deduped_subs

  roster_size = None
  if filter_class_key and filter_class_key in roster_by_key:
    roster_obj = roster_by_key[filter_class_key]
    roster_size = int(roster_obj.get("student_count") or 0)
    roster_students = roster_obj.get("students") or []
    if roster_students and (filter_code or len(exams) == 1):
      ref_exam = next((e for e in exams if e["exam_code_id"] == filter_code), exams[0] if len(exams) == 1 else None)
      ref_code = (ref_exam or {}).get("exam_code_id") or filter_code
      ref_title = (ref_exam or {}).get("title") or ""
      matched_sbds = {
          re.sub(r"\s+", "", str(s.get("student_sbd") or "").strip()).lower()
          for s in filtered_subs
          if str(s.get("student_sbd") or "").strip()
      }
      matched_names = {
          _norm_text(s.get("student_name") or "")
          for s in filtered_subs
          if str(s.get("student_name") or "").strip()
      }
      for stu in roster_students:
        s_sbd = str(stu.get("sbd") or "").strip()
        s_name = str(stu.get("student_name") or "").strip()
        sbd_l = re.sub(r"\s+", "", s_sbd).lower()
        name_l = _norm_text(s_name)
        if (sbd_l and sbd_l in matched_sbds) or (name_l and name_l in matched_names):
          continue
        filtered_subs.append({
            "id": 0,
            "exam_code_id": ref_code,
            "exam_title": ref_title,
            "variant_code": "—",
            "student_name": s_name,
            "student_class": roster_obj["class_name"],
            "student_sbd": s_sbd,
            "status": "not_started",
            "score_10": None,
            "correct_count": 0,
            "total_questions": 0,
            "started_at": "",
            "submitted_at": "",
            "submitted_at_vn": "",
            "tab_leave_count": 0,
            "rank": "",
        })

  stats = _compute_score_stats(filtered_subs, roster_size=roster_size)
  return {
      "status": "ok",
      "exams": exams,
      "submissions": filtered_subs,
      "classes": classes_list,
      "available_classes": sorted(available_class_map.values()),
      "stats": stats,
  }


def _safe_sheet_name(raw_name: str, used_names: set[str]) -> str:
  cleaned = re.sub(r"[\\/*?:\[\]]", "_", str(raw_name or "Sheet")).strip() or "Sheet"
  base = cleaned[:28]
  candidate = cleaned[:31]
  idx = 2
  while candidate.lower() in used_names:
    suffix = f"_{idx}"
    candidate = f"{base[:31 - len(suffix)]}{suffix}"
    idx += 1
  used_names.add(candidate.lower())
  return candidate


def _write_score_sheet_with_charts(
    ws,
    title_banner: str,
    rows: list[dict],
    stats: dict,
    meta_info: dict | None = None,
):
  """Ghi bảng điểm 11 cột định dạng chuẩn + nhúng 2 biểu đồ Excel thật (BarChart + PieChart)."""
  thin_side = Side(style="thin", color="CBD5E1")
  border_cell = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)
  hdr_fill = PatternFill("solid", fgColor="1E3A5F")
  hdr_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
  title_font = Font(name="Calibri", size=13, bold=True, color="0F172A")
  meta_font = Font(name="Calibri", size=10.5, bold=True, color="1E3A5F")
  sub_font = Font(name="Calibri", size=10, italic=True, color="475569")
  body_font = Font(name="Calibri", size=10.5, color="0F172A")

  status_styles = {
      "Đã nộp": (PatternFill("solid", fgColor="DCFCE7"), Font(name="Calibri", size=10.5, bold=True, color="166534")),
      "Đang làm": (PatternFill("solid", fgColor="FEF9C3"), Font(name="Calibri", size=10.5, bold=True, color="854D0E")),
      "Chưa thi": (PatternFill("solid", fgColor="FEE2E2"), Font(name="Calibri", size=10.5, bold=True, color="991B1B")),
  }

  meta = meta_info or {}
  cls_disp = str(meta.get("class_name") or "").strip() or "Tất cả lớp"
  room_disp = str(meta.get("exam_code_id") or "").strip() or "Tất cả phòng thi"
  variants_raw = meta.get("variant_codes") or sorted({
      str(r.get("variant_code") or "").strip()
      for r in rows
      if str(r.get("variant_code") or "").strip() not in ("", "—")
  })
  variants_disp = ", ".join(str(v) for v in variants_raw) if variants_raw else "—"

  ws["A1"] = title_banner
  ws["A1"].font = title_font
  ws["A2"] = (
      f"Tên lớp / Mã lớp: {cls_disp}  |  "
      f"Mã phòng thi: {room_disp}  |  "
      f"Sĩ số lớp: {stats.get('roster_size', 0)}  |  "
      f"Các mã đề đã phát: {variants_disp}"
  )
  ws["A2"].font = meta_font
  avg_disp = f"{stats['avg_score']:.2f}" if stats.get("avg_score") is not None else "—"
  ws["A3"] = (
      f"Đã nộp: {stats.get('submitted_count', 0)}  |  "
      f"Đang làm: {stats.get('in_progress_count', 0)}  |  "
      f"Chưa thi: {stats.get('not_started_count', 0)}  |  "
      f"Điểm trung bình: {avg_disp}"
  )
  ws["A3"].font = sub_font

  headers = [
      "STT",
      "SBD",
      "Họ và tên",
      "Lớp",
      "Mã đề của học sinh",
      "Trạng thái",
      "Thời gian nộp",
      "Số câu đúng",
      "Điểm (10)",
      "Xếp loại",
      "Số lần rời màn hình",
  ]
  hdr_row = 5
  for c_idx, h in enumerate(headers, start=1):
    cell = ws.cell(row=hdr_row, column=c_idx, value=h)
    cell.fill = hdr_fill
    cell.font = hdr_font
    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    cell.border = border_cell
  ws.row_dimensions[hdr_row].height = 28

  for idx, s in enumerate(rows, start=1):
    r_idx = hdr_row + idx
    st_code = s.get("status")
    if st_code == "not_started":
      st_label = "Chưa thi"
    elif st_code == "in_progress":
      st_label = "Đang làm"
    else:
      st_label = f"Nộp trễ ({int(s.get('late_minutes') or 1)} phút)" if s.get("is_late") else "Đúng hạn"

    is_done = st_code == "submitted"
    score_val = float(s.get("score_10")) if (is_done and s.get("score_10") is not None) else ""
    correct_str = f"{s.get('correct_count', 0)}/{s.get('total_questions', 0)}" if is_done else "—"
    time_str = s.get("submitted_at_vn") or (_format_dt_vn(s.get("submitted_at") or "") if is_done else "")
    rank_str = s.get("rank") or (_classify_score_rank(s.get("score_10")) if is_done else "")
    tab_leaves = int(s.get("tab_leave_count") or 0) if st_code != "not_started" else 0

    vals = [
        idx,
        s.get("student_sbd") or "",
        s.get("student_name") or "",
        s.get("student_class") or "",
        s.get("variant_code") or "—",
        st_label,
        time_str or "—",
        correct_str,
        score_val,
        rank_str or "—",
        tab_leaves,
    ]
    for c_idx, val in enumerate(vals, start=1):
      cell = ws.cell(row=r_idx, column=c_idx, value=val)
      cell.font = body_font
      cell.border = border_cell
      if c_idx in (1, 2, 4, 5, 6, 7, 8, 9, 10, 11):
        cell.alignment = Alignment(horizontal="center", vertical="center")
      else:
        cell.alignment = Alignment(horizontal="left", vertical="center")
      if c_idx == 9 and isinstance(val, float):
        cell.number_format = "0.00"
      if c_idx == 6 and st_label in status_styles:
        cell.fill, cell.font = status_styles[st_label]

  col_widths = [6, 12, 26, 11, 16, 13, 19, 13, 12, 14, 18]
  for c_idx, w in enumerate(col_widths, start=1):
    col_letter = openpyxl.utils.get_column_letter(c_idx)
    ws.column_dimensions[col_letter].width = w

  # Bảng dữ liệu phụ cho 2 biểu đồ tại cột M–N (thứ tự Kém -> Giỏi)
  ws.cell(row=5, column=13, value="Mức xếp loại").font = hdr_font
  ws.cell(row=5, column=13).fill = hdr_fill
  ws.cell(row=5, column=14, value="Số học sinh").font = hdr_font
  ws.cell(row=5, column=14).fill = hdr_fill
  dist_order = ["Kém", "Yếu", "Trung bình", "Khá", "Giỏi"]
  dist_ranges = {
      "Kém": "< 3,5",
      "Yếu": "3,5–4,9",
      "Trung bình": "5,0–6,4",
      "Khá": "6,5–7,9",
      "Giỏi": "8,0–10",
  }
  raw_dist = {d.get("label"): int(d.get("count") or 0) for d in (stats.get("score_distribution") or [])}
  ordered_dist = [(lbl, dist_ranges[lbl], raw_dist.get(lbl, 0)) for lbl in dist_order]
  for i, (lbl, rng, cnt) in enumerate(ordered_dist, start=6):
    ws.cell(row=i, column=13, value=f"{lbl} ({rng})").border = border_cell
    ws.cell(row=i, column=14, value=cnt).border = border_cell

  bar = BarChart()
  bar.type = "col"
  bar.style = 10
  bar.title = "Phổ điểm (Kém → Giỏi)"
  bar.y_axis.title = "Số học sinh"
  bar.x_axis.title = "Xếp loại"
  bar.legend = None
  bar_data = Reference(ws, min_col=14, min_row=5, max_row=5 + len(ordered_dist))
  bar_cats = Reference(ws, min_col=13, min_row=6, max_row=5 + len(ordered_dist))
  bar.add_data(bar_data, titles_from_data=True)
  bar.set_categories(bar_cats)
  bar.width = 15
  bar.height = 8.5
  ws.add_chart(bar, "M12")

  # Bảng dữ liệu phụ cho PieChart tại cột M–N dòng 30..33
  pie_hdr_row = 30
  ws.cell(row=pie_hdr_row, column=13, value="Trạng thái").font = hdr_font
  ws.cell(row=pie_hdr_row, column=13).fill = hdr_fill
  ws.cell(row=pie_hdr_row, column=14, value="Số lượng").font = hdr_font
  ws.cell(row=pie_hdr_row, column=14).fill = hdr_fill
  pie_items = [
      ("Đã nộp", int(stats.get("submitted_count") or 0)),
      ("Đang làm", int(stats.get("in_progress_count") or 0)),
      ("Chưa thi", int(stats.get("not_started_count") or 0)),
  ]
  for offset, (lbl, cnt) in enumerate(pie_items, start=1):
    ws.cell(row=pie_hdr_row + offset, column=13, value=lbl).border = border_cell
    ws.cell(row=pie_hdr_row + offset, column=14, value=cnt).border = border_cell

  pie = PieChart()
  pie.title = "Tỷ lệ hoàn thành bài thi"
  pie_data = Reference(ws, min_col=14, min_row=pie_hdr_row, max_row=pie_hdr_row + 3)
  pie_cats = Reference(ws, min_col=13, min_row=pie_hdr_row + 1, max_row=pie_hdr_row + 3)
  pie.add_data(pie_data, titles_from_data=True)
  pie.set_categories(pie_cats)
  pie.width = 15
  pie.height = 8.5
  ws.add_chart(pie, "M35")
  ws.column_dimensions["M"].width = 20
  ws.column_dimensions["N"].width = 13


def export_exam_scores_xlsx(
    exam_code_id: str = "",
    created_by: str = "",
    is_admin: bool = False,
    class_name: str = "",
) -> tuple[str, str]:
  init_sqlite()
  os.makedirs(EXPORTS_DIR, exist_ok=True)
  filter_code = (exam_code_id or "").strip().upper()
  filter_class = str(class_name or "").strip()

  data = list_teacher_exams_and_submissions(
      exam_code_id=filter_code,
      limit=50,
      created_by=created_by,
      is_admin=is_admin,
      class_name=filter_class,
  )
  subs = data.get("submissions") or []
  classes = data.get("classes") or []
  exams = data.get("exams") or []
  roster_by_key = {_norm_class_key(c["class_name"]): c for c in classes}
  exam_title_map = {e["exam_code_id"]: e.get("title") or "" for e in exams}
  exam_variants_map = {e["exam_code_id"]: e.get("variant_codes") or [] for e in exams}

  wb = openpyxl.Workbook()
  used_sheets: set[str] = set()

  if filter_code or filter_class:
    ws = wb.active
    sheet_label = f"{filter_class or 'TatCaLop'}_{filter_code or 'TatCaPhong'}"
    ws.title = _safe_sheet_name(sheet_label, used_sheets)
    banner_parts = []
    if filter_code:
      t_title = exam_title_map.get(filter_code, "")
      banner_parts.append(f"Phòng thi {filter_code}" + (f" ({t_title})" if t_title else ""))
    if filter_class:
      banner_parts.append(f"Lớp {filter_class}")
    banner = "BẢNG ĐIỂM — " + " · ".join(banner_parts)
    v_codes = exam_variants_map.get(filter_code, []) if filter_code else sorted({
        v for e in exams for v in (e.get("variant_codes") or []) if v
    })
    _write_score_sheet_with_charts(
        ws,
        banner,
        subs,
        data.get("stats") or _compute_score_stats(subs),
        meta_info={
            "class_name": filter_class or "Tất cả lớp",
            "exam_code_id": filter_code or "Tất cả phòng thi",
            "variant_codes": v_codes,
        },
    )
    slug_parts = [p for p in [filter_code.lower(), _norm_class_key(filter_class).lower()] if p]
    fname = f"bang_diem_{'_'.join(slug_parts)}.xlsx"
  else:
    # Xuất Tất cả: Sheet 1 = Tong_Hop_Chung + tách từng Sheet riêng cho mỗi (Phòng thi, Lớp)
    ws_sum = wb.active
    ws_sum.title = _safe_sheet_name("Tong_Hop_Chung", used_sheets)

    thin_side = Side(style="thin", color="CBD5E1")
    border_cell = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)
    hdr_fill = PatternFill("solid", fgColor="1E3A5F")
    hdr_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")

    ws_sum["A1"] = "TỔNG HỢP CHUNG CÁC PHÒNG THI & LỚP HỌC"
    ws_sum["A1"].font = Font(name="Calibri", size=13, bold=True, color="0F172A")
    sum_headers = ["STT", "Phòng thi", "Tiêu đề đề", "Lớp", "Sĩ số", "Đã nộp", "Đang làm", "Chưa thi", "Điểm TB", "Cao nhất", "Thấp nhất"]
    for c_idx, h in enumerate(sum_headers, start=1):
      cell = ws_sum.cell(row=3, column=c_idx, value=h)
      cell.fill = hdr_fill
      cell.font = hdr_font
      cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
      cell.border = border_cell

    groups: dict[tuple[str, str], list[dict]] = {}
    for s in subs:
      ec = str(s.get("exam_code_id") or "").strip().upper() or "CHUA_RO"
      cls = str(s.get("student_class") or "").strip() or "Chưa ghi lớp"
      groups.setdefault((ec, cls), []).append(s)

    if not groups:
      ws_sum.cell(row=4, column=1, value="Chưa có dữ liệu bài thi nào.")
    else:
      for idx, ((ec, cls), grp_rows) in enumerate(sorted(groups.items()), start=1):
        cls_key = _norm_class_key(cls)
        roster_obj = roster_by_key.get(cls_key)
        grp_with_missing = list(grp_rows)
        roster_sz = None
        if roster_obj and (roster_obj.get("students") or []):
          roster_sz = int(roster_obj.get("student_count") or 0)
          matched_sbds = {
              re.sub(r"\s+", "", str(x.get("student_sbd") or "").strip()).lower()
              for x in grp_with_missing
              if str(x.get("student_sbd") or "").strip()
          }
          matched_names = {
              _norm_text(x.get("student_name") or "")
              for x in grp_with_missing
              if str(x.get("student_name") or "").strip()
          }
          for stu in roster_obj["students"]:
            s_sbd = str(stu.get("sbd") or "").strip()
            s_name = str(stu.get("student_name") or "").strip()
            if (s_sbd and re.sub(r"\s+", "", s_sbd).lower() in matched_sbds) or (_norm_text(s_name) in matched_names):
              continue
            grp_with_missing.append({
                "id": 0,
                "exam_code_id": ec,
                "exam_title": exam_title_map.get(ec, ""),
                "variant_code": "—",
                "student_name": s_name,
                "student_class": roster_obj["class_name"],
                "student_sbd": s_sbd,
                "status": "not_started",
                "score_10": None,
                "correct_count": 0,
                "total_questions": 0,
                "submitted_at_vn": "",
                "tab_leave_count": 0,
                "rank": "",
            })
        grp_stats = _compute_score_stats(grp_with_missing, roster_size=roster_sz)
        r_idx = 3 + idx
        row_vals = [
            idx,
            ec,
            exam_title_map.get(ec, ""),
            cls,
            grp_stats["roster_size"],
            grp_stats["submitted_count"],
            grp_stats["in_progress_count"],
            grp_stats["not_started_count"],
            grp_stats["avg_score"] if grp_stats["avg_score"] is not None else "—",
            grp_stats["max_score"] if grp_stats["max_score"] is not None else "—",
            grp_stats["min_score"] if grp_stats["min_score"] is not None else "—",
        ]
        for c_idx, val in enumerate(row_vals, start=1):
          cell = ws_sum.cell(row=r_idx, column=c_idx, value=val)
          cell.border = border_cell
          cell.alignment = Alignment(horizontal="left" if c_idx == 3 else "center", vertical="center")
          if c_idx in (9, 10, 11) and isinstance(val, float):
            cell.number_format = "0.00"

        ws_detail = wb.create_sheet(title=_safe_sheet_name(f"{cls}_{ec}", used_sheets))
        _write_score_sheet_with_charts(
            ws_detail,
            f"BẢNG ĐIỂM — Phòng thi {ec} · Lớp {cls}",
            grp_with_missing,
            grp_stats,
            meta_info={
                "class_name": cls,
                "exam_code_id": ec,
                "variant_codes": exam_variants_map.get(ec, []),
            },
        )

    sum_widths = [6, 14, 30, 12, 10, 10, 11, 10, 11, 11, 11]
    for c_idx, w in enumerate(sum_widths, start=1):
      ws_sum.column_dimensions[openpyxl.utils.get_column_letter(c_idx)].width = w
    fname = "bang_diem_tat_ca_lop.xlsx"

  out_path = os.path.join(EXPORTS_DIR, fname)
  wb.save(out_path)
  return out_path, fname


def _img_src_to_data_uri(src: str) -> str:
  rel = str(src or "").replace("\\", "/").lstrip("/")
  if not rel:
    return ""
  full = os.path.join(BASE_DIR, rel)
  if not os.path.exists(full):
    return ""
  ext = os.path.splitext(full)[1].lower().lstrip(".")
  mime = "image/jpeg" if ext in ("jpg", "jpeg") else "image/png"
  try:
    with open(full, "rb") as f:
      b64 = base64.b64encode(f.read()).decode("ascii")
    return f"data:{mime};base64,{b64}"
  except Exception:
    return ""


def get_teacher_profile(username: str) -> dict:
  init_sqlite()
  uname = str(username or "giaovien").strip().lower() or "giaovien"
  key = f"teacher_profile_{uname}"
  with _get_conn() as conn:
    row = conn.execute(
        "SELECT value FROM system_settings WHERE key = ?", (key,)
    ).fetchone()
  if row and row["value"]:
    try:
      data = json.loads(row["value"])
      if isinstance(data, dict):
        return data
    except Exception:
      pass
  return {}


def save_teacher_profile(username: str, profile: dict) -> dict:
  init_sqlite()
  uname = str(username or "giaovien").strip().lower() or "giaovien"
  key = f"teacher_profile_{uname}"
  existing = get_teacher_profile(uname)
  prof_completed = 1 if int(profile.get("profile_completed", 1) or 0) else 0
  onb_val = profile.get("onboarding_done", existing.get("onboarding_done", 0))
  onb_done = 1 if int(onb_val or 0) else 0
  clean = {
      "salutation": str(profile.get("salutation") or "Thầy").strip() or "Thầy",
      "full_name": str(profile.get("full_name") or "").strip(),
      "age_group": str(profile.get("age_group") or "35_45").strip(),
      "teaching_level": str(profile.get("teaching_level") or "thpt").strip(),
      "default_grade": str(profile.get("default_grade") or "10").strip(),
      "theme": "dark" if str(profile.get("theme") or "").strip() == "dark" else "light",
      "font_size": "large" if str(profile.get("font_size") or "").strip() == "large" else "standard",
      "profile_completed": prof_completed,
      "onboarding_done": onb_done,
  }
  now_iso = datetime.now(timezone.utc).isoformat()
  with _get_conn() as conn:
    conn.execute(
        """
        INSERT INTO system_settings(key, value, updated_at)
        VALUES(?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
        """,
        (key, json.dumps(clean, ensure_ascii=False), now_iso),
    )
    conn.commit()
  return clean


def _format_exam_answer_cell(val) -> str:
  if isinstance(val, dict):
    ordered = [k for k in ("a", "b", "c", "d") if k in val]
    if not ordered:
      ordered = sorted(val.keys())
    return "".join("Đ" if val[k] else "S" for k in ordered)
  if val is None:
    return ""
  return str(val).strip()


def _build_combined_answer_matrix_html(title_text: str, papers: list[dict]) -> str:
  if not papers:
    return ""
  upper_title = html.escape((title_text or "ĐỀ KIỂM TRA VẬT LÝ").strip().upper())
  variant_maps: list[tuple[str, dict[int, str]]] = []
  max_q = 0
  for p in papers:
    v_code = str(p.get("variant_code", "101")).strip() or "101"
    rows = p.get("answer_key") or [
        {"no": q.get("no", i + 1), "correct_answer": q.get("correct_answer")}
        for i, q in enumerate(p.get("questions") or [])
    ]
    amap: dict[int, str] = {}
    for idx, item in enumerate(rows, start=1):
      try:
        q_no = int(item.get("no") or idx)
      except (TypeError, ValueError):
        q_no = idx
      amap[q_no] = _format_exam_answer_cell(item.get("correct_answer"))
      if q_no > max_q:
        max_q = q_no
    variant_maps.append((v_code, amap))

  if max_q <= 0:
    return ""

  head_cells = (
      '<th style="border:1px solid #000; padding:5px 8px; text-align:center; '
      'background:#f3f4f6; font-weight:700;"><u>Câu</u></th>'
      + "".join(
          f'<th style="border:1px solid #000; padding:5px 8px; text-align:center; '
          f'background:#f3f4f6; font-weight:700;"><u>{html.escape(vc)}</u></th>'
          for vc, _ in variant_maps
      )
  )
  body_rows = []
  for q_no in range(1, max_q + 1):
    tds = f'<td style="border:1px solid #000; padding:4px 8px; text-align:center; font-weight:700;">{q_no}</td>'
    tds += "".join(
        f'<td style="border:1px solid #000; padding:4px 8px; text-align:center;">{html.escape(amap.get(q_no, ""))}</td>'
        for _, amap in variant_maps
    )
    body_rows.append(f"<tr>{tds}</tr>")

  return (
      '<br clear="all" style="page-break-before:always" />'
      f'<h3 style="text-align:center; margin:0 0 12px; font-size:13pt;">ĐÁP ÁN {upper_title}</h3>'
      '<table style="width:100%; border-collapse:collapse; margin:0 auto; font-size:11pt;">'
      f"<thead><tr>{head_cells}</tr></thead>"
      f"<tbody>{''.join(body_rows)}</tbody>"
      "</table>"
  )


def build_exam_word_doc_bytes(
    title: str,
    duration_minutes: int,
    papers: list[dict],
    include_answers: bool = True,
    school_name: str = "",
    department_name: str = "",
) -> tuple[bytes, str]:
  """Build a Word-compatible (.doc) HTML bundle with embedded images and answer keys."""
  title_esc = html.escape(title or "Đề kiểm tra Vật lý")
  school_esc = html.escape(str(school_name or "").strip() or "SỞ GD&ĐT / TRƯỜNG")
  dept_esc = html.escape(str(department_name or "").strip() or "ĐỀ KIỂM TRA MÔN VẬT LÝ (SGK CÁNH DIỀU)")
  body_chunks = []
  for p_idx, paper in enumerate(papers):
    v_code = html.escape(str(paper.get("variant_code", "101")))
    if p_idx > 0:
      body_chunks.append('<br clear="all" style="page-break-before:always" />')
    body_chunks.append(
        f"""
        <table style="width:100%; border-collapse:collapse; margin-bottom:12px;">
          <tr>
            <td style="width:45%; text-align:center; vertical-align:top;">
              <strong>{school_esc}</strong><br/>
              <span>{dept_esc}</span><br/>
              <em>(Đề thi gồm {len(paper.get('questions', []))} câu trắc nghiệm)</em>
            </td>
            <td style="width:55%; text-align:center; vertical-align:top;">
              <strong>{title_esc}</strong><br/>
              <span>Thời gian làm bài: {int(duration_minutes or 45)} phút</span><br/>
              <span style="display:inline-block; border:1px solid #000; padding:2px 10px; margin-top:4px;"><strong>MÃ ĐỀ: {v_code}</strong></span>
            </td>
          </tr>
        </table>
        <p><strong>Họ và tên thí sinh:</strong> .......................................... <strong>Lớp:</strong> ..............</p>
        <hr/>
        """
    )

    for q in paper.get("questions", []):
      q_txt = html.escape(str(q.get("question", "")))
      q_no = int(q.get("no", 1))
      q_fmt = str(q.get("dang_cau_hoi") or "trac_nghiem").strip().lower()
      imgs_html = ""
      for im in q.get("images", []):
        data_uri = _img_src_to_data_uri(im.get("src", ""))
        if data_uri:
          cap = html.escape(str(im.get("caption", "Hình minh họa")))
          imgs_html += (
              f'<div style="margin:6px 0;"><img src="{data_uri}" width="320" '
              f'alt="{cap}" /><div style="font-size:10pt; color:#444;"><em>{cap}</em></div></div>'
          )
      opts = q.get("options") or {}
      if q_fmt == "tra_loi_ngan" or not opts:
        opts_html = '<div style="margin-left:16px; margin-top:4px;"><em>Trả lời: ..................................................</em></div>'
      elif q_fmt == "dung_sai":
        opts_html = "".join(
            f'<div style="margin-left:16px; margin-top:2px;"><strong>{html.escape(str(k))})</strong> {html.escape(str(v))}</div>'
            for k, v in opts.items()
        )
      else:
        keys = [k for k in ("A", "B", "C", "D") if k in opts and str(opts[k]).strip()]
        is_short = all(len(str(opts[k])) <= 42 for k in keys)
        if len(keys) == 4 and is_short:
          opts_html = (
              '<table style="width:100%; border-collapse:collapse; margin-top:4px; margin-left:12px;">'
              f'<tr><td style="width:50%; padding:2px 8px 2px 0;"><strong>A.</strong> {html.escape(str(opts["A"]))}</td>'
              f'<td style="width:50%; padding:2px 0;"><strong>B.</strong> {html.escape(str(opts["B"]))}</td></tr>'
              f'<tr><td style="width:50%; padding:2px 8px 2px 0;"><strong>C.</strong> {html.escape(str(opts["C"]))}</td>'
              f'<td style="width:50%; padding:2px 0;"><strong>D.</strong> {html.escape(str(opts["D"]))}</td></tr>'
              '</table>'
          )
        else:
          opts_html = "".join(
              f'<div style="margin-left:16px; margin-top:2px;"><strong>{k}.</strong> {html.escape(str(opts[k]))}</div>'
              for k in keys
          )
      body_chunks.append(
          f"""
          <div style="margin-bottom:12px; break-inside:avoid; page-break-inside:avoid;">
            <div><strong>Câu {q_no}:</strong> {q_txt}</div>
            {imgs_html}
            {opts_html}
            {f'<div style="font-size:10pt; color:#555; margin-top:2px;"><em>{html.escape(str(q.get("rounding_hint")))}</em></div>' if q.get("rounding_hint") else ""}
          </div>
          """
      )

  if include_answers and papers:
    body_chunks.append(_build_combined_answer_matrix_html(title or "Đề kiểm tra Vật lý", papers))

  doc_html = f"""<!DOCTYPE html>
<html xmlns:o="urn:schemas-microsoft-com:office:office"
      xmlns:w="urn:schemas-microsoft-com:office:word"
      xmlns="http://www.w3.org/TR/REC-html40">
<head>
  <meta charset="utf-8" />
  <title>{title_esc}</title>
  <style>
    body {{ font-family: "Times New Roman", serif; font-size: 12pt; line-height: 1.45; margin: 2cm; }}
    p, div {{ margin-bottom: 6px; }}
  </style>
</head>
<body>
  {''.join(body_chunks)}
</body>
</html>"""

  safe_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", _norm_text(title or "de_kiem_tra")).strip("_") or "de_kiem_tra"
  return doc_html.encode("utf-8"), f"{safe_slug}.doc"


def _parse_mcq_lines_to_questions(text_content: str) -> list[dict]:
  """Phân tích văn bản đề thi (Câu 1: ... A. ... B. ... C. ... D. ... Đáp án: ...) thành danh sách câu hỏi."""
  lines = [ln.strip() for ln in str(text_content or "").splitlines() if ln.strip()]
  questions: list[dict] = []
  cur: dict | None = None

  q_pat = re.compile(r"^(?:câu|cau|bài|bai)\s*(\d+)\s*[:.)\-]?\s*(.+)$", re.IGNORECASE)
  opt_pat = re.compile(r"^([A-D])\s*[\.\):]\s*(.+)$")
  ans_pat = re.compile(r"^(?:đáp\s*án|dap\s*an|key|ans)\s*[:\-]?\s*([A-D])\b", re.IGNORECASE)

  for ln in lines:
    m_ans = ans_pat.match(ln)
    if m_ans and cur is not None:
      cur["correct_answer"] = m_ans.group(1).upper()
      continue
    m_opt = opt_pat.match(ln)
    if m_opt and cur is not None:
      cur["options"][m_opt.group(1).upper()] = m_opt.group(2).strip()
      continue
    m_q = q_pat.match(ln)
    if m_q:
      if cur and cur["question"]:
        questions.append(cur)
      cur = {
          "id": f"CUSTOM_{len(questions) + 1}",
          "question": m_q.group(2).strip(),
          "options": {},
          "correct_answer": "A",
      }
    elif cur is not None:
      if cur["options"]:
        last_k = list(cur["options"].keys())[-1]
        cur["options"][last_k] = (cur["options"][last_k] + " " + ln).strip()
      else:
        cur["question"] = (cur["question"] + " " + ln).strip()

  if cur and cur["question"]:
    questions.append(cur)
  return questions


def parse_uploaded_teacher_exam(file_bytes: bytes, filename: str) -> dict:
  """Đọc tệp đề riêng của Giáo viên (.txt, .docx, .xlsx/.xls, .pdf, ảnh) để trộn mã đề."""
  import io
  import zipfile
  import xml.etree.ElementTree as ET

  ext = os.path.splitext(str(filename or "").lower())[1]
  raw_text = ""

  if ext == ".txt":
    try:
      raw_text = file_bytes.decode("utf-8")
    except Exception:
      raw_text = file_bytes.decode("latin-1", errors="ignore")
  elif ext == ".docx":
    try:
      with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
        xml_bytes = zf.read("word/document.xml")
      root = ET.fromstring(xml_bytes)
      paras = []
      for p in root.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"):
        texts = [t.text for t in p.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t") if t.text]
        if texts:
          paras.append("".join(texts))
      raw_text = "\n".join(paras)
    except Exception as e:
      return {"status": "error", "message": f"Không đọc được file Word (.docx): {e}", "questions": []}
  elif ext in (".xlsx", ".xls"):
    try:
      df = pd.read_excel(io.BytesIO(file_bytes))
      questions = []
      for idx, row in df.iterrows():
        q_val = str(row.get("question") or row.get("Câu hỏi") or row.get("Noi dung") or row.iloc[0] or "").strip()
        if not q_val or q_val.lower() == "nan":
          continue
        opts = {}
        for k, alt_keys in [("A", ["A", "a", "Đáp án A"]), ("B", ["B", "b", "Đáp án B"]), ("C", ["C", "c", "Đáp án C"]), ("D", ["D", "d", "Đáp án D"])]:
          for ak in alt_keys:
            if ak in df.columns and str(row.get(ak, "")).strip() not in ("", "nan", "None"):
              opts[k] = str(row.get(ak)).strip()
              break
        ans_raw = str(row.get("correct_answer") or row.get("Đáp án") or row.get("Đáp án đúng") or "A").strip().upper()
        ans = ans_raw[:1] if ans_raw[:1] in ("A", "B", "C", "D") else "A"
        questions.append({"id": f"CUSTOM_{len(questions)+1}", "question": q_val, "options": opts, "correct_answer": ans})
      if not questions:
        return {"status": "empty", "message": "File Excel chưa có cột câu hỏi hợp lệ.", "questions": []}
      return {"status": "ok", "questions": questions, "count": len(questions), "filename": filename}
    except Exception as e:
      return {"status": "error", "message": f"Không đọc được file Excel: {e}", "questions": []}
  elif ext == ".pdf":
    try:
      import pypdf
      reader = pypdf.PdfReader(io.BytesIO(file_bytes))
      raw_text = "\n".join((pg.extract_text() or "") for pg in reader.pages)
    except Exception as e:
      return {"status": "error", "message": f"Không đọc được file PDF: {e}", "questions": []}
  elif ext in (".png", ".jpg", ".jpeg", ".webp"):
    b64 = base64.b64encode(file_bytes).decode("ascii")
    mime = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")
    return {
        "status": "ok",
        "questions": [{
            "id": "CUSTOM_IMG_1",
            "question": f"Quan sát hình ảnh đề bài ({filename}) và chọn đáp án đúng:",
            "options": {"A": "Phương án A", "B": "Phương án B", "C": "Phương án C", "D": "Phương án D"},
            "correct_answer": "A",
            "images": [{"src": f"data:{mime};base64,{b64}", "caption": filename}],
        }],
        "count": 1,
        "filename": filename,
    }
  else:
    return {"status": "error", "message": "Định dạng chưa hỗ trợ. Hãy chọn .docx, .pdf, .xlsx, .txt hoặc ảnh.", "questions": []}

  questions = _parse_mcq_lines_to_questions(raw_text)
  if not questions:
    return {
        "status": "empty",
        "message": "Chưa tách được câu hỏi theo mẫu 'Câu 1: ... A. ... B. ... C. ... D. ...'.",
        "questions": [],
    }
  return {"status": "ok", "questions": questions, "count": len(questions), "filename": filename}
