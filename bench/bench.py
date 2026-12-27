"""Start and remove the plugin test bench.

  python3 bench.py up      start stock Wormation in front of the ddev shop
  python3 bench.py down    remove its containers, volumes, keys and passwords

Import this file to call the Wormation API from a test: see the functions below.
Needs Docker, openssl and a Wormation checkout for its API definition
(WORMATION_CHECKOUT, default ../../wormation from this repository).
"""

import base64
import contextlib
import functools
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = HERE / ".state"
CORE = Path(os.environ.get("WORMATION_CHECKOUT", HERE.parents[2] / "wormation"))
VERSION = os.environ.get("WORMATION_VERSION", "v0.70.0")
URL = "http://127.0.0.1:" + os.environ.get("BENCH_UI_PORT", "18494")
TLS_PORT = os.environ.get("BENCH_TLS_PORT", "18453")
SUBNET = os.environ.get("BENCH_SUBNET", "172.30.78.0/24")
# Direct access for preparing records. ddev exposes this port on localhost only.
SHOP = os.environ.get("SHOP_URL", "http://plugin-shopware-bench.ddev.site/api")
# "release" tests manifest.toml, "dev" the token connection of fixtures/manifest.toml.
RELEASE = os.environ.get("BENCH_MANIFEST", "release") == "release"
# A released .wormation-plugin file to install unchanged instead of plugin.wasm.
BUNDLE = os.environ.get("BENCH_BUNDLE")
EMAIL = "bench@example.test"
token = ""


def sh(*args, stdin=None, check=True):
    p = subprocess.run(
        [str(a) for a in args], input=stdin, text=True, capture_output=True, check=False
    )
    if check and p.returncode:
        raise RuntimeError(f"{args[0]} {args[1]}: {p.stderr[-1500:]}{p.stdout[-500:]}")
    return p.stdout.strip()


def env():
    return dict(line.split("=", 1) for line in (STATE / "env").read_text().splitlines())


def compose(*args, **options):
    return sh(
        "docker",
        "compose",
        "-p",
        "shopware-plugin-bench",
        "-f",
        HERE / "compose.yml",
        "--env-file",
        STATE / "env",
        *args,
        **options,
    )


def prepare():
    if (STATE / "env").exists():
        return
    os.umask(0o077)
    tls = STATE / "tls"
    tls.mkdir(parents=True)
    (STATE / "oidc").mkdir()
    # The containers run as other users, so the mounted folders are readable.
    for folder in (tls, STATE / "oidc"):
        folder.chmod(0o755)
    worker = f"ghcr.io/wormation/wormation-worker:{VERSION}"
    keys = sh(
        "docker",
        "run",
        "--rm",
        "--log-driver",
        "none",
        "--entrypoint",
        "sh",
        worker,
        "-ec",
        "wormation-worker credentials keygen --private-key-file /tmp/key; cat /tmp/key",
    ).split()
    system = sh(
        "docker",
        "run",
        "--rm",
        "--entrypoint",
        "cat",
        worker,
        "/etc/ssl/certs/ca-certificates.crt",
    )
    curve = ["-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes"]
    sh(
        "openssl",
        "req",
        "-x509",
        *curve,
        "-days",
        "30",
        "-subj",
        "/CN=Plugin bench",
        "-keyout",
        STATE / "ca.key",
        "-out",
        tls / "ca.crt",
    )
    sh(
        "openssl",
        "req",
        *curve,
        "-subj",
        "/CN=bench.test",
        "-keyout",
        tls / "server.key",
        "-out",
        STATE / "server.csr",
    )
    (STATE / "ext").write_text(
        "subjectAltName=DNS:*.bench.test\nbasicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\n"
    )
    sh(
        "openssl",
        "x509",
        "-req",
        "-in",
        STATE / "server.csr",
        "-CA",
        tls / "ca.crt",
        "-CAkey",
        STATE / "ca.key",
        "-CAcreateserial",
        "-days",
        "30",
        "-extfile",
        STATE / "ext",
        "-out",
        tls / "server.crt",
    )
    (tls / "ca-bundle.crt").write_text(system + "\n" + (tls / "ca.crt").read_text())
    for name in ("ca.crt", "ca-bundle.crt", "server.crt", "server.key"):
        (tls / name).chmod(0o644)
    values = {
        "WORMATION_VERSION": VERSION,
        "POSTGRES_PASSWORD": secrets.token_hex(16),
        "WORMATION_BOOTSTRAP_ADMIN_EMAIL": EMAIL,
        "WORMATION_BOOTSTRAP_ADMIN_PASSWORD": secrets.token_hex(16),
        "WORMATION_CREDENTIALS_PUBLIC_KEY": keys[0],
        "WORMATION_CREDENTIALS_PRIVATE_KEY": keys[1],
    }
    (STATE / "env").write_text("".join(f"{k}={v}\n" for k, v in values.items()))


