"""Tiny file-based project store.  data/projects/<id>/{project.json, stage1.json, stage2.json, amendments.json, uploads/, assets/, outputs/}"""
import json
import os
import re
import time
import uuid

DATA_DIR = os.environ.get("STDCHECK_DATA", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data"))


def _root():
    p = os.path.join(DATA_DIR, "projects")
    os.makedirs(p, exist_ok=True)
    return p


def project_dir(pid):
    if not re.fullmatch(r"[a-f0-9]{8}", pid):
        raise KeyError("bad project id")
    d = os.path.join(_root(), pid)
    if not os.path.isdir(d):
        raise KeyError("unknown project")
    return d


def create_project(name):
    pid = uuid.uuid4().hex[:8]
    d = os.path.join(_root(), pid)
    for sub in ("uploads", "assets", "outputs"):
        os.makedirs(os.path.join(d, sub))
    meta = {"id": pid, "name": name or "Untitled project", "created": time.strftime("%Y-%m-%d %H:%M")}
    save_json(pid, "project.json", meta)
    return meta


def list_projects():
    out = []
    for pid in sorted(os.listdir(_root())):
        try:
            out.append(load_json(pid, "project.json"))
        except Exception:
            pass
    return out


def load_json(pid, name, default=None):
    p = os.path.join(project_dir(pid), name)
    if not os.path.exists(p):
        return default
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def save_json(pid, name, data):
    d = os.path.join(_root(), pid)
    with open(os.path.join(d, name), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def sub_path(pid, sub, name=""):
    return os.path.join(project_dir(pid), sub, name) if name else os.path.join(project_dir(pid), sub)
