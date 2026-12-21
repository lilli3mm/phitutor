import base64
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
import hashlib
import hmac
import json
import os
import random
import re
import secrets
import smtplib
import sqlite3
import threading
import requests
from rag_engine import BASE_DIR, _norm_text

DATASET_PATH = os.path.join(BASE_DIR, "mmkg_dataset.json")
SQLITE_PATH = os.path.join(BASE_DIR, "storage", "phitutor.sqlite3")
FEEDBACK_IMAGES_DIR = os.path.join(BASE_DIR, "storage", "feedback_images")
MAX_FEEDBACK_IMAGES = 3
MAX_FEEDBACK_IMAGE_BYTES = 3 * 1024 * 1024
ADMIN_USERNAME = (
    os.getenv("ADMIN_USER") or os.getenv("ADMIN_USERNAME") or "admin"
).strip()
ADMIN_PASSWORD = (
    os.getenv("ADMIN_PASS") or os.getenv("ADMIN_PASSWORD") or "1234"
).strip()
TEACHER_USERNAME = (
    os.getenv("TEACHER_USER") or os.getenv("TEACHER_USERNAME") or "giaovien"
).strip().lower()
TEACHER_PASSWORD = (
    os.getenv("TEACHER_PASS") or os.getenv("TEACHER_PASSWORD") or "1234"
).strip()
STUDENT_USERNAME = (
    os.getenv("STUDENT_USER") or os.getenv("STUDENT_USERNAME") or "hocsinh"
).strip().lower()
STUDENT_PASSWORD = (
    os.getenv("STUDENT_PASS") or os.getenv("STUDENT_PASSWORD") or "1234"
).strip()
SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_KEY = (
    os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    or os.getenv("SUPABASE_KEY", "").strip()
)

_QUESTION_CACHE: list[dict] | None = None
_QUESTION_CACHE_MTIME: float = 0.0
_PROMPT_SAMPLES_CACHE: dict | None = None
_PROMPT_SAMPLES_MTIME: float = 0.0
_INITIALIZED_DB_PATHS: set[str] = set()
_DB_INIT_LOCK = threading.Lock()


_VISUAL_STRONG_RE = re.compile(
    r"(?:"
    r"\bhinh\s*(?:ve|tren|duoi|ben|sau|minh\s+hoa|anh|\d+(?:\.\d+)?)\b|"
    r"\b(?:tren|trong|nhu|xem|theo)\s+hinh\b|"
    r"\b(?:tam|buc|tren|trong)\s+anh\b|\banh\s+chup\b|"
    r"\bdo\s+thi\b|\bso\s+do\b|\bbieu\s+do\b|\bbang\s+\d+(?:\.\d+)?\b|\bbang\s+so\s+lieu\b|"
    r"\bmach\s+dien\s+(?:hinh|tren|duoi|ben|sau|nhu)\b|"
    r"\bbien\s+bao\b|\b(?:ki|ky)\s+hieu\s+(?:canh\s+bao|tren|trong|sau|hinh)\b|"
    r"\bmui\s+ten\b|\bnhu\s+ve\b|\bben\s+duoi\b|"
    r"\bquan\s+sat\s+(?:hinh|anh|do\s+thi|so\s+do|bieu\s+do|bang|mo\s+hinh|dung\s+cu|thiet\s+bi|thi\s+nghiem|mach\s+dien|nam\s+cham|bien\s+bao|ba\s+mo\s+hinh|chiec|con|qua|cac|buc|tam|lo\s+xo)\b|"
    r"\bday\s+la\s+(?:cac\s+)?(?:dung\s+cu|thiet\s+bi|ki\s+hieu|ky\s+hieu|bien\s+bao)\b|"
    r"\b(?:trong|tren)\s+thi\s+nghiem\s+(?:tren|sau|duoi|ben|hinh)\b|"
    r"\b(?:nhu|o)\s+hinh\s*(?:tren|duoi|ben|\d+)?\b|"
    r"\bdo\s+vat\s+sau\b|\bhinh\s+ben\b|\banh\s+tren\b|\banh\s+duoi\b"
    r")",
    re.IGNORECASE,
)

_ANSWER_LEAK_IMG_RE = re.compile(
    r"(?:"
    r"\bkhung\s+(?:ghi\s+nho|tom\s+tat|em\s+co\s+biet|kien\s+thuc)\b|"
    r"\bmuc\s+(?:\d+\s+trong\s+khung\s+)?em\s+co\s+biet\b|"
    r"\bgach\s+dau\s+dong\b.{0,35}\bkhung\b|"
    r"\b(?:cong\s+thuc|dinh\s+nghia|noi\s+dung)\b.{0,30}\b(?:tren|trong)\s+anh\b|"
    r"\b(?:trong|dua\s+vao|theo)\s+(?:chuoi\s+bien\s+doi\s+)?cong\s+thuc\b[^?\n]{0,60}="
    r")",
    re.IGNORECASE,
)

_KEEP_VISUAL_DESPITE_FORMULA_RE = re.compile(
    r"\b(?:do\s+thi|so\s+do|bieu\s+do|mach\s+dien|hinh\s+\d+(?:\.\d+)?|bang\s+\d+(?:\.\d+)?|bien\s+bao|thi\s+nghiem|anh\s+chup|mo\s+hinh)\b",
    re.IGNORECASE,
)


def _select_primary_quiz_image(
    images: list[dict] | None,
    question_text: str = "",
    options: dict | list | str | None = None,
    allow_answer_box: bool = False,
) -> list[dict]:
  """Keep at most 1 matching textbook image only when genuinely required by visual content and not leaking textbook answers."""
  imgs = [im for im in (images or []) if isinstance(im, dict) and str(im.get("src", "")).strip()]
  if not imgs:
    return []
  if isinstance(options, dict):
    opts_text = " ".join(str(v) for v in options.values() if v)
  elif isinstance(options, list):
    opts_text = " ".join(str(v) for v in options if v)
  else:
    opts_text = str(options or "")
  q_only_norm = _norm_text(question_text)
  q_norm = _norm_text(f"{question_text} {opts_text}")
  if not _VISUAL_STRONG_RE.search(q_norm):
    return []
  if not allow_answer_box and _ANSWER_LEAK_IMG_RE.search(q_only_norm) and not _KEEP_VISUAL_DESPITE_FORMULA_RE.search(q_only_norm):
    return []
  # Strictly prefer main figure (*_anh.*) over cropped detail fragments (*_crop_*)
  for im in imgs:
    src_l = str(im.get("src", "")).lower()
    if "_anh." in src_l and "_crop_" not in src_l:
      return [im]
  for im in imgs:
    if "_crop_" not in str(im.get("src", "")).lower():
      return [im]
  return []


def _classify_short_answer_style(correct_answer: str, question_text: str = "") -> str:
  """Separate numeric short-answer ('numeric'), symbolic formula ('formula'), and descriptive short-essay ('text')."""
  ans = str(correct_answer or "").strip()
  if not ans:
    return "text"
  # Collapse thousand spaces & decimal comma for numeric detection
  ans_clean = re.sub(r"(?<=\d)\s+(?=\d{3}(?!\d))", "", ans)
  ans_clean = re.sub(r"(?<=\d),(?=\d)", ".", ans_clean)
  # Pure numeric answer (optional prefix 'xấp xỉ'/'khoảng', scientific notation, SI unit, %)
  num_pat = re.compile(
      r"^(?:(?:xấp\s*xỉ|xap\s*xi|khoảng|khoang|~|≈)\s*)?"
      r"[+-]?\d+(?:\.\d+)?"
      r"(?:\s*(?:[×x*·.]\s*10(?:\s*\^|\s*mũ\s*|\s*mu\s*)?[+-]?\d+|e[+-]?\d+))?"
      r"(?:\s*(?:%|°\s*C|°\s*F|°|độ\s*C|do\s*C|[a-zA-ZµμΩ²³⁴\^\/\.\-·0-9]{1,14}))?$",
      re.IGNORECASE,
  )
  if len(ans_clean) <= 28 and num_pat.match(ans_clean):
    return "numeric"
  # Pure algebraic / physics formula (e.g. 'p = d.h', 'ω = 2π / T', 's = θ.r', 'F = m.a')
  if "=" in ans and len(ans) <= 36 and len(ans.split()) <= 7:
    # Ensure it is not a long Vietnamese sentence containing '='
    if not re.search(r"\b(?:tăng|giảm|bằng|gấp|lần|khi|nếu|được|của|là|nên|tỉ\s+lệ)\b", ans, re.IGNORECASE):
      return "formula"
  return "text"


_OFFICIAL_PAGE_LESSON_RANGES: dict[str, list[tuple[int, int, str, str]]] = {
    "6": [
        (6, 19, "Chương 1: Mở đầu", "Bài 2: Một số dụng cụ đo và quy định an toàn trong phòng học thực hành"),
        (20, 25, "Chương 2: Các phép đo", "Bài 3: Đo chiều dài, khối lượng và thời gian"),
        (26, 30, "Chương 2: Các phép đo", "Bài 4: Đo nhiệt độ"),
        (136, 139, "Chương 9: Lực", "Bài 26: Lực và tác dụng của lực"),
        (140, 141, "Chương 9: Lực", "Bài 27: Lực tiếp xúc và lực không tiếp xúc"),
        (142, 147, "Chương 9: Lực", "Bài 28: Lực ma sát"),
        (148, 152, "Chương 9: Lực", "Bài 29: Lực hấp dẫn"),
        (153, 157, "Chương 10: Năng lượng", "Bài 30: Các dạng năng lượng"),
        (158, 161, "Chương 10: Năng lượng", "Bài 31: Sự chuyển hóa năng lượng"),
        (162, 164, "Chương 10: Năng lượng", "Bài 32: Nhiên liệu và năng lượng tái tạo"),
        (165, 167, "Chương 11: Chuyển động nhìn thấy của Mặt Trời, Mặt Trăng; hệ Mặt Trời và Ngân Hà", "Bài 33: Hiện tượng mọc và lặn của Mặt Trời"),
        (168, 169, "Chương 11: Chuyển động nhìn thấy của Mặt Trời, Mặt Trăng; hệ Mặt Trời và Ngân Hà", "Bài 34: Các hình dạng nhìn thấy của Mặt Trăng"),
        (170, 180, "Chương 11: Chuyển động nhìn thấy của Mặt Trời, Mặt Trăng; hệ Mặt Trời và Ngân Hà", "Bài 35: Hệ Mặt Trời và Ngân Hà"),
    ],
    "12": [
        (5, 12, "Chương 1: Vật lí nhiệt", "Bài 1: Sự chuyển thể của các chất"),
        (13, 18, "Chương 1: Vật lí nhiệt", "Bài 2: Định luật 1 của nhiệt động lực học"),
        (19, 20, "Chương 1: Vật lí nhiệt", "Bài 3: Thang nhiệt độ"),
        (21, 30, "Chương 1: Vật lí nhiệt", "Bài 4: Nhiệt dung riêng, nhiệt nóng chảy riêng, nhiệt hóa hơi riêng"),
        (31, 35, "Chương 2: Khí lí tưởng", "Bài 1: Mô hình động học phân tử chất khí"),
        (36, 43, "Chương 2: Khí lí tưởng", "Bài 2: Phương trình trạng thái khí lí tưởng"),
        (44, 51, "Chương 2: Khí lí tưởng", "Bài 3: Áp suất và động năng phân tử chất khí"),
        (52, 58, "Chương 3: Từ trường", "Bài 1: Từ trường"),
        (59, 65, "Chương 3: Từ trường", "Bài 2: Lực từ tác dụng lên đoạn dây dẫn mang dòng điện. Cảm ứng từ"),
        (66, 78, "Chương 3: Từ trường", "Bài 3: Cảm ứng điện từ"),
        (79, 88, "Chương 3: Từ trường", "Bài 4: Đại cương về dòng điện xoay chiều"),
        (89, 93, "Chương 4: Vật lí hạt nhân", "Bài 1: Cấu trúc hạt nhân"),
        (94, 101, "Chương 4: Vật lí hạt nhân", "Bài 2: Năng lượng hạt nhân"),
        (102, 120, "Chương 4: Vật lí hạt nhân", "Bài 3: Phóng xạ"),
    ],
}

_G6_CHAPTER_UNIFY = {
    "dung cu do": "Chương 1: Mở đầu",
    "bien bao": "Chương 1: Mở đầu",
    "chuong 1: mo dau": "Chương 1: Mở đầu",
    "phep do": "Chương 2: Các phép đo",
    "luc": "Chương 9: Lực",
    "nang luong": "Chương 10: Năng lượng",
    "hanh tinh": "Chương 11: Chuyển động nhìn thấy của Mặt Trời, Mặt Trăng; hệ Mặt Trời và Ngân Hà",
}

_G12_CHAPTER_UNIFY = {
    "vat li nhiet": "Chương 1: Vật lí nhiệt",
    "vat ly nhiet": "Chương 1: Vật lí nhiệt",
    "khi li tuong": "Chương 2: Khí lí tưởng",
    "khi ly tuong": "Chương 2: Khí lí tưởng",
    "tu truong": "Chương 3: Từ trường",
    "vat li hat nhan": "Chương 4: Vật lí hạt nhân",
    "vat ly hat nhan": "Chương 4: Vật lí hạt nhân",
}

_PDF_LESSON_INDEX_CACHE: dict[str, list[tuple[int, str, str]]] = {}
_PDF_LESSON_INDEX_MTIME: float = 0.0