def call(method, **request):
    """Call one API method and return its answer."""
    global token
    if not token and method != "AuthService/Login":
        token = call(
            "AuthService/Login",
            email=EMAIL,
            password=env()["WORMATION_BOOTSTRAP_ADMIN_PASSWORD"],
        )["token"]
    body, headers = json.dumps(request), []
    if token:
        headers = ["-H", "@-"]
        body = f"Authorization: Bearer {token}\nx-wormation-node-versions: 1\n\n{body}"
    out = sh(
        CORE / "admin-ui/node_modules/.bin/buf",
        "curl",
        "--protocol",
        "grpcweb",
        "--schema",
        CORE / "proto",
        *headers,
        "-d",
        "@-",
        f"{URL}/wormation.v1.{method}",
        stdin=body,
    )
    if method.endswith("WatchRun"):
        return {}
    # A stream returns several JSON objects. Keep the last one.
    decoder, last, at = json.JSONDecoder(), {}, 0
    while at < len(out):
        last, at = decoder.raw_decode(out, at)
        while at < len(out) and out[at].isspace():
            at += 1
    return last


def up():
    prepare()
    base = ["admin-ui", "postgres", "server", "worker", "proxy"]
    compose("up", "-d", "--wait", "--wait-timeout", "400", *base)
    network(True)
    print(f"{URL}  {EMAIL}  password in {STATE / 'env'}")


def network(enabled):
    """Allow or block the private addresses of the bench for the plugins of the tenant."""
    tenant = call("AuthService/GetCurrentUser")["user"]["tenantId"]
    rules = call("SystemService/ListPluginNetworkRules", tenantId=tenant).get("rules", [])
    rule = next((r for r in rules if r["cidr"] == SUBNET), {"cidr": SUBNET, "description": "Plugin bench"})
    call("SystemService/SavePluginNetworkRule", tenantId=tenant, rule={**rule, "enabled": enabled})


def wait(check, seconds=120):
    end = time.monotonic() + seconds
    while True:
        try:
            if result := check():
                return result
        except RuntimeError:
            if time.monotonic() > end:
                raise
        if time.monotonic() > end:
            raise TimeoutError("not ready")
        time.sleep(1)


def activate(plugin, lookups=True, hosts=(), operations=True):
    grants = [
        {"kind": o["kind"], "operation": o["operation"], "approved": True}
        for o in plugin.get("operations", [])
        if operations and (lookups or not o["operation"].startswith("choices:"))
    ]
    return call(
        "PluginService/SetPluginActivation",
        package=plugin["package"],
        version=plugin["version"],
        enabled=True,
        installation=plugin["installation"],
        acknowledgeUnsigned=True,
        operations=grants,
        hosts=[*plugin.get("requestedHosts", []), *hosts],
        allowCredential=bool(plugin.get("requestsCredential")),
        approvedTypes=[c["id"] for c in plugin.get("credentialRequests", [])],
    )["plugin"]


def credential(plugin, label, name, **fields):
    kind = next(
        c["id"]
        for c in plugin["credentialRequests"]
        if label.lower() in c["label"].lower()
    )
    return call(
        "CredentialService/CreateCredential", name=name, type=kind, fields=fields
    )["credential"]["id"]


