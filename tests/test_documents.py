import re

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app import main
from app.models import UploadedDocument, User

PDF_CONTENT = b"%PDF-1.4\nTestovaci dokument\n%%EOF"


def csrf_from(response):
    match = re.search(r'name="csrf_token" value="([^"]+)"', response.text)
    assert match, "CSRF token nebyl nalezen."
    return match.group(1)


def register(client, username):
    page = client.get("/registrace")
    response = client.post(
        "/registrace",
        data={
            "username": username,
            "password": "BezpecneHeslo2027",
            "csrf_token": csrf_from(page),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303


def upload_pdf(client, filename="potvrzeni.pdf", content=PDF_CONTENT):
    page = client.get("/prehled")
    return client.post(
        "/prehled/dokumenty",
        data={"csrf_token": csrf_from(page)},
        files={"file": (filename, content, "application/pdf")},
        follow_redirects=False,
    )


def test_applicant_can_upload_download_and_delete_document(client):
    register(client, "uchazec01")

    response = upload_pdf(client)
    assert response.status_code == 303
    assert response.headers["location"] == "/prehled?stav=nahrano"

    dashboard = client.get("/prehled")
    assert "potvrzeni.pdf" in dashboard.text
    document_id = int(re.search(r'href="/dokumenty/(\d+)"', dashboard.text).group(1))

    factory = sessionmaker(bind=client.app.state.test_engine)
    with factory() as db:
        document = db.scalar(select(UploadedDocument).where(UploadedDocument.id == document_id))
        assert document is not None
        assert document.original_filename == "potvrzeni.pdf"
        stored_path = main.settings.upload_dir / document.stored_filename
        assert stored_path.is_file()

    download = client.get(f"/dokumenty/{document_id}")
    assert download.status_code == 200
    assert download.content == PDF_CONTENT
    assert "attachment" in download.headers["content-disposition"]
    assert download.headers["x-content-type-options"] == "nosniff"

    delete = client.post(
        f"/dokumenty/{document_id}/smazat",
        data={"csrf_token": csrf_from(dashboard)},
        follow_redirects=False,
    )
    assert delete.status_code == 303
    assert delete.headers["location"] == "/prehled?stav=smazano"
    assert client.get(f"/dokumenty/{document_id}").status_code == 404
    assert not stored_path.exists()
    assert "Zatím žádné dokumenty" in client.get("/prehled").text


def test_document_type_and_real_file_signature_are_checked(client):
    register(client, "uchazec02")

    invalid_extension = upload_pdf(client, filename="spustitelny.exe", content=b"MZ fake")
    assert invalid_extension.status_code == 400
    assert "PDF, JPG a PNG" in invalid_extension.text

    fake_pdf = upload_pdf(client, filename="falesny.pdf", content=b"toto neni pdf")
    assert fake_pdf.status_code == 400
    assert "neodpovídá jeho příponě" in fake_pdf.text


def test_document_download_is_private_to_its_owner(client):
    register(client, "majitel01")
    response = upload_pdf(client)
    assert response.status_code == 303

    dashboard = client.get("/prehled")
    document_id = int(re.search(r'href="/dokumenty/(\d+)"', dashboard.text).group(1))
    client.post("/odhlaseni", data={"csrf_token": csrf_from(dashboard)})

    register(client, "jinyuzivatel")
    assert client.get(f"/dokumenty/{document_id}").status_code == 404


def test_maximum_number_of_documents_is_enforced(client, monkeypatch):
    monkeypatch.setattr(main.settings, "max_files_per_user", 1)
    register(client, "limituser")

    assert upload_pdf(client, filename="prvni.pdf").status_code == 303
    second = upload_pdf(client, filename="druhy.pdf")

    assert second.status_code == 400
    assert "nejvýše 1 dokumentů" in second.text
    assert len(list(main.settings.upload_dir.glob("*.pdf"))) == 1


def test_upload_requires_authentication(client):
    response = client.post(
        "/prehled/dokumenty",
        data={"csrf_token": "neplatny"},
        files={"file": ("soubor.pdf", PDF_CONTENT, "application/pdf")},
    )
    assert response.status_code == 403


def test_upload_size_limit_is_enforced(client, monkeypatch):
    monkeypatch.setattr(main.settings, "max_upload_size_mb", 1)
    register(client, "velikost01")

    oversized_pdf = b"%PDF-1.4\n" + (b"x" * (1024 * 1024))
    response = upload_pdf(client, filename="velky.pdf", content=oversized_pdf)

    assert response.status_code == 413
    assert "Maximální velikost je 1 MB" in response.text
    assert not list(main.settings.upload_dir.glob("*.pdf"))


def test_administrator_can_view_and_download_applicant_documents(client):
    register(client, "uchazec03")
    assert upload_pdf(client, filename="vysvedceni.pdf").status_code == 303

    applicant_page = client.get("/prehled")
    document_id = int(
        re.search(r'href="/dokumenty/(\d+)"', applicant_page.text).group(1)
    )
    client.post("/odhlaseni", data={"csrf_token": csrf_from(applicant_page)})

    register(client, "spravce03")
    factory = sessionmaker(bind=client.app.state.test_engine)
    with factory() as db:
        admin = db.scalar(select(User).where(User.username == "spravce03"))
        admin.role = "admin"
        db.commit()

    admin_page = client.get("/admin")
    assert admin_page.status_code == 200
    assert "uchazec03" in admin_page.text
    assert "vysvedceni.pdf" in admin_page.text
    assert client.get(f"/dokumenty/{document_id}").content == PDF_CONTENT