def _get_pdf_lesson_index() -> dict[str, list[tuple[int, str, str]]]:
  global _PDF_LESSON_INDEX_CACHE, _PDF_LESSON_INDEX_MTIME
  cur_mtime = os.path.getmtime(DATASET_PATH) if os.path.exists(DATASET_PATH) else 0.0
  if _PDF_LESSON_INDEX_CACHE and cur_mtime == _PDF_LESSON_INDEX_MTIME:
    return _PDF_LESSON_INDEX_CACHE
  idx: dict[str, list[tuple[int, str, str]]] = {}
  if os.path.exists(DATASET_PATH):
    try:
      with open(DATASET_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
      for n in data.get("nodes", []):
        if not (str(n.get("id", "")).startswith("PDF-") or str(n.get("dang_cau_hoi", "")) == "ly_thuyet"):
          continue
        g = str(n.get("grade") or n.get("lop") or "").strip()
        pg_s = str(n.get("trang") or "").strip()
        ch = str(n.get("chapter") or n.get("chuong") or "").strip()
        b = str(n.get("bai") or "").strip()
        if g and pg_s.isdigit() and b and not re.fullmatch(r"trang\s*\d+", _norm_text(b)):
          idx.setdefault(g, []).append((int(pg_s), ch, b))
      for g in idx:
        idx[g].sort(key=lambda t: t[0])
    except Exception:
      idx = {}
  _PDF_LESSON_INDEX_CACHE = idx
  _PDF_LESSON_INDEX_MTIME = cur_mtime
  return _PDF_LESSON_INDEX_CACHE


def _resolve_official_chapter_and_lesson(
    lop_str: str,
    chapter: str,
    raw_bai: str,
    trang_val: str,
    question_text: str = "",
) -> tuple[str, str]:
  """Resolve official chapter & lesson titles across grades 6-12 so UI never displays raw 'Trang XX' lessons."""
  ch_out = str(chapter or "").strip()
  bai_out = str(raw_bai or "").strip()
  # Strip trailing '(Trang XX)' from lesson titles (e.g., Grade 7 'Bài mở đầu: Dụng cụ đo (Trang 8)')
  if bai_out:
    bai_out = re.sub(r"\s*\(\s*Trang\s*\d+\s*\)\s*$", "", bai_out, flags=re.IGNORECASE).strip()

  ch_norm = _norm_text(ch_out)
  if lop_str == "6" and ch_norm in _G6_CHAPTER_UNIFY:
    ch_out = _G6_CHAPTER_UNIFY[ch_norm]
  elif lop_str == "12" and ch_norm in _G12_CHAPTER_UNIFY:
    ch_out = _G12_CHAPTER_UNIFY[ch_norm]

  bai_is_page = (not bai_out) or bool(re.fullmatch(r"trang\s*\d*", _norm_text(bai_out)))
  ch_is_generic_12 = lop_str == "12" and ("chuyen de vat ly lop 12" in _norm_text(ch_out) or _norm_text(ch_out) in ("vat li", "vat ly"))

  pg_int = int(trang_val) if str(trang_val or "").isdigit() else None
  if pg_int is not None and lop_str in _OFFICIAL_PAGE_LESSON_RANGES:
    for p_lo, p_hi, off_ch, off_bai in _OFFICIAL_PAGE_LESSON_RANGES[lop_str]:
      if p_lo <= pg_int <= p_hi:
        if ch_is_generic_12 or (lop_str == "6" and _norm_text(ch_out) in _G6_CHAPTER_UNIFY):
          ch_out = off_ch
        if bai_is_page:
          bai_out = off_bai
        break

  # Keyword fallback for Grade 12 generic items missing numeric page number
  if ch_is_generic_12 and pg_int is None:
    q_n = _norm_text(question_text)
    if any(k in q_n for k in ("phong xa", "phan ra", "dam xuyen", "ban ra", "u-238", "u-235", "alpha", "beta", "gamma")):
      ch_out, bai_out = "Chương 4: Vật lí hạt nhân", "Bài 3: Phóng xạ"
    elif any(k in q_n for k in ("hat nhan", "phan hach", "nhiet hach", "do hut khoi", "lien ket", "nucleon")):
      ch_out, bai_out = "Chương 4: Vật lí hạt nhân", "Bài 2: Năng lượng hạt nhân"
    elif any(k in q_n for k in ("xoay chieu", "tu thong", "cam ung dien tu", "tu truong", "luc tu")):
      ch_out, bai_out = "Chương 3: Từ trường", "Bài 3: Cảm ứng điện từ"
    elif any(k in q_n for k in ("khi li tuong", "boyle", "charles", "dang nhiet", "dang ap", "dang tich")):
      ch_out, bai_out = "Chương 2: Khí lí tưởng", "Bài 2: Phương trình trạng thái khí lí tưởng"
    else:
      ch_out, bai_out = "Chương 1: Vật lí nhiệt", "Bài 1: Sự chuyển thể của các chất"

  # General fallback using PDF theory nodes for any grade 6-12 still lacking a named lesson
  if (not bai_out or re.fullmatch(r"trang\s*\d*", _norm_text(bai_out))) and pg_int is not None:
    pdf_rows = _get_pdf_lesson_index().get(lop_str) or []
    best_match_row = None
    for row_pg, row_ch, row_bai in pdf_rows:
      if row_pg <= pg_int:
        best_match_row = (row_pg, row_ch, row_bai)
      else:
        break
    if best_match_row is None and pdf_rows:
      best_match_row = min(pdf_rows, key=lambda r: abs(r[0] - pg_int))
    if best_match_row:
      if ch_is_generic_12 and best_match_row[1]:
        ch_out = best_match_row[1]
      bai_out = best_match_row[2]

  if not bai_out or re.fullmatch(r"trang\s*\d*", _norm_text(bai_out)):
    bai_out = ch_out or "Nội dung trọng tâm"
  return ch_out, bai_out


def _format_review_topic_label(q: dict) -> str:
  """Build a clear chapter/topic label for 'Kiến thức cần ôn lại' without raw page-number labels."""
  lop = str(q.get("lop") or "").strip()
  ch = str(q.get("chuong") or "").strip()
  bai = str(q.get("bai") or "").strip()
  if re.fullmatch(r"trang\s*\d+", _norm_text(bai)):
    bai = ""
  bai = re.sub(r"\s*\(\s*Trang\s*\d+\s*\)\s*$", "", bai, flags=re.IGNORECASE).strip()
  ch = re.sub(r"\s*[—\-–]\s*Trang\s*\d+.*$", "", ch, flags=re.IGNORECASE).strip()
  parts = []
  if ch:
    parts.append(ch)
  if bai and _norm_text(bai) != _norm_text(ch) and _norm_text(bai) not in ("noi dung tong hop", "noi dung trong tam"):
    parts.append(bai)
  if parts:
    label = " · ".join(parts)
    if lop and f"lớp {lop}" not in label.lower():
      return f"Lớp {lop} · {label}"
    return label
  subj = "KHTN (Vật lý)" if lop in ("6", "7", "8", "9") else "Vật lý"
  return f"{subj} Lớp {lop}" if lop else "Kiến thức Vật lý SGK"


def _extract_chuong_num(text_norm: str) -> str:
  m = re.search(r"\b(?:chuong|chu\s*de)\s*0*(\d{1,2})\b", text_norm)
  if m:
    return m.group(1)
  if re.fullmatch(r"\d{1,2}", text_norm.strip()):
    return text_norm.strip().lstrip("0") or text_norm.strip()
  return ""


def _extract_bai_num(text_norm: str) -> str:
  m = re.search(r"\bbai\s*0*(\d{1,2})\b", text_norm)
  if m:
    return m.group(1)
  return ""


_NON_PHYSICS_CHAPTER_KW = (
    "co the nguoi",
    "chat huu co",
    "hydrocarbon",
    "ethylic alcohol",
    "acetic acid",
    "lipid",
    "carbohydrate",
    "protein",
    "polymer",
    "hoa hoc",
    "sinh hoc",
    "te bao",
    "quang hop",
    "di truyen",
    "bang tuan hoan",
    "nguyen tu khoi",
    "cac the cua chat",
    "su bien doi cua chat",
    "vat lieu",
    "vat lieu, nhien lieu",
    "phan ung hoa hoc",
)


def _is_physics_topic(chuong: str, phan_mon: str = "") -> bool:
  pm = str(phan_mon or "").strip().lower()
  if pm in ("hoa_hoc", "sinh_hoc", "chemistry", "biology"):
    return False
  ch_n = _norm_text(chuong)
  if not ch_n:
    return True
  return not any(kw in ch_n for kw in _NON_PHYSICS_CHAPTER_KW)


_PHYSICS_PHONETIC_ALIASES = {
    "ohm": ("ohm", "om"),
    "om": ("om", "ohm"),
    "volt": ("volt", "von"),
    "von": ("von", "volt"),
    "ampere": ("ampere", "ampe"),
    "ampe": ("ampe", "ampere"),
    "joule": ("joule", "jun"),
    "jun": ("jun", "joule"),
    "coulomb": ("coulomb", "cu long"),
    "watt": ("watt", "oat"),
    "oat": ("oat", "watt"),
    "pascal": ("pascal", "pa"),
    "newton": ("newton", "niu ton"),
    "lenz": ("lenz", "len"),
    "faraday": ("faraday", "fa ra day"),
}


def _topic_tokens_match_text(req_topic: str, hay_norm: str) -> bool:
  req_n = _norm_text(req_topic)
  if not req_n:
    return True
  if req_n in hay_norm:
    return True
  req_tokens = [
      t for t in req_n.split()
      if len(t) >= 2 and t not in ("chuong", "chu", "de", "phan", "ve", "dinh", "luat", "bai", "tap", "ly", "thuyet")
  ] or [
      t for t in req_n.split()
      if len(t) >= 2 and t not in ("chuong", "chu", "de", "phan", "ve")
  ]
  if not req_tokens:
    return False
  for t in req_tokens:
    aliases = _PHYSICS_PHONETIC_ALIASES.get(t, (t,))
    if not any(re.search(rf"(?<![a-z0-9]){re.escape(a)}(?![a-z0-9])", hay_norm) for a in aliases):
      return False
  return True


def _matches_chuong_filter(q_chuong: str, q_bai: str, req_chuong: str) -> bool:
  req_n = _norm_text(req_chuong)
  if not req_n or req_n in ("all", "tat ca"):
    return True
  ch_n = _norm_text(q_chuong)
  if req_n in ch_n:
    return True
  req_num = _extract_chuong_num(req_n)
  if req_num:
    if re.search(rf"\b(?:chuong|chu\s*de)\s*0*{re.escape(req_num)}\b", ch_n):
      return True
  hay = f"{ch_n} {_norm_text(q_bai)}"
  return _topic_tokens_match_text(req_chuong, hay)


def _matches_bai_filter(q_bai: str, q_source: str, q_chuong: str, req_bai: str) -> bool:
  req_n = _norm_text(req_bai)
  if not req_n or req_n in ("all", "tat ca"):
    return True
  hay = _norm_text(f"{q_bai} {q_source} {q_chuong}")
  if req_n in hay:
    return True
  b_num = _extract_bai_num(req_n)
  if b_num:
    bai_n = _norm_text(q_bai)
    if re.match(rf"^(?:bai\s*)?0*{re.escape(b_num)}(?:\.|\b)", bai_n):
      return True
  return False


def _get_conn() -> sqlite3.Connection:
  os.makedirs(os.path.dirname(SQLITE_PATH), exist_ok=True)
  conn = sqlite3.connect(SQLITE_PATH)
  conn.row_factory = sqlite3.Row
  return conn


def _hash_password(password: str, salt_hex: str | None = None) -> str:
  salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
  dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
  return f"{salt.hex()}:{dk.hex()}"


def _verify_password(password: str, stored_hash: str) -> bool:
  try:
    salt_hex, expected_hex = stored_hash.split(":", 1)
    actual = _hash_password(password, salt_hex).split(":", 1)[1]
    return hmac.compare_digest(actual, expected_hex)
  except Exception:
    return False


def _sync_user_to_supabase(user_row: dict):
  if not SUPABASE_URL or not SUPABASE_KEY:
    return
  try:
    requests.post(
        f"{SUPABASE_URL}/rest/v1/phitutor_users",
        headers={
            "apikey": SUPABASE_KEY,
            "Authorization": f"Bearer {SUPABASE_KEY}",
            "Content-Type": "application/json",
            "Prefer": "resolution=merge-duplicates",
        },
        json={
            "username": user_row["username"],
            "email": user_row["email"],
            "name": user_row["name"],
            "provider": user_row["provider"],
            "grade": user_row["grade"],
        },
        timeout=5,
    )
  except Exception:
    pass


def init_sqlite(force: bool = False):
  db_abs = os.path.abspath(SQLITE_PATH)
  if not force and db_abs in _INITIALIZED_DB_PATHS:
    return
  with _DB_INIT_LOCK:
    if not force and db_abs in _INITIALIZED_DB_PATHS:
      return
    with _get_conn() as conn:
      conn.execute("PRAGMA journal_mode=WAL")
      conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          username TEXT NOT NULL UNIQUE,
          email TEXT,
          name TEXT NOT NULL,
          password_hash TEXT,
          provider TEXT NOT NULL DEFAULT 'password',
          role TEXT NOT NULL DEFAULT 'student',
          grade TEXT DEFAULT '',
          created_at TEXT NOT NULL,
          last_login_at TEXT NOT NULL DEFAULT '',
          login_count INTEGER NOT NULL DEFAULT 0
        )
      """)
      conn.execute("""
        CREATE TABLE IF NOT EXISTS password_reset_otps (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          username TEXT NOT NULL,
          email TEXT NOT NULL,
          otp_hash TEXT NOT NULL,
          expires_at TEXT NOT NULL,
          used INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL
        )
      """)
      schema_ver = int(conn.execute("PRAGMA user_version").fetchone()[0] or 0)
      if schema_ver < 2:
        for col_ddl in (
            "ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'student'",
            "ALTER TABLE users ADD COLUMN last_login_at TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE users ADD COLUMN login_count INTEGER NOT NULL DEFAULT 0",
        ):
          try:
            conn.execute(col_ddl)
          except sqlite3.OperationalError:
            pass
      conn.execute("""
        CREATE TABLE IF NOT EXISTS admin_sessions (
          token TEXT PRIMARY KEY,
          username TEXT NOT NULL,
          created_at TEXT NOT NULL,
          expires_at TEXT NOT NULL
        )
      """)
      conn.execute("""
        CREATE TABLE IF NOT EXISTS teacher_sessions (
          token TEXT PRIMARY KEY,
          username TEXT NOT NULL,
          name TEXT NOT NULL,
          created_at TEXT NOT NULL,
          expires_at TEXT NOT NULL
        )
      """)
      conn.execute("""
        CREATE TABLE IF NOT EXISTS auth_sessions (
          token TEXT PRIMARY KEY,
          username TEXT NOT NULL,
          name TEXT NOT NULL,
          role TEXT NOT NULL,
          grade TEXT DEFAULT '',
          is_guest INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL,
          expires_at TEXT NOT NULL
        )
      """)
      conn.execute("""
        CREATE TABLE IF NOT EXISTS teacher_exams (
          exam_code_id TEXT PRIMARY KEY,
          title TEXT NOT NULL,
          created_by TEXT NOT NULL,
          duration_minutes INTEGER NOT NULL DEFAULT 45,
          webhook_url TEXT DEFAULT '',
          config_json TEXT NOT NULL,
          papers_json TEXT NOT NULL,
          created_at TEXT NOT NULL,
          scores_released INTEGER NOT NULL DEFAULT 0
        )
      """)
      if schema_ver < 2:
        try:
          conn.execute(
              "ALTER TABLE teacher_exams ADD COLUMN scores_released INTEGER NOT NULL DEFAULT 0"
          )
        except sqlite3.OperationalError:
          pass
      conn.execute("""
        CREATE TABLE IF NOT EXISTS exam_submissions (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          exam_code_id TEXT NOT NULL,
          variant_code TEXT NOT NULL,
          student_name TEXT NOT NULL,
          student_class TEXT DEFAULT '',
          student_sbd TEXT DEFAULT '',
          status TEXT NOT NULL DEFAULT 'submitted',
          score_10 REAL NOT NULL DEFAULT 0.0,
          correct_count INTEGER NOT NULL DEFAULT 0,
          total_questions INTEGER NOT NULL DEFAULT 0,
          details_json TEXT NOT NULL DEFAULT '[]',
          started_at TEXT DEFAULT '',
          submitted_at TEXT NOT NULL DEFAULT '',
          attempt_token TEXT DEFAULT '',
          tab_leave_count INTEGER DEFAULT 0
        )
      """)
      for col_ddl in (
          "ALTER TABLE exam_submissions ADD COLUMN student_sbd TEXT DEFAULT ''",
          "ALTER TABLE exam_submissions ADD COLUMN status TEXT NOT NULL DEFAULT 'submitted'",
          "ALTER TABLE exam_submissions ADD COLUMN started_at TEXT DEFAULT ''",
          "ALTER TABLE exam_submissions ADD COLUMN attempt_token TEXT DEFAULT ''",
          "ALTER TABLE exam_submissions ADD COLUMN tab_leave_count INTEGER DEFAULT 0",
      ):
        try:
          conn.execute(col_ddl)
        except sqlite3.OperationalError:
          pass
      conn.execute("""
        CREATE TABLE IF NOT EXISTS chat_logs (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          created_at TEXT NOT NULL,
          user_id TEXT NOT NULL,
          grade TEXT,
          query TEXT NOT NULL,
          best_similarity REAL DEFAULT 0.0,
          sources_json TEXT,
          reply_snippet TEXT,
          latency_ms REAL DEFAULT 0.0
        )
      """)
      if schema_ver < 2:
        try:
          conn.execute(
              "ALTER TABLE chat_logs ADD COLUMN latency_ms REAL DEFAULT 0.0"
          )
        except sqlite3.OperationalError:
          pass
      conn.execute("""
        CREATE TABLE IF NOT EXISTS app_settings (
          key TEXT PRIMARY KEY,
          value TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
      """)
      conn.execute("""
        CREATE TABLE IF NOT EXISTS system_settings (
          key TEXT PRIMARY KEY,
          value TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
      """)
      try:
        conn.execute("""
          INSERT OR IGNORE INTO system_settings (key, value, updated_at)
          SELECT key, value, updated_at FROM app_settings
        """)
      except Exception:
        pass
      conn.execute("""
        CREATE TABLE IF NOT EXISTS quiz_attempts (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          user_id TEXT NOT NULL,
          created_at TEXT NOT NULL,
          lop TEXT,
          chuong TEXT,
          bai TEXT,
          muc_do TEXT,
          dang_cau_hoi TEXT,
          total_questions INTEGER NOT NULL,
          correct_count INTEGER NOT NULL,
          score_10 REAL NOT NULL,
          details_json TEXT NOT NULL
        )
      """)
      conn.execute("""
        CREATE TABLE IF NOT EXISTS wrong_questions (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          user_id TEXT NOT NULL,
          question_id TEXT NOT NULL,
          question_json TEXT NOT NULL,
          user_answer_json TEXT NOT NULL,
          correct_answer_json TEXT NOT NULL,
          lesson_ref TEXT,
          lop TEXT DEFAULT '',
          chuong TEXT DEFAULT '',
          bai TEXT DEFAULT '',
          wrong_count INTEGER NOT NULL DEFAULT 1,
          last_wrong_at TEXT NOT NULL,
          resolved INTEGER NOT NULL DEFAULT 0,
          UNIQUE(user_id, question_id)
        )
      """)
      wq_cols = {
          str(r[1]).lower()
          for r in conn.execute("PRAGMA table_info(wrong_questions)").fetchall()
      }
      for col_name, col_ddl in (
          ("lop", "ALTER TABLE wrong_questions ADD COLUMN lop TEXT DEFAULT ''"),
          ("chuong", "ALTER TABLE wrong_questions ADD COLUMN chuong TEXT DEFAULT ''"),
          ("bai", "ALTER TABLE wrong_questions ADD COLUMN bai TEXT DEFAULT ''"),
      ):
        if col_name not in wq_cols:
          try:
            conn.execute(col_ddl)
          except sqlite3.OperationalError:
            pass
      conn.execute("""
        CREATE TABLE IF NOT EXISTS feedback_logs (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          created_at TEXT NOT NULL,
          user_id TEXT,
          rating TEXT NOT NULL,
          reason TEXT,
          query TEXT,
          reply_snippet TEXT,
          metadata_json TEXT,
          images_json TEXT NOT NULL DEFAULT '[]',
          source_context TEXT NOT NULL DEFAULT 'chat',
          edit_token TEXT NOT NULL DEFAULT ''
        )
      """)
      fb_cols = {
          str(r[1]).lower()
          for r in conn.execute("PRAGMA table_info(feedback_logs)").fetchall()
      }
      for col_name, col_ddl in (
          ("images_json", "ALTER TABLE feedback_logs ADD COLUMN images_json TEXT NOT NULL DEFAULT '[]'"),
          ("source_context", "ALTER TABLE feedback_logs ADD COLUMN source_context TEXT NOT NULL DEFAULT 'chat'"),
          ("edit_token", "ALTER TABLE feedback_logs ADD COLUMN edit_token TEXT NOT NULL DEFAULT ''"),
      ):
        if col_name not in fb_cols:
          try:
            conn.execute(col_ddl)
          except sqlite3.OperationalError:
            pass
      conn.execute("""
        CREATE TABLE IF NOT EXISTS chat_sessions (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          user_id TEXT NOT NULL,
          session_id TEXT NOT NULL,
          title TEXT NOT NULL,
          messages_json TEXT NOT NULL,
          api_history_json TEXT NOT NULL,
          updated_at TEXT NOT NULL,
          UNIQUE(user_id, session_id)
        )
      """)

      # Seed 3 default accounts (hocsinh, giaovien, admin) once
      seeded_v2 = conn.execute(
          "SELECT value FROM system_settings WHERE key = 'DEFAULT_ACCOUNTS_V2_SEEDED'"
      ).fetchone()
      if seeded_v2 is None:
        now_seed = datetime.now(timezone.utc).isoformat()
        defaults = [
            (STUDENT_USERNAME, "Học sinh Vật lý", STUDENT_PASSWORD, "student"),
            (TEACHER_USERNAME, "Giáo viên Vật lý", TEACHER_PASSWORD, "teacher"),
            (ADMIN_USERNAME.lower(), "Quản trị viên", ADMIN_PASSWORD, "admin"),
        ]
        for d_user, d_name, d_pw, d_role in defaults:
          if not d_user:
            continue
          exists = conn.execute(
              "SELECT id FROM users WHERE LOWER(TRIM(username)) = ?",
              (d_user,),
          ).fetchone()
          if exists is None:
            conn.execute(
                """
                INSERT INTO users (username, email, name, password_hash, provider, role, grade, created_at, last_login_at, login_count)
                VALUES (?, '', ?, ?, 'password', ?, '', ?, '', 0)
                """,
                (d_user, d_name, _hash_password(d_pw), d_role, now_seed),
            )
        for flag_k in ("TEACHER_SEEDED", "DEFAULT_ACCOUNTS_V2_SEEDED"):
          conn.execute(
              "INSERT OR IGNORE INTO system_settings (key, value, updated_at) VALUES (?, '1', ?)",
              (flag_k, now_seed),
          )
          conn.execute(
              "INSERT OR IGNORE INTO app_settings (key, value, updated_at) VALUES (?, '1', ?)",
              (flag_k, now_seed),
          )

      if schema_ver < 3:
        conn.execute("PRAGMA user_version = 3")
      conn.commit()
    _INITIALIZED_DB_PATHS.add(db_abs)


def _extract_mcq_options(q_and_opts: str) -> tuple[str, dict] | None:
  """Extract stem and options (A/B/C or A/B/C/D) across separator variants."""
  # 1. Standard or compacted punctuated options: A./A)/A: ... B./B)/B: ... C./C)/C: ... [D./D)/D: ...]
  sep_b = r"(?:[.;!?]\s*|\n\s*|\t|\s+)"
  p4 = re.search(
      rf"(?:^|\n|[.;!?]\s*|\s+)A[.):]\s*(.+?)\s*{sep_b}B[.):]\s*(.+?)\s*{sep_b}C[.):]\s*(.+?)\s*{sep_b}D[.):]\s*(.+)$",
      q_and_opts,
      re.DOTALL,
  )
  if p4:
    stem = re.sub(r"^Câu hỏi trọng tâm:\s*", "", q_and_opts[: p4.start()].strip()).strip()
    opts = {
        "A": p4.group(1).strip().rstrip(";").strip(),
        "B": p4.group(2).strip().rstrip(";").strip(),
        "C": p4.group(3).strip().rstrip(";").strip(),
        "D": p4.group(4).strip(),
    }
    return (stem, opts) if stem and all(opts.values()) else None

  # 2. Genuine 3-option MCQ (A, B, C without D)
  p3 = re.search(
      rf"(?:^|\n|[.;!?]\s*|\s+)A[.):]\s*(.+?)\s*{sep_b}B[.):]\s*(.+?)\s*{sep_b}C[.):]\s*(.+)$",
      q_and_opts,
      re.DOTALL,
  )
  if p3:
    stem = re.sub(r"^Câu hỏi trọng tâm:\s*", "", q_and_opts[: p3.start()].strip()).strip()
    opts = {
        "A": p3.group(1).strip().rstrip(";").strip(),
        "B": p3.group(2).strip().rstrip(";").strip(),
        "C": p3.group(3).strip(),
    }
    return (stem, opts) if stem and all(opts.values()) else None

  # 3. Space-delimited options without punctuation: "...\nA 1,0 s B 2,0 s C 0,5 s D 4,0 s"
  p4_space = re.search(
      r"(?:\n|[?]\s+)A\s+(.+?)\s+B\s+(.+?)\s+C\s+(.+?)\s+D\s+(.+)$",
      q_and_opts,
      re.DOTALL,
  )
  if p4_space:
    end_stem = p4_space.start() + (1 if q_and_opts[p4_space.start() : p4_space.start() + 1] == "?" else 0)
    stem = re.sub(r"^Câu hỏi trọng tâm:\s*", "", q_and_opts[:end_stem].strip()).strip()
    opts = {
        "A": p4_space.group(1).strip().rstrip(";").strip(),
        "B": p4_space.group(2).strip().rstrip(";").strip(),
        "C": p4_space.group(3).strip().rstrip(";").strip(),
        "D": p4_space.group(4).strip(),
    }
    return (stem, opts) if stem and all(opts.values()) else None

  # 4. Option A missing its "A." prefix on a dedicated line before B. ... C. ... D. ...
  p_no_a = re.search(
      rf"\n([^\n]+?)\s*{sep_b}B[.):]\s*(.+?)\s*{sep_b}C[.):]\s*(.+?)\s*{sep_b}D[.):]\s*(.+)$",
      q_and_opts,
      re.DOTALL,
  )
  if p_no_a:
    stem = re.sub(r"^Câu hỏi trọng tâm:\s*", "", q_and_opts[: p_no_a.start()].strip()).strip()
    opts = {
        "A": p_no_a.group(1).strip().rstrip(";").strip(),
        "B": p_no_a.group(2).strip().rstrip(";").strip(),
        "C": p_no_a.group(3).strip().rstrip(";").strip(),
        "D": p_no_a.group(4).strip(),
    }
    return (stem, opts) if stem and all(opts.values()) else None

  return None


def _resolve_mcq_answer_letter(ans_block: str, opts: dict) -> str:
  first_line = (ans_block.splitlines()[0] if ans_block else "").strip()
  m_ans = re.match(r"^([ABCD])(?:[.):\s]|$)", first_line)
  if m_ans and m_ans.group(1) in opts:
    return m_ans.group(1).upper()
  # Fallback when letter is missing before text (e.g. ". Thế năng..." or "Bộ phận đàn hồi...")
  cleaned = re.sub(r"^[.\-:\s]+", "", first_line).strip()
  ans_norm = _norm_text(cleaned)
  if not ans_norm:
    return ""
  best_k = ""
  best_score = 0
  for k, v in opts.items():
    opt_norm = _norm_text(v)
    if not opt_norm:
      continue
    if ans_norm == opt_norm:
      return k
    if len(opt_norm) >= 4 and (ans_norm.startswith(opt_norm) or opt_norm.startswith(ans_norm)):
      if len(opt_norm) > best_score:
        best_score = len(opt_norm)
        best_k = k
  return best_k


def _parse_dung_sai(q_and_opts: str, ans_block: str) -> tuple[str, dict, dict] | None:
  """Parse 4-statement Đúng/Sai question (strictly requires all 4 keys a, b, c, d)."""
  sep = r"(?:[.;!?]\s*|\n\s*|\t|\s+)"
  m_ds = re.search(
      rf"(?:^|\n|\s+)a[.):]\s*(.+?)\s*{sep}b[.):]\s*(.+?)\s*{sep}c[.):]\s*(.+?)\s*{sep}d[.):]\s*(.+)$",
      q_and_opts,
      re.DOTALL | re.IGNORECASE,
  )
  if not m_ds:
    return None
  stem = re.sub(r"^Câu hỏi trọng tâm:\s*", "", q_and_opts[: m_ds.start()].strip()).strip()
  opts = {
      "a": m_ds.group(1).strip().rstrip(";").strip(),
      "b": m_ds.group(2).strip().rstrip(";").strip(),
      "c": m_ds.group(3).strip().rstrip(";").strip(),
      "d": m_ds.group(4).strip(),
  }
  if not stem or not all(opts.values()):
    return None

  first_line = (ans_block.splitlines()[0] if ans_block else "").strip()
  pairs = re.findall(
      r"\b([abcd])\s*[.):\-]?\s*(đúng|sai|true|false|đ|s)\b",
      first_line or ans_block[:200],
      re.IGNORECASE,
  )
  ans_map = {}
  for k, val in pairs:
    ans_map[k.lower()] = val.strip().lower() in ("đúng", "dung", "true", "đ")
  if set(ans_map.keys()) != {"a", "b", "c", "d"}:
    return None
  return stem, opts, ans_map


def _parse_mcq_from_node(node: dict) -> dict | None:
  dang_raw = str(node.get("dang_cau_hoi") or "trac_nghiem").strip().lower()
  if dang_raw == "ly_thuyet":
    return None

  th = str(node.get("theory", "")).strip()
  primary = re.split(r"\n\s*•\s*Câu hỏi mở rộng:", th, maxsplit=1)[0].strip()
  parts = re.split(
      r"\n\s*Đáp án(?:\s*&\s*Kiến thức chuẩn SGK)?\s*:\s*",
      primary,
      maxsplit=1,
  )
  if len(parts) < 2:
    return None
  q_and_opts, ans_block = parts[0].strip(), parts[1].strip()

  if dang_raw == "dung_sai":
    parsed_ds = _parse_dung_sai(q_and_opts, ans_block)
    if not parsed_ds:
      return None
    q_stem, opts, correct_ans = parsed_ds
  elif dang_raw == "tra_loi_ngan":
    q_stem = re.sub(r"^Câu hỏi trọng tâm:\s*", "", q_and_opts).strip()
    first_ans = (ans_block.splitlines()[0] if ans_block else "").strip()
    first_ans = re.sub(r"^(?:Đáp án(?:\s*đúng)?\s*[:\-]\s*)", "", first_ans, flags=re.IGNORECASE).strip()
    if not q_stem or not first_ans:
      return None
    opts = {}
    correct_ans = first_ans
  else:
    parsed_mcq = _extract_mcq_options(q_and_opts)
    if not parsed_mcq:
      return None
    q_stem, opts = parsed_mcq
    ans_letter = _resolve_mcq_answer_letter(ans_block, opts)
    if not ans_letter:
      return None
    correct_ans = ans_letter

  q_stem = re.sub(
      r"(?:hình\s+)?STT\d+_[A-Za-z0-9_]+\.(?:png|jpg|jpeg)",
      "hình minh họa SGK",
      q_stem,
      flags=re.IGNORECASE,
  )

  valid_images = []
  for img in node.get("related_images", []):
    src = str(img.get("src", "")).replace("\\", "/")
    if src and os.path.exists(os.path.join(BASE_DIR, src)):
      valid_images.append({
          "src": src,
          "caption": img.get("caption", "Hình minh họa SGK"),
      })

  raw_chapter = str(node.get("chapter", "")).strip()
  conditions = str(node.get("conditions", "")).strip()
  raw_bai = str(node.get("bai", "")).strip()
  lop_str = str(node.get("grade", "")).strip()
  raw_tr_node = str(node.get("trang", "")).strip()
  m_tr_node = re.search(r"(\d{1,3})", raw_tr_node)
  m_tr = re.search(r"Trang\s*(\d+)", f"{raw_chapter} {conditions}", re.IGNORECASE)
  trang_val = (m_tr_node.group(1) if m_tr_node else "") or (m_tr.group(1) if m_tr else "")

  def _is_generic_ch(val: str) -> bool:
    n = _norm_text(val)
    if not n or n in ("vat ly", "vat li", "khoa hoc tu nhien", f"lop {lop_str}"):
      return True
    return n.startswith("sgk ") and ("trang " in n or "cd" in n or "canh dieu" in n)

  chapter = ""
  if not _is_generic_ch(raw_chapter):
    chapter = raw_chapter
  else:
    for c_item in node.get("concepts") or []:
      c_txt = str(c_item or "").strip()
      if not _is_generic_ch(c_txt):
        chapter = c_txt
        break
  if not chapter:
    m_cd = re.search(r"(?:Chương|Chủ đề)\s+([^)\.]+)", conditions, re.IGNORECASE)
    if m_cd and not _is_generic_ch(m_cd.group(1)):
      chapter = m_cd.group(1).strip()
  if not chapter:
    chapter = (
        f"Chuyên đề Vật lý Lớp {lop_str}"
        if lop_str in ("10", "11", "12")
        else f"Chuyên đề KHTN (Vật lý) Lớp {lop_str}"
    )

  chapter, bai = _resolve_official_chapter_and_lesson(
      lop_str=lop_str,
      chapter=chapter,
      raw_bai=raw_bai,
      trang_val=trang_val,
      question_text=q_stem,
  )

  mon_val = (
      "Khoa học tự nhiên (Vật lý)" if lop_str in ("6", "7", "8", "9") else "Vật lý"
  )
  bo_sach_val = str(node.get("bo_sach", "")).strip() or "Cánh Diều"
  phan_mon = str(node.get("phan_mon", "")).strip().lower() or "vat_ly"
  ans_input_type = (
      _classify_short_answer_style(str(correct_ans), q_stem)
      if (dang_raw or "trac_nghiem") == "tra_loi_ngan"
      else ""
  )
  return {
      "id": str(node.get("id", "")).strip(),
      "mon": mon_val,
      "phan_mon": phan_mon,
      "bo_sach": bo_sach_val,
      "lop": lop_str,
      "chuong": chapter,
      "bai": bai,
      "trang": trang_val,
      "muc_do": str(node.get("muc_do", "")).strip(),
      "dang_cau_hoi": dang_raw or "trac_nghiem",
      "answer_input_type": ans_input_type,
      "question": q_stem,
      "options": opts,
      "correct_answer": correct_ans,
      "explanation": ans_block,
      "source": conditions or raw_chapter or chapter,
      "images": valid_images,
  }


def load_question_bank(force_reload: bool = False, only_physics: bool = False) -> list[dict]:
  global _QUESTION_CACHE, _QUESTION_CACHE_MTIME, _PROMPT_SAMPLES_CACHE, _PROMPT_SAMPLES_MTIME
  cur_mtime = os.path.getmtime(DATASET_PATH) if os.path.exists(DATASET_PATH) else 0.0
  stale_on_disk = (_QUESTION_CACHE is not None) and (cur_mtime != _QUESTION_CACHE_MTIME)
  if force_reload or stale_on_disk:
    _PROMPT_SAMPLES_CACHE = None
    _PROMPT_SAMPLES_MTIME = 0.0
  if _QUESTION_CACHE is None or force_reload or stale_on_disk:
    bank = []
    if os.path.exists(DATASET_PATH):
      with open(DATASET_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
      for node in data.get("nodes", []):
        parsed = _parse_mcq_from_node(node)
        if parsed:
          bank.append(parsed)
    _QUESTION_CACHE = bank
    _QUESTION_CACHE_MTIME = cur_mtime
  if only_physics:
    return [
        q for q in _QUESTION_CACHE
        if _is_physics_topic(q.get("chuong", ""), q.get("phan_mon", "vat_ly"))
    ]
  return _QUESTION_CACHE


def get_quiz_filters() -> dict:
  bank = load_question_bank(only_physics=True)
  lops = sorted(
      {q["lop"] for q in bank if q.get("lop")},
      key=lambda x: int(x) if x.isdigit() else 99,
  )
  chapters_by_lop: dict[str, list[str]] = {}
  lessons_by_chapter: dict[str, list[str]] = {}
  lessons_by_lop_chapter: dict[str, dict[str, list[str]]] = {}
  chapter_counts_by_lop_dang: dict[str, dict[str, dict[str, int]]] = {}
  lesson_counts_by_lop_chapter_dang: dict[str, dict[str, dict[str, dict[str, int]]]] = {}
  muc_do_counts: dict[str, int] = {}
  dang_counts: dict[str, int] = {}
  tree: dict[str, dict[str, dict[str, dict]]] = {}

  for q in bank:
    lop = q.get("lop", "")
    ch = q.get("chuong", "")
    bai = q.get("bai", "")
    md = q.get("muc_do") or "chua_gan_nhan"
    dg = q.get("dang_cau_hoi") or "trac_nghiem"
    if lop and ch:
      chapters_by_lop.setdefault(lop, [])
      if ch not in chapters_by_lop[lop]:
        chapters_by_lop[lop].append(ch)
      ch_cnts = chapter_counts_by_lop_dang.setdefault(lop, {}).setdefault(
          ch, {"all": 0, "trac_nghiem": 0, "dung_sai": 0, "tra_loi_ngan": 0}
      )
      ch_cnts["all"] += 1
      if dg in ch_cnts:
        ch_cnts[dg] += 1
      if bai:
        by_ch = lessons_by_lop_chapter.setdefault(lop, {}).setdefault(ch, [])
        if bai not in by_ch:
          by_ch.append(bai)
        b_cnts = (
            lesson_counts_by_lop_chapter_dang
            .setdefault(lop, {})
            .setdefault(ch, {})
            .setdefault(bai, {"all": 0, "trac_nghiem": 0, "dung_sai": 0, "tra_loi_ngan": 0})
        )
        b_cnts["all"] += 1
        if dg in b_cnts:
          b_cnts[dg] += 1
    if ch and bai:
      lessons_by_chapter.setdefault(ch, [])
      if bai not in lessons_by_chapter[ch]:
        lessons_by_chapter[ch].append(bai)
    muc_do_counts[md] = muc_do_counts.get(md, 0) + 1
    dang_counts[dg] = dang_counts.get(dg, 0) + 1

    if lop and ch and dg in ("trac_nghiem", "dung_sai", "tra_loi_ngan"):
      ch_map = tree.setdefault(lop, {})
      b_map = ch_map.setdefault(ch, {})
      b_key = bai or "Nội dung tổng hợp"
      info = b_map.setdefault(
          b_key, {"count": 0, "nhan_biet": 0, "thong_hieu": 0, "van_dung": 0, "by_format": {"trac_nghiem": 0, "dung_sai": 0, "tra_loi_ngan": 0}}
      )
      info["count"] += 1
      info["by_format"][dg] = info["by_format"].get(dg, 0) + 1
      if md in ("nhan_biet", "thong_hieu", "van_dung"):
        info[md] += 1

  def _lesson_sort_key(name: str) -> tuple[int, int, str]:
    m = re.search(r"(\d+)", name)
    return (0, int(m.group(1)), name) if m else (1, 0, name)

  def _chapter_sort_key(name: str) -> tuple[int, int, str]:
    n_norm = _norm_text(name)
    if n_norm == "mo dau" or n_norm.startswith("mo dau:") or n_norm.startswith("bai mo dau"):
      return (0, 0, name)
    num_s = _extract_chuong_num(n_norm)
    return (0, int(num_s), name) if num_s.isdigit() else (1, 999, name)

  for lop, ch_arr in chapters_by_lop.items():
    ch_arr.sort(key=_chapter_sort_key)
  for ch, b_arr in lessons_by_chapter.items():
    b_arr.sort(key=_lesson_sort_key)
  for lop, ch_dict in lessons_by_lop_chapter.items():
    for ch, b_arr in ch_dict.items():
      b_arr.sort(key=_lesson_sort_key)

  teacher_hierarchy: dict[str, dict] = {}
  for lop in lops:
    ch_list = []
    lop_total = 0
    for ch_name, b_map in tree.get(lop, {}).items():
      lessons = []
      ch_total = 0
      for b_name in sorted(b_map.keys(), key=_lesson_sort_key):
        st = b_map[b_name]
        ch_total += st["count"]
        lessons.append({
            "name": b_name,
            "count": st["count"],
            "by_format": st.get("by_format", {}),
            "levels": {
                "nhan_biet": st["nhan_biet"],
                "thong_hieu": st["thong_hieu"],
                "van_dung": st["van_dung"],
            },
        })
      lop_total += ch_total
      ch_list.append({"name": ch_name, "count": ch_total, "lessons": lessons})
    ch_list.sort(key=lambda x: _chapter_sort_key(x["name"]))
    teacher_hierarchy[lop] = {"total": lop_total, "chapters": ch_list}

  return {
      "total_questions": len(bank),
      "lops": lops,
      "chapters_by_lop": chapters_by_lop,
      "lessons_by_chapter": lessons_by_chapter,
      "lessons_by_lop_chapter": lessons_by_lop_chapter,
      "chapter_counts_by_lop_dang": chapter_counts_by_lop_dang,
      "lesson_counts_by_lop_chapter_dang": lesson_counts_by_lop_chapter_dang,
      "muc_do_counts": muc_do_counts,
      "dang_cau_hoi_counts": dang_counts,
      "teacher_hierarchy": teacher_hierarchy,
  }


def generate_quiz(
    lop: str = "",
    chuong: str = "",
    bai: str = "",
    muc_do: str = "",
    dang_cau_hoi: str = "trac_nghiem",
    so_cau: int = 5,
    exclude_ids: list[str] | None = None,
    strict_topic: bool = False,
    user_id: str = "",
    mixed_counts: dict | None = None,
) -> dict:
  bank = load_question_bank(only_physics=True)
  exclude_set = set(exclude_ids or [])

  lop_c = str(lop or "").strip()
  m_lop_num = re.search(r"\b(6|7|8|9|10|11|12)\b", lop_c)
  if m_lop_num:
    lop_c = m_lop_num.group(1)
  chuong_n = _norm_text(chuong)
  bai_n = _norm_text(bai)
  muc_do_c = str(muc_do or "").strip().lower()
  dang_c = str(dang_cau_hoi or "trac_nghiem").strip().lower()
  requested_count = max(1, min(int(so_cau or 5), 30))
  if dang_c == "mixed":
      mc = mixed_counts or {}
      counts = {
          "trac_nghiem": max(0, min(int(mc.get("trac_nghiem", 0) or 0), 30)),
          "dung_sai": max(0, min(int(mc.get("dung_sai", 0) or 0), 20)),
          "tra_loi_ngan": max(0, min(int(mc.get("tra_loi_ngan", 0) or 0), 20)),
      }
      if sum(counts.values()) <= 0:
        counts = {"trac_nghiem": 3, "dung_sai": 2, "tra_loi_ngan": 1}

      picked_all: list[dict] = []
      used_ids = set(exclude_ids or [])
      for fmt_key, fmt_cnt in counts.items():
        if fmt_cnt <= 0:
          continue
        sub = generate_quiz(
            lop=lop,
            chuong=chuong,
            bai=bai,
            muc_do=muc_do,
            dang_cau_hoi=fmt_key,
            so_cau=fmt_cnt,
            exclude_ids=list(used_ids),
            strict_topic=strict_topic,
            user_id=user_id,
        )
        for q in sub.get("questions", []):
          picked_all.append(q)
          used_ids.add(q["id"])

      if not picked_all:
        return {
            "status": "empty",
            "questions": [],
            "total_available": 0,
            "requested_count": sum(counts.values()),
            "exact_match_count": 0,
            "supplemented_count": 0,
            "message": "Hiện chưa có câu hỏi phù hợp cho bộ lọc tùy chỉnh bạn chọn.",
        }
      random.shuffle(picked_all)
      return {
          "status": "ok",
          "questions": picked_all,
          "total_available": len(picked_all),
          "exact_available": len(picked_all),
          "requested_count": sum(counts.values()),
          "exact_match_count": len(picked_all),
          "supplemented_count": 0,
          "message": f"Đã tạo đề tùy chỉnh {len(picked_all)}/{sum(counts.values())} câu (TN/Đ-S/TLN).",
      }

  def _match_grade_and_dang(q: dict) -> bool:
    if q["id"] in exclude_set:
      return False
    if lop_c and lop_c.lower() not in ("all", "tất cả"):
      if str(q.get("lop", "")).strip() != lop_c:
        return False
    if dang_c and dang_c not in ("all", "tất cả", "tat_ca"):
      if str(q.get("dang_cau_hoi", "")).strip().lower() != dang_c:
        return False
    return True

  # Strict same-grade & same-format base pool (never crosses grade boundaries!)
  base_pool = [q for q in bank if _match_grade_and_dang(q)]

  has_chuong_req = bool(chuong_n and chuong_n not in ("all", "tat ca"))
  has_bai_req = bool(bai_n and bai_n not in ("all", "tat ca"))
  has_muc_do_req = bool(muc_do_c and muc_do_c not in ("all", "tất cả", "tat_ca"))

  tier1 = []
  tier2 = []  # same lop + chuong + bai + dang, relax muc_do
  tier3 = []  # same lop + chuong + dang, relax bai & muc_do
  tier4 = []  # same lop + dang, relax chuong & bai & muc_do
  for q in base_pool:
    m_ch = (not has_chuong_req) or _matches_chuong_filter(q.get("chuong", ""), q.get("bai", ""), chuong)
    m_bai = (not has_bai_req) or _matches_bai_filter(q.get("bai", ""), q.get("source", ""), q.get("chuong", ""), bai)
    m_md = (not has_muc_do_req) or (str(q.get("muc_do", "")).strip().lower() == muc_do_c)
    if m_ch and m_bai and m_md:
      tier1.append(q)
    elif m_ch and m_bai:
      tier2.append(q)
    elif m_ch:
      tier3.append(q)
    else:
      tier4.append(q)

  if has_chuong_req and not tier1 and not tier2 and not tier3:
    for q in base_pool:
      content_hay = _norm_text(
          f"{q.get('chuong', '')} {q.get('bai', '')} {q.get('question', '')} {q.get('explanation', '')} {q.get('source', '')}"
      )
      if _topic_tokens_match_text(chuong, content_hay):
        m_bai = (not has_bai_req) or _matches_bai_filter(q.get("bai", ""), q.get("source", ""), q.get("chuong", ""), bai)
        m_md = (not has_muc_do_req) or (str(q.get("muc_do", "")).strip().lower() == muc_do_c)
        if m_bai and m_md:
          tier1.append(q)
        elif m_bai:
          tier2.append(q)
        else:
          tier3.append(q)

  if strict_topic and has_chuong_req and not tier1 and not tier2 and not tier3:
    return {
        "status": "empty",
        "questions": [],
        "total_available": 0,
        "requested_count": requested_count,
        "exact_match_count": 0,
        "supplemented_count": 0,
        "message": (
            f"Hiện ngân hàng câu hỏi Lớp {lop_c or 'đã chọn'} chưa có câu trắc nghiệm khớp đúng chủ đề \"{chuong}\". "
            "Bạn hãy thử nêu tên chương/bài cụ thể hơn hoặc yêu cầu tôi tự soạn câu hỏi luyện tập theo SGK nhé!"
        ),
    }

  if not base_pool:
    label_map = {
        "trac_nghiem": "Trắc nghiệm nhiều lựa chọn",
        "dung_sai": "Đúng / Sai (4 ý a, b, c, d)",
        "tra_loi_ngan": "Trả lời ngắn",
    }
    dang_label = label_map.get(dang_c, dang_c or "đã chọn")
    return {
        "status": "empty",
        "questions": [],
        "total_available": 0,
        "requested_count": requested_count,
        "exact_match_count": 0,
        "supplemented_count": 0,
        "message": (
            f"Hiện chưa có câu hỏi phù hợp cho bộ lọc bạn chọn (Dạng: {dang_label}"
            + (f", Lớp: {lop_c}" if lop_c and lop_c.lower() not in ("all", "tất cả") else "")
            + (f", {chuong}" if has_chuong_req else "")
            + (f", Mức độ: {muc_do_c}" if has_muc_do_req else "")
            + "). Bạn hãy thử chọn sang Bài học, Mức độ hoặc Dạng câu hỏi khác nhé!"
        ),
    }

  # Fill requested_count progressively while strictly staying inside the same grade & format.
  # Source 1 (priority): unresolved wrong_questions matching the selected scope; Source 2: question bank.
  picked: list[dict] = []
  picked_ids: set[str] = set()
  exact_picked_cnt = 0
  wrong_priority_cnt = 0

  uid_clean = (user_id or "").strip().lower()
  if uid_clean and uid_clean != "guest":
    try:
      init_sqlite()
      with _get_conn() as conn:
        w_rows = conn.execute(
            "SELECT question_id FROM wrong_questions WHERE user_id = ? AND resolved = 0 ORDER BY wrong_count DESC, last_wrong_at DESC",
            (uid_clean,),
        ).fetchall()
      wrong_id_order = [str(r[0]) for r in w_rows if r and r[0]]
      if wrong_id_order:
        wrong_id_set = set(wrong_id_order)
        tier1_ids = {q["id"] for q in tier1}
        for tier_list in (tier1, tier2, tier3):
          if len(picked) >= requested_count:
            break
          w_matches = [q for q in tier_list if q["id"] in wrong_id_set and q["id"] not in picked_ids]
          for q in w_matches:
            if len(picked) >= requested_count:
              break
            picked.append(q)
            picked_ids.add(q["id"])
            wrong_priority_cnt += 1
            if q["id"] in tier1_ids:
              exact_picked_cnt += 1
    except Exception:
      pass

  for tier_idx, tier_list in enumerate((tier1, tier2, tier3, tier4), start=1):
    need = requested_count - len(picked)
    if need <= 0:
      break
    avail = [q for q in tier_list if q["id"] not in picked_ids]
    if not avail:
      continue
    take = avail if len(avail) <= need else random.sample(avail, need)
    for q in take:
      picked.append(q)
      picked_ids.add(q["id"])
    if tier_idx == 1:
      exact_picked_cnt += len(take)

  random.shuffle(picked)
  supplemented_cnt = max(0, len(picked) - exact_picked_cnt)
  safe_questions = []
  for q in picked:
    safe_questions.append({
        "id": q["id"],
        "mon": q.get("mon", ""),
        "lop": q["lop"],
        "chuong": q["chuong"],
        "bai": q["bai"],
        "trang": q.get("trang", ""),
        "muc_do": q["muc_do"],
        "dang_cau_hoi": q["dang_cau_hoi"],
        "answer_input_type": q.get("answer_input_type", ""),
        "question": q["question"],
        "options": q["options"],
        "source": q["source"],
        "topic_label": _format_review_topic_label(q),
        "images": _select_primary_quiz_image(q["images"], q["question"], q.get("options")),
    })

  if supplemented_cnt > 0:
    msg = (
        f"Đã tạo đủ {len(safe_questions)}/{requested_count} câu hỏi Lớp {lop_c or 'đã chọn'} "
        f"(gồm {exact_picked_cnt} câu khớp đúng bộ lọc hẹp và bổ sung {supplemented_cnt} câu cùng khối lớp & dạng bài để đủ số lượng)."
    )
  else:
    msg = f"Đã lấy đủ {len(safe_questions)}/{len(tier1)} câu hỏi thật từ kho dữ liệu."

  return {
      "status": "ok",
      "questions": safe_questions,
      "total_available": len(tier1) if len(tier1) >= len(safe_questions) else len(base_pool),
      "exact_available": len(tier1),
      "requested_count": requested_count,
      "exact_match_count": exact_picked_cnt,
      "supplemented_count": supplemented_cnt,
      "message": msg,
  }


def get_chapter_prompt_samples(force_reload: bool = False) -> dict:
  """Build dynamic Lớp -> Chương -> Prompt mẫu lists grounded in mmkg_dataset.json."""
  global _PROMPT_SAMPLES_CACHE, _PROMPT_SAMPLES_MTIME
  cur_mtime = os.path.getmtime(DATASET_PATH) if os.path.exists(DATASET_PATH) else 0.0
  if _PROMPT_SAMPLES_CACHE is not None and not force_reload and cur_mtime == _PROMPT_SAMPLES_MTIME:
    return _PROMPT_SAMPLES_CACHE

  lops = ["6", "7", "8", "9", "10", "11", "12"]
  chapters_meta: dict[str, dict[str, dict]] = {g: {} for g in lops}

  if os.path.exists(DATASET_PATH):
    with open(DATASET_PATH, "r", encoding="utf-8") as f:
      payload = json.load(f)
    for n in payload.get("nodes", []):
      ch_raw = str(n.get("chuong") or n.get("chapter") or "").strip()
      if not _is_physics_topic(ch_raw, str(n.get("phan_mon") or "vat_ly")):
        continue
      g = str(n.get("grade") or n.get("lop") or "").strip()
      if g not in chapters_meta:
        continue
      ch = ch_raw
      if not ch:
        continue
      ch_norm = _norm_text(ch)
      if ch_norm in ("muc luc", "phu luc", "mo dau", "vat ly", "khoa hoc tu nhien"):
        continue
      if ch_norm.startswith("sgk "):
        continue
      bai = str(n.get("bai") or "").strip()
      tr_raw = str(n.get("trang") or "").strip()
      tr_int = int(tr_raw) if tr_raw.isdigit() else 9999
      info = chapters_meta[g].setdefault(
          ch,
          {"min_page": tr_int, "bais": [], "topics": []},
      )
      if tr_int < info["min_page"]:
        info["min_page"] = tr_int
      if bai and not _norm_text(bai).startswith("bai tap") and bai not in info["bais"]:
        info["bais"].append(bai)
      if str(n.get("dang_cau_hoi", "")) == "ly_thuyet":
        tt = str(n.get("title") or "").strip()
        if tt and len(tt) <= 100 and tt not in info["topics"]:
          info["topics"].append(tt)

  chapters_by_lop: dict[str, list[str]] = {}
  prompts_by_lop_chapter: dict[str, dict[str, list[dict]]] = {}
  for g in lops:
    ch_items = sorted(
        chapters_meta[g].items(),
        key=lambda kv: (kv[1]["min_page"], _extract_chuong_num(_norm_text(kv[0])) or "99", kv[0]),
    )
    ch_names = [k for k, _ in ch_items]
    chapters_by_lop[g] = ch_names
    prompts_by_lop_chapter[g] = {}
    for ch_name, info in ch_items:
      bais = info["bais"]
      topics = info["topics"]
      bai_1 = bais[0] if bais else ch_name
      bai_2 = bais[1] if len(bais) > 1 else bai_1
      topic_1 = topics[0] if topics else bai_1
      subj = "KHTN (Vật lý)" if g in ("6", "7", "8", "9") else "Vật lý"
      prompts_by_lop_chapter[g][ch_name] = [
          {
              "tag": "Lý thuyết & Công thức",
              "text": f"Giải thích khái niệm \"{topic_1}\" và các công thức cần nhớ trong {bai_1} ({ch_name}, Lớp {g}).",
          },
          {
              "tag": "Điều kiện & Lỗi sai",
              "text": f"Nêu bản chất hiện tượng, đơn vị đo SI và những lỗi hay nhầm trong {bai_2} ({ch_name}, Lớp {g}).",
          },
          {
              "tag": "Phương pháp giải bài",
              "text": f"Tổng hợp công thức và phương pháp giải các dạng bài tập trọng tâm của {ch_name} ({subj} Lớp {g}).",
          },
          {
              "tag": "Luyện trắc nghiệm",
              "text": f"Cho tôi 5 câu trắc nghiệm Lớp {g} {ch_name}",
          },
      ]

  _PROMPT_SAMPLES_CACHE = {
      "lops": lops,
      "chapters_by_lop": chapters_by_lop,
      "prompts_by_lop_chapter": prompts_by_lop_chapter,
  }
  _PROMPT_SAMPLES_MTIME = cur_mtime
  return _PROMPT_SAMPLES_CACHE


def _normalize_short_answer(val: str) -> str:
  s = str(val or "").strip().lower().replace(",", ".")
  s = re.sub(r"\s+", "", s)
  return s


def _normalize_symbol_expr(raw: str) -> str:
  """Normalize Greek/SI keyboard shorthand in short answers (e.g. 'pi rad' == 'π rad', 'wA' == 'ωA', 'uF' == 'µF')."""
  s = str(raw or "").strip()
  if not s:
    return ""
  s = s.replace("$", "")
  s = re.sub(r"\\(?:text|mathrm)\{([^}]*)\}", r"\1", s)
  for pat, rep in (
      (r"\\pi\b", "pi"),
      (r"\\omega\b", "w"),
      (r"\\lambda\b", "lambda"),
      (r"\\varphi\b|\\phi\b|\\Phi\b", "phi"),
      (r"\\alpha\b", "a"),
      (r"\\beta\b", "beta"),
      (r"\\gamma\b", "gamma"),
      (r"\\theta\b", "theta"),
      (r"\\Delta\b|\\delta\b", "delta"),
      (r"\\mu\b", "u"),
      (r"\\Omega\b", "ohm"),
  ):
    s = re.sub(pat, rep, s)
  for ch, rep in (
      ("π", "pi"),
      ("Π", "pi"),
      ("ω", "w"),
      ("Ω", "ohm"),
      ("λ", "lambda"),
      ("φ", "phi"),
      ("ϕ", "phi"),
      ("Φ", "phi"),
      ("α", "a"),
      ("β", "beta"),
      ("γ", "gamma"),
      ("θ", "theta"),
      ("Δ", "delta"),
      ("δ", "delta"),
      ("µ", "u"),
      ("μ", "u"),
  ):
    s = s.replace(ch, rep)
  s = _norm_text(s)
  s = re.sub(r"\bomega\b", "w", s)
  s = re.sub(r"\balpha\b", "a", s)
  s = re.sub(r"\bmicro\s*(?=[fcasvm])", "u", s)
  s = re.sub(r"(?<=\d),(?=\d)", ".", s)
  s = re.sub(r"[·*×\s]", "", s)
  # Strip multiplication dot between letters/symbols (e.g. w.A -> wa) while keeping decimal dots between digits
  s = re.sub(r"(?<!\d)\.(?!\d)", "", s)
  return s


def _extract_leading_number(raw: str) -> float | None:
  """Extract only the leading numeric value before units (avoids merging exponents like m3/cm2 into the number)."""
  s = str(raw or "").strip()
  if not s:
    return None
  # Collapse thousand-separator spaces such as '2 750' -> '2750', '19 300' -> '19300'
  prev = None
  while prev != s:
    prev = s
    s = re.sub(r"(?<=\d)\s+(?=\d{3}(?!\d))", "", s)
  # Convert Vietnamese decimal comma to dot (e.g. '2,5' -> '2.5')
  s = re.sub(r"(?<=\d),(?=\d)", ".", s)
  s_n = _norm_text(s)
  # Match leading number optionally preceded by 'xap xi' / 'khoang' / '~' / 'symbol ='
  m = re.match(
      r"^(?:(?:xap\s*xi|khoang|~|≈)\s*|(?:[a-z]{1,4}\s*=\s*))?([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)(?:\s*(?:$|[^0-9.,]))",
      s_n,
  )
  if not m:
    return None
  try:
    return float(m.group(1))
  except Exception:
    return None


_SHORT_ANS_STOPWORDS = {
    "cua", "la", "va", "voi", "trong", "khi", "cac", "nhung", "mot", "co",
    "duoc", "bang", "cho", "tren", "duoi", "tai", "ve", "tu", "den", "ra",
    "vao", "theo", "nhu", "nay", "do", "thi", "se", "di", "len", "xuong",
    "su", "viec", "loai", "thiet", "bi", "hinh", "anh", "dua",
    "don", "vi", "ki", "hieu", "ky", "xap", "xi", "khoang",
}

_SHORT_ANS_ANTONYM_PAIRS = (
    ("tang", "giam"),
    ("thuan", "nghich"),
    ("song song", "noi tiep"),
    ("lon hon", "nho hon"),
    ("nhieu hon", "it hon"),
    ("cao hon", "thap hon"),
    ("nhanh hon", "cham hon"),
    ("noi", "chim"),
    ("duong", "am"),
    ("hoi tu", "phan ki"),
    ("phat dong", "can"),
    ("anh that", "anh ao"),
)


def _canonicalize_short_text(raw: str) -> str:
  pre = str(raw or "")
  for ch, rep in (
      ("π", " pi "),
      ("ω", " omega "),
      ("λ", " lambda "),
      ("φ", " phi "),
      ("ϕ", " phi "),
      ("Δ", " delta "),
      ("µ", " u"),
      ("μ", " u"),
      ("Ω", " ohm "),
  ):
    pre = pre.replace(ch, rep)
  s = _norm_text(pre)
  s = s.replace("di-ot", "diot").replace("di ot", "diot")
  s = s.replace("phan ky", "phan ki")
  s = re.sub(r"\bchu\s+ky\b", "chu ki", s)
  s = re.sub(r"\btkht\b", "thau kinh hoi tu", s)
  s = re.sub(r"\btkpk\b", "thau kinh phan ki", s)
  s = re.sub(r"\bkhong\s+thuc\s+hien\s+cong\b", "khong sinh cong", s)
  s = re.sub(r"\bgiam\s+(?:di\s+)?(?:2\s*lan|hai\s+lan|1/2|mot\s+phan\s+hai|mot\s+nua)\b", "giam mot nua", s)
  s = re.sub(r"\btang\s+(?:len\s+)?(?:gap\s+doi|2\s*lan|hai\s+lan)\b", "tang gap doi", s)
  s = re.sub(r"\btang\s+(?:len\s+)?(?:gap\s+)?3\s*lan\b", "tang 3 lan", s)
  s = re.sub(r"[^a-z0-9/=+.\-\s]", " ", s)
  return re.sub(r"\s+", " ", s).strip()


def _grade_short_answer(user_ans: str, correct: str, question_text: str = "") -> bool:
  u_raw = str(user_ans or "").strip()
  c_raw = str(correct or "").strip()
  if not u_raw or not c_raw:
    return False

  # 1. Exact compact match, Greek/SI keyboard shorthand & formula equivalence
  # (e.g. 'p = d.h' == 'p = d*h' == 'p = dh', 'pi rad' == 'π rad', 'wA' == 'ωA', '3 uF' == '3 µF')
  u_compact = _normalize_short_answer(u_raw)
  c_compact = _normalize_short_answer(c_raw)
  if u_compact == c_compact:
    return True
  u_sym = _normalize_symbol_expr(u_raw)
  c_sym = _normalize_symbol_expr(c_raw)
  if u_sym and c_sym and u_sym == c_sym:
    return True
  u_f = re.sub(r"[·*×.\s]", "", _norm_text(u_raw))
  c_f = re.sub(r"[·*×.\s]", "", _norm_text(c_raw))
  if "=" in c_f and (u_f == c_f or (u_sym and u_sym == c_sym)):
    return True

  # 2. Leading numeric comparison (safe for units with exponents like kg/m3, cm3, m2)
  c_num = _extract_leading_number(c_raw)
  u_num = _extract_leading_number(u_raw)
  if c_num is not None and u_num is not None:
    return abs(u_num - c_num) <= max(1e-3, abs(c_num) * 0.01)

  # 3. Text & semantic matching with antonym guard
  u_can = _canonicalize_short_text(u_raw)
  c_can = _canonicalize_short_text(c_raw)
  if not u_can or not c_can:
    return False
  if u_can == c_can:
    return True

  # Antonym polarity guard: reject opposite-meaning answers immediately
  for a, b in _SHORT_ANS_ANTONYM_PAIRS:
    c_has_a = bool(re.search(rf"\b{re.escape(a)}\b", c_can))
    c_has_b = bool(re.search(rf"\b{re.escape(b)}\b", c_can))
    u_has_a = bool(re.search(rf"\b{re.escape(a)}\b", u_can))
    u_has_b = bool(re.search(rf"\b{re.escape(b)}\b", u_can))
    if c_has_a and not c_has_b and u_has_b and not u_has_a:
      return False
    if c_has_b and not c_has_a and u_has_a and not u_has_b:
      return False

  # 3a. Parenthetical aliases / unit symbols (e.g., '(kí hiệu Pa)' -> 'pa', 'Gold (Vàng)' -> 'vang'/'gold')
  paren_aliases = []
  for grp in re.findall(r"\(([^)]+)\)", _norm_text(c_raw)):
    cleaned_grp = re.sub(r"^(?:ki\s+hieu|ky\s+hieu)\s+", "", grp.strip()).strip()
    if cleaned_grp:
      paren_aliases.append(_canonicalize_short_text(cleaned_grp))
  if u_can in paren_aliases and len(u_can) >= 1:
    return True
  # Also allow exact match or concise leading-concept prefix before parenthesis
  # (e.g. 'gold' for 'Gold (Vàng) ...', 'chu kì'/'chu kỳ' for 'Chu kì dao động (T)')
  m_lead_paren = re.match(r"^([a-z0-9\s]{2,45}?)\s*\(", _norm_text(c_raw))
  if m_lead_paren:
    lead_can = _canonicalize_short_text(m_lead_paren.group(1))
    if u_can == lead_can:
      return True
    if len(u_can.split()) >= 2 and lead_can.startswith(u_can + " "):
      return True
  # Check embedded numeric value when correct answer has text + number (e.g., 'Gold (Vàng) với 19 300 kg/m3', '-273 °C', '0,80 V', '12,5%')
  if u_num is not None:
    c_collapsed = re.sub(r"(?<=\d)\s+(?=\d{3}(?!\d))", "", _norm_text(c_raw))
    c_collapsed = re.sub(r"(?<=\d),(?=\d)", ".", c_collapsed)
    emb_matches = re.findall(
        r"(?<![a-z0-9.])([+-]?\d+(?:\.\d+)?)\s*(?:%|°c|oc|do\s*c|k|kg/m3|g/cm3|pa|kpa|atm|n/m2|cm3|m3|lit|ml|g|kg|a|ma|v|mv|kv|wb/s|wb|t|w|kw|kwh|j|kj|mev|ev|bq|ci|mci|ohm|kohm|hz|khz|mhz|s|ngay|nam|gio)\b|(?<![a-z0-9.])([+-]?\d+(?:\.\d+)?)\s*%",
        c_collapsed,
    )
    for g1, g2 in emb_matches:
      num_tok = g1 or g2
      if not num_tok:
        continue
      try:
        emb_val = float(num_tok)
        if abs(u_num - emb_val) <= max(1e-3, abs(emb_val) * 0.01):
          return True
      except Exception:
        pass

  # 3b. Core content token overlap (discounting words merely copied from the question stem)
  # Guard against differing numeric coefficients/multipliers (e.g. '2 pi rad' must NOT match 'π rad')
  u_num_tokens = {n for n in re.findall(r"\d+(?:\.\d+)?", u_can) if n != "1"}
  c_num_tokens = {n for n in re.findall(r"\d+(?:\.\d+)?", c_can) if n != "1"}
  if u_num_tokens != c_num_tokens:
    return False

  def _content_tokens(text_can: str) -> set[str]:
    return {
        t for t in re.findall(r"[a-z0-9]+", text_can)
        if (len(t) >= 2 or t.isdigit()) and t not in _SHORT_ANS_STOPWORDS
    }

  u_toks = _content_tokens(u_can)
  c_toks = _content_tokens(c_can)
  q_toks = _content_tokens(_canonicalize_short_text(question_text)) if question_text else set()
  new_c_toks = c_toks - q_toks if (c_toks - q_toks) else c_toks

  if not u_toks or not c_toks:
    return False

  overlap_all = u_toks & c_toks
  overlap_new = u_toks & new_c_toks
  precision = len(overlap_all) / len(u_toks)
  recall_all = len(overlap_all) / len(c_toks)
  recall_new = len(overlap_new) / len(new_c_toks) if new_c_toks else 0.0

  # Single-token exact match against a unique core answer token (e.g., 'pascal', 'vang', 'diot')
  if len(u_toks) == 1 and u_toks <= new_c_toks and len(new_c_toks) <= 2:
    return True
  # Multi-token concise answer covering the essential new information cleanly
  if len(overlap_new) >= 2 and precision >= 0.75 and (recall_new >= 0.50 or recall_all >= 0.45):
    return True
  if len(u_toks) >= 3 and len(overlap_new) >= 2 and u_can in c_can:
    return True
  if len(overlap_all) >= 2 and precision >= 0.80 and recall_all >= 0.55 and len(overlap_new) >= 1:
    return True
  return False


def _grade_single(q: dict, user_ans) -> tuple[bool, float]:
  fmt = q.get("dang_cau_hoi", "trac_nghiem")
  correct = q.get("correct_answer")

  if fmt == "trac_nghiem":
    u = str(user_ans or "").strip().upper()[:1]
    c = str(correct or "").strip().upper()[:1]
    ok = bool(u and u == c)
    return ok, (1.0 if ok else 0.0)

  if fmt == "dung_sai":
    if not isinstance(user_ans, dict) or not isinstance(correct, dict):
      return False, 0.0
    matched = 0
    for key in ("a", "b", "c", "d"):
      u_v = user_ans.get(key)
      c_v = correct.get(key)
      if isinstance(u_v, str):
        u_v = u_v.strip().lower() in ("true", "1", "dung", "đúng", "d")
      if isinstance(c_v, str):
        c_v = c_v.strip().lower() in ("true", "1", "dung", "đúng", "d")
      if u_v is not None and bool(u_v) == bool(c_v):
        matched += 1
    pt_map = {0: 0.0, 1: 0.1, 2: 0.25, 3: 0.5, 4: 1.0}
    return matched == 4, pt_map.get(matched, 0.0)

  if fmt == "tra_loi_ngan":
    ok = _grade_short_answer(str(user_ans or ""), str(correct or ""), str(q.get("question") or ""))
    return ok, (1.0 if ok else 0.0)

  return False, 0.0


def submit_quiz(
    user_id: str,
    answers: dict,
    question_ids: list[str] | None = None,
    filters: dict | None = None,
) -> dict:
  init_sqlite()
  user_id = (user_id or "guest").strip().lower()
  bank_by_id = {q["id"]: q for q in load_question_bank()}

  target_ids = question_ids or list((answers or {}).keys())
  results = []
  total_points = 0.0
  correct_count = 0
  lessons_to_review = []
  now_iso = datetime.now(timezone.utc).isoformat()

  with _get_conn() as conn:
    for qid in target_ids:
      q = bank_by_id.get(qid)
      if not q:
        wrow = conn.execute(
            "SELECT question_json FROM wrong_questions WHERE user_id = ? AND question_id = ?",
            (user_id, qid),
        ).fetchone()
        if wrow and wrow[0]:
          try:
            q = json.loads(wrow[0])
          except Exception:
            q = None
      if not q:
        continue
      user_ans = (answers or {}).get(qid, "")
      is_correct, pts = _grade_single(q, user_ans)
      total_points += pts
      if is_correct:
        correct_count += 1
        conn.execute(
            "UPDATE wrong_questions SET resolved = 1 WHERE user_id = ? AND question_id = ?",
            (user_id, qid),
        )
      else:
        lesson = _format_review_topic_label(q)
        if lesson and lesson not in lessons_to_review:
          lessons_to_review.append(lesson)
        conn.execute(
            """
            INSERT INTO wrong_questions
              (user_id, question_id, question_json, user_answer_json, correct_answer_json, lesson_ref, lop, chuong, bai, wrong_count, last_wrong_at, resolved)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 0)
            ON CONFLICT(user_id, question_id) DO UPDATE SET
              question_json = excluded.question_json,
              user_answer_json = excluded.user_answer_json,
              lesson_ref = excluded.lesson_ref,
              lop = excluded.lop,
              chuong = excluded.chuong,
              bai = excluded.bai,
              wrong_count = wrong_questions.wrong_count + 1,
              last_wrong_at = excluded.last_wrong_at,
              resolved = 0
            """,
            (
                user_id,
                qid,
                json.dumps(q, ensure_ascii=False),
                json.dumps(user_ans, ensure_ascii=False),
                json.dumps(q["correct_answer"], ensure_ascii=False),
                lesson,
                str(q.get("lop") or ""),
                str(q.get("chuong") or ""),
                str(q.get("bai") or ""),
                now_iso,
            ),
        )

      results.append({
          "id": qid,
          "mon": q.get("mon", ""),
          "lop": q.get("lop", ""),
          "chuong": q.get("chuong", ""),
          "bai": q.get("bai", ""),
          "trang": q.get("trang", ""),
          "topic_label": _format_review_topic_label(q),
          "question": q["question"],
          "options": q["options"],
          "dang_cau_hoi": q["dang_cau_hoi"],
          "answer_input_type": q.get("answer_input_type", ""),
          "user_answer": user_ans,
          "correct_answer": q["correct_answer"],
          "is_correct": is_correct,
          "points": pts,
          "explanation": q["explanation"],
          "source": q["source"],
          "images": _select_primary_quiz_image(q["images"], q["question"], q.get("options")),
      })

    n = len(results)
    correct_count = max(0, min(correct_count, n))
    score_10 = max(0.0, min(10.0, round((total_points / n) * 10.0, 2))) if n > 0 else 0.0
    f_info = filters or {}
    if n > 0:
      conn.execute(
          """
          INSERT INTO quiz_attempts
            (user_id, created_at, lop, chuong, bai, muc_do, dang_cau_hoi, total_questions, correct_count, score_10, details_json)
          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
          """,
          (
              user_id,
              now_iso,
              str(f_info.get("lop", "")),
              str(f_info.get("chuong", "")),
              str(f_info.get("bai", "")),
              str(f_info.get("muc_do", "")),
              str(f_info.get("dang_cau_hoi", "")),
              n,
              correct_count,
              score_10,
              json.dumps(
                  [{"id": r["id"], "is_correct": r["is_correct"]} for r in results],
                  ensure_ascii=False,
              ),
          ),
      )
    conn.commit()

  return {
      "status": "ok",
      "total_questions": len(results),
      "correct_count": correct_count,
      "score_10": score_10,
      "results": results,
      "lessons_to_review": lessons_to_review,
  }


def get_wrong_questions_and_history(
    user_id: str, include_resolved: bool = False, lop: str = ""
) -> dict:
  init_sqlite()
  user_id = (user_id or "guest").strip().lower()
  lop_filter = ""
  m_lf = re.search(r"\b(6|7|8|9|10|11|12)\b", str(lop or "").strip())
  if m_lf:
    lop_filter = m_lf.group(1)

  with _get_conn() as conn:
    where_res = "" if include_resolved else "AND resolved = 0"
    rows = conn.execute(
        f"""
        SELECT question_id, question_json, user_answer_json, correct_answer_json, lesson_ref, wrong_count, last_wrong_at, resolved
        FROM wrong_questions
        WHERE user_id = ? {where_res}
        ORDER BY last_wrong_at DESC
        """,
        (user_id,),
    ).fetchall()

    attempts = conn.execute(
        """
        SELECT id, created_at, lop, chuong, bai, muc_do, dang_cau_hoi, total_questions, correct_count, score_10
        FROM quiz_attempts
        WHERE user_id = ?
        ORDER BY created_at DESC
        LIMIT 30
        """,
        (user_id,),
    ).fetchall()

  bank_by_id = {q["id"]: q for q in load_question_bank()}
  wrong_list = []
  for r in rows:
    q = json.loads(r["question_json"])
    q_bank = bank_by_id.get(r["question_id"], {})
    q_lop = str(q_bank.get("lop") or q.get("lop") or "").strip()
    if lop_filter and q_lop != lop_filter:
      continue
    correct_ans = q_bank.get("correct_answer") if q_bank.get("correct_answer") not in (None, "") else q.get("correct_answer")
    if correct_ans in (None, "") and r["correct_answer_json"]:
      try:
        correct_ans = json.loads(r["correct_answer_json"])
      except Exception:
        correct_ans = r["correct_answer_json"]
    explanation = q_bank.get("explanation") or q.get("explanation", "")
    trang = q_bank.get("trang") or q.get("trang", "")
    chuong_v = q_bank.get("chuong") or q.get("chuong", "")
    bai_v = q_bank.get("bai") or q.get("bai", "")
    chuong_v, bai_v = _resolve_official_chapter_and_lesson(q_lop, chuong_v, bai_v, trang)
    dang_v = q_bank.get("dang_cau_hoi") or q.get("dang_cau_hoi", "trac_nghiem")
    q_txt = q_bank.get("question") or q.get("question", "")
    q_opts = q_bank.get("options") or q.get("options", {})
    raw_images = q_bank.get("images") if q_bank else q.get("images", [])
    safe_images = _select_primary_quiz_image(raw_images, q_txt, q_opts)
    merged_for_label = {"lop": q_lop, "chuong": chuong_v, "bai": bai_v}
    ans_input_type = (
        q_bank.get("answer_input_type")
        or (_classify_short_answer_style(str(correct_ans or ""), q_txt) if dang_v == "tra_loi_ngan" else "")
    )
    wrong_list.append({
        "id": r["question_id"],
        "mon": q_bank.get("mon") or ("Khoa học tự nhiên (Vật lý)" if q_lop in ("6", "7", "8", "9") else "Vật lý"),
        "lop": q_lop,
        "chuong": chuong_v,
        "bai": bai_v,
        "trang": trang,
        "topic_label": _format_review_topic_label(merged_for_label),
        "dang_cau_hoi": dang_v,
        "answer_input_type": ans_input_type,
        "question": q_txt,
        "options": q_opts,
        "correct_answer": correct_ans,
        "explanation": explanation,
        "source": q_bank.get("source") or q.get("source", ""),
        "images": safe_images,
        "last_user_answer": json.loads(r["user_answer_json"]),
        "wrong_count": r["wrong_count"],
        "last_wrong_at": r["last_wrong_at"],
        "resolved": bool(r["resolved"]),
        "mastered": bool(r["resolved"]),
    })

  history_list = []
  for a in attempts:
    row_d = dict(a)
    a_lop_raw = str(row_d.get("lop") or "").strip()
    m_alop = re.search(r"\b(6|7|8|9|10|11|12)\b", a_lop_raw)
    a_lop_num = m_alop.group(1) if m_alop else ""
    if lop_filter and a_lop_num and a_lop_num != lop_filter:
      continue
    tot_q = max(0, int(row_d.get("total_questions") or 0))
    corr_q = max(0, int(row_d.get("correct_count") or 0))
    if tot_q > 0 and corr_q > tot_q:
      corr_q = tot_q
    sc10 = float(row_d.get("score_10") or 0.0)
    sc10 = max(0.0, min(10.0, round(sc10, 2)))
    ch_clean, bai_clean = _resolve_official_chapter_and_lesson(
        a_lop_num, str(row_d.get("chuong") or ""), str(row_d.get("bai") or ""), ""
    ) if (row_d.get("chuong") and str(row_d.get("chuong")).lower() not in ("all", "tất cả")) else ("", "")
    row_d["total_questions"] = tot_q
    row_d["correct_count"] = corr_q
    row_d["score_10"] = sc10
    row_d["accuracy_pct"] = round((corr_q / tot_q) * 100) if tot_q > 0 else 0
    row_d["topic_label"] = ch_clean or (f"Tổng hợp Lớp {a_lop_num}" if a_lop_num else "Ôn tập tổng hợp")
    history_list.append(row_d)

  cluster_map: dict[tuple[str, str, str], dict] = {}
  for item in wrong_list:
    if item.get("resolved"):
      continue
    c_lop = str(item.get("lop") or "").strip()
    c_chuong = str(item.get("chuong") or "").strip() or "Kiến thức trọng tâm"
    c_bai = str(item.get("bai") or "").strip() or c_chuong
    c_key = (c_lop, c_chuong, c_bai)
    entry = cluster_map.get(c_key)
    if entry is None:
      entry = {
          "cluster_key": f"{c_lop}||{c_chuong}||{c_bai}",
          "lop": c_lop,
          "mon": item.get("mon") or ("Khoa học tự nhiên (Vật lý)" if c_lop in ("6", "7", "8", "9") else "Vật lý"),
          "chuong": c_chuong,
          "bai": c_bai,
          "topic_label": item.get("topic_label") or f"{c_chuong} · {c_bai}",
          "total_wrong": 0,
          "wrong_attempts_sum": 0,
          "by_format": {"trac_nghiem": 0, "dung_sai": 0, "tra_loi_ngan": 0},
          "question_ids": [],
      }
      cluster_map[c_key] = entry
    entry["total_wrong"] += 1
    entry["wrong_attempts_sum"] += int(item.get("wrong_count") or 1)
    fmt = str(item.get("dang_cau_hoi") or "trac_nghiem").strip()
    if fmt not in entry["by_format"]:
      fmt = "trac_nghiem"
    entry["by_format"][fmt] += 1
    if item.get("id"):
      entry["question_ids"].append(item["id"])

  weak_clusters = sorted(
      cluster_map.values(),
      key=lambda c: (-c["total_wrong"], -c["wrong_attempts_sum"], str(c.get("lop") or ""), str(c.get("bai") or "")),
  )

  unmastered_cnt = sum(1 for w in wrong_list if not w.get("resolved"))
  mastered_cnt = sum(1 for w in wrong_list if w.get("resolved"))
  total_attempts = len(history_list)
  avg_score = round(sum(a["score_10"] for a in history_list) / total_attempts, 2) if total_attempts else 0.0

  ch_stats: dict[str, dict] = {}
  lvl_stats: dict[str, dict] = {}
  for a in history_list:
    ch_lbl = str(a.get("topic_label") or "Ôn tập tổng hợp").strip()
    cs = ch_stats.setdefault(ch_lbl, {"label": ch_lbl, "attempts": 0, "correct": 0, "total": 0})
    cs["attempts"] += 1
    cs["correct"] += int(a.get("correct_count") or 0)
    cs["total"] += int(a.get("total_questions") or 0)

    lvl_raw = str(a.get("muc_do") or "all").strip().lower()
    lvl_lbl = {"nhan_biet": "Nhận biết", "thong_hieu": "Thông hiểu", "van_dung": "Vận dụng"}.get(lvl_raw, "Tổng hợp")
    ls = lvl_stats.setdefault(lvl_lbl, {"label": lvl_lbl, "attempts": 0, "correct": 0, "total": 0})
    ls["attempts"] += 1
    ls["correct"] += int(a.get("correct_count") or 0)
    ls["total"] += int(a.get("total_questions") or 0)

  by_chapter = [
      {**v, "accuracy_pct": round((v["correct"] / v["total"]) * 100) if v["total"] > 0 else 0}
      for v in list(ch_stats.values())[:6]
  ]
  by_level = [
      {**v, "accuracy_pct": round((v["correct"] / v["total"]) * 100) if v["total"] > 0 else 0}
      for v in lvl_stats.values()
  ]

  return {
      "status": "ok",
      "wrong_questions": wrong_list,
      "weak_clusters": weak_clusters,
      "attempts": history_list,
      "summary": {
          "total_attempts": total_attempts,
          "avg_score": avg_score,
          "unmastered_count": unmastered_cnt,
          "mastered_count": mastered_cnt,
          "by_chapter": by_chapter,
          "by_level": by_level,
      },
  }


_FEEDBACK_IMG_NAME_RE = re.compile(
    r"^fb_[A-Za-z0-9_-]+\.(?:png|jpg|jpeg|webp|gif)$"
)


def _detect_feedback_image_ext(raw_bytes: bytes) -> str:
  if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
    return "png"
  if raw_bytes.startswith(b"\xff\xd8\xff"):
    return "jpg"
  if raw_bytes[:6] in (b"GIF87a", b"GIF89a"):
    return "gif"
  if len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
    return "webp"
  return ""


def _normalize_feedback_source(source_context: str = "", metadata: dict | None = None) -> str:
  raw = str(
      source_context or (metadata or {}).get("source_context") or "chat"
  ).strip().lower()
  if raw in ("chat", "quiz", "teacher", "admin"):
    return raw
  return "chat"


def _save_feedback_images(
    images: list | None, max_items: int = MAX_FEEDBACK_IMAGES
) -> tuple[list[dict], str]:
  items = [im for im in (images or []) if im]
  if not items:
    return [], ""
  if len(items) > max_items:
    return [], f"Chỉ hỗ trợ tối đa {max_items} hình ảnh cho mỗi lượt gửi."

  prepared: list[tuple[str, bytes, str]] = []
  for idx, item in enumerate(items, start=1):
    if isinstance(item, dict):
      raw_data = str(item.get("data_url") or item.get("dataUrl") or item.get("base64") or "").strip()
      orig_name = str(item.get("name") or item.get("caption") or "").strip()
    elif isinstance(item, str):
      raw_data = item.strip()
      orig_name = ""
    else:
      return [], f"Dữ liệu ảnh thứ {idx} không hợp lệ."

    if not raw_data:
      continue
    b64_payload = raw_data.split(",", 1)[1] if "," in raw_data and raw_data.lower().startswith("data:") else raw_data
    b64_clean = re.sub(r"\s+", "", b64_payload)
    try:
      raw_bytes = base64.b64decode(b64_clean, validate=True)
    except Exception:
      return [], f"Ảnh thứ {idx} không đúng định dạng dữ liệu hình ảnh."

    if not raw_bytes or len(raw_bytes) > MAX_FEEDBACK_IMAGE_BYTES:
      return [], f"Ảnh thứ {idx} vượt quá giới hạn 3 MB hoặc bị rỗng."

    ext = _detect_feedback_image_ext(raw_bytes)
    if not ext:
      return [], f"Ảnh thứ {idx} không thuộc định dạng hỗ trợ (PNG, JPG, WEBP, GIF)."

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    fname = f"fb_{stamp}_{secrets.token_hex(6)}.{ext}"
    safe_caption = re.sub(r"[\r\n\t]+", " ", orig_name).strip()[:100] or f"anh_bao_loi_{idx}.{ext}"
    prepared.append((fname, raw_bytes, safe_caption))

  if not prepared:
    return [], ""

  os.makedirs(FEEDBACK_IMAGES_DIR, exist_ok=True)
  saved: list[dict] = []
  for fname, raw_bytes, safe_caption in prepared:
    target_path = os.path.join(FEEDBACK_IMAGES_DIR, fname)
    with open(target_path, "wb") as f:
      f.write(raw_bytes)
    saved.append({
        "filename": fname,
        "url": f"/api/feedback/images/{fname}",
        "name": safe_caption,
        "size": len(raw_bytes),
    })
  return saved, ""


def resolve_feedback_image_path(filename: str) -> str | None:
  clean = os.path.basename(str(filename or "").strip())
  if not clean or clean != filename or not _FEEDBACK_IMG_NAME_RE.fullmatch(clean):
    return None
  base_dir = os.path.abspath(FEEDBACK_IMAGES_DIR)
  full_path = os.path.abspath(os.path.join(base_dir, clean))
  if not full_path.startswith(base_dir + os.sep):
    return None
  return full_path if os.path.isfile(full_path) else None


def save_feedback(
    user_id: str,
    rating: str,
    reason: str = "",
    query: str = "",
    reply_snippet: str = "",
    metadata: dict | None = None,
    images: list | None = None,
    source_context: str = "chat",
) -> dict:
  init_sqlite()
  now_iso = datetime.now(timezone.utc).isoformat()
  rating_c = "up" if str(rating).lower() in ("up", "like", "1", "true") else "down"
  meta_obj = dict(metadata or {})
  src_ctx = _normalize_feedback_source(source_context, meta_obj)
  meta_obj.setdefault("source_context", src_ctx)

  saved_imgs, img_err = _save_feedback_images(images)
  if img_err:
    return {"status": "error", "code": 400, "message": img_err}

  edit_token = secrets.token_urlsafe(18)
  with _get_conn() as conn:
    cur = conn.execute(
        """
        INSERT INTO feedback_logs (
          created_at, user_id, rating, reason, query, reply_snippet,
          metadata_json, images_json, source_context, edit_token
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            now_iso,
            (user_id or "guest").strip().lower(),
            rating_c,
            str(reason or "").strip()[:1000],
            str(query or "").strip()[:800],
            str(reply_snippet or "").strip()[:800],
            json.dumps(meta_obj, ensure_ascii=False),
            json.dumps(saved_imgs, ensure_ascii=False),
            src_ctx,
            edit_token,
        ),
    )
    row_id = int(cur.lastrowid or 0)
    conn.commit()
  return {
      "status": "ok",
      "id": row_id,
      "edit_token": edit_token,
      "rating": rating_c,
      "source_context": src_ctx,
      "images": saved_imgs,
      "created_at": now_iso,
  }


