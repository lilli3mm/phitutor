import json, os, time
import chromadb
from dotenv import load_dotenv
from google import genai
from google.genai import types

# 1. Nạp API key mới từ file .env
load_dotenv(override=True)
api_key = os.getenv("GEMINI_API_KEY")
if not api_key:
    raise SystemExit("LỖI: Không tìm thấy GEMINI_API_KEY trong file .env!")

# 2. Kết nối Gemini API và ChromaDB trên máy
client_ai = genai.Client(api_key=api_key)
chroma_client = chromadb.PersistentClient(path="chroma_db")
col = chroma_client.get_or_create_collection(name="vat_ly_canh_dieu_gemini")

# 3. Đọc dữ liệu sạch từ mmkg_dataset.json
with open("mmkg_dataset.json", "r", encoding="utf-8") as f:
    raw = json.load(f)

nodes = raw.get("nodes", raw) if isinstance(raw, dict) else raw

# 4. Bỏ qua các ID đã có sẵn để chạy nối tiếp
existing_ids = set(col.get(include=[])["ids"])
todo = [item for item in nodes if str(item.get("id")) not in existing_ids]

print(f"Tổng nodes: {len(nodes)} | Đã có: {len(existing_ids)} | Cần nhúng tiếp: {len(todo)}")
if not todo:
    raise SystemExit("HOÀN TẤT: Kho vat_ly_canh_dieu_gemini đã đủ 100% vector!")

# 5. Chạy theo từng lô nhỏ (25 mục/lần) để tránh lỗi 429 RPM
BATCH = 25
done_now = 0

for i in range(0, len(todo), BATCH):
    chunk = todo[i : i + BATCH]
    ids = [str(x["id"]) for x in chunk]
    docs = [str(x.get("insertText") or x.get("text") or "") for x in chunk]
    metas = [
        {
            "lop": str(x.get("lop") or x.get("grade") or ""),
            "chuong": str(x.get("chuong") or x.get("chapter") or ""),
            "bai": str(x.get("bai") or x.get("lesson") or ""),
        }
        for x in chunk
    ]

    for retry in range(1, 7):
        try:
            res = client_ai.models.embed_content(
                model="gemini-embedding-001",
                contents=docs,
                config=types.EmbedContentConfig(output_dimensionality=768),
            )
            embs = [e.values for e in res.embeddings]
            col.upsert(ids=ids, documents=docs, metadatas=metas, embeddings=embs)
            done_now += len(chunk)
            print(f"[{len(existing_ids) + done_now}/{len(nodes)}] OK")
            time.sleep(2.5)  # Nghỉ nhẹ giữa các lô
            break
        except Exception as e:
            msg = str(e)
            wait = 20 * retry
            print(f"[RETRY {retry}/6] Lỗi: {msg[:120]} -> nghỉ {wait}s...")
            time.sleep(wait)
            if retry == 6:
                raise SystemExit(
                    f"Dừng tại [{len(existing_ids) + done_now}/{len(nodes)}] do chạm giới hạn API. "
                    "Các vector trước đó ĐÃ LƯU AN TOÀN. Đợi qua ngày hoặc đổi key rồi chạy lại script này."
                )

print(f"HOÀN TẤT TOÀN BỘ: {col.count()} / {len(nodes)} vectors trong vat_ly_canh_dieu_gemini!")