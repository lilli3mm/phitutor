"""Lõi xáo an toàn, bốc câu phân tầng và chấm điểm dùng chung cho PhiTutor."""

from __future__ import annotations

import os
import random
import re
import unicodedata

PART_ORDER = {
    "trac_nghiem": 0,
    "dung_sai": 1,
    "tra_loi_ngan": 2,
    "tu_luan": 3,
}

LEVEL_ORDER = {
    "nhan_biet": 0,
    "thong_hieu": 1,
    "van_dung": 2,
    "van_dung_cao": 3,
}

DUNG_SAI_PROGRESSIVE_POINTS = {
    0: 0.0,
    1: 0.1,
    2: 0.25,
    3: 0.50,
    4: 1.0,
}

_POSITION_DEPENDENT_PATTERNS = [
    r"\bca\s+a\s*(?:va|,|&)\s*b\b",
    r"\ba\s*(?:va|,)\s*b\s+deu\s+dung\b",
    r"\ba\s*(?:va|,)\s*b\s+deu\s+sai\b",
    r"\bca\s+b\s*(?:va|,|&)\s*c\b",
    r"\bca\s+a\s*,\s*b\s*(?:va|,)\s*c\b",
    r"\btat\s+ca\s+(?:cac\s+)?(?:dap\s+an|phuong\s+an|y)(?:\s+tren)?\b",
    r"\b(?:tat\s+ca|ca\s+(?:3|ba|4|bon))\s+(?:deu\s+)?(?:dung|sai)\b",
    r"\bkhong\s+co\s+(?:dap\s+an|phuong\s+an)\s+nao\s+dung\b",
    r"\bcac\s+(?:dap\s+an|phuong\s+an)\s+tren\s+deu\b",
]
_POSITION_DEPENDENT_RE = re.compile("|".join(_POSITION_DEPENDENT_PATTERNS), re.IGNORECASE)

_DS_CHAIN_PATTERNS = [
    r"\btu\s+ket\s+qua\s+y\b",
    r"\bdua\s+vao\s+y\s+tren\b",
    r"\bdua\s+vao\s+ket\s+qua\b",
    r"\btheo\s+(?:cau|y)\s*[abc]\b",
    r"\bo\s+(?:cau|y)\s*[abc]\b",
    r"\bket\s+qua\s+(?:o\s+)?y\s*[abc]\b",
    r"\btu\s+do\s+suy\s+ra\b",
    r"\btiep\s+theo\b",
    r"\bluc\s+sau\b",
]
_DS_CHAIN_RE = re.compile("|".join(_DS_CHAIN_PATTERNS), re.IGNORECASE)

_MISSING_IMG_PHRASE_RE = re.compile(
    r"\b(?:o\s+hinh\s+(?:tren|duoi|ben|sau)|hinh\s+(?:ben|tren|duoi)\b|"
    r"bang\s+(?:tren|duoi|ben|sau)|do\s+thi\s+(?:tren|duoi|ben))\b",
    re.IGNORECASE,
)

_NUMERIC_OPTION_RE = re.compile(
    r"^\$?\s*([+-]?\d+(?:[.,]\d+)?)\s*(?:\\text\{([^}]*)\}|([a-zA-Z/%°Ωµμ^0-9\s·/-]{0,18}))?\s*\$?$"
)


def _norm_ascii(text: str) -> str:
  raw = str(text or "").strip().lower()
  raw = raw.replace("đ", "d")
  decomposed = unicodedata.normalize("NFD", raw)
  stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
  return re.sub(r"\s+", " ", stripped).strip()


def normalize_level_key(val: str) -> str:
  n = _norm_ascii(val)
  if "van dung" in n:
    return "van_dung"
  if "thong hieu" in n:
    return "thong_hieu"
  if "nhan biet" in n:
    return "nhan_biet"
  return n or "nhan_biet"


