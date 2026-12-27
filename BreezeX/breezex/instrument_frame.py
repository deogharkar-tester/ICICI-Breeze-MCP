"""Lazy, snapshot-scoped pandas views over the validated NSE and NFO files."""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
import csv

from .contracts import MONTHS, SIDES, master_date
from .exceptions import InvalidInstrumentMasterError, ValidationError, InvalidExpiryError
from .instrument_cache import status
from .symbol_mapper import _INDEX_NAMES, _signature, normalize

_COLUMNS = ("trading_symbol", "stock_code", "exchange", "instrument_type", "underlying",
            "expiry", "strike_price", "option_type", "lot_size", "tick_size", "token",
            "series", "company_name", "exchange_code", "instrument_name", "isin")
_COMPAT = {"SM_SYMBOL_NAME": "underlying", "SEM_INSTRUMENT_NAME": "instrument_name",
           "SEM_EXPIRY_DATE": "expiry", "SEM_CUSTOM_SYMBOL": "trading_symbol",
           "SEM_LOT_UNITS": "lot_size"}
_INDEX_LABELS = {name: aliases[0] for name, aliases in _INDEX_NAMES.items()}
_INDEX_LABELS.update({"NIFTY 50": "NIFTY", "NIFTY BANK": "BANKNIFTY"})


def _rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        names = [s.strip().lower() for s in next(reader)]
        keys = ("token", "shortname", "exchangecode", "series", "lotsize", "ticksize",
                "companyname", "isincode", "instrumentname", "expirydate", "strikeprice", "optiontype")
        indices = {k: names.index(k) for k in keys if k in names}
        for row in reader:
            if row:
                yield {k: row[i].strip() for k, i in indices.items()}


def _build(nse, nfo):
    import pandas as pd
    rows, labels, stock_ticks, dates = [], {}, {}, {}
    for r in _rows(nse):
        code, name, series = r["shortname"].upper(), r["exchangecode"].upper(), r["series"].upper()
        if series == "0":
            token = r["token"].upper()
            symbol = labels[code] = _INDEX_LABELS.get(token, token)
            kind = "INDEX"
        else:
            symbol = name
            kind = "EQUITY" if series in ("EQ", "BE", "BZ", "SM", "ST") else "CASH"
        rows.append((symbol, code, "NSE", kind, symbol, None, None, None, int(r["lotsize"]),
                     None, r["token"], series, r.get("companyname"), name, kind, r.get("isincode")))

    for r in _rows(nfo):
        code, name, raw = r["shortname"].upper(), r["exchangecode"].upper(), r["instrumentname"].upper()
        if raw not in ("OPTIDX", "OPTSTK", "FUTIDX", "FUTSTK"):
            raise InvalidInstrumentMasterError("Unknown NFO instrument type.")
        underlying = labels.get(code, name) if raw.endswith("IDX") else name
        if r["expirydate"] not in dates:
            dates[r["expirydate"]] = master_date(r["expirydate"])
        day = dates[r["expirydate"]]
        prefix = f"{underlying} {day.day:02d} {MONTHS[day.month-1]} {day.year}"
        tick = int(r["ticksize"]) / 100
        lot = int(r["lotsize"])
        if tick <= 0 or lot <= 0:
            raise InvalidInstrumentMasterError("Invalid NFO lot or tick size.")
        if raw == "FUTSTK":
            stock_ticks.setdefault(code, set()).add(tick)
        if raw.startswith("OPT"):
            side = r["optiontype"].upper()
            price = Decimal(r["strikeprice"])
            if not price.is_finite() or price <= 0 or side not in ("CE", "PE"):
                raise InvalidInstrumentMasterError("Invalid NFO option.")
            symbol = f"{prefix} {price.normalize():f} {SIDES[side].upper()}"
            kind, strike = "OPTION", float(price)
        else:
            symbol, kind, strike, side = prefix + " FUT", "FUTURE", None, None
        rows.append((symbol, code, "NFO", kind, underlying, day, strike, side, lot, tick,
                     r["token"], r.get("series"), r.get("companyname"), name, raw, None))

    df = pd.DataFrame.from_records(rows, columns=_COLUMNS)
    df["expiry"] = pd.to_datetime(df.expiry)
    df["strike_price"] = pd.to_numeric(df.strike_price)
    df["tick_size"] = pd.to_numeric(df.tick_size)
    # The cash master's uniform 0.01 is unreliable. Only infer verified EQ ticks.
    eq = (df.exchange == "NSE") & (df.series == "EQ")
    ticks = {code: next(iter(values)) for code, values in stock_ticks.items() if len(values) == 1}
    df.loc[eq, "tick_size"] = df.loc[eq, "stock_code"].map(ticks)
    for alias, field in _COMPAT.items():
        df[alias] = df[field]
    df["SEM_EXM_EXCH_ID"] = "NSE"
    return df


