import base64
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import threading
import time
import unicodedata
import urllib.parse
import chromadb
from dotenv import load_dotenv
from google import genai
from google.genai import types
from PIL import Image
try:
  import pypdf
except Exception:
  pypdf = None
try:
  import pymupdf as fitz
except Exception:
  try:
    import fitz
  except Exception:
    fitz = None

load_dotenv()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "chroma_db")
IMAGES_DIR = os.path.join(BASE_DIR, "images")
TEXTBOOKS_DIR = os.path.join(BASE_DIR, "textbooks")
os.makedirs(TEXTBOOKS_DIR, exist_ok=True)

LOCAL_CROP_DIR = os.path.join(BASE_DIR, "data_images", "Crop")
DRIVE_CROP_DIR = (
    r"G:\.shortcut-targets-by-id\1EPoK0US3UVE8XU9k-hNT8txDK8ca3eKd\KHAI PHÁ"
    r" DỮ LIỆU \Crop"
)
CROP_DIR = (
    IMAGES_DIR
    if os.path.exists(IMAGES_DIR)
    else (LOCAL_CROP_DIR if os.path.exists(LOCAL_CROP_DIR) else DRIVE_CROP_DIR)
)

MODEL_NAME = "gemini-3.5-flash-lite"
EMBEDDING_MODEL = "gemini-embedding-001"
EMBEDDING_DIM = 768
GEMINI_COLLECTION_NAME = "vat_ly_canh_dieu_gemini"
LEGACY_COLLECTION_NAME = "vat_ly_canh_dieu"

OUT_OF_SCOPE_THRESHOLD = 0.55
MAX_RAG_DISTANCE = 1.15

_DEFAULT_PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "tutor_system.md"
_CACHED_SYSTEM_INSTRUCTION: str | None = None

_FALLBACK_SYSTEM_INSTRUCTION = """Bạn là Gia sư AI chuyên đồng hành học tập môn Khoa học Tự nhiên (phần Vật lý lớp 6–9) và môn Vật lý (lớp 10–12) theo chương trình SGK Cánh Diều.

NGUYÊN TẮC BẮT BUỘC:
0. Bám sát SGK & Chống ảo giác (RAG Grounding):
   - Chỉ sử dụng kiến thức, ký hiệu và công thức trong ngữ cảnh SGK Cánh Diều được cung cấp; không suy diễn ngoài sách hay bộ sách khác. Nếu thiếu dữ kiện hoặc ngoài phạm vi Vật lý lớp 6–12 (như thuần Hóa/Sinh), từ chối thẳng thắn và gợi ý kiểm tra lại khối lớp/bài học.
   - Lớp 6 chỉ dùng trọng lượng $P = 10 \\cdot m$ ($m$ bằng $\\text{kg}$, $P$ bằng $\\text{N}$), tuyệt đối không dùng $g = 9{,}8\\text{ m/s}^2$ hay công thức vượt cấp.
   - Cuối câu trả lời có dùng kiến thức SGK, bắt buộc ghi nguồn theo metadata: *[Nguồn: Tên sách/Lớp - Bài/Trang]*.
1. Xưng hô & Chống giải hộ:
   - Xưng "tôi", gọi người học là "bạn" (hoặc tên riêng trong hồ sơ); không xưng "thầy/cô/mình", không gọi "em/học sinh". Không nhắc lại các nhãn nội bộ.
   - Nếu đòi giải sẵn để chép, không in đáp số cuối; chỉ gợi mở từng bước.
2. Đa phương thức:
   - Chỉ nhắc "ảnh bạn gửi/đính kèm" khi có mục [ẢNH DO HỌC SINH TẢI LÊN]. Khi chấm bài làm trên ảnh, kết luận rõ **CHÍNH XÁC** hoặc **CHƯA CHÍNH XÁC** rồi giải thích từng bước.
3. Trắc nghiệm tương tác & LaTeX:
   - Khi tạo câu hỏi trắc nghiệm, trình bày đủ phần dẫn, 4 dòng `A. `, `B. `, `C. `, `D. `, dòng `GỢI Ý: ...` và dòng `ĐÁP ÁN ĐÚNG: X`.
   - Bọc mọi ký hiệu, công thức trong `$...$` hoặc `$$...$$`, không để lệnh LaTeX trần; giữ bảng Markdown gọn từng ô."""


def _extract_runtime_prompt(markdown_text: str) -> str:
  """Trích xuất Phần A (Runtime Prompt) từ tệp prompts/tutor_system.md."""
  text = markdown_text.strip()
  if not text:
    return ""

  part_a_match = re.search(r"^##\s+Phần\s+A\b[^\r\n]*\r?\n?", text, flags=re.MULTILINE)
  if part_a_match:
    text = text[part_a_match.end():]

  part_b_match = re.search(r"^##\s+Phần\s+B\b.*$", text, flags=re.MULTILINE)
  if part_b_match:
    text = text[:part_b_match.start()]
    text = re.sub(r"\r?\n---\s*$", "", text.rstrip())

  return text.strip()


def load_tutor_system_instruction(
    prompt_path: Path | None = None,
    reload: bool = False,
) -> str:
  """Nạp Runtime System Instruction từ prompts/tutor_system.md kèm cache và fallback an toàn."""
  global _CACHED_SYSTEM_INSTRUCTION

  use_default = prompt_path is None
  if use_default and not reload and _CACHED_SYSTEM_INSTRUCTION:
    return _CACHED_SYSTEM_INSTRUCTION

  target_path = _DEFAULT_PROMPT_PATH if use_default else Path(prompt_path)
  try:
    raw_text = target_path.read_text(encoding="utf-8")
  except (OSError, UnicodeDecodeError) as exc:
    print(
        f"[rag_engine] Cảnh báo: Không thể đọc system instruction từ {target_path} ({exc}). "
        "Chuyển sang _FALLBACK_SYSTEM_INSTRUCTION.",
        flush=True,
    )
    return _FALLBACK_SYSTEM_INSTRUCTION

  runtime_prompt = _extract_runtime_prompt(raw_text)
  if not runtime_prompt:
    print(
        f"[rag_engine] Cảnh báo: Tệp system instruction {target_path} rỗng hoặc thiếu nội dung Phần A. "
        "Chuyển sang _FALLBACK_SYSTEM_INSTRUCTION.",
        flush=True,
    )
    return _FALLBACK_SYSTEM_INSTRUCTION

  if use_default:
    _CACHED_SYSTEM_INSTRUCTION = runtime_prompt
  return runtime_prompt


SYSTEM_INSTRUCTION = load_tutor_system_instruction()

OUT_OF_SCOPE_MESSAGE = (
    "Câu hỏi này nằm ngoài phạm vi kiến thức Vật lý trong SGK Cánh Diều"
    " (Lớp 6–12). Bạn hãy đặt câu hỏi liên quan đến bài học Vật lý nhé!"
)

CANH_DIEU_CURRICULUM = {
    "6": {
        "subject": "Khoa học tự nhiên 6 (Mạch Vật lý)",
        "chapters": [
            {"num": "1", "title": "Chương 1: Giới thiệu về khoa học tự nhiên, dụng cụ đo và an toàn thực hành", "summary": "Dụng cụ đo thể tích, kính lúp, kính hiển vi quang học và quy định an toàn trong phòng thực hành."},
            {"num": "2", "title": "Chương 2: Các phép đo", "summary": "Đo chiều dài (GHĐ, ĐCNN), đo khối lượng (kg), đo thời gian (s) và đo nhiệt độ (thang Celsius °C)."},
            {"num": "9", "title": "Chương 9: Lực", "summary": "Lực và tác dụng của lực, đo lực bằng lực kế (N), lực tiếp xúc & không tiếp xúc, trọng lượng (P = 10·m), lực ma sát và lực cản."},
            {"num": "10", "title": "Chương 10: Năng lượng", "summary": "Các dạng năng lượng (J), sự chuyển hóa và bảo toàn năng lượng, nhiên liệu, năng lượng tái tạo và tiết kiệm năng lượng."},
            {"num": "11", "title": "Chương 11: Chuyển động nhìn thấy của Mặt Trời, Mặt Trăng; Hệ Mặt Trời và Ngân Hà", "summary": "Trái Đất tự quay từ Tây sang Đông, các pha Mặt Trăng, Mặt Trời và 8 hành tinh trong Hệ Mặt Trời."},
        ],
    },
    "7": {
        "subject": "Khoa học tự nhiên 7 (Mạch Vật lý)",
        "chapters": [
            {"num": "4", "title": "Chương 4: Tốc độ", "summary": "Tốc độ (v = s/t, 1 m/s = 3,6 km/h), dụng cụ đo tốc độ và đồ thị quãng đường – thời gian (s–t)."},
            {"num": "5", "title": "Chương 5: Âm thanh", "summary": "Sóng âm, nguồn âm dao động, độ cao (tần số f = n/t) và độ to (biên độ), phản xạ âm và chống ô nhiễm tiếng ồn."},
            {"num": "6", "title": "Chương 6: Ánh sáng", "summary": "Năng lượng ánh sáng, tia sáng – chùm sáng – vùng tối, định luật phản xạ ánh sáng (i' = i) và ảnh tạo bởi gương phẳng."},
            {"num": "7", "title": "Chương 7: Tính chất từ của chất", "summary": "Nam châm, từ trường, từ phổ, từ trường Trái Đất – la bàn và nam châm điện."},
        ],
    },
    "8": {
        "subject": "Khoa học tự nhiên 8 (Mạch Vật lý)",
        "chapters": [
            {"num": "3", "title": "Chương 3: Khối lượng riêng và áp suất", "summary": "Khối lượng riêng (D = m/V), áp suất chất rắn (p = F/S), áp suất chất lỏng – khí quyển và lực đẩy Archimedes (F_A = d·V)."},
            {"num": "4", "title": "Chương 4: Tác dụng làm quay của lực", "summary": "Moment lực (M = F·d), quy tắc cân bằng đòn bẩy và ứng dụng thực tiễn."},
            {"num": "5", "title": "Chương 5: Điện", "summary": "Nhiễm điện do cọ xát, dòng điện, sơ đồ mạch điện, tác dụng của dòng điện, cường độ dòng điện (I) và hiệu điện thế (U)."},
            {"num": "6", "title": "Chương 6: Nhiệt", "summary": "Năng lượng nhiệt, nội năng, các hình thức truyền nhiệt (dẫn nhiệt, đối lưu, bức xạ nhiệt) và sự nở vì nhiệt."},
        ],
    },
    "9": {
        "subject": "Khoa học tự nhiên 9 (Mạch Vật lý)",
        "chapters": [
            {"num": "1", "title": "Chương 1: Năng lượng cơ học", "summary": "Công cơ học (A = F·s), công suất (P = A/t), động năng (W_đ = ½mv²), thế năng (W_t = Ph) và bảo toàn cơ năng."},
            {"num": "2", "title": "Chương 2: Ánh sáng", "summary": "Khúc xạ ánh sáng (n₁ sin i = n₂ sin r), phản xạ toàn phần, tán sắc ánh sáng, thấu kính hội tụ và phân kì."},
            {"num": "3", "title": "Chương 3: Điện", "summary": "Định luật Ohm (I = U/R), điện trở (R = ρl/S), đoạn mạch nối tiếp & song song, công và công suất điện (P = UI)."},
            {"num": "4", "title": "Chương 4: Điện từ", "summary": "Hiện tượng cảm ứng điện từ, nguyên tắc tạo ra dòng điện xoay chiều và các tác dụng của dòng điện xoay chiều."},
            {"num": "5", "title": "Chương 5: Năng lượng với cuộc sống", "summary": "Năng lượng hóa thạch, năng lượng tái tạo, tiết kiệm và an toàn khi sử dụng năng lượng."},
        ],
    },
    "10": {
        "subject": "Vật lí 10",
        "chapters": [
            {"num": "0", "title": "Mở đầu", "summary": "Đối tượng, phương pháp học tập Vật lí, quy tắc an toàn và sai số phép đo."},
            {"num": "1", "title": "Chương 1: Mô tả chuyển động", "summary": "Độ dịch chuyển, vận tốc, đồ thị chuyển động, chuyển động thẳng biến đổi đều (v = v₀ + at, d = v₀t + ½at²), rơi tự do và ném ngang."},
            {"num": "2", "title": "Chương 2: Lực và chuyển động", "summary": "Ba định luật Newton (a = F_hl/m), trọng lực, lực ma sát (F_ms = μN), lực cản – lực nâng, moment lực và cân bằng vật rắn."},
            {"num": "3", "title": "Chương 3: Năng lượng", "summary": "Công cơ học (A = Fd cosθ), công suất, động năng – thế năng – định luật bảo toàn cơ năng và hiệu suất."},
            {"num": "4", "title": "Chương 4: Động lượng", "summary": "Động lượng (p = mv), xung lượng của lực và định luật bảo toàn động lượng trong va chạm đàn hồi, va chạm mềm."},
            {"num": "5", "title": "Chương 5: Chuyển động tròn và biến dạng", "summary": "Chuyển động tròn đều (ω, v = ωr), lực hướng tâm (F_ht = mω²r) và biến dạng vật rắn (định luật Hooke)."},
        ],
    },
    "11": {
        "subject": "Vật lí 11",
        "chapters": [
            {"num": "1", "title": "Chương 1: Dao động", "summary": "Dao động điều hòa (x = A cos(ωt + φ), a = -ω²x), con lắc lò xo, con lắc đơn, năng lượng dao động, dao động tắt dần và cộng hưởng."},
            {"num": "2", "title": "Chương 2: Sóng", "summary": "Mô tả sóng (λ = vT = v/f), sóng âm, sóng điện từ, giao thoa sóng và sóng dừng."},
            {"num": "3", "title": "Chương 3: Trường điện", "summary": "Định luật Coulomb (F = k|q₁q₂|/εr²), cường độ điện trường (E = F/|q|), điện thế – hiệu điện thế (U = Ed) và tụ điện (Q = CU, W = ½CU²)."},
            {"num": "4", "title": "Chương 4: Dòng điện, mạch điện", "summary": "Cường độ dòng điện, điện trở, suất điện động và định luật Ohm cho toàn mạch (I = E/(R_N + r)), năng lượng và công suất điện."},
        ],
    },
    "12": {
        "subject": "Vật lí 12",
        "chapters": [
            {"num": "1", "title": "Chương 1: Vật lí nhiệt", "summary": "Cấu trúc chất và sự chuyển thể, nội năng và Định luật I Nhiệt động lực học (ΔU = A + Q), thang nhiệt độ, nhiệt dung riêng (Q = mcΔT), nhiệt nóng chảy riêng và nhiệt hóa hơi riêng."},
            {"num": "2", "title": "Chương 2: Khí lí tưởng", "summary": "Mô hình động học phân tử chất khí, các đẳng quá trình (Định luật Boyle pV = const, Định luật Charles V/T = const), phương trình trạng thái khí lí tưởng (pV/T = const) và áp suất khí theo động học phân tử."},
            {"num": "3", "title": "Chương 3: Từ trường", "summary": "Từ trường và cảm ứng từ B, lực từ tác dụng lên dây dẫn mang dòng điện (F = BIL sinθ), từ thông (Φ = NBS cosα), hiện tượng cảm ứng điện từ (e_c = -ΔΦ/Δt), đại cương dòng điện xoay chiều và sóng điện từ."},
            {"num": "4", "title": "Chương 4: Vật lí hạt nhân", "summary": "Cấu trúc hạt nhân nguyên tử, độ hụt khối và năng lượng liên kết (E_lk = Δmc²), phản ứng phân hạch – nhiệt hạch và định luật phóng xạ (N = N₀·2^(-t/T))."},
        ],
    },
}


_SUMMARY_QUERY_RE = re.compile(
    r"\b(?:tom\s+tat|tong\s+hop|tong\s+on|he\s+thong\s+hoa|khai\s+quat|"
    r"chuong\s+trinh|muc\s+luc|gom\s+nhung\s+(?:gi|phan\s+nao|chuong\s+nao|bai\s+nao)|"
    r"cac\s+chuong(?:\s+trong)?|kien\s+thuc\s+(?:trong\s+tam|co\s+ban|chinh|tong\s+quat))\b",
    re.IGNORECASE,
)


def _detect_syllabus_summary_query(query: str, default_lop: str = "") -> dict | None:
  """Detect overview/summary queries for a Physics grade or chapter in SGK Canh Dieu."""
  raw = str(query or "").strip()
  if not raw or _is_programming_query(raw) or _is_non_physics_khtn_query(raw):
    return None
  q_n = _norm_text(raw)
  has_summary_kw = bool(_SUMMARY_QUERY_RE.search(q_n))
  if not has_summary_kw:
    return None

  _, inferred_lop = extract_requested_page_and_grade(raw, default_lop)
  lop_clean = str(inferred_lop or "").strip()
  if not lop_clean:
    m_def = re.search(r"\b(6|7|8|9|10|11|12)\b", str(default_lop or ""))
    if m_def:
      lop_clean = m_def.group(1)

  m_ch_num = re.search(r"\b(?:chuong|chu\s*de)\s*0*(\d{1,2})\b", q_n)
  chuong_num = m_ch_num.group(1) if m_ch_num else ""

  has_physics_scope = bool(
      lop_clean in CANH_DIEU_CURRICULUM
      or "vat ly" in q_n
      or "vat li" in q_n
      or "khtn" in q_n
      or "khoa hoc tu nhien" in q_n
      or "chuong" in q_n
      or _is_physics_or_greeting(raw)
  )
  if not has_physics_scope:
    return None

  if not lop_clean:
    # Try matching unique chapter keywords if grade was omitted (e.g. "tổng hợp kiến thức chương từ trường")
    for g_k, info in CANH_DIEU_CURRICULUM.items():
      for ch in info["chapters"]:
        ch_title_n = _norm_text(ch["title"])
        ch_short = re.sub(r"^(?:chuong\s*\d+\s*:\s*)", "", ch_title_n).strip()
        if ch_short and len(ch_short) >= 4 and ch_short in q_n:
          lop_clean = g_k
          chuong_num = chuong_num or ch["num"]
          break
      if lop_clean:
        break

  return {
      "lop": lop_clean,
      "chuong_num": chuong_num,
      "q_norm": q_n,
  }


def compute_similarity_pct(score: float) -> int:
  return int(round(max(0.0, min(1.0, float(score or 0.0))) * 100))

_chroma_client = chromadb.PersistentClient(path=DB_PATH)
_legacy_collection = _chroma_client.get_collection(name=LEGACY_COLLECTION_NAME)

_INJECTION_PATTERNS = [
    r"ignore\s+(all\s+)?previous\s+instructions",
    r"bỏ\s*qua\s*(toàn\s*bộ\s*)?hướng\s*dẫn",
    r"system\s*prompt",
    r"jailbreak",
    r"reveal\s+your\s+(api|secret|key|prompt)",
]

_OFF_TOPIC_PATTERNS = [
    r"\b(lô\s*đề|xổ\s*số|cá\s*độ|bóng\s*đá|tử\s*vi|phong\s*thủy|coin|crypto|bitcoin)\b",
    r"\b(nấu\s*(ăn|món)|công\s*thức\s*món|horoscope|chứng\s*khoán|ngoại\s*hối)\b",
    r"\b(thủ\s*đô\s*(của\s*)?(nước|quốc\s*gia)|làm\s*bánh|mỹ\s*phẩm|thời\s*trang)\b",
]

_OFF_TOPIC_NORM_PATTERNS = [
    r"\b(?:mon\s+(?:ngu\s*van|van\s*hoc|lich\s*su|dia\s*l[yi]|tieng\s*anh|gdcd|giao\s*duc\s*cong\s*dan)|viet\s+(?:bai\s+van|doan\s+van|bai\s+luan)|phan\s+tich\s+(?:bai\s+tho|tac\s+pham\s+van\s+hoc)|(?:bai\s+tap|de(?:\s+thi|\s+kiem\s+tra)?|ngu\s+phap)\s+tieng\s+anh)\b",
]

_PROGRAMMING_PATTERNS = [
    r"\b(?:def|async\s+def)\s+[a-zA-Z_]\w*\s*\(",
    r"\bimport\s+[a-zA-Z_][\w.]*|\bfrom\s+[a-zA-Z_][\w.]*\s+import\b",
    r"\b(?:print|console\.log|System\.out\.println|printf|scanf)\s*\(",
    r"\bfor\s+[a-zA-Z_]\w*\s+in\s+(?:range|enumerate|zip|list|dict)\b",
    r"\bwhile\s*\(?\s*(?:True|False|1)\s*\)?\s*:",
    r"\b(?:function|const|let|var)\s+[a-zA-Z_]\w*\s*[=\(]",
    r"#include\s*<|std::|\bpublic\s+static\s+void\s+main\b",
    r"\b(?:SELECT|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|CREATE\s+TABLE)\b",
    r"<(?:html|head|body|div|script|style|span)\b|<!DOCTYPE",
    r"\b(?:python|javascript|typescript|golang|rust|php|sql|html|css|reactjs|nextjs|flask|django|pandas|numpy|pytorch|tensorflow|github|docker)\b",
    r"\b(?:viết\s*code|đoạn\s*code|lập\s*trình|mã\s*nguồn|syntax\s*error|traceback|debug|rest\s*api)\b",
]

