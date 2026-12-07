import difflib
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import threading
import time
import webbrowser
from urllib.parse import urlencode

import yaml
from flask import Flask, request, send_from_directory, jsonify, abort
from waitress import create_server

ROOT = Path(__file__).resolve().parent
KUBE = str(ROOT / "kubectl.exe") if (ROOT / "kubectl.exe").exists() else shutil.which("kubectl")
app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024
token = secrets.token_urlsafe(32)
configs = {"default": None}
pending = {}
groups = {
    "pods": "v1", "services": "v1", "configmaps": "v1", "events": "v1",
    "persistentvolumeclaims": "v1", "deployments": "apps/v1",
    "statefulsets": "apps/v1", "daemonsets": "apps/v1", "replicasets": "apps/v1",
    "jobs": "batch/v1", "cronjobs": "batch/v1", "ingresses": "networking.k8s.io/v1",
}

class StrictLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        result = super().construct_mapping(node, deep)
        if len(result) != len(node.value):
            raise ValueError("YAML 包含重复键")
        return result

def check_name(value):
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,251}[a-z0-9]|[a-z0-9]", value):
        raise ValueError("请检查资源名称或命名空间")
    return value

def run(args, data=None):
    result = subprocess.run([KUBE, *args], input=data, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=35,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise ValueError(result.stderr.decode("utf8", "replace")[:3000] or "请求失败")
    return result.stdout.decode("utf8", "replace")

def config_args(key):
    path = configs[key]
    return ["--kubeconfig=" + path] if path else []

def contexts(key):
    cfg = json.loads(run(config_args(key) + ["config", "view", "-o", "json"]))
    return dict(key=key, current=cfg.get("current-context"),
                contexts=[dict(name=c["name"], ns=c["context"].get("namespace") or "default")
                          for c in cfg.get("contexts") or []])

def dump(obj):
    return yaml.safe_dump(obj, allow_unicode=True, sort_keys=False, width=120)

def document(obj):
    obj.pop("status", None)
    obj["metadata"].pop("managedFields", None)
    return obj

def validate(base, text):
    obj = yaml.load(text, Loader=StrictLoader)
    if not isinstance(obj, dict) or not isinstance(obj.get("metadata"), dict):
        raise ValueError("YAML 必须包含资源和 metadata")
    for key in ("apiVersion", "kind"):
        if obj.get(key) != base.get(key):
            raise ValueError("不能改变资源类型")
    for key in ("name", "namespace", "uid", "resourceVersion"):
        if obj["metadata"].get(key) != base["metadata"].get(key):
            raise ValueError("资源已变化或标识被修改，请重新打开最新版本：" + key)
    if "status" in obj or "managedFields" in obj["metadata"]:
        raise ValueError("请移除服务端管理的 status 或 managedFields")
    return json.dumps(obj, allow_nan=False, ensure_ascii=False).encode()

@app.after_request
def headers(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response

@app.get("/")
def index():
    return send_from_directory(ROOT, "index.html")

@app.get("/<file>")
def asset(file):
    if file not in {"app.js", "units.js", "codemirror.js", "yaml.js", "codemirror.css", "style.css"}:
        abort(404)
    return send_from_directory(ROOT, file)

@app.post("/api")
def api():
    if request.host != host or request.headers.get("Origin") != "http://" + host or request.headers.get("X-Session") != token:
        abort(403)
    try:
        return jsonify(handle(request.get_json()))
    except (ValueError, KeyError, TypeError, yaml.YAMLError, OSError, subprocess.TimeoutExpired) as exc:
        return jsonify(error=str(exc)), 400

def handle(d):
    action = d["action"]
    if action == "exit":
        threading.Timer(0.5, lambda: os._exit(0)).start()
        return True
    if action == "pick":
        from tkinter import Tk, filedialog
        root = Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        try:
            path = filedialog.askopenfilename(parent=root, title="选择受信任的 kubeconfig")
        finally:
            root.destroy()
        if not path:
            return None
        key = secrets.token_hex(12)
        configs[key] = path
        return contexts(key)
    key = d.get("key", "default")
    if action == "contexts":
        return contexts(key)
    ctx = d["ctx"]
    if not ctx:
        raise ValueError("请选择集群上下文")
    args = config_args(key) + ["--context=" + ctx, "--request-timeout=25s"]
    def get(url):
        return json.loads(run(args + ["get", "--raw=" + url]))
    if action == "namespaces":
        return [x["metadata"]["name"] for x in get("/api/v1/namespaces")["items"]]
    ns = check_name(d["ns"])
    if action == "metrics":
        return get("/apis/metrics.k8s.io/v1beta1/namespaces/" + ns + "/pods")["items"]
    resource = d["resource"]
    version = groups[resource]
    prefix = "/api/v1" if version == "v1" else "/apis/" + version
    path = f"{prefix}/namespaces/{ns}/{resource}"
    if action == "list":
        items = get(path)["items"]
        return [dict(name=o["metadata"]["name"], created=o["metadata"].get("creationTimestamp"),
                     labels=o["metadata"].get("labels", {}), owners=o["metadata"].get("ownerReferences", []),
                     status=o.get("status"), replicas=o.get("spec", {}).get("replicas"),
                     selector=o.get("spec", {}).get("selector"), ip=o.get("spec", {}).get("clusterIP"),
                     message=o.get("message"), reason=o.get("reason")) for o in items]
    name = check_name(d["name"])
    path += "/" + name
    if action == "logs" and resource == "pods":
        query = urlencode(dict(container=check_name(d["container"]), tailLines=500, timestamps="true", limitBytes=524288))
        return run(args + ["get", "--raw=" + path + "/log?" + query])
    if action == "permission":
        group = version.split("/")[0] if "/" in version else ""
        review = {"apiVersion":"authorization.k8s.io/v1","kind":"SelfSubjectAccessReview",
                  "spec":{"resourceAttributes":dict(namespace=ns,group=group,resource=resource,verb="update",name=name)}}
        response = run(args + ["create", "--raw=/apis/authorization.k8s.io/v1/selfsubjectaccessreviews", "-f", "-"], json.dumps(review).encode())
        return json.loads(response)["status"]["allowed"]
    base = document(get(path))
    if action == "open":
        spec = base.get("spec", {})
        return dict(text=dump(base), containers=[c["name"] for k in ("containers","initContainers","ephemeralContainers") for c in spec.get(k,[])])
    if action not in ("preview", "save"):
        raise ValueError("操作无效")
    payload = validate(base, d["text"])
    fingerprint = hashlib.sha256(json.dumps([key, ctx, path]).encode() + payload).digest()
    if action == "preview":
        dry = run(args + ["replace", "--raw=" + path + "?dryRun=All&fieldValidation=Strict", "-f", "-"], payload)
        checked = document(json.loads(dry))
        diff = "".join(difflib.unified_diff(dump(base).splitlines(True), dump(checked).splitlines(True), "当前", "预检结果"))
        if not diff:
            raise ValueError("没有可提交的变更")
        ticket = secrets.token_urlsafe(18)
        pending[ticket] = (fingerprint, time.monotonic() + 180)
        return dict(diff=diff, ticket=ticket)
    expected, expiry = pending.pop(d["ticket"], (None, 0))
    if expected != fingerprint or time.monotonic() > expiry:
        raise ValueError("预检已过期，请重新预检")
    run(args + ["replace", "--raw=" + path + "?fieldValidation=Strict", "-f", "-"], payload)
    return True

if __name__ == "__main__":
    server = create_server(app, host="127.0.0.1", port=0, threads=8)
    host = "127.0.0.1:" + str(server.effective_port)
    url = "http://" + host + "/#" + token
    print("Rancher Lite  |  关闭此窗口即可退出。", flush=True)
    webbrowser.open(url)
    server.run()
