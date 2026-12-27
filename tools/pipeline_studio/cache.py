"""运行结果缓存与产物目录。"""
import hashlib
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_WORK_ROOT = ROOT / "work" / "pipeline"


def canonical(nodes):
    """只保留影响执行结果的内容：有序的 type + params。"""
    return {"version": 1, "nodes": [{"type": n["type"], "params": n["params"]} for n in nodes]}


def pipeline_hash(nodes):
    text = json.dumps(canonical(nodes), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def run_dir(run_id, work_root=None):
    return Path(work_root or DEFAULT_WORK_ROOT) / run_id


def load_result(run_id, work_root=None):
    """有完整可读的 result.json 才视为命中。"""
    path = run_dir(run_id, work_root) / "result.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and "status" in data else None


def save_result(run_id, result, work_root=None):
    d = run_dir(run_id, work_root)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "result.json.tmp"
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, d / "result.json")