def update_feedback(
    feedback_id: int,
    edit_token: str = "",
    is_admin: bool = False,
    rating: str | None = None,
    reason: str | None = None,
    images: list | None = None,
    keep_filenames: list[str] | None = None,
) -> dict:
  init_sqlite()
  with _get_conn() as conn:
    row = conn.execute(
        "SELECT id, rating, reason, images_json, edit_token FROM feedback_logs WHERE id = ?",
        (int(feedback_id),),
    ).fetchone()
    if not row:
      return {"status": "error", "code": 404, "message": "Không tìm thấy bản ghi phản hồi."}
    stored_tok = str(row["edit_token"] or "")
    tok_ok = bool(edit_token and stored_tok and hmac.compare_digest(str(edit_token), stored_tok))
    if not (is_admin or tok_ok):
      return {"status": "error", "code": 403, "message": "Không có quyền cập nhật phản hồi này."}

    try:
      existing_imgs = json.loads(row["images_json"] or "[]")
      if not isinstance(existing_imgs, list):
        existing_imgs = []
    except Exception:
      existing_imgs = []

    if keep_filenames is not None:
      keep_set = {str(fn) for fn in keep_filenames}
      kept_imgs = [im for im in existing_imgs if isinstance(im, dict) and im.get("filename") in keep_set]
    else:
      kept_imgs = list(existing_imgs)

    remain_slots = max(0, MAX_FEEDBACK_IMAGES - len(kept_imgs))
    new_imgs_input = [im for im in (images or []) if im]
    if len(new_imgs_input) > remain_slots:
      return {
          "status": "error",
          "code": 400,
          "message": f"Chỉ hỗ trợ tối đa {MAX_FEEDBACK_IMAGES} hình ảnh cho mỗi lượt gửi.",
      }

    saved_new, img_err = _save_feedback_images(new_imgs_input, max_items=MAX_FEEDBACK_IMAGES)
    if img_err:
      return {"status": "error", "code": 400, "message": img_err}

    merged_imgs = (kept_imgs + saved_new)[:MAX_FEEDBACK_IMAGES]
    next_rating = (
        ("up" if str(rating).lower() in ("up", "like", "1", "true") else "down")
        if rating is not None and str(rating).strip()
        else str(row["rating"])
    )
    next_reason = (
        str(reason).strip()[:1000]
        if reason is not None
        else str(row["reason"] or "")
    )
    conn.execute(
        "UPDATE feedback_logs SET rating = ?, reason = ?, images_json = ? WHERE id = ?",
        (
            next_rating,
            next_reason,
            json.dumps(merged_imgs, ensure_ascii=False),
            int(feedback_id),
        ),
    )
    conn.commit()
  return {
      "status": "ok",
      "id": int(feedback_id),
      "rating": next_rating,
      "reason": next_reason,
      "images": merged_imgs,
  }


