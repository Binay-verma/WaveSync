"""Write the information pages (all except the live demo) as a static site for GitHub Pages.

    python website/export_static.py            # writes docs/

GitHub: Settings > Pages > Deploy from a branch > main, folder /docs.
"""
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import app as site  # noqa: E402

OUT = HERE.parent / "docs"


def main():
    site.app.config["STATIC_EXPORT"] = True
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    with site.app.test_request_context():
        for endpoint, fname, _ in site.PAGES:
            if fname is None:
                continue
            html = site.render_template(f"{endpoint}.html", active=endpoint)
            (OUT / fname).write_text(html, encoding="utf-8")
            print("wrote docs/" + fname)
    shutil.copytree(HERE / "static", OUT / "static")
    (OUT / ".nojekyll").write_text("", encoding="utf-8")
    print("copied static files")


if __name__ == "__main__":
    main()