def is_position_dependent_option(text: str) -> bool:
  """Nhận diện phương án phụ thuộc vị trí (Cả A và B, Tất cả đều đúng/sai...)."""
  return bool(_POSITION_DEPENDENT_RE.search(_norm_ascii(text)))


def should_lock_ds_suborder(q: dict, global_lock: bool = False) -> bool:
  """Kiểm tra có cần giữ nguyên thứ tự a -> b -> c -> d của câu Đúng/Sai không."""
  if global_lock or bool(q.get("lock_ds_order")):
    return True
  opts = q.get("options") if isinstance(q.get("options"), dict) else {}
  combined = " ".join([str(q.get("question") or "")] + [str(v) for v in opts.values()])
  if _DS_CHAIN_RE.search(_norm_ascii(combined)):
    return True
  sub_levels = q.get("sub_levels")
  if isinstance(sub_levels, list) and len(sub_levels) >= 2:
    ranks = [LEVEL_ORDER.get(normalize_level_key(lv), 0) for lv in sub_levels]
    if ranks == sorted(ranks) and len(set(ranks)) >= 2:
      return True
  return False


def _parse_numeric_option(text: str) -> tuple[float, str] | None:
  clean = str(text or "").strip()
  if not clean or len(clean) > 40:
    return None
  m = _NUMERIC_OPTION_RE.match(clean)
  if not m:
    return None
  num_str = m.group(1).replace(",", ".")
  try:
    val = float(num_str)
  except ValueError:
    return None
  unit = (m.group(2) or m.group(3) or "").strip().lower()
  unit = re.sub(r"\s+", "", unit)
  return val, unit


def _can_sort_numeric_options(entries: list[tuple[str, str]]) -> list[tuple[str, str]] | None:
  if len(entries) < 2:
    return None
  parsed: list[tuple[float, str, str, str]] = []
  for k, txt in entries:
    if is_position_dependent_option(txt):
      return None
    p = _parse_numeric_option(txt)
    if p is None:
      return None
    parsed.append((p[0], p[1], k, txt))
  units = {item[1] for item in parsed}
  if len(units) > 1:
    return None
  parsed.sort(key=lambda item: item[0])
  return [(item[2], item[3]) for item in parsed]


def _question_image_sig(q: dict) -> str:
  imgs = q.get("images") or []
  if not isinstance(imgs, list) or not imgs:
    return ""
  srcs = []
  for im in imgs:
    if isinstance(im, dict) and im.get("src"):
      srcs.append(os.path.basename(str(im["src"]).replace("\\", "/")).lower())
  return "|".join(sorted(srcs))


def _question_topic_sig(q: dict) -> str:
  txt = _norm_ascii(q.get("question") or "")
  formulas = re.findall(r"\$[^$]{2,40}\$", str(q.get("question") or ""))
  if formulas:
    return formulas[0].strip()
  words = [w for w in re.findall(r"[a-z0-9]{4,}", txt) if w not in ("trong", "khong", "duoc", "nhung", "cung", "chuyen")]
  return " ".join(words[:3])


