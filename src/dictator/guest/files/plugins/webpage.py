#!/usr/bin/env python3
import argparse
import json
import os
import sys

from playwright.sync_api import sync_playwright


def main():
    parser = argparse.ArgumentParser(prog="webpage", description="Open a page in headless Chromium after its JavaScript runs.")
    parser.add_argument("url")
    parser.add_argument("--text", action="store_true", help="print the page's visible text (the default)")
    parser.add_argument("--links", action="store_true", help="print the page's links as JSON")
    parser.add_argument("--html", metavar="PATH", help="save the rendered HTML")
    parser.add_argument("--screenshot", metavar="PATH", help="save a PNG screenshot")
    parser.add_argument("--full", action="store_true", help="screenshot the whole page, not just the first screen")
    parser.add_argument("--pdf", metavar="PATH", help="save the page as a PDF")
    parser.add_argument("--wait", type=int, default=1500, help="extra milliseconds to wait after loading")
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=900)
    parser.add_argument("--mobile", action="store_true", help="open it as a phone")
    arguments = parser.parse_args()
    url = arguments.url if "://" in arguments.url else "https://" + arguments.url
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path="/usr/bin/chromium", args=["--disable-dev-shm-usage"])
        options = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True, "device_scale_factor": 3} if arguments.mobile else {"viewport": {"width": arguments.width, "height": arguments.height}}
        page = browser.new_context(**options).new_page()
        try:
            page.goto(url, wait_until="networkidle", timeout=45000)
        except Exception:
            page.goto(url, wait_until="load", timeout=45000)
        page.wait_for_timeout(arguments.wait)
        if arguments.html:
            with open(os.path.expanduser(arguments.html), "w") as handle:
                handle.write(page.content())
            print(arguments.html)
        if arguments.screenshot:
            page.screenshot(path=os.path.expanduser(arguments.screenshot), full_page=arguments.full)
            print(arguments.screenshot)
        if arguments.pdf:
            page.pdf(path=os.path.expanduser(arguments.pdf), print_background=True)
            print(arguments.pdf)
        if arguments.links:
            links = page.eval_on_selector_all("a[href]", "items => items.map(a => ({text: a.innerText.trim().slice(0, 120), href: a.href}))")
            print(json.dumps(links, ensure_ascii=False, indent=1))
        if arguments.text or not (arguments.html or arguments.screenshot or arguments.pdf or arguments.links):
            print(page.title())
            print(page.inner_text("body"))
        browser.close()


if __name__ == "__main__":
    main()
