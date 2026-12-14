"""Optional browser checks. Run from the project root with Playwright installed."""

import os
from pathlib import Path
import sys
import tempfile
import time
from contextlib import closing
from threading import Thread

from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
state = tempfile.TemporaryDirectory()
os.environ.update(DATA_DIR=state.name, RENDER="false", APP_ENV="test", TRUST_PROXY="0",
                  JWT_SECRET_KEY="isolated-browser-test-0123456789abcdef")
import app as server


def check(browser, options, base, engine):
    permissions = ["geolocation", "camera"] if engine == "chromium" else ["geolocation"]
    context = browser.new_context(**options, geolocation={"latitude": 19, "longitude": 77},
                                  permissions=permissions)
    errors, uploads = [], []
    context.on("page", lambda p: p.on("pageerror", lambda exc: errors.append(str(exc))))
    context.on("request", lambda req: uploads.append(req.url) if req.method == "POST" else None)
    # No real location data or third-party requests during test runs.
    context.route("https://**/*", lambda route: route.abort())
    page = context.new_page()
    page.set_default_timeout(15000)
    page.goto(base + "/register")
    name = "Synthetic station " + engine
    password = "browser-test-only"
    for field, value in [("name", name), ("pass", password), ("pass2", password),
                         ("lat", "19"), ("lng", "77")]:
        page.fill("#reg-" + field, value)
    page.click("#reg-btn")
    page.click("#reg-success a")
    page.fill("#login-name", name)
    page.fill("#login-pass", password)
    page.click("#login-btn")
    page.wait_for_selector("#practice-notice")
    station = page
    page = context.new_page()
    page.set_default_timeout(15000)
    page.goto(base + "/?practice=1")
    assert page.locator(".emergency a").evaluate_all("links => links.map(a => a.href)") == ["tel:112", "tel:101"]
    page.click("#btn-detect")
    expect(page.locator("#manual-lat")).to_have_value("19.000000")
    if engine == "chromium":
        page.click('[data-click="startCitizenCamera"]')
        page.click("#btn-capture")
        page.wait_for_selector("#snap-img")
        page.click("#retake")
        page.click("#btn-capture")
        page.wait_for_selector("#snap-img")
    else:
        page.set_input_files("#file-input", "static/icons/icon-192.png")
        page.wait_for_selector("#snap-img")
    assert not any("/api/analyze-media" in url for url in uploads)
    page.click("#btn-report")
    page.wait_for_selector("#success-screen[open]")
    assert sum(url.endswith("/api/practice-reports") for url in uploads) == 1
    station.locator(".report-item").first.click()
    station.wait_for_selector("img.detail-image")
    station.locator("img.detail-image").evaluate("image => image.decode()")
    station.select_option('[name="water"]', "Confirmed")
    for field, value in dict(flow_lpm=101, duration_min=11, tank_l=611, points=3, units_per_point=2).items():
        station.fill(f'[name="{field}"]', str(value))
    expect(station.locator("#plan-summary")).to_contain_text("1,223 L")
    assert station.locator("#plan-summary strong").all_text_contents() == ["6", "3", "1,223 L"]
    station.click("#assessment button")
    station.wait_for_selector(".toast-success")
    station.reload(wait_until="domcontentloaded")
    station.locator(".report-item").first.click()
    assert station.locator("#plan-summary strong").all_text_contents() == ["6", "3", "1,223 L"]
    station.select_option('[name="water"]', "Excluded")
    expect(station.locator("#plan-summary")).to_contain_text("Excluded")
    assert station.locator("#water-plan").is_hidden()
    for width in (320, 390, 768, 1366):
        station.set_viewport_size(dict(width=width, height=780))
        assert station.evaluate("document.documentElement.scrollWidth <= innerWidth"), (engine, width)
    page.click('[data-click="reportAnother"]')
    page.click(".manual-location summary")
    page.fill("#manual-lat", "19.15")
    page.fill("#manual-lng", "77")
    page.set_input_files("#file-input", dict(name="bad.jpg", mimeType="image/jpeg", buffer=b"broken"))
    page.click("#btn-report")
    page.wait_for_selector("#report-error")
    page.click('[data-click="clearSelectedMedia"]')
    page.click("#btn-report")
    page.wait_for_selector("#success-screen[open]")
    page.click('[data-click="reportAnother"]')
    if engine == "chromium":
        page.click("#btn-detect")
        expect(page.locator("#manual-lat")).to_have_value("19.000000")
        page.click('[data-click="startCitizenCamera"]')
        page.click("#btn-rec-start")
        expect(page.locator("#rec-dot")).to_have_text("Recording", timeout=8000)
        page.wait_for_timeout(1200)
        page.click("#btn-rec-stop")
        page.wait_for_selector("#snap-vid")
        page.click("#btn-report")
        page.wait_for_selector("#success-screen[open]")
        assert any(row["video_url"] for row in context.request.get(base + "/api/reports").json())
        page.click('[data-click="reportAnother"]')
    page.evaluate("""Object.defineProperty(navigator, 'mediaDevices', {
      value: {getUserMedia: () => Promise.reject(new Error('denied'))}
    })""")
    page.click('[data-click="startCitizenCamera"]')
    page.wait_for_selector("#native-fallback")
    page.set_input_files("#native-camera", "static/icons/icon-192.png")
    page.wait_for_selector("#snap-img")
    assert not errors, errors
    context.close()
    print(engine, "passed", flush=True)


if __name__ == "__main__":
    # Exercise the hosted approval policy on loopback, without a TLS proxy.
    server.DEPLOYED = True
    httpd = make_server("127.0.0.1", 0, server.app, threaded=True)
    Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as playwright:
            for engine, device in (("chromium", "Pixel 7"), ("webkit", "iPhone 14")):
                args = {"channel": "chrome", "args": ["--use-fake-device-for-media-stream",
                                                     "--use-fake-ui-for-media-stream"]} if engine == "chromium" else {}
                browser = getattr(playwright, engine).launch(**args)
                try:
                    check(browser, playwright.devices[device], f"http://127.0.0.1:{httpd.server_port}", engine)
                finally:
                    browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()
        # End streaming requests before Windows releases the temporary database.
        with closing(server.connect_db()) as db:
            db.execute("UPDATE fire_offices SET session_version=session_version+1")
            db.commit()
        time.sleep(1)
        state.cleanup()