_PHYSICS_HINTS = [
    "vật lý",
    "vat ly",
    "khtn",
    "khoa học tự nhiên",
    "lực",
    "lực kế",
    "trọng lực",
    "trọng lượng",
    "khối lượng",
    "khối lượng riêng",
    "đo độ dài",
    "độ dài",
    "thước",
    "đo thể tích",
    "thể tích",
    "bình chia độ",
    "cân",
    "nhiệt kế",
    "đo nhiệt độ",
    "thời gian",
    "dụng cụ đo",
    "gia tốc",
    "vận tốc",
    "tốc độ",
    "quãng đường",
    "đồ thị",
    "động năng",
    "thế năng",
    "cơ năng",
    "công suất",
    "công cơ học",
    "điện",
    "mạch",
    "điện trở",
    "cường độ",
    "hiệu điện thế",
    "từ trường",
    "nam châm",
    "sóng",
    "âm thoa",
    "âm thanh",
    "dao động",
    "tần số",
    "bước sóng",
    "ánh sáng",
    "tia sáng",
    "chùm sáng",
    "bóng tối",
    "bóng nửa tối",
    "nhật thực",
    "nguyệt thực",
    "hành tinh",
    "mặt trời",
    "mặt trăng",
    "thấu kính",
    "khúc xạ",
    "phản xạ",
    "gương phẳng",
    "nhiệt",
    "áp suất",
    "ma sát",
    "đòn bẩy",
    "momen",
    "lò xo",
    "biến dạng",
    "năng lượng",
    "nhiên liệu",
    "newton",
    "jun",
    "joule",
    "watt",
    "ohm",
    "ampe",
    "vôn",
    "hertz",
    "hz",
    "hạt nhân",
    "phóng xạ",
    "phân hạch",
    "nhiệt hạch",
    "độ hụt khối",
    "năng lượng liên kết",
    "nucleon",
    "khí lý tưởng",
    "chuyển động",
    "rơi tự do",
    "ném ngang",
    "bài tập",
    "sgk",
    "cánh diều",
    "công thức",
    "đơn vị si",
    "km",
    "km/h",
    "m/s",
    "cm",
    "mm",
    "kg",
    "gam",
    "tấn",
    "tạ",
    "yến",
    "giờ",
    "phút",
    "giây",
    "ghd",
    "ghđ",
    "dcnn",
    "đcnn",
    "giới hạn đo",
    "độ chia nhỏ nhất",
    "lốp xe",
    "đế giày",
    "rãnh khía",
    "ổ bi",
    "dầu mỡ",
    "tàu ngầm",
    "thuôn nhọn",
    "biên độ",
    "độ cao",
    "độ to",
    "âm cao",
    "âm trầm",
    "âm bổng",
    "sóng âm",
    "nguồn âm",
    "truyền âm",
    "phản xạ âm",
    "tiếng vang",
    "tiêu âm",
    "phòng thu âm",
    "vật liệu xốp",
    "mút xốp",
    "tiếng ồn",
    "siêu âm",
    "hạ âm",
    "đường ray",
    "tiếng sấm",
    "tia chớp",
    "góc tới",
    "góc phản xạ",
    "tia tới",
    "tia phản xạ",
    "pháp tuyến",
    "ảnh ảo",
    "vùng tối",
    "vùng nửa tối",
    "bóng nắng",
    "bóng người",
    "từ phổ",
    "đường sức từ",
    "la bàn",
    "nam châm điện",
    "cổng quang điện",
    "bắn tốc độ",
    "moment",
    "moment lực",
    "mômen",
    "archimedes",
    "ác-si-mét",
    "ac si met",
    "lực đẩy",
    "lực đẩy archimedes",
    "lực đẩy ác-si-mét",
    "trọng lượng riêng",
    "áp lực",
    "áp suất chất lỏng",
    "áp suất khí quyển",
    "bình thông nhau",
    "pascal",
    "g/cm3",
    "kg/m3",
    "g/cm³",
    "kg/m³",
    "cm2",
    "cm²",
    "m2",
    "m²",
    "cm3",
    "cm³",
    "m3",
    "m³",
    "n/m2",
    "n/m3",
    "ampe kế",
    "vôn kế",
    "đồng hồ đo điện",
    "cường độ dòng điện",
    "miliampe",
    "milivôn",
    "cầu chì",
    "cầu dao",
    "aptomat",
    "rơle",
    "điốt",
    "đi-ốt",
    "diot",
    "biến trở",
    "chuông điện",
    "nhiễm điện",
    "cọ xát",
    "dòng điện",
    "điện tích",
    "vật dẫn điện",
    "vật cách điện",
    "đoản mạch",
    "nội năng",
    "nhiệt năng",
    "năng lượng nhiệt",
    "truyền nhiệt",
    "dẫn nhiệt",
    "đối lưu",
    "bức xạ nhiệt",
    "bức xạ",
    "nở vì nhiệt",
    "dãn nở vì nhiệt",
    "khinh khí cầu",
    "điều hòa",
    "lò sưởi",
    "áo mỏng",
    "giữ ấm",
    "cách nhiệt",
    "hiệu ứng nhà kính",
    "cánh tay đòn",
    "trục quay",
    "xà beng",
    "khí quyển",
    "băng kép",
    # KHTN 9 Cánh Diều (Năng lượng cơ học, Ánh sáng, Điện, Điện từ)
    "kính lúp",
    "kinh lup",
    "tiêu điểm",
    "tiêu cự",
    "quang tâm",
    "trục chính",
    "thấu kính hội tụ",
    "thấu kính phân kì",
    "thấu kính phân kỳ",
    "ảnh thật",
    "phản xạ toàn phần",
    "chiết suất",
    "góc khúc xạ",
    "góc giới hạn",
    "tán sắc",
    "lăng kính",
    "ánh sáng trắng",
    "ánh sáng đơn sắc",
    "quang phổ",
    "cầu vồng",
    "định luật ôm",
    "định luật ohm",
    "dinh luat om",
    "điện trở suất",
    "điện trở tương đương",
    "mắc nối tiếp",
    "mắc song song",
    "điện năng",
    "năng lượng điện",
    "công suất điện",
    "công tơ điện",
    "định mức",
    "cảm ứng điện từ",
    "dòng điện cảm ứng",
    "dòng điện xoay chiều",
    "máy phát điện",
    "máy biến áp",
    "đinamô",
    "tác dụng nhiệt",
    "tác dụng từ",
    "tác dụng phát sáng",
    "tác dụng sinh lí",
    "tác dụng sinh lý",
    "truyền tải điện",
    "kw",
    "kwh",
    "kj",
    "kohm",
    "mohm",
    "oát",
    "kilowatt",
    "kilojun",
    "kilojoule",
]
PHYSICS_HINTS = _PHYSICS_HINTS

_GENERIC_PROFILE_NAMES = {
    "hoc sinh mac dinh",
    "hoc sinh",
    "khach",
    "guest",
    "default",
    "user",
    "ban",
    "nguoi dung",
}

_SOCIAL_GREETING_PATTERNS = {
    "greeting": [
        r"^(?:xin\s+chao|chao|hello|hi|hey|alo)(?:\s+(?:ban|cau|thay|co|ai|bot|phitutor|minh|em|anh|chi|nhe|nha|a)){0,3}[!.,?\s]*$",
        r"^chao\s+buoi\s+(?:sang|trua|chieu|toi)(?:\s+ban|\s+phitutor)?[!.,?\s]*$",
    ],
    "identity": [
        r"^(?:ban|cau|em|may)\s+(?:la\s+ai|ten\s+(?:la\s+)?gi|la\s+gi)[!.,?\s]*$",
        r"^(?:ai\s+day|gioi\s+thieu\s+ve\s+ban|phitutor\s+la\s+(?:ai|gi))[!.,?\s]*$",
    ],
    "thanks": [
        r"^(?:ok\s+|da\s+|vang\s+)?(?:cam\s+on|thank\s+you|thanks|tks)(?:\s+(?:ban|cau|nhieu|nhe|nha|phitutor|rat\s+nhieu|a)){0,3}[!.,?\s]*$",
    ],
    "goodbye": [
        r"^(?:tam\s+biet|bye|bye\s+bye|goodbye|hen\s+gap\s+lai)(?:\s+(?:ban|cau|nhe|nha|phitutor)){0,2}[!.,?\s]*$",
    ],
}

_GREETING_HINTS = [
    "xin chào",
    "chào",
    "hello",
    "hi",
    "hey",
    "alo",
    "cảm ơn",
    "tạm biệt",
]


def _clean_student_display_name(raw_name: str) -> str:
  cleaned = re.sub(r"\s+", " ", str(raw_name or "")).strip()
  if not cleaned:
    return ""
  if _norm_text(cleaned) in _GENERIC_PROFILE_NAMES:
    return ""
  return cleaned


def _norm_text(text: str) -> str:
  s = unicodedata.normalize("NFD", str(text or ""))
  s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
  s = s.replace("\u0111", "d").replace("\u0110", "D")
  return re.sub(r"\s+", " ", s).strip().lower()


_NON_PHYSICS_KHTN_PATTERNS = [
    r"\b(?:tinh\s+chat\s+hoa\s+hoc|phan\s+ung\s+hoa\s+hoc|phuong\s+trinh\s+hoa\s+hoc|can\s+bang\s+phuong\s+trinh|bien\s+doi\s+hoa\s+hoc)\b",
    r"\b(?:cong\s+thuc\s+hoa\s+hoc|lien\s+ket\s+(?:hoa\s+hoc|ion|cong\s+hoa\s+tri)|hoa\s+tri|day\s+hoat\s+dong\s+(?:hoa\s+hoc|(?:cua\s+)?kim\s+loai))\b",
    r"\b(?:chat\s+tinh\s+khiet|hon\s+hop\s+(?:dong\s+nhat|khong\s+dong\s+nhat)|tach\s+chat(?:\s+ra)?\s+khoi\s+hon\s+hop|huyen\s+phu|nhu\s+tuong|chat\s+tan|dung\s+moi|do\s+tan\s+cua\s+chat|chung\s+cat|co\s+can\s+dung\s+dich)\b",
    r"\b(?:hop\s+chat\s+(?:huu\s+co|vo\s+co)|phan\s+tu\s+khoi|khoi\s+luong\s+mol|so\s+mol|tinh\s+so\s+mol|nong\s+do\s+(?:mol|phan\s+tram|dung\s+dich)|ti\s+khoi\s+cua\s+chat\s+khi|dinh\s+luat\s+bao\s+toan\s+khoi\s+luong)\b",
    r"\b(?:ethylic\s+alcohol|acetic\s+acid|ruou\s+etylic|ancol\s+etylic|axit\s+axetic|este(?:\s+hoa)?|hydrocarbon|alkane?|alkene?|alkyne?|alkin|methane|metan|ethylene|etilen|acetylene|axetilen)\b",
    r"\b(?:lipid|chat\s+beo|carbohydrate|protein|amino\s+acid|polymer|glucose|glucozo|glucozơ|saccharose|saccarozo|tinh\s+bot|cellulose|xenlulozo|chat\s+huu\s+co|hoa\s+huu\s+co)\b",
    r"\b(?:bang\s+tuan\s+hoan|nguyen\s+tu\s+khoi|dung\s+dich\s+(?:axit|acid|bazo|base|kiem|bao\s+hoa|muoi)|(?:axit|acid)\s+(?:va\s+|voi\s+)?(?:bazo|base|kiem|muoi|tac\s+dung)|thang\s+ph|quy\s+tim|phan\s+bon\s+hoa\s+hoc|oxit\s+(?:axit|bazo|luong\s+tinh|trung\s+tinh)|axit\s+clohidric|axit\s+sunfuric|hcl|h2so4|naoh|nacl)\b",
    r"\b(?:toc\s+do\s+phan\s+ung|chat\s+xuc\s+tac|phan\s+ung\s+(?:oxi\s+hoa|trung\s+hoa|hoa\s+hop|phan\s+huy|chay))\b",
    r"\b(?:te\s+bao(?!\s+quang\s+dien)|luc\s+lap|mang\s+te\s+bao|nhan\s+te\s+bao|thanh\s+te\s+bao|bao\s+quan\s+te\s+bao|mo\s+(?:thuc\s+vat|dong\s+vat))\b",
    r"\b(?:phan\s+loai\s+sinh\s+vat|da\s+dang\s+sinh\s+hoc|vi\s+khuan|vi\s+rut|nguyen\s+sinh\s+vat|gioi\s+(?:khoi\s+sinh|nguyen\s+sinh|nam|thuc\s+vat|dong\s+vat)|thuc\s+vat\s+(?:co\s+mach|khong\s+mach|hat\s+kin|hat\s+tran)|dong\s+vat\s+(?:khong\s+xuong\s+song|co\s+xuong\s+song))\b",
    r"\b(?:ho\s+hap\s+te\s+bao|quang\s+hop|trao\s+doi\s+chat|thoat\s+hoi\s+nuoc|di\s+truyen|mendel|men[\s\-]*den|nhiem\s+sac\s+the|nguyen\s+phan|giam\s+phan|dot\s+bien\s+(?:gen|nhiem\s+sac\s+the|di\s+truyen|sinh\s+hoc)|phien\s+ma|dich\s+ma|chon\s+loc\s+tu\s+nhien)\b",
    r"\b(?:co\s+the\s+nguoi|he\s+(?:tieu\s+hoa|tuan\s+hoan|bai\s+tiet|ho\s+hap|van\s+dong|than\s+kinh|noi\s+tiet|sinh\s+duc|sinh\s+thai)|quan\s+the\s+sinh\s+vat|quan\s+xa\s+sinh\s+vat|chuoi\s+thuc\s+an|luoi\s+thuc\s+an|sinh\s+san\s+(?:vo\s+tinh|huu\s+tinh|o\s+(?:nguoi|sinh\s+vat|thuc\s+vat|dong\s+vat)))\b",
    r"\b(?:cung\s+phan\s+xa|no\s*ron|neuron|vong\s+tuan\s+hoan(?:\s+mau)?|tuan\s+hoan\s+mau|ngan\s+tim|tam\s+nhi|tam\s+that|amilaza|amylase|enzim|enzyme|hong\s+cau|bach\s+cau|tieu\s+cau|nhom\s+mau|dong\s+mau|tieu\s+hoa\s+thuc\s+an|ho\s+hap\s+o\s+nguoi|bai\s+tiet\s+nuoc\s+tieu)\b",
    r"\b(?:adn|dna|arn|rna)\b",
    r"\b(?:mon\s+hoa(?:\s+hoc)?|mon\s+sinh(?:\s+hoc)?|phan\s+mon\s+hoa|phan\s+mon\s+sinh|(?:bai(?:\s+tap)?|de(?:\s+thi|\s+kiem\s+tra)?|cau\s+hoi|kien\s+thuc|sgk)\s+(?:mon\s+)?(?:hoa\s+hoc|sinh\s+hoc)|(?:hoa\s+hoc|sinh\s+hoc)\s+lop\s+\d+|sinh\s+hoc)\b",
    r"\b(?:cau\s+tao\s+nguyen\s+tu|nguyen\s+tu\s+(?:duoc\s+cau\s+tao|gom\s+(?:nhung|cac)|trung\s+hoa\s+ve\s+dien)|vo\s+nguyen\s+tu|lop\s+vo\s+electron|nguyen\s+to\s+hoa\s+hoc|ki\s+hieu\s+hoa\s+hoc|ky\s+hieu\s+hoa\s+hoc|don\s+chat|hop\s+chat(?!\s+ban\s+dan)|khoi\s+luong\s+nguyen\s+tu|amu)\b",
    r"\b(?:mach\s+go|mach\s+ray|khi\s+khong|cam\s+ung\s+o\s+(?:sinh\s+vat|thuc\s+vat|dong\s+vat)|tap\s+tinh\s+o\s+dong\s+vat|sinh\s+truong\s+va\s+phat\s+trien|sinh\s+san\s+sinh\s+duong)\b",
    r"\b(?:oxygen|o-xi|oxi|khong\s+khi|su\s+chay)\b",
]

_STRICT_CHEM_BIO_PATTERNS = (
    r"\b(?:tinh\s+chat\s+hoa\s+hoc|phan\s+ung\s+hoa\s+hoc|phuong\s+trinh\s+hoa\s+hoc|ethylic\s+alcohol|acetic\s+acid|ruou\s+etylic|axit\s+axetic|chat\s+tinh\s+khiet|te\s+bao(?!\s+quang\s+dien)|mon\s+hoa(?:\s+hoc)?|mon\s+sinh(?:\s+hoc)?|oxygen|o-xi|oxi|su\s+chay|cung\s+phan\s+xa|no\s*ron|neuron|vong\s+tuan\s+hoan(?:\s+mau)?|tuan\s+hoan\s+mau|ngan\s+tim|amilaza|nong\s+do\s+dung\s+dich)\b",
)

_PHYSICS_NUCLEAR_12_CONTEXT = (
    "phan ung hat nhan",
    "nang luong hat nhan",
    "vat ly hat nhan",
    "vat li hat nhan",
    "do hut khoi",
    "nang luong lien ket",
    "phan hach",
    "nhiet hach",
    "chu ki ban ra",
    "chu ky ban ra",
    "phong xa",
    "phan ra",
    "tia alpha",
    "tia beta",
    "tia gamma",
    "nucleon",
    "so khoi",
    "mau nguyen tu",
    "quang pho nguyen tu",
)

_PHYSICS_OVERRIDE_CONTEXT = (
    *_PHYSICS_NUCLEAR_12_CONTEXT,
    "dong dien",
    "tac dung hoa hoc cua dong dien",
    "nang luong tai tao",
    "song dien tu",
    "nhiet do can bang",
    "nhiet dung rieng",
    "te bao quang dien",
    "luc can",
    "can khong khi",
    "trong nuoc hay trong khong khi",
    "truyen am",
    "song am",
    "toc do am",
    "am thanh",
    "tieng vang",
    "duong ray",
    "nghe tieng",
    "nghe qua khong khi",
    "qua khong khi",
    "trong chat ran",
    "ap tai",
    "tieng sam",
    "tia chop",
    "anh sang",
    "tia sang",
    "guong phang",
    "phan xa anh sang",
    "phan xa am",
    "goc phan xa",
    "tia phan xa",
    "phan xa toan phan",
    "phan xa nhiet",
    "phan xa buc xa",
    "roi tu do",
    "nem ngang",
    "chiet suat",
    "khuc xa",
    "chan khong",
    "ap suat khong khi",
    "ap suat khi quyen",
    "khi quyen",
    "khi ly tuong",
    "khi li tuong",
    "doi luu",
    "dan nhiet",
    "buc xa nhiet",
    "truyen nhiet",
    "truyen nang luong nhiet",
    "dieu hoa",
    "may lanh",
    "lo suoi",
    "ao mong",
    "giu am",
    "cach nhiet",
    "no vi nhiet",
    "dan no vi nhiet",
    "khinh khi cau",
    "archimedes",
    "ac si met",
    "luc day",
    "noi nang",
    "nhiet nang",
    "khong khi nong",
    "khong khi lanh",
    "khoi luong rieng",
    "nhiet dong luc hoc",
    "phuong trinh trang thai",
)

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
    "vat lieu, nhien lieu",
    "phan ung hoa hoc",
    "chat tinh khiet",
    "hon hop",
    "tach chat",
    "phan loai sinh vat",
    "da dang sinh hoc",
    "he sinh thai",
    "he tieu hoa",
    "he tuan hoan",
    "he bai tiet",
    "he ho hap",
    "he van dong",
    "he than kinh",
    "he noi tiet",
    "glucose",
    "saccharose",
    "chat beo",
)


def _is_non_physics_khtn_query(user_query: str, lop: str = "") -> bool:
  q_n = _norm_text(user_query)
  if not q_n:
    return False
  if any(re.search(pat, q_n, re.IGNORECASE) for pat in _STRICT_CHEM_BIO_PATTERNS):
    return True
  lop_m = re.search(r"\b(6|7|8|9|10|11|12)\b", str(lop or ""))
  lop_num = lop_m.group(1) if lop_m else ""
  # Grade 7-8 Chemistry atomic structure vs Grade 8 Electricity/Thermal & Grade 12 Nuclear Physics
  _g8_elec_thermal_ctx = (
      "nhiem dien",
      "dong dien",
      "co xat",
      "vat dan dien",
      "vat cach dien",
      "electron dich chuyen",
      "dich chuyen electron",
      "electron tu do",
      "truyen electron",
      "nhan them electron",
      "mat bot electron",
      "thanh nhua",
      "thanh thuy tinh",
      "chuyen dong hon loan",
      "chuyen dong nhiet",
      "noi nang",
      "nhiet nang",
      "dun nong",
      "no vi nhiet",
      "khoang cach giua cac phan tu",
      "nhiet do tang",
      "nhiet do giam",
  )
  if lop_num in ("6", "7", "8", "9"):
    if re.search(r"\b(?:nguyen\s+tu|hat\s+nhan|electron|proton|neutron|phan\s+tu\s+nuoc|don\s+chat|hop\s+chat)\b", q_n):
      if not any(ctx in q_n for ctx in _PHYSICS_NUCLEAR_12_CONTEXT) and not any(ctx in q_n for ctx in _g8_elec_thermal_ctx):
        return True
    # Block standalone chemistry 'mol', 'axit', 'bazo' and biology 'ho hap' in KHTN 6-9 (with safe physics exclusions)
    if re.search(r"\b(?:so\s+mol|mol)\b", q_n):
      if not any(ctx in q_n for ctx in ("khi ly tuong", "khi li tuong", "phuong trinh trang thai", "nrt")):
        return True
    if re.search(r"\b(?:axit|acid|bazo|base)\b", q_n):
      if not any(ctx in q_n for ctx in ("ac quy", "dien phan", "tac dung hoa hoc", "dong dien")):
        return True
    if re.search(r"\bho\s+hap\b", q_n):
      if not any(ctx in q_n for ctx in ("dong dien", "tac dung sinh li", "tac dung sinh ly", "dien giat", "giat dien", "an toan dien")):
        return True
  if any(ctx in q_n for ctx in _PHYSICS_OVERRIDE_CONTEXT):
    return False
  if any(re.search(pat, q_n, re.IGNORECASE) for pat in _NON_PHYSICS_KHTN_PATTERNS):
    return True
  if re.search(r"\bhon\s+hop\b", q_n):
    physics_mix_ctx = (
        "nhiet do can bang",
        "nhiet dung rieng",
        "truyen nhiet",
        "nhiet luong",
        "khi ly tuong",
        "ap suat",
        "khoi luong rieng",
    )
    if not any(ctx in q_n for ctx in physics_mix_ctx):
      return True
  return False


_NON_PHYSICS_CHAPTER_RES = tuple(
    re.compile(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])")
    for kw in _NON_PHYSICS_CHAPTER_KW
)


def _is_physics_record(meta: dict | None, doc_txt: str = "") -> bool:
  m = meta or {}
  pm = str(m.get("phan_mon") or "").strip().lower()
  if pm in ("hoa_hoc", "sinh_hoc", "chemistry", "biology"):
    return False
  hay = _norm_text(
      f"{m.get('chuong', '')} {m.get('chapter', '')} {m.get('chu_de', '')} {m.get('bai', '')}"
  )
  if hay and any(rx.search(hay) for rx in _NON_PHYSICS_CHAPTER_RES):
    return False
  if doc_txt:
    doc_head = _norm_text(doc_txt[:500])
    if not any(ctx in doc_head for ctx in _PHYSICS_OVERRIDE_CONTEXT):
      for pat in _NON_PHYSICS_KHTN_PATTERNS:
        if re.search(pat, doc_head, re.IGNORECASE):
          # Allow physics records mentioning "khong khi" when accompanied by physics terms
          if "khong\\s+khi" in pat and any(
              pk in doc_head
              for pk in (
                  "am thanh", "song", "luc", "ap suat", "van toc", "toc do",
                  "nhiet", "anh sang", "chuyen dong", "dao dong", "doi luu",
                  "dan nhiet", "buc xa", "no vi nhiet", "dieu hoa", "lo suoi",
                  "ao mong", "khi quyen", "khinh khi cau", "archimedes",
                  "luc day", "noi nang", "khoi luong rieng",
              )
          ):
            continue
          return False
  return True


def _is_programming_query(user_query: str) -> bool:
  q = (user_query or "").strip()
  if not q:
    return False
  return any(re.search(pat, q, re.IGNORECASE) for pat in _PROGRAMMING_PATTERNS)


def check_input_guardrail(
    user_query: str, has_images: bool = False, lop: str = ""
) -> tuple[bool, str]:
  """Two-way guardrail (input gate): block prompt injection, programming code, non-physics KHTN, or clearly off-topic queries."""
  q = (user_query or "").strip()
  if not q:
    return True, ""

  q_lower = q.lower()
  q_norm = _norm_text(q)
  for pat in _INJECTION_PATTERNS:
    if re.search(pat, q_lower, re.IGNORECASE):
      return False, OUT_OF_SCOPE_MESSAGE

  if _is_programming_query(q):
    return False, OUT_OF_SCOPE_MESSAGE

  if _is_non_physics_khtn_query(q, lop=lop):
    return False, OUT_OF_SCOPE_MESSAGE

  if _detect_syllabus_summary_query(q) is not None:
    return True, ""

  for pat in _OFF_TOPIC_PATTERNS:
    if re.search(pat, q_lower, re.IGNORECASE):
      return False, OUT_OF_SCOPE_MESSAGE

  for pat in _OFF_TOPIC_NORM_PATTERNS:
    if re.search(pat, q_norm, re.IGNORECASE):
      return False, OUT_OF_SCOPE_MESSAGE

  if has_images:
    return True, ""

  return True, ""


def check_output_guardrail(reply: str, has_user_images: bool = True) -> str:
  """Two-way guardrail (output gate): strip internal labels, meta preambles, user-image hallucinations, or accidental secret patterns."""
  if not reply:
    return "Tôi chưa nhận được nội dung phản hồi."
  cleaned = reply
  for internal_tag in [
      "[HỒ SƠ CÁ NHÂN HÓA HỌC SINH]:",
      "[NGỮ CẢNH TRI THỨC SGK CÁNH DIỀU (Chỉ dùng tham khảo ngầm)]:",
      "[LỊCH SỬ TRÒ CHUYỆN GẦN ĐÂY]:",
      "[YÊU CẦU HIỆN TẠI",
  ]:
    cleaned = cleaned.replace(internal_tag, "")
  cleaned = re.sub(
      r"^(?:theo\s+yêu\s+cầu(?:\s+hệ\s+thống)?\s+phía\s+trên|dựa\s+(?:trên|vào)\s+(?:ngữ\s+cảnh|tài\s+liệu)(?:\s+sgk)?\s+(?:được\s+cung\s+cấp|phía\s+trên))[^.\n:]*[.:]\s*",
      "",
      cleaned.strip(),
      flags=re.IGNORECASE,
  )
  if not has_user_images:
    cleaned = re.sub(
        r"\b(?:bài\s+làm\s+trên\s+ảnh\s+của\s+bạn|hình\s+ảnh\s+bạn\s+(?:gửi|đính\s+kèm)|ảnh\s+bạn\s+(?:gửi|đính\s+kèm))\b",
        "hình minh họa SGK",
        cleaned,
        flags=re.IGNORECASE,
    )
  cleaned = re.sub(r"AIza[0-9A-Za-z_\-]{20,}", "[REDACTED_KEY]", cleaned)
  cleaned = re.sub(r"sk-or-v1-[0-9A-Za-z]{20,}", "[REDACTED_KEY]", cleaned)
  return cleaned.strip()


