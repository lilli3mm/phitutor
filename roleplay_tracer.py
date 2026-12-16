"""Roleplay simulation trace recorder for PhiTutor QA & unattended verification.

Writes every simulated student/teacher turn strictly outside live user databases into
`storage/roleplay_traces/` with `is_test_simulation=True`, updates
`storage/roleplay_traces/latest_roleplay_trace.md`, and formats an automatic
summary with absolute file paths.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
import re
import time
from typing import Any

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TRACES_DIR = os.path.join(BASE_DIR, "storage", "roleplay_traces")
LATEST_MD_PATH = os.path.join(TRACES_DIR, "latest_roleplay_trace.md")
LATEST_JSON_PATH = os.path.join(TRACES_DIR, "latest_roleplay_trace.json")


def _utc_now_iso() -> str:
  return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _slug(text: str) -> str:
  s = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(text or "trace")).strip("_")
  return s[:64] or "trace"


class RoleplayTraceRecorder:
  """Collect and persist simulated HS/GV roleplay turns without touching production user data."""

  def __init__(
      self,
      session_name: str = "lop11_stage1",
      grade: str = "11",
      description: str = "",
      traces_dir: str | None = None,
  ) -> None:
    self.traces_dir = traces_dir or TRACES_DIR
    os.makedirs(self.traces_dir, exist_ok=True)
    self.started_at = _utc_now_iso()
    self._t0 = time.perf_counter()
    ts_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
    self.session_id = f"roleplay_trace_{_slug(session_name)}_{ts_tag}"
    self.grade = str(grade or "")
    self.description = str(description or "")
    self.is_test_simulation = True
    self.step_timings: list[dict[str, Any]] = []
    self.turns: list[dict[str, Any]] = []
    self.notes: list[str] = []

  def add_step_timing(self, step_name: str, duration_s: float, status: str = "PASS", detail: str = "") -> None:
    self.step_timings.append({
        "step": str(step_name),
        "duration_s": round(float(duration_s), 3),
        "status": str(status),
        "detail": str(detail),
    })

  def add_note(self, note: str) -> None:
    if note:
      self.notes.append(str(note))

  def record_turn(
      self,
      *,
      turn_id: str,
      actor_role: str,
      actor_label: str,
      category: str,
      user_input: str,
      expected: str,
      actual_summary: str,
      passed: bool,
      latency_ms: float = 0.0,
      mode: str = "chat",
      reply_excerpt: str = "",
      metadata: dict[str, Any] | None = None,
  ) -> dict[str, Any]:
    entry = {
        "turn_id": str(turn_id),
        "timestamp": _utc_now_iso(),
        "is_test_simulation": True,
        "actor_role": str(actor_role),
        "actor_label": str(actor_label),
        "category": str(category),
        "mode": str(mode),
        "user_input": str(user_input),
        "expected": str(expected),
        "actual_summary": str(actual_summary),
        "passed": bool(passed),
        "latency_ms": round(float(latency_ms or 0.0), 1),
        "reply_excerpt": str(reply_excerpt or "")[:600],
        "metadata": dict(metadata or {}),
    }
    self.turns.append(entry)
    return entry

  def save(self) -> dict[str, Any]:
    os.makedirs(self.traces_dir, exist_ok=True)
    finished_at = _utc_now_iso()
    total_s = round(time.perf_counter() - self._t0, 2)
    total_turns = len(self.turns)
    passed_turns = sum(1 for t in self.turns if t.get("passed"))
    failed_turns = total_turns - passed_turns

    payload = {
        "session_id": self.session_id,
        "is_test_simulation": True,
        "grade": self.grade,
        "description": self.description,
        "started_at": self.started_at,
        "finished_at": finished_at,
        "total_duration_s": total_s,
        "summary": {
            "total_turns": total_turns,
            "passed": passed_turns,
            "failed": failed_turns,
            "pass_rate_pct": round((passed_turns / total_turns) * 100.0, 1) if total_turns else 100.0,
        },
        "step_timings": self.step_timings,
        "notes": self.notes,
        "turns": self.turns,
    }

    json_path = os.path.join(self.traces_dir, f"{self.session_id}.json")
    md_path = os.path.join(self.traces_dir, f"{self.session_id}.md")
    md_text = self._render_markdown(payload, json_path=json_path, md_path=md_path)

    with open(json_path, "w", encoding="utf-8") as fj:
      json.dump(payload, fj, ensure_ascii=False, indent=2)
    with open(md_path, "w", encoding="utf-8") as fm:
      fm.write(md_text)

    latest_md = os.path.join(self.traces_dir, "latest_roleplay_trace.md")
    latest_json = os.path.join(self.traces_dir, "latest_roleplay_trace.json")
    with open(latest_md, "w", encoding="utf-8") as flm:
      flm.write(md_text)
    with open(latest_json, "w", encoding="utf-8") as flj:
      json.dump(payload, flj, ensure_ascii=False, indent=2)

    return {
        "session_id": self.session_id,
        "is_test_simulation": True,
        "json_path": os.path.abspath(json_path),
        "md_path": os.path.abspath(md_path),
        "latest_md_path": os.path.abspath(latest_md),
        "latest_json_path": os.path.abspath(latest_json),
        "summary": payload["summary"],
        "total_duration_s": total_s,
        "summary_text": self.format_console_summary(payload, md_path=os.path.abspath(md_path), latest_md=os.path.abspath(latest_md)),
    }

  def _render_markdown(self, payload: dict[str, Any], json_path: str, md_path: str) -> str:
    s = payload["summary"]
    lines = [
        f"# VẾT ĐÓNG VAI TEST — {payload['session_id']}",
        "",
        f"- **Cờ mô phỏng (`is_test_simulation`):** `true` (tách biệt hoàn toàn khỏi dữ liệu người dùng thật)",
        f"- **Khối lớp:** Lớp {payload['grade']}",
        f"- **Mô tả:** {payload['description'] or 'Kiểm thử đóng vai HS/GV tự động'}",
        f"- **Thời gian chạy:** `{payload['started_at']}` → `{payload['finished_at']}` ({payload['total_duration_s']}s)",
        f"- **Kết quả tổng:** **{s['passed']}/{s['total_turns']} lượt đạt ({s['pass_rate_pct']}%)** | Lỗi: {s['failed']}",
        f"- **Tệp JSON chi tiết:** `{os.path.abspath(json_path)}`",
        f"- **Tệp Markdown này:** `{os.path.abspath(md_path)}`",
        "",
    ]
    if payload["step_timings"]:
      lines.append("## 1. Nhịp thời gian từng bước")
      lines.append("| Bước | Thời gian (s) | Trạng thái | Ghi chú |")
      lines.append("| :--- | :---: | :---: | :--- |")
      for st in payload["step_timings"]:
        det = str(st.get("detail", "")).replace("|", "/")
        lines.append(f"| {st['step']} | {st['duration_s']:.2f}s | {st['status']} | {det} |")
      lines.append("")

    lines.append("## 2. Chi tiết từng lượt đóng vai test (`is_test_simulation=true`)")
    lines.append("| Mã lượt | Vai đóng | Nhóm kiểm thử | Đầu vào | Kỳ vọng | Thực tế | Thời gian | Kết quả |")
    lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :---: | :---: |")
    for t in payload["turns"]:
      st_lbl = "PASS" if t["passed"] else "FAIL"
      u_in = str(t["user_input"]).replace("\n", " ").replace("|", "/")[:110]
      exp = str(t["expected"]).replace("\n", " ").replace("|", "/")[:90]
      act = str(t["actual_summary"]).replace("\n", " ").replace("|", "/")[:120]
      lines.append(
          f"| `{t['turn_id']}` | {t['actor_label']} ({t['actor_role']}) | {t['category']} | {u_in} | {exp} | {act} | {t['latency_ms']:.1f} ms | **{st_lbl}** |"
      )
    lines.append("")

    excerpts = [t for t in payload["turns"] if t.get("reply_excerpt")]
    if excerpts:
      lines.append("## 3. Trích đoạn phản hồi tiêu biểu")
      for t in excerpts[:8]:
        lines.append(f"### `{t['turn_id']}` — {t['actor_label']} ({t['category']}, `{'PASS' if t['passed'] else 'FAIL'}`)")
        lines.append(f"- **Đầu vào:** {t['user_input']}")
        lines.append(f"- **Kết quả đo:** {t['actual_summary']}")
        lines.append("```text")
        lines.append(str(t["reply_excerpt"]).strip())
        lines.append("```")
        lines.append("")

    if payload["notes"]:
      lines.append("## 4. Ghi chú vận hành")
      for n in payload["notes"]:
        lines.append(f"- {n}")
      lines.append("")

    return "\n".join(lines).strip() + "\n"

  def format_console_summary(self, payload: dict[str, Any], md_path: str, latest_md: str) -> str:
    s = payload["summary"]
    lines = [
        "=" * 74,
        f"[ROLEPLAY TRACE] {payload['session_id']} | is_test_simulation=true",
        f"Ket qua: {s['passed']}/{s['total_turns']} luot PASS ({s['pass_rate_pct']}%) | Tong thoi gian: {payload['total_duration_s']}s",
        f"Tep vet chi tiet: {md_path}",
        f"Tep vet moi nhat: {latest_md}",
        "Cac luot tieu bieu:",
    ]
    for t in payload["turns"][:6]:
      st_lbl = "PASS" if t["passed"] else "FAIL"
      lines.append(f"  - [{st_lbl}] {t['turn_id']} ({t['actor_label']}): {t['actual_summary']} ({t['latency_ms']:.0f} ms)")
    lines.append("=" * 74)
    return "\n".join(lines)
