import pytest
from autheo_mcp.services import devhub_format as f


def test_template_passes_check():
    t = f.scaffold("my-app")
    r = f.check(t["files"])
    assert r["compatible"], r
    assert "vercel.json" in t["files"] and "site/vercel.json" not in t["files"]


def test_custom_site_dir():
    assert f.check(f.scaffold("x1", "dist")["files"])["compatible"]


def test_rejects_bad_names():
    for n, d in [("My App", "site"), ("ok", "../x"), ("ok", "_src")]:
        with pytest.raises(ValueError):
            f.scaffold(n, d)


def test_check_catches_problems():
    files = f.scaffold("my-app")["files"]
    files["fluid.json"] = '{"project":"a","static_dir":"site","routes":[{"src":"/(.*)","dest":"/index.html"}]}'
    files["next.config.mjs"] = ""
    files[".vercelignore"] = "_src/\n"
    r = f.check(files)
    assert not r["compatible"] and r["failures"] == 3


def test_tools_registered():
    from autheo_mcp import server
    assert server.autheo_devhub_format_check(server.autheo_devhub_format_template("a-b")["files"])["compatible"]
