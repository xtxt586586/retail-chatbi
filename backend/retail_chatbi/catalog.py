import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CATALOG = json.loads((ROOT / "warehouse/catalog/catalog.json").read_text(encoding="utf-8"))
SCHEMA = {name: details["columns"] for name, details in CATALOG["tables"].items()}
