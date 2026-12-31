"""Create a portable source bundle without environments, credentials or Git metadata."""

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from presidential_link import __version__

root = Path(__file__).resolve().parent.parent
destination = root / f"dist/Presidential-Link-{__version__}-source.zip"
destination.parent.mkdir(exist_ok=True)
files = [root / item for item in ["README.md", "pyproject.toml", ".gitignore", "Launch.command"]]
for directory in ["presidential_link", "tests", "scripts", "docs"]:
    files.extend(
        path
        for path in (root / directory).rglob("*")
        if path.is_file() and path.suffix in {".py", ".md", ".png", ".ps1", ".command"}
    )
with ZipFile(destination, "w", ZIP_DEFLATED) as archive:
    for file in sorted(set(files)):
        archive.write(file, "Presidential Link/" + file.relative_to(root).as_posix())
print(destination)
