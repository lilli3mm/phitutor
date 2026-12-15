import base64
from datetime import datetime, timezone
import html
import json
import os
import random
import re
import secrets
import threading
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

EXPORTS_DIR = os.path.join(BASE_DIR, "storage", "exports")


def _filter_teacher_pool(
    lop: str = "",
    chuong: str = "",
    bai: str = "",
    bais: list[str] | None = None,
    only_with_images: bool = False,
    dang_cau_hoi: str = "trac_nghiem",
) -> list[dict]:
  bank = load_question_bank(only_physics=True)
  lop_c = str(lop or "").strip()
  chuong_n = _norm_text(chuong)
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
    if dang_c not in ("all", "tất cả", "tat_ca"):
      if (q.get("dang_cau_hoi") or "trac_nghiem").lower() != dang_c:
        continue
    if lop_c and lop_c.lower() not in ("all", "tất cả"):
      if str(q.get("lop", "")).strip() != lop_c:
        continue
    if chuong_n and chuong_n not in ("all", "tat ca"):
      q_ch_n = _norm_text(q.get("chuong", ""))
      q_src_n = _norm_text(q.get("source", ""))
      if chuong_n not in q_ch_n and chuong_n not in q_src_n:
        continue
    if bai_norms:
      q_bai_n = _norm_text(q.get("bai", ""))
      q_src_n = _norm_text(q.get("source", ""))
      if not any(
          bn == q_bai_n or bn in q_bai_n or bn in q_src_n
          for bn in bai_norms
      ):
        continue
    if only_with_images and not q.get("images"):
      continue
    pool.append(q)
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
) -> tuple[list[dict], dict]:
  target = max(1, min(int(so_cau or 10), len(pool), 40))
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

  buckets: dict[str, list[dict]] = {
      "nhan_biet": [],
      "thong_hieu": [],
      "van_dung": [],
      "khac": [],
  }
  for q in pool:
    md = str(q.get("muc_do", "")).strip().lower()
    if md in buckets:
      buckets[md].append(q)
    else:
      buckets["khac"].append(q)

  for key in buckets:
    random.shuffle(buckets[key])

  chosen: list[dict] = []
  chosen_ids: set[str] = set()
  for bucket_name, need in (
      ("nhan_biet", nb_need),
      ("thong_hieu", th_need),
      ("van_dung", vd_need),
  ):
    for q in buckets[bucket_name][:need]:
      if q["id"] not in chosen_ids:
        chosen.append(q)
        chosen_ids.add(q["id"])

  if len(chosen) < target:
    # Fill remaining slots from remaining labeled + legacy pool without inventing questions
    rem = [q for q in pool if q["id"] not in chosen_ids]
    random.shuffle(rem)
    for q in rem:
      chosen.append(q)
      chosen_ids.add(q["id"])
      if len(chosen) >= target:
        break

  actual_counts = {"nhan_biet": 0, "thong_hieu": 0, "van_dung": 0, "chua_gan_nhan": 0}
  for q in chosen:
    md = str(q.get("muc_do", "")).strip().lower()
    if md in actual_counts:
      actual_counts[md] += 1
    else:
      actual_counts["chua_gan_nhan"] += 1

  summary = {
      "pool_available": len(pool),
      "selected_count": len(chosen),
      "requested_target": {"nhan_biet": nb_need, "thong_hieu": th_need, "van_dung": vd_need},
      "actual_counts": actual_counts,
      "with_images_count": sum(1 for q in chosen if q.get("images")),
  }
  return chosen, summary