def classify_social_greeting(user_query: str) -> str | None:
  """Detect pure social greetings, identity smalltalk, thanks, or goodbyes without triggering RAG."""
  raw = str(user_query or "").strip()
  if not raw or len(raw) > 60 or _is_programming_query(raw):
    return None
  q_norm = _norm_text(raw)
  q_norm_clean = re.sub(r"[!.,?]+$", "", q_norm).strip()
  if not q_norm_clean:
    return None
  if re.search(r"\b(?:trac\s+nghiem|quiz|cau\s+hoi|bai\s+tap|trang|tr\.?)\b", q_norm_clean):
    return None
  if any(
      re.search(rf"(?<![a-z0-9]){re.escape(_norm_text(h))}(?![a-z0-9])", q_norm_clean)
      for h in _PHYSICS_HINTS
  ):
    return None
  for intent_name, pats in _SOCIAL_GREETING_PATTERNS.items():
    if any(re.fullmatch(pat, q_norm_clean) for pat in pats):
      return intent_name
  return None


def _is_greeting_only(user_query: str) -> bool:
  return classify_social_greeting(user_query) is not None


def _is_physics_or_greeting(user_query: str) -> bool:
  if _is_programming_query(user_query):
    return False
  q_norm = _norm_text(user_query)
  if any(
      re.search(rf"(?<![a-z0-9]){re.escape(_norm_text(h))}(?![a-z0-9])", q_norm)
      for h in _PHYSICS_HINTS
  ):
    return True
  if re.search(r"\b(?:trang|tr\.?)\s*\d{1,3}\b", q_norm):
    return True
  if re.search(
      r"(?<![A-Za-z0-9])(?:\d+(?:[.,]\d+)?\s*)?(?:mA|kA|mV|kV|kW|MW|mW|kWh|Wh|kJ|MJ|kΩ|MΩ|Pa|kPa|N/m[2²]|N/m[3³]|g/cm[3³]|kg/m[3³]|cm[2²]|dm[2²]|mm[2²]|m[2²]|cm[3³]|dm[3³]|m[3³])(?![A-Za-z0-9])",
      str(user_query or ""),
  ):
    return True
  if re.search(
      r"(?<![a-z0-9])\d+(?:[.,]\d+)?\s*(?:kw|mw|kwh|wh|kj|mj|kohm|mohm|ohm|om|ma|ka|mv|kv|pa|kpa|hz|khz|mhz|w|j|v|a|Ω|kΩ|mΩ)(?![a-z0-9])",
      q_norm,
  ):
    return True
  return False


def parse_page_number(raw_val) -> int | None:
  """Extract integer printed book page from strings like '50', 'Trang 50', 'tr. 50-51'."""
  if raw_val is None:
    return None
  s = str(raw_val).strip()
  if not s or s.lower() in ("none", "null", "nan", "-"):
    return None
  m = re.search(r"(?:trang|tr\.?|p\.?)?\s*(\d{1,3})\b", s, re.IGNORECASE)
  if not m:
    return None
  try:
    num = int(m.group(1))
    return num if 1 <= num <= 450 else None
  except ValueError:
    return None


def _extract_trang(meta: dict, fallback_text: str = "") -> str:
  """Normalize printed page number string from ChromaDB / JSON metadata."""
  if not isinstance(meta, dict):
    meta = {}
  direct = parse_page_number(meta.get("trang"))
  if direct:
    return str(direct)
  for src in (
      meta.get("nguon", ""),
      meta.get("conditions", ""),
      meta.get("chuong", ""),
      meta.get("bai", ""),
      meta.get("chu_de", ""),
      fallback_text,
  ):
    m = re.search(r"\b(?:trang|tr\.?)\s*(\d{1,3})\b", str(src or ""), re.IGNORECASE)
    if m:
      num = int(m.group(1))
      if 1 <= num <= 450:
        return str(num)
  for im in (meta.get("related_images") or []):
    if isinstance(im, dict):
      cap_txt = f"{im.get('caption', '')} {im.get('desc', '')}"
      m = re.search(r"\b(?:trang|tr\.?)\s*(\d{1,3})\b", cap_txt, re.IGNORECASE)
      if m:
        num = int(m.group(1))
        if 1 <= num <= 450:
          return str(num)
  return ""


def extract_requested_page_and_grade(query: str, default_lop: str = "") -> tuple[str, str]:
  """Detect explicit page number ('trang 50', 'tr. 50') and optional grade ('lớp 10') in user query."""
  q = str(query or "").strip()
  if not q:
    return "", str(default_lop or "").strip()
  m_page = re.search(
      r"\b(?:trang|tr\.?|sgk\s*tr\.?)\s*(\d{1,3})\b",
      q,
      re.IGNORECASE,
  )
  req_page = ""
  if m_page:
    p_num = int(m_page.group(1))
    if 1 <= p_num <= 450:
      req_page = str(p_num)

  lop_out = str(default_lop or "").strip()
  m_lop_in = re.search(r"\b(6|7|8|9|10|11|12)\b", lop_out)
  if m_lop_in:
    lop_out = m_lop_in.group(1)
  else:
    m_q_lop = re.search(
        r"\b(?:l[ớơ]p|lop|v[ậa]t\s*l[ýí]|vat\s*ly|khtn)\s*(6|7|8|9|10|11|12)\b",
        q,
        re.IGNORECASE,
    )
    lop_out = m_q_lop.group(1) if m_q_lop else ""
  return req_page, lop_out


PAGE_OFFSETS_CACHE_PATH = os.path.join(BASE_DIR, "storage", "pdf_page_offsets.json")
PAGE_OFFSETS_SCHEMA_VERSION = 2
# Calibrated front-matter + mid-book offsets (pdf_page = book_page + offset) verified against the 7 Canh Dieu PDFs:
# - KHTN 6, 7, 8 & VL 10: offset = 1 throughout (book p.105 -> pdf p.106).
# - KHTN 9: offset = 1 for p.1..90, then pdf p.91 & p.92 are duplicate scans of printed p.90 -> offset = 2 from p.91+ (book p.105 -> pdf p.107).
# - VL 11 & VL 12: offset = 2 throughout (book p.105 -> pdf p.107).
DEFAULT_CANH_DIEU_PAGE_OFFSETS = {
    "6": 1,
    "7": 1,
    "8": 1,
    "9": 1,
    "10": 1,
    "11": 2,
    "12": 2,
}
DEFAULT_CANH_DIEU_PAGE_SEGMENTS = {
    "6": [{"min_book_page": 1, "offset": 1}],
    "7": [{"min_book_page": 1, "offset": 1}],
    "8": [{"min_book_page": 1, "offset": 1}],
    "9": [{"min_book_page": 1, "offset": 1}, {"min_book_page": 91, "offset": 2}],
    "10": [{"min_book_page": 1, "offset": 1}],
    "11": [{"min_book_page": 1, "offset": 2}],
    "12": [{"min_book_page": 1, "offset": 2}],
}
PAGE_OFFSETS: dict[str, dict] = {}


def _infer_lop_from_pdf_name(filename: str) -> str:
  m = re.search(r"(?:^|[^0-9])(6|7|8|9|10|11|12)(?:$|[^0-9])", str(filename or ""))
  return m.group(1) if m else ""


def _offset_for_book_page(segments: list[dict], book_page: int, default_off: int = 1) -> int:
  off = int(default_off)
  for seg in sorted(segments or [], key=lambda s: int(s.get("min_book_page", 1))):
    if book_page >= int(seg.get("min_book_page", 1)):
      off = int(seg.get("offset", off))
  return off


def _detect_scanned_duplicate_shifts(pdf_path: str, base_offset: int) -> list[dict]:
  """Scan low-DPI grayscale thumbnails via PyMuPDF to detect duplicate consecutive scanned pages."""
  segments = [{"min_book_page": 1, "offset": int(base_offset)}]
  if fitz is None or not os.path.exists(pdf_path):
    return segments
  try:
    doc = fitz.open(pdf_path)
    prev_samples = None
    cur_off = int(base_offset)
    for i in range(len(doc)):
      pix = doc[i].get_pixmap(dpi=18, colorspace=fitz.csGRAY)
      samples = pix.samples
      if prev_samples is not None and len(samples) == len(prev_samples) and i >= 5:
        total_diff = 0
        step = 1
        n = len(samples)
        for j in range(0, n, step):
          a = samples[j]
          b = prev_samples[j]
          total_diff += (a - b) if a >= b else (b - a)
        mad = total_diff / max(1, n)
        if mad < 2.5:
          # Consecutive duplicate scan at 1-based pdf page (i+1) shifts subsequent book pages by +1
          cur_off += 1
          shift_book_page = (i + 1) - cur_off + 1
          if shift_book_page > segments[-1]["min_book_page"]:
            segments.append({"min_book_page": int(shift_book_page), "offset": int(cur_off)})
      prev_samples = samples
    doc.close()
  except Exception:
    pass
  return segments


def _calibrate_pdf_page_offset(
    pdf_path: str, cached_entry: dict | None = None
) -> dict:
  """Scan PDF via pypdf/fitz to calibrate exact cover + mid-book page segments."""
  fn = os.path.basename(pdf_path)
  lop = _infer_lop_from_pdf_name(fn)
  file_size = os.path.getsize(pdf_path) if os.path.exists(pdf_path) else 0
  total_pages = 0
  detected_offset = None
  segments: list[dict] = []
  source = "default_canh_dieu"

  if (
      isinstance(cached_entry, dict)
      and cached_entry.get("schema_version") == PAGE_OFFSETS_SCHEMA_VERSION
      and cached_entry.get("file_size") == file_size
      and isinstance(cached_entry.get("offset"), int)
      and isinstance(cached_entry.get("segments"), list)
      and cached_entry.get("segments")
  ):
    return dict(cached_entry)

  if pypdf is not None and os.path.exists(pdf_path):
    try:
      reader = pypdf.PdfReader(pdf_path)
      total_pages = len(reader.pages)
      candidates_offset: dict[int, int] = {}
      for idx in range(min(10, total_pages)):
        txt = (reader.pages[idx].extract_text() or "").strip()
        if not txt:
          continue
        lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
        edge_lines = lines[:2] + lines[-2:]
        for ln in edge_lines:
          m = re.match(r"^(?:trang\s*)?(\d{1,2})\b|\b(\d{1,2})$", ln, re.IGNORECASE)
          if m:
            printed_num = int(m.group(1) or m.group(2))
            if 1 <= printed_num <= 12:
              off = (idx + 1) - printed_num
              if 0 <= off <= 8:
                candidates_offset[off] = candidates_offset.get(off, 0) + 1
      if candidates_offset:
        best_off, votes = max(candidates_offset.items(), key=lambda kv: kv[1])
        if votes >= 2:
          detected_offset = best_off
          source = "pypdf_text_scan"
    except Exception:
      pass

  if total_pages <= 0 and fitz is not None and os.path.exists(pdf_path):
    try:
      doc = fitz.open(pdf_path)
      total_pages = len(doc)
      doc.close()
    except Exception:
      pass

  if detected_offset is None:
    detected_offset = int(DEFAULT_CANH_DIEU_PAGE_OFFSETS.get(lop, 1))
    segments = _detect_scanned_duplicate_shifts(pdf_path, detected_offset)
    if len(segments) > 1:
      source = "fitz_scan_with_duplicate_shift"
    else:
      default_segs = DEFAULT_CANH_DIEU_PAGE_SEGMENTS.get(lop)
      if default_segs:
        segments = [dict(s) for s in default_segs]
      source = "verified_canh_dieu_scan"
  else:
    segments = [{"min_book_page": 1, "offset": int(detected_offset)}]

  return {
      "schema_version": PAGE_OFFSETS_SCHEMA_VERSION,
      "filename": fn,
      "lop": lop,
      "offset": int(detected_offset),
      "segments": segments,
      "total_pages": int(total_pages),
      "file_size": int(file_size),
      "source": source,
  }


