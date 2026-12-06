from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from fastapi import UploadFile


@dataclass(frozen=True)
class StoredDocument:
    original_filename: str
    stored_filename: str
    content_type: str
    size_bytes: int


class DocumentUploadError(ValueError):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


_ALLOWED_TYPES = {
    ".pdf": ("application/pdf", lambda data: data.startswith(b"%PDF-")),
    ".jpg": ("image/jpeg", lambda data: data.startswith(b"\xff\xd8\xff")),
    ".jpeg": ("image/jpeg", lambda data: data.startswith(b"\xff\xd8\xff")),
    ".png": ("image/png", lambda data: data.startswith(b"\x89PNG\r\n\x1a\n")),
}
_CHUNK_SIZE = 1024 * 1024


def _clean_filename(filename: str | None) -> str:
    if not filename:
        raise DocumentUploadError("Vyber soubor, který chceš nahrát.")

    # Odstraní případné cesty z Windows i Unixu a řídicí znaky.
    name = filename.replace("\\", "/").split("/")[-1]
    name = "".join(char for char in name if char.isprintable()).strip()
    if not name or name in {".", ".."}:
        raise DocumentUploadError("Název souboru není platný.")
    return name[:255]


def store_uploaded_document(
    upload: UploadFile,
    upload_dir: Path,
    max_size_bytes: int,
) -> StoredDocument:
    original_filename = _clean_filename(upload.filename)
    extension = Path(original_filename).suffix.lower()
    file_type = _ALLOWED_TYPES.get(extension)

    if file_type is None:
        raise DocumentUploadError("Povolené jsou pouze soubory PDF, JPG a PNG.")

    content_type, signature_check = file_type
    upload_dir.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=".upload-",
            suffix=".tmp",
            dir=upload_dir,
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            first_chunk = upload.file.read(_CHUNK_SIZE)

            if not first_chunk:
                raise DocumentUploadError("Prázdný soubor nelze nahrát.")
            if not signature_check(first_chunk[:16]):
                raise DocumentUploadError(
                    "Obsah souboru neodpovídá jeho příponě. Zkontroluj vybraný soubor."
                )

            size_bytes = len(first_chunk)
            if size_bytes > max_size_bytes:
                raise DocumentUploadError(
                    f"Soubor je příliš velký. Maximální velikost je "
                    f"{max_size_bytes // (1024 * 1024)} MB.",
                    status_code=413,
                )
            temporary_file.write(first_chunk)

            while chunk := upload.file.read(_CHUNK_SIZE):
                size_bytes += len(chunk)
                if size_bytes > max_size_bytes:
                    raise DocumentUploadError(
                        f"Soubor je příliš velký. Maximální velikost je "
                        f"{max_size_bytes // (1024 * 1024)} MB.",
                        status_code=413,
                    )
                temporary_file.write(chunk)

        stored_filename = f"{uuid4().hex}{extension}"
        final_path = upload_dir / stored_filename
        os.replace(temporary_path, final_path)
        temporary_path = None

        return StoredDocument(
            original_filename=original_filename,
            stored_filename=stored_filename,
            content_type=content_type,
            size_bytes=size_bytes,
        )
    except OSError as exc:
        raise DocumentUploadError("Soubor se nepodařilo bezpečně uložit.", 500) from exc
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def resolve_document_path(upload_dir: Path, stored_filename: str) -> Path:
    root = upload_dir.resolve()
    path = (root / stored_filename).resolve()
    if not path.is_relative_to(root):
        raise FileNotFoundError("Neplatná cesta dokumentu.")
    return path


def remove_stored_document(upload_dir: Path, stored_filename: str) -> None:
    try:
        resolve_document_path(upload_dir, stored_filename).unlink(missing_ok=True)
    except OSError:
        # Záznam v databázi zůstává smazán; případný osiřelý soubor lze uklidit
        # při správě úložiště. Cesta je vždy omezena na adresář uploadů.
        pass
