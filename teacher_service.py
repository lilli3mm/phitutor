import base64
from datetime import datetime, timezone
import html
import json
import os
import random
import re
import secrets
import threading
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
    q_ch_n = _norm_text(q.get("chuong", ""))
    q_bai_n = _norm_text(q.get("bai", ""))
    if "mo dau" in q_ch_n or "mo dau" in q_bai_n:
      continue
    if dang_c not in ("all", "tất cả", "tat_ca", "mixed"):
      if (q.get("dang_cau_hoi") or "trac_nghiem").lower() != dang_c:
        continue
    if lop_c and lop_c.lower() not in ("all", "tất cả"):
      if str(q.get("lop", "")).strip() != lop_c:
        continue
    if chuong_n and chuong_n not in ("all", "tat ca"):
      q_src_n = _norm_text(q.get("source", ""))
      if chuong_n not in q_ch_n and chuong_n not in q_src_n:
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
  dang_cau_hoi = str(config.get("dang_cau_hoi") or "trac_nghiem").strip().lower()
  shuffle_questions = bool(config.get("shuffle_questions", True))
  shuffle_options = bool(config.get("shuffle_options", True))
  include_answers = bool(config.get("include_answers", True))

  if dang_cau_hoi == "mixed":
    mc = config.get("mixed_counts") if isinstance(config.get("mixed_counts"), dict) else {}
    n_tn = max(0, int(mc.get("trac_nghiem") if mc.get("trac_nghiem") is not None else max(1, so_cau - 4)))
    n_ds = max(0, int(mc.get("dung_sai") if mc.get("dung_sai") is not None else min(2, max(0, so_cau - n_tn))))
    n_tln = max(0, int(mc.get("tra_loi_ngan") if mc.get("tra_loi_ngan") is not None else max(0, so_cau - n_tn - n_ds)))
    if (n_tn + n_ds + n_tln) <= 0:
      n_tn = so_cau

    chosen_parts = []
    total_pool = 0
    for fmt_key, cnt_req in (("trac_nghiem", n_tn), ("dung_sai", n_ds), ("tra_loi_ngan", n_tln)):
      if cnt_req <= 0:
        continue
      sub_pool = _filter_teacher_pool(
          lop=lop, chuong=chuong, bai=bai, bais=raw_bais,
          only_with_images=only_with_images, dang_cau_hoi=fmt_key,
      )
      total_pool += len(sub_pool)
      if sub_pool:
        sub_chosen, _ = _select_questions_by_matrix(
            sub_pool, so_cau=cnt_req, nb_pct=nb_pct, th_pct=th_pct, vd_pct=vd_pct,
        )
        chosen_parts.extend(sub_chosen)
    if not chosen_parts:
      return {
          "status": "empty",
          "message": "Không tìm thấy câu hỏi phù hợp trong bộ lọc đã chọn.",
          "papers": [],
          "matrix_summary": {"pool_available": 0, "selected_count": 0},
      }
    chosen = chosen_parts
    matrix_summary = {
        "pool_available": total_pool,
        "selected_count": len(chosen),
        "with_images_count": sum(1 for x in chosen if x.get("images")),
    }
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
  room_status = str(cfg.get("room_status") or "open").strip().lower()
  if room_status not in ("open", "waiting"):
    room_status = "open"
  scheduled_start_at = str(cfg.get("scheduled_start_at") or "").strip()
  is_waiting = room_status == "waiting"
  if not is_waiting and scheduled_start_at:
    try:
      dt_str = scheduled_start_at
      if len(dt_str) == 16 and "T" in dt_str:
        dt_str += ":00+07:00"
      elif "Z" not in dt_str and "+" not in dt_str[10:]:
        dt_str += "+07:00"
      sched_dt = datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
      if datetime.now(timezone.utc) < sched_dt.astimezone(timezone.utc):
        is_waiting = True
    except Exception:
      pass
  return {
      "show_score_mode": mode,
      "scores_released": released,
      "effective_score_mode": "score_and_answers" if released else mode,
      "require_sbd": bool(cfg.get("require_sbd", True)),
      "random_variant": bool(cfg.get("random_variant", True)),
      "auto_submit_on_timeout": bool(cfg.get("auto_submit_on_timeout", True)),
      "room_status": room_status,
      "scheduled_start_at": scheduled_start_at,
      "is_waiting_room": is_waiting,
  }


