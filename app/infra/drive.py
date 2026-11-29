"""Google Drive upload client (Drive API v3, service-account auth).

The server never acts as the user's own Google account: uploads run
under a service account whose JSON key is pointed at by
``drive_service_account_file`` (see ``app/core/config.py``). The
target folder (``drive_folder_id``) must be shared with that service
account's email — Drive only lets the account write where it has
been granted access. Least-privilege scope: ``drive.file`` (only
files this app creates or opens), never full-drive access.

The credential file is read from disk at client construction and
never logged, never stored in the database, and never returned in
any response. Only the uploaded file's id + web link are persisted
(on the export package row).

``service`` is injectable so tests can pass a fake Drive API object
instead of building a real HTTP client; production always builds
the real one via ``googleapiclient.discovery.build``.
"""

from __future__ import annotations

import io

from app.core.config import settings

DRIVE_FILE_SCOPE = "https://www.googleapis.com/auth/drive.file"
DRIVE_ZIP_MIME_TYPE = "application/zip"


class DriveError(Exception):
    """A Drive upload/lookup failed (auth, network, or API error)."""


def build_drive_client() -> "DriveClient | None":
    """Build a client from settings, or None when Drive is not configured.

    Returns None when either the service-account file or the folder
    id is unset — exports stay local-only in that case. Raises
    ``DriveError`` when configured but the credential cannot be
    loaded (missing file, bad key): the caller reports that as a
    failed upload, never as a failed export.
    """
    if not settings.drive_enabled:
        return None
    return DriveClient(
        service_account_file=settings.drive_service_account_file,
        folder_id=settings.drive_folder_id,
    )


class DriveClient:
    """Minimal Drive API v3 wrapper: upload (create or update) + get."""

    def __init__(self, *, service_account_file: str | None = None,
                 folder_id: str | None = None, service=None):
        self.folder_id = folder_id
        if service is not None:
            self._service = service
            return
        if not service_account_file:
            raise DriveError("drive service account file is not configured")
        try:
            from google.oauth2 import service_account
            from googleapiclient.discovery import build
        except ImportError as exc:  # pragma: no cover - missing dep
            raise DriveError(
                "google-api-python-client is not installed"
            ) from exc
        try:
            credentials = service_account.Credentials.from_service_account_file(
                service_account_file, scopes=[DRIVE_FILE_SCOPE]
            )
        except FileNotFoundError as exc:
            raise DriveError(
                f"drive service account file not found: {service_account_file}"
            ) from exc
        except (ValueError, KeyError) as exc:
            raise DriveError(
                "drive service account file is not a valid service-account key"
            ) from exc
        try:
            self._service = build(
                "drive", "v3", credentials=credentials, cache_discovery=False
            )
        except Exception as exc:  # pragma: no cover - build failure
            raise DriveError(f"could not build Drive client: {exc}") from exc

    def upload_file(self, *, name: str, data: bytes,
                    existing_file_id: str | None = None) -> dict:
        """Upload ZIP bytes; create a new file, or update ``existing_file_id``.

        Returns ``{"id": ..., "webViewLink": ...}``. Updating keeps
        the same Drive file id + link, so a re-export of the same
        package never litters the folder with duplicates.
        """
        from googleapiclient.errors import HttpError
        from googleapiclient.http import MediaIoBaseUpload

        media = MediaIoBaseUpload(
            io.BytesIO(data), mimetype=DRIVE_ZIP_MIME_TYPE, resumable=True
        )
        try:
            if existing_file_id:
                result = (
                    self._service.files()
                    .update(
                        fileId=existing_file_id, media_body=media,
                        fields="id,webViewLink",
                    )
                    .execute()
                )
            else:
                result = (
                    self._service.files()
                    .create(
                        body={
                            "name": name,
                            "mimeType": DRIVE_ZIP_MIME_TYPE,
                            "parents": [self.folder_id],
                        },
                        media_body=media,
                        fields="id,webViewLink",
                    )
                    .execute()
                )
        except HttpError as exc:
            raise DriveError(
                f"Drive upload failed (HTTP {exc.status_code}): "
                f"{_short_reason(exc)}"
            ) from exc
        except Exception as exc:
            raise DriveError(f"Drive upload failed: {exc}") from exc
        return {"id": result.get("id"), "webViewLink": result.get("webViewLink")}

    def get_file(self, file_id: str) -> dict:
        """Fetch a file's metadata (verification helper)."""
        from googleapiclient.errors import HttpError

        try:
            return (
                self._service.files()
                .get(
                    fileId=file_id,
                    fields="id,name,mimeType,size,webViewLink,modifiedTime",
                )
                .execute()
            )
        except HttpError as exc:
            raise DriveError(
                f"Drive lookup failed (HTTP {exc.status_code}): "
                f"{_short_reason(exc)}"
            ) from exc


def _short_reason(exc: Exception) -> str:
    """One short line from an HttpError, without credential material."""
    message = str(exc)
    first_line = message.splitlines()[0] if message else "unknown error"
    return first_line[:200]
