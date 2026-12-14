"""Optional headless UI acceptance test. Run outside the pinned CAD environment."""

import argparse
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def check_vision_panel(page):
    """Separate UI fixture for escaping and missing values. No participant runs."""
    from playwright.sync_api import expect

    panel = page.locator("#visionStatus")
    expect(panel).to_be_empty()
    upload = page.locator("#visionFile")
    file = {"name": "report.json", "mimeType": "application/json"}
    upload.set_input_files({**file, "buffer": b'{"a":1,"a":2}'})
    expect(panel).to_contain_text("Vision report could not be verified")

    def replay_fixture(route):
        assert route.request.post_data_json == {
            "op": "vision-comparison",
            "text": '{"fixture":1.0}',
        }
        row = dict(
            provider="local",
            transport="ollama",
            model="<i>fixture</i>",
            completed=2,
            total=3,
            missing=1,
            failed=0,
            invalid=0,
            correct=9,
            fields=21,
            missed=2,
            false_positives=1,
            unknown=0,
            median_seconds=None,
            peak_rss_mib=100,
            rss_samples=1,
            cost_usd=0.000001,
            paired_fields=14,
            comparable=False,
            gains=["plate-a/width"],
            regressions=["<i>fixture</i>"],
            passed=False,
        )
        route.fulfill(
            json=dict(status="incomplete", providers=[row], notes=["<img src=x>"])
        )

    page.route("**/api", replay_fixture, times=1)
    upload.set_input_files({**file, "buffer": b'{"fixture":1.0}'})
    for expected in (
        "Offline replay · Incomplete",
        "1 missing",
        "memory sampled for 1 of 3 attempts",
        "Unavailable",
        "0.000001",
        "<i>fixture</i>",
        "<img src=x>",
    ):
        expect(panel).to_contain_text(expected)
    panel.get_by_text("Paired fields against Codex").click()
    expect(panel).to_contain_text("plate-a/width")
    expect(panel.locator("img, i")).to_have_count(0)
    expect(page.locator("#runSelect")).to_have_count(0)


def check_key_panel(page):
    """Use synthetic browser fixtures only. The server remains in demo mode."""
    from playwright.sync_api import expect

    page.click('[data-tab="aiSettings"]')
    expect(page.locator("#aiConfig")).to_contain_text("demo uses offline commands")
    page.click("#manageKeys")
    expect(page.locator("#keyStore")).to_contain_text("disabled in the demo")
    expect(page.locator("#newKey")).to_have_count(0)
    secret = "disposable-synthetic-example"
    calls = []
    settings = {
        "provider": "offline",
        "providers": [
            dict(
                id="openai",
                name="OpenAI",
                ready=True,
                remote=True,
                model="example-a",
                models=["example-a", "example-b"],
                routes={},
                detail="Example provider.",
            )
        ],
    }

    def fixture(route):
        q = route.request.post_data_json
        if q["op"] == "dashboard":
            data = route.fetch().json()
            route.fulfill(json={**data, "demo": False})
            return
        if q["op"] == "ai-settings":
            if q["action"] == "save":
                assert q == dict(
                    op="ai-settings",
                    action="save",
                    provider="openai",
                    model="example-b",
                )
                settings["provider"] = q["provider"]
                settings["providers"][0]["model"] = q["model"]
            elif q["action"] == "reset":
                settings["provider"] = "offline"
                settings["providers"][0]["model"] = "example-a"
            else:
                assert q["action"] == "get"
            route.fulfill(json=settings)
            return
        if q["op"] != "api-keys":
            route.continue_()
            return
        action = q["action"]
        calls.append(action)
        if action == "list":
            route.fulfill(
                json={
                    "store": "Test credential store",
                    "providers": [
                        dict(
                            provider="openai",
                            name="OpenAI",
                            host="api.openai.com",
                            saved=False,
                        )
                    ],
                }
            )
        else:
            assert q["provider"] == "openai"
            if action == "set":
                assert q["key"] == secret
            else:
                assert "key" not in q
            route.fulfill(
                json=dict(
                    saved=action == "set",
                    passed=True,
                    message="Synthetic check complete",
                )
            )

    page.route("**/api", fixture)
    page.click("#reload")
    page.click("#set-openai")
    field = page.locator("#newKey")
    expect(field).to_have_attribute("type", "password")
    field.fill(secret)
    page.keyboard.press("Escape")
    expect(field).to_have_value("")
    page.click("#set-openai")
    field.fill(secret)
    page.click("#saveKey")
    expect(field).to_have_value("")
    page.click("#test-openai")
    expect(page.locator(".keyResult")).to_have_text("Synthetic check complete")
    page.click("#set-openai")
    expect(field).to_have_value("")
    field.fill(secret)
    page.click("#saveKey")
    expect(page.locator(".keyResult")).to_contain_text("Saved locally")
    page.click("#remove-openai")
    expect(page.locator(".keyResult")).to_have_text("Local copy removed.")
    assert calls == ["list", "set", "test", "set", "remove"]
    assert secret not in page.content()
    assert secret not in page.evaluate("JSON.stringify([localStorage,sessionStorage])")
    page.click("#chooseAI")
    expect(page.locator("#plannerModel")).to_be_disabled()
    page.select_option("#planner", "openai")
    page.select_option("#plannerModel", "example-b")
    page.click("#saveAI")
    expect(page.locator("#settingsResult")).to_contain_text("Saved.")
    expect(page.locator("#aiConfig strong")).to_have_text("OpenAI / example-b")
    page.click("#resetAI")
    expect(page.locator("#planner")).to_have_value("offline")
    assert calls == ["list", "set", "test", "set", "remove"]
    page.unroute("**/api", fixture)


