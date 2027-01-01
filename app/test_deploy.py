"""What Vercel is told, against what the app is. Run from impia/: python -m unittest app.test_deploy
A deployment that cannot start only shows on the day it is made: here it fails before. How Vercel picks the file, the packages and
the Python version: https://vercel.com/docs/frameworks/backend/fastapi and https://vercel.com/docs/functions/runtimes/python"""
import contextlib, http.client, importlib, json, os, re, subprocess, sys, unittest

from app.test_api import Base, ROOT, app, client, index

CONFIG = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
PATHS = ["/", "/api/health", *("/" + p.relative_to(ROOT / "public").as_posix() for p in (ROOT / "public").rglob("*") if p.is_file())]
NOT_SENT = [line.rstrip("/") for line in (ROOT / ".vercelignore").read_text(encoding="utf-8").splitlines() if line and not line.startswith("#")]

# Imports the server in a new Python where these do not exist: the files that are not sent, the packages that requirements.txt does not bring.
ALONE = r"""
import importlib, importlib.metadata as meta, re, sys
module, required, not_sent = sys.argv[1], sys.argv[2].split(), sys.argv[3].split()
name_of = lambda package: re.sub(r"[-_.]+", "-", package).lower()
installed = set()
def install(package):
    if name_of(package) not in installed:
        installed.add(name_of(package))
        try: needs = meta.requires(package) or []
        except meta.PackageNotFoundError: return          # needed on another system or by another Python
        for line in needs:
            if "extra ==" not in line: install(re.match(r"[\w.-]+", line)[0])
for package in required: install(package)
absent = {m for m, packages in meta.packages_distributions().items() if not installed & set(map(name_of, packages))} | set(not_sent)
class Absent:
    def find_spec(name, path=None, target=None):
        if name in absent: raise ModuleNotFoundError(f"{name} is not on the server", name=name)
sys.meta_path.insert(0, Absent)
print(*sorted(route.path for route in importlib.import_module(module).app.routes))
"""


def listed(name: str) -> dict[str, tuple]:
    """{package: version} of a list of dependencies, exact (==) or at least (>=)."""
    found = re.findall(r"^([\w-]+)[=>]=([\d.]+)$", (ROOT / name).read_text(encoding="utf-8"), re.M)
    return {package: tuple(map(int, version.split("."))) for package, version in found}


@contextlib.contextmanager
def started(module: str, **env):
    """The server in a process of its own, with these variables and none of ours. Gives a function that sends it a statement and these headers:
    the status of the answer, and whether /api/health says for them that reading is by invitation."""
    kept = {k: v for k, v in os.environ.items() if not k.startswith(("IMPIA_", "MISTRAL_", "UPSTASH_", "KV_", "VERCEL", "XDG_"))}
    server = subprocess.Popen([sys.executable, "-B", "-m", "uvicorn", f"{module}:app", "--port", "0", "--no-use-colors"], cwd=ROOT, env=kept | env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)

    def ask(method, path, body, headers):
        with contextlib.closing(http.client.HTTPConnection("127.0.0.1", port, timeout=30)) as line:
            line.request(method, path, body, headers)
            answer = line.getresponse()
            return answer.status, json.loads(answer.read())

    def knock(headers={}):
        sent = ask("POST", "/api/extract", b"Date;Libelle;Montant\n03/03/2026;VIR CLIENT;100,00\n", {"X-Impia-Filename": "export.csv", **headers})
        return sent[0], ask("GET", "/api/health", None, headers)[1]["invite_only"]
    try:
        said = ""
        for line in server.stderr:
            said += line
            if found := re.search(r"running on http://127\.0\.0\.1:(\d+)", line):
                port = int(found[1])
                break
        else:
            raise AssertionError(said)
        yield knock
    finally:
        server.terminate(); server.wait(); server.stderr.close()