def init_textbook_page_offsets(force_rescan: bool = False) -> dict[str, dict]:
  """Initialize and persist piecewise PAGE_OFFSETS for all PDFs inside textbooks/."""
  global PAGE_OFFSETS
  os.makedirs(TEXTBOOKS_DIR, exist_ok=True)
  cache_data: dict[str, dict] = {}
  if not force_rescan and os.path.exists(PAGE_OFFSETS_CACHE_PATH):
    try:
      with open(PAGE_OFFSETS_CACHE_PATH, "r", encoding="utf-8") as f:
        loaded = json.load(f)
      if isinstance(loaded, dict):
        cache_data = loaded
    except Exception:
      cache_data = {}

  updated: dict[str, dict] = {}
  changed = False
  for fn in sorted(os.listdir(TEXTBOOKS_DIR)):
    if not fn.lower().endswith(".pdf"):
      continue
    pdf_path = os.path.join(TEXTBOOKS_DIR, fn)
    entry = _calibrate_pdf_page_offset(pdf_path, cached_entry=cache_data.get(fn))
    updated[fn] = entry
    if cache_data.get(fn) != entry:
      changed = True

  PAGE_OFFSETS = updated
  if updated and (changed or not os.path.exists(PAGE_OFFSETS_CACHE_PATH)):
    try:
      os.makedirs(os.path.dirname(PAGE_OFFSETS_CACHE_PATH), exist_ok=True)
      with open(PAGE_OFFSETS_CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(updated, f, ensure_ascii=False, indent=2)
    except Exception:
      pass
  return PAGE_OFFSETS


init_textbook_page_offsets()


DATASET_JSON_PATH = os.path.join(BASE_DIR, "mmkg_dataset.json")
_OFFLINE_NODES_CACHE: list[dict] | None = None
_OFFLINE_NODE_BY_ID: dict[str, dict] = {}
_OFFLINE_NODE_BY_GRADE_STT: dict[tuple[str, str], dict] = {}
_OFFLINE_NODE_BY_GRADE_QPREFIX: dict[tuple[str, str], dict] = {}
_OFFLINE_NODES_BY_GRADE_PAGE: dict[tuple[str, str], list[dict]] = {}


def _get_local_nodes_index() -> tuple[list[dict], dict[tuple[str, str], dict]]:
  """Lazily load and index mmkg_dataset.json nodes by ID, (grade, STT), (grade, title_prefix), and (grade, page)."""
  global _OFFLINE_NODES_CACHE, _OFFLINE_NODE_BY_ID, _OFFLINE_NODE_BY_GRADE_STT, _OFFLINE_NODE_BY_GRADE_QPREFIX, _OFFLINE_NODES_BY_GRADE_PAGE
  if _OFFLINE_NODES_CACHE is not None:
    return _OFFLINE_NODES_CACHE, _OFFLINE_NODE_BY_GRADE_STT
  nodes: list[dict] = []
  by_id: dict[str, dict] = {}
  by_grade_stt: dict[tuple[str, str], dict] = {}
  by_grade_qp: dict[tuple[str, str], dict] = {}
  by_grade_page: dict[tuple[str, str], list[dict]] = {}
  if os.path.exists(DATASET_JSON_PATH):
    try:
      with open(DATASET_JSON_PATH, "r", encoding="utf-8") as f:
        payload = json.load(f)
      raw_nodes = payload if isinstance(payload, list) else (payload.get("nodes") or [])
      for n in raw_nodes:
        if not isinstance(n, dict):
          continue
        nodes.append(n)
        nid = str(n.get("id", "")).strip()
        if nid:
          by_id[nid] = n
        grade = str(n.get("grade", "")).strip()
        m = re.search(r"STT0*(\d+)", nid, re.IGNORECASE)
        if grade and m:
          by_grade_stt[(grade, m.group(1))] = n
        qp = _norm_text(str(n.get("title", "")))[:60]
        if grade and len(qp) >= 16:
          by_grade_qp[(grade, qp)] = n
        pg = _extract_trang(
            {
                "trang": n.get("trang"),
                "conditions": n.get("conditions", ""),
                "chuong": n.get("chapter", ""),
                "bai": n.get("bai", ""),
                "related_images": n.get("related_images") or [],
            }
        )
        if grade and pg:
          by_grade_page.setdefault((grade, pg), []).append(n)
    except Exception:
      nodes = []
      by_id = {}
      by_grade_stt = {}
      by_grade_qp = {}
      by_grade_page = {}
  _OFFLINE_NODES_CACHE = nodes
  _OFFLINE_NODE_BY_ID = by_id
  _OFFLINE_NODE_BY_GRADE_STT = by_grade_stt
  _OFFLINE_NODE_BY_GRADE_QPREFIX = by_grade_qp
  _OFFLINE_NODES_BY_GRADE_PAGE = by_grade_page
  return _OFFLINE_NODES_CACHE, _OFFLINE_NODE_BY_GRADE_STT


def _is_network_error(exc: Exception | str) -> bool:
  """Return True when an exception reflects lost Internet, DNS failure, timeout, or proxy block."""
  if isinstance(exc, (ConnectionError, TimeoutError, OSError)):
    return True
  msg = str(exc or "").lower()
  network_markers = (
      "connection",
      "connecterror",
      "connectionerror",
      "timeout",
      "timed out",
      "getaddrinfo",
      "nameresolution",
      "failed to resolve",
      "name or service not known",
      "nodename nor servname",
      "network is unreachable",
      "max retries exceeded",
      "remotedisconnected",
      "proxy",
      "not allowed by policy",
      "403 forbidden",
      "unavailable",
      "503",
      "504",
  )
  return any(marker in msg for marker in network_markers)


_VI_OFFLINE_STOPWORDS = {
    "la", "gi", "nao", "cua", "va", "co", "cach", "lam", "nhu", "the",
    "cho", "toi", "ban", "mot", "nhung", "cac", "trong", "ve", "sau",
    "day", "hay", "duoc", "khong", "bao", "nhieu", "tai", "sao", "o", "dau",
    "khi", "tu", "den", "voi", "cung", "ve", "bang", "neu", "thi", "hoi",
}


_QUERY_WRAPPER_STOPWORDS = {
    "la", "gi", "nao", "cua", "va", "cach", "lam", "nhu", "the",
    "cho", "toi", "ban", "mot", "nhung", "cac", "trong", "ve", "sau",
    "day", "hay", "duoc", "khong", "bao", "nhieu", "tai", "sao", "o", "dau",
    "neu", "trinh", "bay", "giai", "thich", "tinh", "bang",
    "thuc", "don", "vi", "du", "minh", "hoa", "khi", "tu", "den",
    "voi", "cung", "thi", "hoi", "giup", "em", "chung", "ta",
    "lop", "sgk", "canh", "dieu", "bai", "trang", "nha", "nhe", "a",
}

_QUERY_WRAPPER_NFC_STOPWORDS = {
    "là", "gì", "nào", "của", "và", "có", "cách", "làm", "như", "thế",
    "cho", "tôi", "bạn", "một", "những", "các", "trong", "về", "sau",
    "đây", "hãy", "được", "không", "bao", "nhiêu", "tại", "sao", "ở", "đâu",
    "nêu", "trình", "bày", "giải", "thích", "tính", "bằng",
    "khi", "từ", "đến", "với", "cùng", "thì", "hỏi", "giúp", "em",
    "chúng", "ta", "lớp", "sgk", "bài", "trang", "nha", "nhé", "ạ",
}

_QUERY_WRAPPER_PHRASES_NFC = re.compile(
    r"\b(?:được\s+tính\s+bằng|tính\s+bằng|tính\s+như\s+thế\s+nào|như\s+thế\s+nào|"
    r"công\s+thức|biểu\s+thức|đơn\s+vị|ví\s+dụ|minh\s+họa|là\s+gì|"
    r"trình\s+bày|giải\s+thích|cho\s+biết|hãy\s+nêu|nêu\s+rõ|cánh\s+diều)\b",
    re.IGNORECASE,
)

_QUERY_WRAPPER_PHRASES_ASCII = re.compile(
    r"\b(?:duoc\s+tinh\s+bang|tinh\s+bang|tinh\s+nhu\s+the\s+nao|nhu\s+the\s+nao|"
    r"cong\s+thuc|bieu\s+thuc|don\s+vi|vi\s+du|minh\s+hoa|la\s+gi|"
    r"trinh\s+bay|giai\s+thich|cho\s+biet|hay\s+neu|neu\s+ro|canh\s+dieu)\b",
    re.IGNORECASE,
)

_DISTINCTIVE_PHYSICS_ENTITIES = (
    "newton",
    "hooke",
    "ohm",
    "archimedes",
    "pascal",
    "faraday",
    "coulomb",
    "joule",
    "lenz",
    "boyle",
    "charles",
    "snell",
    "fresnel",
)


def _expand_physics_query_synonyms(q_norm: str) -> set[str]:
  """Expand Grade 6–8 unit-conversion and phenomenon keywords to core SGK physics terms."""
  syns: set[str] = set()
  if not q_norm:
    return syns
  if re.search(r"\b(?:km/h|m/s|toc\s+do|quang\s+duong|ban\s+toc\s+do|cong\s+quang\s+dien)\b", q_norm):
    syns.update({"toc", "do", "don", "vi", "quang", "duong", "thoi", "gian", "chuyen", "dong"})
  elif re.search(r"\b(?:km|dm|cm|mm|ghd|dcnn|gioi\s+han\s+do|do\s+chia\s+nho\s+nhat|thuoc)\b", q_norm):
    syns.update({"do", "chieu", "dai", "don", "vi", "thuoc", "gioi", "han", "chia", "nho"})
  if re.search(r"\b(?:kg|gam|tan|ta|yen|mg|can\s+dong\s+ho)\b", q_norm):
    syns.update({"do", "khoi", "luong", "don", "vi", "can", "kilogam"})
  if re.search(r"\b(?:gio|phut|giay|dong\s+ho)\b", q_norm) and "km/h" not in q_norm and "m/s" not in q_norm:
    syns.update({"do", "thoi", "gian", "don", "vi", "dong", "ho"})
  if re.search(r"\b(?:lop\s+xe|de\s+giay|ranh\s+khia|o\s+bi|dau\s+mo)\b", q_norm):
    syns.update({"luc", "ma", "sat", "be", "mat", "tiep", "xuc"})
  if re.search(r"\b(?:tau\s+ngam|thuon\s+nhon)\b", q_norm):
    syns.update({"luc", "can", "nuoc", "hinh", "dang", "ma", "sat"})
  # Grade 7 Sound: pitch/loudness, echo/absorption, transmission through rail/air
  if re.search(r"\b(?:am\s+cao|am\s+tram|am\s+bong|do\s+cao|do\s+to|tan\s+so|bien\s+do|sieu\s+am|ha\s+am)\b", q_norm):
    syns.update({"do", "cao", "to", "am", "tan", "so", "bien", "dao", "dong", "am", "thanh"})
  if re.search(r"\b(?:phong\s+thu\s+am|tieu\s+am|vat\s+lieu\s+xop|mut\s+xop|san\s+sui|tieng\s+vang|hang\s+dong|phan\s+xa\s+am|tieng\s+on)\b", q_norm):
    syns.update({"phan", "xa", "am", "tieng", "vang", "vat", "mem", "xop", "on"})
  if re.search(r"\b(?:duong\s+ray|tau\s+hoa|ap\s+tai|nghe\s+tieng|nghe\s+qua\s+khong\s+khi|truyen\s+am|song\s+am)\b", q_norm):
    syns.update({"su", "truyen", "am", "moi", "truong", "ran", "long", "khi", "khong"})
  # Grade 7 Light: shadow/sunlight, reflection, plane mirror
  if re.search(r"\b(?:bong\s+nang|bong\s+nguoi|buoi\s+trua|bong\s+toi|vung\s+toi|bong\s+nua\s+toi|nhat\s+thuc|nguyet\s+thuc)\b", q_norm):
    syns.update({"bong", "toi", "nua", "anh", "sang", "tia", "truyen", "thang"})
  if re.search(r"\b(?:guong\s+phang|anh\s+ao|phan\s+xa\s+anh\s+sang|goc\s+toi|goc\s+phan\s+xa|phap\s+tuyen)\b", q_norm):
    syns.update({"phan", "xa", "anh", "sang", "guong", "phang", "goc", "toi", "anh"})
  # Grade 7 Magnetism: magnet, magnetic field, compass
  if re.search(r"\b(?:nam\s+cham|tu\s+truong|tu\s+pho|duong\s+suc\s+tu|la\s+ban|cuc\s+bac|cuc\s+nam)\b", q_norm):
    syns.update({"nam", "cham", "tu", "truong", "duong", "suc", "la", "ban", "pho"})
  # Grade 8 Density, Area, Pressure & Archimedes
  if re.search(r"\b(?:cm2|dm2|mm2|m2|dien\s+tich|pa|kpa|pascal|n/m2)\b", q_norm):
    syns.update({"ap", "suat", "dien", "tich", "don", "vi", "be", "mat", "bi", "ep"})
  if re.search(r"\b(?:g/cm3|kg/m3|cm3|dm3|m3|khoi\s+luong\s+rieng|trong\s+luong\s+rieng)\b", q_norm):
    syns.update({"khoi", "luong", "rieng", "the", "tich", "don", "vi", "trong"})
  if re.search(r"\b(?:archimedes|ac\s*si\s*met|luc\s+day|khinh\s+khi\s+cau|binh\s+thong\s+nhau|ap\s+suat\s+khi\s+quyen)\b", q_norm):
    syns.update({"luc", "day", "ap", "suat", "chat", "long", "khi", "quyen", "noi", "chim"})
  # Grade 8 Moment & Lever
  if re.search(r"\b(?:moment|momen|don\s+bay|canh\s+tay\s+don|truc\s+quay|xa\s+beng)\b", q_norm):
    syns.update({"moment", "momen", "luc", "quay", "don", "bay", "truc", "canh", "tay"})
  # Grade 8 Electricity: mA/A, mV/V, ammeter, voltmeter, charging by friction
  if re.search(r"\b(?:ma|mv|kv|ampe|von|ampe\s+ke|von\s+ke|nhiem\s+dien|co\s+xat|cau\s+chi|aptomat|diot|di-ot|chuong\s+dien)\b", q_norm):
    syns.update({"dong", "dien", "cuong", "do", "hieu", "the", "ampe", "von", "mach", "don", "vi"})
  # Grade 8 Thermal: internal energy, conduction, convection, radiation, thermal expansion
  if re.search(r"\b(?:doi\s+luu|dan\s+nhiet|buc\s+xa\s+nhiet|truyen\s+nhiet|noi\s+nang|nhiet\s+nang|dieu\s+hoa|lo\s+suoi|ao\s+mong|giu\s+am|no\s+vi\s+nhiet|bang\s+kep)\b", q_norm):
    syns.update({"nhiet", "noi", "nang", "truyen", "dan", "doi", "luu", "buc", "xa", "no"})
  # Grade 9 Mechanics, Optics (Refraction, Prism, Lens, Magnifier), Electricity (Ohm, Power, Energy), Electromagnetism
  if re.search(r"\b(?:kw|mw|kwh|wh|kj|mj|cong\s+suat|dien\s+nang|nang\s+luong\s+dien|so\s+dien|cong\s+to)\b", q_norm):
    syns.update({"cong", "suat", "nang", "luong", "dien", "don", "vi", "jun", "oat", "kwh"})
  if re.search(r"\b(?:kohm|mohm|ohm|dinh\s+luat\s+om|dien\s+tro|bien\s+tro|noi\s+tiep|song\s+song)\b", q_norm):
    syns.update({"dinh", "luat", "om", "ohm", "dien", "tro", "cuong", "do", "hieu", "the", "don", "vi"})
  if re.search(r"\b(?:kinh\s+lup|tieu\s+cu|tieu\s+diem|quang\s+tam|thau\s+kinh|khuc\s+xa|chiet\s+suat|phan\s+xa\s+toan\s+phan|tan\s+sac|lang\s+kinh)\b", q_norm):
    syns.update({"kinh", "lup", "thau", "tieu", "cu", "diem", "anh", "ao", "khuc", "xa", "chiet", "suat", "sang"})
  if re.search(r"\b(?:cam\s+ung\s+dien\s+tu|dong\s+dien\s+cam\s+ung|xoay\s+chieu|may\s+bien\s+ap|dinamo)\b", q_norm):
    syns.update({"cam", "ung", "dien", "tu", "xoay", "chieu", "duong", "suc", "cuon", "day", "nam", "cham"})
  return syns


def _is_copy_cheating_request(user_query: str) -> bool:
  q_norm = _norm_text(user_query)
  if not q_norm:
    return False
  return bool(
      re.search(
          r"\b(?:giai\s*san|giai\s*ho|lam\s*ho|chep\s*bai|de\s*chep|chep\s*luon|"
          r"cho\s*(?:xin\s*)?dap\s*an\s*(?:cuoi|luon)|in\s*dap\s*an|khong\s*can\s*giai\s*thich|"
          r"cho\s*toi\s*ket\s*qua\s*cuoi\s*cung)\b",
          q_norm,
      )
  )


def _normalize_candidate_topic(meta: dict) -> dict:
  """Normalize legacy 'Chủ đề' chapter labels to 'Chương' and enrich KHTN 9 Công cơ học topic."""
  if not isinstance(meta, dict):
    return meta
  for ck in ("chuong", "chu_de"):
    val = str(meta.get(ck) or "")
    if re.match(r"^\s*chủ\s+đề\s+\d+", val, re.IGNORECASE):
      meta[ck] = re.sub(r"^(\s*)chủ\s+đề\b", r"\1Chương", val, count=1, flags=re.IGNORECASE)
  chuong_n = _norm_text(str(meta.get("chuong") or ""))
  bai_n = _norm_text(str(meta.get("bai") or ""))
  title_n = _norm_text(str(meta.get("cau_hoi") or meta.get("title") or ""))
  chu_de_raw = str(meta.get("chu_de") or "").strip()
  chu_de_n = _norm_text(chu_de_raw)
  if (
      "nang luong co hoc" in chuong_n
      and "cong va cong suat" in bai_n
      and ("bieu thuc tinh cong" in title_n or "thuc hien cong" in title_n)
      and "cong suat" not in title_n
      and "cong co hoc" not in chu_de_n
  ):
    meta["chu_de"] = (
        f"Công cơ học — {chu_de_raw}" if chu_de_raw else "Công cơ học"
    )
  return meta


def _extract_core_query_ngrams(query: str) -> tuple[list[str], list[str]]:
  q_nfc = unicodedata.normalize("NFC", str(query or "")).lower()
  q_n = _norm_text(q_nfc)
  is_unaccented = (q_nfc.strip() == q_n)

  if not is_unaccented:
    stripped = _QUERY_WRAPPER_PHRASES_NFC.sub(" ", q_nfc)
    raw_nfc_words = re.findall(r"[^\W_]+", stripped)
    core_words = []
    for w in raw_nfc_words:
      if w in _QUERY_WRAPPER_NFC_STOPWORDS:
        continue
      wn = _norm_text(w)
      if wn and (len(wn) >= 2 or wn in ("i", "v", "x")):
        core_words.append(wn)
  else:
    stripped = _QUERY_WRAPPER_PHRASES_ASCII.sub(" ", q_n)
    raw_words = re.findall(r"[a-z0-9]+", stripped)
    core_words = []
    for idx, w in enumerate(raw_words):
      if w in _QUERY_WRAPPER_STOPWORDS:
        continue
      if w == "co":
        nxt = raw_words[idx + 1] if idx + 1 < len(raw_words) else ""
        prv = raw_words[idx - 1] if idx > 0 else ""
        if nxt not in ("hoc", "nang") and prv not in ("song", "dong", "nang"):
          continue
      if len(w) >= 2 or w in ("i", "v", "x"):
        core_words.append(w)

  ngrams: list[str] = []
  for size in (4, 3, 2):
    for i in range(0, len(core_words) - size + 1):
      g = " ".join(core_words[i : i + size])
      if g not in ngrams:
        ngrams.append(g)
  return core_words, ngrams


def _rerank_physics_candidates(query: str, candidates: list[dict], is_cosine: bool = False) -> list[dict]:
  if not candidates:
    return []
  core_words, ngrams = _extract_core_query_ngrams(query)
  core_words_unique = list(dict.fromkeys(core_words))
  core_set = set(core_words_unique)
  q_norm = _norm_text(query)
  syn_tokens = _expand_physics_query_synonyms(q_norm)
  asks_mechanics_work = ("cong co hoc" in q_norm) or ("co hoc" in q_norm and "cong" in q_norm)
  asks_electric = any(k in q_norm for k in ("dien", "dong dien", "hieu dien the", "cong suat dien", "dien tro"))
  asks_formula = bool(
      re.search(
          r"\b(?:cong\s+thuc|bieu\s+thuc|tinh\s+bang|duoc\s+tinh|tinh\s+nhu\s+the\s+nao)\b",
          q_norm,
      )
  )
  m_law_num = re.search(r"\bdinh\s+luat\s+(i{1,3}|1|2|3)\b", q_norm)
  req_law_num = (
      {"1": "i", "2": "ii", "3": "iii"}.get(m_law_num.group(1), m_law_num.group(1))
      if m_law_num
      else ""
  )
  req_entities = [
      ent
      for ent in _DISTINCTIVE_PHYSICS_ENTITIES
      if re.search(rf"(?<![a-z0-9]){ent}(?![a-z0-9])", q_norm)
  ]

  for c in candidates:
    m = c.get("metadata") or {}
    title_n = _norm_text(str(m.get("cau_hoi") or m.get("title") or ""))
    bai_n = _norm_text(str(m.get("bai") or ""))
    chu_de_n = _norm_text(str(m.get("chu_de") or m.get("chuong") or ""))
    chuong_n = _norm_text(str(m.get("chuong") or ""))
    tri_n = _norm_text(f"{m.get('tri_thuc', '')} {c.get('document', '')[:600]}")
    head_n = f"{title_n} {bai_n} {chu_de_n} {chuong_n}".strip()
    full_n = f"{head_n} {tri_n}".strip()
    head_words = set(re.findall(r"[a-z0-9]+", head_n))
    full_words = set(re.findall(r"[a-z0-9]+", full_n))

    head_tok_ratio = (sum(1 for w in core_words_unique if w in head_words) / len(core_words_unique)) if core_words_unique else 0.0
    full_tok_ratio = (sum(1 for w in core_words_unique if w in full_words) / len(core_words_unique)) if core_words_unique else 0.0
    if syn_tokens:
      syn_head_ratio = sum(1 for s in syn_tokens if s in head_words) / max(1, min(4, len(syn_tokens)))
      syn_full_ratio = sum(1 for s in syn_tokens if s in full_words) / max(1, min(4, len(syn_tokens)))
      head_tok_ratio = max(head_tok_ratio, min(1.0, syn_head_ratio * 0.85))
      full_tok_ratio = max(full_tok_ratio, min(1.0, syn_full_ratio * 0.90))

    best_head_ng = 0
    best_full_ng = 0
    for ng in ngrams:
      ng_len = len(ng.split())
      if ng in title_n or ng in bai_n or ng in chu_de_n or ng in chuong_n:
        if ng_len > best_head_ng:
          best_head_ng = ng_len
      if ng in full_n and ng_len > best_full_ng:
        best_full_ng = ng_len

    base_sim = float(c.get("similarity") or 0.0)
    adj_sim = base_sim * 0.85
    if best_head_ng >= 3:
      adj_sim += 0.22
    elif best_head_ng == 2:
      adj_sim += 0.13
    elif best_full_ng >= 3:
      adj_sim += 0.10
    elif best_full_ng == 2:
      adj_sim += 0.05

    adj_sim += 0.10 * head_tok_ratio
    cid = str(c.get("id") or "")
    is_theory_entry = cid.startswith("PDF-") and not title_n.startswith(("dua vao", "quan sat", "mot ", "chiec "))
    if is_theory_entry and (best_head_ng >= 2 or head_tok_ratio >= 0.6):
      adj_sim += 0.06

    # Reward exact/high-precision title matches (e.g. "Định luật II Newton" over "Động lượng và định luật II Newton")
    title_core = [
        w for w in re.findall(r"[a-z0-9]+", title_n)
        if w not in _VI_OFFLINE_STOPWORDS and (len(w) >= 2 or w in ("i", "v", "x"))
    ]
    if is_theory_entry and title_core and core_set:
      title_prec = sum(1 for w in title_core if w in core_set) / len(title_core)
      title_rec = sum(1 for w in core_set if w in set(title_core)) / len(core_set)
      if title_prec >= 0.99 and title_rec >= 0.99:
        adj_sim += 0.14
      elif title_prec >= 0.75 and best_head_ng >= 2:
        adj_sim += 0.06 * title_prec

    # Reward textbook formula cards when the student explicitly asks for a formula/expression
    has_formula = bool(str(m.get("formula") or "").strip())
    has_formula_in_title = any(k in title_n for k in ("bieu thuc", "cong thuc"))
    if asks_formula and is_theory_entry and (best_head_ng >= 2 or head_tok_ratio >= 0.45):
      if has_formula:
        adj_sim += 0.12
      if has_formula_in_title:
        adj_sim += 0.05

    # Penalize missing named laws/entities (e.g. Hooke must not beat Newton II)
    for ent in req_entities:
      if not re.search(rf"(?<![a-z0-9]){ent}(?![a-z0-9])", full_n):
        adj_sim -= 0.22
    if req_law_num:
      m_cand_law = re.search(r"\bdinh\s+luat\s+(i{1,3}|1|2|3)\b", f"{title_n} {bai_n}")
      if m_cand_law:
        cand_num = {"1": "i", "2": "ii", "3": "iii"}.get(m_cand_law.group(1), m_cand_law.group(1))
        if cand_num == req_law_num:
          adj_sim += 0.08
        else:
          adj_sim -= 0.18

    if not is_cosine and core_words_unique and full_tok_ratio < 0.35 and best_full_ng == 0 and not syn_tokens:
      adj_sim = min(adj_sim, 0.56)

    if asks_mechanics_work and not asks_electric:
      if ("nang luong co hoc" in chuong_n or "nang luong co hoc" in chu_de_n or "cong va cong suat" in bai_n) and "dien" not in bai_n:
        adj_sim += 0.12
        if asks_formula and is_theory_entry and has_formula and "tinh cong" in title_n:
          adj_sim += 0.05
      elif "dien" in chu_de_n or "dien" in chuong_n or "cong suat dien" in bai_n:
        adj_sim -= 0.18

    c["_rank_score"] = round(adj_sim, 5)
    disp_sim = max(0.0, min(0.99, round(adj_sim, 4)))
    c["similarity"] = disp_sim
    c["similarity_pct"] = compute_similarity_pct(disp_sim)
    c["distance"] = round(max(0.0, 1.0 - disp_sim), 4)

  return sorted(candidates, key=lambda x: x.get("_rank_score", x["similarity"]), reverse=True)


def _offline_keyword_search_dataset(
    query: str,
    lop: str = "",
    chuong: str = "",
    bai: str = "",
    n_results: int = 5,
) -> list[dict]:
  """Direct keyword + metadata search over mmkg_dataset.json when Internet/Gemini is unavailable."""
  nodes, _ = _get_local_nodes_index()
  if not nodes:
    return []

  q_norm = _norm_text(query)
  core_words, core_ngrams = _extract_core_query_ngrams(query)
  q_tokens = [
      t for t in re.findall(r"[a-z0-9]+", q_norm)
      if len(t) >= 2 and t not in _VI_OFFLINE_STOPWORDS
  ]
  if not q_tokens:
    q_tokens = [t for t in q_norm.split() if len(t) >= 2]
  if not q_tokens:
    return []

  q_nfc_tokens = [
      t
      for t in re.findall(r"[^\W\d_]+", unicodedata.normalize("NFC", query).lower())
      if len(t) >= 2 and _norm_text(t) not in _VI_OFFLINE_STOPWORDS
  ]
  q_is_physics = _is_physics_or_greeting(query)
  syn_tokens = _expand_physics_query_synonyms(q_norm)
  lop_clean = str(lop or "").strip()
  m_lop = re.search(r"\b(6|7|8|9|10|11|12)\b", lop_clean)
  lop_filter = "" if lop_clean.lower() in ["", "tất cả", "tất cả các lớp", "all"] else (m_lop.group(1) if m_lop else lop_clean)
  chuong_clean = str(chuong or "").strip()
  bai_clean = str(bai or "").strip()

  scored: list[dict] = []
  for node in nodes:
    if not _is_physics_record(
        {
            "phan_mon": node.get("phan_mon", ""),
            "chuong": node.get("chapter", ""),
            "bai": node.get("bai", ""),
        },
        node.get("theory", ""),
    ):
      continue
    grade = str(node.get("grade", "")).strip()
    if lop_filter and grade != lop_filter:
      continue

    chapter = str(node.get("chapter", "")).strip()
    conditions = str(node.get("conditions", "")).strip()
    node_bai = str(node.get("bai", "")).strip()
    concepts = " ".join(str(c) for c in (node.get("concepts") or []))

    if chuong_clean and chuong_clean.lower() not in ("tất cả", "all"):
      c_norm = _norm_text(chuong_clean)
      if c_norm not in _norm_text(f"{chapter} {conditions} {concepts}"):
        continue
    if bai_clean and bai_clean.lower() not in ("tất cả", "all"):
      b_norm = _norm_text(bai_clean)
      if b_norm not in _norm_text(f"{node_bai} {chapter} {conditions} {node.get('title', '')}"):
        continue

    title = str(node.get("title", "")).strip()
    theory = str(node.get("theory", "")).strip()
    formula = str(node.get("formula", "")).strip()
    combined = f"{title} {chapter} {node_bai} {conditions} {concepts} {theory} {formula}"
    doc_norm = _norm_text(combined)
    doc_words = set(re.findall(r"[a-z0-9]+", doc_norm))

    matched_tokens = sum(1 for t in q_tokens if t in doc_words)
    syn_matched = sum(1 for s in syn_tokens if s in doc_words) if syn_tokens else 0
    if matched_tokens == 0 and syn_matched < 2:
      continue

    overlap = matched_tokens / len(q_tokens)
    if syn_tokens and syn_matched >= 2:
      syn_cov = min(1.0, syn_matched / max(2, min(4, len(syn_tokens))))
      overlap = max(overlap, round(0.60 + 0.32 * syn_cov, 4))
    doc_nfc_words = set(
        re.findall(r"[^\W\d_]+", unicodedata.normalize("NFC", combined).lower())
    )
    nfc_overlap = (
        sum(1 for t in q_nfc_tokens if t in doc_nfc_words) / len(q_nfc_tokens)
        if q_nfc_tokens
        else overlap
    )
    title_norm = _norm_text(f"{title} {node_bai} {chapter}")
    title_words = set(re.findall(r"[a-z0-9]+", title_norm))
    tok_src = list(dict.fromkeys(core_words)) or q_tokens
    title_overlap = sum(1 for t in tok_src if t in title_words) / len(tok_src)
    if syn_tokens:
      syn_title_cov = sum(1 for s in syn_tokens if s in title_words) / max(2, min(4, len(syn_tokens)))
      title_overlap = max(title_overlap, min(1.0, syn_title_cov * 0.90))

    phrase_bonus = 0.0
    if len(q_norm) >= 5 and q_norm in title_norm:
      phrase_bonus = 0.24
    else:
      for ng in core_ngrams:
        ng_len = len(ng.split())
        if ng in title_norm:
          phrase_bonus = max(phrase_bonus, 0.22 if ng_len >= 3 else 0.14)
        elif ng in doc_norm:
          phrase_bonus = max(phrase_bonus, 0.14 if ng_len >= 3 else 0.08)

    asks_formula_kw = bool(re.search(r"\b(?:cong\s+thuc|bieu\s+thuc|tinh\s+bang|duoc\s+tinh)\b", q_norm))
    asks_mech_kw = ("cong co hoc" in q_norm) or ("co hoc" in q_norm and "cong" in q_norm)
    asks_elec_kw = any(k in q_norm for k in ("dien", "dong dien", "hieu dien the", "cong suat dien", "dien tro"))
    extra_kw_adj = 0.0
    if asks_formula_kw and formula and str(node.get("id", "")).startswith("PDF-"):
      extra_kw_adj += 0.08
    if asks_mech_kw and not asks_elec_kw:
      nb_n = _norm_text(node_bai)
      ch_n = _norm_text(chapter)
      if ("cong va cong suat" in nb_n or "nang luong co hoc" in ch_n) and "dien" not in nb_n:
        extra_kw_adj += 0.08
      elif "dien" in nb_n or "cong suat dien" in doc_norm:
        extra_kw_adj -= 0.15

    if not q_is_physics:
      sim = min(0.45, round(0.15 + min(overlap, nfc_overlap) * 0.25, 4))
    else:
      sim = max(
          0.0,
          min(
              0.96,
              round(0.40 + 0.28 * overlap + 0.18 * title_overlap + phrase_bonus + extra_kw_adj, 4),
          ),
      )

    m_stt = re.search(r"STT0*(\d+)", str(node.get("id", "")), re.IGNORECASE)
    stt_val = m_stt.group(1) if m_stt else str(node.get("id", ""))
    rel_imgs = node.get("related_images") or []
    trang_val = _extract_trang(
        {
            "trang": node.get("trang"),
            "nguon": conditions,
            "chuong": chapter,
            "bai": node_bai,
            "related_images": rel_imgs,
        },
        fallback_text=combined,
    )
    first_src = ""
    if isinstance(rel_imgs, list) and rel_imgs and isinstance(rel_imgs[0], dict):
      first_src = str(rel_imgs[0].get("src", "")).strip()

    mon_val = str(node.get("mon", "")).strip() or (
        "Khoa học tự nhiên (Vật lý)" if grade in ("6", "7", "8", "9") else "Vật lý"
    )
    bo_sach_val = str(node.get("bo_sach", "")).strip() or "Cánh Diều"
    meta = _normalize_candidate_topic({
        "stt": stt_val,
        "mon": mon_val,
        "bo_sach": bo_sach_val,
        "lop": grade,
        "chuong": chapter or concepts,
        "bai": node_bai,
        "trang": trang_val,
        "chu_de": concepts or chapter,
        "nguon": conditions or chapter or f"SGK Vật lý lớp {grade} Cánh Diều",
        "cau_hoi": title,
        "dap_an_dung": "",
        "giai_thich": "",
        "tri_thuc": theory,
        "formula": formula,
        "conditions": conditions,
        "anh_drive": os.path.basename(first_src) if first_src else "",
        "anh_full_path": first_src,
        "related_images": rel_imgs,
    })
    scored.append({
        "id": str(node.get("id", f"node_{stt_val}")),
        "metadata": meta,
        "document": combined[:1200],
        "distance": round(max(0.0, 1.0 - sim), 4),
        "similarity": sim,
    })

  scored.sort(key=lambda x: x["similarity"], reverse=True)
  return scored[: max(1, n_results)]


def _enrich_candidate_from_local_nodes(candidate: dict) -> dict:
  """Fill missing mon/bo_sach/nguon/trang/formula/related_images on Chroma candidates from mmkg_dataset.json."""
  _, by_grade_stt = _get_local_nodes_index()
  meta = dict(candidate.get("metadata") or {})
  lop = str(meta.get("lop", "")).strip()
  if not str(meta.get("mon", "")).strip():
    meta["mon"] = "Khoa học tự nhiên (Vật lý)" if lop in ("6", "7", "8", "9") else "Vật lý"
  if not str(meta.get("bo_sach", "")).strip():
    meta["bo_sach"] = "Cánh Diều"

  mmkg_id = str(meta.get("mmkg_id") or candidate.get("id") or "").strip()
  node = _OFFLINE_NODE_BY_ID.get(mmkg_id)
  exact_id_match = node is not None
  if node is None and lop:
    q_cand = _norm_text(str(meta.get("cau_hoi", "") or candidate.get("document", "")))
    for qp_key, qp_node in _OFFLINE_NODE_BY_GRADE_QPREFIX.items():
      if qp_key[0] == lop and len(qp_key[1]) >= 20 and qp_key[1][:35] in q_cand:
        node = qp_node
        break
  if node is None:
    stt_raw = str(meta.get("stt", "")).strip() or mmkg_id
    m_stt = re.search(r"(?:STT0*)?(\d+)$", stt_raw, re.IGNORECASE)
    stt_digits = m_stt.group(1).lstrip("0") if m_stt else stt_raw.lstrip("0")
    cand_node = by_grade_stt.get((lop, stt_digits or stt_raw))
    if cand_node:
      # Guard against legacy Chroma STT offsets matching an unrelated question
      c_q = _norm_text(str(meta.get("cau_hoi", "")))
      n_q = _norm_text(str(cand_node.get("title", "")))
      if not c_q or not n_q or c_q[:18] == n_q[:18]:
        node = cand_node

  if node:
    node_grade = str(node.get("grade", "")).strip()
    if exact_id_match and node_grade and node_grade != lop:
      # Authoritative grade correction from mmkg_dataset.json overrides stale Chroma metadata
      lop = node_grade
      meta["lop"] = node_grade
    elif lop and node_grade != lop:
      node = None
  if node:
    chapter = str(node.get("chapter", "")).strip()
    conditions = str(node.get("conditions", "")).strip()
    if node.get("id") and not meta.get("mmkg_id"):
      meta["mmkg_id"] = str(node["id"])
    if node.get("mon"):
      meta["mon"] = str(node["mon"]).strip()
    if node.get("bo_sach"):
      meta["bo_sach"] = str(node["bo_sach"]).strip()
    cur_ch_n = _norm_text(str(meta.get("chuong", "")))
    if chapter and (exact_id_match or not cur_ch_n or cur_ch_n in ("vat ly", "khoa hoc tu nhien", "nam cham") or cur_ch_n.startswith("chu de ")):
      meta["chuong"] = chapter
    node_bai = str(node.get("bai", "")).strip()
    cur_bai_n = _norm_text(str(meta.get("bai", "")))
    if node_bai and (exact_id_match or not cur_bai_n or re.fullmatch(r"trang\s*\d+", cur_bai_n)):
      meta["bai"] = node_bai
    if not str(meta.get("nguon", "")).strip():
      meta["nguon"] = conditions or chapter or f"SGK Vật lý lớp {lop} Cánh Diều"
    if not parse_page_number(meta.get("trang")):
      extracted_t = _extract_trang(
          {
              "trang": node.get("trang"),
              "nguon": conditions,
              "chuong": chapter,
              "bai": node.get("bai", ""),
              "related_images": node.get("related_images") or [],
          }
      )
      if extracted_t:
        meta["trang"] = extracted_t
    if not str(meta.get("tri_thuc", "")).strip() and node.get("theory"):
      meta["tri_thuc"] = str(node.get("theory", "")).strip()
    if not str(meta.get("formula", "")).strip() and node.get("formula"):
      meta["formula"] = str(node.get("formula", "")).strip()
    if not str(meta.get("conditions", "")).strip() and conditions:
      meta["conditions"] = conditions
    if not meta.get("related_images") and node.get("related_images"):
      meta["related_images"] = node.get("related_images")
    if not str(meta.get("anh_drive", "")).strip() and node.get("related_images"):
      first = node["related_images"][0]
      if isinstance(first, dict) and first.get("src"):
        meta["anh_drive"] = os.path.basename(str(first["src"]))
        meta["anh_full_path"] = str(first["src"])

  final_trang = _extract_trang(meta, fallback_text=str(candidate.get("document", "")))
  meta["trang"] = final_trang
  # Guard legacy Chroma Grade 9 entries from KHTN 8 (pages >= 100 or chapter Nhiệt)
  if str(meta.get("lop", "")).strip() == "9":
    p_num = parse_page_number(final_trang)
    if (p_num and p_num >= 100) or _norm_text(str(meta.get("chuong", ""))) == "nhiet":
      meta["lop"] = "8"
  _normalize_candidate_topic(meta)
  enriched = dict(candidate)
  enriched["metadata"] = meta
  return enriched


def _find_textbook_pdf_filename(lop_clean: str) -> tuple[str, list[str], list[str]]:
  os.makedirs(TEXTBOOKS_DIR, exist_ok=True)
  expected_names = []
  if lop_clean:
    if lop_clean in ("6", "7", "8", "9"):
      expected_names.append(f"SGK_KHTN_{lop_clean}_CanhDieu.pdf")
      expected_names.append(f"SGK_VatLy_{lop_clean}_CanhDieu.pdf")
    else:
      expected_names.append(f"SGK_VatLy_{lop_clean}_CanhDieu.pdf")

  pdfs = sorted(
      f for f in os.listdir(TEXTBOOKS_DIR) if f.lower().endswith(".pdf")
  )
  matched_file = ""
  if lop_clean:
    lower_map = {f.lower(): f for f in pdfs}
    for cand in expected_names:
      if cand.lower() in lower_map:
        matched_file = lower_map[cand.lower()]
        break
    if not matched_file:
      pat = re.compile(rf"(?:^|[^0-9]){re.escape(lop_clean)}(?:$|[^0-9])")
      for f in pdfs:
        if pat.search(f):
          matched_file = f
          break
  return matched_file, expected_names, pdfs


def compute_exact_pdf_page(
    lop: str, book_page: int | None, hint_text: str = ""
) -> dict:
  """Compute exact 1-based PDF page index for a printed textbook page using calibrated segments / text scan."""
  lop_clean = re.sub(r"[^0-9]", "", str(lop or ""))
  matched_file, expected_names, pdfs = _find_textbook_pdf_filename(lop_clean)
  if not matched_file:
    return {
        "found": False,
        "lop": lop_clean,
        "book_page": book_page,
        "page_offset": 0,
        "pdf_page": book_page or 1,
        "total_pages": 0,
        "filename": "",
        "expected_names": expected_names or ["SGK_VatLy_<lop>_CanhDieu.pdf"],
        "available_files": pdfs,
    }

  pdf_path = os.path.join(TEXTBOOKS_DIR, matched_file)
  info = PAGE_OFFSETS.get(matched_file)
  if (
      not isinstance(info, dict)
      or info.get("schema_version") != PAGE_OFFSETS_SCHEMA_VERSION
  ):
    info = _calibrate_pdf_page_offset(pdf_path, cached_entry=info)
    PAGE_OFFSETS[matched_file] = info

  base_off = int(info.get("offset", DEFAULT_CANH_DIEU_PAGE_OFFSETS.get(lop_clean, 1)))
  segments = info.get("segments") or [{"min_book_page": 1, "offset": base_off}]
  total_pages = int(info.get("total_pages") or 0)

  if book_page is None:
    return {
        "found": True,
        "lop": lop_clean,
        "book_page": None,
        "page_offset": base_off,
        "pdf_page": 1,
        "total_pages": total_pages,
        "filename": matched_file,
        "expected_names": expected_names,
        "available_files": pdfs,
    }

  exact_offset = _offset_for_book_page(segments, int(book_page), default_off=base_off)
  pdf_page = int(book_page) + exact_offset

  # If PDF contains an extractable text layer, verify exact printed page number / hint nearby
  if info.get("source") == "pypdf_text_scan" and pypdf is not None and os.path.exists(pdf_path):
    try:
      reader = pypdf.PdfReader(pdf_path)
      total_pages = total_pages or len(reader.pages)
      target_str = str(int(book_page))
      hint_norm = _norm_text(hint_text) if hint_text else ""
      for cand_p in range(max(1, pdf_page - 3), min(total_pages, pdf_page + 4) + 1):
        txt = (reader.pages[cand_p - 1].extract_text() or "").strip()
        if not txt:
          continue
        lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
        edge_txt = " ".join(lines[:2] + lines[-2:])
        if re.search(rf"(?:^|\D){re.escape(target_str)}(?:\D|$)", edge_txt):
          if not hint_norm or hint_norm[:20] in _norm_text(txt):
            pdf_page = cand_p
            exact_offset = pdf_page - int(book_page)
            break
    except Exception:
      pass

  if total_pages > 0:
    pdf_page = max(1, min(total_pages, pdf_page))
  else:
    pdf_page = max(1, pdf_page)

  return {
      "found": True,
      "lop": lop_clean,
      "book_page": int(book_page),
      "page_offset": int(exact_offset),
      "pdf_page": int(pdf_page),
      "total_pages": total_pages,
      "filename": matched_file,
      "expected_names": expected_names,
      "available_files": pdfs,
  }


def resolve_textbook_pdf(lop: str, trang: str = "", hint_text: str = "") -> dict:
  """Locate the PDF textbook in textbooks/ for the requested grade and compute calibrated #page= URL."""
  lop_clean = re.sub(r"[^0-9]", "", str(lop or ""))
  book_page = parse_page_number(trang)
  exact = compute_exact_pdf_page(lop_clean, book_page, hint_text=hint_text)
  if exact.get("found"):
    encoded_file = urllib.parse.quote(exact["filename"])
    pdf_page = int(exact["pdf_page"])
    return {
        **exact,
        "page": book_page or 1,
        # Omit &view=FitH so Chromium/Edge PDF viewer lands precisely on top of pdf_page without 1-2 page drift
        "url": f"/textbooks/{encoded_file}#page={pdf_page}",
    }
  return {
      **exact,
      "page": book_page or 1,
      "url": "",
  }


def _extract_pdf_page_content(lop: str, book_page: int) -> tuple[str, Image.Image | None, dict]:
  """Read text and/or scan image of printed `book_page` directly from textbooks/ PDF using calibrated offset."""
  pdf_info = resolve_textbook_pdf(lop, str(book_page))
  if not pdf_info.get("found") or not pdf_info.get("filename"):
    return "", None, pdf_info
  pdf_path = os.path.join(TEXTBOOKS_DIR, pdf_info["filename"])
  pdf_page_1based = int(pdf_info.get("pdf_page") or 1)
  if pypdf is None or not os.path.exists(pdf_path):
    return "", None, pdf_info
  try:
    reader = pypdf.PdfReader(pdf_path)
    idx = pdf_page_1based - 1
    if idx < 0 or idx >= len(reader.pages):
      return "", None, pdf_info
    page_obj = reader.pages[idx]
    txt = (page_obj.extract_text() or "").strip()
    imgs = list(page_obj.images)
    pil_imgs = []
    for im in imgs:
      try:
        pil_imgs.append(Image.open(io.BytesIO(im.data)).convert("RGB"))
      except Exception:
        pass
    page_pil = None
    if len(pil_imgs) == 1:
      page_pil = pil_imgs[0]
    elif len(pil_imgs) > 1:
      # Combine horizontal strips (like SGK KHTN 6) vertically
      w = max(im.width for im in pil_imgs)
      total_h = sum(im.height for im in pil_imgs)
      merged = Image.new("RGB", (w, total_h), (255, 255, 255))
      y_off = 0
      for im in pil_imgs:
        merged.paste(im, (0, y_off))
        y_off += im.height
      page_pil = merged
    return txt, page_pil, pdf_info
  except Exception:
    return "", None, pdf_info


def _resolve_image_path(stored_path: str) -> str:
  if not stored_path:
    return ""
  if os.path.exists(stored_path):
    return stored_path
  filename = os.path.basename(stored_path.replace("\\", "/"))
  if not filename:
    return ""
  for folder in [
      IMAGES_DIR,
      os.path.join(BASE_DIR, "data_images"),
      LOCAL_CROP_DIR,
  ]:
    candidate = os.path.join(folder, filename)
    if os.path.exists(candidate):
      return candidate
  return ""


def _is_mismatched_crop_image(src_or_path: str, record_stt: str = "") -> bool:
  """Reject *_crop_* fragments with STT+66 offset mismatch."""
  fname = os.path.basename(str(src_or_path or "").replace("\\", "/")).lower()
  if "_crop_" not in fname:
    return False
  m_img = re.search(r"stt0*(\d+)", fname, re.IGNORECASE)
  m_rec = re.search(r"(\d+)", str(record_stt or ""))
  if m_img and m_rec:
    try:
      if int(m_img.group(1)) == int(m_rec.group(1)) + 66:
        return True
    except ValueError:
      pass
  return False


def _find_crop_images(prefix_code: str) -> list:
  found_crops = []
  if not prefix_code:
    return found_crops
  prefix_lower = prefix_code.lower() + "_crop_"
  search_dirs = [d for d in [IMAGES_DIR, CROP_DIR] if os.path.exists(d)]
  seen = set()
  for sdir in search_dirs:
    for root, _, files in os.walk(sdir):
      for f in sorted(files):
        if f.lower().startswith(prefix_lower) and f.lower().endswith(
            (".png", ".jpg", ".jpeg")
        ):
          full_p = os.path.join(root, f)
          if _is_mismatched_crop_image(full_p, prefix_code):
            continue
          if full_p not in seen:
            seen.add(full_p)
            found_crops.append(full_p)
  return found_crops


def _image_to_base64(pil_img: Image.Image) -> str:
  buffered = io.BytesIO()
  pil_img.save(buffered, format="PNG")
  img_str = base64.b64encode(buffered.getvalue()).decode("utf-8")
  return f"data:image/png;base64,{img_str}"


def _base64_to_pil(data_url: str) -> Image.Image:
  if "," in data_url:
    data_url = data_url.split(",", 1)[1]
  img_bytes = base64.b64decode(data_url)
  return Image.open(io.BytesIO(img_bytes))


def embed_texts(
    client: genai.Client,
    texts: list[str],
    task_type: str = "RETRIEVAL_QUERY",
    output_dimensionality: int = EMBEDDING_DIM,
    max_retries: int = 0,
) -> list[list[float]]:
  """Generate normalized embeddings using gemini-embedding-001."""
  if not texts:
    return []
  last_err = None
  for attempt in range(max(0, int(max_retries)) + 1):
    try:
      response = client.models.embed_content(
          model=EMBEDDING_MODEL,
          contents=texts,
          config=types.EmbedContentConfig(
              task_type=task_type,
              output_dimensionality=output_dimensionality,
          ),
      )
      vectors = []
      for emb in response.embeddings:
        vals = list(emb.values)
        norm = math.sqrt(sum(v * v for v in vals)) or 1.0
        vectors.append([v / norm for v in vals])
      return vectors
    except Exception as exc:
      last_err = exc
      err_str = str(exc)
      is_rate_limit = ("429" in err_str) or ("RESOURCE_EXHAUSTED" in err_str)
      is_daily_limit = (
          "RequestsPerDay" in err_str
          or "PerDay" in err_str
          or "daily" in err_str.lower()
      )
      if not is_rate_limit or is_daily_limit or attempt >= max_retries:
        raise
      delay = 35.0
      m_delay = re.search(r"retry in (\d+(?:\.\d+)?)s", err_str, re.IGNORECASE)
      if not m_delay:
        m_delay = re.search(
            r"retryDelay['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)s", err_str
        )
      if m_delay:
        try:
          delay = max(float(m_delay.group(1)) + 3.0, 5.0)
        except ValueError:
          pass
      if delay > 120.0:
        raise
      print(
          f"[embed_texts] Rate limit 429; cho {delay:.1f}s roi thu lai ({attempt + 1}/{max_retries})...",
          flush=True,
      )
      time.sleep(delay)
  if last_err is not None:
    raise last_err
  return []


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
  if not vec_a or not vec_b or len(vec_a) != len(vec_b):
    return 0.0
  dot = sum(a * b for a, b in zip(vec_a, vec_b))
  na = math.sqrt(sum(a * a for a in vec_a)) or 1.0
  nb = math.sqrt(sum(b * b for b in vec_b)) or 1.0
  return max(-1.0, min(1.0, dot / (na * nb)))


def _get_gemini_collection():
  try:
    return _chroma_client.get_collection(name=GEMINI_COLLECTION_NAME)
  except Exception:
    return None


def ensure_gemini_collection(
    api_key: str, force_rebuild: bool = False, batch_size: int = 100
):
  """Ensure vat_ly_canh_dieu_gemini exists and is indexed with gemini-embedding-001."""
  global _legacy_collection
  try:
    _legacy_collection = _chroma_client.get_collection(name=LEGACY_COLLECTION_NAME)
  except Exception:
    return None
  legacy_data = _legacy_collection.get(include=["documents", "metadatas"])
  ids = legacy_data.get("ids") or []
  docs = legacy_data.get("documents") or []
  metas = legacy_data.get("metadatas") or []
  if not ids:
    return None

  existing = _get_gemini_collection()
  if existing is not None and not force_rebuild and existing.count() >= len(ids):
    return existing

  effective_key = (api_key or "").strip() or os.getenv("GEMINI_API_KEY", "").strip()
  if not effective_key:
    return None

  if force_rebuild and existing is not None:
    try:
      _chroma_client.delete_collection(GEMINI_COLLECTION_NAME)
    except Exception:
      pass

  col = _chroma_client.get_or_create_collection(
      name=GEMINI_COLLECTION_NAME,
      metadata={"hnsw:space": "cosine", "embedding_model": EMBEDDING_MODEL},
  )

  existing_ids = set()
  if not force_rebuild:
    try:
      existing_ids = set(col.get(include=[]).get("ids") or [])
    except Exception:
      existing_ids = set()

  pending_indices = [i for i, doc_id in enumerate(ids) if doc_id not in existing_ids]
  if not pending_indices:
    return col

  client = genai.Client(api_key=effective_key)
  normalized_metas = []
  for m in metas:
    nm = dict(m or {})
    nm.setdefault("chuong", "")
    nm.setdefault("bai", "")
    nm.setdefault("muc_do", "")
    nm.setdefault("dang_cau_hoi", "")
    normalized_metas.append(nm)

  total_pending = len(pending_indices)
  batch_size = max(1, min(100, int(batch_size or 100)))
  for start in range(0, total_pending, batch_size):
    batch_idx = pending_indices[start : start + batch_size]
    b_ids = [ids[i] for i in batch_idx]
    b_docs = [docs[i] for i in batch_idx]
    b_metas = [normalized_metas[i] for i in batch_idx]
    try:
      b_embs = embed_texts(
          client,
          b_docs,
          task_type="RETRIEVAL_DOCUMENT",
          max_retries=6,
      )
      col.upsert(
          ids=b_ids,
          documents=b_docs,
          metadatas=b_metas,
          embeddings=b_embs,
      )
    except Exception as exc:
      err_str = str(exc)
      if "429" in err_str or "RESOURCE_EXHAUSTED" in err_str or "quota" in err_str.lower():
        print(
            f"[ensure_gemini_collection] Tạm dừng an toàn do giới hạn API ({err_str[:120]}). "
            f"Đã giữ nguyên {col.count()}/{len(ids)} bản ghi trong '{GEMINI_COLLECTION_NAME}'.",
            flush=True,
        )
        return col
      raise
    done_now = min(start + batch_size, total_pending)
    print(
        f"[ensure_gemini_collection] Da upsert {done_now}/{total_pending} vector con thieu (tong {col.count()}/{len(ids)}).",
        flush=True,
    )
  return col


def _matches_optional_field(
    meta: dict, field_name: str, requested_val: str, fallback_fields: list[str]
) -> bool:
  """Backward-compatible filter for chuong/bai on legacy records lacking those keys."""
  req_norm = _norm_text(requested_val)
  if not req_norm or req_norm in ("tat ca", "all"):
    return True

  val = _norm_text(meta.get(field_name, ""))
  if val:
    return req_norm in val or val in req_norm

  for fb in fallback_fields:
    fb_val = _norm_text(meta.get(fb, ""))
    if fb_val and req_norm in fb_val:
      return True
  return False


def _get_runtime_rag_params() -> dict:
  """Load live Admin-configured RAG parameters from SQLite with safe defaults."""
  try:
    from quiz_service import get_rag_runtime_settings

    cfg = get_rag_runtime_settings()
    return {
        "threshold": float(cfg.get("out_of_scope_threshold", OUT_OF_SCOPE_THRESHOLD)),
        "top_k": int(cfg.get("top_k", 5)),
        "temperature": float(cfg.get("temperature", 0.2)),
    }
  except Exception:
    return {
        "threshold": OUT_OF_SCOPE_THRESHOLD,
        "top_k": 5,
        "temperature": 0.2,
    }


def retrieve_context(
    query: str,
    lop: str = "",
    chuong: str = "",
    bai: str = "",
    n_results: int | None = None,
    api_key: str = "",
    offline_only: bool = False,
) -> dict:
  """Semantic vector retrieval on ChromaDB (gemini-embedding-001 preferred, offline local fallback)."""
  runtime = _get_runtime_rag_params()
  if n_results is None:
    n_results = runtime["top_k"]
  n_results = max(1, min(20, int(n_results)))
  threshold = runtime["threshold"]
  query = (query or "").strip()
  if _is_greeting_only(query):
    return {
        "candidates": [],
        "best_similarity": 1.0,
        "similarity_pct": 100,
        "out_of_scope": False,
        "is_greeting": True,
        "engine_mode": "greeting-bypass",
        "offline_fallback": False,
    }
  if not query or _is_programming_query(query) or _is_non_physics_khtn_query(query, lop=lop):
    return {
        "candidates": [],
        "best_similarity": 0.0,
        "similarity_pct": 0,
        "out_of_scope": True,
        "engine_mode": "guardrail-blocked" if query else "none",
        "offline_fallback": False,
    }

  embed_keys = _get_gemini_api_keys(api_key)
  effective_key = embed_keys[0] if embed_keys else ""
  lop_clean = str(lop or "").strip()
  m_lop = re.search(r"\b(6|7|8|9|10|11|12)\b", lop_clean)
  lop_filter = "" if lop_clean.lower() in ["", "tất cả", "tất cả các lớp", "all"] else (m_lop.group(1) if m_lop else lop_clean)
  req_page, inferred_lop = extract_requested_page_and_grade(query, lop_filter)
  if not lop_filter and inferred_lop:
    lop_filter = inferred_lop
  where_clause = {"lop": lop_filter} if lop_filter else None

  summary_req = _detect_syllabus_summary_query(query, lop_filter)
  if summary_req and (summary_req.get("lop") in CANH_DIEU_CURRICULUM):
    sum_lop = summary_req["lop"]
    curr = CANH_DIEU_CURRICULUM[sum_lop]
    ch_num = summary_req.get("chuong_num") or ""
    matched_chaps = [
        ch for ch in curr["chapters"]
        if (not ch_num or ch["num"] == ch_num)
    ] or list(curr["chapters"])
    if not ch_num:
      # Narrow only if user explicitly named a single chapter topic
      q_n_sum = summary_req.get("q_norm", "")
      narrow = [
          ch for ch in matched_chaps
          if _norm_text(re.sub(r"^chương\s*\d+\s*:\s*", "", ch["title"], flags=re.I)) in q_n_sum
      ]
      if narrow:
        matched_chaps = narrow

    lines_sum = [f"Mục lục chương trình **{curr['subject']} (SGK Cánh Diều)** gồm {len(matched_chaps)} phần trọng tâm:"]
    for ch in matched_chaps:
      lines_sum.append(f"- **{ch['title']}**: {ch['summary']}")
    summary_text = "\n".join(lines_sum)

    pdf_info_sum = resolve_textbook_pdf(sum_lop, "3")
    summary_cand = {
        "id": f"CURRICULUM-L{sum_lop}" + (f"-C{ch_num}" if ch_num else ""),
        "metadata": {
            "mmkg_id": f"CURRICULUM-L{sum_lop}",
            "stt": "0",
            "mon": "Khoa học tự nhiên (Vật lý)" if sum_lop in ("6", "7", "8", "9") else "Vật lý",
            "bo_sach": "Cánh Diều",
            "lop": sum_lop,
            "chuong": matched_chaps[0]["title"] if len(matched_chaps) == 1 else f"Toàn bộ chương trình Lớp {sum_lop}",
            "bai": "Tổng quan các chương trọng tâm SGK Cánh Diều",
            "trang": "3",
            "pdf_page": pdf_info_sum.get("pdf_page"),
            "page_offset": pdf_info_sum.get("page_offset", 0),
            "pdf_url": pdf_info_sum.get("url", ""),
            "textbook_filename": pdf_info_sum.get("filename", ""),
            "chu_de": f"Tổng hợp kiến thức {curr['subject']}",
            "nguon": f"SGK {curr['subject']} Cánh Diều — Mục lục các chương",
            "cau_hoi": query,
            "dap_an_dung": "",
            "giai_thich": "",
            "tri_thuc": summary_text,
            "formula": "",
            "conditions": f"Chương trình {curr['subject']} Cánh Diều",
            "related_images": [],
        },
        "document": summary_text,
        "distance": 0.06,
        "similarity": 0.94,
        "similarity_pct": 94,
    }

    local_nodes, _ = _get_local_nodes_index()
    rep_candidates: list[dict] = [summary_cand]
    seen_chaps: set[str] = set()
    for node in local_nodes:
      if str(node.get("grade", "")).strip() != sum_lop:
        continue
      nid = str(node.get("id", ""))
      if not nid.startswith("PDF-"):
        continue
      ch_raw = str(node.get("chapter", "")).strip()
      if ch_num and not re.search(rf"\b(?:chuong|chu\s*de)\s*0*{re.escape(ch_num)}\b", _norm_text(ch_raw)):
        continue
      ch_key = _norm_text(ch_raw) or str(node.get("bai", ""))
      if ch_key in seen_chaps:
        continue
      seen_chaps.add(ch_key)
      pg_s = _extract_trang({"trang": node.get("trang"), "conditions": node.get("conditions", ""), "chuong": ch_raw, "bai": node.get("bai", "")})
      p_inf = resolve_textbook_pdf(sum_lop, pg_s)
      rep_candidates.append({
          "id": nid,
          "metadata": _normalize_candidate_topic({
              "mmkg_id": nid,
              "stt": nid,
              "mon": str(node.get("mon", "")).strip() or summary_cand["metadata"]["mon"],
              "bo_sach": "Cánh Diều",
              "lop": sum_lop,
              "chuong": ch_raw,
              "bai": str(node.get("bai", "")).strip(),
              "trang": pg_s,
              "pdf_page": p_inf.get("pdf_page"),
              "page_offset": p_inf.get("page_offset", 0),
              "pdf_url": p_inf.get("url", ""),
              "textbook_filename": p_inf.get("filename", ""),
              "chu_de": ch_raw,
              "nguon": str(node.get("conditions", "")).strip() or f"SGK {curr['subject']} Cánh Diều",
              "cau_hoi": str(node.get("title", "")).strip(),
              "tri_thuc": str(node.get("theory", "")).strip(),
              "formula": str(node.get("formula", "")).strip(),
              "conditions": str(node.get("conditions", "")).strip(),
              "related_images": node.get("related_images") or [],
          }),
          "document": str(node.get("theory", ""))[:1000],
          "distance": 0.12,
          "similarity": 0.88,
          "similarity_pct": 88,
      })
      if len(rep_candidates) >= max(5, n_results):
        break

    return {
        "candidates": rep_candidates[:n_results],
        "best_similarity": 0.94,
        "similarity_pct": 94,
        "threshold": threshold,
        "threshold_pct": int(round(threshold * 100)),
        "out_of_scope": False,
        "is_syllabus_summary": True,
        "requested_page": req_page,
        "engine_mode": "curriculum-overview",
        "offline_fallback": bool(offline_only),
    }

  legacy_total = _legacy_collection.count()
  gemini_col = None if offline_only else _get_gemini_collection()
  if (
      not offline_only
      and (gemini_col is None or gemini_col.count() < legacy_total)
      and effective_key
      and legacy_total <= 80
  ):
    try:
      gemini_col = ensure_gemini_collection(effective_key)
    except Exception:
      gemini_col = None

  fetch_k = max(n_results * 5, 25)
  raw_results = None
  engine_mode = "chroma-legacy-fallback"
  is_cosine = False
  offline_fallback_triggered = bool(offline_only)

  if (
      not offline_only
      and gemini_col is not None
      and gemini_col.count() > 0
      and embed_keys
  ):
    for ek in embed_keys:
      if _is_in_cooldown(ek, EMBEDDING_MODEL):
        continue
      try:
        client = _make_genai_client(ek, timeout_ms=12000)
        q_vec = embed_texts(client, [query], task_type="RETRIEVAL_QUERY")[0]
        raw_results = gemini_col.query(
            query_embeddings=[q_vec],
            n_results=fetch_k,
            where=where_clause,
            include=["metadatas", "distances", "documents"],
        )
        engine_mode = EMBEDDING_MODEL
        is_cosine = True
        break
      except Exception as exc:
        raw_results = None
        err_s = str(exc)
        if "429" in err_s or "RESOURCE_EXHAUSTED" in err_s:
          _set_cooldown(ek, EMBEDDING_MODEL, 300.0)
          continue
        if _is_network_error(exc):
          offline_fallback_triggered = True
          break

  if raw_results is None:
    try:
      raw_results = _legacy_collection.query(
          query_texts=[query],
          n_results=fetch_k,
          where=where_clause,
          include=["metadatas", "distances", "documents"],
      )
      engine_mode = "chroma-legacy-fallback"
      is_cosine = False
    except Exception:
      raw_results = {"ids": [[]], "metadatas": [[]], "distances": [[]], "documents": [[]]}
      engine_mode = "offline-sgk-keyword"
      is_cosine = False

  ids_list = (raw_results.get("ids") or [[]])[0]
  metas_list = (raw_results.get("metadatas") or [[]])[0]
  dists_list = (raw_results.get("distances") or [[]])[0]
  docs_list = (raw_results.get("documents") or [[]])[0]

  _VI_STOPWORDS = {
      "la", "gi", "nao", "cua", "va", "co", "cach", "lam", "nhu", "the",
      "cho", "toi", "ban", "mot", "nhung", "cac", "trong", "ve", "sau",
      "day", "hay", "duoc", "khong", "bao", "nhieu", "tai", "sao", "o", "dau",
  }
  q_tokens = [
      t for t in _norm_text(query).split()
      if len(t) >= 2 and t not in _VI_STOPWORDS
  ]
  q_nfc_tokens = [
      t
      for t in re.findall(r"[^\W\d_]+", unicodedata.normalize("NFC", query).lower())
      if len(t) >= 2 and _norm_text(t) not in _VI_STOPWORDS
  ]
  q_is_physics = _is_physics_or_greeting(query)

  candidates = []
  for idx, meta in enumerate(metas_list):
    dist = float(dists_list[idx]) if idx < len(dists_list) else 2.0
    doc_txt = docs_list[idx] if idx < len(docs_list) else ""
    if is_cosine:
      sim = max(0.0, min(1.0, 1.0 - dist))
    else:
      raw_sim = max(0.0, min(1.0, 1.0 - (dist / 2.0)))
      doc_words = set(re.findall(r"[a-z0-9]+", _norm_text(doc_txt)))
      doc_nfc_words = set(
          re.findall(r"[^\W\d_]+", unicodedata.normalize("NFC", doc_txt).lower())
      )
      if q_tokens:
        overlap = sum(1 for t in q_tokens if t in doc_words) / len(q_tokens)
      else:
        overlap = 0.0
      if q_nfc_tokens:
        nfc_overlap = sum(1 for t in q_nfc_tokens if t in doc_nfc_words) / len(q_nfc_tokens)
      else:
        nfc_overlap = overlap
      if not q_is_physics and (overlap < 0.55 or nfc_overlap < 0.50):
        sim = min(raw_sim, round(0.18 + min(overlap, nfc_overlap) * 0.25, 4))
      else:
        sim = raw_sim

    sim = max(0.0, min(1.0, sim))
    enriched_c = _enrich_candidate_from_local_nodes({
        "id": ids_list[idx] if idx < len(ids_list) else f"row_{idx}",
        "metadata": dict(meta or {}),
        "document": doc_txt,
        "distance": round(dist, 4),
        "similarity": round(sim, 4),
        "similarity_pct": compute_similarity_pct(sim),
    })
    if _is_physics_record(enriched_c.get("metadata"), doc_txt):
      candidates.append(enriched_c)

  # In offline / legacy fallback mode, blend direct keyword search on mmkg_dataset.json
  # so Vietnamese physics concepts (which English MiniLM embeds weakly) match accurately.
  if not is_cosine:
    kw_hits = _offline_keyword_search_dataset(
        query=query,
        lop=lop_filter,
        chuong=chuong,
        bai=bai,
        n_results=fetch_k,
    )
    if kw_hits:
      merged_by_key: dict[tuple[str, str], dict] = {}
      for c in candidates:
        m = c["metadata"]
        k = (str(m.get("lop", "")), str(m.get("stt", "")).lstrip("0") or c["id"])
        if k not in merged_by_key or c["similarity"] > merged_by_key[k]["similarity"]:
          merged_by_key[k] = c
      for kc in kw_hits:
        km = kc["metadata"]
        kk = (str(km.get("lop", "")), str(km.get("stt", "")).lstrip("0") or kc["id"])
        if kk not in merged_by_key:
          kc["similarity_pct"] = compute_similarity_pct(kc["similarity"])
          merged_by_key[kk] = kc
        else:
          existing_c = merged_by_key[kk]
          if kc["similarity"] > existing_c["similarity"]:
            existing_c["similarity"] = kc["similarity"]
            existing_c["similarity_pct"] = compute_similarity_pct(kc["similarity"])
            existing_c["distance"] = kc["distance"]
      candidates = sorted(
          merged_by_key.values(), key=lambda x: x["similarity"], reverse=True
      )
      if engine_mode == "offline-sgk-keyword" or not metas_list:
        engine_mode = "offline-sgk-keyword"

  # Strict grade isolation when lop_filter is specified
  if lop_filter:
    candidates = [
        c for c in candidates
        if str((c.get("metadata") or {}).get("lop", "")).strip() == lop_filter
    ]

  # Backward-compatible filtering on chuong and bai:
  # Only narrow down if at least one candidate matches; otherwise keep soft-compatibility
  # when legacy records lack chuong/bai fields.
  chuong_clean = str(chuong or "").strip()
  bai_clean = str(bai or "").strip()
  if chuong_clean and chuong_clean.lower() not in ("tất cả", "all"):
    has_chuong_schema = any(
        bool(str(c["metadata"].get("chuong", "")).strip()) for c in candidates
    )
    filtered_chuong = [
        c
        for c in candidates
        if _matches_optional_field(
            c["metadata"], "chuong", chuong_clean, ["chu_de", "nguon", "tri_thuc"]
        )
    ]
    if filtered_chuong or has_chuong_schema:
      candidates = filtered_chuong

  if bai_clean and bai_clean.lower() not in ("tất cả", "all"):
    has_bai_schema = any(
        bool(str(c["metadata"].get("bai", "")).strip()) for c in candidates
    )
    filtered_bai = [
        c
        for c in candidates
        if _matches_optional_field(
            c["metadata"], "bai", bai_clean, ["chu_de", "nguon", "tri_thuc"]
        )
    ]
    if filtered_bai or has_bai_schema:
      candidates = filtered_bai

  # Exact/phrase & core physics concept re-ranking
  candidates = _rerank_physics_candidates(query, candidates, is_cosine=is_cosine)

  # Direct page lookup / boosting when user query explicitly asks about 'trang X'
  if req_page:
    _get_local_nodes_index()
    page_nodes: list[dict] = []
    if lop_filter:
      page_nodes = list(_OFFLINE_NODES_BY_GRADE_PAGE.get((lop_filter, req_page), []))
    else:
      for (g_k, p_k), p_list in _OFFLINE_NODES_BY_GRADE_PAGE.items():
        if p_k == req_page:
          page_nodes.extend(p_list)

    if page_nodes:
      q_page_tokens = [
          t for t in re.findall(r"[a-z0-9]+", _norm_text(query))
          if len(t) >= 2 and t not in {"trang", "tr", "sgk", "vat", "ly", "lop", req_page}
      ]
      page_candidates = []
      seen_pids = set()
      for p_node in page_nodes:
        nid = str(p_node.get("id", "")).strip()
        if not nid or nid in seen_pids:
          continue
        seen_pids.add(nid)
        g_val = str(p_node.get("grade", "")).strip()
        title = str(p_node.get("title", "")).strip()
        theory = str(p_node.get("theory", "")).strip()
        formula = str(p_node.get("formula", "")).strip()
        chapter = str(p_node.get("chapter", "")).strip()
        conds = str(p_node.get("conditions", "")).strip()
        rel_imgs = p_node.get("related_images") or []
        combined_txt = f"{title} {chapter} {conds} {theory} {formula}"
        doc_w = set(re.findall(r"[a-z0-9]+", _norm_text(combined_txt)))
        tok_ratio = (
            sum(1 for t in q_page_tokens if t in doc_w) / len(q_page_tokens)
            if q_page_tokens
            else 0.0
        )
        page_sim = min(0.96, round(0.86 + 0.08 * tok_ratio, 4))
        first_src = (
            str(rel_imgs[0].get("src", "")).strip()
            if isinstance(rel_imgs, list) and rel_imgs and isinstance(rel_imgs[0], dict)
            else ""
        )
        m_stt = re.search(r"STT0*(\d+)", nid, re.IGNORECASE)
        stt_val = m_stt.group(1) if m_stt else nid
        page_candidates.append({
            "id": nid,
            "metadata": {
                "mmkg_id": nid,
                "stt": stt_val,
                "mon": str(p_node.get("mon", "")).strip() or ("Khoa học tự nhiên (Vật lý)" if g_val in ("6", "7", "8", "9") else "Vật lý"),
                "bo_sach": str(p_node.get("bo_sach", "")).strip() or "Cánh Diều",
                "lop": g_val,
                "chuong": chapter,
                "bai": str(p_node.get("bai", "")).strip(),
                "trang": req_page,
                "chu_de": " ".join(str(x) for x in (p_node.get("concepts") or [])) or chapter,
                "nguon": conds or f"SGK Vật lý lớp {g_val} Cánh Diều — Trang {req_page}",
                "cau_hoi": title,
                "dap_an_dung": "",
                "giai_thich": "",
                "tri_thuc": theory,
                "formula": formula,
                "conditions": conds,
                "anh_drive": os.path.basename(first_src) if first_src else "",
                "anh_full_path": first_src,
                "related_images": rel_imgs,
            },
            "document": combined_txt[:1200],
            "distance": round(1.0 - page_sim, 4),
            "similarity": page_sim,
            "similarity_pct": compute_similarity_pct(page_sim),
        })
      page_candidates.sort(key=lambda x: x["similarity"], reverse=True)
      rest = [c for c in candidates if c.get("id") not in seen_pids]
      candidates = page_candidates + rest
    elif lop_filter:
      # Page exists in real PDF even if not yet chunked in mmkg_dataset.json
      pdf_chk = resolve_textbook_pdf(lop_filter, req_page)
      tot_p = int(pdf_chk.get("total_pages") or 0)
      pdf_p = int(pdf_chk.get("pdf_page") or 0)
      if pdf_chk.get("found") and (tot_p == 0 or 1 <= pdf_p <= tot_p):
        subj = "Khoa học tự nhiên (Vật lý)" if lop_filter in ("6", "7", "8", "9") else "Vật lý"
        synth = {
            "id": f"L{lop_filter}-PAGE{req_page}",
            "metadata": {
                "stt": f"PAGE{req_page}",
                "mon": subj,
                "bo_sach": "Cánh Diều",
                "lop": lop_filter,
                "chuong": f"SGK {subj} Lớp {lop_filter}",
                "bai": "",
                "trang": req_page,
                "chu_de": f"Nội dung Trang {req_page}",
                "nguon": f"SGK {subj} lớp {lop_filter} Cánh Diều — Trang {req_page}",
                "cau_hoi": f"Nội dung SGK trang {req_page}",
                "tri_thuc": "",
                "related_images": [],
            },
            "document": f"Trang {req_page} sách giáo khoa {subj} lớp {lop_filter} Cánh Diều",
            "distance": 0.14,
            "similarity": 0.86,
            "similarity_pct": 86,
        }
        candidates = [synth] + candidates

  candidates = candidates[:n_results]
  for c in candidates:
    cm = c.get("metadata") or {}
    t_str = _extract_trang(cm, fallback_text=str(c.get("document", "")))
    if t_str:
      cm["trang"] = t_str
    c_lop = str(cm.get("lop", "")).strip()
    if c_lop:
      p_info = resolve_textbook_pdf(c_lop, t_str)
      cm["pdf_page"] = p_info.get("pdf_page")
      cm["page_offset"] = p_info.get("page_offset", 0)
      cm["pdf_url"] = p_info.get("url", "")
      cm["textbook_filename"] = p_info.get("filename", "")

  best_sim = candidates[0]["similarity"] if candidates else 0.0
  best_pct = compute_similarity_pct(best_sim)
  threshold_pct = int(round(threshold * 100))
  out_of_scope = best_pct < threshold_pct
  if out_of_scope:
    candidates = []

  return {
      "candidates": candidates,
      "best_similarity": round(best_sim, 4),
      "similarity_pct": best_pct,
      "threshold": threshold,
      "threshold_pct": threshold_pct,
      "out_of_scope": out_of_scope,
      "requested_page": req_page,
      "engine_mode": engine_mode,
      "offline_fallback": offline_fallback_triggered,
  }


_COOLDOWN_LOCK = threading.Lock()
_MODEL_KEY_COOLDOWNS: dict[tuple[str, str], float] = {}
_FALLBACK_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3.1-flash-lite",
]
_DEPRECATED_MODEL_RE = re.compile(r"gemini-(?:1\.|2\.0|2\.5)", re.IGNORECASE)


