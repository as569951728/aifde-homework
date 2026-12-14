"""Teacher entry for the verified local R3 assembly. Use Python 3.11."""
import argparse
from contextlib import closing
import csv
import hashlib
from importlib import metadata
import inspect
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "work"
ASM = ROOT / "artifacts/w06/assembly"
VERSION = "qinghe-course-exp@3"
ZH_SHA = "7de3bd267176b9b2a8defb6997c1cd296da16c57b5e712f72ea44a51755421c8"
BINDINGS = ("member-binding.json", "metrics-binding.json", "security-binding.json")


def need(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def local_environment():
    for key in list(os.environ):
        if key.startswith(("OTEL_", "FDE_", "PYTHONPATH", "PYTHONHOME")):
            os.environ.pop(key)
    os.environ.update(PYTHONPATH=str(ROOT/"platform"), PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1",
                      PYSTOW_HOME=str(WORK/"pystow"), DBT_SEND_ANONYMOUS_USAGE_STATS="false",
                      PIP_CONFIG_FILE=os.devnull, PIP_DISABLE_PIP_VERSION_CHECK="1")
    os.environ["PATH"] = str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", "")
    sys.path.insert(0, str(ROOT/"platform"))
    os.chdir(ROOT)


def verify_sources():
    receipt = read(ROOT/"assembly-receipt.json")
    for name, expected in receipt["files"].items():
        path = (ROOT/name).resolve(strict=True)
        need(path.is_relative_to(ROOT) and sha(path) == expected, "ASSEMBLY_DRIFT:" + name)
    return receipt["candidate_sha256"] if "candidate_sha256" in receipt else receipt["release_sha256"]


def in_work(path):
    resolved = (ROOT/path).resolve()
    need(resolved.is_relative_to(WORK) and resolved != WORK, "WORK_CHILD_REQUIRED")
    return resolved


def execute(args, **kw):
    return subprocess.run([str(arg) for arg in args], cwd=ROOT, check=True, **kw)


def installed():
    prefix = Path(sys.prefix).resolve()
    need(sys.version_info[:2] == (3, 11) and prefix != Path(sys.base_prefix).resolve(), "INDEPENDENT_PYTHON_311_REQUIRED")
    need("include-system-site-packages = false" in (prefix/"pyvenv.cfg").read_text().lower(), "ISOLATED_VENV_REQUIRED")
    for raw in sys.path:
        p = Path(raw).resolve()
        need("site-packages" not in p.parts or p.is_relative_to(prefix), "EXTERNAL_SITE_PACKAGES")
    for entry in prefix.glob("lib/python*/site-packages/*.pth"):
        for line in entry.read_text().splitlines():
            if line.strip() and not line.startswith(("#", "import ", "import\t")):
                location = (entry.parent/line).resolve()
                need(location.is_relative_to(prefix), "EXTERNAL_PTH:" + entry.name)
    pins = [line.split("==") for line in (ROOT/"requirements-w06.local.txt").read_text().splitlines() if "==" in line and not line.startswith("#")]
    for dist, version in pins + [["zh-core-web-sm", "3.8.0"]]:
        installed_dist = metadata.distribution(dist)
        need(installed_dist.version == version and Path(installed_dist.locate_file("")).resolve().is_relative_to(prefix),
             "DISTRIBUTION_MISMATCH:" + dist)
    for tool in ("gen-sqla", "dbt"):
        path = prefix/"bin"/tool
        need(path.is_file() and os.access(path, os.X_OK), "MISSING_ENTRYPOINT:" + tool)
    execute([sys.executable, "-I", "-m", "pip", "check"])
    import spacy
    need(spacy.load("zh_core_web_sm").lang == "zh", "ZH_MODEL_NOT_LOADED")
    return {"pins": len(pins), "zh_core_web_sm": "3.8.0", "python": sys.version.split()[0], "pip_check": "ok"}


def setup(base_python, envdir, wheelhouse, zh):
    expected = read(ASM/"wheelhouse.json")["files"]
    wheelhouse = wheelhouse.resolve(strict=True)
    need(sha(zh) == ZH_SHA and zh.name == "zh_core_web_sm-3.8.0-py3-none-any.whl", "CHINESE_WHEEL_SHA")
    need(set(p.name for p in wheelhouse.iterdir()) == set(expected), "WHEELHOUSE_CLOSURE")
    for name, digest in expected.items():
        path = wheelhouse/name
        need(path.is_file() and not path.is_symlink() and sha(path) == digest, "WHEELHOUSE_SHA:" + name)
    need(base_python.is_absolute(), "EXPLICIT_ABSOLUTE_PYTHON_REQUIRED")
    check = execute([base_python, "-I", "-c", "import sys;print(sys.version_info[:2] == (3,11))"], capture_output=True, text=True)
    need(check.stdout.strip() == "True", "PYTHON_311_REQUIRED")
    need(not os.path.lexists(envdir), "NEW_VENV_REQUIRED")
    envdir.mkdir()
    execute([base_python, "-I", "-m", "venv", envdir])
    py = envdir/"bin/python"
    execute([py, "-I", "-m", "pip", "--isolated", "install", "--no-index", "--no-cache-dir",
             "--only-binary=:all:", "--find-links", wheelhouse, "-r", ROOT/"requirements-w06.local.txt", zh.resolve()])
    execute([py, "-I", "-B", __file__, "environment"])
    return {"venv": str(envdir), "verified_wheels": len(expected)}


def validate_bindings(home):
    from fde_product.w05.versioning import verify_inputs
    from fde_product.w06.runtime import SecureMemberService
    for name in BINDINGS:
        need((home/name).is_file() and not (home/name).is_symlink(), "COMPLETE_BINDING_REQUIRED:" + name)
    binding = read(home/BINDINGS[0])
    need(binding["configuration"].get("requires_security_binding") is True, "FORMAL_SECURITY_BINDING_REQUIRED")
    prepared = (home/binding["project"]).resolve().parent
    need(prepared.is_relative_to(WORK), "LOCAL_PREPARED_REQUIRED")
    verified = verify_inputs(prepared)
    service = SecureMemberService(home/BINDINGS[0])
    need(service.identity_aware and service.policy.stamp()["ref"] == VERSION and service.presentation.VERSION == VERSION,
         "FORMAL_R3_POLICY_REQUIRED")
    impl = type(service.implementation)
    files = {"service": Path(impl.__init__.__code__.co_filename).resolve(),
             "policy": Path(type(service.policy).__init__.__code__.co_filename).resolve(),
             "presentation": Path(service.presentation.__file__).resolve(),
             "runtime": Path(inspect.getfile(SecureMemberService)).resolve()}
    for key, path in files.items():
        need(path.is_relative_to(ROOT), "FOREIGN_MODULE:" + key)
    return {"policy": VERSION, "prepared_inputs": len(verified["files"]), "modules": {k:str(v.relative_to(ROOT)) for k,v in files.items()},
            "bindings": {n:sha(home/n) for n in BINDINGS}}


def initialized_sample(home):
    """Verify the committed init outputs, including all rows of the tiny course sample."""
    database = home / "sample.sqlite"
    need(database.is_file() and not database.is_symlink(), "W06_SAMPLE_INIT_REQUIRED")
    sample = ROOT / "sample_data"
    counts = {}
    try:
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
            connection.execute("PRAGMA query_only=ON")
            connection.execute("PRAGMA trusted_schema=OFF")
            connection.execute("BEGIN")
            required = {"stores", "members", "orders", "coverage", "metadata"}
            tables = {name for (name,) in connection.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
            need(required.issubset(tables), "W06_SAMPLE_INIT_INCOMPLETE")
            for name in ("stores", "members", "orders", "coverage"):
                with (sample / (name + ".csv")).open(encoding="utf-8", newline="") as stream:
                    csv_rows = csv.reader(stream)
                    headers = next(csv_rows)
                    expected = sorted(csv_rows)
                cursor = connection.execute("SELECT * FROM " + name)
                need([column[0] for column in cursor.description] == headers, "W06_SAMPLE_INIT_INCOMPLETE")
                actual = sorted([str(value) for value in row] for row in cursor)
                need(actual == expected, "W06_SAMPLE_INIT_INCOMPLETE")
                counts[name] = len(expected)
            expected_meta = sorted((k, json.dumps(v, ensure_ascii=False)) for k, v in read(sample / "manifest.json").items())
            actual_meta = sorted(connection.execute("SELECT key, value FROM metadata"))
            need(actual_meta == expected_meta, "W06_SAMPLE_INIT_INCOMPLETE")
    except sqlite3.Error as exc:
        raise ValueError("W06_SAMPLE_INIT_INCOMPLETE") from exc
    return {"status": "verified", "table_rows": counts}


def validate_home(home):
    sample = initialized_sample(home)
    return {**validate_bindings(home), "sample_init": sample}


def rebuild(prepared, home):
    need(home != prepared and not home.is_relative_to(prepared) and not prepared.is_relative_to(home),
         "DISTINCT_NEW_DIRECTORIES_REQUIRED")
    for path in (prepared, home):
        need(not os.path.lexists(path) and path.parent.is_dir(), "NEW_WORK_DIRECTORY_REQUIRED:" + path.name)
    installed()
    execute([sys.executable, "-B", "tools/w05.py", "prepare", "--input", "requests/prepare-v6.1.json", "--output", prepared], stdout=subprocess.DEVNULL)
    execute([sys.executable, "-B", "tools/w06_bind_local.py", "--prepared", prepared, "--home", home])
    validate_bindings(home)
    execute([sys.executable, "-B", "tools/product.py", "init", "--home", home])
    return validate_home(home)


class Disabled:
    mode = "disabled"

    def complete(self, messages, tools):
        from fde_product.models import ModelError
        raise ModelError("W06_LOCAL_DEMO_MODEL_DISABLED")


def open_agent(home, model):
    from fde_product.w05.registry import product_extension
    from fde_product.w06.agent import SecureMemberAgent
    cls, options = product_extension(home)
    need(cls is SecureMemberAgent, "FORMAL_AGENT_REQUIRED")
    return cls(home, model, **options)


def demo(home, account, out):
    from fde_product.w06.recording import RecordingModel
    class DemoRecording(RecordingModel):
        """Local demo only: use the current evidence contract, never a model call."""
        def reply(self, kind, messages, tools):
            if kind != 'agent' or not self.plan or self.plan[0] != 'final':
                return super().reply(kind, messages, tools)
            self.plan.pop(0)
            schema = next(t['function']['parameters'] for t in tools
                          if t['function']['name'] == 'submit_member_analysis')
            answer = {}
            for name in schema['required']:
                field = schema['properties'][name]
                if 'const' in field:
                    answer[name] = field['const']
                elif name == 'status':
                    answer[name] = 'incomplete'
                elif name == 'evidence_ids':
                    answer[name] = field['items']['enum']
                elif field.get('type') == 'array':
                    answer[name] = []
                else:
                    raise ValueError('DEMO_FINAL_CONTRACT_UNSUPPORTED')
            return {'role':'assistant','content':json.dumps(answer, ensure_ascii=False)}
    need(account in ("store-1203-01", "exec-01"), "CHOOSE_DEMO_ACCOUNT")
    validate_home(home)
    out.mkdir(parents=False, exist_ok=False)
    name = "get_member"
    args = {"member_id":"U485c6c17e0d34702cba0c2ca", "channel":"sms"}
    model = DemoRecording(out, plan=[[{"name":name, "args":args}], "final"])
    agent = open_agent(home, model)
    try:
        result = agent.run("核对指定课程样例会员的短信联系事实。", str(uuid.uuid4()), identity=account)
        item = next(o["result"] for o in result["observations"] if o["name"] == name)
        summary = {"account":account, "tool":name, "status":item.get("status"), "code":item.get("code"),
                   "recorded_requests": model.count, "scope":"scripted_local_recording", "audit_event":result.get("audit_event")}
        need(model.count and summary["audit_event"] and
             (item.get("code") == "TOOL_DENIED" if account == "exec-01" else
              item.get("status") == "ok" and result.get("status") == "incomplete" and
              result.get("result", {}).get("validation_passed") is True),
             "DEMO_RESULT_UNEXPECTED")
        if account == "store-1203-01":
            order_count = item.get("local_consumption", {}).get("order_count")
            stores = item.get("attributes", {}).get("registered_stores")
            need(stores == ["1203"] and type(order_count) is int
                 and item.get("order_scope", "").startswith("本店订单记录"),
                 "DEMO_SCOPED_FACTS_REQUIRED")
            summary["registered_stores"] = stores
            summary["store_order_count"] = order_count
            summary["fact_fields"] = sorted(item.keys())
            summary["completion_status"] = result["status"]
            summary["scope_note"] = item["scope_note"]
        return summary
    finally:
        agent.close()


def serve(home):
    from fde_product.web import make_server
    validate_home(home)
    agent = open_agent(home, Disabled())
    try:
        with make_server(agent, port=8767, actions=False) as server:
            print("http://127.0.0.1:8767 · 课程账号登录；模型已关闭。按 Ctrl+C 停止。", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
    finally:
        agent.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    setup_args = sub.add_parser("setup")
    for name in ("python", "venv", "wheelhouse", "zh-wheel"):
        setup_args.add_argument("--"+name, type=Path, required=True)
    sub.add_parser("environment")
    for name in ("rebuild", "check", "demo", "serve"):
        args = sub.add_parser(name)
        args.add_argument("--home", type=Path, required=True)
        if name == "rebuild":
            args.add_argument("--prepared", type=Path, required=True)
        if name == "demo":
            args.add_argument("--account", required=True)
            args.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    local_environment()
    verify_sources()
    if args.command == "setup":
        result = setup(args.python, args.venv.absolute(), args.wheelhouse, args.zh_wheel)
    elif args.command == "environment":
        result = installed()
    else:
        home = in_work(args.home)
        WORK.mkdir(exist_ok=True)
        if args.command == "rebuild":
            result = rebuild(in_work(args.prepared), home)
        elif args.command == "check":
            result = {"environment":installed(), "runtime":validate_home(home)}
        elif args.command == "demo":
            result = demo(home, args.account, in_work(args.out))
        else:
            serve(home)
            return
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