def stratified_sample_questions(
    pool: list[dict],
    target_count: int,
    nb_need: int | None = None,
    th_need: int | None = None,
    vd_need: int | None = None,
    exclude_ids: set[str] | list[str] | None = None,
    seed: int | str | None = None,
    avoid_clustering: bool = True,
) -> tuple[list[dict], dict]:
  """Bốc câu phân tầng theo Bài x Mức độ, chống dính chùm ảnh/công thức và hỗ trợ exclude_ids."""
  rng = random.Random(str(seed)) if seed is not None else random.Random()
  excluded = {str(x).strip() for x in (exclude_ids or []) if str(x).strip()}
  filtered = [q for q in pool if str(q.get("id") or "") not in excluded]
  excluded_skipped = len(pool) - len(filtered)

  target = max(1, min(int(target_count or 1), len(filtered), 40)) if filtered else 0
  if not filtered or target <= 0:
    return [], {
        "pool_available": len(filtered),
        "excluded_count": excluded_skipped,
        "selected_count": 0,
        "shortage": max(0, int(target_count or 0)),
        "requested_target": {
            "nhan_biet": int(nb_need or 0),
            "thong_hieu": int(th_need or 0),
            "van_dung": int(vd_need or 0),
        },
        "actual_counts": {"nhan_biet": 0, "thong_hieu": 0, "van_dung": 0, "chua_gan_nhan": 0},
        "with_images_count": 0,
    }

  if nb_need is None and th_need is None and vd_need is None:
    nb_n = round(target * 0.4)
    th_n = round(target * 0.4)
    vd_n = max(0, target - nb_n - th_n)
  else:
    raw_nb = max(0, int(nb_need or 0))
    raw_th = max(0, int(th_need or 0))
    raw_vd = max(0, int(vd_need or 0))
    raw_sum = raw_nb + raw_th + raw_vd
    if raw_sum <= 0:
      nb_n, th_n, vd_n = target, 0, 0
    elif raw_sum == target:
      nb_n, th_n, vd_n = raw_nb, raw_th, raw_vd
    else:
      nb_n = round(target * raw_nb / raw_sum)
      th_n = round(target * raw_th / raw_sum)
      vd_n = max(0, target - nb_n - th_n)

  buckets: dict[str, list[dict]] = {"nhan_biet": [], "thong_hieu": [], "van_dung": []}
  for q in filtered:
    lv = normalize_level_key(str(q.get("muc_do") or ""))
    if lv not in buckets:
      lv = "nhan_biet"
    buckets[lv].append(q)

  chosen: list[dict] = []
  chosen_ids: set[str] = set()
  used_imgs: set[str] = set()
  used_topics: set[str] = set()
  bai_counts: dict[str, int] = {}
  page_counts: dict[str, int] = {}

  def _pick_from_candidates(cands: list[dict], need: int):
    if need <= 0 or not cands:
      return
    pool_copy = list(cands)
    rng.shuffle(pool_copy)
    for _ in range(need):
      best_q = None
      best_score = None
      for q in pool_copy:
        qid = str(q.get("id") or "")
        if qid in chosen_ids:
          continue
        bai_k = str(q.get("bai") or "").strip().lower()
        page_k = f"{q.get('lop','')}:{q.get('trang','')}" if q.get("trang") else ""
        img_s = _question_image_sig(q)
        top_s = _question_topic_sig(q)
        penalty = bai_counts.get(bai_k, 0) * 10
        if page_k:
          penalty += page_counts.get(page_k, 0) * 3
        if avoid_clustering:
          if img_s and img_s in used_imgs:
            penalty += 50
          if top_s and top_s in used_topics:
            penalty += 15
        tie = rng.random()
        cand_score = (penalty, tie)
        if best_score is None or cand_score < best_score:
          best_score = cand_score
          best_q = q
      if best_q is None:
        break
      qid = str(best_q.get("id") or "")
      chosen.append(best_q)
      chosen_ids.add(qid)
      bai_k = str(best_q.get("bai") or "").strip().lower()
      bai_counts[bai_k] = bai_counts.get(bai_k, 0) + 1
      if best_q.get("trang"):
        pk = f"{best_q.get('lop','')}:{best_q.get('trang','')}"
        page_counts[pk] = page_counts.get(pk, 0) + 1
      if _question_image_sig(best_q):
        used_imgs.add(_question_image_sig(best_q))
      if _question_topic_sig(best_q):
        used_topics.add(_question_topic_sig(best_q))

  _pick_from_candidates(buckets["nhan_biet"], nb_n)
  _pick_from_candidates(buckets["thong_hieu"], th_n)
  _pick_from_candidates(buckets["van_dung"], vd_n)

  if len(chosen) < target:
    rem = [q for q in filtered if str(q.get("id") or "") not in chosen_ids]
    _pick_from_candidates(rem, target - len(chosen))

  actual_counts = {"nhan_biet": 0, "thong_hieu": 0, "van_dung": 0, "chua_gan_nhan": 0}
  for q in chosen:
    lv = normalize_level_key(str(q.get("muc_do") or ""))
    if lv in actual_counts:
      actual_counts[lv] += 1
    else:
      actual_counts["chua_gan_nhan"] += 1

  return chosen, {
      "pool_available": len(filtered),
      "excluded_count": excluded_skipped,
      "selected_count": len(chosen),
      "shortage": max(0, int(target_count or 0) - len(chosen)),
      "requested_target": {"nhan_biet": nb_n, "thong_hieu": th_n, "van_dung": vd_n},
      "actual_counts": actual_counts,
      "with_images_count": sum(1 for q in chosen if q.get("images")),
  }