@lru_cache(maxsize=2)
def _load(root, generation):
    info = status(root)
    if not info["available"]:
        raise InvalidInstrumentMasterError("Refresh the instrument master first.")
    paths = tuple(Path(info[key]["path"]) for key in ("nse", "nfo"))
    try:
        df = _build(*paths)
    except (OSError, ValueError, KeyError, TypeError, IndexError, StopIteration,
            OverflowError, InvalidOperation, csv.Error):
        raise InvalidInstrumentMasterError("Cannot build the instrument DataFrame.") from None
    if len(df) != info["nse"]["rows"] + info["nfo"]["rows"]:
        raise InvalidInstrumentMasterError("Instrument row count mismatch.")
    return df, paths, tuple(map(_signature, paths))


def _frame(root):
    generation = _signature(root / "metadata.json")
    df, paths, signatures = _load(root, generation)
    if tuple(map(_signature, paths)) != signatures:
        _load.cache_clear()
        df, _, _ = _load(root, generation)
    return df


class InstrumentFrameMixin:
    @property
    def instrument_df(self):
        """A private copy of every record in the current NSE and NFO snapshot."""
        return _frame(self._instrument_dir).copy()

    def search_instrument(self, query="", exchange=None, *, instrument_type=None,
                          expiry=None, strike_price=None, option_type=None, series=None,
                          exact=None, limit=None):
        """Exact symbol first, then literal substring search. Filters are combined."""
        if not isinstance(query, str) or (exact is not None and type(exact) is not bool):
            raise ValidationError("Supply a text query and optional boolean exact flag.")
        if limit is not None and (type(limit) is not int or limit < 1):
            raise ValidationError("Use a positive integer result limit.")
        df = _frame(self._instrument_dir)
        if exchange is not None:
            segment = normalize(exchange)
            if segment not in ("NSE", "NFO"):
                raise ValidationError("Use NSE or NFO.")
            df = df[df.exchange == segment]
        term = query.strip().upper()
        if term:
            keys = ("trading_symbol", "underlying", "exchange_code", "token")
            if term.startswith(("BREEZE:", "INDEX:", "NSE:")) or term in self.symbols:
                match = df.stock_code.eq(self._code(term))
            else:
                match = df.trading_symbol.eq(term) | df.underlying.eq(term) | df.token.eq(term)
                if term != "SEM":
                    match |= df.exchange_code.eq(term)
                if not match.any():
                    match = df.stock_code.eq(self._code(term))
            if exact is False or (exact is None and not match.any()):
                for field in (*keys, "stock_code", "company_name"):
                    if field == "exchange_code" and term == "SEM":
                        continue
                    match |= df[field].astype("string").str.contains(term, case=False, regex=False, na=False)
            df = df[match]
        if instrument_type is not None:
            kind = normalize(instrument_type)
            kind = {"FUT": "FUTURE", "FUTURES": "FUTURE", "OPT": "OPTION",
                    "OPTIONS": "OPTION", "EQ": "EQUITY"}.get(kind, kind)
            if kind not in ("FUTURE", "OPTION", "INDEX", "EQUITY", "CASH", "FUTIDX", "FUTSTK", "OPTIDX", "OPTSTK"):
                raise ValidationError("Unknown instrument type.")
            df = df[(df.instrument_type == kind) | (df.instrument_name == kind)]
        if series is not None:
            df = df[df.series == normalize(series)]
        if option_type is not None:
            side = SIDES.get(normalize(option_type))
            if side is None:
                raise ValidationError("Use CE, PE, CALL or PUT.")
            df = df[df.option_type == ("CE" if side == "call" else "PE")]
        if expiry is not None:
            try:
                if isinstance(expiry, datetime):
                    expiry = expiry.date()
                day = expiry if isinstance(expiry, date) else date.fromisoformat(expiry)
            except (ValueError, TypeError):
                raise InvalidExpiryError("Search using an explicit YYYY-MM-DD date.") from None
            df = df[df.expiry == day.isoformat()]
        if strike_price is not None:
            from .contracts import _strike
            df = df[df.strike_price == float(_strike(strike_price))]
        if limit is not None:
            df = df.head(limit)
        return df.reset_index(drop=True).copy()
