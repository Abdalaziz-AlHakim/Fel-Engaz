"""Automated Browser UI Agent for Fel-Engaz (Playwright + Real Headless Chrome).

Exercises the live site like a real user:
- Page load & render timing (DOMContentLoaded + load)
- War-Room splash screen & Escape dismissal
- 3-Theme switching (Obsidian -> Daylight -> Crimson Neon) & persistence
- Abo Seree3 mascot interaction (bubble open, tip cycler, tactical checklist)
- End-to-end Login -> Setup -> Duel (Quick Fill + Turn 1) -> Results -> Progress -> Leaderboard
- WCAG 2.1 AA checks (landmarks, skip link, keyboard focus, form labels)
- Mobile (390x844) responsiveness & <640px mascot hiding
"""

import os
import sys
import time
from playwright.sync_api import sync_playwright

BASE_URL = os.environ.get(
    "FEL_ENGAZ_URL", "http://fel-engaz-alb-171198445.eu-north-1.elb.amazonaws.com"
).rstrip("/")


def check_wcag_labels(page, route_name):
    missing = page.evaluate(
        """() => {
        const els = Array.from(document.querySelectorAll('input:not([type="hidden"]), textarea, select'));
        const bad = [];
        for (const el of els) {
            const id = el.getAttribute('id');
            const hasFor = id && document.querySelector(`label[for="${id}"]`);
            const hasWrap = el.closest('label');
            const hasAria = el.getAttribute('aria-label') || el.getAttribute('aria-labelledby');
            if (!hasFor && !hasWrap && !hasAria) {
                bad.push(el.tagName + '[name=' + (el.getAttribute('name') || '') + ']');
            }
        }
        return bad;
    }"""
    )
    return missing