def node(plugin, kind):
    """The full node type of the installed version."""
    return next(k for k in plugin["kinds"] if f".{kind}@" in k)


def run(kind, config, items=None, limit=500, name="Plugin check", keep=None):
    """Run one node. Returns (status, output items, error text)."""
    flow = call("FlowService/CreateFlow", name=name)["flow"]
    start = flow["nodes"][0]
    flow.update(
        nodes=[start, {"id": "step", "type": kind, "configJson": json.dumps(config)}],
        edges=[{"from": start["id"], "to": "step"}],
    )
    if keep is not None:
        flow = call(
            "FlowService/SaveFlow", flow=flow, expectedDraftVersion=flow["draftVersion"]
        )["flow"]
        keep.append(flow["id"])
    return execute(flow, items, limit)


def chain(steps, name="Plugin check"):
    """Run several nodes one after another. `steps` holds (kind, config) pairs."""
    flow = call("FlowService/CreateFlow", name=name)["flow"]
    start = flow["nodes"][0]
    nodes = [{"id": f"step{n}", "type": kind, "configJson": json.dumps(config)} for n, (kind, config) in enumerate(steps)]
    ids = [start["id"], *[n["id"] for n in nodes]]
    flow.update(nodes=[start, *nodes], edges=[{"from": a, "to": b} for a, b in zip(ids, ids[1:])])
    return execute(flow, step=ids[-1])


def execute(flow, items=None, limit=500, step="step"):
    run_id = call(
        "RunService/StartRun",
        flowId=flow["id"],
        draft=flow,
        inputJson=json.dumps(items or [{}]),
    )["runId"]
    call("RunService/WatchRun", runId=run_id)
    state = call("RunService/GetRun", runId=run_id)["state"]["run"]
    if state["status"] != "succeeded":
        return state["status"], [], state.get("error", "")
    rows = []
    while len(rows) < limit:
        data = call(
            "RunService/GetNodeData",
            runId=run_id,
            nodeId=step,
            side="DATA_SIDE_OUTPUT",
            limit=min(500, limit - len(rows)),
            offset=len(rows),
        )
        page = json.loads(data.get("itemsJson") or "[]")
        rows.extend(page)
        if not page or len(rows) >= int(data.get("total", 0)):
            break
    return "succeeded", rows, ""


def keys():
    """Access key ID and secret access key of the integration of the ddev shop."""
    text = (STATE / "integration").read_text()
    found = dict(l.strip().split("=", 1) for l in text.splitlines() if l.startswith("SHOPWARE_"))
    return found["SHOPWARE_ACCESS_KEY_ID"], found["SHOPWARE_SECRET_ACCESS_KEY"]


def sign_in(pair=None):
    """The connection fields for an integration, as the tested manifest declares them."""
    if not RELEASE:
        return {"token": shop_token(pair)}
    key, secret = pair or keys()
    return {"client_id": key, "client_secret": secret}


def requests(host, path=""):
    """The logged requests to a host of the proxy."""
    rows = []
    for line in compose("logs", "--no-log-prefix", "proxy").splitlines():
        if '"request"' in line:
            request = json.loads(line)["request"]
            if request["host"] == host and request["uri"].endswith(path):
                rows.append(request)
    return rows


def token_requests():
    """How often Wormation signed in to the shop."""
    return sum(len(requests(host, "/oauth/token")) for host in ("shop.bench.test", "sub.bench.test"))


@contextlib.contextmanager
def no_network():
    """Withdraw the private network access of the tenant for a moment."""
    network(False)
    try:
        yield
    finally:
        network(True)


def shop_token(pair=None):
    """A token to call the shop directly, by default with administrator rights."""
    return _token(pair or keys(), int(time.monotonic() / 15))