def _max_letter_streak(letters_seq: list[str]) -> int:
  if not letters_seq:
    return 0
  best = 1
  cur = 1
  for i in range(1, len(letters_seq)):
    if letters_seq[i] == letters_seq[i - 1]:
      cur += 1
      if cur > best:
        best = cur
    else:
      cur = 1
  return best


def _shuffle_mcq_options_safe(
    orig_opts: dict,
    orig_correct: str,
    rng: random.Random,
    shuffle_options: bool,
    sort_numeric_options: bool,
) -> tuple[dict, str, bool]:
  """Trả về (new_opts, new_correct, is_locked_order)."""
  opt_keys = [k for k in ("A", "B", "C", "D") if k in orig_opts]
  if not opt_keys:
    return dict(orig_opts), orig_correct, True
  entries = [(k, str(orig_opts[k])) for k in opt_keys]

  if sort_numeric_options:
    sorted_num = _can_sort_numeric_options(entries)
    if sorted_num is not None:
      new_opts = {}
      new_correct = opt_keys[0]
      for i, (old_k, txt) in enumerate(sorted_num):
        nk = opt_keys[i]
        new_opts[nk] = txt
        if old_k == orig_correct:
          new_correct = nk
      return new_opts, new_correct, True

  if not shuffle_options or len(opt_keys) < 2:
    return {k: str(orig_opts[k]) for k in opt_keys}, orig_correct, True

  locked_tail = [(k, txt) for k, txt in entries if is_position_dependent_option(txt)]
  free_head = [(k, txt) for k, txt in entries if not is_position_dependent_option(txt)]
  rng.shuffle(free_head)
  ordered = free_head + locked_tail

  new_opts = {}
  new_correct = opt_keys[0]
  for i, (old_k, txt) in enumerate(ordered):
    nk = opt_keys[i]
    new_opts[nk] = txt
    if old_k == orig_correct:
      new_correct = nk
  return new_opts, new_correct, False


