"""Build web/index.html from web/index.template.html.

Each {{SNIP:name}} placeholder is replaced with an excerpt read from the current source files,
so the code section always matches the backend. Run after changing backend code:

    python scripts/build_web.py
"""
import html
import pathlib
import textwrap

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _lines(rel: str) -> list[str]:
    return (ROOT / rel).read_text().splitlines()


def func(rel: str, start: str) -> str:
    """Return the block that begins with a line containing `start`, including a decorator above it."""
    src = _lines(rel)
    idx = next(i for i, l in enumerate(src) if start in l)
    base = len(src[idx]) - len(src[idx].lstrip())
    first = idx - 1 if idx and src[idx - 1].strip().startswith("@") else idx
    j = idx + 1
    while j < len(src) and (not src[j].strip() or len(src[j]) - len(src[j].lstrip()) > base):
        j += 1
    while not src[j - 1].strip():
        j -= 1
    return textwrap.dedent("\n".join(src[first:j]))


def test_func(rel: str, keyword: str) -> str:
    src = _lines(rel)
    idx = next(i for i, l in enumerate(src) if l.startswith("def test_") and keyword in l)
    j = idx + 1
    while j < len(src) and not src[j].startswith(("def ", "@")):
        j += 1
    while not src[j - 1].strip():
        j -= 1
    return "\n".join(src[idx:j])


def worker_publisher() -> str:
    """The publish helpers in the worker, up to the AgentSession setup."""
    src = _lines("arcfront_voice/livekit_agent/worker.py")
    start = next(i for i, l in enumerate(src) if l.strip().startswith("async def publish("))
    end = next(i for i, l in enumerate(src) if l.strip().startswith("session = AgentSession("))
    return textwrap.dedent("\n".join(src[start:end])).rstrip()


SNIPPETS = {
    "token": lambda: func("arcfront_voice/service/app.py", "def livekit_token"),
    "trace": lambda: func("arcfront_voice/runtime/live_session.py", "def _emit")
    + "\n\n" + func("arcfront_voice/runtime/live_session.py", "def drain_trace"),
    "worker": worker_publisher,
    "test": lambda: test_func("tests/test_live.py", "trace"),
}


def main() -> None:
    page = (ROOT / "web/index.template.html").read_text()
    for name, make in SNIPPETS.items():
        try:
            text = make()
        except (StopIteration, FileNotFoundError) as exc:
            text = f"(source changed; update scripts/build_web.py for '{name}': {exc})"
        page = page.replace("{{SNIP:%s}}" % name, html.escape(text, quote=False))
    (ROOT / "web/index.html").write_text(page)
    print("wrote web/index.html")


if __name__ == "__main__":
    main()