def exercise(page, url):
    from playwright.sync_api import expect

    page.set_default_timeout(60000)
    expect.set_options(timeout=60000)
    errors = []
    page.on("pageerror", lambda error: errors.append(error.name))
    page.on("dialog", lambda dialog: dialog.accept())
    page.goto(url)
    click = page.click

    def nav(key):
        click(f'[data-tab="{key}"]')

    def contains(selector, text):
        expect(page.locator(selector)).to_contain_text(text)

    expect(page.locator(".card")).to_have_count(6)
    click('[data-name="mounting-plate"]')
    page.wait_for_selector("#object canvas")
    page.fill("#question", "machine recommend render")
    page.press("#question", "Enter")
    contains("#thread", "Open Fleet to check resource estimates")
    page.fill("#question", "set width to 88")
    page.press("#question", "Enter")
    contains("#preview", "Preview ready")
    contains("#size", "88 × 50 × 5")
    click("#save")
    contains(".minor", "Revision 3")
    nav("history")
    page.wait_for_selector("#comparison .compare")
    click("#restore")
    contains("#comparison", "Current · Revision 4")
    nav("materials")
    click("#estimate")
    contains("#budget", "M4")
    nav("manufacturing")
    click("#init")
    click("#run")
    contains("#result", "Verified files")
    with page.expect_download() as package:
        click("#zip")
    assert package.value.path().read_bytes()[:2] == b"PK"
    nav("engineering")
    click("#validate")
    contains("#validation", "Current")
    click("#init")
    click("#run")
    contains("#result", "Verified files")
    expect(page.locator("#independentReview")).to_be_empty()
    click("#inspectReview")
    contains("#independentReview", "Demo mode skips provider discovery")
    contains("#independentReview", "No independent review has been recorded")

    # Exercise untrusted text without creating a review or calling a model.
    def synthetic_review(route):
        assert route.request.post_data_json["op"] == "ai-review"
        row = dict(
            field="width",
            observed_mm=82.012345,
            finding="conflict",
            evidence="<img src=x> check sheet 1",
        )
        route.fulfill(
            json={
                "providers": [dict(id="<i>fixture</i>", detected=True, mode="manual")],
                "review": dict(
                    state="current",
                    attempts=2,
                    disagreements=["width"],
                    reports=[dict(provider="fixture", observations=[row])],
                ),
            }
        )

    page.route("**/api", synthetic_review, times=1)
    click("#inspectReview")
    contains("#independentReview", "Reviewers disagree on width")
    contains("#independentReview", "82.012345")
    contains("#independentReview", "<img src=x> check sheet 1")
    expect(page.locator("#independentReview :is(img, i)")).to_have_count(0)
    nav("design")
    click("#addIntent")
    page.select_option(".intentRow select", "step.x_mm")
    page.fill(".intentRow input", "92")
    click("#writeIntent")
    contains("#intent", "0 / 1 requirements met")
    page.fill('input[data-key="dimensions.width_mm"]', "90")
    contains("#preview", "Correction required")
    expect(page.locator("#save")).to_be_disabled()
    click("#revert")
    click("#suggest")
    page.check('.allowed input[value="dimensions.width_mm"]')
    click("#solve")
    contains("#preview", "Preview ready")
    contains("#intent", "1 / 1 requirements met")
    contains("#size", "92 × 50 × 5")
    click("#save")
    contains(".minor", "Revision 5")
    nav("skills")
    click('input[value="review"]')
    nav("fleet")
    expect(page.locator("#queueStatus")).to_be_empty()
    click("#refreshJobs")
    contains("#queueStatus", "No demo jobs")
    expect(page.locator("#queueStatus table")).to_have_count(0)
    click("#inspectHardware")
    contains("#hardwareStatus", "Stock Blender")
    contains("#hardwareStatus", "RAM available / total")
    contains("#hardwareStatus", "Cycles device")
    status = page.locator("#capabilityStatus")
    expect(status).to_be_empty()
    page.select_option("#jobTask", "simulation")
    page.fill('#jobNeeds [name="ram_mib"]', "1024")
    page.fill('#jobNeeds [name="disk_mib"]', "512")
    click("#checkCapacity")
    contains("#capabilityStatus", "Suggested parallel jobs")
    contains("#capabilityStatus", "Render history")
    contains("#capabilityStatus", "Available resources")
    contains(
        "#capabilityStatus",
        "machine recommend simulation --ram-mib 1024 --disk-mib 512",
    )
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.set_viewport_size({"width": 1280, "height": 720})
    page.select_option("#jobTask", "render")
    expect(status).to_be_empty()
    click("#scan")
    with page.expect_download() as report:
        click("#report0")
    portable = report.value.path().read_bytes()
    private = {
        "resources",
        "benchmarks",
        "recommend",
        "inventory",
        "capabilities",
        "jobs",
    }
    assert private.isdisjoint(json.loads(portable))
    page.locator("#import").set_input_files(
        {
            "name": "station.json",
            "mimeType": "application/json",
            "buffer": portable,
        }
    )
    contains("#stations", "match")
    nav("benchmarks")
    check_vision_panel(page)
    with page.expect_download() as pack:
        click("#pack")
    assert pack.value.path().read_bytes()[:2] == b"PK"
    click("#control")
    contains("#benchmarkResult", "70 / 70")
    with page.expect_download() as trial:
        click("#saveBench")
    click("#clearBench")
    expect(page.locator("#runSelect")).to_have_count(0)
    page.locator("#entry").set_input_files(
        {
            "name": "result.json",
            "mimeType": "application/json",
            "buffer": trial.value.path().read_bytes(),
        }
    )
    contains("#benchmarkResult", "6 / 6")
    nav("drawings")
    page.select_option("#switch", "garden-shed")
    page.select_option("#document", "drawings.pdf")
    contains("#page", "Sheet 1 of")
    click("#next")
    contains("#page", "Sheet 2 of")
    nav("design")
    click("#frame")
    contains("#frame", "Show shell")
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    click("#create")
    page.fill("#projectName", "test-part")
    click("dialog .primary")
    contains("h1", "Test part")
    page.set_viewport_size({"width": 1260, "height": 900})
    check_key_panel(page)
    assert not errors, errors


