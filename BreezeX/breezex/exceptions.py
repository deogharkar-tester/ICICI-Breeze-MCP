"""Public exceptions and sanitized broker error translation."""


class BreezeXError(RuntimeError):
    status = "request_failed"


class AuthenticationError(BreezeXError):
    status = "authentication_failed"


class SessionExpiredError(AuthenticationError):
    status = "expired"


class NetworkError(BreezeXError):
    status = "network_error"


class RateLimitError(BreezeXError):
    status = "rate_limited"


class ConfigurationError(BreezeXError, ValueError):
    status = "configuration_error"


class ValidationError(BreezeXError, ValueError):
    status = "invalid_input"


class InvalidSymbolError(ValidationError):
    status = "invalid_symbol"


class InvalidExpiryError(ValidationError):
    status = "invalid_expiry"


class InvalidTimeframeError(ValidationError):
    status = "invalid_timeframe"


class InvalidDateRangeError(ValidationError):
    status = "invalid_date_range"


class InvalidContractError(ValidationError):
    status = "invalid_contract"


class MarketDataUnavailableError(BreezeXError, LookupError):
    status = "market_data_unavailable"


class BrokerError(BreezeXError):
    status = "broker_error"


class OrderOutcomeUnknown(BrokerError):
    """A submitted order may have reached the broker. Do not retry blindly."""
    status = "order_outcome_unknown"


class InvalidResponseError(BrokerError):
    status = "invalid_response"


class IncompleteHistoryError(BrokerError):
    status = "incomplete_history"


def rejection(path, codes, message):
    # Never propagate the broker's text, which may echo request parameters.
    msg = str(message).lower()
    if "429" in codes or "rate limit" in msg or "api call limit" in msg:
        return RateLimitError("Breeze request limit reached.")
    if ("session" in msg or "token" in msg) and ("expir" in msg or "timed out" in msg):
        return SessionExpiredError("Session expired. Renew the Breeze login token.")
    if codes & {"401", "403"} or any(term in msg for term in
            ("session", "token", "checksum", "api key", "app key", "unauthoriz")):
        return AuthenticationError("Breeze rejected authentication. Check credentials and login token.")
    if codes & {"502", "503", "504"}:
        return NetworkError("Breeze service unavailable.")
    if path == "customerdetails" and ("400" in codes or "invalid" in msg):
        return AuthenticationError("Breeze rejected the login credentials.")
    if path in ("quotes", "optionchain", "historicalcharts"):
        if any(term in msg for term in ("invalid stock", "invalid symbol", "invalid scrip",
                                        "stock code is invalid", "stock code not found", "invalid stock_code")):
            return InvalidSymbolError("Check the Breeze stock code.")
        if "expiry" in msg and ("invalid" in msg or "not valid" in msg):
            return InvalidExpiryError("Check the contract expiry.")
        if "invalid interval" in msg or "invalid timeframe" in msg:
            return InvalidTimeframeError("Check the candle interval.")
        if "no data" in msg or "no records" in msg:
            return MarketDataUnavailableError("Breeze reported no market data.")
    return BrokerError("Breeze rejected the request. Check inputs and service availability.")


class InstrumentMasterError(BreezeXError):
    status = "instrument_master_error"


class InstrumentDownloadError(InstrumentMasterError):
    status = "instrument_download_failed"

    def __init__(self, message, http_status=None):
        super().__init__(message)
        self.http_status = http_status


class InvalidInstrumentMasterError(InstrumentMasterError):
    status = "invalid_instrument_master"


class CalendarUnavailableError(BreezeXError):
    status = "calendar_unavailable"


class StaleQuoteError(MarketDataUnavailableError):
    """The last trade could not be verified as fresh."""
    status = "stale_quote"


class BatchExitError(BreezeXError):
    """A batch stopped after one or more acknowledged submissions."""
    status = "batch_exit_failed"

    def __init__(self, submitted, failed_symbol, cause):
        super().__init__("Exit batch interrupted. Reconcile submitted orders before retrying.")
        self.submitted = dict(submitted)
        self.failed_symbol = failed_symbol
        self.cause = cause


class BatchCancellationError(BreezeXError):
    """Live cancellation stopped after one or more acknowledgements."""
    status = "batch_cancellation_failed"

    def __init__(self, acknowledged, failed_order_id, unattempted, cause):
        super().__init__("Cancellation batch interrupted. Reconcile before retrying.")
        self.acknowledged = list(acknowledged)
        self.failed_order_id = failed_order_id
        self.unattempted = list(unattempted)
        self.cause = cause


class DuplicateOrderError(ValidationError):
    """An identical recent submission was suppressed."""
    status = "duplicate_order"

    def __init__(self, order_id):
        super().__init__("Duplicate order blocked. Inspect the original order before submitting again.")
        self.order_id = order_id
