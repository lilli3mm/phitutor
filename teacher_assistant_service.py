"""Dịch vụ Trợ lý AI dành riêng cho Giáo viên (Router 2 tầng, 3 trụ cột cốt lõi).

Tách biệt hoàn toàn khỏi Chatbot Học sinh:
- Prompt riêng: prompts/teacher_assistant.md
- Lịch sử SQLite riêng: bảng teacher_ai_sessions (lọc theo owner_username)
- Câu hỏi thống kê thuần trả thẳng JSON/thẻ số liệu từ Python (~0,1s, không tốn API)
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
import re
import unicodedata

from quiz_service import _get_conn
from teacher_service import (
    _ensure_exam_submission_cols,
    _ensure_teacher_classes_table,
    _norm_class_key,
    _parse_exam_settings,
)

ALLOWED_INTENTS = (
    "guide",
    "stats_query",
    "compose_notice",
    "physics_question",
    "write_action",
    "out_of_scope",
)

WHITELIST_ACTIONS = {
    "goto_tab_1": "Đi tới 1. Lớp học →",
    "goto_tab_2": "Đi tới 2. Tạo đề →",
    "goto_tab_3": "Đi tới 3. Phòng thi →",
    "goto_tab_4": "Đi tới 4. Bảng điểm →",
    "filter_late": "Mở bộ lọc Nộp trễ →",
    "filter_unsubmitted": "Mở bộ lọc Chưa vào →",
    "open_export_excel": "Đi tới nút Xuất Excel →",
}

_PROMPT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "prompts", "teacher_assistant.md")


def _normalize_vi(text: str) -> str:
  raw = str(text or "").strip().lower()
  raw = unicodedata.normalize("NFD", raw)
  raw = "".join(ch for ch in raw if unicodedata.category(ch) != "Mn")
  return raw.replace("đ", "d")


def _ensure_teacher_ai_table(conn):
  conn.execute("""
      CREATE TABLE IF NOT EXISTS teacher_ai_sessions (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          owner_username TEXT NOT NULL,
          session_id TEXT NOT NULL DEFAULT 'default',
          messages_json TEXT NOT NULL DEFAULT '[]',
          updated_at TEXT NOT NULL
      )
  """)
  conn.execute("""
      CREATE UNIQUE INDEX IF NOT EXISTS idx_teacher_ai_owner_sess
      ON teacher_ai_sessions(owner_username, session_id)
  """)


def get_teacher_ai_history(owner_username: str, session_id: str = "default") -> list[dict]:
  owner = (owner_username or "").strip().lower()
  if not owner:
    return []
  sess = (session_id or "default").strip() or "default"
  with _get_conn() as conn:
    _ensure_teacher_ai_table(conn)
    row = conn.execute(
        "SELECT messages_json FROM teacher_ai_sessions WHERE owner_username = ? AND session_id = ?",
        (owner, sess),
    ).fetchone()
    if not row:
      return []
    try:
      msgs = json.loads(row["messages_json"] or "[]")
      return msgs if isinstance(msgs, list) else []
    except Exception:
      return []


def save_teacher_ai_messages(owner_username: str, new_msgs: list[dict], session_id: str = "default"):
  owner = (owner_username or "").strip().lower()
  if not owner:
    return
  sess = (session_id or "default").strip() or "default"
  now_iso = datetime.now(timezone.utc).isoformat()
  with _get_conn() as conn:
    _ensure_teacher_ai_table(conn)
    existing = []
    row = conn.execute(
        "SELECT messages_json FROM teacher_ai_sessions WHERE owner_username = ? AND session_id = ?",
        (owner, sess),
    ).fetchone()
    if row:
      try:
        parsed = json.loads(row["messages_json"] or "[]")
        if isinstance(parsed, list):
          existing = parsed
      except Exception:
        existing = []
    merged = (existing + list(new_msgs))[-40:]
    conn.execute(
        """
        INSERT INTO teacher_ai_sessions (owner_username, session_id, messages_json, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(owner_username, session_id) DO UPDATE SET
          messages_json = excluded.messages_json,
          updated_at = excluded.updated_at
        """,
        (owner, sess, json.dumps(merged, ensure_ascii=False), now_iso),
    )
    conn.commit()


def clear_teacher_ai_history(owner_username: str, session_id: str = "default"):
  owner = (owner_username or "").strip().lower()
  if not owner:
    return
  sess = (session_id or "default").strip() or "default"
  with _get_conn() as conn:
    _ensure_teacher_ai_table(conn)
    conn.execute(
        "DELETE FROM teacher_ai_sessions WHERE owner_username = ? AND session_id = ?",
        (owner, sess),
    )
    conn.commit()


def _load_owner_exams(conn, owner_username: str) -> list[dict]:
  owner = (owner_username or "").strip().lower()
  if not owner:
    return []
  rows = conn.execute(
      """
      SELECT exam_code_id, title, created_by, duration_minutes, config_json, papers_json, created_at, scores_released
      FROM teacher_exams
      WHERE LOWER(TRIM(created_by)) = ?
      ORDER BY created_at DESC LIMIT 30
      """,
      (owner,),
  ).fetchall()
  out = []
  for r in rows:
    settings = _parse_exam_settings(r["config_json"], r["scores_released"])
    if settings.get("is_archived"):
      continue
    out.append({
        "exam_code_id": r["exam_code_id"],
        "title": r["title"],
        "duration_minutes": r["duration_minutes"],
        "created_at": r["created_at"],
        "settings": settings,
    })
  return out


def _compute_exam_metrics(conn, exam_obj: dict, owner_username: str) -> dict:
  _ensure_teacher_classes_table(conn)
  _ensure_exam_submission_cols(conn)
  code = exam_obj["exam_code_id"]
  settings = exam_obj["settings"]
  aud_mode = settings.get("audience_mode") or "free"
  sub_rows = conn.execute(
      """
      SELECT student_name, student_class, COALESCE(student_uid, '') AS student_uid,
             status, score_10, details_json, submitted_at,
             COALESCE(is_late, 0) AS is_late,
             COALESCE(late_minutes, 0) AS late_minutes,
             COALESCE(student_class_text, '') AS student_class_text
      FROM exam_submissions
      WHERE exam_code_id = ?
      """,
      (code,),
  ).fetchall()

  submitted = [r for r in sub_rows if r["status"] == "submitted"]
  in_prog = [r for r in sub_rows if r["status"] == "in_progress"]
  late_list = [
      f"{r['student_name']} (trễ {max(1, int(r['late_minutes'] or 1))}p)"
      for r in submitted
      if int(r["is_late"] or 0) == 1
  ]
  scores = [float(r["score_10"]) for r in submitted if r["score_10"] is not None]
  avg_score = round(sum(scores) / len(scores), 2) if scores else None
  under_5 = [
      f"{r['student_name']} ({float(r['score_10']):.2f})"
      for r in submitted
      if r["score_10"] is not None and float(r["score_10"]) < 5.0
  ]

  not_submitted = []
  total_roster = len(submitted) + len(in_prog)
  if aud_mode in ("by_class", "selected"):
    target_classes = settings.get("class_ids") or ([settings.get("class_name")] if settings.get("class_name") else [])
    if target_classes:
      c_rows = conn.execute(
          "SELECT class_name, students_json FROM teacher_classes WHERE LOWER(TRIM(owner_username)) = ?",
          ((owner_username or "").strip().lower(),),
      ).fetchall()
      allowed_set = {str(x).strip() for x in (settings.get("allowed_students") or []) if str(x).strip()}
      seen_uids = {str(r["student_uid"] or "") for r in sub_rows if r["student_uid"]}
      seen_names = {_normalize_vi(r["student_name"] or "") for r in sub_rows if r["student_name"]}
      roster_cnt = 0
      for tc in target_classes:
        tk = _norm_class_key(tc)
        cm = next((c for c in c_rows if _norm_class_key(c["class_name"]) == tk), None)
        if not cm:
          continue
        try:
          stus = json.loads(cm["students_json"] or "[]")
        except Exception:
          stus = []
        for s in stus:
          if not isinstance(s, dict) or not s.get("student_name"):
            continue
          suid = str(s.get("student_uid") or "")
          sname = str(s.get("student_name") or "")
          if aud_mode == "selected" and allowed_set:
            if suid not in allowed_set and _normalize_vi(sname) not in {_normalize_vi(a) for a in allowed_set}:
              continue
          roster_cnt += 1
          if (suid and suid in seen_uids) or (_normalize_vi(sname) in seen_names):
            continue
          not_submitted.append(sname)
      if roster_cnt > 0:
        total_roster = roster_cnt

  # Phân tích Top 3 câu sai & phân bố A/B/C/D từ details_json
  q_stats: dict[int, dict] = {}
  for r in submitted:
    try:
      details = json.loads(r["details_json"] or "[]")
    except Exception:
      details = []
    if not isinstance(details, list):
      continue
    for d in details:
      if not isinstance(d, dict):
        continue
      qno = int(d.get("no") or 0)
      if qno <= 0:
        continue
      st = q_stats.setdefault(qno, {"total": 0, "wrong": 0, "choices": {"A": 0, "B": 0, "C": 0, "D": 0}})
      st["total"] += 1
      if not d.get("is_correct"):
        st["wrong"] += 1
      u_ans = str(d.get("user_answer") or "").strip().upper()
      if u_ans in st["choices"]:
        st["choices"][u_ans] += 1

  top_wrong = []
  for qno, st in sorted(q_stats.items(), key=lambda kv: (kv[1]["wrong"] / max(1, kv[1]["total"])), reverse=True)[:3]:
    tot = max(1, st["total"])
    pct_wrong = round(st["wrong"] * 100 / tot)
    dist_parts = [f"{k}: {round(st['choices'][k] * 100 / tot)}%" for k in ("A", "B", "C", "D")]
    top_wrong.append({
        "no": qno,
        "wrong_pct": pct_wrong,
        "dist": " · ".join(dist_parts),
    })

  return {
      "exam_code_id": code,
      "title": exam_obj["title"],
      "class_name": settings.get("class_name") or "",
      "assignment_mode": settings.get("assignment_mode") or "in_class",
      "audience_mode": aud_mode,
      "due_at": settings.get("due_at") or "",
      "allow_late": bool(settings.get("allow_late", True)),
      "total_roster": total_roster,
      "submitted_count": len(submitted),
      "in_progress_count": len(in_prog),
      "late_count": len(late_list),
      "not_started_count": len(not_submitted),
      "avg_score": avg_score,
      "under_5_count": len(under_5),
      "under_5_students": under_5[:15],
      "late_students": late_list[:15],
      "not_submitted_students": not_submitted[:20],
      "top_wrong": top_wrong,
      "q_stats": q_stats,
  }


def _route_tier2_llm(query: str, active_tab: str, exam_label: str, history: list[dict]) -> dict | None:
  api_key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
  if not api_key:
    return None
  try:
    from google import genai
    client = genai.Client(api_key=api_key)
    hist_txt = "\n".join(f"{m.get('role')}: {str(m.get('content',''))[:160]}" for m in (history or [])[-3:])
    router_prompt = (
        "Phân loại ý định câu hỏi của Giáo viên PhiTutor. Chỉ trả về đúng 1 JSON hợp lệ:\n"
        '{"intents": ["guide"|"stats_query"|"compose_notice"|"physics_question"|"write_action"|"out_of_scope"], "needs_clarification": false}\n'
        "Quy tắc: tối đa 2 intent nếu là câu ghép; chuẩn hóa tiếng Việt không dấu/viết tắt (chua nop, tre, duoi 5, kt, btvn, tb).\n"
        f"Tab đang đứng: {active_tab}\nBài đang chọn: {exam_label or 'Chưa chọn'}\nLịch sử gần nhất:\n{hist_txt}\nCâu hỏi: {query}"
    )
    resp = client.models.generate_content(model="gemini-2.5-flash", contents=router_prompt)
    raw = (getattr(resp, "text", None) or "").strip()
    m = re.search(r"\{[\s\S]*\}", raw)
    if not m:
      return None
    parsed = json.loads(m.group(0))
    intents = [i for i in (parsed.get("intents") or []) if i in ALLOWED_INTENTS][:2]
    if not intents:
      return None
    return {
        "intents": intents,
        "needs_clarification": bool(parsed.get("needs_clarification", False)),
    }
  except Exception:
    return None


def _make_action(action_key: str) -> dict | None:
  if action_key not in WHITELIST_ACTIONS:
    return None
  return {"action_key": action_key, "label": WHITELIST_ACTIONS[action_key]}


def handle_teacher_assistant_query(
    owner_username: str,
    query_txt: str,
    active_tab: str = "room",
    active_exam_code: str = "",
    active_class: str = "",
    preset_intent: str = "",
    session_id: str = "default",
    base_origin: str = "",
) -> dict:
  owner = (owner_username or "").strip().lower()
  if not owner:
    return {"status": "error", "code": 401, "message": "Chưa xác thực tài khoản giáo viên."}

  q_clean = (query_txt or "").strip()
  if not q_clean:
    return {"status": "error", "code": 400, "message": "Vui lòng nhập nội dung câu hỏi."}

  q_low = _normalize_vi(q_clean)
  history = get_teacher_ai_history(owner, session_id=session_id)

  with _get_conn() as conn:
    exams = _load_owner_exams(conn, owner)
    target_exam = None
    if active_exam_code:
      target_exam = next((e for e in exams if e["exam_code_id"] == active_exam_code.strip().upper()), None)
    if not target_exam and exams and active_tab in ("room", "results"):
      target_exam = exams[0]

    # Tầng 1: Luật cứng siêu nhanh (0 tốn API)
    intents: list[str] = []
    needs_clarification = False

    if preset_intent in ALLOWED_INTENTS:
      intents = [preset_intent]
    elif re.search(r"(sua diem|xoa lop|dong phong|mo phong|gia han|tao cau hoi|doi dap an|chinh diem|xoa bai)", q_low):
      intents = ["write_action"]
    elif ("vi sao" in q_low and "sai nhieu" in q_low and "cau" in q_low):
      intents = ["stats_query"]
    elif re.search(r"(giai giup|giai bai|dinh luat|cong thuc|dap an cau|giai thich ly thuyet|bai tap vat l)", q_low) and "tao de" not in q_low:
      intents = ["physics_question"]
    else:
      want_stats = bool(re.search(r"(chua nop|chua lam|thieu bai|nop tre|tre|muon|qua han|duoi 5|duoi tb|kem|top 3|sai nhieu|bao nhieu em|si so|diem tb)", q_low))
      want_notice = bool(re.search(r"(zalo|tin nhan|nhac han|soan tin|giao bai|thong bao)", q_low))
      if want_stats:
        intents.append("stats_query")
      if want_notice:
        intents.append("compose_notice")
      if not intents and re.search(r"(excel|nhap lop|ho ten|roi tab|rot mang|tai lai|chuong|chu de|dai cau|dao dap an|xuat|huong dan|tao de|phong thi|bang diem)", q_low):
        intents = ["guide"]

      # Hỏi nối tiếp thiếu ngữ cảnh (từ Tab 1 hoặc chưa chọn bài khi có >=2 bài)
      if active_tab in ("classes", "compose") and re.search(r"(bai kia|bai do|sao roi|tinh hinh bai)", q_low):
        if len(exams) >= 2:
          needs_clarification = True
          intents = ["stats_query"]
        elif len(exams) == 1:
          target_exam = exams[0]
          intents = ["stats_query"]

    # Tầng 2: Nếu Tầng 1 chưa khớp -> gọi LLM Router JSON
    if not intents and not needs_clarification:
      ex_lbl = f"{target_exam['exam_code_id']} - {target_exam['title']}" if target_exam else ""
      t2 = _route_tier2_llm(q_clean, active_tab, ex_lbl, history)
      if t2:
        intents = t2["intents"]
        needs_clarification = t2["needs_clarification"]
      else:
        intents = ["guide"]

    if ("stats_query" in intents or "compose_notice" in intents) and not target_exam and len(exams) >= 2:
      needs_clarification = True

    cards: list[dict] = []
    actions: list[dict] = []
    reply_parts: list[str] = []

    if needs_clarification and exams:
      reply_parts.append("Thầy/Cô đang muốn xem số liệu hoặc soạn tin cho bài nào dưới đây?")
      resp = {
          "status": "ok",
          "intents": intents,
          "needs_clarification": True,
          "clarification_exams": [
              {"exam_code_id": e["exam_code_id"], "title": e["title"], "class_name": e["settings"].get("class_name") or ""}
              for e in exams[:4]
          ],
          "reply": "\n".join(reply_parts),
          "cards": [],
          "actions": [],
      }
      save_teacher_ai_messages(owner, [{"role": "user", "content": q_clean}, {"role": "assistant", "content": resp["reply"]}], session_id=session_id)
      return resp

    metrics = _compute_exam_metrics(conn, target_exam, owner) if target_exam else None

    for it in intents[:2]:
      if it == "write_action":
        reply_parts.append(
            "Em chỉ hỗ trợ hướng dẫn, đọc số liệu thật và soạn thông báo (không tự sửa điểm, đóng/mở phòng hay tạo câu hỏi mới thay Thầy/Cô). "
            "Thầy/Cô vui lòng bấm trực tiếp nút thao tác trên tab 3. Phòng thi hoặc 4. Bảng điểm."
        )
        act = _make_action("goto_tab_3")
        if act:
          actions.append(act)
      elif it == "physics_question":
        reply_parts.append(
            "Em xin phép không giải bài, không giảng sâu lý thuyết hay đưa đáp án Vật lí tại Trợ lý Giáo viên. "
            "Thầy/Cô có thể tra câu hỏi có sẵn trong kho tại 2. Tạo đề hoặc xem phía Học sinh (PhiTutor)."
        )
        act = _make_action("goto_tab_2")
        if act:
          actions.append(act)
      elif it == "out_of_scope":
        reply_parts.append(
            "Em hỗ trợ 3 việc chính cho Giáo viên: (1) Hướng dẫn thao tác PhiTutor, (2) Tóm tắt số liệu phòng thi & bảng điểm, và (3) Soạn thông báo giao bài / nhắc hạn."
        )
      elif it == "stats_query":
        if not metrics:
          reply_parts.append("Hiện Thầy/Cô chưa có phòng thi nào được tạo để thống kê số liệu.")
          act = _make_action("goto_tab_2")
          if act:
            actions.append(act)
        elif metrics["submitted_count"] == 0 and metrics["not_started_count"] == 0:
          cards.append({
              "type": "data_card",
              "source": f"{metrics['title']} ({metrics['exam_code_id']})",
              "title": "Chưa có bài nộp nào",
              "lines": [f"Phòng {metrics['exam_code_id']} hiện có 0 bài nộp và {metrics['in_progress_count']} lượt đang làm."],
          })
          reply_parts.append("Chưa có bài nộp nào.")
        elif "vi sao" in q_low and "sai nhieu" in q_low:
          m_q = re.search(r"cau\s+(\d+)", q_low)
          qno = int(m_q.group(1)) if m_q else (metrics["top_wrong"][0]["no"] if metrics["top_wrong"] else 0)
          st = metrics["q_stats"].get(qno)
          if st and st["total"] > 0:
            tot = st["total"]
            dist_txt = " · ".join(f"{k}: {round(st['choices'][k] * 100 / tot)}%" for k in ("A", "B", "C", "D"))
            pct_w = round(st["wrong"] * 100 / tot)
            cards.append({
                "type": "data_card",
                "source": f"{metrics['title']} ({metrics['exam_code_id']})",
                "title": f"Phân bố học sinh chọn đáp án — Câu {qno} ({pct_w}% sai)",
                "lines": [dist_txt],
            })
            reply_parts.append(f"Thống kê phân bố chọn A/B/C/D Câu {qno} của lớp (dựa trên {tot} bài đã nộp):")
          else:
            reply_parts.append(f"Chưa có dữ liệu trả lời cho Câu {qno} trong phòng {metrics['exam_code_id']}.")
        elif "top 3" in q_low or ("sai nhieu" in q_low):
          avg_txt = f"{metrics['avg_score']:.2f}".replace(".", ",") if metrics["avg_score"] is not None else "—"
          lines = [f"Câu {w['no']}: {w['wrong_pct']}% sai ({w['dist']})" for w in metrics["top_wrong"]]
          cards.append({
              "type": "data_card",
              "source": f"{metrics['title']} ({metrics['exam_code_id']})",
              "title": f"Top 3 câu sai nhiều nhất (Điểm TB: {avg_txt})",
              "lines": lines or ["Chưa đủ dữ liệu câu sai."],
          })
          reply_parts.append(f"Số liệu tổng hợp từ {metrics['submitted_count']} bài đã nộp:")
          act = _make_action("goto_tab_4")
          if act:
            actions.append(act)
        else:
          avg_txt = f"{metrics['avg_score']:.2f}".replace(".", ",") if metrics["avg_score"] is not None else "—"
          lines = [
              f"Đã nộp: {metrics['submitted_count']} · Nộp trễ: {metrics['late_count']} · Đang làm: {metrics['in_progress_count']}"
              + (f" · Chưa vào: {metrics['not_started_count']}" if metrics["audience_mode"] != "free" else ""),
              f"Điểm TB: {avg_txt} · Dưới 5 điểm: {metrics['under_5_count']} em"
              + (f" ({', '.join(metrics['under_5_students'][:6])})" if metrics["under_5_students"] else ""),
          ]
          if metrics["late_students"]:
            lines.append("Nộp trễ: " + ", ".join(metrics["late_students"][:8]))
          if metrics["audience_mode"] != "free" and metrics["not_submitted_students"]:
            lines.append("Chưa nộp: " + ", ".join(metrics["not_submitted_students"][:10]))
          cards.append({
              "type": "data_card",
              "source": f"{metrics['title']} ({metrics['exam_code_id']})",
              "title": "Thống kê phòng thi (Python SQLite)",
              "lines": lines,
          })
          reply_parts.append(f"Số liệu thực tế của bài {metrics['title']}:")
          if metrics["late_count"] > 0:
            act_l = _make_action("filter_late")
            if act_l:
              actions.append(act_l)
          if metrics["audience_mode"] != "free" and metrics["not_started_count"] > 0:
            act_u = _make_action("filter_unsubmitted")
            if act_u:
              actions.append(act_u)
      elif it == "compose_notice":
        if not metrics:
          reply_parts.append("Hiện chưa có phòng thi nào để ghép mã phòng và link. Thầy/Cô hãy tạo phòng ở Tab 2 trước.")
          act = _make_action("goto_tab_2")
          if act:
            actions.append(act)
        else:
          origin_clean = (base_origin or "http://127.0.0.1:8000").rstrip("/")
          link = f"{origin_clean}/exam/{metrics['exam_code_id']}"
          cls_txt = f" lớp {metrics['class_name']}" if metrics["class_name"] else ""
          due_txt = metrics["due_at"].replace("T", " ") if metrics["due_at"] else "Theo thời gian trên lớp"
          late_rule = "Cho phép nộp trễ (hệ thống gắn nhãn Nộp trễ)." if metrics["allow_late"] else "Không nhận bài sau hạn nộp."
          zalo_text = (
              f"Chào các em{cls_txt},\n"
              f"Thầy/Cô giao bài \"{metrics['title']}\".\n"
              f"• Mã phòng: {metrics['exam_code_id']}\n"
              f"• Link làm bài: {link}\n"
              f"• Hạn nộp: {due_txt} ({late_rule})\n"
              f"Các em hoàn thành đúng hạn nhé!"
          )
          cards.append({
              "type": "zalo_notice",
              "source": f"{metrics['title']} ({metrics['exam_code_id']})",
              "text": zalo_text,
          })
          reply_parts.append("Mẫu thông báo gửi nhóm lớp (bấm Sao chép để dán vào Zalo):")
      elif it == "guide":
        if "excel" in q_low and "xuat" not in q_low:
          reply_parts.append(
              "1. Vào 1. Lớp học → bấm '+ Tạo lớp / Nhập Excel'.\n"
              "2. Nếu file báo thiếu Họ tên, chọn lại đúng cột ở dòng tiêu đề xem trước.\n"
              "3. Sửa tên học sinh không làm mất điểm cũ vì hệ thống giữ mã học sinh ổn định."
          )
          act = _make_action("goto_tab_1")
          if act:
            actions.append(act)
        elif "xuat excel" in q_low or "bang diem" in q_low:
          reply_parts.append(
              "Ở 4. Bảng điểm, Thầy/Cô chọn lớp và bài cần xuất rồi bấm 'Xuất Excel (.xlsx)' — file tự động kèm cột Trạng thái nộp (Đúng hạn / Nộp trễ)."
          )
          act = _make_action("open_export_excel")
          if act:
            actions.append(act)
        elif "roi tab" in q_low or "rot mang" in q_low:
          reply_parts.append(
              "• Rời tab: ghi nhận khi học sinh chuyển sang cửa sổ/ứng dụng khác.\n"
              "• Rớt mạng: mất kết nối tạm thời; bài làm đã lưu nháp và học sinh vào lại link để làm tiếp nếu chưa hết giờ."
          )
          act = _make_action("goto_tab_3")
          if act:
            actions.append(act)
        else:
          reply_parts.append(
              "Ở 2. Tạo đề: Bước 1 chọn Khối lớp, Chương/Chủ đề và Bài học; Bước 2 tích dạng câu hỏi và mức độ (Theo số lượng hoặc Theo dải câu); Bước 3 xem trước rồi bấm 'Tạo phòng thi →'."
          )
          act = _make_action("goto_tab_2")
          if act:
            actions.append(act)

    final_reply = "\n".join(reply_parts) or "Em sẵn sàng hỗ trợ Thầy/Cô."
    resp = {
        "status": "ok",
        "intents": intents,
        "needs_clarification": False,
        "clarification_exams": [],
        "reply": final_reply,
        "cards": cards,
        "actions": actions,
    }
    save_teacher_ai_messages(
        owner,
        [
            {"role": "user", "content": q_clean},
            {"role": "assistant", "content": final_reply, "cards": cards, "actions": actions},
        ],
        session_id=session_id,
    )
    return resp