def get_feedback_logs(limit: int = 100) -> dict:
  init_sqlite()
  with _get_conn() as conn:
    rows = conn.execute(
        """
        SELECT id, created_at, user_id, rating, reason, query, reply_snippet,
               metadata_json, images_json, source_context
        FROM feedback_logs
        ORDER BY created_at DESC, id DESC
        LIMIT ?
        """,
        (int(limit),),
    ).fetchall()
    up_cnt = conn.execute(
        "SELECT COUNT(*) FROM feedback_logs WHERE rating = 'up'"
    ).fetchone()[0]
    down_cnt = conn.execute(
        "SELECT COUNT(*) FROM feedback_logs WHERE rating = 'down'"
    ).fetchone()[0]
    with_img_cnt = conn.execute(
        "SELECT COUNT(*) FROM feedback_logs WHERE images_json IS NOT NULL AND TRIM(images_json) NOT IN ('', '[]', 'null')"
    ).fetchone()[0]
    top_wrong_rows = conn.execute(
        """
        SELECT question_id, MAX(question_json) AS question_json, MAX(lesson_ref) AS lesson_ref,
               SUM(wrong_count) AS total_wrong, COUNT(DISTINCT user_id) AS student_count,
               MAX(last_wrong_at) AS last_wrong_at
        FROM wrong_questions
        GROUP BY question_id
        ORDER BY total_wrong DESC, last_wrong_at DESC
        LIMIT 30
        """
    ).fetchall()
  logs_out: list[dict] = []
  for r in rows:
    try:
      imgs_raw = json.loads(r["images_json"] or "[]")
      imgs_list = [
          {
              "filename": str(im.get("filename", "")),
              "url": str(im.get("url") or f"/api/feedback/images/{im.get('filename', '')}"),
              "name": str(im.get("name") or im.get("filename") or "Ảnh đính kèm"),
              "size": int(im.get("size") or 0),
          }
          for im in (imgs_raw if isinstance(imgs_raw, list) else [])
          if isinstance(im, dict) and im.get("filename")
      ]
    except Exception:
      imgs_list = []
    try:
      meta_obj = json.loads(r["metadata_json"] or "{}")
      if not isinstance(meta_obj, dict):
        meta_obj = {}
    except Exception:
      meta_obj = {}
    src_ctx = _normalize_feedback_source(r["source_context"] or "", meta_obj)
    logs_out.append({
        "id": r["id"],
        "created_at": r["created_at"],
        "user_id": r["user_id"],
        "rating": r["rating"],
        "reason": r["reason"],
        "query": r["query"],
        "reply_snippet": r["reply_snippet"],
        "source_context": src_ctx,
        "metadata": meta_obj,
        "images": imgs_list,
    })

  top_wrong = []
  for r in top_wrong_rows:
    try:
      q_obj = json.loads(r["question_json"] or "{}")
    except Exception:
      q_obj = {}
    top_wrong.append({
        "question_id": r["question_id"],
        "lop": q_obj.get("lop", ""),
        "question": q_obj.get("question", ""),
        "lesson_ref": r["lesson_ref"] or q_obj.get("source", ""),
        "total_wrong": int(r["total_wrong"] or 0),
        "student_count": int(r["student_count"] or 0),
        "last_wrong_at": r["last_wrong_at"],
    })
  return {
      "status": "ok",
      "up_count": up_cnt,
      "down_count": down_cnt,
      "with_images_count": with_img_cnt,
      "logs": logs_out,
      "top_wrong_questions": top_wrong,
  }


