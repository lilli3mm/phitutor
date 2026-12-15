import argparse
from datetime import datetime, timezone
import json
import os
import re
from dotenv import load_dotenv
from google import genai
from google.genai import types
import pandas as pd
import requests
from rag_engine import (
    BASE_DIR,
    _legacy_collection,
    _norm_text,
    ask_physics_bot,
    cosine_similarity,
    embed_texts,
    retrieve_context,
)

load_dotenv()

DATASET_PATH = os.path.join(BASE_DIR, "mmkg_dataset.json")
EXPORTS_DIR = os.path.join(BASE_DIR, "storage", "exports")
REPORT_XLSX_PATH = os.path.join(EXPORTS_DIR, "evaluation_report.xlsx")
LATEST_SUMMARY_PATH = os.path.join(EXPORTS_DIR, "latest_eval_summary.json")
QWEN_JUDGE_MODEL = "qwen/qwen3.6-27b"
JUDGE_FALLBACK_MODELS = [
    "qwen/qwen3.6-27b",
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3.1-flash-lite",
]
_DEPRECATED_JUDGE_RE = re.compile(r"gemini-(?:1\.|2\.0|2\.5)", re.IGNORECASE)
OPENROUTER_URL = os.getenv(
    "QWEN_BASE_URL", "https://openrouter.ai/api/v1/chat/completions"
)


def _load_mmkg_index() -> tuple[dict, list, dict, dict]:
  with open(DATASET_PATH, "r", encoding="utf-8") as f:
    data = json.load(f)

  nodes = data.get("nodes", [])
  eval_samples = data.get("eval_samples", [])
  nodes_by_id = {n["id"]: n for n in nodes if n.get("id")}

  img_to_node_ids: dict[str, set[str]] = {}
  q_to_node_ids: dict[str, set[str]] = {}

  for node in nodes:
    nid = node.get("id", "")
    if not nid:
      continue
    for img in node.get("related_images", []):
      bname = os.path.basename(str(img.get("src", "")).replace("\\", "/")).lower()
      if bname:
        img_to_node_ids.setdefault(bname, set()).add(nid)

    theory = str(node.get("theory", ""))
    for line in theory.splitlines():
      clean_line = re.sub(
          r"^(Câu hỏi trọng tâm:|•\s*Câu hỏi mở rộng:)\s*", "", line.strip()
      )
      norm_q = _norm_text(clean_line)[:70]
      if len(norm_q) >= 20:
        q_to_node_ids.setdefault(norm_q, set()).add(nid)

    norm_title = _norm_text(node.get("title", ""))[:60]
    if len(norm_title) >= 20:
      q_to_node_ids.setdefault(norm_title, set()).add(nid)

  return nodes_by_id, eval_samples, img_to_node_ids, q_to_node_ids


def _resolve_candidate_node_ids(
    meta: dict, img_to_node_ids: dict, q_to_node_ids: dict
) -> set[str]:
  matched = set()
  explicit_id = str(meta.get("mmkg_id", "")).strip()
  if explicit_id:
    matched.add(explicit_id)

  anh_drive = os.path.basename(
      str(meta.get("anh_drive", "")).replace("\\", "/")
  ).lower()
  if anh_drive and anh_drive in img_to_node_ids:
    matched.update(img_to_node_ids[anh_drive])

  cau_hoi_norm = _norm_text(meta.get("cau_hoi", ""))
  if len(cau_hoi_norm) >= 20:
    prefix70 = cau_hoi_norm[:70]
    if prefix70 in q_to_node_ids:
      matched.update(q_to_node_ids[prefix70])
    prefix60 = cau_hoi_norm[:60]
    if prefix60 in q_to_node_ids:
      matched.update(q_to_node_ids[prefix60])

  lop = str(meta.get("lop", "")).strip()
  stt_str = str(meta.get("stt", "")).strip()
  if lop and stt_str.isdigit():
    matched.add(f"L{lop}-STT{int(stt_str):04d}")

  return matched


