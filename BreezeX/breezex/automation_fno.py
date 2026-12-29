"""Single-leg PAPER routing from an underlying to a listed NFO contract."""
from dataclasses import asdict, dataclass, replace
from datetime import date
from decimal import Decimal

from . import trading_calendar as calendar
from .automation_execution import PaperExecution
from .exceptions import BreezeXError, ValidationError
from .instrument_frame import _frame
from .pricing import _number


@dataclass(frozen=True, slots=True)
class Contract:
    symbol: str
    expiry: date
    strike: Decimal | None
    lot_size: int
    index: bool

    def instrument(self, definition):
        return replace(definition, symbol=self.symbol, exchange="NFO", cas=False,
                       index_expiry=self.expiry if self.index else None)


@dataclass(frozen=True, slots=True)
class Route:
    product: str
    expiry: int | date
    strike: str | Decimal | None
    steps: int
    lots: int | None

    @classmethod
    def configure(cls, product, expiry, strike, steps, lots):
        kind = str(product).strip().upper()
        kind = {"CE": "CALL", "PE": "PUT", "FUTURE": "FUT"}.get(kind, kind)
        if kind not in ("FUT", "CALL", "PUT"):
            raise ValidationError("Choose FUT, CALL or PUT.")
        if isinstance(expiry, str):
            try:
                expiry = date.fromisoformat(expiry)
            except ValueError:
                raise ValidationError("Use a YYYY-MM-DD expiry.") from None
        if type(expiry) is not date and (type(expiry) is not int or expiry < 0):
            raise ValidationError("Use an expiry date or a nonnegative expiry index.")
        if lots is not None and (type(lots) is not int or lots <= 0):
            raise ValidationError("Use a positive whole number of lots.")
        if kind == "FUT":
            if strike is not None:
                raise ValidationError("Futures do not use strikes.")
        else:
            label = "ATM" if strike is None else str(strike).strip().upper()
            strike = label if label in ("ATM", "ITM", "OTM") else _number(strike)
        if type(steps) is not int or steps < 1 or (steps != 1 and strike not in ("ITM", "OTM")):
            raise ValidationError("Use positive strike steps for ITM or OTM only.")
        return cls(kind, expiry, strike, steps, lots)

    def resolve(self, client, definition, spot_price=None, *, candle_end=None):
        if client.get_trading_mode() != "PAPER" or not client.get_instrument_status()["fresh"]:
            raise ValidationError("Use PAPER mode and a fresh instrument master.")
        frame = _frame(client._instrument_dir)
        option = self.product != "FUT"
        kind = "OPTION" if option else "FUTURE"
        rows = frame[(frame.exchange == "NFO") & (frame.stock_code == client._code(definition.symbol))
                     & (frame.instrument_type == kind)]
        if rows.empty:
            raise ValidationError("No listed contracts for this underlying and product.")
        index = rows.iloc[0].instrument_name.endswith("IDX")
        now = calendar._now()
        dates = sorted(day for day in set(rows.expiry.dt.date) if day > now.date() or
                       (day == now.date() and now.time() < calendar.session_close(
                           day, "NFO", day if index else None)))
        expiry = self.expiry
        if type(expiry) is int:
            if expiry >= len(dates):
                raise ValidationError("No active contract at this expiry index.")
            expiry = dates[expiry]
        if expiry not in dates:
            raise ValidationError("Expiry is closed or unlisted.")
        rows = rows[rows.expiry.dt.date == expiry]
        strike = self.strike
        if option:
            rows = rows[rows.option_type == ("CE" if self.product == "CALL" else "PE")]
            if isinstance(strike, str):
                if spot_price is None:
                    tick = client.get_cached_tick(definition.symbol,
                                                  max_age_seconds=min(5, definition.config.max_age_seconds))
                    if (not tick or not tick.get("last_trade_time") or
                            not 0 <= (calendar._now() - tick["last_trade_time"]).total_seconds()
                            <= min(5, definition.config.max_age_seconds)):
                        raise ValidationError("A fresh underlying quote is required to select the strike.")
                    if candle_end is not None and tick["last_trade_time"].replace(tzinfo=None) < candle_end:
                        raise ValidationError("Underlying quote precedes the signal candle close.")
                    spot_price = tick["ltp"]
                spot = _number(spot_price)
                ladder = sorted(set(Decimal(str(k)) for k in rows.strike_price))
                if not ladder:
                    raise ValidationError("No strikes available for this option side.")
                atm = min(ladder, key=lambda k: abs(k - spot))
                direction = 1 if (self.product == "CALL") == (strike == "OTM") else -1
                offset = 0 if strike == "ATM" else direction * self.steps
                position = ladder.index(atm) + offset
                if not 0 <= position < len(ladder):
                    raise ValidationError("Insufficient listed strikes for this selection.")
                strike = ladder[position]
            rows = rows[rows.strike_price == float(strike)]
        if len(rows) != 1:
            raise ValidationError("Expected one listed NFO contract.")
        row = rows.iloc[0]
        return Contract(row.trading_symbol, expiry, strike, int(row.lot_size), index)


@dataclass(frozen=True, slots=True, kw_only=True)
class FnoExecution(PaperExecution):
    route: Route
    active: Contract | None = None

    def snapshot(self):
        return dict(PaperExecution.snapshot(self), route=asdict(self.route),
                    active_contract=asdict(self.active) if self.active else None)

    def resolve(self, definition, spot_price=None):
        return self.active or self.route.resolve(self.client, definition, spot_price)

    def execute(self, definition, event, reentry, guard=None):
        side = event["signal"]
        if side not in ("BUY", "SELL"):
            return PaperExecution.execute(self, definition, event, reentry, guard)
        if side == "BUY" and self.active:
            return self, dict(action="ENTRY", status="SKIPPED", reason="POSITION_EXISTS", order_id=None)
        if side == "SELL" and not self.active:
            return self, dict(action="EXIT", status="SKIPPED", reason="FLAT", order_id=None)
        client = self.client
        with client._mode_lock, client._stream.ticks.condition:
            if client.get_trading_mode() != "PAPER":
                raise ValidationError("F&O automation requires PAPER mode.")
            try:
                contract = self.active or self.route.resolve(
                    client, definition, event.get("ltp"), candle_end=event["candle_end"])
                instrument = contract.instrument(definition)
            except BreezeXError as exc:
                return self, dict(action="ENTRY", status="BLOCKED", reason=str(exc), order_id=None)
            quantity = self.quantity if self.sizing else contract.lot_size * self.route.lots
            candidate = replace(self, quantity=quantity, active=contract)
            updated, report = PaperExecution.execute(candidate, instrument, event, reentry, guard)
            report["contract"] = asdict(contract)
            if report["status"] != "FILLED":
                return self, report
            if side == "SELL":
                updated = replace(updated, active=None, quantity=None)
            return updated, report

    def monitor(self, definition, risk=None):
        updated, event, closed = PaperExecution.monitor(self, self.active.instrument(definition), risk)
        if event:
            event["symbol"] = definition.symbol
            event["execution"]["contract"] = asdict(self.active)
        if closed:
            updated = replace(updated, active=None, quantity=None)
        return updated, event, closed
