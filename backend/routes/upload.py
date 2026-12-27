import csv
import os
import uuid
import tempfile
from pathlib import PurePosixPath
from typing import Optional
from urllib.parse import unquote, urlsplit, urlunsplit

import pandas as pd
import requests
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from pydantic import BaseModel

from auth import get_current_user
from services.store import StoreBackend, get_store
from services.data_loader import load_dataset, get_dataset_metadata
from utils.helpers import allowed_file, raise_http_exception
from utils.logger import log_event

router = APIRouter()

CSV_CONTENT_TYPES = {
    "application/csv",
    "application/octet-stream",
    "application/vnd.ms-excel",
    "binary/octet-stream",
    "text/csv",
    "text/plain",
}


class UrlUploadRequest(BaseModel):
    url: str
    file_name: Optional[str] = None


def _normalise_dataset_url(url: str) -> tuple[str, str]:
    """Return a safe direct CSV URL and its source filename."""
    try:
        parsed = urlsplit(url.strip())
        host = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError:
        raise_http_exception(400, "Invalid dataset URL", "Provide a valid HTTPS URL.")

    if parsed.scheme.lower() != "https" or not host or parsed.username or parsed.password:
        raise_http_exception(400, "Invalid dataset URL", "Provide a public HTTPS CSV URL.")
    if port not in (None, 443):
        raise_http_exception(400, "Unsupported dataset URL", "Only standard HTTPS URLs are supported.")

    if host == "kaggle.com" or host.endswith(".kaggle.com"):
        raise_http_exception(
            400,
            "Kaggle download not supported",
            "Kaggle dataset pages are not direct CSV files and downloads may require Kaggle credentials. Download the CSV and use Local File, or provide a public raw GitHub CSV URL.",
        )

    path = unquote(parsed.path)
    if host == "github.com":
        parts = path.strip("/").split("/")
        if len(parts) >= 5 and parts[2] in {"blob", "raw"}:
            path = "/" + "/".join(parts[:2] + parts[3:])
            host = "raw.githubusercontent.com"
        else:
            raise_http_exception(
                400,
                "Unsupported GitHub URL",
                "Use a raw.githubusercontent.com CSV URL or a GitHub file URL containing /blob/branch/file.csv.",
            )

    if host != "raw.githubusercontent.com":
        raise_http_exception(
            400,
            "Unsupported dataset URL",
            "Use an HTTPS raw.githubusercontent.com CSV URL or a GitHub file URL. Kaggle dataset pages are not direct CSV downloads.",
        )

    filename = PurePosixPath(path).name
    if not filename.lower().endswith(".csv"):
        raise_http_exception(400, "Unsupported dataset format", "The URL must point directly to a .csv file.")

    direct_url = urlunsplit(("https", host, path, parsed.query, ""))
    return direct_url, filename


def _csv_has_header(file_path: str) -> bool:
    with open(file_path, "r", encoding="utf-8-sig", errors="replace", newline="") as source:
        sample = source.read(8192)
    if not sample.strip():
        raise ValueError("The downloaded CSV is empty.")
    try:
        return csv.Sniffer().has_header(sample)
    except csv.Error:
        return True


def _load_remote_csv(file_path: str) -> tuple[pd.DataFrame, bool]:
    has_header = _csv_has_header(file_path)
    if has_header:
        return load_dataset(file_path), True

    for encoding in ("utf-8", "latin-1", "cp1252"):
        try:
            return pd.read_csv(file_path, header=None, encoding=encoding), False
        except UnicodeDecodeError:
            continue
    raise ValueError("Could not decode the CSV file with any standard encoding.")