def build_exam_variant(
    base_questions: list[dict],
    variant_code: str,
    shuffle_questions: bool = True,
    shuffle_options: bool = True,
    sort_numeric_options: bool = False,
    lock_ds_order: bool = False,
    in_part_order: str = "random",
    seed: int | str | None = None,
) -> dict:
  """Tạo 1 mã đề hoàn chỉnh theo 5 quy tắc xáo an toàn."""
  seed_base = f"{seed if seed is not None else 'auto'}:{variant_code}"
  rng = random.Random(seed_base)

  grouped: dict[str, list[dict]] = {
      "trac_nghiem": [],
      "dung_sai": [],
      "tra_loi_ngan": [],
      "tu_luan": [],
  }
  for q in base_questions:
    fmt = str(q.get("dang_cau_hoi") or "trac_nghiem").strip().lower()
    if fmt not in grouped:
      fmt = "trac_nghiem"
    grouped[fmt].append(dict(q))

  ordered_items: list[dict] = []
  for fmt_key in ("trac_nghiem", "dung_sai", "tra_loi_ngan", "tu_luan"):
    part_list = grouped[fmt_key]
    if not part_list:
      continue
    if in_part_order == "easy_to_hard":
      if shuffle_questions:
        rng.shuffle(part_list)
      part_list.sort(key=lambda item: LEVEL_ORDER.get(normalize_level_key(str(item.get("muc_do") or "")), 1))
    elif shuffle_questions:
      rng.shuffle(part_list)
    ordered_items.extend(part_list)

  # Prepare Part I balanced option shuffling
  mcq_indices = [
      i for i, q in enumerate(ordered_items)
      if str(q.get("dang_cau_hoi") or "trac_nghiem").strip().lower() == "trac_nghiem"
  ]

  best_mcq_results: dict[int, tuple[dict, str]] = {}
  max_balance_tries = 36 if (shuffle_options and len(mcq_indices) >= 8) else 1
  best_score = None

  for attempt in range(max_balance_tries):
    attempt_rng = random.Random(f"{seed_base}:opt:{attempt}")
    cand_results: dict[int, tuple[dict, str]] = {}
    letters_seq: list[str] = []
    for idx in mcq_indices:
      q = ordered_items[idx]
      orig_opts = dict(q.get("options") or {})
      orig_ans = str(q.get("correct_answer", "A")).strip().upper()[:1] or "A"
      n_opts, n_ans, _ = _shuffle_mcq_options_safe(
          orig_opts, orig_ans, attempt_rng, shuffle_options, sort_numeric_options
      )
      cand_results[idx] = (n_opts, n_ans)
      letters_seq.append(n_ans)

    counts = {lt: letters_seq.count(lt) for lt in ("A", "B", "C", "D")}
    spread = max(counts.values()) - min(counts.values())
    streak = _max_letter_streak(letters_seq)
    streak_pen = max(0, streak - 3) * 10
    score = (streak_pen, spread, streak)
    if best_score is None or score < best_score:
      best_score = score
      best_mcq_results = cand_results
      if streak <= 3 and spread <= 2:
        break

  variant_questions = []
  answer_key = []

  for idx, q in enumerate(ordered_items, start=1):
    fmt = str(q.get("dang_cau_hoi") or "trac_nghiem").strip().lower()
    orig_opts = dict(q.get("options") or {})

    if fmt == "trac_nghiem":
      new_opts, new_correct = best_mcq_results.get(idx - 1, (orig_opts, str(q.get("correct_answer", "A")).strip().upper()[:1] or "A"))
    elif fmt == "dung_sai":
      ds_keys = ["a", "b", "c", "d"]
      norm_orig_opts = {str(k).lower(): v for k, v in orig_opts.items()}
      present_keys = [k for k in ds_keys if k in norm_orig_opts]
      raw_ans = q.get("correct_answer")
      orig_ans_dict = (
          {str(k).lower(): bool(v) for k, v in raw_ans.items()}
          if isinstance(raw_ans, dict)
          else {}
      )
      locked = should_lock_ds_suborder(q, global_lock=lock_ds_order)
      if shuffle_options and not locked and len(present_keys) >= 2:
        entries = [(k, norm_orig_opts[k]) for k in present_keys]
        rng.shuffle(entries)
        new_opts = {}
        new_correct = {}
        for i_sub, (old_k, text_val) in enumerate(entries):
          nk = present_keys[i_sub]
          new_opts[nk] = text_val
          if old_k in orig_ans_dict:
            new_correct[nk] = orig_ans_dict[old_k]
      else:
        new_opts = {k: norm_orig_opts[k] for k in present_keys}
        new_correct = {k: orig_ans_dict[k] for k in present_keys if k in orig_ans_dict}
    else:
      new_opts = orig_opts
      new_correct = q.get("correct_answer")

    warn_phrase = scan_missing_image_position_phrases(q)
    rounding_note = short_answer_rounding_hint(new_correct) if fmt == "tra_loi_ngan" else ""

    q_entry = {
        "no": idx,
        "id": q.get("id", f"Q_{idx}"),
        "mon": q.get("mon", "Vật lý"),
        "bo_sach": q.get("bo_sach", "Cánh Diều"),
        "lop": q.get("lop", ""),
        "chuong": q.get("chuong", ""),
        "bai": q.get("bai", ""),
        "trang": q.get("trang", ""),
        "muc_do": q.get("muc_do", ""),
        "dang_cau_hoi": fmt,
        "question": q.get("question", ""),
        "options": new_opts,
        "correct_answer": new_correct,
        "explanation": q.get("explanation", ""),
        "source": q.get("source", ""),
        "images": q.get("images", []),
    }
    if warn_phrase:
      q_entry["position_warning"] = warn_phrase
    if rounding_note:
      q_entry["rounding_hint"] = rounding_note
    if q.get("is_ai_draft"):
      q_entry["is_ai_draft"] = True

    variant_questions.append(q_entry)
    answer_key.append({
        "no": idx,
        "id": q_entry["id"],
        "dang_cau_hoi": fmt,
        "correct_answer": new_correct,
        "lop": q_entry["lop"],
        "trang": q_entry["trang"],
        "source": q_entry["source"],
    })

  return {
      "variant_code": str(variant_code),
      "questions": variant_questions,
      "answer_key": answer_key,
  }