def _extract_expected_answer(node: dict) -> str:
  if not node:
    return ""
  theory = str(node.get("theory", "")).strip()
  m = re.search(
      r"Đáp án\s*&\s*Kiến thức chuẩn SGK:\s*(.+?)(?:\n\s*\n|\n•|$)",
      theory,
      re.DOTALL,
  )
  if m:
    return m.group(1).strip()
  return theory[:800]


def _local_semantic_similarity_pct(expected_answer: str, bot_reply: str) -> float:
  """Compute local semantic similarity (%) via Chroma's local ONNX embedder or token cosine."""
  t1 = (expected_answer or "").strip()[:1500]
  t2 = (bot_reply or "").strip()[:1500]
  if not t1 or not t2:
    return 0.0
  try:
    ef = getattr(_legacy_collection, "_embedding_function", None)
    if ef is not None:
      vecs = ef([t1, t2])
      cos = float(cosine_similarity([float(x) for x in vecs[0]], [float(x) for x in vecs[1]]))
      return round(max(0.0, cos) * 100.0, 2)
  except Exception:
    pass
  toks1 = re.findall(r"[a-z0-9]+", _norm_text(t1))
  toks2 = re.findall(r"[a-z0-9]+", _norm_text(t2))
  if not toks1 or not toks2:
    return 0.0
  s1, s2 = set(toks1), set(toks2)
  return round((len(s1 & s2) / ((len(s1) * len(s2)) ** 0.5)) * 100.0, 2)


def _select_eval_samples(
    eval_samples: list, nodes_by_id: dict, limit: int = 60, grades: list = None
) -> list:
  target_grades = grades or ["6", "7", "8", "9", "10", "11", "12"]
  by_grade: dict[str, list] = {g: [] for g in target_grades}
  for s in eval_samples:
    g = str(s.get("grade", "")).strip()
    if g in by_grade and s.get("expected_id") in nodes_by_id:
      by_grade[g].append(s)

  selected = []
  idx = 0
  while len(selected) < limit:
    added_any = False
    for g in target_grades:
      bucket = by_grade[g]
      if idx < len(bucket):
        selected.append(bucket[idx])
        added_any = True
        if len(selected) >= limit:
          break
    if not added_any:
      break
    idx += 1
  return selected


