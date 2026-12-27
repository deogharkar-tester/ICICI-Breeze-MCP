"""NSE cash-market and index lookup from the validated, published instrument snapshot."""
import csv
from functools import lru_cache
from pathlib import Path

from .exceptions import InvalidSymbolError, InvalidInstrumentMasterError
from .instrument_cache import status


# Match aliases to master names, never to a hard-coded instrument token.
_INDEX_NAMES = {
    "NIFTY 50": ("NIFTY", "NIFTY50"),
    "NIFTY BANK": ("BANKNIFTY", "BANK NIFTY"),
    "NIFTY FIN SERVICE": ("FINNIFTY", "FIN NIFTY", "NIFTY FINANCIAL SERVICES"),
    "NIFTY MID SELECT": ("MIDCPNIFTY", "MIDCAPNIFTY", "NIFTY MIDCAP SELECT"),
    "NIFTY NEXT 50": ("NIFTYNXT50", "NIFTY NXT 50"),
    "INDIA VIX": ("INDIAVIX",),
}


def _index_key(name):
    return "".join(name.split())


def normalize(value):
    if not isinstance(value, str) or not value.strip():
        raise InvalidSymbolError("Supply a nonempty symbol, code or series.")
    return value.strip().upper()


def _signature(path):
    try:
        s = path.stat()
        return s.st_ino, s.st_size, s.st_mtime_ns
    except OSError:
        return None


@lru_cache(maxsize=4)
def _index(root, generation):
    # The manifest is atomically replaced on refresh, including by other processes.
    snapshot = status(root)
    if not snapshot["available"]:
        return None
    return _parse(Path(snapshot["nse"]["path"]))


def _parse(path):
    forward, reverse, indices, cash = {}, {}, {}, {}
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            rows = csv.DictReader(stream, strict=True)
            rows.fieldnames = [s.strip().lower() for s in rows.fieldnames or []]
            for row in rows:
                series = normalize(row["series"])
                name = normalize(row["exchangecode"])
                code = normalize(row["shortname"])
                if series == "0":
                    # Token holds the index name. ExchangeCode can be a shared placeholder.
                    token = normalize(row["token"])
                    if token.isdecimal():
                        continue
                    labels = {token, code, *_INDEX_NAMES.get(token, ())}
                    if name != "SEM":
                        labels.add(name)
                    for label in labels:
                        indices.setdefault(_index_key(label), set()).add(code)
                    reverse.setdefault(code, set()).add(token)
                    continue
                cash[code] = (series, row["ticksize"])
                forward.setdefault(name, {}).setdefault(series, set()).add(code)
                reverse.setdefault(code, set()).add(name)
    except (OSError, csv.Error, KeyError, ValueError, TypeError):
        raise InvalidInstrumentMasterError("Cannot read the NSE symbol table.") from None
    return path, _signature(path), forward, reverse, indices, cash


def tables(root):
    result = _index(root, _signature(root / "metadata.json"))
    if result and _signature(result[0]) != result[1]:
        _index.cache_clear()
        result = _index(root, _signature(root / "metadata.json"))
    if not result:
        return {}, {}, {}, {}
    return result[2:]


def one(candidates):
    if not candidates:
        raise InvalidSymbolError("No matching NSE instrument. Check the symbol, series and cache.")
    if len(candidates) != 1:
        raise InvalidSymbolError("Ambiguous NSE symbol. Specify a series or explicit BREEZE: code.")
    return next(iter(candidates))


def resolve(root, aliases, value, *, series=None, strict=True):
    name = normalize(value)
    if name.startswith("BREEZE:"):
        if series is not None:
            raise InvalidSymbolError("Specify a series only for NSE symbols.")
        return normalize(name[7:])
    if name.startswith("INDEX:"):
        if series is not None:
            raise InvalidSymbolError("An index has no equity series.")
        return one(tables(root)[2].get(_index_key(normalize(name[6:]))))
    explicit = name.startswith("NSE:")
    if explicit:
        name = normalize(name[4:])
    if not explicit and series is None and name in aliases:
        return normalize(aliases[name])
    forward, reverse, indices, _ = tables(root)
    listings = forward.get(name, {})
    if series is not None:
        return one(listings.get(normalize(series)))
    if listings:
        return one(listings.get("EQ") or set().union(*listings.values()))
    candidates = indices.get(_index_key(name))
    if candidates:
        return one(candidates)
    if not explicit and name == "NIFTY 50":
        return "NIFTY"  # Preserve the original alias without a cached master.
    if not explicit and (name in reverse or not strict):
        return name
    raise InvalidSymbolError("Unknown NSE symbol. Check the master or supply a BREEZE: code.")


def reverse_code(root, value):
    code = normalize(value)
    if code.startswith("BREEZE:"):
        code = normalize(code[7:])
    return one(tables(root)[1].get(code))