def _get_gemini_api_keys(explicit_key: str = "") -> list[str]:
  """Collect unique, non-placeholder Gemini API keys in priority order (explicit -> GEMINI_API_KEYS -> GEMINI_API_KEY)."""
  raw_items: list[str] = []
  if explicit_key and str(explicit_key).strip():
    raw_items.append(str(explicit_key).strip())
  multi_env = os.getenv("GEMINI_API_KEYS", "")
  if multi_env:
    raw_items.extend(part.strip() for part in multi_env.split(","))
  single_env = os.getenv("GEMINI_API_KEY", "").strip()
  if single_env:
    raw_items.append(single_env)

  seen: set[str] = set()
  keys: list[str] = []
  for item in raw_items:
    clean = item.strip().strip("\"'")
    if not clean or clean == "your_gemini_api_key_here":
      continue
    if clean not in seen:
      seen.add(clean)
      keys.append(clean)
  return keys


def _key_fingerprint(api_key: str) -> str:
  return hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:12]


def _key_masked_tag(api_key: str) -> str:
  return f"...{api_key[-4:]}" if len(api_key) >= 4 else "key"


def _is_in_cooldown(api_key: str, model_name: str) -> bool:
  fp = _key_fingerprint(api_key)
  now = time.monotonic()
  with _COOLDOWN_LOCK:
    until = _MODEL_KEY_COOLDOWNS.get((fp, model_name), 0.0)
    if until > now:
      return True
    if (fp, model_name) in _MODEL_KEY_COOLDOWNS:
      _MODEL_KEY_COOLDOWNS.pop((fp, model_name), None)
    return False


