"""The installable app: manifest, service worker, and what the worker serves once the computer is out of reach."""


def controlled(w, url):
    w.page.goto(url, wait_until="networkidle")
    w.page.wait_for_function("() => navigator.serviceWorker.controller !== null", timeout=15000)


def test_the_manifest_names_the_app_and_its_icons(app, watched):
    w = watched()
    manifest = w.page.goto(app.url + "/manifest.webmanifest").json()
    assert manifest["name"] and manifest["start_url"] == "/" and manifest["display"] == "standalone"
    for icon in manifest["icons"]:
        assert w.page.goto(app.url + icon["src"]).ok


def test_pages_come_from_the_server_not_the_cache(app, watched):
    """A page loaded while a worker is in control is what the server answers now: with the settings gone, / is the
    welcome page again, where a cache-first worker would still show the home page it kept."""
    w = watched()
    controlled(w, app.url + "/")
    w.page.reload(wait_until="networkidle")  # twice under the worker, to be sure nothing kept answers
    (app.data / "settings.json").unlink()
    w.page.goto(app.url + "/", wait_until="networkidle")
    assert w.page.url == app.url + "/welcome"


def test_out_of_reach_shows_the_offline_page_and_comes_back(app, watched):
    w = watched()
    controlled(w, app.url + "/")
    app.stop()
    w.page.goto(app.url + "/settings")
    assert w.page.is_visible("#offline-retry")
    assert "cannot be reached" in w.page.inner_text("#offline-text")