def grade_dung_sai(correct_ans: dict | None, user_ans: dict | None) -> tuple[bool, float]:
  """Chấm lũy tiến Phần II Đúng/Sai: 1 ý = 0.1đ, 2 ý = 0.25đ, 3 ý = 0.50đ, 4 ý = 1.0đ."""
  exp = {str(k).lower(): bool(v) for k, v in (correct_ans or {}).items()} if isinstance(correct_ans, dict) else {}
  if not exp:
    return False, 0.0
  usr = {str(k).lower(): v for k, v in (user_ans or {}).items()} if isinstance(user_ans, dict) else {}
  matched = 0
  for k, expected_bool in exp.items():
    if k in usr and usr[k] is not None and bool(usr[k]) == expected_bool:
      matched += 1
  if len(exp) == 4:
    pts = DUNG_SAI_PROGRESSIVE_POINTS.get(matched, 0.0)
  else:
    pts = round(matched / max(1, len(exp)), 2)
  return (matched == len(exp)), pts


def normalize_short_answer_text(val) -> str:
  s = str(val if val is not None else "").strip()
  s = re.sub(r"\s+", "", s)
  s = s.replace(",", ".")
  return s.lower()


def grade_short_answer(expected, user_val) -> tuple[bool, float]:
  """So khớp Phần III Trả lời ngắn: chấp nhận dấu phẩy/dấu chấm tương đương."""
  exp_norm = normalize_short_answer_text(expected)
  usr_norm = normalize_short_answer_text(user_val)
  if not exp_norm or not usr_norm:
    return False, 0.0
  if exp_norm == usr_norm:
    return True, 1.0
  try:
    f_exp = float(exp_norm)
    f_usr = float(usr_norm)
    if abs(f_exp - f_usr) <= 1e-4:
      return True, 1.0
  except ValueError:
    pass
  return False, 0.0


def has_decimal_answer(val) -> bool:
  s = str(val if val is not None else "").strip()
  return bool(re.search(r"\d+[.,]\d+", s))


def short_answer_rounding_hint(val) -> str:
  if not has_decimal_answer(val):
    return ""
  return "Ghi chú: Đáp số thập phân dùng dấu phẩy (,) hoặc dấu chấm (.) đều được chấp nhận."


def estimate_exam_minutes(questions: list[dict]) -> float:
  """Ước lượng thời gian làm bài khuyến nghị (phút) theo dạng câu hỏi & mức độ."""
  total = 0.0
  for q in questions or []:
    fmt = str(q.get("dang_cau_hoi") or "trac_nghiem").strip().lower()
    lv = normalize_level_key(str(q.get("muc_do") or ""))
    if fmt == "dung_sai":
      total += 5.0
    elif fmt == "tra_loi_ngan":
      total += 2.5
    elif fmt == "tu_luan":
      total += 6.0
    else:
      total += 2.0 if lv == "van_dung" else (1.5 if lv == "thong_hieu" else 1.0)
  return round(total, 1)