def get_chat_sessions(user_id: str) -> list[dict]:
  init_sqlite()
  uid = (user_id or "guest").strip().lower()
  with _get_conn() as conn:
    rows = conn.execute(
        "SELECT session_id, title, messages_json, api_history_json, updated_at FROM chat_sessions WHERE user_id = ? ORDER BY updated_at DESC LIMIT 40",
        (uid,),
    ).fetchall()
  out = []
  for r in rows:
    out.append({
        "id": r["session_id"],
        "title": r["title"],
        "messages": json.loads(r["messages_json"]),
        "apiHistory": json.loads(r["api_history_json"]),
        "updatedAt": r["updated_at"],
    })
  return out


def upsert_chat_session(user_id: str, session: dict) -> dict:
  init_sqlite()
  uid = (user_id or "guest").strip().lower()
  sid = str(session.get("id", "")).strip()
  if not sid:
    return {"status": "error", "message": "Missing session id"}
  now_iso = str(session.get("updatedAt") or datetime.now(timezone.utc).isoformat())
  with _get_conn() as conn:
    conn.execute(
        """
        INSERT INTO chat_sessions (user_id, session_id, title, messages_json, api_history_json, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id, session_id) DO UPDATE SET
          title = excluded.title,
          messages_json = excluded.messages_json,
          api_history_json = excluded.api_history_json,
          updated_at = excluded.updated_at
        """,
        (
            uid,
            sid,
            str(session.get("title", "Hội thoại mới"))[:120],
            json.dumps(session.get("messages", []), ensure_ascii=False),
            json.dumps(session.get("apiHistory", []), ensure_ascii=False),
            now_iso,
        ),
    )
    conn.commit()
  return {"status": "ok", "session_id": sid}


