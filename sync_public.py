"""Copy the website files from static/ into public/.

Vercel serves the website files from a folder called public/, while everything else (your own
computer, Render) uses static/. Keep the two the same: run this after you change anything in
static/ (for example after rebuilding styles.css).

    python sync_public.py
"""
import shutil
from pathlib import Path

here = Path(__file__).parent
(here / "public").mkdir(exist_ok=True)
for f in (here / "static").iterdir():
    if f.is_file():
        shutil.copy2(f, here / "public" / f.name)
        print("copied", f.name)