def _build_variant(
    base_questions: list[dict],
    variant_code: str,
    shuffle_questions: bool = True,
    shuffle_options: bool = True,
) -> dict:
  items = list(base_questions)
  if shuffle_questions:
    random.shuffle(items)

  variant_questions = []
  answer_key = []
  letters = ["A", "B", "C", "D"]

  for idx, q in enumerate(items, start=1):
    fmt = (q.get("dang_cau_hoi") or "trac_nghiem").strip().lower()
    orig_opts = dict(q.get("options") or {})

    if fmt == "trac_nghiem":
      opt_keys = [k for k in ("A", "B", "C", "D") if k in orig_opts]
      orig_ans_letter = str(q.get("correct_answer", "A")).strip().upper()[:1] or "A"
      if shuffle_options and len(opt_keys) >= 2:
        entries = [(k, orig_opts[k]) for k in opt_keys]
        random.shuffle(entries)
        new_opts = {}
        new_correct = opt_keys[0]
        for i, (old_k, text_val) in enumerate(entries):
          new_k = opt_keys[i]
          new_opts[new_k] = text_val
          if old_k == orig_ans_letter:
            new_correct = new_k
      else:
        new_opts = {k: orig_opts[k] for k in opt_keys}
        new_correct = orig_ans_letter
    else:
      # dung_sai (keep fixed a,b,c,d statements + dict correct_answer) or tra_loi_ngan (empty options + string answer)
      new_opts = orig_opts
      new_correct = q.get("correct_answer")

    variant_questions.append({
        "no": idx,
        "id": q["id"],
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
    })
    answer_key.append({
        "no": idx,
        "id": q["id"],
        "correct_answer": new_correct,
        "lop": q.get("lop", ""),
        "trang": q.get("trang", ""),
        "source": q.get("source", ""),
    })

  return {
      "variant_code": variant_code,
      "questions": variant_questions,
      "answer_key": answer_key,
  }


