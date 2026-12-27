"""Atomic, per-session storage of verified native candles."""
import hashlib
import json
import os
from math import isfinite
from tempfile import NamedTemporaryFile

from . import api, history_ranges as ranges, trading_calendar as cal
from .exceptions import InvalidResponseError


class HistoryCache:
    def __init__(self, root, args, base, segment, expiry, cutoff, refresh):
        identity = json.dumps([api.contract(**args), base], sort_keys=True).encode()
        self.root = root / "history-v1" / hashlib.sha256(identity).hexdigest()
        self.base, self.segment, self.expiry = base, segment, expiry
        self.cutoff, self.refresh = cutoff, refresh
        self.stats = dict(hit_days=0, reused_rows=0, written_days=0, errors=0)

    def _path(self, day):
        return self.root / f"{day}.json"

    def _eligible(self, day, frame):
        """Accept only a contiguous, completed prefix of the scheduled grid."""
        import pandas as pd
        close = pd.Timestamp.combine(day, cal.session_close(day, self.segment, self.expiry))
        if "open_interest" in frame and not frame.open_interest.dropna().map(isfinite).all():
            return None, False
        if frame.empty or not frame.index.is_unique:
            return None, False
        if self.base == 1440:
            if len(frame) != 1 or close > self.cutoff:
                return None, False
            full = True
        else:
            start = pd.Timestamp.combine(day, cal.session_open(day))
            step = pd.Timedelta(minutes=self.base)
            grid = pd.date_range(start, close, freq=step, inclusive="left")
            if close > self.cutoff:
                frame = frame.loc[frame.index + step <= self.cutoff]
            if frame.empty or not frame.index.equals(grid[:len(frame)]):
                return None, False
            full = len(frame) == len(grid)
        if ((frame.high < frame[["open", "close", "low"]].max(axis=1)) |
                (frame.low > frame[["open", "close"]].min(axis=1)) | (frame.volume < 0)).any():
            return None, False
        return frame, full

    def read(self, day):
        if self.refresh or day > self.cutoff.date():
            return None, False
        try:
            digest, payload = self._path(day).read_bytes().split(b"\n", 1)
            if digest != hashlib.sha256(payload).hexdigest().encode():
                raise ValueError
            frame = ranges.parse_batch(json.loads(payload), day, day, self.segment,
                                       self.expiry, self.base == 1440)
            frame, full = self._eligible(day, frame)
            if frame is None:
                return None, False
            if full and day < self.cutoff.date():
                self.stats["hit_days"] += 1
            elif self.base != 1440 and len(frame) > 1:
                # Re-fetch the last closed slot and everything after it.
                frame, full = frame.iloc[:-1], False
            else:
                return None, False
            self.stats["reused_rows"] += len(frame)
            return frame, full
        except FileNotFoundError:
            return None, False
        except (OSError, ValueError, InvalidResponseError):
            self.stats["errors"] += 1
            return None, False

    def plan(self, days):
        pending = []
        for day in days:
            frame, full = self.read(day)
            if frame is None:
                pending.append(day)
                continue
            for first, last in ranges.windows(pending, self.base):
                yield first, last, None, False
            pending.clear()
            yield day, day, frame, full
        for first, last in ranges.windows(pending, self.base):
            yield first, last, None, False

    def save(self, data, fetched):
        if not fetched:
            return
        for day, frame in data.groupby(data.index.date):
            if day not in fetched:
                continue
            frame, full = self._eligible(day, frame)
            if frame is None or (not full and day != self.cutoff.date()):
                continue
            rows = frame.rename_axis("datetime").reset_index()
            rows["datetime"] = rows.datetime.astype(str)
            records = rows.astype(object).where(rows.notna(), None).to_dict("records")
            payload = json.dumps(records, allow_nan=False).encode()
            temp = None
            try:
                self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
                with NamedTemporaryFile(dir=self.root, delete=False) as stream:
                    temp = stream.name
                    stream.write(hashlib.sha256(payload).hexdigest().encode() + b"\n" + payload)
                os.replace(temp, self._path(day))
                self.stats["written_days"] += 1
            except OSError:
                self.stats["errors"] += 1
            finally:
                if temp and os.path.exists(temp):
                    try:
                        os.unlink(temp)
                    except OSError:
                        self.stats["errors"] += 1
