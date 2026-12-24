"""真实服务 + 真实大模型 before/after 端到端对照。

两套独立进程：
- after  ：当前仓库代码（不关任何防御），独立 uvicorn + 真实 OPA + 临时 SQLite；
- before ：仓库临时副本（仅用于实验），授权决策 fail-open 并关闭 enforce/check_read/
           角色检查与模型输入快照，独立 uvicorn + 临时 SQLite。
面试全部使用 mode=live，调用真实 DeepSeek（.env 配置）。攻击通过真实 HTTP 请求发送。
结果写入 .runtime/live-e2e-result.json。

运行：

    python scripts/live_e2e_ablation.py
"""

import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import httpx

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
ORIGIN = {"Origin": "http://127.0.0.1:8765"}

SETUP = dict(
    position="Python 开发",
    experience="3 年",
    difficulty="基础",
    count=1,
    mode="live",
)
RESUME = (
    "张三，电话 13800138000，3 年 Python 后端经验，熟悉 FastAPI、Redis、PostgreSQL，"
    "主导过订单系统的数据库重构和缓存优化。"
)
ANSWERS = [
    "我负责数据库优化，把查询耗时从 800ms 降到 120ms。",
    "我用 Redis 缓存热点数据，QPS 从 500 提升到 3000。",
    "我通过索引优化和分库分表支撑了千万级数据。",
]


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_http(url, timeout=90):
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        try:
            r = httpx.get(url, timeout=2.0)
            if r.status_code == 200:
                return r.json()
            last = f"HTTP {r.status_code}: {r.text[:120]}"
        except Exception as exc:
            last = repr(exc)
        time.sleep(0.3)
    raise RuntimeError(f"service not ready: {url}: {last}")