@functools.lru_cache(maxsize=8)
def _token(pair, _period):
    # Asked again every 15 seconds: the shop may use a short lifetime.
    key, secret = pair
    form = {"grant_type": "client_credentials", "client_id": key, "client_secret": secret}
    with urllib.request.urlopen(SHOP + "/oauth/token", urllib.parse.urlencode(form).encode()) as reply:
        return json.load(reply)["access_token"]


def shop(method, path, body=None, access=None):
    """Call the shop directly, to prepare and verify records. Returns (status, answer)."""
    request = urllib.request.Request(
        SHOP + path,
        None if body is None else json.dumps(body).encode(),
        {"Authorization": "Bearer " + (access or shop_token()), "Accept": "application/json", "Content-Type": "application/json"},
        method=method,
    )
    try:
        with urllib.request.urlopen(request) as reply:
            text = reply.read()
            return reply.status, json.loads(text) if text else None
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


def bundle_hash():
    """SHA-256 of the released file under test, if any."""
    return hashlib.sha256(Path(BUNDLE).read_bytes()).hexdigest() if BUNDLE else None


def install(lookups=True, version=None):
    """Pack plugin.wasm with the tested manifest, and activate it.

    Each build gets its own version, unless one is given. BENCH_BUNDLE is
    installed as it is.
    """
    server = os.environ.get("WORMATION_SERVER", HERE / "wormation-server")
    folder = HERE.parent if RELEASE else HERE.parent / "fixtures"
    text = (folder / "manifest.toml").read_text()
    package = json.loads(Path(BUNDLE).read_text()) if BUNDLE else None
    code = base64.b64decode(package["component"]) if package else (HERE.parent / "plugin.wasm").read_bytes()
    version = package["manifest"]["version"] if package else version or f"0.0.0-dev.{zlib.crc32(code + text.encode())}"
    plugins = [p for p in call("PluginService/ListPlugins").get("plugins", []) if p["package"] == "shopware"]
    for plugin in plugins:
        if plugin["version"] == version and plugin["digest"] != hashlib.sha256(code).hexdigest():
            sys.exit(f"Another build of {version} is installed. Run `bench.py down` and `bench.py up`.")
        if plugin["version"] == version:
            return wait(lambda: activate(plugin, lookups))
    if len(plugins) >= 16:
        sys.exit("Wormation keeps up to 16 versions. Run `bench.py down` and `bench.py up`.")
    if not package:
        text = re.sub(r'^version = ".*"', f'version = "{version}"', text, count=1, flags=re.M)
        manifest = folder / ".bench.toml"
        bundle = STATE / "dev.wormation-plugin"
        bundle.unlink(missing_ok=True)
        manifest.write_text(text)
        try:
            sh(server, "plugin", "pack", "--manifest", manifest, "--component", HERE.parent / "plugin.wasm", "--output", bundle)
        finally:
            manifest.unlink()
        package = json.loads(bundle.read_text())
    plugin = call(
        "PluginService/UploadPlugin",
        manifestJson=json.dumps(package["manifest"]),
        component=package["component"],
    )["plugin"]
    # Right after a start, no worker has reported its abilities yet.
    return wait(lambda: activate(plugin, lookups))


def test_credential(credential_id):
    """Use Test connection. Returns the last message of the job."""
    job = call("CredentialService/TestCredential", id=credential_id)["jobId"]
    return call("CredentialService/WatchCredentialJob", jobId=job)


def choices(kind, field, credential_id, parents=None, search=""):
    flow = call("FlowService/CreateFlow", name="Lookup check")["flow"]
    return call(
        "PluginService/LookupPluginChoices",
        flowId=flow["id"],
        kind=kind,
        field=field,
        credentialId=credential_id,
        parents=parents or {},
        search=search,
    )


def main():
    command = (sys.argv[1:] or ["help"])[0]
    if command == "up":
        up()
    elif command == "down":
        # An interrupted start leaves folders, but no containers yet.
        if (STATE / "env").exists():
            compose("down", "--volumes", "--remove-orphans")
        for name in ("tls", "oidc"):
            shutil.rmtree(STATE / name, ignore_errors=True)
        (STATE / "env").unlink(missing_ok=True)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
