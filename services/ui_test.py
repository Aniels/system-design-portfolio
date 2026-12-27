"""Optional end-to-end test. Requires Python Playwright and Chromium."""
import os
import shutil
import tempfile
import secrets
import subprocess
import json
from pathlib import Path
from playwright.sync_api import sync_playwright


def exercise(browser, role, tmp):
    token = secrets.token_hex(32)
    key = tmp / "key"
    key.write_text(token)
    env = dict(os.environ, SERVICE=role, PORT="0", BIND="127.0.0.1",
               HOSTS="example.org", ORIGIN="https://go.example.org",
               DB_FILE=str(tmp / (role + ".db")), TOKEN_FILE=str(key))
    server = subprocess.Popen(["node", "server.mjs"], env=env, stdout=subprocess.PIPE)
    try:
        port = json.loads(server.stdout.readline())["port"]
        page = browser.new_page(viewport={"width":390, "height":844})
        page.goto(f"http://127.0.0.1:{port}")
        page.fill("#token",token)

        def run(action, **data):
            if action != "retry":
                page.select_option("#action", label=action)
                for name, value in data.items():
                    page.fill(f"[name={name}]", str(value))
            with page.expect_response(lambda r: "/v1/" in r.url) as response:
                page.click("#retry" if action == "retry" else "form button:first-of-type")
            assert response.value.ok, response.value.status
            page.wait_for_function("document.querySelector('#retry').disabled === false")
            assert page.evaluate("document.body.scrollWidth <= innerWidth")
            return json.loads(page.inner_text("#result"))

        if role == "links":
            link = run("建立短網址",url="https://example.org/docs")
            assert run("retry") == link
            assert run("撤銷短網址")["revoked"]
        else:
            run("註冊會員",email="demo@example.org")
            run("建立庫存批次",lot="A",qty=100)
            hold = run("預留庫存",qty=60)
            assert run("retry")==hold
            assert run("查詢可用量")["available"]==40
            assert run("釋放預留")["state"]=="released"
            assert run("查詢可用量")["available"]==100
        page.close()
        print(role, "OK")
    finally:
        server.terminate()
        server.wait(timeout=8)


if __name__ == "__main__":
    with sync_playwright() as p, tempfile.TemporaryDirectory() as folder:
        browser = p.chromium.launch(executable_path=shutil.which("google-chrome") or shutil.which("chromium"))
        for service in ("links", "stock"):
            exercise(browser, service, Path(folder))
        browser.close()