def delete_chat_session(user_id: str, session_id: str = "") -> dict:
  init_sqlite()
  uid = (user_id or "guest").strip().lower()
  with _get_conn() as conn:
    if session_id:
      conn.execute(
          "DELETE FROM chat_sessions WHERE user_id = ? AND session_id = ?",
          (uid, session_id),
      )
    else:
      conn.execute("DELETE FROM chat_sessions WHERE user_id = ?", (uid,))
    conn.commit()
  return {"status": "ok"}


def _issue_teacher_session(username: str, name: str) -> str:
  token = secrets.token_hex(32)
  now = datetime.now(timezone.utc)
  exp = now + timedelta(hours=24)
  with _get_conn() as conn:
    conn.execute("DELETE FROM teacher_sessions WHERE expires_at < ?", (now.isoformat(),))
    conn.execute(
        "INSERT INTO teacher_sessions (token, username, name, created_at, expires_at) VALUES (?, ?, ?, ?, ?)",
        (token, username, name, now.isoformat(), exp.isoformat()),
    )
    conn.commit()
  return token


def _issue_admin_session(username: str) -> str:
  token = secrets.token_hex(32)
  now = datetime.now(timezone.utc)
  exp = now + timedelta(hours=24)
  with _get_conn() as conn:
    conn.execute("DELETE FROM admin_sessions WHERE expires_at < ?", (now.isoformat(),))
    conn.execute(
        "INSERT INTO admin_sessions (token, username, created_at, expires_at) VALUES (?, ?, ?, ?)",
        (token, username, now.isoformat(), exp.isoformat()),
    )
    conn.commit()
  return token