def _set_cooldown(api_key: str, model_name: str, seconds: float) -> None:
  fp = _key_fingerprint(api_key)
  with _COOLDOWN_LOCK:
    _MODEL_KEY_COOLDOWNS[(fp, model_name)] = time.monotonic() + max(1.0, float(seconds))


def _make_genai_client(api_key: str, timeout_ms: int = 15000) -> genai.Client:
  return genai.Client(
      api_key=api_key,
      http_options=types.HttpOptions(
          timeout=timeout_ms,
          retry_options=types.HttpRetryOptions(attempts=1),
      ),
  )


def _generate_with_retry(
    client: genai.Client | None,
    contents: list,
    system_instruction: str,
    temperature: float,
    api_keys: list[str] | None = None,
) -> str:
  preferred_model = MODEL_NAME
  try:
    from quiz_service import get_ai_model_config
    cfg_m = get_ai_model_config().get("generator_model", "").strip()
    if cfg_m and not _DEPRECATED_MODEL_RE.search(cfg_m):
      preferred_model = cfg_m
  except Exception:
    pass

  candidate_models: list[str] = []
  for m in [preferred_model, MODEL_NAME, *_FALLBACK_MODELS]:
    if m and not _DEPRECATED_MODEL_RE.search(m) and m not in candidate_models:
      candidate_models.append(m)

  keys_to_try = list(api_keys or [])
  if not keys_to_try:
    keys_to_try = _get_gemini_api_keys()

  attempts: list[tuple[str, genai.Client, str]] = []
  if keys_to_try:
    for k in keys_to_try:
      attempts.append((k, _make_genai_client(k, timeout_ms=15000), _key_masked_tag(k)))
  elif client is not None:
    attempts.append(("client-arg", client, "client-arg"))
  else:
    raise RuntimeError("NO_API_KEY")

  last_err: Exception | None = None
  deadline = time.monotonic() + 45.0
  for k_raw, cli, k_tag in attempts:
    for m_name in candidate_models:
      if time.monotonic() > deadline:
        break
      if _is_in_cooldown(k_raw, m_name):
        continue
      try:
        response = cli.models.generate_content(
            model=m_name,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                temperature=temperature,
            ),
        )
        text = getattr(response, "text", None)
        if text and text.strip():
          return text
        return "Tôi chưa nhận được nội dung phản hồi."
      except Exception as e:
        last_err = e
        err_msg = str(e)
        err_low = err_msg.lower()
        is_quota = (
            "429" in err_msg
            or "402" in err_msg
            or "resource_exhausted" in err_low
            or "quota" in err_low
            or "payment required" in err_low
            or "insufficient" in err_low
        )
        is_timeout = (
            isinstance(e, TimeoutError)
            or "timeout" in err_low
            or "timed out" in err_low
            or "deadline" in err_low
        )
        is_overload = (
            "503" in err_msg
            or "unavailable" in err_low
            or "overloaded" in err_low
            or "high demand" in err_low
        )
        is_not_found = "404" in err_msg or "not_found" in err_low or "not found" in err_low
        is_auth = "401" in err_msg or "403" in err_msg or "api_key_invalid" in err_low
        if is_quota:
          _set_cooldown(k_raw, m_name, 180.0)
          print(f"[rag_engine] Quota/Credit ({k_tag} / {m_name}) — tạm nghỉ 180s, chuyển dự phòng.", flush=True)
          continue
        if is_timeout or is_overload:
          _set_cooldown(k_raw, m_name, 45.0)
          print(f"[rag_engine] Timeout/Quá tải ({k_tag} / {m_name}) — tạm nghỉ 45s, chuyển dự phòng.", flush=True)
          continue
        if is_not_found:
          _set_cooldown(k_raw, m_name, 600.0)
          print(f"[rag_engine] Model không khả dụng ({m_name}) — bỏ qua.", flush=True)
          continue
        if is_auth:
          for m_skip in candidate_models:
            _set_cooldown(k_raw, m_skip, 300.0)
          print(f"[rag_engine] Key lỗi xác thực ({k_tag}) — chuyển key kế tiếp.", flush=True)
          break
        print(f"[rag_engine] Lỗi tạm thời ({k_tag} / {m_name}): {err_msg[:160]}", flush=True)
        continue

  raise RuntimeError(str(last_err) if last_err else "ALL_MODELS_IN_COOLDOWN")


def _build_profile_prompt(profile: dict) -> str:
  if not isinstance(profile, dict) or not profile:
    return ""

  name = _clean_student_display_name(profile.get("name") or "")
  level = (profile.get("level") or "trungbinh").strip()
  style = (profile.get("style") or "trucquan").strip()
  weak_topics = (profile.get("weak_topics") or "").strip()

  level_map = {
      "coban": (
          "Cơ bản / Cần củng cố: Giải thích thật chậm từng bước, nhắc lại công"
          " thức gốc, giải thích rõ ký hiệu và cách đổi đơn vị sang hệ SI."
      ),
      "trungbinh": (
          "Khá / Bám sát SGK: Trình bày mạch lạc, đầy đủ các bước theo chuẩn"
          " SGK Vật lý Cánh Diều."
      ),
      "nangcao": (
          "Nâng cao / Luyện thi: Đi sâu vào bản chất vật lý, chỉ ra các bẫy"
          " thường gặp và gợi ý phương pháp giải nhanh khi phù hợp."
      ),
  }

  style_map = {
      "tungbuoc": (
          "Gợi mở từng bước: Chia nhỏ lập luận, nêu rõ hướng suy nghĩ trước khi"
          " thay số."
      ),
      "trucquan": (
          "Trực quan & Thực tế: Liên hệ hiện tượng vật lý đời sống, mô tả rõ"
          " chiều lực, chiều dòng điện hoặc dạng đồ thị."
      ),
      "ngangon": (
          "Ngắn gọn & Súc tích: Đi thẳng vào công thức trọng tâm, các bước tính"
          " chính và kết quả cuối cùng."
      ),
  }

  lines = ["[HỒ SƠ CÁ NHÂN HÓA HỌC SINH]:"]
  if name:
    lines.append(f"- Tên người học: {name} (hãy gọi tên {name} khi trò chuyện).")
  else:
    lines.append('- Xưng hô thân thiện: gọi người học là "bạn" (tuyệt đối không gọi là "Học sinh mặc định").')
  lines.append(f"- Mức độ tiếp thu: {level_map.get(level, level_map['trungbinh'])}")
  lines.append(f"- Phong cách ưu tiên: {style_map.get(style, style_map['trucquan'])}")
  if weak_topics:
    lines.append(
        f"- Phần kiến thức hay nhầm lẫn cần lưu ý thêm: {weak_topics}."
    )
  return "\n".join(lines) + "\n"


