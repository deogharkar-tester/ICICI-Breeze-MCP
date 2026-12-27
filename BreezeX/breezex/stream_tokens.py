"""Local Breeze market socket identifiers from one validated master generation."""
import csv
from collections import Counter
from functools import lru_cache
from pathlib import Path

from . import api, contracts
from .exceptions import (InvalidContractError, InvalidExpiryError, InvalidInstrumentMasterError,
                         InvalidSymbolError, MarketDataUnavailableError, ValidationError)
from .instrument_cache import status
from .instrument_frame import _rows
from .symbol_mapper import _signature


def _snapshot(root):
    info = status(root)
    if not info["fresh"]:
        raise InvalidInstrumentMasterError("Refresh the instrument master before resolving stream tokens.")
    return tuple((Path(info[key]["path"]), _signature(Path(info[key]["path"]))) for key in ("nse", "nfo"))


@lru_cache(maxsize=2)
def _lookup(snapshot):
    records = {}
    counts = Counter()
    for (path, _), derivative in zip(snapshot, (False, True)):
        for row in _rows(path):
            code = row["shortname"].upper()
            token = row["token"]
            index = not derivative and row["series"] == "0"
            expiry = side = price = None
            if derivative:
                kind = row["instrumentname"].upper()
                if kind not in ("FUTIDX", "FUTSTK", "OPTIDX", "OPTSTK"):
                    continue
                expiry = contracts.master_date(row["expirydate"])
                if kind.startswith("OPT"):
                    side = contracts.SIDES[row["optiontype"].upper()]
                    price = contracts._strike(row["strikeprice"])
            key = (code, expiry, side, price)
            counts[token] += 1
            records[key] = (token, index) if key not in records else None
    return records, counts


def resolve(client, names, feed, contract):
    if feed not in ("quote", "depth"):
        raise ValidationError("Use feed='quote' or feed='depth'.")
    try:
        names = dict.fromkeys([names] if isinstance(names, str) else names)
    except TypeError:
        raise InvalidSymbolError("Supply a symbol or an iterable of symbols.") from None
    if not names:
        return {}
    root = client._instrument_dir
    generation = _signature(root / "metadata.json")
    snapshot = _snapshot(root)
    try:
        records, counts = _lookup(snapshot)
    except (OSError, csv.Error, KeyError, ValueError, IndexError, StopIteration):
        raise InvalidInstrumentMasterError("Cannot read stream token mappings.") from None
    result = {}
    for name in names:
        args = client._contract(name, **contract)
        api.contract(**args)
        expiry = args["expiry"]
        if expiry:
            _, book = contracts._book(client, "BREEZE:" + args["symbol"],
                                      args["product"] == "options")
            if expiry not in contracts.active_dates(book):
                raise InvalidExpiryError("Use an active listed contract expiry.")
        strike = contracts._strike(args["strike"]) if args["side"] else None
        key = (args["symbol"], expiry, args["side"], strike)
        if key not in records:
            if expiry:
                raise InvalidContractError("No listed contract for this expiry, strike and side.")
            raise InvalidSymbolError("No matching NSE stream instrument.")
        if records[key] is None:
            raise InvalidInstrumentMasterError("Ambiguous instrument identity.")
        token, index = records[key]
        if index and feed == "depth":
            raise InvalidContractError("Index depth is unavailable.")
        if (not token or not token.isprintable() or "!" in token or token.upper() in {"NA", "NULL"}
                or (index and token.isdecimal())
                or (not index and not (token.isascii() and token.isdecimal() and token.strip("0")))):
            raise MarketDataUnavailableError("Instrument has no usable streaming token.")
        if counts[token] != 1:
            raise InvalidInstrumentMasterError("Stream token belongs to multiple instruments.")
        result[name] = ("4.1!" if feed == "quote" else "4.2!") + token
    if generation != _signature(root / "metadata.json") or any(
            _signature(path) != stamp for path, stamp in snapshot):
        raise InvalidInstrumentMasterError("Instrument snapshot changed during lookup. Retry the batch.")
    return result
