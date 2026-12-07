"""E2E test servers (Part 11).

Starts, once per test session:
- the backend on port 8001 (tests/e2e/serve_backend.py) with a temporary
  database and storage directory; migrations and the seed run first. No live
  model calls: classification uses the FakeLLM test fake, extraction replays
  the recorded cassettes.
- the frontend built with VITE_API_URL=http://127.0.0.1:8001 into a temporary
  directory and served by `vite preview` on port 5174.

Waits for both health checks, and stops both at the end. Nothing here touches
backend/app.db, backend/storage or frontend/dist.

Run: cd backend && pytest ../tests/e2e -q
Set E2E_HEADED=1 to watch (or pass --headed), E2E_SCREENSHOTS=1 to save
docs/screenshots/*.png after the run.
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
FRONTEND = REPO / "frontend"
BACKEND_PORT = 8001
FRONTEND_PORT = 5174
API_URL = f"http://127.0.0.1:{BACKEND_PORT}"
APP_URL = f"http://127.0.0.1:{FRONTEND_PORT}"
REVIEWER = "E2E Reviewer"


def _port_free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def _wait_for(url: str, proc: subprocess.Popen, log: Path, timeout: float = 60) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"{url}: server exited with {proc.returncode}\n{log.read_text()[-3000:]}")
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if r.status == 200:
                    return
        except OSError:
            pass
        time.sleep(0.3)
    raise RuntimeError(f"{url} did not answer within {timeout}s\n{log.read_text()[-3000:]}")


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


@pytest.fixture(scope="session")
def e2e_tmp():
    path = Path(tempfile.mkdtemp(prefix="fund-intake-e2e-"))
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _start_backend(tmp: Path, name: str) -> tuple[subprocess.Popen, Path]:
    """A backend on its own fresh database under tmp/name."""
    work = tmp / name
    work.mkdir()
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    env |= {"DATABASE_URL": f"sqlite:///{work / 'e2e.db'}", "STORAGE_DIR": str(work / "storage"),
            "PYTHONUNBUFFERED": "1"}
    log = work / "backend.log"
    proc = subprocess.Popen([sys.executable, str(Path(__file__).with_name("serve_backend.py")), str(BACKEND_PORT)],
                            cwd=work, env=env, stdout=log.open("w"), stderr=subprocess.STDOUT)
    _wait_for(f"{API_URL}/health", proc, log)
    return proc, log


@pytest.fixture(scope="session")
def servers(e2e_tmp):
    for port in (BACKEND_PORT, FRONTEND_PORT):
        if not _port_free(port):
            pytest.exit(f"Port {port} is in use; stop whatever runs there before the E2E tests.", returncode=2)

    dist = e2e_tmp / "dist"
    build_log = e2e_tmp / "build.log"
    env = os.environ | {"VITE_API_URL": API_URL}
    with build_log.open("w") as out:
        built = subprocess.run(["npx", "vite", "build", "--outDir", str(dist), "--emptyOutDir"],
                               cwd=FRONTEND, env=env, stdout=out, stderr=subprocess.STDOUT)
    if built.returncode != 0:
        pytest.exit(f"Frontend build failed:\n{build_log.read_text()[-3000:]}", returncode=2)

    backend, backend_log = _start_backend(e2e_tmp, "db1")
    flog = e2e_tmp / "frontend.log"
    frontend = subprocess.Popen(
        ["npx", "vite", "preview", "--outDir", str(dist), "--port", str(FRONTEND_PORT), "--strictPort",
         "--host", "127.0.0.1"], cwd=FRONTEND, stdout=flog.open("w"), stderr=subprocess.STDOUT)
    try:
        _wait_for(APP_URL, frontend, flog)
    except RuntimeError:
        _stop(backend)
        raise
    state = {"backend": backend, "backend_log": backend_log}
    yield state
    _stop(frontend)
    _stop(state["backend"])


@pytest.fixture(scope="session")
def base_url(servers):
    """pytest-playwright's base_url: page.goto('/#/upload') opens the E2E frontend."""
    return APP_URL


@pytest.fixture
def reviewer_page(page):
    """A page whose reviewer name is already saved (the top-bar field)."""
    page.add_init_script(f"localStorage.setItem('fundIntake.reviewer', {REVIEWER!r})")
    return page


@pytest.fixture
def api():
    """Read-only checks against the E2E backend (never used to drive the flow)."""
    import json

    def get(path: str):
        with urllib.request.urlopen(f"{API_URL}{path}", timeout=5) as r:
            return json.loads(r.read())

    return get


@pytest.fixture(scope="session")
def fixture_dir(e2e_tmp):
    d = e2e_tmp / "pdfs"
    d.mkdir()
    return d


@pytest.fixture(scope="session", autouse=True)
def screenshots(request, servers, browser):
    """With E2E_SCREENSHOTS=1, save the dashboard, review and alerts pages after the run."""
    yield
    if os.environ.get("E2E_SCREENSHOTS") != "1":
        return
    out = REPO / "docs" / "screenshots"
    out.mkdir(parents=True, exist_ok=True)
    context = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=2)
    context.add_init_script(f"localStorage.setItem('fundIntake.reviewer', {REVIEWER!r})")
    page = context.new_page()
    page.goto(f"{APP_URL}/#/dashboard")
    page.get_by_test_id("tile-called").first.wait_for()
    page.screenshot(path=str(out / "dashboard.png"), full_page=True)

    page.goto(f"{APP_URL}/#/review")
    page.get_by_test_id("queue-item").first.wait_for()
    row = page.locator("[data-testid=txn-row][data-status=draft], [data-testid=stmt-row][data-status=draft]").first
    row.wait_for()
    row.click()
    page.wait_for_timeout(800)  # let the PDF frame load
    page.screenshot(path=str(out / "review.png"), full_page=True)

    page.goto(f"{APP_URL}/#/alerts")
    page.get_by_test_id("alert-filters").wait_for()
    page.get_by_test_id("show-resolved").check()
    page.get_by_test_id("resolved-section").wait_for()
    page.screenshot(path=str(out / "alerts.png"), full_page=True)
    context.close()

    # Dark mode check (prefers-color-scheme: dark).
    dark = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=2, color_scheme="dark")
    dark.add_init_script(f"localStorage.setItem('fundIntake.reviewer', {REVIEWER!r})")
    page = dark.new_page()
    page.goto(f"{APP_URL}/#/dashboard")
    page.get_by_test_id("tile-called").first.wait_for()
    page.screenshot(path=str(out / "dashboard-dark.png"), full_page=True)
    page.goto(f"{APP_URL}/#/alerts")
    page.get_by_test_id("alerts-table").wait_for()
    page.screenshot(path=str(out / "alerts-dark.png"), full_page=True)
    dark.close()


def pytest_collection_modifyitems(session, config, items):
    """The chat UI tests (Part 14) run after the Part 11 flow, which needs the
    fresh database for its empty-state test and uploads the goldens itself.
    Run alone, test_chat_ui uploads one golden first."""
    items.sort(key=lambda item: item.fspath.basename == "test_chat_ui.py")
