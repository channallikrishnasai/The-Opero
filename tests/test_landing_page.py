"""The landing page that netlify.toml publishes is the OPERO page, with no leftover branding."""
import re
from pathlib import Path


def test_netlify_configuration_publishes_original_landing_page():
    root = Path(__file__).resolve().parent.parent
    config = (root / "netlify.toml").read_text(encoding="utf-8")
    publish = re.search(r'publish\s*=\s*"([^"]+)"', config).group(1)
    page = (root / publish / "index.html").read_text(encoding="utf-8")
    assert "X-Frame-Options" in config
    assert "<title>OPERO" in page
    assert "Brahma" not in page