@router.post("/upload-url")
def upload_dataset_from_url(
    request: UrlUploadRequest,
    uid: str = Depends(get_current_user),
    store: StoreBackend = Depends(get_store),
):
    """Download a public GitHub CSV and save it as a caller-owned dataset."""
    direct_url, source_filename = _normalise_dataset_url(request.url)
    host = urlsplit(direct_url).hostname or "unknown host"
    max_size_bytes = int(os.getenv("MAX_UPLOAD_SIZE_MB", "50")) * 1024 * 1024
    if max_size_bytes <= 0:
        raise_http_exception(500, "Upload unavailable", "The configured upload limit must be greater than zero.")

    filename = request.file_name or source_filename
    filename = filename.replace("\\", "/").rsplit("/", 1)[-1]
    if not filename.lower().endswith(".csv"):
        raise_http_exception(400, "Unsupported dataset format", "URL imports must use a .csv filename.")
    safe_base = filename.rsplit(".", 1)[0].replace(" ", "_") or "dataset"
    original_name = f"{safe_base}.csv"

    tmp_path = None
    try:
        with requests.get(
            direct_url,
            stream=True,
            timeout=(5, 30),
            allow_redirects=False,
        ) as response:
            if 300 <= response.status_code < 400:
                raise_http_exception(
                    400,
                    "Dataset URL redirected",
                    "Use the final raw CSV URL instead of a redirecting link.",
                )
            if response.status_code == 404:
                raise_http_exception(404, "Dataset URL not found", "The remote server returned HTTP 404.")
            if response.status_code != 200:
                raise_http_exception(
                    502,
                    "Could not download dataset",
                    f"The remote server returned HTTP {response.status_code}.",
                )

            content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if content_type and content_type not in CSV_CONTENT_TYPES:
                raise_http_exception(
                    400,
                    "URL did not return a CSV",
                    f"The remote server returned content type '{content_type}'.",
                )

            content_length = response.headers.get("Content-Length")
            if content_length:
                try:
                    if int(content_length) > max_size_bytes:
                        raise_http_exception(
                            413,
                            "File Too Large",
                            f"File exceeds maximum allowed size of {max_size_bytes // (1024 * 1024)}MB.",
                        )
                except ValueError:
                    pass

            size_bytes = 0
            with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as tmp:
                tmp_path = tmp.name
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if not chunk:
                        continue
                    size_bytes += len(chunk)
                    if size_bytes > max_size_bytes:
                        raise_http_exception(
                            413,
                            "File Too Large",
                            f"File exceeds maximum allowed size of {max_size_bytes // (1024 * 1024)}MB.",
                        )
                    tmp.write(chunk)

        if size_bytes == 0:
            raise_http_exception(400, "Empty file", "The URL returned an empty CSV.")

        try:
            df, has_header = _load_remote_csv(tmp_path)
        except Exception as exc:
            log_event(f"[{uid}] Invalid remote CSV from {host}: {type(exc).__name__}", level="ERROR")
            raise_http_exception(400, "Invalid CSV", "The downloaded file could not be parsed as a CSV dataset.")

        if df.empty or not len(df.columns):
            raise_http_exception(400, "Invalid CSV", "The downloaded CSV contains no data rows or columns.")

        if not has_header:
            df.columns = [f"column_{index + 1}" for index in range(len(df.columns))]
            df.to_csv(tmp_path, index=False)

        metadata = get_dataset_metadata(df, original_name)
        dataset_id = uuid.uuid4().hex
        store.save_dataset(uid, dataset_id, tmp_path)
        store.update_dataset_meta(uid, dataset_id, {
            "dataset_id": dataset_id,
            "original_name": original_name,
            "rows": metadata["rows"],
            "columns": metadata["columns"],
            "column_names": metadata["column_names"],
        })
        log_event(f"[{uid}] URL upload OK from {host} → dataset_id={dataset_id}")
        return {**metadata, "dataset_id": dataset_id, "file_name": original_name}

    except HTTPException:
        raise
    except requests.RequestException as exc:
        log_event(f"[{uid}] Remote dataset request failed for {host}: {type(exc).__name__}", level="ERROR")
        raise_http_exception(502, "Could not reach dataset URL", "Check the URL and try again.")
    except Exception as exc:
        log_event(f"[{uid}] URL upload error from {host}: {type(exc).__name__}", level="ERROR")
        raise_http_exception(500, "Dataset import failed", "The remote dataset could not be stored.")
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)


