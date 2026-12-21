/**
 * Choreographed 1920x1080 Commercial Walkthrough Recorder for Fel-Engaz
 * Target: http://fel-engaz-alb-171198445.eu-north-1.elb.amazonaws.com
 * Output: demo-video/videos/fel-engaz-demo-1080p.webm
 */

const fs = require("fs");
const path = require("path");
const { chromium } = require("playwright-core");

const BASE_URL =
  process.env.FEL_ENGAZ_URL ||
  "http://fel-engaz-alb-171198445.eu-north-1.elb.amazonaws.com";
const VIDEO_DIR = path.join(__dirname, "videos");
const FINAL_VIDEO = path.join(VIDEO_DIR, "fel-engaz-demo-1080p.webm");

async function smoothScroll(page, y) {
  await page.evaluate(
    (top) => window.scrollTo({ top, behavior: "smooth" }),
    y
  );
  await page.waitForTimeout(900);
}

async function run() {
  fs.mkdirSync(VIDEO_DIR, { recursive: true });
  const startWall = Date.now();

  console.log("Launching headless Chrome at 1920x1080...");
  const browser = await chromium.launch({
    channel: "chrome",
    headless: true,
  });

  const context = await browser.newContext({
    viewport: { width: 1920, height: 1080 },
    recordVideo: {
      dir: VIDEO_DIR,
      size: { width: 1920, height: 1080 },
    },
  });

  const page = await context.newPage();
  const video = page.video();

  try {
    // -----------------------------------------------------------------------
    // SCENE 1: War-Room Splash Screen & Deal Lobby (/) + 3-Theme Showcase
    // -----------------------------------------------------------------------
    console.log("Scene 1: Splash Screen & Deal Lobby...");
    await page.goto(`${BASE_URL}/`, { waitUntil: "networkidle", timeout: 30000 });
    // Let the ~3.05s cinematic War-Room splash play out naturally
    await page.waitForTimeout(3600);

    // Pause on Lobby hero & Platform Telemetry
    await page.waitForTimeout(1400);
    await smoothScroll(page, 260);
    await page.waitForTimeout(1200);
    await smoothScroll(page, 0);

    // Theme showcase: Obsidian -> Daylight -> Crimson Neon -> Obsidian
    const themeBtn = page.locator("#theme-toggle-btn");
    await themeBtn.click(); // Daylight
    await page.waitForTimeout(1500);
    await themeBtn.click(); // Crimson Red Light-Line Neon
    await page.waitForTimeout(1800);
    await themeBtn.click(); // Back to Obsidian
    await page.waitForTimeout(1200);

    // -----------------------------------------------------------------------
    // SCENE 2: Abo Seree3 Walking Mascot Interaction
    // -----------------------------------------------------------------------
    console.log("Scene 2: Abo Seree3 Mascot...");
    const aboAvatar = page.locator("#abo-seree3-avatar");
    if (await aboAvatar.isVisible()) {
      await aboAvatar.hover();
      await page.waitForTimeout(900);
      await aboAvatar.click();
      await page.waitForTimeout(1200);
      const chkBtn = page.locator("#abo-checklist-btn");
      if (await chkBtn.isVisible()) {
        await chkBtn.click();
        await page.waitForTimeout(1600);
      }
      // Close bubble cleanly
      await page.mouse.click(40, 200);
      await page.waitForTimeout(600);
    }

    // -----------------------------------------------------------------------
    // SCENE 3: Auth (One-Click Demo Login) & Role/Guardrail Setup
    // -----------------------------------------------------------------------
    console.log("Scene 3: Login & Scenario Setup...");
    await page.goto(`${BASE_URL}/login`, { waitUntil: "networkidle" });
    await page.waitForTimeout(1400);
    await page
      .locator("form[action='/login/demo'] button[type='submit']")
      .first()
      .click();
    await page.waitForLoadState("networkidle");
    await page.waitForTimeout(1000);

    await page.goto(`${BASE_URL}/setup/cloud-analytics-vendor`, {
      waitUntil: "networkidle",
    });
    await page.waitForTimeout(1400);
    await smoothScroll(page, 240);
    await page.waitForTimeout(1200);
    await smoothScroll(page, 0);

    // Launch fresh Solo Duel
    await page
      .locator("form[action='/setup/cloud-analytics-vendor'] button[type='submit']")
      .click();
    await page.waitForLoadState("networkidle");
    await page.waitForTimeout(1300);

    // -----------------------------------------------------------------------
    // SCENE 4: Live Negotiation — Turn 1 (Aggressive) & Turn 2 (Balanced)
    // -----------------------------------------------------------------------
    console.log("Scene 4a: Turn 1 (Aggressive Demand)...");
    await page.locator("button", { hasText: "Aggressive Demand" }).click();
    await page.waitForTimeout(1100);
    await page.locator("form[action$='/submit'] button[type='submit']").click();
    await page.waitForLoadState("networkidle", { timeout: 45000 });
    await page.waitForTimeout(2000);
    await smoothScroll(page, 420);
    await page.waitForTimeout(2200);
    await smoothScroll(page, 0);
    await page.waitForTimeout(800);

    console.log("Scene 4b: Turn 2 (Balanced Compromise)...");
    await page.locator("button", { hasText: "Balanced Compromise" }).click();
    await page.waitForTimeout(1100);
    await page.locator("form[action$='/submit'] button[type='submit']").click();
    await page.waitForLoadState("networkidle", { timeout: 45000 });
    await page.waitForTimeout(2200);
    await smoothScroll(page, 420);
    await page.waitForTimeout(2200);
    await smoothScroll(page, 0);
    await page.waitForTimeout(800);

    // -----------------------------------------------------------------------
    // SCENE 5: Executive Scorecard & Theme-Aware Charts (/results/{id})
    // -----------------------------------------------------------------------
    console.log("Scene 5: Executive Scorecard...");
    await page
      .locator("a", { hasText: "Close Deal & Scorecard" })
      .first()
      .click();
    await page.waitForLoadState("networkidle");
    await page.waitForTimeout(2000);
    await smoothScroll(page, 460);
    await page.waitForTimeout(2200);
    await smoothScroll(page, 920);
    await page.waitForTimeout(1800);

    // -----------------------------------------------------------------------
    // SCENE 6: Blind-Spot Drills (/progress) & Leaderboard (/leaderboard)
    // -----------------------------------------------------------------------
    console.log("Scene 6: Progress & Leaderboard...");
    await page.goto(`${BASE_URL}/progress`, { waitUntil: "networkidle" });
    await page.waitForTimeout(2000);
    await smoothScroll(page, 220);
    await page.waitForTimeout(1400);

    await page.goto(`${BASE_URL}/leaderboard`, { waitUntil: "networkidle" });
    await page.waitForTimeout(2000);
    await smoothScroll(page, 220);
    await page.waitForTimeout(1500);
  } finally {
    await context.close();
    await browser.close();
  }

  const rawPath = await video.path();
  if (fs.existsSync(FINAL_VIDEO)) {
    fs.unlinkSync(FINAL_VIDEO);
  }
  fs.renameSync(rawPath, FINAL_VIDEO);

  const stats = fs.statSync(FINAL_VIDEO);
  const elapsedSec = ((Date.now() - startWall) / 1000).toFixed(1);
  console.log("\n=== RECORDING COMPLETE ===");
  console.log(`File:       ${FINAL_VIDEO}`);
  console.log(`Size:       ${(stats.size / (1024 * 1024)).toFixed(2)} MB`);
  console.log(`Duration:   ~${elapsedSec}s`);
  console.log(`Resolution: 1920x1080 (WebM)`);
}

run().catch((err) => {
  console.error("Recording failed:", err);
  process.exit(1);
});