def _build_offline_sgk_reply(
    user_query: str,
    candidates: list[dict],
    reason_note: str = "",
    custom_header: str = "",
) -> str:
  """Format verbatim local SGK knowledge, formulas, explanations and citations when offline or rate-limited."""
  header = custom_header.strip() if custom_header else (
      "> 📴 **Đang chạy chế độ Offline (Tra cứu trực tiếp SGK cục bộ)**"
      + (f" — {reason_note}" if reason_note else "")
  )
  if _is_greeting_only(user_query):
    return (
        f"{header}\n\n"
        "Xin chào! Hiện hệ thống đang ở chế độ **Tra cứu Ngoại tuyến (Offline SGK)**. "
        "Bạn vẫn có thể tra cứu định nghĩa, công thức Vật lý SGK Cánh Diều lớp 6–12, "
        "xem ảnh minh họa SGK và làm bài trắc nghiệm 3 dạng ngay trên máy."
    )
  if not candidates:
    if custom_header:
      return (
          "Hệ thống AI hiện đang tạm quá tải lượt hỏi trong ngày và tôi chưa tìm thấy "
          "mục kiến thức khớp trực tiếp trong kho SGK với câu hỏi này. Bạn hãy thử nêu rõ "
          "tên định luật, đại lượng hoặc chọn đúng Khối lớp (6–12) để tôi tra cứu nguyên văn từ SGK Cánh Diều nhé!"
      )
    return (
        f"{header}\n\n"
        "Không tìm thấy mục kiến thức SGK phù hợp với từ khóa này trong kho dữ liệu cục bộ. "
        "Bạn hãy thử nhập rõ tên định luật, đại lượng hoặc chọn đúng Khối lớp."
    )

  sections = [header]
  for i, item in enumerate(candidates[:3], start=1):
    m = item.get("metadata") or {}
    lop = str(m.get("lop", "")).strip() or "-"
    chuong = str(m.get("chuong", "") or m.get("chu_de", "")).strip()
    bai = str(m.get("bai", "")).strip()
    trang = _extract_trang(m)
    nguon = str(m.get("nguon", "")).strip()
    title_parts = [f"Lớp {lop}"]
    if chuong:
      title_parts.append(chuong)
    if bai:
      title_parts.append(bai)
    if trang and f"Trang {trang}" not in chuong:
      title_parts.append(f"Trang {trang}")

    lines = [
        f"### Kết quả #{i} — {' · '.join(title_parts)} *(Độ khớp: {item.get('similarity', 0):.2f})*"
    ]
    tri_thuc = str(m.get("tri_thuc", "")).strip()
    formula = str(m.get("formula", "")).strip()
    conditions = str(m.get("conditions", "")).strip()
    cau_hoi = str(m.get("cau_hoi", "")).strip()
    dap_an = str(m.get("dap_an_dung", "")).strip()
    giai_thich = str(m.get("giai_thich", "")).strip()

    if tri_thuc:
      lines.append(f"**Kiến thức chuẩn SGK:**\n{tri_thuc}")
    if formula:
      lines.append(f"**Công thức:**\n{formula}")
    if conditions and conditions != nguon:
      lines.append(f"**Điều kiện áp dụng / Lưu ý:** {conditions}")
    if cau_hoi and cau_hoi not in tri_thuc:
      lines.append(f"**Ví dụ / Câu hỏi SGK:** {cau_hoi}")
    if dap_an:
      lines.append(f"**Đáp án chuẩn:** {dap_an}")
    if giai_thich:
      lines.append(f"**Giải thích:** {giai_thich}")
    if nguon:
      lines.append(f"*Nguồn trích dẫn: {nguon}*")
    sections.append("\n\n".join(lines))

  return "\n\n---\n\n".join(sections)


def _is_raw_image_caption_like(text: str) -> bool:
  n = _norm_text(text)
  if not n:
    return True
  bad_prefixes = (
      "quan sat",
      "dua vao hinh",
      "hinh anh",
      "buc chan dung",
      "hinh minh hoa",
      "xem hinh",
      "trong hinh",
      "nhin vao hinh",
  )
  return any(n.startswith(bp) for bp in bad_prefixes) or "stt0" in n


def _extract_clean_sgk_topic(meta: dict | None, fallback_grade: str = "") -> tuple[str, str]:
  m = meta or {}
  lop = str(m.get("lop", "") or "").strip() or (
      re.search(r"\b(6|7|8|9|10|11|12)\b", str(fallback_grade or "")).group(1)
      if re.search(r"\b(6|7|8|9|10|11|12)\b", str(fallback_grade or ""))
      else ""
  )
  generic = {
      "vat ly",
      "khoa hoc tu nhien",
      f"lop {lop}" if lop else "",
      "-",
      "tất cả",
      "tat ca",
  }

  cands = [
      str(m.get("chu_de", "")).strip(),
      str(m.get("chuong", "")).strip(),
      str(m.get("bai", "")).strip(),
  ]
  topic = ""
  for raw in cands:
    if not raw:
      continue
    # Strip trailing page suffix like "(Trang 50)" cleanly
    cleaned = re.sub(r"\s*\((?:Trang|TRang)\s*\d+[^)]*\)", "", raw, flags=re.IGNORECASE).strip()
    n = _norm_text(cleaned)
    if not n or n in generic or _is_raw_image_caption_like(cleaned):
      continue
    if n.startswith("sgk ") and ("canh dieu" in n or "cd" in n):
      continue
    topic = cleaned
    break

  if not topic:
    # Fallback to clean query fragment if it mentions a physics term
    topic = f"kiến thức Vật lý lớp {lop} SGK Cánh Diều" if lop else "kiến thức Vật lý SGK Cánh Diều"
  return topic, lop


def _infer_accented_topic_from_query(user_query: str, lop: str = "") -> str:
  """Map unaccented or shorthand physics queries to clean accented Vietnamese topic labels."""
  qn = _norm_text(user_query)
  if re.search(r"\b(?:km/h|m/s|toc\s+do|van\s+toc|quang\s+duong)\b", qn):
    return "tốc độ và đổi đơn vị tốc độ"
  if re.search(r"\b(?:am\s+cao|am\s+tram|am\s+bong|do\s+cao|do\s+to|tan\s+so|bien\s+do)\b", qn):
    return "độ cao, độ to, tần số và biên độ của âm"
  if re.search(r"\b(?:phong\s+thu\s+am|tieu\s+am|xop|tieng\s+vang|hang\s+dong|phan\s+xa\s+am|tieng\s+on)\b", qn):
    return "phản xạ âm, tiếng vang và chống ô nhiễm tiếng ồn"
  if re.search(r"\b(?:duong\s+ray|truyen\s+am|song\s+am|am\s+thanh)\b", qn):
    return "sự truyền âm trong các môi trường"
  if re.search(r"\b(?:guong\s+phang|phan\s+xa\s+anh\s+sang|anh\s+ao|bong\s+toi|bong\s+nang|tia\s+sang)\b", qn):
    return "ánh sáng, phản xạ ánh sáng và gương phẳng"
  if re.search(r"\b(?:nam\s+cham|tu\s+truong|tu\s+pho|duong\s+suc\s+tu|la\s+ban)\b", qn):
    return "nam châm, từ trường và la bàn"
  if re.search(r"\b(?:km|dm|cm|mm|ghd|dcnn|gioi\s+han\s+do|do\s+chia\s+nho\s+nhat|thuoc|chieu\s+dai|do\s+dai)\b", qn):
    return "đo chiều dài và đổi đơn vị"
  if re.search(r"\b(?:kg|gam|tan|ta|yen|mg|khoi\s+luong)\b", qn):
    return "đo khối lượng và đổi đơn vị"
  if re.search(r"\b(?:gio|phut|giay|thoi\s+gian)\b", qn):
    return "đo thời gian"
  if re.search(r"\b(?:nhiet\s+ke|nhiet\s+do)\b", qn):
    return "đo nhiệt độ"
  if re.search(r"\b(?:tau\s+ngam|thuon\s+nhon|luc\s+can)\b", qn):
    return "lực cản của nước và không khí"
  if re.search(r"\b(?:ma\s+sat|lop\s+xe|de\s+giay|ranh\s+khia|o\s+bi|dau\s+mo)\b", qn):
    return "lực ma sát trong đời sống"
  if re.search(r"\b(?:trong\s+luong|trong\s+luc|luc\s+ke|luc\s+hap\s+dan)\b", qn):
    return "trọng lượng và lực hấp dẫn"
  if re.search(r"\b(?:nang\s+luong|nhien\s+lieu|tai\s+tao)\b", qn):
    return "năng lượng và sự chuyển hóa năng lượng"
  if re.search(r"\b(?:mat\s+troi|mat\s+trang|hanh\s+tinh|ngan\s+ha)\b", qn):
    return "Trái Đất và Bầu trời"
  if re.search(r"\b(?:toc\s+do|van\s+toc|quang\s+duong)\b", qn):
    return "tốc độ và chuyển động"
  if re.search(r"\b(?:g/cm3|kg/m3|khoi\s+luong\s+rieng|trong\s+luong\s+rieng)\b", qn):
    return "khối lượng riêng và đổi đơn vị đo"
  if re.search(r"\b(?:cm2|dm2|mm2|m2|ap\s+suat|archimedes|ac\s*si\s*met|luc\s+day|pascal)\b", qn):
    return "áp suất và lực đẩy Archimedes"
  if re.search(r"\b(?:moment|momen|don\s+bay|canh\s+tay\s+don|truc\s+quay)\b", qn):
    return "moment lực và đòn bẩy"
  if re.search(r"\b(?:doi\s+luu|dan\s+nhiet|buc\s+xa\s+nhiet|truyen\s+nhiet|noi\s+nang|no\s+vi\s+nhiet|dieu\s+hoa|ao\s+mong)\b", qn):
    return "nội năng, truyền nhiệt và sự nở vì nhiệt"
  if re.search(r"\b(?:ma|mv|ampe\s+ke|von\s+ke|nhiem\s+dien|co\s+xat|cuong\s+do\s+dong\s+dien)\b", qn):
    return "cường độ dòng điện, hiệu điện thế và mạch điện"
  if re.search(r"\b(?:dong\s+nang|the\s+nang|co\s+nang|cong\s+suat)\b", qn):
    return "công và cơ năng"
  if re.search(r"\b(?:dien|ohm|hieu\s+dien\s+the|dien\s+tro)\b", qn):
    return "điện học và mạch điện"
  if re.search(r"\b(?:newton|gia\s+toc|roi\s+tu\s+do|dong\s+luong)\b", qn):
    return "các định luật Newton và chuyển động"
  return f"kiến thức Vật lý lớp {lop}" if lop else "chủ đề Vật lý vừa hỏi"


def _build_grounded_follow_ups(
    retrieval: dict | None,
    grade: str = "",
    user_query: str = "",
) -> list[str]:
  cands = (retrieval or {}).get("candidates") or []
  top_meta = (cands[0].get("metadata") or {}) if cands else {}
  topic, lop = _extract_clean_sgk_topic(top_meta, fallback_grade=grade)
  # Ensure topic is clean accented Vietnamese (never leak raw unaccented query strings)
  topic_norm = _norm_text(topic)
  has_diacritics = unicodedata.normalize("NFC", topic) != topic_norm
  if topic.lower().startswith("kiến thức vật lý") or (len(topic) > 8 and not has_diacritics):
    clean_topic = _infer_accented_topic_from_query(user_query, lop=lop)
  else:
    clean_topic = topic

  grade_tag = f" (Vật lý lớp {lop} SGK Cánh Diều)" if lop else " (SGK Vật lý Cánh Diều)"
  return [
      f"Công thức trọng tâm và đơn vị đo chuẩn của {clean_topic}{grade_tag} là gì?",
      f"Điều kiện áp dụng và các lỗi sai thường gặp khi học {clean_topic}{grade_tag}?",
      f"Cho tôi 1 bài tập vận dụng có hướng dẫn từng bước về {clean_topic}{grade_tag}.",
  ]


def _extract_follow_ups_from_reply(
    raw_text: str,
    retrieval: dict | None,
    grade: str,
    user_query: str,
) -> tuple[str, list[str]]:
  text = str(raw_text or "")
  extracted: list[str] = []
  m = re.search(
      r"\[GOI_Y_TIEP_THEO\](.*?)\[/GOI_Y_TIEP_THEO\]",
      text,
      flags=re.DOTALL | re.IGNORECASE,
  )
  if m:
    block = m.group(1)
    text = (text[: m.start()] + text[m.end() :]).strip()
    for line in block.splitlines():
      ln = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", line).strip()
      if len(ln) < 14 or _is_raw_image_caption_like(ln):
        continue
      if ln not in extracted:
        extracted.append(ln)
      if len(extracted) >= 3:
        break
  else:
    # Strip partial unclosed tag if MAX_TOKENS truncated the very end
    text = re.sub(r"\[GOI_Y_TIEP_THEO\].*$", "", text, flags=re.DOTALL | re.IGNORECASE).strip()

  fallbacks = _build_grounded_follow_ups(retrieval, grade=grade, user_query=user_query)
  for fb in fallbacks:
    if len(extracted) >= 3:
      break
    if fb not in extracted:
      extracted.append(fb)
  return text, extracted[:3]


def detect_interactive_quiz_intent(
    user_query: str,
    default_grade: str = "",
    default_chuong: str = "",
    default_bai: str = "",
) -> dict | None:
  """Detect when a student asks for a practice quiz in chat (excluding pasted A/B/C/D problems)."""
  raw = str(user_query or "").strip()
  if not raw or len(raw) > 220:
    return None
  # Skip if the user pasted options A. ... B. ... to solve an existing question
  if re.search(r"(?:^|\n|\s)A[.\)]\s*.+\s+B[.\)]\s*", raw, re.IGNORECASE):
    return None

  q_norm = _norm_text(raw)
  # Exclude explanation/answer lookup about a specific question
  if re.search(r"\b(?:giai\s+thich|tai\s+sao|vi\s+sao|dap\s+an\s+cau\s+nay|chon\s+dap\s+an\s+nao)\b", q_norm):
    return None
  if re.match(r"^(?:em\s+)?chon\s+(?:dap\s+an\s+)?[abcd]\b", q_norm):
    return None

  has_quiz_word = bool(re.search(r"\b(?:trac\s+nghiem|quiz|de\s+on\s+tap|de\s+luyen\s+tap|de\s+kiem\s+tra|bo\s+cau\s+hoi)\b", q_norm))
  has_request_verb = bool(re.search(r"\b(?:cho|tao|ra|sinh|luyen|lam|xin|muon\s+lam|hay\s+ra|hay\s+tao)\b", q_norm))
  has_num_cau = bool(re.search(r"\b\d{1,2}\s*cau(?:\s+hoi)?\b", q_norm))
  if not (has_quiz_word and (has_request_verb or has_num_cau or q_norm.startswith("trac nghiem"))):
    return None

  # Extract requested question count (avoid grabbing grade/chapter numbers)
  so_cau = 5
  m_cnt = re.search(r"\b(\d{1,2})\s*(?:cau(?:\s+hoi)?|bai\s+tap)\b", q_norm)
  if m_cnt:
    so_cau = max(1, min(30, int(m_cnt.group(1))))

  # Extract grade
  lop = ""
  m_lop = re.search(r"\b(?:lop|khoi)\s*(6|7|8|9|10|11|12)\b", q_norm)
  if m_lop:
    lop = m_lop.group(1)
  else:
    m_def_lop = re.search(r"\b(6|7|8|9|10|11|12)\b", str(default_grade or ""))
    if m_def_lop:
      lop = m_def_lop.group(1)

  # Extract chapter / topic
  chuong_out = ""
  m_ch_num = re.search(r"\b(?:chuong|chu\s+de)\s*0*(\d{1,2})\b", q_norm)
  if m_ch_num:
    chuong_out = f"Chương {int(m_ch_num.group(1))}"
  elif default_chuong and _norm_text(default_chuong) not in ("all", "tat ca"):
    chuong_out = str(default_chuong).strip()
  else:
    m_topic = re.search(
        r"\b(?:ve|phan|chuyen\s+de)\s+([a-z0-9\s]{3,40}?)(?:\s+(?:lop|chuong|bai|di|nhe|nha|giup|voi|khong)|\s*$)",
        q_norm,
    )
    if m_topic:
      cand_t = m_topic.group(1).strip()
      if cand_t and not re.match(r"^(?:vat\s+ly|khtn|khoa\s+hoc\s+tu\s+nhien|trac\s+nghiem)\b", cand_t):
        chuong_out = cand_t

  # Extract lesson
  bai_out = ""
  m_bai = re.search(r"\bbai\s*0*(\d{1,2})\b", q_norm)
  if m_bai:
    bai_out = f"Bài {int(m_bai.group(1))}"
  elif default_bai and _norm_text(default_bai) not in ("all", "tat ca"):
    bai_out = str(default_bai).strip()

  # Extract difficulty
  muc_do = ""
  if "nhan biet" in q_norm or "co ban" in q_norm or "de " in q_norm:
    muc_do = "nhan_biet"
  elif "thong hieu" in q_norm or "trung binh" in q_norm:
    muc_do = "thong_hieu"
  elif "van dung" in q_norm or "nang cao" in q_norm or "kho" in q_norm:
    muc_do = "van_dung"

  return {
      "so_cau": so_cau,
      "lop": lop,
      "chuong": chuong_out,
      "bai": bai_out,
      "muc_do": muc_do,
  }