def _issue_auth_session(
    username: str,
    name: str,
    role: str,
    grade: str = "",
    is_guest: bool = False,
) -> str:
  token = secrets.token_hex(32)
  now = datetime.now(timezone.utc)
  exp = now + timedelta(hours=24)
  with _get_conn() as conn:
    conn.execute("DELETE FROM auth_sessions WHERE expires_at < ?", (now.isoformat(),))
    conn.execute(
        """
        INSERT INTO auth_sessions (token, username, name, role, grade, is_guest, created_at, expires_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            token,
            username,
            name,
            role,
            str(grade or ""),
            1 if is_guest else 0,
            now.isoformat(),
            exp.isoformat(),
        ),
    )
    conn.commit()
  return token


def _verify_teacher_invite_code(invite_code: str) -> bool:
  expected = os.getenv("TEACHER_INVITE_CODE", "").strip()
  provided = str(invite_code or "").strip()
  if not expected or not provided:
    return False
  return hmac.compare_digest(provided, expected)


def register_student(
    name: str,
    identifier: str,
    password: str,
    grade: str = "",
    role: str = "student",
    invite_code: str = "",
    allow_privileged_role: bool = False,
) -> dict:
  init_sqlite()
  uname = (identifier or "").strip().lower()
  req_role = str(role or "student").strip().lower()
  if req_role == "admin":
    return {
        "status": "error",
        "code": 403,
        "message": "Không được phép tự đăng ký tài khoản Quản trị viên.",
    }
  if req_role == "teacher":
    if not (allow_privileged_role or _verify_teacher_invite_code(invite_code)):
      return {
          "status": "error",
          "code": 403,
          "message": "Đăng ký công khai chỉ dành cho Học sinh. Tài khoản Giáo viên do Quản trị viên cấp hoặc yêu cầu mã mời hợp lệ.",
      }
    user_role = "teacher"
  else:
    user_role = "student"
  default_name = "Giáo viên" if user_role == "teacher" else "Học sinh"
  name_c = (name or "").strip() or default_name
  min_pw = 4 if user_role == "teacher" else 6
  if uname in (
      ADMIN_USERNAME.lower(),
      TEACHER_USERNAME.lower(),
      STUDENT_USERNAME.lower(),
  ):
    return {
        "status": "error",
        "code": 400,
        "message": "Tên đăng nhập này thuộc tài khoản hệ thống mặc định. Vui lòng chọn tên khác.",
    }
  if not uname or len(password or "") < min_pw:
    return {
        "status": "error",
        "code": 400,
        "message": f"Vui lòng nhập tên đăng nhập/email và mật khẩu ít nhất {min_pw} ký tự.",
    }
  email = uname if "@" in uname else ""
  now_iso = datetime.now(timezone.utc).isoformat()
  pw_hash = _hash_password(password)

  with _get_conn() as conn:
    existing = conn.execute(
        """
        SELECT id FROM users
        WHERE LOWER(TRIM(username)) = ?
           OR (email IS NOT NULL AND TRIM(email) != '' AND LOWER(TRIM(email)) = ?)
        """,
        (uname, uname),
    ).fetchone()
    if existing:
      return {
          "status": "error",
          "code": 400,
          "message": "Tài khoản/Email này đã được đăng ký. Hãy chuyển sang tab Đăng nhập.",
      }
    conn.execute(
        """
        INSERT INTO users (
          username, email, name, password_hash, provider, role, grade,
          created_at, last_login_at, login_count
        )
        VALUES (?, ?, ?, ?, 'password', ?, ?, ?, ?, 1)
        """,
        (uname, email, name_c, pw_hash, user_role, str(grade or ""), now_iso, now_iso),
    )
    conn.commit()

  user_obj = {
      "username": uname,
      "email": email or uname,
      "name": name_c,
      "provider": "password",
      "role": user_role,
      "grade": str(grade or ""),
  }
  _sync_user_to_supabase(user_obj)
  _dispatch_account_webhook(
      action="register",
      username_or_email=email or uname,
      role=user_role,
      created_at=now_iso,
      last_login_at=now_iso,
      login_count=1,
      status="ok",
  )
  auth_tok = _issue_auth_session(uname, name_c, user_role, str(grade or ""))
  out = {"status": "ok", "role": user_role, "token": auth_tok, "user": user_obj}
  if user_role == "teacher":
    out["teacher_token"] = _issue_teacher_session(uname, name_c)
  return out


def login_student(
    identifier: str, password: str, expected_role: str = ""
) -> dict:
  init_sqlite()
  ident = (identifier or "").strip().lower()
  pw = (password or "").strip()
  exp_role = (expected_role or "").strip().lower()
  if not ident or not password:
    return {
        "status": "error",
        "code": 400,
        "message": "Vui lòng nhập đầy đủ tên đăng nhập/email và mật khẩu.",
    }

  now_iso = datetime.now(timezone.utc).isoformat()
  with _get_conn() as conn:
    row = conn.execute(
        """
        SELECT id, username, email, name, password_hash, provider, role, grade,
               created_at, COALESCE(login_count, 0) AS login_count
        FROM users
        WHERE LOWER(TRIM(username)) = ?
           OR (email IS NOT NULL AND TRIM(email) != '' AND LOWER(TRIM(email)) = ?)
        """,
        (ident, ident),
    ).fetchone()

    if not row:
      # Fallback if default account username was customized via env without DB row
      if ident == ADMIN_USERNAME.lower() and hmac.compare_digest(pw, ADMIN_PASSWORD):
        if exp_role == "student":
          return {
              "status": "error",
              "code": 403,
              "message": "Tài khoản Quản trị vui lòng đăng nhập qua thẻ Giáo viên.",
          }
        admin_tok = _issue_admin_session(ADMIN_USERNAME.lower())
        auth_tok = _issue_auth_session(ADMIN_USERNAME.lower(), "Quản trị viên", "admin")
        _dispatch_account_webhook(
            action="login",
            username_or_email=ADMIN_USERNAME.lower(),
            role="admin",
            created_at=now_iso,
            last_login_at=now_iso,
            login_count=1,
            status="ok",
        )
        return {
            "status": "ok",
            "role": "admin",
            "token": auth_tok,
            "admin_token": admin_tok,
            "user": {
                "username": ADMIN_USERNAME.lower(),
                "email": ADMIN_USERNAME.lower(),
                "name": "Quản trị viên",
                "provider": "password",
                "role": "admin",
                "grade": "",
            },
        }
      return {
          "status": "error",
          "code": 401,
          "message": "Tài khoản chưa tồn tại. Bạn hãy đăng ký tài khoản mới nhé.",
      }

    if row["provider"] == "google":
      return {
          "status": "error",
          "code": 401,
          "message": "Tài khoản này chưa có mật khẩu cục bộ. Vui lòng dùng Quên mật khẩu để thiết lập mật khẩu.",
      }
    if not _verify_password(password, row["password_hash"] or ""):
      return {"status": "error", "code": 401, "message": "Mật khẩu không chính xác."}

    raw_role = str(row["role"] or "student").strip().lower()
    if raw_role == "admin":
      user_role = "admin"
    elif raw_role == "teacher":
      user_role = "teacher"
    else:
      user_role = "student"

    if user_role == "admin":
      if exp_role == "student":
        return {
            "status": "error",
            "code": 403,
            "message": "Tài khoản Quản trị vui lòng đăng nhập qua thẻ Giáo viên.",
        }
    elif exp_role in ("student", "teacher") and exp_role != user_role:
      role_vn = "Học sinh" if user_role == "student" else "Giáo viên"
      return {
          "status": "error",
          "code": 403,
          "message": f"Tài khoản này thuộc vai trò {role_vn}, vui lòng chọn đúng thẻ vai trò tương ứng.",
      }

    new_login_count = int(row["login_count"] or 0) + 1
    conn.execute(
        "UPDATE users SET last_login_at = ?, login_count = ? WHERE id = ?",
        (now_iso, new_login_count, int(row["id"])),
    )
    conn.commit()
    created_at_val = row["created_at"] or now_iso

  uname_val = str(row["username"]).strip().lower()
  email_val = str(row["email"] or "").strip().lower() or uname_val
  user_obj = {
      "username": uname_val,
      "email": email_val,
      "name": row["name"],
      "provider": row["provider"],
      "role": user_role,
      "grade": row["grade"] or "",
  }
  _dispatch_account_webhook(
      action="login",
      username_or_email=email_val,
      role=user_role,
      created_at=created_at_val,
      last_login_at=now_iso,
      login_count=new_login_count,
      status="ok",
  )
  auth_tok = _issue_auth_session(uname_val, row["name"], user_role, row["grade"] or "")
  out = {"status": "ok", "role": user_role, "token": auth_tok, "user": user_obj}
  if user_role == "admin":
    out["admin_token"] = _issue_admin_session(uname_val)
  elif user_role == "teacher":
    out["teacher_token"] = _issue_teacher_session(uname_val, row["name"])
  return out


def guest_login() -> dict:
  init_sqlite()
  guest_uname = f"guest_{secrets.token_hex(4)}"
  guest_name = "Khách (Học sinh)"
  auth_tok = _issue_auth_session(guest_uname, guest_name, "student", "", is_guest=True)
  return {
      "status": "ok",
      "role": "student",
      "token": auth_tok,
      "user": {
          "username": guest_uname,
          "email": guest_uname,
          "name": guest_name,
          "provider": "guest",
          "role": "student",
          "grade": "",
          "is_guest": True,
      },
  }


def auth_verify_session(token: str) -> dict | None:
  init_sqlite()
  tok = (token or "").strip()
  if not tok:
    return None
  now_iso = datetime.now(timezone.utc).isoformat()
  with _get_conn() as conn:
    row = conn.execute(
        "SELECT username, name, role, grade, is_guest, expires_at FROM auth_sessions WHERE token = ?",
        (tok,),
    ).fetchone()
    if row and row["expires_at"] >= now_iso:
      user_role = str(row["role"] or "student").strip().lower()
      return {
          "status": "ok",
          "authenticated": True,
          "role": user_role,
          "user": {
              "username": row["username"],
              "email": row["username"],
              "name": row["name"],
              "role": user_role,
              "grade": row["grade"] or "",
              "is_guest": bool(row["is_guest"]),
          },
      }
    arow = conn.execute(
        "SELECT username, expires_at FROM admin_sessions WHERE token = ?",
        (tok,),
    ).fetchone()
    if arow and arow["expires_at"] >= now_iso:
      return {
          "status": "ok",
          "authenticated": True,
          "role": "admin",
          "user": {
              "username": arow["username"],
              "email": arow["username"],
              "name": "Quản trị viên",
              "role": "admin",
              "grade": "",
          },
      }
    trow = conn.execute(
        "SELECT username, name, expires_at FROM teacher_sessions WHERE token = ?",
        (tok,),
    ).fetchone()
    if trow and trow["expires_at"] >= now_iso:
      return {
          "status": "ok",
          "authenticated": True,
          "role": "teacher",
          "user": {
              "username": trow["username"],
              "email": trow["username"],
              "name": trow["name"],
              "role": "teacher",
              "grade": "",
          },
      }
  return None


def auth_logout_all(
    auth_token: str = "", admin_token: str = "", teacher_token: str = ""
) -> dict:
  init_sqlite()
  tokens = [t.strip() for t in (auth_token, admin_token, teacher_token) if (t or "").strip()]
  if tokens:
    with _get_conn() as conn:
      for tok in tokens:
        conn.execute("DELETE FROM auth_sessions WHERE token = ?", (tok,))
        conn.execute("DELETE FROM admin_sessions WHERE token = ?", (tok,))
        conn.execute("DELETE FROM teacher_sessions WHERE token = ?", (tok,))
      conn.commit()
  return {"status": "ok"}


def update_student_grade(identifier: str, grade: str) -> dict:
  init_sqlite()
  ident = (identifier or "").strip().lower()
  if not ident:
    return {"status": "ok"}
  with _get_conn() as conn:
    conn.execute(
        """
        UPDATE users SET grade = ?
        WHERE LOWER(TRIM(username)) = ?
           OR (email IS NOT NULL AND TRIM(email) != '' AND LOWER(TRIM(email)) = ?)
        """,
        (str(grade or ""), ident, ident),
    )
    conn.commit()
  return {"status": "ok"}


def _hash_otp(otp: str) -> str:
  return hashlib.sha256((otp or "").strip().encode("utf-8")).hexdigest()


def request_password_reset_otp(identifier: str) -> dict:
  init_sqlite()
  ident = (identifier or "").strip().lower()
  if not ident:
    return {"status": "error", "code": 400, "message": "Vui lòng nhập email đã đăng ký."}

  smtp_email = os.getenv("SMTP_EMAIL", "").strip()
  smtp_pass = os.getenv("SMTP_APP_PASSWORD", "").strip()
  smtp_host = os.getenv("SMTP_HOST", "smtp.gmail.com").strip() or "smtp.gmail.com"
  try:
    smtp_port = int(os.getenv("SMTP_PORT", "587").strip() or 587)
  except ValueError:
    smtp_port = 587

  if not smtp_email or not smtp_pass:
    return {
        "status": "error",
        "code": 503,
        "message": "Chức năng gửi OTP qua email chưa được cấu hình SMTP_EMAIL / SMTP_APP_PASSWORD trên máy chủ.",
    }

  with _get_conn() as conn:
    row = conn.execute(
        """
        SELECT username, email, name, provider
        FROM users
        WHERE LOWER(TRIM(username)) = ?
           OR (email IS NOT NULL AND TRIM(email) != '' AND LOWER(TRIM(email)) = ?)
        """,
        (ident, ident),
    ).fetchone()
    if not row:
      return {
          "status": "error",
          "code": 404,
          "message": "Email này chưa tồn tại trong hệ thống. Vui lòng kiểm tra lại hoặc đăng ký mới.",
      }
    if row["provider"] == "google":
      return {
          "status": "error",
          "code": 400,
          "message": "Tài khoản này liên kết trực tiếp qua Google.",
      }
    target_email = str(row["email"] or "").strip().lower()
    if "@" not in target_email and "@" in str(row["username"] or ""):
      target_email = str(row["username"]).strip().lower()
    if "@" not in target_email:
      return {
          "status": "error",
          "code": 400,
          "message": "Tài khoản này chưa gắn địa chỉ email hợp lệ để nhận mã OTP.",
      }

    otp_code = f"{100000 + secrets.randbelow(900000)}"
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    expires_iso = (now + timedelta(minutes=10)).isoformat()

    conn.execute(
        "UPDATE password_reset_otps SET used = 1 WHERE LOWER(email) = ? AND used = 0",
        (target_email,),
    )
    cur = conn.execute(
        """
        INSERT INTO password_reset_otps (username, email, otp_hash, expires_at, used, created_at)
        VALUES (?, ?, ?, ?, 0, ?)
        """,
        (row["username"], target_email, _hash_otp(otp_code), expires_iso, now_iso),
    )
    otp_id = cur.lastrowid
    conn.commit()

  msg = EmailMessage()
  msg["Subject"] = "[PhiTutor] Mã xác nhận đặt lại mật khẩu"
  msg["From"] = smtp_email
  msg["To"] = target_email
  msg.set_content(
      f"Xin chào {row['name'] or row['username']},\n\n"
      f"Mã OTP khôi phục mật khẩu PhiTutor của bạn là: {otp_code}\n"
      f"Mã có hiệu lực trong vòng 10 phút. Vui lòng không chia sẻ mã này cho người khác.\n\n"
      f"Trân trọng,\nPhiTutor"
  )

  try:
    with smtplib.SMTP(smtp_host, smtp_port, timeout=12) as server:
      server.ehlo()
      server.starttls()
      server.ehlo()
      server.login(smtp_email, smtp_pass)
      server.send_message(msg)
  except Exception:
    with _get_conn() as conn:
      conn.execute("UPDATE password_reset_otps SET used = 1 WHERE id = ?", (otp_id,))
      conn.commit()
    return {
        "status": "error",
        "code": 502,
        "message": "Không gửi được email OTP qua Gmail SMTP. Vui lòng kiểm tra cấu hình SMTP_EMAIL / SMTP_APP_PASSWORD hoặc kết nối mạng.",
    }

  return {
      "status": "ok",
      "message": "Đã gửi mã xác nhận 6 số tới email của bạn (có hiệu lực trong 10 phút).",
  }


def reset_student_password(
    identifier: str, otp: str = "", new_password: str = ""
) -> dict:
  init_sqlite()
  ident = (identifier or "").strip().lower()
  otp_c = (otp or "").strip()
  if not ident or not otp_c:
    return {
        "status": "error",
        "code": 400,
        "message": "Vui lòng nhập đầy đủ email và mã OTP 6 số.",
    }
  if len(new_password or "") < 6:
    return {
        "status": "error",
        "code": 400,
        "message": "Mật khẩu mới phải có ít nhất 6 ký tự.",
    }
  now_iso = datetime.now(timezone.utc).isoformat()
  pw_hash = _hash_password(new_password)
  with _get_conn() as conn:
    row = conn.execute(
        """
        SELECT id, username, email, name, provider, grade, role
        FROM users
        WHERE LOWER(TRIM(username)) = ?
           OR (email IS NOT NULL AND TRIM(email) != '' AND LOWER(TRIM(email)) = ?)
        """,
        (ident, ident),
    ).fetchone()
    if not row:
      return {"status": "error", "code": 404, "message": "Không tìm thấy tài khoản."}
    if row["provider"] == "google":
      return {
          "status": "error",
          "code": 400,
          "message": "Tài khoản này liên kết trực tiếp qua Google.",
      }
    otp_row = conn.execute(
        """
        SELECT id, otp_hash, expires_at
        FROM password_reset_otps
        WHERE LOWER(TRIM(username)) = LOWER(TRIM(?)) AND used = 0
        ORDER BY id DESC LIMIT 1
        """,
        (row["username"],),
    ).fetchone()
    if not otp_row or otp_row["expires_at"] < now_iso:
      return {
          "status": "error",
          "code": 400,
          "message": "Mã OTP chưa được tạo hoặc đã hết hạn. Vui lòng yêu cầu gửi lại mã mới.",
      }
    if not hmac.compare_digest(_hash_otp(otp_c), otp_row["otp_hash"]):
      return {
          "status": "error",
          "code": 400,
          "message": "Mã xác nhận OTP không chính xác.",
      }
    conn.execute(
        "UPDATE users SET password_hash = ?, provider = 'password' WHERE id = ?",
        (pw_hash, int(row["id"])),
    )
    conn.execute(
        "UPDATE password_reset_otps SET used = 1 WHERE LOWER(TRIM(username)) = LOWER(TRIM(?))",
        (row["username"],),
    )
    conn.execute("DELETE FROM auth_sessions WHERE LOWER(username) = LOWER(?)", (row["username"],))
    conn.execute("DELETE FROM teacher_sessions WHERE LOWER(username) = LOWER(?)", (row["username"],))
    conn.execute("DELETE FROM admin_sessions WHERE LOWER(username) = LOWER(?)", (row["username"],))
    conn.commit()
  return {
      "status": "ok",
      "message": "Đặt lại mật khẩu thành công.",
      "user": {
          "username": row["username"],
          "email": row["email"] or row["username"],
          "name": row["name"],
          "provider": "password",
          "role": row["role"] or "student",
          "grade": row["grade"] or "",
      },
  }


def upsert_google_student(name: str, email: str) -> dict:
  init_sqlite()
  em = (email or "").strip().lower()
  name_c = (name or "").strip() or "Người dùng Google"
  now_iso = datetime.now(timezone.utc).isoformat()
  with _get_conn() as conn:
    row = conn.execute(
        "SELECT username, email, name, grade FROM users WHERE username = ? OR email = ?",
        (em, em),
    ).fetchone()
    if row:
      user_obj = {
          "username": row["username"],
          "email": row["email"] or row["username"],
          "name": row["name"] or name_c,
          "provider": "google",
          "grade": row["grade"] or "",
      }
    else:
      conn.execute(
          "INSERT INTO users (username, email, name, password_hash, provider, grade, created_at) VALUES (?, ?, ?, '', 'google', '', ?)",
          (em, em, name_c, now_iso),
      )
      conn.commit()
      user_obj = {
          "username": em,
          "email": em,
          "name": name_c,
          "provider": "google",
          "grade": "",
      }
  _sync_user_to_supabase(user_obj)
  user_obj["role"] = "student"
  auth_tok = _issue_auth_session(
      user_obj["username"], user_obj["name"], "student", user_obj.get("grade", "")
  )
  return {"status": "ok", "role": "student", "token": auth_tok, "user": user_obj}


def admin_login(username: str, password: str) -> dict:
  init_sqlite()
  u = (username or "").strip().lower()
  p = (password or "").strip()
  now_iso = datetime.now(timezone.utc).isoformat()
  created_at_val = now_iso
  new_login_count = 1
  verified = False
  with _get_conn() as conn:
    row = conn.execute(
        """
        SELECT id, username, password_hash, role, created_at, COALESCE(login_count, 0) AS login_count
        FROM users
        WHERE LOWER(TRIM(username)) = ? AND LOWER(TRIM(role)) = 'admin'
        """,
        (u,),
    ).fetchone()
    if row and _verify_password(password, row["password_hash"] or ""):
      verified = True
      new_login_count = int(row["login_count"] or 0) + 1
      created_at_val = row["created_at"] or now_iso
      conn.execute(
          "UPDATE users SET last_login_at = ?, login_count = ? WHERE id = ?",
          (now_iso, new_login_count, int(row["id"])),
      )
      conn.commit()
  if not verified and (
      hmac.compare_digest(u, ADMIN_USERNAME.lower())
      and hmac.compare_digest(p, ADMIN_PASSWORD)
  ):
    verified = True
  if not verified:
    return {
        "status": "error",
        "message": "Sai tài khoản hoặc mật khẩu Quản trị.",
    }
  token = _issue_admin_session(u)
  auth_tok = _issue_auth_session(u, "Quản trị viên", "admin")
  _dispatch_account_webhook(
      action="login",
      username_or_email=u,
      role="admin",
      created_at=created_at_val,
      last_login_at=now_iso,
      login_count=new_login_count,
      status="ok",
  )
  return {"status": "ok", "role": "admin", "token": auth_tok, "admin_token": token, "username": u}


def admin_verify(token: str) -> bool:
  init_sqlite()
  tok = (token or "").strip()
  if not tok:
    return False
  now_iso = datetime.now(timezone.utc).isoformat()
  with _get_conn() as conn:
    row = conn.execute(
        "SELECT username, expires_at FROM admin_sessions WHERE token = ?",
        (tok,),
    ).fetchone()
  return bool(row and row["expires_at"] >= now_iso)


def admin_logout(token: str) -> dict:
  init_sqlite()
  tok = (token or "").strip()
  if tok:
    with _get_conn() as conn:
      conn.execute("DELETE FROM admin_sessions WHERE token = ?", (tok,))
      conn.commit()
  return {"status": "ok"}


def teacher_login(username: str, password: str) -> dict:
  init_sqlite()
  u = (username or "").strip().lower()
  p = (password or "").strip()
  if not u or not p:
    return {
        "status": "error",
        "message": "Vui lòng nhập tài khoản và mật khẩu Giáo viên.",
    }
  now_iso = datetime.now(timezone.utc).isoformat()
  with _get_conn() as conn:
    row = conn.execute(
        """
        SELECT id, username, email, name, password_hash, role, created_at, COALESCE(login_count, 0) AS login_count
        FROM users
        WHERE LOWER(TRIM(username)) = ?
           OR (email IS NOT NULL AND TRIM(email) != '' AND LOWER(TRIM(email)) = ?)
        """,
        (u, u),
    ).fetchone()
    if not row and u == TEACHER_USERNAME and hmac.compare_digest(p, TEACHER_PASSWORD):
      tok = _issue_teacher_session(TEACHER_USERNAME, "Giáo viên Vật lý")
      _dispatch_account_webhook(
          action="login",
          username_or_email=TEACHER_USERNAME,
          role="teacher",
          created_at=now_iso,
          last_login_at=now_iso,
          login_count=1,
          status="ok",
      )
      return {
          "status": "ok",
          "teacher_token": tok,
          "user": {
              "username": TEACHER_USERNAME,
              "email": TEACHER_USERNAME,
              "name": "Giáo viên Vật lý",
              "role": "teacher",
          },
      }
    if not row or str(row["role"] or "").lower() != "teacher":
      return {
          "status": "error",
          "message": "Tài khoản không thuộc vai trò Giáo viên.",
      }
    if not _verify_password(password, row["password_hash"] or ""):
      return {"status": "error", "message": "Mật khẩu Giáo viên không chính xác."}
    new_cnt = int(row["login_count"] or 0) + 1
    conn.execute(
        "UPDATE users SET last_login_at = ?, login_count = ? WHERE id = ?",
        (now_iso, new_cnt, int(row["id"])),
    )
    conn.commit()
    created_at_val = row["created_at"] or now_iso

  email_val = str(row["email"] or "").strip().lower() or row["username"]
  _dispatch_account_webhook(
      action="login",
      username_or_email=email_val,
      role="teacher",
      created_at=created_at_val,
      last_login_at=now_iso,
      login_count=new_cnt,
      status="ok",
  )
  tok = _issue_teacher_session(row["username"], row["name"])
  return {
      "status": "ok",
      "teacher_token": tok,
      "user": {
          "username": row["username"],
          "email": email_val,
          "name": row["name"],
          "role": "teacher",
      },
  }


def teacher_verify(token: str) -> dict | None:
  init_sqlite()
  tok = (token or "").strip()
  if not tok:
    return None
  now_iso = datetime.now(timezone.utc).isoformat()
  with _get_conn() as conn:
    row = conn.execute(
        "SELECT username, name, expires_at FROM teacher_sessions WHERE token = ?",
        (tok,),
    ).fetchone()
  if row and row["expires_at"] >= now_iso:
    return {"username": row["username"], "name": row["name"], "role": "teacher"}
  return None


def teacher_logout(token: str) -> dict:
  init_sqlite()
  tok = (token or "").strip()
  if tok:
    with _get_conn() as conn:
      conn.execute("DELETE FROM teacher_sessions WHERE token = ?", (tok,))
      conn.commit()
  return {"status": "ok"}


def get_ai_model_config() -> dict:
  init_sqlite()
  emb = get_setting("AI_EMBEDDING_MODEL", "gemini-embedding-001").strip() or "gemini-embedding-001"
  gen = get_setting("AI_GENERATOR_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
  judge = get_setting("AI_JUDGE_MODEL", "qwen/qwen3.6-27b").strip() or "qwen/qwen3.6-27b"
  return {
      "embedding_model": emb,
      "generator_model": gen,
      "judge_model": judge,
  }


def set_ai_model_config(
    embedding_model: str = "",
    generator_model: str = "",
    judge_model: str = "",
) -> dict:
  if embedding_model.strip():
    set_setting("AI_EMBEDDING_MODEL", embedding_model.strip())
  if generator_model.strip():
    set_setting("AI_GENERATOR_MODEL", generator_model.strip())
  if judge_model.strip():
    set_setting("AI_JUDGE_MODEL", judge_model.strip())
  return get_ai_model_config()


def log_chat_event(
    user_id: str,
    grade: str,
    query: str,
    best_similarity: float = 0.0,
    sources: list | str | None = None,
    reply_snippet: str = "",
    latency_ms: float = 0.0,
) -> dict:
  init_sqlite()
  now_iso = datetime.now(timezone.utc).isoformat()
  uid = (user_id or "guest").strip().lower()
  src_str = (
      sources
      if isinstance(sources, str)
      else json.dumps(sources or [], ensure_ascii=False)
  )
  lat_val = max(0.0, float(latency_ms or 0.0))
  with _get_conn() as conn:
    conn.execute(
        """
        INSERT INTO chat_logs (created_at, user_id, grade, query, best_similarity, sources_json, reply_snippet, latency_ms)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            now_iso,
            uid,
            str(grade or "Tất cả"),
            str(query or "").strip()[:1000],
            float(best_similarity or 0.0),
            src_str[:1000],
            str(reply_snippet or "").strip()[:500],
            round(lat_val, 1),
        ),
    )
    conn.commit()
  return {"status": "ok", "created_at": now_iso, "latency_ms": round(lat_val, 1)}