class Deploy(Base):
    def setUp(self):
        super().setUp()
        (self.entry,) = CONFIG["functions"]
        self.module = self.entry.removesuffix(".py").replace("/", ".")

    def test_the_file_vercel_loads_is_the_app(self):
        looked_at = [f"{folder}{name}.py" for folder in ("", "src/", "app/") for name in ("app", "index", "server", "main", "wsgi", "asgi")]
        self.assertEqual([p for p in looked_at if (ROOT / p).exists()], [self.entry])        # with a second one, Vercel would choose
        self.assertIs(importlib.import_module(self.module).app, app)
        self.assertEqual(CONFIG["framework"], "fastapi")
        self.assertEqual({"rewrites", "routes", "builds"} & set(CONFIG), set())              # the app would receive another path than the one asked

    def test_every_path_in_the_configuration_exists(self):
        for rule in CONFIG["headers"]:
            self.assertTrue([p for p in PATHS if re.fullmatch(rule["source"], p)], rule["source"])
        for pattern in NOT_SENT:
            self.assertTrue(list(ROOT.glob(pattern)), pattern)

    def test_each_file_leaves_the_cdn_with_the_headers_of_the_app(self):
        for path in PATHS:
            cdn = {h["key"]: h["value"] for rule in CONFIG["headers"] if re.fullmatch(rule["source"], path) for h in rule["headers"]}
            got = client.get(path)
            self.assertEqual((got.status_code, {k: got.headers.get(k) for k in cdn}), (200, cdn), path)
            self.assertLessEqual(index.SECURITY_HEADERS.items(), cdn.items(), path)

    def test_one_list_of_packages_and_one_python(self):
        self.assertEqual([f for f in ("pyproject.toml", "Pipfile", "Pipfile.lock") if (ROOT / f).exists()], [])     # Vercel would read it and not requirements.txt
        server, tests, engine = map(listed, ("requirements.txt", "requirements-dev.txt", "pipeline/requirements.txt"))
        self.assertIn("-r requirements.txt\n", (ROOT / "requirements-dev.txt").read_text(encoding="utf-8"))
        self.assertEqual(set(server) & set(tests), set())
        self.assertEqual(set(engine) - set(server), {"reportlab", "fonttools"})              # they draw the test set, the server has no use for them
        self.assertEqual([p for p in engine if p in server and server[p] < engine[p]], [])
        python = (ROOT / ".python-version").read_text(encoding="utf-8").strip()
        self.assertIn(f'"{python}"', (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8"))

    def test_the_server_starts_with_what_is_sent_and_nothing_else(self):
        not_sent = [p.relative_to(ROOT).with_suffix("").as_posix().replace("/", ".") for pattern in NOT_SENT for p in ROOT.glob(pattern)]
        env = {k: v for k, v in os.environ.items() if k not in ("IMPIA_EXTRACTOR", "MISTRAL_API_KEY")} | {"VERCEL": "1"}
        run = subprocess.run([sys.executable, "-B", "-c", ALONE, self.module, " ".join(listed("requirements.txt")), " ".join(not_sent)],
                             cwd=ROOT, env=env, capture_output=True, text=True)
        self.assertEqual(run.stdout.split(), ["/api/compute", "/api/extract", "/api/health"], run.stderr)    # the page is not there: the CDN has it

    def test_on_vercel_nobody_is_read_before_a_code_is_set(self):
        with started(self.module, VERCEL="1") as knock:
            self.assertEqual(knock(), (401, True))
        with started(self.module, VERCEL="1", IMPIA_INVITES="lina-7Q2F9K") as knock:
            self.assertEqual((knock(), knock({"X-Impia-Invite": "lina-7Q2F9K"})), ((401, True), (200, False)))

    def test_at_home_the_command_of_the_readme_is_enough(self):
        with started("app.api.index", XDG_SESSION_TYPE="x11") as knock:         # on the Linux of the CI, a person in front of a screen
            self.assertEqual(knock(), (200, False))
            for headers in ({"Host": "impia.example.test"}, {"Host": ""}, {"Host": "[x"}, {"X-Forwarded-For": "127.0.0.1"}, {"X-Forwarded-For": "203.0.113.7"}):
                self.assertEqual(knock(headers), (401, True), headers)


if __name__ == "__main__":
    unittest.main()
