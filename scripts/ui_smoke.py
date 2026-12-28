"""Headless smoke test for web/: renders the page with a stubbed LiveKit client, replays trace messages,
and prints what the page shows. Needs: pip install playwright && python -m playwright install chromium

    python scripts/ui_smoke.py  [writes /tmp/ui.png]
"""
import asyncio
import pathlib

from playwright.async_api import async_playwright

PAGE = (pathlib.Path(__file__).resolve().parent.parent / "web" / "index.html").as_uri()
FAKE_SDK = """
window.LivekitClient = {
  Room: class { constructor(){ this.h={}; this.localParticipant={setMicrophoneEnabled:async()=>{}}; }
    on(e,f){ this.h[e]=f; }
    async connect(){ window.__room=this; }
    async disconnect(){ this.h.Disconnected && this.h.Disconnected(); } },
  RoomEvent: {TrackSubscribed:'t',DataReceived:'d',Disconnected:'x'},
  Track: {Kind:{Audio:'audio'}}
};
"""
MSGS = [
    {"type": "session", "practice": "Demo Dental", "language": "en"},
    {"type": "state", "agent": "speaking"},
    {"type": "transcript", "role": "agent", "text": "Hello, thanks for calling. How can I help?"},
    {"type": "decision", "kind": "turn_caller", "why": "Caller said something; I am taking the turn.", "data": {"text": "I need a cleaning on Tuesday"}},
    {"type": "latency", "stage": "reply_ready", "ms": 640},
    {"type": "decision", "kind": "slot", "why": "Captured a field from the caller.", "data": {"field": "reason"}},
    {"type": "decision", "kind": "barge_in", "why": "Caller interrupted; I stopped speaking.", "data": {}},
    {"type": "decision", "kind": "guardrail", "why": "Kept a personal detail out of the log.", "data": {"trigger": "phone"}},
    {"type": "latency", "stage": "first_audio", "ms": 910},
    {"type": "decision", "kind": "booking_request", "why": "Sent a booking request to the staff queue.", "data": {"staff_receives": ["first name", "reason", "preferred day"], "withheld": ["date of birth"]}},
]


async def main() -> None:
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport={"width": 1400, "height": 900})
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        await page.route("**/livekit-client*", lambda r: r.fulfill(status=200, content_type="application/javascript", body=FAKE_SDK))
        await page.add_init_script(FAKE_SDK)
        await page.goto(PAGE)
        await page.wait_for_timeout(300)
        await page.evaluate("""(msgs) => {
          const enc = new TextEncoder();
          document.getElementById('passcode').value = 'x';
          document.getElementById('manualUrl').value = 'wss://x';
          document.getElementById('manualToken').value = 't';
          document.getElementById('manualBtn').click();
          setTimeout(() => msgs.forEach(m => window.__room.h.d(enc.encode(JSON.stringify(m)), null, null, 'arcfront.trace')), 50);
        }""", MSGS)
        await page.wait_for_timeout(800)
        report = {
            "state": await page.evaluate("document.documentElement.dataset.state"),
            "queue": await page.evaluate("document.documentElement.dataset.queue"),
            "queue_no": await page.evaluate("document.getElementById('queueNo').textContent"),
            "decisions": await page.evaluate("document.querySelectorAll('#decisions .decision').length"),
            "transcript_lines": await page.evaluate("document.querySelectorAll('#transcript .line').length"),
            "slots": await page.evaluate("document.getElementById('mSlots').textContent"),
            "reply_ms": await page.evaluate("document.getElementById('mReply').textContent"),
            "errors": errors,
        }
        for k, v in report.items():
            print(f"{k}: {v}")
        await page.screenshot(path="/tmp/ui.png", full_page=True)
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