def set_teacher_exam_room_status(exam_code_id: str, room_status: str = "open", scheduled_start_at: str = "") -> dict:
  init_sqlite()
  code = (exam_code_id or "").strip().upper()
  rs = "waiting" if str(room_status or "").strip().lower() == "waiting" else "open"
  sched = str(scheduled_start_at or "").strip()
  with _get_conn() as conn:
    row = conn.execute("SELECT config_json FROM teacher_exams WHERE exam_code_id = ?", (code,)).fetchone()
    if not row:
      return {"status": "error", "code": 404, "message": f"Không tìm thấy phòng thi '{code}'."}
    try:
      cfg = json.loads(row["config_json"] or "{}")
    except Exception:
      cfg = {}
    cfg["room_status"] = rs
    if rs == "open" and not sched:
      cfg["scheduled_start_at"] = ""
    elif sched:
      cfg["scheduled_start_at"] = sched
    conn.execute("UPDATE teacher_exams SET config_json = ? WHERE exam_code_id = ?", (json.dumps(cfg, ensure_ascii=False), code))
    conn.commit()
  return {
      "status": "ok",
      "exam_code_id": code,
      "room_status": rs,
      "message": "Đã mở phòng thi cho học sinh vào làm bài." if rs == "open" else "Đã chuyển phòng thi sang trạng thái Chờ.",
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
  if settings.get("is_waiting_room"):
    return {
        "status": "waiting",
        "code": 403,
        "message": "Bài kiểm tra chưa bắt đầu — Vui lòng chờ giáo viên mở phòng thi.",
    }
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
            details_json = ?, submitted_at = ?, tab_leave_count = ?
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
        UNIQUE(owner_username, class_name)
      )
      """
  )


def _norm_class_key(class_name: str) -> str:
  return re.sub(r"\s+", "", str(class_name or "").strip()).upper()


def _parse_roster_input(students_input) -> list[dict]:
  """Parse danh sách học sinh từ list dict hoặc chuỗi dán từ Excel."""
  parsed: list[dict] = []
  seen_keys: set[str] = set()

  def _add_item(sbd_val: str, name_val: str, note_val: str = ""):
    sbd = re.sub(r"\s+", " ", str(sbd_val or "").strip())
    name = re.sub(r"\s+", " ", str(name_val or "").strip())
    note = re.sub(r"\s+", " ", str(note_val or "").strip())
    if not name:
      return
    name_l = name.lower()
    sbd_l = sbd.lower()
    if name_l in ("họ và tên", "ho va ten", "họ tên", "ho ten", "ten", "name"):
      return
    if sbd_l in ("sbd", "stt", "mã hs", "ma hs") and len(name) < 20 and "tên" in name_l:
      return
    dedupe_key = f"sbd:{sbd_l}" if sbd_l else f"name:{_norm_text(name)}"
    if dedupe_key in seen_keys:
      return
    seen_keys.add(dedupe_key)
    parsed.append({"sbd": sbd, "student_name": name, "note": note})

  if isinstance(students_input, list):
    for item in students_input:
      if isinstance(item, dict):
        _add_item(
            item.get("sbd") or item.get("student_sbd") or "",
            item.get("student_name") or item.get("name") or item.get("ho_ten") or "",
            item.get("note") or item.get("ghi_chu") or "",
        )
      elif isinstance(item, str) and item.strip():
        for row in _parse_roster_input(item):
          _add_item(row["sbd"], row["student_name"], row.get("note", ""))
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
      # Dạng: STT | SBD | Họ và tên
      _add_item(parts[1], parts[2])
    elif len(parts) >= 2:
      _add_item(parts[0], parts[1])
    elif len(parts) == 1:
      _add_item("", parts[0])
  return parsed


def parse_teacher_class_excel(file_bytes: bytes, filename: str = "") -> dict:
  """Đọc danh sách lớp từ file .xlsx / .xls / .csv, tự nhận diện SBD, Họ và tên, Ghi chú."""
  if not file_bytes:
    return {"status": "error", "code": 400, "message": "Tệp tải lên đang trống."}
  ext = os.path.splitext(str(filename or "").strip().lower())[1]
  rows: list[list[str]] = []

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
    for r in csv.reader(io.StringIO(text), delimiter=delim):
      rows.append([str(c or "").strip() for c in r])
  elif ext in (".xlsx", ".xlsm", ".xltx"):
    try:
      import openpyxl
      wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True, read_only=True)
      ws = wb.active
      for r in ws.iter_rows(values_only=True):
        rows.append([str(c if c is not None else "").strip() for c in r])
      wb.close()
    except Exception as e:
      return {"status": "error", "code": 400, "message": f"Không đọc được tệp Excel (.xlsx): {e}"}
  elif ext == ".xls":
    try:
      import pandas as pd
      df = pd.read_excel(io.BytesIO(file_bytes), dtype=str).fillna("")
      rows.append([str(c).strip() for c in df.columns.tolist()])
      for _, r in df.iterrows():
        rows.append([str(v).strip() for v in r.tolist()])
    except Exception as e:
      return {"status": "error", "code": 400, "message": f"Không đọc được tệp .xls (vui lòng lưu dạng .xlsx hoặc .csv): {e}"}
  else:
    return {"status": "error", "code": 400, "message": "Chỉ hỗ trợ tệp .xlsx, .xls hoặc .csv."}

  rows = [r for r in rows if any(cell.strip() for cell in r)]
  if not rows:
    return {"status": "error", "code": 400, "message": "Không tìm thấy dữ liệu học sinh trong tệp."}

  def _norm_hdr(s: str) -> str:
    return _norm_text(s)

  header_idx = -1
  sbd_col = -1
  name_col = -1
  first_name_col = -1
  last_name_col = -1
  note_col = -1

  for idx, r in enumerate(rows[:5]):
    hdrs = [_norm_hdr(c) for c in r]
    tmp_sbd = tmp_name = tmp_fn = tmp_ln = tmp_note = -1
    for ci, h in enumerate(hdrs):
      if not h:
        continue
      if tmp_sbd < 0 and h in ("sbd", "so bao danh", "ma hs", "ma hoc sinh", "so bd"):
        tmp_sbd = ci
      elif tmp_name < 0 and h in ("ho va ten", "ho ten", "ho & ten", "hoc sinh", "ten hoc sinh", "name", "full name"):
        tmp_name = ci
      elif tmp_ln < 0 and h in ("ho", "ho dem", "ho lot"):
        tmp_ln = ci
      elif tmp_fn < 0 and h in ("ten", "first name"):
        tmp_fn = ci
      elif tmp_note < 0 and h in ("ghi chu", "note", "notes", "chu thich"):
        tmp_note = ci
    if tmp_name >= 0 or (tmp_ln >= 0 and tmp_fn >= 0):
      header_idx = idx
      sbd_col, name_col, first_name_col, last_name_col, note_col = tmp_sbd, tmp_name, tmp_fn, tmp_ln, tmp_note
      break

  data_rows = rows[header_idx + 1:] if header_idx >= 0 else rows
  students: list[dict] = []
  auto_idx = 1
  for r in data_rows:
    def _cell(col_i: int) -> str:
      return r[col_i].strip() if 0 <= col_i < len(r) else ""

    if header_idx >= 0:
      if name_col >= 0:
        stu_name = _cell(name_col)
      else:
        stu_name = f"{_cell(last_name_col)} {_cell(first_name_col)}".strip()
      stu_sbd = _cell(sbd_col)
      stu_note = _cell(note_col)
    else:
      non_empty = [c for c in r if c.strip()]
      if not non_empty:
        continue
      if len(non_empty) == 1:
        stu_sbd, stu_name, stu_note = "", non_empty[0], ""
      elif len(non_empty) == 2:
        if non_empty[0].isdigit() or len(non_empty[0]) <= 8:
          stu_sbd, stu_name, stu_note = non_empty[0], non_empty[1], ""
        else:
          stu_sbd, stu_name, stu_note = "", non_empty[0], non_empty[1]
      else:
        if non_empty[0].isdigit() and len(non_empty[0]) <= 3 and not non_empty[1].isdigit() and len(non_empty[1]) > 8:
          stu_sbd, stu_name, stu_note = "", non_empty[1], non_empty[2] if len(non_empty) > 2 else ""
        elif non_empty[0].isdigit() and len(non_empty[0]) <= 3:
          stu_sbd, stu_name, stu_note = non_empty[1], non_empty[2], non_empty[3] if len(non_empty) > 3 else ""
        else:
          stu_sbd, stu_name, stu_note = non_empty[0], non_empty[1], non_empty[2]

    stu_name = re.sub(r"\s+", " ", stu_name).strip()
    if not stu_name or _norm_hdr(stu_name) in ("ho va ten", "ho ten", "ten"):
      continue
    if not stu_sbd:
      stu_sbd = f"{auto_idx:03d}"
    auto_idx += 1
    students.append({
        "sbd": stu_sbd,
        "student_name": stu_name,
        "note": re.sub(r"\s+", " ", stu_note).strip(),
    })

  if not students:
    return {"status": "error", "code": 400, "message": "Không trích xuất được học sinh hợp lệ từ tệp."}
  return {
      "status": "ok",
      "students": students,
      "count": len(students),
      "message": f"Đã đọc {len(students)} học sinh từ tệp.",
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
          "SELECT id, owner_username, class_name, students_json, student_count, updated_at FROM teacher_classes ORDER BY class_name ASC"
      ).fetchall()
    else:
      rows = conn.execute(
          "SELECT id, owner_username, class_name, students_json, student_count, updated_at FROM teacher_classes WHERE LOWER(TRIM(owner_username)) = ? ORDER BY class_name ASC",
          (owner,),
      ).fetchall()
  classes = []
  for r in rows:
    try:
      students = json.loads(r["students_json"] or "[]")
    except Exception:
      students = []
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
) -> dict:
  init_sqlite()
  cls_clean = re.sub(r"\s+", " ", str(class_name or "").strip())
  if not cls_clean:
    return {"status": "error", "code": 400, "message": "Vui lòng nhập tên lớp (ví dụ: 10A1)."}
  owner = str(created_by or "giaovien").strip().lower() or "giaovien"
  students = _parse_roster_input(students_input)
  if not students and (expected_count is None or int(expected_count or 0) <= 0):
    return {
        "status": "error",
        "code": 400,
        "message": "Vui lòng nhập danh sách học sinh (SBD, Họ và tên) hoặc sĩ số hợp lệ.",
    }
  cnt = len(students) if students else max(0, int(expected_count or 0))
  if expected_count is not None and int(expected_count or 0) > len(students) and students:
    cnt = int(expected_count)
  now_iso = datetime.now(timezone.utc).isoformat()
  with _get_conn() as conn:
    _ensure_teacher_classes_table(conn)
    existing = conn.execute(
        "SELECT id, class_name FROM teacher_classes WHERE LOWER(TRIM(owner_username)) = ?",
        (owner,),
    ).fetchall()
    target_key = _norm_class_key(cls_clean)
    matched_name = next((r["class_name"] for r in existing if _norm_class_key(r["class_name"]) == target_key), cls_clean)
    conn.execute(
        """
        INSERT INTO teacher_classes (owner_username, class_name, students_json, student_count, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(owner_username, class_name) DO UPDATE SET
          students_json = excluded.students_json,
          student_count = excluded.student_count,
          updated_at = excluded.updated_at
        """,
        (owner, matched_name, json.dumps(students, ensure_ascii=False), cnt, now_iso),
    )
    conn.commit()
  return {
      "status": "ok",
      "class_name": matched_name,
      "student_count": cnt,
      "students": students,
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
  """Gộp trùng nhiều lượt vào phòng thi của cùng 1 học sinh (ưu tiên đã nộp, điểm cao nhất/mới nhất)."""
  best_by_key: dict[tuple[str, str], dict] = {}
  order_keys: list[tuple[str, str]] = []

  def _rank_tuple(item: dict):
    is_done = 1 if item.get("status") != "in_progress" else 0
    try:
      sc = float(item.get("score_10") or 0.0) if is_done else -1.0
    except Exception:
      sc = -1.0
    dt_str = str(item.get("submitted_at") or item.get("started_at") or "")
    row_id = int(item.get("id") or 0)
    return (is_done, sc, dt_str, row_id)

  for s in subs:
    ec = str(s.get("exam_code_id") or "").strip().upper()
    cls_k = _norm_class_key(s.get("student_class") or "")
    sbd_k = re.sub(r"\s+", "", str(s.get("student_sbd") or "").strip()).lower()
    name_k = _norm_text(s.get("student_name") or "")
    stu_k = f"{cls_k}|sbd:{sbd_k}" if sbd_k else f"{cls_k}|name:{name_k}"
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
    if is_admin:
      exam_rows = conn.execute(
          "SELECT exam_code_id, title, created_by, duration_minutes, webhook_url, config_json, papers_json, created_at, scores_released FROM teacher_exams ORDER BY created_at DESC LIMIT ?",
          (limit,),
      ).fetchall()
      counts_rows = conn.execute(
          "SELECT exam_code_id, status, COUNT(*) AS cnt FROM exam_submissions GROUP BY exam_code_id, status"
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
          WHERE LOWER(TRIM(e.created_by)) = ?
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
                   s.score_10, s.correct_count, s.total_questions, s.started_at, s.submitted_at,
                   COALESCE(s.tab_leave_count, 0) AS tab_leave_count
            FROM exam_submissions s
            LEFT JOIN teacher_exams e ON s.exam_code_id = e.exam_code_id
            WHERE s.exam_code_id = ?
            ORDER BY s.id DESC LIMIT 500
            """,
            (filter_code,),
        ).fetchall()
      else:
        sub_rows = conn.execute(
            """
            SELECT s.id, s.exam_code_id, e.title AS exam_title, s.variant_code,
                   s.student_name, s.student_class, s.student_sbd, s.status,
                   s.score_10, s.correct_count, s.total_questions, s.started_at, s.submitted_at,
                   COALESCE(s.tab_leave_count, 0) AS tab_leave_count
            FROM exam_submissions s
            LEFT JOIN teacher_exams e ON s.exam_code_id = e.exam_code_id
            ORDER BY s.id DESC LIMIT 500
            """
        ).fetchall()
    else:
      if filter_code:
        sub_rows = conn.execute(
            """
            SELECT s.id, s.exam_code_id, e.title AS exam_title, s.variant_code,
                   s.student_name, s.student_class, s.student_sbd, s.status,
                   s.score_10, s.correct_count, s.total_questions, s.started_at, s.submitted_at,
                   COALESCE(s.tab_leave_count, 0) AS tab_leave_count
            FROM exam_submissions s
            INNER JOIN teacher_exams e ON s.exam_code_id = e.exam_code_id
            WHERE LOWER(TRIM(e.created_by)) = ? AND s.exam_code_id = ?
            ORDER BY s.id DESC LIMIT 500
            """,
            (owner, filter_code),
        ).fetchall()
      else:
        sub_rows = conn.execute(
            """
            SELECT s.id, s.exam_code_id, e.title AS exam_title, s.variant_code,
                   s.student_name, s.student_class, s.student_sbd, s.status,
                   s.score_10, s.correct_count, s.total_questions, s.started_at, s.submitted_at,
                   COALESCE(s.tab_leave_count, 0) AS tab_leave_count
            FROM exam_submissions s
            INNER JOIN teacher_exams e ON s.exam_code_id = e.exam_code_id
            WHERE LOWER(TRIM(e.created_by)) = ?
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
    is_done = s.get("status") != "in_progress"
    s["status"] = "submitted" if is_done else "in_progress"
    s["tab_leave_count"] = int(s.get("tab_leave_count") or 0)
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
      st_label = "Đã nộp"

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
  clean = {
      "salutation": str(profile.get("salutation") or "Thầy").strip() or "Thầy",
      "full_name": str(profile.get("full_name") or "").strip(),
      "age_group": str(profile.get("age_group") or "35_45").strip(),
      "teaching_level": str(profile.get("teaching_level") or "thpt").strip(),
      "default_grade": str(profile.get("default_grade") or "10").strip(),
      "department": str(profile.get("department") or "").strip(),
      "school_name": str(profile.get("school_name") or "").strip(),
      "theme": "dark" if str(profile.get("theme") or "").strip() == "dark" else "light",
      "font_size": "large" if str(profile.get("font_size") or "").strip() == "large" else "standard",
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
        <p><strong>Họ và tên thí sinh:</strong> .......................................... <strong>Lớp:</strong> .............. <strong>SBD:</strong> ..............</p>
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
          <div style="margin-bottom:12px;">
            <div><strong>Câu {q_no}:</strong> {q_txt}</div>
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
