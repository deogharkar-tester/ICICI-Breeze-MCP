"""Download the public ICICI master and publish a validated pair of CSV files."""
import csv
import errno
from ssl import SSLError
from datetime import datetime, timezone
from http.client import HTTPException, HTTPSConnection
import io
import json
from logging import INFO, ERROR
import os
from pathlib import Path
import shutil
import tempfile
import time
from zipfile import BadZipFile, ZipFile
import zlib

from .exceptions import InstrumentMasterError, InstrumentDownloadError, InvalidInstrumentMasterError
from .logger import _event
from .instrument_cache import cache_root, writer_lock, checksum, _read

HOST = "directlink.icicidirect.com"
RESOURCE = "/NewSecurityMaster/SecurityMaster.zip"
SOURCE = "https://" + HOST + RESOURCE
MAX_DOWNLOAD = 64 * 1024 * 1024
MAX_MEMBER = 256 * 1024 * 1024
FILES = {"nse": "NSEScripMaster.txt", "nfo": "FONSEScripMaster.txt"}
REQUIRED = {"token", "shortname", "exchangecode", "lotsize", "ticksize"}


def _download(target, timeout):
    conn = HTTPSConnection(HOST, timeout=timeout)
    try:
        conn.request("GET", RESOURCE)
        response = conn.getresponse()
        if response.status != 200:
            raise InstrumentDownloadError("ICICI master download failed.", response.status)
        size = response.length
        if size is not None and size > MAX_DOWNLOAD:
            raise InvalidInstrumentMasterError("Archive exceeds the download limit.")
        while chunk := response.read(128 * 1024):
            if target.tell() + len(chunk) > MAX_DOWNLOAD:
                raise InvalidInstrumentMasterError("Archive exceeds the download limit.")
            target.write(chunk)
        if not target.tell() or (size is not None and target.tell() != size):
            raise InstrumentDownloadError("Incomplete instrument download.")
    except SSLError:
        raise InstrumentMasterError("TLS connection to ICICI failed.") from None
    except (HTTPException, OSError) as exc:
        if isinstance(exc, OSError) and exc.errno in (errno.EACCES, errno.ENOSPC, errno.EROFS):
            raise InstrumentMasterError("Cannot write the master archive.") from None
        raise InstrumentDownloadError("Cannot reach the ICICI master service.") from None
    finally:
        conn.close()


def _convert(archive, segment, directory):
    name = FILES[segment]
    entries = [item for item in archive.infolist() if item.filename == name]
    if len(entries) != 1 or not 0 < entries[0].file_size <= MAX_MEMBER:
        raise InvalidInstrumentMasterError(f"Missing, duplicate or oversized {name}.")
    entry = entries[0]
    required = REQUIRED | ({"series"} if segment == "nse" else
                           {"instrumentname", "expirydate", "strikeprice", "optiontype"})
    with archive.open(entry) as raw, io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as stream, (
            directory / (segment + ".csv")).open("w", encoding="utf-8", newline="") as output:
        reader = csv.reader(stream, skipinitialspace=True, strict=True)
        header = [field.strip() for field in next(reader, [])]
        fields = [field.lower() for field in header]
        if len(set(fields)) != len(fields) or not required.issubset(fields):
            raise InvalidInstrumentMasterError(f"Unexpected {name} columns.")
        ids = [fields.index(key) for key in ("token", "shortname", "exchangecode")]
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow(header)
        count = 0
        for row in reader:
            if not row:
                continue
            if len(row) != len(header) or any(not row[i].strip() for i in ids):
                raise InvalidInstrumentMasterError(f"Invalid {name} record at line {reader.line_num}.")
            writer.writerow(row)
            count += 1
        if not count:
            raise InvalidInstrumentMasterError(f"Empty instrument file {name}.")
    return {"rows": count, "archive_timestamp": datetime(*entry.date_time).isoformat()}


def _extract(target, directory):
    try:
        with ZipFile(target) as archive:
            return {segment: _convert(archive, segment, directory) for segment in FILES}
    except InstrumentMasterError:
        raise
    except (BadZipFile, csv.Error, UnicodeError, EOFError, ValueError, zlib.error, RuntimeError):
        raise InvalidInstrumentMasterError("Unreadable ICICI archive or CSV.") from None


def download_instrument_master(directory=None, *, timeout=30, max_retries=2):
    """Download both segments without authentication. Return the published manifest."""
    from .requests import RequestPolicy
    RequestPolicy(timeout, max_retries)
    root = cache_root(directory)
    with writer_lock(root):
        return _publish(root, timeout, max_retries)


def _publish(root, timeout, max_retries):
    snapshot = None
    published = False
    try:
        previous = _read(root, root / "metadata.json")
        if previous:
            backup = Path(previous["nse"]["path"]).parent / "published.json"
            if not backup.exists():
                backup.write_text(json.dumps(previous), encoding="utf-8")
        snapshot = Path(tempfile.mkdtemp(prefix="snapshot-", dir=root))
        with tempfile.TemporaryFile(dir=snapshot) as target:
            for attempt in range(max_retries + 1):
                target.seek(0)
                target.truncate()
                try:
                    _download(target, timeout)
                    break
                except InstrumentDownloadError as exc:
                    if attempt == max_retries or exc.http_status not in (None, 408, 500, 502, 503, 504):
                        raise
                    time.sleep(0.5 * 2 ** attempt)
            segments = _extract(target, snapshot)
        for segment, info in segments.items():
            path = snapshot / (segment + ".csv")
            info["path"] = str(path)
            info["sha256"] = checksum(path)
            if previous and info["archive_timestamp"] < previous[segment]["archive_timestamp"]:
                raise InvalidInstrumentMasterError("ICICI supplied an older instrument snapshot.")
        manifest = {"source": SOURCE, "downloaded_utc": datetime.now(timezone.utc).isoformat(),
                    **segments}
        pending = snapshot / "pending.json"
        pending.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        os.replace(pending, root / "metadata.json")
        published = True
        _event(INFO, "master published nse=%d nfo=%d", segments["nse"]["rows"], segments["nfo"]["rows"])
        return manifest
    except InstrumentMasterError as exc:
        _event(ERROR, "master failed status=%s", exc.status)
        raise
    except OSError:
        raise InstrumentMasterError("Cannot store the instrument master. Check permissions and free space.") from None
    finally:
        if snapshot is not None and not published:
            shutil.rmtree(snapshot, ignore_errors=True)
