import logging

from arcfront_voice.observability import debug_log


def test_secret_values_from_env_are_redacted(monkeypatch):
    monkeypatch.setenv("LIVEKIT_API_SECRET", "supersecretvalue123")
    out = debug_log.redact("token=supersecretvalue123 and more", debug_log.secret_values())
    assert "supersecretvalue123" not in out and "[SECRET]" in out


def test_known_key_formats_are_redacted():
    text = ("eleven sk_abcdefghijklmnopqrstu google AIzaSyD1234567890abcdefghijklmnop "
            "jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ4In0.sigsigsigsig")
    out = debug_log.redact(text, secrets=[])
    for fragment in ("sk_abcdefghijklmnop", "AIzaSyD", "eyJhbGci"):
        assert fragment not in out


def test_personal_data_patterns_are_redacted():
    out = debug_log.redact("call from 555-123-4567, born 03/14/1985, mail a@b.com", secrets=[])
    assert "555-123-4567" not in out and "03/14/1985" not in out and "a@b.com" not in out


def test_install_writes_redacted_lines(tmp_path, monkeypatch):
    monkeypatch.setattr(debug_log, "_installed", False)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk_testsecretvalue999")
    path = tmp_path / "debug.log"
    debug_log.install(str(path))
    logging.getLogger("arcfront.test").warning("key is sk_testsecretvalue999")
    for h in list(logging.getLogger().handlers):
        h.flush()
    text = path.read_text()
    assert "sk_testsecretvalue999" not in text
    logging.getLogger().handlers = [h for h in logging.getLogger().handlers if not isinstance(h, logging.FileHandler)]