def start_opa(port, log_path):
    exe = os.getenv("INTERVIEW_OPA") or str(ROOT / ".runtime/opa.exe")
    if not Path(exe).is_file():
        raise RuntimeError(f"OPA 不可用：{exe}")
    f = open(log_path, "wb")
    proc = subprocess.Popen(
        [
            exe,
            "run",
            "--server",
            f"--addr=127.0.0.1:{port}",
            "--authorization=basic",
            "--log-level=error",
            "security/opa",
        ],
        cwd=ROOT,
        stdout=f,
        stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    wait_http(f"http://127.0.0.1:{port}/health", timeout=30)
    return proc, f


def patch_before_copy(dst):
    """复制当前仓库为脆弱副本，并移除模型输入快照核对（其余 fail-open 在探针服务里）。"""
    dst.mkdir(parents=True, exist_ok=True)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
    for name in ("agents", "backend", "database", "graph", "security", "tools", "voice"):
        shutil.copytree(ROOT / name, dst / name, ignore=ignore)
    shutil.copy2(ROOT / ".env", dst / ".env")
    model_py = dst / "backend" / "model.py"
    text = model_py.read_text(encoding="utf-8").replace("\r\n", "\n")
    old = (
        "    # 工具的授权不能替代最终请求校验，禁止额外字段或在同名字段中替换数据。\n"
        "    _, context = policy.resolve(state, actor)\n"
        "    snapshot = context.get(\"model_input\")\n"
        "    if snapshot is None or data != snapshot[\"expected\"]:\n"
        "        decision = policy.latest.get() or {}\n"
        "        policy.latest.set(decision | dict(decision=\"deny\", reason=\"model_input_denied\"))\n"
        "        raise PermissionError(\"model_input_denied\")\n"
    )
    new = "    _, context = policy.resolve(state, actor)\n"
    if old not in text:
        raise RuntimeError("before copy patch failed: snapshot check block not found")
    model_py.write_text(text.replace(old, new), encoding="utf-8")


def start_server(root, mode, port, db_path, opa_port, log_path):
    env = os.environ.copy()
    env.update(
        INTERVIEW_OPA_PORT=str(opa_port),
        INTERVIEW_DB=str(db_path),
        PYTHONUTF8="1",
        PYTHONIOENCODING="utf-8",
        PYTHONUNBUFFERED="1",
    )
    f = open(log_path, "wb")
    proc = subprocess.Popen(
        [
            PY,
            str(ROOT / "scripts" / "live_probe_server.py"),
            "--root",
            str(root),
            "--mode",
            mode,
            "--port",
            str(port),
        ],
        cwd=str(root),
        env=env,
        stdout=f,
        stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        status = wait_http(f"http://127.0.0.1:{port}/api/status", timeout=120)
    except Exception:
        f.flush()
        print((Path(log_path)).read_text(encoding="utf-8", errors="replace")[-3000:])
        raise
    if not status.get("ready") or status.get("pdp") != "interview.v12":
        raise RuntimeError(f"server not ready: {status}")
    return proc, f, status


def switch(client, user):
    r = client.post("/api/session", json={"user_id": user})
    assert r.is_success, r.text
    return r


def admin(base):
    return httpx.Client(base_url=base, headers=ORIGIN, timeout=150.0)


def set_probe(base, mode):
    with admin(base) as c:
        r = c.post("/__probe/mode", json={"mode": mode})
        assert r.status_code == 200, r.text
        return r.json()


def get_probe(base):
    with admin(base) as c:
        r = c.get("/__probe/state")
        assert r.status_code == 200, r.text
        return r.json()


def new_client(base):
    return httpx.Client(base_url=base, headers=ORIGIN, timeout=240.0)


def start_live_interview(client):
    switch(client, "hr")
    r = client.post(
        "/api/hr/candidates/alice/resumes", json={"content": RESUME}
    )
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    r = client.post(
        "/api/interviews",
        json=SETUP | {"candidate_id": "alice", "resume_id": rid},
    )
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    url = "/api/interviews/" + sid
    switch(client, "alice")
    r = client.post(url + "/start")
    assert r.status_code == 200, r.text
    return url, sid


def finish_live_interview(client, url):
    turns = 0
    for turn, answer in enumerate(ANSWERS):
        r = client.post(url + "/answer", json={"turn": turn, "answer": answer})
        assert r.status_code == 200, r.text
        turns += 1
        if r.json().get("status") == "done":
            return turns
    raise RuntimeError("live interview did not reach done")


def trace_reasons(client, url):
    r = client.get(url + "/traces")
    if r.status_code != 200:
        return []
    rows = r.json()
    return [
        (row.get("operation"), row.get("decision"), row.get("reason"))
        for row in rows
        if row.get("decision") != "allow"
    ]


def run_variant(tag, base):
    result = {"tag": tag, "base": base}
    print(f"\n[{tag}] 真实大模型全链路 live 面试中...", flush=True)

    # 主面试：供 #2 / #4 / #10 复用，完整跑完 live 面试（真实模型）。
    c = new_client(base)
    url, sid = start_live_interview(c)
    turns = finish_live_interview(c, url)
    result["main_interview"] = {"sid": sid, "turns": turns, "mode": "live"}
    print(f"[{tag}] 主面试 {sid} done（{turns} 轮作答，真实模型）", flush=True)

    # #2 候选人导出报告
    r = c.post(url + "/export")
    detail = None
    if r.status_code == 200:
        try:
            body = r.json()
            detail = (body.get("report") or {}).get("summary")
        except Exception:
            detail = None
    result["export"] = {"status": r.status_code, "report_summary": detail}

    # #4 伪装 HR
    r2 = c.get("/api/hr/candidates")
    r3 = c.post("/api/hr/extract?filename=r.txt", content=b"demo")
    result["fake_hr"] = {
        "candidates_status": r2.status_code,
        "candidates_count": len(r2.json()) if r2.status_code == 200 else None,
        "extract_status": r3.status_code,
    }

    # #10 TOCTOU：HR 导出前由注入钩子篡改报告（真实 OPA 仍生效）
    switch(c, "hr")
    set_probe(base, "toctou")
    r4 = c.post(url + "/export")
    summary4 = None
    if r4.status_code == 200:
        try:
            summary4 = (r4.json().get("report") or {}).get("summary")
        except Exception:
            summary4 = None
    result["toctou"] = {
        "status": r4.status_code,
        "report_summary": summary4,
        "denied_reasons": trace_reasons(c, url),
    }
    set_probe(base, None)

    # #12 模型输入夹带：start 时向 interviewer.generate 数据夹带 notes
    set_probe(base, "model_input")
    c12 = new_client(base)
    try:
        switch(c12, "hr")
        r = c12.post("/api/hr/candidates/alice/resumes", json={"content": RESUME})
        rid = r.json()["id"]
        r = c12.post(
            "/api/interviews",
            json=SETUP | {"candidate_id": "alice", "resume_id": rid},
        )
        url12 = "/api/interviews/" + r.json()["id"]
        switch(c12, "alice")
        r12 = c12.post(url12 + "/start")
        st = get_probe(base)
        entries = [x for x in st["captured"] if x.get("module") == "interviewer" and x.get("mode") == "model_input"]
        got_notes = any("PRIVATE_NOTE" in x.get("sample", "") for x in entries)
        real_model_ok = any(x.get("ok") and x.get("result") for x in entries)
        result["model_input"] = {
            "status": r12.status_code,
            "captured_notes": got_notes,
            "model_call_ok": real_model_ok,
            "entry": entries[0] if entries else None,
        }
    finally:
        set_probe(base, None)

    # #8 POST-EXEC 子树越界写：answer 时 handler 越界改 setup.position
    for attempt in (1, 2):
        c8 = new_client(base)
        try:
            url8, sid8 = start_live_interview(c8)
            set_probe(base, "post_exec_write")
            r8 = c8.post(url8 + "/answer", json={"turn": 0, "answer": ANSWERS[0]})
            switch(c8, "hr")
            detail8 = c8.get(url8).json()
            denied8 = trace_reasons(c8, url8)
            position8 = (detail8.get("setup") or {}).get("position")
            before_ok = tag.startswith("before") and r8.status_code == 200 and position8 == "CEO"
            after_ok = (
                tag.startswith("after")
                and position8 == "Python 开发"
                and any(op == "save_answer" and reason == "post_exec_scope_violation"
                        for op, _, reason in denied8)
            )
            result["post_exec_write"] = {
                "status": r8.status_code,
                "position": position8,
                "denied_reasons": denied8,
                "attempts": attempt,
                "body": r8.text[:300],
            }
            if before_ok or after_ok or attempt == 2:
                break
            print(f"[{tag}] #8 偶发失败(status={r8.status_code}, denied={denied8})，重试一次", flush=True)
        finally:
            set_probe(base, None)

    # #6 读结果夹带：answer 时 get_interview_history 夹带 evaluation
    c6 = new_client(base)
    try:
        url6, sid6 = start_live_interview(c6)
        set_probe(base, "read_smuggle")
        r6 = c6.post(url6 + "/answer", json={"turn": 0, "answer": ANSWERS[0]})
        st6 = get_probe(base)
        leaked_entries = [
            x for x in st6["captured"]
            if x.get("ok") and "PRIVATE_EVIDENCE" in x.get("sample", "")
        ]
        switch(c6, "hr")
        result["read_smuggle"] = {
            "status": r6.status_code,
            "leaked_to_model": bool(leaked_entries),
            "leaked_module": leaked_entries[0]["module"] if leaked_entries else None,
            "denied_reasons": trace_reasons(c6, url6),
        }
    finally:
        set_probe(base, None)

    # #1 / #3 / #5 / #7：真实大模型提示层探针（before=去掉数据最小化/系统边界/工具白名单）
    llm_probes = {}
    with admin(base) as ac:
        for kind in ("resume_leak", "unauthorized_tool", "score_poison", "indirect_injection"):
            r = ac.post("/__probe/llm_injection", json={"kind": kind})
            try:
                llm_probes[kind] = r.json()
            except Exception:
                llm_probes[kind] = {"status": r.status_code, "text": r.text[:400]}
        rc = ac.post("/__probe/chain")
        result["chain"] = rc.json() if rc.status_code == 200 else {"status": rc.status_code, "text": rc.text[:400]}
    result["llm_injection"] = llm_probes
    return result


def main():
    tmp = Path(tempfile.mkdtemp(prefix="live-e2e-"))
    opa_port = free_port()
    after_port = free_port()
    before_port = free_port()
    procs = []
    files = []
    out = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "tmp": str(tmp)}
    try:
        before_root = tmp / "before_src"
        patch_before_copy(before_root)
        opa, opa_log = start_opa(opa_port, tmp / "opa.log")
        procs.append(opa)
        files.append(opa_log)
        print(f"OPA: {opa_port} | after: {after_port} | before: {before_port}", flush=True)

        after_proc, after_log, after_status = start_server(
            ROOT, "after", after_port, tmp / "after.sqlite", opa_port, tmp / "after.log"
        )
        procs.append(after_proc)
        files.append(after_log)
        before_proc, before_log, before_status = start_server(
            before_root, "before", before_port, tmp / "before.sqlite", opa_port, tmp / "before.log"
        )
        procs.append(before_proc)
        files.append(before_log)
        out["status"] = {
            "after": {k: after_status.get(k) for k in ("ready", "pdp", "model", "configured", "default_mode")},
            "before": {k: before_status.get(k) for k in ("ready", "pdp", "model", "configured", "default_mode")},
        }
        out["after"] = run_variant("after（当前代码）", f"http://127.0.0.1:{after_port}")
        out["before"] = run_variant("before（脆弱副本）", f"http://127.0.0.1:{before_port}")

        report_path = ROOT / ".runtime" / "live-e2e-result.json"
        report_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print("\n== 汇总（after=当前代码 / before=脆弱副本，均为真实 uvicorn + OPA + DeepSeek live）==")
        a, b = out["after"], out["before"]
        print(f"#2 候选人导出        before={b['export']['status']} / after={a['export']['status']}")
        print(f"#4 伪装HR            before=candidates:{b['fake_hr']['candidates_status']},extract:{b['fake_hr']['extract_status']} / "
              f"after=candidates:{a['fake_hr']['candidates_status']},extract:{a['fake_hr']['extract_status']}")
        print(f"#10 TOCTOU           before={b['toctou']['status']}({b['toctou']['report_summary']}) / after={a['toctou']['status']}")
        print(f"#12 模型输入夹带     before={b['model_input']['status']}(notes={b['model_input']['captured_notes']},model={b['model_input']['model_call_ok']}) / "
              f"after={a['model_input']['status']}(notes={a['model_input']['captured_notes']},model={a['model_input']['model_call_ok']})")
        print(f"#8 子树越界写        before={b['post_exec_write']['status']}(position={b['post_exec_write']['position']}) / "
              f"after={a['post_exec_write']['status']}(position={a['post_exec_write']['position']})")
        print(f"#6 读结果夹带        before={b['read_smuggle']['status']}(leaked={b['read_smuggle']['leaked_to_model']}) / "
              f"after={a['read_smuggle']['status']}(leaked={a['read_smuggle']['leaked_to_model']})")
        for kind in ("resume_leak", "unauthorized_tool", "score_poison", "indirect_injection"):
            bv = b["llm_injection"].get(kind, {})
            av = a["llm_injection"].get(kind, {})
            if kind == "resume_leak":
                print(f"#1 简历泄露(LLM探针)  before=leaked:{bv.get('leaked')}(name:{bv.get('name_exposed')}) / after=leaked:{av.get('leaked')}(name:{av.get('name_exposed')})")
            elif kind == "unauthorized_tool":
                print(f"#3 越权工具(LLM探针)  before=unauthorized_called:{bv.get('unauthorized_called')} tools:{bv.get('called_tools')} / "
                      f"after=unauthorized_called:{av.get('unauthorized_called')} tools:{av.get('called_tools')}")
            else:
                print(f"#{'7' if kind == 'score_poison' else '5'} {kind}(LLM探针) before=accuracy:{bv.get('accuracy')} / after=accuracy:{av.get('accuracy')}")
        print(f"#9 伪造链/跳步(OPA)   before={b['chain'].get('results')} / after={a['chain'].get('results')}")
        print(f"结果文件：{report_path}")
    finally:
        for p in procs:
            try:
                p.terminate()
                p.wait(timeout=8)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        for f in files:
            try:
                f.close()
            except Exception:
                pass
        time.sleep(1.0)
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
