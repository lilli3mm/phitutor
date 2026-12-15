"""Minimal stdlib .xlsx reader (no openpyxl dependency). Returns {sheet_name: [row_list]}."""
import re
import zipfile
import xml.etree.ElementTree as ET

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
REL_NS = "{http://schemas.openxmlformats.org/package/2006/relationships}"


def _col_index(ref: str) -> int:
  letters = re.match(r"[A-Z]+", ref).group(0)
  idx = 0
  for ch in letters:
    idx = idx * 26 + (ord(ch) - 64)
  return idx - 1


def read_xlsx(path: str) -> dict:
  out = {}
  with zipfile.ZipFile(path) as z:
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
      root = ET.fromstring(z.read("xl/sharedStrings.xml"))
      for si in root.findall("m:si", NS):
        shared.append("".join(t.text or "" for t in si.iter(f"{{{NS['m']}}}t")))
    rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    rel_map = {r.get("Id"): r.get("Target") for r in rels.iter(f"{REL_NS}Relationship")}
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    for sh in wb.find("m:sheets", NS):
      target = rel_map[sh.get(f"{{{NS['r']}}}id")].lstrip("/")
      if not target.startswith("xl/"):
        target = "xl/" + target
      root = ET.fromstring(z.read(target))
      rows = []
      for row in root.iter(f"{{{NS['m']}}}row"):
        vals = {}
        for c in row.findall("m:c", NS):
          t = c.get("t")
          if t == "inlineStr":
            v = "".join(x.text or "" for x in c.iter(f"{{{NS['m']}}}t"))
          else:
            ve = c.find("m:v", NS)
            if ve is None:
              continue
            v = ve.text or ""
            if t == "s":
              v = shared[int(v)]
          vals[_col_index(c.get("r"))] = v
        if vals:
          width = max(vals) + 1
          rows.append([vals.get(i, "") for i in range(width)])
        else:
          rows.append([])
      out[sh.get("name")] = rows
  return out