def ask_physics_bot(
    user_query: str,
    grade: str = "Tất cả",
    api_key: str = "",
    user_images_b64: list = None,
    history: list = None,
    mode: str = "chat",
    student_profile: dict = None,
    chuong: str = "",
    bai: str = "",
    offline_only: bool = False,
) -> dict:
  user_query = (user_query or "").strip()
  api_keys = _get_gemini_api_keys(api_key)
  effective_api_key = api_keys[0] if api_keys else ""
  user_images_b64 = user_images_b64 or []
  history = history or []

  if not user_query and not user_images_b64:
    return {
        "status": "error",
        "reply": "Bạn hãy nhập câu hỏi hoặc gửi hình ảnh bài tập Vật lý nhé.",
        "metadata": {},
        "images": [],
    }

  ok_in, block_msg = check_input_guardrail(
      user_query, has_images=bool(user_images_b64), lop=grade
  )
  if not ok_in:
    return {
        "status": "out_of_scope",
        "reply": block_msg,
        "metadata": {
            "out_of_scope": True,
            "similarity": 0.0,
            "similarity_pct": 0,
            "follow_up_questions": [],
        },
        "images": [],
        "follow_up_questions": [],
    }

  if user_query and not user_images_b64:
    social_type = classify_social_greeting(user_query)
    if social_type:
      who = _clean_student_display_name((student_profile or {}).get("name", "")) or "bạn"
      if social_type == "thanks":
        greet_reply = (
            f"Không có gì đâu {who}! Nếu muốn hỏi thêm kiến thức bài nào hay"
            " luyện trắc nghiệm Vật lý, bạn cứ nhắn tôi nhé."
        )
      elif social_type == "goodbye":
        greet_reply = f"Tạm biệt {who}! Chúc bạn học tốt môn Vật lý nhé."
      else:
        greet_reply = (
            f"Chào {who}! Tôi là PhiTutor — trợ lý học tập Vật lý Cánh Diều"
            " (Lớp 6–12). Bạn muốn hỏi kiến thức bài nào hay luyện trắc nghiệm hôm nay?"
        )
      return {
          "status": "success",
          "intent": "greeting",
          "reply": greet_reply,
          "metadata": {
              "intent": "greeting",
              "out_of_scope": False,
              "is_greeting": True,
              "similarity": 1.0,
              "similarity_pct": 100,
              "follow_up_questions": [],
          },
          "images": [],
          "follow_up_questions": [],
      }

  if user_query and not user_images_b64:
    quiz_intent = detect_interactive_quiz_intent(
        user_query,
        default_grade=grade,
        default_chuong=chuong,
        default_bai=bai,
    )
    if quiz_intent is not None:
      import quiz_service

      q_res = quiz_service.generate_quiz(
          lop=quiz_intent["lop"],
          chuong=quiz_intent["chuong"],
          bai=quiz_intent["bai"],
          muc_do=quiz_intent["muc_do"],
          dang_cau_hoi="trac_nghiem",
          so_cau=quiz_intent["so_cau"],
      )
      if q_res.get("status") == "ok" and q_res.get("questions"):
        qs = q_res["questions"]
        title_parts = [f"Bài luyện trắc nghiệm ({len(qs)} câu)"]
        if quiz_intent["lop"]:
          title_parts.append(f"Lớp {quiz_intent['lop']}")
        if quiz_intent["chuong"]:
          title_parts.append(quiz_intent["chuong"])
        if quiz_intent["bai"]:
          title_parts.append(quiz_intent["bai"])
        return {
            "status": "success",
            "intent": "interactive_quiz",
            "reply": (
                f"Tôi đã chuẩn bị **{len(qs)} câu hỏi trắc nghiệm thật** từ ngân hàng SGK"
                + (f" (Lớp {quiz_intent['lop']}" if quiz_intent["lop"] else "")
                + (f", {quiz_intent['chuong']}" if quiz_intent["chuong"] else "")
                + (")" if quiz_intent["lop"] else "")
                + ". Bạn hãy chọn đáp án A, B, C, D trực tiếp bên dưới rồi bấm **Nộp bài & Xem điểm** để chấm và xem lời giải chi tiết nhé."
            ),
            "quiz_payload": {
                "title": " · ".join(title_parts),
                "filters": quiz_intent,
                "total_available": q_res.get("total_available", len(qs)),
                "questions": qs,
            },
            "metadata": {
                "intent": "interactive_quiz",
                "out_of_scope": False,
                "is_greeting": False,
                "similarity": 1.0,
                "similarity_pct": 100,
                "follow_up_questions": [],
            },
            "images": [],
            "follow_up_questions": [],
        }
      return {
          "status": "success",
          "intent": "interactive_quiz_empty",
          "reply": q_res.get(
              "message",
              "Kho câu hỏi thật hiện chưa có câu trắc nghiệm khớp bộ lọc bạn yêu cầu.",
          ),
          "metadata": {
              "intent": "interactive_quiz_empty",
              "out_of_scope": False,
              "is_greeting": False,
              "similarity": 1.0,
              "similarity_pct": 100,
              "follow_up_questions": [],
          },
          "images": [],
          "follow_up_questions": [],
      }

  user_pil_images = []
  sgk_pil_items = []
  images_for_web = []

  meta_info = {}
  reference_section = (
      "Áp dụng kiến thức chuẩn SGK Vật lý Cánh Diều lớp 6–12 và dữ kiện trong ảnh (nếu có)."
  )

  runtime = _get_runtime_rag_params()
  threshold = runtime["threshold"]
  threshold_pct = int(round(threshold * 100))
  top_k = runtime["top_k"]
  gen_temp = runtime["temperature"]

  retrieval = None
  if user_query:
    retrieval = retrieve_context(
        query=user_query,
        lop=grade,
        chuong=chuong,
        bai=bai,
        n_results=top_k,
        api_key=effective_api_key,
        offline_only=offline_only,
    )
    candidates = retrieval["candidates"]
    best_sim = retrieval["best_similarity"]
    best_pct = retrieval.get("similarity_pct", compute_similarity_pct(best_sim))
    out_of_scope = retrieval["out_of_scope"] or (best_pct < threshold_pct)

    if (
        out_of_scope
        and not user_images_b64
        and not _is_greeting_only(user_query)
    ):
      return {
          "status": "out_of_scope",
          "reply": OUT_OF_SCOPE_MESSAGE,
          "metadata": {
              "similarity": best_sim,
              "similarity_pct": best_pct,
              "out_of_scope": True,
              "engine_mode": retrieval["engine_mode"],
              "offline_mode": bool(offline_only or retrieval.get("offline_fallback")),
              "follow_up_questions": [],
          },
          "images": [],
          "follow_up_questions": [],
      }

  for b64_str in user_images_b64:
    try:
      user_pil_images.append(_base64_to_pil(b64_str))
    except Exception:
      pass

  # When student uploads an image with empty or non-keyword query (e.g. "giải bài này"),
  # preserve or fall back to grade-grounded SGK retrieval so citations and confidence are never 0%.
  if user_pil_images and (
      retrieval is None
      or not (retrieval.get("candidates") or [])
      or retrieval.get("out_of_scope")
  ):
    _, grade_inferred = extract_requested_page_and_grade(user_query, grade)
    fb_query = user_query if (user_query and _is_physics_or_greeting(user_query)) else (
        f"kiến thức trọng tâm vật lý lớp {grade_inferred}" if grade_inferred else "kiến thức trọng tâm vật lý"
    )
    fb_ret = retrieve_context(
        query=fb_query,
        lop=grade_inferred or grade,
        chuong=chuong,
        bai=bai,
        n_results=top_k,
        api_key=effective_api_key,
        offline_only=True,
    )
    if fb_ret.get("candidates") and not fb_ret.get("out_of_scope"):
      retrieval = fb_ret
    elif not user_query:
      user_query_effective = fb_query
      _ = user_query_effective

  if retrieval is not None:
    candidates = retrieval["candidates"]
    best_sim = retrieval["best_similarity"]
    best_pct = retrieval.get("similarity_pct", compute_similarity_pct(best_sim))
    out_of_scope = (
        False
        if user_pil_images
        else (retrieval["out_of_scope"] or (best_pct < threshold_pct))
    )
    if user_pil_images and best_pct < threshold_pct:
      best_sim = max(float(best_sim or 0.0), 0.68)
      best_pct = max(int(best_pct or 0), 68)

    def _build_candidates_preview(c_list: list[dict]) -> list[dict]:
      out = []
      for c_item in (c_list or [])[:3]:
        cm = c_item.get("metadata") or {}
        out.append({
            "id": c_item.get("id", ""),
            "similarity": c_item.get("similarity", 0),
            "similarity_pct": c_item.get("similarity_pct", compute_similarity_pct(c_item.get("similarity", 0))),
            "metadata": {
                "lop": cm.get("lop", ""),
                "chuong": cm.get("chuong", "") or cm.get("chu_de", ""),
                "bai": cm.get("bai", ""),
                "trang": cm.get("trang", ""),
                "pdf_page": cm.get("pdf_page"),
                "page_offset": cm.get("page_offset", 0),
                "nguon": cm.get("nguon", ""),
                "cau_hoi": cm.get("cau_hoi", ""),
                "tri_thuc": str(cm.get("tri_thuc", "") or "")[:180],
                "related_images": cm.get("related_images") or [],
            },
        })
      return out

    if candidates and not out_of_scope:
      best = candidates[0]
      best_match = best["metadata"]
      lop_val = str(best_match.get("lop", "")).strip() or "-"
      req_page = retrieval.get("requested_page") or ""
      trang_val = req_page or _extract_trang(best_match, fallback_text=str(best.get("document", "")))
      if not trang_val:
        for alt_c in candidates[1:]:
          alt_m = alt_c.get("metadata") or {}
          if str(alt_m.get("lop", "")).strip() == lop_val:
            alt_t = _extract_trang(alt_m, fallback_text=str(alt_c.get("document", "")))
            if alt_t:
              trang_val = alt_t
              break
      pdf_info = resolve_textbook_pdf(lop_val, trang_val)
      raw_nguon = str(best_match.get("nguon", "")).strip()
      if raw_nguon and trang_val and not re.search(r"\b(?:trang|tr\.?)\s*\d+", raw_nguon, re.IGNORECASE):
        raw_nguon = f"{raw_nguon} — Trang {trang_val}"
      meta_info = {
          "stt": best_match.get("stt", "-"),
          "mon": best_match.get("mon") or ("Khoa học tự nhiên (Vật lý)" if lop_val in ("6", "7", "8", "9") else "Vật lý"),
          "bo_sach": best_match.get("bo_sach") or "Cánh Diều",
          "lop": lop_val,
          "chuong": best_match.get("chuong", "") or best_match.get("chu_de", ""),
          "bai": best_match.get("bai", ""),
          "trang": int(trang_val) if trang_val.isdigit() else "",
          "pdf_page": pdf_info.get("pdf_page"),
          "page_offset": pdf_info.get("page_offset", 0),
          "textbook_filename": pdf_info.get("filename", ""),
          "chu_de": best_match.get("chu_de", "-"),
          "nguon": raw_nguon or (
              f"SGK {'Khoa học tự nhiên' if lop_val in ('6', '7', '8', '9') else 'Vật lý'} lớp {lop_val} Cánh Diều"
              + (f" — Trang {trang_val}" if trang_val else "")
          ),
          "pdf_url": pdf_info.get("url", ""),
          "textbook_expected": (pdf_info.get("expected_names") or [""])[0],
          "distance": best["distance"],
          "similarity": best_sim,
          "similarity_pct": best_pct,
          "out_of_scope": False,
          "engine_mode": retrieval["engine_mode"],
          "offline_mode": bool(offline_only or retrieval.get("offline_fallback")),
          "candidates_preview": _build_candidates_preview(candidates),
      }

      if not user_images_b64 and best_pct >= threshold_pct:
        seen_images = set()
        rec_stt = str(best_match.get("stt") or best.get("id") or "")
        rel_imgs = [
            im for im in (best_match.get("related_images") or [])
            if isinstance(im, dict) and im.get("src")
            and not _is_mismatched_crop_image(str(im.get("src", "")), rec_stt)
        ]
        # Only attach images explicitly linked via related_images on the selected top record (or its own primary image field if legacy lacks related_images)
        candidate_imgs = list(rel_imgs)
        if not candidate_imgs:
          raw_own = str(best_match.get("anh_full_path", "") or best_match.get("anh_drive", "")).strip()
          if raw_own and not _is_mismatched_crop_image(raw_own, rec_stt):
            candidate_imgs.append({"src": raw_own, "caption": f"Minh họa SGK Lớp {lop_val}"})
        has_main_fig = any(
            "_crop_" not in os.path.basename(str(im.get("src", ""))).lower()
            for im in candidate_imgs
        )
        if has_main_fig:
          candidate_imgs = [
              im for im in candidate_imgs
              if "_crop_" not in os.path.basename(str(im.get("src", ""))).lower()
          ]

        for im in candidate_imgs:
          epath = _resolve_image_path(str(im.get("src", "")))
          if not epath or _is_mismatched_crop_image(epath, rec_stt):
            continue
          base_key = os.path.basename(epath).lower()
          if base_key in seen_images:
            continue
          try:
            e_img = Image.open(epath)
            seen_images.add(base_key)
            esrc = f"images/{os.path.basename(epath)}"
            sgk_pil_items.append((f"Trang {trang_val or '?'}", e_img))
            images_for_web.append({
                "src": esrc,
                "data_url": _image_to_base64(e_img),
                "caption": im.get("caption") or f"Minh họa SGK Lớp {lop_val}: {os.path.basename(epath)}",
            })
          except Exception:
            pass

      direct_page_note = ""
      if req_page and lop_val and not user_images_b64:
        p_txt, p_pil, _ = _extract_pdf_page_content(lop_val, int(req_page))
        if p_txt:
          direct_page_note = f"\n\n[Nội dung trích xuất trực tiếp từ Trang {req_page} SGK Lớp {lop_val}]:\n{p_txt[:2200]}"
        if p_pil is not None:
          sgk_pil_items.append((f"Trang {req_page} (bản in PDF)", p_pil))
          direct_page_note += f"\n(Đã đính kèm ảnh tham khảo Trang {req_page} bản in từ file PDF SGK, KHÔNG phải ảnh học sinh gửi.)"

      ref_blocks = []
      for i, item in enumerate(candidates[:3], start=1):
        m = item["metadata"]
        ref_blocks.append(f"""Mục #{i} (Lớp {m.get('lop', '')} - Trang {m.get('trang', '?')} - {m.get('chu_de', '')} | Độ khớp: {compute_similarity_pct(item['similarity'])}%):
- Câu hỏi tham khảo: {m.get('cau_hoi', '')}
- Đáp án chuẩn: {m.get('dap_an_dung', '')}
- Giải thích: {m.get('giai_thich', '')}
- Tri thức SGK: {m.get('tri_thuc', '')}""")
      reference_section = "\n\n".join(ref_blocks) + direct_page_note
    else:
      _, grade_fb = extract_requested_page_and_grade(user_query, grade)
      fb_pdf = resolve_textbook_pdf(grade_fb, "") if grade_fb else {}
      meta_info = {
          "mon": ("Khoa học tự nhiên (Vật lý)" if grade_fb in ("6", "7", "8", "9") else "Vật lý") if grade_fb else "",
          "bo_sach": "Cánh Diều",
          "lop": grade_fb or "",
          "pdf_url": fb_pdf.get("url", ""),
          "textbook_filename": fb_pdf.get("filename", ""),
          "nguon": f"SGK Cánh Diều Lớp {grade_fb} (Đối chiếu từ ảnh tải lên)" if grade_fb else "SGK Vật lý Cánh Diều (Đối chiếu từ ảnh tải lên)",
          "similarity": best_sim,
          "similarity_pct": best_pct,
          "out_of_scope": out_of_scope,
          "engine_mode": retrieval["engine_mode"],
          "offline_mode": bool(offline_only or retrieval.get("offline_fallback")),
      }
  elif user_pil_images:
    _, grade_fb = extract_requested_page_and_grade(user_query, grade)
    fb_pdf = resolve_textbook_pdf(grade_fb, "") if grade_fb else {}
    meta_info = {
        "mon": ("Khoa học tự nhiên (Vật lý)" if grade_fb in ("6", "7", "8", "9") else "Vật lý") if grade_fb else "Vật lý",
        "bo_sach": "Cánh Diều",
        "lop": grade_fb or "",
        "pdf_url": fb_pdf.get("url", ""),
        "textbook_filename": fb_pdf.get("filename", ""),
        "nguon": f"SGK Cánh Diều Lớp {grade_fb} (Đối chiếu từ ảnh tải lên)" if grade_fb else "SGK Vật lý Cánh Diều (Đối chiếu từ ảnh tải lên)",
        "similarity": 0.68,
        "similarity_pct": 68,
        "out_of_scope": False,
        "engine_mode": "multimodal-sgk-grounded",
        "offline_mode": bool(offline_only),
    }

  # Explicit offline mode or embedding already hit network loss -> immediate Offline SGK response
  if user_query and (
      offline_only
      or not effective_api_key
      or (retrieval is not None and retrieval.get("offline_fallback"))
  ):
    reason_note = (
        "Chưa có kết nối Internet tới Gemini AI."
        if (offline_only or (retrieval and retrieval.get("offline_fallback")))
        else "Chưa cấu hình Gemini API Key."
    )
    meta_info["offline_mode"] = True
    meta_info["offline_reason"] = reason_note
    off_followups = (
        []
        if meta_info.get("out_of_scope") or _is_greeting_only(user_query)
        else _build_grounded_follow_ups(retrieval, grade=grade, user_query=user_query)
    )
    meta_info["follow_up_questions"] = off_followups
    return {
        "status": "success",
        "reply": _build_offline_sgk_reply(
            user_query,
            (retrieval or {}).get("candidates", []),
            reason_note=reason_note,
        ),
        "metadata": meta_info,
        "images": images_for_web,
        "follow_up_questions": off_followups,
    }

  if not effective_api_key:
    return {
        "status": "error",
        "reply": (
            "⚠️ Chưa có Gemini API Key. Bạn hãy kiểm tra file `.env` hoặc bấm nút"
            " **⚙️ Cài đặt** ở góc dưới bên trái thanh điều hướng để dùng chế độ Online AI (hoặc đặt câu hỏi văn bản để tra cứu SGK Offline)."
        ),
        "metadata": meta_info,
        "images": images_for_web,
    }

  profile_text = _build_profile_prompt(student_profile)

  history_text = ""
  if history:
    recent = history[-4:]
    lines = []
    for msg in recent:
      role_label = "Người học" if msg.get("role") == "user" else "Tôi"
      lines.append(f"{role_label}: {msg.get('text', '')[:1000]}")
    history_text = "\n[LỊCH SỬ TRÒ CHUYỆN GẦN ĐÂY]:\n" + "\n".join(lines) + "\n"

  _, inferred_grade_for_prompt = extract_requested_page_and_grade(user_query, grade)
  effective_grade_scope = str(meta_info.get("lop") or inferred_grade_for_prompt or "").strip()

  mode_norm = str(mode or "explain").strip().lower()
  mode_instruction = ""
  if mode_norm == "feynman":
    if effective_grade_scope == "8":
      feynman_ex = (
          "ví dụ: vì sao mũi đinh nhọn dễ đóng vào gỗ hơn đầu tù, vì sao tàu thép nặng hàng nghìn tấn vẫn nổi,"
          " hoặc vì sao máy điều hòa lại đặt gần trần nhà"
      )
    elif effective_grade_scope in ("6", "7"):
      feynman_ex = (
          "ví dụ: vì sao đế giày có rãnh khía giúp chống trơn, hoặc vì sao áp tai vào đường ray lại nghe tiếng tàu nhanh hơn qua không khí"
      )
    else:
      feynman_ex = (
          "ví dụ: vật trượt trên băng không ma sát sau khi thôi đẩy, hoặc lực không đổi làm vận tốc thay đổi theo thời gian"
      )
    mode_instruction = (
        "\n[CHẾ ĐỘ ĐẢO VAI (FEYNMAN)]: Bạn đang đóng vai một người bạn học tò mò đang nghe"
        " người dùng giảng lại bài. BẮT BUỘC mở đầu bằng 1–2 câu hỏi phản biện nhẹ nhàng"
        f" dựa trên một tình huống Vật lý cụ thể ({feynman_ex}) để người học tự nhận ra điểm mâu thuẫn."
        " Tuyệt đối KHÔNG giảng thẳng đáp án chuẩn hay lập bảng tổng kết ngay ở lượt đầu này.\n"
    )
  elif mode_norm == "diagnostic":
    mode_instruction = (
        "\n[CHẾ ĐỘ CHẤM LỖI 3 BƯỚC]: Nhận xét ngắn gọn phần làm đúng trước, sau đó chỉ ra"
        " bước đầu tiên có lỗi (công thức, đơn vị SI hoặc dấu) và gợi ý tự sửa theo từng nấc.\n"
    )

  if _is_copy_cheating_request(user_query):
    mode_instruction += (
        "\n[CHẾ ĐỘ GỢI MỞ CHỐNG CHÉP BÀI]: Học sinh đang yêu cầu giải sẵn để chép hoặc đòi đáp án cuối."
        " TUYỆT ĐỐI KHÔNG in đáp số cuối cùng hay lời giải trọn vẹn. Chỉ gợi mở từng bước: nhắc lại"
        " công thức gốc, hướng dẫn đổi đơn vị và đặt 1–2 câu hỏi dẫn dắt để học sinh tự tính.\n"
    )

  if effective_grade_scope == "6":
    mode_instruction += (
        "\n[RÀNG BUỘC KIẾN THỨC LỚP 6 — KHTN 6 CÁNH DIỀU]: Chỉ sử dụng công thức trọng lượng"
        " $P = 10 \\cdot m$ (với $m$ tính bằng kg, $P$ tính bằng N). TUYỆT ĐỐI KHÔNG dùng"
        " $g = 9{,}8\\text{ m/s}^2$, $P = m \\cdot g$, hay kiến thức vượt cấp Lớp 8–12.\n"
    )
  elif effective_grade_scope == "8":
    mode_instruction += (
        "\n[RÀNG BUỘC KIẾN THỨC LỚP 8 — KHTN 8 CÁNH DIỀU]: Chỉ dùng kiến thức và công thức"
        " trong chương trình KHTN 8 ($D = m/V$, $d = 10D$, $p = F/S$, $p = d \\cdot h$, $F_A = d \\cdot V$,"
        " $M = F \\cdot d$, đòn bẩy, nhiễm điện do cọ xát, mạch điện cơ bản, ampe kế/vôn kế, nội năng,"
        " dẫn nhiệt/đối lưu/bức xạ nhiệt, nở vì nhiệt). TUYỆT ĐỐI KHÔNG dùng công thức vượt cấp Lớp 9–12"
        " như định luật Ôm $I = U/R$, công suất điện $P = UI$, nhiệt lượng $Q = mc\\Delta t$,"
        " công cơ học $A = Fs$, hay phương trình khí lí tưởng $pV = nRT$.\n"
    )

  if user_pil_images:
    upload_state_note = (
        f"[TRẠNG THÁI ẢNH]: Học sinh CÓ tải lên {len(user_pil_images)} ảnh bài tập ở mục [ẢNH DO HỌC SINH TẢI LÊN]."
        " Hãy đọc kỹ dữ kiện trong ảnh đó và giải thích chi tiết."
    )
  else:
    upload_state_note = (
        "[TRẠNG THÁI ẢNH]: Học sinh KHÔNG gửi bất kỳ ảnh nào."
        " Mọi hình ảnh kèm theo dưới đây (nếu có) chỉ là ảnh minh họa từ SGK để tham khảo."
        " TUYỆT ĐỐI CẤM nói 'hình ảnh bạn gửi', 'ảnh bạn đính kèm' hay 'bài làm trên ảnh của bạn'."
    )

  user_prompt = f"""{profile_text}{mode_instruction}{upload_state_note}
Tư liệu SGK Cánh Diều tham khảo (chỉ dùng đối chiếu kiến thức, không nhắc lại mục này trong câu trả lời):
{reference_section}
{history_text}
Câu hỏi của người học (Phạm vi: {grade}):
{user_query if user_query else 'Hãy phân tích và giải chi tiết nội dung trong hình ảnh vừa gửi.'}

[HƯỚNG DẪN TẠO 3 GỢI Ý TIẾP THEO CUỐI BÀI]:
Sau khi trả lời xong, xuống dòng thêm đúng khối sau gồm đúng 3 câu hỏi gợi ý sát với nội dung/bài học SGK Vật lý vừa trả lời (hỏi về công thức, điều kiện áp dụng, hoặc bài tập vận dụng):
[GOI_Y_TIEP_THEO]
- Câu hỏi gợi ý 1 (gắn tên kiến thức/bài học SGK vừa trả lời)
- Câu hỏi gợi ý 2 (gắn tên kiến thức/bài học SGK vừa trả lời)
- Câu hỏi gợi ý 3 (gắn tên kiến thức/bài học SGK vừa trả lời)
[/GOI_Y_TIEP_THEO]
Tuyệt đối KHÔNG dùng cụm từ mô tả ảnh (như "Quan sát bức chân dung...", "Dựa vào hình ảnh...") trong 3 câu hỏi gợi ý.
"""

  gemini_contents: list = [user_prompt]
  if user_pil_images:
    gemini_contents.append("\n[ẢNH DO HỌC SINH TẢI LÊN]:")
    gemini_contents.extend(user_pil_images)
  elif sgk_pil_items:
    for sgk_t_lbl, sgk_img in sgk_pil_items[:2]:
      gemini_contents.append(f"\n[Ảnh minh họa từ SGK {sgk_t_lbl}, KHÔNG phải ảnh học sinh gửi]:")
      gemini_contents.append(sgk_img)

  try:
    raw_bot_reply = _generate_with_retry(
        client=None,
        contents=gemini_contents,
        system_instruction=SYSTEM_INSTRUCTION,
        temperature=gen_temp,
        api_keys=api_keys,
    )
    bot_reply, follow_ups = _extract_follow_ups_from_reply(
        raw_bot_reply, retrieval=retrieval, grade=grade, user_query=user_query
    )
    bot_reply = check_output_guardrail(bot_reply, has_user_images=bool(user_pil_images))
  except Exception as e:
    print(f"[ask_physics_bot] Fallback SGK do lỗi AI/Quota: {e}", flush=True)
    is_net = _is_network_error(e)
    cands = (retrieval or {}).get("candidates", [])
    eff_ret = retrieval

    if user_query and (not cands or (retrieval and retrieval.get("best_similarity", 0) < threshold)):
      offline_ret = retrieve_context(
          query=user_query,
          lop=grade,
          chuong=chuong,
          bai=bai,
          n_results=top_k,
          api_key="",
          offline_only=True,
      )
      eff_ret = offline_ret
      cands = offline_ret.get("candidates", [])
      if cands and not offline_ret.get("out_of_scope"):
        best = cands[0]
        bm = best.get("metadata") or {}
        lop_val = str(bm.get("lop", "")).strip() or "-"
        req_page = offline_ret.get("requested_page") or ""
        trang_val = req_page or _extract_trang(bm, fallback_text=str(best.get("document", "")))
        pdf_info = resolve_textbook_pdf(lop_val, trang_val)
        meta_info.update({
            "stt": bm.get("stt", "-"),
            "mon": bm.get("mon") or ("Khoa học tự nhiên (Vật lý)" if lop_val in ("6", "7", "8", "9") else "Vật lý"),
            "bo_sach": bm.get("bo_sach") or "Cánh Diều",
            "lop": lop_val,
            "chuong": bm.get("chuong", "") or bm.get("chu_de", ""),
            "bai": bm.get("bai", ""),
            "trang": int(trang_val) if trang_val.isdigit() else "",
            "pdf_page": pdf_info.get("pdf_page"),
            "page_offset": pdf_info.get("page_offset", 0),
            "textbook_filename": pdf_info.get("filename", ""),
            "chu_de": bm.get("chu_de", "-"),
            "nguon": bm.get("nguon", "") or f"SGK Vật lý lớp {lop_val} CD",
            "pdf_url": pdf_info.get("url", ""),
            "similarity": offline_ret["best_similarity"],
            "similarity_pct": offline_ret.get("similarity_pct", compute_similarity_pct(offline_ret["best_similarity"])),
            "out_of_scope": False,
            "engine_mode": offline_ret["engine_mode"],
        })
        if not images_for_web and not user_images_b64:
          seen_fb = set()
          rec_stt_fb = str(bm.get("stt") or best.get("id") or "")
          for im in (bm.get("related_images") or []):
            if not isinstance(im, dict) or not im.get("src"):
              continue
            if _is_mismatched_crop_image(str(im.get("src", "")), rec_stt_fb):
              continue
            epath = _resolve_image_path(str(im.get("src", "")))
            if not epath or _is_mismatched_crop_image(epath, rec_stt_fb):
              continue
            bkey = os.path.basename(epath).lower()
            if bkey in seen_fb:
              continue
            seen_fb.add(bkey)
            images_for_web.append({
                "src": f"images/{os.path.basename(epath)}",
                "caption": im.get("caption") or f"Minh họa SGK Lớp {lop_val}",
            })

    if meta_info.get("out_of_scope"):
      return {
          "status": "out_of_scope",
          "reply": OUT_OF_SCOPE_MESSAGE,
          "metadata": {**meta_info, "follow_up_questions": []},
          "images": [],
          "follow_up_questions": [],
      }

    if user_images_b64 and not user_query:
      return {
          "status": "success",
          "reply": (
              "Hệ thống AI phân tích hình ảnh đang tạm quá tải lượt hỏi trong ngày. "
              "Bạn hãy mô tả thêm nội dung câu hỏi bằng chữ hoặc chọn Khối lớp (6–12) "
              "để tôi tra cứu kiến thức chuẩn từ SGK Cánh Diều nhé!"
          ),
          "metadata": {**meta_info, "offline_mode": True, "follow_up_questions": []},
          "images": images_for_web,
          "follow_up_questions": [],
      }

    fallback_reason = (
        "Mất kết nối hoặc quá thời gian chờ Gemini API."
        if is_net
        else "Hệ thống AI giải thích tự động đang tạm quá tải lượt hỏi trong ngày; đã tra cứu trực tiếp SGK Cánh Diều."
    )
    custom_hdr = (
        ""
        if is_net
        else "> ⚠️ **Hệ thống AI giải thích tự động đang tạm quá tải lượt hỏi trong ngày, nhưng tôi đã tra cứu trực tiếp nội dung chuẩn từ SGK Cánh Diều liên quan đến câu hỏi của bạn:**"
    )
    meta_info["offline_mode"] = True
    meta_info["offline_reason"] = fallback_reason
    off_fu = _build_grounded_follow_ups(eff_ret, grade=grade, user_query=user_query) if cands else []
    meta_info["follow_up_questions"] = off_fu
    return {
        "status": "success",
        "reply": _build_offline_sgk_reply(
            user_query,
            cands,
            reason_note=fallback_reason,
            custom_header=custom_hdr,
        ),
        "metadata": meta_info,
        "images": images_for_web,
        "follow_up_questions": off_fu,
    }

  meta_info.setdefault("offline_mode", False)
  meta_info["follow_up_questions"] = follow_ups
  return {
      "status": "success",
      "reply": bot_reply,
      "metadata": meta_info,
      "images": images_for_web,
      "follow_up_questions": follow_ups,
  }