def generate_teacher_exams(config: dict) -> dict:
  lop = str(config.get("lop", "")).strip()
  if not lop or lop.lower() in ("all", "tất cả"):
    return {
        "status": "error",
        "message": "Vui lòng chọn 1 Khối lớp cụ thể (Lớp 6–12) trước khi tạo đề.",
        "papers": [],
    }
  chuong = str(config.get("chuong", "")).strip()
  bai = str(config.get("bai", "")).strip()
  raw_bais = config.get("bais") if isinstance(config.get("bais"), list) else []
  so_cau = max(1, min(int(config.get("so_cau") or 10), 40))
  duration_minutes = max(5, min(int(config.get("duration_minutes") or 45), 180))
  title = str(config.get("title") or "Đề kiểm tra Vật lý (SGK Cánh Diều)").strip()
  start_code_raw = str(config.get("start_code") or "101").strip()
  try:
    start_code_int = int(start_code_raw)
  except ValueError:
    start_code_int = 101
  num_variants = max(1, min(int(config.get("num_variants") or 1), 24))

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
  dang_cau_hoi = str(config.get("dang_cau_hoi") or "trac_nghiem").strip().lower()
  shuffle_questions = bool(config.get("shuffle_questions", True))
  shuffle_options = bool(config.get("shuffle_options", True))
  include_answers = bool(config.get("include_answers", True))

  pool = _filter_teacher_pool(
      lop=lop,
      chuong=chuong,
      bai=bai,
      bais=raw_bais,
      only_with_images=only_with_images,
      dang_cau_hoi=dang_cau_hoi,
  )
  if not pool:
    return {
        "status": "empty",
        "message": (
            "Không tìm thấy câu hỏi thật phù hợp với bộ lọc đã chọn"
            + (" (đang bật lọc chỉ lấy câu có ảnh)" if only_with_images else "")
            + ". Hệ thống không tự bịa câu hỏi giả; vui lòng nới lỏng bộ lọc."
        ),
        "papers": [],
        "matrix_summary": {"pool_available": 0, "selected_count": 0},
    }

  chosen, matrix_summary = _select_questions_by_matrix(
      pool,
      so_cau=so_cau,
      nb_pct=nb_pct,
      th_pct=th_pct,
      vd_pct=vd_pct,
      nb_count=nb_cnt,
      th_count=th_cnt,
      vd_count=vd_cnt,
  )

  papers = []
  for i in range(num_variants):
    v_code = str(start_code_int + i)
    papers.append(
        _build_variant(
            chosen,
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
      "matrix_summary": matrix_summary,
      "papers": papers,
  }


def _parse_exam_settings(config_json_str: str, scores_released: int = 0) -> dict:
  try:
    cfg = json.loads(config_json_str or "{}")
  except Exception:
    cfg = {}
  mode = str(cfg.get("show_score_mode") or "hide_all").strip()
  if mode not in ("hide_all", "score_only", "score_and_answers"):
    mode = "hide_all"
  released = bool(scores_released) or (mode == "score_and_answers")
  return {
      "show_score_mode": mode,
      "scores_released": released,
      "effective_score_mode": "score_and_answers" if released else mode,
      "require_sbd": bool(cfg.get("require_sbd", True)),
      "random_variant": bool(cfg.get("random_variant", True)),
      "auto_submit_on_timeout": bool(cfg.get("auto_submit_on_timeout", True)),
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
  cfg["require_sbd"] = bool(cfg.get("require_sbd", True))
  cfg["random_variant"] = bool(cfg.get("random_variant", True))
  cfg["auto_submit_on_timeout"] = bool(cfg.get("auto_submit_on_timeout", True))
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
    row = conn.execute(
        "SELECT exam_code_id, title, created_by, duration_minutes, webhook_url, config_json, papers_json, created_at, scores_released FROM teacher_exams WHERE exam_code_id = ?",
        (code,),
    ).fetchone()
    if not row:
      return None
    active_sub = None
    if tok:
      active_sub = conn.execute(
          "SELECT variant_code, student_name, student_class, student_sbd, status, started_at FROM exam_submissions WHERE exam_code_id = ? AND attempt_token = ?",
          (code, tok),
      ).fetchone()

  raw_papers = json.loads(row["papers_json"] or "[]")
  try:
    cfg = json.loads(row["config_json"] or "{}")
  except Exception:
    cfg = {}
  settings = _parse_exam_settings(row["config_json"], row["scores_released"])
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
      **settings,
  }
  if active_sub:
    v_assigned = str(active_sub["variant_code"] or "").strip()
    chosen = next(
        (p for p in raw_papers if str(p.get("variant_code", "")).strip() == v_assigned),
        None,
    )
    if chosen is not None:
      out["attempt_token"] = tok
      out["variant_code"] = v_assigned
      out["paper"] = _sanitize_paper_for_student(chosen)
  return out


def start_published_exam_attempt(
    exam_code_id: str,
    student_name: str,
    student_class: str = "",
    student_sbd: str = "",
    variant_code: str = "",
) -> dict:
  init_sqlite()
  code = (exam_code_id or "").strip().upper()
  with _get_conn() as conn:
    row = conn.execute(
        "SELECT exam_code_id, title, duration_minutes, config_json, papers_json, scores_released FROM teacher_exams WHERE exam_code_id = ?",
        (code,),
    ).fetchone()
  if not row:
    return {"status": "error", "code": 404, "message": f"Không tìm thấy phòng thi '{code}'."}

  settings = _parse_exam_settings(row["config_json"], row["scores_released"])
  s_name = (student_name or "").strip()
  s_cls = (student_class or "").strip()
  s_sbd = (student_sbd or "").strip()
  if not s_name:
    return {"status": "error", "code": 400, "message": "Vui lòng nhập Họ và tên thí sinh."}
  if settings["require_sbd"] and (not s_cls or not s_sbd):
    return {"status": "error", "code": 400, "message": "Vui lòng nhập đầy đủ Lớp và Số báo danh (SBD)."}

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

  with _get_conn() as conn:
    conn.execute(
        """
        INSERT INTO exam_submissions (
          exam_code_id, variant_code, student_name, student_class, student_sbd,
          status, score_10, correct_count, total_questions, details_json,
          started_at, submitted_at, attempt_token
        )
        VALUES (?, ?, ?, ?, ?, 'in_progress', 0.0, 0, ?, '[]', ?, '', ?)
        """,
        (code, v_code, s_name, s_cls, s_sbd, total_q, now_iso, attempt_token),
    )
    conn.commit()

  return {
      "status": "ok",
      "exam_code_id": code,
      "title": row["title"],
      "duration_minutes": row["duration_minutes"],
      "attempt_token": attempt_token,
      "variant_code": v_code,
      "student_name": s_name,
      "student_class": s_cls,
      "student_sbd": s_sbd,
      "started_at": now_iso,
      "paper": _sanitize_paper_for_student(chosen),
      **settings,
  }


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
  now_iso = datetime.now(timezone.utc).isoformat()
  s_name = sub_name or req_name or "Học sinh"
  s_cls = sub_cls or (student_class or "").strip()
  s_sbd = sub_sbd or req_sbd
  v_used = str(chosen_paper.get("variant_code", ""))

  with _get_conn() as conn:
    cur = conn.execute(
        """
        UPDATE exam_submissions
        SET variant_code = ?, student_name = ?, student_class = ?, student_sbd = ?,
            status = 'submitted', score_10 = ?, correct_count = ?, total_questions = ?,
            details_json = ?, submitted_at = ?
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
        "SELECT variant_code, student_name, student_class, student_sbd, status, score_10, correct_count, total_questions, details_json, submitted_at FROM exam_submissions WHERE exam_code_id = ? AND attempt_token = ?",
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


def list_teacher_exams_and_submissions(
    exam_code_id: str = "",
    limit: int = 30,
    created_by: str = "",
    is_admin: bool = False,
) -> dict:
  init_sqlite()
  filter_code = (exam_code_id or "").strip().upper()
  owner = str(created_by or "").strip().lower()
  if not is_admin and not owner:
    return {
        "status": "ok",
        "exams": [],
        "submissions": [],
        "stats": {
            "total_entries": 0,
            "in_progress_count": 0,
            "submitted_count": 0,
        },
    }

  with _get_conn() as conn:
    if is_admin:
      exam_rows = conn.execute(
          "SELECT exam_code_id, title, created_by, duration_minutes, webhook_url, config_json, papers_json, created_at, scores_released FROM teacher_exams ORDER BY created_at DESC LIMIT ?",
          (limit,),
      ).fetchall()
      counts_rows = conn.execute(
          "SELECT exam_code_id, status, COUNT(*) AS cnt FROM exam_submissions GROUP BY exam_code_id, status"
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
          WHERE LOWER(TRIM(e.created_by)) = ?
          GROUP BY s.exam_code_id, s.status
          """,
          (owner,),
      ).fetchall()
    counts_by_exam: dict[str, dict[str, int]] = {}
    for cr in counts_rows:
      ec = str(cr["exam_code_id"] or "")
      d = counts_by_exam.setdefault(ec, {"in_progress": 0, "submitted": 0})
      if cr["status"] == "in_progress":
        d["in_progress"] += int(cr["cnt"])
      else:
        d["submitted"] += int(cr["cnt"])

    exams = []
    for r in exam_rows:
      ec = r["exam_code_id"]
      papers = json.loads(r["papers_json"] or "[]")
      settings = _parse_exam_settings(r["config_json"], r["scores_released"])
      st_cnt = counts_by_exam.get(ec, {"in_progress": 0, "submitted": 0})
      exams.append({
          "exam_code_id": ec,
          "title": r["title"],
          "created_by": r["created_by"],
          "duration_minutes": r["duration_minutes"],
          "webhook_url": r["webhook_url"] or "",
          "variant_codes": [p.get("variant_code") for p in papers],
          "question_count": len((papers or [{}])[0].get("questions", [])),
          "in_progress_count": st_cnt["in_progress"],
          "submitted_count": st_cnt["submitted"],
          "total_entries": st_cnt["in_progress"] + st_cnt["submitted"],
          "created_at": r["created_at"],
          **settings,
      })

    if is_admin:
      if filter_code:
        sub_rows = conn.execute(
            """
            SELECT s.id, s.exam_code_id, e.title AS exam_title, s.variant_code,
                   s.student_name, s.student_class, s.student_sbd, s.status,
                   s.score_10, s.correct_count, s.total_questions, s.started_at, s.submitted_at
            FROM exam_submissions s
            LEFT JOIN teacher_exams e ON s.exam_code_id = e.exam_code_id
            WHERE s.exam_code_id = ?
            ORDER BY s.id DESC LIMIT 200
            """,
            (filter_code,),
        ).fetchall()
      else:
        sub_rows = conn.execute(
            """
            SELECT s.id, s.exam_code_id, e.title AS exam_title, s.variant_code,
                   s.student_name, s.student_class, s.student_sbd, s.status,
                   s.score_10, s.correct_count, s.total_questions, s.started_at, s.submitted_at
            FROM exam_submissions s
            LEFT JOIN teacher_exams e ON s.exam_code_id = e.exam_code_id
            ORDER BY s.id DESC LIMIT 200
            """
        ).fetchall()
    else:
      if filter_code:
        sub_rows = conn.execute(
            """
            SELECT s.id, s.exam_code_id, e.title AS exam_title, s.variant_code,
                   s.student_name, s.student_class, s.student_sbd, s.status,
                   s.score_10, s.correct_count, s.total_questions, s.started_at, s.submitted_at
            FROM exam_submissions s
            INNER JOIN teacher_exams e ON s.exam_code_id = e.exam_code_id
            WHERE LOWER(TRIM(e.created_by)) = ? AND s.exam_code_id = ?
            ORDER BY s.id DESC LIMIT 200
            """,
            (owner, filter_code),
        ).fetchall()
      else:
        sub_rows = conn.execute(
            """
            SELECT s.id, s.exam_code_id, e.title AS exam_title, s.variant_code,
                   s.student_name, s.student_class, s.student_sbd, s.status,
                   s.score_10, s.correct_count, s.total_questions, s.started_at, s.submitted_at
            FROM exam_submissions s
            INNER JOIN teacher_exams e ON s.exam_code_id = e.exam_code_id
            WHERE LOWER(TRIM(e.created_by)) = ?
            ORDER BY s.id DESC LIMIT 200
            """,
            (owner,),
        ).fetchall()
    subs = [dict(r) for r in sub_rows]

  in_prog = sum(1 for s in subs if s.get("status") == "in_progress")
  done_cnt = len(subs) - in_prog
  return {
      "status": "ok",
      "exams": exams,
      "submissions": subs,
      "stats": {
          "total_entries": len(subs),
          "in_progress_count": in_prog,
          "submitted_count": done_cnt,
      },
  }


def export_exam_scores_xlsx(
    exam_code_id: str = "",
    created_by: str = "",
    is_admin: bool = False,
) -> tuple[str, str]:
  init_sqlite()
  os.makedirs(EXPORTS_DIR, exist_ok=True)
  filter_code = (exam_code_id or "").strip().upper()
  data = list_teacher_exams_and_submissions(
      exam_code_id=filter_code,
      limit=50,
      created_by=created_by,
      is_admin=is_admin,
  )
  subs = data.get("submissions") or []

  rows = []
  for idx, s in enumerate(subs, start=1):
    is_done = s.get("status") != "in_progress"
    rows.append({
        "STT": idx,
        "Ho_va_ten": s.get("student_name") or "",
        "Lop": s.get("student_class") or "",
        "SBD": s.get("student_sbd") or "",
        "Phong_thi": s.get("exam_code_id") or "",
        "Tieu_de_de": s.get("exam_title") or "",
        "Ma_de": s.get("variant_code") or "",
        "Trang_thai": "Đã nộp" if is_done else "Đang làm",
        "Thoi_gian_nop": (s.get("submitted_at") or s.get("started_at") or ""),
        "So_cau_dung": f"{s.get('correct_count', 0)}/{s.get('total_questions', 0)}" if is_done else "—",
        "Diem_so_thang_10": s.get("score_10", 0.0) if is_done else "",
    })

  cols = [
      "STT",
      "Ho_va_ten",
      "Lop",
      "SBD",
      "Phong_thi",
      "Tieu_de_de",
      "Ma_de",
      "Trang_thai",
      "Thoi_gian_nop",
      "So_cau_dung",
      "Diem_so_thang_10",
  ]
  df = pd.DataFrame(rows, columns=cols)
  slug = filter_code.lower().replace("-", "_") if filter_code else "tat_ca_lop"
  fname = f"bang_diem_{slug}.xlsx"
  out_path = os.path.join(EXPORTS_DIR, fname)

  with pd.ExcelWriter(out_path, engine="xlsxwriter") as writer:
    df.to_excel(writer, index=False, sheet_name="Bang_Diem")
    wb = writer.book
    ws = writer.sheets["Bang_Diem"]
    hdr_fmt = wb.add_format({
        "bold": True,
        "bg_color": "#1E3A5F",
        "font_color": "#FFFFFF",
        "border": 1,
        "align": "center",
    })
    for col_idx, col_name in enumerate(cols):
      ws.write(0, col_idx, col_name, hdr_fmt)
      width = 24 if col_name in ("Ho_va_ten", "Tieu_de_de", "Thoi_gian_nop") else 14
      ws.set_column(col_idx, col_idx, width)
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


def build_exam_word_doc_bytes(
    title: str,
    duration_minutes: int,
    papers: list[dict],
    include_answers: bool = True,
) -> tuple[bytes, str]:
  """Build a Word-compatible (.doc) HTML bundle with embedded images and answer keys."""
  title_esc = html.escape(title or "Đề kiểm tra Vật lý")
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
              <strong>SỞ GD&amp;ĐT / TRƯỜNG THPT</strong><br/>
              <span>ĐỀ KIỂM TRA MÔN VẬT LÝ (SGK CÁNH DIỀU)</span><br/>
              <em>(Đề thi gồm {len(paper.get('questions', []))} câu trắc nghiệm)</em>
            </td>
            <td style="width:55%; text-align:center; vertical-align:top;">
              <strong>{title_esc}</strong><br/>
              <span>Thời gian làm bài: {int(duration_minutes or 45)} phút</span><br/>
              <span style="display:inline-block; border:1px solid #000; padding:2px 10px; margin-top:4px;"><strong>MÃ ĐỀ: {v_code}</strong></span>
            </td>
          </tr>
        </table>
        <p><strong>Họ và tên thí sinh:</strong> ..................................................... <strong>Lớp:</strong> ...................</p>
        <hr/>
        """
    )

    for q in paper.get("questions", []):
      q_txt = html.escape(str(q.get("question", "")))
      q_no = int(q.get("no", 1))
      src_lbl = html.escape(str(q.get("source", "")))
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
      opts_html = "".join(
          f'<div style="margin-left:16px;"><strong>{k}.</strong> {html.escape(str(v))}</div>'
          for k, v in opts.items()
      )
      body_chunks.append(
          f"""
          <div style="margin-bottom:12px;">
            <div><strong>Câu {q_no}:</strong> {q_txt} <span style="font-size:9.5pt; color:#555;">[{src_lbl}]</span></div>
            {imgs_html}
            {opts_html}
          </div>
          """
      )

  if include_answers and papers:
    body_chunks.append('<br clear="all" style="page-break-before:always" />')
    body_chunks.append(f"<h3>BẢNG ĐÁP ÁN TỔNG HỢP — {title_esc}</h3>")
    for paper in papers:
      v_code = html.escape(str(paper.get("variant_code", "101")))
      key_rows = paper.get("answer_key", [])
      cells = "".join(
          f'<td style="border:1px solid #333; padding:4px 7px; text-align:center;"><strong>Câu {k["no"]}</strong><br/>{html.escape(str(k["correct_answer"]))}</td>'
          for k in key_rows
      )
      body_chunks.append(
          f'<p><strong>Mã đề {v_code}:</strong></p>'
          f'<table style="border-collapse:collapse; margin-bottom:12px;"><tr>{cells}</tr></table>'
      )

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
