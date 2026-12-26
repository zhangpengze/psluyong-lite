from pathlib import Path


STATIC = Path(__file__).resolve().parents[1] / "server" / "app" / "web" / "static"


def test_login_glass_runtime_is_vendored_with_license_and_manifest():
    glass = STATIC / "qyin-glass"
    for name in (
        "glass.css",
        "core.js",
        "surface.js",
        "button.js",
        "LICENSE-MIT.txt",
        "qyin-runtime.json",
    ):
        assert (glass / name).is_file(), name
    assert "Qyin Liquid Glass 3.0.0" in (glass / "core.js").read_text(encoding="utf-8")
    assert "MIT" in (glass / "LICENSE-MIT.txt").read_text(encoding="utf-8")


def test_login_glass_adapter_does_not_call_auth_or_replace_the_form():
    adapter = (STATIC / "login-glass.js").read_text(encoding="utf-8")
    login = (STATIC / "login.js").read_text(encoding="utf-8")
    assert "QyinGlass" in adapter
    assert "fetch(" not in adapter
    assert "XMLHttpRequest" not in adapter
    assert "submit(" not in adapter
    assert "[data-qg-glyph]" in login