@router.post("/upload")
async def upload_dataset(
    file: UploadFile = File(...),
    uid: str = Depends(get_current_user),
    store: StoreBackend = Depends(get_store),
):
    """
    Upload a CSV or Excel file.
    Returns dataset_id + schema metadata.
    """
    if not file.filename or not allowed_file(file.filename):
        log_event(f"[{uid}] Rejected upload: {file.filename}", level="ERROR")
        raise_http_exception(400, "Invalid file format", "Only CSV (.csv) and Excel (.xls/.xlsx) files are allowed.")

    max_size_bytes = int(os.getenv("MAX_UPLOAD_SIZE_MB", "50")) * 1024 * 1024
    if max_size_bytes <= 0:
        raise_http_exception(500, "Upload unavailable", "The configured upload limit must be greater than zero.")

    client_name = file.filename.replace("\\", "/").rsplit("/", 1)[-1]
    ext = client_name.rsplit(".", 1)[-1].lower()
    safe_base = client_name.rsplit(".", 1)[0].replace(" ", "_") or "dataset"
    original_name = f"{safe_base}.{ext}"

    tmp_path = None
    try:
        size_bytes = 0
        with tempfile.NamedTemporaryFile(suffix=f".{ext}", delete=False) as tmp:
            tmp_path = tmp.name
            while chunk := await file.read(1024 * 1024):
                size_bytes += len(chunk)
                if size_bytes > max_size_bytes:
                    raise_http_exception(
                        413,
                        "File Too Large",
                        f"File exceeds maximum allowed size of {max_size_bytes // (1024 * 1024)}MB.",
                    )
                tmp.write(chunk)

        if size_bytes == 0:
            raise_http_exception(400, "Empty file", "Upload a non-empty CSV or Excel dataset.")

        try:
            df = load_dataset(tmp_path)
        except Exception as exc:
            log_event(f"[{uid}] Invalid dataset content: {exc}", level="ERROR")
            raise_http_exception(
                400,
                "Invalid dataset",
                "The file could not be read as a valid CSV or Excel dataset.",
            )

        metadata = get_dataset_metadata(df, original_name)

        dataset_id = uuid.uuid4().hex
        store.save_dataset(uid, dataset_id, tmp_path)
        os.unlink(tmp_path)
        tmp_path = None

        store.update_dataset_meta(uid, dataset_id, {
            "dataset_id": dataset_id,
            "original_name": original_name,
            "rows": metadata["rows"],
            "columns": metadata["columns"],
            "column_names": metadata["column_names"],
        })
        log_event(f"[{uid}] Upload OK → dataset_id={dataset_id}")
        return {**metadata, "dataset_id": dataset_id, "file_name": original_name}

    except HTTPException:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise
    except Exception as exc:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)
        log_event(f"[{uid}] Upload error: {exc}", level="ERROR")
        raise_http_exception(
            500,
            "File processing error",
            "The dataset could not be stored. Please try again.",
        )



@router.get("/datasets")
async def list_user_datasets(
    uid: str = Depends(get_current_user),
    store: StoreBackend = Depends(get_store),
):
    """List all uploaded datasets for the current user."""
    return store.list_datasets(uid)


@router.get("/datasets/{dataset_id}/preview")
async def get_dataset_preview(
    dataset_id: str,
    uid: str = Depends(get_current_user),
    store: StoreBackend = Depends(get_store),
):
    """Get preview rows, column schemas, missing count, and duplicate count."""
    file_path = store.get_dataset_path(uid, dataset_id)
    df = load_dataset(file_path)
    
    meta = store.get_dataset_meta(uid, dataset_id)
    missing_counts = {col: int(cnt) for col, cnt in df.isnull().sum().to_dict().items()}
    total_missing = int(df.isnull().sum().sum())
    duplicate_count = int(df.duplicated().sum())

    # Generate head 15 rows
    head_df = df.head(15).replace({float("nan"): None})
    records = head_df.to_dict(orient="records")

    columns_info = []
    for col in df.columns:
        columns_info.append({
            "name": col,
            "type": str(df[col].dtype),
            "missing": missing_counts.get(col, 0),
            "unique": int(df[col].nunique()),
        })

    return {
        "dataset_id": dataset_id,
        "name": meta.get("original_name") or meta.get("file", dataset_id),
        "rows": len(df),
        "columns": len(df.columns),
        "total_missing": total_missing,
        "duplicate_count": duplicate_count,
        "columns_info": columns_info,
        "preview_rows": records,
    }


@router.delete("/datasets/{dataset_id}")
async def delete_user_dataset(
    dataset_id: str,
    uid: str = Depends(get_current_user),
    store: StoreBackend = Depends(get_store),
):
    """Delete a dataset owned by current user."""
    store.delete_dataset(uid, dataset_id)
    return {"status": "deleted", "dataset_id": dataset_id}