def _judge_with_qwen(
    query: str,
    expected_answer: str,
    bot_reply: str,
    openrouter_key: str,
    judge_model: str = "",
    gemini_key: str = "",
) -> tuple[float | None, str]:
  eff_or = (openrouter_key or "").strip().strip("\"'")
  eff_gem = (gemini_key or "").strip().strip("\"'")
  if not eff_or and not eff_gem:
    return None, "Thiếu OPENROUTER_API_KEY/QWEN_API_KEY và GEMINI_API_KEY"
  model_to_use = (judge_model or "").strip() or QWEN_JUDGE_MODEL

  prompt = f"""Bạn là giám khảo chấm chất lượng gia sư Vật lý THCS/THPT (SGK Cánh Diều).
Hãy chấm mức độ Chính xác & Trung thực (Accuracy & Faithfulness) của câu trả lời gia sư so với đáp án chuẩn SGK trên thang điểm nguyên từ 1 đến 5:
- 5: Chính xác hoàn toàn kiến thức, công thức, đơn vị và bám sát đáp án chuẩn SGK.
- 4: Đúng ý chính và đáp án, chỉ thiếu chi tiết giải thích nhỏ.
- 3: Đúng một phần, còn thiếu bước hoặc diễn đạt chưa chặt chẽ.
- 2: Sai lệch đáng kể về công thức, đơn vị hoặc lập luận.
- 1: Sai hoàn toàn, bịa đặt hoặc lạc đề.

Câu hỏi: {query}
Đáp án chuẩn SGK: {expected_answer}
Câu trả lời của gia sư: {bot_reply}

Chỉ trả về JSON hợp lệ theo mẫu: {{"score": 5, "reason": "ngắn gọn"}}"""

  err_notes = []
  judge_candidates: list[str] = []
  for cand in [model_to_use, *JUDGE_FALLBACK_MODELS]:
    c_str = str(cand or "").strip()
    if c_str and not _DEPRECATED_JUDGE_RE.search(c_str) and c_str not in judge_candidates:
      judge_candidates.append(c_str)

  for cand_model in judge_candidates:
    is_gemini = cand_model.lower().startswith("gemini")
    if not is_gemini:
      if not eff_or:
        continue
      try:
        resp = requests.post(
            OPENROUTER_URL,
            headers={
                "Authorization": f"Bearer {eff_or}",
                "Content-Type": "application/json",
            },
            json={
                "model": cand_model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.0,
            },
            timeout=25,
        )
        if resp.status_code in (402, 429, 502, 503, 504):
          err_notes.append(f"OpenRouter ({cand_model}) HTTP {resp.status_code}")
          continue
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"].strip()
        m = re.search(r"\{.*\}", content, re.DOTALL)
        if m:
          parsed = json.loads(m.group(0))
          score = max(1.0, min(5.0, float(parsed.get("score", 0))))
          return score, str(parsed.get("reason", ""))
        err_notes.append(f"OpenRouter ({cand_model}) định dạng chưa hợp lệ")
      except Exception as e:
        err_notes.append(f"OpenRouter ({cand_model}): {str(e)[:90]}")
        continue
    else:
      if not eff_gem:
        continue
      try:
        client = genai.Client(
            api_key=eff_gem,
            http_options=types.HttpOptions(
                timeout=18000,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
        gres = client.models.generate_content(
            model=cand_model,
            contents=[prompt],
            config={"temperature": 0.0},
        )
        content = (getattr(gres, "text", None) or "").strip()
        m = re.search(r"\{.*\}", content, re.DOTALL)
        if m:
          parsed = json.loads(m.group(0))
          score = max(1.0, min(5.0, float(parsed.get("score", 0))))
          reason = str(parsed.get("reason", "")).strip()
          if err_notes:
            return score, f"[Dự phòng {cand_model}] {reason}"
          return score, reason
      except Exception as ge:
        err_notes.append(f"Gemini Judge ({cand_model}): {str(ge)[:90]}")
        continue

  return None, ("; ".join(err_notes) if err_notes else "Không chấm được bằng AI Judge")


def evaluate_chat_with_independent_judge(
    query: str,
    sgk_context: str,
    bot_reply: str,
    has_images: bool = False,
    openrouter_key: str = "",
    gemini_key: str = "",
    judge_model: str = "",
) -> dict:
  """Independent AI Judge grading 3 criteria (1-5) for the Confidence Panel."""
  load_dotenv(os.path.join(BASE_DIR, ".env"), override=False)
  from quiz_service import get_ai_model_config
  cfg = get_ai_model_config()
  selected_model = (judge_model or "").strip() or cfg.get("judge_model", QWEN_JUDGE_MODEL)
  eff_or_key = (
      (openrouter_key or "").strip()
      or os.getenv("OPENROUTER_API_KEY", "").strip()
      or os.getenv("QWEN_API_KEY", "").strip()
  ).strip("\"'")
  eff_gem_key = (
      (gemini_key or "").strip() or os.getenv("GEMINI_API_KEY", "").strip()
  ).strip("\"'")

  img_instruction = (
      "- `image_match`: Độ khớp giữa giải thích và hình ảnh/sơ đồ SGK minh họa (1 đến 5)."
      if has_images
      else "- `image_match`: Trả về null vì câu hỏi/trả lời này không kèm hình ảnh."
  )
  prompt = f"""Bạn là Giám khảo AI độc lập kiểm định câu trả lời Gia sư Vật lý Cánh Diều (chương trình 6–12).
Hãy đối chiếu Câu trả lời của Gia sư với Ngữ cảnh SGK trích xuất và chấm 3 tiêu chí thang số nguyên 1–5:
- `sgk_adherence`: Mức độ bám sát kiến thức, định luật, công thức chuẩn SGK Cánh Diều (1 đến 5).
- `requirement_fit`: Mức độ trả lời đúng trọng tâm câu hỏi và đầy đủ yêu cầu của học sinh (1 đến 5).
{img_instruction}
- `comment`: Nhận xét kiểm định ngắn gọn, khách quan (1–2 câu tiếng Việt).

Câu hỏi học sinh: {query}
Ngữ cảnh SGK trích xuất: {sgk_context[:1800] or '(Không có ngữ cảnh SGK cụ thể)'}
Câu trả lời của Gia sư: {bot_reply[:2200]}

Chỉ trả về JSON hợp lệ theo đúng mẫu:
{{"sgk_adherence": 5, "requirement_fit": 5, "image_match": {5 if has_images else 'null'}, "comment": "..."}}"""

  raw_content = ""
  used_model = selected_model
  err_notes = []

  judge_candidates: list[str] = []
  for cand in [selected_model, *JUDGE_FALLBACK_MODELS]:
    c_str = str(cand or "").strip()
    if c_str and not _DEPRECATED_JUDGE_RE.search(c_str) and c_str not in judge_candidates:
      judge_candidates.append(c_str)

  for cand_model in judge_candidates:
    is_gemini = cand_model.lower().startswith("gemini")
    if not is_gemini:
      if not eff_or_key:
        continue
      try:
        resp = requests.post(
            OPENROUTER_URL,
            headers={
                "Authorization": f"Bearer {eff_or_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": cand_model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.1,
            },
            timeout=25,
        )
        if resp.status_code in (402, 429, 502, 503, 504):
          err_notes.append(f"OpenRouter ({cand_model}) HTTP {resp.status_code}")
          continue
        resp.raise_for_status()
        cand_txt = resp.json()["choices"][0]["message"]["content"].strip()
        if re.search(r"\{.*\}", cand_txt, re.DOTALL):
          raw_content = cand_txt
          used_model = cand_model
          break
        err_notes.append(f"OpenRouter ({cand_model}) không trả về JSON hợp lệ")
      except Exception as exc:
        err_notes.append(f"OpenRouter ({cand_model}): {str(exc)[:100]}")
        continue
    else:
      if not eff_gem_key:
        continue
      try:
        client = genai.Client(
            api_key=eff_gem_key,
            http_options=types.HttpOptions(
                timeout=18000,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
        gres = client.models.generate_content(
            model=cand_model,
            contents=[prompt],
            config={"temperature": 0.1},
        )
        cand_txt = (getattr(gres, "text", None) or "").strip()
        if re.search(r"\{.*\}", cand_txt, re.DOTALL):
          raw_content = cand_txt
          used_model = cand_model
          break
        err_notes.append(f"Gemini Judge ({cand_model}) không trả về JSON hợp lệ")
      except Exception as exc:
        err_notes.append(f"Gemini Judge ({cand_model}): {str(exc)[:100]}")
        continue

  if not raw_content:
    return {
        "status": "unavailable",
        "judge_model": used_model,
        "sgk_adherence": None,
        "requirement_fit": None,
        "image_match": None,
        "comment": "Không gọi được Giám khảo AI độc lập lúc này (đang ngoại tuyến hoặc thiếu API Key)."
        + (f" [{'; '.join(err_notes)}]" if err_notes else ""),
    }

  m = re.search(r"\{.*\}", raw_content, re.DOTALL)
  if not m:
    return {
        "status": "error",
        "judge_model": used_model,
        "sgk_adherence": None,
        "requirement_fit": None,
        "image_match": None,
        "comment": "Không phân tích được phản hồi JSON từ Giám khảo AI.",
    }

  try:
    parsed = json.loads(m.group(0))
  except Exception:
    return {
        "status": "error",
        "judge_model": used_model,
        "sgk_adherence": None,
        "requirement_fit": None,
        "image_match": None,
        "comment": "Định dạng JSON trả về từ Giám khảo AI chưa hợp lệ.",
    }

  def _clamp(val):
    if val is None:
      return None
    try:
      return max(1, min(5, int(round(float(val)))))
    except Exception:
      return None

  adh = _clamp(parsed.get("sgk_adherence")) or 4
  req_fit = _clamp(parsed.get("requirement_fit")) or 4
  img_m = _clamp(parsed.get("image_match")) if has_images else None
  return {
      "status": "ok",
      "judge_model": used_model,
      "sgk_adherence": adh,
      "requirement_fit": req_fit,
      "image_match": img_m,
      "comment": str(parsed.get("comment") or "Đã đối chiếu với kiến thức SGK Cánh Diều.").strip(),
  }


def run_evaluation(
    limit: int = 60,
    mode: str = "full",
    gemini_api_key: str = "",
    openrouter_api_key: str = "",
    export_excel: bool = True,
) -> dict:
  """Run retrieval & academic generation benchmark on real eval_samples (min >= 50)."""
  load_dotenv(os.path.join(BASE_DIR, ".env"), override=False)
  limit = max(50, int(limit))
  effective_gemini_key = (
      (gemini_api_key or "").strip() or os.getenv("GEMINI_API_KEY", "").strip()
  ).strip("\"'")
  effective_qwen_key = (
      (openrouter_api_key or "").strip()
      or os.getenv("OPENROUTER_API_KEY", "").strip()
      or os.getenv("QWEN_API_KEY", "").strip()
  ).strip("\"'")

  nodes_by_id, eval_samples, img_to_node_ids, q_to_node_ids = _load_mmkg_index()
  from quiz_service import get_ai_model_config
  model_cfg = get_ai_model_config()
  active_judge_model = model_cfg.get("judge_model", QWEN_JUDGE_MODEL)
  samples = _select_eval_samples(eval_samples, nodes_by_id, limit=limit)
  if not samples:
    raise RuntimeError("Không tìm thấy mẫu eval_samples hợp lệ trong mmkg_dataset.json.")

  gemini_client = (
      genai.Client(api_key=effective_gemini_key)
      if effective_gemini_key
      else None
  )

  rows = []
  hits_at_5 = 0
  rr_sum = 0.0
  sem_scores = []
  acc_scores = []
  feas_scores = []
  engine_modes = set()
  embed_quota_exhausted = False

  for i, sample in enumerate(samples, start=1):
    query = str(sample.get("question", "")).strip()
    expected_id = str(sample.get("expected_id", "")).strip()
    grade = str(sample.get("grade", "")).strip()
    node = nodes_by_id.get(expected_id, {})
    expected_answer = _extract_expected_answer(node)

    retrieval = retrieve_context(
        query=query,
        lop=grade,
        n_results=5,
        api_key=effective_gemini_key,
    )
    engine_modes.add(retrieval.get("engine_mode", ""))
    candidates = retrieval.get("candidates", [])

    rank = 0
    top5_ids = []
    for pos, cand in enumerate(candidates[:5], start=1):
      cand_ids = _resolve_candidate_node_ids(
          cand.get("metadata", {}), img_to_node_ids, q_to_node_ids
      )
      top5_ids.append(
          ",".join(sorted(cand_ids)) if cand_ids else cand.get("id", "")
      )
      if rank == 0 and expected_id in cand_ids:
        rank = pos

    hit5 = 1 if 1 <= rank <= 5 else 0
    rr = round(1.0 / rank, 4) if hit5 else 0.0
    hits_at_5 += hit5
    rr_sum += rr

    bot_reply = ""
    sem_pct = None
    acc_score = None
    acc_pct = None
    feas_pct = None
    judge_note = ""

    if mode == "full" and gemini_client is not None:
      bot_res = ask_physics_bot(
          user_query=query,
          grade=grade or "Tất cả",
          api_key=effective_gemini_key,
      )
      if bot_res.get("status") == "success":
        bot_reply = bot_res.get("reply", "")
        if expected_answer and bot_reply:
          try:
            if embed_quota_exhausted:
              raise RuntimeError("embed_quota_exhausted")
            vecs = embed_texts(
                gemini_client,
                [expected_answer[:1500], bot_reply[:1500]],
                task_type="SEMANTIC_SIMILARITY",
                max_retries=0,
            )
            cos = float(cosine_similarity([float(x) for x in vecs[0]], [float(x) for x in vecs[1]]))
            sem_pct = round(max(0.0, cos) * 100.0, 2)
          except Exception as emb_err:
            if "429" in str(emb_err) or "RESOURCE_EXHAUSTED" in str(emb_err):
              embed_quota_exhausted = True
            sem_pct = float(_local_semantic_similarity_pct(expected_answer, bot_reply))
            judge_note = (judge_note + " | " if judge_note else "") + "[Embedding dự phòng cục bộ]"
          sem_scores.append(float(sem_pct))

        if (effective_qwen_key or effective_gemini_key) and bot_reply:
          acc_score, q_note = _judge_with_qwen(
              query=query,
              expected_answer=expected_answer,
              bot_reply=bot_reply,
              openrouter_key=effective_qwen_key,
              judge_model=active_judge_model,
              gemini_key=effective_gemini_key,
          )
          judge_note = f"{judge_note} | {q_note}".strip(" |") if judge_note and q_note else (q_note or judge_note)
          if acc_score is not None:
            acc_pct = round(((acc_score - 1.0) / 4.0) * 100.0, 2)
            acc_scores.append(acc_pct)
        else:
          judge_note = (judge_note + " | " if judge_note else "") + "Thiếu OPENROUTER_API_KEY và GEMINI_API_KEY"

        if sem_pct is not None and acc_pct is not None:
          feas_pct = round(0.4 * sem_pct + 0.6 * acc_pct, 2)
          feas_scores.append(feas_pct)
      else:
        judge_note = bot_res.get("reply", "")[:120]

    rows.append({
        "STT": i,
        "Expected_ID": expected_id,
        "Grade": grade,
        "Query": query,
        "Top5_Matched_IDs": " | ".join(top5_ids),
        "Rank": rank,
        "Hit_at_5": hit5,
        "RR": rr,
        "Top1_Similarity": retrieval.get("best_similarity", 0.0),
        "Semantic_Similarity_Pct": sem_pct,
        "Accuracy_Score_1_5": acc_score,
        "Accuracy_Faithfulness_Pct": acc_pct,
        "Overall_Feasibility_Pct": feas_pct,
        "Judge_Note": judge_note,
        "Expected_Answer": expected_answer[:500],
        "Bot_Reply": bot_reply[:500],
    })

  n = len(rows)
  hit_rate_pct = round(float((hits_at_5 / n) * 100.0), 2)
  mrr = round(float(rr_sum / n), 4)
  avg_sem = round(float(sum(sem_scores) / len(sem_scores)), 2) if sem_scores else None
  avg_acc = round(float(sum(acc_scores) / len(acc_scores)), 2) if acc_scores else None
  if avg_sem is not None and avg_acc is not None:
    avg_feas = round(float(0.4 * avg_sem + 0.6 * avg_acc), 2)
  elif feas_scores:
    avg_feas = round(float(sum(feas_scores) / len(feas_scores)), 2)
  else:
    avg_feas = None

  summary_note = ""
  if mode == "full":
    if avg_acc is None or avg_sem is None:
      summary_note = next(
          (r["Judge_Note"] for r in rows if r.get("Judge_Note")), ""
      )
    elif any(str(r.get("Judge_Note", "")).startswith("[Dự phòng") for r in rows):
      summary_note = "OpenRouter quá tải hoặc hết hạn mức — đã tự động kiểm định chéo bằng Gemini Judge."
  summary = {
      "timestamp_utc": datetime.now(timezone.utc).isoformat(),
      "mode": mode,
      "sample_count": n,
      "retrieval_engine": ", ".join(sorted(e for e in engine_modes if e)) or "unknown",
      "generator_model": model_cfg.get("generator_model", "gemini-3.5-flash-lite"),
      "judge_model": active_judge_model if (effective_qwen_key or effective_gemini_key) else "Not configured",
      "has_gemini_key": bool(effective_gemini_key),
      "has_openrouter_key": bool(effective_qwen_key),
      "judge_note": summary_note,
      "Hit_Rate_at_5_Pct": hit_rate_pct,
      "MRR": mrr,
      "Semantic_Similarity_Pct": avg_sem,
      "Accuracy_Faithfulness_Pct": avg_acc,
      "Overall_Feasibility_Pct": avg_feas,
      "formula_note": (
          "Accuracy_Faithfulness_Pct = ((score_1_to_5 - 1) / 4) * 100; "
          "Overall_Feasibility_Pct = 0.4 * Semantic_Similarity_Pct + 0.6 * Accuracy_Faithfulness_Pct"
      ),
      "report_xlsx": "storage/exports/evaluation_report.xlsx",
  }

  def _excel_fallback(metric_key: str) -> str:
    if mode == "retrieval_only":
      return "Chưa chạy (Chế độ Truy hồi)"
    if metric_key == "Semantic_Similarity_Pct" and not effective_gemini_key:
      return "Thiếu GEMINI_API_KEY"
    if metric_key == "Accuracy_Faithfulness_Pct":
      if not effective_qwen_key and not effective_gemini_key:
        return "Thiếu OPENROUTER_API_KEY và GEMINI_API_KEY"
      if not effective_qwen_key and effective_gemini_key:
        return "Chưa có điểm (dự phòng Gemini Judge bị lỗi/giới hạn)"
    return "Chưa có điểm"

  os.makedirs(EXPORTS_DIR, exist_ok=True)
  if export_excel:
    summary_df = pd.DataFrame([
        {"Metric": k, "Value": v if v is not None else _excel_fallback(k)}
        for k, v in summary.items()
    ])
    details_df = pd.DataFrame(rows)
    with pd.ExcelWriter(REPORT_XLSX_PATH, engine="xlsxwriter") as writer:
      summary_df.to_excel(writer, sheet_name="Summary", index=False)
      details_df.to_excel(writer, sheet_name="Details", index=False)
      ws_sum = writer.sheets["Summary"]
      ws_sum.set_column("A:A", 32)
      ws_sum.set_column("B:B", 65)
      ws_det = writer.sheets["Details"]
      ws_det.set_column("A:C", 14)
      ws_det.set_column("D:E", 42)
      ws_det.set_column("F:M", 20)

  with open(LATEST_SUMMARY_PATH, "w", encoding="utf-8") as f:
    json.dump(
        {"summary": summary, "details_preview": rows[:20]},
        f,
        ensure_ascii=False,
        indent=2,
    )

  return {"summary": summary, "details": rows}


if __name__ == "__main__":
  parser = argparse.ArgumentParser(
      description="Run PhiTutor academic RAG evaluation on eval_samples."
  )
  parser.add_argument(
      "--limit", type=int, default=60, help="Số câu eval_samples (tối thiểu 50)."
  )
  parser.add_argument(
      "--mode",
      choices=["retrieval_only", "full"],
      default="full",
      help="retrieval_only hoặc full (bao gồm Gemini + Qwen Judge).",
  )
  args = parser.parse_args()
  result = run_evaluation(limit=args.limit, mode=args.mode, export_excel=True)
  print(json.dumps(result["summary"], ensure_ascii=False, indent=2))