def serve():
    import threading

    from workshop import machine
    from workshop.app import Server, Session

    machine.apply(
        machine.load()
    )  # Mirror the normal CLI startup before checking tools.
    session = Session(Path(sys.argv[1]), machine.defaults(), demo=True)
    session.populate()
    with Server(session) as server:
        print("http://" + server.host + "/#" + session.secret, flush=True)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            sys.stdin.readline()
        finally:
            server.shutdown()
            thread.join()


def main():
    import subprocess

    from playwright.sync_api import sync_playwright

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", help="path to a compatible Chromium executable")
    args = parser.parse_args()
    python = (
        ROOT
        / ".cad/venv"
        / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    )
    # Run the server using the checkout's pinned Python. The context manager
    # cleans up demo projects even after browser failures.
    with (
        TemporaryDirectory() as tmp,
        subprocess.Popen(
            [
                str(python),
                "-Es",
                "-c",
                "from integrations.app_check import serve; serve()",
                tmp,
            ],
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        ) as server,
    ):
        try:
            url = server.stdout.readline().strip()
            if not url.startswith("http://127.0.0.1:"):
                raise RuntimeError("Demo failed to start")
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=args.chromium)
                try:
                    exercise(browser.new_page(), url)
                finally:
                    browser.close()
        finally:
            server.stdin.close()
    print("Application walkthrough passed.")


if __name__ == "__main__":
    main()