def get_setting(key: str, default: str = "") -> str:
  init_sqlite()
  with _get_conn() as conn:
    row = conn.execute(
        "SELECT value FROM system_settings WHERE key = ?", (key,)
    ).fetchone()
    if not row:
      row = conn.execute(
          "SELECT value FROM app_settings WHERE key = ?", (key,)
      ).fetchone()
  if row and row["value"] is not None:
    return str(row["value"])
  return default


def set_setting(key: str, value: str) -> dict:
  init_sqlite()
  now_iso = datetime.now(timezone.utc).isoformat()
  val_s = str(value or "").strip()
  with _get_conn() as conn:
    for tbl in ("system_settings", "app_settings"):
      conn.execute(
          f"""
          INSERT INTO {tbl} (key, value, updated_at)
          VALUES (?, ?, ?)
          ON CONFLICT(key) DO UPDATE SET
            value = excluded.value,
            updated_at = excluded.updated_at
          """,
          (key, val_s, now_iso),
      )
    conn.commit()
  return {"status": "ok", "key": key, "updated_at": now_iso}


def get_rag_runtime_settings() -> dict:
  init_sqlite()
  try:
    thr = float(get_setting("OUT_OF_SCOPE_THRESHOLD", "0.55"))
  except (TypeError, ValueError):
    thr = 0.55
  thr = round(max(0.30, min(0.85, thr)), 2)

  try:
    top_k = int(float(get_setting("RAG_TOP_K", "5")))
  except (TypeError, ValueError):
    top_k = 5
  top_k = max(2, min(8, top_k))

  try:
    temp = float(get_setting("RAG_TEMPERATURE", "0.2"))
  except (TypeError, ValueError):
    temp = 0.2
  temp = round(max(0.0, min(0.5, temp)), 2)

  model_cfg = get_ai_model_config()
  return {
      "out_of_scope_threshold": thr,
      "top_k": top_k,
      "temperature": temp,
      "generator_model": model_cfg.get("generator_model", "gemini-3.5-flash-lite"),
      "judge_model": model_cfg.get("judge_model", "qwen/qwen3.6-27b"),
  }


def set_rag_runtime_settings(
    out_of_scope_threshold=None,
    top_k=None,
    temperature=None,
    generator_model: str = "",
) -> dict:
  if out_of_scope_threshold is not None and str(out_of_scope_threshold).strip() != "":
    try:
      v = round(max(0.30, min(0.85, float(out_of_scope_threshold))), 2)
      set_setting("OUT_OF_SCOPE_THRESHOLD", f"{v:.2f}")
    except (TypeError, ValueError):
      pass
  if top_k is not None and str(top_k).strip() != "":
    try:
      v = max(2, min(8, int(float(top_k))))
      set_setting("RAG_TOP_K", str(v))
    except (TypeError, ValueError):
      pass
  if temperature is not None and str(temperature).strip() != "":
    try:
      v = round(max(0.0, min(0.5, float(temperature))), 2)
      set_setting("RAG_TEMPERATURE", f"{v:.2f}")
    except (TypeError, ValueError):
      pass
  if str(generator_model or "").strip():
    set_ai_model_config(generator_model=str(generator_model).strip())
  return get_rag_runtime_settings()


def admin_list_users(q: str = "", role: str = "") -> dict:
  init_sqlite()
  q_clean = (q or "").strip().lower()
  role_clean = (role or "").strip().lower()
  with _get_conn() as conn:
    rows = conn.execute(
        "SELECT id, username, email, name, provider, role, grade, created_at FROM users ORDER BY id DESC"
    ).fetchall()
    chat_counts = {
        str(r["uid"]).lower(): int(r["cnt"])
        for r in conn.execute(
            "SELECT LOWER(user_id) AS uid, COUNT(*) AS cnt FROM chat_logs GROUP BY LOWER(user_id)"
        ).fetchall()
    }
    quiz_counts = {
        str(r["uid"]).lower(): int(r["cnt"])
        for r in conn.execute(
            "SELECT LOWER(user_id) AS uid, COUNT(*) AS cnt FROM quiz_attempts GROUP BY LOWER(user_id)"
        ).fetchall()
    }
    fb_counts = {
        str(r["uid"]).lower(): int(r["cnt"])
        for r in conn.execute(
            "SELECT LOWER(user_id) AS uid, COUNT(*) AS cnt FROM feedback_logs GROUP BY LOWER(user_id)"
        ).fetchall()
    }

  student_total = 0
  teacher_total = 0
  items = []
  for r in rows:
    raw_role = str(r["role"] or "student").strip().lower()
    if raw_role == "admin":
      continue
    u_role = "teacher" if raw_role == "teacher" else "student"
    if u_role == "teacher":
      teacher_total += 1
    else:
      student_total += 1
    uname = str(r["username"] or "").strip()
    uemail = str(r["email"] or "").strip()
    unames_keys = {k.lower() for k in (uname, uemail) if k}
    interactions = sum(
        chat_counts.get(k, 0) + quiz_counts.get(k, 0) + fb_counts.get(k, 0)
        for k in unames_keys
    )
    if role_clean in ("student", "teacher") and u_role != role_clean:
      continue
    if q_clean:
      hay = f"{uname} {uemail} {r['name'] or ''}".lower()
      if q_clean not in hay:
        continue
    items.append({
        "id": int(r["id"]),
        "username": uname,
        "email": uemail,
        "name": r["name"] or uname,
        "role": u_role,
        "grade": r["grade"] or "",
        "provider": r["provider"] or "password",
        "interactions": interactions,
        "created_at": r["created_at"],
    })
  return {
      "status": "ok",
      "student_count": student_total,
      "teacher_count": teacher_total,
      "total": student_total + teacher_total,
      "users": items,
  }


def admin_create_user(
    username: str,
    name: str = "",
    email: str = "",
    password: str = "1234",
    role: str = "teacher",
    grade: str = "",
) -> dict:
  init_sqlite()
  uname = (username or "").strip().lower()
  email_c = (email or "").strip().lower()
  if not email_c and "@" in uname:
    email_c = uname
  user_role = "teacher" if str(role or "teacher").strip().lower() == "teacher" else "student"
  pw = str(password or "").strip() or "1234"
  if not uname:
    return {"status": "error", "code": 400, "message": "Vui lòng nhập tên đăng nhập."}
  if uname == ADMIN_USERNAME.lower():
    return {"status": "error", "code": 400, "message": "Không thể trùng với tài khoản Quản trị mặc định."}
  if len(pw) < 4:
    return {"status": "error", "code": 400, "message": "Mật khẩu phải có ít nhất 4 ký tự."}
  name_c = (name or "").strip() or ("Giáo viên" if user_role == "teacher" else "Học sinh")
  now_iso = datetime.now(timezone.utc).isoformat()
  pw_hash = _hash_password(pw)
  with _get_conn() as conn:
    dup = conn.execute(
        "SELECT id FROM users WHERE LOWER(username) = ? OR (email != '' AND LOWER(email) = ?)",
        (uname, email_c or uname),
    ).fetchone()
    if dup:
      return {"status": "error", "code": 409, "message": "Tên đăng nhập hoặc email đã tồn tại."}
    cur = conn.execute(
        """
        INSERT INTO users (username, email, name, password_hash, provider, role, grade, created_at)
        VALUES (?, ?, ?, ?, 'password', ?, ?, ?)
        """,
        (uname, email_c, name_c, pw_hash, user_role, str(grade or ""), now_iso),
    )
    new_id = cur.lastrowid
    conn.commit()
  return {
      "status": "ok",
      "user": {
          "id": int(new_id),
          "username": uname,
          "email": email_c,
          "name": name_c,
          "role": user_role,
          "grade": str(grade or ""),
          "created_at": now_iso,
          "interactions": 0,
      },
  }


def admin_update_user(
    user_id: int,
    action: str = "",
    role: str = "",
    password: str = "",
) -> dict:
  init_sqlite()
  act = (action or "").strip().lower()
  with _get_conn() as conn:
    row = conn.execute(
        "SELECT id, username, email, name, role FROM users WHERE id = ?",
        (int(user_id),),
    ).fetchone()
    if not row:
      return {"status": "error", "code": 404, "message": "Không tìm thấy tài khoản."}
    if str(row["role"] or "").strip().lower() == "admin":
      return {"status": "error", "code": 403, "message": "Không thể sửa đổi tài khoản Quản trị mặc định tại đây."}
    cur_role = "teacher" if str(row["role"] or "").lower() == "teacher" else "student"
    new_role = cur_role
    msg = "Đã cập nhật tài khoản."

    if act == "reset_password" or password:
      pw = (password or "1234").strip()
      if len(pw) < 4:
        return {"status": "error", "code": 400, "message": "Mật khẩu phải có ít nhất 4 ký tự."}
      conn.execute(
          "UPDATE users SET password_hash = ?, provider = 'password' WHERE id = ?",
          (_hash_password(pw), int(user_id)),
      )
      msg = f"Đã đặt lại mật khẩu cho {row['username']} về {pw}."
    elif act == "toggle_role" or role:
      if role.strip().lower() in ("student", "teacher"):
        new_role = role.strip().lower()
      else:
        new_role = "student" if cur_role == "teacher" else "teacher"
      conn.execute("UPDATE users SET role = ? WHERE id = ?", (new_role, int(user_id)))
      conn.execute("DELETE FROM auth_sessions WHERE LOWER(username) = LOWER(?)", (row["username"],))
      conn.execute("DELETE FROM teacher_sessions WHERE LOWER(username) = LOWER(?)", (row["username"],))
      role_vn = "Giáo viên" if new_role == "teacher" else "Học sinh"
      msg = f"Đã chuyển {row['username']} sang vai trò {role_vn}."
    else:
      return {"status": "error", "code": 400, "message": "Thiếu thao tác cần cập nhật."}
    conn.commit()
  return {
      "status": "ok",
      "message": msg,
      "user": {"id": int(user_id), "username": row["username"], "role": new_role},
  }


def admin_delete_user(user_id: int) -> dict:
  init_sqlite()
  with _get_conn() as conn:
    row = conn.execute(
        "SELECT id, username, role FROM users WHERE id = ?", (int(user_id),)
    ).fetchone()
    if not row:
      return {"status": "error", "code": 404, "message": "Không tìm thấy tài khoản."}
    if str(row["role"] or "").strip().lower() == "admin":
      return {"status": "error", "code": 403, "message": "Không thể xóa tài khoản Quản trị."}
    conn.execute("DELETE FROM users WHERE id = ?", (int(user_id),))
    conn.execute("DELETE FROM auth_sessions WHERE LOWER(username) = LOWER(?)", (row["username"],))
    conn.execute("DELETE FROM teacher_sessions WHERE LOWER(username) = LOWER(?)", (row["username"],))
    conn.commit()
  return {"status": "ok", "deleted_id": int(user_id), "username": row["username"]}


def get_webhook_url() -> str:
  db_val = get_setting("GOOGLE_SHEET_WEBHOOK_URL", "").strip()
  if db_val:
    return db_val
  return os.getenv("GOOGLE_SHEET_WEBHOOK_URL", "").strip()


def dispatch_webhook_async(event_type: str, payload: dict):
  if (payload or {}).get("is_test_simulation"):
    return
  url = get_webhook_url()
  if not url or not url.startswith(("http://", "https://")):
    return

  if "docs.google.com/spreadsheets/d/" in url:
    try:
      import admin_data_service
      admin_data_service.trigger_google_sheet_sync_async(url)
    except Exception:
      pass
    return

  def _send():
    try:
      requests.post(
          url,
          json={
              "event": event_type,
              "timestamp": datetime.now(timezone.utc).isoformat(),
              **(payload or {}),
          },
          timeout=5,
      )
    except Exception:
      pass

  threading.Thread(target=_send, daemon=True).start()


def _dispatch_account_webhook(
    action: str,
    username_or_email: str,
    role: str,
    created_at: str,
    last_login_at: str,
    login_count: int,
    status: str = "ok",
):
  dispatch_webhook_async(
      f"auth_{action}",
      {
          "username_or_email": str(username_or_email or ""),
          "role": str(role or "student"),
          "created_at": str(created_at or ""),
          "last_login_at": str(last_login_at or ""),
          "login_count": int(login_count or 0),
          "action": str(action or ""),
          "status": str(status or "ok"),
      },
  )


