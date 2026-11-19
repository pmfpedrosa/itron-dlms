"""Build the manual-install ZIP, excluding local environments, tests and credentials."""

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

root = Path(__file__).resolve().parents[1]
output = root / "dist" / "itron-dlms-0.1.0.zip"
output.parent.mkdir(exist_ok=True)
with ZipFile(output, "w", ZIP_DEFLATED) as archive:
    for path in sorted((root / "custom_components" / "itron_dlms").rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            archive.write(path, path.relative_to(root))
    for name in ("README.md", "LICENSE", "VALIDATION.md"):
        archive.write(root / name, name)
print(output)