def main():
    results = []
    console_errors = []

    def record(name, passed, detail=""):
        results.append((name, passed, detail))
        status = "PASS" if passed else "FAIL"
        print(f"{status} | {name} | {detail}")

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        page.on("pageerror", lambda err: console_errors.append(str(err)))

        # 1. Lobby load & timing
        t0 = time.perf_counter()
        resp = page.goto(f"{BASE_URL}/", wait_until="networkidle", timeout=30000)
        load_ms = int((time.perf_counter() - t0) * 1000)
        record("Desktop GET /", resp.status == 200, f"HTTP {resp.status}, load={load_ms}ms")

        # 2. War-Room Splash & Escape dismissal
        splash_vis = page.locator("#fel-splash").is_visible()
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
        splash_hidden = "splash-hidden" in (page.locator("#fel-splash").get_attribute("class") or "")
        record("Splash Appears & Esc Dismisses", splash_vis and splash_hidden, f"visible={splash_vis}, hidden_after_esc={splash_hidden}")

        # 3. WCAG landmarks & skip link keyboard focus
        has_landmarks = page.evaluate(
            """() => Boolean(
                document.querySelector('header') &&
                document.querySelector('nav[aria-label]') &&
                document.querySelector('main#main-content') &&
                document.querySelector('footer') &&
                document.querySelector('a.skip-link[href="#main-content"]')
            )"""
        )
        page.keyboard.press("Tab")
        focused_cls = page.evaluate("() => document.activeElement ? document.activeElement.className : ''")
        record("WCAG Landmarks & Skip-Link Tab", has_landmarks and "skip-link" in focused_cls, f"landmarks={has_landmarks}, first_tab={focused_cls!r}")

        # 4. 3-Theme switching (Obsidian -> Daylight -> Crimson Neon + persistence)
        btn = page.locator("#theme-toggle-btn")
        btn.click()
        t_light = page.evaluate("() => document.documentElement.getAttribute('data-theme')")
        btn.click()
        t_crimson = page.evaluate("() => document.documentElement.getAttribute('data-theme')")
        page.reload(wait_until="networkidle")
        t_persisted = page.evaluate("() => document.documentElement.getAttribute('data-theme')")
        record(
            "3-Theme Switcher & Crimson Neon Persistence",
            t_light == "light" and t_crimson == "crimson-neon" and t_persisted == "crimson-neon",
            f"light={t_light}, crimson={t_crimson}, persisted={t_persisted}",
        )

        # 5. Abo Seree3 mascot interaction (open bubble, tip cycler, tactical checklist)
        abo_vis = page.locator("#abo-seree3").is_visible()
        page.locator("#abo-seree3-avatar").click()
        page.wait_for_timeout(200)
        tip1 = page.locator("#abo-seree3-tip").inner_text()
        page.locator("#abo-seree3-bubble button", has_text="Next tip").click()
        tip2 = page.locator("#abo-seree3-tip").inner_text()
        page.locator("#abo-checklist-btn").click()
        chk_expanded = page.locator("#abo-checklist-btn").get_attribute("aria-expanded")
        record(
            "Abo Seree3 Mascot Interaction",
            abo_vis and tip1 != tip2 and chk_expanded == "true",
            f"visible={abo_vis}, tip_cycled={tip1 != tip2}, checklist_open={chk_expanded}",
        )

        # 6. Login -> Setup -> Duel (Quick Fill + Turn 1) -> Results -> Progress -> Leaderboard
        page.goto(f"{BASE_URL}/login", wait_until="networkidle")
        login_labels = check_wcag_labels(page, "/login")
        page.locator("form[action='/login/demo'] button[type='submit']").first.click()
        page.wait_for_load_state("networkidle")
        signed_in = page.locator("form[action='/logout']").is_visible()
        record("Demo Login Flow & /login WCAG Labels", signed_in and not login_labels, f"signed_in={signed_in}, missing_labels={login_labels}")

        page.goto(f"{BASE_URL}/setup/cloud-analytics-vendor", wait_until="networkidle")
        setup_labels = check_wcag_labels(page, "/setup")
        page.locator("form[action='/setup/cloud-analytics-vendor'] button[type='submit']").click()
        page.wait_for_load_state("networkidle")
        in_duel = "/duel/" in page.url
        record("Setup -> Launch Duel & /setup WCAG Labels", in_duel and not setup_labels, f"url={page.url}, missing_labels={setup_labels}")

        # Quick fill & submit Turn 1
        page.locator("button", has_text="Balanced Compromise").click()
        t_turn = time.perf_counter()
        page.locator("form[action$='/submit'] button[type='submit']").click()
        page.wait_for_load_state("networkidle", timeout=40000)
        turn_ms = int((time.perf_counter() - t_turn) * 1000)
        has_reply = page.locator("text=Latest Counterparty Response").is_visible()
        record("Duel Turn 1 (Quick Fill -> SageMaker + Groq)", has_reply, f"turn_roundtrip={turn_ms}ms")

        # Results page analytics & charts
        page.locator("a", has_text="Close Deal & Scorecard").first.click()
        page.wait_for_load_state("networkidle")
        has_charts = page.locator("#radarChart").is_visible() and page.locator("#riskChart").is_visible()
        has_grade = page.locator("text=Overall Grade").is_visible()
        record("Results Scorecard & Theme-Aware Charts", has_charts and has_grade, f"url={page.url}")

        # Progress page
        page.goto(f"{BASE_URL}/progress", wait_until="networkidle")
        prog_ok = page.locator("text=Avg Mastery").is_visible() and page.locator("#masteryChart").is_visible()
        record("Progress Analytics & Mastery Chart", prog_ok, "Avg Mastery KPI + chart visible")

        # Leaderboard page & WCAG labels
        page.goto(f"{BASE_URL}/leaderboard", wait_until="networkidle")
        lb_labels = check_wcag_labels(page, "/leaderboard")
        lb_ok = page.locator("text=Top Score").is_visible() and not lb_labels
        record("Leaderboard KPI Strip & WCAG Labels", lb_ok, f"missing_labels={lb_labels}")

        # 7. Mobile (390x844) responsiveness & Abo Seree3 hidden < 640px
        mob_ctx = browser.new_context(viewport={"width": 390, "height": 844})
        mob = mob_ctx.new_page()
        mob.goto(f"{BASE_URL}/", wait_until="networkidle")
        mob.keyboard.press("Escape")
        overflow = mob.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
        abo_hidden_mob = not mob.locator("#abo-seree3").is_visible()
        record("Mobile (390x844) Overflow & Abo Seree3 Hidden", overflow <= 2 and abo_hidden_mob, f"overflow_px={overflow}, abo_hidden={abo_hidden_mob}")

        mob_ctx.close()
        context.close()
        browser.close()

    record("Zero Uncaught JS Page Errors", len(console_errors) == 0, f"errors={console_errors}")
    failed = [r for r in results if not r[1]]
    print(f"\nSUMMARY: {len(results) - len(failed)}/{len(results)} checks passed.")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