def scan_missing_image_position_phrases(q: dict) -> str:
  """Cảnh báo nhẹ nếu câu hỏi nhắc vị trí hình/bảng nhưng không có ảnh đính kèm."""
  imgs = q.get("images") or []
  if isinstance(imgs, list) and len(imgs) > 0:
    return ""
  txt = str(q.get("question") or "")
  if _MISSING_IMG_PHRASE_RE.search(_norm_ascii(txt)):
    return "Câu hỏi có nhắc tới hình/bảng nhưng chưa có ảnh đính kèm."
  return ""


def verify_exam_contract(
    papers: list[dict],
    expected_total: int,
    allowed_formats: set[str] | None = None,
    allowed_lops: set[str] | None = None,
    question_ranges: list[dict] | None = None,
) -> tuple[bool, list[str]]:
  """Kiểm tra cứng 5 tiêu chí chất lượng bộ đề (không dùng AI thẩm định)."""
  errors: list[str] = []
  if not papers:
    return False, ["Danh sách mã đề rỗng."]

  for p in papers:
    vcode = str(p.get("variant_code") or "?")
    qs = p.get("questions") or []
    raw_ak = p.get("answer_key") or {}
    if isinstance(raw_ak, list):
      ans_key = {int(r.get("no", i)): r.get("correct_answer") for i, r in enumerate(raw_ak, 1) if isinstance(r, dict)}
    elif isinstance(raw_ak, dict):
      ans_key = raw_ak
    else:
      ans_key = {}

    if len(qs) != expected_total:
      errors.append(f"Mã đề {vcode}: có {len(qs)}/{expected_total} câu.")

    for idx, q in enumerate(qs, 1):
      fmt = str(q.get("dang_cau_hoi") or "trac_nghiem").strip().lower()
      if allowed_formats and fmt not in allowed_formats:
        errors.append(f"Mã đề {vcode} câu {idx}: lọt dạng '{fmt}' ngoài danh sách cho phép.")

      lop = str(q.get("lop") or "").strip()
      if allowed_lops and lop and lop not in allowed_lops:
        errors.append(f"Mã đề {vcode} câu {idx}: lệch khối lớp '{lop}'.")

      ch_low = _norm_ascii(str(q.get("chuong") or ""))
      if "mo dau" in ch_low:
        errors.append(f"Mã đề {vcode} câu {idx}: chứa câu thuộc mục Mở đầu.")

      if fmt == "trac_nghiem":
        opts = q.get("options") if isinstance(q.get("options"), dict) else {}
        corr = str(q.get("correct_answer") or "").strip().upper()
        if corr not in opts:
          errors.append(f"Mã đề {vcode} câu {idx}: đáp án đúng '{corr}' không khớp các phương án {list(opts.keys())}.")
        if str(ans_key.get(idx) or ans_key.get(str(idx)) or "").strip().upper() != corr:
          errors.append(f"Mã đề {vcode} câu {idx}: bảng đáp án lệch với correct_answer '{corr}'.")

    if question_ranges:
      for rng in question_ranges:
        f_i = int(rng.get("start") or rng.get("from", 1))
        t_i = int(rng.get("end") or rng.get("to", 0))
        req_lv = normalize_level_key(str(rng.get("level") or ""))
        for pos in range(max(1, f_i), min(len(qs), t_i) + 1):
          q_lv = normalize_level_key(str(qs[pos - 1].get("muc_do") or ""))
          if req_lv and q_lv != req_lv:
            errors.append(f"Mã đề {vcode} câu {pos}: mức độ '{q_lv}' không khớp dải '{req_lv}'.")

  return len(errors) == 0, errors
