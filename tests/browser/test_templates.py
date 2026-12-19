"""The custom template editor on the Settings page: start from a template, preview, save, download, import."""


def bg(page):
    return page.evaluate("getComputedStyle(document.body).backgroundColor")


def test_a_custom_template_starts_from_the_current_one_and_previews_live(app, watched, tmp_path):
    w = watched(accept_downloads=True)
    page = w.page
    page.goto(app.url + "/settings#apparence", wait_until="networkidle")
    page.click("#apparence summary")
    page.click("#templateFrom")
    page.wait_for_function("document.getElementById('templateCss').value.includes('--hs-')")
    assert page.input_value("#templateName") == "Console (2)"
    assert page.inner_text("#templateWarn") == ""  # the shipped CSS is current (it uses .u-sr)
    shipped = bg(page)
    page.fill("#templateCss", page.input_value("#templateCss") + "\nbody.hs-page { background: rgb(1, 2, 3); }")
    assert bg(page) == "rgb(1, 2, 3)"  # the page shows it while it is written
    page.click("#templateRevert")  # the shipped stylesheet loads again
    page.wait_for_function("(s) => getComputedStyle(document.body).backgroundColor === s", arg=shipped)
    page.fill("#templateCss", "body.hs-page { background: rgb(1, 2, 3); }")
    page.fill("#templateName", "Mine")
    page.click("#templateCreate")
    page.reload(wait_until="networkidle")
    assert bg(page) == "rgb(1, 2, 3)"  # saved and chosen
    assert page.locator("#templateChoices [aria-checked='true']").inner_text().strip() == "Mine"
    page.click("#apparence summary")
    with page.expect_download() as d:
        page.click("#templateExport")
    assert d.value.suggested_filename == "Mine.css"
    old = tmp_path / "Old look.css"
    old.write_text("body.use-page .u-stage { border: 0; }")
    page.set_input_files("#templateImport", str(old))
    page.wait_for_function("document.getElementById('templateName').value === 'Old look'")  # read asynchronously
    assert page.inner_text("#templateWarn") != ""  # written for the page before its redesign
    assert w.problems == []
